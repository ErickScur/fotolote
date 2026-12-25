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
    if (item.estado === "concluida") {
      return (item.falhas || []).length ? "pronto com falha" : "pronto";
    }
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
      const failed = item.estado === "concluida" ? (item.falhas || []).length : 0;
      const total = done + (sum.a_exportar || 0) + failed;
      const li = document.createElement("li");
      const folder = String(item.destino || "").split(/[\\/]/).filter(Boolean).pop();
      li.textContent = (item.rotulo || PROFILE_LABELS[item.perfil] || "Pasta")
        + (folder ? " em “" + folder + "”" : "") + ": " + destStateWords(item) + " (" + done + " de " + total + ")";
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
    /* `falhas` of the summary counts the unreadable too: each photo is said once. */
    const unreadable = (summary.falhas || 0) - failures.length;
    if (failures.length) {
      text += " " + pluralize(failures.length, "foto com falha", "fotos com falha") + ".";
    }
    if (unreadable > 0) {
      text += " " + pluralize(unreadable, "foto não pôde ser lida", "fotos não puderam ser lidas")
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
    const queued = Boolean(status.na_fila); /* the queue's own buttons stop it */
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
    /* A status refresh drops the estimate, so one present after a recording is a new check. */
    const showEstimate = Boolean(exportUi.estimate) && !running;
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
      : queued ? "A fila está gravando este ensaio: para pausar ou cancelar, use a fila."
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
    byId("btn-export-pause").classList.toggle("hidden", !running || queued);
    byId("btn-export-pause").disabled = Boolean(status.pausando) || exportUi.busy;
    byId("btn-export-resume").classList.toggle("hidden", !paused);
    byId("btn-export-resume").disabled = exportUi.busy || wait > 0;
    byId("btn-export-cancel").classList.toggle("hidden", !(running || paused) || queued);
    byId("btn-export-cancel").disabled = exportUi.busy;
    byId("export-cancel-confirm").classList.toggle(
      "hidden",
      !(exportUi.confirmingCancel && (running || paused))
    );

    let resultLine = resultText(phase, summary, failures);
    if (multi && resultLine && summary.texto && (phase === "concluida" || phase === "cancelada")) {
      resultLine = summary.texto;
    }
    if (resultLine && summary.mudaram_texto) {
      resultLine += " " + summary.mudaram_texto;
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

