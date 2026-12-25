/* F50, screen: reasons shown, waits explained, progress, focus, counts, access and words. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "harness, openStacks, stackBody, sPhoto, photoLi, liTexts, walk, textsOf, settle, "
  + "sleep, deferred, overview, ovData, cellClick, ready, readStatic, fillDest, queueOf, qBody, "
  + "qEntry, goBench, OFFER09, PLAN09";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { harness, openStacks, stackBody, sPhoto, photoLi, liTexts, walk, textsOf, settle } = page;
const { sleep, deferred, overview, ovData, cellClick, ready } = page;
const { fillDest, queueOf, qBody, qEntry } = page;
const { goBench, OFFER09, PLAN09 } = page;

const banner = (h) => h.el("status-banner").textContent;
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const ok = (body) => ({ status: 200, body });
const REASON = "A foto mudou de lugar. Use Localizar pasta.";
const refuse = (body) => async (path) =>
  (/\/preview\//.test(path) ? { status: 404, body } : undefined);

test("a refused preview shows the sentence of the program", async () => {
  const h = harness();
  await ready(h);
  h.extra(refuse({ erro: REASON }));
  await h.el("btn-go-step2").emit("click");
  await h.step.emit("click");
  await settle();
  assert.equal(banner(h), REASON);
});

test("a refused preview with no sentence keeps the general one", async () => {
  const h = harness();
  await ready(h);
  h.extra(refuse({}));
  await h.step.emit("click");
  await settle();
  assert.match(banner(h), /^Falha ao carregar a prévia/);
});

const WAIT = /A busca espera a gravação terminar\./;
const searching = stackBody({ estado: "calculando", feitas: 3, total: 9, pilhas: [] });
const recording = async () => ok({
  estado: "rodando", resumo: null, aviso: null,
  entradas: [{ id: "e1", session_id: "x", estado: "gravando", destinos: [] }],
});

test("a search stopped by a recording says it waits", async () => {
  const h = harness({ queue: recording });
  await openStacks(h, searching);
  assert.match(h.el("stacks-progress-text").textContent, /3 de 9/);
  assert.match(h.el("stacks-progress-text").textContent, WAIT);
});

test("with no recording the search says nothing about waiting", async () => {
  const h = harness();
  await openStacks(h, searching);
  assert.doesNotMatch(h.el("stacks-progress-text").textContent, WAIT);
});

const VIEW = { estado: "lendo", texto: "Lendo: 3 de 8", feitas: 3, total: 8, fracao: 0.375 };
function progress(route, held) {
  let started = false;
  return {
    [route]: () => {
      started = true;
      return held.promise;
    },
    progress: () => ok(started ? VIEW : { estado: null }),
  };
}

test("applying to the group, adapting, shows the bar with Stop", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, progress("groups/g/preview-apply", held));
  await cellClick(h, "p3");
  const done = h.el("btn-apply-group").emit("click");
  await sleep(450);
  await settle();
  assert.ok(!hidden(h, "long-work"), "the bar is on the screen");
  assert.equal(h.el("long-work-text").textContent, "Lendo: 3 de 8");
  held.resolve(ok({ parado: true, texto: "Parado. Nenhuma foto mudou." }));
  await done;
  await settle();
  assert.ok(hidden(h, "long-work"));
  assert.equal(h.el("bulk-result-text").textContent, "Parado. Nenhuma foto mudou.");
  assert.ok(hidden(h, "group-modal"), "nothing to confirm after stopping");
});

test("applying to all shows the same bar", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, progress("all/preview-apply", held));
  await cellClick(h, "p3");
  h.el("all-fields").querySelectorAll = () => [];
  const done = h.el("btn-all-preview").emit("click");
  await sleep(450);
  await settle();
  assert.ok(!hidden(h, "long-work"), "the bar is on the screen");
  held.resolve(ok({ parado: true, texto: "Parado. Nenhuma foto mudou." }));
  await done;
  await settle();
  assert.ok(hidden(h, "long-work"));
  assert.equal(h.el("bulk-result-text").textContent, "Parado. Nenhuma foto mudou.");
  assert.ok(hidden(h, "group-modal"));
});

async function stoppedRedo(over = {}) {
  const { h, srv } = await overview({}, ovData, {
    "redo-automatic": () => ok({ parado: true, texto: "Parado. Nenhuma foto mudou." }),
    ...over,
  });
  h.el("btn-ov-redo-auto").focus();
  await h.el("btn-ov-redo-auto").emit("click");
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "Parado. Nenhuma foto mudou.");
  return { h, srv };
}

test("the stopped notice goes away when another work starts", async () => {
  const held = deferred();
  const { h } = await stoppedRedo({ "selection/preview-apply": () => held.promise });
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "");
});

test("the stopped notice goes away in another ensaio", async () => {
  const { h } = await stoppedRedo();
  h.data.session_id = "s2";
  h.el("folder-input").value = "/x";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "");
});

const openState = (estado, extra = {}) => ({
  trabalho: "t1", estado, texto: "Lendo", fracao: 0.5, ...extra,
});

test("a Stop that comes too late says the ensaio had already opened", async () => {
  const h = harness({
    extra: async (path) => {
      if (path === "/api/open-jobs/atual") return ok(openState("lendo"));
      if (/open-jobs\/t1\/cancel$/.test(path))
        return ok(openState("concluido", { session_id: "s" }));
      if (/open-jobs\/t1$/.test(path)) return ok(openState("lendo"));
      return undefined;
    },
  });
  await settle();
  await h.el("btn-open-stop").emit("click");
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(banner(h), "O ensaio já tinha aberto.");
});

const marked = { sugerida: true, escolhida: true, confirmada: false, motivo: "A mais nítida." };
const pile = (first) => stackBody({ pilhas: [{ id: "k1", group_id: "g", manter_todas: false,
  fotos: [sPhoto("p1", first), sPhoto("p2", {})] }] });

test("after Confirmar esta the keyboard stays on the card", async () => {
  const h = harness();
  await openStacks(h, pile(marked), async (path, method) =>
    ok(pile(method === "POST" ? { ...marked, confirmada: true } : marked)));
  const button = walk(photoLi(h, "p2")).find((n) => n.tagName === "BUTTON");
  button.focus();
  await button.emit("click");
  await settle();
  const at = h.doc.activeElement;
  assert.notEqual(at, button);
  assert.ok(walk(h.el("stacks-list")).includes(at), "focus went to something on the list");
});

test("after confirming a question the keyboard does not fall on the page", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, { "redo-automatic": () => held.promise });
  const opener = h.el("btn-ov-redo-auto");
  opener.focus();
  await opener.emit("click");
  const done = h.el("btn-modal-confirm").emit("click");
  await settle();
  h.doc.activeElement = null; /* the browser drops it when the button goes grey */
  held.resolve(ok({ texto: "Feito." }));
  await done;
  await settle();
  assert.equal(h.doc.activeElement, opener);
});

