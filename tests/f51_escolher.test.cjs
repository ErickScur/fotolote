/* F51: she picks with the keyboard. X takes out and walks on, the arrows cross the groups. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, deferred, settle, sleep, overview, ovData, cellClick, keyWith, "
  + "openStacks, findButton, picked, slide, winEmit, stackBody, sPhoto";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, deferred, settle, sleep, overview, ovData, cellClick, keyWith } = page;
const { openStacks, findButton, picked, slide, winEmit, stackBody, sPhoto } = page;

const banner = (h) => h.el("status-banner").textContent;
const sent = (srv) => srv.of(/^photos\/[^/]+\/left-out$/);
const asked = (srv) => sent(srv).map((e) => [e.route.split("/")[1], e.body.fora]);
const open = (h) => h.el("step2-photo-name").textContent;
const outIds = (h) => h.data.photos.filter((p) => p.left_out).map((p) => p.id);
const gate = (id, held) => ({ [`photos/${id}/left-out`]: async () => { await held.promise; } });
const fail = async () => ({ status: 500, body: { erro: "O disco não respondeu." } });

async function bench(prepare = ovData, over = {}, at = "p2") {
  const { h, srv } = await overview({}, prepare, over);
  await cellClick(h, at);
  await h.el("btn-view-photo").emit("click");
  await settle();
  assert.equal(open(h), `${at}.jpg`);
  return { h, srv };
}

test("grid: three X without waiting record three photos, one request each", async () => {
  const held = deferred();
  const { h, srv } = await overview({}, ovData, gate("p2", held));
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await keyWith(h, "x");
  await keyWith(h, "x");
  assert.deepEqual(picked(h), ["p5"], "the screen walked on without the answers");
  held.resolve();
  await settle();
  await sleep(20);
  await settle();
  assert.deepEqual(asked(srv), [["p2", true], ["p3", true], ["p4", true]]);
  assert.equal(srv.of(/^left-out$/).length, 0, "no step of the bulk undo is spent");
  assert.deepEqual(outIds(h), ["p2", "p3", "p4", "p7"]);
  assert.equal(banner(h), "p4.jpg ficou fora da gravação. Ctrl+Z desfaz.");
});

test("grid: the only marked photo goes by the route of one photo", async () => {
  const { h, srv } = await overview();
  await cellClick(h, "p3", { ctrlKey: true });
  await keyWith(h, "x");
  assert.deepEqual(asked(srv), [["p3", true]]);
  assert.equal(srv.of(/^left-out$/).length, 0);
  assert.deepEqual(picked(h), ["p4"]);
});

test("bench: X walks on, across groups, over the unreadable, and stays at the end", async () => {
  const prepare = (h) => {
    ovData(h);
    h.data.photos.find((p) => p.id === "p5").readable = false;
  };
  const { h, srv } = await bench(prepare);
  await h.key("x");
  assert.equal(open(h), "p3.jpg");
  await h.key("x");
  assert.equal(open(h), "p4.jpg");
  await h.key("x");
  assert.equal(open(h), "p6.jpg");
  await h.key("x");
  await h.key("ArrowRight");
  assert.equal(open(h), "p8.jpg");
  await h.key("x");
  assert.equal(open(h), "p8.jpg");
  assert.deepEqual(asked(srv).map((a) => a[0]), ["p2", "p3", "p4", "p6", "p8"]);
});

test("bench: the arrows cross the groups both ways", async () => {
  const { h } = await bench(ovData, {}, "p3");
  await h.key("ArrowRight");
  assert.equal(open(h), "p4.jpg");
  await h.key("ArrowLeft");
  assert.equal(open(h), "p3.jpg");
  await h.key("End");
  assert.equal(open(h), "p3.jpg", "End stays in the group");
});

test("X held down counts once", async () => {
  const { h, srv } = await bench();
  await keyWith(h, "x", { repeat: true });
  assert.equal(sent(srv).length, 0);
  await h.el("btn-view-grid").emit("click");
  await settle();
  await keyWith(h, "x", { repeat: true });
  assert.equal(sent(srv).length, 0);
});

test("X on a photo that is out puts it back and stays on it", async () => {
  const { h, srv } = await bench(ovData, {}, "p7");
  await h.key("x");
  assert.deepEqual(asked(srv), [["p7", false]]);
  assert.equal(open(h), "p7.jpg");
  assert.equal(banner(h), "p7.jpg voltou para a gravação.");
});

test("the second of three fails: only it stays, the screen goes back and names it", async () => {
  const held = deferred();
  const { h, srv } = await bench(ovData, {
    ...gate("p2", held),
    "photos/p3/left-out": fail,
  });
  await h.key("x");
  await h.key("x");
  await h.key("x");
  assert.equal(open(h), "p5.jpg");
  held.resolve();
  await sleep(20);
  await settle();
  assert.deepEqual(asked(srv).map((a) => a[0]), ["p2", "p3", "p4"]);
  assert.deepEqual(outIds(h), ["p2", "p4", "p7"]);
  assert.equal(open(h), "p3.jpg");
  assert.equal(banner(h), "Continua indo para a gravação: p3.jpg. O disco não respondeu.");
});

test("several failures are all named and the screen goes back to the first", async () => {
  const held = deferred();
  const { h } = await bench(ovData, {
    "photos/p2/left-out": async () => { await held.promise; return fail(); },
    "photos/p3/left-out": fail,
  });
  await h.key("x");
  await h.key("x");
  held.resolve();
  await sleep(20);
  await settle();
  assert.equal(open(h), "p2.jpg");
  assert.equal(banner(h), "Continua indo para a gravação: p2.jpg, p3.jpg. O disco não respondeu.");
});

test("X with an adjustment not saved yet keeps the adjustment", async () => {
  const { h, srv } = await bench();
  await slide(h, "exposure", 1.5, false);
  await h.key("x");
  await settle();
  const routes = srv.log.map((e) => e.route).filter((r) => /autosave|left-out/.test(r));
  assert.deepEqual(routes, ["photos/p2/autosave", "photos/p2/left-out"]);
});

test("an adjustment the program did not keep holds the X and the photo goes on", async () => {
  const { h, srv } = await bench(ovData, { "photos/p2/autosave": fail });
  await slide(h, "exposure", 1.5, false);
  await h.key("x");
  await sleep(20);
  await settle();
  assert.equal(sent(srv).length, 0);
  assert.equal(open(h), "p2.jpg");
  assert.equal(h.el("ctrl-exposure").value, "1.5", "what she did is back on the screen");
  assert.match(banner(h), /^Continua indo para a gravação: p2\.jpg\. /);
});

test("comparing: X walks only the active side on, and X held down counts once", async () => {
  const h = harness();
  await openStacks(h);
  await findButton(h.el("stacks-list").children[0], "Comparar").emit("click");
  await settle();
  const names = () => ["left", "right"].map((s) => h.el(`stacks-cmp-${s}-name`).textContent);
  const leaves = () => h.bodies.filter((b) => /\/left-out$/.test(b.path));
  assert.deepEqual(names(), ["IMG_0001.jpg", "IMG_0002.jpg"]);
  await keyWith(h, "x", { repeat: true });
  assert.equal(leaves().length, 0);
  await h.key("x");
  assert.deepEqual(names(), ["IMG_0003.jpg", "IMG_0002.jpg"]);
  assert.ok(leaves()[0].path.endsWith("/photos/p1/left-out"));
});

function undoing(route, change) {
  const ref = {};
  const over = {
    [route]: () => {
      change(ref.h);
      return { status: 200, body: structuredClone({ ...ref.h.data, session_id: "s" }) };
    },
  };
  return { ref, over };
}
const back = (id) => (h) => { h.data.photos.find((p) => p.id === id).left_out = false; };

test("Ctrl+Z goes to the photo that came back, in another group", async () => {
  const { ref, over } = undoing("undo", back("p3"));
  const { h } = await bench(ovData, over, "p3");
  ref.h = h;
  await h.key("x");
  assert.equal(open(h), "p4.jpg");
  await keyWith(h, "z", { ctrlKey: true });
  assert.equal(open(h), "p3.jpg");
  assert.equal(banner(h), "Última alteração desfeita: p3.jpg de volta à gravação.");
});

test("Ctrl+Z only names the photo the filter of the grid hides", async () => {
  const { ref, over } = undoing("undo", back("p7"));
  const { h } = await overview({}, (h) => { ovData(h); h.data.summary.can_undo = true; }, over);
  ref.h = h;
  await h.el("ov-filter-fora").emit("click");
  await settle();
  await keyWith(h, "z", { ctrlKey: true });
  assert.equal(banner(h), "Última alteração desfeita: p7.jpg de volta à gravação.");
  assert.deepEqual(picked(h), []);
});

test("X walks to a photo of a page of the grid that did not come yet", async () => {
  const some = (entry) => ({
    status: 200,
    body: {
      filtro: entry.q.filtro,
      total_filtrado: 9,
      itens: ["p1", "p2", "p3"].map((id) => ({
        id, nome: `${id}.jpg`, grupo_id: "g", grupo_posicao: 1, revisao: 1, miniatura: "/t",
        avisos_pendentes: [],
      })),
    },
  });
  const { h, srv } = await overview({}, ovData, { overview: some });
  await cellClick(h, "p3");
  await keyWith(h, "x");
  await keyWith(h, "x");
  assert.deepEqual(asked(srv), [["p3", true], ["p4", true]]);
});

test("several marked while another bulk action records: said, never ignored", async () => {
  const held = deferred();
  const { h, srv } = await overview({}, ovData, {
    "left-out": async () => { await held.promise; },
  });
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await keyWith(h, "x");
  await keyWith(h, "x");
  assert.equal(srv.of(/^left-out$/).length, 1);
  assert.match(banner(h), /^Aguarde o programa terminar/);
  held.resolve();
  await settle();
});

/* ---- repair: Ctrl+Z in the line, only photos in sight, leaving the page ---- */
const order = (srv) => srv.log.filter((e) => /left-out$|^undo$/.test(e.route))
  .map((e) => (e.route === "undo" ? "undo" : e.route.split("/")[1] || "many"));
