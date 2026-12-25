/* F49, screen: a tie says so; a suggestion she has not confirmed can be confirmed. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, openStacks, stackBody, sPhoto, photoLi, liTexts, walk, textsOf, settle, "
  + "overview, ovData, keyWith";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, openStacks, stackBody, sPhoto, photoLi, liTexts, walk, textsOf, settle } = page;
const { overview, ovData, keyWith } = page;

const TIE = "Não dá para dizer qual está mais nítida. Compare.";
const one = (fotos) =>
  stackBody({ pilhas: [{ id: "k1", group_id: "g", manter_todas: false, fotos }] });
const buttons = (node) => walk(node).filter((n) => n.tagName === "BUTTON");
const labels = (node) => buttons(node).map((b) => b.textContent);

test("a stack with no suggestion says so once and never calls a photo the sharpest", async () => {
  const h = harness();
  const body = one([
    sPhoto("p1", { nitidez: 100, motivo: TIE }),
    sPhoto("p2", { nitidez: 95, motivo: TIE }),
  ]);
  await openStacks(h, body);
  const all = textsOf(h.el("stacks-list"));
  assert.equal(all.filter((t) => t === TIE).length, 1);
  assert.ok(!all.join(" ").includes("mais nítida ·"));
  assert.ok(!liTexts(photoLi(h, "p1")).includes("mais nítida"));
  assert.deepEqual(labels(photoLi(h, "p1")), ["Escolher esta"]);
});

test("the suggestion can be confirmed until she confirms it", async () => {
  const h = harness();
  const marked = { sugerida: true, escolhida: true, confirmada: false, motivo: "A mais nítida." };
  const sent = [];
  const body = one([sPhoto("p1", marked), sPhoto("p2", {})]);
  await openStacks(h, body, async (path, method, payload) => {
    if (method === "POST") sent.push([path, payload]);
    return {
      status: 200,
      body: method === "POST"
        ? one([sPhoto("p1", { ...marked, confirmada: true }), sPhoto("p2", {})])
        : body,
    };
  });
  assert.deepEqual(labels(photoLi(h, "p1")), ["Confirmar esta"]);
  await buttons(photoLi(h, "p1"))[0].emit("click");
  await settle();
  assert.deepEqual(sent, [["/stacks/k1/choose", { source_id: "p1" }]]);
  assert.deepEqual(labels(photoLi(h, "p1")), []);
});

test("side by side, the unconfirmed suggestion can be confirmed there too", async () => {
  const h = harness();
  const marked = { sugerida: true, escolhida: true, confirmada: false, motivo: "A mais nítida." };
  await openStacks(h, one([sPhoto("p1", marked), sPhoto("p2", {})]));
  const compare = buttons(h.el("stacks-list")).find((b) => b.textContent === "Comparar");
  await compare.emit("click");
  await settle();
  assert.equal(h.el("stacks-cmp-left-choose").disabled, false);
  assert.equal(h.el("stacks-cmp-left-choose").textContent, "Confirmar esta");
  assert.equal(h.el("stacks-cmp-right-choose").textContent, "Escolher esta");
});

const count = (h) => h.el("ov-count-stacks").textContent;
const pile = (id) => ({
  id, group_id: "g", manter_todas: false, fotos: [sPhoto("p1", {}), sPhoto("p2", {})],
});

test("the button gets its count when the preparation ends, and edits keep it", async () => {
  let calls = 0;
  const { h, srv } = await overview({}, (h) => {
    ovData(h);
    h.stacks(async () => {
      calls += 1;
      return {
        status: 200,
        body: calls === 1
          ? stackBody({ estado: "calculando", pilhas: [] })
          : stackBody({ pilhas: [pile("k1"), pile("k2"), pile("k3")] }),
      };
    });
  });
  assert.equal(count(h), "");
  await h.tick();  /* the next question */
  assert.equal(count(h), " (3)", "counted without a reload");
  h.data.photos[0].pilha = { id: "k1", escolhida: false, tamanho: 2 };
  await keyWith(h, "x");
  assert.equal(srv.of(/left-out$/).length, 1);
  assert.equal(count(h), " (3)", "one adjusted photo is not the whole count");
  assert.equal(h.pendingTimers(), 0);
  assert.equal(calls, 2, "no more questions once it ended");
});

test("closing the program stops the question about the preparation", async () => {
  const { h } = await overview({}, (h) => {
    ovData(h);
    h.stacks(async () => ({ status: 200, body: stackBody({ estado: "calculando", pilhas: [] }) }));
  });
  assert.equal(h.pendingTimers(), 1);
  await h.el("btn-close-yes").emit("click");
  await settle();
  await h.tick();
  assert.equal(h.pendingTimers(), 0);
});