test("after stopping a long work the keyboard goes back to what started it", async () => {
  const held = deferred();
  const { h } = await overview({}, ovData, {
    ...progress("selection/preview-apply", held),
    "progress/cancel": () => ok({ ...VIEW, estado: "parando", texto: "Parando…" }),
  });
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  const opener = h.el("btn-sel-apply");
  h.doc.activeElement = opener;
  const done = opener.emit("click");
  await sleep(450);
  await settle();
  await h.el("btn-long-work-stop").emit("click");
  h.doc.activeElement = null; /* the Stop goes grey and then leaves */
  held.resolve(ok({ parado: true, texto: "Parado. Nenhuma foto mudou." }));
  await done;
  await settle();
  await sleep(20);
  assert.equal(h.doc.activeElement, opener);
});

test("X with a control held says why nothing happened", async () => {
  const h = harness();
  await ready(h);
  await h.step.emit("click");
  await h.key("x", { tagName: "INPUT", type: "range" });
  assert.match(banner(h), /Solte o controle/);
});

async function allLabel(scope, count) {
  const h = harness();
  h.data.photos.splice(count);
  await ready(h);
  h.data.summary.source_scope = scope;
  await h.step.emit("click");
  h.el("all-options").open = true;
  await h.el("all-options").emit("toggle");
  return h.el("all-label").textContent;
}

test("one opened photo is not \"Todas as 1 fotos\"", async () => {
  assert.equal(await allLabel({ modo: "arquivos" }, 1), "A foto aberta");
  assert.equal(await allLabel({ modo: "arquivos" }, 2), "Todas as 2 fotos abertas");
});

async function chosen(total, formats) {
  const h = harness({
    extra: async (path) => (path === "/api/selection"
      ? ok({ token: "c", total, offset: 0,
        itens: formats.map((formato, i) => ({ id: `i${i}`, nome: `f${i}`, formato })) })
      : undefined),
  });
  await settle();
  h.el("folder-input").value = "/x";
  await h.el("folder-form").emit("submit");
  await settle();
  return h.el("selection-count").textContent;
}

