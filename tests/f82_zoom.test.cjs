/* F82, screen side: the zoom picture prepared ahead, the view at 100% that never freezes nor
   jumps, and what the other parts of the screen ask of the viewer. Only 80-zoom and 84-detalhe
   run here; the rest of the page is made of stand-ins. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const SOURCE = ["80-zoom.js", "84-detalhe.js"]
  .map((name) => fs.readFileSync("fotolote/static/js/" + name, "utf8")).join("\n");

const settle = () => new Promise((done) => setImmediate(done));

function element(extra = {}) {
  const classes = new Set();
  const listeners = {};
  const attrs = {};
  return Object.assign({
    style: {}, src: "", value: "0", textContent: "", naturalWidth: 0, naturalHeight: 0,
    clientWidth: 0, clientHeight: 0, attrs,
    classList: {
      add: (x) => classes.add(x),
      remove: (x) => classes.delete(x),
      contains: (x) => classes.has(x),
      toggle: (x, on) => (on ? classes.add(x) : classes.delete(x)),
    },
    setAttribute: (k, v) => { attrs[k] = v; },
    getAttribute: (k) => attrs[k],
    removeAttribute(k) { if (k === "src") this.src = ""; },
    getBoundingClientRect: () => ({ left: 0, top: 0 }),
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    emit(type, event = {}) { (listeners[type] || []).forEach((fn) => fn(event)); },
    focus() {},
    blur() {},
    decode: async () => {},
  }, extra);
}

function page({ size = { largura: 6000, altura: 4000 }, natural = [1024, 683] } = {}) {
  const elements = new Map();
  const byId = (id) => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const ports = ["before", "after"].map((pane) => {
    const port = element({ clientWidth: 600, clientHeight: 600 });
    port.setAttribute("data-pane", pane);
    return port;
  });
  const timers = [];
  const calls = [];
  let urls = 0;
  const photo = { id: "p1", readable: true, controls: {}, geometria: null, recipe_revision_id: 1 };
  const context = {
    state: { sessionId: "s1", currentStep: 2, zoom: 100, showBeforeOnly: false },
    byId,
    photo,
    currentPhoto: () => context.photo,
    visibleStepPhoto: () => context.photo,
    stacksMode: () => false,
    ovGridActive: () => false,
    crop: { open: false },
    auto: { pending: false, failed: new Map(), waiting: [] },
    autosaveMatches: () => context.saved,
    saved: true,
    sum: false,
    sumShows: () => context.sum,
    draftControls: () => ({ exposure_ev: context.exposure }),
    draftRun: { owed: null, lastSeq: 0, want: null },
    viewerRequestSeq: 7,
    draftSend: (full) => calls.push({ kind: "draft", full, want: context.draftRun.want }),
    readSliders: () => ({ exposure_ev: context.exposure }),
    exposure: 0,
    authKey: "k",
    focusUi: { byPointer: false },
    FOCUS_BACK_RANGES: [],
    draftDebounceTimer: null,
    draftLoading: 0,
    slotPhoto: { before: "p1", after: "p1", review: null },
    previewKey: (p, variant) => [p.id, variant, JSON.stringify(p.controls), p.geometria].join("|"),
    setSlotImage: (_slot, el, blob) => { el.src = "blob:" + blob.name; },
    fetchImageBlob: (id, variant, _rev, signal, asked, low) => new Promise((done) => {
      calls.push({ kind: "image", id, variant, signal, asked, low, done });
    }),
    fetch: (path, opts = {}) => new Promise((done) => {
      if (path.endsWith("/tamanho")) {
        calls.push({ kind: "size", path });
        done({ ok: true, json: async () => size });
        return;
      }
      calls.push({ kind: "crop", path, body: JSON.parse(opts.body), done });
    }),
    setTimeout: (fn, ms) => timers.push({ fn, ms, live: true }) - 1,
    clearTimeout: (i) => { if (timers[i]) timers[i].live = false; },
    AbortController,
    URL: { createObjectURL: () => "blob:u" + (urls += 1), revokeObjectURL: () => {} },
    window: { devicePixelRatio: 1, addEventListener() {} },
    document: {
      getElementById: byId,
      createElement: () => element(),
      querySelectorAll: () => ports,
      activeElement: null,
    },
  };
  vm.runInNewContext(SOURCE + "\nthis.T = { viewer, loupe };", context);
  ["before", "after"].forEach((pane) => {
    const img = byId("img-" + pane);
    Object.assign(img, { src: "blob:screen-" + pane, naturalWidth: natural[0] });
    img.naturalHeight = natural[1];
  });
  byId("loupe-view").clientWidth = 1000;
  byId("loupe-view").clientHeight = 800;
  byId("pane-before");
  byId("pane-after");
  context.viewerPhotoChanged("p1");
  const of = (kind) => calls.filter((c) => c.kind === kind);
  return {
    context, byId, ports, calls, of,
    T: context.T,
    images: () => of("image"),
    /* runs the timers of this delay that are still alive */
    wait: async (ms) => {
      for (const t of timers.filter((x) => x.live && x.ms === ms)) {
        t.live = false;
        t.fn();
      }
      await settle();
    },
    answerImage: async (call, width, height) => {
      const pane = call.variant;
      Object.assign(byId("img-" + pane), { naturalWidth: width, naturalHeight: height });
      call.done({ name: pane + "-detail" });
      await settle();
    },
    answerCrop: async (call, box = {}, status = 200) => {
      const full = Object.assign(
        { x0: 2500, y0: 1600, largura: 1000, altura: 800 },
        { foto_largura: size.largura, foto_altura: size.altura }, box,
      );
      call.done({
        ok: status === 200, status,
        headers: { get: () => JSON.stringify(full) },
        blob: async () => ({}),
        json: async () => ({}),
      });
      await settle();
    },
  };
}

