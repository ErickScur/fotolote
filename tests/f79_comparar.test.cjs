/* F79, screen: Z opens the comparison on a face and R goes to the next one. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs; its fetch gets one more route here. */
const HOOK = "fetch: async (path, opts) => {";
const source = fs.readFileSync("tests/review_ui.test.cjs", "utf8").replace(
  HOOK,
  `${HOOK}\nif (/\\/de-perto$/.test(path)) return globalThis.nearFetch(path, opts);`,
);
const page = new Function(
  "require",
  source + "\nreturn { harness, openStacks, settle, deferred };",
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, openStacks, settle, deferred } = page;

const NO_FACE = "Nenhum rosto achado nesta foto. Clique no ponto que quer ver.";
const NO_SUCH = "Não há esse rosto nesta foto.";
const OUTSIDE = "Esse ponto ficou fora do corte da outra foto.";
const id = (side, part) => `stacks-cmp-${side}-${part}`;

/* As the server answers: `faces` = how many the reference of this request has. The
   largest is the second from the left, when there is one. */
function server(faces) {
  return (asked) => {
    const total = typeof faces === "number" ? faces : faces[asked.referencia];
    let n = asked.rosto === undefined ? null : asked.rosto;
    if (n === "maior") n = Math.max(0, Math.min(1, total - 1));
    if (n !== null && n >= total) {
      return refusal(total ? NO_SUCH : NO_FACE, total);
    }
    const x = n === null ? asked.x : (n + 1) / 10;
    const y = n === null ? asked.y : 0.4;
    const box = {
      x0: Math.round(x * 6000 - asked.largura / 2),
      y0: Math.round(y * 4000 - asked.altura / 2),
      largura: asked.largura, altura: asked.altura, foto_largura: 6000, foto_altura: 4000,
      x, y, achou: true, rostos: total, rosto: n, ref_x: x, ref_y: y,
    };
    return {
      ok: true,
      status: 200,
      headers: { get: (name) => (name === "X-Fotolote-Recorte" ? JSON.stringify(box) : null) },
      blob: async () => ({ tag: `${asked.photo}-${n === null ? "ponto" : n}` }),
    };
  };
}

function refusal(erro, rostos) {
  const body = rostos === undefined ? { erro } : { erro, rostos };
  return { ok: false, status: 400, json: async () => body };
}

async function compare(h) {
  const find = (node) =>
    node.textContent === "Comparar" ? node : node.children.map(find).find(Boolean);
  await find(h.el("stacks-list")).emit("click");
  await settle();
}

async function open(reply = server(3)) {
  const h = harness({ tags: true });
  h.asked = [];
  h.held = null; /* a list: the answers wait to be released */
  globalThis.nearFetch = async (path, opts) => {
    const asked = { photo: path.split("/").at(-2), ...JSON.parse(opts.body) };
    h.asked.push(asked);
    if (h.held) {
      const wait = deferred();
      h.held.push({ asked, go: (value) => wait.resolve(value || reply(asked)) });
      return wait.promise;
    }
    return reply(asked);
  };
  await openStacks(h);
  await compare(h);
  for (const side of ["left", "right"]) {
    const pane = h.el(id(side, "pane"));
    pane.clientWidth = 400;
    pane.clientHeight = 300;
    pane.getBoundingClientRect = () => ({ left: 0, top: 0, width: 404, height: 304 });
    Object.assign(h.el(id(side, "img")), {
      offsetWidth: 400, offsetHeight: 267, naturalWidth: 1536, naturalHeight: 1024,
    });
  }
  return h;
}

async function press(h, key, extra = {}) {
  for (const f of h.listeners.keydown || []) {
    f({ key, code: "", target: { tagName: "BODY" }, preventDefault() {}, ...extra });
  }
  await settle();
}

async function click(h, side, clientX, clientY) {
  const pane = h.el(id(side, "pane"));
  await pane.emit("pointerdown", { clientX, clientY, pointerId: 1 });
  await pane.emit("pointerup", { clientX, clientY, pointerId: 1 });
  await settle();
}

const isNear = (h) => h.el("stacks-compare").classList.contains("near");
const info = (h, side) => h.el(id(side, "info")).textContent;
const shown = (h, side) => h.el(id(side, "near")).src;
const button = (h) => h.el("stacks-near-face");
const hidden = (h) => button(h).classList.contains("hidden");
const last = (h, n = 2) => h.asked.slice(-n);

test("opening the comparison alone asks nothing", async () => {
  const h = await open();
  assert.equal(isNear(h), false);
  assert.equal(h.asked.length, 0);
});

