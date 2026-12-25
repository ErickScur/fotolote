/* F52: she corrects light and colour by key, and adds the same change to the marked ones. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide, winEmit, "
  + "picked, harness, openStacks";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, sleep, overview, ovData, cellClick, keyWith, slide, picked } = page;
const { harness, openStacks, winEmit } = page;

const STALE = "Esse alcance não vale mais. Confira de novo antes de somar.";
const banner = (h) => h.el("status-banner").textContent;
const open = (h) => h.el("step2-photo-name").textContent;
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const previews = (srv) => srv.of(/^selection\/preview-apply$/);
const applies = (srv) => srv.of(/^selection\/apply$/);
const saves = (srv) => srv.of(/^photos\/[^/]+\/autosave$/);
const later = async (ms = 20) => {
  await sleep(ms);
  await settle();
};

function routes(extra = {}) {
  let plan = 0;
  return {
    "selection/preview-apply": async (entry) => ({
      status: 200,
      body: { modo: "somar", texto: `${entry.body.source_ids.length} fotos vão mudar.`,
        plano: `plano${++plan}` },
    }),
    "selection/apply": async (entry) => ({
      status: 200,
      body: { alteradas: entry.body.source_ids.length, texto: "Fotos ajustadas." },
    }),
    ...extra,
  };
}

async function grid(ids = ["p2", "p3", "p4"], over = {}, prepare = ovData) {
  const { h, srv } = await overview({}, prepare, routes(over));
  await cellClick(h, ids[0]);
  for (const id of ids.slice(1)) await cellClick(h, id, { ctrlKey: true });
  return { h, srv };
}

async function bench(at = "p2", over = {}, prepare = ovData) {
  const { h, srv } = await overview({}, prepare, routes(over));
  await cellClick(h, at);
  await h.el("btn-view-photo").emit("click");
  await settle();
  assert.equal(open(h), `${at}.jpg`);
  return { h, srv };
}

/* A tap: the key goes down and comes up. */
async function tap(h, key, extra = {}) {
  await keyWith(h, key, extra);
  for (const f of h.listeners.keyup || []) f({ key });
  await later(2);
}

async function wheel(h, ev, pane = 1) {
  let stopped = false;
  await h.viewports[pane].emit("wheel", { preventDefault() { stopped = true; }, ...ev });
  return stopped;
}

test("five taps and Enter give one apply, with the plan of the preview", async () => {
  const { h, srv } = await grid();
  for (let i = 0; i < 5; i++) await tap(h, "=");
  assert.equal(h.el("sum-text").textContent, "Somar às 3 marcadas: Exposição +0,50");
  assert.equal(hidden(h, "sum-bar"), false);
  assert.equal(previews(srv).length, 0, "nothing is asked while she is still tapping");
  await later(350);
  assert.equal(previews(srv).length, 1);
  assert.equal(h.el("sum-reach").textContent, "3 fotos vão mudar.");
  await tap(h, "Enter");
  await later();
  assert.equal(applies(srv).length, 1);
  assert.deepEqual(applies(srv)[0].body, {
    source_ids: ["p2", "p3", "p4"], controls: { exposure_ev: 0.5 }, modo: "somar",
    plano: "plano1",
  });
  assert.equal(previews(srv).length, 1);
  assert.equal(saves(srv).length, 0, "the open photo is not written on its own");
  assert.equal(hidden(h, "sum-bar"), true);
  assert.equal(h.el("bulk-result-text").textContent, "Fotos ajustadas.");
});

test("Enter before the preview came waits for it; pressed twice it adds once", async () => {
  const held = deferred();
  const { h, srv } = await grid(["p2", "p3"], {
    "selection/preview-apply": async () => {
      await held.promise;
      return { status: 200, body: { texto: "2 fotos vão mudar.", plano: "tarde" } };
    },
  });
  await tap(h, "-", { shiftKey: true });
  await tap(h, "Enter");
  await tap(h, "Enter");
  await tap(h, "=");
  assert.equal(applies(srv).length, 0);
  assert.doesNotMatch(banner(h), /Aguarde/, "the second Enter is simply ignored");
  held.resolve();
  await later();
  assert.equal(previews(srv).length, 1);
  assert.equal(applies(srv).length, 1);
  assert.equal(applies(srv)[0].body.plano, "tarde");
  assert.deepEqual(applies(srv)[0].body.controls, { exposure_ev: -0.5 });
});

