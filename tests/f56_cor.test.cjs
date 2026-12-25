/* F56: Contraste, Matiz and Vibração on the screen, and the white point picker. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide, winEmit, "
  + "sizeViewer, loaded, drawn, vpOf";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide } = page;
const { sizeViewer, loaded, drawn, vpOf } = page;

const HTML = fs.readFileSync("fotolote/static/index.html", "utf8");
const NEW = ["contrast", "tint", "vibrance"];
const ZEROS = { contrast: 0, tint: 0, vibrance: 0 };
const banner = (h) => h.el("status-banner").textContent;
const saves = (srv) => srv.of(/^photos\/[^/]+\/autosave$/);
const picks = (srv) => srv.of(/^photos\/[^/]+\/white-point$/);
const later = async (ms = 20) => {
  await sleep(ms);
  await settle();
};

function section(id) {
  const from = HTML.indexOf(`<details id="${id}"`);
  return HTML.slice(from, HTML.indexOf("</details>", from));
}

function routes(extra = {}) {
  return {
    "selection/preview-apply": async () => ({
      status: 200, body: { texto: "2 fotos vão mudar.", plano: "p" },
    }),
    "selection/apply": async () => ({ status: 200, body: { alteradas: 2, texto: "Prontas." } }),
    "photos/p2/white-point": async () => ({
      status: 200, body: { temperature: 0.1234, tint: -0.2, limitado: false },
    }),
    ...extra,
  };
}

async function bench(at = "p2", over = {}, prepare = ovData) {
  const { h, srv } = await overview({}, prepare, routes(over));
  await cellClick(h, at);
  await h.el("btn-view-photo").emit("click");
  await settle();
  sizeViewer(h, { before: [1600, 1000], after: [1600, 1000] });
  await loaded(h);
  return { h, srv };
}

async function tap(h, key, extra = {}) {
  await keyWith(h, key, extra);
  for (const f of h.listeners.keyup || []) f({ key });
  await later(2);
}

/* A click (or a drag to `to`) on one side, at fractions of the viewport. */
async function press(h, x, y, { pane = "after", to } = {}) {
  const vp = vpOf(h, pane);
  const at = (a, b) => ({ button: 0, pointerId: 1, clientX: a, clientY: b });
  await vp.emit("pointerdown", at(x, y));
  if (to) await vp.emit("pointermove", at(...to));
  await vp.emit("pointerup", at(...(to || [x, y])));
  await later(2);
}

const button = async (h) => {
  await h.el("btn-white-point").emit("click");
  await settle();
};
const pressed = (h) => h.el("btn-white-point").attrs["aria-pressed"];

