  /* STACKS-UI-BEGIN: filtro Parecidas, cartões e comparação lado a lado (F11) */
  const STACKS_POLL_MS = 1500;
  const STACKS_MAX_POLL_ERRORS = 5;
  const STACKS_MAX_ZOOM = 4;
  const STACKS_ZOOM_STEP = 0.5;
  const STACKS_TIE_TEXT = "Não dá para dizer qual está mais nítida. Compare.";  /* as in stacks.py */
  const STACKS_THUMB_LIMIT = 200;
  const STACKS_THUMB_PARALLEL = 4;
  const STACKS_RESIZE_MS = 250;  /* the window stopped moving */
  const STACKS_CLICK_SLACK = 4;  /* screen pixels the pointer may tremble in a click */
  const STACKS_NEAR_FAIL = "Não foi possível mostrar esta foto de perto.";
  const STACKS_NEAR_DOUBT = "Confira se é a mesma pessoa. Arraste para acertar.";
  const stacksUi = {
    sessionId: null,
    data: null,
    epoch: 0,
    seq: 0,
    timer: null,
    pollErrors: 0,
    asked: false,  /* she asked for the search on the screen */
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
      drag: null,
      close: false,  /* F59: seeing close up */
      /* {ref, x, y, own}: the last point clicked and what she moved by hand. F79: `face` (a
         number or "maior") gives the point; `n` of `total`, left to right in `ref`. */
      spot: null,
      notice: null,  /* F79: {ref, text}, why there was no face to go to */
      resize: null,  /* the wait for the window to stop */
      piece: { left: { busy: false }, right: { busy: false } }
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

  function stackAllRecorded(stack) {
    const map = photosMap();
    return (stack.fotos || []).every(function (f) {
      return !(map[f.id] && map[f.id].left_out);
    });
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
    stacksUi.asked = false;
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
    /* after the caller finishes taking the new session in */
    const epoch = stacksUi.epoch;
    if (sessionId) Promise.resolve().then(function () { watchStacks(epoch); });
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

  /* The count of the overview, and each photo's stack, without reading the session again. */
  function adoptStacks(body) {
    stacksUi.data = body;
    if (!body || body.estado !== "pronta" || !state.data) return;
    const piles = {};
    stacksList().forEach(function (stack) {
      stack.fotos.forEach(function (f) {
        piles[f.id] = { id: stack.id, escolhida: f.escolhida, tamanho: stack.fotos.length };
      });
    });
    state.data.photos.forEach(function (p) { p.pilha = piles[p.id] || null; });
    const count = stacksCount();
    byId("ov-count-stacks").textContent = count ? " (" + formatCount(count) + ")" : "";
  }

  /* The program searches by itself when a session opens: ask until it ends. */
  async function watchStacks(epoch) {
    if (epoch !== stacksUi.epoch || stacksUi.closed || !state.sessionId) return;
    let body = null;
    try {
      body = await requestServer(stacksPath(), "GET");
    } catch (_err) {
      return;  /* the filter asks again when she opens it */
    }
    if (epoch !== stacksUi.epoch) return;
    if (body.estado === "calculando") {
      setTimeout(function () { watchStacks(epoch); }, STACKS_POLL_MS);
    } else if (!stacksActive() && !stacksUi.busy) {
      adoptStacks(body);
    }
  }

  function applyStacksBody(body) {
    adoptStacks(body);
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
    stacksUi.asked = true;
    stacksAction(stacksPath("/build"), { criterios: stacksCriteriaFromBoxes() }, null, false);
  }

  /* The button she used is gone with the redrawn list: its photo's next one, else the card. */
  function focusStackPhoto(stackId, photoId) {
    const nodes = [];
    (function walk(node) {
      Array.from(node.children || []).forEach(function (child) {
        nodes.push(child);
        walk(child);
      });
    })(byId("stacks-list"));
    const card = nodes.find(function (n) { return n.getAttribute("data-stack") === stackId; });
    const item = nodes.find(function (n) { return n.getAttribute("data-photo") === photoId; });
    const button = item && Array.from(item.children).find(function (n) {
      return n.tagName === "BUTTON";
    });
    const next = button || card;
    if (next) next.focus({ preventScroll: true });
  }

  function chooseInStack(stackId, photoId) {
    const photo = photosMap()[photoId];
    const name = photo ? photo.filename : "a foto";
    return stacksAction(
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

  /* A stack the program could not decide: it says so and ranks no photo. */
  function stackIsTie(stack) {
    return (stack.fotos || []).some(function (f) { return f.motivo === STACKS_TIE_TEXT; });
  }

  function stackNotes(stack, f) {
    const sharp = stackIsTie(stack) ? "" : sharpnessWords(f.nitidez);
    return [sharp, lightWords(f.exposicao), eyesWords(f.olhos)].filter(Boolean).join(" · ");
  }

  /* "" when there is nothing to click: she already picked this one. */
  function chooseWords(f) {
    if (!f.escolhida) return "Escolher esta";
    return f.sugerida && f.confirmada === false ? "Confirmar esta" : "";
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
    const notes = stackNotes(stack, f);
    if (notes) li.appendChild(makeEl("p", notes, "stacks-note"));
    /* With the whole burst going to the recording, the card says it once. */
    if (!stackAllRecorded(stack)) {
      li.appendChild(makeEl("p", approvalWords(photo), "stacks-state"));
    }
    const words = chooseWords(f);
    if (words) {
      const btn = makeEl("button", words, "btn btn-secondary");
      btn.setAttribute("type", "button");
      btn.setAttribute("aria-label", words + " foto: " + photo.filename);
      btn.addEventListener("click", function () {
        chooseInStack(stack.id, f.id).then(function () { focusStackPhoto(stack.id, f.id); });
      });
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
    if (stackIsTie(stack)) card.appendChild(makeEl("p", STACKS_TIE_TEXT, "stacks-tie"));
    if (stackAllRecorded(stack)) {
      card.appendChild(makeEl("p", "Todas as fotos deste grupo serão gravadas.", "stacks-note"));
    }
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

  /* Only the search the program started by itself waits; one she asked for goes on. */
  function stacksWaitsRecording() {
    return !stacksUi.asked && (exportPhase() === "em_andamento"
      || queueEntries().some(function (e) { return e.estado === "gravando"; }));
  }

  function renderStacks() {
    const d = stacksUi.data;
    const phase = d ? d.estado : "";
    byId("stacks-status").textContent = stacksUi.status || "";
    const empty = phase === "nenhuma" || phase === "falhou";
    byId("stacks-empty").classList.toggle("hidden", !empty);
    byId("stacks-empty-text").textContent = phase === "nenhuma"
      ? "A procura de fotos parecidas ainda não foi feita neste ensaio."
      : "Vale tentar de novo. Suas fotos e escolhas não mudaram.";
    const calculating = phase === "calculando";
    byId("stacks-progress").classList.toggle("hidden", !calculating);
    if (calculating) {
      const done = Math.max(0, Number(d.feitas) || 0);
      const total = Math.max(0, Number(d.total) || 0);
      const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
      byId("stacks-progress-text").textContent = "Procurando fotos parecidas… "
        + formatCount(done) + " de " + formatCount(total)
        + (stacksWaitsRecording() ? ". A busca espera a gravação terminar." : "");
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
    cmp.close = false;
    cmp.spot = cmp.notice = null;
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
    cmp.close = false;
    cmp.spot = cmp.notice = null;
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
        cmpInfo(side);
        return;
      }
      const previous = cmp.urls[side];
      cmp.urls[side] = URL.createObjectURL(blob);
      cmpEl(side, "img").src = cmp.urls[side];
      if (previous) URL.revokeObjectURL(previous);
      applyCompareView();
      cmp.loaded[side] = key;  /* F09: its picture is on the screen */
      seenWatch();
    }).catch(function (err) {
      if (mySeq === cmp.seq[side]) {
        cmp.err[side] = (err && err.said) || "O programa não conseguiu abrir esta foto agora.";
        cmpInfo(side);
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
    const close = stacksUi.cmp.close;
    byId("stacks-zoom-label").textContent = close
      ? "Tamanho real"
      : Math.round(view.zoom * 100) + "%";
    ["in", "out", "fit"].forEach(function (name) { byId("stacks-zoom-" + name).disabled = close; });
  }

  function cmpInfo(side) {
    const cmp = stacksUi.cmp;
    const stack = cmpStack();
    const f = stack && stack.fotos.find(function (x) { return x.id === cmp[side]; });
    if (!f) return;
    const piece = cmp.piece[side];
    let near = "";
    if (cmp.close) {
      if (piece.err) near = piece.err;
      else if (!piece.key && (photosMap()[f.id] || {}).readable) near = "Abrindo de perto…";
    }
    if (!near && cmp.notice && cmp.notice.ref === f.id) near = cmp.notice.text;
    if (!near && cmp.close && piece.found === false) near = STACKS_NEAR_DOUBT;
    cmpEl(side, "info").textContent = near || cmp.err[side] || stackNotes(stack, f);
  }

  /* F59: close up, one point of the photo on one point of the screen. */
  function nearFree(side) {
    const piece = stacksUi.cmp.piece[side];
    if (piece.url) URL.revokeObjectURL(piece.url);
    piece.url = piece.box = piece.key = piece.photo = null;
    piece.err = "";
    piece.found = true;
    cmpEl(side, "near").removeAttribute("src");
  }

  /* What a side should be showing now; `key` says whether an answer still serves. */
  function nearWant(side) {
    const cmp = stacksUi.cmp;
    const photo = cmp.open && cmp.close ? photosMap()[cmp[side]] : null;
    if (!photo || !photo.readable) return null;
    const own = cmp.spot.own[photo.id];
    const reference = own ? photo.id : cmp.spot.ref;
    const at = own || cmp.spot;
    const point = !own && cmp.spot.face !== undefined
      ? { rosto: cmp.spot.face }
      : { x: at.x, y: at.y };
    const pane = cmpEl(side, "pane");
    const length = function (css, fallback) {
      const wanted = Math.round((Number(css) || fallback) * loupeRatio());
      return Math.min(LOUPE_MAX, Math.max(LOUPE_MIN, wanted));
    };
    const body = {
      referencia: reference, ...point,
      largura: length(pane.clientWidth, 600), altura: length(pane.clientHeight, 400)
    };
    const key = JSON.stringify([stacksUi.epoch, state.sessionId, photo.id, photo.recipe_revision_id,
      (photosMap()[reference] || {}).recipe_revision_id, body]);
    return { key: key, photoId: photo.id, body: body };
  }

  async function nearAsk(want) {
    try {
      const resp = await fetch(
        "/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/photos/" + encodeURIComponent(want.photoId) + "/de-perto",
        {
          method: "POST",
          headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
          body: JSON.stringify(want.body)
        }
      );
      const said = resp.ok ? null : await resp.json();
      if (said) return { err: said.erro || STACKS_NEAR_FAIL, rostos: said.rostos };
      const box = JSON.parse(resp.headers.get("X-Fotolote-Recorte"));
      return { box: box, blob: await resp.blob() };
    } catch (_err) {
      return { err: STACKS_NEAR_FAIL };
    }
  }

  /* One request on the way for each side; what she asked meanwhile waits, only the last. */
  async function nearPump(side) {
    const piece = stacksUi.cmp.piece[side];
    const want = nearWant(side);
    if (stacksUi.cmp.resize || piece.busy || !want || want.key === piece.key) return;
    piece.busy = true;
    const got = await nearAsk(want);
    piece.busy = false;
    const now = nearWant(side);
    if (now && now.key === want.key) {
      if (want.body.rosto !== undefined) {
        const total = got.box ? got.box.rostos : got.rostos;
        if (total === 0) return void noFace(got.err);
        if (total) stacksUi.cmp.spot.total = total;
        if (got.box) stacksUi.cmp.spot.n = got.box.rosto;
        renderFaceButton();
      }
      if (got.err) nearFree(side);
      const previous = piece.url;
      piece.photo = want.photoId;
      piece.key = want.key;
      piece.err = got.err || "";
      if (!got.err) {
        piece.box = got.box;
        piece.found = got.box.achou;
        piece.url = URL.createObjectURL(got.blob);
        const img = cmpEl(side, "near");
        img.src = piece.url;
        img.style.width = (got.box.largura / loupeRatio()) + "px";
        img.style.height = (got.box.altura / loupeRatio()) + "px";
        if (previous) URL.revokeObjectURL(previous);
        nearPlace(side);
      }
      cmpInfo(side);
    }
    nearPump(side);
  }

  /* The picture stays where she dragged it until the piece around the new centre arrives. */
  function nearPlace(side, dx, dy) {
    const cmp = stacksUi.cmp;
    const box = cmp.piece[side].box;
    if (!box) return;
    const own = cmp.spot.own[cmp.piece[side].photo];
    const off = function (start, size, whole, wanted) {
      return wanted === undefined ? 0 : (start + size / 2 - wanted * whole) / loupeRatio();
    };
    const x = off(box.x0, box.largura, box.foto_largura, own && own.x) + (dx || 0);
    const y = off(box.y0, box.altura, box.foto_altura, own && own.y) + (dy || 0);
    cmpEl(side, "near").style.transform = "translate(" + x.toFixed(0) + "px, " + y.toFixed(0)
      + "px)";
  }

  /* She let go: that side, and only it, gets a centre of its own. */
  function nearMove(side, dx, dy) {
    const cmp = stacksUi.cmp;
    const piece = cmp.piece[side];
    const box = piece.box;
    if (!box) return;
    const own = cmp.spot.own[piece.photo];
    const centre = function (start, size, whole, held, moved) {
      const from = held === undefined ? start + size / 2 : held * whole;
      const to = from - moved * loupeRatio();
      return Math.min(whole - size / 2, Math.max(size / 2, to)) / whole;
    };
    const x = centre(box.x0, box.largura, box.foto_largura, own && own.x, dx);
    const y = centre(box.y0, box.altura, box.foto_altura, own && own.y, dy);
    const still = function (at, start, size, whole) {
      return Math.abs(at * whole - (start + size / 2)) < 0.5;
    };
    if (own || !still(x, box.x0, box.largura, box.foto_largura)
        || !still(y, box.y0, box.altura, box.foto_altura)) {
      cmp.spot.own[piece.photo] = { x: x, y: y };
    }
    nearPlace(side);
    nearPump(side);
  }

  /* F79: nothing to go to: she keeps the point she had, or sees the centre as before. */
  function noFace(text) {
    const cmp = stacksUi.cmp;
    const ref = cmp.spot.ref;
    cmp.spot = cmp.spot.back || { ref: ref, x: 0.5, y: 0.5, own: {}, auto: true };
    cmp.notice = { ref: ref, text: text };
    CMP_SIDES.forEach(nearFree);
    renderNear();
  }

  function showFace(ref, face) {
    const cmp = stacksUi.cmp;
    const was = cmp.spot;
    cmp.spot = {
      ref: ref, face: face, n: face === "maior" ? undefined : face, own: {},
      total: was && was.ref === ref ? was.total : undefined,
      back: was && (was.face === undefined ? !was.auto && was : was.back)
    };
    cmp.notice = null;
    CMP_SIDES.forEach(nearFree);  /* the earlier face is not shown as the new one */
    setNear(true);
  }

  function nextFace() {
    const cmp = stacksUi.cmp;
    const spot = cmp.spot;
    if (!cmp.close || spot.face === undefined) {
      /* a point she clicked keeps its photo; the centre she got for lack of a face does not */
      showFace(cmp.close && !spot.auto ? spot.ref : cmp[cmp.active], "maior");
      return;
    }
    if (!spot.total || spot.n === undefined) {
      /* still on the way: wait; it failed: ask again */
      if (CMP_SIDES.every(function (side) { return !cmp.piece[side].busy; })) {
        showFace(cmp[cmp.active], "maior");
      }
      return;
    }
    const next = (spot.n + 1) % spot.total;
    if (next !== spot.n || Object.keys(spot.own).length) showFace(spot.ref, next);
  }

  function renderFaceButton() {
    const cmp = stacksUi.cmp;
    const spot = cmp.spot;
    const many = cmp.open && cmp.close && spot.face !== undefined && spot.total > 1;
    const button = byId("stacks-near-face");
    button.classList.toggle("hidden", !many);
    if (!many) return;
    button.textContent = "Próximo rosto"
      + (spot.n < spot.total ? " (" + (spot.n + 1) + " de " + spot.total + ")" : "");
  }

  function renderNear() {
    const cmp = stacksUi.cmp;
    const close = cmp.open && cmp.close;
    byId("stacks-compare").classList.toggle("near", close);
    byId("stacks-near-off").classList.toggle("hidden", !close);
    renderFaceButton();
    CMP_SIDES.forEach(function (side) {
      cmpEl(side, "near").classList.toggle("hidden", !close);
      const piece = cmp.piece[side];
      if (!close || (piece.photo && piece.photo !== cmp[side])) nearFree(side);
      if (!close) return;
      cmpInfo(side);
      nearPump(side);
    });
  }

  function nearResized() {
    const cmp = stacksUi.cmp;
    if (!cmp.close) return;
    clearTimeout(cmp.resize);
    cmp.resize = setTimeout(function () {
      cmp.resize = null;
      renderNear();
    }, STACKS_RESIZE_MS);
  }

  function setNear(close) {
    stacksUi.cmp.close = close;
    renderStacksCompare();
  }

  /* The point of the photo under the pointer, through the zoom, the displacement and the margin
     around the picture; null beside it. */
  function comparePoint(side, clientX, clientY) {
    const cmp = stacksUi.cmp;
    const pane = cmpEl(side, "pane");
    const img = cmpEl(side, "img");
    if (!cmp.loaded[side] || cmp.loaded[side] !== cmp.shown[side]) return null;
    if (!img.naturalWidth || !img.naturalHeight) return null;
    const rect = pane.getBoundingClientRect();
    const fit = Math.min(img.offsetWidth / img.naturalWidth, img.offsetHeight / img.naturalHeight);
    const w = img.naturalWidth * fit * cmp.view.zoom;
    const h = img.naturalHeight * fit * cmp.view.zoom;
    const x = (clientX - rect.left - rect.width / 2 - cmp.view.panX * pane.clientWidth) / w + 0.5;
    const y = (clientY - rect.top - rect.height / 2 - cmp.view.panY * pane.clientHeight) / h + 0.5;
    const inside = x >= 0 && x <= 1 && y >= 0 && y <= 1;
    return inside ? { x: x, y: y } : null;
  }

  function compareClick(side, clientX, clientY) {
    const cmp = stacksUi.cmp;
    if (cmp.close) {
      setNear(false);
      return;
    }
    const at = comparePoint(side, clientX, clientY);
    if (!at) return;
    cmp.spot = { ref: cmp[side], x: at.x, y: at.y, own: {} };
    cmp.notice = null;
    setNear(true);
  }

  function toggleNear() {
    const cmp = stacksUi.cmp;
    if (cmp.close) setNear(false);
    else if (!cmp.spot || cmp.spot.auto) showFace(cmp[cmp.active], "maior");
    else setNear(true);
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
    if (!cmp.open) {
      renderNear();
      return;
    }
    CMP_SIDES.forEach(function (side) {
      const f = stack.fotos.find(function (x) { return x.id === cmp[side]; });
      const photo = photosMap()[cmp[side]] || { id: cmp[side], filename: cmp[side] };
      cmpEl(side, "name").textContent = photo.filename;
      const seals = cmpEl(side, "seals");
      seals.innerHTML = "";
      if (f.sugerida) seals.appendChild(stackBadge("Sugerida"));
      if (f.escolhida) seals.appendChild(stackBadge("Escolhida", "badge-chosen"));
      cmpEl(side, "state").textContent = approvalWords(photo);
      cmpInfo(side);
      cmpEl(side, "choose").textContent = chooseWords(f) || "Escolher esta";
      cmpEl(side, "choose").disabled = !chooseWords(f) || stacksUi.busy;
      const blocked = !photo.readable;
      cmpEl(side, "review").disabled = blocked;
      cmpEl(side, "review").textContent = photo.left_out ? "Voltar a gravar" : "Não gravar";
      cmpEl(side, "pane").classList.toggle("active", cmp.active === side);
      loadCompareImage(side);
    });
    applyCompareView();
    renderNear();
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
    if (cmp.close) return;  /* close up there is one size only */
    cmp.view = syncPan(cmp.view, 0, 0, zoom);
    applyCompareView();
  }

  function compareDecision(side) {
    const photo = photosMap()[stacksUi.cmp[side]];
    if (!photo || !photo.readable || !state.sessionId) return;
    const out = !photo.left_out;
    const stackId = stacksUi.cmp.stackId;
    sendLeftOut(photo, out, function () {
      const cmp = stacksUi.cmp;
      if (!cmp.open || cmp.stackId !== stackId || cmp[cmpOther(side)] === photo.id) return;
      cmp[side] = photo.id;
      setCompareActive(side);
      renderStacksCompare();
    });
    if (out) stepCompareSide(side, 1);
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
      if (cmp.close) setNear(false);
      else closeStacksCompare();
    } else if (key.toLowerCase() === "z") {
      ev.preventDefault();
      if (!ev.repeat) toggleNear();
    } else if (key.toLowerCase() === "r") {
      ev.preventDefault();
      if (!ev.repeat) nextFace();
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
      if (!ev.repeat) compareDecision(cmp.active);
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
      stacksUi.cmp.drag = {
        side: side, x: ev.clientX, y: ev.clientY, x0: ev.clientX, y0: ev.clientY, moved: false
      };
      if (typeof pane.setPointerCapture === "function" && ev.pointerId !== undefined) {
        try { pane.setPointerCapture(ev.pointerId); } catch (_e) { /* optional */ }
      }
    });
    pane.addEventListener("pointermove", function (ev) {
      const cmp = stacksUi.cmp;
      const drag = cmp.drag;
      if (!drag || drag.side !== side) return;
      const far = Math.hypot(ev.clientX - drag.x0, ev.clientY - drag.y0) > STACKS_CLICK_SLACK;
      if (!drag.moved && !far) return;
      drag.moved = true;
      if (cmp.close) {
        nearPlace(side, ev.clientX - drag.x0, ev.clientY - drag.y0);
        return;
      }
      const w = Number(pane.clientWidth) || 0;
      const h = Number(pane.clientHeight) || 0;
      if (!w || !h) return;
      const dx = (ev.clientX - drag.x) / w;
      const dy = (ev.clientY - drag.y) / h;
      drag.x = ev.clientX;
      drag.y = ev.clientY;
      cmp.view = syncPan(cmp.view, dx, dy, cmp.view.zoom);
      applyCompareView();
    });
    pane.addEventListener("pointerup", function (ev) {
      const drag = stacksUi.cmp.drag;
      stacksUi.cmp.drag = null;
      if (!drag || drag.side !== side) return;
      if (!drag.moved) compareClick(side, drag.x0, drag.y0);
      else if (stacksUi.cmp.close) nearMove(side, ev.clientX - drag.x0, ev.clientY - drag.y0);
    });
    pane.addEventListener("pointercancel", function () {
      stacksUi.cmp.drag = null;
      if (stacksUi.cmp.close) nearPlace(side);
    });
    pane.addEventListener("wheel", function (ev) {
      const cmp = stacksUi.cmp;
      if (cmp.close || cmp.view.zoom <= 1) return;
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
  window.addEventListener("resize", nearResized);
  byId("stacks-compare-close").addEventListener("click", closeStacksCompare);
  byId("stacks-zoom-in").addEventListener("click", function () {
    setCompareZoom(stacksUi.cmp.view.zoom + STACKS_ZOOM_STEP);
  });
  byId("stacks-zoom-out").addEventListener("click", function () {
    setCompareZoom(stacksUi.cmp.view.zoom - STACKS_ZOOM_STEP);
  });
  byId("stacks-zoom-fit").addEventListener("click", function () { setCompareZoom(1); });
  byId("stacks-near-off").addEventListener("click", function () {
    setNear(false);
    cmpEl(stacksUi.cmp.active, "pane").focus();  /* the button she used is gone */
  });
  byId("stacks-near-face").addEventListener("click", nextFace);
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

