  /* F31-BEGIN: "Juntar grupos parecidos". Comparing only reads; the groups change when she
     confirms the preview. Every answer is matched to the question that is still on screen. */
  const REGROUP_POLL_MS = 1000;
  const REGROUP_MAX_POLL_ERRORS = 5;
  const REGROUP_STOPPED = "Parei a comparação. Nada mudou.";
  const REGROUP_CHANGED = "Você mudou a opção. Compare de novo.";
  const REGROUP_GONE = "A comparação foi interrompida. Compare de novo.";
  const REGROUP_RETRY = " Clique em Juntar grupos para tentar de novo. Deixar como está desiste "
    + "de juntar.";
  const REGROUP_NAMED = 4;  /* groups of a union named one by one; more than this, as ranges */
  /* phase: idle, working, ready, failed or stale. seq changes when the question changes. */
  const regroup = {
    sid: null, phase: "idle", status: null, message: "", seq: 0, timer: null, errors: 0,
    tail: Promise.resolve(), applying: false, sent: false, drawn: null, urls: [], queue: [],
    loading: 0, epoch: 0,
  };

  function regroupPath(sid, action) {
    return "/api/sessions/" + encodeURIComponent(sid) + "/regroup" + (action || "");
  }

  function regroupPreview() {
    return regroup.phase === "ready" ? regroup.status.previa : null;
  }

  function regroupUnions() {
    const preview = regroupPreview();
    return preview ? preview.unioes : [];
  }

  /* Start and stop go one after the other: a stop never overtakes the start it stops. */
  function regroupInTurn(job) {
    regroup.tail = regroup.tail.then(job).catch(function () {});
  }

  function regroupCancel(sid) {
    regroupInTurn(function () { return requestServer(regroupPath(sid, "/cancel"), "POST", {}); });
  }

  function regroupForget() {
    ++regroup.seq;
    if (regroup.timer) clearTimeout(regroup.timer);
    regroup.timer = null;
  }

  function regroupSet(phase, message, focusId) {
    regroup.phase = phase;
    regroup.message = message;
    regroupRender();
    if (focusId && f34.win === "regroup") byId(focusId).focus();
  }

  function regroupOpen(opener) {
    if (!state.sessionId) return;
    regroupForget();
    regroup.sid = state.sessionId;
    regroup.status = null;
    byId("chk-regroup-cameras").checked = false;
    regroupSet("idle", "");
    f34Open("regroup", opener);
  }

  /* Leaving the window leaves the comparison too, unless her confirmation is on its way. One
     that failed is given up with it: "Tentar novamente" must never join what she refused. */
  function regroupClosed() {
    const sid = regroup.sid;
    const path = regroupPath(sid, "/apply");
    const waiting = saveUi.failed.some(function (job) { return job.path === path; });
    const held = regroup.phase === "working" || regroup.phase === "ready";
    regroupForget();
    if (held && !(regroup.applying && regroup.sent)) regroupCancel(sid);
    if (waiting) {
      regroupDropFailure(path);
      /* the answer may have been lost after the groups were joined: show what is true */
      saveReload(sid).catch(function (err) { showBanner(err.message); });
    }
    regroup.phase = "idle";
    regroup.status = null;
    regroupClearList();
  }

  /* Her own way out. With the union on its way there is none: it can no longer be left out. */
  function regroupLeave() {
    if (!(regroup.applying && regroup.sent)) f34Close();
  }

  function regroupTake(body) {
    regroup.errors = 0;
    regroup.status = body;
    if (body.estado === "calculando") {
      regroupSet("working", body.texto);
      regroup.timer = setTimeout(regroupPoll, REGROUP_POLL_MS);
    } else if (body.estado === "pronta" && body.previa) {
      regroupSet("ready", body.texto, "btn-regroup-keep");
    } else {
      regroupSet("failed", body.estado === "falhou" ? body.texto : REGROUP_GONE,
        "btn-regroup-compare");
    }
  }

  function regroupStart() {
    if (regroup.applying || regroup.phase === "working") return;
    regroupForget();
    const seq = regroup.seq;
    const path = regroupPath(regroup.sid);
    const body = { cameras: Boolean(byId("chk-regroup-cameras").checked) };
    regroup.status = null;
    regroup.errors = 0;
    regroupSet("working", "Começando a comparação…", "btn-regroup-stop");
    regroupInTurn(async function () {
      if (seq !== regroup.seq) return;
      try {
        let answer;
        try {
          answer = await requestServer(path, "POST", body);
        } catch (err) {
          if (err.status !== 409) throw err;
          /* a comparison left over (the page was reloaded): hers starts with her own box */
          await requestServer(path + "/cancel", "POST", {});
          if (seq !== regroup.seq) return;
          answer = await requestServer(path, "POST", body);
        }
        if (seq === regroup.seq) regroupTake(answer);
      } catch (err) {
        if (seq === regroup.seq) regroupSet("failed", err.message, "btn-regroup-compare");
      }
    });
  }

  async function regroupPoll() {
    regroup.timer = null;
    const seq = regroup.seq;
    try {
      const body = await requestServer(regroupPath(regroup.sid), "GET");
      if (seq === regroup.seq) regroupTake(body);
    } catch (err) {
      if (seq !== regroup.seq) return;
      regroup.errors += 1;
      if (regroup.errors < REGROUP_MAX_POLL_ERRORS) {
        regroup.timer = setTimeout(regroupPoll, REGROUP_POLL_MS);
      } else {
        regroupSet("failed", err.message, "btn-regroup-compare");
      }
    }
  }

  function regroupStop() {
    if (regroup.phase !== "working") return;
    regroupForget();
    regroupCancel(regroup.sid);
    regroupSet("idle", REGROUP_STOPPED, "btn-regroup-compare");
  }

  function regroupOptionChanged() {
    if (regroup.phase !== "ready") return;
    regroupForget();
    regroupCancel(regroup.sid);
    regroup.status = null;
    regroupSet("idle", REGROUP_CHANGED);
  }

  function regroupDropFailure(path) {
    saveUi.failed = saveUi.failed.filter(function (job) { return job.path !== path; });
    saveRender();
    renderAutosaveStatus();
  }

  async function regroupApply() {
    if (regroup.applying || !regroupUnions().length) return;
    const sid = regroup.sid;
    const seq = regroup.seq;
    const plan = regroupPreview().plano;
    const text = regroup.status.texto;
    const path = regroupPath(sid, "/apply");
    const stillAsked = function () { return seq === regroup.seq && f34.win === "regroup"; };
    let focusId = null;
    regroup.applying = true;
    regroup.sent = false;
    regroupSet("ready", "Juntando os grupos…");
    try {
      autosaveFlush();
      await autosaveIdle();
      if (seq !== regroup.seq || sid !== state.sessionId) return;
      regroup.sent = true;
      regroupRender();
      byId("regroup-list").focus();  /* both buttons went grey: the keyboard stays in the window */
      const res = await requestServer(path, "POST", { plano: plan });
      regroupDropFailure(path);
      if (stillAsked()) {
        regroup.phase = "idle";
        f34Close();
      }
      if (sid !== state.sessionId) return;
      ingestSessionState(res.state);
      showBanner(res.texto);
    } catch (err) {
      if (sid !== state.sessionId) return;
      const waiting = saveUi.failed.some(function (job) { return job.path === path; });
      if (err.saved) {  /* written; the ensaio was already read again */
        if (stillAsked()) {
          regroup.phase = "idle";
          f34Close();
        }
        showBanner(err.message);
      } else if (err.status === 409) {
        regroupDropFailure(path);
        if (stillAsked()) {
          regroup.status = null;
          regroupSet("stale", err.message);
          focusId = "btn-regroup-compare";
        } else {
          showBanner(err.message);
        }
        try {
          await saveReload(sid);  /* the groups on screen may be the old ones */
        } catch (_e) {
          /* the words above already ask her to compare again */
        }
      } else if (stillAsked()) {
        regroupSet("ready", err.message + (waiting ? REGROUP_RETRY : ""));
        focusId = "btn-regroup-apply";
      } else {
        showBanner(err.message || text);
      }
    } finally {
      regroup.applying = false;
      regroup.sent = false;
      regroupRender();
      if (focusId && stillAsked()) byId(focusId).focus();  /* now that they are enabled again */
    }
  }

  function regroupClearList() {
    ++regroup.epoch;
    regroup.drawn = null;
    regroup.queue = [];
    regroup.loading = 0;
    regroup.urls.forEach(function (url) { URL.revokeObjectURL(url); });
    regroup.urls = [];
    byId("regroup-list").innerHTML = "";
  }

  /* The same small pictures of the strip, a few at a time. */
  function regroupLoadThumbs() {
    const epoch = regroup.epoch;
    while (regroup.loading < STRIP_THUMB_PARALLEL && regroup.queue.length) {
      const job = regroup.queue.shift();
      regroup.loading += 1;
      fetch(thumbPath(job.id, job.rev, strip.smallThumbs), {
        headers: { "X-Fotolote-Token": authKey }, priority: "low",
      }).then(function (resp) {
        return resp.ok ? resp.blob() : null;
      }).then(function (blob) {
        if (!blob || epoch !== regroup.epoch) return;
        const url = URL.createObjectURL(blob);
        regroup.urls.push(url);
        job.img.src = url;
      }).catch(function () {
        /* the words under the picture still say which one it is */
      }).then(function () {
        if (epoch !== regroup.epoch) return;
        regroup.loading -= 1;
        regroupLoadThumbs();
      });
    }
  }

  function regroupText(tag, className, words) {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = words;
    return el;
  }

  function regroupJoinWords(words) {
    const last = words[words.length - 1];
    return words.length > 1 ? words.slice(0, -1).join(", ") + " e " + last : last;
  }

  /* "Grupo 2 (1 foto) e Grupo 3 (4 fotos)", or "15 grupos (1 a 9, 12 a 16 e 20)". */
  function regroupNames(from) {
    if (from.length <= REGROUP_NAMED) {
      return regroupJoinWords(from.map(function (g) {
        return "Grupo " + g.numero + " (" + countWords(g.fotos, "foto", "fotos") + ")";
      }));
    }
    const runs = [];
    from.map(function (g) { return g.numero; }).sort(function (a, b) { return a - b; })
      .forEach(function (n) {
        const run = runs[runs.length - 1];
        if (run && run[1] === n - 1) run[1] = n;
        else runs.push([n, n]);
      });
    const words = [];
    runs.forEach(function (run) {
      if (run[1] - run[0] > 1) words.push(run[0] + " a " + run[1]);
      else for (let n = run[0]; n <= run[1]; n += 1) words.push(String(n));
    });
    return from.length + " grupos (" + regroupJoinWords(words) + ")";
  }

  function regroupLine(union) {
    const line = document.createElement("li");
    line.className = "regroup-union";
    const names = regroupNames(union.de);
    line.appendChild(regroupText("strong", "regroup-from",
      names + " viram um grupo de " + countWords(union.fotos, "foto", "fotos")));
    line.appendChild(regroupText("span", "regroup-why", union.motivo));
    if (union.cameras.length > 1) {
      line.appendChild(regroupText("span", "regroup-why",
        "Câmeras: " + union.cameras.join(" e ")));
    }
    const row = document.createElement("div");
    row.className = "regroup-thumbs";
    const map = photosMap();
    [[union.tipica, "Típica"], [union.escura, "Mais escura"], [union.clara, "Mais clara"]]
      .forEach(function (pick) {
        const id = pick[0];
        if (!id) return;
        const figure = document.createElement("figure");
        const img = document.createElement("img");
        img.setAttribute("alt", pick[1] + (map[id] ? ": " + map[id].filename : ""));
        figure.appendChild(img);
        figure.appendChild(regroupText("figcaption", "", pick[1]));
        row.appendChild(figure);
        regroup.queue.push({ img: img, id: id, rev: map[id] && map[id].recipe_revision_id });
      });
    line.appendChild(row);
    return line;
  }

  function regroupRender() {
    const preview = regroupPreview();
    const unions = regroupUnions();
    const working = regroup.phase === "working";
    const show = function (id, on) { byId(id).classList.toggle("hidden", !on); };
    saveSetText(byId("regroup-status"), regroup.message);
    show("regroup-bar", working);
    if (working) {
      const total = regroup.status ? Number(regroup.status.total) || 0 : 0;
      const pct = total
        ? Math.min(100, Math.round(Number(regroup.status.feitas) * 100 / total)) : 0;
      byId("regroup-bar").setAttribute("aria-valuenow", String(pct));
      byId("regroup-bar-fill").style.width = pct + "%";
    }
    const alone = Boolean(preview) && preview.sozinhas_antes !== preview.sozinhas_depois;
    byId("regroup-alone").textContent = alone
      ? "Fotos sozinhas em um grupo: hoje " + formatCount(preview.sozinhas_antes) + ", depois "
        + formatCount(preview.sozinhas_depois) + "." : "";
    show("regroup-alone", alone);
    show("regroup-list", unions.length > 0);
    if (!unions.length) {
      if (regroup.drawn !== null) regroupClearList();
    } else if (regroup.drawn !== preview.plano) {
      regroupClearList();
      regroup.drawn = preview.plano;
      unions.forEach(function (union) {
        byId("regroup-list").appendChild(regroupLine(union));
      });
      regroupLoadThumbs();
    }
    show("btn-regroup-stop", working);
    show("btn-regroup-compare", !working && regroup.phase !== "ready");
    byId("btn-regroup-compare").textContent =
      regroup.phase === "stale" ? "Comparar de novo" : "Comparar grupos";
    byId("btn-regroup-compare").disabled = regroup.applying;
    show("btn-regroup-apply", unions.length > 0);
    byId("btn-regroup-apply").disabled = regroup.applying;
    byId("btn-regroup-keep").disabled = regroup.applying && regroup.sent;
    byId("btn-regroup-keep").textContent = unions.length ? "Deixar como está" : "Fechar";
    byId("chk-regroup-cameras").disabled = working || regroup.applying;
  }

  /* The filtered group may be gone (joined, or brought back by Desfazer): the grid goes to the
     group that now holds its first photo, or to all of them. */
  function regroupFollowFilter() {
    const before = ov.heirs;
    ov.heirs = new Map(state.data.groups.map(function (g) { return [g.id, g.member_ids[0]]; }));
    if (!ov.group || ov.heirs.has(ov.group) || !before || !before.has(ov.group)) return;
    const photo = before.get(ov.group);
    const heir = state.data.groups.find(function (g) { return g.member_ids.indexOf(photo) >= 0; });
    ov.group = heir ? heir.id : null;
    ov.items = [];
    ov.total = 0;
    ov.loaded = false;
    byId("ov-grid").scrollTop = 0;
  }

  ["btn-regroup-left", "btn-regroup-grid"].forEach(function (id) {
    byId(id).addEventListener("click", function () { regroupOpen(id); });
  });
  byId("btn-regroup-compare").addEventListener("click", regroupStart);
  byId("btn-regroup-stop").addEventListener("click", regroupStop);
  byId("btn-regroup-apply").addEventListener("click", function () { regroupApply(); });
  byId("btn-regroup-keep").addEventListener("click", regroupLeave);
  byId("chk-regroup-cameras").addEventListener("change", regroupOptionChanged);
  /* F31-END */

  byId("btn-split-group").addEventListener("click", async function () {
    const grp = currentGroup();
    if (!grp || !state.selectedPhotoId) {
      return;
    }
    try {
      const updated = await requestServer(
        "/api/sessions/" + encodeURIComponent(state.sessionId) + "/groups/split",
        "POST",
        { group_id: grp.id, at_source_id: state.selectedPhotoId }
      );
      ingestSessionState(updated);
      showBanner("Grupo dividido a partir desta foto.");
    } catch (err) {
      showBanner(err.message);
    }
  });

  function toggleBeforeAfter() {
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable) {
      return;
    }
    loupeClose(false);  /* DETALHE: the comparison is behind it */
    if (state.currentStep === 2 && state.sideBySide) {
      state.sideBySide = false;
      byId("chk-side-by-side").checked = false;
      state.showBeforeOnly = true;
    } else {
      state.showBeforeOnly = !state.showBeforeOnly;
    }
    updateCompareLayout();
    if (state.currentStep === 3) {
      refreshViewerImages();
    }
  }

  /* The photo fills its pane: the page needs its shape to do that without distorting it. */
  ["img-before", "img-after", "img-review"].forEach(function (id) {
    const img = byId(id);
    img.addEventListener("load", function () {
      if (img.naturalWidth && img.naturalHeight && typeof img.style.setProperty === "function") {
        img.style.setProperty("--photo-ratio", String(img.naturalWidth / img.naturalHeight));
      }
    });
  });

  byId("btn-toggle-compare").addEventListener("click", toggleBeforeAfter);

  byId("chk-side-by-side").addEventListener("change", function (ev) {
    state.sideBySide = ev.target.checked;
    updateCompareLayout();
  });

