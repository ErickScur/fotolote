"""F53 synthetic tests: where the automatic edit misses, step by step."""

import functools
import hashlib
import io
import json
import struct

import numpy as np
import pytest
from PIL import Image, ImageCms

from photoqa import engine, ladder, pairing
from photoqa.__main__ import main
from photoqa.reference_intake import ReferenceStore

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
MATRIX = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
WHITE = np.array([0.95047, 1.0, 1.08883])
STEPS = ("E1", "E2", "E3", "E4", "E5", "E6")


def jpeg(linear, exif=None):
    linear = np.clip(linear, 0, 1)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    out = io.BytesIO()
    Image.fromarray(np.rint(srgb * 255).astype(np.uint8)).save(
        out, "JPEG", quality=95, subsampling=0, icc_profile=SRGB, exif=exif or b""
    )
    return out.getvalue()


def scene(seed=1, noise=0):
    """Blocky coloured linear scene with fine grain."""
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(0.03, 0.4, (12, 16, 3)).repeat(24, 0).repeat(24, 1)
    grain = rng.normal(0, 0.03, (288, 384, 1))
    linear = coarse * (1 + grain)
    if noise:
        linear = linear * (1 + np.random.default_rng(noise).normal(0, 0.03, (288, 384, 1)))
    return np.clip(linear, 0, 1)


def edited(linear, change):
    """The scene with `change` applied to its Lab planes."""
    lab = pairing._lab(linear.astype(np.float32)).astype(np.float64)
    light, a, b = change(lab[..., 0], lab[..., 1], lab[..., 2])
    fy = (light + 16) / 116
    f = np.stack([fy + a / 500, fy, fy - b / 200], axis=-1)
    xyz = np.where(f**3 > 0.008856, f**3, (f - 16 / 116) / 7.787) * WHITE
    return xyz @ np.linalg.inv(MATRIX).T


def neutral():
    return engine.neutral_controls()


def coarse_search(patch):
    """One coarse step and no second start: several times faster, same pictures and masks."""
    patch.setattr(ladder, "FACTORS", (0.5, 0.1))
    patch.setattr(ladder, "BENDS", ())
    patch.setattr(ladder, "ENDS", ())


@functools.cache  # tests that look at the same pair share one climb
def climbed(before, after, controls, full):
    with pytest.MonkeyPatch.context() as patch:
        if not full:
            coarse_search(patch)
        pair = ladder.prepare(before, "JPEG", after, json.loads(controls))
        return ladder.climb(pair)


def steps_of(before, after, controls=None, *, full=False):
    """`full` keeps the real search, for what is said about how far it reaches."""
    return climbed(before, after, json.dumps(controls or neutral(), sort_keys=True), full)


def value(found, step, account="mediana"):
    return found["contas"][account]["512"][step]


# ---------------------------------------------------------------- the ladder


def test_exposure_only_final_is_reached_by_the_six_controls():
    found = steps_of(jpeg(scene()), jpeg(scene() * 2**0.6))
    assert value(found, "E1") > 5
    assert value(found, "E2") < 1.2
    assert value(found, "E2", "media_teto") < 1.2


def test_contrast_only_final_needs_the_contrast_step():
    found = automatic_of(*contrasted(-0.8), full=True)
    assert value(found, "E3") < 0.4 * value(found, "E2")
    assert value(found, "E3") < 1


def test_tint_only_final_needs_the_colour_step():
    final = edited(scene(), lambda L, a, b: (L, a + 8, b))
    found = steps_of(jpeg(scene()), jpeg(final))
    assert value(found, "E4") < 0.6 * value(found, "E3")
    assert value(found, "E4") < 1.5
    assert found["contas"]["mediana"]["sozinhos"]["matiz"] < 1.5
    assert found["contas"]["mediana"]["sozinhos"]["contraste"] > 4