test("Enter with the preview on its way uses that plan, without asking twice", async () => {
  const held = deferred();
  const { h, srv } = await grid(["p2", "p3"], {
    "selection/preview-apply": async () => {
      await held.promise;
      return { status: 200, body: { texto: "2 fotos vão mudar.", plano: "a-caminho" } };
    },
  });
  await tap(h, "=");
  await later(350);
  assert.equal(previews(srv).length, 1);
  await tap(h, "Enter");
  assert.equal(applies(srv).length, 0);
  held.resolve();
  await later();
  assert.equal(previews(srv).length, 1);
  assert.equal(applies(srv)[0].body.plano, "a-caminho");
});

test("Realces: more on the screen is the same as the control, and steps are 5 and 20",
  async () => {
    const { h, srv } = await grid(["p2", "p3"]);
    await tap(h, ".");
    await tap(h, "+");
    await tap(h, "+", { shiftKey: true });
    await tap(h, ".");
    await tap(h, "_", { shiftKey: true });
    assert.equal(h.el("sum-text").textContent,
      "Somar às 2 marcadas: Realces +25, Sombras -20");
    await tap(h, "Enter");
    await later();
    assert.deepEqual(applies(srv)[0].body.controls, { highlights: -0.25, shadows: -0.2 });
  });

test("before the first the controls go round, and the difference stops at the range",
  async () => {
    const { h } = await grid(["p2", "p3"]);
    for (let i = 0; i < 3; i++) await tap(h, ",");  /* Vibração, Matiz, Temperatura */
    for (let i = 0; i < 7; i++) await tap(h, "=", { shiftKey: true });
    assert.equal(h.el("sum-text").textContent, "Somar às 2 marcadas: Temperatura +100");
    assert.equal(h.el("lbl-temperature").classList.contains("ctrl-active"), true);
    assert.equal(h.el("lbl-exposure").classList.contains("ctrl-active"), false);
  });

test("a change of the marks, of the step or Esc cancels the bar; nothing is applied", async () => {
  const { h, srv } = await grid(["p2", "p3"]);
  await tap(h, "=");
  await cellClick(h, "p5", { ctrlKey: true });
  assert.equal(hidden(h, "sum-bar"), true);
  await tap(h, "=");
  assert.equal(h.el("sum-text").textContent, "Somar às 3 marcadas: Exposição +0,10");
  await tap(h, "Escape");
  assert.equal(hidden(h, "sum-bar"), true);
  assert.deepEqual(picked(h), ["p2", "p3", "p5"], "Esc of the bar leaves the marks");
  await tap(h, "=");
  await h.el("btn-ov-export").emit("click");
  await settle();
  assert.equal(hidden(h, "sum-bar"), true);
  await later(350);
  assert.equal(previews(srv).length, 0);
  assert.equal(applies(srv).length, 0);
});

test("a plan that no longer serves: new preview, the reach again, nothing applied alone",
  async () => {
    let tries = 0;
    const { h, srv } = await grid(["p2", "p3"], {
      "selection/apply": async () => (++tries === 1
        ? { status: 400, body: { erro: STALE } }
        : { status: 200, body: { alteradas: 2, texto: "Fotos ajustadas." } }),
    });
    await tap(h, "=");
    await later(350);
    await tap(h, "Enter");
    await later(350);
    assert.equal(banner(h), STALE);
    assert.equal(applies(srv).length, 1);
    assert.equal(previews(srv).length, 2);
    assert.equal(hidden(h, "sum-bar"), false);
    assert.equal(h.el("sum-reach").textContent, "2 fotos vão mudar.");
    await tap(h, "Enter");
    await later();
    assert.equal(applies(srv)[1].body.plano, "plano2");
  });

