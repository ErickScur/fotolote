"""F54: igualar a luz e o calor de uma sequência, foto a foto, só a pedido."""

import numpy as np
import pytest
from PIL import Image
from test_web import call, make_server  # noqa: F401

from fotolote import autoadjust, even, learning, learnstore, session, tone

NO_PLAN = "Confira o alcance antes de igualar."
OLD_PLAN = "Esse alcance não vale mais. Confira de novo antes de igualar."
NEUTRAL_TINT = (1.05, 1.0, 0.92)
STAGE_TINT = (1.6, 0.5, 1.2)


class NoFaces:
    def detect(self, *args, **kwargs):
        return []


def texture(seed):
    rng = np.random.default_rng(seed)
    return np.kron(rng.uniform(0.05, 0.25, (8, 12)), np.ones((8, 8))).astype(np.float32)


def encode(linear):
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return (srgb * 255 + 0.5).astype(np.uint8)


def folder(tmp_path, frames, tint=NEUTRAL_TINT, camera=None, seconds=None, scenes=None):
    """One JPEG per (ev, warmth) frame, one second apart unless `seconds` says otherwise."""
    source = tmp_path / "ensaio"
    source.mkdir()
    for i, (ev, warm) in enumerate(frames):
        base = texture(scenes[i] if scenes else 1)
        gains = np.array(tint) * 2.0 ** np.array([warm / 2, 0.0, -warm / 2])
        rgb = np.clip(base[..., None] * (gains * 2.0**ev).astype(np.float32), 0, 1)
        exif = Image.Exif()
        exif[271], exif[272] = "TESTE", camera[i] if camera else "SINT"
        sub = exif.get_ifd(34665)
        sub.update({34855: 400, 40961: 1})
        at = seconds[i] if seconds else i
        if at is not None:
            sub[36867] = f"2026:08:01 10:{at // 60 % 60:02d}:{at % 60:02d}"
        Image.fromarray(encode(rgb)).save(
            source / f"S_{i:04d}.jpg", "JPEG", quality=95, exif=exif.tobytes()
        )
    return source


@pytest.fixture
def make_review(tmp_path):
    opened = []

    def make(frames, **kwargs):
        rev = session.create_session(
            tmp_path / "db" / "s.sqlite",
            folder(tmp_path, frames, **kwargs),
            detector=NoFaces(),
            sample_seed=7,
        )
        opened.append(rev)
        neutralise(rev)
        return rev

    yield make
    for rev in opened:
        rev.close()


def ids_of(rev):
    photos = rev.get_state()["photos"]
    return [p["id"] for p in sorted(photos, key=lambda p: p["rel_path"])]


def put(rev, source_id, author="teste", **changes):
    with rev._lock, rev._conn:
        number = rev._insert_revision(
            source_id, tone.normalize_controls({**tone.neutral(), **changes}), author
        )
        rev._conn.execute(
            "UPDATE sources SET current_revision_id = ? WHERE id = ?", (number, source_id)
        )


def neutralise(rev):
    """Every test starts from neutral recipes: what is measured is the light in the files."""
    for pid in ids_of(rev):
        put(rev, pid)


def recipes(rev):
    return {p["id"]: p["controls"] for p in rev.get_state()["photos"] if p["readable"]}


def undo_count(rev):
    return rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]


def preview(rev, ids, **kwargs):
    return rev.preview_selection_apply(ids, mode="igualar", **kwargs)


def deltas(before, rev, reach):
    """Exposure change each previewed photo would get (read from the kept plan)."""
    targets = rev._plans[reach["plano"]][0]["targets"]
    return [t["merged"]["exposure_ev"] - before[t["row"]["id"]]["exposure_ev"] for t in targets]


def apply(rev, ids, plan):
    return rev.apply_selection_controls(ids, mode="igualar", plan_token=plan)


def even_out(rev, ids=None):
    ids = ids or ids_of(rev)
    return apply(rev, ids, preview(rev, ids)["plano"])