def test_local_patch_is_region_and_global_noise_is_not():
    patched = scene()
    patched[:172, :154] *= 1.9
    local = steps_of(jpeg(scene()), jpeg(patched))
    gain = value(local, "E5", "media_teto") - value(local, "E6", "media_teto")
    assert gain > 1
    noisy = automatic_of(*EVEN["noise"]())
    for account in ("mediana", "media_teto"):
        assert abs(value(noisy, "E5", account) - value(noisy, "E6", account)) < 0.15


def test_steps_never_go_up_where_decided_and_share_one_mask():
    patched = edited(scene(), lambda L, a, b: (L, a + 4, b * 1.3))
    patched[40:120, 60:140] *= 1.9
    pair = ladder.prepare(jpeg(scene()), "JPEG", jpeg(patched), neutral())
    masks = {name: mask.copy() for name, mask in pair["masks"].items()}
    with pytest.MonkeyPatch.context() as patch:
        coarse_search(patch)
        found = ladder.climb(pair)
    for account in ("mediana", "media_teto"):
        trail = [found["contas"][account]["256"][step] for step in STEPS[:4]]
        assert trail == sorted(trail, reverse=True)
        for before, after in found["contas"][account]["ajuste"]:
            assert after <= before
    for name, mask in pair["masks"].items():
        assert np.array_equal(mask, masks[name])
    assert masks["mediana"].sum() < masks["media_teto"].sum()


def test_e1_is_the_same_number_as_control_distances():
    before, after = contrasted(-0.8)
    controls = engine.automatic(before, "JPEG")["controles"]
    found = automatic_of(before, after, full=True)
    expected = pairing.control_distances(before, "JPEG", after, {"E1": controls})["E1"]
    assert value(found, "E1") == pytest.approx(expected, abs=1e-3)


# ---------------------------------------------------------------- unchanged contracts (C4)


def test_control_distances_and_automatic_keep_their_numbers():
    def textured(seed, gain=1.0):
        rng = np.random.default_rng(seed)
        coarse = rng.uniform(0.03, 0.35, (12, 16, 1)).repeat(24, 0).repeat(24, 1)
        linear = np.clip(coarse * (1 + rng.normal(0, 0.08, (288, 384, 1))), 0, 1)
        return jpeg(linear.repeat(3, 2) * np.array([1.0, 0.9, 0.8]) * gain)

    before = textured(1)
    auto = engine.automatic(before, "JPEG")["controles"]
    assert auto["exposure_ev"] == pytest.approx(0.4725, abs=0.01)
    assert (auto["shadows"], auto["highlights"]) == (0.2, 0.2)
    recipes = {"A": neutral(), "B": {**neutral(), "exposure_ev": 0.5, "shadows": 0.3}, "C": auto}
    found = pairing.control_distances(before, "JPEG", textured(1, 2**0.5), recipes)
    assert found == pytest.approx({"A": 7.8963, "B": 5.7049, "C": 3.5338}, abs=0.02)


def test_group_automatic_smooths_the_session_and_alone_equals_single():
    exif = Image.Exif()
    exif[34665] = {33434: 0.01, 33437: 2.8, 34855: 800}  # one capture setting for all three
    blobs = [jpeg(scene() * gain, exif) for gain in (0.3, 1.0, 1.0)]
    alone = [engine.automatic(blob, "JPEG")["controles"] for blob in blobs]
    first = [engine.first_edit(blob, "JPEG") for blob in blobs]
    grouped = engine.group_edits(first)
    assert [g["controles"] for g in grouped] != alone
    assert engine.group_edits(first[:1])[0]["controles"] == alone[0]


# ---------------------------------------------------------------- compact retouch

WARM = {**engine.neutral_controls(), "exposure_ev": 0.4}


def brighter(linear=None):
    return engine.apply((scene() if linear is None else linear).astype(np.float32), WARM)


def patched_at(top, left, gain):
    """A retouch on 5% of the frame."""
    out = brighter()
    out[top : top + 65, left : left + 85] *= gain
    return out


def automatic_of(before, after, *, full=False):
    return steps_of(before, after, engine.automatic(before, "JPEG")["controles"], full=full)


