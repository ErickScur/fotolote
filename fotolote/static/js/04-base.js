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
    motorYield(slot, imgEl);  /* MOTOR-LIGADO */
    if (previousUrl) {
      URL.revokeObjectURL(previousUrl);
    }
  }

  /* SEM-FOTO-BEGIN: where a picture did not come, the place says why. */
  function viewerMissing(words) {
    ["before", "after", "review"].forEach(function (slot) {
      const note = byId("missing-" + slot);
      note.textContent = words;
      note.classList.toggle("hidden", !words);
    });
  }
  /* SEM-FOTO-END */

  function clearImages() {
    viewerMissing("");
    motorDrop();  /* MOTOR-LIGADO */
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
    motorYield(slot, imgEl);  /* MOTOR-LIGADO */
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
    if (slot === "after") {  /* MOTOR-LIGADO: the base of the photo just opened */
      motorDrop();
      motorSchedule();
    }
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

  /* `wanted`, when given, says whether the picture still serves instead of `seq`: the drafts of a
     drag are shown even though she already moved again. */
  async function decodeImage(slot, id, blob, seq, photoId, wanted) {
    const stale = wanted ? function () { return !wanted(); }
      : function () { return seq !== viewerRequestSeq; };
    if (stale()) return false;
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
    if (stale()) {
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