test("Contraste is in Luz; Matiz, green to magenta, and Vibração are in Cor", () => {
  const light = section("sec-light");
  const colour = section("sec-color");
  assert.match(light, /id="ctrl-contrast" type="range" min="-100" max="100" step="1" value="0"/);
  for (const name of ["tint", "vibrance"]) {
    assert.match(colour, new RegExp(`id="ctrl-${name}"[^>]* min="-100" max="100"`));
  }
  assert.match(light, />Contraste<\/label>/);
  assert.match(colour, />Matiz<\/label>/);
  assert.match(colour, />Vibração<\/label>/);
  assert.match(colour, /id="tint-scale"[^>]*><span>Verde<\/span><span>Magenta<\/span>/);
  assert.match(colour, /id="btn-white-point"[^>]*>Acertar pelo branco</);
  const css = fs.readFileSync("fotolote/static/css/40-bancada.css", "utf8");
  assert.match(css, /\.tint-track \{[^}]*linear-gradient\(90deg,/);
  assert.match(css, /picking-white \{[^}]*cursor: crosshair/);
});

for (const name of NEW) {
  test(`${name}: she moves it, it is saved alone, and a double click brings zero`, async () => {
    const { h, srv } = await bench("p3");
    await slide(h, name, -40);
    await later();
    assert.deepEqual(saves(srv).at(-1).body.controls, { [name]: -0.4 });
    assert.equal(h.el(`out-${name}`).textContent, "-40");
    await h.el(`lbl-${name}`).emit("dblclick");
    await later();
    assert.deepEqual(saves(srv).at(-1).body.controls, { [name]: 0 });
    assert.equal(h.el(`ctrl-${name}`).value, "0");
  });
}

test("Zerar tudo sends the three as zero", async () => {
  const { h, srv } = await bench("p3", {}, (h) => {
    ovData(h);
    h.data.photos[2].controls = { contrast: 0.3, tint: 0.2, vibrance: 0.5 };
  });
  assert.equal(h.el("ctrl-vibrance").value, "50", "the photo shows its own");
  await h.el("btn-reset-controls").emit("click");
  await later();
  const sent = saves(srv).at(-1).body.controls;
  for (const name of NEW) assert.equal(sent[name], 0, name);
  for (const name of NEW) assert.equal(h.el(`ctrl-${name}`).value, "0", name);
});

test("to the group and to all, the three go even at zero", async () => {
  const { h, srv } = await bench("p3", {
    "all/preview-apply": async () => ({ status: 200, body: { parado: true, texto: "Parado." } }),
  });
  h.presets(async () => ({ status: 200, body: { modelos: [], sugestoes: {} } }));
  h.el("apply-mode-copiar").checked = true;
  await h.el("apply-mode-copiar").emit("change");
  await h.el("btn-apply-group").emit("click");
  await later();
  const group = h.bodies.find((b) => /groups\/g\/preview-apply$/.test(b.path));
  const groupBody = group ? group.body : srv.of(/^groups\/g\/preview-apply$/)[0].body;
  for (const name of NEW) assert.equal(groupBody.controls[name], 0, `group ${name}`);
  await h.el("btn-modal-cancel").emit("click");

  h.el("all-options").open = true;
  h.el("all-fields").querySelectorAll = () =>
    h.el("all-fields").children.map((label) => label.children[0]);
  await h.el("all-options").emit("toggle");
  await later();
  await h.el("btn-all-preview").emit("click");
  await later();
  const all = srv.of(/^all\/preview-apply$/)[0].body;
  for (const name of NEW) assert.equal(all.controls[name], 0, `all ${name}`);
  const words = h.el("all-fields").children.map((label) => label.children[1].textContent);
  for (const said of ["Contraste: 0", "Matiz: 0", "Vibração: 0"]) {
    assert.ok(words.includes(said), said);
  }
});

test("V repeats the three, zero included", async () => {
  const { h, srv } = await bench("p3", {}, (h) => {
    ovData(h);
    h.data.photos[1].controls = { contrast: 0.3, tint: -0.1 };
    h.data.photos[2].controls = { vibrance: 0.5 };
  });
  await tap(h, "v");
  await later();
  const sent = saves(srv).at(-1).body.controls;
  assert.equal(sent.contrast, 0.3);
  assert.equal(sent.tint, -0.1);
  assert.equal(sent.vibrance, 0);
});

test("the keys walk in the order of the screen and reach the three", async () => {
  const { h, srv } = await bench("p3");
  for (let i = 0; i < 5; i++) await tap(h, ".");
  await tap(h, "=");
  await later();
  assert.equal(h.el("ctrl-contrast").value, "5");
  await tap(h, ".");
  await tap(h, ".");
  await tap(h, "-", { shiftKey: true });
  await later();
  assert.equal(h.el("ctrl-tint").value, "-20");
  await tap(h, ".");
  await tap(h, "=");
  await later();
  assert.equal(h.el("ctrl-vibrance").value, "5");
  assert.deepEqual(saves(srv).at(-1).body.controls, { vibrance: 0.05 });
  await tap(h, ".");
  assert.equal(h.el("lbl-exposure").classList.contains("ctrl-active"), true);
});

test("several marked: the three add up", async () => {
  const { h, srv } = await overview({}, ovData, routes());
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await tap(h, ",");
  await tap(h, "=");
  await tap(h, ",");
  await tap(h, "-");
  await tap(h, ",");
  await tap(h, ",");
  await tap(h, "=");
  assert.equal(h.el("sum-text").textContent,
    "Somar às 2 marcadas: Contraste +5, Matiz -5, Vibração +5");
  await tap(h, "Enter");
  await later();
  assert.deepEqual(srv.of(/^selection\/apply$/)[0].body.controls,
    { contrast: 0.05, tint: -0.05, vibrance: 0.05 });
});

test("in black and white Vibração is off, and comes back with the colour", async () => {
  const { h, srv } = await bench("p3");
  await h.el("btn-bw-toggle").emit("click");
  await later();
  assert.equal(h.el("ctrl-vibrance").disabled, true);
  assert.equal(h.el("ctrl-tint").disabled, false);
  const before = saves(srv).length;
  await tap(h, ",");
  await tap(h, "=");
  await later();
  assert.equal(h.el("ctrl-vibrance").value, "0");
  assert.equal(saves(srv).length, before);
  await h.el("btn-bw-toggle").emit("click");
  await later();
  assert.equal(h.el("ctrl-vibrance").disabled, false);
});

test("white point: the click on the photo asks with its place and saves the two once",
  async () => {
    const { h, srv } = await bench();
    await button(h);
    assert.equal(pressed(h), "true");
    assert.match(banner(h), /algo branco/);
    const r = drawn(h, "after");
    await press(h, r.left + r.w * 0.25, r.top + r.h * 0.75);
    await later();
    assert.equal(picks(srv).length, 1);
    assert.equal(picks(srv)[0].method, "POST");
    assert.deepEqual(picks(srv)[0].body, { x: 0.25, y: 0.75 });
    assert.equal(saves(srv).length, 1, "one step of Undo");
    assert.deepEqual(saves(srv)[0].body.controls, { temperature: 0.12, tint: -0.2 });
    assert.equal(h.el("ctrl-temperature").value, "12");
    assert.equal(h.el("ctrl-tint").value, "-20");
    assert.equal(h.el("zoom-value").textContent, "Inteira", "the click did not zoom");
    assert.equal(pressed(h), "false");
    assert.equal(banner(h), "");
  });

test("white point: with zoom the place is the one of the photo; a drag only moves it",
  async () => {
    const { h, srv } = await bench();
    h.el("zoom-range").value = "300";
    await h.el("zoom-range").emit("input");
    await settle();
    await button(h);
    const start = drawn(h, "after");
    await press(h, 300, 250, { to: [250, 200] });
    assert.equal(picks(srv).length, 0);
    assert.notEqual(drawn(h, "after").left, start.left, "the drag still moves the photo");
    assert.equal(pressed(h), "true");
    const r = drawn(h, "after");
    await press(h, 300, 250);
    await later();
    const { x, y } = picks(srv)[0].body;
    assert.ok(Math.abs(x - (300 - r.left) / r.w) < 1e-3, `x ${x}`);
    assert.ok(Math.abs(y - (250 - r.top) / r.h) < 1e-3, `y ${y}`);
    assert.equal(h.el("zoom-value").textContent, "×3,0");
  });

test("white point: outside the photo nothing happens; Esc and the button give up", async () => {
  const { h, srv } = await bench();
  await button(h);
  await press(h, 300, 2);  /* above the landscape photo */
  assert.equal(picks(srv).length, 0);
  assert.equal(pressed(h), "true");
  await keyWith(h, "Escape");
  assert.equal(pressed(h), "false");
  assert.equal(banner(h), "");
  await press(h, 300, 250);
  assert.equal(picks(srv).length, 0, "back to the ordinary click");
  assert.notEqual(h.el("zoom-value").textContent, "Inteira");
  await button(h);
  await button(h);
  assert.equal(pressed(h), "false");
});

test("white point: another photo gives up", async () => {
  const { h, srv } = await bench();
  await button(h);
  await tap(h, "ArrowRight");
  await later();
  assert.equal(pressed(h), "false");
  await press(h, 300, 250);
  assert.equal(picks(srv).length, 0);
});

for (const [how, leave] of [
  ["another photo", (h) => tap(h, "ArrowRight")],
  ["Esc", (h) => keyWith(h, "Escape")],
  ["the button", button],
]) {
  test(`white point: an answer that comes after ${how} is thrown away`, async () => {
    const held = deferred();
    const { h, srv } = await bench("p2", {
      "photos/p2/white-point": async () => {
        await held.promise;
        return { status: 200, body: { temperature: 0.5, tint: 0.5, limitado: true } };
      },
    });
    await button(h);
    await press(h, 300, 250);
    assert.equal(picks(srv).length, 1);
    await leave(h);
    await later();
    held.resolve();
    await later();
    assert.equal(saves(srv).length, 0);
    assert.doesNotMatch(banner(h), /limite/);
  });
}

test("white point: says when it hit the limit, and the refusal comes as written", async () => {
  let tries = 0;
  const { h, srv } = await bench("p2", {
    "photos/p2/white-point": async () => (++tries === 1
      ? { status: 200, body: { temperature: 1, tint: 1, limitado: true } }
      : { status: 400, body: { erro: "Esse ponto está estourado." } }),
  });
  await button(h);
  await press(h, 300, 250);
  await later();
  assert.match(banner(h), /limite/);
  await button(h);
  await press(h, 300, 250);
  await later();
  assert.equal(banner(h), "Esse ponto está estourado.");
  assert.equal(saves(srv).length, 1);
});

test("white point: waits for the save on its way", async () => {
  const held = deferred();
  const { h, srv } = await bench("p2", {
    "photos/p2/autosave": async () => {
      await held.promise;
      return null;
    },
  });
  await slide(h, "exposure", 1);
  await button(h);
  await press(h, 300, 250);
  await later();
  assert.equal(picks(srv).length, 0);
  held.resolve();
  await later();
  assert.equal(picks(srv).length, 1);
});

test("white point: with turn or crop only the adjusted side serves", async () => {
  const { h, srv } = await bench("p2", {}, (h) => {
    ovData(h);
    h.data.photos[1].geometria = { rotate_deg: 0, crop: [0.1, 0.1, 0.9, 0.9] };
  });
  await button(h);
  await press(h, 300, 250, { pane: "before" });
  assert.equal(picks(srv).length, 0);
  assert.equal(pressed(h), "true");
  assert.match(banner(h), /com os ajustes/);
  await press(h, 300, 250);
  await later();
  assert.equal(picks(srv).length, 1);
});

test("white point: an adjustment the program did not keep holds the question", async () => {
  const held = deferred();
  const { h, srv } = await bench("p2", {
    "photos/p2/autosave": async () => {
      await held.promise;
      return { status: 500, body: { erro: "Não foi possível guardar." } };
    },
  });
  await slide(h, "exposure", 1);
  await button(h);
  await press(h, 300, 250);
  held.resolve();
  await later();
  assert.equal(picks(srv).length, 0, "the server would read the photo as it was");
  assert.match(banner(h), /não foi guardado/);
});

/* Anything she does to the photo while the answer is on its way wins over it. */
const find = (root, id) => root.id === id
  ? root : (root.children || []).map((c) => find(c, id)).find(Boolean);
const MODELS = [{ id: "palco", nome: "Palco", fabrica: true }];

async function asking(prepare = () => {}) {
  const held = deferred();
  const ref = {};
  const { h, srv } = await bench("p2", {
    "photos/p2/white-point": async () => {
      await held.promise;
      return { status: 200, body: { temperature: 0.5, tint: -0.4, limitado: false } };
    },
    undo: async () => ({ status: 200, body: { ...ref.h.data, session_id: "s" } }),
  }, (h) => {
    ovData(h);
    h.data.summary.can_undo = true;
    h.data.photos[1].controls = { temperature: -0.3 };
    h.data.photos[0].controls = { exposure_ev: 0.2 };
    prepare(h);
  });
  ref.h = h;
  h.presets(async (path, method) => (method === "GET"
    ? { status: 200, body: { modelos: MODELS, sugestoes: {} } }
    : { status: 200, body: { fotos_afetadas: 1, state: h.data } }));
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  await button(h);
  await press(h, 300, 250);
  assert.equal(picks(srv).length, 1);
  const answer = async () => {
    await later();
    held.resolve();
    await later(60);
  };
  const took = () => saves(srv).filter((c) => c.body.chave === "conta-gotas").length;
  return { h, srv, answer, took };
}

for (const [what, act, cancels] of [
  ["a control moved", (h) => slide(h, "temperature", -60), true],
  ["a control still being dragged", (h) => slide(h, "temperature", -60, false), true],
  ["the keys", (h) => tap(h, "="), true],
  ["Zerar tudo", (h) => h.el("btn-reset-controls").emit("click"), true],
  ["V", (h) => tap(h, "v"), true],
  ["Preto e Branco", (h) => h.el("btn-bw-toggle").emit("click"), true],
  ["Detalhe", async (h) => {
    h.el("det-sharpen-amount").value = "70";
    await h.el("det-sharpen-amount").emit("input");
  }, true],
  ["Ctrl+Z", (h) => keyWith(h, "z", { ctrlKey: true }), false],
  ["a model", (h) => find(h.el("presets-list"), "preset-pick-palco").emit("click"), false],
  ["Só nesta foto", (h) => h.el("btn-apply-single").emit("click"), false],
]) {
  test(`white point: ${what} while it asks wins over the answer`, async () => {
    const { h, answer, took } = await asking();
    await act(h);
    await settle();
    if (cancels) assert.equal(pressed(h), "false", "given up at once");
    await answer();
    assert.equal(took(), 0);
    assert.equal(pressed(h), "false");
    assert.notEqual(h.el("ctrl-tint").value, "-40");
  });
}

test("white point: the crop tool opened while it asks throws the answer away", async () => {
  const { h, answer, took } = await asking();
  await keyWith(h, "r");
  await answer();
  assert.equal(took(), 0);
});

test("white point: another photo chosen in the grid throws the answer away", async () => {
  const { h, answer, took } = await asking();
  await keyWith(h, "g");
  await cellClick(h, "p4");
  await answer();
  assert.equal(took(), 0);
});

test("white point: a mere look at before and after keeps the answer", async () => {
  const { h, answer, took } = await asking();
  await tap(h, " ");
  await answer();
  assert.equal(took(), 1);
});

test("on a low window the panel gives room to Calor without shrinking a target", () => {
  const css = fs.readFileSync("fotolote/static/css/40-bancada.css", "utf8");
  const low = css.split("PAINEL-BAIXO-BEGIN")[1].split("PAINEL-BAIXO-END")[0];
  assert.match(low, /@media \(max-height: 800px\)/);
  assert.match(low, /#sec-light \.keys-hint \{[^}]*clip-path: inset\(50%\)/);
  assert.match(low, /#sec-light \.section-body \{[^}]*padding-top: 0/);
  assert.doesNotMatch(low, /font-size|min-height|input\[type="range"\]|display: none/);
});
