/* F81, contract C4: the drawing engine on the card, with a WebGL that only writes down what was
   asked of it. The card draws on a canvas of its own; the canvas of the photo gets a 2D copy. The
   colours themselves, and how the copy looks on the screen, are compared in Edge, not here. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

const SOURCE = fs.readFileSync("fotolote/static/js/18-motor-grafico.js", "utf8");
const INTEL = "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)";

function fakeGl(card, canvas) {
  const gl = {
    textures: new Set(), uniforms: {}, draws: 0, upload: null, align: 4, lost: false, error: 0,
  };
  const names = [
    "VERTEX_SHADER", "FRAGMENT_SHADER", "LINK_STATUS", "DITHER", "RENDERER", "TEXTURE_2D",
    "MAX_TEXTURE_SIZE", "MAX_VIEWPORT_DIMS", "UNPACK_ALIGNMENT", "RGB16F", "RGB", "HALF_FLOAT",
    "TEXTURE_MIN_FILTER", "TEXTURE_MAG_FILTER", "NEAREST", "TEXTURE0", "TRIANGLES",
  ];
  names.forEach((name) => { gl[name] = name; });
  gl.NO_ERROR = 0;
  const nothing = [
    "disable", "shaderSource", "compileShader", "attachShader", "linkProgram", "useProgram",
    "bindTexture", "activeTexture", "texStorage2D", "texParameteri", "viewport", "deleteProgram",
  ];
  nothing.forEach((name) => { gl[name] = () => {}; });
  gl.createShader = gl.createProgram = () => ({});
  gl.getProgramParameter = () => card.links;
  gl.getUniformLocation = (_p, name) => name;
  gl.getExtension = (name) => {
    if (name === "WEBGL_debug_renderer_info") return { UNMASKED_RENDERER_WEBGL: "UNMASKED" };
    if (name === "WEBGL_lose_context") return { loseContext: () => { gl.lost = true; } };
    return null;
  };
  gl.getParameter = (what) => ({
    UNMASKED: card.name, RENDERER: "WebKit WebGL",
    MAX_TEXTURE_SIZE: card.limit, MAX_VIEWPORT_DIMS: [card.limit, card.limit],
  })[what];
  gl.pixelStorei = (_what, value) => { gl.align = value; };
  gl.createTexture = () => { const t = {}; gl.textures.add(t); return t; };
  gl.deleteTexture = (t) => { gl.textures.delete(t); };
  gl.texSubImage2D = (_t, _l, _x, _y, w, h, _f, _k, data) => {
    gl.upload = { w, h, data };
    gl.error = card.uploadError;
  };
  gl.getError = () => { const e = gl.error; gl.error = 0; return e; };
  ["uniform1i", "uniform1f", "uniform3fv"].forEach((kind) => {
    gl[kind] = (name, value) => { gl.uniforms[name] = value; };
  });
  gl.drawArrays = () => { gl.draws += 1; };
  gl.isContextLost = () => gl.lost;
  Object.defineProperty(gl, "drawingBufferWidth", {
    get: () => Math.min(canvas.width, card.buffer),
  });
  Object.defineProperty(gl, "drawingBufferHeight", {
    get: () => Math.min(canvas.height, card.buffer),
  });
  return gl;
}

function fakeCanvas(card) {
  const listeners = {};
  const canvas = {
    width: 300, height: 150, attributes: {}, style: {}, gl: null, asked: null, copies: [],
    getContext(kind, options) {
      if (kind === "2d") {
        const pen = {
          drawImage(source, x, y, w, h) {
            canvas.copies.push({ source, at: [x, y, w, h], quality: pen.imageSmoothingQuality });
          },
        };
        return pen;
      }
      if (kind !== "webgl2" || !card.webgl) return null;
      canvas.asked = options;
      if (!canvas.gl) canvas.gl = fakeGl(card, canvas);
      return canvas.gl;
    },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    setAttribute(name, value) { canvas.attributes[name] = String(value); },
    removeAttribute(name) { delete canvas.attributes[name]; },
    dispatchEvent(event) { (listeners[event.type] || []).forEach((fn) => fn(event)); },
    fire(type) {
      const event = { prevented: false, preventDefault() { event.prevented = true; } };
      (listeners[type] || []).forEach((fn) => fn(event));
      return event;
    },
    lose() { canvas.gl.lost = true; return canvas.fire("webglcontextlost"); },
    restore() {
      canvas.gl.lost = false;
      canvas.gl.textures.clear();
      canvas.fire("webglcontextrestored");
    },
  };
  return canvas;
}

function setup(over) {
  const card = Object.assign(
    { webgl: true, name: INTEL, limit: 16384, buffer: 16384, links: true, uploadError: 0 }, over,
  );
  const made = [];
  const document = {
    createElement(tag) {
      assert.equal(tag, "canvas");
      const canvas = fakeCanvas(card);
      made.push(canvas);
      return canvas;
    },
  };
  const window = { devicePixelRatio: 1 };
  const motor = new Function("document", "window", `${SOURCE}\nreturn motorGrafico;`)(
    document, window);
  /* made[0] is the probe; the next one is the canvas the card draws on */
  const env = { motor, card, made, window, canvas: fakeCanvas(card) };
  Object.defineProperty(env, "drawer", { get: () => made[1] });
  return env;
}

