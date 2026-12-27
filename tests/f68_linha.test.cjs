/* F68: a line straightens the photo, and the crop tool opens in 3:2 without writing. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page and the crop helpers live in review_ui.test.cjs. */
const source = fs.readFileSync("tests/review_ui.test.cjs", "utf8");
const page = new Function(
  "require",
  source + "\nreturn { benchOn, cropKey, cropOpen, cropDrag, cAt, cropRect, cropSaves, "
    + "cropBox, settle, stripGo };",
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { benchOn, cropKey, cropOpen, cropDrag, cAt, cropRect, cropSaves, cropBox, settle,
  stripGo } = page;

const WIDE = { largura: 6000, altura: 4000 };
const FOUR_THREE = { largura: 4000, altura: 3000 };
const UPRIGHT = { largura: 4000, altura: 6000 };

async function bench({ frame = WIDE, saved = null } = {}) {
  const { h } = await benchOn("p3");
  h.geo(async (_path, method) => (method === "GET"
    ? { status: 200, body: { atual: saved, proposta: null, quadro: frame } }
    : { status: 404, body: {} }));
  h.el("crop-stage").getBoundingClientRect = () => ({ left: 10, top: 20, width: 800, height: 500 });
  if (saved) {
    h.data.photos.find((p) => p.id === "p3").geometria = saved;
    await stripGo(h, "p2");
    await stripGo(h, "p3");
  }
  await cropOpen(h);
  return h;
}

/* A line of this length and screen angle (degrees, y down), from the middle of the stage. */
/* cAt is measured from the stage, which here does not start at the corner of the window. */
const at = (h, u, v) => { const [x, y] = cAt(h, u, v); return [x + 10, y + 20]; };
const ends = (angle, length = 300) => {
  const rad = (angle * Math.PI) / 180;
  return [[410, 270], [410 + length * Math.cos(rad), 270 + length * Math.sin(rad)]];
};
async function line(h, angle, { length = 300, up = true } = {}) {
  await h.el("btn-crop-line").emit("click");
  await cropDrag(h, ...ends(angle, length), { up });
}
const turned = (h) => Number(h.el("crop-angle").value);
const written = (h) => cropSaves(h).at(-1).body.controls.geometry;
const pressed = (h, id) => h.el(id).getAttribute("aria-pressed");
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const shape = (h, frame) => {
  const r = cropRect(h);
  return ((r[2] - r[0]) * frame.largura) / ((r[3] - r[1]) * frame.altura);
};
const near = (a, b, eps = 0.01) => assert.ok(Math.abs(a - b) <= eps, `${a} is not near ${b}`);

test("the page has the button and the drawn line, with their style", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /id="btn-crop-line"[^>]*>Traçar linha</);
  assert.match(html, /id="crop-line"[^>]*aria-hidden="true"/);
  const css = fs.readFileSync("fotolote/static/css/70-zoom-e-corte.css", "utf8");
  assert.match(css, /\.crop-line\s*\{[^}]*pointer-events:\s*none/);
  assert.match(css, /\.crop-line\.hidden\s*\{[^}]*display:\s*none/);
});

/* The line may be drawn either way; the nearest of flat and upright wins. */
for (const [name, angle, expected] of [
  ["almost flat, falling to the right", 4, -4],
  ["almost flat, rising to the right", -4, 4],
  ["almost flat, drawn right to left", 183, -3],
  ["almost upright, drawn downwards", 93, -3],
  ["almost upright, drawn upwards", -96, 6],
]) {
  test(`a line ${name} straightens the photo and writes once`, async () => {
    const h = await bench();
    await line(h, angle);
    near(turned(h), expected, 0.05);
    assert.equal(cropSaves(h).length, 1);
    near(written(h).rotate_deg, expected, 0.05);
    assert.equal(written(h).crop.length, 4);
    assert.equal(pressed(h, "btn-crop-line"), "false", "one line per click");
    assert.equal(hidden(h, "crop-line"), true);
  });
}

