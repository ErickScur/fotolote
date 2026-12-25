/* F46, screen: a steady pace while she drags, one full picture on release, and the short answer
   of "Não gravar" leaving the screen as the whole state would. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, l05Server, ovData, overview, cellOf, cellClick, keyWith, slide, settle, "
  + "sleep, deferred, saves, stripGo, stripThumbs";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const {
  harness, l05Server, ovData, overview, cellOf, cellClick, keyWith, slide, settle,
  sleep, deferred, saves, stripGo, stripThumbs,
} = page;

async function bench(id = "p3", over = {}, opts = {}) {
  const made = await overview(opts, ovData, over);
  await cellOf(made.h, id).emit("dblclick");
  await settle();
  return made;
}
const later = async (ms = 100) => {
  await sleep(ms);
  await settle();
};
const light = (h) => h.drafts.filter((d) => d.body.ultimo_vale === true);
const full = (h) => h.drafts.filter((d) => !("ultimo_vale" in d.body));
const control = (h, name = "shadows") => h.el(`ctrl-${name}`);
async function move(h, value, name = "shadows") {
  control(h, name).value = String(value);
  await control(h, name).emit("input");
}

test("dragging asks for drafts at a steady pace and always for the last position", async () => {
  const { h } = await bench();
  const start = Date.now();
  let value = 0;
  while (Date.now() - start < 500) {
    await move(h, ++value);
    await sleep(15);
  }
  await settle();
  assert.ok(light(h).length >= 3, `drafts while dragging: ${light(h).length}`);
  await later();
  assert.equal(light(h).at(-1).body.controls.shadows, value / 100);
  assert.equal(full(h).length, 0, "no full picture before she lets go");
});

test("letting go asks for exactly one full picture, with the last position", async () => {
  const { h } = await bench();
  await move(h, 10);
  await later();
  await move(h, 30);
  for (const name of ["pointerup", "change", "blur"]) await control(h).emit(name);
  await later();
  assert.equal(full(h).length, 1);
  assert.equal(full(h)[0].body.controls.shadows, 0.3);
  assert.equal(h.drafts.at(-1), full(h)[0], "no draft after the full picture");
});

test("letting go where she started still asks for the full picture", async () => {
  const { h } = await bench();
  await move(h, 20);
  await later();
  await move(h, 0);
  await control(h).emit("pointerup"); /* no "change": the value is the one of the start */
  await later();
  assert.equal(full(h).length, 1);
  assert.equal(full(h)[0].body.controls.shadows, 0);
});

test("a key held on a control asks for one full picture, when the key comes up", async () => {
  const { h } = await bench();
  for (const value of [1, 2, 3]) {
    await control(h).emit("keydown", { key: "ArrowRight" });
    await move(h, value);
    await control(h).emit("change");
    await later(40);
  }
  assert.equal(full(h).length, 0);
  await control(h).emit("keyup", { key: "ArrowRight" });
  await later();
  assert.equal(full(h).length, 1);
  assert.equal(full(h)[0].body.controls.shadows, 0.03);
});

for (const [what, act] of [
  ["Preto e Branco", (h) => h.el("btn-bw-toggle").emit("click")],
  ["Zerar", (h) => h.el("btn-reset-controls").emit("click")],
  ["double click on a name", (h) => h.el("lbl-shadows").emit("dblclick")],
]) {
  test(`${what} asks once, for the full picture`, async () => {
    const { h } = await bench();
    await act(h);
    await later();
    assert.equal(h.drafts.length, 1);
    assert.equal(full(h).length, 1);
  });
}

test("a draft of another photo is never shown, nor sent for the photo she opened", async () => {
  const { h } = await bench("p3");
  h.mode("pending");
  await move(h, 10);
  await later();
  assert.equal(h.drafts.length, 1);
  await move(h, 20); /* still waiting for its turn */
  h.mode("ok");
  await stripGo(h, "p2");
  await later();
  const shown = h.el("img-after").src;
  h.pending.splice(0).forEach((d) => d.resolve({ ok: true, blob: async () => ({}) }));
  await control(h).emit("pointerup");
  await later();
  assert.equal(h.el("img-after").src, shown);
  assert.deepEqual(h.drafts.filter((d) => /\/preview\/p2$/.test(d.path)), []);
});