const open = async (p) => {
  p.byId("btn-detail-view").emit("click");
  await settle();
};
const move = async (p, value) => {
  p.context.exposure = value;
  p.context.loupeSync();
  await settle();
};

/* ---- contract C10 ---- */
test("the canvas gets the same style as the adjusted picture", () => {
  const p = page();
  p.context.state.zoom = 250;
  p.context.viewerLayout();
  const img = p.byId("img-after");
  const canvas = p.byId("canvas-after");
  assert.ok(img.style.width);
  assert.deepEqual(canvas.style, img.style);
  assert.equal(canvas.classList.contains("viewer-box"), true);
});

test("the engine places the canvas over the adjusted picture at every layout", () => {
  const p = page();
  const placed = [];
  p.context.motorGrafico = { assentar: (canvas, img) => placed.push([canvas, img]) };
  p.context.viewerLayout();
  assert.ok(placed.length > 0);
  assert.equal(placed.at(-1)[0], p.byId("canvas-after"));
  assert.equal(placed.at(-1)[1], p.byId("img-after"));
});

test("the viewer wants the detail only when zoomed on step 2", () => {
  const p = page();
  assert.equal(p.context.viewerWantsDetail(), false);
  p.context.state.zoom = 200;
  assert.equal(p.context.viewerWantsDetail(), true);
  p.context.state.currentStep = 3;
  assert.equal(p.context.viewerWantsDetail(), false);
});

test("a sharp picture that arrived another way is not asked again, nor overwritten", async () => {
  const p = page();
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  const [, after] = p.images();
  p.context.viewerDetailArrived("after", "after");
  p.byId("img-after").src = "blob:newer";
  p.context.viewerLayout();
  assert.equal(p.images().length, 2);
  await p.answerImage(after, 2400, 1600);
  assert.equal(p.byId("img-after").src, "blob:newer");
});

test("with the engine showing the photo the adjusted detail is not asked", () => {
  const p = page();
  p.context.motorAtivo = () => true;
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  assert.deepEqual(p.images().map((c) => c.variant), ["before"]);
});

/* ---- a picture of the screen arrives over the sharp one ---- */
/* what 16-imagens does when a picture of the screen takes the place of the one on show */
function screenPicture(p, pane, src) {
  Object.assign(p.byId("img-" + pane), { src, naturalWidth: 1000 });
  p.context.viewerDetailDrop(pane);
}

