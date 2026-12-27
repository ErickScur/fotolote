  /* TELA-RAPIDA-BEGIN: the draft can be called off, and a draft replaced by a newer one (409)
     says so instead of failing. */
  const DRAFT_REPLACED = { replaced: true };

  /* REPARO-RASCUNHO: only a slider draft (`lastCounts`) may be dropped for a newer one; the
     crop picture and the preview of an alert fix are always drawn. */
  async function requestDraftBlob(sourceId, draftControls, signal, lastCounts, sharp) {
    const path = "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/preview/" + encodeURIComponent(sourceId);
    const body = { controls: draftControls };
    if (lastCounts) body.ultimo_vale = true;
    if (sharp) body.tamanho = "detalhe";  /* MOTOR-LIGADO: the size of the zoom */
    const opts = {
      method: "POST",
      headers: {
        "X-Fotolote-Token": authKey,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    };
    if (signal) opts.signal = signal;
    const resp = await fetch(path, opts);
    if (resp.status === 409) return DRAFT_REPLACED;
    if (!resp.ok) {
      await previewRefused(resp);
      return null;
    }
    return resp.blob();
  }

  /* Pictures already seen stay in the page: the adjusted one by photo, revision and controls,
     the original by photo (it never changes). A picture asked ahead is shared, never asked
     twice. */
  const PREVIEW_CACHE_LIMIT = 12;
  const previewCache = { sessionId: null, blobs: new Map(), ahead: new Map() };

  function previewKey(photo, variant) {
    if (variant === "before") return photo.id + "|before";
    return [
      photo.id, photo.recipe_revision_id || 0, variant,
      JSON.stringify(photo.controls || {}), JSON.stringify(photo.geometria || null),
    ].join("|");
  }

  function previewCacheFor() {
    if (previewCache.sessionId !== state.sessionId) {
      previewCache.sessionId = state.sessionId;
      previewCache.blobs = new Map();
      previewCache.ahead = new Map();
    }
    return previewCache;
  }

  function previewCachePut(key, blob) {
    const c = previewCacheFor();
    c.blobs.delete(key);
    c.blobs.set(key, blob);
    while (c.blobs.size > PREVIEW_CACHE_LIMIT) c.blobs.delete(c.blobs.keys().next().value);
  }

  function previewCacheHit(key) {
    const c = previewCacheFor();
    const blob = c.blobs.get(key);
    if (!blob) return null;
    c.blobs.delete(key);
    c.blobs.set(key, blob);
    return blob;
  }

  async function previewBlob(photo, variant, signal) {
    const key = previewKey(photo, variant);
    const hit = previewCacheHit(key);
    if (hit) return hit;
    const c = previewCacheFor();
    const ahead = c.ahead.get(key);
    if (ahead) {
      const got = await ahead;
      if (got) return got;
    }
    const sid = state.sessionId;
    const blob = await fetchImageBlob(photo.id, variant, photo.recipe_revision_id, signal);
    if (blob && sid === state.sessionId) previewCachePut(key, blob);
    return blob;
  }

  /* Quietly asks for a picture she will likely want next. */
  function previewAhead(photo, variant) {
    if (!photo || !photo.readable || !state.sessionId) return;
    const key = previewKey(photo, variant);
    const c = previewCacheFor();
    if (c.blobs.has(key) || c.ahead.has(key)) return;
    const sid = state.sessionId;
    const job = fetchImageBlob(photo.id, variant, photo.recipe_revision_id, undefined, null, true)
      .then(function (blob) {
        if (blob && sid === state.sessionId) previewCachePut(key, blob);
        return blob;
      })
      .catch(function () { return null; })
      .then(function (blob) {
        if (previewCache.ahead.get(key) === job) previewCache.ahead.delete(key);
        return blob;
      });
    c.ahead.set(key, job);
  }

  /* The next and the previous photo of the line she is walking through. */
  function previewAheadNeighbours(photo) {
    if (!photo || viewerHeld) return;
    const seq = stepPhotoSequence();
    const at = seq.indexOf(photo.id);
    if (at < 0) return;
    const map = photosMap();
    [seq[at + 1], seq[at - 1]].forEach(function (id, i) {
      const other = id ? map[id] : null;
      if (!other) return;
      /* Without the small strip pictures the strip already asks for the adjusted one. */
      if (strip.smallThumbs) previewAhead(other, "after");
      /* The bench of step 2 shows the original too: the next photo gets it ahead. */
      if (i === 0 && state.currentStep === 2) previewAhead(other, "before");
    });
  }
  /* TELA-RAPIDA-END */

  async function fetchDraftImageBlob(sourceId, draftControls, signal) {
    const out = await requestDraftBlob(sourceId, draftControls, signal);
    return out === DRAFT_REPLACED ? null : out;
  }

  function formatDuration(totalSeconds) {
    const secs = Math.max(0, Math.round(totalSeconds || 0));
    const mins = Math.floor(secs / 60);
    const rem = secs % 60;
    return String(mins).padStart(2, "0") + ":" + String(rem).padStart(2, "0");
  }

  /* TELA-RAPIDA: built once per list of photos (a new state, or one photo replaced in it). */
  const photosMemo = { list: null, size: -1, map: {} };

  function photosMemoDrop() {
    photosMemo.list = null;
  }

  function photosMap() {
    const list = state.data && state.data.photos ? state.data.photos : null;
    if (list && photosMemo.list === list && photosMemo.size === list.length) return photosMemo.map;
    const map = {};
    if (list) {
      list.forEach(function (p) {
        map[p.id] = p;
      });
    }
    photosMemo.list = list;
    photosMemo.size = list ? list.length : -1;
    photosMemo.map = map;
    return map;
  }

  function currentPhoto() {
    const map = photosMap();
    return state.selectedPhotoId ? (map[state.selectedPhotoId] || null) : null;
  }

  function visibleStepPhoto() {
    if (state.currentStep === 3 && !filteredReviewPhotos().length) {
      return null;
    }
    return currentPhoto();
  }

  function currentGroup() {
    if (!state.data || !state.data.groups.length) {
      return null;
    }
    return state.data.groups.find(function (g) {
      return g.id === state.selectedGroupId;
    }) || state.data.groups[0];
  }

  function syncPhotoContext(photo, syncSliders) {
    if (!photo) {
      return;
    }
    if (state.selectedPhotoId !== photo.id) {
      draftDirty = false;
      whiteCancel();  /* CONTA-GOTAS */
    }
    state.selectedPhotoId = photo.id;
    if (photo.group_id) {
      state.selectedGroupId = photo.group_id;
    }
    if (syncSliders !== false && photo.controls) {
      populateSliders(photo.controls);
      detailPopulate(photo);  /* DETALHE */
    }
  }

  function ensureReadableStep2Photo(forceSyncSliders) {
    if (!state.data) {
      return;
    }
    const photo = currentPhoto();
    if (photo && photo.readable) {
      syncPhotoContext(photo, Boolean(forceSyncSliders));
      return;
    }
    const map = photosMap();
    const grp = currentGroup();
    let fallback = null;
    if (grp) {
      for (let i = 0; i < grp.member_ids.length; i += 1) {
        const cand = map[grp.member_ids[i]];
        if (cand && cand.readable) {
          fallback = cand;
          break;
        }
      }
    }
    if (!fallback) {
      fallback = state.data.photos.find(function (p) { return p.readable; }) || null;
    }
    if (fallback) {
      syncPhotoContext(fallback, true);
    }
  }

  function readSliders() {
    return {
      exposure_ev: parseFloat(byId("ctrl-exposure").value) || 0,
      highlights: -(parseInt(byId("ctrl-highlights").value, 10) || 0) / 100,
      shadows: (parseInt(byId("ctrl-shadows").value, 10) || 0) / 100,
      whites: (parseInt(byId("ctrl-whites").value, 10) || 0) / 100,
      blacks: (parseInt(byId("ctrl-blacks").value, 10) || 0) / 100,
      contrast: (parseInt(byId("ctrl-contrast").value, 10) || 0) / 100,
      temperature: (parseInt(byId("ctrl-temperature").value, 10) || 0) / 100,
      tint: (parseInt(byId("ctrl-tint").value, 10) || 0) / 100,
      vibrance: (parseInt(byId("ctrl-vibrance").value, 10) || 0) / 100,
      bw: Boolean(state.bw),
    };
  }

  function populateSliders(controls) {
    const c = controls || {};
    const ev = Number(c.exposure_ev || 0);
    const hiRaw = -Math.round(Number(c.highlights || 0) * 100);
    const hi = hiRaw === 0 ? 0 : hiRaw;
    const sh = Math.round(Number(c.shadows || 0) * 100);
    const wh = Math.round(Number(c.whites || 0) * 100);
    const bl = Math.round(Number(c.blacks || 0) * 100);
    const tp = Math.round(Number(c.temperature || 0) * 100);
    state.bw = Boolean(c.bw);

    byId("ctrl-exposure").value = String(ev);
    byId("out-exposure").textContent = (ev >= 0 ? "+" : "") + ev.toFixed(2);
    byId("ctrl-highlights").value = String(hi);
    byId("out-highlights").textContent = String(hi);
    byId("ctrl-shadows").value = String(sh);
    byId("out-shadows").textContent = String(sh);
    byId("ctrl-whites").value = String(wh);
    byId("out-whites").textContent = String(wh);
    byId("ctrl-blacks").value = String(bl);
    byId("out-blacks").textContent = String(bl);
    byId("ctrl-temperature").value = String(tp);
    byId("out-temperature").textContent = String(tp) + " relativo";
    ["contrast", "tint", "vibrance"].forEach(function (name) {
      const shown = String(Math.round(Number(c[name] || 0) * 100));
      byId("ctrl-" + name).value = shown;
      byId("out-" + name).textContent = shown;
    });

    const bwBtn = byId("btn-bw-toggle");
    bwBtn.setAttribute("aria-pressed", state.bw ? "true" : "false");
    bwBtn.textContent = state.bw ? "Preto e Branco: Ligado" : "Preto e Branco: Desligado";
    vibranceSync();
  }

  /* Without colour there is nothing for Vibração to do: it keeps its value, out of reach. */
  function vibranceSync() {
    byId("ctrl-vibrance").disabled = state.bw;
  }

  function scheduleDraftPreview() {
    whiteDrop();  /* CONTA-GOTAS */
    /* F25: the light controls save themselves; only a turn not yet saved holds A and R. */
    draftDirty = false;
    proposalReady = false;
    const reqSeq = ++viewerRequestSeq;
    draftRun.lastSeq = reqSeq;  /* TELA-RAPIDA */
    updateDecisionButtons();
    showBanner(draftDirty ? decisionBlockedMessage() : "");
    const photo = currentPhoto();
    draftRun.want = { photo: photo, controls: draftControls(), reqSeq: reqSeq };
    draftRun.owed = photo ? photo.id : null;
    loupeSync();  /* DETALHE */
    if (motorMove()) { draftDrop(); return; }  /* MOTOR-LIGADO: the card draws it */
    /* A steady pace: moving again never puts the next draft off, it only changes what it asks.
       With nothing on its way there is no pace to keep. */
    if (!draftDebounceTimer) {
      draftDebounceTimer = setTimeout(draftSend, draftRun.busy ? DRAFT_PACE_MS : 0);
    }
  }

  /* What waited for its turn to go to the server no longer has to. */
  function draftDrop() {
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    draftDebounceTimer = null;
    draftRun.next = null;
    draftSettled();
  }

  /* Asks for the last position wanted: light while she drags, `full` once she lets go. */
  function draftSend(full) {
    draftDebounceTimer = null;
    const want = draftRun.want;
    if (!want || !want.photo || !want.photo.readable || !state.sessionId
        || state.currentStep !== 2 || want.reqSeq !== viewerRequestSeq) {
      draftSettled();
      return;
    }
    /* DETALHE: at 100% the screen picture is out of sight; only the complete one is made. */
    if (loupe.open && full !== true) {
      draftSettled();
      return;
    }
    /* TELA-RAPIDA: one draft on its way at a time; what waits is only the last position. */
    draftRun.next = Object.assign({ nav: draftRun.nav, full: full === true }, want);
    if (!draftRun.busy) draftPump();
    else draftSettled();
  }

  /* She let go: one complete picture of where the controls are, and only one. */
  function draftRelease() {
    const photo = currentPhoto();
    if (!photo || draftRun.owed !== photo.id) return;
    draftRun.owed = null;
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    draftRun.lastSeq = viewerRequestSeq;
    draftRun.want = { photo: photo, controls: draftControls(), reqSeq: viewerRequestSeq };
    draftSend(true);
  }

  /* TELA-RAPIDA-BEGIN: drafts go one by one; a new photo or step calls off the one on its way. */
  const DRAFT_PACE_MS = 60;
  const draftRun = {
    busy: false, next: null, ctrl: null, nav: 0, lastSeq: 0, want: null, owed: null,
  };

  function draftCallOff() {
    draftRun.nav += 1;
    draftRun.owed = null;
    draftRun.next = null;
    if (draftRun.ctrl) draftRun.ctrl.abort();
    draftRun.ctrl = null;
    motor.pending = false;  /* MOTOR-LIGADO: what comes next takes the place of the canvas */
  }

  async function draftPump() {
    while (draftRun.next) {
      const job = draftRun.next;
      draftRun.next = null;
      if (job.nav !== draftRun.nav) continue;
      draftRun.busy = true;
      draftLoading += 1;
      try {
        await draftRender(job);
      } finally {
        draftLoading -= 1;
        draftRun.busy = false;
      }
    }
    draftSettled();
  }

  async function draftRender(job) {
    const photo = job.photo;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    draftRun.ctrl = ctrl;
    const sharp = motorDetail();  /* MOTOR-LIGADO */
    try {
      const blob = await requestDraftBlob(
        photo.id, job.controls, ctrl ? ctrl.signal : undefined, !job.full, sharp
      );
      if (blob === DRAFT_REPLACED || job.nav !== draftRun.nav) return;
      if (!blob && job.reqSeq !== viewerRequestSeq) return;
      /* A position she already passed still shows while the next one is on its way: only her
         moves may have happened since. Drafts go one by one, so none covers a newer one. */
      const wanted = function () {
        /* MOTOR-LIGADO: over the canvas only the complete picture of where the controls are */
        if (motor.pending && !(job.full && job.reqSeq === viewerRequestSeq)) return false;
        if (!sharp && motorDetail()) return false;  /* she zoomed: too small for the screen */
        return job.nav === draftRun.nav && state.selectedPhotoId === photo.id
          && (job.reqSeq === viewerRequestSeq || viewerRequestSeq === draftRun.lastSeq);
      };
      if (await decodeImage("after", "img-after", blob, job.reqSeq, photo.id, wanted)) {
        /* MOTOR-LIGADO-BEGIN */
        if (sharp && typeof viewerDetailArrived === "function") {
          viewerDetailArrived("after", "after");
        }
        if (job.full && job.reqSeq === viewerRequestSeq) {
          motor.pending = false;
          motorYield("after", byId("img-after"));
        }
        /* MOTOR-LIGADO-END */
        applyTransformToImages();
        if (job.reqSeq !== viewerRequestSeq) return;
        viewerBusy(false);
        proposalReady = true;
        viewerMissing("");
        updateDecisionButtons();
        if (slotPhoto.before !== photo.id) {
          /* She moved a control before the original arrived: nothing else will ask for it. */
          const saved = photosMap()[photo.id] || photo;
          /* Refused, it stays as it was: the draft just drawn is not lost for it. */
          const before = await previewBlob(saved, "before").catch(function () { return null; });
          if (before && job.reqSeq === viewerRequestSeq) {
            setSlotImage("before", byId("img-before"), before);
            slotPhoto.before = photo.id;
            applyTransformToImages();
          }
        }
      }
      /* MOTOR-LIGADO: a complete picture left out for being small is asked in the size of the
         zoom. */
      if (job.full && !sharp && motorDetail() && job.reqSeq === viewerRequestSeq
          && job.nav === draftRun.nav && !draftRun.next) draftRun.next = job;
    } catch (_err) {
      if (job.reqSeq === viewerRequestSeq && job.nav === draftRun.nav) {
        viewerBusy(false);
        clearImages();
        const words = _err.said || (originUnavailable()
          ? "Sem a pasta das fotos não dá para mostrar a foto com o ajuste. "
            + "Use Localizar pasta."
          : "Falha ao carregar a prévia. Mexa de novo no controle ou abra a foto outra vez.");
        viewerMissing(words);
        showBanner(words);
      }
    } finally {
      if (draftRun.ctrl === ctrl) draftRun.ctrl = null;
    }
  }
  /* TELA-RAPIDA-END */

  /* MOTOR-LIGADO-BEGIN: light and colour drawn on the canvas over the adjusted photo while she
     moves a control; the picture of the server takes its place when she lets go. Without the
     card, or when it fails, everything goes by the drafts of the server. */
  const MOTOR_QUIET_MS = 150;
  /* `loaded` and `asked` name the base on the card and the one on its way; `shown`: the canvas is
     on show; `pending`: it is ahead of the picture under it; `turn` counts its drawings.
     `failed`: the base of the open photo that did not come; `refusals`: times in a row the card
     did not take one (at two it is left alone until the page is loaded again). */
  const motor = {
    loaded: null, asked: null, ctrl: null, timer: null, frame: 0, shown: false, pending: false,
    turn: 0, failed: null, refusals: 0,
  };

  function motorAtivo() {
    return motor.shown;
  }

  function motorDetail() {
    return typeof viewerWantsDetail === "function" && Boolean(viewerWantsDetail());
  }

  /* What a base is good for: another photo, crop, turn, white balance or size asks another. */
  function motorKey(photo, detail) {
    return JSON.stringify([state.sessionId, photo.id, photo.geometria || null,
      (photo.controls || {}).wb || null, detail]);
  }

  function motorShow(on) {
    if (motor.shown === on) return;
    motor.shown = on;
    byId("canvas-after").classList.toggle("hidden", !on);
    if (on) viewerLayout();
  }

  function motorUsable() {
    return motor.refusals < 2 && motorGrafico.disponivel();
  }

  /* The base is asked as soon as a photo opens, without waiting for its pictures. */
  function motorSchedule() {
    if (!motorUsable()) return;
    if (motor.timer) clearTimeout(motor.timer);
    motor.timer = setTimeout(motorPrepare, MOTOR_QUIET_MS);
  }

  async function motorPrepare() {
    motor.timer = null;
    const photo = currentPhoto();
    if (state.currentStep !== 2 || stacksMode() || !photo || !photo.readable || !state.sessionId
        || motor.shown || !motorUsable()) return;
    const detail = motorDetail();
    const key = motorKey(photo, detail);
    if (motor.loaded === key || motor.asked === key || motor.failed === key) return;
    if (motor.ctrl) motor.ctrl.abort();
    motor.ctrl = typeof AbortController === "function" ? new AbortController() : null;
    motor.asked = key;
    motor.loaded = null;
    motorGrafico.soltar();  /* one base only */
    const body = { controls: draftControls() };
    if (detail) body.tamanho = "detalhe";
    try {
      const resp = await fetch("/api/sessions/" + encodeURIComponent(state.sessionId)
        + "/base/" + encodeURIComponent(photo.id), {
        method: "POST",
        headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: motor.ctrl ? motor.ctrl.signal : undefined,
      });
      if (!resp.ok) {
        motor.failed = key;
        return;
      }
      const header = JSON.parse(resp.headers.get("X-Fotolote-Base"));
      const bytes = await resp.arrayBuffer();
      const now = currentPhoto();
      if (motor.asked !== key || !now || motorKey(now, detail) !== key) return;  /* too late */
      if (!motorGrafico.carregar(byId("canvas-after"), header, bytes)) {
        motor.failed = key;
        motor.refusals += 1;
        return;
      }
      motor.refusals = 0;
      motor.loaded = key;
      if (draftRun.owed === now.id && motorMove()) draftDrop();  /* she is already moving */
    } catch (_e) {
      /* no base: the drafts of the server go on as before */
      if (motor.asked === key) motor.failed = key;  /* not one she left behind */
    } finally {
      if (motor.asked === key) motor.asked = null;
    }
  }

  /* A movement of hers. True when the card draws it on the next frame; without its base yet,
     the base is asked at once and the server draws until it comes. */
  function motorMove() {
    if (motor.timer) clearTimeout(motor.timer);
    motor.timer = null;
    if (typeof viewerPrepareCancel === "function") viewerPrepareCancel();
    const photo = currentPhoto();
    /* With no picture at all on show the canvas would have no place to lie on. */
    if (state.currentStep !== 2 || !photo || !byId("img-after").src
        || motor.loaded !== motorKey(photo, motorDetail())) {
      motor.pending = false;
      motorShow(false);
      motorPrepare();
      return false;
    }
    motor.pending = true;
    if (!motor.frame) motor.frame = requestAnimationFrame(motorFrame);
    return true;
  }

  /* One drawing a frame, always with where the controls are now. */
  function motorFrame() {
    motor.frame = 0;
    const photo = currentPhoto();
    if (!motor.pending || state.currentStep !== 2 || !photo) return;
    const key = motorKey(photo, motorDetail());
    if (motor.loaded !== key) {
      motorFail();
      return;
    }
    if (!motorGrafico.desenhar(draftControls())) {
      motor.failed = key;  /* a card that does not draw it is not given the same base again */
      motorFail();
      return;
    }
    motor.turn += 1;
    motorShow(true);
    viewerBusy(false);
    viewerMissing("");
    proposalReady = true;
    updateDecisionButtons();
  }

  /* The card gave up: the same position goes to the server. Once she let go, the complete
     picture is already asked. */
  function motorFail() {
    motor.loaded = null;
    motor.pending = false;
    motorShow(false);
    const photo = currentPhoto();
    if (!photo || !(draftRun.owed === photo.id || sumShows(photo))) return;
    draftRun.lastSeq = viewerRequestSeq;
    draftRun.want = { photo: photo, controls: draftControls(), reqSeq: viewerRequestSeq };
    draftSend();
  }

  /* A picture of the server was put under the canvas: the canvas leaves once it is painted. */
  function motorYield(slot, imgEl) {
    if (slot !== "after") return;
    motorSchedule();
    if (!motor.shown) return;
    const turn = motor.turn;
    const leave = function () {
      if (turn !== motor.turn || motor.pending) return;
      motorShow(false);
      viewerLayout();  /* the zoom looks again at what is now on show */
      motorSchedule();
    };
    const painted = typeof imgEl.decode === "function" ? imgEl.decode() : Promise.resolve();
    painted.then(leave, leave);
  }

  /* Another photo, or none: the base goes and the card gives the memory back. */
  function motorDrop() {
    if (motor.ctrl) motor.ctrl.abort();
    if (motor.timer) clearTimeout(motor.timer);
    motor.ctrl = motor.timer = motor.loaded = motor.asked = motor.failed = null;
    motor.pending = false;
    motorShow(false);
    motorGrafico.soltar();
  }

  byId("canvas-after").addEventListener("webglcontextlost", function () {
    if (motor.pending || motor.shown) motorFail();
    motor.loaded = null;
  });
  /* The zoom changes the size of the base: looked at again once she is done with it. */
  [["pane-after", "pointerup"], ["pane-after", "wheel"], ["zoom-range", "change"],
    ["btn-zoom-reset", "click"], ["btn-zoom-actual", "click"]].forEach(function (pair) {
    byId(pair[0]).addEventListener(pair[1], motorSchedule);
  });
  /* MOTOR-LIGADO-END */

  /* The viewer places every photo itself (see VIEWER-ZOOM): kept as the one name callers use. */
  function applyTransformToImages() {
    viewerLayout();
  }

  function updateCompareLayout() {
    const stage = byId("step2-stage");
    const paneBefore = byId("pane-before");
    const paneAfter = byId("pane-after");
    if (state.sideBySide) {
      stage.classList.add("side-by-side");
      paneBefore.classList.remove("hidden");
      paneAfter.classList.remove("hidden");
    } else {
      stage.classList.remove("side-by-side");
      if (state.showBeforeOnly) {
        paneBefore.classList.remove("hidden");
        paneAfter.classList.add("hidden");
      } else {
        paneBefore.classList.add("hidden");
        paneAfter.classList.remove("hidden");
      }
    }
    byId("step3-view-tag").textContent = state.showBeforeOnly ? "Original" : "Com ajustes";
    updateDecisionButtons();
    viewerLayout();  /* the side now on show is placed (and its detail asked) at once */
  }

  function setStep(stepNum) {
    if (stepNum !== state.currentStep && navLocked()) return;
    autosaveFlush();
    whiteCancel();  /* CONTA-GOTAS */
    cropClose(false);
    loupeClose(false);  /* DETALHE */
    motorDrop();  /* MOTOR-LIGADO */
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    draftDebounceTimer = null;
    draftCallOff();  /* TELA-RAPIDA */
    draftSettled();
    draftDirty = false;
    proposalReady = false;
    ++viewerRequestSeq;
    viewerBusy(false);  /* TELA-RAPIDA: the screen it waited for is gone */
    /* Photos marked in one step would stay marked, out of sight, in the list of another. */
    if (stepNum !== state.currentStep && sel.ids.size > 1) sel.ids = new Set();
    state.currentStep = stepNum;
    if (stepNum !== 2) learnUi.away = true;  /* F09 */
    if (stepNum === 3) state.reviewFilter = "stacks";  /* F26: step 3 only holds similar photos */
    if (stepNum !== 3) leaveStacks();
    if (stepNum === 2) {
      ensureReadableStep2Photo(true);
    }
    document.querySelectorAll(".step-btn").forEach(function (btn) {
      const s = parseInt(btn.getAttribute("data-step"), 10);
      btn.classList.toggle("active", s === stepNum);
    });
    showBanner("");
    hideApplyLimitLink();
    if (stepNum === 1) libRefresh();  /* F33 */
    if (stepNum === 4) {
      prepareExportStep();
    }
    [1, 2, 3, 4].forEach(function (n) {
      byId("step-" + n).classList.toggle("hidden", n !== stepNum);
    });
    renderAll();
    if (stepNum === 3 && state.reviewFilter === "stacks") enterStacks();
    if (stepNum === 2) legacyLeftOutNotice();
  }

