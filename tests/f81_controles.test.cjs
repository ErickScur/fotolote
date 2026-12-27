/* F81: the light and colour controls drive the drawing engine. The engine, the animation frame
   and the route of the base are stand-ins here; the card itself is proven in Edge. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* Put in the place of the engine: the same names, answered by `window.motorFalso`. The route of
   the base is answered there too, everything else goes to the simulated server. */
const STUB = `
  const motorGrafico = {
    disponivel: () => Boolean(window.motorFalso && window.motorFalso.on),
    carregar: (c, h, b) => window.motorFalso.carregar(c, h, b),
    desenhar: (c) => window.motorFalso.desenhar(c),
    soltar: () => { if (window.motorFalso) window.motorFalso.soltar(); },
  };
  const requestAnimationFrame = (fn) => { window.motorFalso.frames.push(fn); return 1; };
  const fetch = (p, o) => (/\\/base\\//.test(p)
    ? window.motorFalso.base(p, o) : globalThis.fetch(p, o));
`;
const ZOOM_STANDIN = "\n  function viewerWantsDetail() {"
  + " return state.zoom > 100 && state.currentStep === 2; }\n";
/* The calls to call off what the zoom prepares are counted. */
const CANCEL_COUNT = "\n  viewerPrepareCancel = ((real) => function () {"
  + " if (window.motorFalso) window.motorFalso.cancels += 1; return real(); })"
  + "(viewerPrepareCancel);\n";
const fakeFs = Object.assign({}, fs, {
  readFileSync(path, encoding) {
    if (/18-motor-grafico\.js$/.test(path)) return STUB;
    const text = fs.readFileSync(path, encoding);
    if (/80-zoom\.js$/.test(path) && !/function viewerWantsDetail/.test(text)) {
      return text + ZOOM_STANDIN + CANCEL_COUNT;
    }
    if (/80-zoom\.js$/.test(path)) return text + CANCEL_COUNT;
    return text;
  },
});

const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, slide";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => {
  if (name === "node:test") return { test() {} };
  return name === "node:fs" ? fakeFs : require(name);
});
const { deferred, settle, sleep, overview, ovData, cellClick, slide } = page;

const later = async (ms = 250) => {
  await sleep(ms);
  await settle();
};
const shown = (h) => !h.el("canvas-after").classList.contains("hidden");

function engine() {
  const motor = {
    on: true, frames: [], asked: [], loaded: [], drawn: [], freed: 0, fails: false, hold: null,
    cancels: 0, refuses: false, status: 200,
    carregar(_canvas, header) { motor.loaded.push(header); return !motor.refuses; },
    desenhar(controls) {
      if (motor.fails) return false;
      motor.drawn.push(controls);
      return true;
    },
    soltar() { motor.freed += 1; },
    async base(path, options) {
      motor.asked.push({ path, body: JSON.parse(options.body) });
      const answer = {
        ok: motor.status === 200,
        headers: { get: () => JSON.stringify({ v: 1, photo: path.split("/").pop() }) },
        arrayBuffer: async () => new ArrayBuffer(6),
      };
      if (motor.hold) await motor.hold.promise;
      return answer;
    },
    /* one turn of the screen */
    async frame() {
      motor.frames.splice(0).forEach((fn) => fn());
      await settle();
    },
  };
  return motor;
}

async function bench(over = {}) {
  const { h, srv } = await overview({}, ovData, {});
  const motor = engine();
  Object.assign(motor, over);
  h.win.motorFalso = motor;
  h.el("canvas-after").classList.add("hidden");
  await cellClick(h, "p2");
  await h.el("btn-view-photo").emit("click");
  await settle();
  await later();
  return { h, srv, motor };
}

/* She moves a control without letting go. */
const move = (h, value, name = "shadows") => slide(h, name, value, false);
async function release(h, name = "shadows") {
  await h.el(`ctrl-${name}`).emit("pointerup");
  await later(20);
}
async function zoomTo(h, value) {
  h.el("zoom-range").value = String(value);
  await h.el("zoom-range").emit("input");
  await h.el("zoom-range").emit("change");
  await later();
}

test("the base of the open photo is asked once, when it settles", async () => {
  const { motor } = await bench();
  assert.equal(motor.asked.length, 1);
  assert.match(motor.asked[0].path, /^\/api\/sessions\/s\/base\/p2$/);
  assert.equal("tamanho" in motor.asked[0].body, false);
  assert.ok(motor.asked[0].body.controls);
  assert.deepEqual(motor.loaded.map((x) => x.photo), ["p2"]);
});