async function prepared(p) {
  p.context.viewerLayout();
  await p.wait(500);
  p.images()[0].done({ name: "ready-after" });
  await settle();
  p.images()[1].done({ name: "ready-before" });
  await settle();
}

test("a sharp picture cut short by one of the screen is not a failure", async () => {
  const p = page();
  p.context.state.zoom = 200;
  const img = p.byId("img-after");
  let reject = null;
  img.decode = () => new Promise((_done, fail) => { reject = fail; });
  p.context.viewerLayout();
  p.images()[1].done({ name: "first" });
  await settle();
  screenPicture(p, "after", "blob:screen-new");
  img.decode = async () => {};
  reject(new Error("the src changed"));
  await settle();
  assert.equal(p.images().filter((c) => c.variant === "after").length, 2, "asked again");
});

test("a picture of the screen during the request: the sharp one is asked again by itself",
  async () => {
    const p = page();
    p.context.state.zoom = 200;
    p.context.viewerLayout();
    screenPicture(p, "after", "blob:screen-new");
    p.context.viewerLayout();  /* its load event: the older request is still in the air */
    p.images()[1].done({ name: "older" });
    await settle();
    assert.equal(p.byId("img-after").src, "blob:screen-new");
    assert.equal(p.images().filter((c) => c.variant === "after").length, 2);
  });

test("a sharp picture that really fails is not asked over and over", async () => {
  const p = page();
  p.context.state.zoom = 200;
  p.byId("img-after").decode = async () => { throw new Error("broken"); };
  p.context.viewerLayout();
  p.images()[1].done({ name: "broken" });
  await settle();
  p.context.viewerLayout();
  assert.equal(p.images().filter((c) => c.variant === "after").length, 1);
});

test("a sharp picture already here goes back at once, with no smaller one in between", async () => {
  const p = page();
  await prepared(p);
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  await settle();
  for (const pane of ["after", "before"]) {
    screenPicture(p, pane, "blob:screen-" + pane);
    assert.equal(p.byId("img-" + pane).src, "blob:ready-" + pane, "in the same turn");
  }
  await settle();
  assert.equal(p.images().length, 2, "and nothing is asked");
});

test("the sharp picture that came on zooming is kept for the next time", async () => {
  const p = page();
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  p.images()[0].done({ name: "came-before" });
  p.images()[1].done({ name: "came-after" });
  await settle();
  screenPicture(p, "before", "blob:screen");
  assert.equal(p.byId("img-before").src, "blob:came-before");
});

/* ---- what is on screen is not saved: the sharp one is of the draft, never the saved one ---- */
for (const [name, set] of Object.entries({
  "a sum": (c) => { c.sum = true; },
  "a save on its way": (c) => { c.auto.pending = true; },
  "controls not saved": (c) => { c.saved = false; },
})) {
  test("zooming with " + name + " asks the draft in the size of the zoom", async () => {
    const p = page();
    await prepared(p);
    set(p.context);
    p.context.exposure = 1.5;
    p.context.state.zoom = 200;
    p.context.viewerLayout();
    p.context.viewerLayout();
    await settle();
    assert.equal(p.byId("img-after").src, "blob:screen-after", "never the saved one");
    assert.equal(p.images().length, 2, "the saved one is not even asked");
    assert.equal(p.byId("img-before").src, "blob:ready-before");
    assert.equal(p.of("draft").length, 1, "once");
    const { full, want } = p.of("draft")[0];
    assert.deepEqual(
      [full, want.photo.id, want.controls.exposure_ev, want.reqSeq], [true, "p1", 1.5, 7],
    );
    screenPicture(p, "after", "blob:screen-sum");
    assert.equal(p.byId("img-after").src, "blob:screen-sum");
    p.context.viewerLayout();
    assert.equal(p.of("draft").length, 2, "a new picture of the screen asks again");
  });
}

test("with what is not saved and nothing ready, the saved adjusted one is not asked", () => {
  const p = page();
  p.context.sum = true;
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  assert.deepEqual(p.images().map((c) => c.variant), ["before"]);
  assert.equal(p.of("draft").length, 1);
});