const head = (over) => Object.assign(
  { v: 1, formato: "rgb16f", largura: 401, altura: 601, ganhos: [1, 1, 1] }, over,
);
const bytes = (h) => new ArrayBuffer(h.largura * h.altura * 6);
const load = (env, over) => {
  const h = head(over);
  return env.motor.carregar(env.canvas, h, bytes(h));
};
const SLIDERS = {
  exposure_ev: 0.4, highlights: -0.3, shadows: 0.2, whites: 0.1, blacks: -0.1, contrast: 0.5,
  temperature: 0.25, tint: -0.2, vibrance: 0.6, bw: false,
};

test("loading the page creates no context; asking does it once and gives it back", () => {
  const env = setup();
  assert.equal(env.made.length, 0);
  assert.equal(env.motor.disponivel(), true);
  assert.equal(env.motor.disponivel(), true);
  assert.equal(env.made.length, 1);
  assert.equal(env.made[0].gl.lost, true);
});

test("without WebGL2 it is not available", () => {
  const env = setup({ webgl: false });
  assert.equal(env.motor.disponivel(), false);
  assert.equal(load(env), false);
  assert.equal(env.motor.desenhar(SLIDERS), false);
});

for (const name of [
  "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)), SwiftShader driver)",
  "ANGLE (Microsoft, Microsoft Basic Render Driver Direct3D11 vs_5_0 ps_5_0, D3D11)",
  "ANGLE (Microsoft, D3D11 WARP Direct3D11)",
  "llvmpipe (LLVM 15.0.7, 256 bits)",
  "softpipe",
]) {
  test(`an emulated card is refused: ${name.slice(0, 40)}`, () => {
    const env = setup({ name });
    assert.equal(env.motor.disponivel(), false);
    assert.equal(load(env), false);
    assert.equal(env.canvas.gl, null);
  });
}

test("it asks the browser to refuse a slow context", () => {
  const env = setup();
  assert.equal(load(env), true);
  assert.equal(env.drawer.asked.failIfMajorPerformanceCaveat, true);
  assert.equal(env.made[0].asked.failIfMajorPerformanceCaveat, true);
});

test("an odd and tall base goes to the card byte by byte", () => {
  const env = setup();
  assert.equal(load(env), true);
  assert.deepEqual([env.drawer.width, env.drawer.height], [401, 601]);
  assert.equal(env.drawer.gl.align, 1);
  assert.deepEqual([env.drawer.gl.upload.w, env.drawer.gl.upload.h], [401, 601]);
  assert.equal(env.drawer.gl.upload.data.length, 401 * 601 * 3);
});

test("bytes may come as a view of the answer", () => {
  const env = setup();
  const h = head();
  assert.equal(env.motor.carregar(env.canvas, h, new Uint8Array(bytes(h))), true);
  assert.equal(env.drawer.gl.upload.data.length, 401 * 601 * 3);
});

const REFUSED = {
  "no header": [null],
  "another version": [head({ v: 2 })],
  "another format": [head({ formato: "rgb32f" })],
  "zero width": [head({ largura: 0 }), new ArrayBuffer(0)],
  "broken height": [head({ altura: 600.5 })],
  "two gains": [head({ ganhos: [1, 1] })],
  "a gain that is no number": [head({ ganhos: [1, NaN, 1] })],
  "no bytes": [head(), null],
  "bytes missing": [head(), new ArrayBuffer(401 * 601 * 6 - 2)],
  "bytes left over": [head(), new ArrayBuffer(401 * 601 * 6 + 2)],
  "wider than the card": [head({ largura: 16385, altura: 1 })],
  "taller than the card": [head({ largura: 1, altura: 16385 })],
};
for (const [label, [header, data]] of Object.entries(REFUSED)) {
  test(`refused and the photo before it is gone: ${label}`, () => {
    const env = setup();
    assert.equal(load(env), true);
    assert.equal(env.motor.desenhar(SLIDERS), true);
    const given = data === undefined ? (header ? bytes(header) : new ArrayBuffer(6)) : data;
    assert.equal(env.motor.carregar(env.canvas, header, given), false);
    assert.equal(env.motor.desenhar(SLIDERS), false);
    assert.equal(env.drawer.gl.textures.size, 0);
    assert.deepEqual(env.canvas.attributes, {});
    assert.equal(env.motor.disponivel(), true);
  });
}

