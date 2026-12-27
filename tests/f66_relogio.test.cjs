/* F66, screen: two marked photos of the same moment, a preview, then the new order. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, cellIds, keyWith, picked";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, sleep, overview, ovData, cellClick, cellIds, keyWith, picked } = page;

const TEXT = "O relógio da NIKON D7000 está 3 min atrasado. 2 grupos mudam de lugar.";
const DONE = "O relógio da NIKON D7000 está 3 min atrasado. A ordem foi acertada. "
  + "Use Desfazer para voltar.";
const SAME = "O relógio da NIKON D7000 está 3 min atrasado. "
  + "A ordem das fotos não muda. Nada mudou.";
const banner = (h) => h.el("status-banner").textContent;
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const asking = (h) => !hidden(h, "group-modal");
const offered = (h) => !hidden(h, "btn-clock");
const clocks = (srv) => srv.of(/^clock$/);
const applies = (srv) => clocks(srv).filter((e) => e.body.aplicar);
const later = async (ms = 30) => {
  await sleep(ms);
  await settle();
};

const answer = (extra = {}) => ({
  status: 200,
  body: { camera: "NIKON D7000", diferenca: 180, grupos_mudam: 2, aplicado: false, texto: TEXT,
    ...extra },
});

function twoCameras(h) {
  ovData(h);
  for (const p of h.data.photos) p.camera = ["p4", "p5", "p6"].includes(p.id) ? "B" : "A";
}

/* What the server does when it writes: the second group goes first. */
function reorder(h) {
  const [g, g2, g3] = h.data.groups;
  h.data.groups = [g2, g, g3];
  h.data.summary = { ...h.data.summary, can_undo: true };
}

async function grid(clock, ids = ["p2", "p4"], over = {}) {
  const ref = {};
  const { h, srv } = await overview({}, twoCameras, {
    clock: async (entry) => (clock ? clock(entry, ref.h) : entry.body.aplicar
      ? (reorder(ref.h), answer({ aplicado: true, texto: DONE,
        state: { ...ref.h.data, session_id: "s" } }))
      : answer()),
    ...over,
  });
  ref.h = h;
  await cellClick(h, ids[0]);
  for (const id of ids.slice(1)) await cellClick(h, id, { ctrlKey: true });
  return { h, srv };
}

async function press(h) {
  h.el("btn-clock").focus();
  h.el("btn-clock").emit("click");
  await later();
}
async function confirm(h) {
  h.el("btn-modal-confirm").emit("click");
  await later();
}

test("the button is in the bar of the marked ones, with its name", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const bar = html.slice(html.indexOf('id="selection-bar"'), html.indexOf("<!-- SELECAO-FIM -->"));
  assert.match(bar, /id="btn-clock"[^>]*class="[^"]*hidden[^"]*"[^>]*>Mesmo momento</);
});

test("it shows only with two marked photos of different cameras", async () => {
  for (const [ids, expected] of [
    [["p2"], false], [["p2", "p3"], false], [["p2", "p4"], true], [["p2", "p3", "p4"], false],
  ]) {
    const { h } = await grid(null, ids);
    assert.equal(offered(h), expected, ids.join());
  }
});

test("the preview shows the program's text and writes nothing", async () => {
  const { h, srv } = await grid();
  const before = cellIds(h);
  await press(h);
  assert.deepEqual(clocks(srv).map((e) => [e.method, e.body]),
    [["POST", { fotos: ["p2", "p4"], aplicar: false }]]);
  assert.equal(asking(h), true);
  assert.equal(h.el("modal-reach-text").textContent, TEXT);
  assert.equal(h.el("btn-modal-confirm").textContent, "Acertar a ordem");
  assert.equal(hidden(h, "modal-option-row"), true);
  assert.deepEqual(cellIds(h), before);
});

for (const how of ["button", "Escape"]) {
  test(`cancelling by ${how} changes nothing and gives the focus back`, async () => {
    const { h, srv } = await grid();
    const before = cellIds(h);
    await press(h);
    if (how === "button") await h.el("btn-modal-cancel").emit("click");
    else await keyWith(h, "Escape");
    await later();
    assert.equal(asking(h), false);
    assert.equal(applies(srv).length, 0);
    assert.deepEqual(cellIds(h), before);
    assert.deepEqual(picked(h), ["p2", "p4"]);
    assert.equal(h.doc.activeElement, h.el("btn-clock"));
  });
}

