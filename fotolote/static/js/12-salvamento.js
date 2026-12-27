  /* F33-BEGIN: whether what she did is saved on this computer. Every request that changes the
     ensaio is followed here; "Salvo" is only said after the program answered. */
  const SAVE_PATH = new RegExp("^/api/sessions/[^/]+/(?:"
    + "photos/[^/]+/(?:controls|autosave|left-out|follow-group|geometry|retry-read)|"
    + "left-out|retry-read|(?:selection|all)/apply|undo|redo-automatic|clock|"
    + "relink/apply|groups/(?:merge|split|[^/]+/apply)|"
    + "regroup/apply|"  /* F31 */
    + "stacks/[^/]+/(?:choose|keep-all)|"
    + "learning/offer/apply|"  /* F09 */
    + "presets(?:/(?:import|retirar)|/[^/]+/(?:duplicate|favorite|remove|apply|photo|update))?)$");
  const LOST_TEXT = "Não foi possível falar com o programa. Confira se ele continua aberto.";
  const saveUi = {
    sid: null, pending: 0, waiters: [], failed: [], at: null, known: false, done: 0,
    retrying: false,
  };

  function saveTicket(path, method, payload) {
    /* A preview writes nothing: `simular`, or `aplicar: false`. */
    const preview = Boolean(payload && (payload.simular || payload.aplicar === false));
    if (method !== "POST" || !SAVE_PATH.test(path) || preview) return null;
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
    /* `queued`: already in its turn among the saves, waiting for them would wait for itself. */
    if (auto.pending && opts.method !== "GET" && !/\/autosave$/.test(path) && !opts.queued) {
      await autosaveIdle();
    }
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
      await previewRefused(resp);
      return null;
    }
    return resp.blob();
  }

  /* PREVIA-MOTIVO-BEGIN: a refused picture carries the sentence of the program (`erro`). */
  async function previewRefused(resp) {
    let said = "";
    try {
      said = String((await resp.json()).erro || "");
    } catch (_e) {
      /* no words came: the general sentence of the place that asked is used */
    }
    if (said) throw Object.assign(new Error(said), { said: said });
  }
  /* PREVIA-MOTIVO-END */

