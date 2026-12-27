/* F59, screen: a click in the comparison opens the same spot of both photos, one to one. */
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

const id = (side, part) => `stacks-cmp-${side}-${part}`;
const PHOTO = { foto_largura: 6000, foto_altura: 4000 };

function answer(asked, extra = {}) {
  const box = {
    x0: Math.round(asked.x * 6000 - asked.largura / 2),
    y0: Math.round(asked.y * 4000 - asked.altura / 2),
    largura: asked.largura,
    altura: asked.altura,
    ...PHOTO,
    x: asked.x,
    y: asked.y,
    achou: true,
    ...extra,
  };
  return {
    ok: true,
    status: 200,
    headers: { get: (name) => (name === "X-Fotolote-Recorte" ? JSON.stringify(box) : null) },
    blob: async () => ({ tag: asked.photo }),
  };
}

const refusal = (erro) => ({ ok: false, status: 400, json: async () => ({ erro }) });

/* The comparison open: p1 on the left, p2 on the right, pictures of 400 x 267 in the panes. */
async function near(reply = answer) {
  const h = harness({ tags: true });
  h.asked = [];
  h.held = null; /* a list: the answers wait to be released */
  h.left = [];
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
  const compare = (node) =>
    node.textContent === "Comparar" ? node : node.children.map(compare).find(Boolean);
  await compare(h.el("stacks-list")).emit("click");
  await settle();
  h.win.devicePixelRatio = 2;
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

async function click(h, side, clientX, clientY) {
  const pane = h.el(id(side, "pane"));
  await pane.emit("pointerdown", { clientX, clientY, pointerId: 1 });
  await pane.emit("pointerup", { clientX, clientY, pointerId: 1 });
  await settle();
}

async function drag(h, side, from, to) {
  const pane = h.el(id(side, "pane"));
  await pane.emit("pointerdown", { clientX: from[0], clientY: from[1], pointerId: 1 });
  await pane.emit("pointermove", { clientX: to[0], clientY: to[1], pointerId: 1 });
  await pane.emit("pointerup", { clientX: to[0], clientY: to[1], pointerId: 1 });
  await settle();
}

const isNear = (h) => h.el("stacks-compare").classList.contains("near");
const info = (h, side) => h.el(id(side, "info")).textContent;
const shown = (h, side) => h.el(id(side, "near")).src;
const of = (h, photo) => h.asked.filter((a) => a.photo === photo);
const decisions = (h) => h.fetchLog.filter((f) => /\/(choose|left-out)$/.test(f.path));
const next = async (h, side) => {
  await h.el(id(side, "next")).emit("click");
  await settle();
};

test("a click asks both sides for that spot, in screen pixels, and decides nothing", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  assert.equal(isNear(h), true);
  const spot = { referencia: "p1", x: 0.25, y: 0.5, largura: 800, altura: 600 };
  assert.deepEqual(h.asked, [{ photo: "p1", ...spot }, { photo: "p2", ...spot }]);
  assert.match(shown(h, "left"), /#p1$/);
  assert.match(shown(h, "right"), /#p2$/);
  assert.equal(h.el(id("left", "near")).style.width, "400px");
  assert.equal(h.el(id("left", "near")).style.height, "300px");
  assert.equal(h.el("stacks-near-off").classList.contains("hidden"), false);
  assert.equal(h.el("stacks-zoom-label").textContent, "Tamanho real");
  assert.equal(h.el("stacks-zoom-in").disabled, true);
  assert.deepEqual(decisions(h), []);
});

test("the clicked side is the reference", async () => {
  const h = await near();
  await click(h, "right", 302, 152);
  assert.deepEqual(h.asked.map((a) => [a.referencia, a.x]), [["p2", 0.75], ["p2", 0.75]]);
});

test("the click follows the zoom and the displacement", async () => {
  const h = await near();
  await h.el("stacks-zoom-in").emit("click");
  await h.el("stacks-zoom-in").emit("click");
  await drag(h, "left", [100, 100], [140, 130]);
  assert.equal(h.asked.length, 0, "dragging is not clicking");
  await click(h, "left", 42, 182);
  assert.equal(h.asked[0].x, 0.25);
  assert.equal(h.asked[0].y, 0.5);
});

test("a click beside the picture does nothing", async () => {
  const h = await near();
  await click(h, "left", 200, 10);
  await click(h, "left", 200, 295);
  assert.equal(isNear(h), false);
  assert.equal(h.asked.length, 0);
});

test("the pointer moving a little is still a click", async () => {
  const h = await near();
  await drag(h, "left", [102, 152], [104, 153]);
  assert.equal(isNear(h), true);
});

test("the piece asked stays inside the limits of the route", async () => {
  const h = await near();
  h.el(id("left", "pane")).clientWidth = 900;
  h.el(id("left", "pane")).clientHeight = 20;
  await h.key("z");
  assert.deepEqual([of(h, "p1")[0].largura, of(h, "p1")[0].altura], [1600, 64]);
});

test("a spot not found is said on that side", async () => {
  const h = await near((a) => answer(a, { achou: a.photo !== "p2" }));
  await click(h, "left", 102, 152);
  assert.equal(info(h, "right"), "Confira se é a mesma pessoa. Arraste para acertar.");
  assert.doesNotMatch(info(h, "left"), /Confira/);
});

test("one side failing does not erase the other", async () => {
  const words = "Esse ponto ficou fora do corte da outra foto.";
  const h = await near((a) => (a.photo === "p2" ? refusal(words) : answer(a)));
  await click(h, "left", 102, 152);
  assert.equal(info(h, "right"), words);
  assert.match(shown(h, "left"), /#p1$/);
  assert.equal(shown(h, "right"), "");
});

test("arrows keep the reference, even after it leaves the screen", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  const first = shown(h, "right");
  await next(h, "right");
  assert.deepEqual([h.asked.at(-1).photo, h.asked.at(-1).referencia], ["p3", "p1"]);
  assert.ok(h.revoked.includes(first));
  await next(h, "left"); /* p1 is gone from the screen */
  assert.deepEqual(h.asked.at(-1), {
    photo: "p2", referencia: "p1", x: 0.25, y: 0.5, largura: 800, altura: 600,
  });
});

test("one request at a time on a side, and then only the last one wanted", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  h.held = [];
  await h.el(id("right", "pane")).emit("pointerdown", { clientX: 1, clientY: 1 });
  await h.el(id("right", "pane")).emit("pointercancel");
  await h.key("ArrowRight"); /* p3 asked */
  await h.key("ArrowLeft"); /* p2 */
  await h.key("ArrowRight"); /* p3 */
  await h.key("ArrowLeft"); /* p2 */
  assert.equal(h.held.length, 1);
  assert.equal(shown(h, "right"), "", "the photo that left is not shown under another name");
  h.held[0].go();
  await settle();
  assert.equal(shown(h, "right"), "", "the late answer is ignored");
  assert.deepEqual(h.held.map((x) => x.asked.photo), ["p3", "p2"]);
  h.held[1].go();
  await settle();
  assert.match(shown(h, "right"), /#p2$/);
  assert.equal(h.held.length, 2);
});

test("an answer for an earlier spot is ignored", async () => {
  const h = await near();
  h.held = [];
  await click(h, "left", 102, 152);
  await h.key("Escape");
  await click(h, "left", 302, 152);
  assert.equal(h.held.length, 2, "still the first pair on the way");
  h.held[0].go();
  h.held[1].go();
  await settle();
  assert.equal(shown(h, "left"), "");
  assert.deepEqual(h.held.slice(2).map((x) => x.asked.x), [0.75, 0.75]);
});

test("closing the comparison frees the pictures and drops what was on the way", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  const urls = [shown(h, "left"), shown(h, "right")];
  h.held = [];
  await next(h, "right");
  await h.el("stacks-compare-close").emit("click");
  h.held[0].go();
  await settle();
  assert.equal(isNear(h), false);
  assert.ok(urls.every((u) => h.revoked.includes(u)));
  assert.equal(shown(h, "left") + shown(h, "right"), "");
  assert.equal(h.held.length, 1);
});

test("dragging close up moves only that side, asked when she lets go", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  h.asked.length = 0;
  const pane = h.el(id("right", "pane"));
  await pane.emit("pointerdown", { clientX: 200, clientY: 150, pointerId: 1 });
  await pane.emit("pointermove", { clientX: 140, clientY: 180, pointerId: 1 });
  await settle();
  assert.equal(h.asked.length, 0);
  assert.equal(h.el(id("right", "near")).style.transform, "translate(-60px, 30px)");
  assert.equal(h.el(id("left", "near")).style.transform, "translate(0px, 0px)");
  await pane.emit("pointerup", { clientX: 140, clientY: 180, pointerId: 1 });
  await settle();
  assert.equal(h.asked.length, 1);
  assert.deepEqual(h.asked[0], {
    photo: "p2", referencia: "p2", x: (1500 + 120) / 6000, y: (2000 - 60) / 4000,
    largura: 800, altura: 600,
  });
  assert.equal(h.el(id("right", "near")).style.transform, "translate(0px, 0px)");
  assert.equal(isNear(h), true);
  await next(h, "right");
  assert.equal(h.asked.at(-1).referencia, "p1", "the next photo is searched again");
});

