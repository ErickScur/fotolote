  /* VIEWER-ZOOM-BEGIN: one view for every photo viewport. Both sides of Before and After share
     the zoom and the centre, so what she sees on one side is the same place on the other.
     Without turn or crop the zoom is relative to each photo fitted to its pane and the centre is
     a point of the photo (a fraction of its width and height). With a turn or a crop the two
     sides are two different frames of one scene: the scene is measured in units where the
     original is A wide and 1 high, the zoom is relative to the adjusted photo fitted to its
     pane, and one scene unit is the same number of screen pixels on both sides. The centre is
     then a point of the ORIGINAL, mapped to the adjusted photo through the angle and the crop.
     The script places each photo; nothing is scaled by the style sheet. */
  const VIEWER_MIN = 100;
  const VIEWER_MAX = 500;
  const VIEWER_MIN_ACTUAL = 150;
  const VIEWER_CLICK_SLOP = 4;
  const VIEWER_DETAIL_PX = 2400; /* long side of the enlarged picture the server makes */
  const VIEWER_PANES = {
    before: { box: "geo-wrap", img: "img-before" },
    after: { box: "img-after", img: "img-after" },
    review: { box: "img-review", img: "img-review" },
  };
  const viewer = {
    cx: 0.5, cy: 0.5, photoId: null, rects: {}, drag: null, actualPending: false,
    detail: { epoch: 0, ctrl: null, have: {}, failed: {}, loading: {}, slot: {}, drafted: "" },
    prepare: { timer: null, ctrl: null, key: "", waited: 0, ready: new Map() },
  };
  const viewerPorts = Array.prototype.slice.call(document.querySelectorAll(".pan-viewport"));

  function viewerPort(pane) {
    return viewerPorts.find(function (vp) { return vp.getAttribute("data-pane") === pane; }) || null;
  }

  /* TAMANHO-BEGIN: the size the photo will be recorded with (turn and crop included), read from
     its header: the real size of a small photo and of the view at 100%. */
  const viewerSizes = new Map();

  function viewerSizeKey(photo) {
    return state.sessionId + "|" + photo.id + "|" + JSON.stringify(photo.geometria || null);
  }

  function viewerPhotoSize(photo) {
    const entry = photo ? viewerSizes.get(viewerSizeKey(photo)) : null;
    return entry ? entry.value : null;
  }

  function viewerAskSize(photo) {
    if (!photo || !photo.readable || !state.sessionId) return;
    const key = viewerSizeKey(photo);
    if (viewerSizes.has(key)) return;
    const entry = { value: null };
    viewerSizes.set(key, entry);
    fetch(
      "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/photos/" + encodeURIComponent(photo.id) + "/tamanho",
      { headers: { "X-Fotolote-Token": authKey } },
    ).then(function (resp) {
      return resp.ok ? resp.json() : null;
    }).then(function (size) {
      if (!size || !(size.largura > 0 && size.altura > 0)) {
        viewerSizes.delete(key);  /* asked again the next time it is needed */
        return;
      }
      entry.value = size;
      const open = currentPhoto();
      if (!open || viewerSizeKey(open) !== key) return;
      if (viewer.actualPending && state.zoom > VIEWER_MIN) {
        state.zoom = viewerClampZoom(viewerActualZoom());
        viewerClampPrimary();
        viewerLayout();
      }
      loupeProvisional();
    }).catch(function () { viewerSizes.delete(key); });
  }
  /* TAMANHO-END */

  /* Pane size and the size the photo has when it fits it; null while the pane is not shown. */
  function viewerGeometry(pane) {
    const port = viewerPort(pane);
    if (!port) return null;
    const img = byId(VIEWER_PANES[pane].img);
    const vw = Number(port.clientWidth) || 0;
    const vh = Number(port.clientHeight) || 0;
    const nw = Number(img.naturalWidth) || 0;
    const nh = Number(img.naturalHeight) || 0;
    if (!(vw > 0 && vh > 0 && nw > 0 && nh > 0)) return null;
    const fit = Math.min(vw / nw, vh / nh);
    return { port: port, vw: vw, vh: vh, nw: nw, nh: nh, fw: nw * fit, fh: nh * fit };
  }

  /* Does this pane show the photo with its turn and crop (the original is shown as it is)? */
  function viewerAdjusted(pane) {
    return pane === "after" || (pane === "review" && !state.showBeforeOnly);
  }

  /* The scene of the open photo, or null when the two sides need no mapping: the frame of the
     original (A x 1 units, from the shape of the original picture) and the rectangle the
     adjusted photo shows (the same [left, top, right, bottom] as the server uses). */
  function viewerScene() {
    const photo = currentPhoto();
    const geo = photo && photo.geometria;
    if (!geo) return null;
    const img = byId("img-before");
    const bw = Number(img.naturalWidth) || 0;
    const bh = Number(img.naturalHeight) || 0;
    if (!(bw > 0 && bh > 0)) return null;
    const A = bw / bh;
    const deg = Number(geo.rotate_deg) || 0;
    let crop = Array.isArray(geo.crop) && geo.crop.length === 4 ? geo.crop.map(Number) : null;
    if (crop && !crop.every(Number.isFinite)) return null;
    if (!crop) {
      if (!deg) return null;
      /* no crop: the largest straight rectangle of the frame's own shape inside the turn */
      const rad = Math.abs(deg) * Math.PI / 180;
      const c = Math.cos(rad);
      const s = Math.sin(rad);
      const k = Math.max(0.01, Math.min(A / (A * c + s), 1 / (A * s + c), 1));
      crop = [0.5 - k / 2, 0.5 - k / 2, 0.5 + k / 2, 0.5 + k / 2];
    }
    if (!(crop[2] > crop[0] && crop[3] > crop[1])) return null;
    return {
      A: A, rad: deg * Math.PI / 180, crop: crop,
      wU: (crop[2] - crop[0]) * A, hU: crop[3] - crop[1],
    };
  }

  /* Scene centre (fractions of the original) -> fractions of the picture of one pane. */
  function viewerToPane(pane, sc, x, y) {
    if (!sc || !viewerAdjusted(pane)) return { x: x, y: y };
    const c = Math.cos(sc.rad);
    const s = Math.sin(sc.rad);
    const dx = x * sc.A - sc.A / 2;
    const dy = y - 0.5;
    const px = sc.A / 2 + c * dx - s * dy;
    const py = 0.5 + s * dx + c * dy;
    return {
      x: (px / sc.A - sc.crop[0]) / (sc.crop[2] - sc.crop[0]),
      y: (py - sc.crop[1]) / (sc.crop[3] - sc.crop[1]),
    };
  }

  /* Fractions of the picture of one pane -> scene centre (fractions of the original). */
  function viewerFromPane(pane, sc, fx, fy) {
    if (!sc || !viewerAdjusted(pane)) return { x: fx, y: fy };
    const c = Math.cos(sc.rad);
    const s = Math.sin(sc.rad);
    const px = (sc.crop[0] + fx * (sc.crop[2] - sc.crop[0])) * sc.A;
    const py = sc.crop[1] + fy * (sc.crop[3] - sc.crop[1]);
    const dx = px - sc.A / 2;
    const dy = py - 0.5;
    return { x: (sc.A / 2 + c * dx + s * dy) / sc.A, y: 0.5 - s * dx + c * dy };
  }

  function viewerCentreOf(pane, sc) {
    return viewerToPane(pane, sc, viewer.cx, viewer.cy);
  }

  function viewerSetCentre(pane, sc, fx, fy) {
    const at = viewerFromPane(pane, sc, fx, fy);
    viewer.cx = at.x;
    viewer.cy = at.y;
  }

  /* Size of the photo of one pane at a zoom (percent of the adjusted photo fitted). */
  function viewerSize(pane, g, sc, zoom) {
    const k = zoom / 100;
    if (!sc) return { w: g.fw * k, h: g.fh * k };
    const dims = viewerAdjusted(pane) ? { w: sc.wU, h: sc.hU } : { w: sc.A, h: 1 };
    const own = Math.min(g.vw / dims.w, g.vh / dims.h);
    const ref = Math.min(g.vw / sc.wU, g.vh / sc.hU);
    const unit = k <= 1 ? own : Math.max(own, k * ref);
    return { w: dims.w * unit, h: dims.h * unit };
  }

  function viewerAxis(view, size, centre) {
    if (size <= view) return (view - size) / 2;
    return Math.min(0, Math.max(view - size, view / 2 - centre * size));
  }

  function viewerPlace(pane, g, sc) {
    const size = viewerSize(pane, g, sc, state.zoom);
    const at = viewerCentreOf(pane, sc);
    return {
      w: size.w, h: size.h,
      left: viewerAxis(g.vw, size.w, at.x), top: viewerAxis(g.vh, size.h, at.y),
    };
  }

  function viewerLayout() {
    const sc = viewerScene();
    Object.keys(VIEWER_PANES).forEach(function (pane) {
      const g = viewerGeometry(pane);
      if (!g) {
        viewer.rects[pane] = null;
        return;
      }
      const r = viewerPlace(pane, g, sc);
      viewer.rects[pane] = r;
      const box = byId(VIEWER_PANES[pane].box);
      box.classList.add("viewer-box");
      box.style.width = r.w.toFixed(2) + "px";
      box.style.height = r.h.toFixed(2) + "px";
      box.style.left = r.left.toFixed(2) + "px";
      box.style.top = r.top.toFixed(2) + "px";
      if (pane === "after") viewerLayoutCanvas(box);
      g.port.classList.toggle("zoomed", state.zoom > VIEWER_MIN);
    });
    /* Relative to the whole photo (the "100%" button is the real size: another thing). */
    byId("zoom-value").textContent = state.zoom <= VIEWER_MIN
      ? "Inteira" : "×" + (state.zoom / 100).toFixed(1).replace(".", ",");
    byId("zoom-range").value = String(Math.round(state.zoom));
    viewerDetailCheck();
  }

  /* The canvas of the drawing engine lies exactly over the adjusted photo. */
  function viewerLayoutCanvas(img) {
    const canvas = byId("canvas-after");
    if (!canvas) return;
    canvas.classList.add("viewer-box");
    ["width", "height", "left", "top"].forEach(function (name) {
      canvas.style[name] = img.style[name];
    });
    if (typeof motorGrafico !== "undefined") motorGrafico.assentar(canvas, img);
  }

  /* The rectangle a photo is drawn in, inside its viewport: for the tools laid over it. */
  function viewerImageRect(pane) {
    const r = viewer.rects[pane];
    return r ? { left: r.left, top: r.top, width: r.w, height: r.h } : null;
  }

  /* Shows the whole photo, on both sides. */
  function viewerFitToScreen() {
    state.zoom = VIEWER_MIN;
    viewer.actualPending = false;
    viewer.cx = 0.5;
    viewer.cy = 0.5;
    viewerLayout();
  }

  function viewerPhotoChanged(photoId) {
    if (photoId === viewer.photoId) return;
    viewer.photoId = photoId;
    viewer.prepare.ready.clear();  /* PREPARO: only the open photo is kept */
    state.zoom = VIEWER_MIN;
    viewer.actualPending = false;
    viewer.cx = 0.5;
    viewer.cy = 0.5;
  }

  function viewerFirstPane() {
    return ["after", "review", "before"].find(function (name) {
      return Boolean(viewerGeometry(name));
    }) || null;
  }

  /* The zoom that shows one point of the enlarged (detail) picture for each point of the
     screen. While the detail has not come, its size is what the server will make. */
  function viewerActualZoom() {
    const pane = viewerFirstPane();
    const g = pane ? viewerGeometry(pane) : null;
    if (!g) return VIEWER_MIN_ACTUAL;
    const photo = currentPhoto();
    viewerAskSize(photo);
    /* The detail is never bigger than the photo: a small one is not made bigger. */
    const size = viewerPhotoSize(photo);
    const dpr = Number(window.devicePixelRatio) || 1;
    const have = Boolean(viewer.detail.have[pane]);
    const sc = viewerScene();
    let zoom;
    if (!sc) {
      const long = size
        ? Math.min(VIEWER_DETAIL_PX, Math.max(size.largura, size.altura)) : VIEWER_DETAIL_PX;
      const nw = have ? g.nw : g.nw * long / Math.max(g.nw, g.nh);
      zoom = (nw / dpr / g.fw) * 100;
    } else {
      const unitsWide = viewerAdjusted(pane) ? sc.wU : sc.A;
      let perUnit = have ? g.nw / unitsWide : VIEWER_DETAIL_PX / Math.max(sc.A, 1);
      if (!have && size) perUnit = Math.min(perUnit, size.largura / sc.wU);
      const ref = Math.min(g.vw / sc.wU, g.vh / sc.hU);
      zoom = (perUnit / dpr / ref) * 100;
    }
    return Math.min(VIEWER_MAX, Math.max(VIEWER_MIN_ACTUAL, zoom));
  }

  function viewerClampZoom(value) {
    const z = Math.min(VIEWER_MAX, Math.max(VIEWER_MIN, Number(value) || VIEWER_MIN));
    return z < VIEWER_MIN + 0.5 ? VIEWER_MIN : z;
  }

  /* The photo point under a screen position of one pane, as a fraction of its picture. */
  function viewerPointAt(pane, clientX, clientY) {
    const g = viewerGeometry(pane);
    const r = viewer.rects[pane];
    if (!g || !r) return null;
    const box = g.port.getBoundingClientRect();
    const sx = clientX - box.left;
    const sy = clientY - box.top;
    return {
      sx: sx,
      sy: sy,
      px: Math.min(1, Math.max(0, (sx - r.left) / r.w)),
      py: Math.min(1, Math.max(0, (sy - r.top) / r.h)),
      g: g,
    };
  }

  /* Zooms keeping the point under the pointer where it is (the centre when it is not known). */
  function viewerZoomAt(pane, clientX, clientY, value) {
    const at = viewerPointAt(pane, clientX, clientY);
    state.zoom = viewerClampZoom(value);
    viewer.actualPending = false;
    if (state.zoom <= VIEWER_MIN) {
      viewer.cx = 0.5;
      viewer.cy = 0.5;
    } else if (at) {
      const sc = viewerScene();
      const size = viewerSize(pane, at.g, sc, state.zoom);
      viewerSetCentre(
        pane, sc,
        (at.g.vw / 2 - at.sx) / size.w + at.px, (at.g.vh / 2 - at.sy) / size.h + at.py,
      );
      viewerClampPrimary();
    }
    viewerLayout();
  }

  /* A click on the photo: whole photo <-> actual size, centred on the clicked point. */
  function viewerToggleAt(pane, clientX, clientY) {
    if (state.zoom > VIEWER_MIN) {
      viewerFitToScreen();
      return;
    }
    const at = viewerPointAt(pane, clientX, clientY);
    state.zoom = viewerClampZoom(viewerActualZoom());
    viewer.actualPending = true;
    viewerSetCentre(pane, viewerScene(), at ? at.px : 0.5, at ? at.py : 0.5);
    viewerClampPrimary();
    viewerLayout();
  }

  /* Keeps the centre inside what the pane can show: no bar opens inside a zoomed photo. */
  function viewerClampCentre(pane) {
    const g = viewerGeometry(pane);
    if (!g) return;
    const sc = viewerScene();
    const size = viewerSize(pane, g, sc, state.zoom);
    const at = viewerCentreOf(pane, sc);
    const fx = size.w <= g.vw
      ? 0.5 : Math.min(1 - g.vw / (2 * size.w), Math.max(g.vw / (2 * size.w), at.x));
    const fy = size.h <= g.vh
      ? 0.5 : Math.min(1 - g.vh / (2 * size.h), Math.max(g.vh / (2 * size.h), at.y));
    viewerSetCentre(pane, sc, fx, fy);
  }

  /* The centre is kept where the main pane (the adjusted photo) can show it. */
  function viewerClampPrimary() {
    const pane = viewerFirstPane();
    if (pane) viewerClampCentre(pane);
  }

  function viewerEndDrag(port) {
    viewer.drag = null;
    port.classList.remove("dragging");
  }

  /* ---- the enlarged (detail) picture: asked only when she zooms in ---- */
  function viewerDetailNote() {
    const busy = Object.keys(viewer.detail.loading).length > 0;
    byId("viewer-detail-note").classList.toggle("hidden", !busy);
  }

  /* Stops what is on its way (back to Fit, a new photo); what has come stays. */
  function viewerDetailCancel() {
    const d = viewer.detail;
    d.epoch += 1;
    if (d.ctrl) d.ctrl.abort();
    d.ctrl = null;
    d.loading = {};
    viewerDetailNote();
  }

  /* ---- contract C10: what the controls ask of the viewer ---- */
  function viewerWantsDetail() {
    return state.currentStep === 2 && state.zoom > VIEWER_MIN;
  }

  /* The picture just put in this pane is already the sharp one: it is not asked for, and an
     older one still on its way does not take its place. */
  function viewerDetailArrived(pane, variant) {
    const d = viewer.detail;
    d.slot[pane] = (d.slot[pane] || 0) + 1;
    d.have[pane] = variant || viewerDetailVariant(pane);
    delete d.failed[pane];
    delete d.loading[pane];
    viewerDetailNote();
  }

  /* PREPARO-BEGIN: with the open photo still for a moment, its enlarged picture and its size are
     asked ahead, one side at a time. A movement, another photo or step, or a zoom calls it off;
     what has already come is used when she zooms. */
  const VIEWER_PREPARE_MS = 500;
  const VIEWER_PREPARE_TRIES = 6;  /* pauses in a row found busy before giving up */

  const VIEWER_SHARP_KEPT = 4;  /* sharp pictures of the open photo held in the page */

  function viewerReadyKey(photo, variant) {
    return state.sessionId + "|" + previewKey(photo, variant);
  }

  function viewerKeepSharp(key, blob) {
    const ready = viewer.prepare.ready;
    ready.delete(key);
    ready.set(key, blob);
    while (ready.size > VIEWER_SHARP_KEPT) ready.delete(ready.keys().next().value);
  }

  function viewerPrepareCancel() {
    const p = viewer.prepare;
    clearTimeout(p.timer);
    if (p.ctrl) p.ctrl.abort();
    p.timer = null;
    p.ctrl = null;
    p.key = "";
    p.waited = 0;
  }

  function viewerPreparePhoto() {
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable || !state.sessionId || stacksMode()) return null;
    if (photo.id !== viewer.photoId) return null;
    return state.currentStep === 2 || state.currentStep === 3 ? photo : null;
  }

  function viewerPrepareArm() {
    const photo = viewerPreparePhoto();
    if (!photo) return;
    const key = viewerReadyKey(photo, "after");
    if (key === viewer.prepare.key) return;  /* waiting or done: the pause is not started over */
    viewerPrepareCancel();
    viewer.prepare.key = key;
    viewer.prepare.timer = setTimeout(viewerPrepareRun, VIEWER_PREPARE_MS);
  }

  async function viewerPrepareRun() {
    const p = viewer.prepare;
    const photo = viewerPreparePhoto();
    p.timer = null;
    if (!photo) return;
    const waited = p.waited;
    p.waited = 0;
    const panes = Object.keys(VIEWER_PANES).filter(function (pane) {
      return viewerPaneShown(pane) && viewerGeometry(pane) && byId(VIEWER_PANES[pane].img).src
        && slotPhoto[pane] === photo.id;
    }).sort(function (a) { return a === "before" ? 1 : -1; });  /* the adjusted one first */
    /* Her requests come first: not while a picture, a save or the view at 100% is busy. */
    const busy = draftDebounceTimer || draftLoading > 0 || auto.pending;
    if (busy && waited < VIEWER_PREPARE_TRIES) {
      p.waited = waited + 1;
      p.timer = setTimeout(viewerPrepareRun, VIEWER_PREPARE_MS);
      return;
    }
    if (busy || !panes.length || loupe.open) {
      p.key = "";  /* the next look at the screen starts the pause again */
      return;
    }
    viewerAskSize(photo);
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    p.ctrl = ctrl;
    for (const pane of panes) {
      const variant = viewerDetailVariant(pane);
      const key = viewerReadyKey(photo, variant);
      if (p.ready.has(key) || viewer.detail.have[pane] === variant) continue;
      if (pane === "after" && viewerUnsaved(photo)) continue;  /* the saved one is not shown */
      const blob = await fetchImageBlob(
        photo.id, variant, photo.recipe_revision_id, ctrl ? ctrl.signal : undefined, "detalhe",
        true,
      ).catch(function () { return null; });
      if (p.ctrl !== ctrl) return;  /* called off */
      if (blob) viewerKeepSharp(key, blob);
    }
    p.ctrl = null;
  }
  /* PREPARO-END */

  /* A new set of pictures is on show: whatever was known about the detail is void. */
  function viewerDetailReset() {
    viewerDetailCancel();
    viewerPrepareCancel();
    viewer.detail.have = {};
    viewer.detail.failed = {};
    viewer.detail.drafted = "";
    viewer.actualPending = false;
  }

  /* A screen picture just took the place of this pane's picture: its detail is gone. */
  function viewerDetailDrop(pane) {
    const d = viewer.detail;
    delete d.have[pane];
    delete d.failed[pane];
    d.slot[pane] = (d.slot[pane] || 0) + 1;
    d.drafted = "";
    viewerDetailRestore(pane);
  }

  /* The adjusted photo on screen is more than what is saved: a sum not applied, or controls
     whose save has not come back. */
  function viewerUnsaved(photo) {
    if (state.currentStep !== 2) return false;
    return (typeof sumShows === "function" && sumShows(photo)) || auto.pending
      || !autosaveMatches(photo);
  }

  /* A smaller picture was just put where she is zoomed. When the sharp one of what is saved is
     already here it goes back in the same turn, before anything is painted. */
  function viewerDetailRestore(pane) {
    if (state.zoom <= VIEWER_MIN || !viewerPaneShown(pane)) return;
    const photo = visibleStepPhoto();
    if (!photo || photo.id !== viewer.photoId) return;
    if (pane === "after" && viewerUnsaved(photo)) return;
    if (viewer.prepare.ready.has(viewerReadyKey(photo, viewerDetailVariant(pane)))) {
      viewerDetailLoad(pane, photo);
    }
  }

  /* The sharp picture of what is not saved is a draft in the size of the zoom: asked by the way
     of the drafts, once for each picture of the screen. */
  function viewerDetailDraft(photo) {
    const d = viewer.detail;
    const controls = draftControls();
    const key = JSON.stringify([photo.id, photo.geometria || null, controls]);
    if (key === d.drafted || draftRun.owed === photo.id) return;
    d.drafted = key;
    draftRun.lastSeq = viewerRequestSeq;
    draftRun.want = { photo: photo, controls: controls, reqSeq: viewerRequestSeq };
    draftSend(true);
  }

  function viewerPaneShown(pane) {
    if (pane === "review") return true;
    return !byId(pane === "before" ? "pane-before" : "pane-after").classList.contains("hidden");
  }

  function viewerDetailVariant(pane) {
    if (pane === "review") return state.showBeforeOnly ? "before" : "after";
    return pane;
  }

  async function viewerDetailLoad(pane, photo) {
    const d = viewer.detail;
    const token = d.epoch;
    const slotToken = d.slot[pane] || 0;
    const variant = viewerDetailVariant(pane);
    const key = viewerReadyKey(photo, variant);
    if (!d.ctrl && typeof AbortController === "function") d.ctrl = new AbortController();
    const mine = {};  /* a load started after this one keeps its own mark */
    d.loading[pane] = mine;
    viewerDetailNote();
    let arrived = false;
    try {
      const blob = viewer.prepare.ready.get(key)
        || await fetchImageBlob(
          photo.id, variant, photo.recipe_revision_id, d.ctrl ? d.ctrl.signal : undefined,
          "detalhe",
        );
      if (!blob) throw new Error("detail unavailable");
      if (token !== d.epoch || slotToken !== (d.slot[pane] || 0)) return;
      if (pane === "after" && viewerUnsaved(photo)) {  /* it is of the saved photo */
        if (!draftDebounceTimer && !draftLoading) viewerDetailDraft(photo);
        return;
      }
      const el = byId(VIEWER_PANES[pane].img);
      setSlotImage(pane, el, blob);
      await el.decode();
      if (token !== d.epoch || slotToken !== (d.slot[pane] || 0)) return;
      d.have[pane] = variant;
      viewerKeepSharp(key, blob);
      arrived = true;
    } catch (_e) {
      /* Only the picture still wanted can fail: one cut short by a newer picture did not.
         Failed, the screen picture stays and is not asked for again until another photo. */
      if (token === d.epoch && slotToken === (d.slot[pane] || 0)) {
        d.failed[pane] = true;
        viewer.prepare.ready.delete(key);
      }
    } finally {
      if (token === d.epoch && d.loading[pane] === mine) {
        delete d.loading[pane];
        viewerDetailNote();
        /* overtaken by a picture of the screen: nothing else looks at this side again */
        if (slotToken !== (d.slot[pane] || 0)) viewerDetailCheck();
      }
    }
    if (token !== d.epoch) return;
    if (arrived && viewer.actualPending && state.zoom > VIEWER_MIN) {
      state.zoom = viewerClampZoom(viewerActualZoom());
      viewerClampPrimary();
    }
    if (!Object.keys(d.loading).length) viewer.actualPending = false;
    viewerLayout();
  }

  /* Called after every layout: asks for the detail of the sides on show when she is zoomed
     in (at most one request per side, so two at once), and drops it when she is back to Fit. */
  function viewerDetailCheck() {
    const d = viewer.detail;
    if (state.zoom <= VIEWER_MIN) {
      if (Object.keys(d.loading).length) viewerDetailCancel();
      viewerPrepareArm();
      return;
    }
    viewerPrepareCancel();
    const photo = visibleStepPhoto();
    if (!photo || !photo.readable || !state.sessionId || stacksMode()) return;
    if (photo.id !== viewer.photoId || (state.currentStep !== 2 && state.currentStep !== 3)) return;
    Object.keys(VIEWER_PANES).forEach(function (pane) {
      if (d.loading[pane] || d.failed[pane] || d.have[pane] === viewerDetailVariant(pane)) return;
      if (!viewerPaneShown(pane)) return;  /* the single view shows one side: ask for that one */
      if (!byId(VIEWER_PANES[pane].img).src || !viewerGeometry(pane)) return;
      /* the canvas of the drawing engine is what shows the adjusted photo */
      if (pane === "after" && typeof motorAtivo === "function" && motorAtivo()) return;
      /* the adjusted picture of a draft is not what the server holds: wait for it to settle */
      if (viewerAdjusted(pane) && (draftDebounceTimer || draftLoading > 0)) return;
      if (pane === "after" && viewerUnsaved(photo)) viewerDetailDraft(photo);
      else viewerDetailLoad(pane, photo);
    });
  }

  byId("zoom-range").addEventListener("input", function (ev) {
    state.zoom = viewerClampZoom(parseInt(ev.target.value, 10));
    viewer.actualPending = false;
    if (state.zoom <= VIEWER_MIN) {
      viewer.cx = 0.5;
      viewer.cy = 0.5;
    }
    viewerClampPrimary();
    viewerLayout();
  });
  byId("btn-zoom-reset").addEventListener("click", viewerFitToScreen);
  byId("btn-zoom-actual").addEventListener("click", function () {
    state.zoom = viewerClampZoom(viewerActualZoom());
    viewer.actualPending = true;
    viewerClampPrimary();
    viewerLayout();
  });

  Object.keys(VIEWER_PANES).forEach(function (pane) {
    byId(VIEWER_PANES[pane].img).addEventListener("load", viewerLayout);
  });
  window.addEventListener("resize", viewerLayout);
  if (typeof ResizeObserver === "function") {
    const watcher = new ResizeObserver(viewerLayout);
    viewerPorts.forEach(function (vp) { watcher.observe(vp); });
  }

  viewerPorts.forEach(function (vp) {
    const pane = vp.getAttribute("data-pane");
    /* Only Ctrl or Cmd with the wheel zooms (a pinch on a touchpad arrives the same way).
       With Shift it moves the active control (AJUSTE-TECLA). */
    vp.addEventListener("wheel", function (ev) {
      if (!(ev.ctrlKey || ev.metaKey)) {
        if (ev.shiftKey && pane !== "review") nudgeWheel(ev);
        return;
      }
      ev.preventDefault();
      const factor = Math.exp(-(Number(ev.deltaY) || 0) * 0.0025);
      viewerZoomAt(pane, ev.clientX, ev.clientY, state.zoom * factor);
    }, { passive: false });

    vp.addEventListener("pointerdown", function (ev) {
      if (ev.button) return;
      const at = viewerCentreOf(pane, viewerScene());
      viewer.drag = {
        pane: pane, x: ev.clientX, y: ev.clientY, fx: at.x, fy: at.y, moved: false,
      };
      if (typeof vp.setPointerCapture === "function") {
        try { vp.setPointerCapture(ev.pointerId); } catch (_e) { /* the pointer already left */ }
      }
    });

    vp.addEventListener("pointermove", function (ev) {
      const d = viewer.drag;
      if (!d) return;
      const dx = ev.clientX - d.x;
      const dy = ev.clientY - d.y;
      if (!d.moved && Math.hypot(dx, dy) <= VIEWER_CLICK_SLOP) return;
      d.moved = true;
      if (state.zoom <= VIEWER_MIN) return;
      const g = viewerGeometry(d.pane);
      if (!g) return;
      const sc = viewerScene();
      const size = viewerSize(d.pane, g, sc, state.zoom);
      vp.classList.add("dragging");
      viewerSetCentre(d.pane, sc, d.fx - dx / size.w, d.fy - dy / size.h);
      viewerClampCentre(d.pane);
      viewerLayout();
    });

    vp.addEventListener("pointerup", function (ev) {
      const d = viewer.drag;
      viewerEndDrag(vp);
      if (d && !d.moved) viewerToggleAt(pane, ev.clientX, ev.clientY);
    });

    vp.addEventListener("pointercancel", function () { viewerEndDrag(vp); });
  });
  /* VIEWER-ZOOM-END */

