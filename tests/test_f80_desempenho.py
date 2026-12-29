"""F80: the performance ruler (scripts/desempenho.py). No window and no browser here."""

import contextlib
import importlib.util
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "desempenho.py"
_spec = importlib.util.spec_from_file_location("desempenho", SCRIPT)
regua = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(regua)

SMALL = (320, 200)


def _report(median, samples=None):
    return {"casos": {"soltar": {"mediana_ms": median, "amostras_ms": samples or [median] * 5}}}


def test_second_measurement_waits_for_the_first(tmp_path):
    lock = tmp_path / "trava"
    order = []

    def second():
        with regua.trava(lock):
            order.append("segunda")

    with regua.trava(lock):
        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.4)
        order.append("primeira terminou")
    thread.join(10)
    assert order == ["primeira terminou", "segunda"]


def test_interrupted_measurement_frees_the_lock_and_removes_only_its_own(tmp_path):
    work_parent = tmp_path / "temporarios"
    work_parent.mkdir()
    foreign = work_parent / "alheio.txt"
    foreign.write_text("fica", encoding="utf8")
    seen = []

    def interrupted(context):
        (context.work / "foto.jpg").write_bytes(b"x")
        seen.append(context.work)
        raise KeyboardInterrupt

    out = tmp_path / "saida"
    lock = tmp_path / "trava"
    with pytest.raises(KeyboardInterrupt):
        regua.executar(out, interrupted, lock_path=lock, work_parent=work_parent)
    assert seen and not seen[0].exists()
    assert foreign.read_text(encoding="utf8") == "fica"
    assert not out.exists()
    with regua.trava(lock, wait=False):
        pass


@pytest.mark.parametrize("with_file", [False, True])
def test_existing_output_folder_is_refused(tmp_path, with_file):
    out = tmp_path / "saida"
    out.mkdir()
    if with_file:
        (out / "desempenho.json").write_text("{}", encoding="utf8")
    with pytest.raises(ValueError):
        regua.executar(out, lambda context: {}, lock_path=tmp_path / "trava")
    assert out.is_dir()


@pytest.mark.parametrize(
    ("before", "after", "word"),
    [(100, 105, "igual"), (100, 96, "igual"), (100, 70, "ganho"), (100, 130, "perda")],
)
def test_comparison_only_calls_a_difference_beyond_the_variation(before, after, word):
    lines = regua.comparar(_report(before), _report(after))
    assert [(line["caso"], line["resultado"]) for line in lines] == [("soltar", word)]


def test_noisy_samples_widen_what_counts_as_equal():
    noisy = [60, 80, 100, 120, 140]
    assert regua.comparar(_report(100, noisy), _report(75, noisy))[0]["resultado"] == "igual"


def test_report_of_a_real_server_run_has_no_path(tmp_path):
    out = tmp_path / "saida"
    code = regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "soltar", "--repeticoes", "2"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    text = (out / "desempenho.json").read_text(encoding="utf8")
    report = json.loads(text)
    case = report["casos"]["soltar"]
    assert code == 0
    assert case["modo"] == "servidor" and case["repeticoes"] == 2 and case["mediana_ms"] > 0
    assert {"ler", "calcular", "codificar"} <= set(case["etapas"])
    assert report["maquina"]["processador"] is not None
    assert str(tmp_path) not in text and tmp_path.name not in text


