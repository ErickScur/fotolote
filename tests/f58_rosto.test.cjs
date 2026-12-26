/* F58: "Acertar pelo rosto" shares the click mode of the white point picker. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide, "
  + "sizeViewer, loaded, drawn, vpOf";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide } = page;
const { sizeViewer, loaded, drawn, vpOf } = page;

const HTML = fs.readFileSync("fotolote/static/index.html", "utf8");
const banner = (h) => h.el("status-banner").textContent;
const saves = (srv) => srv.of(/^photos\/[^/]+\/autosave$/);
const faces = (srv) => srv.of(/^photos\/[^/]+\/face-light$/);
const whites = (srv) => srv.of(/^photos\/[^/]+\/white-point$/);
const later = async (ms = 20) => {
  await sleep(ms);
  await settle();
};
const ok = (body) => async () => ({ status: 200, body });
const RISE = { exposure_ev: 0.3712, mudou: true, limitado: false };

async function bench(over = {}, prepare = () => {}) {
  const { h, srv } = await overview({}, (h) => {
    ovData(h);
    h.data.summary.can_undo = true;
    prepare(h);
  }, {
    "photos/p2/face-light": ok(RISE),
    "photos/p2/white-point": ok({ temperature: 0.1, tint: 0.2, limitado: false }),
    ...over,
  });
  await cellClick(h, "p2");
  await h.el("btn-view-photo").emit("click");
  await settle();
  sizeViewer(h, { before: [1600, 1000], after: [1600, 1000] });
  await loaded(h);
  return { h, srv };
}

async function press(h, x = 300, y = 250, pane = "after") {
  const vp = vpOf(h, pane);
  const at = { button: 0, pointerId: 1, clientX: x, clientY: y };
  await vp.emit("pointerdown", at);
  await vp.emit("pointerup", at);
  await later(2);
}

const button = async (h, id = "btn-face-light") => {
  await h.el(id).emit("click");
  await settle();
};
const pressed = (h, id = "btn-face-light") => h.el(id).attrs["aria-pressed"];

test("the button is on the title line of Luz", () => {
  const from = HTML.indexOf('<details id="sec-light"');
  const light = HTML.slice(from, HTML.indexOf("</details>", from));
  assert.match(light, /id="btn-face-light"[^>]*aria-pressed="false"[^>]*>Acertar pelo rosto</);
  const css = fs.readFileSync("fotolote/static/css/40-bancada.css", "utf8");
  assert.match(css, /#btn-face-light\[aria-pressed="true"\]/);
  /* Outside the summary (a click must not close Luz) and taking no line of its own. */
  assert.match(light, /<\/summary>\s*(<!--[^>]*-->\s*)*<button[^>]*id="btn-face-light"/);
  assert.match(css, /#btn-face-light \{[^}]*position: absolute/);
  assert.match(css, /#sec-light \{[^}]*position: relative/);
});

test("the click on the face asks with its place and saves only Exposição, once", async () => {
  const { h, srv } = await bench();
  await button(h);
  assert.equal(pressed(h), "true");
  assert.equal(pressed(h, "btn-white-point"), "false");
  assert.equal(banner(h), "Clique no rosto na foto. Esc cancela.");
  const r = drawn(h, "after");
  await press(h, r.left + r.w * 0.25, r.top + r.h * 0.75);
  await later();
  assert.equal(faces(srv).length, 1);
  assert.equal(faces(srv)[0].method, "POST");
  assert.deepEqual(faces(srv)[0].body, { x: 0.25, y: 0.75 });
  assert.equal(whites(srv).length, 0);
  assert.equal(saves(srv).length, 1, "one step of Undo");
  assert.deepEqual(saves(srv)[0].body.controls, { exposure_ev: 0.3712 });
  assert.equal(saves(srv)[0].body.chave, "rosto", "not joined to the Undo of the white one");
  assert.equal(h.el("out-exposure").textContent, "+0.37");
  assert.equal(h.el("zoom-value").textContent, "Inteira", "the click did not zoom");
  assert.equal(pressed(h), "false");
  assert.equal(banner(h), "");
});

test("the value of the program is saved even when the control only shows steps", async () => {
  const { h, srv } = await bench();
  let shown = h.el("ctrl-exposure").value;
  Object.defineProperty(h.el("ctrl-exposure"), "value", {
    get: () => shown,
    set: (v) => { shown = String(Math.round(Number(v) / 0.05) * 0.05); },
  });
  await button(h);
  await press(h);
  await later();
  assert.deepEqual(saves(srv)[0].body.controls, { exposure_ev: 0.3712 });
});