test("a saved picture still on its way does not cover what is not saved", async () => {
  const p = page();
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  p.context.sum = true;
  p.images()[1].done({ name: "saved" });
  await settle();
  assert.equal(p.byId("img-after").src, "blob:screen-after");
  assert.equal(p.of("draft").length, 1);
});

/* ---- prepared ahead ---- */
test("a pause prepares the detail and the size once, and zooming uses what came", async () => {
  const p = page();
  p.context.viewerLayout();
  p.context.viewerLayout();
  assert.equal(p.calls.length, 0, "nothing before the pause");
  await p.wait(500);
  assert.equal(p.of("size").length, 1);
  assert.equal(p.of("size")[0].path, "/api/sessions/s1/photos/p1/tamanho");
  assert.equal(p.images().length, 1, "one at a time");
  assert.deepEqual(
    [p.images()[0].variant, p.images()[0].asked, p.images()[0].low], ["after", "detalhe", true],
  );
  p.images()[0].done({ name: "ready-after" });
  await settle();
  p.images()[1].done({ name: "ready-before" });
  await settle();
  p.context.viewerLayout();
  await p.wait(500);
  assert.equal(p.images().length, 2, "once");
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  await settle();
  assert.equal(p.images().length, 2, "no new request");
  assert.equal(p.byId("img-after").src, "blob:ready-after");
  assert.equal(p.byId("img-before").src, "blob:ready-before");
});

const cancels = {
  "a movement of a control": (p) => p.context.viewerPrepareCancel(),
  "another photo or step": (p) => p.context.viewerDetailReset(),
  "zooming": (p) => { p.context.state.zoom = 200; p.context.viewerLayout(); },
};
for (const [name, act] of Object.entries(cancels)) {
  test("the preparation is called off by " + name, async () => {
    const p = page();
    p.context.viewerLayout();
    await p.wait(500);
    const first = p.images()[0];
    act(p);
    assert.equal(first.signal.aborted, true);
    const asked = p.images().length;
    first.done({ name: "late" });
    await settle();
    assert.equal(p.images().length, asked, "the next side is not prepared");
    assert.notEqual(p.byId("img-after").src, "blob:late");
  });
}

test("a movement before the pause ends leaves nothing asked", async () => {
  const p = page();
  p.context.viewerLayout();
  p.context.viewerPrepareCancel();
  await p.wait(500);
  assert.equal(p.calls.length, 0);
});

test("nothing is prepared while a draft or a save is on its way", async () => {
  const p = page();
  p.context.draftLoading = 1;
  p.context.viewerLayout();
  await p.wait(500);
  assert.equal(p.calls.length, 0);
  p.context.draftLoading = 0;
  p.context.auto.pending = true;
  await p.wait(500);
  assert.equal(p.calls.length, 0);
  p.context.auto.pending = false;
  await p.wait(500);
  assert.equal(p.images().length, 1);
});

test("a screen that stays busy is not polled forever", async () => {
  const p = page();
  p.context.auto.pending = true;
  p.context.viewerLayout();
  for (let i = 0; i < 20; i += 1) await p.wait(500);
  p.context.auto.pending = false;
  await p.wait(500);
  assert.equal(p.calls.length, 0, "no timer is left running");
  p.context.viewerLayout();
  await p.wait(500);
  assert.equal(p.images().length, 1, "the next look at the screen starts the pause again");
});

test("100%: loading is not said twice in one wait when a passed position shows", async () => {
  const p = page();
  await open(p);
  await p.answerCrop(p.of("crop")[0]);
  await move(p, 0.1);
  await move(p, 0.2);
  await p.wait(400);
  await p.answerCrop(p.of("crop")[1]);
  assert.match(p.byId("loupe-status").textContent, /^Carregando/, "the wait goes on");
});

test("a prepared picture of the adjustment before is not used", async () => {
  const p = page();
  p.context.viewerLayout();
  await p.wait(500);
  p.images()[0].done({ name: "old" });
  await settle();
  p.context.photo.controls = { exposure_ev: 1 };
  p.context.state.zoom = 200;
  p.context.viewerLayout();
  await settle();
  assert.equal(p.images().filter((c) => c.variant === "after").length, 2);
});