test("Esc leaves close up first, then closes; a click and the button leave too", async () => {
  const h = await near();
  const open = () => !h.el("stacks-compare").classList.contains("hidden");
  await click(h, "left", 102, 152);
  await h.key("Escape");
  assert.deepEqual([isNear(h), open()], [false, true]);
  await h.key("Escape");
  assert.equal(open(), false);
  const other = await near();
  await click(other, "left", 102, 152);
  await click(other, "right", 200, 150);
  assert.equal(isNear(other), false);
  await click(other, "left", 102, 152);
  await other.el("stacks-near-off").emit("click");
  assert.equal(isNear(other), false);
  assert.equal(other.el("stacks-near-off").classList.contains("hidden"), true);
  assert.equal(other.el("stacks-zoom-label").textContent, "100%");
  assert.equal(other.el("stacks-zoom-in").disabled, false);
});

test("Z opens at the centre of the active side, then at the last spot, and leaves", async () => {
  /* F79: Z asks for the largest face first; with no face it opens at the centre. */
  const none = { erro: "Nenhum rosto achado nesta foto.", rostos: 0 };
  const h = await near((a) =>
    a.rosto === undefined ? answer(a) : { ok: false, status: 400, json: async () => none });
  await h.key("z");
  assert.deepEqual([h.asked[0].referencia, h.asked[0].rosto], ["p1", "maior"]);
  assert.deepEqual(h.asked.slice(-2).map((a) => [a.photo, a.x, a.y]),
    [["p1", 0.5, 0.5], ["p2", 0.5, 0.5]]);
  assert.equal(isNear(h), true);
  await h.key("Z");
  assert.equal(isNear(h), false);
  await click(h, "right", 302, 152);
  await h.key("z");
  h.asked.length = 0;
  await h.key("z");
  assert.deepEqual([h.asked[0].referencia, h.asked[0].x], ["p2", 0.75]);
});