/* ---- "Não gravar": the short answer ---- */
const dump = (node) => ({
  text: node.textContent,
  css: node.className,
  attrs: { ...node.attrs },
  off: node.disabled,
  hidden: node.classList.contains("hidden"),
  kids: (node.children || []).map(dump),
});
const SHOWN = [
  "btn-leave-out", "btn-sel-leave", "step2-photo-badges", "step2-photo-name", "btn-undo",
  "btn-bulk-undo", "ov-summary", "ov-count-fora", "ov-count-todas", "btn-ov-export",
  "btn-ov-attention", "ov-count-stacks", "sum-readable", "exp-torecord", "exp-leftout",
  "filmstrip-track", "ov-grid-track", "stacks-list", "stacks-cmp-left-review",
  "stacks-cmp-right-review",
];
const screen = (h) => Object.fromEntries(SHOWN.map((id) => [id, dump(h.el(id))]));

/* The whole state arrives by Desfazer (the simulated server undoes nothing): same screen. */
async function assertSameAsWholeState(h, srv) {
  const short = screen(h);
  await h.el("btn-undo").emit("click");
  await later();
  assert.equal(srv.of(/^undo$/).length, 1, "the whole state was asked");
  assert.deepEqual(short, screen(h));
}
const undoRoute = (h) => ({
  undo: () => ({
    status: 200,
    body: structuredClone({ ...h.data, session_id: "s" }),
  }),
});
async function wired(prepare = ovData) {
  const over = {};
  const h = harness({ wire: true });
  prepare(h);
  const srv = l05Server(h, over);
  Object.assign(over, undoRoute(h));
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  return { h, srv };
}

test("one photo left out on the bench: the screen is the one of the whole state", async () => {
  const { h, srv } = await wired();
  await cellOf(h, "p3").emit("dblclick");
  await settle();
  assert.equal(h.el("btn-undo").disabled, true);
  await h.key("x");
  await h.key("ArrowLeft"); /* F51: X walked on */
  await later();
  assert.equal(h.el("btn-leave-out").textContent, "Voltar a gravar (X)");
  assert.equal(h.el("btn-undo").disabled, false);
  assert.equal(h.el("exp-leftout").textContent, "2");
  await assertSameAsWholeState(h, srv);
});

test("several photos left out on the grid: the screen is the one of the whole state", async () => {
  const { h, srv } = await wired();
  await cellClick(h, "p2");
  await cellClick(h, "p3", { shiftKey: true });
  await h.el("btn-sel-leave").emit("click");
  await later();
  assert.equal(h.el("ov-count-fora").textContent, "3");
  assert.match(h.el("bulk-result-text").textContent, /2 fotos ficam fora/);
  assert.equal(h.el("btn-bulk-undo").disabled, false);
  assert.match(cellOf(h, "p3").className, /left-out/);
  await assertSameAsWholeState(h, srv);
});

test("Desfazer goes out when the short answer says there is nothing to undo", async () => {
  const withUndo = (made) => {
    ovData(made);
    made.data.summary = { can_undo: true };
  };
  const { h } = await overview({ wire: true }, withUndo, {
    "left-out": () => ({
      status: 200,
      body: {
        mudaram: 1, sem_leitura: 0, summary: { can_undo: false }, groups: [],
        fotos: [{ id: "p2", filename: "p2.jpg", readable: true, group_id: "g", left_out: true }],
      },
    }),
  });
  await cellClick(h, "p2");
  assert.equal(h.el("btn-bulk-undo").disabled, false);
  await h.el("btn-sel-leave").emit("click");
  await later();
  assert.equal(h.el("btn-bulk-undo").disabled, true);
});

test("a control moved while the mark is on its way keeps its value and is saved", async () => {
  const gate = deferred();
  const h = harness({ wire: true });
  ovData(h);
  const over = {};
  l05Server(h, over);
  over["photos/p3/left-out"] = () => gate.promise.then(() => {
    const photo = h.data.photos.find((p) => p.id === "p3");
    photo.left_out = true;
    photo.recipe_revision_id = 50;
    return {
      status: 200,
      body: structuredClone(
        { mudou: true, fotos: [photo], summary: h.data.summary, groups: h.data.groups }),
    };
  });
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  await cellOf(h, "p3").emit("dblclick");
  await settle();
  await h.key("x");
  await h.key("ArrowLeft"); /* F51: X walked on */
  await slide(h, "shadows", 40); /* moved and let go before the answer */
  gate.resolve();
  await later();
  assert.equal(control(h).value, "40");
  assert.equal(h.el("btn-leave-out").textContent, "Voltar a gravar (X)");
  assert.deepEqual(saves(h).map((s) => [s.body.controls, s.body.recipe_revision_id]),
    [[{ shadows: 0.4 }, 50]]);
});