const later = async () => {
  await sleep(20);
  await settle();
};
const undoKey = (h) => keyWith(h, "z", { ctrlKey: true });
const current = (h) => h.el("sel-source").textContent.replace("Foto atual: ", "");
async function only(name, value) {
  const h = value.h;
  if (name === "fora") await h.el("ov-filter-fora").emit("click");
  else {
    h.el("ov-group").value = name;
    await h.el("ov-group").emit("change");
  }
  await settle();
}
const outAlready = (...ids) => (h) => {
  ovData(h);
  for (const p of h.data.photos) p.left_out = ids.includes(p.id);
};
async function filtered(ids, at, over = {}) {
  const made = await overview({}, outAlready(...ids), over);
  await only("fora", made);
  if (at) await cellClick(made.h, at);
  return made;
}

test("Ctrl+Z takes its turn: the X pressed after it goes after it", async () => {
  const held = deferred();
  const { ref, over } = undoing("undo", back("p2"));
  const { h, srv } = await overview({}, ovData, { ...over, ...gate("p2", held) });
  ref.h = h;
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await undoKey(h);
  await keyWith(h, "x");
  held.resolve();
  await later();
  assert.deepEqual(order(srv).slice(0, 2), ["p2", "undo"]);
  assert.equal(order(srv).length, 3);
});

