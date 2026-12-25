  /* An older ensaio had photos "marked to review": they now stay out of the recording. Said once. */
  function legacyLeftOutNotice() {
    const summary = state.data && state.data.summary;
    const count = summary ? Number(summary.left_out_old_photos) || 0 : 0;
    if (!count || !state.sessionId) return;
    const key = "fotolote.avisoFora." + state.sessionId;
    if (readStored(key)) return;
    writeStored(key, "1");
    ovShowResult(
      (count === 1
        ? "1 foto estava marcada para revisar e ficou fora da gravação."
        : formatCount(count) + " fotos estavam marcadas para revisar e ficaram fora da gravação.")
      + " Veja em \"Fora da gravação\".",
      true
    );
  }

  function filteredReviewPhotos() {
    if (!state.data) {
      return [];
    }
    if (state.reviewFilter === "alerts") {
      return state.data.photos.filter(function (p) {
        return needsAttention(p) || keptInAlertFilter(p);
      });
    }
    if (state.reviewFilter === "sample") {
      return state.data.photos.filter(function (p) {
        return p.in_sample;
      });
    }
    if (state.reviewFilter === "stacks") {
      return state.data.photos.filter(function (p) {
        return Boolean(p.pilha);
      });
    }
    return state.data.photos.slice();
  }

  function buildBadges(container, photo) {
    container.innerHTML = "";
    if (!photo) {
      return;
    }
    if (photo.is_reference) {
      const b = document.createElement("span");
      b.className = "badge";
      b.textContent = "Foto de referência";
      container.appendChild(b);
    }
    if (photo.is_exception) {
      const b = document.createElement("span");
      b.className = "badge badge-exception";
      b.textContent = "Ajuste só nesta foto";
      container.appendChild(b);
    }
    if (photo.left_out) {
      const b = document.createElement("span");
      b.className = "badge badge-alert";
      b.textContent = "Fora da gravação";
      container.appendChild(b);
    }

  }

  async function refreshViewerImages() {
    const reqSeq = ++viewerRequestSeq;
    const held = viewerHeld;
    /* The big picture of the photo left behind is no longer wanted. */
    if (viewerAbort) viewerAbort.abort();
    viewerAbort = typeof AbortController === "function" ? new AbortController() : null;
    const signal = viewerAbort ? viewerAbort.signal : undefined;
    proposalReady = false;
    draftCallOff();  /* TELA-RAPIDA: a draft of the picture left behind is no longer wanted */
    viewerDetailReset();
    updateDecisionButtons();
    if (stacksMode()) {
      clearImages();
      viewerBusy(false);
      return;
    }
    const photo = visibleStepPhoto();
    const unreadableBox = byId("step3-unreadable-msg");
    viewerPhotoChanged(photo ? photo.id : null);
    const reviewImg = byId("img-review");
    if (!photo || !state.sessionId || !photo.readable) {
      clearImages();
      viewerBusy(false);
      unreadableBox.classList.toggle("hidden", !photo || photo.readable);
      reviewImg.classList.add("hidden");
      return;
    }
    unreadableBox.classList.add("hidden");
    reviewImg.classList.remove("hidden");
    /* TELA-RAPIDA: the picture on show stays while it is this photo; another photo shows at
       once the small picture of the strip, marked, until its own picture is decoded. */
    const slots = state.currentStep === 2 ? ["before", "after"] : ["review"];
    slots.forEach(function (slot) {
      if (slotPhoto[slot] !== photo.id) showProvisional(slot, photo);
    });
    viewerBusy(true);
    if (held) {
      /* She is holding the arrow: the strip moves at once, the big picture waits a moment. */
      await new Promise(function (resolve) { setTimeout(resolve, VIEW_HOLD_MS); });
      if (reqSeq !== viewerRequestSeq) return;
    }
    try {
      if (state.currentStep === 2) {
        const results = await Promise.all([
          previewBlob(photo, "before", signal),
          sumShows(photo)  /* AJUSTE-TECLA: the open bar stays drawn */
            ? fetchDraftImageBlob(photo.id, draftControls(), signal)
            : previewBlob(photo, "after", signal),
        ]);
        const decoded = await Promise.all([
          decodeImage("before", "img-before", results[0], reqSeq, photo.id),
          decodeImage("after", "img-after", results[1], reqSeq, photo.id),
        ]);
        if (reqSeq !== viewerRequestSeq) return;
        proposalReady = decoded.every(Boolean) && !draftDirty;
      } else if (state.currentStep === 3) {
        const variant = state.showBeforeOnly ? "before" : "after";
        const blob = await previewBlob(photo, variant, signal);
        const decoded = await decodeImage("review", "img-review", blob, reqSeq, photo.id);
        if (reqSeq !== viewerRequestSeq) return;
        proposalReady = decoded && variant === "after" && !draftDirty;
      }
      viewerBusy(false);
      viewerMissing("");
      applyTransformToImages();
      seenWatch();  /* F09 */
      previewAheadNeighbours(photo);  /* TELA-RAPIDA */
    } catch (_err) {
      if (reqSeq !== viewerRequestSeq) return;
      proposalReady = false;
      viewerBusy(false);
      clearImages();
      const words = _err.said || "Falha ao carregar a prévia. Tente abrir a foto novamente.";
      viewerMissing(words);
      showBanner(words);
    }
    updateDecisionButtons();
  }

  function selectPhoto(photoId) {
    const map = photosMap();
    const photo = map[photoId];
    if (!photo || navLocked()) {
      return;
    }
    if (photoId !== state.selectedPhotoId) bannerContextChanged();
    autosaveFlush();
    if (draftDebounceTimer) {
      clearTimeout(draftDebounceTimer);
      draftDebounceTimer = null;
    }
    draftSettled();
    syncPhotoContext(photo, true);
    renderAll();
  }

  function renderStep1And4() {
    if (!state.data) {
      return;
    }
    const s = state.data.summary;
    /* TELA-RAPIDA: while another folder opens, the panel of the opening takes this place. */
    byId("session-summary-box").classList.toggle("hidden", Boolean(openJob.id));
    byId("sum-readable").textContent = String(s.readable_photos);
    byId("sum-groups").textContent = String(s.groups_count);
    byId("sum-failures").textContent = String(s.read_failures);

    byId("exp-torecord").textContent = String(s.to_record_photos || 0);
    byId("exp-leftout").textContent = String(s.left_out_photos || 0);
  }

  /* Always the first photo of the group (the first one she can open), never the reference. */
  function openGroup(group) {
    bannerContextChanged();
    state.selectedGroupId = group.id;
    const map = photosMap();
    const firstReadable = group.member_ids.find(function (id) {
      return map[id] && map[id].readable;
    });
    const targetId = firstReadable || group.member_ids[0];
    if (targetId) {
      selCollapse(targetId);
      selectPhoto(targetId);
    }
  }

  function groupCountsText(group) {
    const photos = group.member_ids.length;
    const own = (group.exception_ids || []).length;
    const parts = [formatCount(photos) + (photos === 1 ? " foto" : " fotos")];

    if (own) parts.push(formatCount(own) + " com ajuste só dela");
    return parts.join(" · ");
  }

  function renderStep2() {
    if (!state.data) {
      return;
    }
    ensureReadableStep2Photo();
    const grp = currentGroup();
    if (grp) {
      state.selectedGroupId = grp.id;
    }
    const groupsEl = byId("groups-list");
    groupsEl.innerHTML = "";
    state.data.groups.forEach(function (g, idx) {
      const active = Boolean(grp && g.id === grp.id);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "group-item" + (active ? " active" : "")
        + (groupPendingCount(g) ? " has-alerts" : "");
      btn.setAttribute("aria-current", active ? "true" : "false");
      const title = document.createElement("strong");
      title.textContent = "Grupo " + (idx + 1) + " · " + g.camera_label;
      const sub = document.createElement("span");
      sub.textContent = groupCountsText(g);
      btn.appendChild(title);
      btn.appendChild(sub);
      btn.addEventListener("click", function () { openGroupFromList(g); });
      groupsEl.appendChild(btn);
    });

    const canSplit = Boolean(
      grp && state.selectedPhotoId
      && grp.member_ids.indexOf(state.selectedPhotoId) > 0
    );
    byId("btn-split-group").disabled = !canSplit;

    const photo = currentPhoto();
    byId("step2-photo-name").textContent = photo ? photo.filename : "Nenhuma foto";
    buildBadges(byId("step2-photo-badges"), photo);
    renderAdaptLine(photo);
    renderSingleNote(photo);
    renderApplyScope();
    renderAlertsCard();
    updateCompareLayout();
    renderFilmstrip();
    detailAfterRender();  /* DETALHE */
  }

  /* "Aplicar a este grupo" means nothing while she crops, or in a group of one photo. */
  function renderApplyScope() {
    const grp = currentGroup();
    const alone = Boolean(grp && grp.member_ids && grp.member_ids.length <= 1);
    const hide = crop.open || alone;
    byId("apply-mode").classList.toggle("hidden", hide);
    byId("apply-actions").classList.toggle("hidden", hide);
  }

  /* A photo she touched already has its own adjustment: the button would do nothing. */
  function renderSingleNote(photo) {
    const own = Boolean(photo && photo.is_exception);
    byId("btn-apply-single").classList.toggle("hidden", own);
    const note = byId("single-note");
    note.textContent = own
      ? "Esta foto tem ajuste só dela: o \"Aplicar a este grupo\" não muda esta foto."
      : "";
    note.classList.toggle("hidden", !own);
    byId("btn-follow-group").classList.toggle("hidden", !own);
    renderLeaveOut(photo);
  }

  /* F26: "Não gravar" leaves the open photo out of the recording; the same click puts it back. */
  function renderLeaveOut(photo) {
    const out = Boolean(photo && photo.left_out);
    const button = byId("btn-leave-out");
    button.textContent = out ? "Voltar a gravar (X)" : "Não gravar (X)";
    button.setAttribute("aria-pressed", out ? "true" : "false");
    button.disabled = !photo || !photo.readable;
  }

  /* TRIAGEM-BEGIN: she picks with the keyboard. X and the arrows walk through the same
     function, in the order of the screen; no X is dropped without a word. */
  function screenOrder() {
    const ids = [];
    state.data.groups.forEach(function (g) { ids.push.apply(ids, g.member_ids); });
    const grouped = new Set(ids);
    state.data.photos.forEach(function (p) { if (!grouped.has(p.id)) ids.push(p.id); });
    return ids;
  }

  /* What is in the line of the saves and has not left the page yet, in the order of her keys:
     the page, closing, sends it. `lineLast` tells Ctrl+Z whether the decision before it, still
     on its way when she pressed, was kept. */
  const line = [];
  let lineLast = null;
  const leftOutPending = new Map();  /* one photo on its way out of the list, or back to it */

  function lineAdd(job) {
    line.push(job);
    return job;
  }

  /* True when it is still here to be sent by who asks. */
  function lineTake(job) {
    const at = line.indexOf(job);
    if (at >= 0) line.splice(at, 1);
    return at >= 0;
  }

  /* A large list does not fit in a request that outlives the page. */
  function lineKept(body) {
    return { queued: true, keepalive: JSON.stringify(body).length < 30000 };
  }

  function lineLeave() {
    const jobs = [];
    line.splice(0).forEach(function (job) {
      if (job.undo) jobs.pop();  /* a Ctrl+Z not sent takes back the decision not sent */
      else jobs.push(job);
    });
    jobs.forEach(function (job) {
      fetch(job.path, {
        method: "POST",
        keepalive: lineKept(job.body).keepalive,
        headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
        body: JSON.stringify(job.body),
      }).catch(function () { /* the page is closing: there is nobody left to tell */ });
    });
  }

  window.addEventListener("pagehide", lineLeave);

  const HIDDEN_X = "O filtro esconde esta foto, então o X não fez nada. Escolha uma da lista.";

  /* Whether the filters of the grid show this photo. */
  function ovShows(photo) {
    if (ov.group && photo.group_id !== ov.group) return false;
    if (ov.filter === "fora") {
      const way = leftOutPending.get(photo.id);
      return way ? way.out : Boolean(photo.left_out);
    }
    return ov.filter !== "falhas" || needsAttention(photo);
  }

  /* The next photo she can open from `fromId`, or null at the end of the ensaio. */
  function photoBeside(fromId, delta) {
    if (state.currentStep !== 2) {
      const seq = stepPhotoSequence();
      const at = seq.indexOf(fromId);
      return seq[at < 0 ? 0 : at + delta] || null;
    }
    const order = screenOrder();
    const map = photosMap();
    const grid = ovGridActive();
    for (let i = order.indexOf(fromId) + delta; i >= 0 && i < order.length; i += delta) {
      const photo = map[order[i]];
      if (photo && photo.readable && (!grid || ovShows(photo))) return photo.id;
    }
    return null;
  }

  /* Selects the photo and brings it into sight, in the grid or on the bench. */
  function showPhoto(id) {
    selCollapse(id);
    if (!ovGridActive()) {
      selectPhoto(id);
      return;
    }
    const map = photosMap();
    const at = screenOrder().filter(function (other) {
      return map[other] && ovShows(map[other]);
    }).indexOf(id);
    if (at >= 0) ovReveal(at);
    ovSetActive(id);
  }

  /* `send`, when given, goes after the place to go is known and before the screen leaves.
     `leaving`: the photo goes out of the filtered list, so another one has to take its place. */
  function walkFrom(fromId, delta, send, leaving) {
    const target = photoBeside(fromId, delta)
      || (leaving ? photoBeside(fromId, -delta) : fromId);
    if (send) send();
    if (navLocked()) return;
    if (target) {
      showPhoto(target);
      return;
    }
    sel.ids = new Set();
    sel.anchor = null;
    ovRepaintSelection();
  }

  /* The last warning of photos not changed: while it is on the screen, no good news of
     another photo covers it. */
  let leftOutFailed = null;

  function leftOutWarned() {
    return Boolean(leftOutFailed)
      && byId("status-banner").textContent === leftOutFailed.text;
  }

  function leftOutSaid(photo, text) {
    if (leftOutWarned() && leftOutFailed.ids.indexOf(photo.id) < 0) return;
    showBanner(text);
  }

  function leftOutRefused(photo, out, why, back) {
    if (!leftOutWarned() || leftOutFailed.out !== out) {
      if (back) back();  /* to the first one; the others are named */
      leftOutFailed = { out: out, ids: [], names: [], text: "" };
    }
    leftOutFailed.ids.push(photo.id);
    leftOutFailed.names.push(photo.filename);
    const names = leftOutFailed.names;
    const said = names.slice(0, 3).join(", ")
      + (names.length > 3 ? " e mais " + formatCount(names.length - 3) : "");
    leftOutFailed.text = (out ? "Continua indo para a gravação: " : "Continua fora da gravação: ")
      + said + ". " + why;
    showBanner(leftOutFailed.text);
  }

  function leftOutReturn(id) {
    if (state.currentStep !== 2 || crop.open || applyUi.busy || sel.ids.size > 1) return;
    const photo = photosMap()[id];
    if (!photo || (ovGridActive() && !ovShows(photo))) return;
    const unsaved = auto.failed.get(id);  /* read first: opening the photo tries it again */
    showPhoto(id);
    /* Back on a photo whose adjustment was not kept: the screen shows what she had done. */
    if (unsaved && !ovGridActive()) {
      populateSliders(autosaveMerge(photo.controls || {}, unsaved));
      scheduleDraftPreview();
      draftRelease();
    }
  }

  /* Takes its turn among the saves at once, in the order of her keys. */
  async function sendLeftOut(photo, out, back) {
    if (!photo || !photo.readable || !state.sessionId) return;
    const sid = state.sessionId;
    const here = function () { return sid === state.sessionId; };
    const path = "/api/sessions/" + encodeURIComponent(sid)
      + "/photos/" + encodeURIComponent(photo.id) + "/left-out";
    const job = lineAdd({ path: path, body: { fora: out } });
    const mark = lineLast = { done: false, failed: false };
    const way = { out: out };
    leftOutPending.set(photo.id, way);
    try {
      let same = false;
      let blocked = "";
      let gone = false;
      await autosaveAfter(async function () {
        try {
          /* an adjustment of this photo that was not kept must not be lost */
          blocked = here() ? alertsHoldMessage() || autosaveHoldMessage(photo.id) : "";
          gone = !lineTake(job);  /* the closing page sent it */
          mark.failed = Boolean(blocked);
          if (blocked || gone) return;
          const now = (here() && photosMap()[photo.id]) || photo;
          const body = { fora: out, recipe_revision_id: now.recipe_revision_id };
          const res = await requestServer(path, "POST", body, lineKept(body));
          leftOutAdopt(sid, res);
          same = res.mudou === false;
          if (same) await leftOutReadAgain(sid, [photo.id], out);
        } catch (err) {
          mark.failed = !err.saved;
          throw err;
        } finally {
          mark.done = true;
          if (leftOutPending.get(photo.id) === way) leftOutPending.delete(photo.id);
        }
      });
      if (gone) return;
      if (blocked) {
        leftOutRefused(photo, out, blocked, back);
        return;
      }
      leftOutSaid(photo, same
        ? "Nada mudou: " + photo.filename + " já estava assim no programa."
        : photo.filename + (out
          ? " ficou fora da gravação. Ctrl+Z desfaz."
          : " voltou para a gravação."));
    } catch (err) {
      if (err.saved) {
        leftOutSaid(photo, err.message);
        return;
      }
      leftOutRefused(photo, out, err.message, here() ? back : null);
    }
  }

  /* One photo: the one on the screen, or the only one marked. Which photo and which sense
     are what she sees at the key; the photo that goes out gives way to the next one. */
  async function toggleLeaveOutCurrent(pickedId) {
    if (stacksMode()) return;
    const photo = pickedId ? photosMap()[pickedId] : visibleStepPhoto();
    if (!photo) return;
    if (ovGridActive() && !ovShows(photo)) {
      if (ov.total) showBanner(HIDDEN_X);  /* an empty list has nothing to choose */
      return;
    }
    if (!photo.readable) {
      showBanner("Esta foto não foi lida, então não entra na gravação.");
      return;
    }
    const out = !photo.left_out;
    const send = function () {
      autosaveFlush();
      sendLeftOut(photo, out, function () { leftOutReturn(photo.id); });
    };
    /* Put back under "Fora da gravação", it leaves the list: she moves on there too. */
    const leaving = !out && ovGridActive() && ov.filter === "fora";
    if (out || leaving) walkFrom(photo.id, 1, send, leaving); else send();
  }
  /* TRIAGEM-END */

  /* "Voltar a seguir o grupo": the photo gets the next "Aplicar a este grupo" again. */
  async function followGroupAgain() {
    const photo = currentPhoto();
    if (!photo || !state.sessionId || !photo.is_exception) return;
    const sid = state.sessionId;
    autosaveFlush();
    await autosaveIdle();
    if (sid !== state.sessionId) return;
    const now = photosMap()[photo.id] || photo;  /* what was on its way changed the revision */
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(sid)
        + "/photos/" + encodeURIComponent(photo.id) + "/follow-group",
        "POST",
        { recipe_revision_id: now.recipe_revision_id }
      );
      ingestSessionState(res.state || res);
      showBanner("Esta foto volta a seguir o grupo. Os ajustes dela continuam como estão.");
    } catch (err) {
      showBanner(err.message);
    }
  }

  function toRecordCount() {
    const summary = state.data && state.data.summary;
    return summary ? Number(summary.to_record_photos) || 0 : 0;
  }

  function leftOutCount(groupId) {
    if (!state.data) return 0;
    return state.data.photos.filter(function (p) {
      return p.left_out && (!groupId || p.group_id === groupId);
    }).length;
  }

  /* Similar photos (F11) open from the overview; this screen has nothing else in it. */
  function renderStep3() {
    if (!state.data) {
      return;
    }
    state.reviewFilter = "stacks";
    byId("stacks-view").classList.remove("hidden");
    renderStacks();
    renderFilmstrip();
  }

  function renderAll() {
    const hasSession = Boolean(state.data && state.sessionId);
    document.querySelectorAll(".step-btn").forEach(function (btn) {
      const s = parseInt(btn.getAttribute("data-step"), 10);
      if (s > 1) {
        btn.disabled = !hasSession;
      }
    });
    renderOrigin();
    renderAttention();
    saveRender();  /* F33 */
    placeWatch();  /* F33 */
    seenWatch();  /* F09 */
    offerWatch();  /* F09 */
    if (!hasSession || (state.currentStep !== 2 && state.currentStep !== 3)) {
      renderFilmstrip();
    }
    if (!hasSession) {
      return;
    }
    updateUndoButton();
    renderExportNotice();
    byId("timer-display").textContent = "Tempo ativo: "
      + formatDuration(state.data.active_seconds.total);

    renderStep1And4();
    if (state.currentStep === 4) {
      renderExport();
    }
    if (state.currentStep === 2 && ovSyncView()) {
      renderOverview();
    } else if (state.currentStep === 2) {
      renderStep2();
      refreshViewerImages();
      presetsAfterRender();
      cropAfterRender();
    } else if (state.currentStep === 3) {
      renderStep3();
      refreshViewerImages();
    }
  }

  function ingestSessionState(newState) {
    if (draftDebounceTimer) {
      clearTimeout(draftDebounceTimer);
      draftDebounceTimer = null;
    }
    draftSettled();
    draftDirty = false;
    if (state.sessionId !== newState.session_id) {
      setApplyMode("adaptar");
      detailNewSession();  /* DETALHE */
      /* What the last work said belongs to the ensaio left behind. */
      if (state.sessionId) {
        ovHideResult();
        ov.keepResult = false;
      }
    }
    state.data = newState;
    photosMemoDrop();  /* TELA-RAPIDA: the same object may come back with other photos in it */
    state.sessionId = newState.session_id;
    saveAdoptSession(newState);  /* F33 */
    if (exportUi.sessionId !== newState.session_id) {
      resetExportForSession(newState.session_id);
    }
    if (relinkUi.sessionId !== newState.session_id) {
      resetRelinkForSession(newState.session_id);
    }
    if (stacksUi.sessionId !== newState.session_id) {
      resetStacksForSession(newState.session_id);
    }
    if (strip.sessionId !== newState.session_id) {
      resetStripForSession(newState.session_id);
    }
    if (!state.selectedGroupId || !newState.groups.some(function (g) { return g.id === state.selectedGroupId; })) {
      state.selectedGroupId = newState.groups.length ? newState.groups[0].id : null;
    }
    const map = photosMap();
    if (!state.selectedPhotoId || !map[state.selectedPhotoId]) {
      const grp = currentGroup();
      /* The first photo of the group, not its reference (the reference only feeds the group). */
      const firstOfGroup = grp ? grp.member_ids.find(function (id) {
        return map[id] && map[id].readable;
      }) : null;
      if (firstOfGroup) {
        state.selectedPhotoId = firstOfGroup;
      } else if (grp && grp.reference_source_id) {
        state.selectedPhotoId = grp.reference_source_id;
      } else if (newState.photos.length) {
        state.selectedPhotoId = newState.photos[0].id;
      }
    }
    const photo = currentPhoto();
    if (photo) {
      syncPhotoContext(photo, true);
    }
    ovAfterIngest();
    renderAllLabel();
    renderAll();
  }

  function stepPhotoSequence() {
    if (!state.data) {
      return [];
    }
    if (state.currentStep === 3) {
      return filteredReviewPhotos().map(function (p) { return p.id; });
    }
    const grp = currentGroup();
    return grp ? grp.member_ids : [];
  }

  const NAV_WAIT = "Aguarde o programa terminar de calcular para trocar de foto.";

  /* While the program works out an apply to the group, the photo it was asked from stays. */
  function navLocked() {
    if (!applyUi.busy) return false;
    showBanner(NAV_WAIT);
    return true;
  }

  function navigateRelative(delta) {
    if (!stepPhotoSequence().length || navLocked()) {
      return;
    }
    walkFrom(state.selectedPhotoId, delta);
  }

  function navigateToEdge(last) {
    const seq = stepPhotoSequence();
    if (seq.length && !navLocked()) {
      selCollapse(seq[last ? seq.length - 1 : 0]);
      selectPhoto(seq[last ? seq.length - 1 : 0]);
    }
  }

