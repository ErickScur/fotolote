(function () {
  "use strict";

  const metaEl = document.querySelector('meta[name="fotolote-chave"]');
  const urlKey = new URLSearchParams(window.location.search).get("token");
  const authKey = (metaEl && metaEl.content && metaEl.content !== "__CHAVE_SESSAO__")
    ? metaEl.content
    : (urlKey || "");

  if (urlKey && window.history && typeof window.history.replaceState === "function") {
    window.history.replaceState(null, "", window.location.pathname || "/");
  }

  let viewerRequestSeq = 0;
  let viewerAbort = null;
  let viewerHeld = false;
  const VIEW_HOLD_MS = 120;
  let draftDebounceTimer = null;
  let draftDirty = false;
  let proposalReady = false;
  const slotUrls = { before: null, after: null, review: null };

  const applyUi = { mode: "adaptar", busy: false };
  const state = {
    sessionId: null,
    data: null,
    currentStep: 1,
    selectedGroupId: null,
    selectedPhotoId: null,
    reviewFilter: "all",
    showBeforeOnly: false,
    sideBySide: true,
    zoom: 100,
    panX: 0,
    panY: 0,
    bw: false,
    lastInteractionMs: Date.now(),
    lastTickMs: Date.now(),
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function markInteraction() {
    state.lastInteractionMs = Date.now();
  }

  function setSlotImage(slot, imgEl, blob) {
    if (!blob || !imgEl) {
      return;
    }
    const previousUrl = slotUrls[slot];
    const nextUrl = URL.createObjectURL(blob);
    slotUrls[slot] = nextUrl;
    imgEl.src = nextUrl;
    imgEl.classList.remove("provisional");  /* TELA-RAPIDA */
    if (previousUrl) {
      URL.revokeObjectURL(previousUrl);
    }
  }

  function clearImages() {
    [["before", "img-before"], ["after", "img-after"], ["review", "img-review"]].forEach(function (pair) {
      byId(pair[1]).removeAttribute("src");
      if (slotUrls[pair[0]]) URL.revokeObjectURL(slotUrls[pair[0]]);
      slotUrls[pair[0]] = null;
      slotPhoto[pair[0]] = null;  /* TELA-RAPIDA */
      byId(pair[1]).classList.remove("provisional");
    });
  }

  /* TELA-RAPIDA-BEGIN: the bench never goes blank. Each slot knows which photo it shows; a
     picture is decoded aside and only then takes the place of the one on show. */
  const slotPhoto = { before: null, after: null, review: null };
  const SLOT_IMG = { before: "img-before", after: "img-after", review: "img-review" };
  const VIEWER_LOADING_MS = 250;
  const viewerWait = { timer: null, on: false };
  /* The folder being opened in the background (see the opening panel further down). */
  const openJob = { id: null, name: "", timer: null, misses: 0, epoch: 0 };

  function placeSlotUrl(slot, imgEl, url, photoId) {
    const previousUrl = slotUrls[slot];
    slotUrls[slot] = url;
    imgEl.src = url;
    imgEl.classList.remove("provisional");
    slotPhoto[slot] = photoId || null;
    if (previousUrl && previousUrl !== url) URL.revokeObjectURL(previousUrl);
  }

  /* The small picture the strip already has, while the screen picture is on its way. */
  function stripThumbUrl(photo) {
    if (!photo) return null;
    const exact = strip.thumbs.get(photo.id + "|" + photo.recipe_revision_id);
    if (exact) return exact;
    let any = null;
    strip.thumbs.forEach(function (url, key) {
      if (!any && key.indexOf(photo.id + "|") === 0) any = url;
    });
    return any;
  }

  function showProvisional(slot, photo) {
    const imgEl = byId(SLOT_IMG[slot]);
    const url = slot === "before" ? null : stripThumbUrl(photo);
    if (slotUrls[slot]) URL.revokeObjectURL(slotUrls[slot]);
    slotUrls[slot] = null;
    slotPhoto[slot] = null;
    if (url) {
      imgEl.src = url;
      imgEl.classList.add("provisional");
    } else {
      imgEl.removeAttribute("src");
      imgEl.classList.remove("provisional");
    }
  }

  /* "Carregando a foto…" only when the wait is long enough to be noticed. */
  function viewerBusy(on) {
    byId("step2-stage").setAttribute("aria-busy", on ? "true" : "false");
    /* Already waiting: the note keeps its own clock. */
    if (on && viewerWait.on) return;
    viewerWait.on = on;
    if (viewerWait.timer) clearTimeout(viewerWait.timer);
    viewerWait.timer = null;
    const note = byId("viewer-loading");
    note.classList.add("hidden");
    if (!on) return;
    viewerWait.timer = setTimeout(function () {
      viewerWait.timer = null;
      note.textContent = "Carregando a foto…";
      note.classList.remove("hidden");
    }, VIEWER_LOADING_MS);
  }
  /* TELA-RAPIDA-END */

  function decisionBlockedMessage() {
    const alertHold = alertsHoldMessage();
    if (alertHold) return alertHold;
    const saveHold = autosaveHoldMessage();
    if (saveHold) return saveHold;
    if (draftDirty) {
      return "Aplique o modelo, ou escolha outra foto, antes de seguir.";
    }
    if (!proposalReady) return "Aguarde uma prévia válida dos ajustes antes de seguir.";
    if (state.showBeforeOnly && (state.currentStep === 3 || !state.sideBySide)) {
      return "Exiba a foto com ajustes antes de seguir.";
    }
    return "";
  }

  function updateDecisionButtons() {
    bannerRecheck();
    const photo = visibleStepPhoto();
    const blocked = !photo || !photo.readable;
    byId("btn-leave-out").disabled = blocked;
  }

  async function decodeImage(slot, id, blob, seq, photoId) {
    if (seq !== viewerRequestSeq) return false;
    if (!blob) throw new Error("Prévia indisponível");
    const el = byId(id);
    /* TELA-RAPIDA: decoded aside first, so the picture on show stays until this one is ready. */
    const url = URL.createObjectURL(blob);
    const probe = document.createElement("img");
    probe.src = url;
    try {
      if (typeof probe.decode === "function") await probe.decode();
    } catch (err) {
      URL.revokeObjectURL(url);
      throw err;
    }
    if (seq !== viewerRequestSeq) {
      URL.revokeObjectURL(url);
      return false;
    }
    placeSlotUrl(slot, el, url, photoId || state.selectedPhotoId);
    viewerDetailDrop(slot);
    /* Every side now shows this photo: nothing left to wait for. */
    const sides = state.currentStep === 2 ? ["before", "after"] : ["review"];
    if (sides.every(function (s) { return slotPhoto[s] === state.selectedPhotoId; })) {
      viewerBusy(false);
    }
    return true;
  }

  /* VIEWER-ZOOM-BEGIN: the top line. A message of information leaves by itself, an error stays
     until it is closed, one tied to a condition leaves when the condition ends, and all of them
     leave when she goes to another photo, group or step. */
  const BANNER_INFO_MS = 6000;
  const BANNER_INFO = /^(Última alteração desfeita|Pronto\b|Pasta aberta|Ajuste guardado|Grupo dividido|Modelo aplicado|Ajustes aplicados|Fotos ajustadas|Os ajustes desta foto já|Marque primeiro|Não há foto pronta|Desfazer fica disponível)/;
  const bannerNow = { kind: "", text: "", timer: null };

  function bannerHoldText() {
    return typeof decisionBlockedMessage === "function" ? decisionBlockedMessage() : "";
  }

  function bannerKindOf(message, kind) {
    if (kind) return kind;
    if (bannerHoldText() === message) return "hold";
    return BANNER_INFO.test(message) ? "info" : "error";
  }

  function showBanner(message, kind) {
    const banner = byId("status-banner");
    const close = byId("btn-banner-close");
    if (bannerNow.timer) clearTimeout(bannerNow.timer);
    bannerNow.timer = null;
    if (!message) {
      banner.classList.add("hidden");
      banner.textContent = "";
      close.classList.add("hidden");
      bannerNow.kind = "";
      bannerNow.text = "";
      return;
    }
    banner.textContent = message;
    banner.classList.remove("hidden");
    close.classList.remove("hidden");
    bannerNow.kind = bannerKindOf(message, kind);
    bannerNow.text = message;
    if (bannerNow.kind === "info") {
      bannerNow.timer = setTimeout(function () {
        bannerNow.timer = null;
        if (bannerNow.text === message) showBanner("");
      }, BANNER_INFO_MS);
    }
  }

  /* A line about one photo, group or step has no place once she is somewhere else. */
  function bannerContextChanged() {
    if (bannerNow.text) showBanner("");
  }

  /* A line that waits for a condition goes away when the condition no longer holds. */
  function bannerRecheck() {
    if (bannerNow.kind === "hold" && bannerHoldText() !== bannerNow.text) showBanner("");
  }

  byId("btn-banner-close").addEventListener("click", function () { showBanner(""); });
  /* VIEWER-ZOOM-END */

  /* F09-BEGIN: what the program learned from her (read only), the photo she saw on the bench
     and the offer to redo the photos she did not touch. Nothing is applied without her click. */
  const SEEN_MS = 1500;
  const LEARN_MAX_EXAMPLES = 4;
  const LEARN_FAILED = "O programa não conseguiu consultar isso agora. Suas fotos e ajustes não mudam.";
  const seenUi = { timers: new Map(), sent: new Set() };
  const learnUi = {
    offer: null, asking: null, asked: null, later: new Map(), away: false,
    seq: 0, settingsSeq: 0, plan: null, busy: false, urls: [],
  };

  /* The photos she is looking at large, with their pictures on the screen: the one on the
     bench, or the two sides of the comparison of similar photos. */
  function seenNow() {
    if (!state.sessionId || document.visibilityState === "hidden") return [];
    const shown = [];
    if (state.currentStep === 2 && !ovGridActive()) {
      const photo = currentPhoto();
      if (photo && slotPhoto.after === photo.id) shown.push(photo);
    } else if (state.currentStep === 3 && stacksUi.cmp.open) {
      CMP_SIDES.forEach(function (side) {
        const photo = photosMap()[stacksUi.cmp[side]];
        const loaded = photo ? photo.id + "|" + photo.recipe_revision_id : null;
        if (photo && stacksUi.cmp.loaded[side] === loaded) shown.push(photo);
      });
    }
    return shown.filter(function (photo) {
      return photo.readable && photo.recipe_revision_id;
    }).map(function (photo) {
      return {
        sid: state.sessionId, photoId: photo.id, revision: photo.recipe_revision_id,
        key: state.sessionId + "|" + photo.id + "|" + photo.recipe_revision_id,
      };
    });
  }

  /* Called whenever what is large on the screen may have changed: the same photo keeps its
     clock, one that left loses it. */
  function seenWatch() {
    const keys = seenNow().map(function (now) { return now.key; });
    seenUi.timers.forEach(function (timer, key) {
      if (keys.indexOf(key) >= 0) return;
      clearTimeout(timer);
      seenUi.timers.delete(key);
    });
    keys.forEach(function (key) {
      if (seenUi.sent.has(key) || seenUi.timers.has(key)) return;
      seenUi.timers.set(key, setTimeout(function seenSend() { seenReport(key); }, SEEN_MS));
    });
  }

  /* Sent apart from requestServer: it is not a save, and a failure is nobody's business. */
  function seenReport(key) {
    seenUi.timers.delete(key);
    const now = seenNow().find(function (entry) { return entry.key === key; });
    if (!now) return;
    if (f34.win || !byId("group-modal").classList.contains("hidden")) return;  /* covered */
    seenUi.sent.add(key);
    fetch("/api/sessions/" + encodeURIComponent(now.sid) + "/photos/"
      + encodeURIComponent(now.photoId) + "/seen", {
      method: "POST",
      headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
      body: JSON.stringify({ revision: now.revision }),
    }).catch(function () { /* silent */ });
  }

  window.addEventListener("visibilitychange", seenWatch);

  async function learnSettingsLoad() {
    const seq = ++learnUi.settingsSeq;
    byId("learn-text").textContent = "Consultando…";
    byId("learn-fixes").textContent = "";
    let text = LEARN_FAILED;
    let fixes = "";
    try {
      const out = await requestServer("/api/learning", "GET");
      if (out && out.texto) {
        text = out.texto;
        fixes = out.correcoes || "";
      }
    } catch (_e) {
      /* the plain sentence stays */
    }
    if (seq !== learnUi.settingsSeq) return;
    byId("learn-text").textContent = text;
    byId("learn-fixes").textContent = fixes;
  }

  function offerRender() {
    const offer = learnUi.offer;
    const later = learnUi.later.get(state.sessionId);
    const show = Boolean(offer && offer.disponivel
      && (later === undefined || Number(offer.correcoes) > later));
    const box = byId("ov-offer");
    const changed = box.classList.contains("hidden") === show;
    box.classList.toggle("hidden", !show);
    saveSetText(byId("ov-offer-text"), show ? String(offer.texto || "") : "");
    if (changed && ovGridActive()) drawGrid();  /* the grid has another height now */
  }

  /* What the offer depends on; unchanged means there is nothing new to ask. */
  function offerSignature() {
    const photos = (state.data && state.data.photos) || [];
    return JSON.stringify([state.sessionId].concat(photos.map(function (p) {
      return [p.id, p.recipe_revision_id, Boolean(p.left_out), p.approval || null];
    })));
  }

  /* One question at a time. With a save on its way, the end of that save asks. */
  async function offerAsk() {
    const sid = state.sessionId;
    if (!sid || auto.pending || learnUi.asking === sid) return;
    learnUi.asking = sid;
    learnUi.asked = offerSignature();
    let offer = null;
    try {
      offer = await requestServer(ovBase() + "/learning/offer", "GET");
    } catch (_e) {
      /* no notice; the next change asks again */
    }
    if (learnUi.asking === sid) learnUi.asking = null;
    if (sid !== state.sessionId) return;
    if (offer) {
      learnUi.offer = offer;
      offerRender();
    }
    offerWatch();  /* it changed while the question was on the way */
  }

  /* The ensaio may have changed with the overview on the screen: leave out, Desfazer, a copy,
     an ensaio opened again. */
  function offerWatch() {
    if (state.currentStep !== 2 || !ovGridActive()) return;
    if (offerSignature() !== learnUi.asked) offerAsk();
  }

  /* Step 2 shows the grid or one photo: coming back to the grid asks again. */
  function offerViewShown(grid) {
    const back = grid && learnUi.away;
    learnUi.away = !grid;
    if (back) offerAsk();
  }

  function offerReset() {
    learnUi.offer = null;
    learnUi.asked = null;
    learnUi.away = false;
    offerRender();
  }

  function offerDrop() {
    learnUi.offer = null;
    offerRender();
  }

  function learnWindowClosed() {
    ++learnUi.seq;
    learnUi.plan = null;
    learnUi.urls.forEach(function (url) { URL.revokeObjectURL(url); });
    learnUi.urls = [];
    byId("learn-examples").replaceChildren();
  }

  function learnFigure(blob, words) {
    const figure = document.createElement("figure");
    const image = document.createElement("img");
    const url = URL.createObjectURL(blob);
    learnUi.urls.push(url);
    image.src = url;
    image.alt = words;
    const caption = document.createElement("figcaption");
    caption.textContent = words;
    figure.append(image, caption);
    return figure;
  }

  async function offerPreview() {
    const sid = state.sessionId;
    if (!sid || f34.win || learnUi.busy) return;
    learnWindowClosed();
    const seq = learnUi.seq;
    const stale = function () {
      return seq !== learnUi.seq || sid !== state.sessionId;
    };
    byId("learn-window-text").textContent = "Preparando os exemplos…";
    byId("btn-learn-apply").textContent = "Refazer essas fotos";
    byId("btn-learn-apply").disabled = true;
    f34Open("learn", "btn-learn-view");
    try {
      const out = await requestServer(ovBase() + "/learning/offer/preview", "POST", {});
      if (stale()) return;
      for (const example of (out.exemplos || []).slice(0, LEARN_MAX_EXAMPLES)) {
        const photo = photosMap()[example.id];
        if (!photo) continue;
        const pair = await Promise.all([
          previewBlob(photo, "after"),  /* the edit she has now */
          requestDraftBlob(example.id, example.controls),
        ]).catch(function () {
          throw new Error(LOST_TEXT);  /* a failed fetch has no words of its own */
        });
        if (stale()) return;
        if (!pair[0] || !pair[1] || pair[1] === DRAFT_REPLACED) continue;
        const row = document.createElement("div");
        row.className = "learn-pair";
        row.append(learnFigure(pair[0], "Antes"), learnFigure(pair[1], "Depois"));
        byId("learn-examples").appendChild(row);
      }
      const count = Number(out.fotos) || 0;
      learnUi.plan = out.plano;
      byId("learn-window-text").textContent = out.texto || "";
      byId("btn-learn-apply").textContent = count === 1
        ? "Refazer essa foto" : "Refazer essas " + formatCount(count) + " fotos";
      byId("btn-learn-apply").disabled = !(count && out.plano);
    } catch (err) {
      if (stale()) return;
      learnLeave();
      offerDrop();
      byId("ov-grid").focus();
      showBanner(err.message);
    }
  }

  function learnLeave() {
    if (f34.win === "learn") f34Close();
  }

  async function offerApply() {
    const sid = state.sessionId;
    if (!sid || learnUi.busy || !learnUi.plan) return;
    learnUi.busy = true;
    byId("btn-learn-apply").disabled = true;
    try {
      const out = await requestServer(
        ovBase() + "/learning/offer/apply", "POST", { plano: learnUi.plan }
      );
      if (sid !== state.sessionId) return;
      learnLeave();
      offerDrop();
      if (out.state) ingestSessionState(out.state);
      ovShowResult(out.texto || "Fotos refeitas.", !out.mudadas);
      byId("ov-grid").focus();
    } catch (err) {
      if (sid !== state.sessionId) return;
      learnLeave();
      if (err.status === 409 || err.status === 400) {
        offerDrop();
        byId("ov-grid").focus();
      }
      showBanner(err.message);
    } finally {
      learnUi.busy = false;
    }
  }

  byId("btn-learn-view").addEventListener("click", offerPreview);
  byId("btn-learn-later").addEventListener("click", function () {
    if (learnUi.offer) learnUi.later.set(state.sessionId, Number(learnUi.offer.correcoes) || 0);
    offerRender();
    byId("ov-grid").focus();
  });
  byId("btn-learn-cancel").addEventListener("click", learnLeave);
  byId("btn-learn-apply").addEventListener("click", offerApply);
  /* F09-END */

  /* F33-BEGIN: whether what she did is saved on this computer. Every request that changes the
     ensaio is followed here; "Salvo" is only said after the program answered. */
  const SAVE_PATH = new RegExp("^/api/sessions/[^/]+/(?:"
    + "photos/[^/]+/(?:controls|autosave|left-out|follow-group|geometry|retry-read)|"
    + "left-out|retry-read|(?:selection|all)/apply|undo|redo-automatic|"
    + "relink/apply|groups/(?:merge|split|[^/]+/apply)|"
    + "regroup/apply|"  /* F31 */
    + "stacks/[^/]+/(?:choose|keep-all)|"
    + "learning/offer/apply|"  /* F09 */
    + "presets(?:/(?:import|retirar)|/[^/]+/(?:duplicate|favorite|remove|apply|photo))?)$");
  const LOST_TEXT = "Não foi possível falar com o programa. Confira se ele continua aberto.";
  const saveUi = {
    sid: null, pending: 0, waiters: [], failed: [], at: null, known: false, done: 0,
    retrying: false,
  };

  function saveTicket(path, method, payload) {
    if (method !== "POST" || !SAVE_PATH.test(path) || (payload && payload.simular)) return null;
    saveUi.pending += 1;
    const ticket = {
      sid: state.sessionId, path: path, payload: payload, body: JSON.stringify(payload),
      auto: /\/autosave$/.test(path), before: saveUi.at, done: saveUi.done,
    };
    saveRender();
    return ticket;
  }

  function saveSame(a, b) {
    return a.path === b.path && a.body === b.body;
  }

  /* outcome: "ok", "refused" (a rule said no), "server" (said it was not written) or "lost". */
  function saveClose(ticket, outcome, res) {
    if (!ticket) return;
    saveUi.pending -= 1;
    if (ticket.sid === saveUi.sid) {
      const others = saveUi.failed.filter(function (job) { return !saveSame(job, ticket); });
      if (outcome === "ok") {
        saveUi.done += 1;
        saveUi.failed = others;
        saveUi.known = true;
        const at = saveTimeOf(res);
        if (at) saveTime(at);
        else if (!ticket.auto && saveUi.at) saveAskTime(ticket.sid);
      } else if ((outcome === "server" || outcome === "lost") && !ticket.auto) {
        /* adjustments that failed are kept by the autosave itself */
        ticket.lost = outcome === "lost";
        saveUi.failed = others.concat([ticket]);
      }
    }
    if (!saveUi.pending) {
      const waiting = saveUi.waiters;
      saveUi.waiters = [];
      waiting.forEach(function (done) { done(); });
    }
    saveRender();
    renderAutosaveStatus();
  }

  function saveTimeOf(res) {
    if (!res) return null;
    const block = res.biblioteca || (res.state && res.state.biblioteca);
    return res.salvo_em || (block && block.salvo_em) || null;
  }

  function saveTime(at) {
    if (at && (!saveUi.at || at > saveUi.at)) saveUi.at = at;
  }

  async function saveEntry(sid) {
    const resp = await fetch("/api/library", {
      method: "GET", headers: { "X-Fotolote-Token": authKey },
    });
    if (!resp.ok) throw new Error(LOST_TEXT);
    const body = await resp.json();
    return (body.ensaios || []).find(function (item) { return item.id === sid; }) || null;
  }

  /* An answer without the time (the stacks, the models): the list of ensaios has it. */
  async function saveAskTime(sid) {
    try {
      const entry = await saveEntry(sid);
      if (entry && sid === saveUi.sid) {
        saveTime(entry.salvo_em);
        saveRender();
      }
    } catch (_e) {
      /* the previous time stays */
    }
  }

  function saveAdoptSession(newState) {
    if (saveUi.sid !== newState.session_id) {
      saveUi.sid = newState.session_id;
      saveUi.failed = [];
      saveUi.at = null;
      saveUi.known = false;
      crop.angleMoving = false;
    }
    if (newState.biblioteca) {
      saveUi.known = true;
      saveTime(newState.biblioteca.salvo_em);
    }
  }

  function saveMoving() {
    return Boolean(auto.touched && Object.keys(auto.touched.keys).length)
      || Boolean(crop.gesture || crop.angleMoving);
  }

  function saveClock(iso) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return "";
    return String(when.getHours()).padStart(2, "0") + ":"
      + String(when.getMinutes()).padStart(2, "0");
  }

  function saveSetText(el, text) {
    if (el.textContent !== text) el.textContent = text;  /* said once, not on every render */
  }

  function saveRender() {
    const open = Boolean(state.sessionId);
    byId("save-box").classList.toggle("hidden", !open);
    if (!open) return;
    switchFollow();
    const block = state.data && state.data.biblioteca;
    saveSetText(byId("session-name"), (block && block.nome) || "");
    byId("session-name").setAttribute("title", (block && block.nome) || "");
    const busy = auto.pending > 0 || saveUi.pending > 0;
    const failed = auto.failed.size > 0 || saveUi.failed.length > 0;
    let words = "";
    if (busy || (!failed && saveMoving())) {
      words = "Salvando…";
    } else if (failed) {
      words = "Não foi possível salvar";
    } else if (saveUi.at) {
      words = "Salvo neste computador às " + saveClock(saveUi.at);
    } else if (saveUi.known) {
      words = "Salvo neste computador";
    }
    saveSetText(byId("save-state"), words);
    byId("save-state").classList.toggle("save-failed", failed && !busy);
    byId("btn-save-retry").classList.toggle("hidden", !failed || busy);
  }

  function saveIdle() {
    if (!saveUi.pending) return Promise.resolve();
    return new Promise(function (resolve) { saveUi.waiters.push(resolve); });
  }

  /* Before leaving the ensaio: what she moved goes, the saves on their way end. True when
     nothing is left unsaved. */
  async function saveSettle() {
    autosaveFlush();
    await autosaveIdle();
    await saveIdle();
    await autosaveIdle();
    return !(auto.failed.size || saveUi.failed.length);
  }

  /* One mark per thing not saved, to tell what she already accepted from what is new. */
  function saveMarks() {
    return Array.from(auto.failed, function (entry) { return JSON.stringify(entry); })
      .concat(saveUi.failed.map(function (job) { return job.path + job.body; }));
  }

  function saveUnsavedWords() {
    const photos = auto.failed.size;
    const said = [];
    if (photos) {
      said.push(photos === 1
        ? "O ajuste de 1 foto ainda não foi guardado e vai se perder."
        : "Os ajustes de " + formatCount(photos) + " fotos ainda não foram guardados e vão "
          + "se perder.");
    }
    if (saveUi.failed.length) {
      said.push(photos
        ? "Outra mudança também não foi salva."
        : "A última mudança não foi salva e vai se perder.");
    }
    return said.join(" ");
  }

  /* The open ensaio as the program has it, without losing what is only on the screen. */
  async function saveReload(sid) {
    const fresh = await requestServer("/api/sessions/" + encodeURIComponent(sid), "GET");
    if (sid !== state.sessionId) return;
    const kept = auto.failed.has(state.selectedPhotoId) ? readSliders() : null;
    ingestSessionState(fresh);  /* DETALHE: what is not saved yet is laid over by detailPopulate */
    if (kept && auto.failed.has(state.selectedPhotoId)) populateSliders(kept);
  }

  /* The change was saved but the program could not send it back: never "not saved", never sent
     again. The ensaio is read once more; the failure handed to the caller only says so. */
  async function saveWritten(ticket, path, text) {
    saveClose(ticket, "ok");
    const sid = state.sessionId;
    let words = text;
    if (sid && path.indexOf("/api/sessions/" + encodeURIComponent(sid) + "/") === 0) {
      try {
        await saveReload(sid);
        words = "A mudança foi salva.";
      } catch (_e) {
        /* the words of the program stay: they ask her to reload the page */
      }
    }
    const failure = new Error(words);
    failure.saved = true;
    return failure;
  }

  /* Once each. A request whose answer was lost is only sent again when the program shows
     nothing was written since; one made before newer changes is never replayed over them. */
  async function saveRetry() {
    if (saveUi.retrying || !state.sessionId) return false;
    saveUi.retrying = true;
    const droppedBefore = auto.dropped;
    let leftBehind = false;
    const sid = state.sessionId;
    try {
      const doneBefore = saveUi.done;
      autosaveRetryAll();
      await autosaveIdle();
      const jobs = saveUi.failed.slice();
      let message = "";
      for (const job of jobs) {
        if (sid !== state.sessionId) return false;
        let replay = true;
        if (job.done !== doneBefore) {
          replay = false;
          message = "Depois da falha você fez outras mudanças. Para não passar por cima delas, "
            + "faça de novo a ação que não foi salva.";
        } else if (job.lost) {
          const entry = await saveEntry(sid);
          if (sid !== state.sessionId) return false;
          if (!entry || entry.salvo_em !== job.before) {
            replay = false;
            message = "A tela mostra agora o que está salvo. Confira: se a última mudança não "
              + "aparecer, faça de novo.";
            if (entry) saveTime(entry.salvo_em);
          }
        }
        if (!replay) {
          leftBehind = true;
          saveUi.failed = saveUi.failed.filter(function (other) { return other !== job; });
          continue;
        }
        try {
          await requestServer(job.path, "POST", job.payload);
        } catch (err) {
          message = err.message;
          if (saveUi.failed.some(function (other) { return saveSame(other, job); })) break;
          if (!err.saved) leftBehind = true;
          saveUi.failed = saveUi.failed.filter(function (other) { return other !== job; });
        }
      }
      if (jobs.length) await saveReload(sid);
      if (sid !== state.sessionId) return false;
      if (auto.dropped !== droppedBefore) {  /* an adjustment the program would not take */
        leftBehind = true;
        message = message
          || "Uma foto mudou em outro lugar e o ajuste não foi gravado. Confira e faça de novo.";
      }
      const left = saveUi.failed.length || auto.failed.size;
      showBanner(message || (left ? "" : "Pronto, está salvo."));
      return !left && !leftBehind;
    } catch (err) {
      showBanner(err.message);
      return false;
    } finally {
      saveUi.retrying = false;
      saveRender();
      renderAutosaveStatus();
    }
  }

  byId("btn-save-retry").addEventListener("click", saveRetry);
  /* F33-END */

  async function requestServer(path, method, payload, extra) {
    const headers = { "X-Fotolote-Token": authKey };
    const opts = Object.assign({ method: method || "GET", headers: headers }, extra || {});
    if (payload !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    /* F33: followed from before the wait, so nothing says "Salvo" meanwhile */
    const ticket = saveTicket(path, opts.method, payload);
    /* F25: an action never overtakes an adjustment that is still being saved. */
    if (auto.pending && opts.method !== "GET" && !/\/autosave$/.test(path)) await autosaveIdle();
    if (ticket) ticket.before = saveUi.at;
    let resp;
    try {
      resp = await fetch(path, opts);
    } catch (_e) {
      saveClose(ticket, "lost");
      throw new Error(LOST_TEXT);
    }
    if (!resp.ok) {
      let msg = "Não foi possível concluir esta ação.";
      let unsaved = false;
      let written = false;
      try {
        const errObj = await resp.json();
        if (errObj && errObj.erro) {
          msg = errObj.erro;
        }
        unsaved = Boolean(errObj && errObj.nao_salvo);
        written = Boolean(errObj && errObj.ja_salvo);
      } catch (_e) {
        /* ignore parse issues */
      }
      if (written) throw await saveWritten(ticket, path, msg);  /* F33 */
      saveClose(ticket, unsaved ? "server" : resp.status >= 500 ? "lost" : "refused");  /* F33 */
      const failure = new Error(msg);
      failure.status = resp.status;
      originNoticeFrom(failure);
      throw failure;
    }
    originBackFrom(path, opts.method);
    let answer;
    try {
      answer = await resp.json();
    } catch (_e) {
      saveClose(ticket, "lost");
      throw new Error(LOST_TEXT);
    }
    saveClose(ticket, "ok", answer);  /* F33 */
    return answer;
  }

  async function fetchImageBlob(sourceId, variant, revId, signal, size, low) {
    const path = "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/preview/" + encodeURIComponent(sourceId)
      + "?variant=" + encodeURIComponent(variant)
      + "&rev=" + encodeURIComponent(String(revId || 0))
      + (size ? "&size=" + encodeURIComponent(size) : "");
    const opts = { headers: { "X-Fotolote-Token": authKey } };
    if (signal) opts.signal = signal;
    if (low) opts.priority = "low";  /* TELA-RAPIDA: a picture asked ahead never overtakes */
    const resp = await fetch(path, opts);
    if (!resp.ok) {
      return null;
    }
    return resp.blob();
  }

  /* TELA-RAPIDA-BEGIN: the draft can be called off, and a draft replaced by a newer one (409)
     says so instead of failing. */
  const DRAFT_REPLACED = { replaced: true };

  /* REPARO-RASCUNHO: only a slider draft (`lastCounts`) may be dropped for a newer one; the
     crop picture and the preview of an alert fix are always drawn. */
  async function requestDraftBlob(sourceId, draftControls, signal, lastCounts) {
    const path = "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/preview/" + encodeURIComponent(sourceId);
    const body = { controls: draftControls };
    if (lastCounts) body.ultimo_vale = true;
    const opts = {
      method: "POST",
      headers: {
        "X-Fotolote-Token": authKey,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    };
    if (signal) opts.signal = signal;
    const resp = await fetch(path, opts);
    if (resp.status === 409) return DRAFT_REPLACED;
    if (!resp.ok) {
      return null;
    }
    return resp.blob();
  }

  /* Pictures already seen stay in the page: the adjusted one by photo, revision and controls,
     the original by photo (it never changes). A picture asked ahead is shared, never asked
     twice. */
  const PREVIEW_CACHE_LIMIT = 12;
  const previewCache = { sessionId: null, blobs: new Map(), ahead: new Map() };

  function previewKey(photo, variant) {
    if (variant === "before") return photo.id + "|before";
    return [
      photo.id, photo.recipe_revision_id || 0, variant,
      JSON.stringify(photo.controls || {}), JSON.stringify(photo.geometria || null),
    ].join("|");
  }

  function previewCacheFor() {
    if (previewCache.sessionId !== state.sessionId) {
      previewCache.sessionId = state.sessionId;
      previewCache.blobs = new Map();
      previewCache.ahead = new Map();
    }
    return previewCache;
  }

  function previewCachePut(key, blob) {
    const c = previewCacheFor();
    c.blobs.delete(key);
    c.blobs.set(key, blob);
    while (c.blobs.size > PREVIEW_CACHE_LIMIT) c.blobs.delete(c.blobs.keys().next().value);
  }

  function previewCacheHit(key) {
    const c = previewCacheFor();
    const blob = c.blobs.get(key);
    if (!blob) return null;
    c.blobs.delete(key);
    c.blobs.set(key, blob);
    return blob;
  }

  async function previewBlob(photo, variant, signal) {
    const key = previewKey(photo, variant);
    const hit = previewCacheHit(key);
    if (hit) return hit;
    const c = previewCacheFor();
    const ahead = c.ahead.get(key);
    if (ahead) {
      const got = await ahead;
      if (got) return got;
    }
    const sid = state.sessionId;
    const blob = await fetchImageBlob(photo.id, variant, photo.recipe_revision_id, signal);
    if (blob && sid === state.sessionId) previewCachePut(key, blob);
    return blob;
  }

  /* Quietly asks for a picture she will likely want next. */
  function previewAhead(photo, variant) {
    if (!photo || !photo.readable || !state.sessionId) return;
    const key = previewKey(photo, variant);
    const c = previewCacheFor();
    if (c.blobs.has(key) || c.ahead.has(key)) return;
    const sid = state.sessionId;
    const job = fetchImageBlob(photo.id, variant, photo.recipe_revision_id, undefined, null, true)
      .then(function (blob) {
        if (blob && sid === state.sessionId) previewCachePut(key, blob);
        return blob;
      })
      .catch(function () { return null; })
      .then(function (blob) {
        if (previewCache.ahead.get(key) === job) previewCache.ahead.delete(key);
        return blob;
      });
    c.ahead.set(key, job);
  }

  /* The next and the previous photo of the line she is walking through. */
  function previewAheadNeighbours(photo) {
    if (!photo || viewerHeld) return;
    const seq = stepPhotoSequence();
    const at = seq.indexOf(photo.id);
    if (at < 0) return;
    const map = photosMap();
    [seq[at + 1], seq[at - 1]].forEach(function (id, i) {
      const other = id ? map[id] : null;
      if (!other) return;
      /* Without the small strip pictures the strip already asks for the adjusted one. */
      if (strip.smallThumbs) previewAhead(other, "after");
      /* The bench of step 2 shows the original too: the next photo gets it ahead. */
      if (i === 0 && state.currentStep === 2) previewAhead(other, "before");
    });
  }
  /* TELA-RAPIDA-END */

  async function fetchDraftImageBlob(sourceId, draftControls, signal) {
    const out = await requestDraftBlob(sourceId, draftControls, signal);
    return out === DRAFT_REPLACED ? null : out;
  }

  function formatDuration(totalSeconds) {
    const secs = Math.max(0, Math.round(totalSeconds || 0));
    const mins = Math.floor(secs / 60);
    const rem = secs % 60;
    return String(mins).padStart(2, "0") + ":" + String(rem).padStart(2, "0");
  }

  /* TELA-RAPIDA: built once per list of photos (a new state, or one photo replaced in it). */
  const photosMemo = { list: null, size: -1, map: {} };

  function photosMemoDrop() {
    photosMemo.list = null;
  }

  function photosMap() {
    const list = state.data && state.data.photos ? state.data.photos : null;
    if (list && photosMemo.list === list && photosMemo.size === list.length) return photosMemo.map;
    const map = {};
    if (list) {
      list.forEach(function (p) {
        map[p.id] = p;
      });
    }
    photosMemo.list = list;
    photosMemo.size = list ? list.length : -1;
    photosMemo.map = map;
    return map;
  }

  function currentPhoto() {
    const map = photosMap();
    return state.selectedPhotoId ? (map[state.selectedPhotoId] || null) : null;
  }

  function visibleStepPhoto() {
    if (state.currentStep === 3 && !filteredReviewPhotos().length) {
      return null;
    }
    return currentPhoto();
  }

  function currentGroup() {
    if (!state.data || !state.data.groups.length) {
      return null;
    }
    return state.data.groups.find(function (g) {
      return g.id === state.selectedGroupId;
    }) || state.data.groups[0];
  }

  function syncPhotoContext(photo, syncSliders) {
    if (!photo) {
      return;
    }
    if (state.selectedPhotoId !== photo.id) draftDirty = false;
    state.selectedPhotoId = photo.id;
    if (photo.group_id) {
      state.selectedGroupId = photo.group_id;
    }
    if (syncSliders !== false && photo.controls) {
      populateSliders(photo.controls);
      detailPopulate(photo);  /* DETALHE */
    }
  }

  function ensureReadableStep2Photo(forceSyncSliders) {
    if (!state.data) {
      return;
    }
    const photo = currentPhoto();
    if (photo && photo.readable) {
      syncPhotoContext(photo, Boolean(forceSyncSliders));
      return;
    }
    const map = photosMap();
    const grp = currentGroup();
    let fallback = null;
    if (grp) {
      for (let i = 0; i < grp.member_ids.length; i += 1) {
        const cand = map[grp.member_ids[i]];
        if (cand && cand.readable) {
          fallback = cand;
          break;
        }
      }
    }
    if (!fallback) {
      fallback = state.data.photos.find(function (p) { return p.readable; }) || null;
    }
    if (fallback) {
      syncPhotoContext(fallback, true);
    }
  }

  function readSliders() {
    return {
      exposure_ev: parseFloat(byId("ctrl-exposure").value) || 0,
      highlights: -(parseInt(byId("ctrl-highlights").value, 10) || 0) / 100,
      shadows: (parseInt(byId("ctrl-shadows").value, 10) || 0) / 100,
      whites: (parseInt(byId("ctrl-whites").value, 10) || 0) / 100,
      blacks: (parseInt(byId("ctrl-blacks").value, 10) || 0) / 100,
      temperature: (parseInt(byId("ctrl-temperature").value, 10) || 0) / 100,
      bw: Boolean(state.bw),
    };
  }

  function populateSliders(controls) {
    const c = controls || {};
    const ev = Number(c.exposure_ev || 0);
    const hiRaw = -Math.round(Number(c.highlights || 0) * 100);
    const hi = hiRaw === 0 ? 0 : hiRaw;
    const sh = Math.round(Number(c.shadows || 0) * 100);
    const wh = Math.round(Number(c.whites || 0) * 100);
    const bl = Math.round(Number(c.blacks || 0) * 100);
    const tp = Math.round(Number(c.temperature || 0) * 100);
    state.bw = Boolean(c.bw);

    byId("ctrl-exposure").value = String(ev);
    byId("out-exposure").textContent = (ev >= 0 ? "+" : "") + ev.toFixed(2);
    byId("ctrl-highlights").value = String(hi);
    byId("out-highlights").textContent = String(hi);
    byId("ctrl-shadows").value = String(sh);
    byId("out-shadows").textContent = String(sh);
    byId("ctrl-whites").value = String(wh);
    byId("out-whites").textContent = String(wh);
    byId("ctrl-blacks").value = String(bl);
    byId("out-blacks").textContent = String(bl);
    byId("ctrl-temperature").value = String(tp);
    byId("out-temperature").textContent = String(tp) + " relativo";

    const bwBtn = byId("btn-bw-toggle");
    bwBtn.setAttribute("aria-pressed", state.bw ? "true" : "false");
    bwBtn.textContent = state.bw ? "Preto e Branco: Ligado" : "Preto e Branco: Desligado";
  }

  function scheduleDraftPreview() {
    /* F25: the light controls save themselves; only a turn not yet saved holds A and R. */
    draftDirty = false;
    proposalReady = false;
    const reqSeq = ++viewerRequestSeq;
    draftRun.lastSeq = reqSeq;  /* TELA-RAPIDA */
    updateDecisionButtons();
    showBanner(draftDirty ? decisionBlockedMessage() : "");
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    const photo = currentPhoto();
    const controls = draftControls();
    loupeSync();  /* DETALHE */
    draftDebounceTimer = setTimeout(function () {
      draftDebounceTimer = null;
      if (!photo || !photo.readable || !state.sessionId || state.currentStep !== 2 || reqSeq !== viewerRequestSeq) {
        draftSettled();
        return;
      }
      /* TELA-RAPIDA: one draft on its way at a time; what waits is only the last position. */
      draftRun.next = { photo: photo, controls: controls, reqSeq: reqSeq, nav: draftRun.nav };
      if (!draftRun.busy) draftPump();
      else draftSettled();
    }, 110);
  }

  /* TELA-RAPIDA-BEGIN: drafts go one by one; a new photo or step calls off the one on its way. */
  const draftRun = { busy: false, next: null, ctrl: null, nav: 0, lastSeq: 0 };

  function draftCallOff() {
    draftRun.nav += 1;
    draftRun.next = null;
    if (draftRun.ctrl) draftRun.ctrl.abort();
    draftRun.ctrl = null;
  }

  async function draftPump() {
    while (draftRun.next) {
      const job = draftRun.next;
      draftRun.next = null;
      if (job.nav !== draftRun.nav) continue;
      draftRun.busy = true;
      draftLoading += 1;
      try {
        await draftRender(job);
      } finally {
        draftLoading -= 1;
        draftRun.busy = false;
      }
    }
    draftSettled();
  }

  async function draftRender(job) {
    const photo = job.photo;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    draftRun.ctrl = ctrl;
    try {
      const blob = await requestDraftBlob(
        photo.id, job.controls, ctrl ? ctrl.signal : undefined, true
      );
      if (blob === DRAFT_REPLACED || job.nav !== draftRun.nav) return;
      const latest = job.reqSeq === viewerRequestSeq;
      if (!latest && (!blob || state.selectedPhotoId !== photo.id
          || viewerRequestSeq !== draftRun.lastSeq)) return;
      /* A position she already passed still shows while the last one is on its way. */
      const seq = latest ? job.reqSeq : viewerRequestSeq;
      if (await decodeImage("after", "img-after", blob, seq, photo.id)) {
        applyTransformToImages();
        if (!latest) return;
        viewerBusy(false);
        proposalReady = true;
        updateDecisionButtons();
        if (slotPhoto.before !== photo.id) {
          /* She moved a control before the original arrived: nothing else will ask for it. */
          const saved = photosMap()[photo.id] || photo;
          const before = await previewBlob(saved, "before");
          if (before && job.reqSeq === viewerRequestSeq) {
            setSlotImage("before", byId("img-before"), before);
            slotPhoto.before = photo.id;
            applyTransformToImages();
          }
        }
      }
    } catch (_err) {
      if (job.reqSeq === viewerRequestSeq && job.nav === draftRun.nav) {
        viewerBusy(false);
        clearImages();
        showBanner(originUnavailable()
          ? "Sem a pasta das fotos não dá para mostrar a foto com o ajuste. "
            + "Use Localizar pasta."
          : "Falha ao carregar a prévia. Mexa de novo no controle ou abra a foto outra vez.");
      }
    } finally {
      if (draftRun.ctrl === ctrl) draftRun.ctrl = null;
    }
  }
  /* TELA-RAPIDA-END */

  /* The viewer places every photo itself (see VIEWER-ZOOM): kept as the one name callers use. */
  function applyTransformToImages() {
    viewerLayout();
  }

  function updateCompareLayout() {
    const stage = byId("step2-stage");
    const paneBefore = byId("pane-before");
    const paneAfter = byId("pane-after");
    if (state.sideBySide) {
      stage.classList.add("side-by-side");
      paneBefore.classList.remove("hidden");
      paneAfter.classList.remove("hidden");
    } else {
      stage.classList.remove("side-by-side");
      if (state.showBeforeOnly) {
        paneBefore.classList.remove("hidden");
        paneAfter.classList.add("hidden");
      } else {
        paneBefore.classList.add("hidden");
        paneAfter.classList.remove("hidden");
      }
    }
    byId("step3-view-tag").textContent = state.showBeforeOnly ? "Original" : "Com ajustes";
    updateDecisionButtons();
    viewerLayout();  /* the side now on show is placed (and its detail asked) at once */
  }

  function setStep(stepNum) {
    if (stepNum !== state.currentStep && navLocked()) return;
    autosaveFlush();
    cropClose(false);
    loupeClose(false);  /* DETALHE */
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    draftDebounceTimer = null;
    draftCallOff();  /* TELA-RAPIDA */
    draftSettled();
    draftDirty = false;
    proposalReady = false;
    ++viewerRequestSeq;
    viewerBusy(false);  /* TELA-RAPIDA: the screen it waited for is gone */
    /* Photos marked in one step would stay marked, out of sight, in the list of another. */
    if (stepNum !== state.currentStep && sel.ids.size > 1) sel.ids = new Set();
    state.currentStep = stepNum;
    if (stepNum !== 2) learnUi.away = true;  /* F09 */
    if (stepNum === 3) state.reviewFilter = "stacks";  /* F26: step 3 only holds similar photos */
    if (stepNum !== 3) leaveStacks();
    if (stepNum === 2) {
      ensureReadableStep2Photo(true);
    }
    document.querySelectorAll(".step-btn").forEach(function (btn) {
      const s = parseInt(btn.getAttribute("data-step"), 10);
      btn.classList.toggle("active", s === stepNum);
    });
    showBanner("");
    hideApplyLimitLink();
    if (stepNum === 1) libRefresh();  /* F33 */
    if (stepNum === 4) {
      prepareExportStep();
    }
    [1, 2, 3, 4].forEach(function (n) {
      byId("step-" + n).classList.toggle("hidden", n !== stepNum);
    });
    renderAll();
    if (stepNum === 3 && state.reviewFilter === "stacks") enterStacks();
    if (stepNum === 2) legacyLeftOutNotice();
  }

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
          previewBlob(photo, "after", signal),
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
      applyTransformToImages();
      seenWatch();  /* F09 */
      previewAheadNeighbours(photo);  /* TELA-RAPIDA */
    } catch (_err) {
      if (reqSeq !== viewerRequestSeq) return;
      proposalReady = false;
      viewerBusy(false);
      clearImages();
      showBanner("Falha ao carregar a prévia. Tente abrir a foto novamente.");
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

  async function sendLeftOut(photo, out) {
    if (!photo || !photo.readable || !state.sessionId) return;
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/photos/" + encodeURIComponent(photo.id) + "/left-out",
        "POST",
        { fora: out, recipe_revision_id: photo.recipe_revision_id }
      );
      ingestSessionState(res.state || res);
      showBanner(out
        ? "Esta foto ficou fora da gravação. Use X de novo para voltar a gravar."
        : "Esta foto voltou para a gravação.");
    } catch (err) {
      showBanner(err.message);
    }
  }

  async function toggleLeaveOutCurrent() {
    if (stacksMode()) return;
    autosaveFlush();
    await autosaveIdle();
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable) return;
    const blocked = alertsHoldMessage() || autosaveHoldMessage();
    if (blocked) { showBanner(blocked); return; }  /* an unsaved adjustment must not be lost */
    await sendLeftOut(photo, !photo.left_out);
  }

  /* "Voltar a seguir o grupo": the photo gets the next "Aplicar a este grupo" again. */
  async function followGroupAgain() {
    const photo = currentPhoto();
    if (!photo || !state.sessionId || !photo.is_exception) return;
    autosaveFlush();
    await autosaveIdle();
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/photos/" + encodeURIComponent(photo.id) + "/follow-group",
        "POST",
        { recipe_revision_id: photo.recipe_revision_id }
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
    const seq = stepPhotoSequence();
    if (!seq.length || navLocked()) {
      return;
    }
    const idx = seq.indexOf(state.selectedPhotoId);
    const nextIdx = idx < 0 ? 0 : Math.min(Math.max(idx + delta, 0), seq.length - 1);
    selCollapse(seq[nextIdx]);
    selectPhoto(seq[nextIdx]);
  }

  function navigateToEdge(last) {
    const seq = stepPhotoSequence();
    if (seq.length && !navLocked()) {
      selCollapse(seq[last ? seq.length - 1 : 0]);
      selectPhoto(seq[last ? seq.length - 1 : 0]);
    }
  }

  /* FILMSTRIP-UI-BEGIN: tira de fotos, o único jeito de trocar de foto nos passos 2 e 3 */
  const STRIP_SLOT = 88;
  const STRIP_MARGIN = 6;
  const STRIP_DEFAULT_WIDTH = 1280;
  const STRIP_THUMB_LIMIT = 400;
  const STRIP_THUMB_PARALLEL = 4;
  const STRIP_WHEEL_LINE = 40;
  const STRIP_FILTER_NAMES = {
    all: "Todas as fotos",
  };
  const strip = {
    sessionId: null,
    ids: [],
    map: {},
    drawn: "",
    revealed: "",
    nodes: new Map(),
    thumbs: new Map(),
    waiting: new Map(),
    wanted: {},
    queue: [],
    active: 0,
    epoch: 0,
    framePending: false,
    smallThumbs: true,
    smallSeen: false,
  };

  /* The only place that knows where a thumbnail comes from: the small picture made for
     the strip, or the full preview when this program does not offer the small one. */
  function thumbPath(photoId, revision, small) {
    const base = "/api/sessions/" + encodeURIComponent(state.sessionId);
    const rev = encodeURIComponent(String(revision || 0));
    if (small) {
      return base + "/photos/" + encodeURIComponent(photoId) + "/thumb?rev=" + rev;
    }
    return base + "/preview/" + encodeURIComponent(photoId) + "?variant=after&rev=" + rev;
  }

  function fetchStripThumb(job) {
    const small = strip.smallThumbs;
    return fetch(thumbPath(job.photoId, job.rev, small), {
      headers: { "X-Fotolote-Token": authKey },
      priority: "low",
    }).then(function (resp) {
      if (resp && resp.ok) {
        if (small) strip.smallSeen = true;
        return resp.blob();
      }
      if (small && resp && resp.status === 404 && !strip.smallSeen) {
        strip.smallThumbs = false;
        return fetchStripThumb(job);
      }
      return null;
    });
  }

  function resetStripForSession(sessionId) {
    ++strip.epoch;
    strip.sessionId = sessionId;
    strip.thumbs.forEach(function (url) { URL.revokeObjectURL(url); });
    strip.thumbs.clear();
    strip.waiting.clear();
    strip.nodes.clear();
    strip.queue = [];
    strip.wanted = {};
    strip.drawn = "";
    strip.revealed = "";
  }

  function pumpStripThumbs() {
    while (strip.active < STRIP_THUMB_PARALLEL && strip.queue.length) {
      const job = strip.queue.shift();
      if (job.epoch !== strip.epoch) continue;
      if (!strip.wanted[job.key]) {
        /* She moved on before its turn: skip it, a later draw asks again if needed. */
        strip.waiting.delete(job.key);
        continue;
      }
      strip.active += 1;
      fetchStripThumb(job)
        .then(function (blob) {
          if (job.epoch !== strip.epoch || !blob) return;
          const url = URL.createObjectURL(blob);
          strip.thumbs.set(job.key, url);
          (strip.waiting.get(job.key) || []).forEach(function (img) { img.src = url; });
        })
        .catch(function () {
          /* a missing thumbnail never blocks the photo */
        })
        .then(function () {
          strip.active -= 1;
          if (job.epoch === strip.epoch) strip.waiting.delete(job.key);
          pumpStripThumbs();
        });
    }
  }

  function loadStripThumb(img, photo) {
    const key = photo.id + "|" + photo.recipe_revision_id;
    if (strip.thumbs.has(key)) {
      img.src = strip.thumbs.get(key);
      return;
    }
    const waiting = strip.waiting.get(key);
    if (waiting) {
      waiting.push(img);
      return;
    }
    strip.waiting.set(key, [img]);
    strip.queue.push({
      key: key, photoId: photo.id, rev: photo.recipe_revision_id, epoch: strip.epoch,
    });
  }

  function trimStripThumbs() {
    if (strip.thumbs.size <= STRIP_THUMB_LIMIT) return;
    Array.from(strip.thumbs.keys()).forEach(function (key) {
      if (!strip.wanted[key]) {
        URL.revokeObjectURL(strip.thumbs.get(key));
        strip.thumbs.delete(key);
      }
    });
  }

  function stripMarks(photo) {
    const marks = [];
    if (photo.is_reference) {
      marks.push(["film-mark film-mark-ref", "i-star", "Foto de referência do grupo"]);
    }

    if (photo.is_exception) {
      marks.push(["film-mark film-mark-single", "i-pencil", "Tem ajuste só dela"]);
    }
    if (photo.left_out) {
      marks.push(["film-mark film-mark-out", "i-close", "Fora da gravação"]);
    }
    if (photo.geometria) {
      marks.push(["film-mark film-mark-geo", "i-rotate", "Foto cortada ou girada"]);
    }
    return marks;
  }

  function makeStripThumb(photo, index, current, marks) {
    const node = document.createElement("div");
    node.className = "film-thumb" + (current ? " current" : "")
      + (selShowsInStrip(photo.id) ? " selected" : "")
      + (photo.left_out ? " left-out" : "")
      + (photo.readable ? "" : " unreadable");
    node.id = "film-" + photo.id;
    node.setAttribute("role", "option");
    node.setAttribute("data-photo", photo.id);
    node.setAttribute("aria-selected", current ? "true" : "false");
    const words = marks.map(function (m) { return m[2].toLowerCase(); });
    node.setAttribute("aria-label", [photo.filename].concat(words).join(", "));
    node.title = photo.filename;
    node.style.left = (index * STRIP_SLOT) + "px";
    if (photo.readable) {
      const img = document.createElement("img");
      img.alt = "";
      img.draggable = false;
      node.appendChild(img);
      loadStripThumb(img, photo);
    } else {
      node.appendChild(makeEl("span", "sem leitura", "film-missing"));
    }
    if (marks.length) {
      const row = makeEl("span", undefined, "film-marks");
      marks.forEach(function (m) { row.appendChild(markNode(m)); });
      node.appendChild(row);
    }
    node.addEventListener("click", function (ev) { stripClick(photo.id, ev); });
    return node;
  }

  function stripMetrics() {
    const box = byId("filmstrip");
    const width = Number(box.clientWidth) || STRIP_DEFAULT_WIDTH;
    const maxLeft = Math.max(0, strip.ids.length * STRIP_SLOT - width);
    const left = Math.min(Math.max(Number(box.scrollLeft) || 0, 0), maxLeft);
    return { box: box, width: width, maxLeft: maxLeft, left: left };
  }

  /* Draws only the thumbnails around what is visible; the rest of the track stays empty. */
  function drawStrip() {
    strip.framePending = false;
    if (byId("filmstrip-bar").classList.contains("hidden")) return;
    const m = stripMetrics();
    const ids = strip.ids;
    const first = Math.max(0, Math.floor(m.left / STRIP_SLOT) - STRIP_MARGIN);
    const last = Math.min(
      ids.length - 1, Math.ceil((m.left + m.width) / STRIP_SLOT) + STRIP_MARGIN
    );
    const plan = [];
    const wanted = {};
    for (let i = first; i <= last; i += 1) {
      const photo = strip.map[ids[i]];
      const current = photo.id === state.selectedPhotoId;
      const marks = stripMarks(photo);
      const signature = [
        i, photo.id, photo.recipe_revision_id, current ? 1 : 0, photo.readable ? 1 : 0,
        selShowsInStrip(photo.id) ? 1 : 0,
        photo.filename, pendingAlerts(photo).join("/"),
        marks.map(function (x) { return x[1]; }).join(""),
      ].join("|");
      wanted[photo.id + "|" + photo.recipe_revision_id] = true;
      plan.push({ photo: photo, index: i, current: current, marks: marks, signature: signature });
    }
    strip.wanted = wanted;
    const drawn = plan.map(function (x) { return x.signature; }).join("\n");
    if (drawn === strip.drawn) {
      pumpStripThumbs();
      return;
    }
    strip.drawn = drawn;
    const track = byId("filmstrip-track");
    const kept = new Map();
    track.innerHTML = "";
    plan.forEach(function (item) {
      const old = strip.nodes.get(item.photo.id);
      const node = old && old.signature === item.signature
        ? old.node
        : makeStripThumb(item.photo, item.index, item.current, item.marks);
      kept.set(item.photo.id, { signature: item.signature, node: node });
      track.appendChild(node);
    });
    strip.nodes = kept;
    const openId = state.selectedPhotoId;
    m.box.setAttribute("aria-activedescendant", kept.has(openId) ? "film-" + openId : "");
    trimStripThumbs();
    pumpStripThumbs();
  }

  function scheduleStripDraw() {
    if (typeof requestAnimationFrame !== "function") {
      drawStrip();
      return;
    }
    if (strip.framePending) return;
    strip.framePending = true;
    requestAnimationFrame(drawStrip);
  }

  /* Brings the open photo into view, with one neighbour showing on each side. */
  function revealStripPhoto(index) {
    const m = stripMetrics();
    const start = index * STRIP_SLOT;
    let left = m.left;
    if (start - STRIP_SLOT < left) {
      left = start - STRIP_SLOT;
    } else if (start + 2 * STRIP_SLOT > left + m.width) {
      left = start + 2 * STRIP_SLOT - m.width;
    }
    m.box.scrollLeft = Math.min(Math.max(left, 0), m.maxLeft);
  }

  function renderStripHead(index) {
    const total = strip.ids.length;
    const inGroups = state.currentStep === 2;
    byId("filmstrip-groups").classList.toggle("hidden", !inGroups);
    let label = STRIP_FILTER_NAMES[state.reviewFilter] || "";
    if (inGroups) {
      const groups = state.data.groups;
      const grp = currentGroup();
      const at = grp ? groups.findIndex(function (g) { return g.id === grp.id; }) : -1;
      label = grp
        ? "Grupo " + (at + 1) + " de " + formatCount(groups.length) + " · " + grp.camera_label
        : "";
      byId("btn-strip-group-prev").disabled = at <= 0;
      byId("btn-strip-group-next").disabled = at < 0 || at >= groups.length - 1;
    }
    byId("filmstrip-label").textContent = label;
    let count = "Nenhuma foto neste filtro";
    if (total && index >= 0) {
      count = "Foto " + formatCount(index + 1) + " de " + formatCount(total);
    } else if (total) {
      count = formatCount(total) + (total === 1 ? " foto" : " fotos");
    }
    byId("filmstrip-count").textContent = count;
  }

  function renderFilmstrip() {
    const bar = byId("filmstrip-bar");
    const shown = Boolean(state.data && state.sessionId)
      && (state.currentStep === 2 || state.currentStep === 3) && !stacksMode()
      && !ovGridActive();
    bar.classList.toggle("hidden", !shown);
    renderSelectionBar();
    if (!shown) {
      return;
    }
    strip.map = photosMap();
    strip.ids = stepPhotoSequence().filter(function (id) { return Boolean(strip.map[id]); });
    const index = strip.ids.indexOf(state.selectedPhotoId);
    renderStripHead(index);
    byId("filmstrip-track").style.width = (strip.ids.length * STRIP_SLOT) + "px";
    const where = [
      state.currentStep, state.currentStep === 2 ? state.selectedGroupId : state.reviewFilter,
      strip.ids.length, strip.ids[0], state.selectedPhotoId,
    ].join("|");
    if (index >= 0 && where !== strip.revealed) {
      revealStripPhoto(index);
    }
    strip.revealed = where;
    drawStrip();
  }

  function stepGroup(delta) {
    const grp = currentGroup();
    if (!grp || !state.data) {
      return;
    }
    const groups = state.data.groups;
    const target = groups[groups.findIndex(function (g) { return g.id === grp.id; }) + delta];
    if (target) {
      openGroupFromList(target);
    }
  }

  /* Changing group takes the marks off the photos of the other one, and says so. */
  function openGroupFromList(group) {
    if (navLocked()) return;
    const marked = sel.ids.size;
    openGroup(group);
    if (marked > 1) showBanner(selDroppedText(marked));
  }

  byId("btn-strip-group-prev").addEventListener("click", function () { stepGroup(-1); });
  byId("btn-strip-group-next").addEventListener("click", function () { stepGroup(1); });
  byId("filmstrip").addEventListener("scroll", scheduleStripDraw);
  byId("filmstrip").addEventListener("wheel", function (ev) {
    const m = stripMetrics();
    const sideways = Math.abs(Number(ev.deltaX) || 0) > Math.abs(Number(ev.deltaY) || 0);
    let delta = Number(sideways ? ev.deltaX : ev.deltaY) || 0;
    if (ev.deltaMode === 1) delta *= STRIP_WHEEL_LINE;
    if (!delta) return;
    ev.preventDefault();
    m.box.scrollLeft = Math.min(Math.max(m.left + delta, 0), m.maxLeft);
    scheduleStripDraw();
  }, { passive: false });
  window.addEventListener("resize", scheduleStripDraw);
  /* FILMSTRIP-UI-END */

  /* BENCH-UI-BEGIN: seções que abrem e fecham e painel esquerdo que se recolhe */
  const SECTIONS_KEY = "fotolote.secoes";
  const LEFT_PANEL_KEY = "fotolote.painelEsquerdo";
  const SECTION_IDS = ["sec-light", "sec-detail", "presets-panel", "sec-color", "sec-crop"];
  const LEFT_PANEL_NAMES = { 2: "os grupos" };

  /* Remembering is a comfort: a browser that refuses storage must not break the screen. */
  function readStored(key) {
    try {
      return localStorage.getItem(key);
    } catch (_e) {
      return null;
    }
  }

  function writeStored(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (_e) {
      /* nothing to do: the choice lasts only until the page is closed */
    }
  }

  function storedSections() {
    try {
      const parsed = JSON.parse(readStored(SECTIONS_KEY) || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_e) {
      return {};
    }
  }

  function setLeftCollapsed(collapsed) {
    [2].forEach(function (n) {
      byId("step-" + n).classList.toggle("left-collapsed", collapsed);
      const button = byId("btn-left-toggle-" + n);
      const words = (collapsed ? "Mostrar " : "Esconder ") + LEFT_PANEL_NAMES[n];
      button.setAttribute("aria-expanded", collapsed ? "false" : "true");
      button.setAttribute("aria-label", words);
      button.setAttribute("title", words);
    });
  }

  (function wireBench() {
    const saved = storedSections();
    SECTION_IDS.forEach(function (id) {
      const section = byId(id);
      if (typeof saved[id] === "boolean") section.open = saved[id];
      section.addEventListener("toggle", function () {
        const next = storedSections();
        next[id] = Boolean(section.open);
        writeStored(SECTIONS_KEY, JSON.stringify(next));
      });
    });
    let collapsed = readStored(LEFT_PANEL_KEY) === "fechado";
    setLeftCollapsed(collapsed);
    [2].forEach(function (n) {
      byId("btn-left-toggle-" + n).addEventListener("click", function () {
        collapsed = !collapsed;
        setLeftCollapsed(collapsed);
        writeStored(LEFT_PANEL_KEY, collapsed ? "fechado" : "aberto");
        /* F37: the keyboard stays on the button, never inside the panel that closed. */
        byId("btn-left-toggle-" + n).focus();
        benchRelayout();
      });
    });
  })();
  /* F37: the photo gained or lost room: the same work a resize of the window does. */
  function benchRelayout() {
    viewerLayout();
    loupeResized();
    if (!crop.open) return;
    cropLayout();
    cropRender();
  }
  /* BENCH-UI-END */

  /* F37-BEGIN: one of the drawings of the sprite in index.html */
  function iconNode(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#" + name);
    svg.appendChild(use);
    return svg;
  }

  function markNode(mark) {
    const node = makeEl("span", undefined, mark[0]);
    node.setAttribute("role", "img");
    node.setAttribute("aria-label", mark[2]);
    node.setAttribute("title", mark[2]);
    node.appendChild(iconNode(mark[1]));
    return node;
  }
  /* F37-END */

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
  };
  const AUTOSAVE_ALL = "zerar";
  const AUTOSAVE_SEVERAL = "varios";
  const DRAFT_WAIT_MS = 3000;
  const auto = {
    tail: Promise.resolve(), pending: 0, touched: null, epoch: 0, phase: "idle",
    failed: new Map(), why: "", waiting: [], banner: "", dropped: 0,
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
    if (count === 1 && auto.failed.has(state.selectedPhotoId)) {
      return [AUTOSAVE_WORDS.failed, auto.why, AUTOSAVE_RETRY].filter(Boolean).join(" ");
    }
    const said = count === 1
      ? "1 foto está com ajuste ainda não guardado."
      : formatCount(count) + " fotos estão com ajuste ainda não guardado.";
    return [said, auto.why, AUTOSAVE_RETRY_ALL].filter(Boolean).join(" ");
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
  function autosaveHoldMessage() {
    return auto.failed.has(state.selectedPhotoId) ? AUTOSAVE_HOLD : "";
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

  /* She is moving a control of this photo and has not let go of it yet. */
  function autosaveTouch(key) {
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

  function autosaveMatches(photo) {
    const now = readSliders();
    const saved = photo.controls || {};
    return Object.keys(now).every(function (key) {
      if (key === "bw") return Boolean(saved.bw) === now.bw;
      return Math.abs(Number(saved[key] || 0) - now[key]) < 0.0005;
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
        auto.why = ORIGIN_GONE.test(err.message) ? err.message : "";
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
        return autosaveSend(sid, epoch, photoId, controls, key, again);
      })
      .then(function (saved) {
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

  /* OVERVIEW-UI-BEGIN: visão geral em grade, seleção de várias fotos e ações no ensaio inteiro (F25) */
  const OV_PAGE = 200;
  const OV_SIZE_KEY = "fotolote.tamanhoGrade";
  const OV_SIZE_MIN = 110;
  const OV_SIZE_MAX = 260;
  const OV_SIZE_START = 160;
  const OV_GAP = 8;
  const OV_CAPTION = 22;
  const OV_WIDTH_START = 1280;
  const OV_HEIGHT_START = 560;
  const OV_ROW_MARGIN = 2;
  const OV_FILTERS = ["todas", "falhas", "fora"];
  const OV_NEXT_BUTTONS = ["btn-ov-attention", "btn-ov-export"];
  const ov = {
    view: "grade",
    sessionId: null,
    filter: "todas",
    group: null,
    epoch: 0,
    total: 0,
    items: [],
    pages: {},
    summary: null,
    groups: [],
    groupsDrawn: null,
    heirs: null,  /* F31: first photo of each group, to follow a filtered group that left */
    loaded: false,
    shown: false,
    error: "",
    busy: false,
    redoing: false,
    retrying: false,
    size: OV_SIZE_START,
    cols: 1,
    rowHeight: 1,
    drawn: "",
    nodes: new Map(),
    framePending: false,
    keepResult: false,
  };
  const sel = { ids: new Set(), anchor: null, mode: "adaptar" };
  const SEL_APPLY_TEXT = "Aplicar os ajustes da foto atual às selecionadas";

  function ovGridActive() {
    return Boolean(state.data && state.sessionId) && state.currentStep === 2 && ov.view === "grade";
  }

  function ovBase() {
    return "/api/sessions/" + encodeURIComponent(state.sessionId);
  }

  function ovListPath(group, extra) {
    let path = ovBase() + "/overview?filtro=" + encodeURIComponent(extra.filter);
    if (group) path += "&grupo=" + encodeURIComponent(group);
    return path + extra.rest;
  }

  function countWords(count, one, many) {
    return formatCount(count) + " " + (count === 1 ? one : many);
  }

  /* ---- selection: the same in the grid and in the strip ---- */
  function selClear() {
    sel.ids = new Set();
    sel.anchor = state.selectedPhotoId;
    ovRepaintSelection();
  }

  function selCollapse(id) {
    sel.ids = new Set([id]);
    sel.anchor = id;
  }

  /* The list of photos is about to change: marks that would stay out of sight are taken
     off, and she is told, so nothing is done later to photos she no longer sees. */
  function selDropForList() {
    const count = sel.ids.size;
    if (!count) return;
    sel.ids = new Set();
    sel.anchor = null;
    if (count > 1) showBanner(selDroppedText(count));
    renderSelectionBar();
  }

  function selDroppedText(count) {
    return formatCount(count) + " fotos marcadas foram desmarcadas, porque a lista de fotos mudou.";
  }

  function selApplyLabel(source, count) {
    if (!source) return SEL_APPLY_TEXT;
    const lead = "Copiar os ajustes de " + source.filename + " para ";
    if (sel.ids.has(source.id)) {
      const others = count - 1;
      if (others < 1) return SEL_APPLY_TEXT;
      return lead + (others === 1 ? "a outra foto" : "as outras " + formatCount(others));
    }
    return lead + (count === 1 ? "a foto marcada" : "as " + formatCount(count) + " marcadas");
  }

  function selShowsInStrip(id) {
    return sel.ids.size > 1 && sel.ids.has(id);
  }

  function selBarShown() {
    if (!state.data || !state.sessionId || stacksMode()) return false;
    if (state.currentStep !== 2 && state.currentStep !== 3) return false;
    return sel.ids.size > 1 || (ovGridActive() && sel.ids.size > 0);
  }

  function renderSelectionBar() {
    const shown = selBarShown();
    byId("selection-bar").classList.toggle("hidden", !shown);
    if (!shown) return;
    const count = sel.ids.size;
    byId("sel-count").textContent = countWords(count, "foto selecionada", "fotos selecionadas");
    const source = currentPhoto();
    byId("sel-source").textContent = source ? "Foto atual: " + source.filename : "";
    const onlySource = Boolean(source) && count === 1 && sel.ids.has(source.id);
    byId("btn-sel-apply").disabled = ov.busy || !source || !source.readable || onlySource;
    byId("btn-sel-apply").textContent = selApplyLabel(source, count);
    const picked = Array.from(sel.ids).map(function (id) { return photosMap()[id]; })
      .filter(Boolean);
    const allOut = picked.length > 0 && picked.every(function (p) { return p.left_out; });
    byId("btn-sel-leave").disabled = ov.busy;
    byId("btn-sel-leave").textContent = allOut ? "Voltar a gravar" : "Não gravar";
    byId("btn-sel-group").disabled = ov.busy || !source || !source.group_id;
    byId("sel-apply-mode").value = sel.mode;
  }

  function ovRepaintSelection() {
    if (ovGridActive()) {
      renderSelectionBar();
      drawGrid();
    } else {
      renderFilmstrip();
    }
  }

  function selRange(order, fromId, toId) {
    const a = order.indexOf(fromId);
    const b = order.indexOf(toId);
    if (a < 0 || b < 0) return false;
    sel.ids = new Set(order.slice(Math.min(a, b), Math.max(a, b) + 1));
    return true;
  }

  function selToggle(id) {
    const open = state.selectedPhotoId;
    if (!sel.ids.size && open && !ovGridActive()) sel.ids.add(open);
    if (sel.ids.has(id)) {
      sel.ids.delete(id);
    } else {
      sel.ids.add(id);
    }
  }

  /* Strip: a plain click opens the photo; Shift and Ctrl only mark, the open photo stays. */
  function stripClick(id, ev) {
    if (navLocked()) return;
    if (ev && ev.shiftKey) {
      const from = strip.ids.indexOf(sel.anchor) >= 0 ? sel.anchor : state.selectedPhotoId;
      if (selRange(strip.ids, from, id)) renderFilmstrip();
      return;
    }
    if (ev && (ev.ctrlKey || ev.metaKey)) {
      selToggle(id);
      renderFilmstrip();
      return;
    }
    selCollapse(id);
    selectPhoto(id);
  }

  async function ovFetchIds(filter, group) {
    const res = await requestServer(ovListPath(group, { filter: filter, rest: "&so_ids=1" }), "GET");
    return Array.isArray(res.ids) ? res.ids : [];
  }

  function ovLoadedOrder(fromId, toId) {
    const a = ov.items.findIndex(function (it) { return it && it.id === fromId; });
    const b = ov.items.findIndex(function (it) { return it && it.id === toId; });
    if (a < 0 || b < 0) return null;
    const order = [];
    for (let i = Math.min(a, b); i <= Math.max(a, b); i += 1) {
      if (!ov.items[i]) return null;
      order.push(ov.items[i].id);
    }
    return order;
  }

  async function ovSelectRange(fromId, toId) {
    let order = ovLoadedOrder(fromId, toId);
    if (!order) {
      const epoch = ov.epoch;
      try {
        order = await ovFetchIds(ov.filter, ov.group);
      } catch (err) {
        showBanner(err.message);
        return;
      }
      if (epoch !== ov.epoch) return;
    }
    if (selRange(order, fromId, toId)) ovRepaintSelection();
  }

  async function ovSelectAll() {
    if (!ovGridActive()) {
      sel.ids = new Set(strip.ids);
      renderFilmstrip();
      return;
    }
    const epoch = ov.epoch;
    try {
      const ids = await ovFetchIds(ov.filter, ov.group);
      if (epoch !== ov.epoch) return;
      sel.ids = new Set(ids);
      ovRepaintSelection();
    } catch (err) {
      showBanner(err.message);
    }
  }

  async function ovSelectGroup() {
    const source = currentPhoto();
    if (!source || !source.group_id || !state.sessionId) return;
    try {
      const ids = await ovFetchIds("todas", source.group_id);
      sel.ids = new Set(ids);
      ovRepaintSelection();
    } catch (err) {
      showBanner(err.message);
    }
  }

  /* ---- result of an action on many photos, with its own way back ---- */
  function ovShowResult(text, nothingToUndo) {
    ov.keepResult = true;
    byId("bulk-result-text").textContent = text;
    byId("btn-bulk-undo").classList.toggle("hidden", Boolean(nothingToUndo));
    byId("bulk-result").classList.remove("hidden");
  }

  /* Photos she changed while the program was working stay as they are: always said. */
  function ovMovedText(res, text) {
    const moved = Number(res && res.mudaram_no_meio) || 0;
    if (!moved || /enquanto (eu|o programa) calculava/.test(text)) return text;
    return text + " " + (moved === 1
      ? "1 foto mudou enquanto o programa calculava e ficou como está."
      : formatCount(moved) + " fotos mudaram enquanto o programa calculava e ficaram como estão.");
  }

  function ovHideResult() {
    byId("bulk-result").classList.add("hidden");
    byId("bulk-result-text").textContent = "";
  }

  function ovOpenModal(title, text, optionText, action, confirmLabel) {
    openConfirmModal(title, text, action, confirmLabel);
    byId("modal-option").checked = false;
    byId("modal-option-text").textContent = optionText || "";
    byId("modal-option-row").classList.toggle("hidden", !optionText);
  }

  function ovSetBusy(busy) {
    ov.busy = busy;
    renderSelectionBar();
    if (ovGridActive()) renderOvHead();
  }

  function ovApplyText(reach, source) {
    const stays = sel.ids.has(source.id) ? ", que fica como está." : ".";
    const parts = [reach.texto || "", "Os ajustes vêm da foto " + source.filename + stays];
    if (Array.isArray(reach.excecao_ids) && reach.excecao_ids.indexOf(source.id) >= 0) {
      /* The program counts the source among the photos with their own adjustment. */
      parts.push("Na conta das fotos com ajuste próprio entra a própria foto "
        + source.filename + ".");
    }
    if (reach.medida === "centro" || reach.medida === "mista") {
      parts.push(
        "Sem detecção de rosto, o programa mede a luz pelo centro da foto. "
        + "Confira as fotos em que o assunto está no canto."
      );
    }
    parts.push("Se não gostar do resultado, use Desfazer (Ctrl+Z) para voltar.");
    return parts.filter(Boolean).join("\n\n");
  }

  async function ovApplyNow(body) {
    const sent = Object.assign({}, body);
    if (byId("modal-option").checked) sent.incluir_excecoes = true;
    ovSetBusy(true);
    ovWorking((sent.source_ids || []).length);  /* TELA-RAPIDA */
    try {
      const res = await requestServer(ovBase() + "/selection/apply", "POST", sent);
      ovShowResult(ovMovedText(res, res.texto || "Fotos ajustadas."));
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      ovWorkingFailed();
      showBanner(err.message);
    } finally {
      ovSetBusy(false);
    }
  }

  async function ovApplyToSelection() {
    if (ov.busy || !state.sessionId || !sel.ids.size) return;
    /* The photo she is on now is the source, whatever she opens while the saves finish. */
    const sourceId = state.selectedPhotoId;
    const sid = state.sessionId;
    autosaveFlush();
    ovSetBusy(true);
    try {
      await autosaveIdle();
      if (sid !== state.sessionId || sourceId !== state.selectedPhotoId) return;
      const source = currentPhoto();
      if (!source || !source.readable) {
        showBanner("Marque primeiro a foto que tem os ajustes que você quer levar para as outras.");
        return;
      }
      const hold = autosaveSourceHold(source);
      if (hold) {
        showBanner(hold);
        return;
      }
      const body = {
        source_ids: Array.from(sel.ids),
        reference_source_id: source.id,
        modo: sel.mode,
      };
      detailForSelection(body, source);  /* DETALHE */
      const words = detailTakeWords("\n\n", (source.controls || {}).detail);  /* DETALHE */
      const reach = await requestServer(ovBase() + "/selection/preview-apply", "POST", body);
      /* The photo the adjustments come from is not one more photo to decide about. */
      const kept = Array.isArray(reach.excecao_ids)
        ? reach.excecao_ids.filter(function (id) { return id !== source.id; }).length
        : Number(reach.excecoes_preservadas) || 0;
      const option = kept
        ? "Aplicar também " + (kept === 1
          ? "na foto com ajuste só dela"
          : "nas " + formatCount(kept) + " fotos com ajuste só delas")
        : "";
      /* What the program already worked out for this preview goes back with the apply. */
      const planned = typeof reach.plano === "string" && reach.plano
        ? Object.assign({}, body, { plano: reach.plano }) : body;
      ovOpenModal(
        "Aplicar às fotos selecionadas",
        ovApplyText(reach, source) + words,
        option,
        function () { return ovApplyNow(planned); },
        "Aplicar às selecionadas"
      );
    } catch (err) {
      showBanner(err.message);
    } finally {
      ovSetBusy(false);
    }
  }

  /* F26: leave the marked photos out of the recording, or put them back, in one step. */
  async function ovLeaveSelected() {
    if (ov.busy || !state.sessionId || !sel.ids.size) return;
    autosaveFlush();
    await autosaveIdle();
    const blocked = alertsHoldMessage() || autosaveHoldMessage();
    if (blocked) { showBanner(blocked); return; }
    const picked = Array.from(sel.ids);
    const map = photosMap();
    const allOut = picked.every(function (id) { return map[id] && map[id].left_out; });
    ovSetBusy(true);
    ovWorking(picked.length);  /* TELA-RAPIDA */
    try {
      const res = await requestServer(
        ovBase() + "/left-out", "POST", { source_ids: picked, fora: !allOut }
      );
      const n = Number(res.mudaram) || 0;
      if (res.state) ingestSessionState(res.state);
      ovShowResult(
        !n ? "Nada mudou: essas fotos já estavam assim."
          : allOut
            ? countWords(n, "foto volta a ser gravada.", "fotos voltam a ser gravadas.")
            : countWords(n, "foto fica fora da gravação.", "fotos ficam fora da gravação."),
        !n
      );
    } catch (err) {
      ovWorkingFailed();
      showBanner(err.message);
    } finally {
      ovSetBusy(false);
    }
  }

  /* TELA-RAPIDA-BEGIN: an action on many photos says how many while the program works. */
  function ovWorking(count) {
    if (count < 2) return;
    ov.keepResult = true;
    byId("bulk-result-text").textContent = "Aplicando a " + formatCount(count) + " fotos…";
    byId("btn-bulk-undo").classList.add("hidden");
    byId("bulk-result").classList.remove("hidden");
  }

  function ovWorkingFailed() {
    if (/^Aplicando a /.test(byId("bulk-result-text").textContent)) ovHideResult();
  }
  /* TELA-RAPIDA-END */

  /* ---- redo the first automatic edit on the photos she has not touched (F22) ---- */
  const OV_REDO_TEXT = "Refazer a edição automática das fotos que eu não mexi";

  function renderOvRedo() {
    const button = byId("btn-ov-redo-auto");
    button.disabled = ov.redoing;
    button.textContent = ov.redoing ? "Refazendo…" : OV_REDO_TEXT;
  }

  async function ovRedoNow() {
    if (ov.redoing || !state.sessionId) return;
    ov.redoing = true;
    renderOvRedo();
    try {
      const res = await requestServer(ovBase() + "/redo-automatic", "POST", {});
      ovShowResult(res.texto || "A edição automática foi refeita.");
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      showBanner(err.message);
    } finally {
      ov.redoing = false;
      renderOvRedo();
    }
  }

  function ovRedoAutomatic() {
    if (ov.redoing || !state.sessionId) return;
    ovOpenModal(
      "Refazer a edição automática",
      [
        "O programa vai calcular de novo a edição das fotos em que você ainda não mexeu.",
        "As fotos que você ajustou ou deixou de fora ficam como estão.",
        "Em um ensaio grande isso pode levar alguns minutos. "
        + "Se não gostar do resultado, use Desfazer (Ctrl+Z) para voltar.",
      ].join("\n\n"),
      "",
      ovRedoNow,
      "Refazer a edição automática"
    );
  }

  /* ---- read again the photos that could not be opened ---- */
  function readFailureCount() {
    if (!state.data) return 0;
    return state.data.photos.filter(function (p) {
      return p.readable === false || pendingAlerts(p).indexOf(READ_FAILURE) >= 0;
    }).length;
  }

  function renderOvRetryRead() {
    const count = readFailureCount();
    const button = byId("btn-ov-retry-read");
    button.classList.toggle("hidden", !count);
    button.disabled = ov.busy;
    if (ov.retrying) {
      button.textContent = "Tentando ler…";
    } else if (count) {
      button.textContent = count === 1
        ? "Tentar novamente"
        : "Tentar novamente (" + formatCount(count) + ")";
    }
  }

  async function ovRetryRead() {
    if (ov.busy || !state.sessionId) return;
    ov.retrying = true;
    ovSetBusy(true);
    try {
      const res = await requestServer(ovBase() + "/retry-read", "POST", {});
      ovShowResult(res.texto || "O programa tentou ler as fotos de novo.", true);
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      showBanner(err.message);
    } finally {
      ov.retrying = false;
      ovSetBusy(false);
    }
  }

  /* ---- summary in words and the next step ---- */
  function ovSummaryText(r) {
    const total = Number(r.total) || 0;
    const out = leftOutCount();
    if (!total) return "Este ensaio não tem fotos.";
    const unread = Math.min(total, Number(r.falhas_leitura) || 0);
    if (unread === total) {
      return (total === 1
        ? "O programa não conseguiu ler a foto."
        : "O programa não conseguiu ler nenhuma das " + formatCount(total) + " fotos.")
        + " Confira se a pasta das fotos está ligada e tente ler de novo.";
    }
    const edited = total - unread;
    return "O programa editou " + (edited === 1 ? "1 foto." : formatCount(edited) + " fotos.")

      + " " + (out === 0
        ? "Nenhuma fica fora da gravação."
        : out === 1 ? "1 fica fora da gravação."
          : formatCount(out) + " ficam fora da gravação.");
  }

  /* The summary of the program with the one number every part of the screen shows. */
  function ovSummary() {
    const r = ov.summary;
    if (!r) return null;
    const attention = attentionCount();
    const total = Number(r.total) || 0;
    return Object.assign({}, r, {
      precisam_atencao: attention, prontas: Math.max(0, total - attention),
    });
  }

  function renderOvNext(r) {
    const attention = r ? Number(r.precisam_atencao) || 0 : 0;
    const toRecord = r ? toRecordCount() : 0;
    const attentionLabel = attention === 1
      ? "Falhas de leitura (1)" : "Falhas de leitura (" + formatCount(attention) + ")";
    const guide = r && toRecord > 0
      ? "O caminho: olhe as fotos, corrija o que quiser (dois cliques abrem uma foto) e grave. "
        + "Para deixar uma foto de fora, marque-a e use X."
      : "";
    byId("ov-guide").textContent = guide;
    byId("btn-ov-attention").textContent = attentionLabel;
    byId("btn-ov-export").textContent = "Ir para Gravar ("
      + countWords(toRecord, "foto", "fotos") + ")";
    const visible = { "btn-ov-attention": attention > 0, "btn-ov-export": toRecord > 0 };
    OV_NEXT_BUTTONS.forEach(function (id) {
      const button = byId(id);
      button.classList.toggle("hidden", !visible[id]);
      button.classList.toggle("btn-primary", id === "btn-ov-export");
      button.classList.toggle("btn-secondary", id !== "btn-ov-export");
      button.disabled = ov.busy;
    });
    const piles = stacksCount();
    byId("btn-ov-stacks").classList.toggle("hidden", !r);
    byId("ov-count-stacks").textContent = piles ? " (" + formatCount(piles) + ")" : "";
    renderOvRetryRead();
  }

  function ovFilterCounts() {
    const r = ov.summary;
    if (!r) return null;
    const group = ov.group
      ? ov.groups.find(function (g) { return g.id === ov.group; }) : null;
    const from = group || r;
    const total = Number(from.total) || 0;
    return {
      todas: total,
      falhas: attentionCount(ov.group),
      fora: leftOutCount(ov.group),
    };
  }

  function renderOvGroups() {
    const drawn = ov.groups.map(function (g) {
      return [g.id, g.posicao, g.rotulo, g.total].join("|");
    }).join("\n");
    const select = byId("ov-group");
    if (drawn !== ov.groupsDrawn) {
      ov.groupsDrawn = drawn;
      select.innerHTML = "";
      const every = document.createElement("option");
      every.value = "";
      every.textContent = "Todos os grupos";
      select.appendChild(every);
      ov.groups.forEach(function (g) {
        const option = document.createElement("option");
        option.value = g.id;
        option.textContent = "Grupo " + g.posicao + " · " + (g.rotulo || "")
          + " (" + formatCount(Number(g.total) || 0) + ")";
        select.appendChild(option);
      });
    }
    select.value = ov.group || "";
  }

  function renderOvHead() {
    const r = ovSummary();
    byId("ov-summary").textContent = r ? ovSummaryText(r) : (ov.error ? "" : "Buscando as fotos…");
    renderOvNext(r);
    const counts = ovFilterCounts();
    OV_FILTERS.forEach(function (name) {
      byId("ov-count-" + name).textContent = counts ? formatCount(counts[name]) : "…";
      const button = byId("ov-filter-" + name);
      button.classList.toggle("active", ov.filter === name);
      button.setAttribute("aria-pressed", ov.filter === name ? "true" : "false");
      if (name === "falhas") button.classList.toggle("hidden", !counts || !counts.falhas);
    });
    renderOvGroups();
    byId("ov-count").textContent = ov.loaded ? countWords(ov.total, "foto", "fotos") : "";
    const empty = ov.loaded && !ov.total && !ov.error;
    byId("ov-empty").textContent = empty ? "Nenhuma foto neste filtro." : "";
    byId("ov-empty").classList.toggle("hidden", !empty);
    byId("ov-error-text").textContent = ov.error;
    byId("ov-error").classList.toggle("hidden", !ov.error);
  }

  /* ---- the grid: only the rows on screen exist, pages come as she gets to them ---- */
  function ovLoadPage(page) {
    if (ov.pages[page]) return;
    ov.pages[page] = "loading";
    const epoch = ov.epoch;
    const rest = "&offset=" + (page * OV_PAGE) + "&limit=" + OV_PAGE;
    requestServer(ovListPath(ov.group, { filter: ov.filter, rest: rest }), "GET")
      .then(function (res) {
        if (epoch !== ov.epoch) return;
        ov.pages[page] = "ok";
        const items = Array.isArray(res.itens) ? res.itens : [];
        ov.total = Number(res.total_filtrado) || 0;
        if (ov.items.length > ov.total) ov.items.length = ov.total;
        items.forEach(function (item, i) { ov.items[page * OV_PAGE + i] = item; });
        if (res.resumo) ov.summary = res.resumo;
        if (Array.isArray(res.grupos)) ov.groups = res.grupos;
        ov.loaded = true;
        ov.error = "";
        if (ovGridActive()) {
          renderOvHead();
          drawGrid();
        }
      })
      .catch(function (err) {
        if (epoch !== ov.epoch) return;
        ov.pages[page] = "failed";
        ov.error = err.message;
        if (ovGridActive()) renderOvHead();
      });
  }

  /* Asks again for what is on screen; what is already drawn stays until the new list comes. */
  function ovRefresh() {
    ++ov.epoch;
    ov.pages = {};
    ov.error = "";
  }

  function ovMarks(item) {
    const marks = [];
    if (item.referencia) {
      marks.push(["film-mark film-mark-ref", "i-star", "Foto de referência do grupo"]);
    }

    if (item.excecao) {
      marks.push(["film-mark film-mark-single", "i-pencil", "Tem ajuste só dela"]);
    }
    if (item.fora_da_gravacao) {
      marks.push(["film-mark film-mark-out", "i-close", "Fora da gravação"]);
    }
    return marks;
  }

  function ovGroupName(item) {
    return item.grupo_posicao ? "Grupo " + item.grupo_posicao : "";
  }

  function makeOvCell(plan) {
    const item = plan.item;
    const node = document.createElement("div");
    node.className = "ov-cell" + (plan.current ? " current" : "")
      + (plan.selected ? " selected" : "") + (item.miniatura ? "" : " unreadable")
      + (item.fora_da_gravacao ? " left-out" : "");
    node.id = "ov-cell-" + item.id;
    node.setAttribute("role", "option");
    node.setAttribute("data-photo", item.id);
    node.setAttribute("aria-selected", plan.selected ? "true" : "false");
    const words = plan.marks.map(function (m) { return m[2].toLowerCase(); });
    node.setAttribute("aria-label", [item.nome, ovGroupName(item)].concat(words)
      .filter(Boolean).join(", "));
    const where = ovGroupName(item) + (item.grupo_rotulo ? " · " + item.grupo_rotulo : "");
    node.title = [item.nome, where].filter(Boolean).join(" — ");
    node.style.left = plan.left + "px";
    node.style.top = plan.top + "px";
    node.style.width = ov.size + "px";
    const frame = makeEl("span", undefined, "ov-cell-photo");
    frame.style.height = plan.photoHeight + "px";
    if (item.miniatura) {
      const img = document.createElement("img");
      img.alt = "";
      img.draggable = false;
      img.setAttribute("loading", "lazy");
      /* While the grid flies past, a cell asks for nothing: its picture comes at rest. */
      if (ov.scrolling) {
        node.ovThumb = { img: img, src: item.miniatura };
      } else {
        img.src = item.miniatura;
      }
      node.ovImg = img;
      frame.appendChild(img);
    } else {
      frame.appendChild(makeEl("span", "não foi possível ler", "film-missing"));
      const again = makeEl("button", "Tentar ler de novo", "btn btn-quiet ov-cell-retry");
      again.type = "button";
      again.setAttribute("type", "button");
      again.addEventListener("click", function (ev) {
        if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
        ovRetryRead();
      });
      again.addEventListener("dblclick", function (ev) {
        if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
      });
      frame.appendChild(again);
    }
    if (plan.marks.length) {
      const row = makeEl("span", undefined, "film-marks");
      plan.marks.forEach(function (m) { row.appendChild(markNode(m)); });
      frame.appendChild(row);
    }
    if (plan.groupStart) frame.appendChild(makeEl("span", ovGroupName(item), "ov-cell-group"));
    if (plan.source) frame.appendChild(makeEl("span", "ajustes saem desta", "ov-cell-source"));
    node.appendChild(frame);
    node.appendChild(makeEl("span", item.nome, "ov-cell-name"));
    node.addEventListener("click", function (ev) { ovCellClick(item.id, ev); });
    node.addEventListener("dblclick", function () { ovOpenPhoto(item.id); });
    return node;
  }

  function ovMetrics() {
    const box = byId("ov-grid");
    const width = Number(box.clientWidth) || OV_WIDTH_START;
    const height = Number(box.clientHeight) || OV_HEIGHT_START;
    const cols = Math.max(1, Math.floor((width - OV_GAP) / (ov.size + OV_GAP)));
    const photoHeight = Math.round(ov.size * 0.75);
    const rowHeight = photoHeight + OV_CAPTION + OV_GAP;
    const rows = Math.ceil(ov.total / cols);
    const maxTop = Math.max(0, rows * rowHeight + OV_GAP - height);
    const top = Math.min(Math.max(Number(box.scrollTop) || 0, 0), maxTop);
    /* Spare room is shared out so the rows fill the width. */
    const step = Math.max(ov.size + OV_GAP, Math.floor((width - OV_GAP) / cols));
    return {
      box: box, height: height, cols: cols, rows: rows, top: top, maxTop: maxTop,
      photoHeight: photoHeight, rowHeight: rowHeight, step: step,
    };
  }

  function drawGrid() {
    ov.framePending = false;
    if (!ovGridActive()) return;
    const m = ovMetrics();
    ov.cols = m.cols;
    ov.rowHeight = m.rowHeight;
    const track = byId("ov-grid-track");
    track.style.height = (m.rows * m.rowHeight + OV_GAP) + "px";
    const firstRow = Math.max(0, Math.floor(m.top / m.rowHeight) - OV_ROW_MARGIN);
    const lastRow = Math.min(
      m.rows - 1, Math.ceil((m.top + m.height) / m.rowHeight) + OV_ROW_MARGIN
    );
    const first = firstRow * m.cols;
    const last = Math.min(ov.total - 1, (lastRow + 1) * m.cols - 1);
    const plan = [];
    const wantedPages = {};
    if (!ov.total) wantedPages[0] = true;
    for (let i = first; i <= last; i += 1) {
      wantedPages[Math.floor(i / OV_PAGE)] = true;
      const item = ov.items[i];
      if (!item) continue;
      const before = i > 0 ? ov.items[i - 1] : null;
      const groupStart = Boolean(item.grupo_posicao)
        && (i === 0 || Boolean(before && before.grupo_id !== item.grupo_id));
      const current = item.id === state.selectedPhotoId;
      const selected = sel.ids.has(item.id);
      /* The photo the adjustments are copied from, when there is somewhere to copy to. */
      const source = current && sel.ids.size > (selected ? 1 : 0);
      const marks = ovMarks(item);
      const left = OV_GAP + (i % m.cols) * m.step;
      const top = OV_GAP + Math.floor(i / m.cols) * m.rowHeight;
      plan.push({
        item: item, current: current, selected: selected, marks: marks, groupStart: groupStart,
        left: left, top: top, photoHeight: m.photoHeight, source: source,
        signature: [
          i, item.id, item.revisao, item.miniatura, item.nome, current ? 1 : 0,
          selected ? 1 : 0, groupStart ? item.grupo_posicao : 0, left, top, ov.size, source ? 1 : 0,
          marks.map(function (x) { return x[1]; }).join(""),
          (item.avisos_pendentes || []).join("/"),
        ].join("|"),
      });
    }
    Object.keys(wantedPages).forEach(function (page) { ovLoadPage(Number(page)); });
    const drawn = plan.map(function (x) { return x.signature; }).join("\n");
    if (drawn === ov.drawn) return;
    ov.drawn = drawn;
    const kept = new Map();
    track.innerHTML = "";
    plan.forEach(function (x) {
      const old = ov.nodes.get(x.item.id);
      const node = old && old.signature === x.signature ? old.node : makeOvCell(x);
      kept.set(x.item.id, { signature: x.signature, node: node });
      track.appendChild(node);
    });
    /* A picture still on its way for a cell that left the screen is given up. */
    ov.nodes.forEach(function (old, id) {
      const img = old.node.ovImg;
      if (!kept.has(id) && img && img.complete === false) img.removeAttribute("src");
    });
    ov.nodes = kept;
    const openId = state.selectedPhotoId;
    m.box.setAttribute("aria-activedescendant", kept.has(openId) ? "ov-cell-" + openId : "");
  }

  const OV_THUMB_WAIT = 150;

  function ovThumbsNow() {
    ov.thumbTimer = null;
    ov.scrolling = false;
    ov.nodes.forEach(function (entry) {
      const waiting = entry.node.ovThumb;
      if (!waiting) return;
      entry.node.ovThumb = null;
      waiting.img.src = waiting.src;
    });
  }

  function ovScrolled() {
    ov.scrolling = true;
    if (ov.thumbTimer) clearTimeout(ov.thumbTimer);
    ov.thumbTimer = setTimeout(ovThumbsNow, OV_THUMB_WAIT);
    scheduleOvDraw();
  }

  function scheduleOvDraw() {
    if (typeof requestAnimationFrame !== "function") {
      drawGrid();
      return;
    }
    if (ov.framePending) return;
    ov.framePending = true;
    requestAnimationFrame(drawGrid);
  }

  function renderOverview() {
    renderFilmstrip();
    if (!ov.shown) {
      ov.shown = true;
      ovRefresh();
    }
    renderOvHead();
    drawGrid();
  }

  /* Decides what step 2 shows: every photo side by side, or one photo on the bench. */
  function ovSyncView() {
    const grid = ovGridActive();
    byId("overview").classList.toggle("hidden", !grid);
    byId("step2-bench").classList.toggle("hidden", grid);
    byId("btn-view-grid").setAttribute("aria-pressed", grid ? "true" : "false");
    byId("btn-view-photo").setAttribute("aria-pressed", grid ? "false" : "true");
    if (!grid) ov.shown = false;
    offerViewShown(grid);  /* F09 */
    return grid;
  }

  function ovSetView(view) {
    if (!state.data || !state.sessionId || navLocked()) return;
    ov.view = view === "foto" ? "foto" : "grade";
    setStep(2);
  }

  function ovSetActive(id) {
    if (photosMap()[id]) {
      selectPhoto(id);
      return;
    }
    state.selectedPhotoId = id;
    renderAll();
  }

  function ovOpenPhoto(id) {
    const photo = photosMap()[id];
    if (!photo || !photo.readable) {
      showBanner("Não foi possível ler esta foto, por isso ela não abre. "
        + "Confira se a pasta das fotos está ligada e use \"Tentar ler de novo\".");
      return;
    }
    autosaveFlush();
    selCollapse(id);
    syncPhotoContext(photo, true);
    ovSetView("foto");
  }

  function ovOpenCurrent() {
    const photo = currentPhoto();
    if (photo && !photo.readable) {
      ovOpenPhoto(photo.id);
      return;
    }
    if (photo) selCollapse(photo.id);
    ovSetView("foto");
  }

  function ovCellClick(id, ev) {
    if (ev && ev.shiftKey) {
      ovSelectRange(sel.anchor || state.selectedPhotoId || id, id);
      return;
    }
    if (ev && (ev.ctrlKey || ev.metaKey)) {
      selToggle(id);
      ovRepaintSelection();
      return;
    }
    selCollapse(id);
    ovSetActive(id);
  }

  function ovReveal(index) {
    const m = ovMetrics();
    const top = OV_GAP + Math.floor(index / m.cols) * m.rowHeight;
    let next = m.top;
    if (top < m.top) {
      next = top - OV_GAP;
    } else if (top + m.rowHeight > m.top + m.height) {
      next = top + m.rowHeight - m.height;
    }
    m.box.scrollTop = Math.min(Math.max(next, 0), m.maxTop);
  }

  function ovMove(delta, edge) {
    if (!ov.total) return;
    const at = ov.items.findIndex(function (it) { return it && it.id === state.selectedPhotoId; });
    let target = at < 0 ? 0 : Math.min(Math.max(at + delta, 0), ov.total - 1);
    if (edge) target = edge === "end" ? ov.total - 1 : 0;
    const item = ov.items[target];
    if (!item) return;
    selCollapse(item.id);
    ovReveal(target);
    ovSetActive(item.id);
  }

  function ovSetFilter(name, group) {
    if (name !== ov.filter || (group || null) !== ov.group) selDropForList();
    ov.filter = name;
    ov.group = group || null;
    ov.items = [];
    ov.total = 0;
    ov.loaded = false;
    byId("ov-grid").scrollTop = 0;
    ovRefresh();
    renderOvHead();
    drawGrid();
  }

  /* Keys of the grid and of the selection. True when the key was dealt with here. */
  function ovHandleKey(ev, tag) {
    if (!state.data || !state.sessionId || stacksMode()) return false;
    if (state.currentStep !== 2 && state.currentStep !== 3) return false;
    const key = String(ev.key || "");
    const lower = key.toLowerCase();
    const typing = tag === "input" || tag === "select" || tag === "textarea";
    const kind = String((ev.target && ev.target.type) || "").toLowerCase();
    /* Only where there is text to select does Ctrl+A stay with the field. */
    const writing = tag === "textarea"
      || (tag === "input" && ["range", "checkbox", "radio", "button"].indexOf(kind) < 0);
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
      if (lower !== "a" || writing) return false;
      ev.preventDefault();
      ovSelectAll();
      return true;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || typing) return false;
    const grid = ovGridActive();
    if (key === "Escape") {
      if (sel.ids.size > 1 || (grid && sel.ids.size)) {
        ev.preventDefault();
        selClear();
        return true;
      }
      if (state.currentStep === 2 && !grid) {
        ev.preventDefault();
        ovSetView("grade");
        return true;
      }
      return grid;
    }
    if (lower === "g") {
      ev.preventDefault();
      if (!grid) ovSetView("grade");
      return true;
    }
    if (lower === "e") {
      ev.preventDefault();
      if (grid || state.currentStep === 3) ovOpenCurrent();
      return true;
    }
    if (!grid) return false;
    if (key === "Enter") {
      ev.preventDefault();
      ovOpenCurrent();
    } else if (key === "ArrowRight" || key === "ArrowLeft") {
      ev.preventDefault();
      ovMove(key === "ArrowRight" ? 1 : -1);
    } else if (key === "ArrowDown" || key === "ArrowUp") {
      ev.preventDefault();
      ovMove(key === "ArrowDown" ? ov.cols : -ov.cols);
    } else if (key === "Home" || key === "End") {
      ev.preventDefault();
      ovMove(0, key === "End" ? "end" : "start");
    }
    if (lower === "x") {
      ev.preventDefault();
      if (sel.ids.size) ovLeaveSelected(); else toggleLeaveOutCurrent();
    }
    return true;
  }

  /* Called whenever the program sends the whole ensaio again. */
  function ovAfterIngest() {
    if (ov.sessionId !== state.sessionId) {
      ov.sessionId = state.sessionId;
      ov.view = "grade";
      ov.filter = "todas";
      ov.group = null;
      ov.items = [];
      ov.total = 0;
      ov.summary = null;
      ov.groups = [];
      ov.loaded = false;
      ov.drawn = "";
      ov.nodes = new Map();
      sel.ids = new Set();
      sel.anchor = null;
      autosaveReset();
      ov.heirs = null;  /* F31 */
      offerReset();  /* F09 */
    }
    regroupFollowFilter();  /* F31 */
    auto.touched = null;
    if (auto.failed.size) {
      /* The program answered: the adjustments that failed go again, with the values they had. */
      autosaveRetryAll();
    }
    ov.shown = false;
    if (sel.ids.size) {
      const map = photosMap();
      sel.ids = new Set(Array.from(sel.ids).filter(function (id) { return Boolean(map[id]); }));
    }
    if (!ov.keepResult) ovHideResult();
    ov.keepResult = false;
  }

  (function wireOverview() {
    const stored = parseInt(readStored(OV_SIZE_KEY), 10);
    if (stored >= OV_SIZE_MIN && stored <= OV_SIZE_MAX) ov.size = stored;
    byId("ov-size").value = String(ov.size);
    byId("ov-size").addEventListener("input", function () {
      const value = parseInt(byId("ov-size").value, 10) || OV_SIZE_START;
      ov.size = Math.min(OV_SIZE_MAX, Math.max(OV_SIZE_MIN, value));
      writeStored(OV_SIZE_KEY, String(ov.size));
      drawGrid();
    });
    OV_FILTERS.forEach(function (name) {
      byId("ov-filter-" + name).addEventListener("click", function () {
        ovSetFilter(name, ov.group);
      });
    });
    byId("ov-group").addEventListener("change", function () {
      ovSetFilter(ov.filter, byId("ov-group").value || null);
    });
    byId("ov-grid").addEventListener("scroll", ovScrolled);
    window.addEventListener("resize", scheduleOvDraw);
    byId("btn-ov-retry").addEventListener("click", function () {
      ovRefresh();
      renderOvHead();
      drawGrid();
    });
    byId("btn-view-grid").addEventListener("click", function () { ovSetView("grade"); });
    byId("btn-view-photo").addEventListener("click", ovOpenCurrent);
    byId("btn-bench-grid").addEventListener("click", function () { ovSetView("grade"); });
    byId("btn-ov-attention").addEventListener("click", function () {
      ovSetFilter("falhas", null);
    });
    byId("btn-ov-stacks").addEventListener("click", function () { setStep(3); });
    byId("btn-stacks-back").addEventListener("click", function () {
      leaveStacks();
      ov.view = "grade";
      setStep(2);
    });
    byId("btn-leave-out").addEventListener("click", function () { toggleLeaveOutCurrent(); });
    byId("btn-follow-group").addEventListener("click", followGroupAgain);
    byId("btn-ov-export").addEventListener("click", function () { setStep(4); });
    byId("btn-sel-apply").addEventListener("click", ovApplyToSelection);
    byId("btn-sel-leave").addEventListener("click", ovLeaveSelected);
    byId("btn-sel-group").addEventListener("click", ovSelectGroup);
    byId("btn-sel-clear").addEventListener("click", selClear);
    byId("sel-apply-mode").addEventListener("change", function () {
      /* Its own choice: the one of "Aplicar a este grupo" is not changed out of her sight. */
      sel.mode = byId("sel-apply-mode").value === "copiar" ? "copiar" : "adaptar";
    });
    byId("btn-bulk-undo").addEventListener("click", function () {
      ovHideResult();
      performUndo();
    });
    byId("btn-bulk-close").addEventListener("click", ovHideResult);
    byId("btn-ov-redo-auto").addEventListener("click", ovRedoAutomatic);
    byId("btn-ov-retry-read").addEventListener("click", ovRetryRead);
    renderAutosaveStatus();
  })();
  /* OVERVIEW-UI-END */

  /* F35-BEGIN: operational reading failures only. */
  const READ_FAILURE = "Falha de leitura";
  function pendingAlerts(photo) {
    return photo && (photo.readable === false || (photo.alerts || []).includes(READ_FAILURE))
      ? [READ_FAILURE] : [];
  }
  function needsAttention(photo) { return pendingAlerts(photo).length > 0; }
  function keptInAlertFilter() { return false; }
  function attentionCount(groupId) {
    return ((state.data && state.data.photos) || []).filter(function (p) {
      return needsAttention(p) && (!groupId || p.group_id === groupId);
    }).length;
  }
  function groupPendingCount() { return 0; }
  function alertsHoldMessage() { return ""; }
  function renderAttention() {
    const pill = byId("attention-indicator");
    if (pill) pill.classList.add("hidden");
  }
  function renderAlertsCard() {
    [2, 3].forEach(function (step) {
      const section = byId("sec-alerts-" + step);
      const box = byId("alerts-card-" + step);
      if (!section || !box) return;
      const photo = step === 3 ? visibleStepPhoto() : currentPhoto();
      const failed = photo && needsAttention(photo);
      section.classList.toggle("hidden", !failed);
      box.innerHTML = "";
      if (!failed) return;
      section.open = true;
      byId("alerts-title-" + step).textContent = "Falha de leitura";
      box.appendChild(makeEl("p", "O programa não conseguiu abrir este arquivo."));
      const button = makeEl("button", "Tentar novamente", "btn btn-secondary");
      button.type = "button";
      button.addEventListener("click", async function () {
        button.disabled = true;
        const sid = state.sessionId;
        try {
          const result = await requestServer("/api/sessions/" + encodeURIComponent(sid)
            + "/photos/" + encodeURIComponent(photo.id) + "/retry-read", "POST", {});
          if (sid !== state.sessionId) return;
          if (result.state) ingestSessionState(result.state);
          else box.appendChild(makeEl("p", result.texto || "Não foi possível ler o arquivo."));
        } catch (err) {
          if (sid === state.sessionId) box.appendChild(makeEl("p", err.message));
        } finally { button.disabled = false; }
      });
      box.appendChild(button);
    });
  }
  /* F35-END */

  async function performUndo() {
    autosaveFlush();
    await autosaveIdle();
    if (!state.sessionId || !state.data || !state.data.summary.can_undo || exportInFlight()) {
      return;
    }
    try {
      const updated = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId) + "/undo",
        "POST",
        {}
      );
      ingestSessionState(updated);
      afterUndoStacks();
      showBanner("Última alteração desfeita.");
    } catch (err) {
      showBanner(err.message);
    }
  }

  /* EXPORT-UI-BEGIN */
  const EXPORT_POLL_MS = 1000;
  const EXPORT_MAX_POLL_ERRORS = 5;
  const SAVED_NAME_KEYS = {
    creator: "fotolote.nome-fotografa",
    copyright: "fotolote.direitos-autorais"
  };
  const exportUi = {
    profile: "pen_drive",
    status: null,
    estimate: null,
    message: "",
    busy: false,
    pollTimer: null,
    pollSeq: 0,
    pollErrors: 0,
    confirmingCancel: false,
    sessionId: null,
    prepared: false,
    extras: [],
    rowWarn: false,
    sectionsInUse: {}
  };
  const MAX_EXTRA_DESTS = 3;
  const PROFILE_LABELS = {
    pen_drive: "Pen Drive",
    banlek: "Banlek",
    prova: "Prova com marca",
    impressao: "Impressão"
  };
  const PROFILE_HELP = {
    pen_drive: "Fotos limpas, com a melhor qualidade.",
    banlek: "Prontas para enviar ao site.",
    prova: "Fotos menores com a palavra PROVA por cima, para a cliente escolher. "
      + "Use uma pasta separada.",
    impressao: "Tamanho cheio para laboratório."
  };
  const PROFILE_BUTTONS = {
    pen_drive: "btn-profile-pen",
    banlek: "btn-profile-banlek",
    prova: "btn-profile-prova",
    impressao: "btn-profile-impressao"
  };
  const ROW_WARNING = "Escolha a pasta ou tire esta linha.";

  function readSavedName(key) {
    try {
      return (typeof localStorage !== "undefined" && localStorage.getItem(key)) || "";
    } catch (_e) {
      return "";
    }
  }

  function saveName(key, value) {
    try {
      if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
    } catch (_e) {
      /* remembering names is a convenience only */
    }
  }

  function exportPath(suffix) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + "/export" + suffix;
  }

  function exportOptions() {
    const creator = byId("export-creator-input").value.trim();
    const copyright = byId("export-copyright-input").value.trim();
    const first = {
      destino: byId("export-dest-input").value.trim(),
      perfil: exportUi.profile,
      impressao: exportUi.profile !== "prova" && Boolean(byId("chk-print").checked)
    };
    if (!exportUi.extras.length) {
      return {
        destino: first.destino,
        perfil: first.perfil,
        impressao: first.impressao,
        creator: creator,
        copyright: copyright
      };
    }
    const lines = [first].concat(exportUi.extras.map(function (row) {
      return {
        destino: row.dest.trim(),
        perfil: row.profile,
        impressao: row.profile === "impressao" && Boolean(row.print)
      };
    }));
    return { destinos: lines, creator: creator, copyright: copyright };
  }

  function extrasIncomplete() {
    return exportUi.extras.some(function (row) { return !row.dest.trim(); });
  }

  function statusDests() {
    const list = exportUi.status && exportUi.status.destinos;
    return Array.isArray(list) ? list : [];
  }

  function estimateDests() {
    const list = exportUi.estimate && exportUi.estimate.destinos;
    return Array.isArray(list) && list.length > 1 ? list : [];
  }

  function exportPhase() {
    return (exportUi.status && exportUi.status.estado) || "nenhuma";
  }

  function exportInFlight() {
    const phase = exportPhase();
    return phase === "em_andamento" || phase === "pausada";
  }

  function exportWaitSeconds() {
    return (exportUi.status && Number(exportUi.status.espera_segundos)) || 0;
  }

  const UNDO_TITLE = "Voltar a última alteração (Ctrl+Z; no Mac, ⌘Z)";
  const UNDO_BLOCKED_TITLE = "Disponível depois que a gravação terminar ou for cancelada";

  function updateUndoButton() {
    const blocked = exportInFlight();
    const nothing = !(state.data && state.data.summary.can_undo) || blocked;
    byId("btn-bulk-undo").disabled = nothing;
    byId("btn-undo").disabled = nothing || state.currentStep === 1;  /* F33 */
    byId("btn-undo").setAttribute("title", blocked ? UNDO_BLOCKED_TITLE : UNDO_TITLE);
  }

  function renderExportNotice() {
    byId("export-done-notice").classList.toggle(
      "hidden",
      !(exportPhase() === "concluida" && state.currentStep !== 4)
    );
  }

  function setAlertRole(id, hasText) {
    byId(id).setAttribute("role", hasText ? "alert" : "status");
  }

  function focusEl(id) {
    exportUi.focusId = id;
    byId(id).focus();
  }

  function ensureFocusVisible() {
    if (exportUi.busy) return;
    const active = (document.activeElement && document.activeElement.id) || exportUi.focusId;
    if (!active || !exportUi.focusId) return;
    const el = byId(active);
    if (el.classList.contains("hidden") || el.disabled) focusNextAction();
  }

  function focusNextAction(order) {
    const ids = order || ["btn-export-pause", "btn-export-resume", "btn-export-cancel", "btn-export-start"];
    for (const id of ids) {
      const btn = byId(id);
      if (!btn.classList.contains("hidden") && !btn.disabled) {
        focusEl(id);
        return;
      }
    }
    byId("export-result").setAttribute("tabindex", "-1");
    focusEl("export-result");
  }

  function startAllowed() {
    const phase = exportPhase();
    if (exportUi.busy || phase === "em_andamento" || phase === "pausada") return false;
    if (toRecordCount() === 0) return false;
    if (originUnavailable()) return false;
    if (!byId("export-dest-input").value.trim()) return false;
    if (extrasIncomplete()) return false;
    if (estimateDests().some(function (item) { return Boolean(item.erro); })) return false;
    return !(exportUi.estimate && !exportUi.estimate.cabe);
  }

  function destStateWords(item) {
    if (item.estado === "em_andamento") return "gravando";
    if (item.estado === "concluida") return "pronto";
    if (item.estado === "cancelada") return "cancelado";
    return item.motivo_pausa ? "parou: " + item.motivo_pausa : "pausado";
  }

  function renderDestProgress(dests) {
    const list = byId("export-dest-list");
    list.innerHTML = "";
    list.classList.toggle("hidden", dests.length < 2);
    if (dests.length < 2) return;
    dests.forEach(function (item) {
      const sum = item.resumo || {};
      const done = sum.exportadas || 0;
      const total = done + (sum.a_exportar || 0);
      const li = document.createElement("li");
      li.textContent = (item.rotulo || PROFILE_LABELS[item.perfil] || "Pasta") + ": "
        + destStateWords(item) + " (" + done + " de " + total + ")";
      const fails = item.falhas || [];
      if (fails.length) {
        const sub = document.createElement("ul");
        fails.forEach(function (fail) {
          const row = document.createElement("li");
          row.textContent = fail.nome + ": " + fail.motivo;
          sub.appendChild(row);
        });
        li.appendChild(sub);
      }
      list.appendChild(li);
    });
  }

  function renderDestRows(locked, showEstimate) {
    const dests = showEstimate ? estimateDests() : [];
    function lineText(index) {
      const item = dests[index];
      return item ? (item.erro || item.texto || "") : "";
    }
    byId("export-dest-estimate").textContent = lineText(0);
    const prova = exportUi.profile === "prova";
    byId("export-profile-help").textContent = PROFILE_HELP[exportUi.profile] || "";
    byId("export-profile-help").classList.toggle(
      "hidden", exportUi.profile === "pen_drive" || exportUi.profile === "banlek"
    );
    byId("export-print-row").classList.toggle("hidden", prova);
    byId("export-print-help").classList.toggle("hidden", prova);
    Object.keys(PROFILE_BUTTONS).forEach(function (key) {
      const btn = byId(PROFILE_BUTTONS[key]);
      btn.disabled = locked;
      btn.setAttribute("aria-pressed", exportUi.profile === key ? "true" : "false");
    });
    for (let i = 1; i <= MAX_EXTRA_DESTS; i++) {
      const row = exportUi.extras[i - 1];
      const prefix = "export-extra-" + i;
      byId(prefix).classList.toggle("hidden", !row);
      if (!row) {
        byId(prefix + "-estimate").textContent = "";
        byId(prefix + "-warn").classList.add("hidden");
        byId(prefix + "-note").classList.add("hidden");
        continue;
      }
      if (byId(prefix + "-dest").value !== row.dest) byId(prefix + "-dest").value = row.dest;
      byId(prefix + "-type").value = row.profile;
      byId(prefix + "-print").checked = Boolean(row.print);
      byId(prefix + "-help").textContent = PROFILE_HELP[row.profile] || "";
      byId(prefix + "-print-row").classList.toggle("hidden", row.profile !== "impressao");
      const empty = !row.dest.trim();
      byId(prefix + "-warn").textContent = exportUi.rowWarn && empty ? ROW_WARNING : "";
      byId(prefix + "-warn").classList.toggle("hidden", !(exportUi.rowWarn && empty));
      byId(prefix + "-estimate").textContent = lineText(i);
      ["-dest", "-type", "-print", "btn-pick-extra-", "btn-remove-extra-"].forEach(function (part) {
        const id = part.charAt(0) === "b" ? part + i : prefix + part;
        byId(id).disabled = locked;
      });
    }
    const full = exportUi.extras.length >= MAX_EXTRA_DESTS;
    byId("btn-add-dest").disabled = locked || full;
    byId("btn-add-dest").textContent = full
      ? "Limite de 4 pastas atingido" : "Gravar também em outra pasta";
  }

  function pluralize(count, one, many) {
    return String(count) + " " + (count === 1 ? one : many);
  }

  function resultText(phase, summary, failures) {
    const done = summary.exportadas || 0;
    if (phase === "cancelada") {
      return "Gravação cancelada. " + pluralize(done, "foto já gravada fica", "fotos já gravadas ficam")
        + " no destino.";
    }
    if (phase !== "concluida") return "";
    let text = "Pronto! " + pluralize(done, "foto gravada", "fotos gravadas") + ".";
    if (summary.pendentes > 0) {
      text += " " + pluralize(
        summary.pendentes,
        "foto que você deixou de fora não foi gravada",
        "fotos que você deixou de fora não foram gravadas"
      ) + ".";
    }
    if (summary.falhas > 0) {
      text += " " + pluralize(summary.falhas, "foto com falha", "fotos com falha") + ".";
    }
    const unreadable = (summary.falhas || 0) - failures.length;
    if (unreadable > 0) {
      text += " " + pluralize(unreadable, "não pôde ser lida", "não puderam ser lidas")
        + " desde a abertura da pasta.";
    }
    return text;
  }

  /* Step 4 fits the window: the fixed column says in words what will be recorded and where. */
  function summaryNumber(key) {
    const summary = (state.data && state.data.summary) || {};
    return Math.max(0, Number(summary[key]) || 0);
  }

  function joinWords(parts) {
    if (parts.length < 2) return parts.join("");
    return parts.slice(0, -1).join(", ") + " e " + parts[parts.length - 1];
  }

  function leftOutText() {
    const total = summaryNumber("total_photos");
    if (!total) return "";
    const out = Math.max(0, total - toRecordCount());
    if (!out) return "Nenhuma foto fica de fora.";
    const chosen = Math.min(out, summaryNumber("left_out_photos"));
    const unread = Math.min(out - chosen, summaryNumber("read_failures"));
    const parts = [];
    if (chosen) parts.push(pluralize(chosen, "que você deixou de fora", "que você deixou de fora"));
    if (unread) {
      parts.push(pluralize(unread, "que o programa não conseguiu ler", "que o programa não conseguiu ler"));
    }
    return pluralize(out, "fica", "ficam") + " de fora: " + joinWords(parts) + ".";
  }

  function renderExportSummary() {
    const toRecord = toRecordCount();
    /* With nothing to record the notice below says so, once. */
    byId("export-summary-text").textContent = toRecord
      ? pluralize(toRecord, "foto será gravada", "fotos serão gravadas") + "."
      : "";
    byId("export-summary-out").textContent = leftOutText();
    const status = exportUi.status;
    byId("export-summary-kept").textContent = (status && status.resumo
      && status.resumo.na_pasta_texto) || "";
    const list = byId("export-summary-dests");
    list.innerHTML = "";
    const lines = [{ dest: byId("export-dest-input").value, profile: exportUi.profile }]
      .concat(exportUi.extras);
    lines.forEach(function (line) {
      const li = document.createElement("li");
      li.textContent = (PROFILE_LABELS[line.profile] || "Pasta") + ": "
        + (String(line.dest || "").trim() || "falta escolher a pasta.");
      list.appendChild(li);
    });
  }

  /* The less used options stay folded away, but never while something in them is on. */
  const EXPORT_SECTIONS = {
    "sec-export-types": function () {
      return exportUi.profile === "prova" || exportUi.profile === "impressao"
        || Boolean(byId("chk-print").checked);
    },
    "sec-export-sign": function () {
      return Boolean(byId("export-creator-input").value.trim()
        || byId("export-copyright-input").value.trim());
    },
    "sec-export-later": function () {
      return queueEntries().some(function (entry) {
        return entry.sessao === state.sessionId
          && (entry.estado === "aguardando" || entry.estado === "gravando");
      });
    }
  };

  function renderExportSections() {
    Object.keys(EXPORT_SECTIONS).forEach(function (id) {
      const inUse = Boolean(state.sessionId) && EXPORT_SECTIONS[id]();
      if (inUse && !exportUi.sectionsInUse[id]) byId(id).open = true;
      exportUi.sectionsInUse[id] = inUse;
      byId(id + "-state").classList.toggle("hidden", !inUse);
    });
  }

  function renderFailures(failures) {
    const list = byId("export-failures");
    list.innerHTML = "";
    failures.forEach(function (item) {
      const li = document.createElement("li");
      li.textContent = item.nome + ": " + item.motivo;
      list.appendChild(li);
    });
  }

  function renderExport() {
    if (!state.data) return;
    const status = exportUi.status || {};
    const phase = exportPhase();
    const running = phase === "em_andamento";
    const paused = phase === "pausada";
    const locked = running || paused || exportUi.busy;
    const summary = status.resumo || {};
    const failures = status.falhas || [];

    byId("export-empty-notice").classList.toggle("hidden", toRecordCount() > 0);
    const toRecord = toRecordCount();
    byId("btn-export-start").textContent = toRecord === 1 ? "Gravar a foto"
      : toRecord > 1 ? "Gravar as " + formatCount(toRecord) + " fotos" : "Gravar as fotos";
    byId("export-empty-why").textContent = summaryNumber("total_photos")
      ? "Todas as fotos ficaram de fora ou não puderam ser lidas. Volte a \"2. Editar as fotos\" "
        + "e use \"Voltar a gravar\" nas fotos que você quer."
      : "Este ensaio não tem fotos.";
    ["export-dest-input", "chk-print", "export-creator-input", "export-copyright-input",
      "btn-export-check"].forEach(function (id) {
      byId(id).disabled = locked;
    });
    byId("btn-export-start").disabled = !startAllowed();
    const finished = phase === "concluida" || phase === "cancelada";
    const showEstimate = Boolean(exportUi.estimate) && !finished && !running;
    byId("export-estimate").textContent = showEstimate ? exportUi.estimate.texto : "";
    renderDestRows(locked, showEstimate);
    const dests = statusDests();
    const multi = dests.length > 1;
    const message = exportUi.message || status.mensagem || "";
    byId("export-message").textContent = message;
    setAlertRole("export-message", Boolean(message));

    const resultLineNow = resultText(phase, summary, failures);
    byId("export-progress-box").classList.toggle(
      "hidden",
      phase === "nenhuma" || !(running || paused || resultLineNow)
    );
    byId("export-progress-title").textContent = running || paused
      ? "Andamento da gravação" : "Resultado da gravação";
    byId("export-start-hint").textContent = paused
      ? "Há uma gravação pausada: continue ou cancele antes de começar outra."
      : (running ? "Há uma gravação em andamento: aguarde terminar ou cancele antes de começar outra."
        : (originUnavailable() ? ORIGIN_BLOCK_HINT : ""));
    const done = summary.exportadas || 0;
    const total = done + (summary.a_exportar || 0);
    const pct = total > 0 ? Math.round((done * 100) / total) : (phase === "concluida" ? 100 : 0);
    byId("export-progress").classList.toggle("hidden", phase === "cancelada");
    byId("export-progress").setAttribute("aria-valuenow", String(pct));
    byId("export-progress-fill").style.width = pct + "%";
    let progress = "";
    if (running) {
      progress = status.pausando
        ? "Pausando… a foto atual termina e a gravação para em seguida."
        : "Gravando… " + done + " de " + pluralize(total, "foto", "fotos") + ".";
    } else if (paused) {
      progress = "Gravação pausada: " + done + " de " + pluralize(total, "foto gravada", "fotos gravadas")
        + ". Clique em Continuar para terminar a gravação ou em Cancelar para desistir dela.";
    }
    const wait = paused ? exportWaitSeconds() : 0;
    if (wait > 0) {
      progress += " Aguarde cerca de " + pluralize(wait, "segundo", "segundos")
        + " para continuar, pois a gravação anterior foi interrompida há pouco.";
    }
    byId("export-progress-text").textContent = progress;

    const reason = paused && !multi ? status.motivo_pausa || "" : "";
    byId("export-reason").textContent = reason;
    byId("export-reason").classList.toggle("hidden", !reason);
    setAlertRole("export-reason", Boolean(reason));

    /* While it records, the recap makes room so the progress shows without scrolling. */
    byId("export-side").classList.toggle("recording", running || paused);
    byId("btn-export-pause").classList.toggle("hidden", !running);
    byId("btn-export-pause").disabled = Boolean(status.pausando) || exportUi.busy;
    byId("btn-export-resume").classList.toggle("hidden", !paused);
    byId("btn-export-resume").disabled = exportUi.busy || wait > 0;
    byId("btn-export-cancel").classList.toggle("hidden", !(running || paused));
    byId("btn-export-cancel").disabled = exportUi.busy;
    byId("export-cancel-confirm").classList.toggle(
      "hidden",
      !(exportUi.confirmingCancel && (running || paused))
    );

    let resultLine = resultText(phase, summary, failures);
    if (multi && resultLine && summary.texto && (phase === "concluida" || phase === "cancelada")) {
      resultLine = summary.texto;
    }
    if (resultLine && summary.na_pasta_texto) {
      resultLine += " " + summary.na_pasta_texto;
    }
    byId("export-result").textContent = resultLine;
    byId("export-progress-text").classList.toggle("hidden", !byId("export-progress-text").textContent);
    byId("export-progress-actions").classList.toggle("hidden", !(running || paused));
    renderDestProgress(multi && (running || paused || resultLine) ? dests : []);
    renderFailures(multi ? [] : failures);
    renderExportSummary();
    renderQueueButton();
    ensureFocusVisible();
  }

  function stopExportPolling() {
    if (exportUi.pollTimer) clearTimeout(exportUi.pollTimer);
    exportUi.pollTimer = null;
  }

  function scheduleExportPoll() {
    stopExportPolling();
    if (exportPhase() === "em_andamento" || (exportPhase() === "pausada" && exportWaitSeconds() > 0)) {
      exportUi.pollTimer = setTimeout(function () {
        exportUi.pollTimer = null;
        refreshExportStatus();
      }, EXPORT_POLL_MS);
    }
  }

  function rebuildRowsFromStatus(dests) {
    const known = function (item) {
      return PROFILE_LABELS[item.perfil] ? item.perfil : "pen_drive";
    };
    byId("export-dest-input").value = dests[0].destino || "";
    exportUi.profile = known(dests[0]);
    byId("chk-print").checked = Boolean(dests[0].impressao);
    exportUi.extras = dests.slice(1, MAX_EXTRA_DESTS + 1).map(function (item) {
      return { dest: item.destino || "", profile: known(item), print: Boolean(item.impressao) };
    });
  }

  function applyExportStatus(status) {
    exportUi.status = status && typeof status === "object" ? status : null;
    if (exportPhase() !== "pausada" && exportPhase() !== "em_andamento") {
      exportUi.confirmingCancel = false;
    }
    const dest = byId("export-dest-input");
    const dests = statusDests();
    if (!exportUi.destTouched && dests.length > 1) {
      rebuildRowsFromStatus(dests);
    } else if (!exportUi.destTouched && exportUi.status && exportUi.status.destino
      && !dest.value.trim()) {
      dest.value = exportUi.status.destino;
    }
    if (exportPhase() !== "nenhuma") exportUi.estimate = null;
    scheduleExportPoll();
    updateUndoButton();
    renderExportNotice();
    renderExport();
    if (exportUi.focusIntent === "resume" && exportPhase() === "pausada") {
      exportUi.focusIntent = null;
      focusNextAction(["btn-export-resume", "btn-export-cancel"]);
    } else if (exportUi.focusIntent && !exportInFlight()) {
      exportUi.focusIntent = null;
    }
  }

  async function refreshExportStatus() {
    if (!state.sessionId) return;
    const seq = ++exportUi.pollSeq;
    const sessionId = state.sessionId;
    try {
      const status = await requestServer(exportPath(""), "GET");
      if (seq !== exportUi.pollSeq || sessionId !== state.sessionId) return;
      exportUi.pollErrors = 0;
      applyExportStatus(status);
    } catch (_e) {
      if (seq !== exportUi.pollSeq) return;
      exportUi.pollErrors += 1;
      if (exportUi.pollErrors >= EXPORT_MAX_POLL_ERRORS) {
        stopExportPolling();
        exportUi.message = "A conexão com o programa foi perdida. Recarregue a página para ver o andamento.";
        renderExport();
      } else {
        scheduleExportPoll();
      }
    }
  }

  function resetExportForSession(sessionId) {
    stopExportPolling();
    ++exportUi.pollSeq;
    exportUi.sessionId = sessionId;
    exportUi.status = null;
    exportUi.estimate = null;
    exportUi.message = "";
    exportUi.pollErrors = 0;
    exportUi.confirmingCancel = false;
    exportUi.destTouched = false;
    exportUi.focusIntent = null;
    exportUi.busy = false;
    exportUi.profile = "pen_drive";
    exportUi.extras = [];
    exportUi.rowWarn = false;
    exportUi.focusId = null;
    exportUi.sectionsInUse = {};
    byId("export-queue-message").textContent = "";
    byId("chk-print").checked = false;
    byId("export-dest-input").value = "";
    renderExportNotice();
    updateUndoButton();
    renderExport();
    refreshExportStatus();
  }

  function prepareExportStep() {
    if (!exportUi.prepared) {
      exportUi.prepared = true;
      if (!byId("export-creator-input").value) {
        byId("export-creator-input").value = readSavedName(SAVED_NAME_KEYS.creator);
      }
      if (!byId("export-copyright-input").value) {
        byId("export-copyright-input").value = readSavedName(SAVED_NAME_KEYS.copyright);
      }
    }
    refreshExportStatus();
  }

  function optionsChanged() {
    exportUi.estimate = null;
    exportUi.message = "";
    renderExport();
  }

  async function runEstimate() {
    const options = exportOptions();
    const firstDest = options.destinos ? options.destinos[0].destino : options.destino;
    if (!firstDest) {
      exportUi.message = "Informe a pasta onde as fotos prontas serão gravadas.";
      return null;
    }
    if (extrasIncomplete()) {
      exportUi.rowWarn = true;
      return null;
    }
    const sid = state.sessionId;
    exportUi.message = "";
    const estimate = await requestServer(exportPath("/estimate"), "POST", options);
    if (sid !== state.sessionId) return null;
    if (estimate.erro) {
      exportUi.message = estimate.erro;
      exportUi.estimate = { cabe: false, texto: "" };
    } else {
      exportUi.estimate = estimate;
    }
    return estimate;
  }

  async function checkExportSpace() {
    if (exportUi.busy) return;
    const sid = state.sessionId;
    exportUi.busy = true;
    renderExport();
    try {
      await runEstimate();
    } catch (err) {
      if (sid === state.sessionId) {
        exportUi.estimate = null;
        exportUi.message = err.message;
      }
    } finally {
      if (sid === state.sessionId) {
        exportUi.busy = false;
        renderExport();
      }
    }
  }

  async function startExport() {
    if (!startAllowed()) return;
    const sid = state.sessionId;
    exportUi.busy = true;
    renderExport();
    try {
      exportUi.message = "";
      const status = await requestServer(exportPath(""), "POST", exportOptions());
      if (sid !== state.sessionId) return;
      ++exportUi.pollSeq;
      exportUi.pollErrors = 0;
      applyExportStatus(status);
    } catch (err) {
      if (sid === state.sessionId) {
        exportUi.message = err.message;
        exportUi.estimate = null;
      }
    } finally {
      if (sid === state.sessionId) {
        exportUi.busy = false;
        renderExport();
      }
    }
  }

  async function exportAction(name) {
    if (exportUi.busy) return;
    const sid = state.sessionId;
    exportUi.busy = true;
    exportUi.message = "";
    exportUi.confirmingCancel = false;
    renderExport();
    try {
      ++exportUi.pollSeq;
      const status = await requestServer(exportPath("/" + name), "POST", {});
      if (sid !== state.sessionId) return;
      applyExportStatus(status);
    } catch (err) {
      if (sid === state.sessionId) {
        exportUi.message = err.message;
        await refreshExportStatus();
      }
    } finally {
      if (sid === state.sessionId) {
        exportUi.busy = false;
        renderExport();
        focusNextAction();
      }
    }
  }

  function chooseProfile(profile) {
    exportUi.profile = profile;
    optionsChanged();
  }

  function rowsLocked() {
    return exportInFlight() || exportUi.busy;
  }

  function editRows(change) {
    if (rowsLocked()) return;
    exportUi.destTouched = true;
    change();
    optionsChanged();
  }

  byId("btn-add-dest").addEventListener("click", function () {
    editRows(function () {
      if (exportUi.extras.length >= MAX_EXTRA_DESTS) return;
      exportUi.rowWarn = false;
      exportUi.extras.push({ dest: "", profile: "pen_drive", print: false });
    });
    const added = exportUi.extras.length;
    if (added) byId("export-extra-" + added + "-dest").focus();
  });

  function wireExtraRow(i) {
    const prefix = "export-extra-" + i;
    const row = function () { return exportUi.extras[i - 1]; };
    byId(prefix + "-dest").addEventListener("input", function () {
      editRows(function () {
        if (row()) row().dest = byId(prefix + "-dest").value;
      });
    });
    byId(prefix + "-type").addEventListener("change", function () {
      editRows(function () {
        if (row()) row().profile = byId(prefix + "-type").value;
      });
    });
    byId(prefix + "-print").addEventListener("change", function () {
      editRows(function () {
        if (row()) row().print = Boolean(byId(prefix + "-print").checked);
      });
    });
    byId("btn-pick-extra-" + i).addEventListener("click", function () {
      if (rowsLocked()) return;
      pickFolderInto("btn-pick-extra-" + i, prefix + "-dest", prefix + "-note", function () {
        editRows(function () {
          if (row()) row().dest = byId(prefix + "-dest").value;
        });
      });
    });
    byId("btn-remove-extra-" + i).addEventListener("click", function () {
      if (rowsLocked()) return;
      editRows(function () { exportUi.extras.splice(i - 1, 1); });
      byId("btn-add-dest").focus();
    });
  }
  for (let i = 1; i <= MAX_EXTRA_DESTS; i++) wireExtraRow(i);

  byId("export-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
  });
  byId("btn-profile-pen").addEventListener("click", function () { chooseProfile("pen_drive"); });
  byId("btn-profile-banlek").addEventListener("click", function () { chooseProfile("banlek"); });
  byId("btn-profile-prova").addEventListener("click", function () { chooseProfile("prova"); });
  byId("btn-profile-impressao").addEventListener("click", function () {
    chooseProfile("impressao");
  });
  byId("export-dest-input").addEventListener("input", function () {
    exportUi.destTouched = true;
    optionsChanged();
  });
  byId("chk-print").addEventListener("change", optionsChanged);
  byId("export-creator-input").addEventListener("input", function () {
    saveName(SAVED_NAME_KEYS.creator, byId("export-creator-input").value.trim());
    optionsChanged();
  });
  byId("export-copyright-input").addEventListener("input", function () {
    saveName(SAVED_NAME_KEYS.copyright, byId("export-copyright-input").value.trim());
    optionsChanged();
  });
  byId("btn-export-view-result").addEventListener("click", function () { setStep(4); });
  byId("btn-export-check").addEventListener("click", checkExportSpace);
  byId("btn-export-start").addEventListener("click", startExport);
  byId("btn-export-pause").addEventListener("click", function () {
    exportUi.focusIntent = "resume";
    exportAction("pause");
  });
  byId("btn-export-resume").addEventListener("click", function () { exportAction("resume"); });
  byId("btn-export-cancel").addEventListener("click", function () {
    exportUi.confirmingCancel = true;
    renderExport();
    focusEl("btn-export-cancel-no");
  });
  byId("btn-export-cancel-no").addEventListener("click", function () {
    exportUi.confirmingCancel = false;
    renderExport();
    focusEl("btn-export-cancel");
  });
  byId("btn-export-cancel-yes").addEventListener("click", function () { exportAction("cancel"); });
  /* EXPORT-UI-END */

  /* QUEUE-UI-BEGIN: fila de gravação e resumo de retorno (F12) */
  const QUEUE_POLL_MS = 2000;
  const QUEUE_MAX_POLL_ERRORS = 5;
  const queueUi = {
    data: null,
    seq: 0,
    busy: false,
    open: false,
    pollTimer: null,
    pollErrors: 0,
    closed: false,
    awakeTouched: false,
    summaryOpenedFor: null,
    confirmingCancel: false,
    signature: null,
    message: "",
    focusKey: null,
  };
  const QUEUE_QUEUED_TEXT = "Este ensaio ficou na fila. Você pode abrir outro ensaio ou começar a fila.";

  function queueEntries() {
    return queueUi.data && Array.isArray(queueUi.data.entradas) ? queueUi.data.entradas : [];
  }

  function queueState() {
    return (queueUi.data && queueUi.data.estado) || "parada";
  }

  function queueActive() {
    const phase = queueState();
    return phase === "rodando" || phase === "pausando";
  }

  function queueSummary() {
    return queueUi.data && queueUi.data.resumo ? queueUi.data.resumo : null;
  }

  function queueButtonAllowed() {
    if (!state.sessionId || exportUi.busy || queueUi.busy || exportInFlight()) return false;
    if (toRecordCount() === 0) return false;
    if (originUnavailable()) return false;
    if (!byId("export-dest-input").value.trim()) return false;
    return !extrasIncomplete();
  }

  function renderQueueButton() {
    byId("btn-export-queue").disabled = !queueButtonAllowed();
    renderExportSections();
  }

  function entryStateWords(entry) {
    if (entry.estado === "aguardando") return "esperando";
    if (entry.estado === "gravando") {
      return "gravando " + (entry.feitas || 0) + " de " + (entry.total || 0);
    }
    if (entry.estado === "pronta") return "pronto";
    if (entry.estado === "parou") return "parou: " + (entry.motivo || "precisa da sua atenção.");
    if (entry.estado === "cancelada") return "cancelado";
    return "";
  }

  function plural(count, one, many) {
    return String(count) + " " + (count === 1 ? one : many);
  }

  function durationWords(seconds) {
    const minutes = Math.round((Number(seconds) || 0) / 60);
    if (minutes < 1) return "menos de 1 minuto";
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    const parts = [];
    if (hours) parts.push(plural(hours, "hora", "horas"));
    if (rest) parts.push(plural(rest, "minuto", "minutos"));
    return parts.join(" e ");
  }

  function photoNumbersText(fotos) {
    const f = fotos || {};
    const n = function (key) { return Number(f[key]) || 0; };
    return plural(n("gravadas"), "gravada", "gravadas") + " · "
      + plural(n("nao_aprovadas"), "deixada de fora", "deixadas de fora") + " · "
      + n("com_falha") + " com falha · "
      + n("faltando") + " faltando";
  }

  function summaryDestWords(dest) {
    const done = dest.feitas || 0;
    const total = dest.total || 0;
    if (dest.estado === "concluida") return "pronto " + done + " de " + total;
    if (dest.estado === "em_andamento") return "gravando " + done + " de " + total;
    if (dest.estado === "cancelada") return "cancelado";
    return "parou: " + (dest.motivo || "gravou " + done + " de " + total);
  }

  function makeEl(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function queueBase(entryId, action) {
    return "/api/queue/" + encodeURIComponent(entryId) + "/" + action;
  }

  function entryButton(label, ariaName, key, handler, disabled) {
    const btn = makeEl("button", label, "btn btn-secondary");
    btn.setAttribute("type", "button");
    btn.setAttribute("aria-label", label + ": " + ariaName);
    btn.setAttribute("data-key", key);
    btn.disabled = disabled;
    btn.addEventListener("click", handler);
    return btn;
  }

  function renderQueueEntry(entry, locked) {
    const li = makeEl("li");
    li.appendChild(makeEl("span", entry.nome || "Ensaio", "queue-name"));
    li.appendChild(makeEl("span", entryStateWords(entry), "queue-entry-state"));
    if (entry.texto) li.appendChild(makeEl("span", entry.texto, "helper-text"));
    const actions = makeEl("div", undefined, "queue-entry-actions");
    const name = entry.nome || "ensaio";
    const id = entry.id;
    if (entry.estado === "aguardando") {
      actions.appendChild(entryButton("Subir", name, "up-" + id, function () {
        return queueAction(queueBase(id, "move"), { direcao: "subir" }, "up-" + id);
      }, locked));
      actions.appendChild(entryButton("Descer", name, "down-" + id, function () {
        return queueAction(queueBase(id, "move"), { direcao: "descer" }, "down-" + id);
      }, locked));
    }
    if (entry.estado === "parou" || entry.estado === "cancelada") {
      actions.appendChild(entryButton("Tentar de novo", name, "retry-" + id, function () {
        return queueAction(queueBase(id, "retry"), {}, "retry-" + id);
      }, locked));
    }
    if (entry.estado !== "gravando") {
      actions.appendChild(entryButton("Tirar da fila", name, "remove-" + id, function () {
        return queueAction(queueBase(id, "remove"), {}, null);
      }, locked));
    }
    if (actions.children.length) li.appendChild(actions);
    return li;
  }

  function findSessionForEntry(ensaio) {
    if (ensaio.sessao) return ensaio.sessao;
    const entry = queueEntries().find(function (item) { return item.id === ensaio.entrada; });
    return entry ? entry.sessao : null;
  }

  async function openQueueSession(ensaio, forced) {
    const sessionId = findSessionForEntry(ensaio);
    if (!sessionId) {
      queueUi.message = "Este ensaio não está mais na lista da fila.";
      renderQueue();
      return;
    }
    /* F33 */
    if (forced !== true && sessionId !== state.sessionId && !(await saveSettle())) {
      switchAsk(function (force) { return openQueueSession(ensaio, force); });
      return;
    }
    try {
      const loaded = await requestServer("/api/sessions/" + encodeURIComponent(sessionId), "GET");
      state.selectedGroupId = null;
      state.selectedPhotoId = null;
      ingestSessionState(loaded);
      setStep(4);
    } catch (err) {
      queueUi.message = err.message;
      renderQueue();
    }
  }

  function renderSummaryEnsaio(ensaio) {
    const li = makeEl("li");
    li.appendChild(makeEl("strong", ensaio.nome || "Ensaio"));
    if (ensaio.texto) li.appendChild(makeEl("p", ensaio.texto));
    li.appendChild(makeEl("p", photoNumbersText(ensaio.fotos)));
    const dests = Array.isArray(ensaio.destinos) ? ensaio.destinos : [];
    if (dests.length) {
      const list = makeEl("ul");
      dests.forEach(function (dest) {
        list.appendChild(makeEl("li", (dest.rotulo || "Pasta") + ": " + summaryDestWords(dest)));
      });
      li.appendChild(list);
    }
    (Array.isArray(ensaio.pendencias) ? ensaio.pendencias : []).forEach(function (item) {
      const row = makeEl("div", undefined, "queue-entry-actions");
      row.appendChild(makeEl("span", item.texto || ""));
      if (item.acao === "retry") {
        const btn = makeEl("button", "Tentar de novo", "btn btn-secondary");
        btn.setAttribute("type", "button");
        btn.setAttribute("aria-label", "Tentar de novo: " + (ensaio.nome || "ensaio"));
        btn.disabled = queueUi.busy;
        btn.addEventListener("click", function () {
          return queueAction(queueBase(ensaio.entrada, "retry"), {}, null);
        });
        row.appendChild(btn);
      } else if (item.acao === "abrir") {
        const btn = makeEl("button", "Abrir este ensaio", "btn btn-secondary");
        btn.setAttribute("type", "button");
        btn.setAttribute("aria-label", "Abrir este ensaio: " + (ensaio.nome || "ensaio"));
        btn.addEventListener("click", function () { return openQueueSession(ensaio); });
        row.appendChild(btn);
      }
      li.appendChild(row);
    });
    return li;
  }

  function toggleSummaryText(entries) {
    const waiting = entries.filter(function (e) { return e.estado === "aguardando"; }).length;
    const phase = queueState();
    if (phase === "rodando") return "gravando agora";
    if (phase === "pausando") return "terminando a foto atual";
    if (queueSummary()) return "há um resumo para você";
    if (waiting) return plural(waiting, "ensaio esperando", "ensaios esperando");
    return plural(entries.length, "ensaio", "ensaios");
  }

  function queueSignature() {
    return queueState() + "|" + queueEntries().map(function (e) {
      return e.id + ":" + e.estado;
    }).join(",");
  }

  function renderQueue() {
    const data = queueUi.data || {};
    const entries = queueEntries();
    const resumo = queueSummary();
    const aviso = data.aviso || "";
    const phase = queueState();
    const visible = entries.length > 0 || Boolean(resumo) || Boolean(aviso);
    byId("queue-panel").classList.toggle("hidden", !visible);
    const open = visible && queueUi.open;
    byId("queue-body").classList.toggle("hidden", !open);
    byId("btn-queue-toggle").setAttribute("aria-expanded", open ? "true" : "false");
    byId("queue-toggle-summary").textContent = visible ? toggleSummaryText(entries) : "";
    const signature = queueSignature();
    if (queueUi.signature !== null && queueUi.signature !== signature && visible) {
      byId("queue-live").textContent = "Fila de gravação: " + toggleSummaryText(entries) + ".";
    }
    queueUi.signature = signature;

    byId("queue-warning").textContent = aviso;
    byId("queue-warning").classList.toggle("hidden", !aviso);

    byId("queue-summary").classList.toggle("hidden", !resumo);
    const summaryList = byId("queue-summary-list");
    summaryList.innerHTML = "";
    if (resumo) {
      byId("queue-summary-text").textContent = resumo.texto || "";
      byId("queue-summary-duration").textContent = "Tempo total: "
        + durationWords(resumo.duracao_segundos) + ".";
      (Array.isArray(resumo.ensaios) ? resumo.ensaios : []).forEach(function (ensaio) {
        summaryList.appendChild(renderSummaryEnsaio(ensaio));
      });
    }

    const locked = queueUi.busy || phase === "pausando";
    const list = byId("queue-list");
    list.innerHTML = "";
    entries.forEach(function (entry) { list.appendChild(renderQueueEntry(entry, locked)); });

    const waiting = entries.some(function (e) { return e.estado === "aguardando"; });
    byId("queue-state-text").textContent = phase === "pausando"
      ? "Terminando a foto atual…"
      : (phase === "rodando" ? "A fila está gravando, um ensaio de cada vez." : "");
    byId("btn-queue-start").classList.toggle("hidden", !(phase === "parada" && waiting));
    byId("btn-queue-start").disabled = queueUi.busy;
    byId("btn-queue-pause").classList.toggle("hidden", !queueActive());
    byId("btn-queue-pause").disabled = locked;
    byId("btn-queue-cancel").classList.toggle("hidden", !queueActive());
    byId("btn-queue-cancel").disabled = locked;
    byId("queue-cancel-confirm").classList.toggle(
      "hidden", !(queueUi.confirmingCancel && phase === "rodando")
    );

    const available = data.manter_acordado_disponivel !== false;
    const awake = byId("chk-queue-awake");
    if (queueActive() || !queueUi.awakeTouched) awake.checked = Boolean(data.manter_acordado);
    awake.disabled = !available || queueActive() || queueUi.busy;
    byId("queue-awake-unavailable").classList.toggle("hidden", available);
    byId("queue-message").textContent = queueUi.message;
    setAlertRole("queue-message", Boolean(queueUi.message));
    renderQueueButton();
  }

  function stopQueuePolling() {
    if (queueUi.pollTimer) clearTimeout(queueUi.pollTimer);
    queueUi.pollTimer = null;
  }

  function scheduleQueuePoll() {
    stopQueuePolling();
    if (queueUi.closed || !queueActive()) return;
    queueUi.pollTimer = setTimeout(function () {
      queueUi.pollTimer = null;
      refreshQueue();
    }, QUEUE_POLL_MS);
  }

  function applyQueue(body) {
    queueUi.data = body && typeof body === "object" ? body : null;
    queueUi.pollErrors = 0;
    if (!queueActive()) queueUi.confirmingCancel = false;
    const resumo = queueSummary();
    if (resumo && queueUi.summaryOpenedFor !== resumo.quando) {
      queueUi.summaryOpenedFor = resumo.quando;
      queueUi.open = true;
    }
    renderQueue();
    scheduleQueuePoll();
  }

  async function refreshQueue() {
    const seq = ++queueUi.seq;
    try {
      const body = await requestServer("/api/queue", "GET");
      if (seq !== queueUi.seq || queueUi.closed) return;
      applyQueue(body);
    } catch (_e) {
      if (seq !== queueUi.seq || queueUi.closed) return;
      queueUi.pollErrors += 1;
      if (queueUi.pollErrors >= QUEUE_MAX_POLL_ERRORS) {
        stopQueuePolling();
        queueUi.message = "A conexão com o programa foi perdida. Recarregue a página para ver a fila.";
        renderQueue();
      } else {
        scheduleQueuePoll();
      }
    }
  }

  function restoreQueueFocus(key) {
    const target = key && (key.charAt(0) === "#" ? byId(key.slice(1)) : walkFor(byId("queue-list"), key));
    if (target && !target.classList.contains("hidden") && !target.disabled) target.focus();
    else if (!byId("queue-panel").classList.contains("hidden")) byId("btn-queue-toggle").focus();
  }

  function walkFor(node, key) {
    if (node.getAttribute && node.getAttribute("data-key") === key) return node;
    for (const child of node.children || []) {
      const found = walkFor(child, key);
      if (found) return found;
    }
    return null;
  }

  async function queueAction(path, payload, focusKey) {
    if (queueUi.busy) return;
    queueUi.busy = true;
    queueUi.message = "";
    ++queueUi.seq;
    renderQueue();
    try {
      const body = await requestServer(path, "POST", payload);
      ++queueUi.seq;
      applyQueue(body);
    } catch (err) {
      queueUi.message = err.message;
    } finally {
      queueUi.busy = false;
      renderQueue();
      restoreQueueFocus(focusKey);
    }
  }

  async function enqueueCurrentSession() {
    if (!queueButtonAllowed()) return;
    const sid = state.sessionId;
    queueUi.busy = true;
    byId("export-queue-message").textContent = "";
    renderQueueButton();
    try {
      const payload = Object.assign({ sessao: sid }, exportOptions());
      const body = await requestServer("/api/queue", "POST", payload);
      ++queueUi.seq;
      applyQueue(body);
      byId("export-queue-message").textContent = QUEUE_QUEUED_TEXT;
      setAlertRole("export-queue-message", false);
    } catch (err) {
      byId("export-queue-message").textContent = err.message;
      setAlertRole("export-queue-message", true);
    } finally {
      queueUi.busy = false;
      renderQueue();
    }
  }

  byId("btn-export-queue").addEventListener("click", enqueueCurrentSession);
  byId("btn-queue-toggle").addEventListener("click", function () {
    queueUi.open = !queueUi.open;
    renderQueue();
    refreshQueue();
  });
  byId("btn-queue-start").addEventListener("click", function () {
    queueUi.confirmingCancel = false;
    queueAction("/api/queue/start", { manter_acordado: Boolean(byId("chk-queue-awake").checked) },
      "#btn-queue-pause");
  });
  byId("btn-queue-pause").addEventListener("click", function () {
    queueAction("/api/queue/pause", {}, null);
  });
  byId("btn-queue-cancel").addEventListener("click", function () {
    queueUi.confirmingCancel = true;
    renderQueue();
    byId("btn-queue-cancel-no").focus();
  });
  byId("btn-queue-cancel-no").addEventListener("click", function () {
    queueUi.confirmingCancel = false;
    renderQueue();
    byId("btn-queue-cancel").focus();
  });
  byId("btn-queue-cancel-yes").addEventListener("click", function () {
    queueUi.confirmingCancel = false;
    queueAction("/api/queue/cancel", {}, null);
  });
  byId("btn-queue-dismiss").addEventListener("click", function () {
    queueAction("/api/queue/summary/dismiss", {}, null);
  });
  byId("chk-queue-awake").addEventListener("change", function () {
    queueUi.awakeTouched = true;
  });
  /* QUEUE-UI-END */

  /* RELINK-UI-BEGIN */
  const RELINK_POLL_MS = 1500;
  const RELINK_MAX_POLL_ERRORS = 5;
  const ORIGIN_BLOCK_HINT = "Primeiro use Localizar pasta, no menu Ensaio.";
  const ORIGIN_GONE = /Não encontrei a pasta das fotos/;
  const ORIGIN_ROUTES = /\/(autosave|retry-read|redo-automatic|alerts\/fix|selection\/apply|apply)$/;
  const relinkUi = {
    sessionId: null,
    open: false,
    status: null,
    busy: false,
    error: "",
    note: "",
    seq: 0,
    timer: null,
    pollErrors: 0
  };
  /* F34-BEGIN */
  const restoreUi = {
    status: null, busy: false, message: "", seq: 0, timer: null, pollErrors: 0,
    info: null, inspectSeq: 0, opened: null, restored: null, tooLate: false,
  };
  const cacheUi = { confirming: false, busy: false, seq: 0 };
  const copyUi = { busy: false, seq: 0 };
  const f34 = { win: null, opener: null, menu: false, findFromMenu: false };
  /* F34-END */

  function formatCount(value) {
    return String(Math.max(0, Math.round(Number(value) || 0))).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  }

  function originUnavailable() {
    return Boolean(state.data && state.data.origem && state.data.origem.disponivel === false);
  }

  /* The program refused because the photo folder is away: nothing on screen is thrown out,
     and the notice that lets her show where the folder is now opens by itself. */
  function originNoticeFrom(failure) {
    if (!state.data || failure.status !== 400 || !ORIGIN_GONE.test(failure.message)) return;
    if (originUnavailable()) return;
    state.data.origem = { disponivel: false, texto: failure.message, pela_tela: true };
    renderOrigin();
    refreshRelink();
  }

  /* An action that reads the photos worked again: the notice this page raised goes away. */
  function originBackFrom(path, method) {
    const origin = state.data && state.data.origem;
    if (!origin || !origin.pela_tela || method === "GET" || !ORIGIN_ROUTES.test(path)) return;
    state.data.origem = { disponivel: true };
    renderOrigin();
  }

  function relinkPath(suffix) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + "/relink" + (suffix || "");
  }

  function relinkPhase() {
    return (relinkUi.status && relinkUi.status.estado) || "nenhuma";
  }

  function stopRelinkPolling() {
    if (relinkUi.timer) clearTimeout(relinkUi.timer);
    relinkUi.timer = null;
  }

  function resetRelinkForSession(sessionId) {
    stopRelinkPolling();
    ++relinkUi.seq;
    relinkUi.sessionId = sessionId;
    relinkUi.open = false;
    relinkUi.status = null;
    relinkUi.busy = false;
    relinkUi.error = "";
    relinkUi.note = "";
    relinkUi.pollErrors = 0;
    byId("relink-input").value = "";
    f34SessionChanged();  /* F34 */
    if (originUnavailable()) refreshRelink();
  }

  function renderRelinkResult(result) {
    const lines = byId("relink-result-lines");
    lines.innerHTML = "";
    const add = function (text) {
      const li = document.createElement("li");
      li.textContent = text;
      lines.appendChild(li);
    };
    const found = Number(result.encontradas) || 0;
    add(formatCount(found) + (found === 1 ? " encontrada" : " encontradas"));
    const missing = Number(result.faltando) || 0;
    if (missing > 0) {
      add(formatCount(missing) + (missing === 1 ? " não está nesta pasta" : " não estão nesta pasta"));
    }
    const movedCount = Number(result.mudaram_de_lugar) || 0;
    if (movedCount > 0) {
      add(formatCount(movedCount) + (movedCount === 1 ? " mudou de subpasta" : " mudaram de subpasta"));
    }
    const changed = Number(result.alteradas) || 0;
    if (changed > 0) {
      add(formatCount(changed) + " com o mesmo nome e conteúdo diferente, "
        + (changed === 1 ? "não usada" : "não usadas"));
    }
  }

  function renderRelink() {
    const unavailable = originUnavailable();
    const phase = relinkPhase();
    const checking = phase === "conferindo";
    const ready = phase === "pronta";
    const visible = unavailable || relinkUi.open || checking || ready;
    byId("origin-notice").classList.toggle("hidden", !visible);
    byId("origin-title").classList.toggle("hidden", !unavailable);
    byId("origin-text").classList.toggle("hidden", !unavailable);
    byId("origin-help").classList.toggle("hidden", !unavailable);
    byId("btn-relink-close").classList.toggle("hidden", unavailable || checking);
    byId("origin-text").textContent = unavailable
      ? ((state.data.origem && state.data.origem.texto) || "") : "";
    byId("relink-form").classList.toggle("hidden", checking || ready);
    byId("relink-progress").classList.toggle("hidden", !checking);
    byId("relink-result").classList.toggle("hidden", !ready);
    byId("relink-error").textContent = relinkUi.error;
    byId("relink-note").textContent = relinkUi.note;
    byId("btn-relink-search").disabled = relinkUi.busy;
    byId("btn-relink-pick").disabled = relinkUi.busy;
    if (checking) {
      const done = Number(relinkUi.status.conferidas) || 0;
      const total = Number(relinkUi.status.total) || 0;
      byId("relink-progress-text").textContent = "Conferindo as fotos… "
        + formatCount(done) + " de " + formatCount(total);
      const pct = total > 0 ? Math.min(100, Math.round((done * 100) / total)) : 0;
      byId("relink-bar").setAttribute("aria-valuenow", String(pct));
      byId("relink-bar-fill").style.width = pct + "%";
      byId("btn-relink-stop").disabled = relinkUi.busy;
    }
    if (ready) {
      const result = relinkUi.status.resultado || {};
      byId("relink-result-text").textContent = result.texto || relinkUi.status.texto || "";
      renderRelinkResult(result);
      byId("relink-careful").classList.toggle("hidden", result.exata !== false);
      byId("btn-relink-apply").disabled = relinkUi.busy || !(Number(result.encontradas) > 0);
      byId("btn-relink-retry").disabled = relinkUi.busy;
    }
  }

  function renderOrigin() {
    renderRelink();
    renderQueueButton();
  }

  function applyRelinkStatus(body) {
    const known = ["nenhuma", "conferindo", "pronta", "aplicada", "cancelada", "falhou"];
    if (!body || known.indexOf(body.estado) < 0) return;
    relinkUi.status = body;
    relinkUi.pollErrors = 0;
    relinkUi.note = "";
    if (body.estado === "cancelada" || body.estado === "falhou") {
      relinkUi.note = body.texto || "";
      relinkUi.status = null;
    }
    if (body.estado === "conferindo") {
      scheduleRelinkPoll();
    } else {
      stopRelinkPolling();
    }
    renderRelink();
  }

  function scheduleRelinkPoll() {
    stopRelinkPolling();
    relinkUi.timer = setTimeout(function () {
      relinkUi.timer = null;
      refreshRelink();
    }, RELINK_POLL_MS);
  }

  async function refreshRelink() {
    const sid = state.sessionId;
    if (!sid) return;
    const seq = ++relinkUi.seq;
    try {
      const body = await requestServer(relinkPath(""), "GET");
      if (seq !== relinkUi.seq || sid !== state.sessionId) return;
      applyRelinkStatus(body);
    } catch (err) {
      if (seq !== relinkUi.seq || sid !== state.sessionId) return;
      relinkUi.pollErrors += 1;
      if (relinkPhase() === "conferindo" && relinkUi.pollErrors < RELINK_MAX_POLL_ERRORS) {
        scheduleRelinkPoll();
      } else if (relinkPhase() === "conferindo") {
        relinkUi.error = err.message;
        renderRelink();
      }
    }
  }

  async function startRelink() {
    if (relinkUi.busy || !state.sessionId) return;
    const folder = byId("relink-input").value.trim();
    relinkUi.error = "";
    if (!folder) {
      relinkUi.error = "Escolha a pasta onde as fotos estão agora, ou cole o caminho dela.";
      renderRelink();
      byId("relink-input").focus();
      return;
    }
    const sid = state.sessionId;
    relinkUi.busy = true;
    renderRelink();
    try {
      const body = await requestServer(relinkPath(""), "POST", { pasta: folder });
      if (sid !== state.sessionId) return;
      ++relinkUi.seq;
      applyRelinkStatus(body);
    } catch (err) {
      if (sid !== state.sessionId) return;
      relinkUi.error = err.message;
    } finally {
      relinkUi.busy = false;
      if (sid === state.sessionId) renderRelink();
    }
  }

  async function stopRelink() {
    if (relinkUi.busy || !state.sessionId) return;
    const sid = state.sessionId;
    relinkUi.busy = true;
    ++relinkUi.seq;
    stopRelinkPolling();
    renderRelink();
    try {
      const body = await requestServer(relinkPath("/cancel"), "POST", {});
      if (sid !== state.sessionId) return;
      ++relinkUi.seq;
      if (body && body.estado === "conferindo") {
        applyRelinkStatus(body);
      } else {
        relinkUi.status = null;
        relinkUi.note = (body && body.texto) || "A conferência foi interrompida.";
      }
    } catch (err) {
      if (sid !== state.sessionId) return;
      relinkUi.status = null;
      relinkUi.error = err.message;
    } finally {
      relinkUi.busy = false;
      if (sid === state.sessionId) renderRelink();
    }
  }

  async function applyRelink() {
    const result = (relinkUi.status && relinkUi.status.resultado) || {};
    if (relinkUi.busy || !state.sessionId || !(Number(result.encontradas) > 0)) return;
    const sid = state.sessionId;
    relinkUi.busy = true;
    renderRelink();
    try {
      const body = await requestServer(relinkPath("/apply"), "POST", {});
      if (sid !== state.sessionId) return;
      ++relinkUi.seq;
      relinkUi.status = null;
      relinkUi.open = false;
      relinkUi.error = "";
      relinkUi.note = "";
      relinkUi.busy = false;
      if (body && body.state) ingestSessionState(body.state);
      renderRelink();
      libRefresh();  /* F33: the list still has the old name and "precisa ser localizada" */
      showBanner((body && body.texto) || "Pronto. O ensaio agora usa a pasta nova.");
    } catch (err) {
      if (sid !== state.sessionId) return;
      relinkUi.error = err.message;
    } finally {
      relinkUi.busy = false;
      if (sid === state.sessionId) renderRelink();
    }
  }

  function retryRelink() {
    relinkUi.status = null;
    relinkUi.error = "";
    relinkUi.note = "";
    renderRelink();
    byId("relink-input").focus();
  }

  function openRelinkPanel() {
    if (!state.sessionId) return;
    relinkUi.open = true;
    renderRelink();
    byId("relink-input").focus();
  }

  function closeRelinkPanel() {
    relinkUi.open = false;
    relinkUi.error = "";
    relinkUi.note = "";
    renderRelink();
    if (f34.findFromMenu) byId("btn-ensaio-menu").focus();  /* F34 */
    f34.findFromMenu = false;
  }

  byId("btn-relink-search").addEventListener("click", startRelink);
  byId("btn-relink-stop").addEventListener("click", stopRelink);
  byId("btn-relink-apply").addEventListener("click", applyRelink);
  byId("btn-relink-retry").addEventListener("click", retryRelink);
  byId("btn-relink-close").addEventListener("click", closeRelinkPanel);
  byId("relink-input").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      startRelink();
    }
  });
  byId("btn-relink-pick").addEventListener("click", function () {
    pickFolderInto("btn-relink-pick", "relink-input", "relink-pick-note", function () {
      byId("relink-input").focus();
    });
  });

  /* F34-BEGIN: the menu of the ensaio and the three windows (copy, restore, settings). */
  const F34_BEHIND = [
    "app-top", "app-main", "queue-panel", "status-banner", "close-confirm", "switch-warning",
    "update-notice",
  ];
  /* For each window: where the keyboard starts and its controls in order, each with the block
     that may hide it. */
  const F34_WINDOWS = {
    settings: {
      first: "btn-settings-close",
      controls: [["btn-cache-clear"], ["btn-cache-no", "cache-confirm"],
        ["btn-cache-yes", "cache-confirm"], ["chk-update-check"], ["btn-diagnostics"],
        ["btn-settings-close"]],
    },
    copy: {
      first: "archive-dest-input",
      controls: [["archive-dest-input"], ["btn-archive-pick"], ["btn-copy-close"],
        ["btn-archive-save"]],
    },
    restore: {
      first: "restore-file-input",
      controls: [["restore-file-input"], ["btn-restore-file-pick"], ["btn-restore-read"],
        ["restore-folder-input", "restore-folder-box"], ["btn-restore-pick", "restore-folder-box"],
        ["btn-restore-close"], ["btn-restore-cancel"], ["btn-restore-start"],
        ["btn-restore-again"], ["btn-restore-open"]],
    },
    learn: {  /* F09 */
      first: "btn-learn-cancel",
      controls: [["btn-learn-cancel"], ["btn-learn-apply"]],
    },
    regroup: {  /* F31 */
      first: "btn-regroup-compare",
      controls: [["chk-regroup-cameras"], ["regroup-list"], ["btn-regroup-keep"],
        ["btn-regroup-stop"], ["btn-regroup-compare"], ["btn-regroup-apply"]],
    },
  };
  const F34_MENU = ["btn-menu-copy", "btn-menu-find"];

  function f34Hidden(id) {
    return byId(id).classList.contains("hidden");
  }

  function f34Focusables() {
    return F34_WINDOWS[f34.win].controls.filter(function (pair) {
      const el = byId(pair[0]);
      return !el.disabled && !f34Hidden(pair[0]) && !(pair[1] && f34Hidden(pair[1]));
    }).map(function (pair) { return byId(pair[0]); });
  }

  function f34Behind(off) {
    F34_BEHIND.forEach(function (id) {
      const el = byId(id);
      el.inert = off;
      el.setAttribute("aria-hidden", off ? "true" : "false");
    });
  }

  function f34Open(name, opener) {
    f34MenuClose(false);
    f34.win = name;
    f34.opener = opener;
    byId(name + "-window").classList.remove("hidden");
    f34Behind(true);
    byId(F34_WINDOWS[name].first).focus();
  }

  function f34Close() {
    if (!f34.win) return;
    if (f34.win === "regroup") regroupClosed();  /* F31 */
    if (f34.win === "learn") learnWindowClosed();  /* F09 */
    byId(f34.win + "-window").classList.add("hidden");
    f34.win = null;
    f34Behind(false);
    const back = f34.opener;
    f34.opener = null;
    if (back) byId(back).focus();
  }

  /* A button that went grey while the program worked gave the keyboard away. */
  function f34FocusBack(name, id) {
    const active = document.activeElement;
    if (f34.win === name && (!active || active === document.body || active.id === id)) {
      byId(id).focus();
    }
  }

  function f34MenuOpen() {
    f34.menu = true;
    byId("ensaio-menu").classList.remove("hidden");
    byId("btn-ensaio-menu").setAttribute("aria-expanded", "true");
    byId(F34_MENU[0]).focus();
  }

  function f34MenuClose(giveBack) {
    if (!f34.menu) return;
    f34.menu = false;
    byId("ensaio-menu").classList.add("hidden");
    byId("btn-ensaio-menu").setAttribute("aria-expanded", "false");
    if (giveBack) byId("btn-ensaio-menu").focus();
  }

  function f34Busy() {
    return Boolean(f34.win || f34.menu);
  }

  /* With a window or the menu open the keys are theirs: no shortcut of the editor acts. */
  function f34Key(ev) {
    if (f34.win) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        if (f34.win === "regroup") regroupLeave();  /* F31 */
        else f34Close();
      } else if (ev.key === "Tab") {
        ev.preventDefault();
        const list = f34Focusables();
        const at = list.indexOf(ev.target);
        const next = at < 0 ? 0 : at + (ev.shiftKey ? -1 : 1);
        list[(next + list.length) % list.length].focus();
      }
      return true;
    }
    if (!f34.menu) {
      if (ev.key === "ArrowDown" && ev.target === byId("btn-ensaio-menu")) {
        ev.preventDefault();
        f34MenuOpen();
        return true;
      }
      return false;
    }
    const at = F34_MENU.map(byId).indexOf(ev.target);
    const last = F34_MENU.length - 1;
    const go = {
      ArrowDown: at >= last ? 0 : at + 1, ArrowUp: at <= 0 ? last : at - 1, Home: 0, End: last,
    }[ev.key];
    if (go !== undefined) {
      ev.preventDefault();
      byId(F34_MENU[go]).focus();
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      f34MenuClose(true);
    } else if (ev.key === "Tab") {
      f34MenuClose(true);  /* the key itself then goes on from the menu button */
    }
    return true;
  }

  function f34SessionChanged() {
    f34MenuClose(false);
    f34.findFromMenu = false;
    ++copyUi.seq;
    if (["copy", "regroup", "learn"].indexOf(f34.win) >= 0) f34Close();  /* F31, F09 */
    byId("archive-message").textContent = "";
    if (restoreUi.restored && restoreUi.restored === state.sessionId
      && restoreUi.opened !== state.sessionId) restoreClear();
  }

  function f34When(iso) {
    const when = new Date(iso);
    if (!iso || Number.isNaN(when.getTime())) return "";
    const two = function (n) { return String(n).padStart(2, "0"); };
    return two(when.getDate()) + "/" + two(when.getMonth() + 1) + "/" + when.getFullYear()
      + " às " + saveClock(iso);
  }

  /* The window of the system, or why there is none; returns the chosen path. */
  async function f34Pick(route, buttonId, noteId) {
    const button = byId(buttonId);
    const note = byId(noteId);
    button.disabled = true;
    note.classList.add("hidden");
    note.textContent = "";
    let chosen = null;
    try {
      const out = await requestServer(route, "POST", {});
      if (out && out.caminho) {
        chosen = out.caminho;
      } else if (out && out.indisponivel) {
        note.textContent = out.texto || "Digite ou cole o caminho no campo.";
        note.classList.remove("hidden");
      }
    } catch (err) {
      note.textContent = err.message;
      note.classList.remove("hidden");
    }
    button.disabled = false;
    return chosen;
  }

  function f34Enter(inputId, action) {
    byId(inputId).addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        action();
      }
    });
  }

  /* Preview space */
  async function loadCacheInfo() {
    const seq = ++cacheUi.seq;
    let text;
    try {
      const out = await requestServer("/api/cache", "GET");
      text = (out.bytes === null ? "Tamanho desconhecido. " : "") + (out.texto || "");
    } catch (err) {
      text = err.message;
    }
    if (seq === cacheUi.seq) byId("cache-text").textContent = text;
  }

  function renderCacheConfirm() {
    byId("cache-confirm").classList.toggle("hidden", !cacheUi.confirming);
    byId("btn-cache-clear").classList.toggle("hidden", cacheUi.confirming);
    byId("btn-cache-clear").disabled = cacheUi.busy;
  }

  async function clearCache() {
    if (cacheUi.busy) return;
    cacheUi.confirming = false;
    cacheUi.busy = true;
    renderCacheConfirm();
    byId("cache-message").textContent = "Liberando espaço…";
    try {
      const out = await requestServer("/api/cache/clear", "POST", {});
      byId("cache-message").textContent = out.texto || "";
    } catch (err) {
      byId("cache-message").textContent = err.message;
    }
    cacheUi.busy = false;
    renderCacheConfirm();
    await loadCacheInfo();
    f34FocusBack("settings", "btn-cache-clear");
  }

  function openSettings(opener) {
    cacheUi.confirming = false;
    if (!cacheUi.busy) byId("cache-message").textContent = "";
    byId("cache-text").textContent = "Medindo o espaço das prévias…";
    renderCacheConfirm();
    f34Open("settings", opener);
    loadCacheInfo();
    learnSettingsLoad();  /* F09 */
  }

  /* Copy of the adjustments */
  function copyShow(copy) {
    if (!copy) {
      byId("copy-last").textContent = "Ainda não há cópia deste ensaio.";
      byId("copy-changed").textContent = "";
      return;
    }
    byId("copy-last").textContent = "Última cópia: " + f34When(copy.em) + ". Arquivo: "
      + copy.arquivo + ". Pasta: " + copy.pasta;
    byId("copy-changed").textContent = copy.mudou_depois
      ? "Você fez mudanças depois dessa cópia."
      : "Nenhuma mudança depois dessa cópia.";
  }

  function copyPath(sid) {
    return "/api/sessions/" + encodeURIComponent(sid) + "/archive";
  }

  async function loadLastCopy() {
    const seq = ++copyUi.seq;
    byId("copy-last").textContent = "Vendo a última cópia…";
    byId("copy-changed").textContent = "";
    try {
      const out = await requestServer(copyPath(state.sessionId), "GET");
      if (seq === copyUi.seq) copyShow(out.copia);
    } catch (err) {
      if (seq === copyUi.seq) byId("copy-last").textContent = err.message;
    }
  }

  function openCopy() {
    if (!state.sessionId) return;
    if (!copyUi.busy) byId("archive-message").textContent = "";
    byId("archive-pick-note").classList.add("hidden");
    byId("btn-archive-save").disabled = copyUi.busy;
    f34Open("copy", "btn-ensaio-menu");
    loadLastCopy();
  }

  function copySay(text) {
    byId("archive-message").textContent = text;
    if (f34.win !== "copy") showBanner(text);  /* she closed the window meanwhile */
  }

  async function saveArchive() {
    const sid = state.sessionId;
    if (copyUi.busy || !sid) return;
    const folder = byId("archive-dest-input").value.trim();
    if (!folder) {
      copySay("Escolha a pasta onde guardar a cópia, ou cole o caminho dela.");
      byId("archive-dest-input").focus();
      return;
    }
    copyUi.busy = true;
    byId("btn-archive-save").disabled = true;
    byId("archive-message").textContent = "Salvando suas mudanças antes de criar a cópia…";
    try {
      const droppedBefore = auto.dropped;
      const saved = await saveSettle();
      if (sid !== state.sessionId) return;
      if (auto.dropped !== droppedBefore) {
        copySay("Não criei a cópia: uma foto mudou em outro lugar e o ajuste não foi gravado. "
          + "Confira, faça o ajuste de novo e peça a cópia outra vez.");
        return;
      }
      if (!saved) {
        copySay("Não criei a cópia: há mudanças que não foram salvas. Feche esta janela, use "
          + "Tentar novamente ao lado do nome do ensaio e peça a cópia outra vez.");
        return;
      }
      byId("archive-message").textContent = "Criando a cópia…";
      const out = await requestServer(copyPath(sid), "POST", { pasta: folder });
      if (sid !== state.sessionId) return;
      ++copyUi.seq;  /* an older answer about the last copy no longer counts */
      copyShow(out.copia);
      copySay(out.texto || "");  /* file and folder are in the last copy, above */
    } catch (err) {
      if (sid === state.sessionId) copySay(err.message);
    } finally {
      copyUi.busy = false;
      byId("btn-archive-save").disabled = false;
      f34FocusBack("copy", "btn-archive-save");
    }
  }

  /* Restore */
  function stopRestorePolling() {
    if (restoreUi.timer) clearTimeout(restoreUi.timer);
    restoreUi.timer = null;
  }

  function restoreChecking() {
    return Boolean(restoreUi.status) && restoreUi.status.estado === "conferindo";
  }

  function restoreLine(id, text) {
    byId(id).textContent = text || "";
    byId(id).classList.toggle("hidden", !text);
  }

  function renderRestore() {
    const status = restoreUi.status;
    const info = restoreUi.info;
    const checking = restoreChecking();
    const done = Boolean(status && status.estado === "aplicada" && status.sessao);
    let text = restoreUi.message;
    if (!text && checking) {
      text = status.texto || "Conferindo as fotos…";
      if (status.conferidas < status.total) {
        text += " " + formatCount(status.conferidas) + " de " + formatCount(status.total);
      }
    } else if (!text && status) {
      const result = status.resultado || {};
      text = [status.texto, result.texto === status.texto ? "" : result.texto]
        .filter(Boolean).join(" ");
    }
    byId("restore-message").textContent = text;
    byId("restore-info").classList.toggle("hidden", !info && !done);
    byId("restore-info-text").classList.toggle("hidden", !info && !done);
    /* After a reload nothing was read: the result still says what it is about. */
    byId("restore-info-text").textContent = info
      ? "Ensaio: " + (info.nome || "sem nome") + ". "
        + (f34When(info.criado_em)
          ? "Cópia criada em " + f34When(info.criado_em) : "Data da cópia não informada")
        + ". " + formatCount(info.fotos) + (info.fotos === 1 ? " foto." : " fotos.")
      : done ? "A última restauração criou um ensaio novo, que ainda não foi aberto." : "";
    const result = (!checking && status && status.resultado) || {};
    restoreLine("restore-engine", result.aviso_motor || (info && info.aviso_motor));
    restoreLine("restore-scope", info && info.aviso_escopo);
    byId("restore-folder-box").classList.toggle("hidden", !info || checking || done);
    ["restore-file-input", "btn-restore-file-pick", "btn-restore-read"].forEach(function (id) {
      byId(id).disabled = checking;
    });
    byId("restore-bar").classList.toggle("hidden", !checking);
    if (checking) {
      const total = Number(status.total) || 0;
      const pct = total > 0
        ? Math.min(100, Math.round((Number(status.conferidas) * 100) / total)) : 0;
      byId("restore-bar").setAttribute("aria-valuenow", String(pct));
      byId("restore-bar-fill").style.width = pct + "%";
    }
    /* Once the program refused to stop (the new ensaio is being written) it is not offered. */
    byId("btn-restore-cancel").classList.toggle("hidden", !checking || restoreUi.tooLate);
    byId("btn-restore-start").classList.toggle("hidden", done);
    byId("btn-restore-start").disabled = restoreUi.busy || checking || !info;
    byId("btn-restore-open").classList.toggle("hidden", !done);
    byId("btn-restore-again").classList.toggle("hidden", !done);
  }

  /* A finished restore leaves the window: its ensaio was opened, or she asked for another. */
  function restoreClear() {
    ++restoreUi.seq;
    ++restoreUi.inspectSeq;
    restoreUi.opened = restoreUi.restored;
    restoreUi.status = null;
    restoreUi.info = null;
    restoreUi.message = "";
    ["restore-file-input", "restore-folder-input"].forEach(function (id) { byId(id).value = ""; });
    ["restore-file-note", "restore-pick-note"].forEach(function (id) { restoreLine(id, ""); });
    renderRestore();
  }

  /* Restored and not on screen yet: the window keeps offering to open it. */
  function restorePending() {
    const status = restoreUi.status;
    return Boolean(status && status.estado === "aplicada" && status.sessao
      && status.sessao !== restoreUi.opened);
  }

  function scheduleRestorePoll() {
    stopRestorePolling();
    restoreUi.timer = setTimeout(function () {
      restoreUi.timer = null;
      refreshRestore();
    }, RELINK_POLL_MS);
  }

  function applyRestoreStatus(body) {
    if (!body || typeof body.estado !== "string") return;
    const was = restoreChecking();
    restoreUi.status = body;
    restoreUi.message = "";
    restoreUi.pollErrors = 0;
    if (body.estado === "aplicada") restoreUi.restored = body.sessao;
    if (body.estado === "conferindo") scheduleRestorePoll();
    else stopRestorePolling();
    renderRestore();
    if (was && body.estado === "aplicada" && f34.win === "restore") {
      byId("btn-restore-open").focus();
    }
    if (body.estado === "aplicada") libRefresh();  /* the new ensaio is in the list */
    if (was && body.estado !== "conferindo" && f34.win !== "restore") {
      showBanner(body.texto || "A restauração terminou.");
    }
  }

  async function refreshRestore(onlyUnfinished) {
    const seq = ++restoreUi.seq;
    try {
      const body = await requestServer("/api/archive/restore", "GET");
      if (seq !== restoreUi.seq) return null;
      const fresh = body && (body.estado === "conferindo"
        || (body.estado === "aplicada" && body.sessao !== restoreUi.opened
          && body.sessao !== state.sessionId));
      if (!onlyUnfinished || fresh) applyRestoreStatus(body);
      return body;
    } catch (err) {
      if (seq !== restoreUi.seq || !restoreChecking()) return null;
      restoreUi.pollErrors += 1;
      if (restoreUi.pollErrors < RELINK_MAX_POLL_ERRORS) {
        scheduleRestorePoll();
      } else {
        restoreUi.status = null;
        restoreUi.message = err.message;
        renderRestore();
      }
      return null;
    }
  }

  function openRestore(opener) {
    if (!restoreChecking()) {
      if (!restorePending()) restoreUi.status = null;
      restoreUi.message = "";
    }
    renderRestore();
    f34Open("restore", opener);
    refreshRestore(true);
  }

  /* The page was reloaded while a restore was running: its window comes back. */
  async function resumeRestore() {
    const body = await refreshRestore(true);
    if (body && body.estado === "conferindo" && !f34.win) f34Open("restore", "btn-restore-window");
  }

  /* Another file, or an edited path: what was read no longer counts. */
  function restoreForget() {
    if (restoreChecking()) return;
    ++restoreUi.inspectSeq;
    restoreUi.info = null;
    restoreUi.status = null;
    restoreUi.message = "";
    renderRestore();
  }

  async function inspectCopy() {
    if (restoreChecking()) return;
    restoreForget();
    const file = byId("restore-file-input").value.trim();
    if (!file) {
      restoreUi.message = "Escolha o arquivo da cópia dos ajustes, ou cole o caminho dele.";
      renderRestore();
      return;
    }
    const seq = restoreUi.inspectSeq;
    restoreUi.message = "Lendo a cópia…";
    renderRestore();
    try {
      const body = await requestServer("/api/archive/inspect", "POST", { arquivo: file });
      if (seq !== restoreUi.inspectSeq) return;
      restoreUi.info = body;
      restoreUi.message = "";
    } catch (err) {
      if (seq !== restoreUi.inspectSeq) return;
      restoreUi.message = err.message;
    }
    renderRestore();
  }

  async function startRestore() {
    if (restoreUi.busy || restoreChecking() || !restoreUi.info) return;
    const file = byId("restore-file-input").value.trim();
    const folder = byId("restore-folder-input").value.trim();
    if (!folder) {
      restoreUi.status = null;
      restoreUi.message = "Escolha a pasta onde estão as fotos, ou cole o caminho dela.";
      renderRestore();
      byId("restore-folder-input").focus();
      return;
    }
    restoreUi.busy = true;
    restoreUi.status = null;
    restoreUi.message = "";
    restoreUi.tooLate = false;
    renderRestore();
    ++restoreUi.seq;
    try {
      const body = await requestServer(
        "/api/archive/restore", "POST", { arquivo: file, pasta: folder }
      );
      ++restoreUi.seq;
      restoreUi.busy = false;
      applyRestoreStatus(body);
    } catch (err) {
      restoreUi.message = err.message;
    }
    restoreUi.busy = false;
    renderRestore();
    /* The button that had the focus is now grey or gone. */
    const next = restorePending() ? "btn-restore-open"
      : restoreChecking() ? "btn-restore-cancel" : "btn-restore-start";
    const active = document.activeElement;
    if (f34.win === "restore" && (!active || active === document.body
      || active.id === "btn-restore-start")) byId(next).focus();
  }

  async function cancelRestore() {
    if (!restoreChecking()) return;
    ++restoreUi.seq;
    stopRestorePolling();
    try {
      const body = await requestServer("/api/archive/restore/cancel", "POST", {});
      restoreUi.tooLate = body.estado === "conferindo";
      applyRestoreStatus(body);
    } catch (err) {
      restoreUi.message = err.message;
      renderRestore();
      scheduleRestorePoll();
    }
  }

  /* The restored ensaio is not the open one: it opens the way Continuar does. */
  async function openRestored() {
    const sid = restoreUi.status && restoreUi.status.sessao;
    if (!sid) return;
    if (openJob.id || libUi.busy || navLocked()) {
      restoreUi.message = "Espere o programa terminar o que está fazendo e tente de novo.";
      renderRestore();
      return;
    }
    const item = libUi.items.find(function (other) { return other.id === sid; })
      || { id: sid, nome: (restoreUi.info && restoreUi.info.nome) || "restaurado" };
    f34Close();
    if (state.currentStep !== 1) setStep(1);
    await libContinue(item, "continuar");
  }

  byId("btn-ensaio-menu").addEventListener("click", function () {
    if (f34.menu) f34MenuClose(true);
    else f34MenuOpen();
  });
  byId("btn-menu-copy").addEventListener("click", openCopy);
  byId("btn-menu-find").addEventListener("click", function () {
    f34MenuClose(false);
    f34.findFromMenu = true;
    openRelinkPanel();
  });
  window.addEventListener("pointerdown", function (ev) {
    const target = ev.target;
    if (f34.menu && target && typeof target.closest === "function"
      && !target.closest(".ensaio-menu-box")) f34MenuClose(false);
  });
  ["btn-settings", "btn-settings-form"].forEach(function (id) {
    byId(id).addEventListener("click", function () { openSettings(id); });
  });
  byId("btn-settings-close").addEventListener("click", f34Close);
  byId("btn-copy-close").addEventListener("click", f34Close);
  byId("btn-restore-close").addEventListener("click", f34Close);
  ["btn-restore-window", "btn-restore-window-form"].forEach(function (id) {
    byId(id).addEventListener("click", function () { openRestore(id); });
  });
  byId("btn-cache-clear").addEventListener("click", function () {
    cacheUi.confirming = true;
    byId("cache-message").textContent = "";
    renderCacheConfirm();
    byId("btn-cache-no").focus();
  });
  byId("btn-cache-no").addEventListener("click", function () {
    cacheUi.confirming = false;
    renderCacheConfirm();
    byId("btn-cache-clear").focus();
  });
  byId("btn-cache-yes").addEventListener("click", clearCache);
  byId("btn-archive-save").addEventListener("click", saveArchive);
  f34Enter("archive-dest-input", saveArchive);
  byId("btn-archive-pick").addEventListener("click", async function () {
    await pickFolderInto("btn-archive-pick", "archive-dest-input", "archive-pick-note",
      function () { byId("archive-dest-input").focus(); });
    f34FocusBack("copy", "btn-archive-pick");
  });
  byId("restore-file-input").addEventListener("input", restoreForget);
  byId("btn-restore-read").addEventListener("click", inspectCopy);
  f34Enter("restore-file-input", inspectCopy);
  byId("btn-restore-file-pick").addEventListener("click", async function () {
    const file = await f34Pick("/api/pick-archive", "btn-restore-file-pick", "restore-file-note");
    if (file) {
      byId("restore-file-input").value = file;
      await inspectCopy();
    }
    f34FocusBack("restore", "btn-restore-file-pick");
  });
  byId("btn-restore-pick").addEventListener("click", async function () {
    await pickFolderInto("btn-restore-pick", "restore-folder-input", "restore-pick-note",
      function () { byId("restore-folder-input").focus(); });
    f34FocusBack("restore", "btn-restore-pick");
  });
  byId("btn-restore-start").addEventListener("click", startRestore);
  f34Enter("restore-folder-input", startRestore);
  byId("btn-restore-cancel").addEventListener("click", cancelRestore);
  byId("btn-restore-open").addEventListener("click", openRestored);
  byId("btn-restore-again").addEventListener("click", function () {
    restoreClear();
    byId("restore-file-input").focus();
  });
  /* F34-END */

  function stopCarePolling() {
    stopRelinkPolling();
    stopRestorePolling();
    ++relinkUi.seq;
    ++restoreUi.seq;
  }
  /* RELINK-UI-END */

  /* STACKS-UI-BEGIN: filtro Parecidas, cartões e comparação lado a lado (F11) */
  const STACKS_POLL_MS = 1500;
  const STACKS_MAX_POLL_ERRORS = 5;
  const STACKS_MAX_ZOOM = 4;
  const STACKS_ZOOM_STEP = 0.5;
  const STACKS_THUMB_LIMIT = 200;
  const STACKS_THUMB_PARALLEL = 4;
  const stacksUi = {
    sessionId: null,
    data: null,
    epoch: 0,
    seq: 0,
    timer: null,
    pollErrors: 0,
    busy: false,
    closed: false,
    status: "",
    focusId: null,
    critSig: null,
    thumbs: new Map(),
    waiting: new Map(),
    queue: [],
    active: 0,
    observer: null,
    compareBtn: null,
    cmp: {
      open: false,
      stackId: null,
      left: null,
      right: null,
      active: "left",
      view: { zoom: 1, panX: 0, panY: 0 },
      shown: { left: null, right: null },
      loaded: { left: null, right: null },  /* F09: whose picture is on the screen */
      err: { left: "", right: "" },
      seq: { left: 0, right: 0 },
      urls: { left: null, right: null },
      drag: null
    }
  };

  /* Pure helpers (also exposed for tests). */
  function syncPan(current, dxFrac, dyFrac, zoom) {
    const asked = zoom === undefined || zoom === null ? current.zoom : Number(zoom);
    const z = Math.min(STACKS_MAX_ZOOM, Math.max(1, Number.isFinite(asked) ? asked : 1));
    const limit = (z - 1) / 2;
    const clamp = function (value) {
      const moved = Math.min(limit, Math.max(-limit, value));
      return moved + 0;
    };
    if (z === 1) return { zoom: 1, panX: 0, panY: 0 };
    return {
      zoom: z,
      panX: clamp((current.panX || 0) + (dxFrac || 0)),
      panY: clamp((current.panY || 0) + (dyFrac || 0))
    };
  }

  function sharpnessWords(score) {
    const n = Number(score);
    if (score === null || score === undefined || !Number.isFinite(n)) return "";
    if (n >= 85) return "mais nítida";
    if (n >= 50) return "nítida";
    return "menos nítida";
  }

  function lightWords(kind) {
    if (kind === "boa") return "luz boa";
    if (kind === "clara") return "clara demais";
    if (kind === "escura") return "escura demais";
    return "";
  }

  function eyesWords(kind) {
    if (!kind || kind === "indisponivel") return "";
    if (kind === "abertos") return "olhos abertos";
    if (kind === "fechados") return "olhos fechados";
    return "olhos: " + kind;
  }

  function approvalWords(photo) {
    return photo && photo.left_out ? "Fora da gravação" : "Será gravada";
  }

  window.FotoloteStacks = { syncPan: syncPan, sharpnessWords: sharpnessWords };

  function stacksMode() {
    return state.currentStep === 3 && state.reviewFilter === "stacks";
  }

  function stacksActive() {
    return stacksMode() && !stacksUi.closed;
  }

  function stacksPath(suffix) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + "/stacks" + (suffix || "");
  }

  function stacksList() {
    return stacksUi.data && Array.isArray(stacksUi.data.pilhas) ? stacksUi.data.pilhas : [];
  }

  function findStack(stackId) {
    return stacksList().find(function (s) { return s.id === stackId; }) || null;
  }

  function stacksCount() {
    if (stacksUi.data && stacksUi.data.estado === "pronta") return stacksList().length;
    const ids = {};
    ((state.data && state.data.photos) || []).forEach(function (p) {
      if (p.pilha) ids[p.pilha.id] = true;
    });
    return Object.keys(ids).length;
  }

  function stopStacksPolling() {
    if (stacksUi.timer) clearTimeout(stacksUi.timer);
    stacksUi.timer = null;
    ++stacksUi.seq;
  }

  function revokeStacksThumbs() {
    stacksUi.thumbs.forEach(function (url) { URL.revokeObjectURL(url); });
    stacksUi.thumbs.clear();
    stacksUi.waiting.clear();
    stacksUi.queue = [];
  }

  function resetStacksForSession(sessionId) {
    stopStacksPolling();
    ++stacksUi.epoch;
    stacksUi.sessionId = sessionId;
    stacksUi.data = null;
    stacksUi.busy = false;
    stacksUi.status = "";
    stacksUi.focusId = null;
    stacksUi.critSig = null;
    stacksUi.pollErrors = 0;
    closeStacksCompare();
    revokeStacksThumbs();
    if (state.reviewFilter === "stacks") state.reviewFilter = "all";
  }

  function leaveStacks() {
    stopStacksPolling();
    closeStacksCompare();
  }

  function scheduleStacksPoll() {
    if (stacksUi.timer) clearTimeout(stacksUi.timer);
    stacksUi.timer = setTimeout(function () {
      stacksUi.timer = null;
      loadStacks();
    }, STACKS_POLL_MS);
  }

  function applyStacksBody(body) {
    stacksUi.data = body;
    if (body && body.estado === "calculando" && stacksActive()) scheduleStacksPoll();
    renderStacks();
  }

  async function loadStacks() {
    if (!state.sessionId || !stacksActive()) return;
    if (stacksUi.timer) clearTimeout(stacksUi.timer);
    stacksUi.timer = null;
    const mySeq = ++stacksUi.seq;
    const epoch = stacksUi.epoch;
    const stale = function () {
      return mySeq !== stacksUi.seq || epoch !== stacksUi.epoch || !stacksActive();
    };
    try {
      const body = await requestServer(stacksPath(), "GET");
      if (stale()) return;
      stacksUi.pollErrors = 0;
      stacksUi.status = "";
      applyStacksBody(body);
    } catch (err) {
      if (stale()) return;
      stacksUi.pollErrors += 1;
      const calculating = stacksUi.data && stacksUi.data.estado === "calculando";
      if (calculating && stacksUi.pollErrors < STACKS_MAX_POLL_ERRORS) {
        scheduleStacksPoll();
      } else {
        stacksUi.status = err.message;
      }
      renderStacks();
    }
  }

  function enterStacks(focusStackId) {
    stacksUi.focusId = focusStackId || null;
    stacksUi.status = "";
    stacksUi.pollErrors = 0;
    renderStacks();
    loadStacks();
  }

  function openStacksFilter(focusStackId) {
    state.reviewFilter = "stacks";
    renderStep3();
    refreshViewerImages();
    enterStacks(focusStackId);
  }

  function afterUndoStacks() {
    if (stacksActive()) loadStacks();
  }

  async function stacksAction(path, payload, doneText, refreshSession) {
    if (stacksUi.busy || !state.sessionId) return;
    const epoch = stacksUi.epoch;
    const sid = state.sessionId;
    stacksUi.busy = true;
    stacksUi.status = "";
    if (stacksUi.timer) clearTimeout(stacksUi.timer);
    stacksUi.timer = null;
    ++stacksUi.seq;
    renderStacksControls();
    try {
      const body = await requestServer(path, "POST", payload);
      if (epoch !== stacksUi.epoch) return;
      stacksUi.status = doneText ? doneText(body) : "";
      applyStacksBody(body);
      if (refreshSession) {
        const loaded = await requestServer("/api/sessions/" + encodeURIComponent(sid), "GET");
        if (epoch !== stacksUi.epoch) return;
        ingestSessionState(loaded);
      }
    } catch (err) {
      if (epoch !== stacksUi.epoch) return;
      stacksUi.status = err.message;
      renderStacks();
    } finally {
      if (epoch === stacksUi.epoch) {
        stacksUi.busy = false;
        renderStacksControls();
      }
    }
  }

  function stacksCriteriaFromBoxes() {
    const olhos = byId("stacks-crit-olhos");
    return {
      nitidez: Boolean(byId("stacks-crit-nitidez").checked),
      exposicao: Boolean(byId("stacks-crit-exposicao").checked),
      olhos: Boolean(olhos.checked) && !olhos.disabled
    };
  }

  function buildStacks() {
    stacksAction(stacksPath("/build"), { criterios: stacksCriteriaFromBoxes() }, null, false);
  }

  function chooseInStack(stackId, photoId) {
    const photo = photosMap()[photoId];
    const name = photo ? photo.filename : "a foto";
    stacksAction(
      stacksPath("/" + encodeURIComponent(stackId) + "/choose"),
      { source_id: photoId },
      function () { return "Escolhida: " + name + "."; },
      true
    );
  }

  function keepAllInStack(stackId, keep, number) {
    stacksAction(
      stacksPath("/" + encodeURIComponent(stackId) + "/keep-all"),
      { manter: keep },
      function () {
        return keep
          ? "Mantidas todas as fotos do grupo " + number + "."
          : "Voltou a escolher uma foto no grupo " + number + ".";
      },
      true
    );
  }

  /* Thumbnails: loaded on demand, a few at a time. */
  function pumpStacksThumbs() {
    while (stacksUi.active < STACKS_THUMB_PARALLEL && stacksUi.queue.length) {
      const job = stacksUi.queue.shift();
      stacksUi.active += 1;
      fetchImageBlob(job.photoId, "after", job.rev).then(function (blob) {
        if (job.epoch !== stacksUi.epoch || !blob) return;
        const url = URL.createObjectURL(blob);
        stacksUi.thumbs.set(job.key, url);
        (stacksUi.waiting.get(job.key) || []).forEach(function (img) { img.src = url; });
      }).catch(function () {
        /* a missing thumbnail never blocks the choice */
      }).then(function () {
        stacksUi.active -= 1;
        if (job.epoch === stacksUi.epoch) stacksUi.waiting.delete(job.key);
        pumpStacksThumbs();
      });
    }
  }

  function loadStacksThumb(img, photoId, rev) {
    const key = photoId + "|" + rev;
    if (stacksUi.thumbs.has(key)) {
      img.src = stacksUi.thumbs.get(key);
      return;
    }
    const waiting = stacksUi.waiting.get(key);
    if (waiting) {
      waiting.push(img);
      return;
    }
    stacksUi.waiting.set(key, [img]);
    stacksUi.queue.push({ key: key, photoId: photoId, rev: rev, epoch: stacksUi.epoch });
    pumpStacksThumbs();
  }

  function loadCardThumbs(card) {
    (card.stacksThumbs || []).forEach(function (t) { loadStacksThumb(t.img, t.photoId, t.rev); });
    card.stacksThumbs = [];
  }

  function trimStacksThumbs(wanted) {
    if (stacksUi.thumbs.size <= STACKS_THUMB_LIMIT) return;
    Array.from(stacksUi.thumbs.keys()).forEach(function (key) {
      if (!wanted[key]) {
        URL.revokeObjectURL(stacksUi.thumbs.get(key));
        stacksUi.thumbs.delete(key);
      }
    });
  }

  function stackBadge(text, extraClass) {
    return makeEl("span", text, "badge" + (extraClass ? " " + extraClass : ""));
  }

  function stackPhotoItem(stack, f, card, wanted) {
    const photo = photosMap()[f.id] || { id: f.id, filename: f.id, readable: false };
    const li = makeEl("li", undefined, "stacks-photo" + (f.escolhida ? " chosen" : ""));
    li.setAttribute("data-photo", f.id);
    const img = makeEl("img", undefined, "stacks-thumb");
    img.setAttribute("alt", "Miniatura de " + photo.filename);
    li.appendChild(img);
    const rev = photo.recipe_revision_id || 0;
    wanted[f.id + "|" + rev] = true;
    card.stacksThumbs.push({ img: img, photoId: f.id, rev: rev });
    li.appendChild(makeEl("strong", photo.filename, "stacks-name"));
    const seals = makeEl("div", undefined, "badge-row");
    if (f.sugerida) seals.appendChild(stackBadge("Sugerida"));
    if (f.escolhida) seals.appendChild(stackBadge("Escolhida", "badge-chosen"));
    li.appendChild(seals);
    if (f.sugerida && f.motivo) li.appendChild(makeEl("p", f.motivo, "stacks-reason"));
    const notes = [sharpnessWords(f.nitidez), lightWords(f.exposicao), eyesWords(f.olhos)]
      .filter(Boolean);
    if (notes.length) li.appendChild(makeEl("p", notes.join(" · "), "stacks-note"));
    li.appendChild(makeEl("p", approvalWords(photo), "stacks-state"));
    if (!f.escolhida) {
      const btn = makeEl("button", "Escolher esta", "btn btn-secondary");
      btn.setAttribute("type", "button");
      btn.setAttribute("aria-label", "Escolher esta foto: " + photo.filename);
      btn.addEventListener("click", function () { chooseInStack(stack.id, f.id); });
      li.appendChild(btn);
    }
    return li;
  }

  function stackCard(stack, number, wanted) {
    const fotos = Array.isArray(stack.fotos) ? stack.fotos : [];
    const card = makeEl("li", undefined, "stacks-card");
    card.id = "stacks-card-" + stack.id;
    card.stacksThumbs = [];
    card.setAttribute("data-stack", stack.id);
    card.setAttribute("tabindex", "-1");
    card.setAttribute("aria-label", "Grupo " + number + ": " + fotos.length + " fotos parecidas");
    const head = makeEl("div", undefined, "stacks-card-head");
    head.appendChild(makeEl("h3", "Grupo " + number + " · " + fotos.length + " fotos parecidas"));
    const actions = makeEl("div", undefined, "stacks-card-actions");
    const compare = makeEl("button", "Comparar", "btn btn-secondary");
    compare.setAttribute("type", "button");
    compare.setAttribute("aria-label", "Comparar as fotos do grupo " + number);
    compare.addEventListener("click", function () {
      stacksUi.compareBtn = compare;
      openStacksCompare(stack.id);
    });
    compare.disabled = fotos.length < 2;
    actions.appendChild(compare);
    const keeping = Boolean(stack.manter_todas);
    const keep = makeEl("button", keeping ? "Voltar a escolher uma" : "Manter todas", "btn btn-secondary");
    keep.setAttribute("type", "button");
    keep.setAttribute(
      "aria-label",
      (keeping ? "Voltar a escolher uma foto no grupo " : "Manter todas as fotos do grupo ") + number
    );
    keep.addEventListener("click", function () { keepAllInStack(stack.id, !keeping, number); });
    actions.appendChild(keep);
    head.appendChild(actions);
    card.appendChild(head);
    const photos = makeEl("ul", undefined, "stacks-photos");
    photos.setAttribute("role", "list");
    fotos.forEach(function (f) { photos.appendChild(stackPhotoItem(stack, f, card, wanted)); });
    card.appendChild(photos);
    return card;
  }

  function renderStackCards() {
    const listEl = byId("stacks-list");
    listEl.innerHTML = "";
    if (stacksUi.observer && typeof stacksUi.observer.disconnect === "function") {
      stacksUi.observer.disconnect();
    }
    stacksUi.observer = null;
    const wanted = {};
    const cards = [];
    stacksList().forEach(function (stack, idx) {
      const card = stackCard(stack, idx + 1, wanted);
      cards.push(card);
      listEl.appendChild(card);
    });
    trimStacksThumbs(wanted);
    if (typeof IntersectionObserver === "function") {
      stacksUi.observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          stacksUi.observer.unobserve(entry.target);
          loadCardThumbs(entry.target);
        });
      }, { rootMargin: "300px" });
      cards.forEach(function (card) { stacksUi.observer.observe(card); });
    } else {
      cards.forEach(loadCardThumbs);
    }
    if (stacksUi.focusId) {
      const target = cards.find(function (c) {
        return c.getAttribute("data-stack") === stacksUi.focusId;
      });
      if (target) {
        if (typeof target.scrollIntoView === "function") target.scrollIntoView({ block: "start" });
        target.focus();
        stacksUi.focusId = null;
      }
    }
  }

  function renderStacksControls() {
    const d = stacksUi.data;
    const calculating = Boolean(d && d.estado === "calculando");
    ["btn-stacks-build", "btn-stacks-rebuild"].forEach(function (id) {
      byId(id).disabled = stacksUi.busy || calculating;
    });
  }

  function renderStacksCriteria(d) {
    const c = (d && d.criterios) || {};
    const sig = JSON.stringify([c.nitidez, c.exposicao, c.olhos, c.olhos_disponivel]);
    const eyes = byId("stacks-crit-olhos");
    eyes.disabled = !c.olhos_disponivel;
    byId("stacks-crit-olhos-note").textContent = c.olhos_disponivel
      ? ""
      : "Não disponível nesta instalação.";
    if (sig === stacksUi.critSig) return;
    stacksUi.critSig = sig;
    byId("stacks-crit-nitidez").checked = c.nitidez !== false;
    byId("stacks-crit-exposicao").checked = c.exposicao !== false;
    eyes.checked = Boolean(c.olhos) && Boolean(c.olhos_disponivel);
  }

  function renderStacks() {
    const d = stacksUi.data;
    const phase = d ? d.estado : "";
    byId("stacks-status").textContent = stacksUi.status || "";
    const empty = phase === "nenhuma" || phase === "falhou";
    byId("stacks-empty").classList.toggle("hidden", !empty);
    byId("stacks-empty-text").textContent = phase === "nenhuma"
      ? "Ainda não procurei fotos parecidas neste ensaio."
      : "Vale tentar de novo. Suas fotos e escolhas não mudaram.";
    const calculating = phase === "calculando";
    byId("stacks-progress").classList.toggle("hidden", !calculating);
    if (calculating) {
      const done = Math.max(0, Number(d.feitas) || 0);
      const total = Math.max(0, Number(d.total) || 0);
      const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
      byId("stacks-progress-text").textContent = "Procurando fotos parecidas… "
        + formatCount(done) + " de " + formatCount(total);
      byId("stacks-progress-fill").style.width = pct + "%";
      byId("stacks-progress-bar").setAttribute("aria-valuenow", String(pct));
    }
    let text = "";
    if (!d) text = "Um instante…";
    else if (phase === "pronta") text = d.texto || "";
    else if (phase === "falhou") text = d.texto || "O programa não conseguiu procurar fotos parecidas.";
    byId("stacks-text").textContent = text;
    renderStacksCriteria(d);
    renderStacksControls();
    renderStackCards();
    renderStacksCompare();
  }

  /* Comparison side by side */
  const CMP_SIDES = ["left", "right"];

  function cmpStack() {
    return stacksUi.cmp.open ? findStack(stacksUi.cmp.stackId) : null;
  }

  function cmpEl(side, part) {
    return byId("stacks-cmp-" + side + "-" + part);
  }

  function cmpOther(side) {
    return side === "left" ? "right" : "left";
  }

  function closeStacksCompare() {
    const cmp = stacksUi.cmp;
    if (!cmp.open) return;
    cmp.open = false;
    cmp.drag = null;
    CMP_SIDES.forEach(function (side) {
      ++cmp.seq[side];
      cmp.shown[side] = null;
      cmp.loaded[side] = null;  /* F09 */
      if (cmp.urls[side]) URL.revokeObjectURL(cmp.urls[side]);
      cmp.urls[side] = null;
      cmpEl(side, "img").removeAttribute("src");
    });
    renderStacksCompare();
    seenWatch();  /* F09 */
    const back = stacksUi.compareBtn;
    stacksUi.compareBtn = null;
    if (back && typeof back.focus === "function") back.focus();
  }

  function openStacksCompare(stackId) {
    const stack = findStack(stackId);
    const fotos = stack && stack.fotos ? stack.fotos : [];
    if (fotos.length < 2) return;
    const cmp = stacksUi.cmp;
    const at = Math.max(0, fotos.findIndex(function (f) { return f.escolhida; }));
    cmp.open = true;
    cmp.stackId = stackId;
    cmp.left = fotos[at].id;
    cmp.right = fotos[at + 1 < fotos.length ? at + 1 : at - 1].id;
    cmp.active = "left";
    cmp.view = { zoom: 1, panX: 0, panY: 0 };
    cmp.shown = { left: null, right: null };
    cmp.loaded = { left: null, right: null };
    cmp.err = { left: "", right: "" };
    renderStacksCompare();
    cmpEl("left", "pane").focus();
  }

  function loadCompareImage(side) {
    const cmp = stacksUi.cmp;
    const photo = photosMap()[cmp[side]];
    const key = photo ? photo.id + "|" + photo.recipe_revision_id : null;
    if (cmp.shown[side] === key) return;
    cmp.shown[side] = key;
    cmp.loaded[side] = null;  /* F09 */
    cmp.err[side] = "";
    const mySeq = ++cmp.seq[side];
    if (!photo || !photo.readable) return;
    fetchImageBlob(photo.id, "after", photo.recipe_revision_id).then(function (blob) {
      if (mySeq !== cmp.seq[side] || !cmp.open) return;
      if (!blob) {
        cmp.err[side] = "O programa não conseguiu abrir esta foto agora.";
        cmpEl(side, "info").textContent = cmp.err[side];
        return;
      }
      const previous = cmp.urls[side];
      cmp.urls[side] = URL.createObjectURL(blob);
      cmpEl(side, "img").src = cmp.urls[side];
      if (previous) URL.revokeObjectURL(previous);
      applyCompareView();
      cmp.loaded[side] = key;  /* F09: its picture is on the screen */
      seenWatch();
    }).catch(function () {
      if (mySeq === cmp.seq[side]) {
        cmp.err[side] = "O programa não conseguiu abrir esta foto agora.";
        cmpEl(side, "info").textContent = cmp.err[side];
      }
    });
  }

  function applyCompareView() {
    const view = stacksUi.cmp.view;
    CMP_SIDES.forEach(function (side) {
      const pane = cmpEl(side, "pane");
      const w = Number(pane.clientWidth) || 0;
      const h = Number(pane.clientHeight) || 0;
      cmpEl(side, "img").style.transform = "translate(" + (view.panX * w).toFixed(0) + "px, "
        + (view.panY * h).toFixed(0) + "px) scale(" + view.zoom.toFixed(2) + ")";
    });
    byId("stacks-zoom-label").textContent = Math.round(view.zoom * 100) + "%";
  }

  function renderStacksCompare() {
    const cmp = stacksUi.cmp;
    const stack = cmpStack();
    if (cmp.open && !stack) {
      closeStacksCompare();
      return;
    }
    if (cmp.open) {
      const ids = stack.fotos.map(function (f) { return f.id; });
      if (ids.indexOf(cmp.left) < 0 || ids.indexOf(cmp.right) < 0) {
        closeStacksCompare();
        return;
      }
    }
    byId("stacks-compare").classList.toggle("hidden", !cmp.open);
    byId("stacks-list-area").classList.toggle("hidden", cmp.open);
    if (!cmp.open) return;
    CMP_SIDES.forEach(function (side) {
      const f = stack.fotos.find(function (x) { return x.id === cmp[side]; });
      const photo = photosMap()[cmp[side]] || { id: cmp[side], filename: cmp[side] };
      cmpEl(side, "name").textContent = photo.filename;
      const seals = cmpEl(side, "seals");
      seals.innerHTML = "";
      if (f.sugerida) seals.appendChild(stackBadge("Sugerida"));
      if (f.escolhida) seals.appendChild(stackBadge("Escolhida", "badge-chosen"));
      cmpEl(side, "state").textContent = approvalWords(photo);
      const notes = [sharpnessWords(f.nitidez), lightWords(f.exposicao), eyesWords(f.olhos)]
        .filter(Boolean).join(" · ");
      cmpEl(side, "info").textContent = cmp.err[side] || notes;
      cmpEl(side, "choose").disabled = Boolean(f.escolhida) || stacksUi.busy;
      const blocked = !photo.readable;
      cmpEl(side, "review").disabled = blocked;
      cmpEl(side, "review").textContent = photo.left_out ? "Voltar a gravar" : "Não gravar";
      cmpEl(side, "pane").classList.toggle("active", cmp.active === side);
      loadCompareImage(side);
    });
    applyCompareView();
  }

  function setCompareActive(side) {
    stacksUi.cmp.active = side;
    CMP_SIDES.forEach(function (s) {
      cmpEl(s, "pane").classList.toggle("active", s === side);
    });
  }

  function stepCompareSide(side, delta) {
    const cmp = stacksUi.cmp;
    const stack = cmpStack();
    if (!stack) return;
    const fotos = stack.fotos;
    const other = cmp[cmpOther(side)];
    let idx = fotos.findIndex(function (f) { return f.id === cmp[side]; }) + delta;
    while (idx >= 0 && idx < fotos.length && fotos[idx].id === other) idx += delta;
    if (idx < 0 || idx >= fotos.length) return;
    cmp[side] = fotos[idx].id;
    renderStacksCompare();
  }

  function setCompareZoom(zoom) {
    const cmp = stacksUi.cmp;
    cmp.view = syncPan(cmp.view, 0, 0, zoom);
    applyCompareView();
  }

  function compareDecision(side) {
    const photo = photosMap()[stacksUi.cmp[side]];
    if (!photo || !photo.readable || !state.sessionId) return;
    sendLeftOut(photo, !photo.left_out);
  }

  function compareChoose(side) {
    const cmp = stacksUi.cmp;
    if (cmp.stackId && cmp[side]) chooseInStack(cmp.stackId, cmp[side]);
  }

  function handleStacksCompareKey(ev) {
    const cmp = stacksUi.cmp;
    const key = ev.key;
    const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
    if (key === "Escape") {
      ev.preventDefault();
      closeStacksCompare();
    } else if (key === "Tab") {
      if (tag === "body") {
        ev.preventDefault();
        setCompareActive(cmpOther(cmp.active));
      }
    } else if (key === "ArrowLeft" || key === "ArrowRight") {
      ev.preventDefault();
      stepCompareSide(cmp.active, key === "ArrowLeft" ? -1 : 1);
    } else if (key === "+" || key === "=") {
      ev.preventDefault();
      setCompareZoom(cmp.view.zoom + STACKS_ZOOM_STEP);
    } else if (key === "-" || key === "_") {
      ev.preventDefault();
      setCompareZoom(cmp.view.zoom - STACKS_ZOOM_STEP);
    } else if (key.toLowerCase() === "x") {
      ev.preventDefault();
      compareDecision(cmp.active);
    }
  }

  function wireCompareSide(side) {
    const pane = cmpEl(side, "pane");
    byId("stacks-cmp-" + side).addEventListener("focusin", function () {
      if (stacksUi.cmp.open) setCompareActive(side);
    });
    pane.addEventListener("pointerdown", function (ev) {
      if (ev.button > 0) return;
      setCompareActive(side);
      stacksUi.cmp.drag = { side: side, x: ev.clientX, y: ev.clientY };
      if (typeof pane.setPointerCapture === "function" && ev.pointerId !== undefined) {
        try { pane.setPointerCapture(ev.pointerId); } catch (_e) { /* optional */ }
      }
    });
    pane.addEventListener("pointermove", function (ev) {
      const cmp = stacksUi.cmp;
      if (!cmp.drag || cmp.drag.side !== side) return;
      const w = Number(pane.clientWidth) || 0;
      const h = Number(pane.clientHeight) || 0;
      if (!w || !h) return;
      const dx = (ev.clientX - cmp.drag.x) / w;
      const dy = (ev.clientY - cmp.drag.y) / h;
      cmp.drag.x = ev.clientX;
      cmp.drag.y = ev.clientY;
      cmp.view = syncPan(cmp.view, dx, dy, cmp.view.zoom);
      applyCompareView();
    });
    ["pointerup", "pointercancel"].forEach(function (name) {
      pane.addEventListener(name, function () { stacksUi.cmp.drag = null; });
    });
    pane.addEventListener("wheel", function (ev) {
      const cmp = stacksUi.cmp;
      if (cmp.view.zoom <= 1) return;
      const w = Number(pane.clientWidth) || 0;
      const h = Number(pane.clientHeight) || 0;
      if (!w || !h) return;
      ev.preventDefault();
      cmp.view = syncPan(cmp.view, -(ev.deltaX || 0) / w, -(ev.deltaY || 0) / h, cmp.view.zoom);
      applyCompareView();
    });
    cmpEl(side, "prev").addEventListener("click", function () { setCompareActive(side); stepCompareSide(side, -1); });
    cmpEl(side, "next").addEventListener("click", function () { setCompareActive(side); stepCompareSide(side, 1); });
    cmpEl(side, "choose").addEventListener("click", function () { compareChoose(side); });
    cmpEl(side, "review").addEventListener("click", function () { compareDecision(side); });
  }

  CMP_SIDES.forEach(wireCompareSide);
  byId("stacks-compare-close").addEventListener("click", closeStacksCompare);
  byId("stacks-zoom-in").addEventListener("click", function () {
    setCompareZoom(stacksUi.cmp.view.zoom + STACKS_ZOOM_STEP);
  });
  byId("stacks-zoom-out").addEventListener("click", function () {
    setCompareZoom(stacksUi.cmp.view.zoom - STACKS_ZOOM_STEP);
  });
  byId("stacks-zoom-fit").addEventListener("click", function () { setCompareZoom(1); });
  byId("btn-stacks-build").addEventListener("click", buildStacks);
  byId("btn-stacks-rebuild").addEventListener("click", buildStacks);
  /* STACKS-UI-END */

  /* Wire UI events */
  ["pointerdown", "keydown", "input", "wheel"].forEach(function (evName) {
    window.addEventListener(evName, markInteraction, { passive: true });
  });

  document.querySelectorAll(".step-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const s = parseInt(btn.getAttribute("data-step"), 10);
      if (!btn.disabled) {
        if (s === 2) ov.view = "grade";
        setStep(s);
      }
    });
  });

  /* F33-BEGIN: "Seus ensaios", going back to one of them, and where she stopped */
  const PLACE_WAIT_MS = 1200;
  const libUi = {
    items: [], mode: "lista", query: "", hidden: false, busy: null, undo: null, seq: 0,
    drawn: "", alt: null, loaded: false, error: "",
  };
  const placeUi = { key: "", next: null, timer: null, sending: false, photo: null };

  function libFold(text) {
    return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  }

  function libWhen(iso) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return "";
    const day = function (date) {
      return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
    };
    const now = new Date();
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (day(when) === day(now)) return "hoje às " + saveClock(iso);
    if (day(when) === yesterday.getTime()) return "ontem";
    const short = String(when.getDate()).padStart(2, "0") + "/"
      + String(when.getMonth() + 1).padStart(2, "0");
    return "em " + short
      + (when.getFullYear() === now.getFullYear() ? "" : "/" + when.getFullYear());
  }

  function libButton(label, look, key, aria, handler) {
    const button = makeEl("button", label, "btn " + look);
    button.type = "button";
    button.setAttribute("data-key", key);
    button.setAttribute("aria-label", aria);
    button.disabled = Boolean(libUi.busy) || Boolean(openJob.id);
    button.addEventListener("click", handler);
    return button;
  }

  function libRow(item) {
    const li = makeEl("li", undefined, "lib-item" + (item.oculto ? " lib-hidden" : ""));
    li.setAttribute("data-id", item.id);
    /* F37: a neutral drawing, never a picture of the ensaio */
    const icon = makeEl("span", undefined, "lib-icon");
    icon.appendChild(iconNode("i-folder"));
    li.appendChild(icon);
    const info = makeEl("div", undefined, "lib-info");
    const head = makeEl("div", undefined, "lib-head");
    head.appendChild(makeEl("strong", item.nome, "lib-name"));
    if (item.id === state.sessionId) head.appendChild(makeEl("span", "Aberto agora", "lib-open"));
    info.appendChild(head);
    const facts = [];
    if (item.local) facts.push("em " + item.local);
    facts.push(formatCount(item.total) + (item.total === 1 ? " foto" : " fotos"));
    const used = libWhen(item.ultimo_uso);
    if (used) facts.push("Usado " + used);
    info.appendChild(makeEl("span", facts.join(" · "), "lib-meta"));
    if (item.situacao === "localizar") {
      info.appendChild(makeEl("span", "A pasta precisa ser localizada", "lib-warn"));
    } else if (item.situacao === "sem_resposta") {
      info.appendChild(makeEl("span", "O disco não respondeu", "lib-warn"));
    }
    li.appendChild(info);
    const actions = makeEl("div", undefined, "lib-actions");
    if (item.oculto) {
      actions.appendChild(libButton(
        "Voltar a mostrar", "btn-secondary", "show-" + item.id,
        "Voltar a mostrar o ensaio " + item.nome, function () { libHide(item, false); }
      ));
    } else {
      actions.appendChild(libButton(
        "Ocultar dos recentes", "btn-quiet lib-hide", "hide-" + item.id,
        "Ocultar dos recentes o ensaio " + item.nome, function () { libHide(item, true); }
      ));
    }
    /* one orange button on step 1: with an ensaio open it is "Continuar para 2" */
    const main = state.sessionId ? "btn-secondary" : "btn-primary";
    const lost = item.situacao === "localizar";
    if (lost) {
      actions.appendChild(libButton(
        "Localizar pasta", main, "find-" + item.id,
        "Localizar pasta do ensaio " + item.nome,
        function () { return libContinue(item, "localizar"); }
      ));
    }
    actions.appendChild(libButton(
      "Continuar", lost ? "btn-secondary" : main, "go-" + item.id,
      "Continuar o ensaio " + item.nome, function () { return libContinue(item, "continuar"); }
    ));
    li.appendChild(actions);
    return li;
  }

  function libRender() {
    byId("library-error").classList.toggle("hidden", !libUi.error);
    byId("library-error-text").textContent = libUi.error
      ? libUi.error + " Seus ensaios continuam guardados neste computador." : "";
    const has = libUi.items.length > 0;
    const working = Boolean(openJob.id) || Boolean(f32View);
    const listing = has && libUi.mode === "lista" && !working;
    byId("library-panel").classList.toggle("hidden", !listing);
    byId("folder-form").classList.toggle("hidden", working || listing);
    byId("btn-library-back").classList.toggle("hidden", !has || working || listing);
    byId("start-title").textContent = listing
      ? "Seus ensaios" : "Escolha a pasta com as fotos do evento";
    byId("start-lead").classList.toggle("hidden", listing && Boolean(state.sessionId));
    byId("start-lead").textContent = listing
      ? "Continue um ensaio ou abra outro. As fotos originais nunca são alteradas."
      : "As fotos originais nunca são alteradas. Tudo o que você ajustar fica salvo "
        + "automaticamente neste computador.";
    byId("step-1").classList.toggle("has-library", listing);
    byId("summary-title").textContent = listing
      ? "Ensaio aberto agora" : "Pasta carregada com sucesso";
    if (!has) return;
    byId("btn-library-new").className = "btn btn-secondary btn-large";
    byId("library-search-row").classList.toggle("hidden", libUi.items.length <= 5);
    const query = libUi.items.length > 5 ? libFold(libUi.query) : "";
    const hidden = libUi.items.filter(function (item) { return item.oculto; }).length;
    const shown = libUi.items.filter(function (item) {
      return (libUi.hidden || !item.oculto) && libFold(item.nome).indexOf(query) >= 0;
    });
    const toggle = byId("btn-library-hidden");
    toggle.classList.toggle("hidden", !hidden);
    toggle.textContent = libUi.hidden ? "Esconder os ocultos" : "Mostrar ocultos (" + hidden + ")";
    toggle.setAttribute("aria-pressed", libUi.hidden ? "true" : "false");
    byId("library-undo").classList.toggle("hidden", !libUi.undo);
    byId("library-undo-text").textContent = libUi.undo
      ? "“" + libUi.undo.nome + "” saiu dos recentes. Nada foi apagado." : "";
    byId("library-empty").classList.toggle("hidden", shown.length > 0);
    byId("library-empty").textContent = query
      ? "Nenhum ensaio com esse nome." : "Todos os ensaios estão ocultos.";
    /* rebuilt only when something changed, so the keyboard stays where it was */
    const drawn = JSON.stringify([
      shown, state.sessionId, libUi.busy, openJob.id, new Date().toDateString(),
    ]);
    if (drawn === libUi.drawn) return;
    libUi.drawn = drawn;
    byId("library-list").replaceChildren.apply(byId("library-list"), shown.map(libRow));
  }

  /* Returns the ensaio the program has open, if any. An older answer never wins. */
  async function libRefresh() {
    if (!authKey) return null;
    const seq = ++libUi.seq;
    try {
      const body = await requestServer("/api/library", "GET");
      if (seq !== libUi.seq) return null;
      libUi.items = (body && Array.isArray(body.ensaios)) ? body.ensaios : [];
      libUi.loaded = true;
      libUi.error = "";
      libRender();
      return (body && body.aberta) || null;
    } catch (err) {
      if (seq === libUi.seq && !libUi.loaded) {  /* otherwise the list on the screen stays */
        libUi.error = err.message;
        libRender();
      }
      return null;
    }
  }

  async function libHide(item, out) {
    try {
      const body = await requestServer(
        "/api/library/" + encodeURIComponent(item.id) + "/hide", "POST", { oculto: out }
      );
      ++libUi.seq;
      libUi.items = body.ensaios;
      libUi.undo = out ? { id: item.id, nome: item.nome } : null;
      libRender();
      if (out) focusEl("btn-library-undo");
    } catch (err) {
      showBanner(err.message);
    }
  }

  /* The open ensaio could not be saved: she chooses before it leaves the screen. */
  let switchGo = null;
  let switchHeld = false;  /* something was left behind: only she closes the warning */
  function switchWords() {
    const photos = auto.failed.size;
    byId("switch-text").textContent = "Não troquei de ensaio. " + (photos > 1
      ? "Os ajustes de " + formatCount(photos) + " fotos ainda não foram salvos. "
        + "Se abrir mesmo assim, eles se perdem."
      : photos
        ? "O ajuste de 1 foto ainda não foi salvo. Se abrir mesmo assim, ele se perde."
        : "A última mudança não foi salva. Se abrir mesmo assim, ela se perde.");
  }

  function switchAsk(go) {
    switchGo = go;
    switchHeld = false;
    switchWords();
    byId("btn-switch-retry").classList.remove("hidden");
    byId("switch-warning").classList.remove("hidden");
    focusEl("btn-switch-retry");
  }

  function switchHold(go) {
    switchGo = go;
    switchHeld = true;
    byId("switch-text").textContent = "Não troquei de ensaio. Uma mudança não pôde ser salva de "
      + "novo. Fique aqui e faça de novo, ou abra mesmo assim sem ela.";
    byId("btn-switch-retry").classList.add("hidden");
    byId("switch-warning").classList.remove("hidden");
    focusEl("btn-switch-stay");
  }

  /* Nothing left unsaved: the warning has nothing more to say. */
  function switchFollow() {
    if (!switchGo || switchHeld || auto.pending || saveUi.pending) return;
    if (auto.failed.size || saveUi.failed.length) switchWords();
    else switchClose();
  }

  function switchClose() {
    switchGo = null;
    switchHeld = false;
    byId("switch-warning").classList.add("hidden");
  }

  byId("btn-switch-stay").addEventListener("click", switchClose);
  byId("btn-switch-force").addEventListener("click", async function () {
    const go = switchGo;
    switchClose();
    if (go) await go(true);
  });
  byId("btn-switch-retry").addEventListener("click", async function () {
    const go = switchGo;
    switchClose();
    const clean = await saveRetry();
    if (!go) return;
    if (clean) await go(false);
    else if (auto.failed.size || saveUi.failed.length) switchAsk(go);
    else switchHold(go);
  });

  async function libContinue(item, intent, forced) {
    if (libUi.busy || openJob.id || navLocked()) return;
    libUi.busy = item.id;
    switchClose();
    libRender();
    try {
      if (item.id === state.sessionId) {  /* already on screen: nothing is read again */
        libGoTo(intent, {
          etapa: placeUi.step || (state.data.biblioteca || {}).etapa,
          foto: placeUi.step ? placeUi.photo : (state.data.biblioteca || {}).foto,
        });
        return;
      }
      if (forced !== true && !(await saveSettle())) {
        switchAsk(function (force) { return libContinue(item, intent, force); });
        return;
      }
      const accepted = forced === true ? saveMarks() : [];
      const job = await requestServer(
        "/api/library/" + encodeURIComponent(item.id) + "/open", "POST", {}
      );
      openJobStart(job, item.nome, { id: item.id, intent: intent }, accepted);
      if (job.estado === "concluido") await openJobFollow(job);
    } catch (err) {
      showBanner(err.message);
      libRefresh();
    } finally {
      libUi.busy = null;
      libRender();
    }
  }

  /* Back where she stopped: step and photo. The old step 3 and no place mean step 2. */
  function libGoTo(intent, place) {
    if (intent === "localizar") {
      setStep(1);
      openRelinkPanel();
      return;
    }
    const step = place.etapa === "4" ? 4 : 2;
    const photo = place.foto ? photosMap()[place.foto] : null;
    const bench = Boolean(photo && photo.readable);
    if (bench) {
      state.selectedPhotoId = photo.id;
      syncPhotoContext(photo, true);
    }
    ov.view = bench ? "foto" : "grade";
    setStep(step);
  }

  /* An opening ended: the ensaio takes the screen. */
  function libArrive(fresh, library) {
    const place = fresh.biblioteca || {};
    if (placeUi.timer) {  /* where she was in the other ensaio goes now */
      clearTimeout(placeUi.timer);
      placeUi.timer = null;
      placeSend(true);
    }
    placeUi.arriving = Boolean(library);  /* the step on screen is still the other one's */
    state.selectedGroupId = null;
    state.selectedPhotoId = library ? place.foto || null : null;
    placeUi.step = null;
    ingestSessionState(fresh);
    libUi.mode = "lista";
    libUi.undo = null;
    if (!library) {
      showBanner("Pasta aberta com sucesso.");
      libRefresh();
      return;
    }
    placeUi.photo = place.foto || null;
    placeUi.key = [fresh.session_id, place.etapa, place.foto || null].join("|");
    libGoTo(library.intent, place);
    placeUi.arriving = false;
    placeWatch();
    const lost = Number((fresh.summary || {}).read_failures) || 0;
    showBanner("Ensaio aberto." + (lost ? " " + (lost === 1
      ? "1 foto não pôde ser lida." : formatCount(lost) + " fotos não puderam ser lidas.") : ""));
    libRefresh();
    refreshExportStatus().then(function () {
      if (state.sessionId === fresh.session_id && exportInFlight()) setStep(4);
    }).catch(function () { /* the step she is on stays */ });
  }

  function libModalReset() {
    libUi.alt = null;
    byId("btn-modal-alt").classList.add("hidden");
    byId("btn-modal-cancel").textContent = "Cancelar";
  }

  /* The same folder with the same photos: going on is the default, starting over is asked. */
  function libAskExisting(item, marked, forced) {
    const used = libWhen(item.ultimo_uso);
    openConfirmModal(
      "Este ensaio já existe",
      "“" + item.nome + "” tem estas mesmas fotos" + (used ? " e foi usado " + used : "")
        + ". Quer continuar de onde parou ou começar um ensaio novo, do zero? O ensaio que já "
        + "existe não é apagado.",
      async function () {
        await f32Cancel().catch(function () { /* the choice expires by itself */ });
        await libContinue(item, "continuar", forced);
      },
      "Continuar este ensaio"
    );
    libUi.alt = function () { return f32Open(marked, true, forced); };
    byId("btn-modal-alt").textContent = "Começar um ensaio novo";
    byId("btn-modal-alt").classList.remove("hidden");
    byId("btn-modal-cancel").textContent = "Voltar";
    byId("btn-modal-confirm").focus();
  }

  byId("btn-modal-alt").addEventListener("click", async function () {
    const action = libUi.alt;
    closeGroupModal();
    if (action) await action();
  });
  byId("library-search").addEventListener("input", function () {
    libUi.query = byId("library-search").value;
    libRender();
  });
  byId("btn-library-new").addEventListener("click", function () {
    libUi.mode = "abrir";
    libRender();
    focusEl("folder-input");
  });
  byId("btn-library-back").addEventListener("click", async function () {
    libUi.mode = "lista";
    libRender();
    await libRefresh();
  });
  byId("btn-library-hidden").addEventListener("click", function () {
    libUi.hidden = !libUi.hidden;
    libRender();
  });
  byId("btn-library-undo").addEventListener("click", async function () {
    const undo = libUi.undo;
    if (undo) await libHide(undo, false);
  });

  /* Where she is: sent a moment after she stops, one at a time, never twice, never a word. */
  function placeWatch() {
    if (!authKey || !state.sessionId || !state.data || placeUi.arriving) return;
    if (state.currentStep === 1) return;  /* the list of ensaios is not a place to come back to */
    const step = state.currentStep === 4 ? "4" : "2";
    if (state.currentStep === 2) placeUi.photo = ovGridActive() ? null : state.selectedPhotoId;
    else if (state.currentStep === 3) placeUi.photo = null;
    placeUi.step = step;
    const key = [state.sessionId, step, placeUi.photo].join("|");
    if (key === placeUi.key) return;
    placeUi.key = key;
    placeUi.next = { sid: state.sessionId, etapa: step, foto: placeUi.photo };
    if (placeUi.timer) clearTimeout(placeUi.timer);
    placeUi.timer = setTimeout(function () {
      placeUi.timer = null;
      placeSend(false);
    }, PLACE_WAIT_MS);
    if (placeUi.timer && typeof placeUi.timer.unref === "function") placeUi.timer.unref();
  }

  function placeSend(leaving) {
    const next = placeUi.next;
    if (!next || (placeUi.sending && !leaving)) return;
    placeUi.next = null;
    placeUi.sending = true;
    const done = function () {
      placeUi.sending = false;
      if (!placeUi.timer) placeSend(false);
    };
    fetch("/api/library/" + encodeURIComponent(next.sid) + "/place", {
      method: "POST",
      keepalive: true,
      headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
      body: JSON.stringify({ etapa: next.etapa, foto: next.foto }),
    }).then(done, done);
  }

  window.addEventListener("pagehide", function () { placeSend(true); });
  /* F33-END */

  /* NATIVE-HELPERS-START: folder chooser, close button and support package */
  async function pickFolderInto(buttonId, inputId, noteId, afterFill) {
    const button = byId(buttonId);
    const note = byId(noteId);
    button.disabled = true;
    note.classList.add("hidden");
    note.textContent = "";
    try {
      const out = await requestServer("/api/pick-folder", "POST", {});
      if (out && out.caminho) {
        byId(inputId).value = out.caminho;
        if (afterFill) afterFill();
      } else if (out && out.indisponivel) {
        note.textContent = out.texto || "Digite ou cole o caminho da pasta no campo.";
        note.classList.remove("hidden");
      }
    } catch (err) {
      note.textContent = err.message;
      note.classList.remove("hidden");
    } finally {
      button.disabled = false;
    }
  }

  byId("btn-pick-folder").addEventListener("click", function () {
    pickFolderInto("btn-pick-folder", "folder-input", "folder-pick-note", function () {
      byId("folder-input").focus();
    });
  });
  byId("btn-pick-export-dest").addEventListener("click", function () {
    pickFolderInto("btn-pick-export-dest", "export-dest-input", "export-pick-note", function () {
      exportUi.destTouched = true;
      optionsChanged();
    });
  });

  function lockInterface() {
    byId("close-confirm").classList.add("hidden");
    byId("app-closed-notice").textContent = "Pode fechar esta janela.";
    byId("app-closed-notice").classList.remove("hidden");
    document.querySelectorAll("button, input, select, textarea").forEach(function (item) {
      item.disabled = true;
    });
    [
      "btn-close-app", "btn-close-yes", "btn-close-no", "btn-pick-folder",
      "btn-pick-export-dest", "btn-diagnostics",
    ].forEach(function (id) { byId(id).disabled = true; });
    byId("app-closed-notice").focus();
  }

  /* F33: honest about everything that could not be saved, not only the adjustments */
  let closeTold = "";
  function closeQuestion() {
    closeTold = saveUnsavedWords();
    let words = closeTold || "Seu trabalho já está salvo.";
    if (!closeTold && (auto.pending || saveUi.pending)) {
      words = "O programa termina de salvar antes de fechar.";
    }
    byId("close-confirm-text").textContent = "Fechar o programa agora? " + words;
  }

  byId("btn-close-app").addEventListener("click", function () {
    closeQuestion();
    byId("close-confirm-queue").classList.toggle("hidden", !queueActive());
    byId("close-confirm").classList.remove("hidden");
    focusEl("btn-close-no");
  });
  byId("btn-close-no").addEventListener("click", function () {
    byId("close-confirm").classList.add("hidden");
    focusEl("btn-close-app");
  });
  byId("btn-close-yes").addEventListener("click", async function () {
    byId("btn-close-yes").disabled = true;
    /* What she moved and had not let go of is saved before the program goes away. */
    autosaveFlush();
    try {
      await autosaveIdle();
      await saveIdle();
      /* F33: something failed that the question did not say: ask again */
      if (saveUnsavedWords() && saveUnsavedWords() !== closeTold) {
        closeQuestion();
        byId("btn-close-yes").disabled = false;
        return;
      }
      await requestServer("/api/shutdown", "POST", {});
      queueUi.closed = true;
      stacksUi.closed = true;
      stopStacksPolling();
      stopQueuePolling();
      stopCarePolling();
      lockInterface();
    } catch (err) {
      byId("btn-close-yes").disabled = false;
      byId("close-confirm").classList.add("hidden");
      showBanner(err.message);
    }
  });

  byId("btn-diagnostics").addEventListener("click", async function () {
    const button = byId("btn-diagnostics");
    const note = byId("diagnostics-note");
    button.disabled = true;
    note.textContent = "Preparando o pacote...";
    try {
      const out = await requestServer("/api/diagnostics", "POST", {});
      note.textContent = out.texto + " Arquivo: " + out.arquivo + ". Pasta: " + out.pasta;
    } catch (err) {
      note.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });
  /* NATIVE-HELPERS-END */

  /* F32-BEGIN */
  let f32View = null;
  let f32Marked = new Set();
  function f32Show(view) {
    f32View = view;
    libRender();  /* F33 */
    byId("folder-form").classList.add("hidden");
    byId("selection-panel").classList.remove("hidden");
    byId("selection-count").textContent = view.total + " fotos escolhidas";
    const grid = byId("selection-grid");
    grid.replaceChildren();
    for (const item of view.itens) {
      const label = document.createElement("label");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = f32Marked.has(item.id);
      check.addEventListener("change", function () {
        if (check.checked) f32Marked.add(item.id); else f32Marked.delete(item.id);
      });
      const img = document.createElement("img");
      img.alt = "";
      img.loading = "lazy";
      img.src = "/api/selection/" + view.token + "/" + item.id + "?token=" + encodeURIComponent(authKey);
      const previewStatus = document.createElement("span");
      previewStatus.setAttribute("role", "status");
      img.onerror = function () {
        img.removeAttribute("src");
        previewStatus.textContent = item.formato === "NEF" ? "Sem prévia" : "Não foi possível ler a prévia";
      };
      label.append(check, img, document.createTextNode(item.nome + " · " + item.formato), previewStatus);
      grid.appendChild(label);
    }
    byId("selection-prev").disabled = view.offset === 0;
    byId("selection-next").disabled = view.offset + view.itens.length >= view.total;
  }
  async function f32Cancel() {
    if (f32View) await requestServer("/api/selection/cancel", "POST", {token: f32View.token});
    f32View = null;
    f32Marked = new Set();
    byId("selection-grid").replaceChildren();
    byId("selection-panel").classList.add("hidden");
    byId("folder-form").classList.remove("hidden");
    libRender();  /* F33 */
  }
  async function f32Open(marked, fresh, forced) {
    if (!f32View) return;
    try {
      /* F33: the ensaio on screen is saved before another one takes its place */
      if (forced !== true && !(await saveSettle())) {
        switchAsk(function (force) { return f32Open(marked, fresh, force); });
        return;
      }
      if (!f32View) return;
      const payload = {token: f32View.token};
      if (marked) payload.ids = Array.from(f32Marked);
      if (fresh) payload.novo = true;
      const accepted = forced === true ? saveMarks() : [];  /* F33 */
      const job = await requestServer("/api/selection/open", "POST", payload);
      if (job && job.ja_existe) {
        libAskExisting(job.ja_existe, marked, forced);
        return;
      }
      f32View = null;
      f32Marked = new Set();
      byId("selection-grid").replaceChildren();
      byId("selection-panel").classList.add("hidden");
      if (job && job.session_id) {
        state.selectedGroupId = null;
        state.selectedPhotoId = null;
        ingestSessionState(job);
      } else {
        openJobStart(
          job, folderNameOf(byId("folder-input").value) || "Fotos escolhidas", null, accepted
        );
      }
      libRender();  /* F33 */
    } catch (err) { showBanner(err.message); }
  }
  byId("selection-all").addEventListener("click", () => f32Open(false));
  byId("selection-marked").addEventListener("click", () => f32Open(true));
  byId("selection-cancel").addEventListener("click", () => f32Cancel().catch(err => showBanner(err.message)));
  byId("selection-change").addEventListener("click", async function () {
    await f32Cancel();
    byId("btn-pick-folder").click();
  });
  for (const [button, delta] of [["selection-prev", -60], ["selection-next", 60]]) {
    byId(button).addEventListener("click", async function () {
      try {
        const view = await requestServer("/api/selection/page", "POST", {
          token: f32View.token, offset: f32View.offset + delta
        });
        f32Show(view);
      } catch (err) { showBanner(err.message); }
    });
  }
  byId("btn-pick-files").addEventListener("click", async function () {
    try {
      const view = await requestServer("/api/selection/files", "POST", {});
      if (!view.cancelado) { f32Marked = new Set(); f32Show(view); }
    } catch (err) { showBanner(err.message); }
  });
  /* F32-END */

  byId("folder-form").addEventListener("submit", async function (ev) {
    ev.preventDefault();
    const folder = byId("folder-input").value.trim();
    if (!folder) {
      return;
    }
    const openBtn = byId("btn-open-folder");
    openBtn.disabled = true;
    showBanner("Lendo as fotos da pasta e organizando os grupos de luz...");
    let working = false;
    try {
      const selection = await requestServer("/api/selection", "POST", { source_dir: folder });
      f32Show(selection);
      showBanner("");
      return;
    } catch (err) {
      showBanner(err.message);
    } finally {
      if (!working) openBtn.disabled = false;
    }
  });

  /* TELA-RAPIDA-BEGIN: opening a folder with a bar, the time left, the photo being read and a
     way to stop. The page asks the program how it goes every 0,7 s (every 3 s after three
     questions in a row without an answer) and picks it up again after a reload. */
  const OPEN_POLL_MS = 700;
  const OPEN_POLL_SLOW_MS = 3000;
  const OPEN_POLL_TRIES = 3;
  const OPEN_STORED = "fotolote.abrindo";
  const OPEN_ACTIVE = [
    "procurando", "lendo", "separando", "editando", "conferindo", "parando",
  ];
  byId("open-progress").classList.add("hidden");

  function folderNameOf(folder) {
    const parts = String(folder || "").split(/[\\/]+/).filter(Boolean);
    const last = parts.length ? parts[parts.length - 1] : "";
    return /^[A-Za-z]:$/.test(last) ? "" : last;
  }

  function openTimeLeft(seconds) {
    if (seconds === null || seconds === undefined || !isFinite(Number(seconds))) {
      return "Calculando o tempo…";
    }
    const secs = Math.max(0, Number(seconds));
    if (secs < 60) {
      const five = Math.max(5, Math.ceil(secs / 5) * 5);
      return five >= 60 ? "Falta cerca de 1 minuto" : "Falta cerca de " + five + " segundos";
    }
    const mins = Math.max(1, Math.round(secs / 60));
    return mins === 1 ? "Falta cerca de 1 minuto" : "Falta cerca de " + mins + " minutos";
  }

  function openPanelShow(on) {
    byId("open-progress").classList.toggle("hidden", !on);
    byId("folder-form").classList.toggle("hidden", on);
    libRender();  /* F33 */
    if (on) {
      byId("session-summary-box").classList.add("hidden");
    } else if (state.data && state.sessionId) {
      byId("session-summary-box").classList.remove("hidden");
    }
  }

  function openJobRender(job) {
    /* F33: continuing an ensaio says so */
    const what = openJob.library ? "Abrindo o ensaio" : "Abrindo a pasta";
    byId("open-progress-title").textContent = openJob.name ? what + " " + openJob.name : what;
    byId("open-progress-bar").setAttribute(
      "aria-label", openJob.library ? "Andamento da abertura do ensaio"
        : "Andamento da abertura da pasta"
    );
    byId("open-progress-text").textContent = job.texto || "";
    const part = Math.min(1, Math.max(0, Number(job.fracao) || 0));
    const percent = Math.round(part * 100);
    byId("open-progress-fill").style.width = percent + "%";
    byId("open-progress-bar").setAttribute("aria-valuenow", String(percent));
    const stopping = job.estado === "parando";
    byId("open-progress-eta").textContent = stopping ? "" : openTimeLeft(job.segundos_restantes);
    byId("open-progress-photo").textContent = job.foto_atual && !stopping
      ? "Foto atual: " + job.foto_atual : "";
    byId("btn-open-stop").disabled = stopping;
  }

  function openJobStart(job, name, library, accepted) {
    openJob.epoch += 1;
    openJob.id = job.trabalho;
    openJob.name = name || "";
    openJob.library = library || null;  /* F33 */
    openJob.accepted = accepted || [];
    openJob.misses = 0;
    writeStored(OPEN_STORED, JSON.stringify(
      { trabalho: job.trabalho, nome: openJob.name, ensaio: openJob.library,
        aceito: openJob.accepted }
    ));
    byId("btn-open-folder").disabled = true;
    openPanelShow(true);
    openJobRender(job);
    openJobNext(OPEN_POLL_MS);
  }

  function openJobNext(ms) {
    if (openJob.timer) clearTimeout(openJob.timer);
    const epoch = openJob.epoch;
    openJob.timer = setTimeout(function () {
      openJob.timer = null;
      if (epoch === openJob.epoch) openJobPoll();
    }, ms);
    /* (outside a browser, a pending question never keeps the process alive) */
    if (openJob.timer && typeof openJob.timer.unref === "function") openJob.timer.unref();
  }

  function openJobEnd(message) {
    openJob.epoch += 1;
    if (openJob.timer) clearTimeout(openJob.timer);
    openJob.timer = null;
    openJob.id = null;
    writeStored(OPEN_STORED, "");
    byId("btn-open-folder").disabled = false;
    openPanelShow(false);
    openJob.library = null;  /* F33 */
    if (message) showBanner(message);
  }

  async function openJobPoll() {
    const epoch = openJob.epoch;
    let job;
    try {
      job = await requestServer("/api/open-jobs/" + encodeURIComponent(openJob.id), "GET");
    } catch (err) {
      if (epoch !== openJob.epoch) return;
      if (err.status === 404) {
        openJobEnd(openJob.library  /* F33 */
          ? "O programa não encontrou mais esta abertura. Clique em Continuar de novo."
          : "O programa não encontrou mais esta abertura. Abra a pasta de novo.");
        return;
      }
      openJob.misses += 1;
      if (openJob.misses >= OPEN_POLL_TRIES) {
        byId("open-progress-eta").textContent =
          "O programa está demorando para responder. Continuo esperando.";
      }
      openJobNext(openJob.misses >= OPEN_POLL_TRIES ? OPEN_POLL_SLOW_MS : OPEN_POLL_MS);
      return;
    }
    if (epoch !== openJob.epoch) return;
    openJob.misses = 0;
    openJobFollow(job);
  }

  async function openJobFollow(job) {
    if (!job || !job.estado) return;
    if (OPEN_ACTIVE.indexOf(job.estado) >= 0) {
      openJobRender(job);
      openJobNext(OPEN_POLL_MS);
      return;
    }
    if (job.estado === "concluido" && job.session_id) {
      openJobRender(job);
      if (openJob.timer) clearTimeout(openJob.timer);  /* F33: followed once */
      const epoch = openJob.epoch;
      try {
        const fresh = await requestServer(
          "/api/sessions/" + encodeURIComponent(job.session_id), "GET"
        );
        if (epoch !== openJob.epoch) return;
        /* REPARO-ABERTURA: she may be editing another session meanwhile; what she moved and
           did not let go of is saved on its own photo, and the saves on their way end, before
           the screen changes session (the change drops what is still waiting). */
        const library = openJob.library;  /* F33 */
        await saveSettle();
        if (epoch !== openJob.epoch) return;
        const accepted = openJob.accepted || [];
        const unsaid = saveMarks().some(function (mark) { return accepted.indexOf(mark) < 0; });
        openJobEnd("");
        /* F33: something failed while this one was opening: she decides */
        if (unsaid && job.session_id !== state.sessionId) {
          switchAsk(function () { libArrive(fresh, library); });
          return;
        }
        libArrive(fresh, library);
      } catch (err) {
        if (epoch === openJob.epoch) openJobEnd(err.message);
      }
      return;
    }
    openJobEnd(job.erro || job.texto
      || (openJob.library
        ? "Não foi possível abrir o ensaio." : "Não foi possível abrir a pasta."));
  }

  async function openJobStop() {
    if (!openJob.id) return;
    const epoch = openJob.epoch;
    byId("btn-open-stop").disabled = true;
    try {
      const job = await requestServer(
        "/api/open-jobs/" + encodeURIComponent(openJob.id) + "/cancel", "POST", {}
      );
      if (epoch !== openJob.epoch) return;
      if (job && job.estado) openJobRender(job);
      if (job && job.estado && OPEN_ACTIVE.indexOf(job.estado) < 0) openJobFollow(job);
    } catch (err) {
      if (epoch !== openJob.epoch) return;
      byId("btn-open-stop").disabled = false;
      showBanner(err.message);
    }
  }

  byId("btn-open-stop").addEventListener("click", function () {
    if (!openJob.id) return;
    openConfirmModal(
      openJob.library ? "Parar de abrir este ensaio?" : "Parar de abrir esta pasta?",  /* F33 */
      "Nenhuma foto é alterada.", openJobStop, "Parar"
    );
    byId("modal-option").checked = false;
    byId("modal-option-row").classList.add("hidden");
  });

  /* After a reload: a folder still being opened shows its bar again. */
  async function openJobResume() {
    try {
      const job = await requestServer("/api/open-jobs/atual", "GET");
      if (!job || !job.trabalho || OPEN_ACTIVE.indexOf(job.estado) < 0 || openJob.id) return;
      let name = "";
      let library = null;  /* F33 */
      let accepted = [];
      try {
        const kept = JSON.parse(readStored(OPEN_STORED) || "null");
        if (kept && kept.trabalho === job.trabalho) {
          name = kept.nome || "";
          library = kept.ensaio || null;
          accepted = kept.aceito || [];
        }
      } catch (_e) {
        /* nothing kept: the title goes without the name */
      }
      openJobStart(job, name, library, accepted);
    } catch (_e) {
      /* an older program without this route: nothing to pick up */
    }
  }

  /* The example of a folder in the way this computer writes it. */
  function onWindows() {
    const nav = typeof navigator === "object" && navigator ? navigator : null;
    const said = nav ? String(nav.platform || "") + " " + String(nav.userAgent || "") : "";
    return /Win/i.test(said);
  }

  if (onWindows()) {
    const example = "Exemplo: C:\\Fotos\\Evento";
    byId("folder-input").placeholder = example;
    byId("relink-input").placeholder = example;
  }
  /* TELA-RAPIDA-END */

  byId("btn-go-step2").addEventListener("click", function () {
    ov.view = "grade";
    setStep(2);
  });

  byId("btn-undo").addEventListener("click", performUndo);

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
    /* Letting go of the control saves it on this photo, by itself. */
    input.addEventListener("change", function () { autosaveCommit(saveKey); });
    ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {  /* F33 */
      input.addEventListener(name, function () { autosaveRelease(saveKey); });
    });
    /* Double click on the name brings only this control back to zero. */
    byId(row[0].replace("ctrl-", "lbl-")).addEventListener("dblclick", function (ev) {
      ev.preventDefault();
      input.value = "0";
      changed();
      autosaveCommit(saveKey);
    });
  });

  byId("btn-bw-toggle").addEventListener("click", function () {
    state.bw = !state.bw;
    const btn = byId("btn-bw-toggle");
    btn.setAttribute("aria-pressed", state.bw ? "true" : "false");
    btn.textContent = state.bw ? "Preto e Branco: Ligado" : "Preto e Branco: Desligado";
    scheduleDraftPreview();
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
      bw: false,
    });
    scheduleDraftPreview();
    autosaveCommit(AUTOSAVE_ALL);
  });

  byId("btn-apply-single").addEventListener("click", async function () {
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
  byId("all-options").addEventListener("toggle", async function () {
    if (!byId("all-options").open) return;
    const photo = currentPhoto();
    const count = state.data && state.data.photos ? state.data.photos.length : 0;
    const scope = state.data && state.data.summary && state.data.summary.source_scope;
    byId("all-label").textContent = scope && scope.modo === "arquivos"
      ? "Todas as " + count + " fotos abertas" : "Aplicar a todas (" + count + ")";
    const values = Object.assign({}, readSliders());
    if (photo && photo.controls) {
      values.denoise = photo.controls.denoise || 0;
      values.sharpen = photo.controls.sharpen || 0;
    }
    const names = { exposure_ev: "Exposição", shadows: "Sombras", highlights: "Realces",
      whites: "Brancos", blacks: "Pretos", temperature: "Calor", bw: "Preto e branco",
      denoise: "Redução de ruído (automática)", sharpen: "Nitidez (automática)" };
    const fields = byId("all-fields");
    fields.textContent = "";
    Object.keys(values).forEach(function (key) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox"; input.dataset.field = key;
      input.checked = Boolean(values[key]); input.dataset.value = JSON.stringify(values[key]);
      const formatted = key === "bw" ? (values[key] ? "Ligado" : "Desligado")
        : key === "exposure_ev" ? formatExposure(values[key])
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
      const reach = await requestServer(ovBase() + "/all/preview-apply", "POST", body);
      if (allCancelled) return;
      const examples = byId("all-examples");
      examples.textContent = "";
      for (const example of (reach.exemplos || [])) {
        if (allCancelled) return;
        const blob = await requestDraftBlob(example.source_id, example.controles);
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
        try {
          result = await requestServer(ovBase() + "/all/apply", "POST", { plano: reach.plano });
        } catch (err) {
          showBanner("A sessão pode ter mudado. Gere uma nova prévia. " + err.message);
          return;
        }
        ingestSessionState(result.state);
        renderAll();
        byId("all-options").open = false;
        showBanner(result.texto + " As versões já gravadas podem estar desatualizadas.");
      });
    } catch (err) { showBanner(err.message); }
    finally { applyUi.busy = false; byId("all-status").textContent = ""; }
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
    try {
      const reach = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/groups/" + encodeURIComponent(grp.id) + "/preview-apply",
        "POST",
        body
      );
      if (body.modo === "adaptar") {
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
      showBanner(err.message);
    } finally {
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
    closeGroupModal();
    if (action) {
      await action();
    }
  });

  async function applyManualToGroup(groupId, body) {
    if (!groupId || !state.sessionId) {
      return;
    }
    try {
      const res = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/groups/" + encodeURIComponent(groupId) + "/apply",
        "POST",
        body
      );
      ingestSessionState(res && res.state ? res.state : res);
      if (body.modo === "adaptar") {
        showBanner(ovMovedText(res, res.texto || "Fotos ajustadas pela referência."));
      } else {
        showBanner("Ajustes aplicados ao grupo, preservando os ajustes individuais.");
      }
    } catch (err) {
      showBanner(err.message);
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

  /* CROP-UI-BEGIN: cortar e girar sobre a foto inteira (F26) */
  const CROP_MAX_DEG = 45;
  const CROP_MIN_SIDE = 0.2;
  const CROP_SLACK = 0.001;
  const CROP_GRAB = 14;
  const CROP_PAD = 24;
  const CROP_RATIOS = { "1:1": 1, "4:5": 0.8, "3:2": 1.5, "16:9": 16 / 9 };
  const CROP_CHIPS = {
    original: "original", livre: "livre", "1x1": "1:1", "4x5": "4:5", "3x2": "3:2", "16x9": "16:9",
  };
  const CROP_FLIPPABLE = ["4:5", "3:2", "16:9"];
  const CROP_NEUTRAL = { rotate_deg: 0, crop: null };
  const CROP_HINT = "Arraste os cantos ou as bordas para cortar. Arraste fora da moldura para girar. Ctrl+Z desfaz.";
  const CROP_NO_LINE = "O programa não achou uma linha confiável para endireitar esta foto. Gire pela régua.";
  const CROP_UNSURE = "O programa achou uma linha, mas sem confiança suficiente para girar sozinho. Gire pela régua.";
  const CROP_FAIL = "O programa não conseguiu mostrar a foto inteira para cortar. Feche e abra de novo.";
  const crop = {
    open: false, photoId: null, seq: 0, frameW: 3, frameH: 2, angle: 0, rect: [0, 0, 1, 1],
    ratioKey: "livre", lock: false, flip: false, aspect: null, box: null, gesture: null, auto: true,
    savedSig: "", proposal: null, ready: false, count: 0, dirty: false, url: null,
  };

  function cropRound4(value) {
    return Math.round(value * 10000) / 10000;
  }

  function cropFull(rect) {
    return rect.every(function (v, i) { return Math.abs(v - (i < 2 ? 0 : 1)) < 0.0005; });
  }

  function cropAvailable() {
    const photo = currentPhoto();
    return Boolean(state.sessionId && state.data && state.currentStep === 2 && !ovGridActive()
      && !stacksMode() && photo && photo.readable);
  }

  /* Draft controls of the open photo: the sliders as they are now (the turn is saved apart). */
  function draftControls() {
    return readSliders();
  }

  /* Is every corner of the rectangle on the turned picture (and the rectangle on the canvas)? */
  function cropInside(rect, degrees) {
    const eps = 1e-9;
    if (rect[0] < -eps || rect[1] < -eps || rect[2] > 1 + eps || rect[3] > 1 + eps) return false;
    if (rect[2] - rect[0] <= 0 || rect[3] - rect[1] <= 0) return false;
    if (!degrees) return true;
    const rad = degrees * Math.PI / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    const w = crop.frameW;
    const h = crop.frameH;
    const limitX = w / 2 * (1 - CROP_SLACK);
    const limitY = h / 2 * (1 - CROP_SLACK);
    return [[rect[0], rect[1]], [rect[2], rect[1]], [rect[0], rect[3]], [rect[2], rect[3]]]
      .every(function (c) {
        const dx = (c[0] - 0.5) * w;
        const dy = (c[1] - 0.5) * h;
        return Math.abs(cos * dx + sin * dy) <= limitX + eps
          && Math.abs(-sin * dx + cos * dy) <= limitY + eps;
      });
  }

  function cropValid(rect, degrees) {
    return rect[2] - rect[0] >= CROP_MIN_SIDE - 1e-9 && rect[3] - rect[1] >= CROP_MIN_SIDE - 1e-9
      && cropInside(rect, degrees);
  }

  function cropLerp(a, b, t) {
    return a.map(function (v, i) { return v + (b[i] - v) * t; });
  }

  /* The last valid rectangle on the way from `from` to `to`. */
  function cropToward(from, to, degrees) {
    if (cropValid(to, degrees)) return to;
    let low = 0;
    let high = 1;
    for (let i = 0; i < 24; i += 1) {
      const mid = (low + high) / 2;
      if (cropValid(cropLerp(from, to, mid), degrees)) low = mid; else high = mid;
    }
    return cropLerp(from, to, low);
  }

  /* One edge at a time, so a rectangle pushed against the border still slides along it. */
  function cropEdges(from, want, edges, degrees) {
    let rect = from.slice();
    edges.forEach(function (edge) {
      const next = rect.slice();
      next[edge] = want[edge];
      if (cropValid(next, degrees)) { rect = next; return; }
      let low = rect[edge];
      let high = want[edge];
      for (let i = 0; i < 24; i += 1) {
        const mid = (low + high) / 2;
        const test = rect.slice();
        test[edge] = mid;
        if (cropValid(test, degrees)) low = mid; else high = mid;
      }
      rect[edge] = low;
    });
    return rect;
  }

  /* Biggest rectangle with this shape (width / height on the picture) around a point. */
  function cropBiggest(aspect, degrees, cx, cy) {
    const w = crop.frameW;
    const h = crop.frameH;
    const build = function (k) {
      const half = k / 2;
      const halfH = k * w / (aspect * h) / 2;
      return [cx - half, cy - halfH, cx + half, cy + halfH];
    };
    if (!cropInside(build(0.0001), degrees)) return null;
    let low = 0.0001;
    let high = Math.min(1, aspect * h / w);
    if (cropInside(build(high), degrees)) return build(high);
    for (let i = 0; i < 30; i += 1) {
      const mid = (low + high) / 2;
      if (cropInside(build(mid), degrees)) low = mid; else high = mid;
    }
    return build(low);
  }

  function cropShapeOf(rect) {
    return (rect[2] - rect[0]) * crop.frameW / ((rect[3] - rect[1]) * crop.frameH);
  }

  /* The biggest rectangle of this shape, around where the frame is now when that works. */
  function cropFitShape(aspect, degrees) {
    const here = cropBiggest(aspect, degrees, (crop.rect[0] + crop.rect[2]) / 2,
      (crop.rect[1] + crop.rect[3]) / 2);
    const middle = cropBiggest(aspect, degrees, 0.5, 0.5);
    if (here && middle && here[2] - here[0] >= 0.6 * (middle[2] - middle[0])) return here;
    return middle || here || [0, 0, 1, 1];
  }

  /* Keeps the frame on the picture after the turn changed. */
  function cropRefit() {
    if (cropValid(crop.rect, crop.angle)) return;
    const target = cropBiggest(cropShapeOf(crop.rect), crop.angle, 0.5, 0.5);
    if (!target) return;
    let low = 0;
    let high = 1;
    for (let i = 0; i < 24; i += 1) {
      const mid = (low + high) / 2;
      if (cropValid(cropLerp(crop.rect, target, mid), crop.angle)) high = mid; else low = mid;
    }
    crop.rect = cropLerp(crop.rect, target, high);
  }

  function cropAspectFor(key) {
    if (key === "original") return crop.frameW / crop.frameH;
    const base = CROP_RATIOS[key];
    const wide = crop.frameW >= crop.frameH;
    const upright = wide ? Math.max(base, 1 / base) : Math.min(base, 1 / base);
    return crop.flip ? 1 / upright : upright;
  }

  function cropGeometry() {
    if (!crop.angle && cropFull(crop.rect)) return { rotate_deg: 0, crop: null };
    return { rotate_deg: crop.angle, crop: crop.rect.map(cropRound4) };
  }

  function cropSig(geometry) {
    return JSON.stringify(geometry);
  }

  /* What the program has kept for this photo, in the shape this tool writes. */
  function cropSavedOf(photo) {
    const saved = photo && photo.geometria;
    if (!saved) return { rotate_deg: 0, crop: null };
    return {
      rotate_deg: Number(saved.rotate_deg) || 0,
      crop: Array.isArray(saved.crop) ? saved.crop.map(cropRound4) : null,
    };
  }

  function cropLoadFrom(saved) {
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Number(saved.rotate_deg) || 0));
    crop.savedSig = cropSig({ rotate_deg: crop.angle, crop: saved.crop });
    crop.auto = !(Array.isArray(saved.crop) && saved.crop.length === 4);
    if (!crop.auto) {
      crop.rect = saved.crop.map(Number);
    } else {
      crop.rect = cropBiggest(crop.frameW / crop.frameH, crop.angle, 0.5, 0.5) || [0, 0, 1, 1];
    }
    if (cropFull(crop.rect) && !crop.angle) crop.rect = [0, 0, 1, 1];
  }

  /* Puts the picture, the frame and the controls where the numbers say. */
  function cropRender() {
    const frame = byId("crop-frame");
    const rect = crop.rect;
    const pct = function (v) { return (v * 100).toFixed(3) + "%"; };
    frame.style.left = pct(rect[0]);
    frame.style.top = pct(rect[1]);
    frame.style.width = pct(rect[2] - rect[0]);
    frame.style.height = pct(rect[3] - rect[1]);
    cropMasks(rect);  /* TELA-RAPIDA */
    const shown = String(Math.round(crop.angle * 10) / 10);
    byId("crop-img").style.transform = "rotate(" + shown + "deg)";
    byId("crop-angle").value = shown;
    byId("crop-angle-num").value = shown;
    Object.keys(CROP_CHIPS).forEach(function (id) {
      byId("btn-crop-ratio-" + id).setAttribute("aria-pressed",
        crop.ratioKey === CROP_CHIPS[id] ? "true" : "false");
    });
    byId("btn-crop-lock").setAttribute("aria-pressed", crop.lock ? "true" : "false");
    byId("btn-crop-flip").disabled = CROP_FLIPPABLE.indexOf(crop.ratioKey) < 0;
    byId("btn-crop-auto").disabled = !crop.ready;
    const untouched = !crop.angle && cropFull(crop.rect) && crop.savedSig === cropSig(CROP_NEUTRAL);
    byId("btn-crop-reset").disabled = untouched;
  }

  function cropLayout() {
    const stage = byId("crop-stage");
    const rect = typeof stage.getBoundingClientRect === "function"
      ? stage.getBoundingClientRect() : { left: 0, top: 0, width: 800, height: 500 };
    // F37-BEGIN: a hint wrapped in two lines needs more room than the usual margin.
    const hint = byId("crop-hint").offsetHeight || 0;
    const pad = hint + 8 > CROP_PAD + 4 ? hint + 8 : CROP_PAD;
    // F37-END
    const room = { w: Math.max(40, rect.width - 2 * pad), h: Math.max(40, rect.height - 2 * pad) };
    const shape = crop.frameW / crop.frameH;
    let width = room.w;
    let height = width / shape;
    if (height > room.h) {
      height = room.h;
      width = height * shape;
    }
    const left = (rect.width - width) / 2;
    const top = (rect.height - height) / 2;
    crop.box = { left: rect.left + left, top: rect.top + top, width: width, height: height };
    const canvas = byId("crop-canvas");
    canvas.style.left = left.toFixed(2) + "px";
    canvas.style.top = top.toFixed(2) + "px";
    canvas.style.width = width.toFixed(2) + "px";
    canvas.style.height = height.toFixed(2) + "px";
  }

  /* TELA-RAPIDA-BEGIN: the outside of the frame is darkened by four plain boxes around it
     (a 9999 px shadow made the browser paint the whole screen at every move). Each box goes
     300% past the photo; the stage cuts what is beyond. */
  const CROP_MASK_REACH = 300;

  function cropMasks(rect) {
    const pc = function (v) { return v.toFixed(3) + "%"; };
    const l = rect[0] * 100;
    const t = rect[1] * 100;
    const r = rect[2] * 100;
    const b = rect[3] * 100;
    const far = CROP_MASK_REACH;
    const place = function (id, left, top, width, height) {
      const s = byId(id).style;
      s.left = pc(left);
      s.top = pc(top);
      s.width = pc(width);
      s.height = pc(height);
    };
    place("crop-mask-top", -far, -far, 100 + 2 * far, far + t);
    place("crop-mask-bottom", -far, b, 100 + 2 * far, far + 100 - b);
    place("crop-mask-left", -far, t, far + l, b - t);
    place("crop-mask-right", r, t, far + 100 - r, b - t);
  }
  /* TELA-RAPIDA-END */

  function cropNote(message) {
    byId("crop-auto-note").textContent = message || "";
  }

  /* One write for the gesture she just finished (nothing when nothing changed). */
  function cropCommit() {
    if (!crop.photoId) return;
    const geometry = cropGeometry();
    const sig = cropSig(geometry);
    if (sig === crop.savedSig) return;
    crop.savedSig = sig;
    crop.dirty = true;
    crop.count += 1;
    autosaveEnqueue(crop.photoId, { geometry: geometry }, "corte-" + crop.count);
    cropRender();
  }

  function cropAfterChange() {
    if (crop.auto) {
      /* The frame she never touched always takes the most the turned picture gives. */
      const shape = crop.lock && crop.aspect ? crop.aspect : crop.frameW / crop.frameH;
      crop.rect = cropBiggest(shape, crop.angle, 0.5, 0.5) || crop.rect;
    } else {
      cropRefit();
    }
    cropRender();
  }

  function cropSetAngle(value, commit) {
    const number = Number(value);
    if (!Number.isFinite(number)) return;
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Math.round(number * 10) / 10)) + 0;
    crop.angleMoving = !commit;  /* F33 */
    cropAfterChange();
    if (commit) cropCommit();
    saveRender();  /* F33 */
  }

  function cropSetRatio(key) {
    crop.ratioKey = key;
    crop.flip = false;
    if (key === "livre") {
      crop.lock = false;
      crop.aspect = null;
      cropRender();
      return;
    }
    crop.lock = true;
    crop.auto = false;
    crop.aspect = cropAspectFor(key);
    crop.rect = cropFitShape(crop.aspect, crop.angle);
    cropRender();
    cropCommit();
  }

  function cropFlip() {
    if (CROP_FLIPPABLE.indexOf(crop.ratioKey) < 0) return;
    crop.flip = !crop.flip;
    crop.auto = false;
    crop.aspect = cropAspectFor(crop.ratioKey);
    crop.rect = cropFitShape(crop.aspect, crop.angle);
    cropRender();
    cropCommit();
  }

  function cropToggleLock() {
    if (crop.lock) {
      crop.lock = false;
      crop.aspect = null;
      crop.ratioKey = "livre";
    } else {
      crop.lock = true;
      crop.aspect = cropShapeOf(crop.rect);
    }
    cropRender();
  }

  function cropAuto() {
    const found = crop.proposal;
    if (!found) {
      cropNote(CROP_NO_LINE);
      return;
    }
    if (found.confianca !== "alta") {
      cropNote(CROP_UNSURE);
      return;
    }
    cropNote("");
    const wasWhole = crop.auto || cropFull(crop.rect);
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Number(found.rotate_deg) || 0));
    if (wasWhole) crop.auto = true;
    cropAfterChange();
    cropCommit();
  }

  function cropReset() {
    crop.angle = 0;
    crop.auto = true;
    crop.rect = [0, 0, 1, 1];
    crop.ratioKey = "livre";
    crop.lock = false;
    crop.aspect = null;
    crop.flip = false;
    cropNote("");
    cropRender();
    cropCommit();
  }

  /* ----- the frame under the pointer ----- */

  function cropHit(x, y) {
    const box = crop.box;
    const rect = crop.rect;
    const left = box.left + rect[0] * box.width;
    const top = box.top + rect[1] * box.height;
    const right = box.left + rect[2] * box.width;
    const bottom = box.top + rect[3] * box.height;
    const grab = CROP_GRAB;
    const inX = x >= left - grab && x <= right + grab;
    const inY = y >= top - grab && y <= bottom + grab;
    let handle = "";
    if (inX && Math.abs(y - top) <= grab) handle += "n";
    else if (inX && Math.abs(y - bottom) <= grab) handle += "s";
    if (inY && Math.abs(x - left) <= grab) handle += "w";
    else if (inY && Math.abs(x - right) <= grab) handle += "e";
    if (handle) return handle;
    if (x > left && x < right && y > top && y < bottom) return "move";
    return "turn";
  }

  function cropResized(handle, start, u, v, aspect) {
    const w = crop.frameW;
    const h = crop.frameH;
    const west = handle.indexOf("w") >= 0;
    const east = handle.indexOf("e") >= 0;
    const north = handle.indexOf("n") >= 0;
    const south = handle.indexOf("s") >= 0;
    const cu = Math.max(0, Math.min(1, u));
    const cv = Math.max(0, Math.min(1, v));
    if (!aspect) {
      const want = start.slice();
      const edges = [];
      if (west) { want[0] = Math.min(cu, start[2] - CROP_MIN_SIDE); edges.push(0); }
      if (east) { want[2] = Math.max(cu, start[0] + CROP_MIN_SIDE); edges.push(2); }
      if (north) { want[1] = Math.min(cv, start[3] - CROP_MIN_SIDE); edges.push(1); }
      if (south) { want[3] = Math.max(cv, start[1] + CROP_MIN_SIDE); edges.push(3); }
      return { want: want, edges: edges };
    }
    const smallest = Math.max(CROP_MIN_SIDE * w, CROP_MIN_SIDE * h * aspect);
    if (handle.length === 2) {
      const ax = west ? start[2] : start[0];
      const ay = north ? start[3] : start[1];
      const sx = west ? -1 : 1;
      const sy = north ? -1 : 1;
      const wide = Math.max((u - ax) * sx * w, 0);
      const high = Math.max((v - ay) * sy * h, 0);
      const width = Math.max(wide, high * aspect, smallest);
      const nx = ax + sx * width / w;
      const ny = ay + sy * (width / aspect) / h;
      return { want: [Math.min(ax, nx), Math.min(ay, ny), Math.max(ax, nx), Math.max(ay, ny)], edges: null };
    }
    if (east || west) {
      const edge = east ? start[0] : start[2];
      const sx = east ? 1 : -1;
      const width = Math.max((u - edge) * sx * w, smallest);
      const half = width / aspect / h / 2;
      const cy = (start[1] + start[3]) / 2;
      const other = edge + sx * width / w;
      return { want: [Math.min(edge, other), cy - half, Math.max(edge, other), cy + half], edges: null };
    }
    const edge = south ? start[1] : start[3];
    const sy = south ? 1 : -1;
    const height = Math.max((v - edge) * sy * h, smallest / aspect);
    const half = height * aspect / w / 2;
    const cx = (start[0] + start[2]) / 2;
    const other = edge + sy * height / h;
    return { want: [cx - half, Math.min(edge, other), cx + half, Math.max(edge, other)], edges: null };
  }

  /* Moves the whole frame, as far as the picture lets it, one direction at a time. */
  function cropShift(from, dx, dy) {
    const along = function (rect, axis, want) {
      const moved = function (amount) {
        return axis === 0
          ? [rect[0] + amount, rect[1], rect[2] + amount, rect[3]]
          : [rect[0], rect[1] + amount, rect[2], rect[3] + amount];
      };
      if (cropValid(moved(want), crop.angle)) return moved(want);
      let low = 0;
      let high = want;
      for (let i = 0; i < 24; i += 1) {
        const mid = (low + high) / 2;
        if (cropValid(moved(mid), crop.angle)) low = mid; else high = mid;
      }
      return moved(low);
    };
    return along(along(from, 0, dx), 1, dy);
  }

  function cropPointer(ev) {
    return { x: Number(ev.clientX) || 0, y: Number(ev.clientY) || 0 };
  }

  function cropBegin(ev) {
    if (!crop.open || !crop.box || (ev.button && ev.button > 0)) return;
    const at = cropPointer(ev);
    const kind = cropHit(at.x, at.y);
    if (kind !== "turn") crop.auto = false;
    const stage = byId("crop-stage");
    if (typeof stage.setPointerCapture === "function" && ev.pointerId !== undefined) {
      try { stage.setPointerCapture(ev.pointerId); } catch (_e) { /* not a real pointer */ }
    }
    const centre = { x: crop.box.left + crop.box.width / 2, y: crop.box.top + crop.box.height / 2 };
    crop.gesture = {
      kind: kind, start: crop.rect.slice(), angle: crop.angle, at: at,
      first: Math.atan2(at.y - centre.y, at.x - centre.x), centre: centre,
    };
    saveRender();  /* F33 */
    if (typeof ev.preventDefault === "function") ev.preventDefault();
  }

  function cropMove(ev) {
    const g = crop.gesture;
    if (!g || !crop.box) return;
    const at = cropPointer(ev);
    const box = crop.box;
    if (g.kind === "turn") {
      let delta = (Math.atan2(at.y - g.centre.y, at.x - g.centre.x) - g.first) * 180 / Math.PI;
      delta = ((delta + 540) % 360) - 180;
      crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Math.round((g.angle + delta) * 10) / 10)) + 0;
      cropAfterChange();
      return;
    }
    if (g.kind === "move") {
      crop.rect = cropShift(g.start, (at.x - g.at.x) / box.width, (at.y - g.at.y) / box.height);
      cropRender();
      return;
    }
    const u = (at.x - box.left) / box.width;
    const v = (at.y - box.top) / box.height;
    const aspect = crop.lock && crop.aspect ? crop.aspect : null;
    const next = cropResized(g.kind, g.start, u, v, aspect);
    if (next.edges) {
      crop.rect = cropEdges(crop.rect, next.want, next.edges, crop.angle);
    } else {
      crop.rect = cropToward(crop.rect, next.want, crop.angle);
    }
    cropRender();
  }

  /* She let go: the gesture is kept and written, or given up. */
  function cropEnd(keep) {
    const g = crop.gesture;
    if (!g) return;
    crop.gesture = null;
    saveRender();  /* F33 */
    if (!keep) {
      crop.rect = g.start;
      crop.angle = g.angle;
      cropRender();
      return;
    }
    cropCommit();
  }

  /* ----- opening and closing ----- */

  function cropInfoUrl(photo) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/photos/" + encodeURIComponent(photo.id) + "/geometry";
  }

  async function cropOpen() {
    if (crop.open || !cropAvailable()) return;
    const photo = currentPhoto();
    const seq = ++crop.seq;
    autosaveFlush();
    loupeClose(false);  /* DETALHE */
    crop.open = true;
    byId("sec-crop").open = true;  /* F37: its controls live in this panel */
    crop.photoId = photo.id;
    crop.ready = false;
    crop.proposal = null;
    crop.gesture = null;
    crop.dirty = false;
    crop.ratioKey = "livre";
    crop.lock = false;
    crop.aspect = null;
    crop.flip = false;
    crop.frameW = 3;
    crop.frameH = 2;
    cropNote("");
    byId("crop-status").textContent = "";
    byId("crop-hint").textContent = CROP_HINT;
    byId("crop-stage").classList.remove("hidden");
    byId("crop-controls").classList.remove("hidden");
    byId("btn-crop-open").setAttribute("aria-pressed", "true");
    byId("btn-crop-open-bar").setAttribute("aria-pressed", "true");
    renderApplyScope();
    byId("step2-bench").classList.add("crop-active");
    cropLoadFrom(cropSavedOf(photo));
    cropLayout();
    cropRender();
    const info = requestServer(cropInfoUrl(photo), "GET").catch(function () { return null; });
    const controls = Object.assign({}, draftControls(), { geometry: CROP_NEUTRAL });
    const image = fetchDraftImageBlob(photo.id, controls).catch(function () { return null; });
    const results = await Promise.all([info, image]);
    if (seq !== crop.seq || !crop.open) return;
    const frame = results[0] && results[0].quadro;
    if (frame && frame.largura > 0 && frame.altura > 0) {
      crop.frameW = Number(frame.largura);
      crop.frameH = Number(frame.altura);
    }
    crop.proposal = results[0] ? results[0].proposta || null : null;
    crop.ready = true;
    cropLoadFrom(cropSavedOf(currentPhoto() || photo));
    cropLayout();
    cropRender();
    if (results[1]) {
      const img = byId("crop-img");
      const previous = crop.url;
      crop.url = URL.createObjectURL(results[1]);
      img.src = crop.url;
      if (previous) URL.revokeObjectURL(previous);
      if (!results[0] && img.naturalWidth && img.naturalHeight) {
        crop.frameW = img.naturalWidth;
        crop.frameH = img.naturalHeight;
        cropLayout();
        cropRender();
      }
    } else {
      byId("crop-status").textContent = CROP_FAIL;
    }
  }

  /* Closes the tool; what she did is already kept. `refresh` shows the cropped photo again. */
  function cropClose(refresh) {
    /* F33: a turn not let go is written before the tool goes */
    const turning = crop.angleMoving;
    crop.angleMoving = false;
    if (!crop.open) return;
    if (turning) cropCommit();
    if (turning) saveRender();
    if (crop.gesture) cropEnd(true);
    crop.open = false;
    crop.seq += 1;
    byId("crop-stage").classList.add("hidden");
    byId("crop-controls").classList.add("hidden");
    byId("btn-crop-open").setAttribute("aria-pressed", "false");
    byId("btn-crop-open-bar").setAttribute("aria-pressed", "false");
    byId("step2-bench").classList.remove("crop-active");
    renderApplyScope();
    if (crop.url) {
      URL.revokeObjectURL(crop.url);
      crop.url = null;
    }
    byId("crop-img").removeAttribute("src");
    const changed = crop.dirty;
    crop.dirty = false;
    crop.photoId = null;
    if (refresh && changed) {
      autosaveIdle().then(function () {
        if (state.currentStep === 2 && !crop.open) refreshViewerImages();
      });
    }
  }

  /* The screen was drawn again: another photo closes the tool, an undo reads the photo again. */
  function cropAfterRender() {
    if (!crop.open) return;
    const photo = currentPhoto();
    if (!photo || photo.id !== crop.photoId || !cropAvailable()) {
      cropClose(false);
      return;
    }
    if (crop.gesture || auto.pending) return;
    const saved = cropSavedOf(photo);
    if (cropSig({ rotate_deg: saved.rotate_deg, crop: saved.crop }) === crop.savedSig) return;
    cropLoadFrom(saved);
    cropRender();
  }

  function cropToggle() {
    if (crop.open) cropClose(true); else cropOpen();
  }

  byId("crop-stage").classList.add("hidden");
  byId("crop-controls").classList.add("hidden");
  byId("btn-crop-open").addEventListener("click", cropToggle);
  byId("btn-crop-open-bar").addEventListener("click", cropToggle);
  byId("btn-crop-done").addEventListener("click", function () { cropClose(true); });
  byId("btn-crop-auto").addEventListener("click", cropAuto);
  byId("btn-crop-reset").addEventListener("click", cropReset);
  byId("btn-crop-flip").addEventListener("click", cropFlip);
  byId("btn-crop-lock").addEventListener("click", cropToggleLock);
  Object.keys(CROP_CHIPS).forEach(function (id) {
    byId("btn-crop-ratio-" + id).addEventListener("click", function () { cropSetRatio(CROP_CHIPS[id]); });
  });
  byId("crop-angle").addEventListener("input", function () { cropSetAngle(byId("crop-angle").value, false); });
  byId("crop-angle").addEventListener("change", function () { cropSetAngle(byId("crop-angle").value, true); });
  byId("crop-angle").addEventListener("dblclick", function () { cropSetAngle(0, true); });
  ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {  /* F33 */
    byId("crop-angle").addEventListener(name, function () {
      if (crop.angleMoving) cropSetAngle(byId("crop-angle").value, true);
    });
  });
  byId("crop-angle-num").addEventListener("change", function () {
    cropSetAngle(byId("crop-angle-num").value, true);
  });
  byId("crop-stage").addEventListener("pointerdown", cropBegin);
  byId("crop-stage").addEventListener("pointermove", cropMove);
  byId("crop-stage").addEventListener("pointerup", function () { cropEnd(true); });
  byId("crop-stage").addEventListener("pointercancel", function () { cropEnd(false); });
  byId("btn-bench-grid").addEventListener("click", function () { cropClose(false); });
  window.addEventListener("resize", function () {
    if (!crop.open) return;
    cropLayout();
    cropRender();
  });

  /* R opens and closes the tool; Enter finishes; Escape gives up the drag in progress. */
  window.addEventListener("keydown", function (ev) {
    if (state.currentStep !== 2) return;
    if (f34Busy()) return;  /* F34 */
    const modal = byId("group-modal");
    if (modal && !modal.classList.contains("hidden")) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tag = (ev.target && ev.target.tagName) ? String(ev.target.tagName).toLowerCase() : "";
    const typing = (tag === "input" && ev.target.type !== "range" && ev.target.type !== "checkbox"
      && ev.target.type !== "radio") || tag === "textarea" || tag === "select";
    if (typing) return;
    const key = String(ev.key || "");
    const stop = function () {
      ev.preventDefault();
      if (typeof ev.stopImmediatePropagation === "function") ev.stopImmediatePropagation();
    };
    if (key.toLowerCase() === "r") {
      if (crop.open && !cropAvailable()) {
        cropClose(false);
        return;
      }
      if (!crop.open && !cropAvailable()) return;
      stop();
      cropToggle();
    } else if (crop.open && key === "Enter") {
      stop();
      cropClose(true);
    } else if (crop.open && key === "Escape") {
      stop();
      if (crop.gesture) cropEnd(false); else cropClose(true);
    }
  }, true);
  /* CROP-UI-END */

  /* F31-BEGIN: "Juntar grupos parecidos". Comparing only reads; the groups change when she
     confirms the preview. Every answer is matched to the question that is still on screen. */
  const REGROUP_POLL_MS = 1000;
  const REGROUP_MAX_POLL_ERRORS = 5;
  const REGROUP_STOPPED = "Parei a comparação. Nada mudou.";
  const REGROUP_CHANGED = "Você mudou a opção. Compare de novo.";
  const REGROUP_GONE = "A comparação foi interrompida. Compare de novo.";
  const REGROUP_RETRY = " Clique em Juntar grupos para tentar de novo. Deixar como está desiste "
    + "de juntar.";
  const REGROUP_NAMED = 4;  /* groups of a union named one by one; more than this, as ranges */
  /* phase: idle, working, ready, failed or stale. seq changes when the question changes. */
  const regroup = {
    sid: null, phase: "idle", status: null, message: "", seq: 0, timer: null, errors: 0,
    tail: Promise.resolve(), applying: false, sent: false, drawn: null, urls: [], queue: [],
    loading: 0, epoch: 0,
  };

  function regroupPath(sid, action) {
    return "/api/sessions/" + encodeURIComponent(sid) + "/regroup" + (action || "");
  }

  function regroupPreview() {
    return regroup.phase === "ready" ? regroup.status.previa : null;
  }

  function regroupUnions() {
    const preview = regroupPreview();
    return preview ? preview.unioes : [];
  }

  /* Start and stop go one after the other: a stop never overtakes the start it stops. */
  function regroupInTurn(job) {
    regroup.tail = regroup.tail.then(job).catch(function () {});
  }

  function regroupCancel(sid) {
    regroupInTurn(function () { return requestServer(regroupPath(sid, "/cancel"), "POST", {}); });
  }

  function regroupForget() {
    ++regroup.seq;
    if (regroup.timer) clearTimeout(regroup.timer);
    regroup.timer = null;
  }

  function regroupSet(phase, message, focusId) {
    regroup.phase = phase;
    regroup.message = message;
    regroupRender();
    if (focusId && f34.win === "regroup") byId(focusId).focus();
  }

  function regroupOpen(opener) {
    if (!state.sessionId) return;
    regroupForget();
    regroup.sid = state.sessionId;
    regroup.status = null;
    byId("chk-regroup-cameras").checked = false;
    regroupSet("idle", "");
    f34Open("regroup", opener);
  }

  /* Leaving the window leaves the comparison too, unless her confirmation is on its way. One
     that failed is given up with it: "Tentar novamente" must never join what she refused. */
  function regroupClosed() {
    const sid = regroup.sid;
    const path = regroupPath(sid, "/apply");
    const waiting = saveUi.failed.some(function (job) { return job.path === path; });
    const held = regroup.phase === "working" || regroup.phase === "ready";
    regroupForget();
    if (held && !(regroup.applying && regroup.sent)) regroupCancel(sid);
    if (waiting) {
      regroupDropFailure(path);
      /* the answer may have been lost after the groups were joined: show what is true */
      saveReload(sid).catch(function (err) { showBanner(err.message); });
    }
    regroup.phase = "idle";
    regroup.status = null;
    regroupClearList();
  }

  /* Her own way out. With the union on its way there is none: it can no longer be left out. */
  function regroupLeave() {
    if (!(regroup.applying && regroup.sent)) f34Close();
  }

  function regroupTake(body) {
    regroup.errors = 0;
    regroup.status = body;
    if (body.estado === "calculando") {
      regroupSet("working", body.texto);
      regroup.timer = setTimeout(regroupPoll, REGROUP_POLL_MS);
    } else if (body.estado === "pronta" && body.previa) {
      regroupSet("ready", body.texto, "btn-regroup-keep");
    } else {
      regroupSet("failed", body.estado === "falhou" ? body.texto : REGROUP_GONE,
        "btn-regroup-compare");
    }
  }

  function regroupStart() {
    if (regroup.applying || regroup.phase === "working") return;
    regroupForget();
    const seq = regroup.seq;
    const path = regroupPath(regroup.sid);
    const body = { cameras: Boolean(byId("chk-regroup-cameras").checked) };
    regroup.status = null;
    regroup.errors = 0;
    regroupSet("working", "Começando a comparação…", "btn-regroup-stop");
    regroupInTurn(async function () {
      if (seq !== regroup.seq) return;
      try {
        let answer;
        try {
          answer = await requestServer(path, "POST", body);
        } catch (err) {
          if (err.status !== 409) throw err;
          /* a comparison left over (the page was reloaded): hers starts with her own box */
          await requestServer(path + "/cancel", "POST", {});
          if (seq !== regroup.seq) return;
          answer = await requestServer(path, "POST", body);
        }
        if (seq === regroup.seq) regroupTake(answer);
      } catch (err) {
        if (seq === regroup.seq) regroupSet("failed", err.message, "btn-regroup-compare");
      }
    });
  }

  async function regroupPoll() {
    regroup.timer = null;
    const seq = regroup.seq;
    try {
      const body = await requestServer(regroupPath(regroup.sid), "GET");
      if (seq === regroup.seq) regroupTake(body);
    } catch (err) {
      if (seq !== regroup.seq) return;
      regroup.errors += 1;
      if (regroup.errors < REGROUP_MAX_POLL_ERRORS) {
        regroup.timer = setTimeout(regroupPoll, REGROUP_POLL_MS);
      } else {
        regroupSet("failed", err.message, "btn-regroup-compare");
      }
    }
  }

  function regroupStop() {
    if (regroup.phase !== "working") return;
    regroupForget();
    regroupCancel(regroup.sid);
    regroupSet("idle", REGROUP_STOPPED, "btn-regroup-compare");
  }

  function regroupOptionChanged() {
    if (regroup.phase !== "ready") return;
    regroupForget();
    regroupCancel(regroup.sid);
    regroup.status = null;
    regroupSet("idle", REGROUP_CHANGED);
  }

  function regroupDropFailure(path) {
    saveUi.failed = saveUi.failed.filter(function (job) { return job.path !== path; });
    saveRender();
    renderAutosaveStatus();
  }

  async function regroupApply() {
    if (regroup.applying || !regroupUnions().length) return;
    const sid = regroup.sid;
    const seq = regroup.seq;
    const plan = regroupPreview().plano;
    const text = regroup.status.texto;
    const path = regroupPath(sid, "/apply");
    const stillAsked = function () { return seq === regroup.seq && f34.win === "regroup"; };
    let focusId = null;
    regroup.applying = true;
    regroup.sent = false;
    regroupSet("ready", "Juntando os grupos…");
    try {
      autosaveFlush();
      await autosaveIdle();
      if (seq !== regroup.seq || sid !== state.sessionId) return;
      regroup.sent = true;
      regroupRender();
      byId("regroup-list").focus();  /* both buttons went grey: the keyboard stays in the window */
      const res = await requestServer(path, "POST", { plano: plan });
      regroupDropFailure(path);
      if (stillAsked()) {
        regroup.phase = "idle";
        f34Close();
      }
      if (sid !== state.sessionId) return;
      ingestSessionState(res.state);
      showBanner(res.texto);
    } catch (err) {
      if (sid !== state.sessionId) return;
      const waiting = saveUi.failed.some(function (job) { return job.path === path; });
      if (err.saved) {  /* written; the ensaio was already read again */
        if (stillAsked()) {
          regroup.phase = "idle";
          f34Close();
        }
        showBanner(err.message);
      } else if (err.status === 409) {
        regroupDropFailure(path);
        if (stillAsked()) {
          regroup.status = null;
          regroupSet("stale", err.message);
          focusId = "btn-regroup-compare";
        } else {
          showBanner(err.message);
        }
        try {
          await saveReload(sid);  /* the groups on screen may be the old ones */
        } catch (_e) {
          /* the words above already ask her to compare again */
        }
      } else if (stillAsked()) {
        regroupSet("ready", err.message + (waiting ? REGROUP_RETRY : ""));
        focusId = "btn-regroup-apply";
      } else {
        showBanner(err.message || text);
      }
    } finally {
      regroup.applying = false;
      regroup.sent = false;
      regroupRender();
      if (focusId && stillAsked()) byId(focusId).focus();  /* now that they are enabled again */
    }
  }

  function regroupClearList() {
    ++regroup.epoch;
    regroup.drawn = null;
    regroup.queue = [];
    regroup.loading = 0;
    regroup.urls.forEach(function (url) { URL.revokeObjectURL(url); });
    regroup.urls = [];
    byId("regroup-list").innerHTML = "";
  }

  /* The same small pictures of the strip, a few at a time. */
  function regroupLoadThumbs() {
    const epoch = regroup.epoch;
    while (regroup.loading < STRIP_THUMB_PARALLEL && regroup.queue.length) {
      const job = regroup.queue.shift();
      regroup.loading += 1;
      fetch(thumbPath(job.id, job.rev, strip.smallThumbs), {
        headers: { "X-Fotolote-Token": authKey }, priority: "low",
      }).then(function (resp) {
        return resp.ok ? resp.blob() : null;
      }).then(function (blob) {
        if (!blob || epoch !== regroup.epoch) return;
        const url = URL.createObjectURL(blob);
        regroup.urls.push(url);
        job.img.src = url;
      }).catch(function () {
        /* the words under the picture still say which one it is */
      }).then(function () {
        if (epoch !== regroup.epoch) return;
        regroup.loading -= 1;
        regroupLoadThumbs();
      });
    }
  }

  function regroupText(tag, className, words) {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = words;
    return el;
  }

  function regroupJoinWords(words) {
    const last = words[words.length - 1];
    return words.length > 1 ? words.slice(0, -1).join(", ") + " e " + last : last;
  }

  /* "Grupo 2 (1 foto) e Grupo 3 (4 fotos)", or "15 grupos (1 a 9, 12 a 16 e 20)". */
  function regroupNames(from) {
    if (from.length <= REGROUP_NAMED) {
      return regroupJoinWords(from.map(function (g) {
        return "Grupo " + g.numero + " (" + countWords(g.fotos, "foto", "fotos") + ")";
      }));
    }
    const runs = [];
    from.map(function (g) { return g.numero; }).sort(function (a, b) { return a - b; })
      .forEach(function (n) {
        const run = runs[runs.length - 1];
        if (run && run[1] === n - 1) run[1] = n;
        else runs.push([n, n]);
      });
    const words = [];
    runs.forEach(function (run) {
      if (run[1] - run[0] > 1) words.push(run[0] + " a " + run[1]);
      else for (let n = run[0]; n <= run[1]; n += 1) words.push(String(n));
    });
    return from.length + " grupos (" + regroupJoinWords(words) + ")";
  }

  function regroupLine(union) {
    const line = document.createElement("li");
    line.className = "regroup-union";
    const names = regroupNames(union.de);
    line.appendChild(regroupText("strong", "regroup-from",
      names + " viram um grupo de " + countWords(union.fotos, "foto", "fotos")));
    line.appendChild(regroupText("span", "regroup-why", union.motivo));
    if (union.cameras.length > 1) {
      line.appendChild(regroupText("span", "regroup-why",
        "Câmeras: " + union.cameras.join(" e ")));
    }
    const row = document.createElement("div");
    row.className = "regroup-thumbs";
    const map = photosMap();
    [[union.tipica, "Típica"], [union.escura, "Mais escura"], [union.clara, "Mais clara"]]
      .forEach(function (pick) {
        const id = pick[0];
        if (!id) return;
        const figure = document.createElement("figure");
        const img = document.createElement("img");
        img.setAttribute("alt", pick[1] + (map[id] ? ": " + map[id].filename : ""));
        figure.appendChild(img);
        figure.appendChild(regroupText("figcaption", "", pick[1]));
        row.appendChild(figure);
        regroup.queue.push({ img: img, id: id, rev: map[id] && map[id].recipe_revision_id });
      });
    line.appendChild(row);
    return line;
  }

  function regroupRender() {
    const preview = regroupPreview();
    const unions = regroupUnions();
    const working = regroup.phase === "working";
    const show = function (id, on) { byId(id).classList.toggle("hidden", !on); };
    saveSetText(byId("regroup-status"), regroup.message);
    show("regroup-bar", working);
    if (working) {
      const total = regroup.status ? Number(regroup.status.total) || 0 : 0;
      const pct = total
        ? Math.min(100, Math.round(Number(regroup.status.feitas) * 100 / total)) : 0;
      byId("regroup-bar").setAttribute("aria-valuenow", String(pct));
      byId("regroup-bar-fill").style.width = pct + "%";
    }
    const alone = Boolean(preview) && preview.sozinhas_antes !== preview.sozinhas_depois;
    byId("regroup-alone").textContent = alone
      ? "Fotos sozinhas em um grupo: hoje " + formatCount(preview.sozinhas_antes) + ", depois "
        + formatCount(preview.sozinhas_depois) + "." : "";
    show("regroup-alone", alone);
    show("regroup-list", unions.length > 0);
    if (!unions.length) {
      if (regroup.drawn !== null) regroupClearList();
    } else if (regroup.drawn !== preview.plano) {
      regroupClearList();
      regroup.drawn = preview.plano;
      unions.forEach(function (union) {
        byId("regroup-list").appendChild(regroupLine(union));
      });
      regroupLoadThumbs();
    }
    show("btn-regroup-stop", working);
    show("btn-regroup-compare", !working && regroup.phase !== "ready");
    byId("btn-regroup-compare").textContent =
      regroup.phase === "stale" ? "Comparar de novo" : "Comparar grupos";
    byId("btn-regroup-compare").disabled = regroup.applying;
    show("btn-regroup-apply", unions.length > 0);
    byId("btn-regroup-apply").disabled = regroup.applying;
    byId("btn-regroup-keep").disabled = regroup.applying && regroup.sent;
    byId("btn-regroup-keep").textContent = unions.length ? "Deixar como está" : "Fechar";
    byId("chk-regroup-cameras").disabled = working || regroup.applying;
  }

  /* The filtered group may be gone (joined, or brought back by Desfazer): the grid goes to the
     group that now holds its first photo, or to all of them. */
  function regroupFollowFilter() {
    const before = ov.heirs;
    ov.heirs = new Map(state.data.groups.map(function (g) { return [g.id, g.member_ids[0]]; }));
    if (!ov.group || ov.heirs.has(ov.group) || !before || !before.has(ov.group)) return;
    const photo = before.get(ov.group);
    const heir = state.data.groups.find(function (g) { return g.member_ids.indexOf(photo) >= 0; });
    ov.group = heir ? heir.id : null;
    ov.items = [];
    ov.total = 0;
    ov.loaded = false;
    byId("ov-grid").scrollTop = 0;
  }

  ["btn-regroup-left", "btn-regroup-grid"].forEach(function (id) {
    byId(id).addEventListener("click", function () { regroupOpen(id); });
  });
  byId("btn-regroup-compare").addEventListener("click", regroupStart);
  byId("btn-regroup-stop").addEventListener("click", regroupStop);
  byId("btn-regroup-apply").addEventListener("click", function () { regroupApply(); });
  byId("btn-regroup-keep").addEventListener("click", regroupLeave);
  byId("chk-regroup-cameras").addEventListener("change", regroupOptionChanged);
  /* F31-END */

  byId("btn-split-group").addEventListener("click", async function () {
    const grp = currentGroup();
    if (!grp || !state.selectedPhotoId) {
      return;
    }
    try {
      const updated = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId) + "/groups/split",
        "POST",
        { group_id: grp.id, at_source_id: state.selectedPhotoId }
      );
      ingestSessionState(updated);
      showBanner("Grupo dividido a partir desta foto.");
    } catch (err) {
      showBanner(err.message);
    }
  });

  function toggleBeforeAfter() {
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable) {
      return;
    }
    loupeClose(false);  /* DETALHE: the comparison is behind it */
    if (state.currentStep === 2 && state.sideBySide) {
      state.sideBySide = false;
      byId("chk-side-by-side").checked = false;
      state.showBeforeOnly = true;
    } else {
      state.showBeforeOnly = !state.showBeforeOnly;
    }
    updateCompareLayout();
    if (state.currentStep === 3) {
      refreshViewerImages();
    }
  }

  /* The photo fills its pane: the page needs its shape to do that without distorting it. */
  ["img-before", "img-after", "img-review"].forEach(function (id) {
    const img = byId(id);
    img.addEventListener("load", function () {
      if (img.naturalWidth && img.naturalHeight && typeof img.style.setProperty === "function") {
        img.style.setProperty("--photo-ratio", String(img.naturalWidth / img.naturalHeight));
      }
    });
  });

  byId("btn-toggle-compare").addEventListener("click", toggleBeforeAfter);

  byId("chk-side-by-side").addEventListener("change", function (ev) {
    state.sideBySide = ev.target.checked;
    updateCompareLayout();
  });

  /* VIEWER-ZOOM-BEGIN: one view for every photo viewport. Both sides of Before and After share
     the zoom and the centre, so what she sees on one side is the same place on the other.
     Without turn or crop the zoom is relative to each photo fitted to its pane and the centre is
     a point of the photo (a fraction of its width and height). With a turn or a crop the two
     sides are two different frames of one scene: the scene is measured in units where the
     original is A wide and 1 high, the zoom is relative to the adjusted photo fitted to its
     pane, and one scene unit is the same number of screen pixels on both sides. The centre is
     then a point of the ORIGINAL, mapped to the adjusted photo through the angle and the crop.
     The script places each photo; nothing is scaled by the style sheet. */
  const VIEWER_MIN = 100;
  const VIEWER_MAX = 500;
  const VIEWER_MIN_ACTUAL = 150;
  const VIEWER_CLICK_SLOP = 4;
  const VIEWER_DETAIL_PX = 2400; /* long side of the enlarged picture the server makes */
  const VIEWER_PANES = {
    before: { box: "geo-wrap", img: "img-before" },
    after: { box: "img-after", img: "img-after" },
    review: { box: "img-review", img: "img-review" },
  };
  const viewer = {
    cx: 0.5, cy: 0.5, photoId: null, rects: {}, drag: null, actualPending: false,
    detail: { epoch: 0, ctrl: null, have: {}, failed: {}, loading: {}, slot: {} },
  };
  const viewerPorts = Array.prototype.slice.call(document.querySelectorAll(".pan-viewport"));

  function viewerPort(pane) {
    return viewerPorts.find(function (vp) { return vp.getAttribute("data-pane") === pane; }) || null;
  }

  /* Pane size and the size the photo has when it fits it; null while the pane is not shown. */
  function viewerGeometry(pane) {
    const port = viewerPort(pane);
    if (!port) return null;
    const img = byId(VIEWER_PANES[pane].img);
    const vw = Number(port.clientWidth) || 0;
    const vh = Number(port.clientHeight) || 0;
    const nw = Number(img.naturalWidth) || 0;
    const nh = Number(img.naturalHeight) || 0;
    if (!(vw > 0 && vh > 0 && nw > 0 && nh > 0)) return null;
    const fit = Math.min(vw / nw, vh / nh);
    return { port: port, vw: vw, vh: vh, nw: nw, nh: nh, fw: nw * fit, fh: nh * fit };
  }

  /* Does this pane show the photo with its turn and crop (the original is shown as it is)? */
  function viewerAdjusted(pane) {
    return pane === "after" || (pane === "review" && !state.showBeforeOnly);
  }

  /* The scene of the open photo, or null when the two sides need no mapping: the frame of the
     original (A x 1 units, from the shape of the original picture) and the rectangle the
     adjusted photo shows (the same [left, top, right, bottom] as the server uses). */
  function viewerScene() {
    const photo = currentPhoto();
    const geo = photo && photo.geometria;
    if (!geo) return null;
    const img = byId("img-before");
    const bw = Number(img.naturalWidth) || 0;
    const bh = Number(img.naturalHeight) || 0;
    if (!(bw > 0 && bh > 0)) return null;
    const A = bw / bh;
    const deg = Number(geo.rotate_deg) || 0;
    let crop = Array.isArray(geo.crop) && geo.crop.length === 4 ? geo.crop.map(Number) : null;
    if (crop && !crop.every(Number.isFinite)) return null;
    if (!crop) {
      if (!deg) return null;
      /* no crop: the largest straight rectangle of the frame's own shape inside the turn */
      const rad = Math.abs(deg) * Math.PI / 180;
      const c = Math.cos(rad);
      const s = Math.sin(rad);
      const k = Math.max(0.01, Math.min(A / (A * c + s), 1 / (A * s + c), 1));
      crop = [0.5 - k / 2, 0.5 - k / 2, 0.5 + k / 2, 0.5 + k / 2];
    }
    if (!(crop[2] > crop[0] && crop[3] > crop[1])) return null;
    return {
      A: A, rad: deg * Math.PI / 180, crop: crop,
      wU: (crop[2] - crop[0]) * A, hU: crop[3] - crop[1],
    };
  }

  /* Scene centre (fractions of the original) -> fractions of the picture of one pane. */
  function viewerToPane(pane, sc, x, y) {
    if (!sc || !viewerAdjusted(pane)) return { x: x, y: y };
    const c = Math.cos(sc.rad);
    const s = Math.sin(sc.rad);
    const dx = x * sc.A - sc.A / 2;
    const dy = y - 0.5;
    const px = sc.A / 2 + c * dx - s * dy;
    const py = 0.5 + s * dx + c * dy;
    return {
      x: (px / sc.A - sc.crop[0]) / (sc.crop[2] - sc.crop[0]),
      y: (py - sc.crop[1]) / (sc.crop[3] - sc.crop[1]),
    };
  }

  /* Fractions of the picture of one pane -> scene centre (fractions of the original). */
  function viewerFromPane(pane, sc, fx, fy) {
    if (!sc || !viewerAdjusted(pane)) return { x: fx, y: fy };
    const c = Math.cos(sc.rad);
    const s = Math.sin(sc.rad);
    const px = (sc.crop[0] + fx * (sc.crop[2] - sc.crop[0])) * sc.A;
    const py = sc.crop[1] + fy * (sc.crop[3] - sc.crop[1]);
    const dx = px - sc.A / 2;
    const dy = py - 0.5;
    return { x: (sc.A / 2 + c * dx + s * dy) / sc.A, y: 0.5 - s * dx + c * dy };
  }

  function viewerCentreOf(pane, sc) {
    return viewerToPane(pane, sc, viewer.cx, viewer.cy);
  }

  function viewerSetCentre(pane, sc, fx, fy) {
    const at = viewerFromPane(pane, sc, fx, fy);
    viewer.cx = at.x;
    viewer.cy = at.y;
  }

  /* Size of the photo of one pane at a zoom (percent of the adjusted photo fitted). */
  function viewerSize(pane, g, sc, zoom) {
    const k = zoom / 100;
    if (!sc) return { w: g.fw * k, h: g.fh * k };
    const dims = viewerAdjusted(pane) ? { w: sc.wU, h: sc.hU } : { w: sc.A, h: 1 };
    const own = Math.min(g.vw / dims.w, g.vh / dims.h);
    const ref = Math.min(g.vw / sc.wU, g.vh / sc.hU);
    const unit = k <= 1 ? own : Math.max(own, k * ref);
    return { w: dims.w * unit, h: dims.h * unit };
  }

  function viewerAxis(view, size, centre) {
    if (size <= view) return (view - size) / 2;
    return Math.min(0, Math.max(view - size, view / 2 - centre * size));
  }

  function viewerPlace(pane, g, sc) {
    const size = viewerSize(pane, g, sc, state.zoom);
    const at = viewerCentreOf(pane, sc);
    return {
      w: size.w, h: size.h,
      left: viewerAxis(g.vw, size.w, at.x), top: viewerAxis(g.vh, size.h, at.y),
    };
  }

  function viewerLayout() {
    const sc = viewerScene();
    Object.keys(VIEWER_PANES).forEach(function (pane) {
      const g = viewerGeometry(pane);
      if (!g) {
        viewer.rects[pane] = null;
        return;
      }
      const r = viewerPlace(pane, g, sc);
      viewer.rects[pane] = r;
      const box = byId(VIEWER_PANES[pane].box);
      box.classList.add("viewer-box");
      box.style.width = r.w.toFixed(2) + "px";
      box.style.height = r.h.toFixed(2) + "px";
      box.style.left = r.left.toFixed(2) + "px";
      box.style.top = r.top.toFixed(2) + "px";
      g.port.classList.toggle("zoomed", state.zoom > VIEWER_MIN);
    });
    /* Relative to the whole photo (the "100%" button is the real size: another thing). */
    byId("zoom-value").textContent = state.zoom <= VIEWER_MIN
      ? "Inteira" : "×" + (state.zoom / 100).toFixed(1).replace(".", ",");
    byId("zoom-range").value = String(Math.round(state.zoom));
    viewerDetailCheck();
  }

  /* The rectangle a photo is drawn in, inside its viewport: for the tools laid over it. */
  function viewerImageRect(pane) {
    const r = viewer.rects[pane];
    return r ? { left: r.left, top: r.top, width: r.w, height: r.h } : null;
  }

  /* Shows the whole photo, on both sides. */
  function viewerFitToScreen() {
    state.zoom = VIEWER_MIN;
    viewer.actualPending = false;
    viewer.cx = 0.5;
    viewer.cy = 0.5;
    viewerLayout();
  }

  function viewerPhotoChanged(photoId) {
    if (photoId === viewer.photoId) return;
    viewer.photoId = photoId;
    state.zoom = VIEWER_MIN;
    viewer.actualPending = false;
    viewer.cx = 0.5;
    viewer.cy = 0.5;
  }

  function viewerFirstPane() {
    return ["after", "review", "before"].find(function (name) {
      return Boolean(viewerGeometry(name));
    }) || null;
  }

  /* The zoom that shows one point of the enlarged (detail) picture for each point of the
     screen. While the detail has not come, its size is what the server will make. */
  function viewerActualZoom() {
    const pane = viewerFirstPane();
    const g = pane ? viewerGeometry(pane) : null;
    if (!g) return VIEWER_MIN_ACTUAL;
    const dpr = Number(window.devicePixelRatio) || 1;
    const have = Boolean(viewer.detail.have[pane]);
    const sc = viewerScene();
    let zoom;
    if (!sc) {
      const nw = have ? g.nw : g.nw * VIEWER_DETAIL_PX / Math.max(g.nw, g.nh);
      zoom = (nw / dpr / g.fw) * 100;
    } else {
      const unitsWide = viewerAdjusted(pane) ? sc.wU : sc.A;
      const perUnit = have ? g.nw / unitsWide : VIEWER_DETAIL_PX / Math.max(sc.A, 1);
      const ref = Math.min(g.vw / sc.wU, g.vh / sc.hU);
      zoom = (perUnit / dpr / ref) * 100;
    }
    return Math.min(VIEWER_MAX, Math.max(VIEWER_MIN_ACTUAL, zoom));
  }

  function viewerClampZoom(value) {
    const z = Math.min(VIEWER_MAX, Math.max(VIEWER_MIN, Number(value) || VIEWER_MIN));
    return z < VIEWER_MIN + 0.5 ? VIEWER_MIN : z;
  }

  /* The photo point under a screen position of one pane, as a fraction of its picture. */
  function viewerPointAt(pane, clientX, clientY) {
    const g = viewerGeometry(pane);
    const r = viewer.rects[pane];
    if (!g || !r) return null;
    const box = g.port.getBoundingClientRect();
    const sx = clientX - box.left;
    const sy = clientY - box.top;
    return {
      sx: sx,
      sy: sy,
      px: Math.min(1, Math.max(0, (sx - r.left) / r.w)),
      py: Math.min(1, Math.max(0, (sy - r.top) / r.h)),
      g: g,
    };
  }

  /* Zooms keeping the point under the pointer where it is (the centre when it is not known). */
  function viewerZoomAt(pane, clientX, clientY, value) {
    const at = viewerPointAt(pane, clientX, clientY);
    state.zoom = viewerClampZoom(value);
    viewer.actualPending = false;
    if (state.zoom <= VIEWER_MIN) {
      viewer.cx = 0.5;
      viewer.cy = 0.5;
    } else if (at) {
      const sc = viewerScene();
      const size = viewerSize(pane, at.g, sc, state.zoom);
      viewerSetCentre(
        pane, sc,
        (at.g.vw / 2 - at.sx) / size.w + at.px, (at.g.vh / 2 - at.sy) / size.h + at.py,
      );
      viewerClampPrimary();
    }
    viewerLayout();
  }

  /* A click on the photo: whole photo <-> actual size, centred on the clicked point. */
  function viewerToggleAt(pane, clientX, clientY) {
    if (state.zoom > VIEWER_MIN) {
      viewerFitToScreen();
      return;
    }
    const at = viewerPointAt(pane, clientX, clientY);
    state.zoom = viewerClampZoom(viewerActualZoom());
    viewer.actualPending = true;
    viewerSetCentre(pane, viewerScene(), at ? at.px : 0.5, at ? at.py : 0.5);
    viewerClampPrimary();
    viewerLayout();
  }

  /* Keeps the centre inside what the pane can show: no bar opens inside a zoomed photo. */
  function viewerClampCentre(pane) {
    const g = viewerGeometry(pane);
    if (!g) return;
    const sc = viewerScene();
    const size = viewerSize(pane, g, sc, state.zoom);
    const at = viewerCentreOf(pane, sc);
    const fx = size.w <= g.vw
      ? 0.5 : Math.min(1 - g.vw / (2 * size.w), Math.max(g.vw / (2 * size.w), at.x));
    const fy = size.h <= g.vh
      ? 0.5 : Math.min(1 - g.vh / (2 * size.h), Math.max(g.vh / (2 * size.h), at.y));
    viewerSetCentre(pane, sc, fx, fy);
  }

  /* The centre is kept where the main pane (the adjusted photo) can show it. */
  function viewerClampPrimary() {
    const pane = viewerFirstPane();
    if (pane) viewerClampCentre(pane);
  }

  function viewerEndDrag(port) {
    viewer.drag = null;
    port.classList.remove("dragging");
  }

  /* ---- the enlarged (detail) picture: asked only when she zooms in ---- */
  function viewerDetailNote() {
    const busy = Object.keys(viewer.detail.loading).length > 0;
    byId("viewer-detail-note").classList.toggle("hidden", !busy);
  }

  /* Stops what is on its way (back to Fit, a new photo); what has come stays. */
  function viewerDetailCancel() {
    const d = viewer.detail;
    d.epoch += 1;
    if (d.ctrl) d.ctrl.abort();
    d.ctrl = null;
    d.loading = {};
    viewerDetailNote();
  }

  /* A new set of pictures is on show: whatever was known about the detail is void. */
  function viewerDetailReset() {
    viewerDetailCancel();
    viewer.detail.have = {};
    viewer.detail.failed = {};
    viewer.actualPending = false;
  }

  /* A screen picture just took the place of this pane's picture: its detail is gone. */
  function viewerDetailDrop(pane) {
    const d = viewer.detail;
    delete d.have[pane];
    delete d.failed[pane];
    d.slot[pane] = (d.slot[pane] || 0) + 1;
  }

  function viewerPaneShown(pane) {
    if (pane === "review") return true;
    return !byId(pane === "before" ? "pane-before" : "pane-after").classList.contains("hidden");
  }

  function viewerDetailVariant(pane) {
    if (pane === "review") return state.showBeforeOnly ? "before" : "after";
    return pane;
  }

  async function viewerDetailLoad(pane, photo) {
    const d = viewer.detail;
    const token = d.epoch;
    const slotToken = d.slot[pane] || 0;
    const variant = viewerDetailVariant(pane);
    if (!d.ctrl && typeof AbortController === "function") d.ctrl = new AbortController();
    d.loading[pane] = true;
    viewerDetailNote();
    let arrived = false;
    try {
      const blob = await fetchImageBlob(
        photo.id, variant, photo.recipe_revision_id, d.ctrl ? d.ctrl.signal : undefined, "detalhe",
      );
      if (!blob) throw new Error("detail unavailable");
      if (token !== d.epoch || slotToken !== (d.slot[pane] || 0)) return;
      const el = byId(VIEWER_PANES[pane].img);
      setSlotImage(pane, el, blob);
      await el.decode();
      if (token !== d.epoch || slotToken !== (d.slot[pane] || 0)) return;
      d.have[pane] = variant;
      arrived = true;
    } catch (_e) {
      /* the screen picture stays and is not asked for again until another photo is opened */
      if (token === d.epoch) d.failed[pane] = true;
    } finally {
      if (token === d.epoch) {
        delete d.loading[pane];
        viewerDetailNote();
      }
    }
    if (token !== d.epoch) return;
    if (arrived && viewer.actualPending && state.zoom > VIEWER_MIN) {
      state.zoom = viewerClampZoom(viewerActualZoom());
      viewerClampPrimary();
    }
    if (!Object.keys(d.loading).length) viewer.actualPending = false;
    viewerLayout();
  }

  /* Called after every layout: asks for the detail of the sides on show when she is zoomed
     in (at most one request per side, so two at once), and drops it when she is back to Fit. */
  function viewerDetailCheck() {
    const d = viewer.detail;
    if (state.zoom <= VIEWER_MIN) {
      if (Object.keys(d.loading).length) viewerDetailCancel();
      return;
    }
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable || !state.sessionId || stacksMode()) return;
    if (photo.id !== viewer.photoId || (state.currentStep !== 2 && state.currentStep !== 3)) return;
    Object.keys(VIEWER_PANES).forEach(function (pane) {
      if (d.loading[pane] || d.failed[pane] || d.have[pane] === viewerDetailVariant(pane)) return;
      if (!viewerPaneShown(pane)) return;  /* the single view shows one side: ask for that one */
      if (!byId(VIEWER_PANES[pane].img).src || !viewerGeometry(pane)) return;
      /* the adjusted picture of a draft is not what the server holds: wait for it to settle */
      if (viewerAdjusted(pane) && (draftDebounceTimer || draftLoading > 0)) return;
      viewerDetailLoad(pane, photo);
    });
  }

  byId("zoom-range").addEventListener("input", function (ev) {
    state.zoom = viewerClampZoom(parseInt(ev.target.value, 10));
    viewer.actualPending = false;
    if (state.zoom <= VIEWER_MIN) {
      viewer.cx = 0.5;
      viewer.cy = 0.5;
    }
    viewerClampPrimary();
    viewerLayout();
  });
  byId("btn-zoom-reset").addEventListener("click", viewerFitToScreen);
  byId("btn-zoom-actual").addEventListener("click", function () {
    state.zoom = viewerClampZoom(viewerActualZoom());
    viewer.actualPending = true;
    viewerClampPrimary();
    viewerLayout();
  });

  Object.keys(VIEWER_PANES).forEach(function (pane) {
    byId(VIEWER_PANES[pane].img).addEventListener("load", viewerLayout);
  });
  window.addEventListener("resize", viewerLayout);
  if (typeof ResizeObserver === "function") {
    const watcher = new ResizeObserver(viewerLayout);
    viewerPorts.forEach(function (vp) { watcher.observe(vp); });
  }

  viewerPorts.forEach(function (vp) {
    const pane = vp.getAttribute("data-pane");
    /* Only Ctrl or Cmd with the wheel zooms (a pinch on a touchpad arrives the same way). */
    vp.addEventListener("wheel", function (ev) {
      if (!(ev.ctrlKey || ev.metaKey)) return;
      ev.preventDefault();
      const factor = Math.exp(-(Number(ev.deltaY) || 0) * 0.0025);
      viewerZoomAt(pane, ev.clientX, ev.clientY, state.zoom * factor);
    }, { passive: false });

    vp.addEventListener("pointerdown", function (ev) {
      if (ev.button) return;
      const at = viewerCentreOf(pane, viewerScene());
      viewer.drag = {
        pane: pane, x: ev.clientX, y: ev.clientY, fx: at.x, fy: at.y, moved: false,
      };
      if (typeof vp.setPointerCapture === "function") {
        try { vp.setPointerCapture(ev.pointerId); } catch (_e) { /* the pointer already left */ }
      }
    });

    vp.addEventListener("pointermove", function (ev) {
      const d = viewer.drag;
      if (!d) return;
      const dx = ev.clientX - d.x;
      const dy = ev.clientY - d.y;
      if (!d.moved && Math.hypot(dx, dy) <= VIEWER_CLICK_SLOP) return;
      d.moved = true;
      if (state.zoom <= VIEWER_MIN) return;
      const g = viewerGeometry(d.pane);
      if (!g) return;
      const sc = viewerScene();
      const size = viewerSize(d.pane, g, sc, state.zoom);
      vp.classList.add("dragging");
      viewerSetCentre(d.pane, sc, d.fx - dx / size.w, d.fy - dy / size.h);
      viewerClampCentre(d.pane);
      viewerLayout();
    });

    vp.addEventListener("pointerup", function (ev) {
      const d = viewer.drag;
      viewerEndDrag(vp);
      if (d && !d.moved) viewerToggleAt(pane, ev.clientX, ev.clientY);
    });

    vp.addEventListener("pointercancel", function () { viewerEndDrag(vp); });
  });
  /* VIEWER-ZOOM-END */

  /* DETALHE-BEGIN (F30): manual noise reduction and sharpening, "Levar também" and the view of a
     piece of the photo at its real size. A family (sharpen, luma, color) is either null
     (automatic) or complete: the server does not keep what a family in a request leaves out. */
  const DETAIL_DEFAULTS = {
    sharpen: { amount: 0.3, radius: 1, detail: 0.25, mask: 0 },
    luma: { amount: 0.3, detail: 0.5, contrast: 0 },
    color: { amount: 0.3, detail: 0.5, smooth: 0.5 },
  };
  const DETAIL_NAMES = { sharpen: "Nitidez", luma: "Granulado", color: "Pontos de cor" };
  const DETAIL_FAMILIES = Object.keys(DETAIL_DEFAULTS);
  const DETAIL_ALL = "detail_zerar";
  const DETAIL_ALL_KEYS = DETAIL_FAMILIES.map(function (family) {
    return "detail_" + family + "_auto";
  });
  /* What is on its way to the program, photo by photo: a photo opened again shows it. */
  const detailUnsaved = new Map();
  let detailPhotoId = null;
  state.detail = { sharpen: null, luma: null, color: null };

  /* The families one autosave name stands for ("detail_luma_contrast"), or null. */
  function detailFamilies(name) {
    if (name === "detail") return DETAIL_FAMILIES;
    const found = /^detail_(sharpen|luma|color)_/.exec(name);
    return found ? [found[1]] : null;
  }

  function detailCopy(value) {
    return value ? Object.assign({}, value) : null;
  }

  /* Two sets of controls, the later winning; the detail block is joined family by family. */
  function autosaveMerge(first, later) {
    const out = Object.assign({}, first || {}, later || {});
    const a = first && first.detail;
    const b = later && later.detail;
    if (a || b) out.detail = Object.assign({}, a || {}, b || {});
    return out;
  }

  /* The names of what a kept save holds, for reading it again from the screen. */
  function autosaveNames(controls) {
    const names = [];
    Object.keys(controls || {}).forEach(function (key) {
      if (key !== "detail") names.push(key);
      else {
        Object.keys(controls.detail).forEach(function (family) {
          names.push("detail_" + family + "_auto");
        });
      }
    });
    return names;
  }

  /* What the screen shows now for these names, in the shape the program takes. */
  function autosaveScreen(names) {
    const all = readSliders();
    const out = {};
    names.forEach(function (name) {
      const families = detailFamilies(name);
      if (!families) {
        out[name] = all[name];
        return;
      }
      out.detail = out.detail || {};
      families.forEach(function (family) {
        out.detail[family] = detailCopy(state.detail[family]);
      });
    });
    return out;
  }

  function autosaveCount(controls) {
    return autosaveNames(controls).length;
  }

  function detailSame(a, b) {
    if (!a || !b) return !a && !b;
    return Object.keys(a).every(function (key) {
      return Math.abs(a[key] - Number(b[key])) < 0.0005;
    });
  }

  function detailSaved(name, photo) {
    const saved = (photo.controls || {}).detail || {};
    return detailFamilies(name).every(function (family) {
      return detailSame(state.detail[family], saved[family]);
    });
  }

  function detailKeep(photoId, controls) {
    if (!controls.detail) return;
    detailUnsaved.set(photoId, Object.assign({}, detailUnsaved.get(photoId), controls.detail));
  }

  /* Nothing else of this photo waits to be saved: its unsaved copy is no longer needed. */
  function detailSettle(photoId) {
    const waiting = auto.waiting.some(function (job) {
      return job.epoch === auto.epoch && job.photoId === photoId;
    });
    if (!waiting) detailUnsaved.delete(photoId);
  }

  /* The panel shows the families of this photo, with what is not saved yet on top. */
  function detailPopulate(photo) {
    const saved = (photo.controls || {}).detail || {};
    const later = Object.assign(
      {}, (auto.failed.get(photo.id) || {}).detail, detailUnsaved.get(photo.id)
    );
    DETAIL_FAMILIES.forEach(function (family) {
      const value = Object.prototype.hasOwnProperty.call(later, family)
        ? later[family] : saved[family];
      state.detail[family] = detailCopy(value);
    });
    detailPhotoId = photo.id;
    detailRender();
  }

  /* A percentage on screen, 0 to 1 in the recipe; the radius is in points on both. */
  function detailShown(param, value) {
    return param === "radius" ? value : Math.round(value * 100);
  }

  function detailRender() {
    const photo = currentPhoto();
    const off = !photo || !photo.readable;
    DETAIL_FAMILIES.forEach(function (family) {
      const value = state.detail[family];
      byId("det-" + family + "-state").textContent = value
        ? "Manual · " + Math.round(value.amount * 100) : "Automático";
      byId("det-" + family + "-auto").classList.toggle("hidden", !value);
      Object.keys(DETAIL_DEFAULTS[family]).forEach(function (param) {
        const input = byId("det-" + family + "-" + param);
        const number = (value || DETAIL_DEFAULTS[family])[param];
        const shown = detailShown(param, number);
        const words = !value ? "Automático"
          : param === "radius" ? Number(shown).toFixed(1).replace(".", ",") + " px" : String(shown);
        input.value = String(shown);
        input.disabled = off;
        input.classList.toggle("det-automatic", !value);
        input.setAttribute("aria-valuetext", words);
        if (param !== "amount") byId("det-" + family + "-" + param + "-out").textContent = words;
      });
    });
    byId("btn-detail-view").disabled = off;
    byId("btn-detail-reset").disabled = off;
    detailTakeRender();
  }

  /* ---- "Levar também": nothing of Detalhe goes to other photos unless marked ---- */
  function detailTaken() {
    return DETAIL_FAMILIES.filter(function (family) {
      return Boolean(byId("det-take-" + family).checked);
    });
  }

  /* Adds the marked families to a request (null is automatic); unmarked: not a single field. */
  function detailAdd(controls, block) {
    const taken = detailTaken();
    if (!taken.length) return controls;
    controls.detail = {};
    taken.forEach(function (family) {
      controls.detail[family] = detailCopy((block || {})[family]);
    });
    return controls;
  }

  /* A selection without controls means "the saved light of the source": said in full when
     something of Detalhe goes along. */
  function detailForSelection(body, source) {
    if (!detailTaken().length) return;
    const saved = source.controls || {};
    const light = {};
    Object.keys(readSliders()).forEach(function (key) {
      light[key] = key === "bw" ? Boolean(saved.bw) : Number(saved[key] || 0);
    });
    body.controls = detailAdd(light, saved.detail);
  }

  function detailTakeWords(before, block) {
    const from = block === undefined ? state.detail : block || {};
    const said = detailTaken().map(function (family) {
      return DETAIL_NAMES[family] + (from[family] ? "" : " (volta ao automático)");
    });
    return said.length ? before + "Do Detalhe, vai junto: " + said.join(", ") + "." : "";
  }

  /* The older "Nitidez" and "Redução de ruído" lines of "Aplicar a todas" feed the automatic
     families only: they leave when every family they reach is manual or already goes along. */
  const LEGACY_FAMILIES = { sharpen: ["sharpen"], denoise: ["luma", "color"] };
  const allLegacy = {};

  function detailCovers(field) {
    const families = LEGACY_FAMILIES[field];
    return Boolean(families) && families.every(function (family) {
      return Boolean(state.detail[family]) || Boolean(byId("det-take-" + family).checked);
    });
  }

  function detailAllLines() {
    Object.keys(allLegacy).forEach(function (field) {
      allLegacy[field].classList.toggle("hidden", detailCovers(field));
    });
  }

  function detailTakeRender() {
    detailAllLines();
    const automatic = detailTaken().filter(function (family) { return !state.detail[family]; });
    const names = automatic.map(function (family) { return DETAIL_NAMES[family]; });
    byId("det-take-note").textContent = !detailTaken().length ? ""
      : names.length
        ? names.join(" e ") + (names.length > 1 ? " estão" : " está") + " em Automático: nas "
          + "outras fotos isso também volta ao automático."
        : "Vale ao aplicar ao grupo, à seleção ou a todas.";
  }

  function detailNewSession() {
    DETAIL_FAMILIES.forEach(function (family) { byId("det-take-" + family).checked = false; });
    detailUnsaved.clear();
    detailPhotoId = null;
    loupeClose(false);
  }

  /* ---- the controls ---- */
  DETAIL_FAMILIES.forEach(function (family) {
    Object.keys(DETAIL_DEFAULTS[family]).forEach(function (param) {
      const input = byId("det-" + family + "-" + param);
      const key = "detail_" + family + "_" + param;
      input.addEventListener("input", function () {
        const photo = currentPhoto();
        if (!photo || !photo.readable) return;
        const number = Number(input.value) || 0;
        const value = detailCopy(state.detail[family] || DETAIL_DEFAULTS[family]);
        value[param] = param === "radius" ? number : number / 100;
        state.detail[family] = value;
        detailRender();
        autosaveTouch(key);
        loupeOpen(false);
        loupeSync();
      });
      input.addEventListener("change", function () { autosaveCommit(key); });
      ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {
        input.addEventListener(name, function () { autosaveRelease(key); });
      });
    });
    byId("det-" + family + "-auto").addEventListener("click", function () {
      state.detail[family] = null;
      detailRender();
      byId("det-" + family + "-amount").focus();  /* this button is gone now */
      autosaveCommit("detail_" + family + "_auto");
      loupeSync();
    });
    byId("det-take-" + family).addEventListener("change", function () {
      detailTakeRender();
      focusBack(byId("det-take-" + family));
    });
  });

  byId("btn-detail-reset").addEventListener("click", function () {
    DETAIL_FAMILIES.forEach(function (family) { state.detail[family] = null; });
    detailRender();
    autosaveCommit(DETAIL_ALL);
    loupeSync();
  });

  /* ---- the view at 100% ---- */
  const LOUPE_MIN = 64;
  const LOUPE_MAX = 1600;
  const LOUPE_FAIL = "Não foi possível mostrar esta foto a 100%.";
  const loupe = {
    open: false, photoId: null, x: 0.5, y: 0.5, mode: "com", box: null, url: null,
    sig: "", turn: 0, busy: false, dirty: false, ctrl: null, drag: null, opener: null, size: "",
    slow: null,
  };
  const LOUPE_SLOW_MS = 400;

  /* "Carregando" is said only when the wait is long, and once per wait. */
  function loupeWaiting() {
    if (loupe.slow) return;
    loupe.slow = setTimeout(function () {
      if (loupe.open) byId("loupe-status").textContent = "Carregando a foto em tamanho real…";
    }, LOUPE_SLOW_MS);
  }

  function loupeWaited() {
    clearTimeout(loupe.slow);
    loupe.slow = null;
    byId("loupe-status").textContent = "";
  }

  function loupeAvailable() {
    const photo = currentPhoto();
    return Boolean(state.sessionId && state.currentStep === 2 && !ovGridActive() && !crop.open
      && !stacksMode() && photo && photo.readable);
  }

  function loupeRatio() {
    return Number(window.devicePixelRatio) || 1;
  }

  /* Points of the photo that fit the view, one for each point of the screen. */
  function loupeAskedSize() {
    const view = byId("loupe-view");
    const side = function (css, fallback) {
      const wanted = Math.round((Number(css) || fallback) * loupeRatio());
      return Math.min(LOUPE_MAX, Math.max(LOUPE_MIN, wanted));
    };
    return { largura: side(view.clientWidth, 800), altura: side(view.clientHeight, 600) };
  }

  /* The light goes only while the program has not saved it: alone, the detail keeps the noise
     and sharpening already stored, so the piece is what the recording will make. */
  function loupeControls(photo) {
    const light = auto.pending || !autosaveMatches(photo) ? readSliders() : {};
    const block = {};
    DETAIL_FAMILIES.forEach(function (family) {
      block[family] = detailCopy(state.detail[family]);
    });
    return Object.assign(light, { detail: block });
  }

  function loupeSignature(photo) {
    return JSON.stringify([
      readSliders(), state.detail, loupe.mode, photo.geometria || null,
      (photo.controls || {}).denoise, (photo.controls || {}).sharpen,
    ]);
  }

  function loupeFree() {
    if (loupe.url) URL.revokeObjectURL(loupe.url);
    loupe.url = null;
    loupe.box = null;
    byId("loupe-img").removeAttribute("src");
  }

  function loupeWords() {
    byId("loupe-tag").textContent = loupe.mode === "mascara" ? "Máscara da nitidez"
      : loupe.mode === "sem" ? "Sem redução de ruído e sem nitidez" : "Com Detalhe";
    byId("btn-loupe-compare").textContent = loupe.mode === "sem"
      ? "Ver com Detalhe" : "Ver sem Detalhe";
    byId("btn-loupe-mask")
      .setAttribute("aria-pressed", loupe.mode === "mascara" ? "true" : "false");
    const sharpen = state.detail.sharpen;
    byId("loupe-note").textContent = loupe.mode === "mascara" && !(sharpen && sharpen.mask > 0)
      ? "Com a Nitidez em Automático ou a Máscara em 0, a máscara é toda branca: a nitidez vale "
        + "na foto inteira."
      : "";
  }

  /* A slider she is dragging with the mouse does not take the keyboard back on closing:
     the arrows change photo again, as after any slider moved with the mouse. */
  function loupeOpener() {
    const held = document.activeElement || null;
    const dragged = focusUi.byPointer && FOCUS_BACK_RANGES.some(function (id) {
      return byId(id) === held;
    });
    return dragged ? null : held;
  }

  /* After an error, asking to see it again asks the program again. */
  function loupeRetry() {
    if (!byId("loupe-error").textContent) return;
    byId("loupe-error").textContent = "";
    loupeAsk();
  }

  /* `byButton`: she asked for it, so the keyboard goes there; a slider keeps its own. */
  function loupeOpen(byButton) {
    if (loupe.open) {
      loupeRetry();
      if (byButton) byId("loupe-view").focus();
      return;
    }
    if (!loupeAvailable()) return;
    const photo = currentPhoto();
    let at = { x: 0.5, y: 0.5 };
    if (state.zoom > VIEWER_MIN) at = viewerCentreOf("after", viewerScene());
    loupe.open = true;
    loupe.photoId = photo.id;
    loupe.x = Math.min(1, Math.max(0, at.x));
    loupe.y = Math.min(1, Math.max(0, at.y));
    loupe.mode = "com";
    loupe.sig = "";
    loupe.opener = loupeOpener();
    byId("loupe-error").textContent = "";
    byId("loupe-stage").classList.remove("hidden");
    if (byButton) byId("loupe-view").focus();
    loupeSync();
  }

  const LOUPE_PARTS = ["loupe-view", "btn-loupe-compare", "btn-loupe-mask", "btn-loupe-close"];

  function loupeClose(giveBack) {
    if (!loupe.open) return;
    const held = document.activeElement;
    const inside = LOUPE_PARTS.some(function (id) { return byId(id) === held; });
    loupe.open = false;
    loupe.turn += 1;
    loupe.dirty = false;
    loupe.drag = null;
    if (loupe.ctrl) loupe.ctrl.abort();
    loupe.ctrl = null;
    loupeFree();
    byId("loupe-stage").classList.add("hidden");
    loupeWaited();
    byId("loupe-error").textContent = "";
    const back = loupe.opener;
    loupe.opener = null;
    if (giveBack && back && typeof back.focus === "function" && !back.disabled) back.focus();
    /* The keyboard never stays on something that is gone. */
    else if (inside && !giveBack) byId("btn-toggle-compare").focus();
    else if (inside && typeof held.blur === "function") held.blur();
  }

  /* Something may have changed: ask again only if the piece would be another picture. */
  function loupeSync() {
    if (!loupe.open) return;
    const photo = currentPhoto();
    if (!loupeAvailable() || photo.id !== loupe.photoId) {
      loupeClose(false);
      return;
    }
    const sig = loupeSignature(photo);
    if (sig === loupe.sig) return;
    loupe.sig = sig;
    loupe.turn += 1;  /* an answer on its way is now of an older picture */
    loupeWords();
    loupeAsk();
  }

  function loupeAsk() {
    if (!loupe.open) return;
    loupe.dirty = true;
    if (!loupe.busy) loupePump();
  }

  /* One request at a time; what waits is only the last position and adjustment. */
  async function loupePump() {
    loupe.busy = true;
    let conflict = false;
    while (loupe.open && loupe.dirty) {
      loupe.dirty = false;
      const turn = loupe.turn;
      const photo = currentPhoto();
      if (!photo || photo.id !== loupe.photoId) break;
      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      loupe.ctrl = ctrl;
      loupeWaiting();
      const size = loupeAskedSize();
      loupe.size = size.largura + "x" + size.altura;
      const body = Object.assign(
        { controls: loupeControls(photo), x: loupe.x, y: loupe.y },
        size, { modo: loupe.mode, ultimo_vale: true }
      );
      try {
        const resp = await fetch(
          "/api/sessions/" + encodeURIComponent(state.sessionId)
          + "/photos/" + encodeURIComponent(photo.id) + "/recorte",
          {
            method: "POST",
            headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
            body: JSON.stringify(body),
            signal: ctrl ? ctrl.signal : undefined,
          }
        );
        if (turn !== loupe.turn) continue;
        if (resp.status === 409) {  /* asked once more; the second time it is said */
          if (conflict) loupeFailed(LOUPE_FAIL);
          else loupe.dirty = true;
          conflict = !conflict;
          continue;
        }
        conflict = false;
        if (!resp.ok) {
          let words = LOUPE_FAIL;
          try { words = (await resp.json()).erro || words; } catch (_e) { /* the usual words */ }
          if (turn === loupe.turn) loupeFailed(words);
          continue;
        }
        const box = JSON.parse(resp.headers.get("X-Fotolote-Recorte"));
        const blob = await resp.blob();
        if (turn !== loupe.turn) continue;
        loupeShow(blob, box);
      } catch (_err) {
        if (turn === loupe.turn) loupeFailed(LOUPE_FAIL);
      }
    }
    loupe.busy = false;
    loupeWaited();
  }

  function loupeFailed(words) {
    loupeFree();
    byId("loupe-error").textContent = words;
  }

  function loupeShow(blob, box) {
    const img = byId("loupe-img");
    const previous = loupe.url;
    loupe.url = URL.createObjectURL(blob);
    loupe.box = box;
    img.src = loupe.url;
    if (previous) URL.revokeObjectURL(previous);
    byId("loupe-error").textContent = "";
    /* The centre she can reach with this size of piece: no dead travel at the borders. */
    loupeMoveTo(loupe.x * box.foto_largura, loupe.y * box.foto_altura);
  }

  /* The centre, in points of the photo, kept where the piece stays inside the photo. */
  function loupeMoveTo(px, py) {
    const box = loupe.box;
    const inside = function (at, size, whole) {
      return Math.min(whole - size / 2, Math.max(size / 2, at)) / whole;
    };
    loupe.x = inside(px, box.largura, box.foto_largura);
    loupe.y = inside(py, box.altura, box.foto_altura);
    loupePlace();
  }

  /* One point of the photo on one point of the screen, moved by what she already dragged. */
  function loupePlace() {
    const box = loupe.box;
    if (!box) return;
    const ratio = loupeRatio();
    const view = byId("loupe-view");
    const img = byId("loupe-img");
    const w = box.largura / ratio;
    const h = box.altura / ratio;
    const snap = function (value) { return Math.round(value * ratio) / ratio + "px"; };
    const dx = box.x0 - (loupe.x * box.foto_largura - box.largura / 2);
    const dy = box.y0 - (loupe.y * box.foto_altura - box.altura / 2);
    img.style.width = w + "px";
    img.style.height = h + "px";
    img.style.left = snap(((Number(view.clientWidth) || w) - w) / 2 + dx / ratio);
    img.style.top = snap(((Number(view.clientHeight) || h) - h) / 2 + dy / ratio);
  }

  /* Moves by points of the photo and asks for the piece of the new place. */
  function loupeMove(px, py) {
    if (!loupe.box) return;
    const before = loupe.x + ":" + loupe.y;
    loupeMoveTo(px, py);
    if (before !== loupe.x + ":" + loupe.y) loupeAsk();
  }

  const LOUPE_ARROWS = {
    ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
  };

  function loupeKey(ev, tag) {
    if (!loupe.open || ev.ctrlKey || ev.metaKey || ev.altKey) return false;
    if (ev.key === "Escape") {
      ev.preventDefault();
      loupeClose(true);
      return true;
    }
    const way = LOUPE_ARROWS[ev.key];
    if (!way || tag === "input" || tag === "select" || tag === "textarea") return false;
    ev.preventDefault();
    if (!loupe.box) loupeRetry();
    else {
      const share = ev.shiftKey ? 0.5 : 0.15;
      loupeMove(
        loupe.x * loupe.box.foto_largura + way[0] * loupe.box.largura * share,
        loupe.y * loupe.box.foto_altura + way[1] * loupe.box.altura * share
      );
    }
    return true;
  }

  function loupeMode(mode) {
    loupe.mode = loupe.mode === mode ? "com" : mode;
    loupeFree();  /* never a picture under the words of another */
    loupeSync();
  }

  byId("loupe-stage").classList.add("hidden");
  byId("btn-detail-view").addEventListener("click", function () { loupeOpen(true); });
  byId("btn-loupe-close").addEventListener("click", function () { loupeClose(true); });
  byId("btn-loupe-compare").addEventListener("click", function () { loupeMode("sem"); });
  byId("btn-loupe-mask").addEventListener("click", function () { loupeMode("mascara"); });
  ["btn-toggle-compare", "btn-bench-grid"].forEach(function (id) {
    byId(id).addEventListener("click", function () { loupeClose(false); });
  });
  byId("chk-side-by-side").addEventListener("change", function () { loupeClose(false); });
  byId("loupe-view").addEventListener("pointerdown", function (ev) {
    if (ev.button || !loupe.box) return;
    loupe.drag = {
      x: ev.clientX, y: ev.clientY,
      px: loupe.x * loupe.box.foto_largura, py: loupe.y * loupe.box.foto_altura,
    };
    const view = byId("loupe-view");
    if (typeof view.setPointerCapture === "function") {
      try { view.setPointerCapture(ev.pointerId); } catch (_e) { /* the pointer already left */ }
    }
  });
  byId("loupe-view").addEventListener("pointermove", function (ev) {
    const d = loupe.drag;
    if (!d) return;
    const ratio = loupeRatio();
    loupeMove(d.px - (ev.clientX - d.x) * ratio, d.py - (ev.clientY - d.y) * ratio);
  });
  ["pointerup", "pointercancel"].forEach(function (name) {
    byId("loupe-view").addEventListener(name, function () { loupe.drag = null; });
  });
  /* A wider or taller view (the window, the side panel) asks for a piece of its size. */
  function loupeResized() {
    const size = loupeAskedSize();
    if (size.largura + "x" + size.altura !== loupe.size) loupeAsk();
    else loupePlace();
  }
  window.addEventListener("resize", loupeResized);
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(function () {
      if (loupe.open) loupeResized();
    }).observe(byId("loupe-view"));
  }

  function detailAfterRender() {
    const photo = currentPhoto();
    if (photo && photo.id !== detailPhotoId) detailPopulate(photo);
    else detailRender();
    loupeSync();
  }
  /* DETALHE-END */

  /* FOCUS-UI-BEGIN: who has the keyboard (mouse on a control, question window, legend) */
  const MODAL_BEHIND = ["app-top", "app-main", "queue-panel", "status-banner", "close-confirm"];
  const FOCUS_BACK_RANGES = [
    "ctrl-exposure", "ctrl-highlights", "ctrl-shadows", "ctrl-whites", "ctrl-blacks",
    "ctrl-temperature", "ov-size",
    "det-sharpen-amount", "det-luma-amount", "det-color-amount", "det-sharpen-radius",
    "det-sharpen-detail", "det-sharpen-mask", "det-luma-detail", "det-luma-contrast",
    "det-color-detail", "det-color-smooth",
  ];
  const FOCUS_BACK_CHOICES = [
    "chk-side-by-side", "ov-group", "sel-apply-mode", "apply-mode-adaptar", "apply-mode-copiar",
  ];
  const focusUi = { byPointer: false, modalOpener: null, modalOn: false, last: null };

  /* Where the keyboard was before a question opened: a button that goes grey while the
     program works loses the focus, so the page remembers it by itself. */
  if (typeof document.addEventListener === "function") {
    document.addEventListener("focusin", function (ev) {
      const el = ev.target;
      if (el && typeof el.closest === "function" && !el.closest("#group-modal")) {
        focusUi.last = el;
      }
    });
  }

  /* A control moved with the mouse gives the keyboard back, so the arrows change photo
     again. Who came with Tab keeps the control and its own arrows. */
  function focusBack(el) {
    if (focusUi.byPointer && el && typeof el.blur === "function") el.blur();
  }

  window.addEventListener("pointerdown", function () { focusUi.byPointer = true; });
  window.addEventListener("keydown", function () { focusUi.byPointer = false; });
  FOCUS_BACK_RANGES.forEach(function (id) {
    const el = byId(id);
    ["change", "pointerup"].forEach(function (name) {
      el.addEventListener(name, function () { focusBack(el); });
    });
  });
  FOCUS_BACK_CHOICES.forEach(function (id) {
    const el = byId(id);
    el.addEventListener("change", function () { focusBack(el); });
  });

  function modalFocusables() {
    const list = [];
    if (!byId("modal-option-row").classList.contains("hidden")) list.push(byId("modal-option"));
    list.push(byId("btn-modal-cancel"));
    if (libUi.alt) list.push(byId("btn-modal-alt"));  /* F33 */
    list.push(byId("btn-modal-confirm"));
    return list;
  }

  /* The question opens with the safe answer in focus and the rest of the page turned off. */
  function modalFocusIn() {
    if (!focusUi.modalOn) focusUi.modalOpener = focusUi.last || document.activeElement || null;
    focusUi.modalOn = true;
    MODAL_BEHIND.forEach(function (id) {
      const el = byId(id);
      if (!el) return;
      el.inert = true;
      el.setAttribute("aria-hidden", "true");
    });
    byId("btn-modal-cancel").focus();
  }

  function modalFocusOut() {
    if (!focusUi.modalOn) return;
    focusUi.modalOn = false;
    MODAL_BEHIND.forEach(function (id) {
      const el = byId(id);
      if (!el) return;
      el.inert = false;
      el.setAttribute("aria-hidden", "false");
    });
    const back = focusUi.modalOpener;
    focusUi.modalOpener = null;
    if (back && typeof back.focus === "function" && !back.disabled) back.focus();
  }

  function modalKey(ev) {
    if (ev.key === "Escape") {
      ev.preventDefault();
      closeGroupModal();
      return;
    }
    if (ev.key !== "Tab") return;
    const list = modalFocusables();
    const at = list.indexOf(ev.target);
    let next = at < 0 ? 0 : at + (ev.shiftKey ? -1 : 1);
    if (at < 0 && !byId("modal-option-row").classList.contains("hidden")) next = 1;
    ev.preventDefault();
    list[(next + list.length) % list.length].focus();
  }

  /* The legend of the marks, for when the line with it does not fit or cannot be seen. */
  ["btn-legend-grid", "btn-legend-strip"].forEach(function (id) {
    byId(id).addEventListener("click", function () {
      const pop = byId("legend-pop");
      const open = pop.classList.contains("hidden");
      pop.classList.toggle("hidden", !open);
      ["btn-legend-grid", "btn-legend-strip"].forEach(function (other) {
        byId(other).setAttribute("aria-expanded", open && other === id ? "true" : "false");
      });
    });
  });
  /* FOCUS-UI-END */

  /* A field where keys write text (or numbers): Ctrl+Z and the letters belong to it. */
  const NON_TEXT_INPUTS = ["range", "checkbox", "radio", "button", "submit", "reset", "file", "color", "image"];
  function isTextEntry(target) {
    if (!target) return false;
    const name = target.tagName ? String(target.tagName).toLowerCase() : "";
    if (name === "textarea") return true;
    if (name === "input") return NON_TEXT_INPUTS.indexOf(String(target.type || "text").toLowerCase()) < 0;
    return target.isContentEditable === true;
  }

  /* Keyboard shortcuts with modal, modifier, and form-control guards */
  window.addEventListener("keydown", function (ev) {
    if (f34Key(ev)) return;  /* F34: a window or the menu of the ensaio has the keyboard */
    const modal = byId("group-modal");
    if (modal && !modal.classList.contains("hidden")) {
      /* With the question open no shortcut acts behind it: only Esc and Tab, inside it. */
      modalKey(ev);
      return;
    }

    const focused = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
    if ((ev.key === " " || ev.code === "Space" || ev.key === "Enter")
        && ["button", "summary", "a", "select", "input"].indexOf(focused) >= 0) {
      /* Space and Enter belong to the button or field that has the focus. */
      return;
    }

    const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : "";
    const inText = isTextEntry(ev.target);
    if (inText) {
      return;
    }

    if (loupeKey(ev, tag)) return;  /* DETALHE: Esc and the arrows, while it is open */

    if (state.currentStep === 4) {
      if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === "z" && exportInFlight()) {
        showBanner("Desfazer fica disponível depois que a gravação terminar ou for cancelada.");
      }
      return;
    }

    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === "z") {
      ev.preventDefault();
      if (state.currentStep === 1) return;  /* F33: she would not see what changed */
      performUndo();
      return;
    }

    /* With the crop tool open the keys belong to it (R, Enter, Escape): no X, G, E, arrows. */
    if (crop.open && state.currentStep === 2) {
      return;
    }

    if (ovHandleKey(ev, tag)) {
      return;
    }

    if (ev.ctrlKey || ev.metaKey || ev.altKey) {
      return;
    }

    if (tag === "input" || tag === "select" || tag === "textarea") {
      return;
    }

    if (state.currentStep === 4) {
      return;
    }

    if (stacksMode()) {
      if (stacksUi.cmp.open) handleStacksCompareKey(ev);
      return;
    }

    if (ev.code === "Space") {
      if (state.currentStep === 2 || state.currentStep === 3) {
        ev.preventDefault();
        toggleBeforeAfter();
      }
      return;
    }
    if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      ev.preventDefault();
      viewerHeld = Boolean(ev.repeat);
      navigateRelative(ev.key === "ArrowRight" ? 1 : -1);
      viewerHeld = false;
    } else if (ev.key === "Home" || ev.key === "End") {
      ev.preventDefault();
      navigateToEdge(ev.key === "End");
    } else if (ev.key.toLowerCase() === "x" && state.currentStep === 2) {
      ev.preventDefault();
      if (sel.ids.size > 1) ovLeaveSelected(); else toggleLeaveOutCurrent();
    }
  });

  /* Local active-time heartbeat (every 10s while user is active) */
  setInterval(async function () {
    const now = Date.now();
    const elapsed = (now - state.lastTickMs) / 1000;
    state.lastTickMs = now;
    if (!state.sessionId || document.hidden) {
      return;
    }
    if (now - state.lastInteractionMs > 45000) {
      return;
    }
    try {
      const updatedTimer = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId) + "/timer",
        "POST",
        { step: state.currentStep, seconds: Math.min(elapsed, 15) }
      );
      if (state.data && updatedTimer && updatedTimer.active_seconds) {
        state.data.active_seconds = updatedTimer.active_seconds;
        byId("timer-display").textContent = "Tempo ativo: "
          + formatDuration(state.data.active_seconds.total);
      }
    } catch (_e) {
      /* background timer should never interrupt the photographer */
    }
  }, 10000);

  /* UPDATE-UI-BEGIN (F27) */
  const updateUi = { dismissed: false, tries: 0, timer: null };

  function applyUpdateState(info) {
    if (!info || typeof info.versao_atual !== "string") return false;
    byId("update-version").textContent = "Versão " + info.versao_atual;
    byId("chk-update-check").checked = info.procurar !== false;
    const nova = info.nova;
    const found = Boolean(nova && typeof nova.versao === "string");
    if (found && !updateUi.dismissed) {
      byId("update-title").textContent =
        "Há uma versão nova (" + nova.versao + "). Atualizar agora?";
      byId("update-notes").textContent = typeof nova.notas === "string" ? nova.notas : "";
      const can = info.pode_atualizar === true;
      byId("btn-update-apply").disabled = !can;
      byId("update-message").textContent = can || !info.motivo ? "" : String(info.motivo);
      byId("update-notice").classList.remove("hidden");
    } else if (!found) {
      byId("update-notice").classList.add("hidden");
    }
    return found;
  }

  async function refreshUpdate() {
    try {
      const found = applyUpdateState(await requestServer("/api/update", "GET"));
      updateUi.tries += 1;
      if ((found || updateUi.tries >= 8) && updateUi.timer) {
        clearInterval(updateUi.timer);
        updateUi.timer = null;
      }
    } catch (_e) {
      /* the notice is a courtesy: silence is the answer */
    }
  }

  byId("btn-update-later").addEventListener("click", function () {
    updateUi.dismissed = true;
    byId("update-notice").classList.add("hidden");
  });
  byId("btn-update-apply").addEventListener("click", async function () {
    const button = byId("btn-update-apply");
    button.disabled = true;
    byId("update-message").textContent = "Baixando e conferindo a versão nova…";
    try {
      const done = await requestServer("/api/update/apply", "POST", {});
      byId("update-message").textContent =
        done && done.texto ? done.texto : "Versão nova pronta. O programa vai reabrir.";
    } catch (err) {
      byId("update-message").textContent = err.message;
      button.disabled = false;
    }
  });
  byId("chk-update-check").addEventListener("change", async function () {
    const box = byId("chk-update-check");
    const wanted = Boolean(box.checked);
    byId("update-pref-message").textContent = "";
    try {
      applyUpdateState(await requestServer("/api/update/preference", "POST", { procurar: wanted }));
    } catch (err) {
      box.checked = !wanted;
      byId("update-pref-message").textContent = err.message;
    }
  });
  if (authKey) {
    refreshUpdate();
    updateUi.timer = setInterval(refreshUpdate, 30000);
  }
  /* UPDATE-UI-END */

  /* PRESENCA-BEGIN: a sign of life every 30 s for as long as the page is open. When Edge hands
     the window to another of its processes the program cannot see it close; it leaves only
     after this goes quiet. */
  if (authKey) {
    setInterval(function () {
      requestServer("/api/presenca", "GET").catch(function () { /* the next one tries again */ });
    }, 30000);
  }
  /* PRESENCA-END */

  /* F33: the list of ensaios; only an ensaio already open (page reloaded) is read */
  async function libStart() {
    const open = await libRefresh();
    try {
      if (open && !state.sessionId) {
        const latest = await requestServer("/api/sessions/" + encodeURIComponent(open), "GET");
        if (latest && latest.session_id && !state.sessionId) {
          ingestSessionState(latest);
          libRender();
          await refreshExportStatus();
          if (exportInFlight()) {
            setStep(4);
          }
        }
      }
    } catch (err) {
      showBanner(err.message);
    }
  }
  byId("btn-library-reload").addEventListener("click", libStart);

  /* Resume most recent persisted session if available */
  (async function initResume() {
    if (!authKey) {
      return;
    }
    refreshQueue();
    openJobResume();  /* TELA-RAPIDA: a folder still opening shows its bar again */
    await libStart();  /* F33 */
    await resumeRestore();  /* F34 */
  })();
})();