test("the choice list counts files, in the singular too", async () => {
  assert.equal(await chosen(1, ["JPG"]), "1 arquivo escolhido");
  assert.equal(await chosen(3, ["JPG", "JPG", "JPG"]), "3 arquivos escolhidos");
});

test("with a NEF in the choice list, a pair is said to count as one photo", async () => {
  assert.equal(await chosen(2, ["JPG", "NEF"]),
    "2 arquivos escolhidos. NEF e JPG com o mesmo nome contam como uma foto só.");
});

test("the awake box only points to the refusal when the computer refuses", async () => {
  for (const [available, ids] of [
    [true, "queue-awake-help"], [false, "queue-awake-help queue-awake-unavailable"],
  ]) {
    const h = harness({ queue: async () => ok({ estado: "parada", entradas: [], resumo: null,
      aviso: null, manter_acordado_disponivel: available }) });
    await settle();
    assert.equal(h.el("chk-queue-awake").attrs["aria-describedby"], ids);
  }
});

test("high contrast keeps focus and selection visible", () => {
  const css = page.readStatic("app.css");
  const block = css.slice(css.indexOf("@media (forced-colors: active)"));
  assert.ok(css.includes("@media (forced-colors: active)"));
  for (const name of [":focus-visible", ".ov-cell.selected", ".film-thumb.current",
    ".stacks-photo.chosen", "[aria-pressed=\"true\"]", ".step-btn.active"]) {
    assert.ok(block.includes(name), name);
  }
});

test("a queued ensaio is not said in the colour of an error", async () => {
  const h = harness({ queue: queueOf(qBody({ entradas: [qEntry(1, "aguardando")] })) });
  await ready(h);
  await fillDest(h);
  await h.el("btn-export-queue").emit("click");
  await settle();
  assert.match(h.el("export-queue-message").textContent, /ficou na fila/);
  assert.ok(h.el("export-queue-message").classList.contains("neutral"));
});

test("a burst that will all be recorded says it once", async () => {
  const h = harness();
  await openStacks(h, pile({}));
  const all = textsOf(h.el("stacks-list"));
  assert.ok(!all.includes("Será gravada"));
  assert.equal(all.filter((t) => t === "Todas as fotos deste grupo serão gravadas.").length, 1);
});

test("with a photo left out, each one says where it goes", async () => {
  const h = harness();
  await openStacks(h, stackBody({ pilhas: [{ id: "k1", group_id: "g", manter_todas: false,
    fotos: [sPhoto("p1", {}), sPhoto("p3", {})] }] }));  /* p3 is left out */
  assert.ok(liTexts(photoLi(h, "p3")).includes("Fora da gravação"));
  assert.ok(liTexts(photoLi(h, "p1")).includes("Será gravada"));
  assert.ok(!textsOf(h.el("stacks-list")).includes("Todas as fotos deste grupo serão gravadas."));
});

test("once the update is taken, the old window blocks itself and may be closed", async () => {
  const h = harness({
    extra: async (path) => (path === "/api/update/apply"
      ? ok({ texto: "Versão nova pronta. O programa vai fechar e abrir de novo." }) : undefined),
  });
  await ready(h);
  await h.el("btn-update-apply").emit("click");
  await settle();
  assert.ok(!hidden(h, "app-closed-notice"));
  assert.match(h.el("app-closed-notice").textContent, /pode ser fechada/);
});

test("the screen speaks in neutral words", () => {
  const dir = "fotolote/static";
  const all = fs.readdirSync(`${dir}/js`).map((f) => fs.readFileSync(`${dir}/js/${f}`, "utf8"))
    .join("") + fs.readFileSync(`${dir}/index.html`, "utf8");
  for (const words of ["que eu não mexi", "não procurei", "Continuo esperando"]) {
    assert.ok(!all.includes(words), words);
  }
});

/* What the program sends: `falhas` counts the unreadable too; the list has only the others. */
async function recorded(resumo, falhas) {
  const h = harness();
  h.api(async () => ok({ estado: "concluida", resumo, falhas, destinos: [] }));
  await ready(h);
  return h.el("export-result").textContent;
}