/* ---- 100% of the detail picture, photo smaller than 2400 ---- */
for (const [name, geometria, size, natural, detail] of [
  ["whole", null, { largura: 1600, altura: 1200 }, [1024, 768], [1600, 1200]],
  ["vertical with crop and turn", { rotate_deg: 3, crop: [0.1, 0.1, 0.9, 0.9] },
    { largura: 960, altura: 1280 }, [768, 1024], [960, 1280]],
]) {
  test("a small photo does not change zoom when its detail arrives: " + name, async () => {
    const p = page({ size, natural });
    p.context.photo.geometria = geometria;
    if (geometria) {
      Object.assign(p.byId("img-before"), { naturalWidth: 768, naturalHeight: 1024 });
    }
    p.ports.forEach((port) => Object.assign(port, { clientWidth: 400, clientHeight: 400 }));
    p.context.viewerLayout();
    await p.wait(500);
    p.byId("btn-zoom-actual").emit("click");
    await settle();
    const zoom = p.context.state.zoom;
    const [before, after] = p.images().slice(-2);
    if (geometria) await p.answerImage(before, 1200, 1600);
    else await p.answerImage(before, ...detail);
    await p.answerImage(after, ...detail);
    assert.ok(Math.abs(p.context.state.zoom - zoom) < 1, zoom + " -> " + p.context.state.zoom);
  });
}

/* ---- the view at 100% ---- */
test("100%: the picture on screen appears at once at the final size and place", async () => {
  const p = page({ size: { largura: 4000, altura: 6000 } });
  p.T.viewer.cx = 0.25;
  p.context.state.zoom = 200;
  await open(p);
  const img = p.byId("loupe-img");
  assert.equal(img.src, "blob:screen-after");
  assert.equal(img.classList.contains("provisional"), true, "never taken for the final one");
  assert.match(p.byId("loupe-status").textContent, /^Carregando/);
  assert.deepEqual(
    [img.style.width, img.style.height, img.style.left, img.style.top],
    ["4000px", "6000px", "-500px", "-2600px"],
  );
  await p.answerCrop(p.of("crop")[0], { x0: 500, y0: 2600 });
  assert.notEqual(img.src, "blob:screen-after");
  assert.equal(img.classList.contains("provisional"), false);
  assert.equal(p.byId("loupe-status").textContent, "");
  assert.deepEqual(
    [img.style.width, img.style.height, img.style.left, img.style.top],
    ["1000px", "800px", "0px", "0px"],
  );
});

test("100%: the provisional picture follows the mouse while the server is slow", async () => {
  const p = page();
  await open(p);
  const view = p.byId("loupe-view");
  const img = p.byId("loupe-img");
  const left = parseFloat(img.style.left);
  view.emit("pointerdown", { button: 0, clientX: 300, clientY: 300 });
  view.emit("pointermove", { clientX: 360, clientY: 300 });
  assert.equal(parseFloat(img.style.left), left + 60);
  await p.answerCrop(p.of("crop")[0]);
  assert.equal(img.style.left, "60px", "the piece of the old place, drawn where it belongs");
});

test("100%: answers of positions she passed show while she still moves a control", async () => {
  const p = page();
  await open(p);
  await move(p, 0.1);
  await p.answerCrop(p.of("crop")[0], { x0: 2400 });
  assert.equal(p.T.loupe.box.x0, 2400);
  await move(p, 0.2);
  await p.answerCrop(p.of("crop")[1], { x0: 2450 });
  assert.equal(p.T.loupe.box.x0, 2450);
  await p.answerCrop(p.of("crop")[2], { x0: 2500 });
  assert.equal(p.T.loupe.box.x0, 2500);
  assert.equal(p.of("crop").length, 3, "one at a time, only the last position waits");
});

