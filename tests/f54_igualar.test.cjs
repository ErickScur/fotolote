/* F54, screen: the marked photos of a burst are brought to the same light, with a preview. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, keyWith, picked";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, sleep, overview, ovData, cellClick, keyWith } = page;

const STALE = "Esse alcance não vale mais. Confira de novo antes de igualar.";
const TEACH = /rajada.*ginásio.*LED/;
const banner = (h) => h.el("status-banner").textContent;
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const asking = (h) => !hidden(h, "group-modal");
const result = (h) => h.el("bulk-result-text").textContent;
const previews = (srv) => srv.of(/^selection\/preview-apply$/);
const applies = (srv) => srv.of(/^selection\/apply$/);
const reads = (h) => h.fetchLog.filter((e) => e.path === "/api/sessions/s" && e.method === "GET");
const later = async (ms = 30) => {
  await sleep(ms);
  await settle();
};

const reach = (extra = {}) => ({
  status: 200,
  body: {
    modo: "igualar", vao_mudar: 2, alvo_ids: ["p2", "p3"], plano: "plano1",
    texto: "2 fotos vão mudar. 1 foto não faz parte de uma sequência de 3.", ...extra,
  },
});

/* What the server does when it writes: new revisions on p2 and p3, and the whole state. */
function write(h) {
  for (const p of h.data.photos.filter((x) => ["p2", "p3"].includes(x.id))) {
    p.controls = { ...p.controls, exposure_ev: 0.3 };
    p.recipe_revision_id += 10;
  }
  h.data.summary = { ...h.data.summary, can_undo: true };
}

async function grid(over = {}, ids = ["p2", "p3", "p4"]) {
  const ref = {};
  const { h, srv } = await overview({}, ovData, {
    "selection/preview-apply": async () => reach(),
    "selection/apply": async () => {
      write(ref.h);
      return {
        status: 200,
        body: { alteradas: 2, texto: "2 fotos ajustadas.",
          state: { ...ref.h.data, session_id: "s" } },
      };
    },
    ...over,
  });
  ref.h = h;
  await cellClick(h, ids[0]);
  for (const id of ids.slice(1)) await cellClick(h, id, { ctrlKey: true });
  return { h, srv };
}

async function press(h, id) {
  h.el(id).focus();
  h.el(id).emit("click");
  await later();
}

test("the preview needs no reference and nothing is written before she confirms", async () => {
  const { h, srv } = await grid();
  assert.equal(h.el("btn-even").disabled, false);
  await press(h, "btn-even");
  assert.deepEqual(previews(srv).map((e) => e.body),
    [{ source_ids: ["p2", "p3", "p4"], modo: "igualar" }]);
  assert.equal(applies(srv).length, 0);
  assert.equal(asking(h), true);
  const text = h.el("modal-reach-text").textContent;
  assert.match(text, /2 fotos vão mudar\. 1 foto não faz parte de uma sequência de 3\./);
  assert.match(text, TEACH);
  assert.match(text, /Ctrl\+Z/);
  assert.equal(h.el("btn-modal-confirm").textContent, "Igualar as fotos");
  assert.equal(hidden(h, "modal-option-row"), true);
});

test("cancelling writes nothing and gives the focus back to the button", async () => {
  const { h, srv } = await grid();
  await press(h, "btn-even");
  await h.el("btn-modal-cancel").emit("click");
  await later();
  assert.equal(applies(srv).length, 0);
  assert.equal(h.doc.activeElement, h.el("btn-even"));
});

test("confirming sends the plan once, even clicked twice, and shows the new photos", async () => {
  const { h, srv } = await grid();
  h.el("btn-even").focus();
  h.el("btn-even").emit("click");
  h.el("btn-even").emit("click");
  await later();
  assert.equal(previews(srv).length, 1);
  h.el("btn-modal-confirm").emit("click");
  h.el("btn-modal-confirm").emit("click");
  await later();
  assert.deepEqual(applies(srv).map((e) => e.body),
    [{ source_ids: ["p2", "p3", "p4"], modo: "igualar", plano: "plano1" }]);
  assert.equal(result(h), "2 fotos ajustadas.");
  assert.equal(hidden(h, "btn-bulk-undo"), false);
  const cell = h.el("ov-grid-track").children.find((c) => c.attrs["data-photo"] === "p3");
  assert.match(JSON.stringify(cell.children.map((c) => (c.children[0] || {}).src)), /rev=11/);
  await keyWith(h, "z", { ctrlKey: true });
  await later();
  assert.equal(h.fetchLog.filter((e) => /\/undo$/.test(e.path)).length, 1, "one Ctrl+Z");
});

test("after applying, the focus is back on the button", async () => {
  const { h } = await grid();
  await press(h, "btn-even");
  await press(h, "btn-modal-confirm");
  assert.equal(h.doc.activeElement, h.el("btn-even"));
});

