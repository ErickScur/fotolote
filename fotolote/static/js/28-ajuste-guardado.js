  /* AUTOSAVE-UI-BEGIN: o ajuste da foto é guardado sozinho, um passo de Desfazer por controle (F25) */
  const AUTOSAVE_WORDS = {
    idle: "Cada ajuste desta foto fica guardado sozinho.",
    saving: "Guardando…",
    saved: "Ajustes guardados",
    failed: "O programa não conseguiu guardar o último ajuste desta foto.",
  };
  const AUTOSAVE_RETRY = "Ele continua na tela: o programa tenta de novo quando você mexer em um "
    + "controle.";
  const AUTOSAVE_RETRY_ALL = "O programa tenta de novo sozinho quando você mexer em um controle "
    + "ou trocar de foto.";
  const AUTOSAVE_HOLD = "O último ajuste desta foto não foi guardado. Mexa de novo em um controle "
    + "para o programa tentar outra vez, antes de seguir.";
  const AUTOSAVE_KEYS = {
    "ctrl-exposure": "exposure_ev",
    "ctrl-highlights": "highlights",
    "ctrl-shadows": "shadows",
    "ctrl-whites": "whites",
    "ctrl-blacks": "blacks",
    "ctrl-temperature": "temperature",
    "ctrl-contrast": "contrast",
    "ctrl-tint": "tint",
    "ctrl-vibrance": "vibrance",
  };
  const AUTOSAVE_ALL = "zerar";
  const AUTOSAVE_SEVERAL = "varios";
  const DRAFT_WAIT_MS = 3000;
  const auto = {
    tail: Promise.resolve(), pending: 0, touched: null, epoch: 0, phase: "idle",
    failed: new Map(), why: "", waiting: [], flying: null, banner: "", dropped: 0,
    kept: 0,  /* automatic saves the program took */
    refused: new Set(),  /* refused for the photo itself: trying again changes nothing */
  };
  let draftLoading = 0;
  let draftWaiters = [];

  function draftSettled() {
    if (draftLoading || draftDebounceTimer) return;
    const waiting = draftWaiters;
    draftWaiters = [];
    waiting.forEach(function (done) { done(); });
  }

  /* Resolves when the picture on screen has caught up with the controls, or gave up. */
  function draftIdle() {
    if (!draftDebounceTimer && !draftLoading) return Promise.resolve();
    return new Promise(function (resolve) {
      draftWaiters.push(resolve);
      const giveUp = setTimeout(resolve, DRAFT_WAIT_MS);
      if (giveUp && typeof giveUp.unref === "function") giveUp.unref();
    });
  }

  /* How many photos have an adjustment the program could not keep yet, in words. */
  function autosavePendingWords() {
    const count = auto.failed.size;
    const again = Array.from(auto.failed.keys()).some(function (id) {
      return !auto.refused.has(id);
    });
    if (count === 1 && auto.failed.has(state.selectedPhotoId)) {
      return [AUTOSAVE_WORDS.failed, auto.why, again ? AUTOSAVE_RETRY : ""]
        .filter(Boolean).join(" ");
    }
    const said = count === 1
      ? "1 foto está com ajuste ainda não guardado."
      : formatCount(count) + " fotos estão com ajuste ainda não guardado.";
    return [said, auto.why, again ? AUTOSAVE_RETRY_ALL : ""].filter(Boolean).join(" ");
  }

  /* Never "guardados" while any photo still has an adjustment waiting to be saved. */
  function renderAutosaveStatus() {
    const line = byId("autosave-status");
    const failed = auto.failed.size > 0 || auto.phase === "failed";
    let words = AUTOSAVE_WORDS[auto.phase] || "";
    if (auto.failed.size && auto.phase !== "saving") {
      words = autosavePendingWords();
    } else if (auto.phase === "failed") {
      words = [words, auto.why].filter(Boolean).join(" ");
    }
    /* F33: "guardados" never shows while another change is not saved */
    const hush = auto.phase === "saved" && !auto.failed.size && saveUi.failed.length > 0;
    line.textContent = hush ? "" : words;
    line.classList.toggle("autosave-failed", failed && auto.phase !== "saving");
    autosaveSavedMark();  /* TELA-RAPIDA */
    saveRender();  /* F33 */
  }

  /* TELA-RAPIDA-BEGIN: "Ajustes guardados ✓" shows for a moment and goes back to the quiet line. */
  const AUTOSAVE_SAVED_MS = 3000;
  let autosaveSavedTimer = null;

  function autosaveSavedMark() {
    const line = byId("autosave-status");
    const saved = auto.phase === "saved" && !auto.failed.size && !saveUi.failed.length;
    line.classList.toggle("autosave-saved", saved);
    if (autosaveSavedTimer) clearTimeout(autosaveSavedTimer);
    autosaveSavedTimer = null;
    if (!saved) return;
    autosaveSavedTimer = setTimeout(function () {
      autosaveSavedTimer = null;
      if (auto.phase !== "saved") return;
      auto.phase = "idle";
      renderAutosaveStatus();
    }, AUTOSAVE_SAVED_MS);
    if (autosaveSavedTimer && typeof autosaveSavedTimer.unref === "function") {
      autosaveSavedTimer.unref();
    }
  }
  /* TELA-RAPIDA-END */

  function autosaveReset() {
    ++auto.epoch;
    auto.touched = null;
    auto.failed = new Map();
    auto.waiting = [];
    auto.why = "";
    auto.banner = "";
    auto.phase = "idle";
    renderAutosaveStatus();
  }

  /* An adjustment of the open photo that the program refused to keep: A and R wait for it. */
  function autosaveHoldMessage(photoId) {
    return auto.failed.has(photoId || state.selectedPhotoId) ? AUTOSAVE_HOLD : "";
  }

  /* What could not be saved is kept aside, photo by photo, to go again with the next save. */
  function autosaveKeepFailed(photoId, controls) {
    const later = auto.failed.get(photoId) || {};
    auto.failed.set(photoId, autosaveMerge(controls, later));  /* DETALHE: detail by family */
  }

  function autosaveTakeFailed(photoId) {
    const controls = auto.failed.get(photoId) || null;
    auto.failed.delete(photoId);
    return controls;
  }

  /* Every photo with an adjustment not saved yet goes again, each with the values it had. */
  function autosaveRetryAll(exceptId) {
    Array.from(auto.failed.keys()).forEach(function (photoId) {
      if (photoId === exceptId) return;
      const controls = autosaveTakeFailed(photoId);
      const keys = Object.keys(controls);
      autosaveEnqueue(photoId, controls, keys.length === 1 ? keys[0] : AUTOSAVE_SEVERAL, true);
    });
  }

  function autosaveIdle() {
    return auto.pending ? auto.tail : Promise.resolve();
  }

  /* A mark that changes photos takes its turn among the saves: an adjustment let go meanwhile
     is sent after it, with the revision the program answered with. */
  function autosaveAfter(work) {
    auto.pending += 1;
    const run = auto.tail.then(work);
    const done = function () {
      auto.pending -= 1;
      saveRender();  /* F33 */
    };
    auto.tail = run.then(done, done);
    return run;
  }

  /* She is moving a control of this photo and has not let go of it yet. */
  function autosaveTouch(key) {
    whiteDrop();  /* CONTA-GOTAS */
    const photo = currentPhoto();
    if (!photo || !photo.readable) return;
    if (!auto.touched || auto.touched.photoId !== photo.id) {
      auto.touched = { photoId: photo.id, keys: {} };
    }
    auto.touched.keys[key] = true;
    saveRender();  /* F33 */
  }

  /* F33: she let go of a control. "change" does not come when it ends where it started (or the
     gesture is cancelled), so what is still marked as moving is settled here, after it. */
  function autosaveRelease(key) {
    setTimeout(function () {
      const touched = auto.touched;
      const photo = currentPhoto();
      if (!touched || !touched.keys[key] || !photo || photo.id !== touched.photoId) return;
      const same = detailFamilies(key) ? detailSaved(key, photo) : Math.abs(
        Number((photo.controls || {})[key] || 0) - Number(readSliders()[key])
      ) < 0.0005;
      if (same && !auto.pending && !auto.failed.has(photo.id)) {
        delete touched.keys[key];
        if (!Object.keys(touched.keys).length) auto.touched = null;
        saveRender();
        return;
      }
      autosaveCommit(key);
    }, 0);
  }

  /* Whether the controls stand where the saved adjustment puts them: each one only stops at its
     steps, so a value saved between two steps is shown up to half a step away. What she is
     moving, or what failed to save, is not saved wherever the control stops. */
  function autosaveMatches(photo) {
    const now = readSliders();
    const saved = photo.controls || {};
    const touched = auto.touched && auto.touched.photoId === photo.id ? auto.touched.keys : {};
    const failed = auto.failed.get(photo.id) || {};
    return Object.keys(now).every(function (key) {
      if (key in touched || key in failed) return false;
      if (key === "bw") return Boolean(saved.bw) === now.bw;
      const step = key === "exposure_ev" ? 0.05 : 0.01;  /* as index.html sets the controls */
      return Math.abs(Number(saved[key] || 0) - now[key]) < step / 2 + 1e-9;
    });
  }

  /* The photo as the program now has it takes its place in what the page knows. */
  function autosaveAdopt(photoId, res) {
    if (!res || !res.photo || !state.data) return;
    const at = state.data.photos.findIndex(function (p) { return p.id === photoId; });
    if (at < 0) return;
    state.data.photos[at] = res.photo;
    photosMemoDrop();  /* TELA-RAPIDA */
    if (res.summary) state.data.summary = res.summary;
    if (Array.isArray(res.groups)) state.data.groups = res.groups;
    seenWatch();  /* F09: another revision of the photo on show */
    updateUndoButton();
    renderStep1And4();
    if (state.currentStep === 2 && !ovGridActive()) {
      /* Only what surrounds the photo: the controls and the picture stay as she left them. */
      renderStep2();
      presetsAfterRender();  /* a later adjustment may have taken the model off: say so */
    } else if (state.currentStep === 2) {
      ov.shown = false;
      renderOverview();
    } else if (state.currentStep === 3 && state.selectedPhotoId === photoId) {
      renderAll();
    }
  }

  /* MARCA-CURTA-BEGIN: "Não gravar" answers only what changed (the photos, the counts, the
     groups). The screen ends as with the whole ensaio, and the controls stay as she left them. */
  function leftOutAdopt(sid, res) {
    if (sid !== state.sessionId || !res || !Array.isArray(res.fotos) || !state.data) return;
    const changed = new Map(res.fotos.map(function (p) { return [p.id, p]; }));
    state.data.photos.forEach(function (p, at) {
      if (changed.has(p.id)) state.data.photos[at] = changed.get(p.id);
    });
    photosMemoDrop();
    state.data.summary = res.summary;
    state.data.groups = res.groups;
    const touched = auto.touched;
    ovAfterIngest();
    auto.touched = touched;
    const open = state.selectedPhotoId;
    const held = Boolean(touched && touched.photoId === open);
    const waiting = auto.failed.has(open)
      || auto.waiting.some(function (job) { return job.photoId === open; });
    renderAll();
    /* renderAll asked for the saved picture: what is held, or not saved yet, covers it. */
    if ((held || waiting) && state.currentStep === 2 && !ovGridActive()) {
      scheduleDraftPreview();
      if (!held) draftRelease();
    }
  }

  /* Nothing changed there and the screen shows otherwise: the ensaio is read again. */
  async function leftOutReadAgain(sid, ids, out) {
    const map = photosMap();
    const differs = ids.some(function (id) {
      return map[id] && map[id].readable && Boolean(map[id].left_out) !== out;
    });
    if (sid !== state.sessionId || !differs) return false;
    const fresh = await requestServer("/api/sessions/" + encodeURIComponent(sid), "GET");
    leftOutAdopt(sid, { fotos: fresh.photos, summary: fresh.summary, groups: fresh.groups });
    return true;
  }
  /* MARCA-CURTA-END */

  async function autosaveReload(sid) {
    try {
      const fresh = await requestServer("/api/sessions/" + encodeURIComponent(sid), "GET");
      if (sid !== state.sessionId) return;
      ingestSessionState(fresh);
      auto.phase = "idle";
      showBanner("Esta foto mudou em outro lugar. Agora ela aparece como está guardada: ajuste de novo se precisar.");
    } catch (err) {
      showBanner(err.message);
    }
  }

  async function autosaveSend(sid, epoch, photoId, controls, key, again) {
    if (epoch !== auto.epoch || sid !== state.sessionId) return false;
    const photo = photosMap()[photoId];
    if (!photo) return false;
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(sid)
        + "/photos/" + encodeURIComponent(photoId) + "/autosave",
        "POST",
        {
          controls: controls,
          chave: key,
          recipe_revision_id: photo.recipe_revision_id,
          resposta: "curta",
        },
        { keepalive: true }
      );
      auto.kept += 1;
      if (epoch !== auto.epoch || sid !== state.sessionId) return false;
      detailSettle(photoId);  /* DETALHE: what is stored is what counts now */
      autosaveAdopt(photoId, res);
      if (again && photoId === state.selectedPhotoId && !auto.touched && res && res.photo
          && state.currentStep === 2 && !ovGridActive()) {
        /* Saved at last with the values it had: the controls show them again. */
        populateSliders(res.photo.controls);
        detailPopulate(res.photo);  /* DETALHE */
        refreshViewerImages();
      }
      if (auto.banner && byId("status-banner").textContent === auto.banner) showBanner("");
      auto.banner = "";
      return true;
    } catch (err) {
      if (epoch !== auto.epoch || sid !== state.sessionId) return false;
      if (err.saved) {  /* F33: written; only the answer was missing */
        showBanner(err.message);
        return true;
      }
      auto.phase = "failed";
      auto.why = "";
      if (err.status === 409 || err.status === 404) auto.dropped += 1;  /* F33 */
      if (err.status === 409) {
        detailSettle(photoId);  /* DETALHE: she sees what is stored */
        await autosaveReload(sid);
      } else {
        /* Nothing was written: the values stay on the screen and go again with the next save. */
        if (err.status !== 404) autosaveKeepFailed(photoId, controls);
        detailSettle(photoId);  /* DETALHE: what failed is kept in auto.failed */
        /* A folder away comes back; a photo changed or gone is refused again. */
        const gone = ORIGIN_GONE.test(err.message);
        const lasting = !gone && err.status >= 400 && err.status < 500;
        if (lasting) auto.refused.add(photoId); else auto.refused.delete(photoId);
        auto.why = gone || lasting ? err.message : "";
        if (!again) {
          auto.banner = err.message;
          showBanner(err.message);
        }
        updateDecisionButtons();
      }
      return false;
    }
  }

  /* One save at a time, in the order she made them: each one uses what the last one returned. */
  function autosaveEnqueue(photoId, controls, key, again) {
    const sid = state.sessionId;
    const epoch = auto.epoch;
    const job = { photoId: photoId, controls: controls, epoch: epoch };
    detailKeep(photoId, controls);  /* DETALHE */
    auto.waiting.push(job);
    auto.pending += 1;
    auto.phase = "saving";
    renderAutosaveStatus();
    auto.tail = auto.tail
      .then(function () {
        auto.waiting = auto.waiting.filter(function (other) { return other !== job; });
        auto.flying = job;
        return autosaveSend(sid, epoch, photoId, controls, key, again);
      })
      .then(function (saved) {
        auto.flying = null;
        auto.pending -= 1;
        if (!auto.pending && auto.phase === "saving") auto.phase = "saved";
        if (!auto.pending && auto.failed.size && auto.phase === "saved") auto.phase = "failed";
        /* The program answered: what other photos still owe goes now, each one once. */
        if (saved && !again && epoch === auto.epoch) autosaveRetryAll();
        if (saved && !auto.pending && epoch === auto.epoch) offerAsk();  /* F09 */
        renderAutosaveStatus();
      });
  }

  /* The page is going away: what still waits is sent now, one request per photo, in a way
     the browser finishes even after the page is gone. */
  function autosaveSendOnLeave() {
    if (!state.sessionId) return;
    const perPhoto = new Map();
    const add = function (photoId, controls) {
      perPhoto.set(photoId, autosaveMerge(perPhoto.get(photoId), controls));
    };
    auto.failed.forEach(function (controls, photoId) { add(photoId, controls); });
    auto.waiting.forEach(function (job) {
      if (job.epoch === auto.epoch) add(job.photoId, job.controls);
    });
    const touched = auto.touched;
    if (touched && state.currentStep === 2) {
      const moved = autosaveScreen(Object.keys(touched.keys));
      if (Object.keys(moved).length) add(touched.photoId, moved);
    }
    /* The saves in the line are replaced by these: nothing goes twice. */
    ++auto.epoch;
    auto.touched = null;
    auto.waiting = [];
    auto.failed = new Map();
    perPhoto.forEach(function (controls, photoId) {
      try {
        fetch(
          "/api/sessions/" + encodeURIComponent(state.sessionId)
          + "/photos/" + encodeURIComponent(photoId) + "/autosave",
          {
            method: "POST",
            keepalive: true,
            headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
            body: JSON.stringify({ controls: controls, chave: AUTOSAVE_SEVERAL, resposta: "curta" }),
          }
        ).catch(function () { /* the page is closing: there is nobody left to tell */ });
      } catch (_e) {
        /* same */
      }
    });
  }

  /* She let go of a control (or clicked a button that changes the photo): save just that. */
  function autosaveCommit(key) {
    const photo = currentPhoto();
    if (!photo || !photo.readable || !state.sessionId || state.currentStep !== 2) return;
    const names = key === AUTOSAVE_ALL ? Object.keys(readSliders())
      : key === DETAIL_ALL ? DETAIL_ALL_KEYS : [key];
    const again = autosaveTakeFailed(photo.id);
    /* What failed before goes with this save, as the controls show it now. */
    const controls = autosaveMerge(autosaveScreen(autosaveNames(again)), autosaveScreen(names));
    if (auto.touched && auto.touched.photoId === photo.id) {
      names.forEach(function (name) { delete auto.touched.keys[name]; });
      if (!Object.keys(auto.touched.keys).length) auto.touched = null;
    }
    const several = key !== AUTOSAVE_ALL && key !== DETAIL_ALL && autosaveCount(controls) > 1;
    autosaveEnqueue(photo.id, controls, several ? AUTOSAVE_SEVERAL : key);
  }

  /* The photo the copy comes from must be saved as she sees it: said by name when it is not. */
  function autosaveSourceHold(photo) {
    if (!photo || !auto.failed.has(photo.id)) return "";
    return "O último ajuste da foto " + photo.filename + " ainda não foi guardado, então nada foi "
      + "copiado. Mexa de novo em um controle dela para o programa tentar outra vez.";
  }

  /* Before the controls show another photo: what she moved and did not let go is saved
     on the photo it belongs to. */
  function autosaveFlush() {
    const touched = auto.touched;
    auto.touched = null;
    if (!state.sessionId) return;
    const names = touched ? Object.keys(touched.keys) : [];
    const photoId = touched && names.length ? touched.photoId : null;
    if (photoId) {
      /* A save that failed on this photo goes together, with the values it had. */
      const controls = autosaveMerge(autosaveTakeFailed(photoId), autosaveScreen(names));
      const keys = Object.keys(controls);
      autosaveEnqueue(photoId, controls, keys.length === 1 ? keys[0] : AUTOSAVE_SEVERAL);
    }
    /* Every other photo with a save that failed is tried once more, too. */
    autosaveRetryAll(photoId);
  }

  window.addEventListener("online", function () { autosaveRetryAll(); });
  window.addEventListener("pagehide", autosaveSendOnLeave);
  /* AUTOSAVE-UI-END */