def shown(rev):
    """(subject level, subject warmth) of every photo as her recipe shows it, in file order."""
    out = []
    by_id = recipes(rev)
    rows = {r["id"]: r for r in rev.stack_inputs()["rows"]}
    source = rev.stack_inputs()["source_dir"]
    for pid in ids_of(rev):
        if pid not in by_id:
            continue
        row = rows[pid]
        thumb = rev._thumb_for(source, row)
        controls = by_id[pid]
        weights, _ = autoadjust.subject_weights(thumb.shape)
        rendered = tone.apply(thumb, {**controls, "denoise": 0.0, "sharpen": 0.0})
        warmth = autoadjust.subject_color(thumb, weights)
        out.append(
            (
                autoadjust.subject_level(rendered, weights),
                warmth + 2 * tone.TEMP_EV * controls["temperature"],
            )
        )
    return out


def spread(values):
    return max(values) - min(values)


def alternating(count, ev, warm):
    return [(ev, warm) if i % 2 else (-ev, -warm) for i in range(count)]


def changed_keys(before, after):
    return {k for pid in before for k in before[pid] if before[pid][k] != after[pid][k]}


@pytest.mark.parametrize(("ev", "warm"), [(0.35, 0.25), (1.0, 0.4)])
def test_flicker_of_light_and_warmth_falls_at_least_by_half(make_review, ev, warm):
    rev = make_review(alternating(8, ev, warm))
    before, start = recipes(rev), shown(rev)
    done = even_out(rev)
    end = shown(rev)
    assert done["modo"] == "igualar" and done["sequencias"] == 1
    assert done["sem_sequencia"] == done["luz_diferente"] == 0
    assert spread([v[0] for v in end]) <= spread([v[0] for v in start]) / 2
    assert spread([v[1] for v in end]) <= spread([v[1] for v in start]) / 2
    assert changed_keys(before, recipes(rev)) <= {
        "exposure_ev",
        "temperature",
        "denoise",
        "sharpen",
    }


def test_an_odd_count_of_strong_flicker_still_falls_by_half(make_review):
    rev = make_review(alternating(7, 1.0, 0.0))
    start = spread([v[0] for v in shown(rev)])
    even_out(rev)
    assert spread([v[0] for v in shown(rev)]) <= start / 2 + 0.02


def test_an_odd_count_of_warmth_flicker_still_falls_by_half(make_review):
    rev = make_review(alternating(7, 0.0, 0.25))
    start = spread([v[1] for v in shown(rev)])
    even_out(rev)
    assert spread([v[1] for v in shown(rev)]) <= start / 2


@pytest.mark.parametrize("value", [0.02, 0.6])
def test_a_person_crossing_the_frame_does_not_make_another_scene(value):
    thumbs = []
    for left in range(0, 96, 12):
        linear = np.repeat(texture(1)[..., None], 3, axis=2).copy()
        linear[20:, left : left + 24] = value
        thumbs.append(linear)
    found = even.targets([even.measure(t, tone.neutral()) for t in thumbs])
    assert all(goal is not None and goal["segment"] == 0 for goal in found)


