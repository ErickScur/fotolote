  /* MEUS-MODELOS-BEGIN: her own models, saved from the open photo (F76) */
  const myModels = {
    busy: false,
    form: null,  /* the name being typed: {modelId, photoId, sid, opener} */
    photoId: null,  /* the photo the message on screen is about */
    followed: null,  /* the model of the photo the list last went to */
    back: null,  /* the button that gets the keyboard once the write ends */
  };

  function myModelList() {
    return presets.modelos.filter(function (m) { return m.de_fabrica === false; });
  }

  function myModelSay(message) {
    byId("model-message").textContent = message || "";
  }

  function myModelButtons() {
    const photo = currentPhoto();
    const noPhoto = !photo || !photo.readable;
    byId("btn-model-save").disabled = myModels.busy || noPhoto;
    byId("btn-model-update").disabled = myModels.busy || noPhoto;
    byId("btn-model-rename").disabled = myModels.busy;
    byId("btn-model-remove").disabled = myModels.busy;
    byId("btn-model-ok").disabled = myModels.busy;
  }

  function myModelFill(select, list, first) {
    const kept = select.value;
    select.innerHTML = "";
    (first ? [first] : []).concat(list).forEach(function (model) {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = model.nome;
      select.appendChild(option);
    });
    const there = list.some(function (model) { return model.id === kept; });
    select.value = there ? kept : first ? first.id : (list[0] ? list[0].id : "");
  }

  function myModelRender() {
    const form = myModels.form;
    if (form && form.sid !== state.sessionId) {
      myModelClose(false);
    } else if (form && !form.modelId && form.photoId !== state.selectedPhotoId
        && !myModels.busy) {
      myModelClose(false);
      myModels.photoId = state.selectedPhotoId;
      myModelSay("Você trocou de foto. Nada foi salvo.");
    } else if (myModels.photoId !== state.selectedPhotoId) {
      myModels.photoId = state.selectedPhotoId;
      myModelSay("");
    }
    const mine = myModelList();
    byId("my-models").classList.toggle("hidden", !mine.length);
    myModelFill(byId("my-model"), mine);
    /* The list goes to the model of the photo once; after that her choice stays. */
    const chosen = currentPresetId();
    if (chosen !== myModels.followed) {
      myModels.followed = chosen;
      if (mine.some(function (m) { return m.id === chosen; })) byId("my-model").value = chosen;
    }
    myModelButtons();
  }

  /* Every place that lists models shows the change at once. */
  function myModelAdopt(models) {
    if (!Array.isArray(models)) return;
    presets.modelos = models;
    renderPresetList();
    const all = byId("all-preset");
    if (all.children.length) myModelFill(all, models, { id: "", nome: "Ajustes marcados" });
  }

  /* A grey button cannot take the keyboard: it waits for the write to end. */
  function myModelFocus(button) {
    if (myModels.busy) myModels.back = button;
    else button.focus();
  }

  function myModelClose(focus) {
    const form = myModels.form;
    myModels.form = null;
    byId("model-form").classList.add("hidden");
    byId("model-error").textContent = "";
    if (focus && form) myModelFocus(form.opener);
  }

  function myModelOpen(modelId, opener) {
    if (myModels.busy) return;
    const model = myModelList().find(function (m) { return m.id === modelId; });
    myModels.form = {
      modelId: model ? model.id : null, photoId: state.selectedPhotoId,
      sid: state.sessionId, opener: opener,
    };
    byId("model-name").value = model ? model.nome : "";
    byId("model-error").textContent = "";
    myModelSay("");
    byId("model-form").classList.remove("hidden");
    byId("model-name").focus();
    if (byId("model-name").select) byId("model-name").select();
  }

  const MY_MODEL_UNKEPT = "O último ajuste não foi gravado, então o modelo não foi mudado. "
    + "Confira a foto e tente de novo.";

  /* What the program has saved for that photo, once every change on its way is in: the screen
     may show another photo by then. Null: an adjustment was refused or failed. */
  async function myModelControls(photoId) {
    const dropped = auto.dropped;  /* a conflict reloads the photo with the old adjustment */
    await saveSettle();
    const photo = photosMap()[photoId];
    if (!photo || auto.failed.has(photoId) || auto.dropped !== dropped) return null;
    return Object.assign({ contrast: 0, tint: 0, vibrance: 0 }, photo.controls);
  }

  /* One write at a time. `build` gives what to send, or null to send nothing; `done` and
     `refused` say what happened. */
  async function myModelWrite(suffix, build, done, refused) {
    if (myModels.busy || !state.sessionId) return;
    const sid = state.sessionId;
    myModels.busy = true;
    myModelButtons();
    try {
      const body = await build();
      if (!body || sid !== state.sessionId) return;
      const res = await requestServer(presetUrl(suffix), "POST", body);
      if (sid !== state.sessionId) return;
      myModelAdopt(res.modelos);
      done(res);
    } catch (err) {
      if (sid !== state.sessionId) return;
      /* The answer may be all that was lost: the list is read again. */
      if (err.saved || !err.status) {
        try {
          myModelAdopt((await requestServer(presetUrl(), "GET")).modelos);
        } catch (_e) {
          /* the words of the first failure stay */
        }
      }
      refused(err.message);
    } finally {
      myModels.busy = false;
      myModelButtons();
      const back = myModels.back;
      myModels.back = null;
      if (back) back.focus();
    }
  }

  function myModelSubmit() {
    const form = myModels.form;
    if (!form || myModels.busy) return;
    if (!form.modelId && form.photoId !== state.selectedPhotoId) {
      myModelRender();
      return;
    }
    const nome = byId("model-name").value;
    const suffix = form.modelId ? "/" + encodeURIComponent(form.modelId) + "/update" : "";
    const still = function () { return myModels.form === form; };
    byId("model-error").textContent = "";
    myModelSay("");
    function refused(message) {
      if (!still()) {
        myModelSay(message);
        return;
      }
      byId("model-error").textContent = message;
      byId("model-name").focus();
    }
    myModelWrite(suffix, async function () {
      if (form.modelId) return { nome: nome };
      const controls = await myModelControls(form.photoId);
      if (!still()) return null;  /* Esc or Cancelar while it waited */
      if (!controls) {
        refused(MY_MODEL_UNKEPT);
        return null;
      }
      return { nome: nome, source_id: form.photoId, controles: controls };
    }, function (res) {
      if (still()) myModelClose(true);
      myModelSay("Modelo “" + res.modelo.nome + "” salvo.");
    }, refused);
  }

  function myModelSelected() {
    const modelId = byId("my-model").value;
    return myModelList().find(function (m) { return m.id === modelId; }) || null;
  }

  /* Neither change can be undone: both are asked first. */
  function myModelAsk(title, text, label, action) {
    myModelClose(false);
    myModelSay("");
    openConfirmModal(title, text, action, label);
  }

  function myModelUpdate() {
    const model = myModelSelected();
    const photoId = state.selectedPhotoId;
    if (!model || !photoId || myModels.busy) return;
    myModelAsk(
      "Atualizar o modelo?",
      "O modelo “" + model.nome + "” passa a ter o ajuste desta foto. "
        + "As fotos já ajustadas não mudam.",
      "Atualizar",
      function () {
        return myModelWrite("/" + encodeURIComponent(model.id) + "/update", async function () {
          const controls = await myModelControls(photoId);
          if (!controls) {
            myModelSay(MY_MODEL_UNKEPT);
            return null;
          }
          return { source_id: photoId, controles: controls };
        }, function (res) {
          myModelSay("Modelo “" + res.modelo.nome + "” atualizado com esta foto.");
        }, myModelSay);
      }
    );
  }

  function myModelRemove() {
    const model = myModelSelected();
    if (!model || myModels.busy) return;
    const inAll = byId("all-preset").value === model.id
      ? " Ele está escolhido em “Aplicar a todas”: a escolha passa para “Ajustes marcados”."
      : "";
    myModelAsk(
      "Apagar o modelo?",
      "O modelo “" + model.nome + "” vai ser apagado. As fotos já ajustadas não mudam." + inAll,
      "Apagar",
      function () {
        return myModelWrite("/" + encodeURIComponent(model.id) + "/remove",
          async function () { return {}; },
          function () {
            myModelSay("Modelo “" + model.nome + "” apagado.");
            byId("btn-model-save").disabled = false;
            myModelFocus(byId("btn-model-save"));
          }, myModelSay);
      }
    );
  }

  byId("btn-model-save").addEventListener("click", function () {
    myModelOpen(null, byId("btn-model-save"));
  });
  byId("btn-model-rename").addEventListener("click", function () {
    myModelOpen(byId("my-model").value, byId("btn-model-rename"));
  });
  byId("btn-model-update").addEventListener("click", myModelUpdate);
  byId("btn-model-remove").addEventListener("click", myModelRemove);
  byId("btn-model-cancel").addEventListener("click", function () { myModelClose(true); });
  byId("my-model").addEventListener("change", function () { myModelSay(""); });
  byId("model-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    myModelSubmit();
  });
  byId("model-form").addEventListener("keydown", function (ev) {  /* from any of its fields */
    if (ev.key === "Escape") {
      ev.preventDefault();
      myModelClose(true);
    } else if (ev.key === "Enter" && ev.repeat) {
      ev.preventDefault();  /* a key held down sends the form once */
    }
  });
  /* A held Enter that just saved must not open the form again. */
  byId("btn-model-save").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && ev.repeat) ev.preventDefault();
  });
  /* MEUS-MODELOS-END */