def test_a_failing_case_keeps_the_others_and_hides_the_message(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError(f"não achei {tmp_path}")

    monkeypatch.setitem(regua.SERVER_CASES, "soltar", broken)
    out = tmp_path / "saida"
    regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "soltar", "--so", "foto-fria"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    text = (out / "desempenho.json").read_text(encoding="utf8")
    cases = json.loads(text)["casos"]
    assert cases["soltar"]["erro"] == "OSError"
    assert cases["foto-fria"]["mediana_ms"] > 0
    assert tmp_path.name not in text


def test_a_vanished_internal_name_leaves_the_stage_empty(tmp_path, monkeypatch):
    from fotolote import preview

    monkeypatch.delattr(preview, "_load_proxy_linear")
    out = tmp_path / "saida"
    regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "foto-fria", "--repeticoes", "1"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    case = json.loads((out / "desempenho.json").read_text(encoding="utf8"))["casos"]["foto-fria"]
    assert "erro" not in case
    assert case["etapas"] == {"ler": None, "calcular": None, "codificar": None}
    assert case["mediana_ms"] is None


def test_the_end_is_the_first_sharp_picture_of_the_last_one():
    changes = [
        {"t": 10, "sig": "a", "leve": True},
        {"t": 20, "sig": "b", "leve": True},
        {"t": 30, "sig": "c", "leve": False},
        {"t": 90, "sig": "c", "leve": False},  # the same pixels asked again
    ]
    assert regua.final_change(changes)["t"] == 30
    assert regua.final_change(changes[:2])["t"] == 20
    assert regua.final_change([]) is None


def test_drag_delay_goes_from_the_movement_to_the_picture_of_that_position():
    inputs = [(0, 0.1), (16, 0.2), (32, 0.3), (48, 0.2)]
    pictures = [(40, 0.1), (100, 0.2), (120, 0.9)]
    assert regua.drag_delays(inputs, pictures) == [40, 52]


def test_websocket_frames_round_trip():
    for length in (5, 200, 70_000):
        payload = bytes(range(256)) * (length // 256 + 1)
        payload = payload[:length]
        stream = iter([regua.encode_frame(1, payload, mask=b"\x01\x02\x03\x04")])
        data = bytearray(next(stream))

        def read(n, data=data):
            piece = bytes(data[:n])
            del data[:n]
            return piece

        assert regua.decode_frame(read) == (True, 1, payload)
        assert not data


# ------------------------------------------------------------------ what comparar may say
def _case(samples, **more):
    return {
        "mediana_ms": regua.stats(samples)["mediana_ms"],
        "p95_ms": regua.stats(samples)["p95_ms"],
        "amostras_ms": samples,
        **more,
    }


def _word(before, after):
    return regua.comparar({"casos": {"x": before}}, {"casos": {"x": after}})[0]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ([287, 288, 290, 371, 372], [288, 370, 371, 372, 372]),
        ([371, 371, 372, 287, 288], [290, 288, 287, 371, 370]),
    ],
)
def test_the_same_two_levels_in_other_proportions_are_equal(before, after):
    assert _word(_case(before), _case(after))["resultado"] == "igual"


@pytest.mark.parametrize(
    ("more_before", "more_after", "reason"),
    [
        ({}, {"p95_ms": 2000, "amostras_ms": [200, 200, 200, 2000, 3000]}, "p95"),
        (
            {"imagens_por_s": 30, "amostras_imagens_por_s": [30] * 5},
            {"imagens_por_s": 2, "amostras_imagens_por_s": [2] * 5},
            "imagens por segundo",
        ),
        ({"borrou": False}, {"borrou": True}, "borrão"),
        (
            {"borrou": True, "amostras_borradas": [1, 1, 1, 1, 1]},
            {"borrou": True, "amostras_borradas": [3, 3, 3, 3, 3]},
            "borrão",
        ),
        (
            {"p95_ms": 250, "amostras_p95_ms": [240, 250, 245]},
            {"p95_ms": 900, "amostras_p95_ms": [880, 900, 870]},
            "p95",
        ),
    ],
)
def test_a_better_median_is_still_a_loss_when_something_else_got_worse(
    more_before, more_after, reason
):
    before = {**_case([300] * 5), **more_before}
    after = {**_case([200] * 5), **more_after}
    line = _word(before, after)
    assert line["resultado"] == "perda" and line["motivos"] == [reason]


def test_one_stray_sample_is_not_a_worse_p95():
    before = _case([100, 103, 102, 118, 120])
    after = _case([103, 172, 98, 86, 100])
    assert _word(before, after)["resultado"] == "igual"


def test_the_line_shows_p95_pictures_per_second_and_blur():
    case = _case([200] * 5, imagens_por_s=6.6, borrou=True)
    line = _word(case, case)
    assert (line["p95_antes"], line["p95_depois"]) == (200, 200)
    assert (line["ips_antes"], line["ips_depois"]) == (6.6, 6.6)
    assert (line["borrao_antes"], line["borrao_depois"]) == (True, True)


@pytest.mark.parametrize(
    ("before", "after", "word"),
    [
        (_case([100] * 5), None, "ausente depois"),
        (None, _case([100] * 5), "ausente antes"),
        (_case([100] * 5), {"erro": "Falha"}, "sem medida depois"),
        ({"erro": "Falha"}, _case([100] * 5), "sem medida antes"),
        (_case([290] * 5, modo="tela"), _case([100] * 5, modo="servidor"), "não comparável"),
    ],
)
def test_what_cannot_be_compared_is_said(before, after, word):
    lines = regua.comparar(
        {"casos": {"x": before} if before else {}}, {"casos": {"x": after} if after else {}}
    )
    assert [line["resultado"] for line in lines] == [word]