test("one unreadable photo is counted once after recording", async () => {
  assert.equal(await recorded({ total: 3, exportadas: 2, pendentes: 0, falhas: 1 }, []),
    "Pronto! 2 fotos gravadas. 1 foto não pôde ser lida desde a abertura da pasta.");
});

test("an unreadable photo and another failure are one each", async () => {
  const failed = [{ nome: "a.jpg", motivo: "Sem espaço" }];
  assert.equal(await recorded({ total: 4, exportadas: 2, pendentes: 0, falhas: 2 }, failed),
    "Pronto! 2 fotos gravadas. 1 foto com falha. "
    + "1 foto não pôde ser lida desde a abertura da pasta.");
});

/* Examples are refused one by one (`refused` says which photo): the question still opens. */
const EXAMPLE = "Esta foto mudou na pasta.";
const no = { status: 400, body: { erro: EXAMPLE } };
const figures = (node) => walk(node).filter((n) => n.tagName === "FIGURE").length;

for (const [name, refused, shown] of [["one", ["p4"], 1], ["all", ["p3", "p4"], 0]]) {
  test(`applying to all asks anyway with ${name} of the examples refused`, async () => {
    const { h } = await overview({}, ovData, {});
    await cellClick(h, "p3");
    h.el("all-fields").querySelectorAll = () => [];
    h.extra(async (path, method, body) => {
      if (path.endsWith("/all/preview-apply")) {
        return ok({ plano: "x", vao_mudar: 5,
          exemplos: ["p3", "p4"].map((source_id) => ({ source_id, controles: {} })) });
      }
      const hit = /\/preview\/(\w+)$/.exec(path);
      return hit && refused.includes(hit[1]) && body ? no : undefined;
    });
    await h.el("btn-all-preview").emit("click");
    await settle();
    assert.ok(!hidden(h, "group-modal"), "the question opened");
    assert.equal(figures(h.el("all-examples")), shown);
  });
}

for (const [name, refused, shown] of [["one", ["p2"], 1], ["all", ["p1", "p2"], 0]]) {
  test(`the learning offer stays with ${name} of the examples refused`, async () => {
    const h = harness();
    h.extra(async (path, method, body) => {
      if (/\/learning\/offer$/.test(path)) return ok({ ...OFFER09 });
      if (/\/learning\/offer\/preview$/.test(path)) return ok(PLAN09);
      const hit = /\/preview\/(\w+)/.exec(path);
      return hit && refused.includes(hit[1]) && body ? no : undefined;
    });
    await settle();
    await goBench(h);
    await h.el("btn-view-grid").emit("click");
    await settle();
    await h.el("btn-learn-view").emit("click");
    await settle();
    assert.ok(!hidden(h, "learn-window"), "the window stays");
    assert.equal(figures(h.el("learn-examples")), shown * 2);
    assert.equal(h.el("btn-learn-apply").disabled, false);
  });
}

