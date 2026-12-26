  // F29-BEGIN: explicit keyboard reachable reset for relative temperature.
  byId("btn-temperature-zero").addEventListener("click", function () {
    const input = byId("ctrl-temperature");
    if (input.value === "0") return;
    input.value = "0";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  // F29-END

  [
    ["ctrl-exposure", "out-exposure", true],
    ["ctrl-highlights", "out-highlights", false],
    ["ctrl-shadows", "out-shadows", false],
    ["ctrl-whites", "out-whites", false],
    ["ctrl-blacks", "out-blacks", false],
    ["ctrl-temperature", "out-temperature", false],
    ["ctrl-contrast", "out-contrast", false],
    ["ctrl-tint", "out-tint", false],
    ["ctrl-vibrance", "out-vibrance", false],
  ].forEach(function (row) {
    const input = byId(row[0]);
    const out = byId(row[1]);
    const isFloat = row[2];
    const saveKey = AUTOSAVE_KEYS[row[0]];
    function changed() {
      const val = parseFloat(input.value) || 0;
      out.textContent = isFloat ? ((val >= 0 ? "+" : "") + val.toFixed(2))
        : String(Math.round(val)) + (row[0] === "ctrl-temperature" ? " relativo" : "");
      autosaveTouch(saveKey);
      scheduleDraftPreview();
    }
    input.addEventListener("input", changed);
    /* A key held repeats "change" at every step: the full picture waits for it to come up. */
    let keyHeld = false;
    input.addEventListener("keydown", function (ev) {
      if (/^(Arrow|Page|Home|End)/.test(ev.key || "")) keyHeld = true;
    });
    /* Letting go of the control saves it on this photo, by itself. */
    input.addEventListener("change", function () { if (!keyHeld) draftRelease(); });
    input.addEventListener("change", function () { autosaveCommit(saveKey); });
    ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {  /* F33 */
      input.addEventListener(name, function () {
        keyHeld = false;
        draftRelease();
        autosaveRelease(saveKey);
      });
    });
    /* Double click on the name brings only this control back to zero. */
    byId(row[0].replace("ctrl-", "lbl-")).addEventListener("dblclick", function (ev) {
      ev.preventDefault();
      if (input.disabled) return;
      input.value = "0";
      changed();
      draftRelease();
      autosaveCommit(saveKey);
    });
  });

  byId("btn-bw-toggle").addEventListener("click", function () {
    state.bw = !state.bw;
    const btn = byId("btn-bw-toggle");
    btn.setAttribute("aria-pressed", state.bw ? "true" : "false");
    btn.textContent = state.bw ? "Preto e Branco: Ligado" : "Preto e Branco: Desligado";
    vibranceSync();
    scheduleDraftPreview();
    draftRelease();
    autosaveCommit("bw");
  });

  byId("btn-reset-controls").addEventListener("click", function () {
    populateSliders({
      exposure_ev: 0,
      highlights: 0,
      shadows: 0,
      whites: 0,
      blacks: 0,
      temperature: 0,
      contrast: 0,
      tint: 0,
      vibrance: 0,
      bw: false,
    });
    scheduleDraftPreview();
    draftRelease();
    autosaveCommit(AUTOSAVE_ALL);
  });

  /* CONTA-GOTAS-BEGIN: the next click on the photo proposes Temperatura and Matiz from a white,
     or Exposição from a face. One click mode, two targets, never both on. The server only reads;
     what it answers goes the ordinary way of an adjustment, one Undo step. The listeners come
     before the ones of the zoom: a click taken here does not zoom, a drag still moves the
     photo. */
  const WHITE_ASK = "Clique em algo branco na foto. Esc cancela.";
  const WHITE_ADJUSTED = "Com corte ou giro, clique na foto com os ajustes. Esc cancela.";
  const WHITE_LIMITED = "Esse branco pede mais do que os controles alcançam: Temperatura e "
    + "Matiz ficaram no limite.";
  const FACE_SAME = "A luz deste rosto já chegou onde o clique alcança. "
    + "Se quiser mais, use a Exposição.";
  const FACE_LIMITED = "A Exposição subiu até o limite. Se o rosto ainda estiver escuro, "
    + "complete na Exposição.";
  /* From the answer: the controls to save (none: nothing changes) and what she reads. The white
     ones are saved as the controls show them, Exposição as the program gave it, finer than the
     0,05 steps of its control. */
  const PICKS = {
    white: {
      button: "btn-white-point", route: "white-point", key: "conta-gotas",
      ask: WHITE_ASK, name: "pelo branco",
      controls: function (res) { return { temperature: res.temperature, tint: res.tint }; },
      saved: function () { return autosaveScreen(["temperature", "tint"]); },
      said: function (res) { return res.limitado ? WHITE_LIMITED : ""; },
    },
    face: {
      button: "btn-face-light", route: "face-light", key: "rosto",
      ask: "Clique no rosto na foto. Esc cancela.", name: "pelo rosto",
      controls: function (res) { return res.mudou ? { exposure_ev: res.exposure_ev } : null; },
      saved: function (controls) { return controls; },
      said: function (res) {
        return !res.mudou ? FACE_SAME : res.limitado ? FACE_LIMITED : "";
      },
    },
  };
  const white = { on: false, busy: false, seq: 0, photoId: null, said: "", pick: PICKS.white };

  function whiteSay(words) {
    white.said = words;
    showBanner(words, "white");
  }

  function whiteShow() {
    Object.values(PICKS).forEach(function (pick) {
      const lit = (white.on || white.busy) && white.pick === pick;
      byId(pick.button).setAttribute("aria-pressed", lit ? "true" : "false");
    });
    document.querySelectorAll(".pan-viewport").forEach(function (vp) {
      vp.classList.toggle("picking-white", white.on);
    });
  }

  /* Gives up: the click not made yet, or the answer not come yet. */
  function whiteCancel() {
    if (!white.on && !white.busy) return;
    white.on = false;
    white.busy = false;
    white.seq += 1;
    if (byId("status-banner").textContent === white.said) showBanner("");
    whiteShow();
  }

  function whiteToggle(pick) {
    if (white.on || white.busy) {
      const same = white.pick === pick;
      whiteCancel();
      if (same) return;
    }
    const photo = currentPhoto();
    if (!photo || !photo.readable || !nudgeAllowed() || ovGridActive()) return;
    if (sum.on) {
      showBanner("Aplique ou cancele a soma antes de acertar " + pick.name + ".");
      return;
    }
    white.on = true;
    white.pick = pick;
    white.photoId = photo.id;
    whiteShow();
    whiteSay(pick.ask);
  }

  /* A click on one side: where it fell on the photo as it shows, whatever the zoom. */
  function whiteClick(pane, clientX, clientY) {
    const photo = currentPhoto();
    if (!photo || photo.id !== white.photoId || state.currentStep !== 2) {
      whiteCancel();
      return;
    }
    if (pane === "before" && photo.geometria) {
      whiteSay(WHITE_ADJUSTED);
      return;
    }
    const rect = viewerImageRect(pane);
    if (!rect || slotPhoto[pane] !== photo.id) return;  /* her photo is not there yet */
    const box = viewerPort(pane).getBoundingClientRect();
    const x = (clientX - box.left - rect.left) / rect.width;
    const y = (clientY - box.top - rect.top) / rect.height;
    if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
    whiteAsk(photo.id, x, y);
  }

  async function whiteAsk(photoId, x, y) {
    const sid = state.sessionId;
    const seq = ++white.seq;
    const pick = white.pick;
    white.on = false;
    white.busy = true;
    whiteShow();
    if (byId("status-banner").textContent === white.said) showBanner("");
    const writes = whiteWrites();
    let revision = null;  /* of the photo as the server is asked about it */
    const late = function () {
      const photo = photosMap()[photoId];
      return seq !== white.seq || sid !== state.sessionId || photoId !== state.selectedPhotoId
        || crop.open || whiteWrites() !== writes || (saveUi.pending > 0 && !auto.flying)
        || !photo || (revision !== null && photo.recipe_revision_id !== revision);
    };
    try {
      /* The server reads the photo as it is saved. */
      autosaveFlush();
      await autosaveIdle();
      if (late()) return;
      const hold = autosaveHoldMessage(photoId);
      if (hold) {
        showBanner(hold);
        return;
      }
      revision = photosMap()[photoId].recipe_revision_id;
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(sid)
        + "/photos/" + encodeURIComponent(photoId) + "/" + pick.route,
        "POST",
        { x: x, y: y }
      );
      if (late()) return;
      white.busy = false;  /* what follows is its own adjustment */
      const controls = pick.controls(res);
      if (controls) {
        populateSliders(Object.assign(readSliders(), controls));
        scheduleDraftPreview();
        draftRelease();
        autosaveEnqueue(photoId, autosaveMerge(
          autosaveTakeFailed(photoId), pick.saved(controls)
        ), pick.key);
      }
      if (pick.said(res)) showBanner(pick.said(res));
    } catch (err) {
      if (!late()) showBanner(err.message);
    } finally {
      if (seq === white.seq) {
        white.busy = false;
        whiteShow();
      }
    }
  }

  /* She adjusted the photo while it was asking: what she did wins. */
  function whiteDrop() {
    if (white.busy) whiteCancel();
  }

  /* Saves of the program other than the automatic ones: Undo, a model, turn or crop. */
  function whiteWrites() {
    return saveUi.done - auto.kept;
  }

  /* Esc gives up. True when dealt with here. */
  function whiteKey(ev) {
    if (ev.key !== "Escape" || (!white.on && !white.busy)) return false;
    ev.preventDefault();
    whiteCancel();
    return true;
  }

  Object.values(PICKS).forEach(function (pick) {
    byId(pick.button).addEventListener("click", function () { whiteToggle(pick); });
  });
  ["btn-crop-open", "btn-crop-open-bar", "btn-detail-view", "btn-bench-grid"].forEach(
    function (id) { byId(id).addEventListener("click", whiteCancel); }
  );
  document.querySelectorAll(".pan-viewport").forEach(function (vp) {
    const pane = vp.getAttribute("data-pane");
    if (pane === "review") return;
    vp.addEventListener("pointerup", function (ev) {
      const d = viewer.drag;
      if (!white.on || !d || d.moved || d.pane !== pane) return;
      d.moved = true;  /* taken: the zoom does not see a click */
      whiteClick(pane, ev.clientX, ev.clientY);
    }, true);
  });
  /* CONTA-GOTAS-END */

  byId("btn-apply-single").addEventListener("click", async function () {
    whiteDrop();  /* CONTA-GOTAS: it may write nothing, and still is a newer wish */
    /* The photo she clicked on, whatever she opens while its saves finish. */
    const askedId = state.selectedPhotoId;
    const sid = state.sessionId;
    autosaveFlush();
    await autosaveIdle();
    if (sid !== state.sessionId || askedId !== state.selectedPhotoId) return;
    const photo = currentPhoto();
    if (!photo || !state.sessionId) {
      return;
    }
    if ((auto.failed.get(photo.id) || {}).detail) {  /* DETALHE: it is not on this photo yet */
      showBanner("O último ajuste de Detalhe da foto " + photo.filename + " ainda não foi "
        + "guardado. Mexa de novo em um controle dela para o programa tentar outra vez.");
      return;
    }
    if (photo.is_exception && autosaveMatches(photo)) {
      /* F25: already saved on this photo alone: writing again would only add an Undo step. */
      showBanner("Os ajustes desta foto já estão guardados só nela. Aplicar ao grupo não muda esta foto.");
      return;
    }
    try {
      const updated = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/photos/" + encodeURIComponent(photo.id) + "/controls",
        "POST",
        { controls: readSliders() }
      );
      ingestSessionState(updated);
      showBanner("Ajuste guardado só nesta foto.");
    } catch (err) {
      showBanner(err.message);
    }
  });

  /* F36-BEGIN: one server request covers the entire persisted session */
  let allCancelled = false;
  function renderAllLabel() {
    const count = state.data && state.data.photos ? state.data.photos.length : 0;
    const scope = state.data && state.data.summary && state.data.summary.source_scope;
    byId("all-label").textContent = scope && scope.modo === "arquivos"
      ? (count === 1 ? "A foto aberta" : "Todas as " + count + " fotos abertas")
      : "Aplicar a todas (" + count + ")";
  }

  byId("all-options").addEventListener("toggle", async function () {
    if (!byId("all-options").open) return;
    const photo = currentPhoto();
    renderAllLabel();
    const values = Object.assign({}, readSliders());
    if (photo && photo.controls) {
      values.denoise = photo.controls.denoise || 0;
      values.sharpen = photo.controls.sharpen || 0;
    }
    const names = { exposure_ev: "Exposição", shadows: "Sombras", highlights: "Realces",
      whites: "Brancos", blacks: "Pretos", temperature: "Calor", bw: "Preto e branco",
      contrast: "Contraste", tint: "Matiz", vibrance: "Vibração",
      denoise: "Redução de ruído (automática)", sharpen: "Nitidez (automática)" };
    /* The number and the sign the control shows (Realces runs the other way). */
    const ALL_AS_CONTROL = {
      highlights: -100, shadows: 100, whites: 100, blacks: 100, temperature: 100,
      contrast: 100, tint: 100, vibrance: 100,
    };
    const fields = byId("all-fields");
    fields.textContent = "";
    Object.keys(values).forEach(function (key) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox"; input.dataset.field = key;
      /* F56: these three go even at zero, or the other photos would keep their own. */
      input.checked = Boolean(values[key]) || ["contrast", "tint", "vibrance"].includes(key);
      input.dataset.value = JSON.stringify(values[key]);
      const formatted = key === "bw" ? (values[key] ? "Ligado" : "Desligado")
        : key === "exposure_ev" ? formatExposure(values[key])
        : ALL_AS_CONTROL[key] ? String(Math.round(Number(values[key]) * ALL_AS_CONTROL[key]))
        : Math.round(Number(values[key]) * 100) + "%";
      label.appendChild(input);
      label.appendChild(document.createTextNode(names[key] + ": " + formatted));
      fields.appendChild(label);
      if (key === "sharpen" || key === "denoise") allLegacy[key] = label;  /* DETALHE */
    });
    detailAllLines();  /* DETALHE */
    try {
      const models = await requestServer(presetUrl(), "GET");
      const select = byId("all-preset");
      select.textContent = "";
      const empty = document.createElement("option"); empty.value = "";
      empty.textContent = "Ajustes marcados"; select.appendChild(empty);
      (models.modelos || []).forEach(function (model) {
        const option = document.createElement("option"); option.value = model.id;
        option.textContent = model.nome; select.appendChild(option);
      });
    } catch (err) { showBanner(err.message); }
  });
  byId("btn-all-cancel").addEventListener("click", function () {
    allCancelled = true;
    byId("all-options").open = false;
    closeGroupModal();
  });
  byId("btn-all-preview").addEventListener("click", async function () {
    if (!currentPhoto() || applyUi.busy) return;
    allCancelled = false; applyUi.busy = true;
    byId("all-status").textContent = "Calculando todas as fotos… Você pode cancelar.";
    autosaveFlush();
    let work = null;
    let failed = false;
    ovForgetStopped();
    try {
      await autosaveIdle();
      if (allCancelled) return;
      const current = Object.assign({}, readSliders(), currentPhoto().controls || {});
      Object.assign(current, readSliders());
      const controls = {};
      byId("all-fields").querySelectorAll("input").forEach(function (input) {
        const field = input.dataset.field;
        if (input.checked && !detailCovers(field)) controls[field] = current[field];  /* DETALHE */
      });
      detailAdd(controls, state.detail);  /* DETALHE */
      /* DETALHE: the words of the question and what is sent come from this same moment. */
      const words = detailTakeWords("\n");
      const marked = detailTaken().length > 0;
      const body = { controls: controls, reference_source_id: currentPhoto().id,
        modo: Object.prototype.hasOwnProperty.call(controls, "exposure_ev") ? applyUi.mode : "copiar",
        incluir_excecoes: byId("all-exceptions").checked,
        incluir_fora: byId("all-outside").checked,
        preset_id: byId("all-preset").value || null,
        intensidade: Number(byId("all-intensity").value) };
      work = workStart("Conferindo o que vai mudar");
      const reach = await requestServer(ovBase() + "/all/preview-apply", "POST", body);
      workEnd(work);
      if (allCancelled) return;
      if (reach.parado) {
        ovShowResult(reach.texto, true);
        return;
      }
      const examples = byId("all-examples");
      examples.textContent = "";
      for (const example of (reach.exemplos || [])) {
        if (allCancelled) return;
        /* An example that does not open is left out: the question is asked all the same. */
        const blob = await requestDraftBlob(example.source_id, example.controles)
          .catch(function () { return null; });
        if (!blob || blob === DRAFT_REPLACED) continue;
        const figure = document.createElement("figure");
        const image = document.createElement("img");
        const url = URL.createObjectURL(blob);
        image.onload = function () { URL.revokeObjectURL(url); };
        image.src = url; image.alt = examples.children.length ? "Exemplo de outra luz" : "Exemplo típico";
        image.style.maxWidth = "160px"; image.style.maxHeight = "120px";
        const caption = document.createElement("figcaption"); caption.textContent = image.alt;
        figure.appendChild(image); figure.appendChild(caption); examples.appendChild(figure);
      }
      if (allCancelled) return;
      const text = "Ilegíveis: " + reach.ignoradas + "; deixadas de fora: " + reach.fora
        + "; ajustes próprios preservados: " + reach.excecoes_preservadas
        + "; sem mudança: " + reach.sem_mudanca + "; a alterar: " + reach.vao_mudar
        + ".\nAs versões já gravadas podem ficar desatualizadas. Use Desfazer para voltar.";
      const extra = !body.preset_id ? words : marked
        ? "\nCom um modelo escolhido, as caixas Levar também não valem." : "";
      openConfirmModal(byId("all-label").textContent, text + extra, async function () {
        if (allCancelled) return;
        let result;
        const applying = workStart("Ajustando todas as fotos");
        try {
          result = await requestServer(ovBase() + "/all/apply", "POST", { plano: reach.plano });
        } catch (err) {
          showBanner("A sessão pode ter mudado. Gere uma nova prévia. " + err.message);
          workEnd(applying);
          workResume();
          return;
        }
        workEnd(applying);
        if (result.parado) {
          ovShowResult(result.texto, true);
          if (result.state) ingestSessionState(result.state);
          return;
        }
        ingestSessionState(result.state);
        renderAll();
        byId("all-options").open = false;
        byId("all-label").focus();  /* what held the keyboard closed with the section */
        showBanner(result.texto + " As versões já gravadas podem estar desatualizadas.");
      });
    } catch (err) {
      failed = true;
      showBanner(err.message);
    } finally {
      if (work !== null) workEnd(work);
      if (failed) workResume();
      applyUi.busy = false;
      byId("all-status").textContent = "";
    }
  });
  /* F36-END */

  /* F21-UI-BEGIN: aplicar ao grupo, ajustando cada foto pela referência */
  setApplyMode("adaptar");
  const APPLY_BUTTON_TEXT = "Aplicar a este grupo";

  function setApplyMode(mode) {
    applyUi.mode = mode === "copiar" ? "copiar" : "adaptar";
    byId("apply-mode-adaptar").checked = applyUi.mode === "adaptar";
    byId("apply-mode-copiar").checked = applyUi.mode === "copiar";
  }

  function hideApplyLimitLink() {
  }

  function formatExposure(value) {
    const n = Number(value) || 0;
    return (n < 0 ? "-" : "+") + Math.abs(n).toFixed(2).replace(".", ",");
  }

  function renderAdaptLine(photo) {
    const line = byId("adapt-line");
    const info = photo && photo.adaptacao ? photo.adaptacao : null;
    if (!info) {
      line.textContent = "";
      line.classList.add("hidden");
      return;
    }
    const text = "Esta foto foi ajustada pela referência (exposição "
      + formatExposure(info.exposicao) + ").";
    line.textContent = text;
    line.classList.remove("hidden");
  }

  function adaptDialogText(reach, photo) {
    const parts = [reach.texto || ""];
    const extra = [applySourceText(photo)];
    if (reach.medida === "centro" || reach.medida === "mista") {
      extra.push(
        "Sem detecção de rosto, o programa mede a luz pelo centro da foto. "
        + "Confira as fotos em que o assunto está no canto."
      );
    }
    if (reach.preserved_exceptions > 0) {
      extra.push(preservedText(reach.preserved_exceptions));
    }
    return parts.concat(extra).filter(Boolean).join("\n\n");
  }

  function preservedText(count) {
    return count === 1
      ? "1 foto que você ajustou à mão fica como está."
      : formatCount(count) + " fotos que você ajustou à mão ficam como estão.";
  }

  function applySourceText(photo) {
    return photo ? "Os ajustes vêm da foto " + photo.filename + "." : "";
  }

  byId("apply-mode-adaptar").addEventListener("change", function () {
    if (byId("apply-mode-adaptar").checked) applyUi.mode = "adaptar";
  });
  byId("apply-mode-copiar").addEventListener("change", function () {
    if (byId("apply-mode-copiar").checked) applyUi.mode = "copiar";
  });

  byId("btn-apply-group").addEventListener("click", async function () {
    const grp = currentGroup();
    if (!grp || !state.sessionId || applyUi.busy) {
      return;
    }
    const photo = currentPhoto();
    const body = {
      controls: detailAdd(readSliders(), state.detail),  /* DETALHE: only what is marked */
      modo: applyUi.mode,
      reference_source_id: photo ? photo.id : undefined,
    };
    /* DETALHE: said from the same moment as the body, whatever she touches while it counts. */
    const words = detailTakeWords(body.modo === "adaptar" ? "\n\n" : " ");
    const button = byId("btn-apply-group");
    autosaveFlush();
    applyUi.busy = true;
    button.disabled = true;
    button.textContent = "Calculando…";
    hideApplyLimitLink();
    ovForgetStopped();
    const work = body.modo === "adaptar" ? workStart("Conferindo o que vai mudar") : null;
    let failed = false;
    try {
      const reach = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/groups/" + encodeURIComponent(grp.id) + "/preview-apply",
        "POST",
        body
      );
      if (work !== null) workEnd(work);
      if (reach.parado) {
        ovShowResult(reach.texto, true);
      } else if (body.modo === "adaptar") {
        openConfirmModal(
          "Ajustar o grupo pela referência",
          adaptDialogText(reach, photo) + words,
          function () { return applyManualToGroup(grp.id, body); }
        );
      } else {
        let text = "Estes ajustes serão aplicados em " + reach.will_update
          + (Number(reach.total_in_group) === 1
            ? " foto deste grupo."
            : " das " + reach.total_in_group + " fotos deste grupo.");
        if (reach.preserved_exceptions > 0) {
          text += " " + preservedText(reach.preserved_exceptions);
        }
        text += " " + applySourceText(photo) + words;
        openConfirmModal(
          "Confirmar aplicação no grupo",
          text,
          function () { return applyManualToGroup(grp.id, body); }
        );
      }
    } catch (err) {
      failed = true;
      showBanner(err.message);
    } finally {
      if (work !== null) workEnd(work);
      if (failed) workResume();
      applyUi.busy = false;
      button.disabled = false;
      button.textContent = APPLY_BUTTON_TEXT;
      if (byId("status-banner").textContent === NAV_WAIT) showBanner("");
    }
  });
  /* F21-UI-END */

  byId("btn-modal-cancel").addEventListener("click", function () {
    closeGroupModal();
  });

  byId("btn-modal-confirm").addEventListener("click", async function () {
    const action = modalAction;
    const opener = focusUi.modalOpener;
    closeGroupModal();
    if (action) {
      await action();
    }
    focusAfter(opener);
  });

  async function applyManualToGroup(groupId, body) {
    if (!groupId || !state.sessionId) {
      return;
    }
    const work = body.modo === "adaptar" ? workStart("Ajustando o grupo") : null;
    let failed = false;
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/groups/" + encodeURIComponent(groupId) + "/apply",
        "POST",
        body
      );
      if (res && res.parado) {
        ovShowResult(res.texto, true);
        if (res.state) ingestSessionState(res.state);
        return;
      }
      ingestSessionState(res && res.state ? res.state : res);
      if (body.modo === "adaptar") {
        showBanner(ovMovedText(res, res.texto || "Fotos ajustadas pela referência."));
      } else {
        showBanner("Ajustes aplicados ao grupo, preservando os ajustes individuais.");
      }
    } catch (err) {
      failed = true;
      showBanner(err.message);
    } finally {
      if (work !== null) workEnd(work);
      if (failed) workResume();
    }
  }


  /* PRESETS-SIMPLE-BEGIN: modelos prontos, uma escolha por foto (F26) */
  let modalAction = null;
  const presets = {
    sessionId: null,
    modelos: [],
    sugestoes: {},
    loading: false,
    busy: false,
    last: null,
    removing: false,
  };

  function closeGroupModal() {
    modalAction = null;
    libModalReset();  /* F33 */
    byId("modal-option-row").classList.add("hidden");
    byId("group-modal").classList.add("hidden");
    byId("modal-title").textContent = "Confirmar aplicação no grupo";
    modalFocusOut();
  }

  function openConfirmModal(title, text, action, confirmLabel) {
    if (!byId("all-options").open) byId("all-examples").textContent = "";
    modalAction = action;
    byId("btn-modal-confirm").textContent = confirmLabel || "Confirmar aplicação";
    byId("modal-title").textContent = title;
    byId("modal-reach-text").textContent = text;
    byId("group-modal").classList.remove("hidden");
    modalFocusIn();
  }

  function presetUrl(suffix) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + "/presets" + (suffix || "");
  }

  function setPresetsStatus(message) {
    byId("presets-status").textContent = message || "";
  }

  /* The model of the open photo, never the one of the photo seen before. */
  function currentPresetId() {
    const photo = currentPhoto();
    return (photo && photo.modelo) || null;
  }

  function presetName(id) {
    const found = presets.modelos.find(function (m) { return m.id === id; });
    return found ? found.nome : "";
  }

  function makePresetRow(key, label, checked, suggested) {
    const row = document.createElement("button");
    row.type = "button";
    row.setAttribute("type", "button");
    row.id = "preset-pick-" + key;
    row.classList.add("preset-row");
    row.setAttribute("role", "radio");
    row.setAttribute("aria-checked", checked ? "true" : "false");
    if (checked) row.classList.add("selected");
    const name = document.createElement("span");
    name.classList.add("preset-name");
    name.textContent = label;
    row.appendChild(name);
    if (suggested) {
      const tag = document.createElement("span");
      tag.classList.add("preset-suggested");
      tag.id = "preset-suggested-" + key;
      tag.textContent = "Sugerido";
      row.appendChild(tag);
    }
    row.addEventListener("click", function () { choosePreset(key === "none" ? null : key); });
    return row;
  }

  function renderPresetList() {
    const list = byId("presets-list");
    list.innerHTML = "";
    const chosen = currentPresetId();
    const grp = currentGroup();
    const suggestedId = grp ? (presets.sugestoes[grp.id] || null) : null;
    list.appendChild(makePresetRow("none", "Nenhum (tirar o modelo)", !chosen, false));
    presets.modelos.forEach(function (m) {
      list.appendChild(makePresetRow(m.id, m.nome, m.id === chosen, m.id === suggestedId));
    });
    const name = chosen ? presetName(chosen) : "";
    const photo = currentPhoto();
    const before = presets.last;
    const dropped = Boolean(photo && before && before.id === photo.id && before.modelo
      && !chosen && !presets.removing);
    presets.last = photo ? { id: photo.id, modelo: chosen } : null;
    setPresetsStatus(name ? "Modelo desta foto: " + name + "."
      : dropped ? "Você ajustou esta foto depois do modelo; os ajustes ficaram." : "");
    myModelRender();  /* F76: her own models follow the list (70) */
  }

  async function choosePreset(id) {
    const photo = currentPhoto();
    if (!photo || !photo.readable || !state.sessionId || presets.busy) return;
    const chosen = currentPresetId();
    if (id === chosen && id !== null) id = null;  /* second click on the marked one */
    if (id === null && chosen === null) return;
    presets.busy = true;
    presets.removing = id === null;
    presetsWorking(true);  /* TELA-RAPIDA */
    try {
      const res = id === null
        ? await requestServer(presetUrl("/retirar"), "POST", { source_id: photo.id })
        : await requestServer(
          presetUrl("/" + encodeURIComponent(id) + "/photo"), "POST", { source_id: photo.id }
        );
      presetsWorking(false);
      ingestSessionState(res.state);
      renderPresetList();
    } catch (err) {
      presetsWorking(false);
      renderPresetList();
      setPresetsStatus(err.message);
    } finally {
      presets.busy = false;
      presets.removing = false;
    }
  }

  /* TELA-RAPIDA-BEGIN: while a model is applied the list says so and cannot be clicked. */
  function presetsWorking(on) {
    const list = byId("presets-list");
    list.setAttribute("aria-busy", on ? "true" : "false");
    list.classList.toggle("presets-busy", on);
    Array.prototype.forEach.call(list.children || [], function (row) { row.disabled = on; });
    if (on) setPresetsStatus("Aplicando o modelo…");
  }
  /* TELA-RAPIDA-END */

  async function loadPresets() {
    if (!state.sessionId || presets.loading) return;
    presets.loading = true;
    try {
      const res = await requestServer(presetUrl(), "GET");
      presets.sessionId = state.sessionId;
      presets.sugestoes = res.sugestoes || {};
      presets.modelos = Array.isArray(res.modelos) ? res.modelos : [];
      renderPresetList();
    } catch (err) {
      setPresetsStatus(err.message);
    } finally {
      presets.loading = false;
    }
  }

  function presetsAfterRender() {
    if (!byId("presets-panel").open) return;
    if (presets.sessionId !== state.sessionId) {
      loadPresets();
      return;
    }
    renderPresetList();
  }

  byId("presets-panel").addEventListener("toggle", function () {
    if (!byId("presets-panel").open) return;
    if (presets.sessionId !== state.sessionId) loadPresets();
    else renderPresetList();
  });
  /* PRESETS-SIMPLE-END */

