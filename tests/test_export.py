"""F06 export core: profiles, colour, clean metadata, safe writes, resume and queue control.

Contract under test (fotolote.export):
    PROFILES, ENGINE_VERSION, ExportError(ValueError), ExportControl,
    item_key(...), clean_text(value, limit), render_linear(path, kind, controls),
    build_plan(rev), estimate(rev, dest, *, profile, disk_usage), run_export(rev, dest, ...),
    list_items(rev, job_id), summarize(rev, job_id=None).
"""

import errno
import gc
import getpass
import hashlib
import io
import json
import re
import sqlite3
import sys
import threading
import weakref
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image, ImageCms, IptcImagePlugin, JpegImagePlugin

from fotolote import export, session, tone
from fotolote.color import SRGB
from photoqa.core import inspect as qa_inspect

TEMP_PATTERN = re.compile(r"^\.fotolote-[0-9a-f]{32}\.part$")


@pytest.fixture(autouse=True)
def _close_sessions(monkeypatch):
    opened = []
    real_create, real_load = session.create_session, session.load_session

    def create(*args, **kwargs):
        rev = real_create(*args, **kwargs)
        opened.append(rev)
        return rev

    def load(*args, **kwargs):
        rev = real_load(*args, **kwargs)
        opened.append(rev)
        return rev

    monkeypatch.setattr(session, "create_session", create)
    monkeypatch.setattr(session, "load_session", load)
    getattr(export, "_DIM_CACHE", {}).clear()
    getattr(export, "_FRAME_CACHE", {}).clear()
    yield
    for rev in opened:
        with suppress(Exception):
            rev.close()


@pytest.fixture
def reservation(monkeypatch):
    """F45: the older method, still used by Banlek and by volumes without exclusive rename."""
    monkeypatch.setattr(export, "_rename_exclusive", lambda tmp, final: False)


class NoFaces:
    available = True

    def detect(self, linear):
        return []


class Crash(BaseException):
    """Simulates the process dying (not an Exception, so nothing may swallow it)."""


# --------------------------------------------------------------------------- fixtures


def write_source(
    path,
    size=(120, 90),
    shift=0,
    capture="2026:06:15 18:00:00",
    private=True,
    orientation=None,
):
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    if private:
        exif[305] = "Adobe Lightroom 13.0"
        exif[315] = "Fotografo Original"
        exif[33432] = "Copyright Original"
        exif.get_ifd(34853).update({1: "S", 2: (23.0, 33.0, 0.0), 3: "W", 4: (46.0, 38.0, 0.0)})
    if orientation:
        exif[274] = orientation
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 400, 40961: 1, 42033: "SERIAL-123"})
    if private:
        sub[37500] = b"MAKERNOTE-PRIVADO"
    width, height = size
    xs, ys = np.meshgrid(np.arange(width), np.arange(height))
    pixels = np.stack(
        [
            60 + (xs * 120 // width) + shift,
            90 + (ys * 80 // height) + shift,
            150 - (xs * 60 // width),
        ],
        axis=-1,
    )
    image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB")
    extra = {}
    if private:
        extra["xmp"] = b"<x:xmpmeta xmlns:x='adobe:ns:meta/'>historico-privado</x:xmpmeta>"
    image.save(path, "JPEG", exif=exif, quality=94, subsampling=0, **extra)


def sha256_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hashes(root):
    return {
        p.relative_to(root).as_posix(): sha256_of(p) for p in sorted(root.rglob("*")) if p.is_file()
    }


@contextmanager
def sources_unchanged(source):
    before = tree_hashes(source)
    yield
    assert tree_hashes(source) == before


def approve_all(rev):
    for photo in rev.get_state()["photos"]:
        if photo["readable"]:
            rev.set_approval(photo["id"], "approved")


def build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"), approve=True, **kw):
    source = tmp_path / "origem"
    for i, name in enumerate(names):
        write_source(source / name, shift=i * 7, **kw)
    db = tmp_path / "estado" / "revisao.sqlite"
    rev = session.create_session(db, source, detector=NoFaces())
    if approve:
        approve_all(rev)
    dest = tmp_path / "destino"
    dest.mkdir()
    return rev, source, dest


class CountingRender:
    def __init__(self, on_call=None):
        self.calls = []
        self.on_call = on_call

    def __call__(self, path, kind, controls):
        self.calls.append(Path(path).name)
        if self.on_call is not None:
            self.on_call(len(self.calls))
        return export.render_linear(path, kind, controls)


def listing(dest):
    return sorted(p.name for p in dest.iterdir())


def leftovers(dest):
    return [p.name for p in dest.iterdir() if p.name.endswith(".part")]


def iptc_of(path):
    with Image.open(path) as image:
        info = IptcImagePlugin.getiptcinfo(image) or {}

    def text(value):
        value = value[0] if isinstance(value, list) else value
        return value.decode("utf-8")

    return {key: text(value) for key, value in info.items() if key[0] == 2}


def iptc_charset(path):
    with Image.open(path) as image:
        info = IptcImagePlugin.getiptcinfo(image) or {}
    value = info.get((1, 90))
    return value[0] if isinstance(value, list) else value


def exif_of(path):
    with Image.open(path) as image:
        exif = image.getexif()
        return dict(exif), dict(exif.get_ifd(34665)), dict(exif.get_ifd(34853))


def icc_description(path):
    with Image.open(path) as image:
        icc = image.info["icc_profile"]
    return ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc)))


def items_by_name(rev, job_id):
    return {item["output_name"]: item for item in export.list_items(rev, job_id)}


# ----------------------------------------------------------------- item 1: profiles/colour


def test_profiles_define_pen_drive_and_banlek_with_srgb_default():
    assert set(export.PROFILES) >= {"pen_drive", "banlek"}
    pen, banlek = export.PROFILES["pen_drive"], export.PROFILES["banlek"]
    assert pen["quality"] >= 93 and pen["quality"] > banlek["quality"] >= 85
    assert banlek["optimize"] is True
    assert pen.get("watermark") in (None, False)
    assert export.ENGINE_VERSION


def test_default_export_is_srgb_with_embedded_icc_full_resolution_and_valid(tmp_path):
    rev, source, dest = build(tmp_path, names=("grande.jpg",), size=(1400, 1000))
    with sources_unchanged(source):
        result = export.run_export(rev, dest)
    assert result["state"] == "concluida"
    out = dest / "grande.jpg"
    report = qa_inspect(out)
    assert (report["width"], report["height"]) == (1400, 1000)
    assert report["icc_valid"] is True
    assert "sRGB" in icc_description(out)
    with Image.open(out) as image:
        assert image.format == "JPEG"
        assert image.getexif().get(274) in (None, 1)