test("confirming applies once, even clicked twice, and keeps marks and place", async () => {
  const { h, srv } = await grid();
  h.el("btn-clock").focus();
  h.el("btn-clock").emit("click");
  h.el("btn-clock").emit("click");
  await later();
  assert.equal(clocks(srv).length, 1);
  h.el("btn-modal-confirm").emit("click");
  h.el("btn-modal-confirm").emit("click");
  await later();
  assert.deepEqual(applies(srv).map((e) => e.body), [{ fotos: ["p2", "p4"], aplicar: true }]);
  assert.deepEqual(cellIds(h).slice(0, 4), ["p4", "p5", "p6", "p1"]);
  assert.deepEqual(picked(h).sort(), ["p2", "p4"]);
  assert.equal(h.el("bulk-result-text").textContent, DONE);
  assert.equal(hidden(h, "bulk-result"), false);
  assert.equal(hidden(h, "btn-bulk-undo"), false);
  /* the screen's usual place after a change: the bar that says what happened */
  assert.equal(h.doc.activeElement, h.el("btn-bulk-close"));
});

test("when nothing changed, no Desfazer is offered for an older action", async () => {
  const { h } = await grid((entry, ref) => answer(entry.body.aplicar
    ? { aplicado: true, texto: SAME, grupos_mudam: 0, state: { ...ref.data, session_id: "s" } }
    : { texto: SAME, grupos_mudam: 0 }));
  await press(h);
  await confirm(h);
  assert.equal(h.el("bulk-result-text").textContent, SAME);
  assert.equal(hidden(h, "btn-bulk-undo"), true);
});

test("a refusal shows the program's text and asks nothing", async () => {
  const erro = "Uma das fotos não tem a hora em que foi tirada.";
  const { h } = await grid(() => ({ status: 400, body: { erro } }));
  await press(h);
  assert.equal(asking(h), false);
  assert.equal(banner(h), erro);
  assert.equal(h.doc.activeElement, h.el("btn-clock"));
  assert.equal(h.el("btn-clock").disabled, false);
});

test("marks changed while the preview was on its way: no question", async () => {
  const wait = deferred();
  const { h } = await grid(() => wait.promise);
  await press(h);
  assert.equal(h.el("btn-clock").disabled, true);
  await cellClick(h, "p5", { ctrlKey: true });
  wait.resolve(answer());
  await later();
  assert.equal(asking(h), false);
});

test("marks changed between preview and confirm: nothing is applied", async () => {
  const { h, srv } = await grid();
  await press(h);
  await cellClick(h, "p4", { ctrlKey: true });
  await cellClick(h, "p5", { ctrlKey: true });
  await confirm(h);
  assert.equal(applies(srv).length, 0);
  assert.match(banner(h), /ordem não mudou/);
});

let other = null;
test("another ensaio between preview and confirm: nothing is applied", async () => {
  const { h, srv } = await grid(null, ["p2", "p4"], {
    undo: async () => ({ status: 200, body: { ...structuredClone(other), session_id: "o" } }),
  });
  other = h.data;
  h.data.summary.can_undo = true;
  await press(h);
  await h.el("btn-bulk-undo").emit("click");  /* any answer that brings another ensaio */
  await later();
  await cellClick(h, "p2");
  await cellClick(h, "p4", { ctrlKey: true });
  assert.equal(offered(h), true, "the same two are marked in the other ensaio");
  assert.equal(asking(h), true);
  await confirm(h);
  assert.equal(applies(srv).length, 0);
});

for (const [what, failure] of [
  ["network", () => { throw new TypeError("offline"); }],
  ["not saved", () => ({ status: 503, body: { erro: "Não foi possível salvar.", nao_salvo: true } })],
]) {
  test(`${what} failure while applying: says so and reads the ensaio again`, async () => {
    const { h, srv } = await grid((entry) => (entry.body.aplicar ? failure() : answer()));
    await press(h);
    const reads = () => h.fetchLog.filter(
      (e) => e.path === "/api/sessions/s" && e.method === "GET").length;
    const before = reads();
    await confirm(h);
    assert.equal(applies(srv).length, 1);
    assert.match(banner(h), /Não foi possível/);
    assert.equal(reads(), before + 1);
    assert.equal(h.el("btn-clock").disabled, false);
  });
}