test("an apply that got no answer drops the bar: Enter cannot add twice", async () => {
  const { h, srv } = await grid(["p2", "p3"], {
    "selection/apply": async () => ({ status: 500, body: { erro: "O disco não respondeu." } }),
  });
  await tap(h, "=");
  await tap(h, "Enter");
  await later();
  assert.equal(hidden(h, "sum-bar"), true);
  await tap(h, "Enter");
  await later();
  assert.equal(applies(srv).length, 1);
});

test("the sum goes after her X and before her Ctrl+Z", async () => {
  const held = deferred();
  const { h, srv } = await grid(["p5"], {
    "photos/p5/left-out": async () => { await held.promise; },
  }, (h) => { ovData(h); h.data.summary.can_undo = true; });
  await keyWith(h, "x");
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await tap(h, "=");
  await tap(h, "Enter");
  await keyWith(h, "z", { ctrlKey: true });
  assert.equal(applies(srv).length, 0);
  held.resolve();
  await later();
  const order = srv.log.map((e) => e.route)
    .filter((r) => /left-out$|^selection\/apply|^undo/.test(r));
  assert.deepEqual(order, ["photos/p5/left-out", "selection/apply", "undo"]);
});

test("the open photo, marked, shows actual plus difference without saving", async () => {
  const { h, srv } = await bench("p2");
  const thumbs = h.el("filmstrip-track").children.filter((c) => c.attrs["data-photo"]);
  await thumbs[2].emit("click", { ctrlKey: true });
  await settle();
  const before = h.drafts.length;
  await tap(h, "=");
  await later(400);
  assert.ok(h.drafts.length > before);
  assert.equal(h.drafts.at(-1).body.controls.exposure_ev, 0.6);
  assert.equal(h.el("ctrl-exposure").value, "0.5", "her control stays where it is saved");
  assert.equal(saves(srv).length, 0);
});

test("one photo: the key moves the control, drafts and saves it as a drag does", async () => {
  const { h, srv } = await bench("p2");
  await tap(h, "=");
  assert.equal(h.el("ctrl-exposure").value, "0.6");
  assert.equal(h.el("out-exposure").textContent, "+0.60");
  await later(100);
  assert.equal(saves(srv).length, 1);
  assert.deepEqual(saves(srv)[0].body.controls, { exposure_ev: 0.6 });
  assert.equal(saves(srv)[0].body.chave, "exposure_ev", "taps in a row are one Desfazer");
  assert.equal(h.drafts.at(-1).body.controls.exposure_ev, 0.6);
  assert.equal(previews(srv).length, 0);
  assert.equal(hidden(h, "sum-bar"), true);
});

test("one photo: a key held repeats the step and saves once, when it comes up", async () => {
  const { h, srv } = await bench("p3");
  await tap(h, ".");
  for (let i = 0; i < 3; i++) await keyWith(h, "=", { repeat: i > 0 });
  assert.equal(saves(srv).length, 0);
  for (const f of h.listeners.keyup) f({ key: "=" });
  await later();
  assert.equal(saves(srv).length, 1);
  assert.deepEqual(saves(srv)[0].body.controls, { highlights: -0.15 });
});

test("changing photo right after a tap saves it on the photo it was made on", async () => {
  const { h, srv } = await bench("p2");
  await keyWith(h, "=");
  await h.key("ArrowRight");
  for (const f of h.listeners.keyup) f({ key: "=" });
  await later();
  assert.equal(open(h), "p3.jpg");
  assert.deepEqual(saves(srv).map((e) => [e.route, e.body.controls]),
    [["photos/p2/autosave", { exposure_ev: 0.6 }]]);
});