def contrasted(strength):
    final = edited(
        scene(), lambda L, a, b: (L + strength * (L - 50) * (1 - abs(L - 50) / 50), a, b)
    )
    return jpeg(scene()), jpeg(final)


@pytest.mark.parametrize("gain", [1.9, 0.5])
@pytest.mark.parametrize("place", [(110, 150), (0, 0)], ids=["centre", "corner"])
def test_a_retouch_on_five_percent_of_the_frame_is_a_patch(place, gain):
    assert automatic_of(jpeg(scene()), jpeg(patched_at(*place, gain)))["remendo"] is True


def textured_pair():
    rough = np.clip(scene() * (1 + np.random.default_rng(1).normal(0, 0.3, (288, 384, 1))), 0, 1)
    return jpeg(rough), jpeg(brighter(rough))


def vignetted():
    y, x = np.mgrid[0:288, 0:384]
    radius = ((x - 192) / 192) ** 2 + ((y - 144) / 144) ** 2
    return jpeg(brighter() * (1 - 0.15 * radius / 2)[..., None])


EVEN = {
    "global": lambda: (jpeg(scene()), jpeg(brighter())),
    "noise": lambda: (jpeg(scene()), jpeg(scene(noise=7) * 2**0.4)),
    "texture": textured_pair,
    "vignette": lambda: (jpeg(scene()), vignetted()),
    "one_pixel": lambda: (jpeg(scene()), jpeg(np.roll(brighter(), (1, 1), (0, 1)))),
}


@pytest.mark.parametrize("kind", EVEN)
def test_what_is_spread_over_the_frame_is_not_a_patch(kind):
    assert automatic_of(*EVEN[kind]())["remendo"] is False


# ---------------------------------------------------------------- the search

# E2 and E4 on 512 px reached by the review's long random search (3000 tries, two starts)
LONG_SEARCH = {
    1.0: {"mediana": (2.282, 1.076), "media_teto": (2.733, 1.119)},
    -0.8: {"mediana": (2.31, 0.766), "media_teto": (2.699, 0.675)},
}


@pytest.mark.parametrize("strength", LONG_SEARCH)
def test_descent_comes_close_to_a_long_search(strength):
    found = automatic_of(*contrasted(strength), full=True)
    for account, (two, four) in LONG_SEARCH[strength].items():
        assert value(found, "E2", account) <= two + 0.15
        assert value(found, "E4", account) <= four + 0.15


def test_descent_follows_a_narrow_valley():
    """Two controls that undo one another: one axis at a time only crawls along it."""

    def cost(params):
        first, second = params["shadows"], params["highlights"]
        return 15 * (first - second) ** 2 + (first + second - 2.0) ** 2

    start = {name: 0.0 for name in ladder.CONTROLS} | ladder.EXTRA
    found = ladder._descend(cost, start, ("shadows", "highlights"))
    assert cost(found) < 0.01


def test_what_is_fitted_on_one_half_is_measured_on_the_other():
    count = 4000
    half = np.arange(count) % 2
    u = (np.arange(count) % 63 + 0.5) / 63
    v = (np.arange(count) % 61 + 0.5) / 61
    lab = np.tile(np.array([50.0, 0.0, 0.0]), (count, 1))
    target = lab + np.where(half == 0, 10.0, 0.0)[:, None] * np.array([1.0, 0.0, 0.0])
    places = (u, v, half)
    _, predicted = ladder._crossed(lab, target, places, lab, places, "media_teto", [])
    assert np.allclose(predicted[half == 1, 0], 60, atol=1)  # taught by half 0
    assert np.allclose(predicted[half == 0, 0], 50, atol=1)  # taught by half 1


# ---------------------------------------------------------------- what the finals recorded


def with_xmp(*packets, extended=False):
    head = (
        b"http://ns.adobe.com/xmp/extension/\0" if extended else b"http://ns.adobe.com/xap/1.0/\0"
    )
    blob = jpeg(scene())
    segments = b""
    for packet in packets:
        data = head + packet.encode("utf-8")
        segments += b"\xff\xe1" + struct.pack(">H", len(data) + 2) + data
    return blob[:2] + segments + blob[2:]