test("close up, + and - do nothing and X leaves the photo out as before", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  await h.key("+");
  await h.key("Escape");
  assert.equal(h.el("stacks-zoom-label").textContent, "100%");
  await h.key("z");
  await h.key("x");
  assert.equal(decisions(h).length, 1);
  assert.ok(decisions(h)[0].path.endsWith("/photos/p1/left-out"));
  assert.equal(isNear(h), true);
});

test("the page says how to see close up", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const region = html.split('id="stacks-compare"')[1].split('id="step-4"')[0];
  for (const p of ["left-near", "right-near", "near-off"]) assert.ok(region.includes(p), p);
  assert.match(region, />Foto inteira</);
  assert.match(region, /Clique num rosto/);
  assert.match(region, /\bZ\b/);
});

const pause = () => new Promise((done) => setTimeout(done, 600));
const resize = (h) => h.listeners.resize.forEach((fn) => fn({}));

test("a new window size asks the pieces again, once, after it stops", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  h.asked.length = 0;
  h.held = [];
  for (const width of [500, 600, 700]) {
    for (const side of ["left", "right"]) h.el(id(side, "pane")).clientWidth = width;
    resize(h);
    await settle();
  }
  assert.equal(h.asked.length, 0, "not while the window is moving");
  await pause();
  assert.deepEqual(h.asked.map((a) => [a.photo, a.largura]), [["p1", 1400], ["p2", 1400]]);
});

test("an answer arriving while the window moves does not start another request", async () => {
  const h = await near();
  h.held = [];
  await click(h, "left", 102, 152);
  h.el(id("left", "pane")).clientWidth = 500;
  resize(h);
  h.held[0].go();
  await settle();
  assert.equal(h.asked.length, 2);
  await pause();
  assert.deepEqual(h.asked.slice(2).map((a) => [a.photo, a.largura]), [["p1", 1000]]);
});

test("the network failing is said and does not leave the side waiting for ever", async () => {
  const h = await near((a) => {
    if (a.photo === "p2") throw new TypeError("Failed to fetch");
    return answer(a);
  });
  await click(h, "left", 102, 152);
  assert.equal(info(h, "right"), "Não foi possível mostrar esta foto de perto.");
  await next(h, "right");
  assert.match(shown(h, "right"), /#p3$/);
});

test("a refusal removes the piece that side was showing", async () => {
  let refuse = false;
  const h = await near((a) => (refuse ? refusal("Recusado.") : answer(a)));
  await click(h, "left", 102, 152);
  const old = shown(h, "right");
  refuse = true;
  await drag(h, "right", [200, 150], [140, 150]);
  assert.equal(shown(h, "right"), "");
  assert.ok(h.revoked.includes(old));
  assert.equal(info(h, "right"), "Recusado.");
});

test("a new piece of the same photo frees the one it replaces", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  const old = shown(h, "right");
  await drag(h, "right", [200, 150], [140, 150]);
  assert.notEqual(shown(h, "right"), old);
  assert.ok(h.revoked.includes(old));
});

test("a click before the picture arrives does nothing", async () => {
  const h = await near();
  h.mode("pending");
  await next(h, "right");
  await click(h, "right", 302, 152);
  assert.equal(isNear(h), false);
  assert.equal(h.asked.length, 0);
});

test("the dragged centre stops where the piece stays inside the photo", async () => {
  const h = await near();
  await click(h, "left", 102, 152);
  await drag(h, "right", [200, 150], [-90000, -90000]);
  assert.deepEqual([h.asked.at(-1).x, h.asked.at(-1).y], [5600 / 6000, 3700 / 4000]);
  await drag(h, "right", [200, 150], [90000, 90000]);
  assert.deepEqual([h.asked.at(-1).x, h.asked.at(-1).y], [400 / 6000, 300 / 4000]);
});