test("Ctrl+Z pressed after several marked went out waits for them", async () => {
  const held = deferred();
  const { ref, over } = undoing("undo", () => {});
  const { h, srv } = await overview({}, ovData, { ...over, ...gate("p2", held) });
  ref.h = h;
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await cellClick(h, "p5");
  await cellClick(h, "p6", { ctrlKey: true });
  await keyWith(h, "x");
  await undoKey(h);
  held.resolve();
  await later();
  assert.deepEqual(order(srv), ["p2", "many", "undo"]);
});

test("Ctrl+Z after an X that failed undoes nothing else and says so", async () => {
  const held = deferred();
  const { h, srv } = await overview({}, (h) => { ovData(h); h.data.summary.can_undo = true; }, {
    "photos/p2/left-out": async () => { await held.promise; return fail(); },
  });
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await undoKey(h);
  held.resolve();
  await later();
  assert.deepEqual(order(srv), ["p2"]);
  assert.match(banner(h), /p2\.jpg.*Nada foi desfeito/);
});

test("in the filter of the ones out, X X X puts back three in a row from the middle", async () => {
  const held = deferred();
  const { h, srv } = await filtered(["p1", "p3", "p5", "p6", "p7"], "p3", gate("p3", held));
  await keyWith(h, "x");
  await keyWith(h, "x");
  await keyWith(h, "x");
  held.resolve();
  await later();
  assert.deepEqual(asked(srv), [["p3", false], ["p5", false], ["p6", false]]);
  assert.deepEqual(picked(h), ["p7"]);
});

test("the last one of the filtered list gives way to the one before, then to none", async () => {
  const held = deferred();
  const { h, srv } = await filtered(["p3", "p7"], "p7", gate("p7", held));
  await keyWith(h, "x");
  assert.equal(current(h), "p3.jpg");
  await keyWith(h, "x");
  assert.deepEqual(picked(h), [], "no photo is marked in an empty list");
  await keyWith(h, "x");
  held.resolve();
  await later();
  assert.deepEqual(asked(srv), [["p7", false], ["p3", false]]);
});

