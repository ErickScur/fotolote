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

  /* AVISO-JPG-BEGIN: said after opening and again beside the button that records */
  function smallJpegRender() {
    const count = Number((state.data || {}).jpg_pequenos) || 0;
    const text = count ? (count === 1
      ? "1 foto veio com o JPG bem menor que o NEF."
      : formatCount(count) + " fotos vieram com o JPG bem menor que o NEF.")
      + " O programa usa o JPG: confira se o tamanho serve antes de entregar." : "";
    for (const id of ["small-jpg-notice", "small-jpg-export-notice"]) {
      byId(id).textContent = text;
      byId(id).classList.toggle("hidden", !count);
    }
  }
  /* AVISO-JPG-END */

  /* Where she is: sent a moment after she stops, one at a time, never twice, never a word. */
  function placeWatch() {
    smallJpegRender();  /* AVISO-JPG: drawn with every screen, also before a step is chosen */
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

