/* F48, screen: the small-JPG warning and the files left out are said. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + "\nreturn { harness, settle };",
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, settle } = page;

const shown = (h, id) => !h.el(id).classList.contains("hidden");
const BOXES = ["small-jpg-notice", "small-jpg-export-notice"];

async function withCount(count) {
  const h = harness();
  h.data.jpg_pequenos = count;
  await settle();
  return h;
}

/* Opening a choice of photos, the way she does it. */
async function choose(h, view, opened) {
  h.extra(async (path) => {
    if (path === "/api/selection") return { status: 200, body: view };
    if (path === "/api/sessions" && opened) return { status: 200, body: opened() };
  });
  h.el("folder-input").value = "/synthetic";
  await h.el("folder-form").emit("submit");
  await settle();
}

const VIEW = { token: "t", total: 1, offset: 0, itens: [] };

test("the warning says the count after opening and next to the record button", async () => {
  const h = await withCount(3);
  for (const id of BOXES) {
    assert.ok(shown(h, id), id);
    assert.equal(h.el(id).textContent,
      "3 fotos vieram com o JPG bem menor que o NEF. O programa usa o JPG: confira se o "
      + "tamanho serve antes de entregar.");
  }
});

test("one photo, in the singular", async () => {
  const h = await withCount(1);
  assert.match(h.el(BOXES[0]).textContent, /^1 foto veio com o JPG bem menor que o NEF\./);
});

test("the warning of one ensaio does not stay on the next", async () => {
  const h = await withCount(2);
  await choose(h, VIEW, () => {
    const next = { ...h.data, session_id: "s2" };
    delete next.jpg_pequenos;
    return next;
  });
  assert.ok(shown(h, BOXES[0]));
  await h.el("selection-all").emit("click");
  await settle();
  for (const id of BOXES) assert.ok(!shown(h, id), id);
});

test("the files left out are said on the choice", async () => {
  const h = harness();
  await settle();
  const text = "3 arquivos CR3 não são aceitos e ficaram de fora.";
  await choose(h, { ...VIEW, fora: text });
  assert.ok(shown(h, "selection-left-out"));
  assert.equal(h.el("selection-left-out").textContent, text);
});

test("nothing is said on the choice when every file is accepted", async () => {
  const h = harness();
  await settle();
  await choose(h, { ...VIEW, fora: "" });
  assert.ok(!shown(h, "selection-left-out"));
});

test("a refused folder shows the sentence the program wrote", async () => {
  const h = harness();
  await settle();
  const text = "1 arquivo ARW não é aceito e ficou de fora. O programa abre fotos JPG e NEF.";
  h.extra(async (path) => {
    if (path === "/api/selection") return { status: 400, body: { erro: text } };
  });
  h.el("folder-input").value = "/synthetic";
  await h.el("folder-form").emit("submit");
  await settle();
  assert.equal(h.el("status-banner").textContent, text);
  assert.ok(shown(h, "status-banner"));
  assert.equal(h.el("btn-open-folder").disabled, false);
});
