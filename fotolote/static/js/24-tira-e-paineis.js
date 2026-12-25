  /* FILMSTRIP-UI-BEGIN: tira de fotos, o único jeito de trocar de foto nos passos 2 e 3 */
  const STRIP_SLOT = 88;
  const STRIP_MARGIN = 6;
  const STRIP_DEFAULT_WIDTH = 1280;
  const STRIP_THUMB_LIMIT = 400;
  const STRIP_THUMB_PARALLEL = 4;
  const STRIP_WHEEL_LINE = 40;
  const STRIP_FILTER_NAMES = {
    all: "Todas as fotos",
  };
  const strip = {
    sessionId: null,
    ids: [],
    map: {},
    drawn: "",
    revealed: "",
    nodes: new Map(),
    thumbs: new Map(),
    waiting: new Map(),
    wanted: {},
    queue: [],
    active: 0,
    epoch: 0,
    framePending: false,
    smallThumbs: true,
    smallSeen: false,
  };

  /* The only place that knows where a thumbnail comes from: the small picture made for
     the strip, or the full preview when this program does not offer the small one. */
  function thumbPath(photoId, revision, small) {
    const base = "/api/sessions/" + encodeURIComponent(state.sessionId);
    const rev = encodeURIComponent(String(revision || 0));
    if (small) {
      return base + "/photos/" + encodeURIComponent(photoId) + "/thumb?rev=" + rev;
    }
    return base + "/preview/" + encodeURIComponent(photoId) + "?variant=after&rev=" + rev;
  }

  function fetchStripThumb(job) {
    const small = strip.smallThumbs;
    return fetch(thumbPath(job.photoId, job.rev, small), {
      headers: { "X-Fotolote-Token": authKey },
      priority: "low",
    }).then(function (resp) {
      if (resp && resp.ok) {
        if (small) strip.smallSeen = true;
        return resp.blob();
      }
      if (small && resp && resp.status === 404 && !strip.smallSeen) {
        strip.smallThumbs = false;
        return fetchStripThumb(job);
      }
      return null;
    });
  }

  function resetStripForSession(sessionId) {
    ++strip.epoch;
    strip.sessionId = sessionId;
    strip.thumbs.forEach(function (url) { URL.revokeObjectURL(url); });
    strip.thumbs.clear();
    strip.waiting.clear();
    strip.nodes.clear();
    strip.queue = [];
    strip.wanted = {};
    strip.drawn = "";
    strip.revealed = "";
  }

  function pumpStripThumbs() {
    while (strip.active < STRIP_THUMB_PARALLEL && strip.queue.length) {
      const job = strip.queue.shift();
      if (job.epoch !== strip.epoch) continue;
      if (!strip.wanted[job.key]) {
        /* She moved on before its turn: skip it, a later draw asks again if needed. */
        strip.waiting.delete(job.key);
        continue;
      }
      strip.active += 1;
      fetchStripThumb(job)
        .then(function (blob) {
          if (job.epoch !== strip.epoch || !blob) return;
          const url = URL.createObjectURL(blob);
          strip.thumbs.set(job.key, url);
          (strip.waiting.get(job.key) || []).forEach(function (img) { img.src = url; });
        })
        .catch(function () {
          /* a missing thumbnail never blocks the photo */
        })
        .then(function () {
          strip.active -= 1;
          if (job.epoch === strip.epoch) strip.waiting.delete(job.key);
          pumpStripThumbs();
        });
    }
  }

  function loadStripThumb(img, photo) {
    const key = photo.id + "|" + photo.recipe_revision_id;
    if (strip.thumbs.has(key)) {
      img.src = strip.thumbs.get(key);
      return;
    }
    const waiting = strip.waiting.get(key);
    if (waiting) {
      waiting.push(img);
      return;
    }
    strip.waiting.set(key, [img]);
    strip.queue.push({
      key: key, photoId: photo.id, rev: photo.recipe_revision_id, epoch: strip.epoch,
    });
  }

  function trimStripThumbs() {
    if (strip.thumbs.size <= STRIP_THUMB_LIMIT) return;
    Array.from(strip.thumbs.keys()).forEach(function (key) {
      if (!strip.wanted[key]) {
        URL.revokeObjectURL(strip.thumbs.get(key));
        strip.thumbs.delete(key);
      }
    });
  }

  function stripMarks(photo) {
    const marks = [];
    if (photo.is_reference) {
      marks.push(["film-mark film-mark-ref", "i-star", "Foto de referência do grupo"]);
    }

    if (photo.is_exception) {
      marks.push(["film-mark film-mark-single", "i-pencil", "Tem ajuste só dela"]);
    }
    if (photo.left_out) {
      marks.push(["film-mark film-mark-out", "i-close", "Fora da gravação"]);
    }
    if (photo.geometria) {
      marks.push(["film-mark film-mark-geo", "i-rotate", "Foto cortada ou girada"]);
    }
    return marks;
  }

  function makeStripThumb(photo, index, current, marks) {
    const node = document.createElement("div");
    node.className = "film-thumb" + (current ? " current" : "")
      + (selShowsInStrip(photo.id) ? " selected" : "")
      + (photo.left_out ? " left-out" : "")
      + (photo.readable ? "" : " unreadable");
    node.id = "film-" + photo.id;
    node.setAttribute("role", "option");
    node.setAttribute("data-photo", photo.id);
    node.setAttribute("aria-selected", current ? "true" : "false");
    const words = marks.map(function (m) { return m[2].toLowerCase(); });
    node.setAttribute("aria-label", [photo.filename].concat(words).join(", "));
    node.title = photo.filename;
    node.style.left = (index * STRIP_SLOT) + "px";
    if (photo.readable) {
      const img = document.createElement("img");
      img.alt = "";
      img.draggable = false;
      node.appendChild(img);
      loadStripThumb(img, photo);
    } else {
      node.appendChild(makeEl("span", "sem leitura", "film-missing"));
    }
    if (marks.length) {
      const row = makeEl("span", undefined, "film-marks");
      marks.forEach(function (m) { row.appendChild(markNode(m)); });
      node.appendChild(row);
    }
    node.addEventListener("click", function (ev) { stripClick(photo.id, ev); });
    return node;
  }

  function stripMetrics() {
    const box = byId("filmstrip");
    const width = Number(box.clientWidth) || STRIP_DEFAULT_WIDTH;
    const maxLeft = Math.max(0, strip.ids.length * STRIP_SLOT - width);
    const left = Math.min(Math.max(Number(box.scrollLeft) || 0, 0), maxLeft);
    return { box: box, width: width, maxLeft: maxLeft, left: left };
  }

  /* Draws only the thumbnails around what is visible; the rest of the track stays empty. */
  function drawStrip() {
    strip.framePending = false;
    if (byId("filmstrip-bar").classList.contains("hidden")) return;
    const m = stripMetrics();
    const ids = strip.ids;
    const first = Math.max(0, Math.floor(m.left / STRIP_SLOT) - STRIP_MARGIN);
    const last = Math.min(
      ids.length - 1, Math.ceil((m.left + m.width) / STRIP_SLOT) + STRIP_MARGIN
    );
    const plan = [];
    const wanted = {};
    for (let i = first; i <= last; i += 1) {
      const photo = strip.map[ids[i]];
      const current = photo.id === state.selectedPhotoId;
      const marks = stripMarks(photo);
      const signature = [
        i, photo.id, photo.recipe_revision_id, current ? 1 : 0, photo.readable ? 1 : 0,
        selShowsInStrip(photo.id) ? 1 : 0,
        photo.filename, pendingAlerts(photo).join("/"),
        marks.map(function (x) { return x[1]; }).join(""),
      ].join("|");
      wanted[photo.id + "|" + photo.recipe_revision_id] = true;
      plan.push({ photo: photo, index: i, current: current, marks: marks, signature: signature });
    }
    strip.wanted = wanted;
    const drawn = plan.map(function (x) { return x.signature; }).join("\n");
    if (drawn === strip.drawn) {
      pumpStripThumbs();
      return;
    }
    strip.drawn = drawn;
    const track = byId("filmstrip-track");
    const kept = new Map();
    track.innerHTML = "";
    plan.forEach(function (item) {
      const old = strip.nodes.get(item.photo.id);
      const node = old && old.signature === item.signature
        ? old.node
        : makeStripThumb(item.photo, item.index, item.current, item.marks);
      kept.set(item.photo.id, { signature: item.signature, node: node });
      track.appendChild(node);
    });
    strip.nodes = kept;
    const openId = state.selectedPhotoId;
    m.box.setAttribute("aria-activedescendant", kept.has(openId) ? "film-" + openId : "");
    trimStripThumbs();
    pumpStripThumbs();
  }

  function scheduleStripDraw() {
    if (typeof requestAnimationFrame !== "function") {
      drawStrip();
      return;
    }
    if (strip.framePending) return;
    strip.framePending = true;
    requestAnimationFrame(drawStrip);
  }

  /* Brings the open photo into view, with one neighbour showing on each side. */
  function revealStripPhoto(index) {
    const m = stripMetrics();
    const start = index * STRIP_SLOT;
    let left = m.left;
    if (start - STRIP_SLOT < left) {
      left = start - STRIP_SLOT;
    } else if (start + 2 * STRIP_SLOT > left + m.width) {
      left = start + 2 * STRIP_SLOT - m.width;
    }
    m.box.scrollLeft = Math.min(Math.max(left, 0), m.maxLeft);
  }

  function renderStripHead(index) {
    const total = strip.ids.length;
    const inGroups = state.currentStep === 2;
    byId("filmstrip-groups").classList.toggle("hidden", !inGroups);
    let label = STRIP_FILTER_NAMES[state.reviewFilter] || "";
    if (inGroups) {
      const groups = state.data.groups;
      const grp = currentGroup();
      const at = grp ? groups.findIndex(function (g) { return g.id === grp.id; }) : -1;
      label = grp
        ? "Grupo " + (at + 1) + " de " + formatCount(groups.length) + " · " + grp.camera_label
        : "";
      byId("btn-strip-group-prev").disabled = at <= 0;
      byId("btn-strip-group-next").disabled = at < 0 || at >= groups.length - 1;
    }
    byId("filmstrip-label").textContent = label;
    let count = "Nenhuma foto neste filtro";
    if (total && index >= 0) {
      count = "Foto " + formatCount(index + 1) + " de " + formatCount(total);
    } else if (total) {
      count = formatCount(total) + (total === 1 ? " foto" : " fotos");
    }
    byId("filmstrip-count").textContent = count;
  }

  function renderFilmstrip() {
    const bar = byId("filmstrip-bar");
    const shown = Boolean(state.data && state.sessionId)
      && (state.currentStep === 2 || state.currentStep === 3) && !stacksMode()
      && !ovGridActive();
    bar.classList.toggle("hidden", !shown);
    renderSelectionBar();
    if (!shown) {
      return;
    }
    strip.map = photosMap();
    strip.ids = stepPhotoSequence().filter(function (id) { return Boolean(strip.map[id]); });
    const index = strip.ids.indexOf(state.selectedPhotoId);
    renderStripHead(index);
    byId("filmstrip-track").style.width = (strip.ids.length * STRIP_SLOT) + "px";
    const where = [
      state.currentStep, state.currentStep === 2 ? state.selectedGroupId : state.reviewFilter,
      strip.ids.length, strip.ids[0], state.selectedPhotoId,
    ].join("|");
    if (index >= 0 && where !== strip.revealed) {
      revealStripPhoto(index);
    }
    strip.revealed = where;
    drawStrip();
  }

  function stepGroup(delta) {
    const grp = currentGroup();
    if (!grp || !state.data) {
      return;
    }
    const groups = state.data.groups;
    const target = groups[groups.findIndex(function (g) { return g.id === grp.id; }) + delta];
    if (target) {
      openGroupFromList(target);
    }
  }

  /* Changing group takes the marks off the photos of the other one, and says so. */
  function openGroupFromList(group) {
    if (navLocked()) return;
    const marked = sel.ids.size;
    openGroup(group);
    if (marked > 1) showBanner(selDroppedText(marked));
  }

  byId("btn-strip-group-prev").addEventListener("click", function () { stepGroup(-1); });
  byId("btn-strip-group-next").addEventListener("click", function () { stepGroup(1); });
  byId("filmstrip").addEventListener("scroll", scheduleStripDraw);
  byId("filmstrip").addEventListener("wheel", function (ev) {
    const m = stripMetrics();
    const sideways = Math.abs(Number(ev.deltaX) || 0) > Math.abs(Number(ev.deltaY) || 0);
    let delta = Number(sideways ? ev.deltaX : ev.deltaY) || 0;
    if (ev.deltaMode === 1) delta *= STRIP_WHEEL_LINE;
    if (!delta) return;
    ev.preventDefault();
    m.box.scrollLeft = Math.min(Math.max(m.left + delta, 0), m.maxLeft);
    scheduleStripDraw();
  }, { passive: false });
  window.addEventListener("resize", scheduleStripDraw);
  /* FILMSTRIP-UI-END */

  /* BENCH-UI-BEGIN: seções que abrem e fecham e painel esquerdo que se recolhe */
  const SECTIONS_KEY = "fotolote.secoes";
  const LEFT_PANEL_KEY = "fotolote.painelEsquerdo";
  const SECTION_IDS = ["sec-light", "sec-detail", "presets-panel", "sec-color", "sec-crop"];
  const LEFT_PANEL_NAMES = { 2: "os grupos" };

  /* Remembering is a comfort: a browser that refuses storage must not break the screen. */
  function readStored(key) {
    try {
      return localStorage.getItem(key);
    } catch (_e) {
      return null;
    }
  }

  function writeStored(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (_e) {
      /* nothing to do: the choice lasts only until the page is closed */
    }
  }

  function storedSections() {
    try {
      const parsed = JSON.parse(readStored(SECTIONS_KEY) || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_e) {
      return {};
    }
  }

  function setLeftCollapsed(collapsed) {
    [2].forEach(function (n) {
      byId("step-" + n).classList.toggle("left-collapsed", collapsed);
      const button = byId("btn-left-toggle-" + n);
      const words = (collapsed ? "Mostrar " : "Esconder ") + LEFT_PANEL_NAMES[n];
      button.setAttribute("aria-expanded", collapsed ? "false" : "true");
      button.setAttribute("aria-label", words);
      button.setAttribute("title", words);
    });
  }

  (function wireBench() {
    const saved = storedSections();
    SECTION_IDS.forEach(function (id) {
      const section = byId(id);
      if (typeof saved[id] === "boolean") section.open = saved[id];
      section.addEventListener("toggle", function () {
        const next = storedSections();
        next[id] = Boolean(section.open);
        writeStored(SECTIONS_KEY, JSON.stringify(next));
      });
    });
    let collapsed = readStored(LEFT_PANEL_KEY) === "fechado";
    setLeftCollapsed(collapsed);
    [2].forEach(function (n) {
      byId("btn-left-toggle-" + n).addEventListener("click", function () {
        collapsed = !collapsed;
        setLeftCollapsed(collapsed);
        writeStored(LEFT_PANEL_KEY, collapsed ? "fechado" : "aberto");
        /* F37: the keyboard stays on the button, never inside the panel that closed. */
        byId("btn-left-toggle-" + n).focus();
        benchRelayout();
      });
    });
  })();
  /* F37: the photo gained or lost room: the same work a resize of the window does. */
  function benchRelayout() {
    viewerLayout();
    loupeResized();
    if (!crop.open) return;
    cropLayout();
    cropRender();
  }
  /* BENCH-UI-END */

  /* F37-BEGIN: one of the drawings of the sprite in index.html */
  function iconNode(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#" + name);
    svg.appendChild(use);
    return svg;
  }

  function markNode(mark) {
    const node = makeEl("span", undefined, mark[0]);
    node.setAttribute("role", "img");
    node.setAttribute("aria-label", mark[2]);
    node.setAttribute("title", mark[2]);
    node.appendChild(iconNode(mark[1]));
    return node;
  }
  /* F37-END */

