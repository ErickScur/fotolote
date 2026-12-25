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

