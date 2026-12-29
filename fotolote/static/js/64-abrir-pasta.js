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

  function lockInterface(words) {
    byId("close-confirm").classList.add("hidden");
    byId("app-closed-notice").textContent = typeof words === "string"
      ? words : "Pode fechar esta janela.";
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
    /* It lists files: a NEF and its JPG are two here and one photo once opened. */
    const pairs = view.itens.some(function (item) { return item.formato === "NEF"; });
    byId("selection-count").textContent = countWords(view.total,
      "arquivo escolhido", "arquivos escolhidos")
      + (pairs ? ". NEF e JPG com o mesmo nome contam como uma foto só." : "");
    byId("selection-left-out").textContent = view.fora || "";  /* NAO-ACEITOS */
    byId("selection-left-out").classList.toggle("hidden", !view.fora);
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
     way to stop. The page asks the program how it goes every 0,2 s (every 3 s after three
     questions in a row without an answer) and picks it up again after a reload. */
  const OPEN_POLL_MS = 200;
  const OPEN_POLL_RETRY_MS = 700;  /* a question that failed is not repeated in a hurry */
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
          "O programa está demorando para responder. A espera continua.";
      }
      openJobNext(openJob.misses >= OPEN_POLL_TRIES ? OPEN_POLL_SLOW_MS : OPEN_POLL_RETRY_MS);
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
      openJob.opened = job.trabalho || openJob.id;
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

  const OPEN_TOO_LATE = "O ensaio já tinha aberto.";

  async function openJobStop(asked) {
    /* It may have opened while the question was on the screen. */
    if (asked && openJob.opened === asked) showBanner(OPEN_TOO_LATE);
    if (!openJob.id) return;
    const epoch = openJob.epoch;
    byId("btn-open-stop").disabled = true;
    try {
      const job = await requestServer(
        "/api/open-jobs/" + encodeURIComponent(openJob.id) + "/cancel", "POST", {}
      );
      if (epoch !== openJob.epoch) return;
      if (job && job.estado) openJobRender(job);
      if (job && job.estado && OPEN_ACTIVE.indexOf(job.estado) < 0) {
        await openJobFollow(job);
        if (job.estado === "concluido") showBanner(OPEN_TOO_LATE);
      }
    } catch (err) {
      if (epoch !== openJob.epoch) return;
      byId("btn-open-stop").disabled = false;
      showBanner(err.message);
    }
  }

  byId("btn-open-stop").addEventListener("click", function () {
    if (!openJob.id) return;
    const asked = openJob.id;
    openConfirmModal(
      openJob.library ? "Parar de abrir este ensaio?" : "Parar de abrir esta pasta?",  /* F33 */
      "Nenhuma foto é alterada.", function () { return openJobStop(asked); }, "Parar"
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