def test_two_level_cases_are_repeated_more():
    assert regua.repetitions("soltar", 5) >= 15
    assert regua.repetitions("zoom-ajuste", 5) >= 12
    assert regua.repetitions("cem-ajuste", 5) >= 15
    assert regua.repetitions("abrir-ensaio", 5) == 5


# ------------------------------------------------------------------ an honest environment
@pytest.mark.parametrize("so_servidor", [False, True])
def test_a_built_program_is_not_described_by_the_source_code(tmp_path, monkeypatch, so_servidor):
    program = tmp_path / "Fotolote.exe"
    program.write_bytes(b"not a real program")

    def fake_screen(context, edge, names, reps, window):
        return {"soltar": {"modo": "tela", **regua.stats([10.0])}}

    def forbidden(*args, **kwargs):
        raise AssertionError("media o código-fonte, não o programa montado")

    monkeypatch.setattr(regua, "find_edge", lambda: "edge")
    monkeypatch.setattr(regua, "measure_screen", fake_screen)
    monkeypatch.setattr(regua, "measure_server", forbidden)
    out = tmp_path / "saida"
    arguments = ["--saida", str(out), "--programa", str(program), "--so", "soltar"]
    if so_servidor:
        with pytest.raises(SystemExit):
            regua.main([*arguments, "--so-servidor"], lock_path=tmp_path / "trava")
        assert not out.exists()
        return
    regua.main(arguments, lock_path=tmp_path / "trava", work_parent=tmp_path)
    report = json.loads((out / "desempenho.json").read_text(encoding="utf8"))
    assert report["programa"] == {"versao": "desconhecida", "commit": None, "montado": True}
    assert "servidor" not in report["casos"]["soltar"]


def test_the_run_takes_the_lock(tmp_path):
    lock = tmp_path / "trava"
    ran = threading.Event()

    def measure(context):
        ran.set()
        return {}

    thread = threading.Thread(
        target=regua.executar,
        args=(tmp_path / "saida", measure),
        kwargs={"lock_path": lock, "work_parent": tmp_path},
    )
    with regua.trava(lock):
        thread.start()
        assert not ran.wait(0.5)
    assert ran.wait(10)
    thread.join(10)


class _Window:
    """A window that reports being hidden `hidden` times before it shows."""

    def __init__(self, hidden):
        self.hidden, self.called = hidden, []
        self.page, self.process = self, self
        self.pid = 1

    def call(self, method, **params):
        self.called.append(method)
        return {"windowId": 1}

    def run(self, expression):
        self.hidden -= 1
        return "hidden" if self.hidden >= 0 else "visible"


@pytest.mark.parametrize("hidden", [0, 2, 1000])
def test_a_hidden_window_is_brought_up_or_fails_the_case(tmp_path, monkeypatch, hidden):
    monkeypatch.setattr(regua, "_bring_to_front", lambda pids: None)
    monkeypatch.setattr(regua, "_process_tree", lambda pid: [pid])
    screen = regua.Screen(regua.Context(tmp_path), "edge")
    screen.edge = _Window(hidden)
    if hidden == 1000:
        with pytest.raises(regua.Falha, match="não está à vista"):
            screen.ensure_visible(seconds=0.5)
    else:
        screen.ensure_visible(seconds=5)
        assert ("Page.bringToFront" in screen.edge.called) == bool(hidden)


# ------------------------------------------------------------------ never a number for a wrong one
def _change(**more):
    return {"t": 100, "w": 1024, "h": 683, "valor": 0.5, "leve": False, "sig": "a", **more}


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (_change(valor=0.25), "posição final"),
        (_change(valor=None), "posição final"),
        (_change(leve=True), "rascunho"),
        (_change(canvas=True, valor=None), "não disse"),
        (_change(canvas=True, w=0, h=0), "não disse"),
        (_change(canvas=True, errada=True), "não mudaram"),
        (_change(nada=True), "sumiu"),
    ],
)
def test_the_wrong_final_picture_fails(change, said):
    with pytest.raises(regua.Falha, match=said):
        regua.check_final(change, 0.5)


def test_the_right_final_picture_passes():
    regua.check_final(_change(), 0.5)
    regua.check_final(_change(canvas=True), 0.5)
    regua.check_final(_change(valor=None), None)