for (const [what, pick] of [
  ["the open one", async (made) => { await cellClick(made.h, "p2"); await only("fora", made); }],
  ["marked before filtering the group", async (made) => {
    await cellClick(made.h, "p2");
    await only("g2", made);
  }],
  ["several marked and then put back", async (made) => {
    await only("fora", made);
    await cellClick(made.h, "p7");
    await cellClick(made.h, "p8", { ctrlKey: true });
    await keyWith(made.h, "x");
    await later();
  }],
]) {
  test(`X never acts on a photo the grid hides: ${what}`, async () => {
    const made = await overview({}, outAlready("p7", "p8"));
    await pick(made);
    const before = order(made.srv).length;
    await keyWith(made.h, "x");
    await later();
    assert.equal(order(made.srv).length, before);
    assert.match(banner(made.h), /esconde/);
  });
}

test("with a group filtered, X on the last one stays in the group", async () => {
  const made = await overview();
  await only("g", made);
  await cellClick(made.h, "p3");
  await keyWith(made.h, "x");
  assert.deepEqual(picked(made.h), ["p3"]);
});

test("Ctrl+Z never selects a photo the filter hides", async () => {
  const { ref, over } = undoing("undo", back("p3"));
  const prepare = (h) => { outAlready("p3")(h); h.data.summary.can_undo = true; };
  const made = await overview({}, prepare, over);
  ref.h = made.h;
  await only("g2", made);
  await cellClick(made.h, "p4");
  await undoKey(made.h);
  await later();
  assert.equal(current(made.h), "p4.jpg");
  assert.match(banner(made.h), /p3\.jpg de volta/);
});

async function compare(h, handler) {
  const body = stackBody();
  await openStacks(h, body);
  if (handler) h.extra(handler);
  await findButton(h.el("stacks-list").children[0], "Comparar").emit("click");
  await settle();
}

test("comparing: an X that fails brings the side back to the photo", async () => {
  const h = harness();
  await compare(h, async (path) => (/left-out$/.test(path) ? await fail() : undefined));
  await h.key("x");
  await later();
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0001.jpg");
  assert.match(banner(h), /IMG_0001\.jpg/);
});

test("comparing: X on a photo that is out puts it back and stays", async () => {
  const h = harness();
  await compare(h);
  h.data.photos[0].left_out = true;
  await h.key("x");
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0001.jpg");
});

test("X while the group is being worked out records and does not walk", async () => {
  const held = deferred();
  const { h, srv } = await bench(ovData, {
    "groups/g/preview-apply": async () => {
      await held.promise;
      return { status: 200, body: { parado: true, texto: "Parado. Nenhuma foto mudou." } };
    },
  }, "p3");
  const done = h.el("btn-apply-group").emit("click");
  await settle();
  await h.key("x");
  assert.equal(open(h), "p3.jpg");
  assert.equal(sent(srv).length, 1);
  held.resolve();
  await done;
  await h.el("btn-view-grid").emit("click");
  await settle();
  assert.deepEqual(picked(h), ["p3"], "the mark did not walk either");
});

const posts = (h) => h.fetchLog.filter((c) => /left-out$/.test(c.path))
  .map((c) => [c.path.split("/sessions/s/")[1], c.keepalive, JSON.parse(c.body).fora]);

test("leaving the page sends the X still in the line, each one once", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, gate("p2", held));
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await keyWith(h, "x");
  await keyWith(h, "x");
  await winEmit(h, "pagehide");
  assert.equal(posts(h).length, 3, "sent while the page is still there");
  held.resolve();
  await later();
  assert.deepEqual(posts(h), [
    ["photos/p2/left-out", true, true],
    ["photos/p3/left-out", true, true],
    ["photos/p4/left-out", true, true],
  ]);
});

test("leaving the page does not send an X that Ctrl+Z, still in the line, took back", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, gate("p2", held));
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await keyWith(h, "x");
  await undoKey(h);
  await winEmit(h, "pagehide");
  assert.deepEqual(posts(h).map((p) => p[0]), ["photos/p2/left-out"]);
  held.resolve();
});

test("leaving the page sends the several marked still in the line", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, gate("p2", held));
  await cellClick(h, "p2");
  await keyWith(h, "x");
  await cellClick(h, "p5");
  await cellClick(h, "p6", { ctrlKey: true });
  await keyWith(h, "x");
  await winEmit(h, "pagehide");
  held.resolve();
  await later();
  assert.deepEqual(posts(h).map((p) => p.slice(0, 2)), [
    ["photos/p2/left-out", true],
    ["left-out", true],
  ]);
});
