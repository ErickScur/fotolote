  /* OVERVIEW-UI-BEGIN: visão geral em grade, seleção de várias fotos e ações no ensaio inteiro (F25) */
  const OV_PAGE = 200;
  const OV_SIZE_KEY = "fotolote.tamanhoGrade";
  const OV_SIZE_MIN = 110;
  const OV_SIZE_MAX = 260;
  const OV_SIZE_START = 160;
  const OV_GAP = 8;
  const OV_CAPTION = 22;
  const OV_WIDTH_START = 1280;
  const OV_HEIGHT_START = 560;
  const OV_ROW_MARGIN = 2;
  const OV_FILTERS = ["todas", "falhas", "fora"];
  const OV_NEXT_BUTTONS = ["btn-ov-attention", "btn-ov-export"];
  const ov = {
    view: "grade",
    sessionId: null,
    filter: "todas",
    group: null,
    epoch: 0,
    total: 0,
    items: [],
    pages: {},
    summary: null,
    groups: [],
    groupsDrawn: null,
    heirs: null,  /* F31: first photo of each group, to follow a filtered group that left */
    loaded: false,
    shown: false,
    error: "",
    busy: false,
    redoing: false,
    retrying: false,
    size: OV_SIZE_START,
    cols: 1,
    rowHeight: 1,
    drawn: "",
    nodes: new Map(),
    framePending: false,
    keepResult: false,
  };
  const sel = { ids: new Set(), anchor: null, mode: "adaptar" };
  const SEL_APPLY_TEXT = "Aplicar os ajustes da foto atual às selecionadas";

  function ovGridActive() {
    return Boolean(state.data && state.sessionId) && state.currentStep === 2 && ov.view === "grade";
  }

  function ovBase() {
    return "/api/sessions/" + encodeURIComponent(state.sessionId);
  }

  function ovListPath(group, extra) {
    let path = ovBase() + "/overview?filtro=" + encodeURIComponent(extra.filter);
    if (group) path += "&grupo=" + encodeURIComponent(group);
    return path + extra.rest;
  }

  function countWords(count, one, many) {
    return formatCount(count) + " " + (count === 1 ? one : many);
  }

  /* ---- selection: the same in the grid and in the strip ---- */
  function selClear() {
    sel.ids = new Set();
    sel.anchor = state.selectedPhotoId;
    ovRepaintSelection();
  }

  function selCollapse(id) {
    sel.ids = new Set([id]);
    sel.anchor = id;
  }

  /* The list of photos is about to change: marks that would stay out of sight are taken
     off, and she is told, so nothing is done later to photos she no longer sees. */
  function selDropForList() {
    const count = sel.ids.size;
    if (!count) return;
    sel.ids = new Set();
    sel.anchor = null;
    if (count > 1) showBanner(selDroppedText(count));
    renderSelectionBar();
  }

  function selDroppedText(count) {
    return formatCount(count) + " fotos marcadas foram desmarcadas, porque a lista de fotos mudou.";
  }

  function selApplyLabel(source, count) {
    if (!source) return SEL_APPLY_TEXT;
    const lead = "Copiar os ajustes de " + source.filename + " para ";
    if (sel.ids.has(source.id)) {
      const others = count - 1;
      if (others < 1) return SEL_APPLY_TEXT;
      return lead + (others === 1 ? "a outra foto" : "as outras " + formatCount(others));
    }
    return lead + (count === 1 ? "a foto marcada" : "as " + formatCount(count) + " marcadas");
  }

  function selShowsInStrip(id) {
    return sel.ids.size > 1 && sel.ids.has(id);
  }

  function selBarShown() {
    if (!state.data || !state.sessionId || stacksMode()) return false;
    if (state.currentStep !== 2 && state.currentStep !== 3) return false;
    return sel.ids.size > 1 || (ovGridActive() && sel.ids.size > 0);
  }

  function renderSelectionBar() {
    sumSync();  /* AJUSTE-TECLA */
    const shown = selBarShown();
    byId("selection-bar").classList.toggle("hidden", !shown);
    if (!shown) return;
    const count = sel.ids.size;
    byId("sel-count").textContent = countWords(count, "foto selecionada", "fotos selecionadas");
    const source = currentPhoto();
    byId("sel-source").textContent = source ? "Foto atual: " + source.filename : "";
    const onlySource = Boolean(source) && count === 1 && sel.ids.has(source.id);
    byId("btn-sel-apply").disabled = ov.busy || !source || !source.readable || onlySource
      || (longWork.on && sel.mode === "adaptar");
    byId("btn-sel-apply").textContent = selApplyLabel(source, count);
    const picked = Array.from(sel.ids).map(function (id) { return photosMap()[id]; })
      .filter(Boolean);
    const allOut = picked.length > 0 && picked.every(function (p) { return p.left_out; });
    byId("btn-sel-leave").disabled = ov.busy;
    byId("btn-sel-leave").textContent = allOut ? "Voltar a gravar" : "Não gravar";
    byId("btn-sel-group").disabled = ov.busy || !source || !source.group_id;
    byId("sel-apply-mode").value = sel.mode;
    byId("btn-even").disabled = ov.busy || longWork.on;  /* IGUALAR */
  }

  function ovRepaintSelection() {
    if (ovGridActive()) {
      renderSelectionBar();
      drawGrid();
    } else {
      renderFilmstrip();
    }
  }

  function selRange(order, fromId, toId) {
    const a = order.indexOf(fromId);
    const b = order.indexOf(toId);
    if (a < 0 || b < 0) return false;
    sel.ids = new Set(order.slice(Math.min(a, b), Math.max(a, b) + 1));
    return true;
  }

  function selToggle(id) {
    const open = state.selectedPhotoId;
    if (!sel.ids.size && open && !ovGridActive()) sel.ids.add(open);
    if (sel.ids.has(id)) {
      sel.ids.delete(id);
    } else {
      sel.ids.add(id);
    }
  }

  /* Strip: a plain click opens the photo; Shift and Ctrl only mark, the open photo stays. */
  function stripClick(id, ev) {
    if (navLocked()) return;
    if (ev && ev.shiftKey) {
      const from = strip.ids.indexOf(sel.anchor) >= 0 ? sel.anchor : state.selectedPhotoId;
      if (selRange(strip.ids, from, id)) renderFilmstrip();
      return;
    }
    if (ev && (ev.ctrlKey || ev.metaKey)) {
      selToggle(id);
      renderFilmstrip();
      return;
    }
    selCollapse(id);
    selectPhoto(id);
  }

  async function ovFetchIds(filter, group) {
    const res = await requestServer(ovListPath(group, { filter: filter, rest: "&so_ids=1" }), "GET");
    return Array.isArray(res.ids) ? res.ids : [];
  }

  function ovLoadedOrder(fromId, toId) {
    const a = ov.items.findIndex(function (it) { return it && it.id === fromId; });
    const b = ov.items.findIndex(function (it) { return it && it.id === toId; });
    if (a < 0 || b < 0) return null;
    const order = [];
    for (let i = Math.min(a, b); i <= Math.max(a, b); i += 1) {
      if (!ov.items[i]) return null;
      order.push(ov.items[i].id);
    }
    return order;
  }

  async function ovSelectRange(fromId, toId) {
    let order = ovLoadedOrder(fromId, toId);
    if (!order) {
      const epoch = ov.epoch;
      try {
        order = await ovFetchIds(ov.filter, ov.group);
      } catch (err) {
        showBanner(err.message);
        return;
      }
      if (epoch !== ov.epoch) return;
    }
    if (selRange(order, fromId, toId)) ovRepaintSelection();
  }

  async function ovSelectAll() {
    if (!ovGridActive()) {
      sel.ids = new Set(strip.ids);
      renderFilmstrip();
      return;
    }
    const epoch = ov.epoch;
    try {
      const ids = await ovFetchIds(ov.filter, ov.group);
      if (epoch !== ov.epoch) return;
      sel.ids = new Set(ids);
      ovRepaintSelection();
    } catch (err) {
      showBanner(err.message);
    }
  }

  async function ovSelectGroup() {
    const source = currentPhoto();
    if (!source || !source.group_id || !state.sessionId) return;
    try {
      const ids = await ovFetchIds("todas", source.group_id);
      sel.ids = new Set(ids);
      ovRepaintSelection();
    } catch (err) {
      showBanner(err.message);
    }
  }

  /* ---- result of an action on many photos, with its own way back ---- */
  function ovShowResult(text, nothingToUndo) {
    ov.keepResult = true;
    byId("bulk-result-text").textContent = text;
    byId("btn-bulk-undo").classList.toggle("hidden", Boolean(nothingToUndo));
    byId("bulk-result").classList.remove("hidden");
  }

  /* Photos she changed while the program was working stay as they are: always said. */
  function ovMovedText(res, text) {
    const moved = Number(res && res.mudaram_no_meio) || 0;
    if (!moved || /enquanto (eu|o programa) calculava/.test(text)) return text;
    return text + " " + (moved === 1
      ? "1 foto mudou enquanto o programa calculava e ficou como está."
      : formatCount(moved) + " fotos mudaram enquanto o programa calculava e ficaram como estão.");
  }

  /* "Parado. Nenhuma foto mudou." is about the last work: the next one takes it away. */
  function ovForgetStopped() {
    if (/^Parado\./.test(byId("bulk-result-text").textContent)) ovHideResult();
  }

  function ovHideResult() {
    byId("bulk-result").classList.add("hidden");
    byId("bulk-result-text").textContent = "";
  }

  function ovOpenModal(title, text, optionText, action, confirmLabel) {
    openConfirmModal(title, text, action, confirmLabel);
    byId("modal-option").checked = false;
    byId("modal-option-text").textContent = optionText || "";
    byId("modal-option-row").classList.toggle("hidden", !optionText);
  }

  function ovSetBusy(busy) {
    ov.busy = busy;
    renderSelectionBar();
    if (ovGridActive()) renderOvHead();
  }

  function ovApplyText(reach, source) {
    const stays = sel.ids.has(source.id) ? ", que fica como está." : ".";
    const parts = [reach.texto || "", "Os ajustes vêm da foto " + source.filename + stays];
    if (Array.isArray(reach.excecao_ids) && reach.excecao_ids.indexOf(source.id) >= 0) {
      /* The program counts the source among the photos with their own adjustment. */
      parts.push("Na conta das fotos com ajuste próprio entra a própria foto "
        + source.filename + ".");
    }
    if (reach.medida === "centro" || reach.medida === "mista") {
      parts.push(
        "O programa mede a luz pelo centro da foto. "
        + "Confira as fotos em que o assunto está no canto."
      );
    }
    parts.push("Se não gostar do resultado, use Desfazer (Ctrl+Z) para voltar.");
    return parts.filter(Boolean).join("\n\n");
  }

  async function ovApplyNow(body) {
    const sent = Object.assign({}, body);
    if (byId("modal-option").checked) sent.incluir_excecoes = true;
    ovSetBusy(true);
    ovWorking((sent.source_ids || []).length);  /* TELA-RAPIDA */
    const work = sent.modo === "adaptar" ? workStart("Ajustando as fotos selecionadas") : null;
    let failed = false;
    try {
      const res = await requestServer(ovBase() + "/selection/apply", "POST", sent);
      ovShowResult(ovMovedText(res, res.texto || "Fotos ajustadas."), Boolean(res.parado));
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      failed = true;
      ovWorkingFailed();
      showBanner(err.message);
    } finally {
      if (work !== null) workEnd(work);
      if (failed) workResume();
      ovSetBusy(false);
    }
  }

  async function ovApplyToSelection() {
    if (ov.busy || !state.sessionId || !sel.ids.size) return;
    /* The photo she is on now is the source, whatever she opens while the saves finish. */
    const sourceId = state.selectedPhotoId;
    const sid = state.sessionId;
    autosaveFlush();
    ovSetBusy(true);
    let work = null;
    let failed = false;
    try {
      await autosaveIdle();
      if (sid !== state.sessionId || sourceId !== state.selectedPhotoId) return;
      const source = currentPhoto();
      if (!source || !source.readable) {
        showBanner("Marque primeiro a foto que tem os ajustes que você quer levar para as outras.");
        return;
      }
      const hold = autosaveSourceHold(source);
      if (hold) {
        showBanner(hold);
        return;
      }
      const body = {
        source_ids: Array.from(sel.ids),
        reference_source_id: source.id,
        modo: sel.mode,
      };
      detailForSelection(body, source);  /* DETALHE */
      const words = detailTakeWords("\n\n", (source.controls || {}).detail);  /* DETALHE */
      if (body.modo === "adaptar") work = workStart("Conferindo o que vai mudar");
      const reach = await requestServer(ovBase() + "/selection/preview-apply", "POST", body);
      if (work !== null) workEnd(work);
      if (reach.parado) {
        ovShowResult(reach.texto, true);
        return;
      }
      /* The photo the adjustments come from is not one more photo to decide about. */
      const kept = Array.isArray(reach.excecao_ids)
        ? reach.excecao_ids.filter(function (id) { return id !== source.id; }).length
        : Number(reach.excecoes_preservadas) || 0;
      const option = kept
        ? "Aplicar também " + (kept === 1
          ? "na foto com ajuste só dela"
          : "nas " + formatCount(kept) + " fotos com ajuste só delas")
        : "";
      /* What the program already worked out for this preview goes back with the apply. */
      const planned = typeof reach.plano === "string" && reach.plano
        ? Object.assign({}, body, { plano: reach.plano }) : body;
      ovOpenModal(
        "Aplicar às fotos selecionadas",
        ovApplyText(reach, source) + words,
        option,
        function () { return ovApplyNow(planned); },
        "Aplicar às selecionadas"
      );
    } catch (err) {
      failed = true;
      showBanner(err.message);
    } finally {
      if (work !== null) workEnd(work);
      if (failed) workResume();
      ovSetBusy(false);
    }
  }

  /* IGUALAR-BEGIN: the marked photos of a burst that flickered go to the same light (F54). She
     sees what changes first; nothing is written without her yes, and only with that plan. */
  const EVEN_TITLE = "Igualar luz e cor";
  const EVEN_TEACH = "Use quando a luz piscou numa rajada, em ginásio ou com LED.";
  const EVEN_UNKNOWN = "Ainda não dá para saber se Igualar entrou. Confira se o programa "
    + "continua aberto antes de igualar de novo.";
  const even = { unsure: null };

  function evenPath(sid, action) {
    return "/api/sessions/" + encodeURIComponent(sid) + "/" + action;
  }

  /* An apply that got no answer: the ensaio is read again before anything may be repeated. */
  async function evenCheck() {
    const check = even.unsure;
    if (check.sid !== state.sessionId) {
      even.unsure = null;
      return;
    }
    try {
      const view = await requestServer(evenPath(check.sid, "progress"), "GET");
      if (view && view.estado) {
        workResume();
        showBanner("O programa ainda está trabalhando. Espere terminar antes de igualar de novo.");
        return;
      }
      await saveReload(check.sid);
    } catch (_e) {
      showBanner(EVEN_UNKNOWN);
      return;
    }
    even.unsure = null;
    if (check.sid !== state.sessionId) return;
    /* Known now: the lost request is not one more thing to save. */
    saveUi.failed = saveUi.failed.filter(function (job) { return job.path !== check.path; });
    saveRender();
    const map = photosMap();
    const moved = check.before.filter(function (photo) {
      return !map[photo.id] || map[photo.id].recipe_revision_id !== photo.revision;
    }).length;
    showBanner(!moved
      ? "Igualar não entrou: nada mudou. Se quiser, faça de novo."
      : moved === check.before.length
        ? "Igualar entrou: as fotos já estão ajustadas. Ctrl+Z desfaz."
        : "Não dá para saber se Igualar entrou. Confira as fotos antes de igualar de novo.");
  }

  async function evenApply(sid, body, targets) {
    if (ov.busy || sid !== state.sessionId) return;
    const path = evenPath(sid, "selection/apply");
    const map = photosMap();
    const before = targets.filter(function (id) { return map[id]; }).map(function (id) {
      return { id: id, revision: map[id].recipe_revision_id };
    });
    ovSetBusy(true);
    const work = workStart("Igualando as fotos selecionadas");
    try {
      const res = await requestServer(path, "POST", body);
      if (sid !== state.sessionId) return;
      ovShowResult(ovMovedText(res, res.texto || "Fotos ajustadas."),
        Boolean(res.parado) || !res.alteradas);
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      if (sid !== state.sessionId) return;
      showBanner(err.message);
      workEnd(work);
      if (!err.saved && !(err.status >= 400 && err.status < 500)) {
        even.unsure = { sid: sid, path: path, before: before };
        await evenCheck();
      } else {
        workResume();  /* refused because another is running: its bar comes back */
      }
    } finally {
      workEnd(work);
      ovSetBusy(false);
    }
  }

  async function evenPreview() {
    if (ov.busy || longWork.on || !state.sessionId || !sel.ids.size) return;
    const sid = state.sessionId;
    const picked = Array.from(sel.ids);
    sumCancel();  /* one question at a time over the marked ones */
    ovSetBusy(true);
    let work = null;
    try {
      if (even.unsure) {
        await evenCheck();
        return;
      }
      autosaveFlush();
      await autosaveIdle();
      if (sid !== state.sessionId) return;
      if (picked.some(autosaveHoldMessage)) {
        showBanner("O último ajuste de uma foto marcada ainda não foi guardado, então nada foi "
          + "igualado. Mexa de novo em um controle dela para o programa tentar outra vez.");
        return;
      }
      const body = { source_ids: picked, modo: "igualar" };
      work = workStart("Conferindo o que vai mudar");
      const reach = await requestServer(evenPath(sid, "selection/preview-apply"), "POST", body);
      workEnd(work);
      if (sid !== state.sessionId) return;
      if (reach.parado || !reach.vao_mudar) {
        ovShowResult(reach.texto, true);
        return;
      }
      const planned = Object.assign({ plano: reach.plano }, body);
      ovOpenModal(
        EVEN_TITLE,
        [reach.texto, EVEN_TEACH, "Só mudam Exposição e Temperatura. Se não gostar do resultado, "
          + "use Desfazer (Ctrl+Z) para voltar."].join("\n\n"),
        "",
        function () { return evenApply(sid, planned, reach.alvo_ids || []); },
        "Igualar as fotos"
      );
    } catch (err) {
      if (sid !== state.sessionId) return;
      showBanner(err.message);
      if (work !== null) workEnd(work);
      workResume();
    } finally {
      if (work !== null) workEnd(work);
      ovSetBusy(false);
      focusAfter(byId("btn-even"));  /* does nothing while the question is open */
    }
  }

  byId("btn-even").addEventListener("click", evenPreview);
  /* IGUALAR-END */

  const OV_BUSY_WAIT = "Aguarde o programa terminar a outra ação e use o X de novo.";

  /* F26: leave the marked photos out of the recording, or put them back, in one step. */
  async function ovLeaveSelected() {
    if (!state.sessionId || !sel.ids.size) return;
    if (ov.busy) { showBanner(OV_BUSY_WAIT); return; }
    /* What was selected, and the sense, as on the screen when she asked. */
    const sid = state.sessionId;
    const picked = Array.from(sel.ids);
    const map = photosMap();
    const allOut = picked.every(function (id) { return map[id] && map[id].left_out; });
    if (ovGridActive() && picked.some(function (id) { return map[id] && !ovShows(map[id]); })) {
      showBanner("Há fotos marcadas que o filtro esconde, então o X não fez nada. Marque de novo.");
      return;
    }
    autosaveFlush();
    ovSetBusy(true);
    ovWorking(picked.length);  /* TELA-RAPIDA */
    const path = ovBase() + "/left-out";
    const body = { source_ids: picked, fora: !allOut };
    const job = lineAdd({ path: path, body: body });
    const mark = lineLast = { done: false, failed: false };
    try {
      let blocked = "";
      const res = await autosaveAfter(async function () {
        try {
          blocked = sid !== state.sessionId ? ""
            : alertsHoldMessage() || picked.map(autosaveHoldMessage).find(Boolean) || "";
          const gone = !lineTake(job);  /* the closing page sent it */
          mark.failed = Boolean(blocked);
          if (blocked || gone) return null;
          const answer = await requestServer(path, "POST", body, lineKept(body));
          leftOutAdopt(sid, answer);
          if (!answer.mudaram) await leftOutReadAgain(sid, picked, !allOut);
          return answer;
        } catch (err) {
          mark.failed = !err.saved;
          throw err;
        } finally {
          mark.done = true;
        }
      });
      if (blocked) {
        ovWorkingFailed();
        showBanner(blocked);
      }
      if (!res || sid !== state.sessionId) return;
      const n = Number(res.mudaram) || 0;
      ovShowResult(
        !n ? "Nada mudou: essas fotos já estavam assim."
          : allOut
            ? countWords(n, "foto volta a ser gravada.", "fotos voltam a ser gravadas.")
            : countWords(n, "foto fica fora da gravação.", "fotos ficam fora da gravação."),
        !n
      );
    } catch (err) {
      ovWorkingFailed();
      showBanner(err.message);
    } finally {
      ovSetBusy(false);
    }
  }

  /* TELA-RAPIDA-BEGIN: an action on many photos says how many while the program works. */
  function ovWorking(count) {
    if (count < 2) return;
    ov.keepResult = true;
    byId("bulk-result-text").textContent = "Aplicando a " + countWords(count, "foto", "fotos") + "…";
    byId("btn-bulk-undo").classList.add("hidden");
    byId("bulk-result").classList.remove("hidden");
  }

  function ovWorkingFailed() {
    if (/^Aplicando a /.test(byId("bulk-result-text").textContent)) ovHideResult();
  }
  /* TELA-RAPIDA-END */

  /* ANDAMENTO-LONGO-BEGIN: redo and adapt say "N de M" and can be stopped. The action's own
     request stays open; the progress is asked beside it, in the shape of the opening's. */
  const WORK_POLL_MS = 400;
  /* `on`: a long work is running, so nothing else long may start. `watching`: its request is not
     of this page (it was reloaded), so the progress is all that tells when it ends. */
  const longWork = { epoch: 0, timer: null, base: "", on: false, watching: false, last: "" };

  function workBegin(watching) {
    workEnd();
    longWork.base = ovBase() + "/progress";
    longWork.watching = watching;
    longWork.last = "";
    return longWork.epoch;
  }

  function workStart(title) {
    ovForgetStopped();
    const epoch = workBegin(false);
    longWork.opener = focusUi.modalOpener || focusUi.last || document.activeElement;
    longWork.stopped = false;
    byId("long-work-title").textContent = title;
    workBusy(true);
    workPoll(epoch);
    return epoch;
  }

  /* The ensaio was just opened, or the page reloaded: is something still running on it? */
  function workResume() {
    if (state.sessionId) workPoll(workBegin(true));
  }

  function workBusy(on) {
    longWork.on = on;
    renderOvRedo();
    renderSelectionBar();
  }

  /* With an `epoch`, only the work that started there is ended. */
  function workEnd(epoch) {
    if (epoch !== undefined && epoch !== longWork.epoch) return;
    longWork.epoch += 1;
    if (longWork.timer) clearTimeout(longWork.timer);
    longWork.timer = null;
    byId("long-work").classList.add("hidden");
    if (longWork.on) workBusy(false);
    if (longWork.stopped) {
      /* Once the one that asked has let its buttons go. */
      const opener = longWork.opener;
      longWork.stopped = false;
      setTimeout(function () { focusAfter(opener); }, 0);
    }
  }

  async function workFinished() {
    const sid = state.sessionId;
    const stopped = longWork.last === "parando";
    const path = ovBase();
    workEnd();
    try {
      await autosaveIdle();
      const fresh = await requestServer(path, "GET");
      if (sid !== state.sessionId) return;
      ingestSessionState(fresh);
      ovShowResult(stopped ? "Parado. Nenhuma foto mudou."
        : "O trabalho terminou. O ensaio foi atualizado.", true);
    } catch (err) {
      showBanner(err.message);
    }
  }

  async function workPoll(epoch) {
    try {
      const view = await requestServer(longWork.base, "GET");
      if (epoch !== longWork.epoch) return;
      if (view && view.estado) {
        workRender(view);
      } else if (longWork.watching) {
        if (longWork.last) workFinished();
        return;  /* nothing was running, or it just ended */
      }
    } catch (_e) {
      /* the action's own request is the one that tells her what went wrong */
    }
    if (epoch !== longWork.epoch) return;
    longWork.timer = setTimeout(function () { workPoll(epoch); }, WORK_POLL_MS);
    if (longWork.timer && typeof longWork.timer.unref === "function") longWork.timer.unref();
  }

  function workRender(view) {
    const percent = Math.round(Math.min(1, Math.max(0, Number(view.fracao) || 0)) * 100);
    longWork.last = view.estado;
    if (longWork.watching && view.titulo) byId("long-work-title").textContent = view.titulo;
    byId("long-work-text").textContent = view.texto || "";
    byId("long-work-fill").style.width = percent + "%";
    byId("long-work-bar").setAttribute("aria-valuenow", String(percent));
    byId("btn-long-work-stop").disabled = view.estado === "parando" || view.estado === "gravando";
    byId("long-work").classList.remove("hidden");
    if (!longWork.on) workBusy(true);
  }

  async function workStop() {
    const epoch = longWork.epoch;
    longWork.stopped = true;
    byId("btn-long-work-stop").disabled = true;
    try {
      const view = await requestServer(longWork.base + "/cancel", "POST", {});
      if (epoch === longWork.epoch && view && view.estado) workRender(view);
    } catch (err) {
      byId("btn-long-work-stop").disabled = false;
      showBanner(err.message);
    }
  }
  /* ANDAMENTO-LONGO-END */

  /* ---- redo the first automatic edit on the photos she has not touched (F22) ---- */
  const OV_REDO_TEXT = "Refazer a edição automática das fotos sem ajuste à mão";

  function renderOvRedo() {
    const button = byId("btn-ov-redo-auto");
    button.disabled = ov.redoing || longWork.on;
    button.textContent = ov.redoing ? "Refazendo…" : OV_REDO_TEXT;
  }

  async function ovRedoNow() {
    if (ov.redoing || !state.sessionId) return;
    ov.redoing = true;
    renderOvRedo();
    const work = workStart("Refazendo a edição automática");
    let failed = false;
    try {
      const res = await requestServer(ovBase() + "/redo-automatic", "POST", {});
      ovShowResult(res.texto || "A edição automática foi refeita.", Boolean(res.parado));
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      failed = true;
      showBanner(err.message);
    } finally {
      ov.redoing = false;
      workEnd(work);
      renderOvRedo();
      if (failed) workResume();  /* refused because another is running: its bar comes back */
    }
  }

  function ovRedoAutomatic() {
    if (ov.redoing || !state.sessionId) return;
    ovOpenModal(
      "Refazer a edição automática",
      [
        "O programa vai calcular de novo a edição das fotos em que você ainda não mexeu.",
        "As fotos que você ajustou ou deixou de fora ficam como estão.",
        "Em um ensaio grande isso pode levar alguns minutos. "
        + "Se não gostar do resultado, use Desfazer (Ctrl+Z) para voltar.",
      ].join("\n\n"),
      "",
      ovRedoNow,
      "Refazer a edição automática"
    );
  }

  /* ---- read again the photos that could not be opened ---- */
  function readFailureCount() {
    if (!state.data) return 0;
    return state.data.photos.filter(function (p) {
      return p.readable === false || pendingAlerts(p).indexOf(READ_FAILURE) >= 0;
    }).length;
  }

  function renderOvRetryRead() {
    const count = readFailureCount();
    const button = byId("btn-ov-retry-read");
    button.classList.toggle("hidden", !count);
    button.disabled = ov.busy;
    if (ov.retrying) {
      button.textContent = "Tentando ler…";
    } else if (count) {
      button.textContent = count === 1
        ? "Tentar novamente"
        : "Tentar novamente (" + formatCount(count) + ")";
    }
  }

  async function ovRetryRead() {
    if (ov.busy || !state.sessionId) return;
    ov.retrying = true;
    ovSetBusy(true);
    try {
      const res = await requestServer(ovBase() + "/retry-read", "POST", {});
      ovShowResult(res.texto || "O programa tentou ler as fotos de novo.", true);
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      showBanner(err.message);
    } finally {
      ov.retrying = false;
      ovSetBusy(false);
    }
  }

  /* ---- summary in words and the next step ---- */
  function ovSummaryText(r) {
    const total = Number(r.total) || 0;
    const out = leftOutCount();
    if (!total) return "Este ensaio não tem fotos.";
    const unread = Math.min(total, Number(r.falhas_leitura) || 0);
    if (unread === total) {
      return (total === 1
        ? "O programa não conseguiu ler a foto."
        : "O programa não conseguiu ler nenhuma das " + formatCount(total) + " fotos.")
        + " Confira se a pasta das fotos está ligada e tente ler de novo.";
    }
    const edited = total - unread;
    return "O programa editou " + (edited === 1 ? "1 foto." : formatCount(edited) + " fotos.")

      + " " + (out === 0
        ? "Nenhuma fica fora da gravação."
        : out === 1 ? "1 fica fora da gravação."
          : formatCount(out) + " ficam fora da gravação.");
  }

  /* The summary of the program with the one number every part of the screen shows. */
  function ovSummary() {
    const r = ov.summary;
    if (!r) return null;
    const attention = attentionCount();
    const total = Number(r.total) || 0;
    return Object.assign({}, r, {
      precisam_atencao: attention, prontas: Math.max(0, total - attention),
    });
  }

  function renderOvNext(r) {
    const attention = r ? Number(r.precisam_atencao) || 0 : 0;
    const toRecord = r ? toRecordCount() : 0;
    const attentionLabel = attention === 1
      ? "Falhas de leitura (1)" : "Falhas de leitura (" + formatCount(attention) + ")";
    const guide = r && toRecord > 0
      ? "O caminho: olhe as fotos, corrija o que quiser (dois cliques abrem uma foto) e grave. "
        + "Para deixar uma foto de fora, marque-a e use X."
      : "";
    byId("ov-guide").textContent = guide;
    byId("btn-ov-attention").textContent = attentionLabel;
    byId("btn-ov-export").textContent = "Ir para Gravar ("
      + countWords(toRecord, "foto", "fotos") + ")";
    const visible = { "btn-ov-attention": attention > 0, "btn-ov-export": toRecord > 0 };
    OV_NEXT_BUTTONS.forEach(function (id) {
      const button = byId(id);
      button.classList.toggle("hidden", !visible[id]);
      button.classList.toggle("btn-primary", id === "btn-ov-export");
      button.classList.toggle("btn-secondary", id !== "btn-ov-export");
      button.disabled = ov.busy;
    });
    const piles = stacksCount();
    byId("btn-ov-stacks").classList.toggle("hidden", !r);
    byId("ov-count-stacks").textContent = piles ? " (" + formatCount(piles) + ")" : "";
    renderOvRetryRead();
  }

  function ovFilterCounts() {
    const r = ov.summary;
    if (!r) return null;
    const group = ov.group
      ? ov.groups.find(function (g) { return g.id === ov.group; }) : null;
    const from = group || r;
    const total = Number(from.total) || 0;
    return {
      todas: total,
      falhas: attentionCount(ov.group),
      fora: leftOutCount(ov.group),
    };
  }

  function renderOvGroups() {
    const drawn = ov.groups.map(function (g) {
      return [g.id, g.posicao, g.rotulo, g.total].join("|");
    }).join("\n");
    const select = byId("ov-group");
    if (drawn !== ov.groupsDrawn) {
      ov.groupsDrawn = drawn;
      select.innerHTML = "";
      const every = document.createElement("option");
      every.value = "";
      every.textContent = "Todos os grupos";
      select.appendChild(every);
      ov.groups.forEach(function (g) {
        const option = document.createElement("option");
        option.value = g.id;
        option.textContent = "Grupo " + g.posicao + " · " + (g.rotulo || "")
          + " (" + formatCount(Number(g.total) || 0) + ")";
        select.appendChild(option);
      });
    }
    select.value = ov.group || "";
  }

  /* FACES-NOTICE-BEGIN: how the search for faces is going. The state of the ensaio only comes
     back after something she does, so while it says "procurando" it is read again here; only
     `rostos` is taken from the answer, never the whole state over what she is doing. A search
     may stand still (folder away): after some equal answers it is left alone. */
  const FACES_WAIT_MS = 10000;
  const FACES_MAX_SAME = 6;
  const facesUi = { line: null, data: null, timer: null, same: 0 };

  function facesText(faces) {
    if (!faces) return "";
    if (faces.estado === "indisponivel") {
      return "Não foi possível procurar rostos nas fotos. O resto funciona como sempre.";
    }
    if (faces.estado !== "procurando") return "";
    return "Rostos procurados em " + formatCount(faces.feitas) + " de "
      + countWords(faces.total, "foto", "fotos") + ".";
  }

  function facesRender() {
    const text = facesText((state.data || {}).rostos);
    if (!facesUi.line) {
      if (!text) return;
      facesUi.line = document.createElement("p");
      facesUi.line.setAttribute("role", "status");
      facesUi.line.classList.add("ov-guide");
      byId("ov-guide").after(facesUi.line);
    }
    const changed = facesUi.line.classList.contains("hidden") === Boolean(text);
    facesUi.line.classList.toggle("hidden", !text);
    saveSetText(facesUi.line, text);
    if (changed && ovGridActive()) drawGrid();  /* the grid has another height now */
  }

  function facesWatch() {
    if (facesUi.data !== state.data) {
      facesUi.data = state.data;
      facesUi.same = 0;
    }
    const faces = (state.data || {}).rostos;
    if (facesUi.timer || !faces || faces.estado !== "procurando") return;
    if (facesUi.same < FACES_MAX_SAME) facesUi.timer = setTimeout(facesAsk, FACES_WAIT_MS);
  }

  async function facesAsk() {
    facesUi.timer = null;
    if (!ovGridActive()) return;  /* coming back to the grid draws the head, which asks again */
    const asked = state.data;
    let faces = null;
    try {
      faces = (await requestServer(ovBase(), "GET")).rostos;
    } catch (_e) {
      /* counts as an equal answer */
    }
    if (state.data !== asked) return facesWatch();
    const same = !faces || JSON.stringify(faces) === JSON.stringify(asked.rostos);
    facesUi.same = same ? facesUi.same + 1 : 0;
    if (faces) asked.rostos = faces;
    if (ovGridActive()) renderOvHead();
  }
  /* FACES-NOTICE-END */

  function renderOvHead() {
    const r = ovSummary();
    byId("ov-summary").textContent = r ? ovSummaryText(r) : (ov.error ? "" : "Buscando as fotos…");
    renderOvNext(r);
    const counts = ovFilterCounts();
    OV_FILTERS.forEach(function (name) {
      byId("ov-count-" + name).textContent = counts ? formatCount(counts[name]) : "…";
      const button = byId("ov-filter-" + name);
      button.classList.toggle("active", ov.filter === name);
      button.setAttribute("aria-pressed", ov.filter === name ? "true" : "false");
      if (name === "falhas") button.classList.toggle("hidden", !counts || !counts.falhas);
    });
    renderOvGroups();
    byId("ov-count").textContent = ov.loaded ? countWords(ov.total, "foto", "fotos") : "";
    const empty = ov.loaded && !ov.total && !ov.error;
    byId("ov-empty").textContent = empty ? "Nenhuma foto neste filtro." : "";
    byId("ov-empty").classList.toggle("hidden", !empty);
    byId("ov-error-text").textContent = ov.error;
    byId("ov-error").classList.toggle("hidden", !ov.error);
    facesRender();
    facesWatch();
  }

