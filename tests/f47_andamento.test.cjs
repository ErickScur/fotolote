/* F47, screen: redoing and adapting many photos say "N de M" and can be stopped. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, l05Server, ovData, overview, cellClick, keyWith, settle, sleep, deferred";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { ovData, overview, cellClick, settle, sleep, deferred } = page;

const VIEW = { estado: "lendo", texto: "Lendo as fotos: 3 de 8", feitas: 3, total: 8, fracao: 0.375 };
const STOPPED = { status: 200, body: { parado: true, texto: "Parado. Nenhuma foto mudou." } };
const shown = (h) => !h.el("long-work").classList.contains("hidden");

function server(route, held) {
  let started = false;
  let stopped = false;
  return {
    [route]: () => {
      started = true;
      return held.promise;
    },
    progress: () => {
      if (!started) return { status: 200, body: { estado: null } };
      return { status: 200, body: stopped ? { ...VIEW, estado: "parando", texto: "Parando…" } : VIEW };
    },
    "progress/cancel": () => {
      stopped = true;
      return { status: 200, body: { ...VIEW, estado: "parando", texto: "Parando…" } };
    },
  };
}

async function stopIt(h, srv, held) {
  await sleep(450); /* the first question left before the action: the next one sees it */
  await settle();
  assert.ok(shown(h), "the bar is on the screen while the program works");
  assert.equal(h.el("long-work-text").textContent, "Lendo as fotos: 3 de 8");
  assert.equal(h.el("long-work-bar").attrs["aria-valuenow"], "38");
  await h.el("btn-long-work-stop").emit("click");
  await settle();
  assert.equal(srv.of(/^progress\/cancel$/).length, 1);
  assert.equal(h.el("long-work-text").textContent, "Parando…");
  assert.equal(h.el("btn-long-work-stop").disabled, true);
  held.resolve(STOPPED);
  await settle();
  await sleep(20);
  assert.ok(!shown(h));
  assert.equal(h.el("bulk-result-text").textContent, "Parado. Nenhuma foto mudou.");
  assert.ok(h.el("btn-bulk-undo").classList.contains("hidden"), "nothing to undo");
  const asked = srv.of(/^progress$/).length;
  await sleep(500);
  assert.equal(srv.of(/^progress$/).length, asked, "no more questions once it ended");
}

test("redoing shows N of M, stops, and says nothing changed", async () => {
  const held = deferred();
  const { h, srv } = await overview({}, ovData, server("redo-automatic", held));
  await h.el("btn-ov-redo-auto").emit("click");
  h.el("btn-modal-confirm").emit("click");  /* ends only when the program answers */
  await stopIt(h, srv, held);
  assert.equal(h.el("btn-ov-redo-auto").disabled, false);
});

test("adapting a selection shows the same bar and stops before asking anything", async () => {
  const held = deferred();
  const { h, srv } = await overview({}, ovData, server("selection/preview-apply", held));
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  h.el("btn-sel-apply").emit("click");
  await stopIt(h, srv, held);
  assert.equal(srv.of(/^selection\/apply$/).length, 0);
});

test("while a long work runs, the buttons that would start another are off", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, server("redo-automatic", held));
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  assert.equal(h.el("btn-sel-apply").disabled, false);
  h.el("btn-ov-redo-auto").emit("click");
  h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.el("btn-ov-redo-auto").disabled, true);
  assert.equal(h.el("btn-sel-apply").disabled, true, "adapting is another long work");
  h.el("sel-apply-mode").value = "copiar";
  await h.el("sel-apply-mode").emit("change");
  assert.equal(h.el("btn-sel-apply").disabled, false, "copying is her normal editing");
  held.resolve(STOPPED);
  await settle();
  assert.equal(h.el("btn-ov-redo-auto").disabled, false);
});

const RUNNING = { ...VIEW, titulo: "Refazendo a edição automática" };

test("a reloaded page shows the work going on, and reads the ensaio when it ends", async () => {
  let view = RUNNING;
  let reads = 0;
  const { h, srv } = await overview({}, ovData, {
    progress: () => ({ status: 200, body: view }),
  });
  await sleep(20);
  await settle();
  assert.ok(shown(h));
  assert.equal(h.el("long-work-title").textContent, "Refazendo a edição automática");
  assert.equal(h.el("long-work-text").textContent, "Lendo as fotos: 3 de 8");
  assert.equal(h.el("btn-long-work-stop").disabled, false);
  assert.equal(h.el("btn-ov-redo-auto").disabled, true);
  reads = h.fetchLog.filter((e) => /\/api\/sessions\/s$/.test(e.path || e)).length;
  view = { estado: null };
  await sleep(600);
  await settle();
  assert.ok(!shown(h));
  assert.equal(h.el("btn-ov-redo-auto").disabled, false);
  assert.equal(h.el("bulk-result-text").textContent, "O trabalho terminou. O ensaio foi atualizado.");
  assert.ok(h.fetchLog.filter((e) => /\/api\/sessions\/s$/.test(e.path || e)).length > reads);
  assert.equal(srv.of(/^progress\/cancel$/).length, 0);
});

test("the Stop of a reloaded page stops, and then says nothing changed", async () => {
  let view = RUNNING;
  const { h } = await overview({}, ovData, {
    progress: () => ({ status: 200, body: view }),
    "progress/cancel": () => {
      view = { ...RUNNING, estado: "parando", texto: "Parando…" };
      return { status: 200, body: view };
    },
  });
  await sleep(20);
  await settle();
  await h.el("btn-long-work-stop").emit("click");
  await settle();
  view = { estado: null };
  await sleep(600);
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "Parado. Nenhuma foto mudou.");
});