def packet(attributes="", body=""):
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
        f"{attributes}>{body}</rdf:Description></rdf:RDF></x:xmpmeta>"
    )


def seq(name, *items):
    rows = "".join(f"<rdf:li>{item}</rdf:li>" for item in items)
    return f"<crs:{name}><rdf:Seq>{rows}</rdf:Seq></crs:{name}>"


def test_recorded_adjustments_from_attributes():
    status, flags, extended = ladder.recorded(
        with_xmp(
            packet(
                'crs:HasCrop="True" crs:CropAngle="-1.5" crs:Contrast2012="+12" '
                'crs:Clarity2012="0" crs:SaturationAdjustmentRed="-5"'
            )
        )
    )
    assert (status, extended) == ("dado", False)
    assert flags == {
        "corte": True,
        "angulo": True,
        "mascaras": False,
        "retoque": False,
        "contraste": True,
        "clareza": False,
        "curva": False,
        "hsl": True,
    }


def test_recorded_adjustments_from_elements():
    body = (
        "<crs:Contrast2012>0</crs:Contrast2012><crs:Clarity2012>+8</crs:Clarity2012>"
        + seq("ToneCurvePV2012", "0, 0", "128, 150", "255, 255")
        + seq("MaskGroupBasedCorrections", "m")
        + seq("RetouchAreas", "r")
    )
    status, flags, _ = ladder.recorded(with_xmp(packet(body=body)))
    assert status == "dado"
    assert [name for name, on in flags.items() if on] == ["mascaras", "retoque", "clareza", "curva"]


def test_recorded_adjustments_absent_and_malicious():
    assert ladder.recorded(jpeg(scene())) == ("sem_dado", None, False)
    other = packet().replace("camera-raw-settings/1.0/", "outro/1.0/")
    assert ladder.recorded(with_xmp(other))[0] == "sem_dado"
    bad = '<!DOCTYPE x [<!ENTITY a "b">]>' + packet('crs:Contrast2012="1"')
    assert ladder.recorded(with_xmp(bad)) == ("recusado", None, False)


def deep(levels):
    return packet(body="<crs:a>" * levels + "</crs:a>" * levels)


@pytest.mark.parametrize(
    "packets",
    [
        ['<?xml version="1.0" encoding="bogus"?>' + packet('crs:Contrast2012="1"')],
        ["<quebrado"],
        [deep(4000)],
        [packet('crs:Contrast2012="1"') + " " * 60000] * 20,
    ],
    ids=["encoding", "broken", "deep", "huge"],
)
def test_unreadable_xmp_is_counted_as_not_read(packets):
    assert ladder.recorded(with_xmp(*packets)) == ("nao_lido", None, False)


@pytest.mark.parametrize(
    "attribute",
    [
        'crs:RawFileName="x.NEF"',
        'crs:AlreadyApplied="True"',
        'crs:HasSettings="False"',
        'crs:Version="15.0"',
    ],
)
def test_a_packet_without_a_develop_setting_is_no_data(attribute):
    assert ladder.recorded(with_xmp(packet(attribute))) == ("sem_dado", None, False)


def with_extended(attributes):
    blob = with_xmp(packet(attributes))
    data = b"http://ns.adobe.com/xmp/extension/\0" + seq("MaskGroupBasedCorrections", "m").encode()
    return blob[:2] + b"\xff\xe1" + struct.pack(">H", len(data) + 2) + data + blob[2:]


def test_with_extended_xmp_what_is_absent_was_not_read():
    status, flags, extended = ladder.recorded(with_extended('crs:Contrast2012="0"'))
    assert (status, extended) == ("dado", True)
    assert flags["contraste"] is False
    assert flags["mascaras"] is None and flags["clareza"] is None
    tally = ladder._tally([(status, flags, extended)])
    assert tally["contraste"] == 0 and tally["mascaras"] is None
    assert tally["campos_nao_lidos"]["mascaras"] == 1
    assert tally["campos_nao_lidos"]["contraste"] == 0
    only = ladder.recorded(with_extended('crs:Version="15.0"'))
    assert only == ("nao_lido", None, True)