test("a control still held when the answer arrives keeps its value and its picture", async () => {
  const gate = deferred();
  const h = harness({ wire: true });
  ovData(h);
  const over = {};
  l05Server(h, over);
  over["photos/p3/left-out"] = () => gate.promise.then(() => null);
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  await cellOf(h, "p3").emit("dblclick");
  await settle();
  await h.key("x");
  await move(h, 25);
  gate.resolve();
  await later();
  assert.equal(control(h).value, "25");
  assert.equal(h.drafts.at(-1).body.controls.shadows, 0.25, "the picture follows the control");
  await control(h).emit("change");
  await later();
  assert.deepEqual(saves(h).map((s) => s.body.controls), [{ shadows: 0.25 }]);
});

test("a control still held is saved on its own photo when she leaves later", async () => {
  const gate = deferred();
  const h = harness({ wire: true });
  ovData(h);
  const over = {};
  l05Server(h, over);
  over["photos/p3/left-out"] = () => gate.promise.then(() => null);
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  await cellOf(h, "p3").emit("dblclick");
  await settle();
  await h.key("x");
  await h.key("ArrowLeft"); /* F51: X walked on */
  await move(h, 25);
  gate.resolve();
  await later();
  await stripGo(h, "p2"); /* never let go: leaving the photo is what keeps it */
  await later();
  assert.deepEqual(saves(h).map((s) => [s.path.split("/photos/")[1], s.body.controls]),
    [["p3/autosave", { shadows: 0.25 }]]);
});

/* ---- marks still on their way: the key means the photo on show when it was pressed ---- */
async function server(routes, start = "p3", opts = {}) {
  const h = harness({ wire: true, ...opts });
  ovData(h);
  const over = {};
  l05Server(h, over);
  Object.assign(over, routes(h));
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  if (start) {
    await cellOf(h, start).emit("dblclick");
    await settle();
  }
  return h;
}
/* The simulated server marks the photos, as the program does, and answers in the short form. */
function mark(h, ids, out) {
  const changed = h.data.photos.filter((p) => ids.includes(p.id) && Boolean(p.left_out) !== out);
  for (const p of changed) {
    p.left_out = out;
    p.recipe_revision_id += 50;
  }
  return structuredClone({ fotos: changed, summary: h.data.summary, groups: h.data.groups });
}
const marking = (gate, sent) => (h) => ({
  ...Object.fromEntries(h.data.photos.map((p) => [`photos/${p.id}/left-out`, ({ body }) => {
    sent.push([p.id, body.fora]);
    return gate.promise.then(() => {
      const res = mark(h, [p.id], body.fora);
      return { status: 200, body: { mudou: res.fotos.length > 0, ...res } };
    });
  }])),
  "left-out": ({ body }) => {
    sent.push([body.source_ids, body.fora]);
    const res = mark(h, body.source_ids, body.fora);
    return { status: 200, body: { mudaram: res.fotos.length, sem_leitura: 0, ...res } };
  },
});

test("X, arrow, X before the first answer marks the two photos she was looking at", async () => {
  const gate = deferred();
  const sent = [];
  const h = await server(marking(gate, sent));
  for (const key of ["x", "ArrowLeft", "ArrowLeft", "x"]) await h.key(key);
  gate.resolve();
  await later();
  assert.deepEqual(sent, [["p3", true], ["p2", true]]);
});

test("X twice before the answer marks both times: the screen had not changed", async () => {
  const gate = deferred();
  const sent = [];
  const h = await server(marking(gate, sent));
  await h.key("x");
  await h.key("ArrowLeft");
  await h.key("x");
  await h.key("ArrowLeft");
  gate.resolve();
  await later();
  assert.deepEqual(sent, [["p3", true], ["p3", true]]);
  assert.equal(h.el("btn-leave-out").textContent, "Voltar a gravar (X)");
});