for (const [name, body, said] of [
  ["a face already lit", { exposure_ev: 0, mudou: false, limitado: false },
    "A luz deste rosto já chegou onde o clique alcança. Se quiser mais, use a Exposição."],
  ["the limit", { exposure_ev: 0.7, mudou: true, limitado: true },
    "A Exposição subiu até o limite. Se o rosto ainda estiver escuro, complete na Exposição."],
]) {
  test(`${name} is said`, async () => {
    const { h, srv } = await bench({ "photos/p2/face-light": ok(body) });
    await button(h);
    await press(h);
    await later();
    assert.equal(banner(h), said);
    assert.equal(saves(srv).length, body.mudou ? 1 : 0);
    assert.equal(pressed(h), "false");
  });
}

test("a refusal comes as written and nothing is saved", async () => {
  const { h, srv } = await bench({
    "photos/p2/face-light": async () => ({ status: 400, body: { erro: "Ponto muito escuro." } }),
  });
  await button(h);
  await press(h);
  await later();
  assert.equal(banner(h), "Ponto muito escuro.");
  assert.equal(saves(srv).length, 0);
  assert.equal(pressed(h), "false");
});

test("one mode at a time: turning one on turns the other off", async () => {
  const { h, srv } = await bench();
  await button(h);
  await button(h, "btn-white-point");
  assert.equal(pressed(h), "false");
  assert.equal(pressed(h, "btn-white-point"), "true");
  assert.match(banner(h), /algo branco/);
  await button(h);
  assert.equal(pressed(h), "true");
  assert.equal(pressed(h, "btn-white-point"), "false");
  assert.match(banner(h), /rosto/);
  await press(h);
  await later();
  assert.equal(faces(srv).length, 1);
  assert.equal(whites(srv).length, 0);
});

test("turning the other on throws away the answer on its way", async () => {
  const held = deferred();
  const { h, srv } = await bench({
    "photos/p2/face-light": async () => {
      await held.promise;
      return { status: 200, body: RISE };
    },
  });
  await button(h);
  await press(h);
  assert.equal(faces(srv).length, 1);
  await button(h, "btn-white-point");
  held.resolve();
  await later();
  assert.equal(saves(srv).length, 0);
  assert.equal(pressed(h, "btn-white-point"), "true", "the late one does not end the new mode");
  assert.match(banner(h), /algo branco/);
});

test("Esc and the button give up, with the click not made", async () => {
  const { h, srv } = await bench();
  await button(h);
  await keyWith(h, "Escape");
  assert.equal(pressed(h), "false");
  assert.equal(banner(h), "");
  await button(h);
  await button(h);
  assert.equal(pressed(h), "false");
  await press(h);
  assert.equal(faces(srv).length, 0);
});

test("waits for the save on its way", async () => {
  const held = deferred();
  const { h, srv } = await bench({
    "photos/p2/autosave": async () => {
      await held.promise;
      return null;
    },
  });
  await slide(h, "exposure", 1);
  await button(h);
  await press(h);
  await later();
  assert.equal(faces(srv).length, 0);
  held.resolve();
  await later(60);
  assert.equal(faces(srv).length, 1);
  const kept = saves(srv).filter((c) => c.body.chave === "rosto");
  assert.equal(kept.length, 1, "the answer about the saved photo is used");
  assert.deepEqual(kept[0].body.controls, { exposure_ev: 0.3712 });
});

/* Anything she does while the answer is on its way wins over it. */
for (const [what, act] of [
  ["a control moved", (h) => slide(h, "exposure", -1)],
  ["a control still being dragged", (h) => slide(h, "exposure", -1, false)],
  ["Zerar tudo", (h) => h.el("btn-reset-controls").emit("click")],
  ["another photo", (h) => keyWith(h, "ArrowRight")],
  ["Esc", (h) => keyWith(h, "Escape")],
  ["Ctrl+Z", (h) => keyWith(h, "z", { ctrlKey: true })],
  ["the crop", (h) => keyWith(h, "r")],
  ["the grid", async (h) => {
    await keyWith(h, "g");
    await cellClick(h, "p4");
  }],
  ["the button", button],
]) {
  test(`${what} while it asks wins over the answer`, async () => {
    const held = deferred();
    const ref = {};
    const { h, srv } = await bench({
      "photos/p2/face-light": async () => {
        await held.promise;
        return { status: 200, body: { exposure_ev: 0.7, mudou: true, limitado: true } };
      },
      undo: async () => ({ status: 200, body: { ...ref.h.data, session_id: "s" } }),
    });
    ref.h = h;
    await button(h);
    await press(h);
    assert.equal(faces(srv).length, 1);
    await act(h);
    await later();
    held.resolve();
    await later(60);
    assert.equal(saves(srv).filter((c) => c.body.chave === "rosto").length, 0);
    assert.equal(pressed(h), "false");
    assert.doesNotMatch(banner(h), /limite/);
  });
}