# ---------------------------------------------------------------- the command

PERMISSIONS = ["receber", "manter", "inspecionar", "medir", "descartar"]


class World:
    def __init__(self, tmp_path):
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        self.source = tmp_path / "segredo_joao_fontes"
        self.source.mkdir()
        self.store = ReferenceStore(tmp_path / "private_store", self.repo)

    def add(self, eid, pairs, *, particao="desenvolvimento", permissions=PERMISSIONS):
        files = []
        for number, blobs in enumerate(pairs, 1):
            pid = f"p{number:03d}"
            for role, blob in zip(("antes", "depois"), blobs, strict=True):
                name = f"segredo_joao_{eid}_{pid}_{role}.jpg"
                (self.source / name).write_bytes(blob)
                files.append(
                    {
                        "ensaio_id": eid,
                        "pair_id": pid,
                        "role": role,
                        "path": name,
                        "size": len(blob),
                        "sha256": hashlib.sha256(blob).hexdigest(),
                        "format": "JPEG",
                        "width": Image.open(io.BytesIO(blob)).width,
                        "height": Image.open(io.BytesIO(blob)).height,
                        "icc": hashlib.sha256(SRGB).hexdigest(),
                    }
                )
        grant = {
            "ensaio_id": eid,
            "particao": particao,
            "permissions": list(permissions),
            "granted_at": "2026-12-21",
            "external_copy_limit_ack": True,
        }
        self.store.intake(
            {
                "version": 1,
                "correspondencias_confirmadas": True,
                "ensaios": [grant],
                "arquivos": files,
            },
            self.source,
        )

    def contents(self):
        root = self.store.root
        files = [p for p in root.rglob("*") if p.is_file()]
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in files}

    def run(self, capsys, *extra):
        code = main(
            [
                "ladder",
                "--destination",
                str(self.store.root),
                "--repository",
                str(self.repo),
                *extra,
            ]
        )
        out = capsys.readouterr().out
        return code, json.loads(out), out


def test_differences_are_taken_pair_by_pair():
    rows = []
    for first, second in [(2, 1), (5, 1.5), (6, 6)]:
        steps = {step: first if step == "E1" else second for step in STEPS}
        account = {"512": steps, "sozinhos": dict.fromkeys(ladder.EXTRA, second)}
        rows.append(
            {
                "correlacao": 1,
                "remendo": first == 5,
                "contas": {name: account for name in ladder.ACCOUNTS},
            }
        )
    found = ladder._summarize(rows, {name: [] for name in ladder.ACCOUNTS})
    assert found["diferencas"]["P"] == {"media": 1.5, "mediana": 1.0}
    assert found["remendo"] == {"pares": 1, "fracao": pytest.approx(0.3333)}