@pytest.mark.parametrize(
    "frames",
    [
        [(-0.5, 0.0)] * 4 + [(0.5, 0.0)] * 4,
        [(0.0, -0.4)] * 4 + [(0.0, 0.4)] * 4,
        [(-0.6, 0.0), (-0.5, 0.0), (-0.6, 0.0), (0.5, 0.0), (0.6, 0.0), (0.5, 0.0)],
    ],
)
def test_a_sustained_step_stays(make_review, frames):
    rev = make_review(frames)
    start = shown(rev)
    done = even_out(rev)
    end = shown(rev)
    assert done["sequencias"] == 2
    for half in (slice(0, len(frames) // 2), slice(len(frames) // 2, None)):
        for axis in (0, 1):
            was = np.median([v[axis] for v in start[half]])
            assert np.median([v[axis] for v in end[half]]) == pytest.approx(was, abs=0.03)


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_random_noise_does_not_become_a_step(make_review, seed):
    rng = np.random.default_rng(seed)
    rev = make_review([(float(v), 0.0) for v in rng.uniform(-0.3, 0.3, 12)])
    start = spread([v[0] for v in shown(rev)])
    assert even_out(rev)["sequencias"] == 1
    assert spread([v[0] for v in shown(rev)]) <= start / 2


def test_a_light_that_returns_is_not_a_step(make_review):
    rev = make_review([(-0.4, 0.0)] * 3 + [(0.4, 0.0)] * 3 + [(-0.4, 0.0)] * 3)
    assert even_out(rev)["sequencias"] == 1
    assert spread([v[0] for v in shown(rev)]) <= 0.1


def test_a_lone_photo_in_another_light_group_still_enters(make_review):
    rev = make_review(alternating(7, 0.4, 0.0))
    ids = ids_of(rev)
    with rev._lock, rev._conn:
        rev._conn.execute("UPDATE sources SET group_id = 'outro' WHERE id = ?", (ids[3],))
    assert ids[3] in preview(rev, ids)["alvo_ids"]


def test_another_scene_in_the_middle_is_left_alone(make_review):
    rev = make_review(alternating(7, 0.4, 0.0), scenes=[1, 1, 1, 9, 1, 1, 1])
    ids, before = ids_of(rev), recipes(rev)
    done = even_out(rev)
    assert (
        done["luz_diferente"] == 1 and "1 foto com luz ou enquadramento diferente" in done["texto"]
    )
    assert recipes(rev)[ids[3]] == before[ids[3]]


def test_stage_colour_keeps_the_warmth(make_review):
    rev = make_review(alternating(8, 0.35, 0.25), tint=STAGE_TINT)
    before = recipes(rev)
    even_out(rev)
    after = recipes(rev)
    assert [c["temperature"] for c in after.values()] == [c["temperature"] for c in before.values()]
    assert changed_keys(before, after) >= {"exposure_ev"}


def test_own_adjustment_counts_but_stays_and_left_out_is_untouched(make_review):
    rev = make_review([(-0.4, 0.0), (0.4, 0.0), (0.4, 0.0), (-0.4, 0.0), (0.4, 0.0)])
    ids = ids_of(rev)
    with rev._lock, rev._conn:
        rev._conn.execute("UPDATE sources SET is_exception = 1 WHERE id = ?", (ids[1],))
    rev.set_left_out(ids[4], True)
    before = recipes(rev)
    done = even_out(rev)
    after = recipes(rev)
    assert after[ids[1]] == before[ids[1]] and after[ids[4]] == before[ids[4]]
    assert done["excecoes_preservadas"] == 1 and done["fora"] == 1
    # median of the four in delivery (-, +, +, -) is halfway: with the own one, not without it
    assert after[ids[0]]["exposure_ev"] == pytest.approx(0.4, abs=0.05)
    assert after[ids[2]]["exposure_ev"] == pytest.approx(-0.4, abs=0.05)


def test_short_sequences_two_cameras_and_no_time(make_review):
    frames = [(0.4 if i % 2 else -0.4, 0.0) for i in range(6)] + [(1.0, 0.0)] * 4
    rev = make_review(
        frames,
        seconds=[0, 1, 2, 3, 4, 5, 60, 61, None, None],
        camera=["A", "B", "A", "B", "A", "B", "A", "A", "A", "A"],
    )
    before = recipes(rev)
    done = even_out(rev)
    # each camera has one steady sequence of its own; the pair and the undated have none
    assert (done["sequencias"], done["sem_sequencia"], done["alteradas"]) == (2, 4, 0)
    assert recipes(rev) == before


def test_gap_of_more_than_three_seconds_splits(make_review):
    rev = make_review([(-0.4, 0.0)] * 3 + [(0.1, 0.0)] * 3, seconds=[0, 3, 6, 10, 11, 12])
    assert preview(rev, ids_of(rev))["sequencias"] == 2


def test_repeat_changes_nothing_and_preview_equals_apply(make_review):
    frames = alternating(9, 1.2, 0.6)  # large enough to reach the per photo limit
    rev = make_review(frames)
    ids, before, undos = ids_of(rev), recipes(rev), undo_count(rev)
    reach = preview(rev, ids)
    assert recipes(rev) == before and undo_count(rev) == undos
    assert reach["no_limite"] > 0
    assert all(abs(t) <= even.EV_LIMIT for t in deltas(before, rev, reach))
    done = apply(rev, ids, reach["plano"])
    assert done["alvo_ids"] == reach["alvo_ids"] and done["alteradas"] == reach["vao_mudar"]
    assert undo_count(rev) == undos + 1
    rev.undo()
    assert recipes(rev) == before


@pytest.mark.parametrize(("ev", "warm"), [(0.35, 0.25), (0.5, 0.0), (0.1, 0.1)])
def test_repeating_a_common_case_changes_nothing(make_review, ev, warm):
    rev = make_review(alternating(8, ev, warm))
    even_out(rev)
    once, undos = recipes(rev), undo_count(rev)
    again = even_out(rev)
    assert again["alteradas"] == 0 and recipes(rev) == once and undo_count(rev) == undos


def test_old_used_or_missing_plan_is_refused(make_review):
    rev = make_review(alternating(6, 0.4, 0.0))
    ids = ids_of(rev)
    with pytest.raises(session.ReviewRefused, match=NO_PLAN):
        rev.apply_selection_controls(ids, mode="igualar")
    plan = preview(rev, ids)["plano"]
    put(rev, ids[0], exposure_ev=0.2)
    with pytest.raises(session.ReviewRefused, match=OLD_PLAN):
        apply(rev, ids, plan)
    plan = preview(rev, ids)["plano"]
    apply(rev, ids, plan)
    with pytest.raises(session.ReviewRefused, match=OLD_PLAN):
        apply(rev, ids, plan)


def test_controls_or_reference_are_refused_and_other_routes_do_not_know_the_mode(make_review):
    rev = make_review(alternating(4, 0.4, 0.0))
    ids = ids_of(rev)
    for extra in ({"controls": {"exposure_ev": 0.1}}, {"reference_source_id": ids[0]}):
        with pytest.raises(session.ReviewRefused, match=session.BAD_REQUEST_TEXT):
            rev.preview_selection_apply(ids, mode="igualar", **extra)
    with pytest.raises(session.ReviewRefused, match="Modo de aplicação inválido."):
        rev.preview_all_apply({"exposure_ev": 0.1}, mode="igualar", reference_source_id=ids[0])


def test_the_revision_has_its_own_author(make_review):
    rev = make_review(alternating(4, 0.4, 0.0))
    even_out(rev)
    authors = {
        r[0]
        for r in rev._conn.execute(
            "SELECT r.author FROM sources s JOIN recipe_revisions r ON r.id = s.current_revision_id"
        )
    }
    assert authors == {"igualar"}


@pytest.mark.parametrize("touched", [False, True])
def test_evened_photos_do_not_become_examples_of_her_taste(make_review, touched):
    rev = make_review(alternating(6, 0.4, 0.0))
    ids = ids_of(rev)
    for pid in ids:  # as the program delivers them: its own automatic edit, seen by her
        put(rev, pid, author=session.AUTOMATIC_AUTHOR)
    even_out(rev)
    evened = recipes(rev)
    for pid in ids:
        if touched:  # one touch on another control, on top of what "igualar" wrote
            rev.autosave_controls(pid, {**evened[pid], "shadows": 0.1})
        else:
            rev.mark_seen(pid, rev._photo_row(pid)["current_revision_id"])
    records = learnstore.load_records(rev._conn, learning.engine_id(), rev.session_id)
    for record in records:
        assert record.final["exposure_ev"] == pytest.approx(record.base["exposure_ev"], abs=1e-3)


def test_route_previews_and_applies(make_server, tmp_path):  # noqa: F811
    server = make_server(detector=NoFaces())
    source = folder(tmp_path, alternating(6, 0.4, 0.0))
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    base = f"/api/sessions/{state['session_id']}/selection"
    body = {"source_ids": [p["id"] for p in state["photos"]], "modo": "igualar"}
    code, reach = call(server, f"{base}/preview-apply", "POST", body)
    assert code == 200 and reach["sequencias"] == 1 and reach["plano"]
    code, refused = call(server, f"{base}/apply", "POST", body)
    assert code == 400 and refused == {"erro": NO_PLAN}
    code, done = call(server, f"{base}/apply", "POST", {**body, "plano": reach["plano"]})
    assert code == 200 and done["alteradas"] == reach["vao_mudar"]


def test_another_camera_right_after_starts_its_own_sequence():
    rows = [
        {"camera": "A" if t < 3 else "B", "capture_epoch": float(t), "rel_path": f"{t}.jpg"}
        for t in range(6)
    ]
    assert [len(run) for run in even.sequences(rows)] == [3, 3]


@pytest.mark.parametrize("cut", [False, True])
def test_what_she_undid_never_comes_back(make_review, cut):
    rev = make_review(alternating(6, 0.4, 0.0))
    ids, clean = ids_of(rev), recipes(rev)
    wanted = {"exposure_ev": 0.8}
    token = rev.preview_selection_apply(ids, wanted, mode="somar")["plano"]
    rev.apply_selection_controls(ids, wanted, mode="somar", plan_token=token)
    rev.undo()
    assert recipes(rev) == clean
    if cut:
        for pid in ids:
            rev.set_geometry(pid, crop=[0.0, 0.0, 0.996, 0.996])
    for _ in range(2):
        even_out(rev)
        for pid, controls in recipes(rev).items():
            assert abs(controls["exposure_ev"]) <= 0.45, pid


def test_a_photo_left_out_after_the_preview_makes_the_plan_old(make_review):
    rev = make_review(alternating(6, 0.4, 0.0))
    ids = ids_of(rev)
    plan = preview(rev, ids)["plano"]
    rev.set_left_out(ids[2], True)
    with pytest.raises(session.ReviewRefused, match=OLD_PLAN):
        apply(rev, ids, plan)


def test_black_and_white_keeps_the_temperature(make_review):
    rev = make_review(alternating(6, 0.0, 0.25))
    ids = ids_of(rev)
    put(rev, ids[0], bw=True)
    even_out(rev)
    assert {c["temperature"] for c in recipes(rev).values()} == {0.0}


def test_the_refusal_and_the_title_say_igualar(make_review):
    rev = make_review(alternating(4, 0.4, 0.0))
    seen = []
    whole = rev._even_targets

    def watched(prep, work=None):
        found = whole(prep, work)
        seen.append(work.view()["titulo"])
        seen.append((work.done, work.total))
        return found

    rev._even_targets = watched
    preview(rev, ids_of(rev))
    assert seen == ["Igualando as fotos selecionadas", (8, 8)]
    assert session.WORK_KINDS["igualar"][1] == "O programa está igualando fotos"


# ------------------------------------------------------------------ the measure, pure


def scene(seed=1, height=64, width=96):
    rng = np.random.default_rng(seed)
    blocks = rng.uniform(0.05, 0.25, (height // 8, width // 8))
    return np.repeat(np.kron(blocks, np.ones((8, 8)))[..., None], 3, axis=2).astype(np.float32)


def room(shift=0, width=96):
    """A wall with soft light and a few large things, seen from `shift` pixels to the right."""
    x = np.arange(width * 2, dtype=np.float32) + 0.0
    wall = 0.12 + 0.03 * np.sin(x / 37.0)
    image = np.tile(wall, (64, 1))
    image[40:, :] *= 0.6
    for left, value in ((20, 0.05), (70, 0.3), (130, 0.08), (165, 0.22)):
        image[18:50, left : left + 8] = value
    return np.repeat(image[:, shift : shift + width, None], 3, axis=2).astype(np.float32)


def moves(thumbs):
    """[(exposure_ev, temperature) or None when left alone] of one sequence."""
    neutral = tone.neutral()
    found = [even.measure(t, neutral) for t in thumbs]
    out = []
    for thumb, medida, goal in zip(thumbs, found, even.targets(found), strict=True):
        if goal is None or goal["segment"] is None:
            out.append(None)
        else:
            out.append(even.solve(thumb, neutral, medida, goal)[:2])
    return out


def still(found, ev=0.05, temperature=0.03):
    return all(m is None or (abs(m[0]) <= ev and abs(m[1]) <= temperature) for m in found)


@pytest.mark.parametrize("value", [0.02, 0.6, (0.18, 0.12, 0.07), (0.05, 0.08, 0.22)])
def test_a_person_or_a_coloured_shirt_in_one_frame_moves_nothing(value):
    thumbs = [scene() for _ in range(8)]
    thumbs[3][20:, 30:66] = value
    found = moves(thumbs)
    assert still(found) and sum(m is not None for m in found) == 8


def test_another_person_in_one_frame_moves_nothing():
    base = scene()
    base[10:40, 10:34], base[10:40, 60:84] = 0.4, 0.03
    other = base.copy()
    other[10:40, 10:34], other[10:40, 60:84] = 0.03, 0.4
    assert still(moves([base] * 5 + [other] + [base] * 2))


def panned(shift, ev=0.0):
    """Eight frames of one room, the view moving up to `shift` pixels of 96, flickering `ev`."""
    offsets = [0, shift, shift // 2, 0, shift, shift // 3, 0, shift // 2]
    return [room(o) * 2.0 ** (ev if i % 2 else -ev) for i, o in enumerate(offsets)]


@pytest.mark.parametrize("shift", [10, 19, 29])
def test_a_camera_that_follows_the_subject_moves_almost_nothing(shift):
    assert still(moves(panned(shift)), ev=0.1)  # left alone or barely moved


@pytest.mark.parametrize("shift", [10, 19, 29])
def test_flicker_with_a_moving_camera_never_moves_the_wrong_way(shift):
    found = moves(panned(shift, 0.35))  # where unsure it stays; where it moves, the right way
    for i, move in enumerate(found):
        assert move is None or move[0] == pytest.approx(-0.35 if i % 2 else 0.35, abs=0.1)


@pytest.mark.parametrize("step", [10, 19, 29])
def test_flicker_with_a_person_crossing_is_still_evened(step):
    thumbs = []
    for i in range(8):
        frame = scene()
        frame[20:, (i * step) % 72 : (i * step) % 72 + 24] = 0.02
        thumbs.append(frame * 2.0 ** (0.35 if i % 2 else -0.35))
    found = moves(thumbs)
    assert [m[0] for m in found] == pytest.approx([0.35, -0.35] * 4, abs=0.05)


@pytest.mark.parametrize(
    "evs",
    [
        [0.0] * 6 + [0.8] * 2,
        [0.0] * 4 + [0.8] * 2,
        [0.0] * 5 + [0.05, 0.8, 0.8],
    ],
)
def test_a_side_shorter_than_three_never_drags_a_right_frame(evs):
    base = scene()
    found = moves([base * 2.0**e for e in evs])
    for ev, move in zip(evs, found, strict=True):
        assert ev + move[0] == pytest.approx(0.0, abs=0.06)


@pytest.mark.parametrize(("span", "count"), [(2.0, 16), (1.0, 8), (3.0, 12), (1.0, 30)])
def test_a_slow_ramp_does_not_become_a_staircase(span, count):
    base = scene()
    evs = np.linspace(-span / 2, span / 2, count)
    found = moves([(base * 2.0**e).astype(np.float32) for e in evs])
    after = [e + m[0] for e, m in zip(evs, found, strict=True)]
    assert np.abs(np.diff(after)).max() <= np.abs(np.diff(evs)).max() + 0.02


@pytest.mark.parametrize("seed", range(40))
def test_the_range_of_light_and_warmth_never_grows(seed):
    rng = np.random.default_rng(seed)
    count, size = int(rng.integers(3, 14)), float(rng.choice([0.3, 0.5, 0.8, 1.6]))
    base = scene(height=32, width=48)
    evs, warms = rng.uniform(-size, size, count), rng.uniform(-size, size, count) / 2
    thumbs = [
        base * (2.0 ** (e + np.array([w / 2, 0, -w / 2]))).astype(np.float32)
        for e, w in zip(evs, warms, strict=True)
    ]
    found = [m or (0.0, 0.0) for m in moves(thumbs)]
    light = [e + m[0] for e, m in zip(evs, found, strict=True)]
    warmth = [w + 2 * tone.TEMP_EV * m[1] for w, m in zip(warms, found, strict=True)]
    assert spread(light) <= spread(evs) + 0.02
    assert spread(warmth) <= spread(warms) + 0.02


def test_one_photo_never_moves_more_than_the_limit(make_review):
    rev = make_review(alternating(7, 1.0, 0.0))  # the three bright ones would need 2 EV
    before = recipes(rev)
    done = even_out(rev)
    moved = [
        abs(recipes(rev)[pid]["exposure_ev"] - before[pid]["exposure_ev"]) for pid in ids_of(rev)
    ]
    assert max(moved) == pytest.approx(even.EV_LIMIT, abs=1e-3) and done["no_limite"] == 3


# ------------------------------------------- composition is not light (seeds 700 on, fresh)


def shoot(seed, portrait=False):
    """A large random picture: backdrop, grain and one subject, all drawn from the seed."""
    rng = np.random.default_rng(seed)
    height, width = (768, 512) if portrait else (512, 768)
    ramp = np.linspace(rng.uniform(0.01, 0.6), rng.uniform(0.01, 0.6), height)[:, None]
    tex = rng.uniform(0.05, 0.5)
    grain = np.kron(rng.uniform(1 - tex, 1 + tex, (height // 32, width // 32)), np.ones((32, 32)))
    image = ramp * grain
    wide, left = int(width * rng.uniform(0.2, 0.4)), int(width * rng.uniform(0.2, 0.5))
    image[height // 4 :, left : left + wide] = rng.uniform(0.02, 0.6) * grain[height // 4 :, :wide]
    return np.clip(image, 0, 1).astype(np.float32)


def view(image, zoom=1.0, dx=0.5):
    height, width = int(image.shape[0] / zoom), int(image.shape[1] / zoom)
    top, left = (image.shape[0] - height) // 2, int((image.shape[1] - width) * dx)
    size = (64, 96) if width > height else (96, 64)
    part = Image.fromarray(image[top : top + height, left : left + width])
    small = np.asarray(part.resize((size[1], size[0]), Image.BOX))
    return np.repeat(small[..., None], 3, axis=2)


ZOOMS = (1.0, 1.0, 1.2, 1.5, 1.8, 2.0, 2.0, 1.3)


def composed(kind, image):
    if kind == "zoom":
        return [view(image, z) for z in ZOOMS]
    if kind == "camera":
        return [view(image, 1.6, x) for x in np.linspace(0.0, 1.0, 8)]
    thumbs = [view(image) for _ in range(8)]
    for i, thumb in enumerate(thumbs):
        thumb[20:, i * 9 : i * 9 + 24] = 0.02 if i % 2 else 0.5
    return thumbs


@pytest.mark.parametrize("kind", ["zoom", "camera", "person"])
@pytest.mark.parametrize("seed", range(700, 720))
def test_with_constant_light_nothing_moves_more_than_a_tenth(kind, seed):
    found = moves(composed(kind, shoot(seed)))
    assert max((abs(m[0]) for m in found if m), default=0.0) <= 0.10


@pytest.mark.parametrize("seed", range(700, 720))
def test_flicker_with_a_still_camera_still_falls_by_half(seed):
    evs = [0.35 if i % 2 else -0.35 for i in range(8)]
    base = view(shoot(seed))
    found = moves([base * 2.0**e for e in evs])
    assert spread([e + (m[0] if m else 0.0) for e, m in zip(evs, found, strict=True)]) <= 0.35


@pytest.mark.parametrize("seed", range(700, 706))
def test_tall_and_wide_frames_are_separate_sequences(seed):
    wide, tall = view(shoot(seed)), view(shoot(seed, portrait=True))
    thumbs = [wide, wide, tall, wide, tall, tall, wide, tall]
    found = moves(thumbs)
    assert still(found, ev=0.02) and sum(m is not None for m in found) == 8
    goals = even.targets([even.measure(t, tone.neutral()) for t in thumbs])
    assert len({g["segment"] for g in goals}) == 2


# ------------------------------------- the step is the scene's: looked for in the capture


def halves(rev, axis):
    """Median of the last half minus the first, as her recipes show them."""
    values = [v[axis] for v in shown(rev)]
    middle = len(values) // 2
    return float(np.median(values[middle:]) - np.median(values[:middle]))


@pytest.mark.parametrize("step", [0.5, 0.8, 1.2])
def test_a_step_the_automatic_edit_already_softened_stays(tmp_path, step):
    source = folder(tmp_path, [(-step / 2, 0.0)] * 4 + [(step / 2, 0.0)] * 4)
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    try:
        before = halves(rev, 0)  # what the automatic edit left of the step
        done = even_out(rev)
        assert done["sequencias"] == 2
        assert halves(rev, 0) == pytest.approx(before, abs=0.05)
    finally:
        rev.close()


def test_a_colour_step_softened_by_the_temperature_stays(make_review):
    rev = make_review([(0.0, -0.25)] * 4 + [(0.0, 0.25)] * 4)
    for i, pid in enumerate(ids_of(rev)):
        put(rev, pid, temperature=0.21 if i < 4 else -0.21)
    before = halves(rev, 1)
    assert 0 < before < even.STEP_COLOR
    assert even_out(rev)["sequencias"] == 2
    assert halves(rev, 1) == pytest.approx(before, abs=0.03)


# ------------------------------------------------------------------ the sentences


def test_photos_outside_a_burst_are_told_in_plain_words(make_review):
    frames = alternating(6, 0.4, 0.0)
    rev = make_review(frames, seconds=[0, 1, 2, 30, 60, 61])
    text = preview(rev, ids_of(rev))["texto"]
    assert "3 fotos ficaram de fora porque não estão numa rajada de 3 ou mais." in text
    rev_ids = ids_of(rev)
    one = preview(rev, rev_ids[:4])["texto"]
    assert "1 foto ficou de fora porque não está numa rajada de 3 ou mais." in one


@pytest.mark.parametrize(
    ("count", "before", "after"),
    [
        (
            5,
            "2 fotos vão melhorar, mas não vão ficar totalmente iguais.",
            "2 fotos melhoraram, mas não ficaram totalmente iguais.",
        ),
        (
            3,
            "1 foto vai melhorar, mas não vai ficar totalmente igual.",
            "1 foto melhorou, mas não ficou totalmente igual.",
        ),
    ],
)
def test_the_limit_is_told_as_better_but_not_equal(make_review, count, before, after):
    rev = make_review(alternating(count, 1.0, 0.0))  # the bright ones would need 2 EV
    ids = ids_of(rev)
    reach = preview(rev, ids)
    assert before in reach["texto"] and "limite" not in reach["texto"]
    done = apply(rev, ids, reach["plano"])
    assert after in done["texto"] and "limite" not in done["texto"]