test("on a turned photo the line is measured on the screen and adds to the turn", async () => {
  const h = await bench({ saved: { rotate_deg: 10, crop: [0.2, 0.2, 0.8, 0.8] } });
  await line(h, 3);
  near(turned(h), 7, 0.05);
  near(written(h).rotate_deg, 7, 0.05);
});

test("on an upright photo the line works and the crop opens in 2:3", async () => {
  const h = await bench({ frame: UPRIGHT });
  near(shape(h, UPRIGHT), 2 / 3);
  await line(h, 95);
  near(turned(h), -5, 0.05);
  near(shape(h, UPRIGHT), 2 / 3);
});

test("the turn from a line stops at the limit of the ruler", async () => {
  const h = await bench({ saved: { rotate_deg: 40, crop: [0.3, 0.3, 0.7, 0.7] } });
  await line(h, -20);
  assert.equal(turned(h), 45);
});

test("the line is shown while she draws it and nothing moves until she lets go", async () => {
  const h = await bench();
  await line(h, 8, { up: false });
  assert.equal(hidden(h, "crop-line"), false);
  near(parseFloat(h.el("crop-line").style.width), 300, 0.5);
  near(parseFloat(h.el("crop-line").style.left), 400, 0.5);
  near(parseFloat(h.el("crop-line").style.top), 250, 0.5);
  assert.match(h.el("crop-line").style.transform, /rotate\(8(\.0+)?deg\)/);
  assert.equal(turned(h), 0);
  assert.equal(cropSaves(h).length, 0);
});

test("a short line does nothing and she can try again", async () => {
  const h = await bench({ frame: FOUR_THREE });
  const before = cropRect(h);
  await line(h, 20, { length: 20 });
  assert.equal(turned(h), 0);
  assert.equal(cropSaves(h).length, 0);
  assert.deepEqual(cropRect(h), before);
  assert.equal(pressed(h, "btn-crop-line"), "true");
});

test("Escape gives up only the line, drawn or not yet", async () => {
  const h = await bench();
  await line(h, 8, { up: false });
  await cropKey(h, "Escape");
  await h.el("crop-stage").emit("pointerup", { clientX: 0, clientY: 0, pointerId: 1 });
  await settle();
  assert.equal(turned(h), 0);
  assert.equal(hidden(h, "crop-line"), true);
  assert.equal(pressed(h, "btn-crop-line"), "false");
  assert.equal(hidden(h, "crop-stage"), false, "the tool stays open");
  await h.el("btn-crop-line").emit("click");
  await cropKey(h, "Escape");
  assert.equal(pressed(h, "btn-crop-line"), "false");
  assert.equal(hidden(h, "crop-stage"), false);
  assert.equal(cropSaves(h).length, 0);
});

test("closing with a line half drawn throws the line away", async () => {
  const h = await bench();
  await line(h, 8, { up: false });
  await cropKey(h, "Enter");
  assert.equal(hidden(h, "crop-stage"), true);
  assert.equal(cropSaves(h).length, 0);
  await cropOpen(h);
  assert.equal(pressed(h, "btn-crop-line"), "false");
  assert.equal(hidden(h, "crop-line"), true);
});

test("a photo with no crop opens in 3:2 and opening or closing writes nothing", async () => {
  const h = await bench({ frame: FOUR_THREE });
  assert.equal(pressed(h, "btn-crop-ratio-3x2"), "true");
  assert.equal(pressed(h, "btn-crop-ratio-livre"), "false");
  assert.equal(pressed(h, "btn-crop-lock"), "true");
  near(shape(h, FOUR_THREE), 1.5);
  await h.el("btn-crop-done").emit("click");
  await settle();
  assert.equal(cropSaves(h).length, 0);
});