# F29-BEGIN
@pytest.mark.parametrize("temperature", [-1.0, -0.5, 0.0, 0.5, 1.0])
def test_temperature_preview_and_export_keep_the_same_recipe_and_srgb_icc(tmp_path, temperature):
    from fotolote import preview

    rev, source, dest = build(tmp_path, names=("carta.jpg",), size=(320, 240))
    photo = rev.get_state()["photos"][0]
    controls = {**tone.neutral(), "temperature": temperature}
    rev.apply_individual_controls(photo["id"], controls)
    digest = hashlib.sha256((source / "carta.jpg").read_bytes()).hexdigest()
    cache = preview.ProxyCache(tmp_path / "proxies")
    preview_path = cache.get_preview(
        source, "carta.jpg", "jpeg", digest, controls=controls, variant="after"
    )
    result = export.run_export(rev, dest)
    output_path = dest / "carta.jpg"
    assert result["state"] == "concluida"
    assert qa_inspect(preview_path)["icc_valid"] is True
    assert qa_inspect(output_path)["icc_valid"] is True
    with Image.open(preview_path) as preview_image, Image.open(output_path) as output_image:
        assert output_image.info.get("icc_profile")
        p = np.asarray(preview_image.convert("RGB"), dtype=np.int16)
        o = np.asarray(output_image.convert("RGB"), dtype=np.int16)
        # Proxy and full-size output use the same rendered controls and ICC target.
        assert (
            np.max(
                np.abs(
                    p[preview_image.height // 2, preview_image.width // 2]
                    - o[output_image.height // 2, output_image.width // 2]
                )
            )
            <= 4
        )
        assert rev.get_state()["photos"][0]["controls"]["temperature"] == temperature


# F29-END


def test_banlek_profile_is_smaller_than_pen_drive_and_both_pass_qa(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = tmp_path / "destino_banlek"
    other.mkdir()
    export.run_export(rev, dest, profile="pen_drive")
    export.run_export(rev, other, profile="banlek")
    assert (dest / "a.jpg").stat().st_size > (other / "a.jpg").stat().st_size
    assert qa_inspect(dest / "a.jpg")["icc_valid"] and qa_inspect(other / "a.jpg")["icc_valid"]


def test_unknown_profile_or_color_space_is_refused_in_portuguese(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest, profile="inexistente")
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest, color_space="prophoto")
    assert listing(dest) == []


def test_adobe_rgb_only_by_option_matches_srgb_after_conversion(tmp_path):
    rev, _source, dest_srgb = build(tmp_path, names=("a.jpg",))
    dest_adobe = tmp_path / "destino_adobe"
    dest_adobe.mkdir()
    export.run_export(rev, dest_srgb)
    export.run_export(rev, dest_adobe, color_space="adobe_rgb")
    assert "Adobe RGB" in icc_description(dest_adobe / "a.jpg")
    assert "Adobe RGB" not in icc_description(dest_srgb / "a.jpg")
    assert qa_inspect(dest_adobe / "a.jpg")["icc_valid"] is True

    with Image.open(dest_adobe / "a.jpg") as adobe, Image.open(dest_srgb / "a.jpg") as plain:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(adobe.info["icc_profile"]))
        back = ImageCms.profileToProfile(
            adobe.convert("RGB"),
            profile,
            SRGB,
            outputMode="RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        )
        diff = np.abs(np.asarray(back, dtype=int) - np.asarray(plain.convert("RGB"), dtype=int))
    assert diff.mean() <= 2.0
    assert diff.max() <= 8


# ------------------------------------------------------------------------ item 2: render


def test_render_linear_jpeg_applies_tone_and_returns_full_size_linear(tmp_path):
    path = tmp_path / "x.jpg"
    write_source(path, size=(300, 200))
    neutral = tone.neutral()
    brighter = {**neutral, "exposure_ev": 1.0}
    base = export.render_linear(path, "jpeg", neutral)
    lifted = export.render_linear(path, "jpeg", brighter)
    assert base.shape == (200, 300, 3) and base.dtype == np.float32
    assert lifted.mean() > base.mean() + 0.01


def test_render_linear_nef_uses_rawpy_full_size_without_half_size(tmp_path, monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes.raw_height, raw.sizes.raw_width = 60, 80
    raw.postprocess.return_value = np.full((60, 80, 3), 20000, dtype=np.uint16)
    imread = MagicMock(return_value=raw)
    monkeypatch.setattr("rawpy.imread", imread)
    nef = tmp_path / "DSC_1.nef"
    nef.write_bytes(b"sintetico")
    out = export.render_linear(nef, "nef", tone.neutral())
    assert out.shape == (60, 80, 3)
    assert imread.call_count == 1
    kwargs = raw.postprocess.call_args.kwargs
    assert not kwargs.get("half_size")
    assert kwargs["use_camera_wb"] is True and kwargs["gamma"] == (1, 1)
    assert kwargs["output_bps"] == 16


def test_export_applies_orientation_to_pixels_and_drops_orientation_tag(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",), orientation=6)
    export.run_export(rev, dest)
    report = qa_inspect(dest / "a.jpg")
    assert (report["width"], report["height"]) == (90, 120)  # 120x90 stored, rotated upright
    assert 274 not in exif_of(dest / "a.jpg")[0]


# ------------------------------------------------------------------------ item 3: metadata


def test_output_has_only_capture_date_and_no_gps_xmp_makernote_or_software(tmp_path):
    rev, source, dest = build(tmp_path, names=("a.jpg",))
    raw = (source / "a.jpg").read_bytes()
    assert b"xap" in raw and b"MAKERNOTE-PRIVADO" in raw  # fixture really is dirty
    export.run_export(rev, dest)
    data = (dest / "a.jpg").read_bytes()
    assert b"ns.adobe.com/xap" not in data and b"historico-privado" not in data
    assert b"MAKERNOTE" not in data and b"Lightroom" not in data and b"SERIAL-123" not in data
    main, sub, gps = exif_of(dest / "a.jpg")
    assert gps == {} and 34853 not in main
    assert 305 not in main and 271 not in main and 272 not in main
    assert 315 not in main and 33432 not in main  # never inherits source author/copyright
    assert set(main) <= {34665}
    assert sub.get(36867) == "2026:06:15 18:00:00"
    assert set(sub) <= {36867, 36868}
    assert iptc_of(dest / "a.jpg") == {}


def test_copyright_and_creator_written_to_exif_and_iptc(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, copyright="Copyright 2026 Ana Souza", creator="Ana Souza")
    main, sub, gps = exif_of(dest / "a.jpg")
    assert main[315] == "Ana Souza"
    assert main[33432] == "Copyright 2026 Ana Souza"
    assert sub[36867] == "2026:06:15 18:00:00" and gps == {}
    assert iptc_of(dest / "a.jpg") == {(2, 80): "Ana Souza", (2, 116): "Copyright 2026 Ana Souza"}
    assert qa_inspect(dest / "a.jpg")["icc_valid"] is True


def test_clean_text_collapses_whitespace_and_limits_length():
    assert export.clean_text("  Ana \n  Souza\t ", 120) == "Ana Souza"
    assert export.clean_text("   ", 120) is None
    assert export.clean_text(None, 120) is None
    with pytest.raises(export.ExportError):
        export.clean_text("x" * 121, 120)
    with pytest.raises(export.ExportError):
        export.clean_text("Ana\x00Souza", 120)
    with pytest.raises(export.ExportError):
        export.clean_text(123, 120)


def test_run_export_rejects_invalid_texts_before_touching_destination(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest, copyright="x" * 5000)
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest, creator="a\x00b")
    assert listing(dest) == []


def test_text_with_line_breaks_is_stored_on_one_line(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, creator="Ana\nSouza")
    assert exif_of(dest / "a.jpg")[0][315] == "Ana Souza"
    assert iptc_of(dest / "a.jpg")[(2, 80)] == "Ana Souza"


# ------------------------------------------------------- item 4: safe writes, no os.link


def test_export_never_uses_hard_links(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise OSError(errno.EPERM, "hard links nao suportados")

    monkeypatch.setattr("os.link", forbidden)
    rev, _source, dest = build(tmp_path)
    result = export.run_export(rev, dest)
    assert result["state"] == "concluida"
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg"]
    text = Path(export.__file__).read_text(encoding="utf-8")
    assert "os.link" not in text and "write_exclusive" not in text


@pytest.mark.usefixtures("reservation")
def test_temp_is_reserved_name_and_final_is_reserved_before_promotion(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    seen = []
    real_replace = export.os.replace

    def spy(src, dst):
        src, dst = Path(src), Path(dst)
        seen.append(
            (src.parent, bool(TEMP_PATTERN.match(src.name)), dst.exists(), dst.stat().st_size)
        )
        return real_replace(src, dst)

    monkeypatch.setattr(export.os, "replace", spy)
    export.run_export(rev, dest)
    assert seen == [(dest, True, True, 0)]  # temp in destination, final name already reserved
    assert leftovers(dest) == []


@pytest.mark.usefixtures("reservation")
def test_failure_between_write_and_promotion_leaves_no_invalid_output_and_resume_completes(
    tmp_path, monkeypatch
):
    rev, source, dest = build(tmp_path)
    alien = dest / "notas.part"
    alien.write_bytes(b"nao mexa")
    real_replace = export.os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(errno.EINVAL, "falha simulada")
        return real_replace(src, dst)

    monkeypatch.setattr(export.os, "replace", flaky)
    with sources_unchanged(source):
        first = export.run_export(rev, dest)
    assert first["summary"]["failed"] == 1 and first["summary"]["exported"] == 2
    for name in listing(dest):
        if name.endswith(".jpg"):
            assert qa_inspect(dest / name)["icc_valid"]  # nothing half-written is named .jpg
    assert not any(p.stat().st_size == 0 for p in dest.iterdir())
    assert alien.read_bytes() == b"nao mexa"
    assert [n for n in leftovers(dest) if n != "notas.part"] == []

    monkeypatch.setattr(export.os, "replace", real_replace)
    renders = CountingRender()
    second = export.run_export(rev, dest, job_id=first["job_id"], render=renders)
    assert second["state"] == "concluida" and second["summary"]["exported"] == 3
    assert len(renders.calls) == 1  # only the failed photo is rendered again
    assert alien.read_bytes() == b"nao mexa"


@pytest.mark.usefixtures("reservation")
def test_crash_between_write_and_promotion_then_resume_recovers_orphan_reservation(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    stale = dest / ".fotolote-0123456789abcdef0123456789abcdef.part"
    stale.write_bytes(b"resto de execucao anterior")
    lookalike = dest / ".fotolote-curto.part"
    lookalike.write_bytes(b"outro programa")
    real_replace = export.os.replace

    def crash(src, dst):
        raise Crash

    monkeypatch.setattr(export.os, "replace", crash)
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    for p in dest.glob("*.jpg"):
        assert p.stat().st_size == 0  # at most our own empty reservation, never a broken image

    monkeypatch.setattr(export.os, "replace", real_replace)
    result = export.run_export(rev, dest)
    assert result["state"] == "concluida" and result["summary"]["exported"] == 2
    assert qa_inspect(dest / "a.jpg")["icc_valid"] and qa_inspect(dest / "b.jpg")["icc_valid"]
    assert stale.read_bytes() == b"resto de execucao anterior"  # not registered as ours: kept
    assert lookalike.read_bytes() == b"outro programa"  # anything else is never touched
    assert sorted(leftovers(dest)) == sorted([stale.name, lookalike.name])  # our own temp is gone


def test_alien_file_with_same_name_is_never_touched_and_photo_fails_with_reason(tmp_path):
    rev, source, dest = build(tmp_path)
    alien = dest / "b.jpg"
    alien.write_bytes(b"arquivo de outra pessoa")
    empty_alien = dest / "c.jpg"
    empty_alien.write_bytes(b"")
    before = (alien.read_bytes(), alien.stat().st_mtime_ns)
    with sources_unchanged(source):
        result = export.run_export(rev, dest)
    assert (alien.read_bytes(), alien.stat().st_mtime_ns) == before
    assert empty_alien.exists() and empty_alien.stat().st_size == 0
    assert result["summary"]["exported"] == 1 and result["summary"]["failed"] == 2
    items = items_by_name(rev, result["job_id"])
    for name in ("b.jpg", "c.jpg"):
        assert items[name]["state"] == "falha"
        said = "já existe" if name == "b.jpg" else "c.jpg está vazio nesta pasta"
        assert said in items[name]["reason"]
    assert items["a.jpg"]["state"] == "exportada"
    assert leftovers(dest) == []


# ------------------------------------------------------------------------ item 5: destination


@pytest.mark.parametrize("where", ["same", "inside", "parent", "symlink", "symlink_parent"])
def test_destination_inside_equal_containing_or_linked_to_source_is_refused(tmp_path, where):
    rev, source, dest = build(tmp_path, names=("a.jpg",))
    if where == "same":
        target = source
    elif where == "inside":
        target = source / "saida"
    elif where == "parent":
        target = tmp_path
    elif where == "symlink":
        target = tmp_path / "atalho"
        target.symlink_to(dest, target_is_directory=True)
    else:
        link = tmp_path / "atalho_pai"
        link.symlink_to(dest, target_is_directory=True)
        target = link / "filho"
    with sources_unchanged(source), pytest.raises(export.ExportError) as caught:
        export.run_export(rev, target)
    assert "destino" in str(caught.value).lower()
    assert str(tmp_path) not in str(caught.value)
    assert [p.name for p in source.rglob("*") if p.suffix != ".jpg"] == []
    assert listing(dest) == []


# --------------------------------------------------------------------------- item 6: plan


def test_plan_has_every_readable_photo_not_left_out_on_its_current_revision(tmp_path):
    rev, source, _dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    (source / "quebrada.jpg").write_bytes(b"nao e jpeg")
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "outra.sqlite", source, detector=NoFaces())
    photos = {p["rel_path"]: p for p in rev.get_state()["photos"]}  # nobody approved anything
    rev.set_left_out(photos["b.jpg"]["id"], True)
    rev.apply_individual_controls(photos["c.jpg"]["id"], {"exposure_ev": 0.4})  # still recorded
    plan = export.build_plan(rev)
    assert [i["rel_path"] for i in plan["items"]] == ["a.jpg", "c.jpg", "d.jpg"]
    assert plan["pending"] == 1  # only the one left out
    assert plan["failed"] == 1  # unreadable source
    current = {p["rel_path"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}
    assert all(i["recipe_revision_id"] == current[i["rel_path"]] for i in plan["items"])
    assert all(i["output_name"].endswith(".jpg") for i in plan["items"])


def test_same_stem_in_different_folders_gets_stable_deterministic_suffixes(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a/IMG_1.jpg", "b/IMG_1.jpg", "IMG_2.jpg"))
    names = {i["rel_path"]: i["output_name"] for i in export.build_plan(rev)["items"]}
    assert names["IMG_2.jpg"] == "IMG_2.jpg"
    assert names["a/IMG_1.jpg"] == "IMG_1_1.jpg" and names["b/IMG_1.jpg"] == "IMG_1_2.jpg"
    result = export.run_export(rev, dest)
    assert listing(dest) == ["IMG_1_1.jpg", "IMG_1_2.jpg", "IMG_2.jpg"]
    rev.close()
    with session.load_session(tmp_path / "estado" / "revisao.sqlite") as again:
        assert {i["rel_path"]: i["output_name"] for i in export.build_plan(again)["items"]} == names
    assert result["summary"]["exported"] == 3


# ----------------------------------------------------------------------- item 7: persistence


def test_item_key_depends_on_every_component():
    base = {
        "sha256": "a" * 64,
        "revision_id": 1,
        "engine": export.ENGINE_VERSION,
        "profile": "pen_drive",
        "color_space": "srgb",
        "copyright": None,
        "creator": None,
    }
    reference = export.item_key(**base)
    assert reference == export.item_key(**base)
    for field, other in [
        ("sha256", "b" * 64),
        ("revision_id", 2),
        ("engine", "outro-motor"),
        ("profile", "banlek"),
        ("color_space", "adobe_rgb"),
        ("copyright", "c"),
        ("creator", "p"),
    ]:
        assert export.item_key(**{**base, field: other}) != reference, field


def test_job_and_items_survive_restart_and_can_be_continued(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    db = tmp_path / "estado" / "revisao.sqlite"
    control = export.ExportControl()
    first = export.run_export(
        rev,
        dest,
        control=control,
        render=CountingRender(lambda n: control.cancel() if n == 2 else None),
    )
    assert first["state"] == "cancelada" and first["summary"]["exported"] == 2
    rev.close()

    with session.load_session(db) as reloaded:
        stored = {
            i["output_name"]: i["state"] for i in export.list_items(reloaded, first["job_id"])
        }
        assert sorted(stored.values()) == ["exportada", "exportada", "pendente", "pendente"]
        renders = CountingRender()
        second = export.run_export(reloaded, dest, job_id=first["job_id"], render=renders)
    assert second["state"] == "concluida"
    assert len(renders.calls) == 2
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]


# ------------------------------------------------------------------- item 8: idempotent resume


def test_identical_rerun_skips_without_recompressing(tmp_path):
    rev, source, dest = build(tmp_path)
    first = export.run_export(rev, dest, copyright="Copyright Ana", creator="Ana")
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in dest.iterdir()}
    renders = CountingRender()
    with sources_unchanged(source):
        second = export.run_export(
            rev, dest, copyright="Copyright Ana", creator="Ana", render=renders
        )
    assert renders.calls == []
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in dest.iterdir()} == before
    assert second["state"] == "concluida" and second["summary"]["exported"] == 3
    assert len(listing(dest)) == 3 and first["summary"] == second["summary"]


def test_missing_exported_file_is_exported_again(tmp_path):
    rev, _source, dest = build(tmp_path)
    export.run_export(rev, dest)
    (dest / "b.jpg").unlink()
    renders = CountingRender()
    result = export.run_export(rev, dest, render=renders)
    assert renders.calls == ["b.jpg"]
    assert result["summary"]["exported"] == 3
    assert qa_inspect(dest / "b.jpg")["icc_valid"]


def test_same_name_with_different_content_fails_as_altered_and_is_not_overwritten(tmp_path):
    rev, _source, dest = build(tmp_path)
    export.run_export(rev, dest)
    changed = b"conteudo editado por outra pessoa"
    (dest / "b.jpg").write_bytes(changed)
    renders = CountingRender()
    second = export.run_export(rev, dest, render=renders)
    assert (dest / "b.jpg").read_bytes() == changed
    assert renders.calls == []
    item = items_by_name(rev, second["job_id"])["b.jpg"]
    assert item["state"] == "falha" and "alterado" in item["reason"]
    assert second["summary"]["failed"] == 1 and second["summary"]["exported"] == 2


def test_changed_recipe_never_overwrites_previous_output_and_keeps_both(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    export.run_export(rev, dest)
    old_bytes = (dest / "a.jpg").read_bytes()
    old_mtime = (dest / "a.jpg").stat().st_mtime_ns
    photo = next(p for p in rev.get_state()["photos"] if p["rel_path"] == "a.jpg")
    rev.apply_individual_controls(photo["id"], {"exposure_ev": 0.5})
    rev.set_approval(photo["id"], "approved")
    renders = CountingRender()
    result = export.run_export(rev, dest, render=renders)
    assert renders.calls == ["a.jpg"]
    assert (dest / "a.jpg").read_bytes() == old_bytes
    assert (dest / "a.jpg").stat().st_mtime_ns == old_mtime
    new_files = [n for n in listing(dest) if n.startswith("a") and n != "a.jpg"]
    assert len(new_files) == 1 and new_files[0].endswith(".jpg")
    assert qa_inspect(dest / new_files[0])["icc_valid"]
    assert result["summary"]["failed"] == 0


def test_changing_profile_or_metadata_is_a_new_key_and_does_not_overwrite(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest)
    old = (dest / "a.jpg").read_bytes()
    export.run_export(rev, dest, creator="Ana")
    assert (dest / "a.jpg").read_bytes() == old
    assert len(listing(dest)) == 2


# --------------------------------------------------------------------- item 9: free space


def fake_usage(free):
    return lambda path: SimpleNamespace(total=10**13, used=0, free=free)


def test_estimate_reports_photos_bytes_and_free_space(tmp_path):
    rev, _source, dest = build(tmp_path)
    pen = export.estimate(rev, dest, profile="pen_drive", disk_usage=fake_usage(10**9))
    banlek = export.estimate(rev, dest, profile="banlek", disk_usage=fake_usage(10**9))
    assert pen["photos"] == 3 and pen["bytes_free"] == 10**9 and pen["fits"] is True
    assert pen["bytes_estimated"] > banlek["bytes_estimated"] > 0


def test_estimate_counts_only_what_is_still_missing(tmp_path):
    rev, _source, dest = build(tmp_path)
    export.run_export(rev, dest)
    again = export.estimate(rev, dest, profile="pen_drive", disk_usage=fake_usage(10**9))
    assert again["photos"] == 0 and again["bytes_estimated"] == 0


def test_start_refuses_when_it_does_not_fit_without_creating_anything(tmp_path):
    rev, _source, dest = build(tmp_path)
    with pytest.raises(export.ExportError) as caught:
        export.run_export(rev, dest, disk_usage=fake_usage(10))
    assert "espaço" in str(caught.value).lower()
    assert listing(dest) == []
    with closing(sqlite3.connect(tmp_path / "estado" / "revisao.sqlite")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM export_jobs").fetchone()[0] == 0


# ---------------------------------------------------- item 10: queue, pause, cancel, failures


def test_control_is_thread_safe_and_reusable():
    control = export.ExportControl()
    threads = [threading.Thread(target=control.pause), threading.Thread(target=control.cancel)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert control.pause_requested and control.cancel_requested
    control.resume()
    assert not control.pause_requested


def test_cancel_stops_between_photos_and_keeps_valid_exports(tmp_path):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    control = export.ExportControl()
    renders = CountingRender(lambda n: control.cancel() if n == 2 else None)
    with sources_unchanged(source):
        result = export.run_export(rev, dest, control=control, render=renders)
    assert result["state"] == "cancelada"
    assert len(renders.calls) == 2  # the photo in flight finishes, nothing new starts
    assert listing(dest) == ["a.jpg", "b.jpg"]
    assert result["summary"]["exported"] == 2 and result["summary"]["to_export"] == 2
    again = CountingRender()
    final = export.run_export(rev, dest, render=again)  # new run, same settings
    assert final["state"] == "concluida" and len(again.calls) == 2
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]


def test_cancel_before_start_exports_nothing(tmp_path):
    rev, _source, dest = build(tmp_path)
    control = export.ExportControl()
    control.cancel()
    result = export.run_export(rev, dest, control=control)
    assert result["state"] == "cancelada" and listing(dest) == []


def test_pause_then_continue_same_job(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    control = export.ExportControl()
    renders = CountingRender(lambda n: control.pause() if n == 2 else None)
    paused = export.run_export(rev, dest, control=control, render=renders)
    assert paused["state"] == "pausada" and paused["summary"]["exported"] == 2
    control.resume()
    renders2 = CountingRender()
    done = export.run_export(rev, dest, control=control, job_id=paused["job_id"], render=renders2)
    assert done["state"] == "concluida" and done["job_id"] == paused["job_id"]
    assert len(renders2.calls) == 2


def test_disk_full_pauses_removes_only_own_temp_and_resumes(tmp_path, monkeypatch):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    alien = dest / "alheio.part"
    alien.write_bytes(b"x")
    full = {"on": False}
    real_fsync = export.os.fsync

    def fsync(fd):
        if full["on"]:
            raise OSError(errno.ENOSPC, "disco cheio")
        return real_fsync(fd)

    monkeypatch.setattr(export.os, "fsync", fsync)
    renders = CountingRender(lambda n: full.update(on=True) if n == 2 else None)
    with sources_unchanged(source):
        result = export.run_export(rev, dest, render=renders)
    assert result["state"] == "pausada"
    assert "disco cheio" in result["pause_reason"]
    assert listing(dest) == ["a.jpg", "alheio.part"]  # own temp/reservation removed, alien kept
    assert qa_inspect(dest / "a.jpg")["icc_valid"]
    assert result["summary"]["exported"] == 1

    full["on"] = False
    again = CountingRender()
    done = export.run_export(rev, dest, job_id=result["job_id"], render=again)
    assert done["state"] == "concluida" and again.calls == ["b.jpg", "c.jpg"]


def test_destination_removed_pauses_as_unavailable_and_resumes_when_back(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    away = tmp_path / "removido"
    renders = CountingRender(lambda n: dest.rename(away) if n == 2 else None)
    result = export.run_export(rev, dest, render=renders)
    assert result["state"] == "pausada"
    assert "destino indisponível" in result["pause_reason"]
    assert result["summary"]["exported"] == 1 and result["summary"]["failed"] == 0
    away.rename(dest)
    assert listing(dest) == ["a.jpg"]
    done = export.run_export(rev, dest, job_id=result["job_id"])
    assert done["state"] == "concluida" and listing(dest) == ["a.jpg", "b.jpg", "c.jpg"]


@pytest.mark.usefixtures("reservation")
def test_locked_file_on_promotion_retries_a_few_times_then_fails_only_that_photo(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(export, "REPLACE_RETRY_DELAY", 0)
    rev, _source, dest = build(tmp_path)
    real_replace = export.os.replace
    attempts = []

    def locked(src, dst):
        if Path(dst).name == "b.jpg":
            attempts.append(1)
            raise PermissionError(errno.EACCES, "arquivo em uso")
        return real_replace(src, dst)

    monkeypatch.setattr(export.os, "replace", locked)
    result = export.run_export(rev, dest)
    assert 1 < len(attempts) <= 10
    assert result["state"] == "concluida"
    assert result["summary"]["exported"] == 2 and result["summary"]["failed"] == 1
    item = items_by_name(rev, result["job_id"])["b.jpg"]
    assert item["state"] == "falha" and item["reason"]
    assert listing(dest) == ["a.jpg", "c.jpg"]  # our reservation and temp are gone


def test_unreadable_source_fails_that_photo_and_queue_continues(tmp_path):
    rev, _source, dest = build(tmp_path)

    def render(path, kind, controls):
        if Path(path).name == "a.jpg":
            raise ValueError("fonte ilegivel")
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=render)
    assert result["state"] == "concluida"
    assert result["summary"]["failed"] == 1 and result["summary"]["exported"] == 2
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and item["reason"]
    assert str(tmp_path) not in item["reason"]
    assert listing(dest) == ["b.jpg", "c.jpg"]


# ----------------------------------------------------------------------- item 11: summary


def test_summary_reconciles_exclusive_counts_in_portuguese(tmp_path):
    source = tmp_path / "origem"
    for i, name in enumerate(("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg")):
        write_source(source / name, shift=i * 5)
    (source / "quebrada.jpg").write_bytes(b"nao e jpeg")
    rev = session.create_session(tmp_path / "estado" / "r.sqlite", source, detector=NoFaces())
    photos = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}
    rev.set_left_out(photos["e.jpg"], True)
    dest = tmp_path / "destino"
    dest.mkdir()
    control = export.ExportControl()
    renders = CountingRender(lambda n: control.cancel() if n == 2 else None)
    result = export.run_export(rev, dest, control=control, render=renders)
    summary = result["summary"]
    assert summary["total"] == 6
    assert (summary["exported"], summary["to_export"], summary["pending"], summary["failed"]) == (
        2,
        2,
        1,
        1,
    )
    assert summary["exported"] + summary["to_export"] + summary["pending"] + summary["failed"] == 6
    assert summary["text"] == (
        "2 de 6 fotos exportadas; 2 ainda a gravar; 1 deixada de fora; 1 com falha."
    )
    assert summary == export.summarize(rev, result["job_id"])

    done = export.run_export(rev, dest)["summary"]
    assert (done["exported"], done["to_export"], done["pending"], done["failed"]) == (4, 0, 1, 1)


def test_summary_without_any_job_counts_everything_as_not_exported(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    summary = export.summarize(rev)
    assert (summary["exported"], summary["pending"], summary["failed"]) == (0, 0, 0)
    assert summary["to_export"] == summary["total"] == 3


# ------------------------------------------------------------------------ item 13: sources


def test_full_flows_never_change_source_hashes_or_mtimes(tmp_path):
    rev, source, dest = build(tmp_path)
    mtimes = {p.name: p.stat().st_mtime_ns for p in source.iterdir()}
    with sources_unchanged(source):
        export.run_export(rev, dest)
        export.run_export(rev, dest, color_space="adobe_rgb", profile="banlek")
        export.run_export(rev, dest)
    assert {p.name: p.stat().st_mtime_ns for p in source.iterdir()} == mtimes


# ------------------------------------------------------ green-phase additions (coordinator)


def test_accented_creator_and_copyright_round_trip_in_exif_and_iptc_declaring_utf8(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    creator, notice = "Fotógrafa João Ação", "© 2026 Fotógrafa João Ação"
    export.run_export(rev, dest, creator=creator, copyright=notice)
    assert iptc_of(dest / "a.jpg") == {(2, 80): creator, (2, 116): notice}
    assert iptc_charset(dest / "a.jpg") == b"\x1b%G"
    main = exif_of(dest / "a.jpg")[0]
    assert main[315] == "Fotografa Joao Acao"  # EXIF is ASCII: transliterated, no mojibake
    assert main[33432] == "(c) 2026 Fotografa Joao Acao"
    assert qa_inspect(dest / "a.jpg")["icc_valid"] is True


def test_subsampling_444_for_pen_drive_and_encoder_default_for_banlek(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = tmp_path / "banlek"
    other.mkdir()
    export.run_export(rev, dest, profile="pen_drive")
    export.run_export(rev, other, profile="banlek")
    with Image.open(dest / "a.jpg") as pen, Image.open(other / "a.jpg") as banlek:
        assert JpegImagePlugin.get_sampling(pen) == 0
        assert JpegImagePlugin.get_sampling(banlek) == 2


def test_missing_destination_creates_only_the_last_level(tmp_path):
    rev, _source, _ = build(tmp_path, names=("a.jpg",))
    target = tmp_path / "saida"
    result = export.run_export(rev, target)
    assert result["state"] == "concluida" and (target / "a.jpg").exists()
    deep = tmp_path / "novo" / "nivel2" / "saida"
    with pytest.raises(export.ExportError) as caught:
        export.run_export(rev, deep)
    assert "pen drive" in str(caught.value) and str(tmp_path) not in str(caught.value)
    assert not (tmp_path / "novo").exists()
    with pytest.raises(export.ExportError):
        export.estimate(rev, deep, disk_usage=fake_usage(10**9))


def test_destination_is_not_created_when_space_check_or_safety_fail(tmp_path):
    rev, source, _ = build(tmp_path, names=("a.jpg",))
    target = tmp_path / "nao_criar"
    with pytest.raises(export.ExportError):
        export.run_export(rev, target, disk_usage=fake_usage(10))
    assert not target.exists()
    with pytest.raises(export.ExportError):
        export.run_export(rev, source / "interno")
    assert not (source / "interno").exists()


def test_destination_that_is_a_regular_file_is_refused(tmp_path):
    rev, _source, _ = build(tmp_path, names=("a.jpg",))
    target = tmp_path / "arquivo.txt"
    target.write_bytes(b"conteudo")
    with pytest.raises(export.ExportError) as caught:
        export.run_export(rev, target)
    assert "destino" in str(caught.value).lower()
    assert target.read_bytes() == b"conteudo"


def test_validate_output_handles_images_above_photoqa_limit(tmp_path):
    big = tmp_path / "grande.jpg"
    width, height = 5200, 5000  # 26 MP > photoqa limit of 25 MP
    icc = export.srgb_profile()
    Image.new("RGB", (width, height), (90, 120, 150)).save(big, "JPEG", icc_profile=icc)
    assert width * height > 25_000_000
    with pytest.raises(Exception):  # noqa: B017 - documents why photoqa alone is not enough
        qa_inspect(big)
    export.validate_output(big, (width, height))
    with pytest.raises(export.ExportError):
        export.validate_output(big, (width + 1, height))
    truncated = tmp_path / "cortada.jpg"
    truncated.write_bytes(big.read_bytes()[:3000])
    with pytest.raises(export.ExportError):
        export.validate_output(truncated, (width, height))
    no_icc = tmp_path / "sem_icc.jpg"
    Image.new("RGB", (40, 30)).save(no_icc, "JPEG")
    with pytest.raises(export.ExportError):
        export.validate_output(no_icc, (40, 30))


def test_outputs_are_validated_before_they_get_the_final_name(tmp_path, monkeypatch):
    seen = []
    real = export.validate_output

    def spy(path, *args, **kwargs):
        seen.append(Path(path).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(export, "validate_output", spy)
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest)
    assert len(seen) == 1 and TEMP_PATTERN.match(seen[0])


def test_concurrent_start_is_refused_and_first_run_stays_consistent(tmp_path):
    rev, _source, dest = build(tmp_path)
    started, release = threading.Event(), threading.Event()
    outcome = {}

    def slow(path, kind, controls):
        started.set()
        assert release.wait(30)
        return export.render_linear(path, kind, controls)

    worker = threading.Thread(
        target=lambda: outcome.update(result=export.run_export(rev, dest, render=slow))
    )
    worker.start()
    assert started.wait(30)
    with pytest.raises(export.ExportError) as caught:
        export.run_export(rev, dest)
    assert str(caught.value) == export.BUSY_MESSAGE
    release.set()
    worker.join(60)
    assert outcome["result"]["state"] == "concluida"
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg"]
    with closing(sqlite3.connect(tmp_path / "estado" / "revisao.sqlite")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM export_jobs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM export_items").fetchone()[0] == 3
    # the guard is released afterwards
    assert export.run_export(rev, dest)["state"] == "concluida"


def test_only_one_rendered_photo_is_alive_at_a_time(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    refs, alive_at_call = [], []

    def render(path, kind, controls):
        gc.collect()
        alive_at_call.append(sum(1 for r in refs if r() is not None))
        array = export.render_linear(path, kind, controls)
        refs.append(weakref.ref(array))
        return array

    export.run_export(rev, dest, render=render)
    assert alive_at_call == [0, 0, 0, 0]


@pytest.mark.usefixtures("reservation")
def test_no_message_reason_or_pause_reason_leaks_paths_or_user_name(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "REPLACE_RETRY_DELAY", 0)
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    (dest / "a.jpg").write_bytes(b"alheio")
    real_replace = export.os.replace

    def locked(src, dst):
        if Path(dst).name == "b.jpg":
            raise PermissionError(errno.EACCES, f"em uso {dst}")
        return real_replace(src, dst)

    monkeypatch.setattr(export.os, "replace", locked)

    def render(path, kind, controls):
        if Path(path).name == "c.jpg":
            raise OSError(errno.EIO, f"falha em {path}")
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=render)
    with closing(sqlite3.connect(tmp_path / "estado" / "revisao.sqlite")) as conn:
        texts = [r[0] for r in conn.execute("SELECT reason FROM export_items") if r[0]]
        texts += [r[0] for r in conn.execute("SELECT pause_reason FROM export_jobs") if r[0]]
    assert len([t for t in texts]) >= 3
    blob = " ".join(texts) + result["summary"]["text"] + str(result["pause_reason"] or "")
    for forbidden in (str(tmp_path), getpass.getuser(), "NIKON", "Traceback"):
        assert forbidden not in blob
    assert not any("/" in t or "\\" in t for t in texts)


def test_source_changed_after_review_fails_that_photo_without_export(tmp_path):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    write_source(source / "a.jpg", shift=99)  # edited behind our back after the review
    result = export.run_export(rev, dest)
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "mudou" in item["reason"]
    assert listing(dest) == ["b.jpg"]


def test_estimate_falls_back_to_conservative_size_for_unreadable_nef(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    monkeypatch.setattr(
        export,
        "_dimensions",
        lambda path, kind: (_ for _ in ()).throw(OSError("x")),
        raising=False,
    )
    low = export.estimate(rev, dest, profile="pen_drive", disk_usage=fake_usage(10**9))
    assert low["bytes_estimated"] >= 24_000_000  # 24 MP fallback times a per-pixel factor


def test_readback_mismatch_is_discarded_and_never_promoted(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real = export._write_temp

    def corrupt(path, data):
        flipped = bytearray(data)
        flipped[len(flipped) // 2] ^= 0xFF
        real(path, bytes(flipped))

    monkeypatch.setattr(export, "_write_temp", corrupt)
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 2 and listing(dest) == []


@pytest.mark.skipif(sys.platform == "win32", reason="chmod não bloqueia pasta no Windows")
def test_destination_that_cannot_be_created_is_refused_without_paths(tmp_path):
    rev, _source, _dest = build(tmp_path, names=("a.jpg",))
    locked = tmp_path / "somente_leitura"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with pytest.raises(export.ExportError) as caught:
            export.run_export(rev, locked / "saida")
    finally:
        locked.chmod(0o700)
    assert str(tmp_path) not in str(caught.value)


def test_nef_dimensions_come_from_rawpy_sizes_without_decoding(tmp_path, monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes.raw_width, raw.sizes.raw_height = 6000, 4000
    raw.sizes.flip = 0
    monkeypatch.setattr("rawpy.imread", MagicMock(return_value=raw))
    assert export._dimensions(tmp_path / "x.nef", "nef") == (6000, 4000)
    assert export._pixels(tmp_path / "x.nef", "nef") == 24_000_000
    raw.postprocess.assert_not_called()


@pytest.mark.usefixtures("reservation")
def test_generic_oserror_on_promotion_and_check_are_failures_not_pauses(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    monkeypatch.setattr(
        export.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(errno.EINVAL, "x"))
    )
    first = export.run_export(rev, dest)
    assert first["state"] == "concluida" and first["summary"]["failed"] == 1


def test_job_id_must_belong_to_session_and_destination(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = tmp_path / "outro"
    other.mkdir()
    done = export.run_export(rev, dest)
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest, job_id=9999)
    with pytest.raises(export.ExportError):
        export.run_export(rev, other, job_id=done["job_id"])


def test_resuming_with_missing_destination_pauses_without_creating_it(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    done = export.run_export(rev, dest)
    for child in dest.iterdir():
        child.unlink()
    dest.rmdir()
    result = export.run_export(rev, dest, job_id=done["job_id"])
    assert result["state"] == "pausada" and "destino indisponível" in result["pause_reason"]
    assert not dest.exists()


def test_cli_main_in_process_reports_success_and_generic_errors(tmp_path, capsys):
    rev, source, dest = build(tmp_path, names=("a.jpg",))
    db = str(rev.db_path)
    rev.close()
    assert export.main(["--db", db, "--dest", str(dest)]) == 0
    assert json.loads(capsys.readouterr().out)["exported"] == 1
    assert export.main(["--db", db, "--dest", str(source)]) == 1
    assert export.main(["--db", str(tmp_path / "nada.sqlite"), "--dest", str(dest)]) == 1
    err = capsys.readouterr().err
    assert str(tmp_path) not in err and err.strip()
    with pytest.raises(SystemExit) as caught:
        export.main(["--db", db])
    assert caught.value.code == 1


# ============================================================ review findings (independent review)

import os
import time
import unicodedata


def case_insensitive(tmp_path):
    probe = tmp_path / "ProbeCase"
    probe.mkdir()
    return (tmp_path / "pROBEcASE").exists()


def test_a1_case_variant_destination_inside_or_containing_source_is_refused(tmp_path):
    if not case_insensitive(tmp_path):
        pytest.skip("volume sensível a caixa")
    rev, source, dest = build(tmp_path, names=("a.jpg",))
    inside = source.parent / "ORIGEM" / "saida"
    with sources_unchanged(source), pytest.raises(export.ExportError):
        export.run_export(rev, inside)
    assert not (source / "saida").exists()
    containing = Path(str(tmp_path).upper())
    with pytest.raises(export.ExportError):
        export.run_export(rev, containing)
    with pytest.raises(export.ExportError):
        export.estimate(rev, inside, disk_usage=fake_usage(10**9))
    assert listing(dest) == []


def test_a2_crash_between_replace_and_confirmation_is_adopted_on_resume(tmp_path):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real = rev.export_update_item
    state = {"armed": True}

    def boom(item_id, new_state, **kwargs):
        if new_state == "exportada" and state["armed"]:
            state["armed"] = False
            raise Crash
        return real(item_id, new_state, **kwargs)

    rev.export_update_item = boom
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    rev.export_update_item = real
    on_disk = (dest / "a.jpg").read_bytes()
    assert on_disk  # promoted, only the confirmation was lost
    renders = CountingRender()
    with sources_unchanged(source):
        result = export.run_export(rev, dest, render=renders)
    assert renders.calls == ["b.jpg"]  # a.jpg adopted without re-render
    assert result["state"] == "concluida"
    assert result["summary"]["exported"] == 2 and result["summary"]["failed"] == 0
    assert (dest / "a.jpg").read_bytes() == on_disk
    assert listing(dest) == ["a.jpg", "b.jpg"]


@pytest.mark.usefixtures("reservation")
def test_a3_destination_vanishing_between_reservation_and_promotion_resumes_cleanly(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real_replace, real_unlink = export.os.replace, Path.unlink
    gone = {"on": True}

    def replace(src, dst):
        if gone["on"]:
            raise OSError(errno.ENODEV, "drive removido")
        return real_replace(src, dst)

    def unlink(self, *args, **kwargs):
        if gone["on"]:
            raise OSError(errno.ENODEV, "drive removido")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(export.os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    paused = export.run_export(rev, dest)
    assert paused["state"] == "pausada" and "destino indisponível" in paused["pause_reason"]
    gone["on"] = False
    done = export.run_export(rev, dest, job_id=paused["job_id"])
    assert done["state"] == "concluida"
    assert done["summary"]["exported"] == 2 and done["summary"]["failed"] == 0
    assert listing(dest) == ["a.jpg", "b.jpg"]
    assert all(qa_inspect(dest / n)["icc_valid"] for n in ("a.jpg", "b.jpg"))


def test_a3_reservation_marker_is_not_the_reason_field_and_survives_failures(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    (dest / "a.jpg").write_bytes(b"")  # alien empty file, never reserved by us
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 1 and (dest / "a.jpg").exists()
    assert (dest / "a.jpg").stat().st_size == 0
    again = export.run_export(rev, dest)  # still alien, still untouched
    assert again["summary"]["failed"] == 1


def test_a4_left_out_or_recipe_changed_during_the_job_blocks_those_photos(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    ids = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}

    def mutate(call):
        if call == 1:  # while a.jpg renders: its own recipe changes and b.jpg is left out
            rev.apply_individual_controls(ids["a.jpg"], {"exposure_ev": 0.5})
            rev.set_left_out(ids["b.jpg"], True)

    result = export.run_export(rev, dest, render=CountingRender(mutate))
    assert listing(dest) == ["c.jpg"]
    summary = result["summary"]
    assert (summary["exported"], summary["pending"], summary["failed"]) == (1, 1, 0)
    assert summary["total"] == 3 and summary["to_export"] == 1  # a.jpg waits for its new recipe
    assert not leftovers(dest)


def test_a5_second_run_is_refused_by_sqlite_lease_even_without_memory_guard(tmp_path):
    rev, _source, dest = build(tmp_path)
    other = session.load_session(rev.db_path, rev.session_id, detector=NoFaces())
    started, release = threading.Event(), threading.Event()

    def slow(path, kind, controls):
        started.set()
        assert release.wait(30)
        return export.render_linear(path, kind, controls)

    worker = threading.Thread(target=lambda: export.run_export(rev, dest, render=slow))
    worker.start()
    assert started.wait(30)
    export._ACTIVE.clear()  # simulates a different process: no shared memory
    with pytest.raises(export.ExportError) as caught:
        export.run_export(other, dest)
    assert str(caught.value) == export.BUSY_MESSAGE
    release.set()
    worker.join(60)
    assert export.run_export(other, dest)["state"] == "concluida"
    other.close()


def test_a5_expired_lease_is_taken_over_and_released_afterwards(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    assert rev.export_acquire_lease("dono-morto", 300.0)
    with pytest.raises(export.ExportError):
        export.run_export(rev, dest)
    monkeypatch.setattr(export, "LEASE_TTL", 0.01)
    time.sleep(0.05)
    assert export.run_export(rev, dest)["state"] == "concluida"
    with closing(sqlite3.connect(rev.db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM export_leases").fetchone()[0] == 0


@pytest.mark.usefixtures("reservation")
def test_a5_foreign_part_files_are_never_removed_only_registered_temps(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    foreign = dest / ".fotolote-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.part"
    foreign.write_bytes(b"temporario vivo de outro processo")

    def crash(src, dst):
        raise Crash

    monkeypatch.setattr(export.os, "replace", crash)
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.undo()
    mine = [n for n in leftovers(dest) if n != foreign.name]
    assert len(mine) == 1  # the crash left exactly our registered temp
    export.run_export(rev, dest)
    assert foreign.read_bytes() == b"temporario vivo de outro processo"
    assert leftovers(dest) == [foreign.name]


def test_a5_memory_guard_normalizes_the_database_path(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    alias = session.load_session(
        Path(rev.db_path).parent / ".." / Path(rev.db_path).parent.name / Path(rev.db_path).name,
        rev.session_id,
        detector=NoFaces(),
    )
    export._ACTIVE.add(export._guard_key(rev))
    try:
        with pytest.raises(export.ExportError):
            export.run_export(alias, dest)
    finally:
        export._ACTIVE.clear()
        alias.close()


def test_m3_obsolete_outputs_are_counted_and_mentioned_never_deleted(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    first = export.run_export(rev, dest)
    assert first["summary"]["obsolete"] == 0 and "anteriores" not in first["summary"]["text"]
    photo = next(p for p in rev.get_state()["photos"] if p["rel_path"] == "a.jpg")
    rev.apply_individual_controls(photo["id"], {"exposure_ev": 0.5})
    rev.set_approval(photo["id"], "approved")
    result = export.run_export(rev, dest)
    summary = result["summary"]
    assert summary["obsolete"] == 1
    assert (
        "1 foto gravada antes continua na pasta “destino” e não faz mais parte desta gravação"
        in (summary["text"])
    )
    assert summary["exported"] + summary["to_export"] + summary["pending"] + summary["failed"] == 2
    assert len(listing(dest)) == 3


def test_m4_exif_text_is_ascii_without_mojibake_and_iptc_keeps_accents(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, creator="José Ñandú", copyright="© 2026 José Ação")
    main = exif_of(dest / "a.jpg")[0]
    assert main[315] == "Jose Nandu" and main[33432] == "(c) 2026 Jose Acao"
    assert iptc_of(dest / "a.jpg") == {(2, 80): "José Ñandú", (2, 116): "© 2026 José Ação"}


def test_m5_output_names_are_portable_unique_and_never_collide_with_suffixes(tmp_path):
    assert export._safe_stem("CON.jpg") != "CON" and export._safe_stem("con").upper() != "CON"
    for reserved in ("PRN", "aux", "NuL", "COM1", "lpt9"):
        assert export._safe_stem(reserved).upper() != reserved.upper()
    assert export._safe_stem('a<b>c:d"e|f?g*h') == "a_b_c_d_e_f_g_h"
    assert not export._safe_stem("nome. . ").endswith((" ", "."))
    long_name = export._safe_stem("é" * 200)
    assert len(long_name.encode("utf-8")) <= 100 and long_name
    assert export._safe_stem(unicodedata.normalize("NFD", "café")) == "café"


def test_m5_nfc_and_case_collisions_get_distinct_names(tmp_path):
    nfc, nfd = "caf\u00e9", unicodedata.normalize("NFD", "caf\u00e9")
    rev, _source, _dest = build(
        tmp_path, names=(f"a/{nfc}.jpg", f"b/{nfd}.jpg", "c/IMG.jpg", "d/img.JPG")
    )
    names = [i["output_name"] for i in export.build_plan(rev)["items"]]
    folded = {unicodedata.normalize("NFC", n).casefold() for n in names}
    assert len(names) == 4 and len(folded) == 4


def test_m5_revision_suffix_never_collides_with_another_photos_name(tmp_path):
    rev, _source, dest = build(tmp_path, names=("A.jpg", "A_r3.jpg"))
    export.run_export(rev, dest)
    photo = next(p for p in rev.get_state()["photos"] if p["rel_path"] == "A.jpg")
    rev.apply_individual_controls(photo["id"], {"exposure_ev": 0.5})  # new revision id is 3
    rev.set_approval(photo["id"], "approved")
    result = export.run_export(rev, dest)
    names = [i["output_name"] for i in export.list_items(rev, result["job_id"])]
    assert len(names) == len({n.casefold() for n in names}) == 3
    assert result["summary"]["failed"] == 0 and len(listing(dest)) == 3


def test_m6_destination_oserror_while_checking_existing_outputs_pauses_as_unavailable(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    export.run_export(rev, dest)

    def broken(path):
        raise OSError(errno.EIO, "drive saindo")

    monkeypatch.setattr(export, "_sha256_file", broken)
    result = export.run_export(rev, dest)
    assert result["state"] == "pausada" and "destino indisponível" in result["pause_reason"]
    assert result["summary"]["failed"] == 0


def test_m6_missing_source_unexpected_error_reservation_and_cleanup_failures(tmp_path, monkeypatch):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    (source / "a.jpg").rename(tmp_path / "guardada.jpg")  # source vanished
    real_digest = export.digest

    def digest(path):
        if Path(path).name == "b.jpg":
            raise RuntimeError("falha interna")
        return real_digest(path)

    monkeypatch.setattr(export, "digest", digest)
    result = export.run_export(rev, dest)
    items = items_by_name(rev, result["job_id"])
    assert "não foi encontrada" in items["a.jpg"]["reason"]
    assert "erro inesperado" in items["b.jpg"]["reason"]
    assert (
        "RuntimeError" in items["b.jpg"]["reason"] and str(tmp_path) not in items["b.jpg"]["reason"]
    )
    assert items["c.jpg"]["state"] == "exportada"
    (tmp_path / "guardada.jpg").rename(source / "a.jpg")


@pytest.mark.usefixtures("reservation")
def test_m6_reservation_oserror_is_failure_or_pause_depending_on_cause(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real_open = export.os.open
    mode = {"errno": errno.EINVAL}

    def open_(path, flags, *args, **kwargs):
        if not Path(path).name.startswith(".fotolote-") and flags & os.O_EXCL:
            raise OSError(mode["errno"], "x")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(export.os, "open", open_)
    failed = export.run_export(rev, dest)
    assert failed["summary"]["failed"] == 2 and listing(dest) == []
    mode["errno"] = errno.ENODEV
    paused = export.run_export(rev, dest, job_id=failed["job_id"])
    assert paused["state"] == "pausada"
    monkeypatch.undo()
    assert export.run_export(rev, dest, job_id=failed["job_id"])["summary"]["exported"] == 2


def test_m6_validation_oserror_on_readback_and_temp_cleanup_failure(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_unlink = Path.unlink

    def validate(path, size):
        raise OSError(errno.EINVAL, "x")

    def unlink(self, *args, **kwargs):
        if self.name.endswith(".part"):
            raise OSError(errno.EIO, "x")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(export, "validate_output", validate)
    monkeypatch.setattr(Path, "unlink", unlink)
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 1  # generic failure, run did not crash
    assert len(leftovers(dest)) == 1  # cleanup failed quietly, registered for the next run
    monkeypatch.undo()
    again = export.run_export(rev, dest, job_id=result["job_id"])
    assert again["summary"]["exported"] == 1 and leftovers(dest) == []


def test_m6_indeterminate_free_space_is_a_clear_refusal(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))

    def broken(path):
        raise OSError(errno.EIO, "x")

    with pytest.raises(export.ExportError) as caught:
        export.estimate(rev, dest, disk_usage=broken)
    assert str(tmp_path) not in str(caught.value)


def test_b1_new_run_after_cancel_reuses_what_was_exported(tmp_path):
    """Documented: a run without job_id for the same destination/options resumes that job."""
    assert "sem `job_id`" in export.run_export.__doc__ or "without" in export.run_export.__doc__
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    control = export.ExportControl()
    first = export.run_export(
        rev,
        dest,
        control=control,
        render=CountingRender(lambda n: control.cancel() if n == 1 else None),
    )
    assert first["state"] == "cancelada"
    renders = CountingRender()
    second = export.run_export(rev, dest, render=renders)
    assert second["job_id"] == first["job_id"] and renders.calls == ["b.jpg", "c.jpg"]
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg"]


def test_b3_export_srgb_profile_is_v2_matrix_trc_and_matches_lcms_srgb(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest)
    with Image.open(dest / "a.jpg") as image:
        icc = image.info["icc_profile"]
    assert icc[8] == 2 and "sRGB" in icc_description(dest / "a.jpg")
    assert icc == export.srgb_profile() and icc != SRGB.tobytes()
    assert qa_inspect(dest / "a.jpg")["icc_valid"] is True

    mine = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    ramp = np.repeat(np.arange(256, dtype=np.uint8)[None, :, None], 3, axis=2)
    colors = np.array(
        [[[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 255], [0, 0, 0], [128, 64, 200]]],
        dtype=np.uint8,
    )
    for pixels in (ramp, colors):
        image = Image.fromarray(pixels, "RGB")
        out = ImageCms.profileToProfile(
            image,
            mine,
            SRGB,
            outputMode="RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        )
        assert np.abs(np.asarray(out, int) - pixels.astype(int)).max() <= 1


def test_m2_and_pause_reason_never_expose_paths_for_new_failure_kinds(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    result = export.run_export(rev, dest)
    blob = json.dumps(result, ensure_ascii=False)
    assert str(tmp_path) not in blob


# ============================================================ second review

import math


def lease_row(rev):
    with closing(sqlite3.connect(rev.db_path)) as conn:
        return conn.execute("SELECT owner, renewed_at FROM export_leases").fetchone()


def test_h1_heartbeat_keeps_the_lease_alive_during_a_render_slower_than_the_ttl(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(export, "LEASE_TTL", 0.3)
    monkeypatch.setattr(export, "HEARTBEAT_INTERVAL", 0.05)
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = session.load_session(rev.db_path, rev.session_id, detector=NoFaces())
    seen = {}

    def slow(path, kind, controls):
        time.sleep(0.9)
        seen["taken"] = other.export_acquire_lease("intruso", 0.3)
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=slow)
    assert seen["taken"] is False and result["state"] == "concluida"
    assert lease_row(rev) is None  # released, heartbeat stopped


def test_h1_lost_lease_found_by_the_heartbeat_pauses_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "LEASE_TTL", 0.3)
    monkeypatch.setattr(export, "HEARTBEAT_INTERVAL", 0.05)
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))

    def steal(path, kind, controls):
        with closing(sqlite3.connect(rev.db_path)) as conn:
            conn.execute("DELETE FROM export_leases")
            conn.commit()
        time.sleep(0.4)
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=steal)
    assert result["state"] == "pausada" and result["pause_reason"] == export.PAUSE_LEASE
    assert "b.jpg" not in listing(dest)


def test_h2_busy_wait_seconds_reports_time_until_the_lease_expires(tmp_path):
    rev, _source, _dest = build(tmp_path, names=("a.jpg",))
    assert export.busy_wait_seconds(rev) == 0
    assert rev.export_acquire_lease("outro", export.LEASE_TTL)
    wait = export.busy_wait_seconds(rev)
    assert isinstance(wait, int) and 1 <= wait <= math.ceil(export.LEASE_TTL)
    rev.export_release_lease("outro")
    assert export.busy_wait_seconds(rev) == 0


def test_h3_lease_stamped_in_the_future_counts_as_expired(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    with closing(sqlite3.connect(rev.db_path)) as conn:
        conn.execute(
            "INSERT INTO export_leases VALUES (?, 'relogio-errado', ?)",
            (rev.session_id, time.time() + 3600),
        )
        conn.commit()
    assert export.busy_wait_seconds(rev) == 0
    assert export.run_export(rev, dest)["state"] == "concluida"


def test_h4_same_destination_spelled_differently_finds_the_same_job_and_files(tmp_path):
    if not case_insensitive(tmp_path):
        pytest.skip("volume sensível a caixa")
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    first = export.run_export(rev, dest)
    before = {p.name: p.read_bytes() for p in dest.iterdir()}
    renders = CountingRender()
    twisted = dest.parent / dest.name.upper()
    again = export.run_export(rev, twisted, render=renders)
    assert again["job_id"] == first["job_id"] and renders.calls == []
    assert again["summary"]["exported"] == 3 and again["summary"]["failed"] == 0
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == before
    tilde = export.estimate(rev, twisted, disk_usage=fake_usage(10**9))
    assert tilde["photos"] == 0


def test_h4_tilde_destination_is_expanded(tmp_path, monkeypatch):
    rev, _source, _dest = build(tmp_path, names=("a.jpg",))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # what expanduser reads on Windows
    result = export.run_export(rev, "~/saida_til")
    assert result["state"] == "concluida" and (tmp_path / "saida_til" / "a.jpg").exists()


def test_h5_missing_source_folder_has_its_own_message(tmp_path):
    rev, source, dest = build(tmp_path, names=("a.jpg",))
    source.rename(tmp_path / "origem_desconectada")
    for call in (
        lambda: export.estimate(rev, dest, disk_usage=fake_usage(10**9)),
        lambda: export.run_export(rev, dest),
    ):
        with pytest.raises(export.ExportError) as caught:
            call()
        assert "pasta das fotos originais não foi encontrada" in str(caught.value)
        assert "Destino inválido" not in str(caught.value) and str(tmp_path) not in str(
            caught.value
        )


@pytest.mark.parametrize("bad", ["x\x00y", "x\ny", "x\x1fy", "x\x7fy"])
def test_h6_destination_with_control_characters_is_refused_before_any_effect(tmp_path, bad):
    rev, _source, _dest = build(tmp_path, names=("a.jpg",))
    target = str(tmp_path / ("pasta" + bad))
    with pytest.raises(export.ExportError):
        export.estimate(rev, target, disk_usage=fake_usage(10**9))
    with pytest.raises(export.ExportError):
        export.run_export(rev, target)
    assert rev.export_latest_job() is None


@pytest.mark.usefixtures("reservation")
def test_h7_empty_reservation_with_recorded_identity_is_recovered(tmp_path, monkeypatch):
    rev, source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real_replace = export.os.replace

    def crash(src, dst):
        raise Crash  # dies after the exclusive reservation AND its identity were recorded

    monkeypatch.setattr(export.os, "replace", crash)
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.setattr(export.os, "replace", real_replace)
    assert (dest / "a.jpg").stat().st_size == 0 and len(leftovers(dest)) == 1
    with sources_unchanged(source):
        result = export.run_export(rev, dest)
    assert result["summary"]["exported"] == 2 and result["summary"]["failed"] == 0
    assert qa_inspect(dest / "a.jpg")["icc_valid"] and leftovers(dest) == []


def test_h7_preexisting_empty_foreign_file_is_checked_before_marking_and_never_touched(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    (dest / "a.jpg").write_bytes(b"")
    result = export.run_export(rev, dest)
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "está vazio nesta pasta" in item["reason"]
    assert (dest / "a.jpg").stat().st_size == 0 and leftovers(dest) == []
    with closing(sqlite3.connect(rev.db_path)) as conn:
        assert conn.execute("SELECT reservation_state FROM export_items").fetchone()[0] is None


@pytest.mark.usefixtures("reservation")
def test_h8_eio_and_windows_device_errors_pause_as_destination_unavailable(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_replace = export.os.replace
    for make in (
        lambda: OSError(errno.EIO, "x"),
        lambda: _winerror(21),
        lambda: _winerror(1117),
    ):

        def replace(src, dst, make=make):
            raise make()

        monkeypatch.setattr(export.os, "replace", replace)
        result = export.run_export(rev, dest)
        assert result["state"] == "pausada" and "destino indisponível" in result["pause_reason"]
        assert result["summary"]["failed"] == 0
    monkeypatch.setattr(export.os, "replace", real_replace)
    assert export.run_export(rev, dest)["state"] == "concluida"


def _winerror(code):
    exc = OSError(errno.EINVAL, "x")
    exc.winerror = code
    return exc


def test_h9_very_long_final_path_fails_clearly_without_trying_to_write(tmp_path):
    rev, _source, _dest = build(tmp_path, names=("a.jpg",))
    long_dest = tmp_path / ("d" * 100) / ("e" * 100) / ("f" * 60)
    long_dest.mkdir(parents=True)
    result = export.run_export(rev, long_dest)
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "nome ou pasta longos demais" in item["reason"]
    assert listing(long_dest) == []


def test_h10_pixel_dimensions_are_cached_per_source_hash(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    real = export._dimensions
    opened = []

    def counting(path, kind):
        opened.append(Path(path).name)
        return real(path, kind)

    monkeypatch.setattr(export, "_dimensions", counting)
    export.estimate(rev, dest, disk_usage=fake_usage(10**9))
    export.estimate(rev, dest, disk_usage=fake_usage(10**9))
    export.estimate(rev, dest, disk_usage=fake_usage(10**9))
    assert sorted(opened) == ["a.jpg", "b.jpg"]
    assert len(export._DIM_CACHE) <= export.DIM_CACHE_LIMIT == 5000


def test_h12_summary_text_uses_correct_singular_and_plural(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    before = export.summarize(rev)["text"]
    assert before == ("0 de 1 foto exportada; 1 ainda a gravar; 0 deixadas de fora; 0 com falha.")
    after = export.run_export(rev, dest)["summary"]["text"]
    assert after == ("1 de 1 foto exportada; 0 ainda a gravar; 0 deixadas de fora; 0 com falha.")
    photo = rev.get_state()["photos"][0]
    rev.set_left_out(photo["id"], True)
    assert "1 deixada de fora" in export.summarize(rev)["text"]


# ============================================================ third review


def _crash_at_exclusive_create(monkeypatch, name):
    real_open = export.os.open

    def evil(path, flags, *args, **kwargs):
        if str(path).endswith(name) and flags & os.O_EXCL:
            raise Crash
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(export.os, "open", evil)
    return real_open


@pytest.mark.usefixtures("reservation")
def test_r3_m1_marker_without_identity_never_authorises_replacing_a_foreign_empty_file(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_open = _crash_at_exclusive_create(monkeypatch, "a.jpg")
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.setattr(export.os, "open", real_open)
    (dest / "a.jpg").write_bytes(b"")  # a third party creates an empty file afterwards
    before = (dest / "a.jpg").stat().st_mtime_ns
    result = export.run_export(rev, dest)
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "está vazio nesta pasta" in item["reason"]
    assert (dest / "a.jpg").stat().st_size == 0 and (dest / "a.jpg").stat().st_mtime_ns == before


def test_r3_m1_identity_ignores_device_and_falls_back_to_mtime_and_ctime_when_inode_is_zero():
    def stat_like(**kw):
        base = {"st_dev": 7, "st_ino": 99, "st_mtime_ns": 123, "st_ctime_ns": 456, "st_size": 0}
        return SimpleNamespace(**{**base, **kw})

    assert export._ident(stat_like()) == export._ident(stat_like(st_dev=8))  # remount-proof
    assert export._ident(stat_like()) != export._ident(stat_like(st_ino=100))
    assert export._ident(stat_like()) != export._ident(stat_like(st_mtime_ns=124))
    fat = stat_like(st_ino=0)
    assert export._ident(fat) != export._ident(stat_like())
    assert export._ident(fat) == export._ident(stat_like(st_ino=0, st_dev=9))
    assert export._ident(fat) != export._ident(stat_like(st_ino=0, st_ctime_ns=457))


@pytest.mark.usefixtures("reservation")
def test_r4_changed_device_number_after_remount_still_recovers_our_reservation(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_replace = export.os.replace
    monkeypatch.setattr(export.os, "replace", lambda *a: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.setattr(export.os, "replace", real_replace)
    real_lstat = Path.lstat

    def remounted(self):
        info = real_lstat(self)
        if self.name != "a.jpg":
            return info
        fields = {n: getattr(info, n) for n in dir(info) if n.startswith("st_")}
        return SimpleNamespace(**{**fields, "st_dev": info.st_dev + 1})

    monkeypatch.setattr(Path, "lstat", remounted)
    result = export.run_export(rev, dest)
    monkeypatch.undo()
    assert result["summary"]["exported"] == 1 and result["summary"]["failed"] == 0
    assert qa_inspect(dest / "a.jpg")["icc_valid"] and leftovers(dest) == []


@pytest.mark.usefixtures("reservation")
def test_r4_old_format_identity_is_not_recognised_and_file_is_kept(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    monkeypatch.setattr(export.os, "replace", lambda *a: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.undo()
    with closing(sqlite3.connect(rev.db_path)) as conn:
        conn.execute("UPDATE export_items SET reservation_ident = '1:2:3'")
        conn.commit()
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 1 and (dest / "a.jpg").stat().st_size == 0


@pytest.mark.usefixtures("reservation")
def test_r4_foreign_empty_file_recreated_during_render_keeps_its_identity(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_replace = export.os.replace
    monkeypatch.setattr(export.os, "replace", lambda *a: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.setattr(export.os, "replace", real_replace)
    seen = {}

    def render(path, kind, controls):
        (dest / "a.jpg").unlink()
        time.sleep(0.01)
        (dest / "a.jpg").write_bytes(b"")
        info = (dest / "a.jpg").stat()
        seen["id"] = (info.st_ino, info.st_mtime_ns)
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=render)
    info = (dest / "a.jpg").stat()
    assert (info.st_ino, info.st_mtime_ns) == seen["id"] and info.st_size == 0
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "já existe" in item["reason"]
    assert "Apague ou renomeie" in export.REASON_EXISTS


@pytest.mark.usefixtures("reservation")
def test_r3_m2_content_written_into_our_empty_reservation_before_promotion_is_kept(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real_replace = export.os.replace
    monkeypatch.setattr(export.os, "replace", lambda *a: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    monkeypatch.setattr(export.os, "replace", real_replace)

    def render(path, kind, controls):
        (dest / "a.jpg").write_bytes(b"CONTEUDO ALHEIO IMPORTANTE")
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, render=render)
    item = items_by_name(rev, result["job_id"])["a.jpg"]
    assert item["state"] == "falha" and "já existe" in item["reason"]
    assert (dest / "a.jpg").read_bytes() == b"CONTEUDO ALHEIO IMPORTANTE"
    assert leftovers(dest) == []


@pytest.mark.usefixtures("reservation")
def test_r3_m2_new_reservation_swapped_before_promotion_is_not_overwritten(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real = rev.export_set_reservation

    def swap(item_id, marker, *args, **kwargs):
        out = real(item_id, marker, *args, **kwargs)
        if marker == export.RESERVED:
            (dest / "a.jpg").unlink()
            (dest / "a.jpg").write_bytes(b"outro dono")
        return out

    rev.export_set_reservation = swap
    result = export.run_export(rev, dest)
    assert (dest / "a.jpg").read_bytes() == b"outro dono"
    assert result["summary"]["failed"] == 1 and leftovers(dest) == []


def test_r3_b1_reservation_removal_requires_matching_identity_and_zero_bytes(tmp_path):
    ours = tmp_path / "ours"
    ours.write_bytes(b"")
    ident = export._ident(ours.lstat())
    assert export._remove_own_reservation(ours, "99:99:99") is True and ours.exists()
    ours.write_bytes(b"conteudo")
    assert export._remove_own_reservation(ours, export._ident(ours.lstat())) is True
    assert ours.read_bytes() == b"conteudo"
    ours.write_bytes(b"")
    assert export._remove_own_reservation(ours, export._ident(ours.lstat())) is True
    assert not ours.exists()
    del ident


@pytest.mark.usefixtures("reservation")
def test_r3_b2_failure_updating_job_state_does_not_prevent_releasing_the_lease(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    monkeypatch.setattr(export.os, "replace", lambda *a: (_ for _ in ()).throw(Crash()))
    real = rev.export_set_job_state

    def flaky(job_id, state, reason=None):
        if reason == "exportação interrompida":
            raise RuntimeError("banco indisponível")
        return real(job_id, state, reason)

    rev.export_set_job_state = flaky
    with pytest.raises(Crash):
        export.run_export(rev, dest)
    assert lease_row(rev) is None


def test_r3_b5_dimension_cache_is_thread_safe_and_bounded(monkeypatch):
    monkeypatch.setattr(export, "DIM_CACHE_LIMIT", 50)
    errors = []

    def hammer(offset):
        try:
            for i in range(600):
                export._remember_pixels(f"{offset}-{i}", i + 1)
        except Exception as exc:  # noqa: BLE001 - the list must stay empty
            errors.append(repr(exc))

    threads = [threading.Thread(target=hammer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and len(export._DIM_CACHE) <= 50


def test_r3_b6_really_different_destinations_are_never_merged(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    other = tmp_path / "destino_b"
    other.mkdir()
    first = export.run_export(rev, dest)
    renders = CountingRender()
    second = export.run_export(rev, other, render=renders)
    assert first["job_id"] != second["job_id"]
    assert sorted(renders.calls) == ["a.jpg", "b.jpg"]
    assert listing(other) == ["a.jpg", "b.jpg"] and listing(dest) == ["a.jpg", "b.jpg"]


def test_r3_b6_production_timing_constants_are_pinned():
    assert export.LEASE_TTL == 45 and export.HEARTBEAT_INTERVAL == 10
    assert export.HEARTBEAT_INTERVAL < export.LEASE_TTL / 3


def test_r3_b6_canonical_destination_is_the_same_through_a_parent_symlink(tmp_path):
    real = tmp_path / "real"
    (real / "destino").mkdir(parents=True)
    link = tmp_path / "atalho"
    link.symlink_to(real, target_is_directory=True)
    assert export._canonical(link / "destino") == export._canonical(real / "destino")
    assert export._canonical(link / "novo") == export._canonical(real / "novo")
    assert export._same_dir(link / "destino", real / "destino")


# ================================================================ F13: perfis prova e impressao


def decode_rgb(path):
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=int)


def changed_fraction(first, second, threshold=12):
    return float((np.abs(first - second).max(axis=-1) > threshold).mean())


def reference_pixels(rev, source_path, max_side=None):
    """Same photo through the same colour path, without any mark."""
    controls = export.build_plan(rev)["items"][0]["controls"]
    linear = export.render_linear(source_path, "jpeg", controls)
    image, _icc = export._to_image(linear, "srgb")
    if max_side and max(image.size) > max_side:
        image = export._fit_long_side(image, max_side)
    return np.asarray(image, dtype=int)


def test_f13_profiles_prova_and_impressao_exist_and_old_ones_are_unchanged():
    assert set(export.PROFILES) == {"pen_drive", "banlek", "prova", "impressao"}
    prova, printing = export.PROFILES["prova"], export.PROFILES["impressao"]
    assert prova["label"] == "Prova com marca" and prova["watermark"] is True
    assert prova["quality"] == 80 and prova["max_side"] == 1600
    assert printing["label"] == "Impressão" and printing["watermark"] is False
    assert printing["quality"] == 95 and not printing.get("max_side")
    assert export.PROFILES["pen_drive"]["quality"] == 95
    assert export.PROFILES["banlek"]["quality"] == 90
    assert not export.PROFILES["pen_drive"].get("max_side")


def test_f13_prova_never_shares_an_item_key_with_a_clean_profile():
    keys = {
        profile: export.item_key("ab" * 32, 1, export.ENGINE_VERSION, profile, "srgb", None, None)
        for profile in export.PROFILES
    }
    assert len(set(keys.values())) == 4


def test_f13_prova_is_reduced_to_1600_horizontal_and_vertical_with_suffix(tmp_path):
    rev, source, dest = build(tmp_path, names=("h.jpg", "v.jpg"))
    write_source(source / "h.jpg", size=(2000, 1500))
    write_source(source / "v.jpg", size=(1500, 2000))
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "outra.sqlite", source, detector=NoFaces())
    approve_all(rev)
    with sources_unchanged(source):
        result = export.run_export(rev, dest, profile="prova")
    assert result["state"] == "concluida"
    assert listing(dest) == ["h-prova.jpg", "v-prova.jpg"]
    assert qa_inspect(dest / "h-prova.jpg")["width"] == 1600
    assert qa_inspect(dest / "h-prova.jpg")["height"] == 1200
    assert qa_inspect(dest / "v-prova.jpg")["width"] == 1200
    assert qa_inspect(dest / "v-prova.jpg")["height"] == 1600


def test_f13_prova_small_photo_is_not_enlarged(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, profile="prova")
    assert (
        qa_inspect(dest / "a-prova.jpg")["width"],
        qa_inspect(dest / "a-prova.jpg")["height"],
    ) == (
        120,
        90,
    )


def test_f13_prova_keeps_icc_capture_date_and_has_no_gps(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, profile="prova", creator="Maria Autora", copyright="(c) Maria")
    out = dest / "a-prova.jpg"
    assert qa_inspect(out)["icc_valid"] is True
    assert "sRGB" in icc_description(out)
    main, sub, gps = exif_of(out)
    assert sub.get(36867) == "2026:06:15 18:00:00"
    assert gps == {} and 34853 not in main
    assert b"MAKERNOTE" not in out.read_bytes()


def test_f13_prova_name_keeps_accents(tmp_path):
    rev, _source, dest = build(tmp_path, names=("café.jpg",))
    export.run_export(rev, dest, profile="prova")
    assert listing(dest) == ["café-prova.jpg"]


def test_f13_prova_with_adobe_rgb_is_a_simple_refusal(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    with pytest.raises(export.ExportError, match="sRGB"):
        export.run_export(rev, dest, profile="prova", color_space="adobe_rgb")
    assert listing(dest) == []


def test_f13_watermark_is_visible_on_light_and_dark_backgrounds():
    for value in (245, 10):
        flat = Image.new("RGB", (1600, 1067), (value, value, value))
        marked = export._watermark(flat, "Maria")
        diff = changed_fraction(np.asarray(flat, dtype=int), np.asarray(marked, dtype=int), 20)
        assert 0.01 < diff < 0.6, (value, diff)
    plain = export._watermark(Image.new("RGB", (400, 300), (128, 128, 128)), None)
    assert plain.size == (400, 300)


def test_f13_watermark_never_breaks_on_accents_in_the_creator_name():
    image = Image.new("RGB", (800, 600), (120, 120, 120))
    assert export._watermark(image, "José Ça").size == (800, 600)


def test_f13_only_prova_carries_the_mark(tmp_path):
    rev, source, _dest = build(tmp_path, names=("a.jpg",))
    write_source(source / "a.jpg", size=(1800, 1200))
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "b.sqlite", source, detector=NoFaces())
    approve_all(rev)
    outs = {}
    for profile in ("prova", "pen_drive", "banlek", "impressao"):
        folder = tmp_path / f"saida_{profile}"
        folder.mkdir()
        assert export.run_export(rev, folder, profile=profile, creator="Maria")["state"] == (
            "concluida"
        )
        outs[profile] = next(folder.iterdir())
    plain_small = reference_pixels(rev, source / "a.jpg", 1600)
    marked = decode_rgb(outs["prova"])
    assert marked.shape == plain_small.shape
    assert changed_fraction(marked, plain_small) > 0.02
    plain_full = reference_pixels(rev, source / "a.jpg")
    for profile in ("pen_drive", "banlek", "impressao"):
        pixels = decode_rgb(outs[profile])
        assert pixels.shape == plain_full.shape
        assert changed_fraction(pixels, plain_full) < 0.005, profile
    assert "-prova" not in outs["pen_drive"].name


def test_f13_impressao_is_full_size_and_accepts_adobe_rgb(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = tmp_path / "adobe"
    other.mkdir()
    export.run_export(rev, dest, profile="impressao")
    export.run_export(rev, other, profile="impressao", color_space="adobe_rgb")
    assert (qa_inspect(dest / "a.jpg")["width"], qa_inspect(dest / "a.jpg")["height"]) == (120, 90)
    assert "Adobe RGB" in icc_description(other / "a.jpg")
    assert "sRGB" in icc_description(dest / "a.jpg")


def test_f13_prova_refuses_a_folder_that_already_received_a_clean_delivery(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, profile="pen_drive")
    before = listing(dest)
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export(rev, dest, profile="prova")
    assert listing(dest) == before


def test_f13_clean_delivery_refuses_a_folder_that_holds_a_prova(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, dest, profile="prova")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export(rev, dest, profile="banlek")
    assert listing(dest) == ["a-prova.jpg"]
    # the same prova can still be repeated in the same folder
    assert export.run_export(rev, dest, profile="prova")["state"] == "concluida"


# ================================================================ F13: uma passagem, vários destinos


def folders(tmp_path, count):
    out = []
    for index in range(count):
        folder = tmp_path / f"saida{index}"
        folder.mkdir()
        out.append(folder)
    return out


def lines_for(dests, profiles=("pen_drive", "banlek", "prova", "impressao"), spaces=None):
    spaces = spaces or {}
    return [
        {"dest": d, "profile": p, "color_space": spaces.get(p, "srgb")}
        for d, p in zip(dests, profiles, strict=False)
    ]


def encode_counter(monkeypatch):
    calls = []
    real = export.encode_jpeg

    def spy(linear, profile, *args):
        calls.append(profile)
        return real(linear, profile, *args)

    monkeypatch.setattr(export, "encode_jpeg", spy)
    return calls


def test_f13_multi_two_destinations_complete_with_valid_files(tmp_path):
    rev, source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    pen, banlek = folders(tmp_path, 2)
    with sources_unchanged(source):
        result = export.run_export_multi(rev, lines_for([pen, banlek]))
    assert result["state"] == "concluida"
    assert [d["profile"] for d in result["destinos"]] == ["pen_drive", "banlek"]
    for entry, folder in zip(result["destinos"], (pen, banlek), strict=True):
        assert entry["state"] == "concluida" and entry["pause_reason"] is None
        assert entry["summary"]["exported"] == 3 and entry["summary"]["failed"] == 0
        assert Path(entry["dest"]) == folder.resolve() or Path(entry["dest"]).samefile(folder)
        assert listing(folder) == ["a.jpg", "b.jpg", "c.jpg"]
        for name in listing(folder):
            assert qa_inspect(folder / name)["icc_valid"] is True
    assert result["destinos"][0]["job_id"] != result["destinos"][1]["job_id"]
    assert (pen / "a.jpg").stat().st_size > (banlek / "a.jpg").stat().st_size


def test_f13_multi_renders_each_photo_once_not_once_per_destination(tmp_path, monkeypatch):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    dests = folders(tmp_path, 3)
    renders = CountingRender()
    encodes = encode_counter(monkeypatch)
    result = export.run_export_multi(
        rev, lines_for(dests, ("pen_drive", "banlek", "impressao")), render=renders
    )
    assert result["state"] == "concluida"
    assert sorted(renders.calls) == ["a.jpg", "b.jpg", "c.jpg"]
    assert len(encodes) == 9


def test_f13_multi_three_destinations_with_prova_in_its_own_folder(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek, prova = folders(tmp_path, 3)
    result = export.run_export_multi(
        rev, lines_for([pen, banlek, prova], ("pen_drive", "banlek", "prova")), creator="Maria"
    )
    assert result["state"] == "concluida"
    assert listing(pen) == ["a.jpg", "b.jpg"] and listing(banlek) == ["a.jpg", "b.jpg"]
    assert listing(prova) == ["a-prova.jpg", "b-prova.jpg"]


def test_f13_multi_one_destination_with_disk_full_pauses_alone_and_resume_finishes_it(
    tmp_path, monkeypatch
):
    rev, source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    pen, banlek = folders(tmp_path, 2)
    state = {"full": True}
    real = export._write_temp

    def write_temp(path, data):
        if (
            state["full"]
            and Path(path).parent == banlek.resolve()
            and "b.jpg" in state.get("armed", "")
        ):
            raise OSError(errno.ENOSPC, "disco cheio")
        return real(path, data)

    monkeypatch.setattr(export, "_write_temp", write_temp)
    renders = CountingRender(lambda n: state.update(armed="b.jpg") if n == 2 else None)
    with sources_unchanged(source):
        first = export.run_export_multi(rev, lines_for([pen, banlek]), render=renders)
    assert first["state"] == "pausada"
    by_profile = {d["profile"]: d for d in first["destinos"]}
    assert by_profile["pen_drive"]["state"] == "concluida"
    assert by_profile["banlek"]["state"] == "pausada"
    assert "disco cheio" in by_profile["banlek"]["pause_reason"]
    assert listing(pen) == ["a.jpg", "b.jpg", "c.jpg"]
    assert listing(banlek) == ["a.jpg"]

    state["full"] = False
    before = {n: (sha256_of(pen / n), (pen / n).stat().st_mtime_ns) for n in listing(pen)}
    done_a = {n: sha256_of(banlek / n) for n in listing(banlek)}
    encodes = encode_counter(monkeypatch)
    renders2 = CountingRender()
    second = export.run_export_multi(rev, lines_for([pen, banlek]), render=renders2)
    assert second["state"] == "concluida"
    assert listing(banlek) == ["a.jpg", "b.jpg", "c.jpg"]
    assert encodes == ["banlek", "banlek"]  # only what was missing, only in the broken one
    assert sorted(renders2.calls) == ["b.jpg", "c.jpg"]
    assert {n: (sha256_of(pen / n), (pen / n).stat().st_mtime_ns) for n in listing(pen)} == before
    assert sha256_of(banlek / "a.jpg") == done_a["a.jpg"]
    assert [d["job_id"] for d in second["destinos"]] == [d["job_id"] for d in first["destinos"]]


def test_f13_multi_cancel_in_the_middle_then_resume_only_what_is_missing(tmp_path, monkeypatch):
    rev, source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"))
    pen, banlek = folders(tmp_path, 2)
    control = export.ExportControl()
    renders = CountingRender(lambda n: control.cancel() if n == 2 else None)
    with sources_unchanged(source):
        first = export.run_export_multi(
            rev, lines_for([pen, banlek]), control=control, render=renders
        )
    assert first["state"] == "cancelada"
    assert all(d["state"] == "cancelada" for d in first["destinos"])
    assert listing(pen) == listing(banlek) == ["a.jpg", "b.jpg"]
    hashes = {n: sha256_of(pen / n) for n in listing(pen)}
    encodes = encode_counter(monkeypatch)
    second = export.run_export_multi(rev, lines_for([pen, banlek]))
    assert second["state"] == "concluida"
    assert listing(pen) == listing(banlek) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]
    assert len(encodes) == 4 and all(sha256_of(pen / n) == h for n, h in hashes.items())


def test_f13_multi_user_pause_pauses_every_destination(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    pen, banlek = folders(tmp_path, 2)
    control = export.ExportControl()
    renders = CountingRender(lambda n: control.pause() if n == 1 else None)
    result = export.run_export_multi(rev, lines_for([pen, banlek]), control=control, render=renders)
    assert result["state"] == "pausada"
    assert all(
        d["state"] == "pausada" and "pausada" in d["pause_reason"] for d in result["destinos"]
    )


def test_f13_multi_completed_destination_costs_no_encoding_on_a_repeat(tmp_path, monkeypatch):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    export.run_export_multi(rev, lines_for([pen, banlek]))
    hashes = {p: sha256_of(p) for f in (pen, banlek) for p in f.iterdir()}
    mtimes = {p: p.stat().st_mtime_ns for p in hashes}
    encodes = encode_counter(monkeypatch)
    renders = CountingRender()
    again = export.run_export_multi(rev, lines_for([pen, banlek]), render=renders)
    assert again["state"] == "concluida" and encodes == [] and renders.calls == []
    assert {p: sha256_of(p) for p in hashes} == hashes
    assert {p: p.stat().st_mtime_ns for p in hashes} == mtimes


@pytest.mark.parametrize("count", [0, 5])
def test_f13_multi_refuses_zero_or_more_than_four_lines(tmp_path, count):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    extra = folders(tmp_path, count)
    with pytest.raises(export.ExportError):
        export.run_export_multi(rev, lines_for(extra, ("pen_drive",) * count))
    assert listing(dest) == [] and all(listing(f) == [] for f in extra)


def test_f13_multi_refuses_same_folder_and_nested_folders_before_writing(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    pen, banlek = folders(tmp_path, 2)
    inner = pen / "interna"
    for lines in (
        lines_for([pen, pen], ("pen_drive", "banlek")),
        lines_for([pen, inner], ("pen_drive", "banlek")),
        lines_for([inner, pen], ("pen_drive", "banlek")),
        lines_for([pen, pen / "x"], ("pen_drive", "prova")),
    ):
        with pytest.raises(export.ExportError):
            export.run_export_multi(rev, lines)
    assert listing(pen) == [] and listing(banlek) == []
    with closing(sqlite3.connect(tmp_path / "estado" / "revisao.sqlite")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM export_jobs").fetchone()[0] == 0


def test_f13_multi_refuses_prova_in_a_folder_of_an_earlier_clean_delivery(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    clean, other = folders(tmp_path, 2)
    export.run_export(rev, clean, profile="pen_drive")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export_multi(rev, lines_for([other, clean], ("banlek", "prova")))
    assert listing(other) == [] and listing(clean) == ["a.jpg"]


def test_f13_multi_refuses_clean_delivery_in_a_folder_of_an_earlier_prova(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    prova, other = folders(tmp_path, 2)
    export.run_export(rev, prova, profile="prova")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export_multi(rev, lines_for([other, prova], ("banlek", "impressao")))
    assert listing(other) == [] and listing(prova) == ["a-prova.jpg"]


def test_f13_multi_refuses_a_line_inside_the_source_folder_without_creating_anything(tmp_path):
    rev, source, _unused = build(tmp_path, names=("a.jpg",))
    (pen,) = folders(tmp_path, 1)
    with sources_unchanged(source), pytest.raises(export.ExportError):
        export.run_export_multi(rev, lines_for([pen, source / "dentro"], ("pen_drive", "banlek")))
    assert listing(pen) == [] and not (source / "dentro").exists()


def test_f13_multi_refuses_adobe_prova_and_unknown_profile_and_dict_shape(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    pen, banlek = folders(tmp_path, 2)
    bad = [
        [
            {"dest": pen, "profile": "pen_drive"},
            {"dest": banlek, "profile": "prova", "color_space": "adobe_rgb"},
        ],
        [{"dest": pen, "profile": "inexistente"}],
        ["nao-e-dict"],
        [{"profile": "pen_drive"}],
    ]
    for lines in bad:
        with pytest.raises(export.ExportError):
            export.run_export_multi(rev, lines)
    assert listing(pen) == [] and listing(banlek) == []


def test_f13_multi_approval_removed_mid_pass_reaches_no_destination(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    ids = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}
    pen, banlek = folders(tmp_path, 2)
    renders = CountingRender(lambda n: rev.set_approval(ids["c.jpg"], "review") if n == 1 else None)
    result = export.run_export_multi(rev, lines_for([pen, banlek]), render=renders)
    assert result["state"] == "concluida"
    assert listing(pen) == listing(banlek) == ["a.jpg", "b.jpg"]
    assert all(
        d["summary"]["to_export"] == 0 and d["summary"]["pending"] == 1 for d in result["destinos"]
    )


def test_f13_multi_foreign_file_in_one_destination_is_kept_and_others_still_get_the_photo(
    tmp_path,
):
    rev, source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    (pen / "a.jpg").write_bytes(b"arquivo alheio")
    with sources_unchanged(source):
        result = export.run_export_multi(rev, lines_for([pen, banlek]))
    assert (pen / "a.jpg").read_bytes() == b"arquivo alheio"
    assert listing(banlek) == ["a.jpg", "b.jpg"]
    by_profile = {d["profile"]: d for d in result["destinos"]}
    assert by_profile["pen_drive"]["summary"]["failed"] == 1
    assert by_profile["pen_drive"]["summary"]["exported"] == 1
    assert by_profile["banlek"]["summary"]["exported"] == 2
    assert not leftovers(pen) and not leftovers(banlek)


def test_f13_multi_destination_gone_at_start_pauses_only_that_one(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    export.run_export_multi(rev, lines_for([pen, banlek]))
    away = tmp_path / "removido"
    banlek.rename(away)
    result = export.run_export_multi(rev, lines_for([pen, banlek]))
    by_profile = {d["profile"]: d for d in result["destinos"]}
    assert by_profile["pen_drive"]["state"] == "concluida"
    assert by_profile["banlek"]["state"] == "pausada"
    assert "destino indisponível" in by_profile["banlek"]["pause_reason"]
    assert result["state"] == "pausada" and not banlek.exists()


def test_f13_multi_refuses_when_one_destination_has_no_room_before_writing(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    pen, banlek = folders(tmp_path, 2)
    tiny = SimpleNamespace(free=10, total=10, used=0)
    with pytest.raises(export.ExportError, match="espaço"):
        export.run_export_multi(rev, lines_for([pen, banlek]), disk_usage=lambda _p: tiny)
    assert listing(pen) == [] and listing(banlek) == []


def test_f13_multi_same_volume_destinations_share_the_free_space(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    single = export.estimate(rev, pen, disk_usage=lambda _p: SimpleNamespace(free=10**9))
    # room for one destination, not for two on the same volume
    room = SimpleNamespace(free=int(single["bytes_estimated"] * 1.5))
    with pytest.raises(export.ExportError, match="espaço"):
        export.run_export_multi(rev, lines_for([pen, banlek]), disk_usage=lambda _p: room)
    assert listing(pen) == [] and listing(banlek) == []


def test_f13_multi_unexpected_interruption_leaves_every_job_resumable(tmp_path, monkeypatch):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)

    def boom(*_a, **_k):
        raise RuntimeError("falha interna")

    monkeypatch.setattr(export, "_process_photo", boom)
    with pytest.raises(RuntimeError):
        export.run_export_multi(rev, lines_for([pen, banlek]))
    monkeypatch.undo()
    jobs = rev.export_all_jobs()
    assert [j["state"] for j in jobs] == ["pausada", "pausada"]
    assert rev.export_lease_info() is None
    assert export.run_export_multi(rev, lines_for([pen, banlek]))["state"] == "concluida"


def test_f13_multi_second_pass_while_active_is_refused(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    pen, banlek = folders(tmp_path, 2)
    export._ACTIVE.add(export._guard_key(rev))
    try:
        with pytest.raises(export.ExportError, match="em andamento"):
            export.run_export_multi(rev, lines_for([pen, banlek]))
    finally:
        export._ACTIVE.clear()
    assert listing(pen) == []


def test_f13_multi_batch_bookkeeping_orders_the_last_pass(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    pen, banlek, other = folders(tmp_path, 3)
    first = export.run_export_multi(rev, lines_for([banlek, pen]))
    batch = rev.export_batch_jobs()
    assert [j["id"] for j in batch] == [d["job_id"] for d in first["destinos"]]
    export.run_export(rev, other, profile="impressao")
    assert [j["destination"] for j in rev.export_batch_jobs()] == [str(other.resolve())]
    export.run_export_multi(rev, lines_for([pen, banlek]))
    assert [j["profile"] for j in rev.export_batch_jobs()] == ["pen_drive", "banlek"]


def test_f13_legacy_database_without_batch_columns_is_upgraded_on_open(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    db = tmp_path / "estado" / "revisao.sqlite"
    sid = rev.session_id
    rev.close()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("ALTER TABLE export_jobs DROP COLUMN batch_id")
        conn.execute("ALTER TABLE export_jobs DROP COLUMN batch_pos")
        conn.commit()
    with session.load_session(db, sid, detector=NoFaces()) as again:
        assert again.export_batch_jobs() == []
        dest = tmp_path / "novo"
        dest.mkdir()
        assert export.run_export(again, dest)["state"] == "concluida"
        assert len(again.export_batch_jobs()) == 1


# ================================================================ F13: estimativa com várias linhas


def test_f13_estimate_multi_per_destination_and_totals(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    pen, banlek = folders(tmp_path, 2)
    big = lambda _p: SimpleNamespace(free=10**10)
    result = export.estimate_multi(rev, lines_for([pen, banlek]), disk_usage=big)
    assert result["photos"] == 3 and result["fits"] is True
    first, second = result["destinos"]
    assert first["profile"] == "pen_drive" and second["profile"] == "banlek"
    assert first["photos"] == second["photos"] == 3
    assert first["bytes_estimated"] > second["bytes_estimated"] > 0
    assert result["bytes_estimated"] == first["bytes_estimated"] + second["bytes_estimated"]
    assert first["bytes_free"] == 10**10 and first["error"] is None
    single = export.estimate(rev, pen, disk_usage=big)
    assert single["bytes_estimated"] == first["bytes_estimated"]


def test_f13_estimate_multi_prova_estimates_less_than_full_size(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg",), size=(3000, 2000))
    pen, prova = folders(tmp_path, 2)
    big = lambda _p: SimpleNamespace(free=10**10)
    result = export.estimate_multi(
        rev, lines_for([pen, prova], ("pen_drive", "prova")), disk_usage=big
    )
    assert result["destinos"][1]["bytes_estimated"] < result["destinos"][0]["bytes_estimated"]


def test_f13_estimate_multi_same_volume_shares_free_space_and_separate_volumes_do_not(
    tmp_path, monkeypatch
):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    one = export.estimate(rev, pen, disk_usage=lambda _p: SimpleNamespace(free=10**10))
    room = SimpleNamespace(free=int(one["bytes_estimated"] * 1.5))
    shared = export.estimate_multi(rev, lines_for([pen, banlek]), disk_usage=lambda _p: room)
    assert shared["fits"] is False
    assert [d["fits"] for d in shared["destinos"]] == [False, False]
    monkeypatch.setattr(export, "_volume_key", lambda p: str(p))  # pretend: different volumes
    apart = export.estimate_multi(rev, lines_for([pen, banlek]), disk_usage=lambda _p: room)
    assert apart["fits"] is True and [d["fits"] for d in apart["destinos"]] == [True, True]


def test_f13_estimate_multi_skips_what_is_already_delivered(tmp_path):
    rev, _source, _unused = build(tmp_path, names=("a.jpg", "b.jpg"))
    pen, banlek = folders(tmp_path, 2)
    export.run_export(rev, pen, profile="pen_drive")
    big = lambda _p: SimpleNamespace(free=10**10)
    result = export.estimate_multi(rev, lines_for([pen, banlek]), disk_usage=big)
    assert [d["photos"] for d in result["destinos"]] == [0, 2]
    assert result["photos"] == 2


def test_f13_estimate_multi_reports_a_bad_line_on_its_row_and_mixing_as_a_refusal(tmp_path):
    rev, source, _unused = build(tmp_path, names=("a.jpg",))
    pen, _banlek = folders(tmp_path, 2)
    big = lambda _p: SimpleNamespace(free=10**10)
    result = export.estimate_multi(
        rev, lines_for([pen, source / "dentro"], ("pen_drive", "banlek")), disk_usage=big
    )
    assert result["destinos"][0]["error"] is None
    assert result["destinos"][1]["error"] and str(tmp_path) not in result["destinos"][1]["error"]
    assert result["fits"] is False and result["error"] == result["destinos"][1]["error"]
    with pytest.raises(export.ExportError, match="pasta"):
        export.estimate_multi(rev, lines_for([pen, pen], ("pen_drive", "banlek")), disk_usage=big)
    with pytest.raises(export.ExportError):
        export.estimate_multi(rev, [], disk_usage=big)


def test_f13_multi_refuses_folders_that_differ_only_by_case_or_unicode_form(tmp_path):
    """Review finding: not-yet-existing folders compared as text let prova and clean files mix."""
    import unicodedata

    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    root = tmp_path / "entregas"
    root.mkdir()
    composed = unicodedata.normalize("NFC", "Saída")
    decomposed = unicodedata.normalize("NFD", "Saída")
    for first, second in ((root / "Saida", root / "saida"), (root / composed, root / decomposed)):
        with pytest.raises(export.ExportError, match="pasta separada"):
            export.run_export_multi(rev, lines_for([first, second], ("pen_drive", "prova")))
        with pytest.raises(export.ExportError):
            export.run_export_multi(rev, lines_for([first, second], ("pen_drive", "banlek")))
    assert listing(root) == []


def test_f13_refuses_prova_nested_with_an_earlier_clean_delivery_both_ways(tmp_path):
    """Review finding: against earlier jobs only the identical folder was refused."""
    rev, _source, _unused = build(tmp_path, names=("a.jpg",))
    clean, prova = folders(tmp_path, 2)
    export.run_export(rev, clean, profile="pen_drive")
    export.run_export(rev, prova, profile="prova")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export(rev, clean / "provas", profile="prova")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export_multi(rev, lines_for([prova / "cheias"], ("impressao",)))
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export(rev, clean.parent / clean.name.upper(), profile="prova")
    assert listing(clean) == ["a.jpg"] and listing(prova) == ["a-prova.jpg"]


def test_f13_prova_is_refused_in_a_clean_folder_of_another_session(tmp_path):
    """Browser finding: reopening the folder makes a new session, which forgot earlier deliveries."""
    rev, source, clean = build(tmp_path, names=("a.jpg",))
    export.run_export(rev, clean, profile="pen_drive")
    again = session.create_session(
        tmp_path / "estado" / "revisao.sqlite", source, detector=NoFaces()
    )
    approve_all(again)
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export(again, clean, profile="prova")
    with pytest.raises(export.ExportError, match="pasta separada"):
        export.run_export_multi(again, lines_for([clean / "dentro"], ("prova",)))
    assert listing(clean) == ["a.jpg"]


# ------------------------------------------------------------------ F07 geometry in export


def _geo(rotate=0.0, crop=None, origem="manual"):
    return {"rotate_deg": rotate, "crop": crop, "origem": origem}


def test_render_linear_without_geometry_is_exactly_the_old_path(tmp_path):
    from fotolote import develop

    path = tmp_path / "x.jpg"
    write_source(path, size=(300, 200))
    controls = {**tone.neutral(), "exposure_ev": 0.4, "shadows": 0.2}
    old = tone.apply(develop.load_linear(path, "jpeg", 300), controls)
    assert np.array_equal(export.render_linear(path, "jpeg", controls), old)
    neutral_geo = {**controls, "geometry": None}
    assert np.array_equal(export.render_linear(path, "jpeg", neutral_geo), old)


def test_render_linear_with_geometry_turns_then_crops_before_tone(tmp_path):
    from fotolote import develop, geometry

    path = tmp_path / "x.jpg"
    write_source(path, size=(300, 200))
    geo = _geo(2.0, [0.1, 0.1, 0.9, 0.9])
    controls = {**tone.neutral(), "exposure_ev": 0.3, "geometry": geo}
    linear = develop.load_linear(path, "jpeg", 300)
    expected = tone.apply(geometry.apply(linear, geo), controls)
    out = export.render_linear(path, "jpeg", controls)
    assert out.shape == expected.shape and out.shape[1] < 300
    assert np.array_equal(out, expected)


def test_render_linear_with_geometry_on_a_portrait(tmp_path):
    path = tmp_path / "p.jpg"
    write_source(path, size=(200, 300))
    out = export.render_linear(path, "jpeg", {**tone.neutral(), "geometry": _geo(3.0)})
    assert out.shape[0] > out.shape[1] and out.shape[0] < 300 and out.min() >= 0.0


def test_export_with_geometry_has_crop_size_icc_valid_and_resumes_without_rewriting(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"), approve=False)
    first = next(p["id"] for p in rev.get_state()["photos"] if p["filename"] == "a.jpg")
    rev.apply_individual_controls(first, {"geometry": _geo(0.0, [0.0, 0.0, 0.5, 1.0])})
    approve_all(rev)
    counting = CountingRender()
    result = export.run_export(rev, dest, render=counting)
    assert result["state"] == "concluida"
    a, b = qa_inspect(dest / "a.jpg"), qa_inspect(dest / "b.jpg")
    assert (a["width"], a["height"]) == (60, 90) and (b["width"], b["height"]) == (120, 90)
    assert icc_description(dest / "a.jpg").startswith("sRGB")
    export.run_export(rev, dest, render=counting)
    assert counting.calls == ["a.jpg", "b.jpg"]  # nothing was rewritten the second time


def test_export_with_a_turn_gives_the_cropped_size_in_adobe_rgb(tmp_path):
    from fotolote import geometry

    rev, _source, dest = build(tmp_path, names=("a.jpg",), approve=False, size=(300, 200))
    pid = rev.get_state()["photos"][0]["id"]
    rev.apply_individual_controls(pid, {"geometry": _geo(2.0)})
    approve_all(rev)
    export.run_export(rev, dest, color_space="adobe_rgb")
    crop = geometry.fit_crop(300, 200, 2.0, None)
    with Image.open(dest / "a.jpg") as image:
        assert image.size == (
            round(crop[2] * 300) - round(crop[0] * 300),
            round(crop[3] * 200) - round(crop[1] * 200),
        )
    assert "Adobe" in icc_description(dest / "a.jpg")


def test_export_without_geometry_writes_the_same_bytes_as_the_old_path(tmp_path):
    from fotolote import develop

    rev, source, dest = build(tmp_path, names=("a.jpg",), approve=False, size=(300, 200))
    pid = rev.get_state()["photos"][0]["id"]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.2})
    approve_all(rev)
    export.run_export(rev, dest)
    controls = next(p for p in rev.get_state()["photos"])["controls"]
    assert "geometry" not in controls
    linear = tone.apply(develop.load_linear(source / "a.jpg", "jpeg", 300), controls)
    capture = next(p for p in rev.get_state()["photos"])["capture"]
    data, _ = export.encode_jpeg(linear, "pen_drive", "srgb", capture, None, None)
    assert (dest / "a.jpg").read_bytes() == data


def test_prova_profile_reduces_after_the_crop(tmp_path, monkeypatch):
    monkeypatch.setitem(export.PROFILES, "prova", {**export.PROFILES["prova"], "max_side": 100})
    rev, _source, dest = build(tmp_path, names=("a.jpg",), approve=False, size=(300, 200))
    pid = rev.get_state()["photos"][0]["id"]
    rev.apply_individual_controls(pid, {"geometry": _geo(0.0, [0.0, 0.0, 0.5, 1.0])})
    approve_all(rev)
    export.run_export(rev, dest, profile="prova")
    with Image.open(dest / "a-prova.jpg") as image:
        assert image.size == (75, 100)  # 150x200 crop, then 100 long side


def test_estimate_uses_the_crop_size(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "_dimensions", lambda path, kind: (6000, 4000))
    item = {"sha256": "h1", "rel_path": "a.jpg", "kind": "jpeg", "controls": tone.neutral()}
    cropped = {
        **item,
        "sha256": "h2",
        "controls": {**tone.neutral(), "geometry": _geo(0.0, [0.0, 0.0, 0.5, 0.5])},
    }
    plain = export._estimate_bytes([item], tmp_path, "pen_drive")
    small = export._estimate_bytes([cropped], tmp_path, "pen_drive")
    assert small < plain * 0.5
    turned = {**item, "sha256": "h3", "controls": {**tone.neutral(), "geometry": _geo(5.0)}}
    assert export._estimate_bytes([turned], tmp_path, "pen_drive") < plain


def test_f26_photos_left_out_after_recording_are_named_and_never_deleted(tmp_path):
    names = tuple(f"f{i}.jpg" for i in range(8))
    rev, _source, dest = build(tmp_path, names=names, approve=False)
    export.run_export(rev, dest)
    ids = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}
    quiet = export.summarize(rev)
    assert quiet["obsolete"] == 0 and quiet["left_behind"] == []
    assert "continua" not in quiet["text"] and "continuam" not in quiet["text"]
    rev.set_left_out(ids["f0.jpg"], True)
    one = export.summarize(rev)
    assert one["obsolete"] == 1 and one["left_behind"] == ["f0.jpg"]
    assert (
        "1 foto gravada antes continua na pasta “destino” e não faz mais parte desta gravação: f0.jpg."
        in (one["text"])
    )
    for name in names[1:7]:
        rev.set_left_out(ids[name], True)
    many = export.summarize(rev)
    assert many["obsolete"] == 7 and len(many["left_behind"]) == 5
    assert "7 fotos gravadas antes continuam na pasta “destino”" in many["text"]
    assert many["text"].endswith("e mais 2.")
    assert len(listing(dest)) == 8  # nothing was deleted
    rev.set_left_out(ids["f0.jpg"], False)  # recorded again: no longer left behind
    assert export.summarize(rev)["obsolete"] == 6