def test_a_negative_time_fails_the_case():
    with pytest.raises(regua.Falha, match="negativo"):
        regua._collect(1, lambda rep: (-3.0, {}, {}))


# ------------------------------------------------------------------ the probe, in a fake page
FAKE_PAGE = r"""
const made = [];
let frames = [];
global.requestAnimationFrame = (run) => frames.push(run);
global.window = global;
window.addEventListener = () => {};
window.fetch = async () => ({});
class Context2D {
  constructor(canvas) { this.canvas = canvas; }
  clearRect() {}
  drawImage(source) { this.seen = source.pixels; }
  getImageData() { return {data: new Uint8Array(64).fill(this.seen || 0)}; }
}
class Element {
  constructor(tag) {
    this.tagName = tag; this.attrs = {}; this.hidden = false; this.opacity = 1;
    this.width = 600; this.height = 400; this.classList = {contains: () => false};
    this.parentElement = null;
  }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  getBoundingClientRect() { return this.hidden ? {width: 0, height: 0} : {width: 6, height: 4}; }
  closest() { return port; }
}
global.HTMLCanvasElement = class extends Element {
  constructor() { super("CANVAS"); }
  getContext(kind, options) {
    made.push(options);
    return this.pen || (this.pen = new Context2D(this));
  }
};
global.CanvasRenderingContext2D = Context2D;
global.HTMLImageElement = class extends Element { decode() { return Promise.resolve(); } };
const image = new HTMLImageElement("IMG");
Object.assign(image, {src: "old", complete: true, naturalWidth: 1200, naturalHeight: 800});
image.attrs.src = "old";
image.pixels = 7;
const canvas = new HTMLCanvasElement();
const port = new Element("DIV");
port.querySelectorAll = () => [image, canvas];
global.document = {
  hidden: false,
  addEventListener: () => {},
  createElement: () => new HTMLCanvasElement(),
  querySelector: (selector) => selector.includes("after") ? port : null,
  getElementById: () => ({value: "9"}),
};
global.getComputedStyle = (el) => ({visibility: "visible", opacity: String(el.opacity)});

eval(PROBE);

const tick = () => new Promise((done) => setTimeout(done, 5));
async function frame() {
  await tick();
  const due = frames; frames = [];
  due.forEach((run) => run(0));
  await tick();
}
const pen = canvas.getContext("webgl2-not-really", {preserveDrawingBuffer: false});
async function draw(exposure, pixels) {
  canvas.pixels = pixels;
  pen.drawImage({pixels: 0});
  canvas.attrs["data-desenho"] = JSON.stringify({exposure_ev: exposure});
  canvas.attrs["data-base"] = "1024x683";
  await frame();
}
(async () => {
  await frame();
  await draw(0.5, 3);
  await draw(0.75, 3);
  await draw(1.0, 4);
  await draw(1.25, 0);
  await draw(1.5, 5);
  canvas.opacity = 0;
  await frame();
  const {mudancas} = __regua.ler();
  console.log(JSON.stringify({options: made[0], changes: mudancas}));
  process.exit(0);
})();
"""