test("Shift + wheel on the photo takes the step, on either axis; Ctrl stays the zoom",
  async () => {
    const { h, srv } = await bench("p3");
    assert.equal(await wheel(h, { shiftKey: true, deltaY: -100 }), true);
    await later(200);
    await wheel(h, { shiftKey: true, deltaY: 0, deltaX: -100 });
    await later(200);
    assert.equal(h.el("ctrl-exposure").value, "0.2");
    await wheel(h, { shiftKey: true, deltaY: 100 }, 0);
    assert.equal(h.el("ctrl-exposure").value, "0.1");
    await wheel(h, { shiftKey: true, ctrlKey: true, deltaY: -100 });
    assert.equal(h.el("ctrl-exposure").value, "0.1");
    assert.equal(await wheel(h, { deltaY: -100 }), false);
    await later(400);
    assert.equal(saves(srv).length, 1);
    assert.deepEqual(saves(srv)[0].body.controls, { exposure_ev: 0.1 });
  });

const muted = {
  "a text field": async () => ({ target: { tagName: "INPUT", type: "text" } }),
  "a window": async (h) => { h.el("group-modal").classList.remove("hidden"); },
  "the crop": async (h) => {
    await h.el("btn-crop-open-bar").emit("click");
    await settle();
  },
  "the 100% view": async (h) => {
    await h.el("btn-detail-view").emit("click");
    await settle();
  },
  "the step Gravar": async (h) => {
    await h.el("btn-ov-export").emit("click");
    await settle();
  },
  "Ctrl": async () => ({ ctrlKey: true }),
};
for (const [where, enter] of Object.entries(muted)) {
  test(`the new keys do nothing with ${where}`, async () => {
    const { h, srv } = await bench("p3");
    const extra = (await enter(h)) || {};
    const value = h.el("ctrl-exposure").value;
    for (const key of [".", "=", "v"]) await tap(h, key, extra);
    await later(50);
    assert.equal(h.el("ctrl-exposure").value, value);
    assert.equal(h.el("lbl-highlights").classList.contains("ctrl-active"), false);
    assert.equal(saves(srv).length, 0);
    if (!extra.target) {
      assert.equal(await wheel(h, { shiftKey: true, deltaY: -100 }), where === "Ctrl");
    }
  });
}

test("in the grid with one photo marked the keys do nothing", async () => {
  const { h, srv } = await grid(["p3"]);
  for (const key of [".", "=", "v"]) await tap(h, key);
  await later(350);
  assert.equal(h.el("ctrl-exposure").value, "0");
  assert.equal(hidden(h, "sum-bar"), true);
  assert.equal(saves(srv).length + previews(srv).length, 0);
});

const prior = (h) => {
  ovData(h);
  const p4 = h.data.photos.find((p) => p.id === "p4");
  p4.controls = { exposure_ev: 0.7, highlights: -0.2, shadows: 0.1, whites: 0.05,
    blacks: -0.05, temperature: 0.3, bw: true };
  p4.geometria = { rotate_deg: 3, crop: [0.1, 0.1, 0.9, 0.9] };
  h.data.photos.find((p) => p.id === "p5").left_out = true;
};

test("V repeats the light and the B&W of the photo before, never its crop", async () => {
  const { h, srv } = await bench("p6", {}, prior);
  await tap(h, "v");
  await later();
  assert.equal(saves(srv).length, 1);
  assert.equal(saves(srv)[0].route, "photos/p6/autosave");
  assert.deepEqual(saves(srv)[0].body.controls, { exposure_ev: 0.7, highlights: -0.2,
    shadows: 0.1, whites: 0.05, blacks: -0.05, temperature: 0.3, bw: true,
    contrast: 0, tint: 0, vibrance: 0 });
  assert.equal(h.el("ctrl-highlights").value, "20");
});

test("V on the first photo of the group says there is none", async () => {
  const { h, srv } = await bench("p4");
  await tap(h, "v");
  await later();
  assert.equal(saves(srv).length, 0);
  assert.match(banner(h), /foto anterior/);
});

test("X with the list Fora da gravação empty does not point at a list", async () => {
  const none = (h) => {
    ovData(h);
    for (const p of h.data.photos) p.left_out = false;
  };
  const { h } = await overview({}, none);
  await h.el("ov-filter-fora").emit("click");
  await settle();
  await keyWith(h, "x");
  assert.doesNotMatch(banner(h), /da lista/);
});

