/* F76: she keeps the adjustment of a photo as a model of hers, renames, redoes and removes it. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

/* The simulated page lives in review_ui.test.cjs: loaded here without running its tests. */
const NAMES = "deferred, settle, harness, goBench, slide, keyWith, nodes";
const page = new Function(
  "require",
  fs.readFileSync("tests/review_ui.test.cjs", "utf8") + `\nreturn { ${NAMES} };`,
)((name) => (name === "node:test" ? { test() {} } : require(name)));
const { deferred, settle, harness, goBench, slide, keyWith } = page;

const model = (id, nome, de_fabrica = false) => ({ id, nome, de_fabrica });
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const text = (h, id) => h.el(id).textContent;
const writes = (h) => h.presetCalls.filter((c) => c.method !== "GET");
const options = (h, id) => h.el(id).children.map((o) => o.textContent);

/* Fake service: the models of one ensaio, and the autosave of the open photo. */
async function open(over = {}) {
  const models = over.models || [model("palco", "Palco", true), model("m1", "Quadra azul")];
  const held = { autosave: null, write: null };
  const refuse = {};
  let n = 0;
  const h = harness({
    extra: async (path, method, body) => {
      const found = path.match(/\/photos\/([^/]+)\/autosave$/);
      if (!found) return null;
      if (held.autosave) await held.autosave.promise;
      if (refuse.autosave) return refuse.autosave;
      const photo = h.data.photos.find((p) => p.id === found[1]);
      photo.controls = { ...photo.controls, ...body.controls };
      photo.recipe_revision_id += 1;
      return { status: 200, body: { photo: { ...photo }, summary: {} } };
    },
  });
  h.presets(async (path, method, body) => {
    if (method === "GET") {
      return { status: 200, body: { modelos: models.slice(), sugestoes: {} } };
    }
    if (held.write) await held.write.promise;
    if (refuse.write) return refuse.write;
    const id = path.split("/")[2];
    let done = null;
    if (path === "/presets") {
      done = model(`n${++n}`, body.nome);
      models.push(done);
    } else if (path.endsWith("/update")) {
      done = models.find((m) => m.id === id);
      if (body.nome !== undefined) done.nome = body.nome;
    } else if (path.endsWith("/remove")) {
      models.splice(models.findIndex((m) => m.id === id), 1);
    }
    return { status: 200, body: { modelo: done, modelos: models.slice() } };
  });
  h.data.photos[0].controls = { exposure_ev: 0.2, temperature: 0.1, bw: false };
  h.data.photos[1].controls = { exposure_ev: -0.4, bw: false };
  await settle();
  h.el("model-form").classList.add("hidden");
  /* As in a browser: a button that goes grey drops the keyboard and cannot take it. */
  for (const name of ["save", "update", "rename", "remove", "ok"]) {
    const button = h.el(`btn-model-${name}`);
    const focus = button.focus;
    let grey = false;
    button.focus = () => { if (!grey) focus(); };
    Object.defineProperty(button, "disabled", {
      get: () => grey,
      set: (on) => {
        grey = on;
        if (on && h.doc.activeElement === button) h.doc.activeElement = null;
      },
    });
  }
  await goBench(h);
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  return { h, models, held, refuse };
}

const click = async (h, id) => {
  await h.el(id).emit("click");
  await settle();
};
const press = async (h, id) => {
  h.el(id).focus();
  await click(h, id);
};
/* The answer of the question only ends with the write: it is not waited for here. */
const confirm = async (h) => {
  h.el("btn-modal-confirm").emit("click");
  await settle();
};
const update = async (h) => {
  await press(h, "btn-model-update");
  await confirm(h);
};
const submit = async (h) => {
  await h.el("model-form").emit("submit");
  await settle();
};
const nameKey = async (h, key, extra = {}) => {
  let stopped = false;
  await h.el("model-form").emit("keydown", {
    key, preventDefault() { stopped = true; }, ...extra,
  });
  await settle();
  return stopped;
};
async function saveAs(h, nome) {
  await press(h, "btn-model-save");
  h.el("model-name").value = nome;
  await submit(h);
}

test("save: asks the name, sends the photo and every control, the lists show it", async () => {
  const { h } = await open();
  h.el("all-preset").appendChild({ value: "", textContent: "Ajustes marcados" });
  assert.equal(hidden(h, "model-form"), true);
  await click(h, "btn-model-save");
  assert.equal(hidden(h, "model-form"), false);
  assert.equal(h.doc.activeElement, h.el("model-name"));
  h.el("model-name").value = "Ginásio novo";
  await submit(h);
  assert.equal(writes(h).length, 1);
  assert.equal(writes(h)[0].path, "/presets");
  assert.deepEqual(writes(h)[0].body, {
    nome: "Ginásio novo", source_id: "p1",
    controles: { contrast: 0, tint: 0, vibrance: 0, exposure_ev: 0.2, temperature: 0.1,
      bw: false },
  });
  assert.equal(hidden(h, "model-form"), true);
  assert.equal(h.doc.activeElement, h.el("btn-model-save"), "focus comes back");
  assert.match(text(h, "model-message"), /Ginásio novo/);
  assert.deepEqual(options(h, "my-model"), ["Quadra azul", "Ginásio novo"]);
  assert.deepEqual(options(h, "all-preset"),
    ["Ajustes marcados", "Palco", "Quadra azul", "Ginásio novo"]);
  assert.ok(page.nodes(h.el("presets-list")).some((x) => x.id === "preset-pick-n1"));
});