test("sixty moves: one drawing a frame with the last position, nothing asked", async () => {
  const { h, motor } = await bench();
  for (let i = 1; i <= 60; i++) await move(h, i);
  await later(100);
  assert.equal(h.drafts.length, 0, "nothing goes to the server during the drag");
  assert.equal(motor.frames.length, 1, "no line of frames");
  await motor.frame();
  assert.equal(motor.drawn.length, 1);
  assert.equal(motor.drawn[0].shadows, 0.6);
  assert.equal(shown(h), true);
  assert.equal(motor.asked.length, 1);

  const before = h.el("img-after").src;
  await release(h);
  assert.equal(h.drafts.length, 1);
  assert.equal("ultimo_vale" in h.drafts[0].body, false, "the complete picture");
  assert.equal(h.drafts[0].body.controls.shadows, 0.6);
  assert.notEqual(h.el("img-after").src, before);
  assert.equal(shown(h), false, "the picture of the server took its place");
});

test("she moves again before the picture arrives: it does not cover the canvas", async () => {
  const { h, motor } = await bench();
  await move(h, 10);
  await motor.frame();
  h.mode("pending");
  await release(h);
  await move(h, 30);
  await motor.frame();
  const before = h.el("img-after").src;
  h.pending[0].resolve({ ok: true, blob: async () => ({}) });
  await later(20);
  assert.equal(h.el("img-after").src, before);
  assert.equal(shown(h), true);
});

test("the canvas leaves only after the picture is painted", async () => {
  const { h, motor } = await bench();
  await move(h, 10);
  await motor.frame();
  h.decode("hold");
  await release(h);
  h.decodes.shift().resolve();
  await later(20);
  assert.equal(shown(h), true, "still decoding in the page");
  h.decodes.shift().resolve();
  await later(20);
  assert.equal(shown(h), false);
});

test("the card fails in the middle: the server takes the last position", async () => {
  const { h, motor } = await bench();
  await move(h, 10);
  await motor.frame();
  motor.fails = true;
  await move(h, 40);
  await motor.frame();
  await later(20);
  assert.equal(shown(h), false);
  assert.equal(h.drafts.at(-1).body.controls.shadows, 0.4);
  assert.equal(h.drafts.at(-1).body.ultimo_vale, true);
  await move(h, 50);
  await later(100);
  assert.equal(h.drafts.at(-1).body.controls.shadows, 0.5);
  await release(h);
  await later();
  assert.equal(motor.asked.length, 1, "the same base is not fetched for a card that fails");
});

test("the context is lost while she holds the control: the server answers", async () => {
  const { h, motor } = await bench();
  await move(h, 10);
  await motor.frame();
  await h.el("canvas-after").emit("webglcontextlost");
  await later(20);
  assert.equal(shown(h), false);
  assert.equal(h.drafts.at(-1).body.controls.shadows, 0.1);
});

test("another photo while the base is on its way: the late answer is thrown away", async () => {
  const hold = deferred();
  const { h, motor } = await bench({ hold });
  assert.equal(motor.asked.length, 1);
  motor.hold = null;
  await h.key("ArrowRight");
  await later();
  hold.resolve();
  await later();
  assert.deepEqual(motor.loaded.map((x) => x.photo), ["p3"]);
});

test("zoom at 200%: the base and every picture come in the size of the zoom", async () => {
  const { h, motor } = await bench();
  await zoomTo(h, 200);
  assert.equal(motor.asked.at(-1).body.tamanho, "detalhe");
  await move(h, 20);
  await motor.frame();
  assert.equal(shown(h), true);
  await release(h);
  assert.deepEqual(h.drafts.map((d) => d.body.tamanho), ["detalhe"]);
});

test("zoom without the card: the drafts come in the size of the zoom", async () => {
  const { h } = await bench({ on: false });
  await zoomTo(h, 200);
  await move(h, 20);
  await later(20);
  assert.deepEqual(h.drafts.map((d) => d.body.tamanho), ["detalhe"]);
});

test("without the card the first move does not wait for the pace", async () => {
  const { h, motor } = await bench({ on: false });
  await move(h, 20);
  await sleep(15);
  await settle();
  assert.equal(h.drafts.length, 1);
  assert.equal(h.drafts[0].body.ultimo_vale, true);
  assert.equal(motor.asked.length, 0);
});

test("several marked: a tap is drawn on the canvas, the complete picture comes after", async () => {
  const { h, motor } = await bench();
  const thumbs = h.el("filmstrip-track").children.filter((c) => c.attrs["data-photo"]);
  await thumbs[2].emit("click", { ctrlKey: true });
  await later(20);
  const drafts = h.drafts.length;
  await h.key("=");
  await motor.frame();
  assert.equal(h.drafts.length, drafts);
  assert.equal(shown(h), true);
  assert.equal(motor.drawn.at(-1).exposure_ev, 0.6, "actual plus difference");
  assert.equal(h.el("ctrl-exposure").value, "0.5");
  await later(450);
  assert.equal(h.drafts.length, drafts + 1);
  assert.equal(shown(h), false);
});

test("the canvas sits after the photo, out of the focus and of the screen reader", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const canvas = /<img id="img-after"[^>]*>\s*(<canvas id="canvas-after"[^>]*>)/.exec(html);
  assert.ok(canvas);
  assert.match(canvas[1], /aria-hidden="true"/);
  assert.match(canvas[1], /class="hidden"/);
  assert.doesNotMatch(canvas[1], /tabindex/);
});

