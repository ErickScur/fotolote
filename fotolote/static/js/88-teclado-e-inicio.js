  /* FOCUS-UI-BEGIN: who has the keyboard (mouse on a control, question window, legend) */
  const MODAL_BEHIND = ["app-top", "app-main", "queue-panel", "status-banner", "close-confirm"];
  const FOCUS_BACK_RANGES = [
    "ctrl-exposure", "ctrl-highlights", "ctrl-shadows", "ctrl-whites", "ctrl-blacks",
    "ctrl-temperature", "ctrl-contrast", "ctrl-tint", "ctrl-vibrance", "ov-size",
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

  /* FOCO-PERTO-BEGIN: a button that goes grey or leaves drops the keyboard on the page;
     the first of these that can take it does. */
  function focusUsable(el) {
    return Boolean(el) && el !== document.body && !el.disabled && el.isConnected !== false
      && !el.classList.contains("hidden")
      && !(el.closest && el.closest(".hidden, details:not([open]) > :not(summary)"));
  }

  function focusRescue(list) {
    if (focusUsable(document.activeElement)) return;
    const next = list.find(focusUsable);
    if (next) next.focus();
  }

  /* After a question or a long work: what started it, else the nearest action left. */
  function focusAfter(opener) {
    const modal = byId("group-modal");
    if (modal && !modal.classList.contains("hidden")) return;
    const details = opener && opener.closest ? opener.closest("details:not([open])") : null;
    focusRescue([opener, details && details.querySelector("summary"),
      byId("btn-bulk-close"), byId("btn-ov-redo-auto"), byId("btn-open-folder")]);
  }
  /* FOCO-PERTO-END */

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

    if (whiteKey(ev)) return;  /* CONTA-GOTAS: Esc gives up before anything else */
    if (sumKey(ev)) return;  /* AJUSTE-TECLA: with its bar open, Enter and Esc are its own */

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

    if (nudgeKey(ev, tag)) return;  /* AJUSTE-TECLA: before the grid, which takes every key */

    if (ovHandleKey(ev, tag)) {
      return;
    }

    if (ev.ctrlKey || ev.metaKey || ev.altKey) {
      return;
    }

    if (tag === "input" || tag === "select" || tag === "textarea") {
      if (state.currentStep === 2 && ev.target.type === "range" && ev.key.toLowerCase() === "x") {
        showBanner("Solte o controle ou aperte Tab antes de usar o X.");
      }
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
      if (ev.repeat) return;  /* a key held down counts once */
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
      /* This window belongs to the old version: nothing more is done on it. */
      lockInterface(byId("update-message").textContent + " Esta janela pode ser fechada.");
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