test("Enter on the button does not fall to the grid or to the sum bar", async () => {
  const { h } = await grid();
  await keyWith(h, "=");
  assert.equal(hidden(h, "sum-bar"), false);
  let stopped = false;
  await h.el("btn-clock").emit("keydown", { key: "Enter", stopPropagation() { stopped = true; } });
  assert.equal(stopped, true);
});

test("the photo she was on stays in sight in the new order", async () => {
  const { h, srv } = await grid(null, ["p2", "p4"]);
  const box = h.el("ov-grid");
  box.clientWidth = 200;  /* one photo per row */
  box.clientHeight = 200;
  box.scrollTop = 0;
  h.el("ov-size").value = "160";
  await h.el("ov-size").emit("input");
  await settle();
  await press(h);
  await confirm(h);
  assert.equal(srv.of(/^overview$/).at(-1).q.so_ids, "1");
  /* p2 went from the 2nd row to the 5th: the grid scrolled down to it */
  assert.ok(box.scrollTop > 400, `scrollTop ${box.scrollTop}`);
});

test("a marked photo that could not be read hides the button", async () => {
  const { h } = await grid(null, ["p4", "x1"]);
  assert.deepEqual(picked(h).sort(), ["p4", "x1"]);
  assert.equal(offered(h), false);
});

/* ---- the "Salvo" of the top bar follows the apply, never the preview ---- */
const saved = (h) => h.el("save-state").textContent;
const notSaved = { status: 503, body: { erro: "Não foi possível salvar. Tente.", nao_salvo: true } };

test("the preview is not a save", async () => {
  const wait = deferred();
  const { h } = await grid(() => wait.promise);
  const before = saved(h);
  await press(h);
  assert.equal(saved(h), before);
  assert.notEqual(saved(h), "Salvando…");
  wait.resolve(notSaved);
  await later();
  assert.notEqual(saved(h), "Não foi possível salvar");
  assert.equal(hidden(h, "btn-save-retry"), true);
});

test("applying says Salvando until the program answers", async () => {
  const wait = deferred();
  const { h } = await grid((entry) => (entry.body.aplicar ? wait.promise : answer()));
  await press(h);
  await confirm(h);
  assert.equal(saved(h), "Salvando…");
  wait.resolve(answer({ aplicado: true, texto: DONE, state: { ...h.data, session_id: "s" } }));
  await later();
  assert.match(saved(h), /^Salvo/);
});

test("not saved: offered to try again, and trying again applies", async () => {
  let fail = true;
  const { h, srv } = await grid((entry, ref) => {
    if (!entry.body.aplicar) return answer();
    if (fail) return notSaved;
    reorder(ref);
    return answer({ aplicado: true, texto: DONE, state: { ...ref.data, session_id: "s" } });
  });
  await press(h);
  await confirm(h);
  assert.equal(saved(h), "Não foi possível salvar");
  assert.equal(hidden(h, "btn-save-retry"), false);
  assert.equal(banner(h), notSaved.body.erro);
  fail = false;
  await h.el("btn-save-retry").emit("click");
  await later();
  assert.deepEqual(applies(srv).map((e) => e.body),
    [{ fotos: ["p2", "p4"], aplicar: true }, { fotos: ["p2", "p4"], aplicar: true }]);
  assert.deepEqual(cellIds(h).slice(0, 4), ["p4", "p5", "p6", "p1"]);
  assert.match(saved(h), /^Salvo/);
  assert.equal(hidden(h, "btn-save-retry"), true);
  assert.equal(banner(h), "Pronto, está salvo.");
});

/* Measured in Chrome: at 1280x720 the bar with this button does not fit in one line. */
test("with the button, the bar of the marked ones breaks instead of cutting", () => {
  const css = fs.readFileSync("fotolote/static/css/50-visao-geral.css", "utf8");
  assert.match(css, /\n\.selection-bar:has\(#btn-clock:not\(\.hidden\)\) \{\s*flex-wrap: wrap;/);
  /* the file name takes what is left, so where it fitted nothing changes */
  assert.match(css, /#btn-clock:not\(\.hidden\)\) \.sel-source \{\s*flex: 1 1 0;/);
});