def pairs_of(count, gain, seed=1):
    small = [scene(seed + i)[::2, ::2] for i in range(count)]
    return [(jpeg(s), jpeg(s * gain * (1 + 0.03 * i))) for i, s in enumerate(small)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    # the command tests are about what gets summarized and refused, not about how far a
    # search goes: one coarse step keeps them quick
    coarse_search(monkeypatch)
    monkeypatch.setattr(ladder, "SMALL", 128)
    return World(tmp_path)


def test_command_summarizes_each_session_with_equal_weight(world, capsys):
    world.add("e001", pairs_of(5, 1.6))
    world.add(
        "e002", [*pairs_of(1, 1.2, 40), (jpeg(scene(60)[::2, ::2]), jpeg(scene(61)[::2, ::2]))]
    )
    held = world.contents()
    code, out, text = world.run(capsys)
    assert world.contents() == held  # read-only
    assert code == 0
    data = out["data"]
    big, small = data["ensaios"]
    assert (big["ensaio_id"], big["pares"], big["medidos"]) == ("e001", 5, 5)
    assert (small["medidos"], sum(small["recusados"].values())) == (1, 1)
    for account in ("mediana", "media_teto"):
        for step in STEPS:
            for how in ("media", "mediana"):
                expected = (
                    big["degraus"][account][step][how] + small["degraus"][account][step][how]
                ) / 2
                assert data["geral"]["degraus"][account][step][how] == pytest.approx(
                    expected, abs=2e-4
                )
    assert data["geral"]["ensaios"] == 2
    assert set(big["diferencas"]) == {"P", "C", "R", "R_sem_pior_alinhamento"}
    p = big["degraus"]["mediana"]["E1"]["media"] - big["degraus"]["mediana"]["E2"]["media"]
    assert big["remendo"] == {"pares": 0, "fracao": 0}
    assert data["geral"]["remendo"] == {"fracao": 0, "ensaios_com_metade_ou_mais": 0}
    assert big["diferencas"]["P"]["media"] == pytest.approx(p, abs=2e-4)
    assert big["atalho"]["mediana"]["pares"] == 2
    assert big["atalho"]["mediana"]["atalho"]["media"] < big["atalho"]["mediana"]["E1"]["media"]
    assert small["atalho"] is None
    assert set(big["subiu_em_512"]["mediana"]) == set(STEPS[1:])
    assert big["gravado"]["sem_dado"] == 5 and big["gravado"]["contraste"] is None
    assert data["motor"] == engine.signature()["assinatura"]
    for secret in ("segredo", "joao", ".jpg", str(world.source.parent), "p001"):
        assert secret not in text
    assert world.run(capsys)[2] == text


def test_command_counts_what_the_finals_recorded(world, capsys):
    final = with_xmp(packet('crs:Contrast2012="5"'))
    small = scene(2)[::2, ::2]
    world.add("e001", [(jpeg(scene()), final), (jpeg(small), jpeg(small * 1.3))])
    _, out, _ = world.run(capsys, "--ensaio", "e001")
    found = out["data"]["ensaios"][0]["gravado"]
    assert (found["com_dado"], found["sem_dado"]) == (1, 1)
    assert (found["contraste"], found["clareza"]) == (1, 0)


def test_command_refuses_reserved_revoked_and_unpermitted(world, capsys):
    world.add("e001", pairs_of(1, 1.5))
    world.add("e002", pairs_of(1, 1.5, 20), particao="reserva_cega")
    world.add("e003", pairs_of(1, 1.5, 30))
    world.add("e004", pairs_of(1, 1.5, 50), permissions=["receber", "manter", "inspecionar"])
    world.store.revoke("e003", "2026-12-22")
    for eid in ("e002", "e003", "e004", "e009"):
        code, out, _ = world.run(capsys, "--ensaio", eid)
        assert (code, out["ok"]) == (2, False)
    code, out, _ = world.run(capsys)
    assert code == 0
    assert [e["ensaio_id"] for e in out["data"]["ensaios"]] == ["e001"]
    assert out["data"]["ensaios_excluidos"] == {
        "reserva_cega": 1,
        "revogado": 1,
        "sem_permissao": 1,
    }


def test_a_revocation_during_the_run_lets_nothing_out(world, capsys, monkeypatch):
    world.add("e001", pairs_of(1, 1.5))
    real = ladder._session

    def revoked_meanwhile(store, eid):
        found = real(store, eid)
        world.store.revoke(eid, "2026-12-22")
        return found

    monkeypatch.setattr(ladder, "_session", revoked_meanwhile)
    code, out, text = world.run(capsys)
    assert (code, out["ok"]) == (2, False)
    assert "e001" not in text


def test_command_needs_an_existing_destination(tmp_path, capsys):
    missing = tmp_path / "nada"
    code = main(["ladder", "--destination", str(missing), "--repository", str(tmp_path / "r")])
    assert code == 2 and not missing.exists()
    assert str(tmp_path) not in capsys.readouterr().out
