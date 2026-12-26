  /* CROP-UI-BEGIN: cortar e girar sobre a foto inteira (F26) */
  const CROP_MAX_DEG = 45;
  const CROP_MIN_SIDE = 0.2;
  const CROP_SLACK = 0.001;
  const CROP_GRAB = 14;
  const CROP_PAD = 24;
  const CROP_RATIOS = { "1:1": 1, "4:5": 0.8, "3:2": 1.5, "16:9": 16 / 9 };
  const CROP_CHIPS = {
    original: "original", livre: "livre", "1x1": "1:1", "4x5": "4:5", "3x2": "3:2", "16x9": "16:9",
  };
  const CROP_FLIPPABLE = ["4:5", "3:2", "16:9"];
  const CROP_NEUTRAL = { rotate_deg: 0, crop: null };
  const CROP_HINT = "Arraste os cantos ou as bordas para cortar. Arraste fora da moldura para girar. Ctrl+Z desfaz.";
  const CROP_NO_LINE = "O programa não achou uma linha confiável para endireitar esta foto. Gire pela régua.";
  const CROP_UNSURE = "O programa achou uma linha, mas sem confiança suficiente para girar sozinho. Gire pela régua.";
  /* F68: straighten by drawing a line; a new crop opens in this shape. */
  const CROP_LINE_HINT = "Trace uma linha sobre o horizonte ou sobre algo em pé. Esc desiste.";
  const CROP_LINE_MIN = 40;
  const CROP_DRAG_MIN = 3;  /* F68: less than this is a click with a trembling hand */
  const CROP_OPEN_RATIO = "3:2";
  const CROP_FAIL = "O programa não conseguiu mostrar a foto inteira para cortar. Feche e abra de novo.";
  const crop = {
    open: false, photoId: null, seq: 0, frameW: 3, frameH: 2, angle: 0, rect: [0, 0, 1, 1],
    ratioKey: "livre", lock: false, flip: false, aspect: null, box: null, gesture: null, auto: true,
    savedSig: "", proposal: null, ready: false, count: 0, dirty: false, url: null,
    lineMode: false,
  };

  function cropRound4(value) {
    return Math.round(value * 10000) / 10000;
  }

  function cropFull(rect) {
    return rect.every(function (v, i) { return Math.abs(v - (i < 2 ? 0 : 1)) < 0.0005; });
  }

  function cropAvailable() {
    const photo = currentPhoto();
    return Boolean(state.sessionId && state.data && state.currentStep === 2 && !ovGridActive()
      && !stacksMode() && photo && photo.readable);
  }

  /* Draft controls of the open photo: the sliders as they are now (the turn is saved apart). */
  function draftControls() {
    return sumOver(readSliders());  /* AJUSTE-TECLA */
  }

  /* Is every corner of the rectangle on the turned picture (and the rectangle on the canvas)? */
  function cropInside(rect, degrees) {
    const eps = 1e-9;
    if (rect[0] < -eps || rect[1] < -eps || rect[2] > 1 + eps || rect[3] > 1 + eps) return false;
    if (rect[2] - rect[0] <= 0 || rect[3] - rect[1] <= 0) return false;
    if (!degrees) return true;
    const rad = degrees * Math.PI / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    const w = crop.frameW;
    const h = crop.frameH;
    const limitX = w / 2 * (1 - CROP_SLACK);
    const limitY = h / 2 * (1 - CROP_SLACK);
    return [[rect[0], rect[1]], [rect[2], rect[1]], [rect[0], rect[3]], [rect[2], rect[3]]]
      .every(function (c) {
        const dx = (c[0] - 0.5) * w;
        const dy = (c[1] - 0.5) * h;
        return Math.abs(cos * dx + sin * dy) <= limitX + eps
          && Math.abs(-sin * dx + cos * dy) <= limitY + eps;
      });
  }

  function cropValid(rect, degrees) {
    return rect[2] - rect[0] >= CROP_MIN_SIDE - 1e-9 && rect[3] - rect[1] >= CROP_MIN_SIDE - 1e-9
      && cropInside(rect, degrees);
  }

  function cropLerp(a, b, t) {
    return a.map(function (v, i) { return v + (b[i] - v) * t; });
  }

  /* The last valid rectangle on the way from `from` to `to`. */
  function cropToward(from, to, degrees) {
    if (cropValid(to, degrees)) return to;
    let low = 0;
    let high = 1;
    for (let i = 0; i < 24; i += 1) {
      const mid = (low + high) / 2;
      if (cropValid(cropLerp(from, to, mid), degrees)) low = mid; else high = mid;
    }
    return cropLerp(from, to, low);
  }

  /* One edge at a time, so a rectangle pushed against the border still slides along it. */
  function cropEdges(from, want, edges, degrees) {
    let rect = from.slice();
    edges.forEach(function (edge) {
      const next = rect.slice();
      next[edge] = want[edge];
      if (cropValid(next, degrees)) { rect = next; return; }
      let low = rect[edge];
      let high = want[edge];
      for (let i = 0; i < 24; i += 1) {
        const mid = (low + high) / 2;
        const test = rect.slice();
        test[edge] = mid;
        if (cropValid(test, degrees)) low = mid; else high = mid;
      }
      rect[edge] = low;
    });
    return rect;
  }

  /* Biggest rectangle with this shape (width / height on the picture) around a point. */
  function cropBiggest(aspect, degrees, cx, cy) {
    const w = crop.frameW;
    const h = crop.frameH;
    const build = function (k) {
      const half = k / 2;
      const halfH = k * w / (aspect * h) / 2;
      return [cx - half, cy - halfH, cx + half, cy + halfH];
    };
    if (!cropInside(build(0.0001), degrees)) return null;
    let low = 0.0001;
    let high = Math.min(1, aspect * h / w);
    if (cropInside(build(high), degrees)) return build(high);
    for (let i = 0; i < 30; i += 1) {
      const mid = (low + high) / 2;
      if (cropInside(build(mid), degrees)) low = mid; else high = mid;
    }
    return build(low);
  }

  function cropShapeOf(rect) {
    return (rect[2] - rect[0]) * crop.frameW / ((rect[3] - rect[1]) * crop.frameH);
  }

  /* The biggest rectangle of this shape, around where the frame is now when that works. */
  function cropFitShape(aspect, degrees) {
    const here = cropBiggest(aspect, degrees, (crop.rect[0] + crop.rect[2]) / 2,
      (crop.rect[1] + crop.rect[3]) / 2);
    const middle = cropBiggest(aspect, degrees, 0.5, 0.5);
    if (here && middle && here[2] - here[0] >= 0.6 * (middle[2] - middle[0])) return here;
    return middle || here || [0, 0, 1, 1];
  }

  /* Keeps the frame on the picture after the turn changed. */
  function cropRefit() {
    if (cropValid(crop.rect, crop.angle)) return;
    const target = cropBiggest(cropShapeOf(crop.rect), crop.angle, 0.5, 0.5);
    if (!target) return;
    let low = 0;
    let high = 1;
    for (let i = 0; i < 24; i += 1) {
      const mid = (low + high) / 2;
      if (cropValid(cropLerp(crop.rect, target, mid), crop.angle)) high = mid; else low = mid;
    }
    crop.rect = cropLerp(crop.rect, target, high);
  }

  function cropAspectFor(key) {
    if (key === "original") return crop.frameW / crop.frameH;
    const base = CROP_RATIOS[key];
    const wide = crop.frameW >= crop.frameH;
    const upright = wide ? Math.max(base, 1 / base) : Math.min(base, 1 / base);
    return crop.flip ? 1 / upright : upright;
  }

  function cropGeometry() {
    if (!crop.angle && cropFull(crop.rect)) return { rotate_deg: 0, crop: null };
    return { rotate_deg: crop.angle, crop: crop.rect.map(cropRound4) };
  }

  function cropSig(geometry) {
    return JSON.stringify(geometry);
  }

  /* What the program has kept for this photo, in the shape this tool writes. */
  function cropSavedOf(photo) {
    const saved = photo && photo.geometria;
    if (!saved) return { rotate_deg: 0, crop: null };
    return {
      rotate_deg: Number(saved.rotate_deg) || 0,
      crop: Array.isArray(saved.crop) ? saved.crop.map(cropRound4) : null,
    };
  }

  function cropLoadFrom(saved) {
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Number(saved.rotate_deg) || 0));
    crop.savedSig = cropSig({ rotate_deg: crop.angle, crop: saved.crop });
    crop.auto = !(Array.isArray(saved.crop) && saved.crop.length === 4);
    if (!crop.auto) {
      crop.rect = saved.crop.map(Number);
    } else {
      const shape = crop.lock && crop.aspect ? crop.aspect : crop.frameW / crop.frameH;
      crop.rect = cropBiggest(shape, crop.angle, 0.5, 0.5) || [0, 0, 1, 1];
    }
    if (cropFull(crop.rect) && !crop.angle) crop.rect = [0, 0, 1, 1];
  }

  /* Puts the picture, the frame and the controls where the numbers say. */
  function cropRender() {
    const frame = byId("crop-frame");
    const rect = crop.rect;
    const pct = function (v) { return (v * 100).toFixed(3) + "%"; };
    frame.style.left = pct(rect[0]);
    frame.style.top = pct(rect[1]);
    frame.style.width = pct(rect[2] - rect[0]);
    frame.style.height = pct(rect[3] - rect[1]);
    cropMasks(rect);  /* TELA-RAPIDA */
    const shown = String(Math.round(crop.angle * 10) / 10);
    byId("crop-img").style.transform = "rotate(" + shown + "deg)";
    byId("crop-angle").value = shown;
    byId("crop-angle-num").value = shown;
    Object.keys(CROP_CHIPS).forEach(function (id) {
      byId("btn-crop-ratio-" + id).setAttribute("aria-pressed",
        crop.ratioKey === CROP_CHIPS[id] ? "true" : "false");
    });
    byId("btn-crop-lock").setAttribute("aria-pressed", crop.lock ? "true" : "false");
    byId("btn-crop-flip").disabled = CROP_FLIPPABLE.indexOf(crop.ratioKey) < 0;
    byId("btn-crop-auto").disabled = !crop.ready;
    byId("btn-crop-line").disabled = !crop.ready;
    const untouched = !crop.angle && cropFull(crop.rect) && crop.savedSig === cropSig(CROP_NEUTRAL);
    byId("btn-crop-reset").disabled = untouched;
  }

  function cropLayout() {
    const stage = byId("crop-stage");
    const rect = typeof stage.getBoundingClientRect === "function"
      ? stage.getBoundingClientRect() : { left: 0, top: 0, width: 800, height: 500 };
    // F37-BEGIN: a hint wrapped in two lines needs more room than the usual margin.
    const hint = byId("crop-hint").offsetHeight || 0;
    const pad = hint + 8 > CROP_PAD + 4 ? hint + 8 : CROP_PAD;
    // F37-END
    const room = { w: Math.max(40, rect.width - 2 * pad), h: Math.max(40, rect.height - 2 * pad) };
    const shape = crop.frameW / crop.frameH;
    let width = room.w;
    let height = width / shape;
    if (height > room.h) {
      height = room.h;
      width = height * shape;
    }
    const left = (rect.width - width) / 2;
    const top = (rect.height - height) / 2;
    crop.box = { left: rect.left + left, top: rect.top + top, width: width, height: height };
    const canvas = byId("crop-canvas");
    canvas.style.left = left.toFixed(2) + "px";
    canvas.style.top = top.toFixed(2) + "px";
    canvas.style.width = width.toFixed(2) + "px";
    canvas.style.height = height.toFixed(2) + "px";
  }

  /* TELA-RAPIDA-BEGIN: the outside of the frame is darkened by four plain boxes around it
     (a 9999 px shadow made the browser paint the whole screen at every move). Each box goes
     300% past the photo; the stage cuts what is beyond. */
  const CROP_MASK_REACH = 300;

  function cropMasks(rect) {
    const pc = function (v) { return v.toFixed(3) + "%"; };
    const l = rect[0] * 100;
    const t = rect[1] * 100;
    const r = rect[2] * 100;
    const b = rect[3] * 100;
    const far = CROP_MASK_REACH;
    const place = function (id, left, top, width, height) {
      const s = byId(id).style;
      s.left = pc(left);
      s.top = pc(top);
      s.width = pc(width);
      s.height = pc(height);
    };
    place("crop-mask-top", -far, -far, 100 + 2 * far, far + t);
    place("crop-mask-bottom", -far, b, 100 + 2 * far, far + 100 - b);
    place("crop-mask-left", -far, t, far + l, b - t);
    place("crop-mask-right", r, t, far + 100 - r, b - t);
  }
  /* TELA-RAPIDA-END */

  function cropNote(message) {
    byId("crop-auto-note").textContent = message || "";
  }

  /* One write for the gesture she just finished (nothing when nothing changed). */
  function cropCommit() {
    if (!crop.photoId) return;
    /* F68: a frame she never touched, with no turn, is no crop (the shape shown is not kept). */
    const geometry = crop.auto && !crop.angle ? CROP_NEUTRAL : cropGeometry();
    const sig = cropSig(geometry);
    if (sig === crop.savedSig) return;
    crop.savedSig = sig;
    crop.dirty = true;
    crop.count += 1;
    autosaveEnqueue(crop.photoId, { geometry: geometry }, "corte-" + crop.count);
    cropRender();
  }

  function cropAfterChange() {
    if (crop.auto) {
      /* The frame she never touched always takes the most the turned picture gives. */
      const shape = crop.lock && crop.aspect ? crop.aspect : crop.frameW / crop.frameH;
      crop.rect = cropBiggest(shape, crop.angle, 0.5, 0.5) || crop.rect;
    } else {
      cropRefit();
    }
    cropRender();
  }

  function cropSetAngle(value, commit) {
    const number = Number(value);
    if (!Number.isFinite(number)) return;
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Math.round(number * 10) / 10)) + 0;
    crop.angleMoving = !commit;  /* F33 */
    cropAfterChange();
    if (commit) cropCommit();
    saveRender();  /* F33 */
  }

  function cropSetRatio(key) {
    crop.ratioKey = key;
    crop.flip = false;
    if (key === "livre") {
      crop.lock = false;
      crop.aspect = null;
      cropRender();
      return;
    }
    crop.lock = true;
    crop.auto = false;
    crop.aspect = cropAspectFor(key);
    crop.rect = cropFitShape(crop.aspect, crop.angle);
    cropRender();
    cropCommit();
  }

  function cropFlip() {
    if (CROP_FLIPPABLE.indexOf(crop.ratioKey) < 0) return;
    crop.flip = !crop.flip;
    crop.auto = false;
    crop.aspect = cropAspectFor(crop.ratioKey);
    crop.rect = cropFitShape(crop.aspect, crop.angle);
    cropRender();
    cropCommit();
  }

  function cropToggleLock() {
    if (crop.lock) {
      crop.lock = false;
      crop.aspect = null;
      crop.ratioKey = "livre";
    } else {
      crop.lock = true;
      crop.aspect = cropShapeOf(crop.rect);
    }
    cropRender();
  }

  function cropAuto() {
    const found = crop.proposal;
    if (!found) {
      cropNote(CROP_NO_LINE);
      return;
    }
    if (found.confianca !== "alta") {
      cropNote(CROP_UNSURE);
      return;
    }
    cropNote("");
    const wasWhole = crop.auto || cropFull(crop.rect);
    crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Number(found.rotate_deg) || 0));
    if (wasWhole) crop.auto = true;
    cropAfterChange();
    cropCommit();
  }

  function cropReset() {
    crop.angle = 0;
    crop.auto = true;
    crop.rect = [0, 0, 1, 1];
    crop.ratioKey = "livre";
    crop.lock = false;
    crop.aspect = null;
    crop.flip = false;
    cropNote("");
    cropRender();
    cropCommit();
  }

  /* ----- F68: a line along the horizon (or anything upright) straightens ----- */

  function cropLineShow(from, to) {
    const line = byId("crop-line");
    line.classList.toggle("hidden", !from);
    if (!from) return;
    const stage = byId("crop-stage").getBoundingClientRect();
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    line.style.left = (from.x - stage.left).toFixed(2) + "px";
    line.style.top = (from.y - stage.top).toFixed(2) + "px";
    line.style.width = Math.hypot(dx, dy).toFixed(2) + "px";
    line.style.transform = "rotate(" + (Math.atan2(dy, dx) * 180 / Math.PI).toFixed(2) + "deg)";
  }

  function cropLineMode(on) {
    crop.lineMode = on;
    byId("btn-crop-line").setAttribute("aria-pressed", on ? "true" : "false");
    byId("crop-hint").textContent = on ? CROP_LINE_HINT : CROP_HINT;
    if (!on) cropLineShow(null);
  }

  /* The turn that lays the line flat or stands it up, whichever is nearer. */
  function cropStraighten(from, to) {
    if (Math.hypot(to.x - from.x, to.y - from.y) < CROP_LINE_MIN) {
      cropLineShow(null);
      return;
    }
    const angle = Math.atan2(to.y - from.y, to.x - from.x) * 180 / Math.PI;
    const off = ((angle + 45) % 90 + 90) % 90 - 45;
    cropLineMode(false);
    cropNote("");
    cropSetAngle(crop.angle - off, true);
  }

  /* ----- the frame under the pointer ----- */

  function cropHit(x, y) {
    const box = crop.box;
    const rect = crop.rect;
    const left = box.left + rect[0] * box.width;
    const top = box.top + rect[1] * box.height;
    const right = box.left + rect[2] * box.width;
    const bottom = box.top + rect[3] * box.height;
    const grab = CROP_GRAB;
    const inX = x >= left - grab && x <= right + grab;
    const inY = y >= top - grab && y <= bottom + grab;
    let handle = "";
    if (inX && Math.abs(y - top) <= grab) handle += "n";
    else if (inX && Math.abs(y - bottom) <= grab) handle += "s";
    if (inY && Math.abs(x - left) <= grab) handle += "w";
    else if (inY && Math.abs(x - right) <= grab) handle += "e";
    if (handle) return handle;
    if (x > left && x < right && y > top && y < bottom) return "move";
    return "turn";
  }

  function cropResized(handle, start, u, v, aspect) {
    const w = crop.frameW;
    const h = crop.frameH;
    const west = handle.indexOf("w") >= 0;
    const east = handle.indexOf("e") >= 0;
    const north = handle.indexOf("n") >= 0;
    const south = handle.indexOf("s") >= 0;
    const cu = Math.max(0, Math.min(1, u));
    const cv = Math.max(0, Math.min(1, v));
    if (!aspect) {
      const want = start.slice();
      const edges = [];
      if (west) { want[0] = Math.min(cu, start[2] - CROP_MIN_SIDE); edges.push(0); }
      if (east) { want[2] = Math.max(cu, start[0] + CROP_MIN_SIDE); edges.push(2); }
      if (north) { want[1] = Math.min(cv, start[3] - CROP_MIN_SIDE); edges.push(1); }
      if (south) { want[3] = Math.max(cv, start[1] + CROP_MIN_SIDE); edges.push(3); }
      return { want: want, edges: edges };
    }
    const smallest = Math.max(CROP_MIN_SIDE * w, CROP_MIN_SIDE * h * aspect);
    if (handle.length === 2) {
      const ax = west ? start[2] : start[0];
      const ay = north ? start[3] : start[1];
      const sx = west ? -1 : 1;
      const sy = north ? -1 : 1;
      const wide = Math.max((u - ax) * sx * w, 0);
      const high = Math.max((v - ay) * sy * h, 0);
      const width = Math.max(wide, high * aspect, smallest);
      const nx = ax + sx * width / w;
      const ny = ay + sy * (width / aspect) / h;
      return { want: [Math.min(ax, nx), Math.min(ay, ny), Math.max(ax, nx), Math.max(ay, ny)], edges: null };
    }
    if (east || west) {
      const edge = east ? start[0] : start[2];
      const sx = east ? 1 : -1;
      const width = Math.max((u - edge) * sx * w, smallest);
      const half = width / aspect / h / 2;
      const cy = (start[1] + start[3]) / 2;
      const other = edge + sx * width / w;
      return { want: [Math.min(edge, other), cy - half, Math.max(edge, other), cy + half], edges: null };
    }
    const edge = south ? start[1] : start[3];
    const sy = south ? 1 : -1;
    const height = Math.max((v - edge) * sy * h, smallest / aspect);
    const half = height * aspect / w / 2;
    const cx = (start[0] + start[2]) / 2;
    const other = edge + sy * height / h;
    return { want: [cx - half, Math.min(edge, other), cx + half, Math.max(edge, other)], edges: null };
  }

  /* Moves the whole frame, as far as the picture lets it, one direction at a time. */
  function cropShift(from, dx, dy) {
    const along = function (rect, axis, want) {
      const moved = function (amount) {
        return axis === 0
          ? [rect[0] + amount, rect[1], rect[2] + amount, rect[3]]
          : [rect[0], rect[1] + amount, rect[2], rect[3] + amount];
      };
      if (cropValid(moved(want), crop.angle)) return moved(want);
      let low = 0;
      let high = want;
      for (let i = 0; i < 24; i += 1) {
        const mid = (low + high) / 2;
        if (cropValid(moved(mid), crop.angle)) low = mid; else high = mid;
      }
      return moved(low);
    };
    return along(along(from, 0, dx), 1, dy);
  }

  function cropPointer(ev) {
    return { x: Number(ev.clientX) || 0, y: Number(ev.clientY) || 0 };
  }

  function cropBegin(ev) {
    if (!crop.open || !crop.box || (ev.button && ev.button > 0)) return;
    const at = cropPointer(ev);
    const kind = crop.lineMode ? "line" : cropHit(at.x, at.y);
    const auto = crop.auto;
    if (kind !== "turn" && kind !== "line") crop.auto = false;
    const stage = byId("crop-stage");
    if (typeof stage.setPointerCapture === "function" && ev.pointerId !== undefined) {
      try { stage.setPointerCapture(ev.pointerId); } catch (_e) { /* not a real pointer */ }
    }
    const centre = { x: crop.box.left + crop.box.width / 2, y: crop.box.top + crop.box.height / 2 };
    crop.gesture = {
      kind: kind, start: crop.rect.slice(), angle: crop.angle, at: at, auto: auto, to: at,
      first: Math.atan2(at.y - centre.y, at.x - centre.x), centre: centre,
    };
    saveRender();  /* F33 */
    if (typeof ev.preventDefault === "function") ev.preventDefault();
  }

  function cropMove(ev) {
    const g = crop.gesture;
    if (!g || !crop.box) return;
    const at = cropPointer(ev);
    const box = crop.box;
    if (!g.moved && Math.hypot(at.x - g.at.x, at.y - g.at.y) < CROP_DRAG_MIN) return;  /* F68 */
    g.moved = true;
    if (g.kind === "line") {
      g.to = at;
      cropLineShow(g.at, at);
      return;
    }
    if (g.kind === "turn") {
      let delta = (Math.atan2(at.y - g.centre.y, at.x - g.centre.x) - g.first) * 180 / Math.PI;
      delta = ((delta + 540) % 360) - 180;
      crop.angle = Math.max(-CROP_MAX_DEG, Math.min(CROP_MAX_DEG, Math.round((g.angle + delta) * 10) / 10)) + 0;
      cropAfterChange();
      return;
    }
    if (g.kind === "move") {
      crop.rect = cropShift(g.start, (at.x - g.at.x) / box.width, (at.y - g.at.y) / box.height);
      cropRender();
      return;
    }
    const u = (at.x - box.left) / box.width;
    const v = (at.y - box.top) / box.height;
    const aspect = crop.lock && crop.aspect ? crop.aspect : null;
    const next = cropResized(g.kind, g.start, u, v, aspect);
    if (next.edges) {
      crop.rect = cropEdges(crop.rect, next.want, next.edges, crop.angle);
    } else {
      crop.rect = cropToward(crop.rect, next.want, crop.angle);
    }
    cropRender();
  }

  /* She let go: the gesture is kept and written, or given up. */
  function cropEnd(keep) {
    const g = crop.gesture;
    if (!g) return;
    crop.gesture = null;
    saveRender();  /* F33 */
    if (g.kind === "line") {
      if (keep) cropStraighten(g.at, g.to); else cropLineMode(false);
      return;
    }
    if (!keep) {
      crop.rect = g.start;
      crop.angle = g.angle;
      cropRender();
      return;
    }
    /* F68: a click is not a change (the default 3:2 stays unwritten). */
    if (!g.moved) {
      crop.auto = g.auto;
      return;
    }
    cropCommit();
  }

  /* ----- opening and closing ----- */

  function cropInfoUrl(photo) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId)
      + "/photos/" + encodeURIComponent(photo.id) + "/geometry";
  }

  /* A chosen shape follows the photo (lying or upright) once its real size is known. */
  function cropReshape() {
    if (crop.lock && crop.ratioKey !== "livre") crop.aspect = cropAspectFor(crop.ratioKey);
  }

  async function cropOpen() {
    if (crop.open || !cropAvailable()) return;
    const photo = currentPhoto();
    const seq = ++crop.seq;
    autosaveFlush();
    loupeClose(false);  /* DETALHE */
    crop.open = true;
    byId("sec-crop").open = true;  /* F37: its controls live in this panel */
    crop.photoId = photo.id;
    crop.ready = false;
    crop.proposal = null;
    crop.gesture = null;
    crop.dirty = false;
    crop.flip = false;
    crop.frameW = 3;
    crop.frameH = 2;
    /* F68: a photo never cropped opens locked in 3:2, without writing anything. */
    const fresh = !cropSavedOf(photo).crop;
    crop.ratioKey = fresh ? CROP_OPEN_RATIO : "livre";
    crop.lock = fresh;
    crop.aspect = fresh ? cropAspectFor(CROP_OPEN_RATIO) : null;
    cropNote("");
    byId("crop-status").textContent = "";
    cropLineMode(false);
    byId("crop-stage").classList.remove("hidden");
    byId("crop-controls").classList.remove("hidden");
    byId("btn-crop-open").setAttribute("aria-pressed", "true");
    byId("btn-crop-open-bar").setAttribute("aria-pressed", "true");
    renderApplyScope();
    byId("step2-bench").classList.add("crop-active");
    cropLoadFrom(cropSavedOf(photo));
    cropLayout();
    cropRender();
    const info = requestServer(cropInfoUrl(photo), "GET").catch(function () { return null; });
    const controls = Object.assign({}, draftControls(), { geometry: CROP_NEUTRAL });
    const image = fetchDraftImageBlob(photo.id, controls).catch(function () { return null; });
    const results = await Promise.all([info, image]);
    if (seq !== crop.seq || !crop.open) return;
    const frame = results[0] && results[0].quadro;
    if (frame && frame.largura > 0 && frame.altura > 0) {
      crop.frameW = Number(frame.largura);
      crop.frameH = Number(frame.altura);
    }
    cropReshape();
    crop.proposal = results[0] ? results[0].proposta || null : null;
    crop.ready = true;
    cropLoadFrom(cropSavedOf(currentPhoto() || photo));
    cropLayout();
    cropRender();
    if (results[1]) {
      const img = byId("crop-img");
      const previous = crop.url;
      crop.url = URL.createObjectURL(results[1]);
      img.src = crop.url;
      if (previous) URL.revokeObjectURL(previous);
      if (!results[0] && img.naturalWidth && img.naturalHeight) {
        crop.frameW = img.naturalWidth;
        crop.frameH = img.naturalHeight;
        cropReshape();
        cropLayout();
        cropAfterChange();
      }
    } else {
      byId("crop-status").textContent = CROP_FAIL;
    }
  }

  /* Closes the tool; what she did is already kept. `refresh` shows the cropped photo again. */
  function cropClose(refresh) {
    /* F33: a turn not let go is written before the tool goes */
    const turning = crop.angleMoving;
    crop.angleMoving = false;
    if (!crop.open) return;
    if (turning) cropCommit();
    if (turning) saveRender();
    if (crop.gesture) cropEnd(crop.gesture.kind !== "line");  /* F68 */
    cropLineMode(false);
    crop.open = false;
    crop.seq += 1;
    byId("crop-stage").classList.add("hidden");
    byId("crop-controls").classList.add("hidden");
    byId("btn-crop-open").setAttribute("aria-pressed", "false");
    byId("btn-crop-open-bar").setAttribute("aria-pressed", "false");
    byId("step2-bench").classList.remove("crop-active");
    renderApplyScope();
    if (crop.url) {
      URL.revokeObjectURL(crop.url);
      crop.url = null;
    }
    byId("crop-img").removeAttribute("src");
    const changed = crop.dirty;
    crop.dirty = false;
    crop.photoId = null;
    if (refresh && changed) {
      autosaveIdle().then(function () {
        if (state.currentStep === 2 && !crop.open) refreshViewerImages();
      });
    }
  }

  /* The screen was drawn again: another photo closes the tool, an undo reads the photo again. */
  function cropAfterRender() {
    if (!crop.open) return;
    const photo = currentPhoto();
    if (!photo || photo.id !== crop.photoId || !cropAvailable()) {
      cropClose(false);
      return;
    }
    if (crop.gesture || auto.pending) return;
    const saved = cropSavedOf(photo);
    if (cropSig({ rotate_deg: saved.rotate_deg, crop: saved.crop }) === crop.savedSig) return;
    cropLoadFrom(saved);
    cropRender();
  }

  function cropToggle() {
    if (crop.open) cropClose(true); else cropOpen();
  }

  byId("crop-stage").classList.add("hidden");
  byId("crop-controls").classList.add("hidden");
  byId("btn-crop-open").addEventListener("click", cropToggle);
  byId("btn-crop-open-bar").addEventListener("click", cropToggle);
  byId("btn-crop-done").addEventListener("click", function () { cropClose(true); });
  byId("btn-crop-auto").addEventListener("click", cropAuto);
  byId("crop-line").classList.add("hidden");
  byId("btn-crop-line").addEventListener("click", function () { cropLineMode(!crop.lineMode); });
  byId("btn-crop-reset").addEventListener("click", cropReset);
  byId("btn-crop-flip").addEventListener("click", cropFlip);
  byId("btn-crop-lock").addEventListener("click", cropToggleLock);
  Object.keys(CROP_CHIPS).forEach(function (id) {
    byId("btn-crop-ratio-" + id).addEventListener("click", function () { cropSetRatio(CROP_CHIPS[id]); });
  });
  byId("crop-angle").addEventListener("input", function () { cropSetAngle(byId("crop-angle").value, false); });
  byId("crop-angle").addEventListener("change", function () { cropSetAngle(byId("crop-angle").value, true); });
  byId("crop-angle").addEventListener("dblclick", function () { cropSetAngle(0, true); });
  ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {  /* F33 */
    byId("crop-angle").addEventListener(name, function () {
      if (crop.angleMoving) cropSetAngle(byId("crop-angle").value, true);
    });
  });
  byId("crop-angle-num").addEventListener("change", function () {
    cropSetAngle(byId("crop-angle-num").value, true);
  });
  byId("crop-stage").addEventListener("pointerdown", cropBegin);
  byId("crop-stage").addEventListener("pointermove", cropMove);
  byId("crop-stage").addEventListener("pointerup", function () { cropEnd(true); });
  byId("crop-stage").addEventListener("pointercancel", function () { cropEnd(false); });
  byId("btn-bench-grid").addEventListener("click", function () { cropClose(false); });
  window.addEventListener("resize", function () {
    if (!crop.open) return;
    cropLayout();
    cropRender();
  });

  /* R opens and closes the tool; Enter finishes; Escape gives up the drag in progress. */
  window.addEventListener("keydown", function (ev) {
    if (state.currentStep !== 2) return;
    if (f34Busy()) return;  /* F34 */
    const modal = byId("group-modal");
    if (modal && !modal.classList.contains("hidden")) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tag = (ev.target && ev.target.tagName) ? String(ev.target.tagName).toLowerCase() : "";
    const typing = (tag === "input" && ev.target.type !== "range" && ev.target.type !== "checkbox"
      && ev.target.type !== "radio") || tag === "textarea" || tag === "select";
    if (typing) return;
    const key = String(ev.key || "");
    const stop = function () {
      ev.preventDefault();
      if (typeof ev.stopImmediatePropagation === "function") ev.stopImmediatePropagation();
    };
    if (key.toLowerCase() === "r") {
      if (crop.open && !cropAvailable()) {
        cropClose(false);
        return;
      }
      if (!crop.open && !cropAvailable()) return;
      stop();
      cropToggle();
    } else if (crop.open && key === "Enter") {
      stop();
      cropClose(true);
    } else if (crop.open && key === "Escape") {
      stop();
      if (crop.gesture) cropEnd(false);
      else if (crop.lineMode) cropLineMode(false);
      else cropClose(true);
    }
  }, true);
  /* CROP-UI-END */

