  /* DETALHE-BEGIN (F30): manual noise reduction and sharpening, "Levar também" and the view of a
     piece of the photo at its real size. A family (sharpen, luma, color) is either null
     (automatic) or complete: the server does not keep what a family in a request leaves out. */
  const DETAIL_DEFAULTS = {
    sharpen: { amount: 0.3, radius: 1, detail: 0.25, mask: 0 },
    luma: { amount: 0.3, detail: 0.5, contrast: 0 },
    color: { amount: 0.3, detail: 0.5, smooth: 0.5 },
  };
  const DETAIL_NAMES = { sharpen: "Nitidez", luma: "Granulado", color: "Pontos de cor" };
  const DETAIL_FAMILIES = Object.keys(DETAIL_DEFAULTS);
  const DETAIL_ALL = "detail_zerar";
  const DETAIL_ALL_KEYS = DETAIL_FAMILIES.map(function (family) {
    return "detail_" + family + "_auto";
  });
  /* What is on its way to the program, photo by photo: a photo opened again shows it. */
  const detailUnsaved = new Map();
  let detailPhotoId = null;
  state.detail = { sharpen: null, luma: null, color: null };

  /* The families one autosave name stands for ("detail_luma_contrast"), or null. */
  function detailFamilies(name) {
    if (name === "detail") return DETAIL_FAMILIES;
    const found = /^detail_(sharpen|luma|color)_/.exec(name);
    return found ? [found[1]] : null;
  }

  function detailCopy(value) {
    return value ? Object.assign({}, value) : null;
  }

  /* Two sets of controls, the later winning; the detail block is joined family by family. */
  function autosaveMerge(first, later) {
    const out = Object.assign({}, first || {}, later || {});
    const a = first && first.detail;
    const b = later && later.detail;
    if (a || b) out.detail = Object.assign({}, a || {}, b || {});
    return out;
  }

  /* The names of what a kept save holds, for reading it again from the screen. */
  function autosaveNames(controls) {
    const names = [];
    Object.keys(controls || {}).forEach(function (key) {
      if (key !== "detail") names.push(key);
      else {
        Object.keys(controls.detail).forEach(function (family) {
          names.push("detail_" + family + "_auto");
        });
      }
    });
    return names;
  }

  /* What the screen shows now for these names, in the shape the program takes. */
  function autosaveScreen(names) {
    const all = readSliders();
    const out = {};
    names.forEach(function (name) {
      const families = detailFamilies(name);
      if (!families) {
        out[name] = all[name];
        return;
      }
      out.detail = out.detail || {};
      families.forEach(function (family) {
        out.detail[family] = detailCopy(state.detail[family]);
      });
    });
    return out;
  }

  function autosaveCount(controls) {
    return autosaveNames(controls).length;
  }

  function detailSame(a, b) {
    if (!a || !b) return !a && !b;
    return Object.keys(a).every(function (key) {
      return Math.abs(a[key] - Number(b[key])) < 0.0005;
    });
  }

  function detailSaved(name, photo) {
    const saved = (photo.controls || {}).detail || {};
    return detailFamilies(name).every(function (family) {
      return detailSame(state.detail[family], saved[family]);
    });
  }

  function detailKeep(photoId, controls) {
    if (!controls.detail) return;
    detailUnsaved.set(photoId, Object.assign({}, detailUnsaved.get(photoId), controls.detail));
  }

  /* Nothing else of this photo waits to be saved: its unsaved copy is no longer needed. */
  function detailSettle(photoId) {
    const waiting = auto.waiting.some(function (job) {
      return job.epoch === auto.epoch && job.photoId === photoId;
    });
    if (!waiting) detailUnsaved.delete(photoId);
  }

  /* The panel shows the families of this photo, with what is not saved yet on top. */
  function detailPopulate(photo) {
    const saved = (photo.controls || {}).detail || {};
    const later = Object.assign(
      {}, (auto.failed.get(photo.id) || {}).detail, detailUnsaved.get(photo.id)
    );
    DETAIL_FAMILIES.forEach(function (family) {
      const value = Object.prototype.hasOwnProperty.call(later, family)
        ? later[family] : saved[family];
      state.detail[family] = detailCopy(value);
    });
    detailPhotoId = photo.id;
    detailRender();
  }

  /* A percentage on screen, 0 to 1 in the recipe; the radius is in points on both. */
  function detailShown(param, value) {
    return param === "radius" ? value : Math.round(value * 100);
  }

  function detailRender() {
    const photo = currentPhoto();
    const off = !photo || !photo.readable;
    DETAIL_FAMILIES.forEach(function (family) {
      const value = state.detail[family];
      byId("det-" + family + "-state").textContent = value
        ? "Manual · " + Math.round(value.amount * 100) : "Automático";
      byId("det-" + family + "-auto").classList.toggle("hidden", !value);
      Object.keys(DETAIL_DEFAULTS[family]).forEach(function (param) {
        const input = byId("det-" + family + "-" + param);
        const number = (value || DETAIL_DEFAULTS[family])[param];
        const shown = detailShown(param, number);
        const words = !value ? "Automático"
          : param === "radius" ? Number(shown).toFixed(1).replace(".", ",") + " px" : String(shown);
        input.value = String(shown);
        input.disabled = off;
        input.classList.toggle("det-automatic", !value);
        input.setAttribute("aria-valuetext", words);
        if (param !== "amount") byId("det-" + family + "-" + param + "-out").textContent = words;
      });
    });
    byId("btn-detail-view").disabled = off;
    byId("btn-detail-reset").disabled = off;
    detailTakeRender();
  }

  /* ---- "Levar também": nothing of Detalhe goes to other photos unless marked ---- */
  function detailTaken() {
    return DETAIL_FAMILIES.filter(function (family) {
      return Boolean(byId("det-take-" + family).checked);
    });
  }

  /* Adds the marked families to a request (null is automatic); unmarked: not a single field. */
  function detailAdd(controls, block) {
    const taken = detailTaken();
    if (!taken.length) return controls;
    controls.detail = {};
    taken.forEach(function (family) {
      controls.detail[family] = detailCopy((block || {})[family]);
    });
    return controls;
  }

  /* A selection without controls means "the saved light of the source": said in full when
     something of Detalhe goes along. */
  function detailForSelection(body, source) {
    if (!detailTaken().length) return;
    const saved = source.controls || {};
    const light = {};
    Object.keys(readSliders()).forEach(function (key) {
      light[key] = key === "bw" ? Boolean(saved.bw) : Number(saved[key] || 0);
    });
    body.controls = detailAdd(light, saved.detail);
  }

  function detailTakeWords(before, block) {
    const from = block === undefined ? state.detail : block || {};
    const said = detailTaken().map(function (family) {
      return DETAIL_NAMES[family] + (from[family] ? "" : " (volta ao automático)");
    });
    return said.length ? before + "Do Detalhe, vai junto: " + said.join(", ") + "." : "";
  }

  /* The older "Nitidez" and "Redução de ruído" lines of "Aplicar a todas" feed the automatic
     families only: they leave when every family they reach is manual or already goes along. */
  const LEGACY_FAMILIES = { sharpen: ["sharpen"], denoise: ["luma", "color"] };
  const allLegacy = {};

  function detailCovers(field) {
    const families = LEGACY_FAMILIES[field];
    return Boolean(families) && families.every(function (family) {
      return Boolean(state.detail[family]) || Boolean(byId("det-take-" + family).checked);
    });
  }

  function detailAllLines() {
    Object.keys(allLegacy).forEach(function (field) {
      allLegacy[field].classList.toggle("hidden", detailCovers(field));
    });
  }

  function detailTakeRender() {
    detailAllLines();
    const automatic = detailTaken().filter(function (family) { return !state.detail[family]; });
    const names = automatic.map(function (family) { return DETAIL_NAMES[family]; });
    byId("det-take-note").textContent = !detailTaken().length ? ""
      : names.length
        ? names.join(" e ") + (names.length > 1 ? " estão" : " está") + " em Automático: nas "
          + "outras fotos isso também volta ao automático."
        : "Vale ao aplicar ao grupo, à seleção ou a todas.";
  }

  function detailNewSession() {
    DETAIL_FAMILIES.forEach(function (family) { byId("det-take-" + family).checked = false; });
    detailUnsaved.clear();
    detailPhotoId = null;
    loupeClose(false);
  }

  /* ---- the controls ---- */
  DETAIL_FAMILIES.forEach(function (family) {
    Object.keys(DETAIL_DEFAULTS[family]).forEach(function (param) {
      const input = byId("det-" + family + "-" + param);
      const key = "detail_" + family + "_" + param;
      input.addEventListener("input", function () {
        const photo = currentPhoto();
        if (!photo || !photo.readable) return;
        const number = Number(input.value) || 0;
        const value = detailCopy(state.detail[family] || DETAIL_DEFAULTS[family]);
        value[param] = param === "radius" ? number : number / 100;
        state.detail[family] = value;
        detailRender();
        autosaveTouch(key);
        loupeOpen(false);
        loupeSync();
      });
      input.addEventListener("change", function () { autosaveCommit(key); });
      ["pointerup", "pointercancel", "blur", "keyup"].forEach(function (name) {
        input.addEventListener(name, function () { autosaveRelease(key); });
      });
    });
    byId("det-" + family + "-auto").addEventListener("click", function () {
      state.detail[family] = null;
      detailRender();
      byId("det-" + family + "-amount").focus();  /* this button is gone now */
      autosaveCommit("detail_" + family + "_auto");
      loupeSync();
    });
    byId("det-take-" + family).addEventListener("change", function () {
      detailTakeRender();
      focusBack(byId("det-take-" + family));
    });
  });

  byId("btn-detail-reset").addEventListener("click", function () {
    DETAIL_FAMILIES.forEach(function (family) { state.detail[family] = null; });
    detailRender();
    autosaveCommit(DETAIL_ALL);
    loupeSync();
  });

  /* ---- the view at 100% ---- */
  const LOUPE_MIN = 64;
  const LOUPE_MAX = 1600;
  const LOUPE_FAIL = "Não foi possível mostrar esta foto a 100%.";
  const loupe = {
    open: false, photoId: null, x: 0.5, y: 0.5, mode: "com", box: null, url: null,
    sig: "", turn: 0, busy: false, dirty: false, ctrl: null, drag: null, opener: null, size: "",
    /* `turn` counts every change; `era` only those that void what is on its way. */
    slow: null, era: 0, place: "",
  };
  const LOUPE_SLOW_MS = 400;
  const LOUPE_LOADING = "Carregando a foto em tamanho real…";

  /* "Carregando" is said only when the wait is long, and once per wait. */
  function loupeWaiting() {
    if (loupe.slow) return;
    loupe.slow = setTimeout(function () {
      if (loupe.open) byId("loupe-status").textContent = LOUPE_LOADING;
    }, LOUPE_SLOW_MS);
  }

  function loupeWaited() {
    clearTimeout(loupe.slow);
    loupe.slow = null;
    byId("loupe-status").textContent = "";
  }

  function loupeAvailable() {
    const photo = currentPhoto();
    return Boolean(state.sessionId && state.currentStep === 2 && !ovGridActive() && !crop.open
      && !stacksMode() && photo && photo.readable);
  }

  function loupeRatio() {
    return Number(window.devicePixelRatio) || 1;
  }

  /* Points of the photo that fit the view, one for each point of the screen. */
  function loupeAskedSize() {
    const view = byId("loupe-view");
    const side = function (css, fallback) {
      const wanted = Math.round((Number(css) || fallback) * loupeRatio());
      return Math.min(LOUPE_MAX, Math.max(LOUPE_MIN, wanted));
    };
    return { largura: side(view.clientWidth, 800), altura: side(view.clientHeight, 600) };
  }

  /* The light goes only while the program has not saved it: alone, the detail keeps the noise
     and sharpening already stored, so the piece is what the recording will make. */
  function loupeControls(photo) {
    const light = auto.pending || !autosaveMatches(photo) ? readSliders() : {};
    const block = {};
    DETAIL_FAMILIES.forEach(function (family) {
      block[family] = detailCopy(state.detail[family]);
    });
    return Object.assign(light, { detail: block });
  }

  function loupeSignature(photo) {
    return JSON.stringify([
      readSliders(), state.detail, loupe.mode, photo.geometria || null,
      (photo.controls || {}).denoise, (photo.controls || {}).sharpen,
    ]);
  }

  function loupeFree() {
    if (loupe.url) URL.revokeObjectURL(loupe.url);
    loupe.url = null;
    loupe.box = null;
    byId("loupe-img").removeAttribute("src");
    byId("loupe-img").classList.remove("provisional");
  }

  /* Until the first piece comes, the picture already on screen stands in for it, stretched to
     the real size at the same place. It is marked and "Carregando" is said: never taken for
     the real one. */
  function loupeProvisional() {
    if (!loupe.open || loupe.box || loupe.mode !== "com" || byId("loupe-error").textContent) {
      return;
    }
    const photo = currentPhoto();
    if (!photo || photo.id !== loupe.photoId) return;
    const size = viewerPhotoSize(photo);
    if (!size) {
      viewerAskSize(photo);  /* calls back here when it comes */
      return;
    }
    const screen = byId("img-after");
    if (!screen.src) return;
    if (slotPhoto.after !== photo.id && !screen.classList.contains("provisional")) return;
    const img = byId("loupe-img");
    img.src = screen.src;
    img.classList.add("provisional");
    loupe.box = {
      x0: 0, y0: 0, largura: size.largura, altura: size.altura,
      foto_largura: size.largura, foto_altura: size.altura, vista: loupeAskedSize(),
    };
    byId("loupe-status").textContent = LOUPE_LOADING;
    loupeMoveTo(loupe.x * size.largura, loupe.y * size.altura);
  }

  function loupeWords() {
    byId("loupe-tag").textContent = loupe.mode === "mascara" ? "Máscara da nitidez"
      : loupe.mode === "sem" ? "Sem redução de ruído e sem nitidez" : "Com Detalhe";
    byId("btn-loupe-compare").textContent = loupe.mode === "sem"
      ? "Ver com Detalhe" : "Ver sem Detalhe";
    byId("btn-loupe-mask")
      .setAttribute("aria-pressed", loupe.mode === "mascara" ? "true" : "false");
    const sharpen = state.detail.sharpen;
    byId("loupe-note").textContent = loupe.mode === "mascara" && !(sharpen && sharpen.mask > 0)
      ? "Com a Nitidez em Automático ou a Máscara em 0, a máscara é toda branca: a nitidez vale "
        + "na foto inteira."
      : "";
  }

  /* A slider she is dragging with the mouse does not take the keyboard back on closing:
     the arrows change photo again, as after any slider moved with the mouse. */
  function loupeOpener() {
    const held = document.activeElement || null;
    const dragged = focusUi.byPointer && FOCUS_BACK_RANGES.some(function (id) {
      return byId(id) === held;
    });
    return dragged ? null : held;
  }

  /* After an error, asking to see it again asks the program again. */
  function loupeRetry() {
    if (!byId("loupe-error").textContent) return;
    byId("loupe-error").textContent = "";
    loupeAsk();
  }

  /* `byButton`: she asked for it, so the keyboard goes there; a slider keeps its own. */
  function loupeOpen(byButton) {
    if (loupe.open) {
      loupeRetry();
      if (byButton) byId("loupe-view").focus();
      return;
    }
    if (!loupeAvailable()) return;
    const photo = currentPhoto();
    let at = { x: 0.5, y: 0.5 };
    if (state.zoom > VIEWER_MIN) at = viewerCentreOf("after", viewerScene());
    loupe.open = true;
    loupe.photoId = photo.id;
    loupe.x = Math.min(1, Math.max(0, at.x));
    loupe.y = Math.min(1, Math.max(0, at.y));
    loupe.mode = "com";
    loupe.sig = "";
    loupe.era += 1;
    viewerPrepareCancel();  /* what she asked for comes first */
    loupe.opener = loupeOpener();
    byId("loupe-error").textContent = "";
    byId("loupe-stage").classList.remove("hidden");
    if (byButton) byId("loupe-view").focus();
    loupeSync();
    loupeProvisional();
  }

  const LOUPE_PARTS = ["loupe-view", "btn-loupe-compare", "btn-loupe-mask", "btn-loupe-close"];

  function loupeClose(giveBack) {
    if (!loupe.open) return;
    const held = document.activeElement;
    const inside = LOUPE_PARTS.some(function (id) { return byId(id) === held; });
    loupe.open = false;
    loupe.turn += 1;
    loupe.era += 1;
    loupe.dirty = false;
    loupe.drag = null;
    if (loupe.ctrl) loupe.ctrl.abort();
    loupe.ctrl = null;
    loupeFree();
    byId("loupe-stage").classList.add("hidden");
    loupeWaited();
    byId("loupe-error").textContent = "";
    const back = loupe.opener;
    loupe.opener = null;
    if (giveBack && back && typeof back.focus === "function" && !back.disabled) back.focus();
    /* The keyboard never stays on something that is gone. */
    else if (inside && !giveBack) byId("btn-toggle-compare").focus();
    else if (inside && typeof held.blur === "function") held.blur();
  }

  /* Something may have changed: ask again only if the piece would be another picture. */
  function loupeSync() {
    if (!loupe.open) return;
    const photo = currentPhoto();
    if (!loupeAvailable() || photo.id !== loupe.photoId) {
      loupeClose(false);
      return;
    }
    const sig = loupeSignature(photo);
    if (sig === loupe.sig) return;
    loupe.sig = sig;
    loupe.turn += 1;  /* an answer on its way is now of an older picture */
    const place = JSON.stringify(photo.geometria || null);
    if (place !== loupe.place) {
      loupe.place = place;
      loupe.era += 1;  /* and after a new crop or turn it is of another frame: not shown */
    }
    loupeWords();
    loupeAsk();
  }

  function loupeAsk() {
    if (!loupe.open) return;
    loupe.dirty = true;
    if (!loupe.busy) loupePump();
  }

  /* One request at a time; what waits is only the last position and adjustment. */
  async function loupePump() {
    loupe.busy = true;
    let conflict = false;
    while (loupe.open && loupe.dirty) {
      loupe.dirty = false;
      const turn = loupe.turn;
      const era = loupe.era;
      const photo = currentPhoto();
      if (!photo || photo.id !== loupe.photoId) break;
      const ctrl = typeof AbortController === "function" ? new AbortController() : null;
      loupe.ctrl = ctrl;
      loupeWaiting();
      const size = loupeAskedSize();
      loupe.size = size.largura + "x" + size.altura;
      const body = Object.assign(
        { controls: loupeControls(photo), x: loupe.x, y: loupe.y },
        size, { modo: loupe.mode, ultimo_vale: true }
      );
      try {
        const resp = await fetch(
          "/api/sessions/" + encodeURIComponent(state.sessionId)
          + "/photos/" + encodeURIComponent(photo.id) + "/recorte",
          {
            method: "POST",
            headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
            body: JSON.stringify(body),
            signal: ctrl ? ctrl.signal : undefined,
          }
        );
        if (resp.status === 409) {
          if (turn !== loupe.turn) continue;  /* a newer one is asked next */
          /* asked once more; the second time it is said */
          if (conflict) loupeFailed(LOUPE_FAIL);
          else loupe.dirty = true;
          conflict = !conflict;
          continue;
        }
        conflict = false;
        if (!resp.ok) {
          if (turn !== loupe.turn) continue;
          let words = LOUPE_FAIL;
          try { words = (await resp.json()).erro || words; } catch (_e) { /* the usual words */ }
          if (turn === loupe.turn) loupeFailed(words);
          continue;
        }
        const box = JSON.parse(resp.headers.get("X-Fotolote-Recorte"));
        const blob = await resp.blob();
        /* One request at a time: a position she already passed is never put over a newer one,
           so it is shown while she is still moving. */
        await loupeShow(blob, box, era);
      } catch (_err) {
        if (turn === loupe.turn) loupeFailed(LOUPE_FAIL);
      }
    }
    loupe.busy = false;
    loupeWaited();
  }

  function loupeFailed(words) {
    loupeFree();
    byId("loupe-error").textContent = words;
  }

  async function loupeShow(blob, box, era) {
    const url = URL.createObjectURL(blob);
    /* Decoded aside first: the picture and its new place change in the same frame. */
    const probe = document.createElement("img");
    probe.src = url;
    if (typeof probe.decode === "function") await probe.decode();
    if (era !== loupe.era) {
      URL.revokeObjectURL(url);
      return;
    }
    const img = byId("loupe-img");
    const previous = loupe.url;
    if (loupe.box && loupe.box.vista) byId("loupe-status").textContent = "";  /* provisional out */
    loupe.url = url;
    loupe.box = box;
    img.src = url;
    img.classList.remove("provisional");
    if (previous) URL.revokeObjectURL(previous);
    byId("loupe-error").textContent = "";
    /* The centre she can reach with this size of piece: no dead travel at the borders. */
    loupeMoveTo(loupe.x * box.foto_largura, loupe.y * box.foto_altura);
  }

  /* The centre, in points of the photo, kept where the piece stays inside the photo. */
  function loupeMoveTo(px, py) {
    const box = loupe.box;
    const piece = box.vista || box;  /* the provisional picture is the whole photo */
    const inside = function (at, size, whole) {
      size = Math.min(size, whole);
      return Math.min(whole - size / 2, Math.max(size / 2, at)) / whole;
    };
    loupe.x = inside(px, piece.largura, box.foto_largura);
    loupe.y = inside(py, piece.altura, box.foto_altura);
    loupePlace();
  }

  /* One point of the photo on one point of the screen, moved by what she already dragged. */
  function loupePlace() {
    const box = loupe.box;
    if (!box) return;
    const ratio = loupeRatio();
    const view = byId("loupe-view");
    const img = byId("loupe-img");
    const w = box.largura / ratio;
    const h = box.altura / ratio;
    const snap = function (value) { return Math.round(value * ratio) / ratio + "px"; };
    const dx = box.x0 - (loupe.x * box.foto_largura - box.largura / 2);
    const dy = box.y0 - (loupe.y * box.foto_altura - box.altura / 2);
    img.style.width = w + "px";
    img.style.height = h + "px";
    img.style.left = snap(((Number(view.clientWidth) || w) - w) / 2 + dx / ratio);
    img.style.top = snap(((Number(view.clientHeight) || h) - h) / 2 + dy / ratio);
  }

  /* Moves by points of the photo and asks for the piece of the new place. */
  function loupeMove(px, py) {
    if (!loupe.box) return;
    const before = loupe.x + ":" + loupe.y;
    loupeMoveTo(px, py);
    if (before !== loupe.x + ":" + loupe.y) loupeAsk();
  }

  const LOUPE_ARROWS = {
    ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
  };

  function loupeKey(ev, tag) {
    if (!loupe.open || ev.ctrlKey || ev.metaKey || ev.altKey) return false;
    if (ev.key === "Escape") {
      ev.preventDefault();
      loupeClose(true);
      return true;
    }
    const way = LOUPE_ARROWS[ev.key];
    if (!way || tag === "input" || tag === "select" || tag === "textarea") return false;
    ev.preventDefault();
    if (!loupe.box) loupeRetry();
    else {
      const share = ev.shiftKey ? 0.5 : 0.15;
      const piece = loupe.box.vista || loupe.box;
      loupeMove(
        loupe.x * loupe.box.foto_largura + way[0] * piece.largura * share,
        loupe.y * loupe.box.foto_altura + way[1] * piece.altura * share
      );
    }
    return true;
  }

  function loupeMode(mode) {
    loupe.mode = loupe.mode === mode ? "com" : mode;
    loupe.era += 1;
    loupeFree();  /* never a picture under the words of another */
    loupeSync();
  }

  byId("loupe-stage").classList.add("hidden");
  byId("btn-detail-view").addEventListener("click", function () { loupeOpen(true); });
  byId("btn-loupe-close").addEventListener("click", function () { loupeClose(true); });
  byId("btn-loupe-compare").addEventListener("click", function () { loupeMode("sem"); });
  byId("btn-loupe-mask").addEventListener("click", function () { loupeMode("mascara"); });
  ["btn-toggle-compare", "btn-bench-grid"].forEach(function (id) {
    byId(id).addEventListener("click", function () { loupeClose(false); });
  });
  byId("chk-side-by-side").addEventListener("change", function () { loupeClose(false); });
  byId("loupe-view").addEventListener("pointerdown", function (ev) {
    if (ev.button || !loupe.box) return;
    loupe.drag = {
      x: ev.clientX, y: ev.clientY,
      px: loupe.x * loupe.box.foto_largura, py: loupe.y * loupe.box.foto_altura,
    };
    const view = byId("loupe-view");
    if (typeof view.setPointerCapture === "function") {
      try { view.setPointerCapture(ev.pointerId); } catch (_e) { /* the pointer already left */ }
    }
  });
  byId("loupe-view").addEventListener("pointermove", function (ev) {
    const d = loupe.drag;
    if (!d) return;
    const ratio = loupeRatio();
    loupeMove(d.px - (ev.clientX - d.x) * ratio, d.py - (ev.clientY - d.y) * ratio);
  });
  ["pointerup", "pointercancel"].forEach(function (name) {
    byId("loupe-view").addEventListener(name, function () { loupe.drag = null; });
  });
  /* A wider or taller view (the window, the side panel) asks for a piece of its size. */
  function loupeResized() {
    const size = loupeAskedSize();
    if (size.largura + "x" + size.altura !== loupe.size) loupeAsk();
    else loupePlace();
  }
  window.addEventListener("resize", loupeResized);
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(function () {
      if (loupe.open) loupeResized();
    }).observe(byId("loupe-view"));
  }

  function detailAfterRender() {
    const photo = currentPhoto();
    if (photo && photo.id !== detailPhotoId) detailPopulate(photo);
    else detailRender();
    loupeSync();
  }
  /* DETALHE-END */

