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

