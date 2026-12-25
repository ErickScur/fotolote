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
    awake.setAttribute("aria-describedby",
      available ? "queue-awake-help" : "queue-awake-help queue-awake-unavailable");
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

  /* The queue records without this step asking: when the open shoot moves in it, ask. */
  function queuedState() {
    return queueEntries().filter(function (entry) {
      return entry.sessao === state.sessionId;
    }).map(function (entry) {
      return entry.id + " " + entry.estado;
    }).join();
  }

  function applyQueue(body) {
    const before = queuedState();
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
    if (before && before !== queuedState()) refreshExportStatus();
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
    byId("export-queue-message").classList.remove("neutral");
    renderQueueButton();
    try {
      const payload = Object.assign({ sessao: sid }, exportOptions());
      const body = await requestServer("/api/queue", "POST", payload);
      ++queueUi.seq;
      applyQueue(body);
      byId("export-queue-message").textContent = QUEUE_QUEUED_TEXT;
      byId("export-queue-message").classList.add("neutral");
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