test("nothing to change: it says so and offers no apply", async () => {
  const ref = {};
  const { h, srv } = await grid({
    "selection/preview-apply": async () => {
      ref.h.doc.activeElement = null;  /* the browser drops it when the button goes grey */
      return reach({ vao_mudar: 0, alvo_ids: [], texto: "Nenhuma foto vai mudar." });
    },
  });
  ref.h = h;
  await press(h, "btn-even");
  assert.equal(asking(h), false);
  assert.equal(result(h), "Nenhuma foto vai mudar.");
  assert.equal(hidden(h, "btn-bulk-undo"), true);
  assert.equal(applies(srv).length, 0);
  assert.equal(h.doc.activeElement, h.el("btn-even"));
});

test("a refused plan shows the sentence and lets her check again", async () => {
  const { h, srv } = await grid({
    "selection/apply": async () => ({ status: 400, body: { erro: STALE } }),
  });
  await press(h, "btn-even");
  await press(h, "btn-modal-confirm");
  assert.equal(banner(h), STALE);
  assert.equal(h.el("btn-even").disabled, false);
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 2);
  assert.equal(asking(h), true);
});

for (const [wrote, words] of [[true, /Igualar entrou/], [false, /Igualar não entrou/]]) {
  test(`a lost answer reads the ensaio and says what happened: wrote ${wrote}`, async () => {
    const ref = {};
    const { h } = await grid({
      "selection/apply": async () => {
        if (wrote) write(ref.h);
        return { status: 500, body: { erro: "O disco não respondeu." } };
      },
    });
    ref.h = h;
    const before = reads(h).length;
    await press(h, "btn-even");
    await press(h, "btn-modal-confirm");
    assert.equal(reads(h).length, before + 1);
    assert.match(banner(h), words);
  });
}

test("while the ensaio could not be read again there is no new preview", async () => {
  const ref = {};
  const { h, srv } = await grid({
    "selection/apply": async () => {
      ref.h.netFail(true);
      return { status: 500, body: { erro: "O disco não respondeu." } };
    },
  });
  ref.h = h;
  await press(h, "btn-even");
  await press(h, "btn-modal-confirm");
  assert.match(banner(h), /Ainda não dá para saber/);
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 1);
  assert.equal(asking(h), false);
  h.netFail(false);
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 1, "the click that finds out does not preview");
  assert.match(banner(h), /Igualar não entrou/);
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 2);
});

test("the preview waits for the automatic save", async () => {
  const held = deferred();
  const { h, srv } = await grid({
    "photos/p3/autosave": async () => { await held.promise; },
  }, ["p3"]);
  await h.el("btn-view-photo").emit("click");
  await settle();
  h.el("ctrl-exposure").value = "0.4";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await settle();
  await h.el("btn-view-grid").emit("click");
  await settle();
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 0);
  held.resolve();
  await later();
  assert.equal(previews(srv).length, 1);
});

test("it has the long bar with Stop, and a stopped preview writes nothing", async () => {
  const held = deferred();
  let started = false;
  const view = { estado: "lendo", texto: "Lendo as fotos: 1 de 3", fracao: 0.3 };
  const { h, srv } = await grid({
    "selection/preview-apply": async () => {
      started = true;
      await held.promise;
      return { status: 200, body: { parado: true, texto: "Parado. Nenhuma foto mudou." } };
    },
    progress: () => ({ status: 200, body: started ? view : { estado: null } }),
  });
  h.el("btn-even").emit("click");
  await later(500);
  assert.equal(hidden(h, "long-work"), false);
  assert.equal(h.el("btn-even").disabled, true);
  held.resolve();
  await later();
  assert.equal(hidden(h, "long-work"), true);
  assert.equal(asking(h), false);
  assert.equal(result(h), "Parado. Nenhuma foto mudou.");
  assert.equal(applies(srv).length, 0);
});

test("another ensaio in the middle: the answer is dropped", async () => {
  const held = deferred();
  const { h, srv } = await grid({
    "selection/preview-apply": async () => { await held.promise; return reach(); },
  });
  await press(h, "btn-even");
  h.data.summary = { can_undo: true };
  h.data.session_id = "outro";
  await keyWith(h, "z", { ctrlKey: true });
  await later();
  assert.equal(h.fetchLog.filter((e) => /\/undo$/.test(e.path)).length, 1);
  held.resolve();
  await later();
  assert.equal(asking(h), false);
  assert.equal(applies(srv).length, 0);
});

