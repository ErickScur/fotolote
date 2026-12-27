/* F77: the quiet line about the faces, from `rostos` in the state of the ensaio. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "settle, overview, ovData";
/* The wait between two readings becomes a timer the test fires by hand. */
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8")
    .replace("ms !== 6000 &&", "ms !== 6000 && ms !== 10000 &&") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { settle, overview, ovData } = page;

const UNAVAILABLE = "Não foi possível procurar rostos nas fotos. O resto funciona como sempre.";
const progress = (n) => `Rostos procurados em ${n} de 3 fotos.`;
const faces = (estado, feitas) => ({ estado, feitas, total: 3 });

async function bench(rostos) {
  let line = null;
  const reads = [];
  const answer = { rostos };
  const { h } = await overview({}, (h) => {
    ovData(h);
    h.data.rostos = rostos;
    h.el("ov-guide").after = (node) => { line = node; };
  });
  h.extra(async (path, method) => {
    if (path !== "/api/sessions/s" || method !== "GET") return null;
    reads.push(1);
    return { status: 200, body: { ...h.data, rostos: answer.rostos } };
  });
  const said = () => (line && !line.classList.contains("hidden") ? line.textContent : "");
  const tick = async () => { await h.tick(); await settle(); };
  return { h, said, tick, reads, answer, line: () => line };
}

test("nothing is said when the search is done, even short of the total", async () => {
  for (const rostos of [faces("ok", 2), undefined]) {
    const { h, said } = await bench(rostos);
    assert.equal(said(), "");
    assert.equal(h.pendingTimers(), 0, "nothing to ask about");
  }
});

test("a detector that is not there is said once, without asking again", async () => {
  const { h, said, line } = await bench(faces("indisponivel", 0));
  assert.equal(said(), UNAVAILABLE);
  assert.equal(line().attrs.role, "status");
  assert.equal(h.pendingTimers(), 0);
});

test("the search says how far it got and the line goes away when it ends", async () => {
  const { h, said, tick, answer, reads } = await bench(faces("procurando", 0));
  assert.equal(said(), progress(0));
  answer.rostos = faces("procurando", 2);
  await tick();
  assert.equal(said(), progress(2));
  answer.rostos = faces("ok", 3);
  await tick();
  assert.equal(said(), "");
  assert.equal(h.pendingTimers(), 0);
  assert.equal(reads.length, 2);
});

test("a search that stands still is left alone after a minute", async () => {
  const { h, said, tick, reads } = await bench(faces("procurando", 1));
  for (let i = 0; i < 20 && h.pendingTimers(); i += 1) await tick();
  assert.equal(reads.length, 6);
  assert.equal(h.pendingTimers(), 0);
  assert.equal(said(), progress(1));
});