test("the page has the bar", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  for (const id of ["sum-bar", "sum-text", "sum-reach", "btn-sum-apply", "btn-sum-cancel"]) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /Aplicar \(Enter\)/);
  assert.match(html, /Cancelar \(Esc\)/);
});

/* ---- repair: what she confirmed with Enter is the sum that goes ---- */
function slowX(extra = {}) {
  const held = deferred();
  return { held, over: { "photos/p5/left-out": async () => { await held.promise; }, ...extra } };
}

test("after Enter a click elsewhere neither cancels nor empties the sum", async () => {
  const { held, over } = slowX();
  const { h, srv } = await grid(["p5"], over);
  await keyWith(h, "x");
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await tap(h, "=");
  await tap(h, "Enter");
  await cellClick(h, "p6");
  assert.notEqual(banner(h), "Soma cancelada.", "what she confirmed is not cancelled");
  held.resolve();
  await later(60);
  assert.deepEqual(previews(srv).map((e) => e.body.controls), [{ exposure_ev: 0.1 }]);
  assert.equal(applies(srv).length, 1);
  assert.deepEqual(applies(srv)[0].body.source_ids, ["p2", "p3"]);
  assert.deepEqual(applies(srv)[0].body.controls, { exposure_ev: 0.1 });
  assert.equal(hidden(h, "sum-bar"), true);
  assert.notEqual(banner(h), "Soma cancelada.");
});

test("keys while the sum is on its way change nothing", async () => {
  const held = deferred();
  const { h, srv } = await grid(["p2", "p3"], {
    "selection/apply": async () => { await held.promise; },
  });
  await tap(h, "=");
  await tap(h, "Enter");
  const said = h.el("sum-text").textContent;
  await tap(h, "=");
  await tap(h, "Escape");
  assert.equal(h.el("sum-text").textContent, said);
  assert.equal(hidden(h, "sum-bar"), false);
  held.resolve();
  await later(350);
  assert.equal(applies(srv).length, 1);
  assert.equal(previews(srv).length, 1);
  assert.equal(hidden(h, "sum-bar"), true);
});

/* The server writes the sum on p2 and p3 (or not) and the answer is lost. */
function lost(wrote, also = () => {}) {
  const ref = {};
  return {
    ref,
    over: {
      "selection/apply": async () => {
        if (wrote) {
          for (const p of ref.h.data.photos.filter((x) => ["p2", "p3"].includes(x.id))) {
            const before = p.controls.exposure_ev || 0;
            p.controls = { ...p.controls, exposure_ev: before + 0.1 };
            p.recipe_revision_id += 1;
          }
        }
        also(ref.h);
        return { status: 500, body: { erro: "O disco não respondeu." } };
      },
    },
  };
}
const reads = (h) => h.fetchLog.filter((e) => e.path === "/api/sessions/s" && e.method === "GET");

for (const [wrote, words] of [[true, /A soma entrou/], [false, /A soma não entrou/]]) {
  test(`an apply with no answer reads the ensaio and says it: wrote ${wrote}`, async () => {
    const { ref, over } = lost(wrote);
    const { h } = await grid(["p2", "p3"], over);
    ref.h = h;
    const before = reads(h).length;
    await tap(h, "=");
    await tap(h, "Enter");
    await later(50);
    assert.equal(reads(h).length, before + 1);
    assert.match(banner(h), words);
    assert.equal(hidden(h, "sum-bar"), true);
  });
}

test("no new sum while the ensaio could not be read again", async () => {
  const { ref, over } = lost(false, (h) => h.netFail(true));
  const { h } = await grid(["p2", "p3"], over);
  ref.h = h;
  await tap(h, "=");
  await tap(h, "Enter");
  await later(50);
  assert.match(banner(h), /Ainda não dá para saber/);
  await tap(h, "=");
  assert.equal(hidden(h, "sum-bar"), true);
  h.netFail(false);
  await tap(h, "=");
  await later(50);
  assert.match(banner(h), /A soma não entrou/);
  await tap(h, "=");
  assert.equal(hidden(h, "sum-bar"), false);
});