test("save and update wait for the adjustment being saved", async () => {
  for (const act of ["save", "update"]) {
    const { h, held } = await open();
    held.autosave = deferred();
    await slide(h, "exposure", 1.5);
    if (act === "save") await saveAs(h, "Um");
    else await update(h);
    assert.equal(writes(h).length, 0, act);
    assert.equal(h.el("btn-model-update").disabled, true, act);
    held.autosave.resolve();
    await settle();
    await settle();
    assert.equal(writes(h).length, 1, act);
    assert.equal(writes(h)[0].body.controles.exposure_ev, 1.5, act);
  }
});

test("an adjustment the program did not keep is not saved in a model", async () => {
  const { h, refuse } = await open();
  refuse.autosave = { status: 500, body: { erro: "Não deu para gravar." } };
  await slide(h, "exposure", 1.5);
  await saveAs(h, "Um");
  assert.equal(writes(h).length, 0);
  assert.match(text(h, "model-error"), /Confira a foto e tente de novo/);
});

test("a conflict or a failure of the pending adjustment writes no model", async () => {
  for (const status of [409, 500]) {
    for (const act of ["save", "update"]) {
      const { h, held, refuse } = await open();
      held.autosave = deferred();
      refuse.autosave = { status, body: { erro: "conflito" } };
      await slide(h, "exposure", 1.5);
      if (act === "save") await saveAs(h, "Um");
      else await update(h);
      held.autosave.resolve();
      for (let i = 0; i < 5; i++) await settle();
      assert.equal(writes(h).length, 0, `${act} ${status}`);
      const said = text(h, act === "save" ? "model-error" : "model-message");
      assert.match(said, /Confira a foto e tente de novo/, `${act} ${status}`);
    }
  }
});

test("Esc while the model is on its way gives the focus back when the button can", async () => {
  const { h, held } = await open();
  held.write = deferred();
  await saveAs(h, "Um");
  await nameKey(h, "Escape");
  held.write.resolve();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(h.doc.activeElement, h.el("btn-model-save"));
});

test("refused after she changed photo: sending again saves nothing", async () => {
  const { h, held, refuse } = await open();
  held.write = deferred();
  refuse.write = { status: 400, body: { erro: "Já existe um modelo com esse nome." } };
  await saveAs(h, "Quadra azul");
  await keyWith(h, "ArrowRight");
  held.write.resolve();
  for (let i = 0; i < 5; i++) await settle();
  await submit(h);
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(writes(h).length, 1);
  assert.match(text(h, "model-message"), /trocou de foto/);
});

test("update asks first and says the photos stay; Cancel changes nothing", async () => {
  const { h } = await open();
  await press(h, "btn-model-update");
  assert.equal(writes(h).length, 0);
  assert.match(text(h, "modal-reach-text"), /Quadra azul.*já ajustadas não mudam/);
  await click(h, "btn-modal-cancel");
  assert.equal(writes(h).length, 0);
});

test("removing the model chosen in Aplicar a todas is said before", async () => {
  for (const chosen of ["m1", "palco"]) {
    const { h } = await open();
    h.el("all-preset").value = chosen;
    await click(h, "btn-model-remove");
    const said = /Aplicar a todas.*Ajustes marcados/;
    if (chosen === "m1") assert.match(text(h, "modal-reach-text"), said);
    else assert.doesNotMatch(text(h, "modal-reach-text"), said);
  }
});

test("Enter repeated and double click make one model only", async () => {
  const { h, held } = await open();
  held.write = deferred();
  await saveAs(h, "Um");
  await submit(h);
  await submit(h);
  await click(h, "btn-model-save");
  assert.equal(h.el("btn-model-ok").disabled, true);
  assert.equal(await nameKey(h, "Enter", { repeat: true }), true, "a held Enter is dropped");
  held.write.resolve();
  for (let i = 0; i < 5; i++) await settle();  /* a second one would only leave after the first */
  assert.equal(writes(h).length, 1);
  assert.equal(h.el("btn-model-ok").disabled, false);
});

test("a double click on update or on remove writes once", async () => {
  const { h, held } = await open();
  held.write = deferred();
  await click(h, "btn-model-update");
  await click(h, "btn-model-update");
  await confirm(h);
  await confirm(h);
  await click(h, "btn-model-update");
  await confirm(h);
  held.write.resolve();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(writes(h).length, 1);
});