test("a canvas the browser shrank is refused", () => {
  const env = setup({ buffer: 500 });
  assert.equal(load(env), false);
  assert.equal(env.motor.desenhar(SLIDERS), false);
});

test("drawing writes on the canvas what was drawn and on which base", () => {
  const env = setup();
  load(env);
  assert.deepEqual(env.canvas.attributes, {});
  assert.equal(env.motor.desenhar(SLIDERS), true);
  assert.equal(env.drawer.gl.draws, 1);
  assert.deepEqual(JSON.parse(env.canvas.attributes["data-desenho"]), SLIDERS);
  assert.equal(env.canvas.attributes["data-base"], "401x601");
});

test("the gains of the photo, warmth, tint and Exposure go in one gain", () => {
  const env = setup();
  load(env, { ganhos: [2, 1, 0.5] });
  env.motor.desenhar({ temperature: 1, tint: 1, exposure_ev: 1 });
  const side = 2 ** 0.25, green = 2 ** -0.25;
  const light = side * (0.2126 + 0.0722) + green * 0.7152;
  const wanted = [
    2 * 2 ** 0.35 * (side / light) * 2,
    (green / light) * 2,
    0.5 * 2 ** -0.35 * (side / light) * 2,
  ];
  env.drawer.gl.uniforms.uGanho.forEach((v, i) => assert.ok(Math.abs(v - wanted[i]) < 1e-9));
});

test("values past the limits are held at the limits of the program", () => {
  const env = setup();
  load(env, { ganhos: [9, 1, 0.01] });
  const wild = {
    exposure_ev: 9, highlights: -5, shadows: 5, whites: 2, blacks: -2, contrast: 3,
    temperature: 0, tint: 0, vibrance: -3, bw: 1,
  };
  assert.equal(env.motor.desenhar(wild), true);
  assert.deepEqual(env.drawer.gl.uniforms.uGanho, [32, 8, 2]);
  assert.deepEqual(JSON.parse(env.canvas.attributes["data-desenho"]), {
    exposure_ev: 3, highlights: -1, shadows: 1, whites: 1, blacks: -1, contrast: 1,
    temperature: 0, tint: 0, vibrance: -1, bw: true,
  });
  env.motor.desenhar({ exposure_ev: -9 });
  assert.deepEqual(env.drawer.gl.uniforms.uGanho, [0.5, 0.125, 0.03125]);
});

test("each control reaches the card, black and white included", () => {
  const env = setup();
  load(env);
  env.motor.desenhar(Object.assign({}, SLIDERS, { bw: true }));
  const u = env.drawer.gl.uniforms;
  assert.deepEqual(
    [u.uSombras, u.uRealces, u.uBrancos, u.uPretos, u.uContraste, u.uVibracao, u.uPB],
    [0.2, -0.3, 0.1, -0.1, 0.5, 0.6, 1],
  );
  assert.equal(u.uAltura, 601);
});

for (const bad of [NaN, Infinity, "1"]) {
  test(`a value that is no number is not drawn: ${String(bad)}`, () => {
    const env = setup();
    load(env);
    assert.equal(env.motor.desenhar({ shadows: bad }), false);
    assert.equal(env.motor.desenhar(null), false);
    assert.equal(env.drawer.gl.draws, 0);
  });
}

test("one photo at a time, and letting go gives the memory back", () => {
  const env = setup();
  load(env);
  env.motor.desenhar(SLIDERS);
  load(env, { largura: 1024, altura: 683 });
  assert.equal(env.drawer.gl.textures.size, 1);
  assert.deepEqual(env.canvas.attributes, {});
  env.motor.desenhar(SLIDERS);
  env.motor.soltar();
  assert.equal(env.drawer.gl.textures.size, 0);
  assert.deepEqual([env.canvas.width, env.canvas.height], [1, 1]);
  assert.deepEqual(env.canvas.attributes, {});
  assert.equal(env.motor.desenhar(SLIDERS), false);
  env.motor.soltar();
  assert.equal(load(env), true);
  assert.equal(env.motor.desenhar(SLIDERS), true);
});

test("another canvas takes the photo and the first one is emptied", () => {
  const env = setup();
  load(env);
  const first = env.canvas;
  env.canvas = fakeCanvas(env.card);
  assert.equal(load(env), true);
  assert.equal(env.drawer.gl.textures.size, 1);
  assert.equal(first.width, 1);
});

test("letting go before anything was asked does nothing", () => {
  const env = setup();
  env.motor.soltar();
  assert.equal(env.made.length, 0);
});