test("a save after the preview makes the plan old: Enter asks again", async () => {
  const { h, srv } = await grid(["p2", "p3"]);
  await tap(h, "=");
  await later(350);
  await keyWith(h, "x");
  await later();
  await tap(h, "Enter");
  await later();
  assert.equal(previews(srv).length, 2);
  assert.equal(applies(srv)[0].body.plano, "plano2");
});

test("the arrow that drops a pending sum says so", async () => {
  const { h } = await grid(["p2", "p3"]);
  await tap(h, "=");
  await keyWith(h, "ArrowRight");
  assert.equal(hidden(h, "sum-bar"), true);
  assert.equal(banner(h), "Soma cancelada.");
});

/* ---- V keeps its place among her keys ---- */
function slowSave(at = "p6", prepare = prior) {
  const held = deferred();
  return bench(at, { [`photos/${at}/autosave`]: async () => { await held.promise; } }, (h) => {
    prepare(h);
    h.data.summary.can_undo = true;
  }).then((made) => ({ ...made, held }));
}
const sentOf = (srv) => srv.log.filter((e) => /autosave$|^undo$/.test(e.route))
  .map((e) => (e.route === "undo" ? "undo"
    : [e.route.split("/")[1], e.body.chave, e.body.controls.exposure_ev]));

for (const then of ["Ctrl+Z", "arrow", "tap"]) {
  test(`V with a save on its way, followed by ${then}`, async () => {
    const { h, srv, held } = await slowSave();
    await tap(h, "=");
    await later();
    await tap(h, "v");
    assert.equal(h.el("ctrl-exposure").value, "0.7", "the screen does not wait for the save");
    if (then === "Ctrl+Z") await keyWith(h, "z", { ctrlKey: true });
    if (then === "arrow") await h.key("ArrowLeft");
    if (then === "tap") await tap(h, "=");
    held.resolve();
    await later(60);
    const want = [["p6", "exposure_ev", 0.1], ["p6", "repetir", 0.7]];
    if (then === "Ctrl+Z") want.push("undo");
    if (then === "tap") want.push(["p6", "exposure_ev", 0.8]);
    assert.deepEqual(sentOf(srv), want);
  });
}

test("V takes what she just did on the photo before, still on its way", async () => {
  const { h, srv, held } = await slowSave("p4", ovData);
  await tap(h, "=");
  await h.key("ArrowRight");
  await h.key("ArrowRight");
  await tap(h, "v");
  assert.equal(open(h), "p6.jpg");
  assert.equal(h.el("ctrl-exposure").value, "0", "p5 is the one before");
  await h.key("ArrowLeft");
  await tap(h, "v");
  assert.equal(h.el("ctrl-exposure").value, "0.1", "p4 as she left it, not yet saved");
  held.resolve();
  await later(60);
  assert.equal(sentOf(srv).at(-1)[2], 0.1);
});

test("V skips the photo she has just taken out, before the answer", async () => {
  const held = deferred();
  const { h } = await bench("p5", { "photos/p5/left-out": async () => { await held.promise; } },
    (h) => { prior(h); h.data.photos.find((p) => p.id === "p5").left_out = false; });
  await h.key("x");
  assert.equal(open(h), "p6.jpg");
  await tap(h, "v");
  assert.equal(h.el("ctrl-exposure").value, "0.7");
  held.resolve();
  await later();
});

test("V does not copy a photo whose adjustment was not saved", async () => {
  const fail = async () => ({ status: 500, body: { erro: "O disco não respondeu." } });
  const { h, srv } = await bench("p4", { "photos/p4/autosave": fail }, ovData);
  await tap(h, "=");
  await later(50);
  await h.key("ArrowRight");
  await later(50);
  await tap(h, "v");
  await later();
  assert.equal(saves(srv).filter((e) => e.route === "photos/p5/autosave").length, 0);
  assert.match(banner(h), /p4\.jpg ainda não foi guardado/);
});