test("Z opens both sides on the largest face of the active photo, with no point", async () => {
  const h = await open();
  await press(h, "z");
  assert.equal(isNear(h), true);
  const face = { referencia: "p1", rosto: "maior", largura: 400, altura: 300 };
  assert.deepEqual(h.asked, [{ photo: "p1", ...face }, { photo: "p2", ...face }]);
  assert.match(shown(h, "left"), /#p1-1$/);
  assert.match(shown(h, "right"), /#p2-1$/);
  assert.equal(hidden(h), false);
  assert.equal(button(h).textContent, "Próximo rosto (2 de 3)");
});

test("R goes on from the face shown, on the same reference, and comes round", async () => {
  const h = await open();
  await press(h, "z");
  for (const n of [2, 0, 1]) {
    await press(h, "r");
    assert.deepEqual(last(h).map((a) => [a.photo, a.referencia, a.rosto, a.x]), [
      ["p1", "p1", n, undefined], ["p2", "p1", n, undefined],
    ]);
    assert.match(shown(h, "right"), new RegExp(`#p2-${n}$`));
    assert.equal(button(h).textContent, `Próximo rosto (${n + 1} de 3)`);
  }
});

test("the button does what R does", async () => {
  const h = await open();
  await press(h, "z");
  await button(h).emit("click");
  await settle();
  assert.equal(last(h)[0].rosto, 2);
});

test("R from the whole photo opens on the largest face; a held key passes once", async () => {
  const h = await open();
  await press(h, "R");
  assert.equal(isNear(h), true);
  assert.equal(h.asked[0].rosto, "maior");
  await press(h, "r", { repeat: true });
  assert.equal(h.asked.length, 2);
});

test("one face: no button, and R stays on it", async () => {
  const h = await open(server(1));
  await press(h, "z");
  assert.equal(hidden(h), true);
  await press(h, "r");
  assert.equal(h.asked.length, 2);
  assert.match(shown(h, "left"), /#p1-0$/);
});

test("Z leaves and comes back to the same face; the arrows keep it", async () => {
  const h = await open();
  await press(h, "z");
  await press(h, "r");
  await press(h, "z");
  assert.equal(isNear(h), false);
  assert.equal(hidden(h), true);
  await press(h, "z");
  assert.equal(last(h)[0].rosto, 2);
  h.el(id("right", "next")).emit("click");
  await settle();
  assert.deepEqual([h.asked.at(-1).photo, h.asked.at(-1).referencia, h.asked.at(-1).rosto],
    ["p3", "p1", 2]);
});

test("the largest face is kept by the arrows and by Z", async () => {
  const h = await open();
  await press(h, "z");
  await press(h, "z");
  await press(h, "z");
  h.el(id("right", "next")).emit("click");
  await settle();
  assert.equal(h.asked.at(-1).rosto, "maior");
  assert.equal(button(h).textContent, "Próximo rosto (2 de 3)");
});

test("the reference gone from the screen still passes its faces", async () => {
  const h = await open();
  await press(h, "z");
  await h.el(id("right", "next")).emit("click"); /* p3 */
  await h.el(id("left", "next")).emit("click"); /* p2: p1 is gone */
  await settle();
  await press(h, "r");
  assert.deepEqual(last(h).map((a) => [a.photo, a.referencia, a.rosto]),
    [["p2", "p1", 2], ["p3", "p1", 2]]);
});

test("a point clicked goes on as before, and R then starts the faces of that photo", async () => {
  const h = await open();
  await click(h, "right", 302, 152);
  assert.deepEqual([h.asked[0].referencia, h.asked[0].x, h.asked[0].rosto],
    ["p2", 0.75, undefined]);
  assert.equal(hidden(h), true);
  await press(h, "r");
  assert.deepEqual(last(h).map((a) => [a.referencia, a.rosto]),
    [["p2", "maior"], ["p2", "maior"]]);
});

test("a new point leaves the faces behind", async () => {
  const h = await open();
  await press(h, "z");
  await press(h, "Escape");
  await click(h, "left", 102, 152);
  assert.deepEqual(last(h).map((a) => [a.x, a.rosto]), [[0.25, undefined], [0.25, undefined]]);
  assert.equal(hidden(h), true);
});

test("no face: said as it comes, and the centre opens as before", async () => {
  const h = await open(server(0));
  await press(h, "z");
  assert.equal(isNear(h), true);
  assert.deepEqual(last(h).map((a) => [a.x, a.y, a.rosto]),
    [[0.5, 0.5, undefined], [0.5, 0.5, undefined]]);
  assert.equal(info(h, "left"), NO_FACE);
  assert.notEqual(info(h, "right"), NO_FACE);
  assert.match(shown(h, "right"), /#p2-ponto$/);
  assert.equal(hidden(h), true);
  await press(h, "Escape");
  assert.equal(info(h, "left"), NO_FACE, "it stays where she is going to click");
  await click(h, "left", 102, 152);
  assert.notEqual(info(h, "left"), NO_FACE);
});

test("after a photo with no face, Z still looks for faces in another", async () => {
  const h = await open(server({ p1: 0, p2: 2 }));
  await press(h, "z");
  await press(h, "z");
  await press(h, "Tab");
  await press(h, "z");
  assert.deepEqual(last(h).map((a) => [a.referencia, a.rosto]),
    [["p2", "maior"], ["p2", "maior"]]);
});

test("R on a photo with no face keeps the point she was seeing", async () => {
  const h = await open(server(0));
  await click(h, "left", 102, 152);
  await press(h, "r");
  assert.deepEqual(last(h).map((a) => a.x), [0.25, 0.25]);
  assert.equal(info(h, "left"), NO_FACE);
});

const faceless = () => open(server({ p1: 0, p2: 2, p3: 2 }));
const asks = (h) => last(h).map((a) => [a.referencia, a.rosto]);

test("no face on one photo, then Tab: R looks in the active one", async () => {
  const h = await faceless();
  await press(h, "z");
  await press(h, "Tab");
  await press(h, "r");
  assert.deepEqual(asks(h), [["p2", "maior"], ["p2", "maior"]]);
  assert.equal(hidden(h), false);
});

test("no face on one photo, then the arrows: R looks in the active one", async () => {
  const h = await faceless();
  await press(h, "z");
  h.el(id("left", "next")).emit("click");
  await settle();
  await press(h, "r");
  assert.deepEqual(asks(h), [["p3", "maior"], ["p3", "maior"]]);
});

test("the first face request failed on both sides: R asks again", async () => {
  let fail = true;
  const ok = server(3);
  const h = await open((a) => (fail ? refusal("Falhou.") : ok(a)));
  await press(h, "z");
  fail = false;
  await press(h, "r");
  assert.equal(h.asked.length, 4);
  assert.deepEqual(asks(h), [["p1", "maior"], ["p1", "maior"]]);
  assert.match(shown(h, "left"), /#p1-1$/);
});

test("the faces of one reference are not counted on the button of another", async () => {
  const h = await open(server({ p1: 3, p2: 1 }));
  await press(h, "z");
  await press(h, "z");
  await press(h, "Tab");
  h.held = [];
  await press(h, "r");
  assert.equal(h.held[0].asked.referencia, "p2");
  assert.equal(hidden(h), true);
});

test("the other side refusing its crop keeps its words and the faces go on", async () => {
  const ok = server(2);
  const h = await open((a) => (a.photo === "p2" ? refusal(OUTSIDE) : ok(a)));
  await press(h, "z");
  assert.equal(info(h, "right"), OUTSIDE);
  await press(h, "r");
  assert.equal(last(h)[0].rosto, 0);
});

test("fewer faces than before: said as it comes, and R starts over", async () => {
  let faces = 3;
  const h = await open((a) => server(faces)(a));
  await press(h, "z");
  faces = 1;
  await press(h, "r");
  assert.equal(info(h, "left"), NO_SUCH);
  await press(h, "r");
  assert.equal(last(h)[0].rosto, 0);
});

test("R before the first answer does not skip into the dark", async () => {
  const h = await open();
  h.held = [];
  await press(h, "z");
  await press(h, "r");
  h.held.forEach((x) => x.go());
  await settle();
  assert.equal(h.asked.length, 2);
  assert.match(shown(h, "left"), /#p1-1$/);
});

test("R while the first answer is on its way does not change the reference", async () => {
  const h = await open();
  h.held = [];
  await press(h, "z");
  await press(h, "Tab");
  await press(h, "r");
  h.held.forEach((x) => x.go());
  await settle();
  assert.deepEqual(h.asked.map((a) => a.referencia), ["p1", "p1"]);
});

test("passing fast: the earlier face never shows as the new one", async () => {
  const h = await open();
  await press(h, "z");
  h.held = [];
  await press(h, "r"); /* 2 asked */
  assert.equal(shown(h, "left"), "", "face 1 is not shown under 3 de 3");
  assert.equal(info(h, "left"), "Abrindo de perto…");
  await press(h, "r"); /* 0 wanted */
  assert.equal(h.held.length, 2);
  h.held[0].go();
  h.held[1].go();
  await settle();
  assert.equal(shown(h, "left"), "");
  assert.deepEqual(h.held.slice(2).map((x) => x.asked.rosto), [0, 0]);
  h.held[2].go();
  h.held[3].go();
  await settle();
  assert.match(shown(h, "left"), /#p1-0$/);
});

test("a late 'no face' from the pile she closed changes nothing in the next", async () => {
  const h = await open(server(0));
  h.held = [];
  await press(h, "z");
  await h.el("stacks-compare-close").emit("click");
  await compare(h);
  h.held.forEach((x) => x.go());
  await settle();
  assert.equal(isNear(h), false);
  assert.notEqual(info(h, "left"), NO_FACE);
  assert.equal(h.asked.length, 2);
});

test("the page says the key and fits it in the bar", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const region = html.split('id="stacks-compare"')[1].split('id="step-4"')[0];
  assert.match(region, /id="stacks-near-face"[^>]*>Próximo rosto</);
  assert.match(region, /\bR\b[^·]*próximo/);
});