test("a lost context stops the drawing, allows one more try and ends at the second", () => {
  const env = setup();
  load(env);
  env.motor.desenhar(SLIDERS);
  const event = env.drawer.lose();
  assert.equal(event.prevented, true);
  assert.equal(env.motor.desenhar(SLIDERS), false);
  assert.deepEqual(env.canvas.attributes, {});
  assert.equal(load(env), false);
  assert.equal(env.motor.disponivel(), true);
  env.drawer.restore();
  assert.equal(load(env), true);
  assert.equal(env.motor.desenhar(SLIDERS), true);
  env.drawer.lose();
  assert.equal(env.motor.disponivel(), false);
  env.drawer.restore();
  assert.equal(load(env), false);
  assert.equal(env.motor.desenhar(SLIDERS), false);
});

test("a context found lost before its notice draws nothing", () => {
  const env = setup();
  load(env);
  env.drawer.gl.lost = true;
  assert.equal(env.motor.desenhar(SLIDERS), false);
});

test("a card that turned emulated after a loss is refused", () => {
  const env = setup();
  load(env);
  env.drawer.lose();
  env.card.name = "Google SwiftShader";
  env.drawer.restore();
  assert.equal(load(env), false);
  assert.equal(env.motor.disponivel(), false);
});

for (const [label, over] of [["refuses the photo", { uploadError: 1285 }],
  ["does not build the program", { links: false }]]) {
  test(`a card that ${label} twice is given up`, () => {
    const env = setup(over);
    assert.equal(load(env), false);
    assert.equal(env.motor.disponivel(), true);
    assert.equal(env.drawer.gl.textures.size, 0);
    assert.equal(load(env), false);
    assert.equal(env.motor.disponivel(), false);
  });
}

/* The canvas of the photo lies over the picture; shrunk by the page it would look different, so
   it takes the dots of the screen that picture takes and the copy is shrunk into them. */
const picture = (left, top, width, height) => ({
  style: { left: "4.00px", top: "6.00px", width: width + "px", height: height + "px" },
  getBoundingClientRect: () => ({
    left, top, width, height, right: left + width, bottom: top + height,
  }),
});

test("the copy has the dots the picture has on the screen, filtered like a picture", () => {
  const env = setup();
  env.window.devicePixelRatio = 1.25;
  load(env, { largura: 2400, altura: 1600 });
  env.motor.assentar(env.canvas, picture(10.37, 10.61, 613.25, 409));
  env.motor.desenhar(SLIDERS);
  assert.deepEqual([env.canvas.width, env.canvas.height], [767, 512]);
  const copy = env.canvas.copies.at(-1);
  assert.equal(copy.source, env.drawer);
  assert.deepEqual(copy.at, [0, 0, 767, 512]);
  assert.equal(copy.quality, "medium");
  assert.deepEqual([env.drawer.width, env.drawer.height], [2400, 1600]);
  assert.equal(env.canvas.attributes["data-base"], "2400x1600");
  /* it starts on a whole dot: 10.37 px at 1.25 is dot 13, 10.4 px */
  assert.ok(Math.abs(parseFloat(env.canvas.style.left) - (4 + 13 / 1.25 - 10.37)) < 1e-9);
  assert.ok(Math.abs(parseFloat(env.canvas.style.width) - 767 / 1.25) < 1e-9);
});

test("another size on the screen is drawn again with the same controls; the same size is not", () => {
  const env = setup();
  load(env, { largura: 2400, altura: 1600 });
  env.motor.assentar(env.canvas, picture(0, 0, 600, 400));
  env.motor.desenhar(SLIDERS);
  env.motor.assentar(env.canvas, picture(30, 20, 600, 400));
  assert.equal(env.drawer.gl.draws, 1);
  env.motor.assentar(env.canvas, picture(0, 0, 900, 600));
  assert.equal(env.drawer.gl.draws, 2);
  assert.deepEqual([env.canvas.width, env.canvas.height], [900, 600]);
  assert.deepEqual(JSON.parse(env.canvas.attributes["data-desenho"]), SLIDERS);
});

test("enlarged past the base, the copy stays the size of the base", () => {
  const env = setup();
  load(env);
  env.motor.assentar(env.canvas, picture(0, 0, 802, 1202));
  env.motor.desenhar(SLIDERS);
  assert.deepEqual([env.canvas.width, env.canvas.height], [401, 601]);
});

test("the loss of the card is told to the canvas of the photo", () => {
  const env = setup();
  load(env);
  let told = 0;
  env.canvas.addEventListener("webglcontextlost", () => { told += 1; });
  env.drawer.lose();
  assert.equal(told, 1);
});