/* ---- the open bar and the keys around it ---- */
async function marked(over = {}) {
  const made = await bench("p2", over);
  const thumbs = made.h.el("filmstrip-track").children.filter((c) => c.attrs["data-photo"]);
  await thumbs[2].emit("click", { ctrlKey: true });
  await settle();
  return made;
}

test("a redraw with the bar open keeps showing actual plus difference", async () => {
  const { h } = await marked();
  await tap(h, "=");
  await later(400);
  const n = h.drafts.length;
  await keyWith(h, "x");
  await later(100);
  assert.equal(hidden(h, "sum-bar"), false);
  assert.ok(h.drafts.length > n, "the redraw asks for the sum again, not the saved picture");
  assert.equal(h.drafts.at(-1).body.controls.exposure_ev, 0.6);
});

test("Esc draws the saved picture back", async () => {
  const { h } = await marked();
  await tap(h, "=");
  await later(400);
  const shown = h.el("img-after").src;
  const n = h.drafts.length;
  await tap(h, "Escape");
  await later(100);
  assert.notEqual(h.el("img-after").src, shown);
  assert.equal(h.drafts.length, n);
});

test("Enter held down, or pressed again right after applying, does not open the photo",
  async () => {
    const { h, srv } = await grid(["p2", "p3"]);
    const up = () => { for (const f of h.listeners.keyup) f({ key: "Enter" }); };
    const still = (why) => {
      assert.deepEqual(picked(h), ["p2", "p3"], why);
      assert.equal(hidden(h, "step2-bench"), true, why);
    };
    await tap(h, "=");
    await keyWith(h, "Enter");
    await later();
    await keyWith(h, "Enter", { repeat: true });
    await keyWith(h, "Enter");
    still("while it is down");
    await later(650);
    await keyWith(h, "Enter", { repeat: true });
    still("still the same key, however long");
    up();
    await tap(h, "=");
    await tap(h, "Enter");
    await later();
    await keyWith(h, "Enter");
    still("pressed again right after applying");
    await later(650);
    await keyWith(h, "Enter", { repeat: true });
    still("and held from there on");
    up();
    await tap(h, "Enter");
    assert.equal(hidden(h, "step2-bench"), false);
    assert.equal(applies(srv).length, 2);
  });

test("a touchpad adds up: one step per 100 px, and not faster than the clock", async () => {
  const { h } = await bench("p3");
  for (let i = 0; i < 9; i++) await wheel(h, { shiftKey: true, deltaY: -10 });
  assert.equal(h.el("ctrl-exposure").value, "0");
  for (let i = 0; i < 51; i++) await wheel(h, { shiftKey: true, deltaY: -10 });
  assert.equal(h.el("ctrl-exposure").value, "0.1");
  await later(200);
  await wheel(h, { shiftKey: true, deltaY: -100 });
  assert.equal(h.el("ctrl-exposure").value, "0.2");
});

test("one photo at the end of the range: nothing more is saved", async () => {
  const { h, srv } = await bench("p3");
  await slide(h, "exposure", 2.95);
  await later(50);
  await tap(h, "=");
  await later(50);
  assert.equal(h.el("ctrl-exposure").value, "3");
  const n = saves(srv).length, drawn = h.drafts.length;
  await tap(h, "=");
  await later(50);
  assert.equal(saves(srv).length, n);
  assert.equal(h.drafts.length, drawn);
});

test("the window losing the focus lets go of the key", async () => {
  const { h, srv } = await bench("p3");
  await keyWith(h, "=");
  assert.equal(saves(srv).length, 0);
  await winEmit(h, "blur");
  await later();
  assert.equal(saves(srv).length, 1);
});

test("the new keys do nothing among the similar photos", async () => {
  const h = harness();
  await openStacks(h);
  const value = h.el("ctrl-exposure").value;
  for (const key of [".", "=", "v"]) await tap(h, key);
  await later(50);
  assert.equal(h.el("ctrl-exposure").value, value);
  assert.equal(h.el("lbl-highlights").classList.contains("ctrl-active"), false);
  assert.equal(h.bodies.filter((b) => /autosave$/.test(b.path)).length, 0);
});