test("100%: an old error or 409 says nothing while a newer position waits", async () => {
  const p = page();
  await open(p);
  await move(p, 0.1);
  await p.answerCrop(p.of("crop")[0], {}, 400);
  assert.equal(p.byId("loupe-error").textContent, "");
  await move(p, 0.2);
  await p.answerCrop(p.of("crop")[1], {}, 409);
  await move(p, 0.3);
  await p.answerCrop(p.of("crop")[2], {}, 409);
  assert.equal(p.byId("loupe-error").textContent, "", "two old 409s are not a repeated one");
  assert.equal(p.of("crop").length, 4);
});

const changes = {
  "the mode": async (p) => p.byId("btn-loupe-mask").emit("click"),
  "closing and opening again": async (p) => {
    p.byId("btn-loupe-close").emit("click");
    await open(p);
  },
  "the crop of the photo": async (p) => {
    p.context.photo.geometria = { rotate_deg: 1, crop: null };
    p.context.loupeSync();
  },
};
for (const [name, act] of Object.entries(changes)) {
  test("100%: an answer asked before a change of " + name + " is thrown away", async () => {
    const p = page();
    await open(p);
    await act(p);
    await settle();
    await p.answerCrop(p.of("crop")[0], { x0: 1234 });
    assert.notEqual(p.T.loupe.box && p.T.loupe.box.x0, 1234);
    assert.equal(p.of("crop").length, 2);
  });
}

/* "Is it saved?" with the real functions, and controls that only stop at their steps like the
   browser's: the automatic edit keeps values in between. */
function savedCheck(controls) {
  const source = (file, name) => {
    const text = fs.readFileSync("fotolote/static/js/" + file, "utf8").replace(/\r\n/g, "\n");
    const from = text.indexOf("  function " + name + "(");
    return text.slice(from, text.indexOf("\n  }\n", from) + 4);
  };
  const elements = new Map();
  const byId = (id) => {
    if (!elements.has(id)) {
      const step = id === "ctrl-exposure" ? 0.05 : 1;
      const min = id === "ctrl-exposure" ? -3 : -100;
      let value = "0";
      const input = element();
      Object.defineProperty(input, "value", {
        get: () => value,
        set: (x) => {
          const at = min + Math.round((Number(x) - min) / step) * step;
          value = String(Number(at.toFixed(2)));
        },
      });
      elements.set(id, input);
    }
    return elements.get(id);
  };
  const context = { state: {}, byId, auto: { touched: null, failed: new Map() } };
  vm.createContext(context);
  vm.runInContext(["readSliders", "populateSliders", "vibranceSync"]
    .map((name) => source("16-imagens.js", name)).join("\n")
    + source("28-ajuste-guardado.js", "autosaveMatches"), context);
  const photo = { id: "p1", controls };
  context.populateSliders(controls);
  return { context, photo, matches: () => context.autosaveMatches(photo) };
}

const AUTOMATIC = { exposure_ev: 0.964, shadows: 0.1234, highlights: 0.375, temperature: -0.0551 };

test("a value saved between two steps of its control counts as saved", () => {
  assert.equal(savedCheck(AUTOMATIC).matches(), true);
  assert.equal(savedCheck({ exposure_ev: 0.975, highlights: 0.125 }).matches(), true);
  const moved = savedCheck(AUTOMATIC);
  moved.context.byId("ctrl-exposure").value = "1.00";
  assert.equal(moved.matches(), false);
  const shadows = savedCheck(AUTOMATIC);
  shadows.context.byId("ctrl-shadows").value = "13";
  assert.equal(shadows.matches(), false);
});

test("while she holds a control, or after its save failed, it is not saved", () => {
  const held = savedCheck(AUTOMATIC);
  held.context.auto.touched = { photoId: "p1", keys: { exposure_ev: true } };
  assert.equal(held.matches(), false);
  held.context.auto.touched = { photoId: "p2", keys: { exposure_ev: true } };
  assert.equal(held.matches(), true, "of another photo");
  held.context.auto.touched = { photoId: "p1", keys: { det_sharpen: true } };
  assert.equal(held.matches(), true, "the light stays saved while she moves the detail");
  const failed = savedCheck(AUTOMATIC);
  failed.context.auto.failed.set("p1", { exposure_ev: 0.95 });
  assert.equal(failed.matches(), false);
});