test("Esc while waiting sends nothing and gives the focus back", async () => {
  const { h, held } = await open();
  held.autosave = deferred();
  await slide(h, "exposure", 1.5);
  await saveAs(h, "Um");
  assert.equal(await nameKey(h, "Escape"), true);
  assert.equal(hidden(h, "model-form"), true);
  held.autosave.resolve();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(writes(h).length, 0);
  assert.equal(h.doc.activeElement, h.el("btn-model-save"));
});

test("another photo while she types the name: nothing is saved", async () => {
  const { h } = await open();
  await click(h, "btn-model-save");
  h.el("model-name").value = "Um";
  await keyWith(h, "ArrowRight");
  assert.equal(hidden(h, "model-form"), true);
  assert.match(text(h, "model-message"), /trocou de foto/);
  await submit(h);
  assert.equal(writes(h).length, 0);
});

test("another photo while waiting: the model keeps the photo she asked for", async () => {
  const { h, held } = await open();
  held.autosave = deferred();
  await slide(h, "exposure", 1.5);
  await saveAs(h, "Um");
  await keyWith(h, "ArrowRight");
  held.autosave.resolve();
  await settle();
  await settle();
  assert.equal(writes(h).length, 1);
  assert.equal(writes(h)[0].body.source_id, "p1");
  assert.equal(writes(h)[0].body.controles.exposure_ev, 1.5);
});

test("the refusal of the program is shown as it came, beside the field", async () => {
  const { h, refuse } = await open();
  refuse.write = { status: 400, body: { erro: "Já existe um modelo com esse nome." } };
  await saveAs(h, "Quadra azul");
  assert.equal(text(h, "model-error"), "Já existe um modelo com esse nome.");
  assert.equal(hidden(h, "model-form"), false);
  assert.equal(h.el("model-name").value, "Quadra azul");
  assert.equal(h.doc.activeElement, h.el("model-name"));
  await update(h);
  assert.equal(h.doc.activeElement, h.el("btn-model-update"));
  assert.equal(text(h, "model-message"), "Já existe um modelo com esse nome.");
});

test("factory models have no actions; with none of hers they do not show", async () => {
  const { h } = await open();
  assert.equal(hidden(h, "my-models"), false);
  assert.deepEqual(options(h, "my-model"), ["Quadra azul"]);
  const bare = await open({ models: [model("palco", "Palco", true)] });
  assert.equal(hidden(bare.h, "my-models"), true);
});

test("rename sends only the name; update sends the photo and keeps the name", async () => {
  const { h } = await open();
  await press(h, "btn-model-rename");
  assert.equal(h.el("model-name").value, "Quadra azul");
  h.el("model-name").value = "Quadra verde";
  await submit(h);
  assert.deepEqual(writes(h)[0], {
    path: "/presets/m1/update", method: "POST", body: { nome: "Quadra verde" },
  });
  assert.deepEqual(options(h, "my-model"), ["Quadra verde"]);
  assert.equal(h.doc.activeElement, h.el("btn-model-rename"));
  await update(h);
  assert.equal(h.doc.activeElement, h.el("btn-model-update"), "focus after update");
  assert.equal(writes(h)[1].path, "/presets/m1/update");
  assert.equal(writes(h)[1].body.source_id, "p1");
  assert.equal("nome" in writes(h)[1].body, false);
});

test("remove asks first, says the photos stay, and Cancel removes nothing", async () => {
  const { h } = await open();
  await click(h, "btn-model-remove");
  assert.equal(hidden(h, "group-modal"), false);
  assert.match(text(h, "modal-reach-text"), /Quadra azul.*já ajustadas não mudam/);
  await click(h, "btn-modal-cancel");
  assert.equal(writes(h).length, 0);
  await click(h, "btn-model-remove");
  await click(h, "btn-model-remove");
  await confirm(h);
  await confirm(h);
  assert.deepEqual(writes(h).map((c) => c.path), ["/presets/m1/remove"]);
  assert.equal(hidden(h, "my-models"), true);
  assert.equal(h.doc.activeElement, h.el("btn-model-save"));
});

test("typing the name fires no key of the bench", async () => {
  const { h } = await open();
  await click(h, "btn-model-save");
  const before = h.bodies.length;
  const shown = text(h, "step2-photo-name");
  for (const key of ["x", "v", "ArrowRight", ",", ".", "-", "="]) {
    await keyWith(h, key, { target: { tagName: "INPUT", type: "text" } });
  }
  assert.equal(h.bodies.length, before);
  assert.equal(text(h, "step2-photo-name"), shown);
  assert.equal(hidden(h, "model-form"), false);
});

test("saving a model is followed as something that changes the ensaio", async () => {
  const { h, held } = await open();
  held.write = deferred();
  await update(h);
  assert.equal(text(h, "save-state"), "Salvando…");
  held.write.resolve();
  await settle();
});

test("the section has the fields, with the name labelled and the refusal announced", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const region = html.split("<!-- MODELOS-INICIO -->")[1].split("<!-- MODELOS-FIM -->")[0];
  assert.match(region, /<label for="model-name">/);
  assert.match(region, /id="model-error"[^>]*role="alert"/);
  assert.match(region, /id="model-form" class="[^"]*hidden/);
});