/* An answer of the server held until the test lets it go. */
const answer = async (h, at) => {
  h.pending[at].resolve({ ok: true, blob: async () => ({}) });
  await later(20);
};

test("at 100% the hidden picture is not drafted; letting go asks the complete one", async () => {
  const { h } = await bench({ on: false });
  await h.el("btn-detail-view").emit("click");
  await later(20);
  await move(h, 20);
  await later(100);
  assert.equal(h.drafts.length, 0);
  await release(h);
  assert.equal(h.drafts.length, 1);
  assert.equal("ultimo_vale" in h.drafts[0].body, false);
});

test("zoom while the complete picture is on its way: the small one never ends on show",
  async () => {
    const { h } = await bench({ on: false });
    h.mode("pending");
    await move(h, 20);
    await later(20);
    await release(h);
    await answer(h, 0);
    await zoomTo(h, 200);
    const before = h.el("img-after").src;
    await answer(h, 1);
    assert.equal(h.el("img-after").src, before, "the 1024 answer is thrown away");
    assert.equal(h.drafts.at(-1).body.tamanho, "detalhe", "asked again in the size of the zoom");
    assert.equal("ultimo_vale" in h.drafts.at(-1).body, false);
    await answer(h, 2);
    assert.notEqual(h.el("img-after").src, before);
    assert.equal(h.drafts.length, 3);
  });

test("zoom while a light draft is on its way: its small picture is thrown away", async () => {
  const { h } = await bench({ on: false });
  h.mode("pending");
  await move(h, 20);
  await later(20);
  await zoomTo(h, 200);
  const before = h.el("img-after").src;
  await answer(h, 0);
  assert.equal(h.el("img-after").src, before);
  await release(h);
  assert.equal(h.drafts.at(-1).body.tamanho, "detalhe");
});

/* The next photo, whose own pictures have not come yet: the strip's small one is on show. */
async function coldPhoto(h) {
  h.mode("pending");
  /* a new revision: the picture asked ahead no longer serves, the small one still does */
  h.data.photos.find((p) => p.id === "p3").recipe_revision_id = 9;
  await h.key("ArrowRight");
  await settle();
  assert.equal(h.el("img-after").classList.contains("provisional"), true);
}

test("she drags a photo that is still the small picture: the card draws it", async () => {
  const { h, motor } = await bench();
  await coldPhoto(h);
  await move(h, 20);
  await later(20);
  assert.equal(motor.asked.length, 2, "asked without waiting for her to stop");
  await motor.frame();
  assert.equal(shown(h), true);
  assert.equal(motor.drawn.at(-1).shadows, 0.2);
  assert.equal(h.drafts.length, 0);
});

test("the base arrives in the middle of the drag: the canvas takes over without a release",
  async () => {
    const hold = deferred();
    const { h, motor } = await bench();
    motor.hold = hold;
    await coldPhoto(h);
    await move(h, 10);
    await later(200);
    assert.equal(h.drafts.length, 1, "the server draws while the base is not there");
    await move(h, 30);
    hold.resolve();
    await later(20);
    await motor.frame();
    assert.equal(shown(h), true);
    assert.equal(motor.drawn.at(-1).shadows, 0.3);
    const asked = h.drafts.length;
    await move(h, 40);
    await later(100);
    assert.equal(h.drafts.length, asked);
    assert.equal(motor.asked.length, 2);
  });

test("a photo just opened has its base asked before its pictures come", async () => {
  const { h, motor } = await bench();
  await coldPhoto(h);
  await later();
  assert.equal(motor.asked.length, 2);
});

test("a refused base is not asked again at every movement", async () => {
  const { h, motor } = await bench({ status: 500 });
  for (let i = 1; i <= 5; i++) await move(h, i);
  await release(h);
  await later();
  assert.equal(motor.asked.length, 1);
});

test("a card that does not take the base twice is left alone", async () => {
  const { h, motor } = await bench({ refuses: true });
  for (let i = 1; i <= 4; i++) {
    await move(h, i);
    await release(h);
    await later();
  }
  for (const key of ["ArrowRight", "ArrowLeft", "ArrowRight"]) {
    await h.key(key);
    await later();
  }
  assert.equal(motor.asked.length, 2);
});

test("she moves again while the picture is being painted: the canvas stays", async () => {
  const { h, motor } = await bench();
  await move(h, 10);
  await motor.frame();
  h.decode("hold");
  await release(h);
  h.decodes.shift().resolve();
  await later(20);
  await move(h, 30);
  h.decodes.shift().resolve();
  await later(20);
  assert.equal(shown(h), true);
});

test("every movement calls off what the zoom was preparing", async () => {
  const { h, motor } = await bench();
  const before = motor.cancels;
  await move(h, 10);
  await move(h, 20);
  assert.equal(motor.cancels - before, 2);
});