test("another ensaio while it writes: nothing of the old answer is shown", async () => {
  const held = deferred();
  const { h } = await grid({
    "selection/apply": async () => {
      await held.promise;
      return { status: 200, body: { alteradas: 2, texto: "2 fotos ajustadas." } };
    },
  });
  await press(h, "btn-even");
  await press(h, "btn-modal-confirm");
  h.data.summary = { can_undo: true };
  h.data.session_id = "outro";
  await keyWith(h, "z", { ctrlKey: true });
  await later();
  held.resolve();
  await later();
  assert.doesNotMatch(result(h), /2 fotos ajustadas/);
});

test("an adjustment of a marked photo not saved yet holds the preview", async () => {
  const { h, srv } = await grid({
    "photos/p3/autosave": async () => ({ status: 500, body: { erro: "Não foi salvo." } }),
  }, ["p3"]);
  await h.el("btn-view-photo").emit("click");
  await settle();
  h.el("ctrl-exposure").value = "0.4";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await later();
  await h.el("btn-view-grid").emit("click");
  await settle();
  await press(h, "btn-even");
  assert.equal(previews(srv).length, 0);
  assert.match(banner(h), /nada foi igualado/);
});

test("Stop while it writes: the bar is there, and a stop leaves nothing to undo", async () => {
  const held = deferred();
  let started = false;
  const view = { estado: "editando", texto: "Igualando: 1 de 2", fracao: 0.5 };
  const { h, srv } = await grid({
    "selection/apply": async () => {
      started = true;
      await held.promise;
      return { status: 200, body: { parado: true, texto: "Parado. Nenhuma foto mudou." } };
    },
    progress: () => ({ status: 200, body: started ? view : { estado: null } }),
  });
  await press(h, "btn-even");
  h.el("btn-modal-confirm").emit("click");
  await later(500);
  assert.equal(hidden(h, "long-work"), false);
  await press(h, "btn-long-work-stop");
  assert.equal(srv.of(/^progress\/cancel$/).length, 1);
  held.resolve();
  await later();
  assert.equal(result(h), "Parado. Nenhuma foto mudou.");
  assert.equal(hidden(h, "btn-bulk-undo"), true);
});

test("the button says when to use it and fits the one-line bar", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const bar = html.split('id="selection-bar"')[1].split("</section>")[0];
  const [, attrs, label] = bar.match(/<button[^>]*id="btn-even"([^>]*)>([^<]*)</);
  assert.equal(label.trim(), "Igualar luz e cor");
  assert.match(attrs, /title="[^"]*rajada[^"]*ginásio[^"]*LED[^"]*"/);
});

/* A sum piled up by key, over the marked ones. */
async function summed() {
  const { h, srv } = await grid({}, ["p2", "p3"]);
  await keyWith(h, "=");
  for (const f of h.listeners.keyup || []) f({ key: "=" });
  await later(350);
  assert.equal(hidden(h, "sum-bar"), false);
  return { h, srv };
}
const sums = (srv) => previews(srv).filter((e) => e.body.modo === "somar").length;

test("Igualar drops the sum that was open", async () => {
  const { h, srv } = await summed();
  await press(h, "btn-even");
  assert.equal(hidden(h, "sum-bar"), true);
  await h.el("btn-modal-confirm").emit("click");
  await later(350);
  await keyWith(h, "Enter");
  await later();
  assert.equal(applies(srv).length, 1);
  assert.equal(sums(srv), 1, "nothing of the old sum is asked again");
});

test("Enter on the Igualar button is the button's, not the sum's", async () => {
  const { h, srv } = await summed();
  let stopped = false;
  h.el("btn-even").tagName = "BUTTON";
  await keyWith(h, "Enter", {
    target: h.el("btn-even"), preventDefault() { stopped = true; },
  });
  await later();
  assert.equal(stopped, false, "the browser clicks the button");
  assert.equal(applies(srv).length, 0);
});

test("a save that fails after the click still holds the preview", async () => {
  const held = deferred();
  const { h, srv } = await grid({
    "photos/p3/autosave": async () => {
      await held.promise;
      return { status: 500, body: { erro: "Não foi salvo." } };
    },
  }, ["p3"]);
  await h.el("btn-view-photo").emit("click");
  await settle();
  h.el("ctrl-exposure").value = "0.4";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await settle();
  await h.el("btn-view-grid").emit("click");
  await settle();
  await press(h, "btn-even");
  held.resolve();
  await later();
  assert.equal(previews(srv).length, 0);
  assert.match(banner(h), /nada foi igualado/);
});

test("confirming a question of another ensaio writes nothing", async () => {
  const { h, srv } = await grid();
  await press(h, "btn-even");
  h.data.summary = { can_undo: true };
  h.data.session_id = "outro";
  await h.el("btn-undo").emit("click");
  await later();
  await h.el("btn-modal-confirm").emit("click");
  await later();
  assert.equal(applies(srv).length, 0);
});
