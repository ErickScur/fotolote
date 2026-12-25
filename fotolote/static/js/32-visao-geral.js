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
    const shown = selBarShown();
    byId("selection-bar").classList.toggle("hidden", !shown);
    if (!shown) return;
    const count = sel.ids.size;
    byId("sel-count").textContent = countWords(count, "foto selecionada", "fotos selecionadas");
    const source = currentPhoto();
    byId("sel-source").textContent = source ? "Foto atual: " + source.filename : "";
    const onlySource = Boolean(source) && count === 1 && sel.ids.has(source.id);
    byId("btn-sel-apply").disabled = ov.busy || !source || !source.readable || onlySource;
    byId("btn-sel-apply").textContent = selApplyLabel(source, count);
    const picked = Array.from(sel.ids).map(function (id) { return photosMap()[id]; })
      .filter(Boolean);
    const allOut = picked.length > 0 && picked.every(function (p) { return p.left_out; });
    byId("btn-sel-leave").disabled = ov.busy;
    byId("btn-sel-leave").textContent = allOut ? "Voltar a gravar" : "Não gravar";
    byId("btn-sel-group").disabled = ov.busy || !source || !source.group_id;
    byId("sel-apply-mode").value = sel.mode;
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
        "Sem detecção de rosto, o programa mede a luz pelo centro da foto. "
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
    try {
      const res = await requestServer(ovBase() + "/selection/apply", "POST", sent);
      ovShowResult(ovMovedText(res, res.texto || "Fotos ajustadas."));
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      ovWorkingFailed();
      showBanner(err.message);
    } finally {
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
      const reach = await requestServer(ovBase() + "/selection/preview-apply", "POST", body);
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
      showBanner(err.message);
    } finally {
      ovSetBusy(false);
    }
  }

  /* F26: leave the marked photos out of the recording, or put them back, in one step. */
  async function ovLeaveSelected() {
    if (ov.busy || !state.sessionId || !sel.ids.size) return;
    /* What was selected, and the sense, as on the screen when she asked. */
    const sid = state.sessionId;
    const picked = Array.from(sel.ids);
    const map = photosMap();
    const allOut = picked.every(function (id) { return map[id] && map[id].left_out; });
    autosaveFlush();
    await autosaveIdle();
    if (ov.busy || sid !== state.sessionId) return;
    const blocked = alertsHoldMessage() || picked.map(autosaveHoldMessage).find(Boolean);
    if (blocked) { showBanner(blocked); return; }
    ovSetBusy(true);
    ovWorking(picked.length);  /* TELA-RAPIDA */
    try {
      const path = ovBase() + "/left-out";
      const res = await autosaveAfter(async function () {
        const answer = await requestServer(
          path, "POST", { source_ids: picked, fora: !allOut }, { queued: true }
        );
        leftOutAdopt(sid, answer);
        if (!answer.mudaram) await leftOutReadAgain(sid, picked, !allOut);
        return answer;
      });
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
    byId("bulk-result-text").textContent = "Aplicando a " + formatCount(count) + " fotos…";
    byId("btn-bulk-undo").classList.add("hidden");
    byId("bulk-result").classList.remove("hidden");
  }

  function ovWorkingFailed() {
    if (/^Aplicando a /.test(byId("bulk-result-text").textContent)) ovHideResult();
  }
  /* TELA-RAPIDA-END */

  /* ---- redo the first automatic edit on the photos she has not touched (F22) ---- */
  const OV_REDO_TEXT = "Refazer a edição automática das fotos que eu não mexi";

  function renderOvRedo() {
    const button = byId("btn-ov-redo-auto");
    button.disabled = ov.redoing;
    button.textContent = ov.redoing ? "Refazendo…" : OV_REDO_TEXT;
  }

  async function ovRedoNow() {
    if (ov.redoing || !state.sessionId) return;
    ov.redoing = true;
    renderOvRedo();
    try {
      const res = await requestServer(ovBase() + "/redo-automatic", "POST", {});
      ovShowResult(res.texto || "A edição automática foi refeita.");
      if (res.state) ingestSessionState(res.state);
    } catch (err) {
      showBanner(err.message);
    } finally {
      ov.redoing = false;
      renderOvRedo();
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
  }

