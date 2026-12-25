/* F50, step "Gravar": each folder is named, and what the queue records shows without leaving. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, ready, settle, twoStatus, qBody, qEntry";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, ready, settle, twoStatus, qBody, qEntry } = page;

test("each line of the result names its folder, never the way to it", async () => {
  const h = harness();
  await ready(h);
  const status = twoStatus("concluida", "concluida", { estado: "concluida" });
  status.destinos[0].destino = "/Users/ana/Ensaio/entrega";
  status.destinos[1].destino = "E:\\provas\\";
  h.api(async () => ({ status: 200, body: status }));
  await h.goStep4();
  await settle();
  const lines = h.el("export-dest-list").children.map((c) => c.textContent);
  assert.match(lines[0], /^Pen Drive em “entrega”: pronto/);
  assert.match(lines[1], /^Prova com marca em “provas”: pronto/);
  assert.doesNotMatch(lines.join(" "), /Users|ana/);
});

for (const how of ["finishes", "leaves the queue"]) {
  test(`step 4 stops saying paused when the queue ${how}`, async () => {
    let sid = null;
    let done = false;
    const h = harness({
      queue: async () => {
        const entry = qEntry(1, done ? "concluida" : "gravando", { sessao: sid });
        const gone = done && how === "leaves the queue";
        return { status: 200, body: qBody({ estado: done ? "parada" : "rodando", entradas: gone ? [] : [entry] }) };
      },
    });
    await ready(h);
    h.api(async (path) => {
      sid = path.split("/")[3];
      const state = done ? "concluida" : "pausada";
      return { status: 200, body: twoStatus(state, state, { estado: state }) };
    });
    await h.goStep4();
    await settle();
    assert.equal(h.el("btn-export-resume").classList.contains("hidden"), false);
    await h.tick();
    done = true;
    await h.tick();
    await settle();
    assert.equal(h.el("btn-export-resume").classList.contains("hidden"), true);
    assert.match(h.el("export-dest-list").children[0].textContent, /pronto/);
  });
}

test("what changed since the recording is said beside the result", async () => {
  const h = harness();
  await ready(h);
  const status = twoStatus("concluida", "concluida", { estado: "concluida" });
  status.resumo.mudaram_texto = "3 fotos mudaram depois desta gravação.";
  h.api(async () => ({ status: 200, body: status }));
  await h.goStep4();
  await settle();
  assert.match(h.el("export-result").textContent, /3 fotos mudaram depois desta gravação\./);
});

test("while the queue records, step 4 offers neither pause, continue nor cancel", async () => {
  const h = harness();
  await ready(h);
  const status = twoStatus("em_andamento", "em_andamento", { estado: "em_andamento", na_fila: true });
  h.api(async () => ({ status: 200, body: status }));
  await h.goStep4();
  await settle();
  for (const id of ["btn-export-pause", "btn-export-resume", "btn-export-cancel"]) {
    assert.equal(h.el(id).classList.contains("hidden"), true, id);
  }
});

test("a destination with a failure is not called just ready", async () => {
  const h = harness();
  await ready(h);
  const status = twoStatus("concluida", "concluida", { estado: "concluida" });
  h.api(async () => ({ status: 200, body: status }));
  await h.goStep4();
  await settle();
  const lines = h.el("export-dest-list").children.map((c) => c.textContent);
  assert.match(lines[1], /: pronto com falha \(12 de 41\)/);
});
