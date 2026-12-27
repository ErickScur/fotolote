  /* ---- the grid: only the rows on screen exist, pages come as she gets to them ---- */
  function ovLoadPage(page) {
    if (ov.pages[page]) return;
    ov.pages[page] = "loading";
    const epoch = ov.epoch;
    const rest = "&offset=" + (page * OV_PAGE) + "&limit=" + OV_PAGE;
    requestServer(ovListPath(ov.group, { filter: ov.filter, rest: rest }), "GET")
      .then(function (res) {
        if (epoch !== ov.epoch) return;
        ov.pages[page] = "ok";
        const items = Array.isArray(res.itens) ? res.itens : [];
        ov.total = Number(res.total_filtrado) || 0;
        if (ov.items.length > ov.total) ov.items.length = ov.total;
        items.forEach(function (item, i) { ov.items[page * OV_PAGE + i] = item; });
        if (res.resumo) ov.summary = res.resumo;
        if (Array.isArray(res.grupos)) ov.groups = res.grupos;
        ov.loaded = true;
        ov.error = "";
        if (ovGridActive()) {
          renderOvHead();
          drawGrid();
        }
      })
      .catch(function (err) {
        if (epoch !== ov.epoch) return;
        ov.pages[page] = "failed";
        ov.error = err.message;
        if (ovGridActive()) renderOvHead();
      });
  }

  /* Asks again for what is on screen; what is already drawn stays until the new list comes. */
  function ovRefresh() {
    ++ov.epoch;
    ov.pages = {};
    ov.error = "";
  }

  function ovMarks(item) {
    const marks = [];
    if (item.referencia) {
      marks.push(["film-mark film-mark-ref", "i-star", "Foto de referência do grupo"]);
    }

    if (item.excecao) {
      marks.push(["film-mark film-mark-single", "i-pencil", "Tem ajuste só dela"]);
    }
    if (item.fora_da_gravacao) {
      marks.push(["film-mark film-mark-out", "i-close", "Fora da gravação"]);
    }
    return marks;
  }

  function ovGroupName(item) {
    return item.grupo_posicao ? "Grupo " + item.grupo_posicao : "";
  }

  function makeOvCell(plan) {
    const item = plan.item;
    const node = document.createElement("div");
    node.className = "ov-cell" + (plan.current ? " current" : "")
      + (plan.selected ? " selected" : "") + (item.miniatura ? "" : " unreadable")
      + (item.fora_da_gravacao ? " left-out" : "");
    node.id = "ov-cell-" + item.id;
    node.setAttribute("role", "option");
    node.setAttribute("data-photo", item.id);
    node.setAttribute("aria-selected", plan.selected ? "true" : "false");
    const words = plan.marks.map(function (m) { return m[2].toLowerCase(); });
    node.setAttribute("aria-label", [item.nome, ovGroupName(item)].concat(words)
      .filter(Boolean).join(", "));
    const where = ovGroupName(item) + (item.grupo_rotulo ? " · " + item.grupo_rotulo : "");
    node.title = [item.nome, where].filter(Boolean).join(" — ");
    node.style.left = plan.left + "px";
    node.style.top = plan.top + "px";
    node.style.width = ov.size + "px";
    const frame = makeEl("span", undefined, "ov-cell-photo");
    frame.style.height = plan.photoHeight + "px";
    if (item.miniatura) {
      const img = document.createElement("img");
      img.alt = "";
      img.draggable = false;
      img.setAttribute("loading", "lazy");
      /* While the grid flies past, a cell asks for nothing: its picture comes at rest. */
      if (ov.scrolling) {
        node.ovThumb = { img: img, src: item.miniatura };
      } else {
        img.src = item.miniatura;
      }
      node.ovImg = img;
      frame.appendChild(img);
      /* Changed or gone from the folder: the room stays, with the reason, never a broken icon. */
      let gone = null;
      img.addEventListener("error", function () {
        if (gone) return;
        img.classList.add("hidden");
        gone = makeEl("span", "mudou ou saiu da pasta", "film-missing");
        frame.appendChild(gone);
      });
    } else {
      frame.appendChild(makeEl("span", "não foi possível ler", "film-missing"));
      const again = makeEl("button", "Tentar ler de novo", "btn btn-quiet ov-cell-retry");
      again.type = "button";
      again.setAttribute("type", "button");
      again.addEventListener("click", function (ev) {
        if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
        ovRetryRead();
      });
      again.addEventListener("dblclick", function (ev) {
        if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
      });
      frame.appendChild(again);
    }
    if (plan.marks.length) {
      const row = makeEl("span", undefined, "film-marks");
      plan.marks.forEach(function (m) { row.appendChild(markNode(m)); });
      frame.appendChild(row);
    }
    if (plan.groupStart) frame.appendChild(makeEl("span", ovGroupName(item), "ov-cell-group"));
    if (plan.source) frame.appendChild(makeEl("span", "ajustes saem desta", "ov-cell-source"));
    node.appendChild(frame);
    node.appendChild(makeEl("span", item.nome, "ov-cell-name"));
    node.addEventListener("click", function (ev) { ovCellClick(item.id, ev); });
    node.addEventListener("dblclick", function () { ovOpenPhoto(item.id); });
    return node;
  }

  function ovMetrics() {
    const box = byId("ov-grid");
    const width = Number(box.clientWidth) || OV_WIDTH_START;
    const height = Number(box.clientHeight) || OV_HEIGHT_START;
    const cols = Math.max(1, Math.floor((width - OV_GAP) / (ov.size + OV_GAP)));
    const photoHeight = Math.round(ov.size * 0.75);
    const rowHeight = photoHeight + OV_CAPTION + OV_GAP;
    const rows = Math.ceil(ov.total / cols);
    const maxTop = Math.max(0, rows * rowHeight + OV_GAP - height);
    const top = Math.min(Math.max(Number(box.scrollTop) || 0, 0), maxTop);
    /* Spare room is shared out so the rows fill the width. */
    const step = Math.max(ov.size + OV_GAP, Math.floor((width - OV_GAP) / cols));
    return {
      box: box, height: height, cols: cols, rows: rows, top: top, maxTop: maxTop,
      photoHeight: photoHeight, rowHeight: rowHeight, step: step,
    };
  }

  function drawGrid() {
    ov.framePending = false;
    if (!ovGridActive()) return;
    const m = ovMetrics();
    ov.cols = m.cols;
    ov.rowHeight = m.rowHeight;
    const track = byId("ov-grid-track");
    track.style.height = (m.rows * m.rowHeight + OV_GAP) + "px";
    const firstRow = Math.max(0, Math.floor(m.top / m.rowHeight) - OV_ROW_MARGIN);
    const lastRow = Math.min(
      m.rows - 1, Math.ceil((m.top + m.height) / m.rowHeight) + OV_ROW_MARGIN
    );
    const first = firstRow * m.cols;
    const last = Math.min(ov.total - 1, (lastRow + 1) * m.cols - 1);
    const plan = [];
    const wantedPages = {};
    if (!ov.total) wantedPages[0] = true;
    for (let i = first; i <= last; i += 1) {
      wantedPages[Math.floor(i / OV_PAGE)] = true;
      const item = ov.items[i];
      if (!item) continue;
      const before = i > 0 ? ov.items[i - 1] : null;
      const groupStart = Boolean(item.grupo_posicao)
        && (i === 0 || Boolean(before && before.grupo_id !== item.grupo_id));
      const current = item.id === state.selectedPhotoId;
      const selected = sel.ids.has(item.id);
      /* The photo the adjustments are copied from, when there is somewhere to copy to. */
      const source = current && sel.ids.size > (selected ? 1 : 0);
      const marks = ovMarks(item);
      const left = OV_GAP + (i % m.cols) * m.step;
      const top = OV_GAP + Math.floor(i / m.cols) * m.rowHeight;
      plan.push({
        item: item, current: current, selected: selected, marks: marks, groupStart: groupStart,
        left: left, top: top, photoHeight: m.photoHeight, source: source,
        signature: [
          i, item.id, item.revisao, item.miniatura, item.nome, current ? 1 : 0,
          selected ? 1 : 0, groupStart ? item.grupo_posicao : 0, left, top, ov.size, source ? 1 : 0,
          marks.map(function (x) { return x[1]; }).join(""),
          (item.avisos_pendentes || []).join("/"),
        ].join("|"),
      });
    }
    Object.keys(wantedPages).forEach(function (page) { ovLoadPage(Number(page)); });
    const drawn = plan.map(function (x) { return x.signature; }).join("\n");
    if (drawn === ov.drawn) return;
    ov.drawn = drawn;
    const kept = new Map();
    track.innerHTML = "";
    plan.forEach(function (x) {
      const old = ov.nodes.get(x.item.id);
      const node = old && old.signature === x.signature ? old.node : makeOvCell(x);
      kept.set(x.item.id, { signature: x.signature, node: node });
      track.appendChild(node);
    });
    /* A picture still on its way for a cell that left the screen is given up. */
    ov.nodes.forEach(function (old, id) {
      const img = old.node.ovImg;
      if (!kept.has(id) && img && img.complete === false) img.removeAttribute("src");
    });
    ov.nodes = kept;
    const openId = state.selectedPhotoId;
    m.box.setAttribute("aria-activedescendant", kept.has(openId) ? "ov-cell-" + openId : "");
  }

  const OV_THUMB_WAIT = 150;

  function ovThumbsNow() {
    ov.thumbTimer = null;
    ov.scrolling = false;
    ov.nodes.forEach(function (entry) {
      const waiting = entry.node.ovThumb;
      if (!waiting) return;
      entry.node.ovThumb = null;
      waiting.img.src = waiting.src;
    });
  }

  function ovScrolled() {
    ov.scrolling = true;
    if (ov.thumbTimer) clearTimeout(ov.thumbTimer);
    ov.thumbTimer = setTimeout(ovThumbsNow, OV_THUMB_WAIT);
    scheduleOvDraw();
  }

  function scheduleOvDraw() {
    if (typeof requestAnimationFrame !== "function") {
      drawGrid();
      return;
    }
    if (ov.framePending) return;
    ov.framePending = true;
    requestAnimationFrame(drawGrid);
  }

  function renderOverview() {
    renderFilmstrip();
    if (!ov.shown) {
      ov.shown = true;
      ovRefresh();
    }
    renderOvHead();
    drawGrid();
  }

  /* Decides what step 2 shows: every photo side by side, or one photo on the bench. */
  function ovSyncView() {
    const grid = ovGridActive();
    byId("overview").classList.toggle("hidden", !grid);
    byId("step2-bench").classList.toggle("hidden", grid);
    byId("btn-view-grid").setAttribute("aria-pressed", grid ? "true" : "false");
    byId("btn-view-photo").setAttribute("aria-pressed", grid ? "false" : "true");
    if (!grid) ov.shown = false;
    offerViewShown(grid);  /* F09 */
    return grid;
  }

  function ovSetView(view) {
    if (!state.data || !state.sessionId || navLocked()) return;
    ov.view = view === "foto" ? "foto" : "grade";
    setStep(2);
  }

  function ovSetActive(id) {
    if (photosMap()[id]) {
      selectPhoto(id);
      return;
    }
    state.selectedPhotoId = id;
    renderAll();
  }

  function ovOpenPhoto(id) {
    const photo = photosMap()[id];
    if (!photo || !photo.readable) {
      showBanner("Não foi possível ler esta foto, por isso ela não abre. "
        + "Confira se a pasta das fotos está ligada e use \"Tentar ler de novo\".");
      return;
    }
    autosaveFlush();
    selCollapse(id);
    syncPhotoContext(photo, true);
    ovSetView("foto");
  }

  function ovOpenCurrent() {
    const photo = currentPhoto();
    if (photo && !photo.readable) {
      ovOpenPhoto(photo.id);
      return;
    }
    if (photo) selCollapse(photo.id);
    ovSetView("foto");
  }

  function ovCellClick(id, ev) {
    if (ev && ev.shiftKey) {
      ovSelectRange(sel.anchor || state.selectedPhotoId || id, id);
      return;
    }
    if (ev && (ev.ctrlKey || ev.metaKey)) {
      selToggle(id);
      ovRepaintSelection();
      return;
    }
    selCollapse(id);
    ovSetActive(id);
  }

  function ovReveal(index) {
    const m = ovMetrics();
    const top = OV_GAP + Math.floor(index / m.cols) * m.rowHeight;
    let next = m.top;
    if (top < m.top) {
      next = top - OV_GAP;
    } else if (top + m.rowHeight > m.top + m.height) {
      next = top + m.rowHeight - m.height;
    }
    m.box.scrollTop = Math.min(Math.max(next, 0), m.maxTop);
  }

  function ovMove(delta, edge) {
    if (!ov.total) return;
    const at = ov.items.findIndex(function (it) { return it && it.id === state.selectedPhotoId; });
    let target = at < 0 ? 0 : Math.min(Math.max(at + delta, 0), ov.total - 1);
    if (edge) target = edge === "end" ? ov.total - 1 : 0;
    const item = ov.items[target];
    if (!item) return;
    selCollapse(item.id);
    ovReveal(target);
    ovSetActive(item.id);
  }

  function ovSetFilter(name, group) {
    if (name !== ov.filter || (group || null) !== ov.group) selDropForList();
    ov.filter = name;
    ov.group = group || null;
    ov.items = [];
    ov.total = 0;
    ov.loaded = false;
    byId("ov-grid").scrollTop = 0;
    ovRefresh();
    renderOvHead();
    drawGrid();
  }

  /* Keys of the grid and of the selection. True when the key was dealt with here. */
  function ovHandleKey(ev, tag) {
    if (!state.data || !state.sessionId || stacksMode()) return false;
    if (state.currentStep !== 2 && state.currentStep !== 3) return false;
    const key = String(ev.key || "");
    const lower = key.toLowerCase();
    const typing = tag === "input" || tag === "select" || tag === "textarea";
    const kind = String((ev.target && ev.target.type) || "").toLowerCase();
    /* Only where there is text to select does Ctrl+A stay with the field. */
    const writing = tag === "textarea"
      || (tag === "input" && ["range", "checkbox", "radio", "button"].indexOf(kind) < 0);
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
      if (lower !== "a" || writing) return false;
      ev.preventDefault();
      ovSelectAll();
      return true;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || typing) return false;
    const grid = ovGridActive();
    if (key === "Escape") {
      if (sel.ids.size > 1 || (grid && sel.ids.size)) {
        ev.preventDefault();
        selClear();
        return true;
      }
      if (state.currentStep === 2 && !grid) {
        ev.preventDefault();
        ovSetView("grade");
        return true;
      }
      return grid;
    }
    if (lower === "g") {
      ev.preventDefault();
      if (!grid) ovSetView("grade");
      return true;
    }
    if (lower === "e") {
      ev.preventDefault();
      if (grid || state.currentStep === 3) ovOpenCurrent();
      return true;
    }
    if (!grid) return false;
    if (key === "Enter") {
      ev.preventDefault();
      ovOpenCurrent();
    } else if (key === "ArrowRight" || key === "ArrowLeft") {
      ev.preventDefault();
      ovMove(key === "ArrowRight" ? 1 : -1);
    } else if (key === "ArrowDown" || key === "ArrowUp") {
      ev.preventDefault();
      ovMove(key === "ArrowDown" ? ov.cols : -ov.cols);
    } else if (key === "Home" || key === "End") {
      ev.preventDefault();
      ovMove(0, key === "End" ? "end" : "start");
    }
    if (lower === "x") {
      ev.preventDefault();
      if (ev.repeat) return true;  /* a key held down counts once */
      /* One photo goes the way of the open one: it does not spend an undo of many. */
      if (sel.ids.size > 1) ovLeaveSelected();
      else toggleLeaveOutCurrent(sel.ids.values().next().value);
    }
    return true;
  }

  /* Called whenever the program sends the whole ensaio again. */
  function ovAfterIngest() {
    if (ov.sessionId !== state.sessionId) {
      ov.sessionId = state.sessionId;
      workResume();  /* ANDAMENTO-LONGO */
      ov.view = "grade";
      ov.filter = "todas";
      ov.group = null;
      ov.items = [];
      ov.total = 0;
      ov.summary = null;
      ov.groups = [];
      ov.loaded = false;
      ov.drawn = "";
      ov.nodes = new Map();
      sel.ids = new Set();
      sel.anchor = null;
      autosaveReset();
      ov.heirs = null;  /* F31 */
      offerReset();  /* F09 */
    }
    regroupFollowFilter();  /* F31 */
    auto.touched = null;
    if (auto.failed.size) {
      /* The program answered: the adjustments that failed go again, with the values they had. */
      autosaveRetryAll();
    }
    ov.shown = false;
    if (sel.ids.size) {
      const map = photosMap();
      sel.ids = new Set(Array.from(sel.ids).filter(function (id) { return Boolean(map[id]); }));
    }
    if (!ov.keepResult) ovHideResult();
    ov.keepResult = false;
  }

  /* RELOGIO-BEGIN: one photo of each camera, taken at the same moment, sets the order (F66).
     She sees the program's preview first; nothing is written without her yes. */
  /* The two marked photos, or null when they are not two readable ones of two cameras. */
  function clockPair() {
    if (sel.ids.size !== 2) return null;
    const ids = Array.from(sel.ids);
    const map = photosMap();
    const a = map[ids[0]];
    const b = map[ids[1]];
    return a && b && a.readable && b.readable && a.camera !== b.camera ? ids : null;
  }

  /* The bar of the marked ones is drawn elsewhere: this button follows it. */
  const clockBarBefore = renderSelectionBar;
  renderSelectionBar = function () {
    clockBarBefore();
    byId("btn-clock").classList.toggle("hidden", !clockPair());
    byId("btn-clock").disabled = ov.busy || longWork.on;
  };

  /* Still the ensaio and the two photos she asked about, still in front of her. */
  function clockStill(sid, pair) {
    const now = clockPair();
    return sid === state.sessionId && selBarShown() && Boolean(now)
      && pair.every(function (id) { return now.indexOf(id) >= 0; });
  }

  function clockAsk(sid, pair, apply) {
    return requestServer("/api/sessions/" + encodeURIComponent(sid) + "/clock", "POST",
      { fotos: pair, aplicar: apply });
  }

  /* The photo she was on stays in sight, wherever the new order took it. */
  async function clockReveal(id) {
    const epoch = ov.epoch;
    const order = await ovFetchIds(ov.filter, ov.group);
    if (epoch !== ov.epoch || !ovGridActive() || order.indexOf(id) < 0) return;
    ovReveal(order.indexOf(id));
    drawGrid();
  }

  async function clockApply(sid, pair) {
    if (ov.busy || longWork.on) return;
    if (!clockStill(sid, pair)) {
      if (sid === state.sessionId) {
        showBanner("As fotos marcadas mudaram, então a ordem não mudou.");
      }
      return;
    }
    ovSetBusy(true);
    try {
      const res = await clockAsk(sid, pair, true);
      if (sid !== state.sessionId) return;
      const open = state.selectedPhotoId;
      const seen = ovGridActive() && ov.nodes.has(open);
      /* Undo is offered only when the program says there is this to undo. */
      ovShowResult(res.texto, !/Desfazer/.test(res.texto));
      ingestSessionState(res.state);
      if (seen) await clockReveal(open);
    } catch (err) {
      if (sid !== state.sessionId) return;
      showBanner(err.message);
      /* No clear answer: the screen goes back to what the program has. */
      if (!err.saved && !(err.status >= 400 && err.status < 500)) {
        await saveReload(sid).catch(function () { /* the failure is already on screen */ });
      }
    } finally {
      ovSetBusy(false);
    }
  }

  async function clockPreview() {
    const pair = clockPair();
    if (ov.busy || longWork.on || !state.sessionId || !pair) return;
    const sid = state.sessionId;
    sumCancel();  /* one question at a time over the marked ones */
    ovSetBusy(true);
    try {
      autosaveFlush();
      await autosaveIdle();
      if (!clockStill(sid, pair)) return;
      const found = await clockAsk(sid, pair, false);
      /* Another question may have opened meanwhile: it is not written over. */
      if (!clockStill(sid, pair) || !byId("group-modal").classList.contains("hidden")) return;
      ovOpenModal("Mesmo momento", found.texto, "",
        function () { return clockApply(sid, pair); }, "Acertar a ordem");
    } catch (err) {
      if (sid === state.sessionId) showBanner(err.message);
    } finally {
      ovSetBusy(false);
      focusAfter(byId("btn-clock"));  /* does nothing while the question is open */
    }
  }

  byId("btn-clock").addEventListener("click", clockPreview);
  /* Enter is the button's own, even with the bar of the sum open. */
  byId("btn-clock").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") ev.stopPropagation();
  });
  /* RELOGIO-END */

  (function wireOverview() {
    const stored = parseInt(readStored(OV_SIZE_KEY), 10);
    if (stored >= OV_SIZE_MIN && stored <= OV_SIZE_MAX) ov.size = stored;
    byId("ov-size").value = String(ov.size);
    byId("ov-size").addEventListener("input", function () {
      const value = parseInt(byId("ov-size").value, 10) || OV_SIZE_START;
      ov.size = Math.min(OV_SIZE_MAX, Math.max(OV_SIZE_MIN, value));
      writeStored(OV_SIZE_KEY, String(ov.size));
      drawGrid();
    });
    OV_FILTERS.forEach(function (name) {
      byId("ov-filter-" + name).addEventListener("click", function () {
        ovSetFilter(name, ov.group);
      });
    });
    byId("ov-group").addEventListener("change", function () {
      ovSetFilter(ov.filter, byId("ov-group").value || null);
    });
    byId("ov-grid").addEventListener("scroll", ovScrolled);
    window.addEventListener("resize", scheduleOvDraw);
    byId("btn-ov-retry").addEventListener("click", function () {
      ovRefresh();
      renderOvHead();
      drawGrid();
    });
    byId("btn-view-grid").addEventListener("click", function () { ovSetView("grade"); });
    byId("btn-view-photo").addEventListener("click", ovOpenCurrent);
    byId("btn-bench-grid").addEventListener("click", function () { ovSetView("grade"); });
    byId("btn-ov-attention").addEventListener("click", function () {
      ovSetFilter("falhas", null);
    });
    byId("btn-ov-stacks").addEventListener("click", function () {
      setStep(3);
      byId("stacks-title").focus();  /* the button she used left with its screen */
    });
    byId("btn-stacks-back").addEventListener("click", function () {
      leaveStacks();
      ov.view = "grade";
      setStep(2);
      byId("ov-grid").focus();  /* the button she used left with its screen */
    });
    byId("btn-leave-out").addEventListener("click", function () { toggleLeaveOutCurrent(); });
    byId("btn-follow-group").addEventListener("click", followGroupAgain);
    byId("btn-ov-export").addEventListener("click", function () { setStep(4); });
    byId("btn-sel-apply").addEventListener("click", ovApplyToSelection);
    byId("btn-sel-leave").addEventListener("click", ovLeaveSelected);
    byId("btn-sel-group").addEventListener("click", ovSelectGroup);
    byId("btn-sel-clear").addEventListener("click", selClear);
    byId("sel-apply-mode").addEventListener("change", function () {
      /* Its own choice: the one of "Aplicar a este grupo" is not changed out of her sight. */
      sel.mode = byId("sel-apply-mode").value === "copiar" ? "copiar" : "adaptar";
      renderSelectionBar();  /* adapting is off while a long work runs, copying is not */
    });
    byId("btn-bulk-undo").addEventListener("click", function () {
      ovHideResult();
      performUndo();
    });
    byId("btn-bulk-close").addEventListener("click", ovHideResult);
    byId("btn-ov-redo-auto").addEventListener("click", ovRedoAutomatic);
    byId("btn-long-work-stop").addEventListener("click", workStop);
    byId("btn-ov-retry-read").addEventListener("click", ovRetryRead);
    renderAutosaveStatus();
  })();
  /* OVERVIEW-UI-END */

  /* F35-BEGIN: operational reading failures only. */
  const READ_FAILURE = "Falha de leitura";
  function pendingAlerts(photo) {
    return photo && (photo.readable === false || (photo.alerts || []).includes(READ_FAILURE))
      ? [READ_FAILURE] : [];
  }
  function needsAttention(photo) { return pendingAlerts(photo).length > 0; }
  function keptInAlertFilter() { return false; }
  function attentionCount(groupId) {
    return ((state.data && state.data.photos) || []).filter(function (p) {
      return needsAttention(p) && (!groupId || p.group_id === groupId);
    }).length;
  }
  function groupPendingCount() { return 0; }
  function alertsHoldMessage() { return ""; }
  function renderAttention() {
    const pill = byId("attention-indicator");
    if (pill) pill.classList.add("hidden");
  }
  function renderAlertsCard() {
    [2, 3].forEach(function (step) {
      const section = byId("sec-alerts-" + step);
      const box = byId("alerts-card-" + step);
      if (!section || !box) return;
      const photo = step === 3 ? visibleStepPhoto() : currentPhoto();
      const failed = photo && needsAttention(photo);
      section.classList.toggle("hidden", !failed);
      box.innerHTML = "";
      if (!failed) return;
      section.open = true;
      byId("alerts-title-" + step).textContent = "Falha de leitura";
      box.appendChild(makeEl("p", "O programa não conseguiu abrir este arquivo."));
      const button = makeEl("button", "Tentar novamente", "btn btn-secondary");
      button.type = "button";
      button.addEventListener("click", async function () {
        button.disabled = true;
        const sid = state.sessionId;
        try {
          const result = await requestServer("/api/sessions/" + encodeURIComponent(sid)
            + "/photos/" + encodeURIComponent(photo.id) + "/retry-read", "POST", {});
          if (sid !== state.sessionId) return;
          if (result.state) ingestSessionState(result.state);
          else box.appendChild(makeEl("p", result.texto || "Não foi possível ler o arquivo."));
        } catch (err) {
          if (sid === state.sessionId) box.appendChild(makeEl("p", err.message));
        } finally { button.disabled = false; }
      });
      box.appendChild(button);
    });
  }
  /* F35-END */

  /* A photo that came back (or left again) is shown to her, or at least named. */
  function undoShow(was) {
    const map = photosMap();
    const changed = screenOrder().filter(function (id) {
      return map[id] && was.has(id) && Boolean(map[id].left_out) !== was.get(id);
    });
    if (!changed.length) {
      showBanner("Última alteração desfeita.");
      return;
    }
    const photo = map[changed[0]];
    if (state.currentStep === 2 && !crop.open && !applyUi.busy
        && (!ovGridActive() || ovShows(photo))) {
      showPhoto(photo.id);
    }
    showBanner("Última alteração desfeita: " + photo.filename
      + (changed.length > 1 ? " e mais " + formatCount(changed.length - 1) : "")
      + (photo.left_out ? " fora da gravação." : " de volta à gravação."));
  }

  function undoRefused() {
    const warned = leftOutWarned();
    const text = (warned ? leftOutFailed.text : "A marcação anterior não foi guardada.")
      + " Nada foi desfeito.";
    if (warned) leftOutFailed.text = text;
    showBanner(text);
  }

  /* Takes its turn in the same line as her other keys: what she pressed after it goes after. */
  async function performUndo() {
    autosaveFlush();
    const sid = state.sessionId;
    if (!sid || !state.data || exportInFlight()) return;
    const before = lineLast && !lineLast.done ? lineLast : null;
    const job = lineAdd({ undo: true });
    try {
      const done = await autosaveAfter(async function () {
        if (!lineTake(job) || sid !== state.sessionId) return;
        if (before && before.failed) {
          undoRefused();
          return;
        }
        if (!state.data.summary.can_undo || exportInFlight()) return;
        const was = new Map(state.data.photos.map(function (p) {
          return [p.id, Boolean(p.left_out)];
        }));
        const updated = await requestServer(
          "/api/sessions/" + encodeURIComponent(sid) + "/undo", "POST", {}, lineKept({})
        );
        return { was: was, updated: updated };
      });
      /* Runs before the next in the line starts, and no longer counts as a save on its way. */
      if (!done || sid !== state.sessionId) return;
      ingestSessionState(done.updated);
      afterUndoStacks();
      undoShow(done.was);
    } catch (err) {
      showBanner(err.message);
    }
  }