test("a refused original does not take away the draft already on the screen", async () => {
  const h = harness();
  h.mode("pending");
  await ready(h);
  await h.el("btn-go-step2").emit("click");
  await h.step.emit("click");  /* neither picture of the photo has arrived */
  h.extra(async (path, method, body) => {
    if (!/\/preview\//.test(path)) return undefined;
    return body ? undefined : no;
  });
  h.mode("ok");
  h.el("ctrl-exposure").value = "0.5";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await sleep(400);
  await settle();
  assert.match(h.el("img-after").src, /^blob:/);
});

/* Seen in the browser: the last repairs. */
const CHANGED = "Não foi possível ler esta foto agora, então nada foi guardado.";
const styles = () => page.readStatic("app.css");

async function saveFails(answer) {
  const { h } = await overview({}, ovData, { "photos/p3/autosave": answer });
  await cellClick(h, "p3");
  await h.el("btn-view-photo").emit("click");
  await settle();
  h.el("ctrl-exposure").value = "0.9";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await sleep(30);
  await settle();
  return h.el("autosave-status").textContent;
}

test("a refused save does not promise to try again", async () => {
  const words = await saveFails(() => ({ status: 400, body: { erro: CHANGED } }));
  assert.ok(words.includes(CHANGED), words);
  assert.doesNotMatch(words, /tenta de novo/);
});

test("a save lost by the network does promise to try again", async () => {
  const words = await saveFails(() => { throw new TypeError("Failed to fetch"); });
  assert.match(words, /tenta de novo/);
});

test("a refused preview says why in the place of the picture, until one arrives", async () => {
  const h = harness();
  await ready(h);
  h.extra(refuse({ erro: REASON }));
  await h.step.emit("click");
  await settle();
  for (const slot of ["before", "after"]) {
    assert.equal(h.el(`missing-${slot}`).textContent, REASON);
    assert.ok(!hidden(h, `missing-${slot}`));
  }
  h.extra(async () => undefined);
  await h.key("ArrowRight");
  await sleep(20);
  await settle();
  assert.ok(hidden(h, "missing-after"));
});

test("the failed saving wraps and a picture with no source shows no broken icon", () => {
  const css = styles();
  assert.match(css, /\.save-state\.save-failed \{[^}]*white-space: normal/);
  assert.match(css, /img:not\(\[src\]\)[^{]*\{[^}]*visibility: hidden/);
});

test("high contrast draws the selection over the thumbnail", () => {
  const block = styles().slice(styles().indexOf("@media (forced-colors: active)"));
  assert.match(block, /\.ov-cell\.selected \.ov-cell-photo/);
  assert.match(block, /\.ov-cell\.current \.ov-cell-photo/);
});

test("another ensaio brings its own count to Aplicar a todas", async () => {
  const h = harness();
  await ready(h);
  await h.step.emit("click");
  h.el("all-options").open = true;
  await h.el("all-options").emit("toggle");
  assert.equal(h.el("all-label").textContent, "Aplicar a todas (2)");
  h.el("all-options").open = false;
  h.data.photos.push({ ...h.data.photos[0], id: "p9" });
  h.data.session_id = "s2";
  h.el("folder-input").value = "/x";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.equal(h.el("all-label").textContent, "Aplicar a todas (3)");
});

test("Voltar às fotos leaves the keyboard on the photos", async () => {
  const h = harness();
  await openStacks(h, pile({}));
  await h.el("btn-stacks-back").emit("click");
  await settle();
  assert.equal(h.doc.activeElement, h.el("ov-grid"));
});

test("after applying to all, the keyboard is on the title of that section", async () => {
  let data = null;
  const { h } = await overview({}, ovData, {
    "all/preview-apply": () => ok({ plano: "x", vao_mudar: 2, exemplos: [] }),
    "all/apply": () => ok({ texto: "2 fotos ajustadas.", state: data }),
  });
  data = { ...h.data, session_id: "s" };
  await cellClick(h, "p3");
  h.el("all-fields").querySelectorAll = () => [];
  await h.el("btn-all-preview").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.doc.activeElement, h.el("all-label"));
});

test("the marked adjustments show the number and sign of the control", async () => {
  const h = harness();
  await ready(h);
  await h.step.emit("click");
  h.el("ctrl-highlights").value = "-37";
  h.el("ctrl-shadows").value = "20";
  h.el("all-options").open = true;
  await h.el("all-options").emit("toggle");
  const said = textsOf(h.el("all-fields")).join(" | ");
  assert.ok(said.includes("Realces: -37"), said);
  assert.ok(said.includes("Sombras: 20"), said);
  assert.ok(!/(Realces|Sombras): -?\d+%/.test(said), said);
});

test("a thumbnail that does not come leaves its room and says why", async () => {
  const { h } = await overview({}, ovData, {});
  const cell = () => h.el("ov-grid-track").children.find((c) => c.attrs["data-photo"] === "p3");
  const frame = cell().children[0];
  const height = frame.style.height;
  const img = walk(frame).find((n) => n.tagName === "IMG");
  assert.ok(img, "the cell has a thumbnail");
  await img.emit("error");
  assert.ok(img.classList.contains("hidden"));
  assert.ok(textsOf(frame).includes("mudou ou saiu da pasta"));
  assert.equal(frame.style.height, height);
  await img.emit("error");
  assert.equal(textsOf(frame).filter((t) => t === "mudou ou saiu da pasta").length, 1);
});

test("the whole text of Aplicar a todas fits its button", () => {
  const rule = /#all-options > summary \{[^}]*\}/.exec(styles())[0];
  assert.match(rule, /white-space: normal/);
  assert.match(rule, /text-align: center/);
});

test("entering Fotos parecidas puts the keyboard on its title", async () => {
  const h = harness();
  await openStacks(h, pile({}));
  assert.equal(h.doc.activeElement, h.el("stacks-title"));
  assert.match(fs.readFileSync("fotolote/static/index.html", "utf8"),
    /<h2 id="stacks-title" tabindex="-1">/);
});