def test_the_probe_reads_what_the_engine_drew_and_nothing_else(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("sem node")
    script = tmp_path / "sonda.js"
    script.write_text(f"const PROBE = {json.dumps(regua.PROBE)};\n{FAKE_PAGE}", encoding="utf8")
    out = subprocess.run([node, str(script)], capture_output=True, check=True, timeout=30)
    found = json.loads(out.stdout.decode("utf8"))
    changes = found["changes"]
    assert found["options"] == {"preserveDrawingBuffer": False}  # asked by the page, untouched
    assert [c.get("canvas", False) for c in changes] == [
        False,
        True,
        True,
        True,
        False,
        True,
        False,
    ]
    assert [c["valor"] for c in changes] == [None, 0.5, 0.75, 1.0, None, 1.5, None]
    assert (changes[1]["w"], changes[1]["h"]) == (1024, 683)  # the base, not the canvas
    assert [bool(c.get("errada")) for c in changes[1:4]] == [False, True, False]


@pytest.mark.parametrize("hidden_starts", [2, 4])
def test_a_start_that_stays_hidden_is_thrown_away_and_tried_again(tmp_path, hidden_starts):
    screen = regua.Screen(regua.Context(tmp_path), "edge")
    tried = []

    def one(rep):
        tried.append(rep)
        if len(tried) <= hidden_starts:
            raise regua.Falha(regua.HIDDEN)
        return 10.0, {}, {}

    if hidden_starts < 4:
        assert regua._start_in_view(screen, one, 1) == (10.0, {}, {})
        assert tried == [1, 1, 1]
    else:
        with pytest.raises(regua.Falha):
            regua._start_in_view(screen, one, 1)


# ------------------------------------------------------------------ screen on, frames on time
def test_the_screen_is_asked_to_stay_on_only_while_measuring():
    asked = []
    with pytest.raises(KeyboardInterrupt), regua.keep_awake(asked.append):
        assert asked == [0x80000003]  # continuous, system, display
        raise KeyboardInterrupt
    assert asked == [0x80000003, 0x80000000]


def test_the_run_keeps_the_screen_on(tmp_path, monkeypatch):
    state = []

    @contextlib.contextmanager
    def awake():
        state.append("pedida")
        yield
        state.append("solta")

    monkeypatch.setattr(regua, "keep_awake", awake)
    regua.executar(
        tmp_path / "saida",
        lambda context: state.append("medindo") or {},
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    assert state == ["pedida", "medindo", "solta"]


@pytest.mark.parametrize(("rate", "good"), [(59.9, True), (50, True), (30, False), (0, False)])
def test_frames_out_of_the_screen_rhythm_fail_the_case(tmp_path, monkeypatch, rate, good):
    monkeypatch.setattr(regua, "_screen_hz", lambda: 60)
    screen = regua.Screen(regua.Context(tmp_path), "edge")
    screen.edge = _Window(0)
    screen.edge.run = lambda expression: rate
    if good:
        assert screen.ensure_rhythm() == rate
    else:
        with pytest.raises(regua.Falha, match="quadros"):
            screen.ensure_rhythm(seconds=0.3)


def test_the_measured_program_may_keep_its_compiled_files(tmp_path, monkeypatch):
    seen = {}

    class Gone:
        pid = 0

        def poll(self):
            return 1

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 1

    def popen(command, **kwargs):
        seen.update(kwargs["env"])
        return Gone()

    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setattr(regua.subprocess, "Popen", popen)
    with pytest.raises(regua.Falha):
        regua.Program(tmp_path)
    assert seen["FOTOLOTE_HOME"] == str(tmp_path)
    assert "PYTHONDONTWRITEBYTECODE" not in seen


def test_a_new_window_gets_a_second_look_at_its_rhythm(tmp_path, monkeypatch):
    monkeypatch.setattr(regua, "_screen_hz", lambda: 60)
    screen = regua.Screen(regua.Context(tmp_path), "edge")
    screen.edge = _Window(0)
    answers = [regua.Falha("o navegador recusou Runtime.evaluate"), 47.9, 60.0]

    def run(expression):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    screen.edge.run = run
    assert screen.ensure_rhythm() == 60.0


# ------------------------------------------------------------------ the saved value of a piece
# two answers of a save and two pieces at 100%: each read of an answer ends when we say
SAVES_PAGE = r"""
const reads = [];
window.fetch = async (url) => /autosave$/.test(url)
  ? {ok: true, clone: () => ({json: () => new Promise((done) => reads.push(done))})}
  : {blob: async () => ({name: url})};
URL.createObjectURL = (blob) => "blob:" + blob.name;
eval(PROBE);
const tick = () => new Promise((done) => setTimeout(done, 5));
async function frame() {
  await tick();
  const due = frames; frames = [];
  due.forEach((run) => run(0));
  await tick();
}
const save = () => window.fetch("/api/sessions/1/autosave", {method: "POST"});
const answered = (at, value) => reads[at]({photo: {id: "p1", controls: {exposure_ev: value}}});
const piece = (n) => window.fetch("/api/photos/p1/recorte?n=" + n, {body: "{}"});
async function show(answer) {
  image.src = image.attrs.src = URL.createObjectURL(await (await answer).blob());
  await frame();
}
(async () => {
  await frame();
  await save(); answered(0, 0.2); await tick();
  await save();                        // arrived, its json still being read
  const first = piece(1);
  await save(); answered(2, 0.9);      // arrives after the piece was asked
  await tick();
  answered(1, 0.5);
  await show(first);
  await show(piece(2));
  const {mudancas} = __regua.ler();
  console.log(JSON.stringify(mudancas.filter((c) => c.pedido).map((c) => c.valor)));
  process.exit(0);
})();
"""


def test_a_piece_without_light_waits_for_the_saves_already_answered(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("sem node")
    page = FAKE_PAGE.split("eval(PROBE);")[0].replace("window.fetch = async () => ({});", "")
    script = tmp_path / "sonda.js"
    script.write_text(
        f"const PROBE = {json.dumps(regua.PROBE)};\n{page}{SAVES_PAGE}", encoding="utf8"
    )
    out = subprocess.run([node, str(script)], capture_output=True, check=True, timeout=30)
    assert json.loads(out.stdout.decode("utf8")) == [0.5, 0.9]


# ------------------------------------------------------------------ the start, by the screen
def _picture(*blocks, background=30):
    """A small BGRA copy of a window: `blocks` are (top, left, height, width, shade)."""
    pixels = np.full((180, 320, 4), background, np.uint8)
    for top, left, height, width, shade in blocks:
        pixels[top : top + height, left : left + width] = shade
    return pixels


TITLE_BAR = (0, 0, 14, 320, 200)
BLANK = _picture(TITLE_BAR)
LIST = _picture(TITLE_BAR, (40, 20, 60, 200, 180))
ERROR_PAGE = _picture(TITLE_BAR, (70, 60, 20, 90, 120))
CARET = _picture(TITLE_BAR, (40, 20, 60, 200, 180), (150, 30, 10, 1, 255))


def test_the_end_of_a_start_is_the_first_copy_like_the_one_that_stays():
    frames = [(0, BLANK), (500, LIST), (515, CARET), (1200, LIST), (2015, CARET)]
    assert regua.settled(frames) == 500
    assert regua.settled(frames[:-1]) is None  # not yet still for long enough
    assert regua.settled([]) is None


def test_a_window_with_only_its_title_bar_is_blank():
    assert regua.blank(BLANK)
    assert not regua.blank(LIST)


class _Desktop:
    """Script of a start: from each instant on, what is on the screen."""

    def __init__(self, script):
        self.script, self.now = script, 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def _state(self):
        return [state for since, *state in self.script if since <= self.now][-1]

    def window(self, pid):
        return "janela" if self._state()[0] is not None else None

    def copy(self, window):
        return self._state()[0]

    def title(self, window):
        return self._state()[1]

    def on_top(self, window):
        return True


class _Started:
    """The program: its address shows up at 1 s."""

    def __init__(self, desktop):
        self.desktop, self.url = desktop, None
        self.process = type("P", (), {"pid": 1, "poll": lambda self: None})()

    def address(self):
        return "http://127.0.0.1:1/?token=x" if self.desktop.now >= 1 else None


def test_a_still_blank_or_unnamed_window_is_not_the_first_screen(monkeypatch):
    monkeypatch.setattr(regua, "_answers", lambda url: True)
    desktop = _Desktop(
        [
            (0, None, ""),
            (0.2, BLANK, "Fotolote"),  # still for 3 s, nothing in it
            (3.2, ERROR_PAGE, "127.0.0.1"),  # an error page of the browser, still for 3 s
            (6.2, LIST, "Fotolote"),
        ]
    )
    found = regua.watch_start(_Started(desktop), desktop, desktop.clock, desktop.sleep)
    assert found["janela"] == pytest.approx(200, abs=20)
    assert found["servidor"] == pytest.approx(1000, abs=20)
    assert found["fim"] == pytest.approx(6200, abs=20)


def test_a_start_that_never_settles_fails_the_case(monkeypatch):
    monkeypatch.setattr(regua, "_answers", lambda url: False)
    desktop = _Desktop([(0, LIST, "Fotolote")])
    with pytest.raises(regua.Falha, match="primeira tela"):
        regua.watch_start(_Started(desktop), desktop, desktop.clock, desktop.sleep, limit=5)


def test_the_start_opens_the_program_as_she_does(tmp_path, monkeypatch):
    seen = []

    class Alive:
        pid = 0

        def poll(self):
            return None

    monkeypatch.setattr(regua.subprocess, "Popen", lambda command, **kw: seen.append(command)
                        or Alive())  # fmt: skip
    program = regua.Program(tmp_path, "Fotolote.exe", window=True)
    assert seen == [["Fotolote.exe"]] and program.url is None


def test_without_edge_the_start_opens_nothing(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("abriu o programa sem o Edge")

    monkeypatch.setattr(regua.sys, "platform", "win32")  # the check for Edge comes after this one
    monkeypatch.setattr(regua.subprocess, "Popen", forbidden)
    screen = regua.Screen(regua.Context(tmp_path), None)
    with pytest.raises(regua.Falha, match="Edge"):
        regua.case_start(screen, 1)
