/* F45, screen: checking the space after a recording shows the new estimate. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const { harness, ready, fillDest, settle } = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8")
    + "\nreturn { harness, ready, fillDest, settle };",
)((name) => (name === "node:test" ? { test() {} } : require(name)));

const summary = { total: 2, exportadas: 2, a_exportar: 0, pendentes: 0, falhas: 0, texto: "" };
const fresh = {
  fotos: 0, aprovadas: 2, bytes_estimados: 0, bytes_livres: 50, cabe: true,
  texto: "Todas as fotos já estão gravadas neste destino.",
};

for (const estado of ["concluida", "cancelada"]) {
  test(`check space after a recording (${estado}) shows the new estimate`, async () => {
    const h = harness();
    h.api(async (path) => ({
      status: 200,
      body: path.endsWith("/estimate")
        ? fresh
        : { estado, resumo: summary, falhas: [], destinos: [] },
    }));
    await ready(h);
    await fillDest(h);
    await settle();
    assert.equal(h.el("export-estimate").textContent, "");
    await h.el("btn-export-check").emit("click");
    await settle();
    assert.equal(h.el("export-estimate").textContent, fresh.texto);
  });
}