test("the grid marks the photos that were selected, not the ones selected later", async () => {
  const gate = deferred();
  const sent = [];
  const h = await server(marking(gate, sent), "p5");
  await h.key("x"); /* still on its way */
  await h.el("btn-view-grid").emit("click");
  await settle();
  await cellClick(h, "p2");
  await cellClick(h, "p3", { shiftKey: true });
  await keyWith(h, "x");
  await cellClick(h, "p6");
  gate.resolve();
  await later();
  assert.deepEqual(sent, [["p5", true], [["p2", "p3"], true]]);
});

test("Voltar a seguir o grupo after X goes for that photo, with its new revision", async () => {
  const gate = deferred();
  const followed = [];
  const h = await server((h) => ({
    ...marking(gate, [])(h),
    "photos/p2/follow-group": ({ body }) => {
      followed.push(body.recipe_revision_id);
      return { status: 400, body: { erro: "Não agora." } };
    },
  }), "p2");
  await h.key("x");
  await h.key("ArrowLeft"); /* F51: X walked on */
  h.el("btn-follow-group").emit("click");
  await settle();
  await h.key("ArrowLeft");
  gate.resolve();
  await later();
  assert.deepEqual(followed, [52]);
});

test("an adjustment let go while the mark is on its way stays in the picture", async () => {
  const gate = deferred();
  const h = await server(marking(gate, []), "p3", { tags: true });
  await h.key("x");
  await slide(h, "shadows", 40);
  await later();
  gate.resolve();
  await later(300);
  assert.match(h.el("img-after").src, /"shadows":0\.4/);
  assert.ok(!("ultimo_vale" in h.drafts.at(-1).body), "the picture that stays is a full one");
  assert.deepEqual(saves(h).map((s) => s.body.controls), [{ shadows: 0.4 }]);
});

for (const [what, start, act] of [
  ["one photo", "p3", async (h) => { await h.key("x"); await h.key("ArrowLeft"); }],
  ["several photos", null, async (h) => {
    await cellClick(h, "p2");
    await cellClick(h, "p3", { shiftKey: true });
    await keyWith(h, "x");
  }],
]) {
  test(`nothing changed, screen says otherwise, ${what}: the ensaio is read again`, async () => {
    const h = await server(marking({ promise: Promise.resolve() }, []), start);
    /* Marked elsewhere: the program has it so, the screen does not yet. */
    for (const p of h.data.photos) if (["p2", "p3"].includes(p.id)) p.left_out = true;
    h.data.summary.left_out_photos = 3;
    await act(h);
    await later();
    assert.equal(h.el("exp-leftout").textContent, "3");
    assert.doesNotMatch(h.el("status-banner").textContent, /ficou fora/);
    if (start) assert.equal(h.el("btn-leave-out").textContent, "Voltar a gravar (X)");
    else assert.match(h.el("bulk-result-text").textContent, /Nada mudou/);
  });
}

/* ---- dragging: every draft of the open photo that gets decoded is shown ---- */
async function dragging() {
  const h = await server(() => ({}), "p3", { tags: true });
  h.decode("hold");
  await move(h, 10);
  await later(); /* the first draft arrived and is being decoded */
  assert.equal(h.decodes.length, 1);
  return h;
}

test("a draft decoded while she keeps moving is shown, and a newer one follows", async () => {
  const h = await dragging();
  await move(h, 20);
  h.decode("ok");
  h.decodes[0].resolve();
  await settle();
  assert.match(h.el("img-after").src, /"shadows":0\.1,/);
  await later();
  assert.match(h.el("img-after").src, /"shadows":0\.2,/);
});

test("a draft still being decoded never appears on the photo she opened next", async () => {
  const h = await dragging();
  h.decode("ok");
  await stripGo(h, "p2");
  await later();
  const shown = h.el("img-after").src;
  await move(h, 5); /* she is already dragging on the new photo */
  h.decodes[0].resolve();
  await settle();
  assert.equal(h.el("img-after").src, shown);
});

test("the full picture is the last one, after the drafts still being decoded", async () => {
  const h = await dragging();
  await move(h, 30);
  await control(h).emit("change");
  h.decode("ok");
  h.decodes[0].resolve();
  await later();
  assert.equal(full(h).length, 1);
  assert.match(h.el("img-after").src, /"shadows":0\.3,/);
});