test("a click that moves nothing writes nothing", async () => {
  const h = await bench({ frame: FOUR_THREE });
  const before = cropRect(h);
  for (const spot of [at(h, 0.5, 0.5), at(h, before[0], before[1]), [15, 25]]) {
    await cropDrag(h, spot, spot);
  }
  await cropKey(h, "Enter");
  assert.equal(cropSaves(h).length, 0);
});

test("a saved 4:5 crop opens as it was left", async () => {
  const crop = [0.2, 0.1, 0.2 + 0.8 * (4000 * 0.8) / 6000, 0.9];
  const h = await bench({ saved: { rotate_deg: 0, crop } });
  near(shape(h, WIDE), 0.8, 0.01);
  assert.equal(pressed(h, "btn-crop-ratio-3x2"), "false");
  assert.equal(pressed(h, "btn-crop-ratio-livre"), "true");
  await cropKey(h, "Enter");
  assert.equal(cropSaves(h).length, 0);
});

test("one click on Livre and she drags any shape", async () => {
  const h = await bench();
  await h.el("btn-crop-ratio-livre").emit("click");
  await cropDrag(h, at(h, 1, 0.5), at(h, 0.6, 0.5));
  near(shape(h, WIDE), 0.9);
  assert.equal(cropSaves(h).length, 1);
});

test("in the default 3:2 a turn keeps the shape", async () => {
  const h = await bench({ frame: FOUR_THREE });
  await line(h, 6);
  near(shape(h, FOUR_THREE), 1.5);
  assert.ok(cropBox(h).width > 0);
});

/* Repair: the 3:2 shown by itself is never written while she neither cut nor turned. */
const NEUTRAL = { rotate_deg: 0, crop: null };
const ruler = async (h, value) => {
  h.el("crop-angle").value = value;
  await h.el("crop-angle").emit("input");
  await h.el("crop-angle").emit("change");
  await settle();
};
const jitter = (h, spot) => cropDrag(h, spot, [spot[0] + 1, spot[1]]);
for (const [name, act] of [
  ["a double click on the ruler", async (h) => {
    await h.el("crop-angle").emit("dblclick");
    await settle();
  }],
  ["a line already level", (h) => line(h, 0)],
  ["a click that trembles 1 px inside the frame", (h) => jitter(h, at(h, 0.5, 0.5))],
  ["a click that trembles 1 px outside the frame", (h) => jitter(h, at(h, 0.8, 0.005))],
]) {
  test(`${name} on a 4:3 photo writes no crop and no turn`, async () => {
    const h = await bench({ frame: FOUR_THREE });
    await act(h);
    await cropKey(h, "Enter");
    assert.equal(cropSaves(h).length, 0);
  });
}

test("on a 4:3 photo, turning with the ruler and back to 0 leaves nothing written", async () => {
  const h = await bench({ frame: FOUR_THREE });
  await ruler(h, "3");
  assert.equal(written(h).rotate_deg, 3);
  await ruler(h, "0");
  assert.equal(cropSaves(h).length, 2);
  assert.deepEqual(written(h), NEUTRAL);
});

test("after a line the frame still follows the turn by itself", async () => {
  const h = await bench({ frame: FOUR_THREE });
  const before = cropRect(h);
  await line(h, 6);
  await ruler(h, "0");
  cropRect(h).forEach((v, i) => near(v, before[i], 0.001));
  assert.deepEqual(written(h), NEUTRAL);
});

test("a click on 3:2 on purpose still writes the crop", async () => {
  const h = await bench({ frame: FOUR_THREE });
  await h.el("btn-crop-ratio-3x2").emit("click");
  await settle();
  assert.equal(cropSaves(h).length, 1);
  assert.equal(written(h).crop.length, 4);
});

test("after a plain click inside the frame it still follows the turn by itself", async () => {
  const h = await bench({ frame: FOUR_THREE });
  await jitter(h, at(h, 0.5, 0.5));
  await ruler(h, "3");
  await ruler(h, "0");
  assert.deepEqual(written(h), NEUTRAL);
});
