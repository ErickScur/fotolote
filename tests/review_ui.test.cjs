const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

/* The script and the sheet of the screen, joined from their parts in the order served. */
function readStatic(asset) {
  const folder = asset.endsWith(".js") ? "js" : "css";
  const dir = `fotolote/static/${folder}`;
  return fs.readdirSync(dir).filter((name) => name.endsWith(`.${folder}`)).sort()
    .map((name) => fs.readFileSync(`${dir}/${name}`, "utf8")).join("");
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => {
    resolve = a;
    reject = b;
  });
  return { promise, resolve, reject };
}
async function settle() {
  for (let i = 0; i < 30; i++) await Promise.resolve();
}
function harness(opts = {}) {
  const elements = new Map(),
    listeners = {},
    calls = [],
    pending = [],
    exports = [],
    approvals = [];
  const timers = [],
    focusLog = [],
    blurLog = [],
    fetchLog = [],
    thumbCalls = [],
    wire = Boolean(opts.wire), /* each answer is a copy, as over the network */
    tags = Boolean(opts.tags), /* each picture says which request made it */
    decodes = [],
    noSmallThumbs = Boolean(opts.noSmallThumbs),
    storage = new Map(Object.entries(opts.storage || {}));
  let mode = "ok",
    decode = "ok",
    blobId = 0,
    netFail = false,
    badJson = false,
    exportApi = null,
    miscApi = null,
    presetApi = null,
    geoApi = null,
    queueApi = opts.queue || null,
    careApi = null,
    groupApi = null,
    extraApi = opts.extra || null,
    stacksApi = null,
    cropApi = null; /* DETALHE: the piece shown at 100% */
  const cropCalls = [],
    revoked = [];
  /* F33: the list of ensaios; by default one session is open and the list is empty. */
  let libraryApi = opts.library || null;
  const stacksCalls = [],
    observers = [],
    filterBtns = [];
  const queueCalls = [],
    careCalls = [];
  const geoCalls = [],
    bodies = [];
  const presetCalls = [],
    drafts = [],
    downloads = [];
  /* ALERTS-UI-TESTS harness: alert routes of one photo, kept apart from the other calls. */
  let alertApi = opts.alerts || null,
    approvalApi = null;
  const alertCalls = [];
  const defaultAlerts = (short, method) => {
    const found = data.photos.find((p) => short.startsWith(`/photos/${p.id}/alerts`));
    if (method !== "GET" || !found) return { status: 400, body: { erro: "O pedido é inválido." } };
    const names = found.alerts || [];
    return {
      status: 200,
      body: {
        source_id: found.id,
        recipe_revision_id: found.recipe_revision_id,
        pendentes: names.length,
        dispensados: 0,
        avisos: names.map((aviso) => ({
          aviso,
          titulo: aviso,
          explicacao: `O programa viu: ${aviso}.`,
          o_que_fazer: "Confira a foto.",
          estado: "pendente",
          pode_dispensar: aviso !== "Falha de leitura",
          regiao: null,
          correcao: null,
        })),
      },
    };
  };
  class Element {
    constructor() {
      this.value = "0";
      this.textContent = "";
      this.src = "";
      this.style = {};
      this.children = [];
      this.listeners = {};
      this.attrs = {};
      this.disabled = false;
      this.checked = false;
      this.dataset = {};
      this.scrollLeft = 0;
      this.focus = () => {
        focusLog.push(this.id);
        context.document.activeElement = this;
      };
      this.blur = () => {
        blurLog.push(this.id);
      };
      this.tagName = "DIV";
      const classes = new Set();
      this.classList = {
        add: (x) => classes.add(x),
        remove: (x) => classes.delete(x),
        contains: (x) => classes.has(x),
        toggle: (x, on) => (on ? classes.add(x) : classes.delete(x)),
      };
    }
    set innerHTML(x) {
      this.children = [];
    }
    setAttribute(k, v) {
      this.attrs[k] = v;
    }
    getAttribute(k) {
      return this.attrs[k];
    }
    removeAttribute(k) {
      if (k === "src") this.src = "";
    }
    replaceChildren(...items) { this.children = items; }
    append(...items) { this.children.push(...items); }
    appendChild(x) {
      this.children.push(x);
    }
    addEventListener(k, fn) {
      (this.listeners[k] ??= []).push(fn);
    }
    async emit(k, ev = {}) {
      for (const fn of this.listeners[k] || [])
        await fn({ target: this, preventDefault() {}, ...ev });
    }
    decode() {
      if (decode === "hold") {
        const d = deferred();
        decodes.push(d);
        return d.promise;
      }
      return decode === "fail"
        ? Promise.reject(new Error("decode"))
        : Promise.resolve();
    }
  }
  const el = (id) => {
    if (!elements.has(id)) {
      const made = new Element();
      made.id = id;
      if (/^export-(dest|creator|copyright)-input$/.test(id)) made.value = "";
      if (/^export-extra-\d-dest$/.test(id)) made.value = "";
      if (/^export-extra-\d-type$/.test(id)) made.value = "pen_drive";
      if (/^preset-(save|duplicate)-(name|scene)$/.test(id)) made.value = "";
      if (id === "preset-intensity") made.value = "100";
      if (id === "preset-scope-grupo") made.checked = true;
      elements.set(id, made);
    }
    return elements.get(id);
  };
  el("group-modal").classList.add("hidden");
  for (const name of ["alerts", "sample", "all", "stacks"]) {
    const b = new Element();
    b.attrs["data-filter"] = name;
    b.id = `filter-${name}`;
    filterBtns.push(b);
  }
  const photos = ["p1", "p2"].map((id) => ({
    id,
    filename: id,
    readable: true,
    group_id: "g",
    controls: {},
    alerts: ["alert"],
    recipe_revision_id: 1,
  }));
  const data = {
    session_id: "s",
    photos,
    groups: [
      {
        id: "g",
        member_ids: ["p1", "p2"],
        reference_source_id: "p1",
        exception_ids: [],
        camera_label: "camera",
      },
    ],
    summary: {},
    active_seconds: { total: 0 },
  };
  const step = new Element();
  step.attrs["data-step"] = "3";
  /* F26: "3" used to be Conferir. The open photo now lives in step 2, so the old default click
     goes to step 2 and opens one photo; the real step 3 only holds the similar photos. */
  const stepEmit = step.emit.bind(step);
  step.emit = async (name, ev) => {
    if (name !== "click" || step.attrs["data-step"] !== "3") return stepEmit(name, ev);
    step.attrs["data-step"] = "2";
    await stepEmit(name, ev);
    step.attrs["data-step"] = "3";
    await settle();
    await el("btn-view-photo").emit("click");
    await settle();
  };
  const viewports = ["before", "after", "review"].map((pane) => {
    const vp = new Element();
    vp.attrs["data-pane"] = pane;
    vp.id = `vp-${pane}`;
    return vp;
  });
  const context = {
    document: {
      getElementById: el,
      querySelector: () => ({ content: "key" }),
      querySelectorAll: (q) =>
        q === ".step-btn"
          ? [step]
          : q === ".filter-btn"
            ? filterBtns
            : q === ".pan-viewport"
              ? viewports /* VIEWER-ZOOM-TESTS: the three photo viewports */
              : [],
      createTextNode: (text) => ({textContent: text}),
      createElementNS: (_ns, tag) => {
        const made = new Element();
        made.tagName = String(tag).toUpperCase();
        return made;
      },
      createElement: (tag) => {
        const made = new Element();
        made.tagName = String(tag).toUpperCase();
        if (tag === "a") made.click = () => downloads.push({ href: made.href, name: made.download });
        return made;
      },
    },
    window: {
      location: { search: "", pathname: "/" },
      addEventListener: (k, f) => (listeners[k] ??= []).push(f),
    },
    URLSearchParams,
    Blob,
    AbortController,
    ...(opts.io
      ? {
          IntersectionObserver: class {
            constructor(fn) {
              this.fn = fn;
              this.seen = new Set();
              observers.push(this);
            }
            observe(node) {
              this.seen.add(node);
            }
            unobserve(node) {
              this.seen.delete(node);
            }
            disconnect() {
              this.seen.clear();
            }
          },
        }
      : {}),
    URL: {
      createObjectURL: (b) => `blob:${++blobId}` + (b && b.tag ? `#${b.tag}` : ""),
      revokeObjectURL: (url) => revoked.push(url),
    },
    setInterval() {},
    localStorage: {
      getItem: (k) => {
        if (opts.noStorage) throw new Error("storage blocked");
        return storage.has(k) ? storage.get(k) : null;
      },
      setItem: (k, v) => {
        if (opts.noStorage) throw new Error("storage blocked");
        storage.set(k, String(v));
      },
    },
    setTimeout: (fn, ms) => {
      if (ms !== 1000 && ms !== 2000 && ms !== 1500 && ms !== 6000 && !(opts.place && ms === 1200)) return setTimeout(fn, ms);
      /* F09: the clock of the photo seen is not a poll: pendingTimers() leaves it out. */
      const timer = { fn, fake: true, banner: ms === 6000 || fn.name === "seenSend" };
      timers.push(timer);
      return timer;
    },
    clearTimeout: (id) => {
      if (id && id.fake) id.cancelled = true;
      else clearTimeout(id);
    },
    fetch: async (path, opts) => {
      fetchLog.push({ path, method: (opts && opts.method) || "GET", keepalive: Boolean(opts && opts.keepalive), signal: opts && opts.signal, body: opts && opts.body });
      const isThumb = Boolean(opts && opts.priority === "low");
      const isAlert = /\/photos\/[^/]+\/alerts(\/|$)/.test(path);
      if (!isThumb && !isAlert) calls.push(path);
      if (opts && opts.body && !/\/preview\//.test(path) && !isAlert)
        bodies.push({ path, body: JSON.parse(opts.body) });
      if (geoApi && /\/geometry(\/|$)/.test(path)) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        const short = path.replace("/api/sessions/s", "");
        geoCalls.push({ path: short, method, body });
        const out = await geoApi(short, method, body);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (netFail) throw new TypeError("Failed to fetch");
      if (/\/recorte$/.test(path)) { /* DETALHE */
        const body = JSON.parse(opts.body);
        cropCalls.push({ path, body, signal: opts.signal });
        return cropApi ? cropApi(body) : cropAnswer(body);
      }
      if (isThumb) {
        // Filmstrip thumbnails: kept apart so they never mix with the viewer requests.
        thumbCalls.push(path);
        if (noSmallThumbs && /\/thumb\?/.test(path))
          return { ok: false, status: 404, json: async () => ({ erro: "?" }) };
        return { ok: true, blob: async () => ({}) };
      }
      if (isAlert) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        const short = path.replace(/^\/api\/sessions\/[^/]+/, "");
        alertCalls.push({ path: short, method, body, full: path });
        const out = alertApi ? await alertApi(short, method, body) : defaultAlerts(short, method);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (stacksApi && /\/stacks(\/|$)/.test(path)) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        const short = path.replace("/api/sessions/s", "");
        stacksCalls.push({ path: short, method, body });
        const out = await stacksApi(short, method, body);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path === "/api/selection/open") path = "/api/sessions";
      if (extraApi) {
        // F25/L05 routes (overview, selection, approve-ready, autosave): see l05Server below.
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        const out = await extraApi(path, method, body);
        if (out) return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path === "/api/library") {
        const out = libraryApi ? await libraryApi() : { status: 200, body: { aberta: "s", ensaios: [] } };
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path === "/api/selection") {
        return {ok: true, status: 200, json: async () => ({token: "choice", total: 1, offset: 0, itens: []})};
      }
      if (groupApi && /\/groups\/[^/]+\/(preview-apply|apply)$/.test(path)) {
        const out = await groupApi(path.split("/").pop(), JSON.parse(opts.body));
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (badJson)
        return {
          ok: true,
          status: 200,
          json: async () => {
            throw new SyntaxError("Unexpected token <");
          },
        };
      if (miscApi && /^\/api\/(pick-folder|pick-archive|shutdown|diagnostics)$/.test(path)) {
        const out = await miscApi(path, opts);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (
        careApi &&
        /(\/relink(\/|$)|^\/api\/cache(\/|$)|\/archive(\/|$))/.test(path)
      ) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        careCalls.push({ path, method, body });
        const out = await careApi(path, method, body);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (/^\/api\/queue(\/|$)/.test(path)) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        queueCalls.push({ path, method, body });
        const out = queueApi
          ? await queueApi(path, method, body)
          : { status: 200, body: { estado: "parada", entradas: [], resumo: null, aviso: null } };
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path === "/api/sessions" && opts && opts.method === "POST")
        return { ok: true, status: 201, json: async () => ({ ...data, session_id: "s2" }) };
      if (/\/presets(\/|$)/.test(path) && presetApi) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        presetCalls.push({ path: path.replace("/api/sessions/s", ""), method, body });
        const out = await presetApi(path.replace("/api/sessions/s", ""), method, body);
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path.includes("/export")) {
        const method = (opts && opts.method) || "GET";
        const body = opts && opts.body ? JSON.parse(opts.body) : undefined;
        exports.push({ path, method, body });
        const out = exportApi
          ? await exportApi(path, method, body)
          : { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } };
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path.endsWith("/approval")) approvals.push(JSON.parse(opts.body));
      if (path.endsWith("/approval") && approvalApi) {
        const out = await approvalApi(JSON.parse(opts.body));
        return { ok: out.status < 400, status: out.status, json: async () => out.body };
      }
      if (path.includes("/preview/")) {
        if (opts && opts.body) drafts.push({ path, body: JSON.parse(opts.body) });
        if (mode === "pending") {
          const d = deferred();
          pending.push(d);
          return d.promise;
        }
        if (mode === "fail") throw Error("network");
        const tag = tags && (opts.body ? JSON.stringify(JSON.parse(opts.body).controls) : path);
        return { ok: true, blob: async () => (tag ? { tag } : {}) };
      }
      return { ok: true, json: async () => (wire ? structuredClone(data) : data) };
    },
  };
  vm.runInNewContext(
    readStatic("app.js"),
    context,
  );
  const livePending = () => timers.filter((t) => !t.cancelled && !t.fired);
  return {
    el,
    step,
    viewports,
    data,
    exports,
    storage,
    focusLog,
    blurLog,
    fetchLog,
    doc: context.document,
    netFail: (on) => (netFail = on),
    badJson: (on) => (badJson = on),
    api: (fn) => (exportApi = fn),
    misc: (fn) => (miscApi = fn),
    presets: (fn) => (presetApi = fn),
    geo: (fn) => (geoApi = fn),
    geoCalls,
    bodies,
    presetCalls,
    library: (fn) => (libraryApi = fn),
    queueCalls,
    cropCalls,
    revoked,
    crop: (fn) => (cropApi = fn),
    careCalls,
    care: (fn) => (careApi = fn),
    group: (fn) => (groupApi = fn),
    extra: (fn) => (extraApi = fn),
    queue: (fn) => (queueApi = fn),
    stacks: (fn) => (stacksApi = fn),
    stacksCalls,
    alerts: (fn) => (alertApi = fn),
    alertCalls,
    approval: (fn) => (approvalApi = fn),
    filter: (name) =>
      name === "stacks" ? el("btn-ov-stacks") : filterBtns.find((b) => b.attrs["data-filter"] === name),
    win: context.window,
    io: {
      all: () => observers,
      show: async (node) => {
        for (const o of observers)
          if (o.seen.has(node)) o.fn([{ target: node, isIntersecting: true }]);
        await settle();
      },
    },
    drafts,
    viewports,
    downloads,
    thumbCalls,
    pendingTimers: () => livePending().filter((t) => !t.banner).length,
    tick: async () => {
      for (const t of livePending()) {
        t.fired = true;
        t.fn();
      }
      await settle();
    },
    goStep4: async () => {
      step.attrs["data-step"] = "4";
      await step.emit("click");
      await settle();
      step.attrs["data-step"] = "3";
    },
    calls,
    pending,
    approvals,
    mode: (x) => (mode = x),
    decode: (x) => (decode = x),
    decodes,
    listeners,
    key: async (key, target = { tagName: "BODY" }) => {
      for (const f of listeners.keydown || [])
        f({ key, code: "", target, preventDefault() {} });
      await settle();
    },
  };
}
/* Filmstrip helpers: the strip is the only way to change photo on steps 2 and 3. */
const stripThumbs = (h) =>
  h.el("filmstrip-track").children.filter((c) => /film-thumb/.test(c.className || ""));
const stripIds = (h) => stripThumbs(h).map((t) => t.attrs["data-photo"]);
const stripCurrent = (h) =>
  stripThumbs(h)
    .filter((t) => /\bcurrent\b/.test(t.className))
    .map((t) => t.attrs["data-photo"]);
/* F25: step 2 opens on the overview grid; this goes on to the bench (one photo open). */
async function goBench(h) {
  await h.el("btn-go-step2").emit("click");
  await settle();
  await h.el("btn-view-photo").emit("click");
  await settle();
}
async function stripGo(h, id) {
  const thumb = stripThumbs(h).find((t) => t.attrs["data-photo"] === id);
  assert.ok(thumb, `photo ${id} is not in the strip: ${stripIds(h).join(",")}`);
  await thumb.emit("click");
}
// F26: the adjustment saves itself; X leaves the photo out of the recording only after that save,
// and always with the revision she is looking at.
test("an adjusted control is saved by itself before X leaves the photo out, never the old revision", async () => {
  const h = harness();
  const srv = l05Server(h);
  await settle();
  await goBench(h);
  h.el("ctrl-exposure").value = "1.5";
  await h.el("ctrl-exposure").emit("input");
  await h.key("x");
  await sleep(200);
  await settle();
  assert.equal(srv.of(/photos\/p1\/autosave$/).length, 1);
  assert.deepEqual(srv.of(/autosave$/)[0].body.controls, { exposure_ev: 1.5 });
  assert.deepEqual(srv.of(/photos\/p1\/left-out$/)[0].body, { fora: true, recipe_revision_id: 101 });
  assert.doesNotMatch(h.el("status-banner").textContent, /salv/i);
});
/* TELA-RAPIDA: this scenario used to require a blank screen while the next preview was pending.
   The bench now shows the strip thumbnail of the next photo, marked as provisional, and keeps
   the decisions held (aria-busy) until the real preview is decoded. Never the old photo. */
test("navigation shows a marked stand-in of the next photo, never the previous one, while its preview is pending", async () => {
  const h = harness();
  await settle();
  await h.step.emit("click");
  await settle();
  const previous = h.el("img-after").src;
  assert.ok(previous);
  h.data.photos[1].recipe_revision_id = 2; /* not in the page memory: it must come from the server */
  h.mode("pending");
  await stripGo(h, "p2");
  assert.notEqual(h.el("img-after").src, previous, "the photo left behind is never shown as the next one");
  assert.equal(h.el("img-after").classList.contains("provisional"), true);
  assert.equal(h.el("step2-stage").getAttribute("aria-busy"), "true");
});
test("a failed network preview leaves no picture and nothing is sent by a key", async () => {
  const h = harness();
  await settle();
  await h.step.emit("click");
  await settle();
  h.data.photos[1].recipe_revision_id = 2; /* TELA-RAPIDA: not fetched ahead, so it can fail */
  h.mode("fail");
  await stripGo(h, "p2");
  await settle();
  assert.equal(h.el("img-after").src, "");
  assert.equal(h.calls.filter((x) => /\/(left-out|approval)$/.test(x)).length, 0);
});
test("X leaves the open photo out with its revision, and a second X puts it back", async () => {
  const h = harness();
  const srv = l05Server(h);
  await settle();
  await goBench(h);
  assert.equal(h.el("btn-leave-out").disabled, false);
  assert.equal(h.el("btn-leave-out").textContent, "Não gravar (X)");
  await h.key("x");
  assert.deepEqual(srv.of(/photos\/p1\/left-out$/)[0].body, { fora: true, recipe_revision_id: 1 });
  await h.key("ArrowLeft"); /* F51: X walked on to the next photo */
  assert.equal(h.el("btn-leave-out").textContent, "Voltar a gravar (X)");
  assert.equal(h.el("btn-leave-out").getAttribute("aria-pressed"), "true");
  await h.key("x");
  assert.deepEqual(srv.of(/photos\/p1\/left-out$/)[1].body, { fora: false, recipe_revision_id: 1 });
  assert.equal(h.el("btn-leave-out").textContent, "Não gravar (X)");
  assert.equal(h.calls.filter((x) => x.endsWith("/approval")).length, 0, "no approval route is used");
});
test("the button Não gravar does the same as X, and the strip dims the photo with a cross", async () => {
  const h = harness();
  l05Server(h);
  await settle();
  await goBench(h);
  await h.el("btn-leave-out").emit("click");
  await settle();
  await h.key("ArrowLeft"); /* F51: the photo left out gave way to the next one */
  assert.match(stripThumbs(h).find((t) => t.attrs["data-photo"] === "p1").className, /left-out/);
  assert.ok(marksOf(stripThumbs(h).find((t) => t.attrs["data-photo"] === "p1")).includes("film-mark-out"));
  assert.match(textsOf(h.el("step2-photo-badges")).join(" "), /Fora da gravação/);
});
test("late response from previous photo cannot replace current preview", async () => {
  const h = harness();
  await settle();
  await h.step.emit("click");
  await settle();
  h.data.photos[1].recipe_revision_id = 2; /* TELA-RAPIDA: not fetched ahead, so it waits */
  h.mode("pending");
  await stripGo(h, "p2");
  h.mode("ok");
  await stripGo(h, "p1");
  await settle();
  const src = h.el("img-after").src;
  h.pending[0].resolve({ ok: true, blob: async () => ({}) });
  await settle();
  assert.equal(h.el("img-after").src, src);
});

const FORBIDDEN_WORDS = [
  /\bsrgb\b/i,
  /adobe\s*rgb/i,
  /\bicc\b/i,
  /\bexif\b/i,
  /\biptc\b/i,
  /\bjpe?g\b/i,
  /metadados/i,
  /perfil de cor/i,
  /\bsqlite\b/i,
  /\bjson\b/i,
];
const running = (done, todo, extra = {}) => ({
  estado: "em_andamento",
  pausando: false,
  motivo_pausa: null,
  mensagem: null,
  job: 1,
  perfil: "pen_drive",
  impressao: false,
  falhas: [],
  resumo: { total: 3, exportadas: done, a_exportar: todo, pendentes: 1, falhas: 0, texto: "t" },
  ...extra,
});
const fits = { fotos: 2, aprovadas: 2, bytes_estimados: 5, bytes_livres: 50, cabe: true, texto: "Serão gravadas 2 fotos, cerca de 5 B. Há 50 B livres." };

async function ready(h, approved = 2) {
  await settle();
  h.data.summary = { to_record_photos: approved };
  await h.goStep4();
}
async function fillDest(h, value = "/Volumes/PEN/prontas") {
  h.el("export-dest-input").value = value;
  await h.el("export-dest-input").emit("input");
}

test("step 4 starts with Pen Drive chosen, print unchecked and start blocked without a folder", async () => {
  const h = harness();
  await ready(h);
  assert.equal(h.el("btn-profile-pen").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("btn-profile-banlek").getAttribute("aria-pressed"), "false");
  assert.equal(h.el("chk-print").checked, false);
  assert.equal(h.el("btn-export-start").disabled, true);
  assert.equal(h.el("export-empty-notice").classList.contains("hidden"), true);
  await fillDest(h);
  assert.equal(h.el("btn-export-start").disabled, false);
});

test("choosing Banlek and print option travel in the request", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path) =>
    path.endsWith("/estimate")
      ? { status: 200, body: fits }
      : { status: 202, body: running(0, 2) },
  );
  await fillDest(h);
  await h.el("btn-profile-banlek").emit("click");
  assert.equal(h.el("btn-profile-banlek").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("btn-profile-pen").getAttribute("aria-pressed"), "false");
  h.el("chk-print").checked = true;
  await h.el("chk-print").emit("change");
  h.el("export-creator-input").value = "  Maria  ";
  h.el("export-copyright-input").value = "(c) Maria";
  await h.el("btn-export-start").emit("click");
  await settle();
  const start = h.exports.find((r) => r.method === "POST" && r.path.endsWith("/export"));
  assert.deepEqual(start.body, {
    destino: "/Volumes/PEN/prontas",
    perfil: "banlek",
    impressao: true,
    creator: "Maria",
    copyright: "(c) Maria",
  });
});

test("without photos to record step 4 explains and blocks the start", async () => {
  const h = harness();
  await ready(h, 0);
  await fillDest(h);
  assert.equal(h.el("export-empty-notice").classList.contains("hidden"), false);
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html.split('id="export-empty-notice"')[1].split("</div>")[0], /Nenhuma foto para gravar/);
  assert.doesNotMatch(html.split('id="export-empty-notice"')[1].split("</div>")[0], /aprov/i);
  assert.equal(h.el("btn-export-start").disabled, true);
  await h.el("btn-export-start").emit("click");
  assert.equal(h.exports.filter((r) => r.method === "POST").length, 0);
});

test("check space shows the estimate text and blocks start when it does not fit", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async () => ({ status: 200, body: fits }));
  await h.el("btn-export-check").emit("click");
  await settle();
  assert.equal(h.el("export-estimate").textContent, fits.texto);
  assert.equal(h.el("btn-export-start").disabled, false);
  h.api(async () => ({
    status: 200,
    body: { ...fits, cabe: false, texto: "Não há espaço suficiente: libere espaço." },
  }));
  await h.el("btn-export-check").emit("click");
  await settle();
  assert.match(h.el("export-estimate").textContent, /espaço/);
  assert.equal(h.el("btn-export-start").disabled, true);
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.equal(h.exports.filter((r) => r.method === "POST" && r.path.endsWith("/export")).length, 0);
});

test("start sends a single request (the server checks space once), shows progress, polls once a second and stops when done", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  let polls = 0;
  h.api(async (path, method) => {
    if (path.endsWith("/estimate")) return { status: 200, body: fits };
    if (method === "POST") return { status: 202, body: running(0, 2) };
    polls += 1;
    if (polls === 1) return { status: 200, body: running(1, 1) };
    return {
      status: 200,
      body: running(2, 0, {
        estado: "concluida",
        resumo: { total: 3, exportadas: 2, a_exportar: 0, pendentes: 1, falhas: 0, texto: "t" },
      }),
    };
  });
  await h.el("btn-export-start").emit("click");
  await settle();
  const order = h.exports.filter((r) => r.method === "POST").map((r) => r.path.split("/export")[1]);
  assert.deepEqual(order, [""]);
  assert.equal(h.el("export-progress").getAttribute("aria-valuenow"), "0");
  assert.equal(h.el("btn-export-start").disabled, true);
  assert.equal(h.el("btn-export-pause").classList.contains("hidden"), false);
  assert.equal(h.pendingTimers(), 1);
  await h.tick();
  assert.equal(h.el("export-progress").getAttribute("aria-valuenow"), "50");
  assert.match(h.el("export-progress-text").textContent, /1 de 2/);
  assert.equal(h.pendingTimers(), 1);
  await h.tick();
  assert.equal(h.pendingTimers(), 0);
  assert.equal(h.el("export-progress").getAttribute("aria-valuenow"), "100");
  assert.match(h.el("export-result").textContent, /2 fotos/);
  assert.match(h.el("export-result").textContent, /1 foto que você deixou de fora não foi gravada/);
  assert.equal(h.el("btn-export-pause").classList.contains("hidden"), true);
  assert.equal(h.el("btn-export-cancel").classList.contains("hidden"), true);
  assert.equal(h.el("btn-export-start").disabled, false);
});

test("double click on start sends a single export request", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async (path) =>
    path.endsWith("/estimate") ? { status: 200, body: fits } : { status: 202, body: running(0, 2) },
  );
  await Promise.all([h.el("btn-export-start").emit("click"), h.el("btn-export-start").emit("click")]);
  await settle();
  assert.equal(h.exports.filter((r) => r.method === "POST" && r.path.endsWith("/export")).length, 1);
});

test("pause by full disk highlights the reason and offers to continue", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path, method) => {
    if (method === "POST" && path.endsWith("/resume")) return { status: 202, body: running(1, 1) };
    return {
      status: 200,
      body: running(1, 1, {
        estado: "pausada",
        motivo_pausa: "O disco está cheio. Libere espaço e clique em Continuar.",
      }),
    };
  });
  await h.goStep4();
  assert.equal(h.pendingTimers(), 0);
  assert.equal(h.el("export-reason").classList.contains("hidden"), false);
  assert.match(h.el("export-reason").textContent, /disco está cheio/);
  assert.equal(h.el("btn-export-resume").classList.contains("hidden"), false);
  assert.equal(h.el("btn-export-pause").classList.contains("hidden"), true);
  await h.el("btn-export-resume").emit("click");
  await settle();
  assert.ok(h.exports.some((r) => r.method === "POST" && r.path.endsWith("/export/resume")));
  assert.equal(h.pendingTimers(), 1);
  assert.equal(h.el("export-reason").classList.contains("hidden"), true);
});

test("pause button posts the pause request and shows pausing text", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path, method) =>
    method === "POST" && path.endsWith("/pause")
      ? { status: 200, body: running(0, 2, { pausando: true }) }
      : { status: 200, body: running(0, 2) },
  );
  await h.goStep4();
  assert.equal(h.pendingTimers(), 1);
  await h.el("btn-export-pause").emit("click");
  await settle();
  assert.ok(h.exports.some((r) => r.path.endsWith("/export/pause")));
  assert.equal(h.el("btn-export-pause").disabled, true);
  assert.match(h.el("export-progress-text").textContent, /paus/i);
});

test("cancel asks for confirmation on the page before sending anything", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path, method) =>
    method === "POST" && path.endsWith("/cancel")
      ? { status: 200, body: running(1, 1, { estado: "cancelada" }) }
      : { status: 200, body: running(1, 1) },
  );
  await h.goStep4();
  assert.equal(h.el("export-cancel-confirm").classList.contains("hidden"), true);
  await h.el("btn-export-cancel").emit("click");
  assert.equal(h.el("export-cancel-confirm").classList.contains("hidden"), false);
  assert.equal(h.exports.filter((r) => r.path.endsWith("/cancel")).length, 0);
  await h.el("btn-export-cancel-no").emit("click");
  assert.equal(h.el("export-cancel-confirm").classList.contains("hidden"), true);
  assert.equal(h.exports.filter((r) => r.path.endsWith("/cancel")).length, 0);
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-yes").emit("click");
  await settle();
  assert.equal(h.exports.filter((r) => r.path.endsWith("/cancel")).length, 1);
  assert.equal(h.el("export-cancel-confirm").classList.contains("hidden"), true);
  assert.match(h.el("export-result").textContent, /cancelad/i);
  assert.equal(h.pendingTimers(), 0);
});

test("names are remembered in the browser and filled next time", async () => {
  const h = harness();
  await ready(h);
  h.el("export-creator-input").value = "Maria Souza";
  await h.el("export-creator-input").emit("input");
  h.el("export-copyright-input").value = "(c) Maria";
  await h.el("export-copyright-input").emit("input");
  assert.ok([...h.storage.values()].includes("Maria Souza"));
  assert.ok([...h.storage.values()].includes("(c) Maria"));
  const again = harness();
  for (const [k, v] of h.storage) again.storage.set(k, v);
  await ready(again);
  assert.equal(again.el("export-creator-input").value, "Maria Souza");
  assert.equal(again.el("export-copyright-input").value, "(c) Maria");
});

test("reopening the page in the middle shows progress and keeps polling", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: running(1, 2) }));
  await ready(h);
  assert.equal(h.el("export-progress").getAttribute("aria-valuenow"), "33");
  assert.equal(h.pendingTimers(), 1);
  assert.equal(h.el("btn-export-start").disabled, true);
});

test("finished export lists the failed photos with name and reason", async () => {
  const h = harness();
  h.api(async () => ({
    status: 200,
    body: running(1, 0, {
      estado: "concluida",
      falhas: [{ nome: "IMG_1.jpg", motivo: "A foto original não foi encontrada" }],
      resumo: { total: 3, exportadas: 1, a_exportar: 0, pendentes: 1, falhas: 1, texto: "t" },
    }),
  }));
  await ready(h);
  assert.equal(h.el("export-failures").children.length, 1);
  assert.match(h.el("export-failures").children[0].textContent, /IMG_1\.jpg.*não foi encontrada/);
  assert.match(h.el("export-result").textContent, /1 .*falha/);
});

test("refusals from the server are shown in plain words and nothing keeps running", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async (path) =>
    path.endsWith("/estimate")
      ? { status: 200, body: fits }
      : { status: 400, body: { erro: "Destino inválido: escolha uma pasta fora das fotos." } },
  );
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.match(h.el("export-message").textContent, /Destino inválido/);
  assert.equal(h.pendingTimers(), 0);
  assert.equal(h.el("btn-export-start").disabled, false);
});

test("polling gives up after repeated failures instead of running forever", async () => {
  const h = harness();
  let fail = false;
  h.api(async () => {
    if (fail) throw new Error("rede");
    return { status: 200, body: running(0, 2) };
  });
  await ready(h);
  fail = true;
  for (let i = 0; i < 12; i++) await h.tick();
  assert.equal(h.pendingTimers(), 0);
  assert.match(h.el("export-message").textContent, /conex|recarreg/i);
});

test("shortcuts do not act on step 4", async () => {
  const h = harness();
  await ready(h);
  await h.key("a");
  await h.key("r");
  await h.key(" ");
  assert.equal(h.calls.filter((x) => x.endsWith("/approval")).length, 0);
});

test("typing in the step 4 fields never triggers shortcuts", async () => {
  const h = harness();
  await ready(h);
  const target = { tagName: "INPUT", type: "text" };
  for (const f of h.listeners.keydown || []) {
    f({ key: "a", code: "KeyA", target, preventDefault() {} });
  }
  await settle();
  assert.equal(h.calls.filter((x) => x.endsWith("/approval")).length, 0);
});

test("step 4 words stay plain: no technical vocabulary on the page or in its messages", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const js = readStatic("app.js");
  const panel = html.split('id="step-4"')[1].split("</section>")[0];
  const block = js.split("EXPORT-UI-BEGIN")[1].split("EXPORT-UI-END")[0];
  const visible = panel.replace(/<[^>]+>/g, " ") + " " + (block.match(/"[^"\n]{4,}"/g) || []).join(" ");
  for (const word of FORBIDDEN_WORDS) assert.doesNotMatch(visible, word);
  assert.match(visible, /Pen Drive/);
  assert.match(visible, /Banlek/);
  assert.match(visible, /Preparar para impressão em laboratório/);
});

const noKeys = { preventDefault() {} };
const status = (estado, extra = {}) => running(1, 1, { estado, ...extra });

test("D1: after a reload the destination from the last job fills the empty field", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("concluida", { destino: "/Volumes/PEN/x" }) }));
  await ready(h);
  assert.equal(h.el("export-dest-input").value, "/Volumes/PEN/x");
});

test("D1: what the user is typing is never overwritten by the saved destination", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("concluida", { destino: "/Volumes/PEN/x" }) }));
  await settle();
  h.el("export-dest-input").value = "/minha";
  await h.el("export-dest-input").emit("input");
  await h.goStep4();
  assert.equal(h.el("export-dest-input").value, "/minha");
});

test("D2: after a reload an unfinished export opens straight on step 4", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("em_andamento") }));
  await settle();
  assert.equal(h.el("step-4").classList.contains("hidden"), false);
  assert.equal(h.el("step-1").classList.contains("hidden"), true);
  const paused = harness();
  paused.api(async () => ({ status: 200, body: status("pausada", { motivo_pausa: "x" }) }));
  await settle();
  assert.equal(paused.el("step-4").classList.contains("hidden"), false);
});

test("D2: a finished export keeps the step and offers a discreet link to the result", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("concluida") }));
  await settle();
  assert.equal(h.el("export-done-notice").classList.contains("hidden"), false);
  await h.el("btn-export-view-result").emit("click");
  await settle();
  assert.equal(h.el("step-4").classList.contains("hidden"), false);
  assert.equal(h.el("step-1").classList.contains("hidden"), true);
  assert.equal(h.el("export-done-notice").classList.contains("hidden"), true);
});

test("D3: the top status line is cleared when the step changes", async () => {
  const h = harness();
  await settle();
  h.el("status-banner").textContent = "Foto aprovada com sucesso.";
  h.el("status-banner").classList.remove("hidden");
  await h.goStep4();
  assert.equal(h.el("status-banner").textContent, "");
  assert.equal(h.el("status-banner").classList.contains("hidden"), true);
});

test("D5: after finishing the estimate line is hidden; cancelled hides the partial bar", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async (path, method) => {
    if (path.endsWith("/estimate")) return { status: 200, body: fits };
    if (method === "POST" && path.endsWith("/cancel")) return { status: 200, body: status("cancelada") };
    if (method === "POST") return { status: 202, body: running(0, 2) };
    return { status: 200, body: status("cancelada") };
  });
  await h.el("btn-export-check").emit("click");
  await settle();
  assert.ok(h.el("export-estimate").textContent);
  await h.el("btn-export-start").emit("click");
  await settle();
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-yes").emit("click");
  await settle();
  assert.equal(h.el("export-estimate").textContent, "");
  assert.equal(h.el("export-progress").classList.contains("hidden"), true);
  assert.match(h.el("export-result").textContent, /1 foto já gravada fica no destino/);
});

test("Ctrl+Z on step 4 never undoes approvals", async () => {
  const h = harness();
  await ready(h);
  h.data.summary.can_undo = true;
  for (const f of h.listeners.keydown || [])
    f({ key: "z", ctrlKey: true, code: "KeyZ", target: { tagName: "BODY" }, ...noKeys });
  await settle();
  assert.equal(h.calls.filter((x) => x.endsWith("/undo")).length, 0);
});

test("the Undo button stays off while an export is running", async () => {
  const h = harness();
  h.data.summary.can_undo = true;
  let phase = "em_andamento";
  h.api(async () => ({ status: 200, body: status(phase) }));
  await settle();
  assert.equal(h.el("btn-undo").disabled, true);
  phase = "concluida";
  await h.tick();
  assert.equal(h.el("btn-undo").disabled, false);
});

test("network failures read in plain Portuguese on step 4 and in the folder step", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.netFail(true);
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.match(h.el("export-message").textContent, /Não foi possível falar com o programa/);
  assert.doesNotMatch(h.el("export-message").textContent, /Failed to fetch/);
  h.el("folder-input").value = "/x";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.match(h.el("status-banner").textContent, /Não foi possível falar com o programa/);
});

test("focus moves to the next visible action instead of falling to the page", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async (path, method) => {
    if (method === "POST" && path.endsWith("/pause"))
      return { status: 200, body: status("pausada", { motivo_pausa: "pausada" }) };
    if (method === "POST" && path.endsWith("/resume")) return { status: 202, body: status("em_andamento") };
    if (method === "POST" && path.endsWith("/cancel")) return { status: 200, body: status("cancelada") };
    return { status: 200, body: status("em_andamento") };
  });
  await h.goStep4();
  await h.el("btn-export-pause").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "btn-export-resume");
  await h.el("btn-export-resume").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "btn-export-pause");
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-yes").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "btn-export-start");
});

test("alert role only while there is an error to read", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  assert.equal(h.el("export-message").getAttribute("role"), "status");
  h.api(async () => ({ status: 400, body: { erro: "Destino inválido." } }));
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.equal(h.el("export-message").getAttribute("role"), "alert");
  await fillDest(h, "/outra");
  assert.equal(h.el("export-message").getAttribute("role"), "status");
});

test("expected estimate refusals come back as 200 and block the start", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.api(async () => ({
    status: 200,
    body: { ...fits, fotos: 0, cabe: false, erro: "Destino inválido.", texto: "Destino inválido." },
  }));
  await h.el("btn-export-check").emit("click");
  await settle();
  assert.match(h.el("export-message").textContent, /Destino inválido/);
  assert.equal(h.el("btn-export-start").disabled, true);
});

test("singular and plural wording in the progress and final summary", async () => {
  const h = harness();
  h.api(async () => ({
    status: 200,
    body: running(1, 0, {
      estado: "concluida",
      falhas: [{ nome: "a.jpg", motivo: "Sem espaço" }],
      resumo: { total: 3, exportadas: 1, a_exportar: 0, pendentes: 1, falhas: 1, texto: "t" },
    }),
  }));
  await ready(h);
  const text = h.el("export-result").textContent;
  assert.match(text, /1 foto gravada\./);
  assert.match(text, /1 foto que você deixou de fora não foi gravada/);
  assert.match(text, /1 foto com falha/);
  const many = harness();
  many.api(async () => ({
    status: 200,
    body: running(3, 0, {
      estado: "concluida",
      resumo: { total: 9, exportadas: 3, a_exportar: 0, pendentes: 2, falhas: 2, texto: "t" },
    }),
  }));
  await ready(many);
  assert.match(many.el("export-result").textContent, /3 fotos gravadas/);
  assert.match(many.el("export-result").textContent, /2 fotos que você deixou de fora não foram gravadas/);
});

test("a recently interrupted export shows the waiting time and re-enables Continuar by itself", async () => {
  const h = harness();
  let wait = 2;
  h.api(async () => ({
    status: 200,
    body: status("pausada", { motivo_pausa: "interrompida", espera_segundos: wait }),
  }));
  await ready(h);
  assert.equal(h.el("btn-export-resume").disabled, true);
  assert.match(h.el("export-progress-text").textContent, /Aguarde cerca de 2 segundos/);
  assert.equal(h.pendingTimers(), 1);
  wait = 0;
  await h.tick();
  assert.equal(h.el("btn-export-resume").disabled, false);
  assert.equal(h.pendingTimers(), 0);
});

test("D-A: opening another folder resets the whole step 4 state of the previous session", async () => {
  const h = harness();
  h.api(async (path) =>
    path.includes("/s2/")
      ? { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } }
      : { status: 200, body: status("em_andamento", { destino: "/Volumes/ANTIGO" }) },
  );
  await ready(h);
  h.el("export-creator-input").value = "Maria";
  await h.el("export-dest-input").emit("input");
  h.el("export-message").textContent = "mensagem velha";
  assert.equal(h.el("export-dest-input").value, "/Volumes/ANTIGO");
  assert.equal(h.pendingTimers(), 1);
  h.el("folder-input").value = "/fotos/novas";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  await h.goStep4();
  assert.equal(h.el("export-dest-input").value, "");
  assert.equal(h.el("btn-export-start").disabled, true);
  assert.equal(h.el("export-estimate").textContent, "");
  assert.equal(h.el("export-message").textContent, "");
  assert.equal(h.el("export-progress-box").classList.contains("hidden"), true);
  assert.equal(h.el("export-cancel-confirm").classList.contains("hidden"), true);
  assert.equal(h.el("export-done-notice").classList.contains("hidden"), true);
  assert.equal(h.pendingTimers(), 0);
  assert.ok(h.exports.some((r) => r.path.includes("/api/sessions/s2/export")));
});

test("D-B: after Pausar the focus follows to Continuar as soon as it appears", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  let phase = "em_andamento";
  h.api(async (path, method) =>
    method === "POST" && path.endsWith("/pause")
      ? { status: 200, body: status("em_andamento", { pausando: true }) }
      : { status: 200, body: status(phase, { motivo_pausa: "pausada" }) },
  );
  await h.goStep4();
  await h.el("btn-export-pause").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "btn-export-cancel");
  phase = "pausada";
  await h.tick();
  assert.equal(h.focusLog.at(-1), "btn-export-resume");
});

test("D-C: focus never drops to the page after cancelling, even with the start button off", async () => {
  const h = harness();
  await ready(h);
  let phase = "em_andamento";
  h.api(async (path, method) =>
    method === "POST" && path.endsWith("/cancel")
      ? { status: 200, body: status("cancelada") }
      : { status: 200, body: status(phase) },
  );
  await h.goStep4();
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-no").emit("click");
  assert.equal(h.focusLog.at(-1), "btn-export-cancel");
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-yes").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "export-result");
  assert.equal(h.el("export-result").getAttribute("tabindex"), "-1");
});

test("Undo explains why it is off and Ctrl+Z on step 4 warns while an export is pending", async () => {
  const h = harness();
  h.data.summary.can_undo = true;
  h.api(async () => ({ status: 200, body: status("pausada", { motivo_pausa: "x" }) }));
  await settle();
  assert.match(h.el("btn-undo").getAttribute("title"), /Disponível depois que a gravação terminar ou for cancelada/);
  for (const f of h.listeners.keydown || [])
    f({ key: "z", ctrlKey: true, code: "KeyZ", target: { tagName: "BODY" }, ...noKeys });
  await settle();
  assert.match(h.el("status-banner").textContent, /gravação/);
  assert.equal(h.calls.filter((x) => x.endsWith("/undo")).length, 0);
});

test("a paused step 4 names both ways out: Continuar or Cancelar", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("pausada", { motivo_pausa: "interrompida" }) }));
  await ready(h);
  assert.match(h.el("export-progress-text").textContent, /Continuar.*Cancelar/);
});

test("a response that is not JSON reads as the same plain Portuguese message", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  h.badJson(true);
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.match(h.el("export-message").textContent, /Não foi possível falar com o programa/);
  assert.doesNotMatch(h.el("export-message").textContent, /Unexpected|Syntax/);
});

test("the old-result link is a normal button with its own spacing", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const tag = html.match(/<button[^>]*id="btn-export-view-result"[^>]*>/)[0];
  assert.match(tag, /btn-secondary/);
  assert.doesNotMatch(tag, /btn-quiet/);
});

test("the results section hides when empty and is titled by what it shows", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("cancelada") }));
  await ready(h);
  assert.equal(h.el("export-progress-box").classList.contains("hidden"), false);
  assert.equal(h.el("export-progress-title").textContent, "Resultado da gravação");
  const idle = harness();
  await ready(idle);
  assert.equal(idle.el("export-progress-box").classList.contains("hidden"), true);
  const live = harness();
  live.api(async () => ({ status: 200, body: status("em_andamento") }));
  await ready(live);
  assert.equal(live.el("export-progress-title").textContent, "Andamento da gravação");
});

test("a disabled start button says why when a recording is pending", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("pausada", { motivo_pausa: "x" }) }));
  await ready(h);
  await fillDest(h);
  assert.equal(h.el("btn-export-start").disabled, true);
  assert.match(
    h.el("export-start-hint").textContent,
    /Há uma gravação pausada: continue ou cancele antes de começar outra/,
  );
  const live = harness();
  live.api(async () => ({ status: 200, body: status("em_andamento") }));
  await ready(live);
  assert.match(live.el("export-start-hint").textContent, /em andamento/);
  const idle = harness();
  await ready(idle);
  assert.equal(idle.el("export-start-hint").textContent, "");
});

test("B-1: late answers from the previous session never touch the new session screen", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/Volumes/ANTIGO");
  h.el("chk-print").checked = true;
  await h.el("chk-print").emit("change");
  await h.el("btn-profile-banlek").emit("click");
  const late = deferred();
  h.api(async (path, method) => {
    if (path.includes("/s2/")) return { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } };
    if (method === "POST") return late.promise;
    return { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } };
  });
  const clicking = h.el("btn-export-start").emit("click");
  await settle();
  h.el("folder-input").value = "/fotos/novas";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  late.resolve({ status: 202, body: running(1, 2, { destino: "/Volumes/ANTIGO" }) });
  await clicking;
  await settle();
  assert.equal(h.el("export-dest-input").value, "");
  assert.equal(h.el("export-progress-box").classList.contains("hidden"), true);
  assert.equal(h.el("export-message").textContent, "");
  assert.equal(h.pendingTimers(), 0);
  assert.equal(h.el("btn-profile-pen").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("chk-print").checked, false);
  await fillDest(h, "/Volumes/NOVO");
  assert.equal(h.el("btn-export-start").disabled, false);
});

test("B-1: late estimate and late pause answers from the old session are dropped", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  const lateEstimate = deferred();
  h.api(async (path) =>
    path.includes("/s2/") || !path.endsWith("/estimate")
      ? { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } }
      : lateEstimate.promise,
  );
  const checking = h.el("btn-export-check").emit("click");
  await settle();
  h.el("folder-input").value = "/fotos/novas";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  lateEstimate.resolve({ status: 200, body: fits });
  await checking;
  await settle();
  assert.equal(h.el("export-estimate").textContent, "");
  const live = harness();
  live.api(async () => ({ status: 200, body: status("em_andamento") }));
  await ready(live);
  const latePause = deferred();
  live.api(async (path, method) =>
    path.includes("/s2/")
      ? { status: 200, body: { estado: "nenhuma", falhas: [], resumo: {} } }
      : method === "POST"
        ? latePause.promise
        : { status: 200, body: status("em_andamento") },
  );
  const pausing = live.el("btn-export-pause").emit("click");
  await settle();
  live.el("folder-input").value = "/fotos/novas";
  await live.el("folder-form").emit("submit");
  await settle();
  await live.el("selection-all").emit("click");
  await settle();
  latePause.resolve({ status: 200, body: status("pausada", { motivo_pausa: "velho" }) });
  await pausing;
  await settle();
  assert.equal(live.el("export-reason").textContent, "");
  assert.equal(live.el("export-progress-box").classList.contains("hidden"), true);
  assert.equal(live.pendingTimers(), 0);
});

test("focus is re-checked on every render: Sim, cancelar then cancelling then cancelled", async () => {
  const h = harness();
  await ready(h);
  let phase = "em_andamento";
  h.api(async (path, method) =>
    method === "POST" && path.endsWith("/cancel")
      ? { status: 200, body: status("em_andamento") }
      : { status: 200, body: status(phase) },
  );
  await h.goStep4();
  await h.el("btn-export-cancel").emit("click");
  await h.el("btn-export-cancel-yes").emit("click");
  await settle();
  assert.equal(h.focusLog.at(-1), "btn-export-pause");
  phase = "cancelada";
  await h.tick();
  assert.equal(h.focusLog.at(-1), "export-result");
});

test("empty parts of the result section take no room when cancelled", async () => {
  const h = harness();
  h.api(async () => ({ status: 200, body: status("cancelada") }));
  await ready(h);
  assert.equal(h.el("export-progress").classList.contains("hidden"), true);
  assert.equal(h.el("export-progress-text").classList.contains("hidden"), true);
  assert.equal(h.el("export-progress-actions").classList.contains("hidden"), true);
});

test("every step 4 button is at least 44 px tall", () => {
  const css = readStatic("styles.css");
  assert.match(css, /\.btn\s*\{[^}]*min-height:\s*44px/);
  assert.match(css, /\.profile-btn\s*\{[^}]*min-height:\s*44px/);
});

const ok = (body) => ({ status: 200, body });

test("pick folder button fills the field without opening the folder", async () => {
  const h = harness();
  await settle();
  h.misc(async () => ok({ caminho: "/fotos/Evento é" }));
  const before = h.calls.filter((c) => c === "/api/sessions").length;
  await h.el("btn-pick-folder").emit("click");
  await settle();
  assert.equal(h.el("folder-input").value, "/fotos/Evento é");
  assert.equal(h.calls.filter((c) => c === "/api/sessions").length, before);
  assert.equal(h.el("btn-pick-folder").disabled, false);
});

test("pick folder cancel keeps the typed value", async () => {
  const h = harness();
  await settle();
  h.el("folder-input").value = "/digitado";
  h.misc(async () => ok({ caminho: null, cancelado: true }));
  await h.el("btn-pick-folder").emit("click");
  await settle();
  assert.equal(h.el("folder-input").value, "/digitado");
});

test("pick folder unavailable shows a short text and keeps typing possible", async () => {
  const h = harness();
  await settle();
  h.misc(async () => ok({ indisponivel: true, texto: "Digite ou cole o caminho." }));
  await h.el("btn-pick-folder").emit("click");
  await settle();
  assert.match(h.el("folder-pick-note").textContent, /Digite ou cole/);
  assert.equal(h.el("folder-pick-note").classList.contains("hidden"), false);
  assert.equal(h.el("folder-input").disabled, false);
  assert.equal(h.el("btn-pick-folder").disabled, false);
});

test("pick folder disables the button while the dialog is open", async () => {
  const h = harness();
  await settle();
  const gate = deferred();
  h.misc(() => gate.promise);
  const click = h.el("btn-pick-folder").emit("click");
  await settle();
  assert.equal(h.el("btn-pick-folder").disabled, true);
  gate.resolve(ok({ caminho: "/x" }));
  await click;
  await settle();
  assert.equal(h.el("btn-pick-folder").disabled, false);
});

test("export destination picker fills the field and refreshes the export options", async () => {
  const h = harness();
  await settle();
  await h.goStep4();
  h.misc(async () => ok({ caminho: "/Volumes/PEN/Prontas" }));
  await h.el("btn-pick-export-dest").emit("click");
  await settle();
  assert.equal(h.el("export-dest-input").value, "/Volumes/PEN/Prontas");
  assert.equal(h.exports.filter((e) => e.method === "POST" && /export$/.test(e.path)).length, 0);
});

test("export destination picker unavailable keeps the field and shows the note", async () => {
  const h = harness();
  await settle();
  h.el("export-dest-input").value = "/mantem";
  h.misc(async () => ok({ indisponivel: true, texto: "Cole o caminho." }));
  await h.el("btn-pick-export-dest").emit("click");
  await settle();
  assert.equal(h.el("export-dest-input").value, "/mantem");
  assert.match(h.el("export-pick-note").textContent, /Cole o caminho/);
});

test("close button asks first and only then shuts down and locks the screen", async () => {
  const h = harness();
  await settle();
  ["close-confirm", "app-closed-notice"].forEach((id) => h.el(id).classList.add("hidden"));
  const posts = [];
  h.misc(async (path) => {
    posts.push(path);
    return ok({ texto: "Programa encerrado." });
  });
  await h.el("btn-close-app").emit("click");
  await settle();
  assert.deepEqual(posts, []);
  assert.equal(h.el("close-confirm").classList.contains("hidden"), false);
  await h.el("btn-close-no").emit("click");
  assert.equal(h.el("close-confirm").classList.contains("hidden"), true);
  await h.el("btn-close-app").emit("click");
  await h.el("btn-close-yes").emit("click");
  await settle();
  assert.deepEqual(posts, ["/api/shutdown"]);
  assert.equal(h.el("app-closed-notice").classList.contains("hidden"), false);
  assert.match(h.el("app-closed-notice").textContent, /Pode fechar esta janela/);
  assert.equal(h.el("btn-close-app").disabled, true);
  assert.equal(h.el("btn-pick-folder").disabled, true);
});

test("failed shutdown leaves the screen usable and says so", async () => {
  const h = harness();
  await settle();
  ["close-confirm", "app-closed-notice"].forEach((id) => h.el(id).classList.add("hidden"));
  h.misc(async () => ({ status: 500, body: { erro: "Não deu." } }));
  await h.el("btn-close-app").emit("click");
  await h.el("btn-close-yes").emit("click");
  await settle();
  assert.equal(h.el("app-closed-notice").classList.contains("hidden"), true);
  assert.match(h.el("status-banner").textContent, /Não deu/);
});

test("diagnostics button shows where the package was saved", async () => {
  const h = harness();
  await settle();
  h.misc(async () =>
    ok({ texto: "Pacote criado. Envie.", arquivo: "diag.zip", pasta: "/dados/diagnosticos" }),
  );
  await h.el("btn-diagnostics").emit("click");
  await settle();
  const note = h.el("diagnostics-note").textContent;
  assert.match(note, /Pacote criado/);
  assert.match(note, /diag\.zip/);
  assert.match(note, /\/dados\/diagnosticos/);
  assert.equal(h.el("btn-diagnostics").disabled, false);
});

test("diagnostics failure shows the plain message", async () => {
  const h = harness();
  await settle();
  h.misc(async () => ({ status: 500, body: { erro: "Não foi possível criar o pacote." } }));
  await h.el("btn-diagnostics").emit("click");
  await settle();
  assert.match(h.el("diagnostics-note").textContent, /Não foi possível criar/);
});

/* ---------- F26: modelos prontos em um clique (PRESETS-SIMPLE) ---------- */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const model = (id, nome, extra = {}) => ({
  id,
  nome,
  cena: extra.cena || "Cena " + nome,
  favorito: false,
  de_fabrica: true,
  revisao: 1,
  controles: {},
  sugestao: null,
  ...extra,
});
const MODELS = [
  model("palco", "Palco"),
  model("quadra", "Esporte em quadra"),
  model("meu", "Meu modelo", { de_fabrica: false }),
];
/* Fake service: applying sets the model and a look on that one photo, removing restores it. */
function presetServer(h, over = {}) {
  const models = over.models || MODELS.map((m) => ({ ...m }));
  const before = {};
  h.presets(async (path, method, body) => {
    if (over.handler) {
      const r = await over.handler(path, method, body);
      if (r) return r;
    }
    if (method === "GET" && /\/presets$/.test(path))
      return { status: 200, body: { modelos: models, sugestoes: over.sugestoes || { g: "palco" } } };
    const photo = h.data.photos.find((p) => p.id === (body && body.source_id));
    if (/\/[a-z]+\/photo$/.test(path)) {
      const id = path.split("/")[2];
      if (!(photo.id in before)) before[photo.id] = photo.controls;
      photo.modelo = id;
      photo.controls = { exposure_ev: id === "palco" ? 0.3 : 0.5 };
      h.data.summary = { ...h.data.summary, can_undo: true };
      return { status: 200, body: { fotos_afetadas: 1, state: h.data } };
    }
    if (/\/retirar$/.test(path)) {
      photo.modelo = null;
      photo.controls = before[photo.id] || {};
      delete before[photo.id];
      return { status: 200, body: { fotos_afetadas: 1, state: h.data } };
    }
    return { status: 404, body: { erro: "Operação não encontrada." } };
  });
}
function nodes(root, out = []) {
  out.push(root);
  (root.children || []).forEach((c) => nodes(c, out));
  return out;
}
const byNodeId = (root, id) => nodes(root).find((n) => n.id === id);
async function openPresets(h, over) {
  await settle();
  presetServer(h, over);
  await goBench(h);
  await settle();
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
}
const pickNode = (h, id) => byNodeId(h.el("presets-list"), "preset-pick-" + id);
const pickChecked = (h) =>
  nodes(h.el("presets-list"))
    .filter((n) => n.id && n.id.startsWith("preset-pick-") && n.getAttribute("aria-checked") === "true")
    .map((n) => n.id.replace("preset-pick-", ""));
async function pick(h, id) {
  await pickNode(h, id).emit("click");
  await settle();
}
const presetPaths = (h, re) => h.presetCalls.filter((c) => re.test(c.path));
const presetWrites = (h) => h.presetCalls.filter((c) => c.method !== "GET");

test("presets: the panel is a plain list, with none of the old controls left", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /<details[^>]*id="presets-panel"[^>]*\bopen\b[^>]*>/);
  assert.match(html, /Modelos prontos/);
  const region = html.split("<!-- MODELOS-INICIO -->")[1].split("<!-- MODELOS-FIM -->")[0];
  for (const gone of [
    "preset-options", "btn-preset-apply", "preset-scope", "Onde aplicar", "Aplicar modelo",
    "preset-save", "Salvar ajustes atuais", "preset-more", "Mais opções",
    "btn-preset-export", "preset-import-file", "Trazer de arquivo", "Guardar em arquivo",
    "preset-duplicate", "btn-preset-remove", "preset-star", "preset-intensity", "preset-summary",
  ])
    assert.ok(!region.includes(gone), `still on the page: ${gone}`);
  const visible = region.replace(/<[^>]*>/g, " ") + (region.match(/(?:aria-label|title|placeholder)="[^"]*"/g) || []).join(" ");
  assert.doesNotMatch(visible, /preset|json|schema|esquema/i);
});

test("presets: the code no longer has the preview strip, the applied alert or the key block", () => {
  const js = readStatic("app.js");
  const block = js.split("PRESETS-SIMPLE-BEGIN")[1].split("PRESETS-SIMPLE-END")[0];
  assert.doesNotMatch(block, /\/preview|\/apply|\/favorite|\/duplicate|\/import|\/export/);
  assert.doesNotMatch(js, /Modelo aplicado em|Confirmar aplicação do modelo|\bem prévia/);
  assert.doesNotMatch(js, /closest\("#presets-panel"\)/);
});

test("presets: the list starts with Nenhum, then the models in the order received", async () => {
  const h = harness();
  assert.equal(h.presetCalls.length, 0);
  await openPresets(h);
  assert.equal(h.presetCalls[0].method, "GET");
  assert.equal(h.presetCalls[0].path, "/presets");
  const ids = nodes(h.el("presets-list")).filter((n) => n.id && n.id.startsWith("preset-pick-")).map((n) => n.id);
  assert.deepEqual(ids, ["preset-pick-none", "preset-pick-palco", "preset-pick-quadra", "preset-pick-meu"]);
  assert.match(nodes(pickNode(h, "none")).map((n) => n.textContent).join(" "), /Nenhum/);
  assert.deepEqual(pickChecked(h), ["none"]);
});

test("presets: Sugerido appears only on the model suggested for the current group", async () => {
  const h = harness();
  await openPresets(h, { sugestoes: { g: "quadra", outro: "palco" } });
  const tags = nodes(h.el("presets-list")).filter((n) => /Sugerido/.test(n.textContent) && !n.children.length);
  assert.equal(tags.length, 1);
  assert.equal(tags[0].id, "preset-suggested-quadra");
  const h2 = harness();
  await openPresets(h2, { sugestoes: { outro: "palco" } });
  assert.equal(nodes(h2.el("presets-list")).filter((n) => /Sugerido/.test(n.textContent)).length, 0);
});

test("presets: one click applies to the open photo, with one request and no confirmation", async () => {
  const h = harness();
  await openPresets(h);
  await pick(h, "palco");
  const writes = presetWrites(h);
  assert.equal(writes.length, 1);
  assert.equal(writes[0].method, "POST");
  assert.equal(writes[0].path, "/presets/palco/photo");
  assert.deepEqual(writes[0].body, { source_id: "p1" });
  assert.equal(presetPaths(h, /preview/).length, 0);
  assert.equal(h.el("group-modal").classList.contains("hidden"), true);
  assert.deepEqual(pickChecked(h), ["palco"]);
  assert.equal(h.el("ctrl-exposure").value, "0.3");
  assert.equal(h.el("btn-undo").disabled, false);
  assert.doesNotMatch(h.el("status-banner").textContent, /odelo/);
  assert.match(h.el("presets-status").textContent, /Palco/);
});

test("presets: Nenhum takes the effect off and the sliders go back to what they were", async () => {
  const h = harness();
  h.data.photos[0].controls = { exposure_ev: 0.1 };
  await openPresets(h);
  await pick(h, "palco");
  assert.equal(h.el("ctrl-exposure").value, "0.3");
  await pick(h, "none");
  const writes = presetWrites(h);
  assert.equal(writes.length, 2);
  assert.equal(writes[1].path, "/presets/retirar");
  assert.deepEqual(writes[1].body, { source_id: "p1" });
  assert.deepEqual(pickChecked(h), ["none"]);
  assert.equal(h.el("ctrl-exposure").value, "0.1");
  assert.doesNotMatch(h.el("presets-status").textContent, /Palco/);
});

test("presets: clicking the marked model again takes it off", async () => {
  const h = harness();
  await openPresets(h);
  await pick(h, "palco");
  await pick(h, "palco");
  assert.equal(presetWrites(h)[1].path, "/presets/retirar");
  assert.deepEqual(pickChecked(h), ["none"]);
});

test("presets: Nenhum on a photo without model asks for nothing", async () => {
  const h = harness();
  await openPresets(h);
  await pick(h, "none");
  assert.equal(presetWrites(h).length, 0);
  assert.deepEqual(pickChecked(h), ["none"]);
});

test("presets: changing from one model to another is one more click on the same photo", async () => {
  const h = harness();
  await openPresets(h);
  await pick(h, "palco");
  await pick(h, "quadra");
  const writes = presetWrites(h);
  assert.deepEqual(writes.map((w) => w.path), ["/presets/palco/photo", "/presets/quadra/photo"]);
  assert.deepEqual(writes[1].body, { source_id: "p1" });
  assert.deepEqual(pickChecked(h), ["quadra"]);
});

test("presets: changing photo shows the model of that photo and never the previous one", async () => {
  const h = harness();
  h.data.photos[1].modelo = "quadra";
  await openPresets(h);
  await pick(h, "palco");
  assert.deepEqual(pickChecked(h), ["palco"]);
  await stripGo(h, "p2");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p2"]);
  assert.deepEqual(pickChecked(h), ["quadra"]);
  h.data.photos[1].modelo = null;
  await stripGo(h, "p1");
  await settle();
  assert.deepEqual(pickChecked(h), ["palco"]);
  await stripGo(h, "p2");
  await settle();
  await h.el("presets-panel").emit("toggle");
  await settle();
  assert.deepEqual(pickChecked(h), ["none"]);
  assert.equal(presetWrites(h).length, 1);  // moving around only reads
});

test("presets: a failure shows the plain message from the service and keeps the list", async () => {
  const h = harness();
  await openPresets(h, {
    handler: async (path, method) =>
      method === "POST" ? { status: 400, body: { erro: "Escolha uma foto válida para aplicar o modelo." } } : null,
  });
  await pick(h, "palco");
  assert.match(h.el("presets-status").textContent, /Escolha uma foto válida/);
  assert.deepEqual(pickChecked(h), ["none"]);
});

test("presets: network failure shows the usual plain message", async () => {
  const h = harness();
  await openPresets(h);
  h.netFail(true);
  await pick(h, "palco");
  h.netFail(false);
  assert.doesNotMatch(h.el("presets-status").textContent, /fetch|TypeError|network/i);
  assert.notEqual(h.el("presets-status").textContent, "");
});

test("presets: two quick clicks do not send two requests at once", async () => {
  const h = harness();
  let release;
  const gate = new Promise((r) => (release = r));
  await openPresets(h, {
    handler: async (path, method) => {
      if (method === "POST") await gate;
      return null;
    },
  });
  const first = pickNode(h, "palco").emit("click");
  const second = pickNode(h, "quadra").emit("click");
  release();
  await first;
  await second;
  await settle();
  assert.equal(presetWrites(h).length, 1);
});

test("presets: arrows and A are not blocked when focus is on the list", async () => {
  const h = harness();
  await openPresets(h);
  const inPanel = { tagName: "BUTTON", closest: (sel) => (sel === "#presets-panel" ? {} : null) };
  await h.key("ArrowRight", inPanel);
  await settle();
  assert.deepEqual(stripCurrent(h), ["p2"]);
});

test("presets: no visible text mentions technical words", async () => {
  const h = harness();
  await openPresets(h);
  await pick(h, "palco");
  const texts = [h.el("presets-list"), h.el("presets-status"), h.el("status-banner")]
    .flatMap((n) => nodes(n))
    .map((n) => n.textContent)
    .join(" ");
  assert.doesNotMatch(texts, /preset|json|schema/i);
});

/* ---- F13: several destinations in one pass ---- */
const bodyOf = (h, suffix) =>
  h.exports.filter((r) => r.method === "POST" && r.path.endsWith(suffix)).map((r) => r.body);
async function addRow(h, dest, type) {
  await h.el("btn-add-dest").emit("click");
  const n = h.rowsAdded = (h.rowsAdded || 0) + 1;
  if (dest !== undefined) {
    h.el(`export-extra-${n}-dest`).value = dest;
    await h.el(`export-extra-${n}-dest`).emit("input");
  }
  if (type) {
    h.el(`export-extra-${n}-type`).value = type;
    await h.el(`export-extra-${n}-type`).emit("change");
  }
  return n;
}
const multiEstimate = (extra = {}) => ({
  ...fits,
  destinos: [
    { destino: "/a", perfil: "pen_drive", rotulo: "Pen Drive", bytes_estimados: 5, bytes_livres: 50, cabe: true, texto: "Pen: cabe bem.", erro: null },
    { destino: "/b", perfil: "prova", rotulo: "Prova com marca", bytes_estimados: 2, bytes_livres: 50, cabe: true, texto: "Prova: cabe bem.", erro: null },
  ],
  ...extra,
});
const twoStatus = (stateA, stateB, extra = {}) => ({
  estado: "pausada",
  pausando: false,
  espera_segundos: 0,
  motivo_pausa: null,
  mensagem: null,
  job: 1,
  destino: "/a",
  perfil: "pen_drive",
  impressao: false,
  falhas: [],
  resumo: { total: 40, exportadas: 52, a_exportar: 28, pendentes: 0, falhas: 0, texto: "1 entrega pronta. 1 entrega parou: disco cheio." },
  destinos: [
    { job: 1, destino: "/a", perfil: "pen_drive", rotulo: "Pen Drive", impressao: false, estado: stateA, motivo_pausa: null, resumo: { exportadas: 40, a_exportar: 0, falhas: 0 }, falhas: [] },
    { job: 2, destino: "/b", perfil: "prova", rotulo: "Prova com marca", impressao: false, estado: stateB, motivo_pausa: stateB === "pausada" ? "O disco ficou cheio." : null, resumo: { exportadas: 12, a_exportar: 28, falhas: 1 }, falhas: [{ nome: "p1", motivo: "sem espaco", rotulo: "Prova com marca" }] },
  ],
  ...extra,
});

test("one destination keeps the old request body exactly", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path) => (path.endsWith("/estimate") ? { status: 200, body: fits } : { status: 202, body: running(0, 2) }));
  await fillDest(h);
  await h.el("btn-export-check").emit("click");
  await h.el("btn-export-start").emit("click");
  await settle();
  const expected = { destino: "/Volumes/PEN/prontas", perfil: "pen_drive", impressao: false, creator: "", copyright: "" };
  assert.deepEqual(bodyOf(h, "/estimate")[0], expected);
  assert.deepEqual(bodyOf(h, "/export")[0], expected);
});

test("new delivery types on the first line travel in the request and show help", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path) => (path.endsWith("/estimate") ? { status: 200, body: fits } : { status: 202, body: running(0, 2) }));
  await fillDest(h);
  await h.el("btn-profile-prova").emit("click");
  assert.equal(h.el("btn-profile-prova").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("btn-profile-pen").getAttribute("aria-pressed"), "false");
  assert.match(h.el("export-profile-help").textContent, /palavra PROVA/);
  await h.el("btn-profile-impressao").emit("click");
  assert.match(h.el("export-profile-help").textContent, /Tamanho cheio para laboratório/);
  h.el("chk-print").checked = true;
  await h.el("chk-print").emit("change");
  await h.el("btn-export-check").emit("click");
  assert.deepEqual(bodyOf(h, "/estimate")[0].perfil, "impressao");
  assert.equal(bodyOf(h, "/estimate")[0].impressao, true);
  await h.el("btn-profile-prova").emit("click");
  await h.el("btn-export-check").emit("click");
  assert.equal(bodyOf(h, "/estimate")[1].perfil, "prova");
  assert.equal(bodyOf(h, "/estimate")[1].impressao, false);
});

test("adding a second line sends destinos in screen order with the right types", async () => {
  const h = harness();
  await ready(h);
  h.api(async (path) => (path.endsWith("/estimate") ? { status: 200, body: multiEstimate() } : { status: 202, body: twoStatus("em_andamento", "em_andamento", { estado: "em_andamento" }) }));
  await fillDest(h, "/a");
  await h.el("btn-profile-banlek").emit("click");
  assert.equal(h.el("export-extra-1").classList.contains("hidden"), true);
  await addRow(h, "/b", "prova");
  assert.equal(h.el("export-extra-1").classList.contains("hidden"), false);
  assert.match(h.el("export-extra-1-help").textContent, /palavra PROVA/);
  h.el("export-creator-input").value = "Maria";
  await h.el("btn-export-check").emit("click");
  assert.deepEqual(bodyOf(h, "/estimate")[0], {
    destinos: [
      { destino: "/a", perfil: "banlek", impressao: false },
      { destino: "/b", perfil: "prova", impressao: false },
    ],
    creator: "Maria",
    copyright: "",
  });
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.equal(bodyOf(h, "/export")[0].destinos.length, 2);
  assert.equal(bodyOf(h, "/export")[0].destino, undefined);
});

test("the extra print option only appears for the print type", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h, "/b", "prova");
  assert.equal(h.el("export-extra-1-print-row").classList.contains("hidden"), true);
  h.el("export-extra-1-type").value = "impressao";
  await h.el("export-extra-1-type").emit("change");
  assert.equal(h.el("export-extra-1-print-row").classList.contains("hidden"), false);
  h.el("export-extra-1-print").checked = true;
  await h.el("export-extra-1-print").emit("change");
  h.api(async () => ({ status: 200, body: fits }));
  await h.el("btn-export-check").emit("click");
  assert.deepEqual(bodyOf(h, "/estimate")[0].destinos[1], { destino: "/b", perfil: "impressao", impressao: true });
});

test("at most four destinations and removing a line goes back to the old body", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: fits }));
  await fillDest(h, "/a");
  await addRow(h, "/b");
  await addRow(h, "/c");
  await addRow(h, "/d");
  assert.equal(h.el("btn-add-dest").disabled, true);
  assert.match(h.el("btn-add-dest").textContent, /4/);
  await h.el("btn-remove-extra-3").emit("click");
  await h.el("btn-remove-extra-2").emit("click");
  await h.el("btn-remove-extra-1").emit("click");
  assert.equal(h.el("btn-add-dest").disabled, false);
  assert.equal(h.el("export-extra-1").classList.contains("hidden"), true);
  await h.el("btn-export-check").emit("click");
  assert.deepEqual(bodyOf(h, "/estimate")[0], { destino: "/a", perfil: "pen_drive", impressao: false, creator: "", copyright: "" });
});

test("removing a middle line keeps the other lines in order", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: fits }));
  await fillDest(h, "/a");
  await addRow(h, "/b", "banlek");
  await addRow(h, "/c", "prova");
  await h.el("btn-remove-extra-1").emit("click");
  assert.equal(h.el("export-extra-1-dest").value, "/c");
  await h.el("btn-export-check").emit("click");
  assert.deepEqual(bodyOf(h, "/estimate")[0].destinos.map((d) => [d.destino, d.perfil]), [["/a", "pen_drive"], ["/c", "prova"]]);
});

test("an empty extra line blocks check and start with a short warning and no API call", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h);
  assert.equal(h.el("btn-export-start").disabled, true);
  await h.el("btn-export-check").emit("click");
  assert.equal(h.exports.filter((r) => r.method === "POST").length, 0);
  assert.equal(h.el("export-extra-1-warn").textContent, "Escolha a pasta ou tire esta linha.");
  assert.equal(h.el("export-extra-1-warn").classList.contains("hidden"), false);
  await h.el("btn-export-start").emit("click");
  assert.equal(h.exports.filter((r) => r.method === "POST").length, 0);
  h.el("export-extra-1-dest").value = "/b";
  await h.el("export-extra-1-dest").emit("input");
  assert.equal(h.el("export-extra-1-warn").classList.contains("hidden"), true);
  assert.equal(h.el("btn-export-start").disabled, false);
});

test("choosing a folder on an extra line fills only that line", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h);
  await addRow(h, "/keep");
  h.misc(async () => ok({ caminho: "/Volumes/OUTRO/Provas" }));
  await h.el("btn-pick-extra-1").emit("click");
  await settle();
  assert.equal(h.el("export-extra-1-dest").value, "/Volumes/OUTRO/Provas");
  assert.equal(h.el("export-extra-2-dest").value, "/keep");
  assert.equal(h.el("export-dest-input").value, "/a");
  h.api(async () => ({ status: 200, body: fits }));
  await h.el("btn-export-check").emit("click");
  assert.equal(bodyOf(h, "/estimate")[0].destinos[1].destino, "/Volumes/OUTRO/Provas");
});

test("estimate shows text or error per line and an error blocks the start", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h, "/b", "prova");
  h.api(async () => ({ status: 200, body: multiEstimate() }));
  await h.el("btn-export-check").emit("click");
  assert.equal(h.el("export-dest-estimate").textContent, "Pen: cabe bem.");
  assert.equal(h.el("export-extra-1-estimate").textContent, "Prova: cabe bem.");
  assert.match(h.el("export-estimate").textContent, /Serão gravadas 2 fotos/);
  assert.equal(h.el("btn-export-start").disabled, false);
  const bad = multiEstimate();
  bad.destinos[1] = { ...bad.destinos[1], cabe: false, texto: "", erro: "A prova com marca precisa ficar em uma pasta separada das fotos prontas." };
  h.api(async () => ({ status: 200, body: bad }));
  await h.el("btn-export-check").emit("click");
  assert.match(h.el("export-extra-1-estimate").textContent, /pasta separada/);
  assert.equal(h.el("btn-export-start").disabled, true);
  const full = multiEstimate({ cabe: false });
  h.api(async () => ({ status: 200, body: full }));
  await h.el("btn-export-check").emit("click");
  assert.equal(h.el("btn-export-start").disabled, true);
});

test("changing any line after the check disables the start again", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h, "/b", "prova");
  h.api(async () => ({ status: 200, body: multiEstimate() }));
  await h.el("btn-export-check").emit("click");
  assert.equal(h.el("export-extra-1-estimate").textContent, "Prova: cabe bem.");
  h.el("export-extra-1-type").value = "banlek";
  await h.el("export-extra-1-type").emit("change");
  assert.equal(h.el("export-extra-1-estimate").textContent, "");
  assert.equal(h.el("export-dest-estimate").textContent, "");
  await h.el("btn-export-check").emit("click");
  h.el("export-extra-1-dest").value = "/c";
  await h.el("export-extra-1-dest").emit("input");
  assert.equal(h.el("export-extra-1-estimate").textContent, "");
  await h.el("btn-export-check").emit("click");
  await h.el("btn-remove-extra-1").emit("click");
  assert.equal(h.el("export-dest-estimate").textContent, "");
});

test("a two-destination status lists each destination and keeps one resume button", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: twoStatus("concluida", "pausada") }));
  await h.el("btn-export-view-result").emit("click");
  await h.goStep4();
  await settle();
  const lines = h.el("export-dest-list").children.map((c) => c.textContent);
  assert.equal(lines.length, 2);
  assert.match(lines[0], /Pen Drive.*pronto/);
  assert.match(lines[0], /40 de 40/);
  assert.match(lines[1], /Prova com marca.*parou: O disco ficou cheio\./);
  assert.match(lines[1], /12 de 40/);
  assert.equal(h.el("export-dest-list").classList.contains("hidden"), false);
  assert.equal(h.el("btn-export-resume").classList.contains("hidden"), false);
  assert.equal(h.el("btn-export-cancel").classList.contains("hidden"), false);
  assert.equal(h.el("btn-export-pause").classList.contains("hidden"), true);
  const failure = h.el("export-dest-list").children[1].children.flatMap((c) => c.children.map((x) => x.textContent));
  assert.match(failure.join(" "), /p1: sem espaco/);
});

test("running, cancelled and done words appear per destination", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: twoStatus("em_andamento", "cancelada", { estado: "em_andamento" }) }));
  await h.goStep4();
  await settle();
  const lines = h.el("export-dest-list").children.map((c) => c.textContent);
  assert.match(lines[0], /gravando/);
  assert.match(lines[1], /cancelado/);
});

test("a single-destination status hides the per-destination list", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: running(1, 1, { destinos: [{ job: 1, destino: "/a", perfil: "pen_drive", rotulo: "Pen Drive", estado: "em_andamento", resumo: {}, falhas: [] }] }) }));
  await h.goStep4();
  await settle();
  assert.equal(h.el("export-dest-list").classList.contains("hidden"), true);
  assert.equal(h.el("export-dest-list").children.length, 0);
});

test("recovering a session with several destinations rebuilds the lines", async () => {
  const h = harness();
  await ready(h);
  h.api(async () => ({ status: 200, body: twoStatus("concluida", "pausada") }));
  await h.goStep4();
  await settle();
  assert.equal(h.el("export-dest-input").value, "/a");
  assert.equal(h.el("btn-profile-pen").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("export-extra-1").classList.contains("hidden"), false);
  assert.equal(h.el("export-extra-1-dest").value, "/b");
  assert.equal(h.el("export-extra-1-type").value, "prova");
  h.api(async (path) => (path.endsWith("/resume") ? { status: 200, body: twoStatus("em_andamento", "em_andamento", { estado: "em_andamento" }) } : { status: 200, body: twoStatus("concluida", "concluida", { estado: "concluida" }) }));
  await h.el("btn-export-resume").emit("click");
  await settle();
  assert.equal(h.exports.some((r) => r.path.endsWith("/resume")), true);
});

test("lines are locked while a recording is running", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h, "/b", "prova");
  h.api(async () => ({ status: 202, body: twoStatus("em_andamento", "em_andamento", { estado: "em_andamento" }) }));
  await h.el("btn-export-start").emit("click");
  await settle();
  for (const id of ["btn-add-dest", "export-extra-1-dest", "export-extra-1-type", "export-extra-1-print", "btn-pick-extra-1", "btn-remove-extra-1", "btn-profile-prova", "btn-profile-impressao"]) {
    assert.equal(h.el(id).disabled, true, id);
  }
  const before = h.exports.length;
  await h.el("btn-remove-extra-1").emit("click");
  assert.equal(h.el("export-extra-1").classList.contains("hidden"), false);
  assert.equal(h.exports.length, before);
});

test("every extra line control has a label and no new text uses technical words", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  for (let i = 1; i <= 3; i++) {
    assert.match(html, new RegExp(`for="export-extra-${i}-dest"`));
    assert.match(html, new RegExp(`for="export-extra-${i}-type"`));
  }
  assert.match(html, /Outra pasta de destino/);
  assert.match(html, /Tirar esta pasta/);
  assert.match(html, /Gravar também em outra pasta/);
  const step = html.split('id="step-4"')[1].split("</section>")[0];
  const visible = step.replace(/<[^>]*>/g, " ");
  assert.doesNotMatch(visible, /\b(perfil|job|batch)\b/i);
  const h = harness();
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h);
  await h.el("btn-export-check").emit("click");
  h.api(async () => ({ status: 200, body: twoStatus("concluida", "pausada") }));
  await h.goStep4();
  await settle();
  const texts = [h.el("export-extra-1-warn").textContent, h.el("export-profile-help").textContent, h.el("btn-add-dest").textContent]
    .concat(h.el("export-dest-list").children.map((c) => c.textContent));
  assert.doesNotMatch(texts.join(" "), /\b(perfil|job|batch)\b/i);
});

/* F12: fila de gravação e resumo de retorno */
const qEntry = (id, estado, extra = {}) => ({
  id,
  sessao: "sess-" + id,
  nome: "Ensaio " + id,
  prioridade: 0,
  posicao: id,
  estado,
  motivo: null,
  destinos: [],
  fotos_aprovadas: 40,
  feitas: 0,
  total: 40,
  texto: "40 fotos para gravar em 2 pastas.",
  ...extra,
});
const qBody = (over = {}) => ({
  estado: "parada",
  manter_acordado: false,
  manter_acordado_disponivel: true,
  aviso: null,
  entradas: [],
  resumo: null,
  ...over,
});
function walk(node, out = []) {
  out.push(node);
  for (const c of node.children || []) walk(c, out);
  return out;
}
const textsOf = (node) => walk(node).map((x) => x.textContent).filter(Boolean);
const buttonsOf = (node) => walk(node).filter((x) => x.tagName === "BUTTON");
const labelsOf = (node) => buttonsOf(node).map((b) => b.textContent);
const findButton = (node, label) => buttonsOf(node).find((b) => b.textContent === label);
const queueOf = (body, extra = {}) => async (path, method, sent) => {
  if (extra.handler) {
    const out = await extra.handler(path, method, sent);
    if (out) return out;
  }
  return { status: 200, body };
};
const hidden = (h, id) => h.el(id).classList.contains("hidden");
const OK = (body) => ({ status: 200, body });
const PAGE = fs.readFileSync("fotolote/static/index.html", "utf8");

test("queue panel stays hidden with an empty queue and no summary", async () => {
  const h = harness({ queue: async () => OK(qBody()) });
  await settle();
  assert.equal(hidden(h, "queue-panel"), true);
  assert.ok(h.queueCalls.some((c) => c.method === "GET" && c.path === "/api/queue"));
  assert.equal(h.pendingTimers(), 0);
});

test("queue button sends the old body shape plus the open session", async () => {
  const body = qBody({ entradas: [qEntry(1, "aguardando")] });
  const h = harness({ queue: queueOf(body) });
  await ready(h);
  assert.equal(h.el("btn-export-queue").disabled, true);
  await fillDest(h);
  assert.equal(h.el("btn-export-queue").disabled, false);
  h.el("export-creator-input").value = " Maria ";
  h.el("export-copyright-input").value = "(c) Maria";
  await h.el("btn-export-queue").emit("click");
  await settle();
  const post = h.queueCalls.find((c) => c.method === "POST" && c.path === "/api/queue");
  assert.deepEqual(post.body, {
    sessao: "s",
    destino: "/Volumes/PEN/prontas",
    perfil: "pen_drive",
    impressao: false,
    creator: "Maria",
    copyright: "(c) Maria",
  });
  assert.equal(
    h.el("export-queue-message").textContent,
    "Este ensaio ficou na fila. Você pode abrir outro ensaio ou começar a fila.",
  );
  assert.equal(hidden(h, "queue-panel"), false);
});

test("queue button with two lines sends destinos and the session", async () => {
  const h = harness({ queue: queueOf(qBody({ entradas: [qEntry(1, "aguardando")] })) });
  await ready(h);
  await fillDest(h, "/a");
  await addRow(h, "/b", "prova");
  await h.el("btn-export-queue").emit("click");
  await settle();
  const post = h.queueCalls.find((c) => c.method === "POST" && c.path === "/api/queue");
  assert.equal(post.body.sessao, "s");
  assert.equal(post.body.destino, undefined);
  assert.deepEqual(
    post.body.destinos.map((d) => [d.destino, d.perfil]),
    [["/a", "pen_drive"], ["/b", "prova"]],
  );
  assert.equal(post.body.creator, "");
  assert.equal(post.body.copyright, "");
});

test("queue refusal shows the server text near the button", async () => {
  const h = harness({
    queue: async (path, method) =>
      method === "POST" && path === "/api/queue"
        ? { status: 400, body: { erro: "Este ensaio já está na fila." } }
        : OK(qBody()),
  });
  await ready(h);
  await fillDest(h);
  await h.el("btn-export-queue").emit("click");
  await settle();
  assert.equal(h.el("export-queue-message").textContent, "Este ensaio já está na fila.");
  assert.equal(h.el("export-queue-message").getAttribute("role"), "alert");
  assert.equal(h.el("btn-export-queue").disabled, false);
});

test("queue button follows the same conditions as checking the space", async () => {
  const h = harness({ queue: queueOf(qBody()) });
  await ready(h, 0);
  await fillDest(h);
  assert.equal(h.el("btn-export-queue").disabled, true, "no approved photo");
  h.data.summary = { to_record_photos: 2 };
  await h.goStep4();
  assert.equal(h.el("btn-export-queue").disabled, false);
  await addRow(h);
  assert.equal(h.el("btn-export-queue").disabled, true, "empty extra line");
});

test("queue list keeps the received order and words the situations", async () => {
  const body = qBody({
    entradas: [
      qEntry(3, "gravando", { feitas: 12, total: 40 }),
      qEntry(1, "aguardando"),
      qEntry(2, "pronta"),
      qEntry(4, "parou", { motivo: "o pen drive foi removido." }),
      qEntry(5, "cancelada"),
    ],
    estado: "rodando",
  });
  const h = harness({ queue: queueOf(body) });
  await settle();
  assert.equal(hidden(h, "queue-panel"), false);
  const items = h.el("queue-list").children;
  assert.equal(items.length, 5);
  const lines = items.map((li) => textsOf(li).join(" | "));
  assert.match(lines[0], /Ensaio 3.*gravando 12 de 40/);
  assert.match(lines[1], /Ensaio 1.*esperando.*40 fotos para gravar em 2 pastas\./);
  assert.match(lines[2], /Ensaio 2.*pronto/);
  assert.match(lines[3], /Ensaio 4.*parou: o pen drive foi removido\./);
  assert.match(lines[4], /Ensaio 5.*cancelado/);
});

test("entry buttons only appear in the right situations", async () => {
  const body = qBody({
    entradas: [
      qEntry(3, "gravando", { feitas: 1 }),
      qEntry(1, "aguardando"),
      qEntry(2, "pronta"),
      qEntry(4, "parou", { motivo: "x" }),
      qEntry(5, "cancelada"),
    ],
    estado: "rodando",
  });
  const h = harness({ queue: queueOf(body) });
  await settle();
  const labels = h.el("queue-list").children.map(labelsOf);
  assert.deepEqual(labels[0], []);
  assert.deepEqual(labels[1], ["Subir", "Descer", "Tirar da fila"]);
  assert.deepEqual(labels[2], ["Tirar da fila"]);
  assert.deepEqual(labels[3], ["Tentar de novo", "Tirar da fila"]);
  assert.deepEqual(labels[4], ["Tentar de novo", "Tirar da fila"]);
});

test("move, remove and retry call the routes of the right entry", async () => {
  const body = qBody({
    entradas: [qEntry(1, "aguardando"), qEntry(2, "parou", { motivo: "x" })],
  });
  const h = harness({ queue: queueOf(body) });
  await settle();
  const [first, second] = h.el("queue-list").children;
  await findButton(first, "Subir").emit("click");
  await settle();
  await findButton(h.el("queue-list").children[0], "Descer").emit("click");
  await settle();
  await findButton(h.el("queue-list").children[0], "Tirar da fila").emit("click");
  await settle();
  await findButton(h.el("queue-list").children[1], "Tentar de novo").emit("click");
  await settle();
  const posts = h.queueCalls.filter((c) => c.method === "POST");
  assert.deepEqual(posts.map((c) => c.path), [
    "/api/queue/1/move",
    "/api/queue/1/move",
    "/api/queue/1/remove",
    "/api/queue/2/retry",
  ]);
  assert.deepEqual(posts[0].body, { direcao: "subir" });
  assert.deepEqual(posts[1].body, { direcao: "descer" });
  assert.ok(first && second);
});

test("a failed queue action shows the server text and keeps the list", async () => {
  const body = qBody({ entradas: [qEntry(1, "aguardando")] });
  const h = harness({
    queue: queueOf(body, {
      handler: (path, method) =>
        method === "POST" ? { status: 400, body: { erro: "Pause a fila antes de tirar este ensaio." } } : null,
    }),
  });
  await settle();
  await findButton(h.el("queue-list").children[0], "Tirar da fila").emit("click");
  await settle();
  assert.equal(h.el("queue-message").textContent, "Pause a fila antes de tirar este ensaio.");
  assert.equal(h.el("queue-list").children.length, 1);
});

test("start sends the keep awake choice and only shows with waiting entries", async () => {
  const body = qBody({ entradas: [qEntry(1, "aguardando")] });
  const h = harness({
    queue: queueOf(body, {
      handler: (path, method) =>
        path === "/api/queue/start" ? { status: 202, body: { ...body, estado: "rodando" } } : null,
    }),
  });
  await settle();
  assert.equal(hidden(h, "btn-queue-start"), false);
  assert.equal(hidden(h, "btn-queue-pause"), true);
  assert.equal(hidden(h, "btn-queue-cancel"), true);
  h.el("chk-queue-awake").checked = true;
  await h.el("chk-queue-awake").emit("change");
  await h.el("btn-queue-start").emit("click");
  await settle();
  const start = h.queueCalls.find((c) => c.path === "/api/queue/start");
  assert.deepEqual(start.body, { manter_acordado: true });
  assert.equal(hidden(h, "btn-queue-start"), true);
  assert.equal(hidden(h, "btn-queue-pause"), false);
  h.el("chk-queue-awake").checked = false;
});

test("start is not offered when stopped without waiting entries or when finished", async () => {
  const stopped = qBody({ entradas: [qEntry(1, "pronta")] });
  const h = harness({ queue: queueOf(stopped) });
  await settle();
  assert.equal(hidden(h, "btn-queue-start"), true);
  const h2 = harness({
    queue: queueOf(qBody({ estado: "terminada", entradas: [qEntry(1, "pronta")] })),
  });
  await settle();
  assert.equal(hidden(h2, "btn-queue-start"), true);
});

test("the keep awake box follows the server and is disabled when unavailable", async () => {
  const on = qBody({ entradas: [qEntry(1, "aguardando")], manter_acordado: true });
  const h = harness({ queue: queueOf(on) });
  await settle();
  assert.equal(h.el("chk-queue-awake").checked, true);
  assert.equal(h.el("chk-queue-awake").disabled, false);
  assert.equal(hidden(h, "queue-awake-unavailable"), true);
  assert.match(PAGE, /id="queue-awake-help"[^>]*>O computador volta ao normal quando a fila termina\./);
  const off = qBody({
    entradas: [qEntry(1, "aguardando")],
    manter_acordado_disponivel: false,
  });
  const h2 = harness({ queue: queueOf(off) });
  await settle();
  assert.equal(h2.el("chk-queue-awake").disabled, true);
  assert.equal(hidden(h2, "queue-awake-unavailable"), false);
  assert.match(
    PAGE,
    /id="queue-awake-unavailable"[^>]*>Este computador não permite controlar isso pelo programa\./,
  );
});

test("polling runs only while the queue is running and stops after it ends", async () => {
  let estado = "rodando";
  const h = harness({
    queue: async () =>
      OK(qBody({ estado, entradas: [qEntry(1, estado === "rodando" ? "gravando" : "pronta")] })),
  });
  await settle();
  const gets = () => h.queueCalls.filter((c) => c.method === "GET").length;
  assert.equal(h.pendingTimers(), 1);
  const before = gets();
  await h.tick();
  assert.equal(gets(), before + 1);
  estado = "terminada";
  await h.tick();
  assert.equal(h.pendingTimers(), 0);
  const after = gets();
  await h.tick();
  assert.equal(gets(), after);
});

test("an old answer cannot overwrite a newer one", async () => {
  const slow = deferred();
  let n = 0;
  const h = harness({
    queue: async () => {
      n += 1;
      if (n === 1) return OK(qBody({ entradas: [qEntry(1, "pronta", { nome: "Primeiro" })] }));
      if (n === 2) return slow.promise;
      return OK(qBody({ entradas: [qEntry(9, "pronta", { nome: "Novo" })] }));
    },
  });
  await settle();
  await h.el("btn-queue-toggle").emit("click");
  await h.el("btn-queue-toggle").emit("click");
  await settle();
  assert.match(textsOf(h.el("queue-list")).join(" "), /Novo/);
  slow.resolve(OK(qBody({ entradas: [qEntry(7, "pronta", { nome: "Antigo" })] })));
  await settle();
  assert.match(textsOf(h.el("queue-list")).join(" "), /Novo/);
  assert.doesNotMatch(textsOf(h.el("queue-list")).join(" "), /Antigo/);
});

test("while pausing the buttons are disabled and the text says so", async () => {
  const body = qBody({
    estado: "pausando",
    entradas: [qEntry(1, "gravando", { feitas: 2 }), qEntry(2, "aguardando")],
  });
  const h = harness({ queue: queueOf(body) });
  await settle();
  assert.equal(h.el("queue-state-text").textContent, "Terminando a foto atual…");
  assert.equal(h.el("btn-queue-pause").disabled, true);
  assert.equal(h.el("btn-queue-cancel").disabled, true);
  assert.equal(hidden(h, "btn-queue-start"), true);
  assert.equal(h.el("chk-queue-awake").disabled, true);
  for (const b of buttonsOf(h.el("queue-list"))) assert.equal(b.disabled, true);
  assert.equal(h.pendingTimers(), 1);
});

test("pause and cancel work, and cancel asks first", async () => {
  const body = qBody({ estado: "rodando", entradas: [qEntry(1, "gravando", { feitas: 2 })] });
  const h = harness({ queue: queueOf(body) });
  await settle();
  await h.el("btn-queue-cancel").emit("click");
  assert.equal(hidden(h, "queue-cancel-confirm"), false);
  assert.equal(h.queueCalls.some((c) => c.path === "/api/queue/cancel"), false);
  await h.el("btn-queue-cancel-no").emit("click");
  assert.equal(hidden(h, "queue-cancel-confirm"), true);
  await h.el("btn-queue-cancel").emit("click");
  await h.el("btn-queue-cancel-yes").emit("click");
  await settle();
  assert.ok(h.queueCalls.some((c) => c.path === "/api/queue/cancel" && c.method === "POST"));
  await h.el("btn-queue-pause").emit("click");
  await settle();
  assert.ok(h.queueCalls.some((c) => c.path === "/api/queue/pause" && c.method === "POST"));
});

test("the warning shows highlighted at the top of the panel", async () => {
  const h = harness({
    queue: queueOf(qBody({ aviso: "Pouco espaço no disco do programa. A fila parou.", entradas: [qEntry(1, "aguardando")] })),
  });
  await settle();
  assert.equal(hidden(h, "queue-warning"), false);
  assert.equal(h.el("queue-warning").textContent, "Pouco espaço no disco do programa. A fila parou.");
  assert.match(PAGE, /id="queue-warning"[^>]*role="alert"/);
});

const summaryBody = (over = {}) => ({
  quando: "2026-12-20T06:10:00",
  duracao_segundos: 5400,
  texto: "1 ensaio pronto. 1 ensaio precisa de você.",
  ensaios: [
    {
      entrada: 3,
      nome: "Casamento <b>Ana</b>",
      estado: "pronta",
      texto: "40 fotos gravadas em 1 pasta.",
      fotos: { gravadas: 40, nao_aprovadas: 12, com_falha: 0, faltando: 0 },
      destinos: [{ rotulo: "Pen Drive", destino: "/x", estado: "concluida", feitas: 40, total: 40, motivo: null }],
      pendencias: [{ texto: "Nada a fazer.", acao: "nenhuma" }],
    },
    {
      entrada: 4,
      nome: "Jogo sábado",
      estado: "parou",
      texto: "Parou: o pen drive foi removido.",
      fotos: { gravadas: 18, nao_aprovadas: 3, com_falha: 1, faltando: 21 },
      destinos: [
        { rotulo: "Pen Drive", destino: "/y", estado: "pausada", feitas: 18, total: 40, motivo: "o pen drive foi removido." },
      ],
      pendencias: [
        { texto: "Reconecte o pen drive e clique em Tentar de novo.", acao: "retry" },
        { texto: "1 foto não pôde ser gravada. Abra o ensaio para ver qual.", acao: "abrir" },
      ],
    },
  ],
  ...over,
});
const withSummary = (over = {}) =>
  qBody({
    entradas: [qEntry(3, "pronta", { sessao: "sess-a" }), qEntry(4, "parou", { sessao: "sess-b", motivo: "x" })],
    resumo: summaryBody(over),
  });

test("the return summary opens the panel by itself and shows everything", async () => {
  const h = harness({ queue: queueOf(withSummary()) });
  await settle();
  assert.equal(hidden(h, "queue-panel"), false);
  assert.equal(hidden(h, "queue-body"), false);
  assert.equal(h.el("btn-queue-toggle").getAttribute("aria-expanded"), "true");
  assert.equal(hidden(h, "queue-summary"), false);
  assert.match(PAGE, /id="queue-summary-title">Enquanto você estava fora</);
  assert.equal(h.el("queue-summary-text").textContent, "1 ensaio pronto. 1 ensaio precisa de você.");
  assert.match(h.el("queue-summary-duration").textContent, /1 hora e 30 minutos/);
  const all = textsOf(h.el("queue-summary-list"));
  assert.ok(all.includes("Casamento <b>Ana</b>"), "name kept as plain text");
  assert.ok(all.includes("40 gravadas · 12 deixadas de fora · 0 com falha · 0 faltando"));
  assert.ok(all.includes("18 gravadas · 3 deixadas de fora · 1 com falha · 21 faltando"));
  assert.ok(all.includes("Pen Drive: pronto 40 de 40"));
  assert.ok(all.includes("Pen Drive: parou: o pen drive foi removido."));
  assert.ok(all.includes("Reconecte o pen drive e clique em Tentar de novo."));
  assert.ok(all.includes("Nada a fazer."));
  const labels = labelsOf(h.el("queue-summary-list"));
  assert.deepEqual(labels, ["Tentar de novo", "Abrir este ensaio"]);
});

test("summary retry calls the route of the right entry", async () => {
  const h = harness({ queue: queueOf(withSummary()) });
  await settle();
  await findButton(h.el("queue-summary-list"), "Tentar de novo").emit("click");
  await settle();
  assert.ok(h.queueCalls.some((c) => c.path === "/api/queue/4/retry" && c.method === "POST"));
});

test("summary open loads that session and goes to step 4", async () => {
  const h = harness({ queue: queueOf(withSummary()) });
  await settle();
  await findButton(h.el("queue-summary-list"), "Abrir este ensaio").emit("click");
  await settle();
  assert.ok(h.calls.includes("/api/sessions/sess-b"));
  assert.equal(hidden(h, "step-4"), false);
  assert.equal(hidden(h, "step-1"), true);
});

test("summary open prefers the session sent in the summary itself", async () => {
  const body = withSummary();
  body.resumo.ensaios[1].sessao = "sess-direta";
  const h = harness({ queue: queueOf(body) });
  await settle();
  await findButton(h.el("queue-summary-list"), "Abrir este ensaio").emit("click");
  await settle();
  assert.ok(h.calls.includes("/api/sessions/sess-direta"));
});

test("summary open without a known session explains instead of failing", async () => {
  const body = withSummary();
  body.entradas = [];
  const h = harness({ queue: queueOf(body) });
  await settle();
  await findButton(h.el("queue-summary-list"), "Abrir este ensaio").emit("click");
  await settle();
  assert.match(h.el("queue-message").textContent, /não está mais/i);
  assert.equal(h.calls.some((c) => /\/api\/sessions\/sess-/.test(c)), false);
});

test("dismissing calls the route and removes the summary card", async () => {
  const dismissed = qBody({ entradas: [qEntry(3, "pronta")], resumo: null });
  const h = harness({
    queue: queueOf(withSummary(), {
      handler: (path) => (path === "/api/queue/summary/dismiss" ? OK(dismissed) : null),
    }),
  });
  await settle();
  assert.match(PAGE, /id="btn-queue-dismiss"[^>]*>Já vi, pode fechar</);
  await h.el("btn-queue-dismiss").emit("click");
  await settle();
  assert.ok(h.queueCalls.some((c) => c.path === "/api/queue/summary/dismiss" && c.method === "POST"));
  assert.equal(hidden(h, "queue-summary"), true);
});

test("duration is written in words", async () => {
  const cases = [
    [5400, /1 hora e 30 minutos/],
    [7200, /2 horas/],
    [600, /10 minutos/],
    [60, /1 minuto/],
    [20, /menos de 1 minuto/],
  ];
  for (const [secs, re] of cases) {
    const h = harness({ queue: queueOf(withSummary({ duracao_segundos: secs })) });
    await settle();
    assert.match(h.el("queue-summary-duration").textContent, re);
  }
});

test("closing the program while the queue runs adds the extra warning", async () => {
  const running = qBody({ estado: "rodando", entradas: [qEntry(1, "gravando")] });
  const h = harness({ queue: queueOf(running) });
  await settle();
  await h.el("btn-close-app").emit("click");
  assert.equal(hidden(h, "close-confirm-queue"), false);
  assert.match(
    PAGE,
    /id="close-confirm-queue"[^>]*>A fila de gravação está rodando\. Se fechar agora, ela para e continua da próxima vez\./,
  );
  const calm = harness({ queue: queueOf(qBody()) });
  await settle();
  await calm.el("btn-close-app").emit("click");
  assert.equal(hidden(calm, "close-confirm-queue"), true);
});

test("polling stops when the program is closed from the button", async () => {
  const running = qBody({ estado: "rodando", entradas: [qEntry(1, "gravando")] });
  const h = harness({ queue: queueOf(running) });
  await settle();
  assert.equal(h.pendingTimers(), 1);
  h.misc(async () => OK({}));
  await h.el("btn-close-yes").emit("click");
  await settle();
  assert.equal(h.pendingTimers(), 0);
  const before = h.queueCalls.length;
  await h.tick();
  assert.equal(h.queueCalls.length, before);
});

test("the queue panel is a labelled collapsible with a live region and no forbidden words", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /id="queue-panel"/);
  assert.match(html, /aria-controls="queue-body"/);
  assert.match(html, /id="queue-live"[^>]*aria-live="polite"/);
  assert.match(html, /for="chk-queue-awake"/);
  const panel = html.split('id="queue-panel"')[1].split("</section>")[0];
  const visible = (panel + html.split('id="btn-export-queue"')[1].split("</button>")[0])
    .replace(/<[^>]*>/g, " ");
  for (const re of FORBIDDEN_WORDS) assert.doesNotMatch(visible, re);
  assert.doesNotMatch(visible, /\b(perfil|job|batch|preset)\b/i);
  assert.match(html, /Deixar na fila para gravar depois/);
  const h = harness({ queue: queueOf(withSummary()) });
  await settle();
  const rendered = textsOf(h.el("queue-body")).join(" ") + textsOf(h.el("queue-list")).join(" ");
  assert.doesNotMatch(rendered, /\b(perfil|job|batch|preset|json)\b/i);
});

// ---- F20: pasta movida, espaço das prévias, cópia das decisões ----
const MOVED = {
  disponivel: false,
  texto: "Não encontrei a pasta das fotos deste ensaio. Ela pode ter mudado de lugar.",
};
const checking = (c, t = 2000) => ({ estado: "conferindo", conferidas: c, total: t, texto: "", resultado: null });
const readyResult = (over = {}) => ({
  estado: "pronta",
  conferidas: 2000,
  total: 2000,
  texto: "",
  resultado: {
    encontradas: 1998,
    faltando: 2,
    mudaram_de_lugar: 40,
    alteradas: 1,
    texto: "Encontrei 1.998 de 2.000 fotos nesta pasta.",
    exata: false,
    ...over,
  },
});
const relinkPaths = (h) => h.careCalls.map((c) => c.method + " " + c.path);
function careApiFor(handlers) {
  return async (path, method, body) => {
    const key = method + " " + path.replace("/api/sessions/s", "");
    if (handlers[key]) return handlers[key](body);
    return { status: 404, body: { erro: "sem rota " + key } };
  };
}
async function moved(h, handlers = {}) {
  h.data.origem = MOVED;
  h.care(careApiFor(handlers));
  await goBench(h); // any render path
  await settle();
  await h.step.emit("click");
  await settle();
}
const hasClass = (h, id, cls = "hidden") => h.el(id).classList.contains(cls);

test("F20: the moved-folder notice shows only when the origin is unavailable", async () => {
  const h = harness();
  await settle();
  assert.equal(hasClass(h, "origin-notice"), true);
  h.data.origem = { disponivel: true, texto: null };
  await h.step.emit("click");
  await settle();
  assert.equal(hasClass(h, "origin-notice"), true);
  h.data.origem = MOVED;
  await h.step.emit("click");
  await settle();
  assert.equal(hasClass(h, "origin-notice"), false);
  assert.equal(hasClass(h, "origin-title"), false);
  assert.equal(hasClass(h, "origin-help"), false);
  assert.equal(h.el("origin-text").textContent, MOVED.texto);
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /id="origin-notice"[^>]*role="status"[^>]*aria-live="polite"/);
  assert.match(html, /<h2 id="origin-title"[^>]*>A pasta das fotos mudou de lugar<\/h2>/);
  assert.match(html, /Seus ajustes estão guardados\./);
  assert.match(html, /Pasta onde estão os originais/);
  assert.match(html, /Procurar as fotos nesta pasta/);
});

test("F20: writing and queueing are blocked with a reason while the folder is missing", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  assert.equal(h.el("btn-export-start").disabled, false);
  h.data.origem = MOVED;
  h.care(careApiFor({}));
  await h.step.emit("click");
  await settle();
  await h.goStep4();
  assert.equal(h.el("btn-export-start").disabled, true);
  assert.equal(h.el("btn-export-queue").disabled, true);
  assert.equal(h.el("export-start-hint").textContent, "Primeiro use Localizar pasta, no menu Ensaio.");
  await h.el("btn-export-start").emit("click");
  assert.equal(h.exports.filter((r) => r.method === "POST").length, 0);
});

test("F20: an empty field does not call the server and says so", async () => {
  const h = harness();
  await ready(h);
  await moved(h);
  h.el("relink-input").value = "   ";
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(h.careCalls.filter((c) => c.method === "POST").length, 0);
  assert.match(h.el("relink-error").textContent, /pasta/i);
});

test("F20: searching posts the folder, shows progress with thousands dots and stops at ready", async () => {
  const h = harness();
  await ready(h);
  let polls = 0;
  await moved(h, {
    "POST /relink": () => ({ status: 202, body: checking(0) }),
    "GET /relink": () => {
      polls += 1;
      return { status: 200, body: polls === 1 ? checking(350) : readyResult() };
    },
  });
  h.el("relink-input").value = " /Volumes/HD/ensaio ";
  await h.el("btn-relink-search").emit("click");
  await settle();
  const post = h.careCalls.find((c) => c.method === "POST");
  assert.equal(post.path, "/api/sessions/s/relink");
  assert.deepEqual(post.body, { pasta: "/Volumes/HD/ensaio" });
  assert.equal(hasClass(h, "relink-progress"), false);
  assert.equal(h.el("relink-progress-text").textContent, "Conferindo as fotos… 0 de 2.000");
  assert.equal(h.pendingTimers(), 1);
  await h.tick();
  assert.equal(h.el("relink-progress-text").textContent, "Conferindo as fotos… 350 de 2.000");
  assert.equal(h.el("relink-bar").getAttribute("aria-valuenow"), "18");
  await h.tick();
  assert.equal(hasClass(h, "relink-progress"), true);
  assert.equal(hasClass(h, "relink-result"), false);
  assert.equal(h.pendingTimers(), 0);
});

test("F20: a late answer from an older poll never overwrites a newer one", async () => {
  const h = harness();
  await ready(h);
  const slow = deferred();
  let n = 0;
  await moved(h, {
    "POST /relink": () => ({ status: 202, body: checking(0) }),
    "GET /relink": () => {
      n += 1;
      if (n === 1) return slow.promise;
      return { status: 200, body: checking(900) };
    },
  });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  await h.tick(); // poll 1 hangs
  await h.el("btn-relink-stop").emit("click"); // invalidates it
  await settle();
  slow.resolve({ status: 200, body: checking(100) });
  await settle();
  assert.notEqual(h.el("relink-progress-text").textContent, "Conferindo as fotos… 100 de 2.000");
});

test("F20: the result lists the four counts and warns when it is not exact", async () => {
  const h = harness();
  await ready(h);
  await moved(h, {
    "POST /relink": () => ({ status: 202, body: readyResult() }),
  });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(hasClass(h, "relink-result"), false);
  const lines = h.el("relink-result-lines").children.map((c) => c.textContent);
  assert.deepEqual(lines, [
    "1.998 encontradas",
    "2 não estão nesta pasta",
    "40 mudaram de subpasta",
    "1 com o mesmo nome e conteúdo diferente, não usada",
  ]);
  assert.equal(h.el("relink-result-text").textContent, "Encontrei 1.998 de 2.000 fotos nesta pasta.");
  assert.equal(hasClass(h, "relink-careful"), false);
  assert.match(
    fs.readFileSync("fotolote/static/index.html", "utf8"),
    /id="relink-careful"[^>]*>As fotos que não foram encontradas continuam no ensaio, mas não poderão ser gravadas até aparecerem\.</,
  );
  assert.equal(h.el("btn-relink-apply").disabled, false);
  // exact result: no care sentence, no empty lines
  h.care(
    careApiFor({
      "POST /relink": () => ({
        status: 202,
        body: readyResult({ faltando: 0, mudaram_de_lugar: 0, alteradas: 0, exata: true }),
      }),
    }),
  );
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(hasClass(h, "relink-careful"), true);
  assert.deepEqual(h.el("relink-result-lines").children.map((c) => c.textContent), ["1.998 encontradas"]);
});

test("F20: using this folder is disabled with zero photos found", async () => {
  const h = harness();
  await ready(h);
  await moved(h, {
    "POST /relink": () => ({
      status: 202,
      body: readyResult({ encontradas: 0, faltando: 2000, mudaram_de_lugar: 0, alteradas: 0 }),
    }),
  });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(h.el("btn-relink-apply").disabled, true);
  await h.el("btn-relink-apply").emit("click");
  assert.equal(h.careCalls.filter((c) => c.path.endsWith("/apply")).length, 0);
});

test("F20: applying ingests the returned state and the notice goes away", async () => {
  const h = harness();
  await ready(h);
  await moved(h, {
    "POST /relink": () => ({ status: 202, body: readyResult() }),
    "POST /relink/apply": () => ({
      status: 200,
      body: {
        texto: "Pronto. O ensaio agora usa a pasta nova.",
        state: { ...h.data, origem: { disponivel: true, texto: null } },
      },
    }),
  });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  await h.el("btn-relink-apply").emit("click");
  await settle();
  assert.equal(hasClass(h, "origin-notice"), true);
  assert.match(h.el("status-banner").textContent, /O ensaio agora usa a pasta nova/);
  assert.equal(h.pendingTimers(), 0);
});

test("F20: try another folder returns to the field; failed and cancelled show plain text", async () => {
  const h = harness();
  await ready(h);
  await moved(h, { "POST /relink": () => ({ status: 202, body: readyResult() }) });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  await h.el("btn-relink-retry").emit("click");
  assert.equal(hasClass(h, "relink-result"), true);
  assert.equal(hasClass(h, "relink-form"), false);
  assert.ok(h.focusLog.includes("relink-input"));
  h.care(
    careApiFor({
      "POST /relink": () => ({
        status: 202,
        body: { estado: "falhou", conferidas: 3, total: 2000, texto: "A conferência não terminou.", resultado: null },
      }),
    }),
  );
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(h.el("relink-note").textContent, "A conferência não terminou.");
  assert.equal(hasClass(h, "relink-form"), false);
  assert.equal(hasClass(h, "relink-result"), true);
});

test("F20: Stop calls cancel and shows the form again", async () => {
  const h = harness();
  await ready(h);
  await moved(h, {
    "POST /relink": () => ({ status: 202, body: checking(10) }),
    "POST /relink/cancel": () => ({
      status: 200,
      body: { estado: "cancelada", conferidas: 10, total: 2000, texto: "Conferência interrompida.", resultado: null },
    }),
  });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  await h.el("btn-relink-stop").emit("click");
  await settle();
  assert.ok(relinkPaths(h).includes("POST /api/sessions/s/relink/cancel"));
  assert.equal(hasClass(h, "relink-progress"), true);
  assert.equal(h.el("relink-note").textContent, "Conferência interrompida.");
  assert.equal(h.pendingTimers(), 0);
});

test("F20: a 400 from the server is shown next to the field", async () => {
  const h = harness();
  await ready(h);
  await moved(h, {
    "POST /relink": () => ({ status: 400, body: { erro: "Essa pasta não existe." } }),
  });
  h.el("relink-input").value = "/nada";
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(h.el("relink-error").textContent, "Essa pasta não existe.");
  assert.equal(hasClass(h, "relink-progress"), true);
});

test("F20: changing session during the check stops polling", async () => {
  const h = harness();
  await ready(h);
  await moved(h, { "POST /relink": () => ({ status: 202, body: checking(5) }) });
  h.el("relink-input").value = "/x";
  await h.el("btn-relink-search").emit("click");
  await settle();
  assert.equal(h.pendingTimers(), 1);
  h.data.session_id = "outra";
  h.data.origem = { disponivel: true, texto: null };
  await h.step.emit("click");
  await settle();
  await goBench(h);
  // force a session switch through the folder form (creates session s2)
  h.el("folder-input").value = "/fotos";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.equal(h.pendingTimers(), 0);
  assert.equal(hasClass(h, "relink-progress"), true);
});

test("F20: new screen text avoids technical vocabulary", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const js = readStatic("app.js");
  const section = (html.split('id="origin-notice"')[1] || "").split("<!-- PASSO 2")[0];
  assert.ok(section.length > 100);
  const strings = (js.split("RELINK-UI-BEGIN")[1] || "").split("RELINK-UI-END")[0];
  assert.ok(strings.length > 500);
  const visible = section.replace(/<[^>]+>/g, " ") +
    (strings.match(/["'`]([^"'`\n]{3,})["'`]/g) || []).filter((x) => !/^["'`]\/api|^["'`][a-z-]+["'`]$/.test(x)).join(" ");
  for (const word of [/adobe\s*rgb/i, /\bsrgb\b/i, /\bperfil\b/i, /\bjob\b/i, /\bbatch\b/i, /\bpreset\b/i, /\bjson\b/i, /\bhash\b/i, /\bcache\b/i, /manifesto/i, /\bapi\b/i])
    assert.doesNotMatch(visible, word);
});

/* F07: os cenários do painel antigo (sugestões, giro à mão, grupo) saíram com o fluxo; ver F26 no fim do arquivo. */

/* ---- F21: ajuste de cada foto pela referencia ---- */
const adaptPreview = (extra = {}) => ({
  status: 200,
  body: {
    group_id: "g", total_in_group: 2, will_update: 2, preserved_exceptions: 0,
    modo: "adaptar", medida: "rosto", no_limite: 0,
    texto: "Cada uma das 2 fotos será ajustada para ficar com a luz da foto de referência.",
    ...extra,
  },
});
async function f21(h, onGroup) {
  const seen = [];
  h.group(async (kind, body) => {
    seen.push({ kind, body });
    if (onGroup) {
      const out = await onGroup(kind, body, seen);
      if (out) return out;
    }
    return kind === "apply"
      ? { status: 200, body: { ...h.data, modo: body.modo, ajustadas: 2, no_limite: 0,
          texto: "2 fotos ajustadas pela referência.", state: h.data } }
      : adaptPreview();
  });
  await settle();
  await goBench(h);
  await settle();
  return seen;
}
const modalText = (h) => h.el("modal-reach-text").textContent;

test("F21: the adapt choice is marked by default and the copy choice explains itself", async () => {
  const h = harness();
  await settle();
  assert.equal(h.el("apply-mode-adaptar").checked, true);
  assert.equal(h.el("apply-mode-copiar").checked, false);
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /<legend[^>]*>\s*Ao aplicar ao grupo\s*<\/legend>/);
  assert.match(html, /Ajustar cada foto pela referência/);
  assert.match(html, /Copiar os mesmos valores/);
  assert.match(html, /id="apply-mode-adaptar"[^>]*checked/);
  assert.match(html, /id="apply-mode-adaptar"[^>]*aria-describedby="apply-mode-adaptar-help"/);
  assert.match(html, /id="apply-mode-copiar"[^>]*aria-describedby="apply-mode-copiar-help"/);
  assert.match(html, /id="apply-mode-adaptar-help"[^>]*>[^<]*mesma luz/);
  assert.match(html, /id="apply-mode-copiar-help"[^>]*>[^<]*exatamente os mesmos números/);
});

test("F21: apply to group sends adapt mode, the reference photo and the controls", async () => {
  const h = harness();
  const seen = await f21(h);
  h.el("ctrl-exposure").value = "0.5";
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(seen.length, 1);
  assert.equal(seen[0].kind, "preview-apply");
  assert.equal(seen[0].body.modo, "adaptar");
  assert.equal(seen[0].body.reference_source_id, "p1");
  assert.equal(seen[0].body.controls.exposure_ev, 0.5);
  assert.equal(h.el("modal-title").textContent, "Ajustar o grupo pela referência");
  assert.equal(hasClass(h, "group-modal"), false);
});

test("F21: copy mode sends copy and keeps the old dialog text", async () => {
  const h = harness();
  const seen = await f21(h, async (kind) =>
    kind === "preview-apply"
      ? { status: 200, body: { will_update: 2, total_in_group: 2, preserved_exceptions: 0 } }
      : null);
  h.el("apply-mode-copiar").checked = true;
  await h.el("apply-mode-copiar").emit("change");
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(seen[0].body.modo, "copiar");
  assert.equal(seen[0].body.reference_source_id, "p1");
  assert.equal(h.el("modal-title").textContent, "Confirmar aplicação no grupo");
  assert.match(modalText(h), /Estes ajustes serão aplicados em 2 das 2 fotos/);
});

test("F21: the adapt dialog shows the server text and fixed sentences by measure", async () => {
  for (const [medida, centro] of [["rosto", false], ["centro", true], ["mista", true]]) {
    const h = harness();
    await f21(h, async (kind) => (kind === "preview-apply" ? adaptPreview({ medida }) : null));
    await h.el("btn-apply-group").emit("click");
    await settle();
    const t = modalText(h);
    assert.match(t, /será ajustada para ficar com a luz da foto de referência/);
    assert.match(t, /Os ajustes vêm da foto p1\./);
    assert.equal(/O programa mede a luz pelo centro da foto/.test(t), centro, medida);
    if (centro) assert.match(t, /Confira as fotos em que o assunto está no canto\./);
    assert.doesNotMatch(t, /preservadas/);
  }
});

test("F21: preserved individual adjustments are mentioned in the adapt dialog", async () => {
  const h = harness();
  await f21(h, async (kind) =>
    kind === "preview-apply" ? adaptPreview({ preserved_exceptions: 2 }) : null);
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.match(modalText(h), /2 fotos que você ajustou à mão ficam como estão\./);
});

test("F21: confirming sends the same body captured at click, even if controls move later", async () => {
  const h = harness();
  const seen = await f21(h);
  h.el("ctrl-exposure").value = "0.5";
  await h.el("btn-apply-group").emit("click");
  await settle();
  h.el("ctrl-exposure").value = "-1";
  h.el("apply-mode-copiar").checked = true;
  await h.el("apply-mode-copiar").emit("change");
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  const apply = seen.find((x) => x.kind === "apply");
  assert.ok(apply);
  assert.deepEqual(apply.body, seen[0].body);
  assert.equal(apply.body.controls.exposure_ev, 0.5);
  assert.equal(apply.body.modo, "adaptar");
});

test("F21: cancelling never calls apply", async () => {
  const h = harness();
  const seen = await f21(h);
  await h.el("btn-apply-group").emit("click");
  await settle();
  await h.el("btn-modal-cancel").emit("click");
  await settle();
  assert.equal(seen.filter((x) => x.kind === "apply").length, 0);
  assert.equal(hasClass(h, "group-modal"), true);
});

test("F21: while the preview calculates the button reads Calculando and ignores a second click", async () => {
  const h = harness();
  const gate = deferred();
  const seen = await f21(h, async (kind) => {
    if (kind === "preview-apply") {
      await gate.promise;
      return adaptPreview();
    }
    return null;
  });
  const first = h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(h.el("btn-apply-group").disabled, true);
  assert.equal(h.el("btn-apply-group").textContent, "Calculando…");
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(seen.length, 1);
  gate.resolve();
  await first;
  await settle();
  assert.equal(h.el("btn-apply-group").disabled, false);
  assert.equal(h.el("btn-apply-group").textContent.trim(), "Aplicar a este grupo");
  assert.equal(seen.length, 1);
});

test("F21: after applying, the state is ingested and the server text is shown", async () => {
  const h = harness();
  await f21(h, async (kind) => {
    if (kind !== "apply") return null;
    const next = { ...h.data, photos: h.data.photos.map((p) => ({ ...p, filename: "novo-" + p.id })) };
    return { status: 200, body: { modo: "adaptar", ajustadas: 2, no_limite: 0,
      texto: "2 fotos ajustadas pela referência.", state: next } };
  });
  await h.el("btn-apply-group").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.el("status-banner").textContent, "2 fotos ajustadas pela referência.");
  assert.equal(h.el("btn-apply-group").disabled, false);
  assert.doesNotMatch(PAGE, /id="apply-limit-link"/);
});


test("F21: an adapted photo shows its line, with and without the limit warning, and it vanishes without adaptation", async () => {
  const h = harness();
  h.data.photos[0].adaptacao = { modo: "adaptar", medida: "rosto", no_limite: false, exposicao: 0.45 };
  await settle();
  await goBench(h);
  await settle();
  const line = h.el("adapt-line");
  assert.equal(line.classList.contains("hidden"), false);
  assert.equal(line.textContent, "Esta foto foi ajustada pela referência (exposição +0,45).");
  h.data.photos[0].adaptacao = { modo: "adaptar", medida: "centro", no_limite: true, exposicao: -1.5 };
  await h.key("ArrowRight");
  assert.deepEqual(stripCurrent(h), ["p2"]);
  await h.key("ArrowLeft");
  await settle();
  assert.equal(
    h.el("adapt-line").textContent,
    "Esta foto foi ajustada pela referência (exposição -1,50).",
  );
  h.data.photos[0].adaptacao = null;
  await stripGo(h, "p2");
  await stripGo(h, "p1");
  await settle();
  assert.equal(h.el("adapt-line").classList.contains("hidden"), true);
  assert.equal(h.el("adapt-line").textContent, "");
});


test("F21: opening another session brings the choice back to adapt", async () => {
  const h = harness();
  const seen = await f21(h);
  h.el("apply-mode-copiar").checked = true;
  await h.el("apply-mode-copiar").emit("change");
  h.el("folder-input").value = "/fotos";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.equal(h.el("apply-mode-adaptar").checked, true);
  assert.equal(h.el("apply-mode-copiar").checked, false);
  await goBench(h);
  await settle();
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(seen[0].body.modo, "adaptar");
});

test("F21: only this photo and presets never send the mode", async () => {
  const h = harness();
  await f21(h);
  await h.el("btn-apply-single").emit("click");
  await settle();
  const single = h.bodies.filter((b) => /\/controls$/.test(b.path));
  assert.equal(single.length, 1);
  assert.equal("modo" in single[0].body, false);
  assert.equal("reference_source_id" in single[0].body, false);
  const src = readStatic("app.js");
  const presetPart = src.split("PRESETS-SIMPLE-BEGIN")[1].split("PRESETS-SIMPLE-END")[0];
  assert.doesNotMatch(presetPart, /modo\s*:/);
});

test("F21: a 400 shows the plain text and releases the button", async () => {
  const h = harness();
  await f21(h, async () => ({ status: 400, body: { erro: "A foto de referência não é válida." } }));
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.match(h.el("status-banner").textContent, /referência não é válida/);
  assert.equal(h.el("btn-apply-group").disabled, false);
  assert.equal(hasClass(h, "group-modal"), true);
});

test("F21: the new visible texts avoid technical words", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const block = html.split("id=\"apply-mode\"")[1].split("</fieldset>")[0];
  const visible = block.replace(/<[^>]+>/g, " ");
  assert.doesNotMatch(visible, /adobe rgb|srgb|perfil|\bjob\b|batch|preset|json|hash|cache|\bEV\b|algoritmo/i);
  const src = readStatic("app.js");
  const part = src.split("F21-UI-BEGIN")[1].split("F21-UI-END")[0];
  const strings = (part.match(/"[^"\n]{12,}"/g) || []).join(" ");
  assert.doesNotMatch(strings, /adobe rgb|srgb|perfil|\bjob\b|batch|preset|json|hash|cache|\bEV\b|algoritmo/i);
});

/* ---------- F11: fotos parecidas (filtro Parecidas, cartoes e comparacao) ---------- */
function stackPhotos(h) {
  h.data.photos = [1, 2, 3, 4].map((n) => ({
    id: `p${n}`,
    filename: `IMG_000${n}.jpg`,
    readable: true,
    group_id: "g",
    controls: {},
    alerts: n <= 2 ? ["alert"] : [],
    in_sample: n === 3,
    recipe_revision_id: n,
    left_out: n === 3,
    pilha: n <= 3 ? { id: "k1", escolhida: n === 1, tamanho: 3 } : null,
  }));
  h.data.groups[0].member_ids = ["p1", "p2", "p3", "p4"];
}
const sPhoto = (id, o = {}) => ({
  id,
  nitidez: 70,
  exposicao: "boa",
  olhos: "indisponivel",
  sugerida: false,
  escolhida: false,
  motivo: "",
  ...o,
});
const stackBody = (over = {}) => ({
  estado: "pronta",
  feitas: 0,
  total: 0,
  criterios: { nitidez: true, exposicao: true, olhos: false, olhos_disponivel: false },
  texto: "Encontrei 1 grupo de fotos parecidas (3 fotos).",
  pilhas: [
    {
      id: "k1",
      group_id: "g",
      manter_todas: false,
      fotos: [
        sPhoto("p1", { nitidez: 92, sugerida: true, escolhida: true, motivo: "A mais nítida da sequência." }),
        sPhoto("p2", { nitidez: 60, exposicao: "clara" }),
        sPhoto("p3", { nitidez: 30, exposicao: "escura" }),
      ],
    },
  ],
  ...over,
});
async function openStacks(h, body = stackBody(), handler) {
  stackPhotos(h);
  await settle(); /* F49: the question asked when the session opens is not the filter's */
  h.stacks(handler || (async () => ({ status: 200, body })));
  await h.step.emit("click");
  await settle();
  await h.filter("stacks").emit("click");
  await settle();
}
const photoLi = (h, id) => walk(h.el("stacks-list")).find((n) => n.attrs && n.attrs["data-photo"] === id);
const liTexts = (li) => textsOf(li).join(" | ");
const listNames = (h) =>
  stripIds(h).map((id) => h.data.photos.find((p) => p.id === id).filename);
const poll = (h) => h.stacksCalls.filter((c) => c.method === "GET" && c.path === "/stacks");

test("F11: nothing searched yet shows the plain text and the button builds with the ticked options", async () => {
  const h = harness();
  const none = stackBody({ estado: "nenhuma", pilhas: [], texto: "" });
  await openStacks(h, none, async (path, method) =>
    method === "POST"
      ? { status: 202, body: stackBody({ estado: "calculando", feitas: 0, total: 40, pilhas: [] }) }
      : { status: 200, body: none },
  );
  assert.match(h.el("stacks-empty-text").textContent, /A procura de fotos parecidas ainda não foi feita neste ensaio\./);
  assert.equal(hasClass(h, "stacks-empty"), false);
  assert.equal(poll(h).length, 1);
  await h.el("btn-stacks-build").emit("click");
  await settle();
  const post = h.stacksCalls.find((c) => c.method === "POST");
  assert.equal(post.path, "/stacks/build");
  assert.deepEqual(post.body, { criterios: { nitidez: true, exposicao: true, olhos: false } });
  assert.match(h.el("stacks-progress-text").textContent, /Procurando fotos parecidas/);
});

test("F11: while searching it polls with thousands separator and stops on leaving step 3", async () => {
  const h = harness();
  let n = 0;
  await openStacks(h, null, async () => ({
    status: 200,
    body: stackBody({ estado: "calculando", feitas: 350 + 100 * n++, total: 2000, pilhas: [] }),
  }));
  assert.equal(h.el("stacks-progress-text").textContent, "Procurando fotos parecidas… 350 de 2.000");
  assert.equal(h.el("stacks-progress-fill").style.width, "18%");
  assert.equal(h.el("stacks-progress-bar").attrs["aria-valuenow"], "18");
  assert.equal(h.el("stacks-status").attrs["aria-live"], undefined);
  assert.equal(hasClass(h, "stacks-progress"), false);
  assert.equal(h.pendingTimers(), 1);
  await h.tick();
  assert.equal(poll(h).length, 2);
  assert.equal(h.el("stacks-progress-text").textContent, "Procurando fotos parecidas… 450 de 2.000");
  assert.equal(h.pendingTimers(), 1);
  h.step.attrs["data-step"] = "2";
  await h.step.emit("click");
  await settle();
  assert.equal(h.pendingTimers(), 0);
  await h.tick();
  assert.equal(poll(h).length, 2);
});

test("F11: it also stops polling when switching ensaio and when the program closes", async () => {
  const h = harness();
  await openStacks(h, null, async () => ({
    status: 200,
    body: stackBody({ estado: "calculando", feitas: 1, total: 10, pilhas: [] }),
  }));
  assert.equal(h.pendingTimers(), 1);
  /* F49: the new session asks once about its own search, here already over */
  h.stacks(async () => ({ status: 200, body: stackBody() }));
  h.el("folder-input").value = "/fotos";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  assert.equal(h.pendingTimers(), 0);
  const before = poll(h).length;
  await h.tick();
  assert.equal(poll(h).length, before);

  const h2 = harness();
  await openStacks(h2, null, async () => ({
    status: 200,
    body: stackBody({ estado: "calculando", feitas: 1, total: 10, pilhas: [] }),
  }));
  assert.equal(h2.pendingTimers(), 1);
  await h2.el("btn-close-yes").emit("click");
  await settle();
  assert.equal(h2.pendingTimers(), 0);
});

test("F11: a late answer never overwrites a newer one", async () => {
  const h = harness();
  const waiting = [];
  await openStacks(h, null, (path, method) => {
    const d = deferred();
    waiting.push(d);
    return d.promise;
  });
  await h.filter("all").emit("click");
  await h.filter("stacks").emit("click");
  await settle();
  assert.equal(waiting.length, 2);
  waiting[1].resolve({ status: 200, body: stackBody() });
  await settle();
  assert.equal(h.el("stacks-text").textContent, "Encontrei 1 grupo de fotos parecidas (3 fotos).");
  waiting[0].resolve({
    status: 200,
    body: stackBody({ estado: "calculando", feitas: 1, total: 9, texto: "velha", pilhas: [] }),
  });
  await settle();
  assert.equal(h.el("stacks-text").textContent, "Encontrei 1 grupo de fotos parecidas (3 fotos).");
  assert.equal(h.pendingTimers(), 0);
  assert.equal(hasClass(h, "stacks-progress"), true);
});

test("F11: a failed search says so and offers to search again", async () => {
  const h = harness();
  await openStacks(h, stackBody({ estado: "falhou", pilhas: [], texto: "Não consegui terminar a procura." }));
  assert.match(h.el("stacks-text").textContent, /Não consegui terminar a procura\./);
  assert.equal(hasClass(h, "stacks-empty"), false);
  assert.equal(h.el("btn-stacks-build").disabled, false);
});

test("F11: the ready list shows every photo of each group with seals, words and decision", async () => {
  const h = harness();
  await openStacks(h);
  assert.equal(h.el("stacks-text").textContent, "Encontrei 1 grupo de fotos parecidas (3 fotos).");
  const cards = h.el("stacks-list").children;
  assert.equal(cards.length, 1);
  assert.equal(cards[0].attrs["data-stack"], "k1");
  assert.equal(cards[0].tagName, "LI");
  const one = liTexts(photoLi(h, "p1"));
  assert.match(one, /IMG_0001\.jpg/);
  assert.match(one, /Sugerida/);
  assert.match(one, /Escolhida/);
  assert.match(one, /A mais nítida da sequência\./);
  assert.match(one, /mais nítida/);
  assert.match(one, /luz boa/);
  assert.match(one, /Será gravada/);
  assert.doesNotMatch(one, /olhos/i);
  const two = liTexts(photoLi(h, "p2"));
  assert.match(two, /\bnítida/);
  assert.doesNotMatch(two, /mais nítida|menos nítida/);
  assert.match(two, /clara demais/);
  assert.match(two, /Será gravada/);
  assert.doesNotMatch(two, /Sugerida|Escolhida/);
  const three = liTexts(photoLi(h, "p3"));
  assert.match(three, /menos nítida/);
  assert.match(three, /escura demais/);
  assert.match(three, /Fora da gravação/);
  assert.equal(poll(h).length, 1);
});

test("F11: eyes appear only when the eye reading is available", async () => {
  const h = harness();
  const body = stackBody();
  body.pilhas[0].fotos[1].olhos = "fechados";
  body.pilhas[0].fotos[2].olhos = "abertos";
  await openStacks(h, body);
  assert.match(liTexts(photoLi(h, "p2")), /olhos fechados/);
  assert.match(liTexts(photoLi(h, "p3")), /olhos abertos/);
  assert.doesNotMatch(liTexts(photoLi(h, "p1")), /olhos/);
});

test("F11: photo names and reasons go in as text, never as markup", async () => {
  const h = harness();
  const body = stackBody();
  body.pilhas[0].fotos[0].motivo = "<b>x</b>";
  await openStacks(h, body);
  h.data.photos[0].filename = "<img src=x>.jpg";
  assert.match(liTexts(photoLi(h, "p1")), /<b>x<\/b>/);
  const src = readStatic("app.js");
  const part = src.split("STACKS-UI-BEGIN")[1].split("STACKS-UI-END")[0];
  assert.doesNotMatch(part, /innerHTML\s*=\s*[^"'\s]/);
  assert.doesNotMatch(part, /insertAdjacentHTML|outerHTML/);
});

test("F11: the options reflect what the ensaio uses and the eye option is off when unavailable", async () => {
  const h = harness();
  await openStacks(h);
  assert.equal(h.el("stacks-crit-nitidez").checked, true);
  assert.equal(h.el("stacks-crit-exposicao").checked, true);
  assert.equal(h.el("stacks-crit-olhos").checked, false);
  assert.equal(h.el("stacks-crit-olhos").disabled, true);
  assert.equal(h.el("stacks-crit-olhos-note").textContent, "Não disponível nesta instalação.");
  h.el("stacks-crit-nitidez").checked = false;
  await h.el("btn-stacks-rebuild").emit("click");
  await settle();
  const post = h.stacksCalls.find((c) => c.method === "POST");
  assert.equal(post.path, "/stacks/build");
  assert.deepEqual(post.body, { criterios: { nitidez: false, exposicao: true, olhos: false } });
});

test("F11: with the eye reading available the box is usable and is sent", async () => {
  const h = harness();
  const body = stackBody();
  body.criterios = { nitidez: true, exposicao: false, olhos: true, olhos_disponivel: true };
  await openStacks(h, body);
  assert.equal(h.el("stacks-crit-olhos").disabled, false);
  assert.equal(h.el("stacks-crit-olhos").checked, true);
  assert.equal(h.el("stacks-crit-exposicao").checked, false);
  assert.equal(h.el("stacks-crit-olhos-note").textContent, "");
  await h.el("btn-stacks-rebuild").emit("click");
  await settle();
  assert.deepEqual(h.stacksCalls.find((c) => c.method === "POST").body, {
    criterios: { nitidez: true, exposicao: false, olhos: true },
  });
});

test("F11: Escolher esta calls the route with the right photo and moves only the seal", async () => {
  const h = harness();
  h.data.summary = { can_undo: false };
  const state = stackBody();
  await openStacks(h, state, async (path, method, body) => {
    if (method === "POST" && path === "/stacks/k1/choose") {
      const next = stackBody();
      next.pilhas[0].fotos.forEach((f) => (f.escolhida = f.id === body.source_id));
      return { status: 200, body: next };
    }
    return { status: 200, body: state };
  });
  assert.equal(h.el("btn-undo").disabled, true);
  h.data.summary.can_undo = true;
  const choose = buttonsOf(photoLi(h, "p2")).find((b) => b.textContent === "Escolher esta");
  assert.ok(choose);
  assert.equal(buttonsOf(photoLi(h, "p1")).some((b) => b.textContent === "Escolher esta"), false);
  await choose.emit("click");
  await settle();
  const post = h.stacksCalls.find((c) => c.path === "/stacks/k1/choose");
  assert.deepEqual(post.body, { source_id: "p2" });
  assert.match(liTexts(photoLi(h, "p2")), /Escolhida/);
  assert.doesNotMatch(liTexts(photoLi(h, "p1")), /Escolhida/);
  assert.match(liTexts(photoLi(h, "p1")), /Sugerida/);
  assert.equal(buttonsOf(photoLi(h, "p1")).some((b) => b.textContent === "Escolher esta"), true);
  assert.equal(h.approvals.length, 0);
  assert.equal(h.el("btn-undo").disabled, false);
  assert.match(h.el("stacks-status").textContent, /IMG_0002\.jpg/);
  assert.equal(h.el("stacks-status").attrs["aria-live"], undefined);
});

test("F11: Manter todas and Voltar a escolher uma", async () => {
  const h = harness();
  await openStacks(h, stackBody(), async (path, method, body) => {
    if (method === "POST" && path === "/stacks/k1/keep-all") {
      const next = stackBody();
      next.pilhas[0].manter_todas = body.manter;
      if (body.manter) next.pilhas[0].fotos.forEach((f) => (f.escolhida = false));
      return { status: 200, body: next };
    }
    return { status: 200, body: stackBody() };
  });
  const card = h.el("stacks-list").children[0];
  const keep = findButton(card, "Manter todas");
  assert.ok(keep);
  await keep.emit("click");
  await settle();
  assert.deepEqual(h.stacksCalls.find((c) => c.path === "/stacks/k1/keep-all").body, { manter: true });
  assert.doesNotMatch(liTexts(photoLi(h, "p1")), /Escolhida/);
  const back = findButton(h.el("stacks-list").children[0], "Voltar a escolher uma");
  assert.ok(back);
  assert.equal(findButton(h.el("stacks-list").children[0], "Manter todas"), undefined);
  await back.emit("click");
  await settle();
  const sent = h.stacksCalls.filter((c) => c.path === "/stacks/k1/keep-all").map((c) => c.body);
  assert.deepEqual(sent, [{ manter: true }, { manter: false }]);
  assert.match(liTexts(photoLi(h, "p1")), /Escolhida/);
});

test("F11: a refused action shows plain text and keeps the list", async () => {
  const h = harness();
  await openStacks(h, stackBody(), async (path, method) =>
    method === "POST"
      ? { status: 400, body: { erro: "Essa foto não faz parte deste grupo." } }
      : { status: 200, body: stackBody() },
  );
  await buttonsOf(photoLi(h, "p2")).find((b) => b.textContent === "Escolher esta").emit("click");
  await settle();
  assert.match(h.el("stacks-status").textContent, /Essa foto não faz parte deste grupo\./);
  assert.equal(h.el("stacks-list").children.length, 1);
  await h.el("btn-stacks-rebuild").emit("click");
  await settle();
  assert.match(h.el("stacks-status").textContent, /Essa foto não faz parte deste grupo\./);
});

test("F11: thumbnails load only when the card appears", async () => {
  const h = harness({ io: true });
  await openStacks(h);
  const seen = () => h.calls.filter((c) => /\/preview\/p[23]\?/.test(c));
  assert.equal(seen().length, 0);
  const card = h.el("stacks-list").children[0];
  await h.io.show(card);
  assert.equal(seen().length, 2);
  assert.ok(h.calls.some((c) => /\/preview\/p2\?variant=after&rev=2/.test(c)));
  const img = walk(photoLi(h, "p2")).find((n) => n.tagName === "IMG");
  assert.match(img.src, /^blob:/);
  assert.equal(img.attrs.alt, "Miniatura de IMG_0002.jpg");
});

async function openCompare(h) {
  await openStacks(h);
  await findButton(h.el("stacks-list").children[0], "Comparar").emit("click");
  await settle();
  h.el("stacks-cmp-left-pane").clientWidth = 400;
  h.el("stacks-cmp-left-pane").clientHeight = 300;
  h.el("stacks-cmp-right-pane").clientWidth = 200;
  h.el("stacks-cmp-right-pane").clientHeight = 150;
}

test("F11: compare opens with the chosen photo and the next one side by side", async () => {
  const h = harness();
  await openCompare(h);
  assert.equal(hasClass(h, "stacks-compare"), false);
  assert.equal(hasClass(h, "stacks-list-area"), true);
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0001.jpg");
  assert.equal(h.el("stacks-cmp-right-name").textContent, "IMG_0002.jpg");
  assert.ok(h.calls.some((c) => /\/preview\/p1\?variant=after&rev=1/.test(c)));
  assert.ok(h.calls.some((c) => /\/preview\/p2\?variant=after&rev=2/.test(c)));
  assert.match(h.el("stacks-cmp-left-img").src, /^blob:/);
  assert.match(h.el("stacks-cmp-right-img").src, /^blob:/);
  assert.match(h.el("stacks-cmp-left-seals").textContent || textsOf(h.el("stacks-cmp-left-seals")).join(" "), /Escolhida/);
  assert.equal(h.el("stacks-cmp-left-choose").disabled, true);
  assert.equal(h.el("stacks-cmp-right-choose").disabled, false);
  assert.match(h.el("stacks-cmp-right-state").textContent, /Será gravada/);
  await h.el("stacks-cmp-right-next").emit("click");
  await settle();
  assert.equal(h.el("stacks-cmp-right-name").textContent, "IMG_0003.jpg");
  await h.el("stacks-cmp-left-next").emit("click");
  await settle();
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0002.jpg");
  await h.el("stacks-cmp-left-prev").emit("click");
  await settle();
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0001.jpg");
  await h.el("stacks-cmp-right-prev").emit("click");
  await settle();
  assert.equal(h.el("stacks-cmp-right-name").textContent, "IMG_0002.jpg");
});

test("F11: one zoom control and a drag on either side move both by the same fraction", async () => {
  const h = harness();
  await openCompare(h);
  assert.equal(h.el("stacks-zoom-label").textContent, "100%");
  await h.el("stacks-zoom-in").emit("click");
  await h.el("stacks-zoom-in").emit("click");
  assert.equal(h.el("stacks-zoom-label").textContent, "200%");
  const left = h.el("stacks-cmp-left-pane");
  await left.emit("pointerdown", { clientX: 100, clientY: 100, pointerId: 1 });
  await left.emit("pointermove", { clientX: 140, clientY: 130, pointerId: 1 });
  await left.emit("pointerup", { pointerId: 1 });
  assert.match(h.el("stacks-cmp-left-img").style.transform, /translate\(40px, 30px\) scale\(2\.00\)/);
  assert.match(h.el("stacks-cmp-right-img").style.transform, /translate\(20px, 15px\) scale\(2\.00\)/);
  const right = h.el("stacks-cmp-right-pane");
  await right.emit("pointerdown", { clientX: 50, clientY: 50, pointerId: 2 });
  await right.emit("pointermove", { clientX: 40, clientY: 50, pointerId: 2 });
  await right.emit("pointerup", { pointerId: 2 });
  assert.match(h.el("stacks-cmp-left-img").style.transform, /translate\(20px, 30px\) scale\(2\.00\)/);
  await h.el("stacks-zoom-fit").emit("click");
  assert.equal(h.el("stacks-zoom-label").textContent, "100%");
  assert.match(h.el("stacks-cmp-left-img").style.transform, /translate\(0px, 0px\) scale\(1\.00\)/);
  for (let i = 0; i < 9; i++) await h.el("stacks-zoom-in").emit("click");
  assert.equal(h.el("stacks-zoom-label").textContent, "400%");
  for (let i = 0; i < 9; i++) await h.el("stacks-zoom-out").emit("click");
  assert.equal(h.el("stacks-zoom-label").textContent, "100%");
});

test("F11: syncPan keeps the same fraction, respects the limits and zeroes at 100%", () => {
  const h = harness();
  const raw = h.win.FotoloteStacks.syncPan;
  const syncPan = (...a) => ({ ...raw(...a) });
  assert.deepEqual(syncPan({ zoom: 1, panX: 0, panY: 0 }, 0.2, 0.2, 1), { zoom: 1, panX: 0, panY: 0 });
  assert.deepEqual(syncPan({ zoom: 2, panX: 0, panY: 0 }, 0.25, -0.1, 2), { zoom: 2, panX: 0.25, panY: -0.1 });
  assert.deepEqual(syncPan({ zoom: 2, panX: 0.4, panY: -0.4 }, 0.3, -0.3, 2), { zoom: 2, panX: 0.5, panY: -0.5 });
  assert.deepEqual(syncPan({ zoom: 4, panX: 1.5, panY: -1.5 }, 0, 0, 1), { zoom: 1, panX: 0, panY: 0 });
  assert.deepEqual(syncPan({ zoom: 4, panX: 1.5, panY: 0 }, 0, 0, 2), { zoom: 2, panX: 0.5, panY: 0 });
  assert.equal(syncPan({ zoom: 1, panX: 0, panY: 0 }, 0, 0, 9).zoom, 4);
  assert.equal(syncPan({ zoom: 2, panX: 0, panY: 0 }, 0, 0, 0.2).zoom, 1);
  assert.equal(syncPan({ zoom: 2, panX: 0.1, panY: 0 }, 0.1, 0, undefined).panX, 0.2);
  assert.equal(Object.is(syncPan({ zoom: 1, panX: 0, panY: 0 }, -0.3, 0, 1).panX, 0), true);
});

test("F11: the words for sharpness and light come from the 0 to 100 note", () => {
  const h = harness();
  const { sharpnessWords } = h.win.FotoloteStacks;
  assert.equal(sharpnessWords(100), "mais nítida");
  assert.equal(sharpnessWords(85), "mais nítida");
  assert.equal(sharpnessWords(84), "nítida");
  assert.equal(sharpnessWords(50), "nítida");
  assert.equal(sharpnessWords(49), "menos nítida");
  assert.equal(sharpnessWords(null), "");
});

test("F11: X in the comparison leaves out only the active side, with its own revision", async () => {
  const h = harness();
  await openCompare(h);
  const leaves = () => h.bodies.filter((b) => /\/left-out$/.test(b.path));
  await h.key("x");
  assert.equal(leaves().length, 1);
  assert.deepEqual(leaves()[0].body, { fora: true, recipe_revision_id: 1 });
  assert.ok(leaves()[0].path.endsWith("/photos/p1/left-out"));
  await h.key("ArrowLeft"); /* F51: the left side walked on */
  await h.el("stacks-cmp-right-pane").emit("pointerdown", { clientX: 1, clientY: 1 });
  await h.key("x");
  assert.deepEqual(leaves()[1].body, { fora: true, recipe_revision_id: 2 });
  assert.ok(leaves()[1].path.endsWith("/photos/p2/left-out"));
  await h.el("stacks-cmp-left-review").emit("click");
  await settle();
  assert.deepEqual(leaves()[2].body, { fora: true, recipe_revision_id: 1 });
  assert.equal(h.el("stacks-cmp-left-review").textContent, "Não gravar");
  assert.equal(h.approvals.length, 0, "approval is gone from the comparison");
});

test("F11: Choose this inside the comparison picks the photo of that side", async () => {
  const h = harness();
  await openCompare(h);
  await h.el("stacks-cmp-right-choose").emit("click");
  await settle();
  const post = h.stacksCalls.find((c) => c.path === "/stacks/k1/choose");
  assert.deepEqual(post.body, { source_id: "p2" });
  assert.equal(hasClass(h, "stacks-compare"), false);
});

test("F11: keyboard in the comparison: sides, arrows, plus and minus, Escape", async () => {
  const h = harness();
  await openCompare(h);
  const side = (name) => h.el(`stacks-cmp-${name}-pane`).classList.contains("active");
  assert.equal(side("left"), true);
  assert.equal(side("right"), false);
  await h.key("Tab");
  assert.equal(side("left"), false);
  assert.equal(side("right"), true);
  await h.key("ArrowRight");
  assert.equal(h.el("stacks-cmp-right-name").textContent, "IMG_0003.jpg");
  assert.equal(h.el("stacks-cmp-left-name").textContent, "IMG_0001.jpg");
  await h.key("ArrowLeft");
  assert.equal(h.el("stacks-cmp-right-name").textContent, "IMG_0002.jpg");
  await h.key("+");
  assert.equal(h.el("stacks-zoom-label").textContent, "150%");
  await h.key("-");
  assert.equal(h.el("stacks-zoom-label").textContent, "100%");
  await h.key("Tab");
  assert.equal(side("left"), true);
  await h.key("Escape");
  assert.equal(hasClass(h, "stacks-compare"), true);
  assert.equal(hasClass(h, "stacks-list-area"), false);
  assert.equal(h.approvals.length, 0);
});

test("F11: Fechar comparação goes back to the list and the arrows no longer act on the comparison", async () => {
  const h = harness();
  await openCompare(h);
  await h.el("stacks-compare-close").emit("click");
  await settle();
  assert.equal(hasClass(h, "stacks-compare"), true);
  const before = h.calls.length;
  await h.key("ArrowRight");
  await h.key("a");
  assert.equal(h.approvals.length, 0);
  assert.equal(h.calls.slice(before).length, 0);
});

test("F11: outside the Parecidas screen X leaves the open photo out and A does nothing", async () => {
  const h = harness();
  stackPhotos(h);
  h.stacks(async () => ({ status: 200, body: stackBody() }));
  await settle();
  await h.step.emit("click");
  await settle();
  await h.key("x");
  const leaves = h.bodies.filter((b) => /\/left-out$/.test(b.path));
  assert.deepEqual(leaves.map((b) => b.body), [{ fora: true, recipe_revision_id: 1 }]);
  await h.key("a");
  assert.equal(h.approvals.length, 0);
});

test("F11: undo after a choice reloads the groups when the Parecidas filter is open", async () => {
  const h = harness();
  h.data.summary = { can_undo: true };
  await openStacks(h);
  const before = poll(h).length;
  await h.el("btn-undo").emit("click");
  await settle();
  assert.equal(poll(h).length, before + 1);
});

test("F11: the new visible texts avoid technical words", async () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const block = html.split('id="stacks-view"')[1].split("<!-- PASSO 4")[0];
  const visible = block.replace(/<[^>]+>/g, " ");
  const bad = /adobe rgb|srgb|perfil|\bjob\b|batch|preset|json|hash|cache|\bstack\b|cluster|score/i;
  assert.doesNotMatch(visible, bad);
  const src = readStatic("app.js");
  const part = src.split("STACKS-UI-BEGIN")[1].split("STACKS-UI-END")[0];
  const literals = part.match(/"(?:[^"\\\n]|\\.)*"/g) || [];
  const strings = literals.filter((t) => /\s/.test(t) && t.length >= 12).join(" ");
  assert.ok(strings.length > 200);
  assert.doesNotMatch(strings, bad);
  assert.doesNotMatch(html, /data-filter="stacks"[^>]*>[^<]*(stack|cache)/i);
});

test("F11: each side of the comparison shows its words and focus moves the active side", async () => {
  const h = harness();
  await openCompare(h);
  assert.equal(h.el("stacks-cmp-left-info").textContent, "mais nítida · luz boa");
  assert.equal(h.el("stacks-cmp-right-info").textContent, "nítida · clara demais");
  await h.el("stacks-cmp-right").emit("focusin");
  assert.equal(h.el("stacks-cmp-right-pane").classList.contains("active"), true);
  assert.equal(h.el("stacks-cmp-left-pane").classList.contains("active"), false);
  h.mode("fail");
  await h.el("stacks-cmp-right-next").emit("click");
  await settle();
  assert.match(h.el("stacks-cmp-right-info").textContent, /O programa não conseguiu abrir esta foto agora\./);
});

/* ---------- F23: bancada em uma tela e tira de fotos ---------- */
function benchData(h) {
  const mk = (id, group, extra = {}) => ({
    id,
    filename: `${id}.jpg`,
    readable: true,
    group_id: group,
    controls: {},
    alerts: [],
    recipe_revision_id: 1,
    ...extra,
  });
  h.data.photos = [
    mk("p1", "g", { is_reference: true, alerts: ["Rosto escuro"] }),
    mk("p2", "g", { controls: { exposure_ev: 0.5 }, recipe_revision_id: 2 }),
    mk("p3", "g", { in_sample: true }),
    mk("p4", "g2", { is_reference: true }),
    mk("p5", "g2", { alerts: ["Luz estourada"] }),
  ];
  const grp = (id, members) => ({
    id,
    member_ids: members,
    reference_source_id: members[0],
    exception_ids: [],
    camera_label: "camera",
    alerted_count: 1,
  });
  h.data.groups = [grp("g", ["p1", "p2", "p3"]), grp("g2", ["p4", "p5"])];
}
async function bench(step = 2, opts = {}, prepare = benchData) {
  const h = harness(opts);
  prepare(h);
  await settle();
  if (step === 2) await goBench(h);
  else await h.step.emit("click");
  await settle();
  return h;
}
const marksOf = (thumb) =>
  nodes(thumb)
    .filter((n) => /\bfilm-mark\b/.test(n.className || ""))
    .map((n) => n.className.replace(/\bfilm-mark\s*/, "").trim());
const PAGE23 = () => fs.readFileSync("fotolote/static/index.html", "utf8");
const APP23 = () => readStatic("app.js");
const CSS23 = () => readStatic("styles.css");

test("F23: on step 2 the strip lists the photos of the current group and marks the open one", async () => {
  const h = await bench(2);
  assert.equal(hasClass(h, "filmstrip-bar"), false);
  assert.deepEqual(stripIds(h), ["p1", "p2", "p3"]);
  assert.deepEqual(stripCurrent(h), ["p1"]);
  const first = stripThumbs(h)[0];
  assert.equal(first.getAttribute("aria-selected"), "true");
  assert.equal(stripThumbs(h)[1].getAttribute("aria-selected"), "false");
  assert.equal(first.getAttribute("role"), "option");
  assert.equal(h.el("filmstrip-count").textContent, "Foto 1 de 3");
  assert.match(h.el("filmstrip-label").textContent, /^Grupo 1 de 2/);
});

test("F23: a click on the strip and the arrow keys change the photo on step 2", async () => {
  const h = await bench(2);
  await stripGo(h, "p3");
  assert.deepEqual(stripCurrent(h), ["p3"]);
  assert.equal(h.el("step2-photo-name").textContent, "p3.jpg");
  assert.equal(h.el("filmstrip-count").textContent, "Foto 3 de 3");
  await h.key("ArrowLeft");
  assert.deepEqual(stripCurrent(h), ["p2"]);
  assert.equal(h.el("ctrl-exposure").value, "0.5");
  await h.key("ArrowRight");
  await h.key("ArrowRight");
  assert.deepEqual(stripCurrent(h), ["p4"], "F51: the arrows go on into the next group");
  await h.key("ArrowLeft");
  assert.deepEqual(stripCurrent(h), ["p3"]);
  await h.key("Home");
  assert.deepEqual(stripCurrent(h), ["p1"]);
  await h.key("End");
  assert.deepEqual(stripCurrent(h), ["p3"]);
});

test("F23: arrows never leave a slider, a list or a text field", async () => {
  const h = await bench(2);
  for (const target of [
    { tagName: "INPUT", type: "range" },
    { tagName: "INPUT", type: "text" },
    { tagName: "SELECT" },
    { tagName: "TEXTAREA" },
  ]) {
    await h.key("ArrowRight", target);
    await h.key("End", target);
  }
  assert.deepEqual(stripCurrent(h), ["p1"]);
  const modified = { key: "ArrowRight", code: "", target: { tagName: "BODY" }, altKey: true, preventDefault() {} };
  for (const f of h.listeners.keydown) f(modified);
  await settle();
  assert.deepEqual(stripCurrent(h), ["p1"]);
});

test("F23: the strip goes to the previous and the next group", async () => {
  const h = await bench(2);
  assert.equal(h.el("btn-strip-group-prev").disabled, true);
  assert.equal(h.el("btn-strip-group-next").disabled, false);
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.deepEqual(stripIds(h), ["p4", "p5"]);
  assert.deepEqual(stripCurrent(h), ["p4"]);
  assert.match(h.el("filmstrip-label").textContent, /^Grupo 2 de 2/);
  assert.equal(h.el("filmstrip-count").textContent, "Foto 1 de 2");
  assert.equal(h.el("btn-strip-group-next").disabled, true);
  await h.el("btn-strip-group-prev").emit("click");
  await settle();
  assert.deepEqual(stripIds(h), ["p1", "p2", "p3"]);
  assert.equal(hasClass(h, "filmstrip-groups"), false);
});

test("F23: the groups panel is compact and choosing a group fills the strip", async () => {
  const h = await bench(2);
  const items = h.el("groups-list").children;
  assert.equal(items.length, 2);
  assert.match(textsOf(items[0]).join(" "), /Grupo 1/);
  assert.match(textsOf(items[0]).join(" "), /3 fotos/);
  assert.doesNotMatch(textsOf(items[0]).join(" "), /aviso/);
  assert.equal(items[0].getAttribute("aria-current"), "true");
  await items[1].emit("click");
  await settle();
  assert.deepEqual(stripIds(h), ["p4", "p5"]);
  assert.equal(h.el("groups-list").children[1].getAttribute("aria-current"), "true");
});

test("F23: the strip shows with one photo open and hides on the grid, on the similar photos and on step 3", async () => {
  const h = harness();
  stackPhotos(h);
  h.stacks(async () => ({ status: 200, body: stackBody() }));
  await settle();
  assert.equal(hasClass(h, "filmstrip-bar"), true);
  await goBench(h);
  await settle();
  assert.equal(hasClass(h, "filmstrip-bar"), false);
  await h.step.emit("click");
  await settle();
  assert.equal(hasClass(h, "filmstrip-bar"), false);
  await h.filter("stacks").emit("click");
  await settle();
  assert.equal(hasClass(h, "filmstrip-bar"), true);
  assert.equal(hasClass(h, "step-3"), false);
  await h.goStep4();
  assert.equal(hasClass(h, "filmstrip-bar"), true);
});

// F25: was "an unsaved draft stays protected...". Same guarantee with the automatic save: what
// she moved belongs to its own photo and never reaches the photo she opens next.
test("F23: an adjustment in progress stays with its photo when the photo changes through the strip", async () => {
  const h = await bench(2);
  h.el("ctrl-exposure").value = "1.5";
  await h.el("ctrl-exposure").emit("input");
  await stripGo(h, "p2");
  await sleep(160);
  await settle();
  assert.equal(h.drafts.length, 0, "the draft of the previous photo is never sent for the new one");
  assert.equal(h.el("ctrl-exposure").value, "0.5", "the new photo shows its own saved values");
  assert.equal(h.el("out-exposure").textContent, "+0.50");
  const saved = h.bodies.filter((b) => /\/autosave$/.test(b.path));
  assert.deepEqual(saved.map((b) => [b.path, b.body.controls]), [["/api/sessions/s/photos/p1/autosave", { exposure_ev: 1.5 }]]);
  assert.equal(h.bodies.filter((b) => /\/controls$/.test(b.path)).length, 0);
  await h.key("x");
  const leaves = h.bodies.filter((b) => /\/left-out$/.test(b.path));
  assert.deepEqual(leaves.map((b) => [b.path.split("/photos/")[1], b.body]), [["p2/left-out", { fora: true, recipe_revision_id: 2 }]]);
});

// F25: was "a draft is also dropped, never applied, when the group changes".
test("F23: an adjustment in progress is never applied to another group when the group changes", async () => {
  const h = await bench(2);
  h.el("ctrl-shadows").value = "40";
  await h.el("ctrl-shadows").emit("input");
  await h.el("btn-strip-group-next").emit("click");
  await sleep(160);
  await settle();
  assert.equal(h.drafts.length, 0);
  assert.equal(h.el("ctrl-shadows").value, "0");
  assert.equal(h.bodies.filter((b) => /\/(controls|apply)$/.test(b.path)).length, 0);
  assert.deepEqual(h.bodies.filter((b) => /\/autosave$/.test(b.path)).map((b) => b.path), ["/api/sessions/s/photos/p1/autosave"]);
  assert.deepEqual(stripCurrent(h), ["p4"]);
});

test("F23: the merge controls and the previous and next buttons are gone", async () => {
  const html = PAGE23();
  const js = APP23();
  for (const id of [
    "merge-target-select",
    "btn-merge-group",
    "btn-step2-prev",
    "btn-step2-next",
    "btn-prev-review",
    "btn-next-review",
    "group-members-list",
    "step2-neighbors",
    "step3-neighbors",
    "review-photo-list",
  ]) {
    assert.ok(!html.includes(`id="${id}"`), `${id} still on the page`);
    assert.ok(!js.includes(`"${id}"`), `${id} still used by the script`);
  }
  const steps = html.split('id="step-2"')[1].split("<!-- PASSO 4")[0];
  const visible = steps.replace(/<[^>]+>/g, " ");
  assert.doesNotMatch(visible, /\bUnir\b/i);
  assert.doesNotMatch(visible, /Fotos deste grupo|Fotos vizinhas/);
  assert.doesNotMatch(visible.split("Fotos parecidas")[0], /← Anterior|Próxima →/);
  assert.ok(!js.includes("/groups/merge"));
});

test("F23: splitting the group lives in a discreet menu and still works", async () => {
  const html = PAGE23();
  assert.match(html, /<details[^>]*id="group-more"(?![^>]*\bopen\b)[^>]*>\s*<summary>Mais opções do grupo<\/summary>/);
  const menu = html.split('id="group-more"')[1].split("</details>")[0];
  assert.match(menu, /id="btn-split-group"[^>]*>\s*Dividir grupo nesta foto/);
  const h = await bench(2);
  assert.equal(h.el("btn-split-group").disabled, true, "nothing to split on the first photo");
  await stripGo(h, "p2");
  assert.equal(h.el("btn-split-group").disabled, false);
  await h.el("btn-split-group").emit("click");
  await settle();
  const sent = h.bodies.filter((b) => /\/groups\/split$/.test(b.path));
  assert.deepEqual(sent.map((b) => b.body), [{ group_id: "g", at_source_id: "p2" }]);
});

test("F23: panel sections open and close and remember it", async () => {
  const html = PAGE23();
  assert.match(html, /<details[^>]*id="sec-light"[^>]*\bopen\b[^>]*>\s*<summary>Luz<\/summary>/);
  const order = ["presets-panel", "sec-light", "sec-color", "crop-panel"].map((id) => html.indexOf(`id="${id}"`));
  assert.ok(order[0] > 0 && order[0] < order[1] && order[1] < order[2] && order[2] < order[3], "models above the sliders");
  assert.match(html, /<details[^>]*id="presets-panel"[^>]*\bopen\b/, "models open by default");
  const h = await bench(2);
  h.el("sec-light").open = false;
  await h.el("sec-light").emit("toggle");
  h.el("presets-panel").open = false;
  await h.el("presets-panel").emit("toggle");
  const saved = JSON.parse(h.storage.get("fotolote.secoes"));
  assert.equal(saved["sec-light"], false);
  assert.equal(saved["presets-panel"], false);
  assert.equal("geo-panel" in saved, false, "the crop tool is not a remembered section");

  const again = harness({ storage: { "fotolote.secoes": h.storage.get("fotolote.secoes") } });
  benchData(again);
  presetServer(again);
  await settle();
  assert.equal(again.el("sec-light").open, false);
  assert.equal(again.el("presets-panel").open, false);
  await goBench(again);
  await settle();
  assert.equal(again.el("crop-stage").classList.contains("hidden"), true, "the crop tool never opens by itself");
});

test("F23: sections and panels work when the browser refuses to remember", async () => {
  const h = await bench(2, { noStorage: true });
  h.el("sec-light").open = false;
  await h.el("sec-light").emit("toggle");
  await h.el("btn-left-toggle-2").emit("click");
  assert.equal(hasClass(h, "step-2", "left-collapsed"), true);
  assert.deepEqual(stripIds(h), ["p1", "p2", "p3"]);
  const broken = await bench(2, { storage: { "fotolote.secoes": "{not json", "fotolote.painelEsquerdo": "?" } });
  assert.deepEqual(stripIds(broken), ["p1", "p2", "p3"]);
  assert.equal(hasClass(broken, "step-2", "left-collapsed"), false);
});

test("F23: the left panel collapses and remembers it", async () => {
  const h = await bench(2);
  const button = h.el("btn-left-toggle-2");
  assert.equal(button.getAttribute("aria-expanded"), "true");
  await button.emit("click");
  assert.equal(hasClass(h, "step-2", "left-collapsed"), true);
  assert.equal(button.getAttribute("aria-expanded"), "false");
  assert.match(button.getAttribute("title"), /Mostrar/);
  assert.equal(h.storage.get("fotolote.painelEsquerdo"), "fechado");
  const again = await bench(2, { storage: { "fotolote.painelEsquerdo": "fechado" } });
  assert.equal(hasClass(again, "step-2", "left-collapsed"), true);
  await again.el("btn-left-toggle-2").emit("click");
  assert.equal(hasClass(again, "step-2", "left-collapsed"), false);
  assert.equal(again.storage.get("fotolote.painelEsquerdo"), "aberto");
});

function manyPhotos(count) {
  return (h) => {
    h.data.photos = Array.from({ length: count }, (_, i) => ({
      id: `q${i}`,
      filename: `IMG_${String(i).padStart(4, "0")}.jpg`,
      readable: true,
      group_id: "g",
      controls: {},
      alerts: i % 2 ? ["alert"] : [],
      recipe_revision_id: 1,
    }));
    h.data.groups[0].member_ids = h.data.photos.map((p) => p.id);
    h.data.groups[0].reference_source_id = "q0";
  };
}

test("F23: with 2,000 photos the strip only builds the visible window", async () => {
  const h = harness();
  manyPhotos(2000)(h);
  h.el("filmstrip").clientWidth = 1280;
  await settle();
  await goBench(h);
  await settle();
  const first = stripIds(h);
  assert.ok(first.length >= 10 && first.length <= 60, `window of ${first.length}`);
  assert.equal(first[0], "q0");
  assert.equal(h.el("filmstrip-count").textContent, "Foto 1 de 2.000");
  const slot = parseFloat(stripThumbs(h)[1].style.left) - parseFloat(stripThumbs(h)[0].style.left);
  assert.ok(slot >= 40);
  assert.equal(parseFloat(h.el("filmstrip-track").style.width), slot * 2000);
  /* TELA-RAPIDA: the low-priority line also carries the next photo fetched ahead: count the strip only */
  const stripAsked = () => h.thumbCalls.filter((p) => /\/thumb\?/.test(p)).length;
  assert.ok(stripAsked() <= first.length, "only the drawn thumbnails ask for an image");

  h.el("filmstrip").scrollLeft = slot * 1000;
  await h.el("filmstrip").emit("scroll");
  await settle();
  const middle = stripIds(h);
  assert.ok(middle.length <= 60);
  assert.ok(middle.includes("q1000") && !middle.includes("q0"));
  assert.equal(parseFloat(stripThumbs(h).find((t) => t.attrs["data-photo"] === "q1000").style.left), slot * 1000);
  assert.deepEqual(stripCurrent(h), [], "the open photo is outside the window while she looks elsewhere");

  await h.key("End");
  const last = stripIds(h);
  assert.ok(last.length <= 60);
  assert.deepEqual(stripCurrent(h), ["q1999"], "the open photo is brought back into view");
  assert.ok(h.el("filmstrip").scrollLeft > slot * 1900);
  assert.equal(h.el("filmstrip-count").textContent, "Foto 2.000 de 2.000");
  await settle();
  assert.ok(stripAsked() <= first.length + middle.length + last.length);

  await h.step.emit("click");
  await settle();
  await h.filter("all").emit("click");
  await settle();
  assert.ok(stripIds(h).length <= 60, "step 3 is windowed too");
  assert.deepEqual(stripCurrent(h), ["q1999"]);
});

test("F23: the mouse wheel moves the strip sideways", async () => {
  const h = harness();
  manyPhotos(300)(h);
  h.el("filmstrip").clientWidth = 1000;
  await settle();
  await goBench(h);
  await settle();
  let stopped = 0;
  await h.el("filmstrip").emit("wheel", { deltaY: 900, deltaX: 0, preventDefault: () => (stopped += 1) });
  assert.equal(h.el("filmstrip").scrollLeft, 900);
  assert.equal(stopped, 1);
  assert.ok(!stripIds(h).includes("q0"));
  await h.el("filmstrip").emit("wheel", { deltaY: 0, deltaX: -5000, preventDefault() {} });
  assert.equal(h.el("filmstrip").scrollLeft, 0);
  assert.equal(stripIds(h)[0], "q0");
  await h.el("filmstrip").emit("wheel", { deltaY: 1e9, deltaX: 0, preventDefault() {} });
  assert.ok(stripIds(h).includes("q299"));
  assert.deepEqual(stripCurrent(h), [], "scrolling by hand never changes the open photo");
  assert.equal(h.el("step2-photo-name").textContent, "IMG_0000.jpg");
});

test("F23: each thumbnail shows discreet marks for reference, warning, own adjustment and decision", async () => {
  const h = await bench(2, {}, (hh) => {
    benchData(hh);
    Object.assign(hh.data.photos[1], { is_exception: true });
    Object.assign(hh.data.photos[2], { left_out: true, proposta_geometria: "olhar" });
  });
  const [a, b, c] = stripThumbs(h);
  assert.deepEqual(marksOf(a), ["film-mark-ref"]);
  assert.deepEqual(marksOf(b), ["film-mark-single"]);
  assert.deepEqual(marksOf(c), ["film-mark-out"]);
  const label = (thumb, cls) => nodes(thumb).find((n) => (n.className || "").includes(cls)).getAttribute("aria-label");
  assert.equal(label(a, "film-mark-ref"), "Foto de referência do grupo");
  assert.equal(label(b, "film-mark-single"), "Tem ajuste só dela");
  assert.equal(label(c, "film-mark-out"), "Fora da gravação");
  assert.match(c.className, /left-out/);
  assert.match(a.getAttribute("aria-label"), /^p1\.jpg/);
  assert.match(a.getAttribute("aria-label"), /referência/);
  assert.doesNotMatch(a.title, /Rosto escuro/);
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.deepEqual(marksOf(stripThumbs(h)[1]), []);
  const legend = PAGE23().split('id="filmstrip-bar"')[1].split("</section>")[0].replace(/<[^>]+>/g, " ");
  for (const word of [/referência/, /ajuste só dela/, /fora da gravação/]) assert.match(legend, word);
});

test("F23: thumbnails load on demand, once, and a photo that cannot be read asks for nothing", async () => {
  const h = await bench(2, {}, (hh) => {
    benchData(hh);
    hh.data.photos[2].readable = false;
  });
  const wanted = (id) => h.thumbCalls.filter((p) => p.includes(`/photos/${id}/thumb?`));
  assert.equal(wanted("p1").length, 1);
  assert.equal(wanted("p1")[0], "/api/sessions/s/photos/p1/thumb?rev=1");
  assert.match(wanted("p2")[0], /rev=2$/);
  assert.equal(wanted("p3").length, 0);
  assert.equal(wanted("p4").length, 0, "another group is not loaded before it is opened");
  const imgOf = (id) => nodes(stripThumbs(h).find((t) => t.attrs["data-photo"] === id)).find((n) => n.tagName === "IMG");
  assert.match(imgOf("p1").src, /^blob:/);
  assert.equal(imgOf("p3"), undefined);
  await stripGo(h, "p2");
  await stripGo(h, "p1");
  await settle();
  /* TELA-RAPIDA: pictures fetched ahead for the bench share the low-priority line: count the strip only */
  const stripAsked = () => h.thumbCalls.filter((p) => /\/thumb\?/.test(p)).length;
  assert.equal(stripAsked(), 2, "moving inside the group asks for nothing again");
  assert.match(imgOf("p2").src, /^blob:/);
  h.data.photos[0].recipe_revision_id = 9;
  await stripGo(h, "p2");
  await settle();
  assert.match(wanted("p1").at(-1), /rev=9/, "an adjusted photo gets a fresh thumbnail");
  assert.equal(stripAsked(), 3);
});

test("F23: without the small thumbnail the strip uses the usual preview, and stops asking for the small one", async () => {
  const h = await bench(2, { noSmallThumbs: true });
  const small = () => h.thumbCalls.filter((p) => /\/thumb\?/.test(p));
  /* TELA-RAPIDA: the original of the next photo fetched ahead for the bench shares this line */
  const usual = () => h.thumbCalls.filter((p) => /\/preview\/.*variant=after/.test(p));
  assert.deepEqual(usual().sort(), [
    "/api/sessions/s/preview/p1?variant=after&rev=1",
    "/api/sessions/s/preview/p2?variant=after&rev=2",
    "/api/sessions/s/preview/p3?variant=after&rev=1",
  ]);
  const tried = small().length;
  assert.ok(tried >= 1 && tried <= 3);
  for (const t of stripThumbs(h)) assert.match(nodes(t).find((n) => n.tagName === "IMG").src, /^blob:/);
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.equal(small().length, tried, "no new attempt once it is known to be missing");
  assert.equal(usual().length, 5);
});

test("F23: a failed thumbnail never blocks the photo or the decision", async () => {
  const h = harness();
  benchData(h);
  await settle();
  h.netFail(true);
  await goBench(h);
  await settle();
  assert.deepEqual(stripIds(h), ["p1", "p2", "p3"]);
  h.netFail(false);
  await stripGo(h, "p2");
  await settle();
  assert.equal(h.el("step2-photo-name").textContent, "p2.jpg");
  await h.key("x");
  assert.equal(h.bodies.filter((b) => /\/left-out$/.test(b.path)).length, 1);
});

test("F23: opening another folder forgets the old strip", async () => {
  const h = await bench(2);
  /* TELA-RAPIDA: pictures fetched ahead for the bench share the low-priority line: count the strip only */
  const stripCalls = () => h.thumbCalls.filter((p) => /\/thumb\?/.test(p));
  const before = stripCalls().length;
  h.data.photos = h.data.photos.slice(0, 2);
  h.data.groups = [{ ...h.data.groups[0], member_ids: ["p1", "p2"] }];
  h.el("folder-input").value = "/fotos/outra";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  await goBench(h);
  await settle();
  assert.deepEqual(stripIds(h), ["p1", "p2"]);
  assert.ok(stripCalls().slice(before).every((p) => p.includes("/sessions/s2/")));
  assert.equal(stripCalls().length, before + 2, "thumbnails are asked again for the new session");
});

test("F23: a double click on the name of a slider brings only that one back to zero", async () => {
  const h = await bench(2);
  h.el("ctrl-exposure").value = "1.5";
  await h.el("ctrl-exposure").emit("input");
  h.el("ctrl-shadows").value = "30";
  await h.el("ctrl-shadows").emit("input");
  await h.el("lbl-exposure").emit("dblclick");
  assert.equal(h.el("ctrl-exposure").value, "0");
  assert.equal(h.el("out-exposure").textContent, "+0.00");
  assert.equal(h.el("ctrl-shadows").value, "30");
  await sleep(160);
  await settle();
  assert.equal(h.drafts.at(-1).body.controls.exposure_ev, 0);
  assert.equal(h.drafts.at(-1).body.controls.shadows, 0.3);
  assert.match(PAGE23(), /id="lbl-exposure"[^>]*title="[^"]*[Dd]uplo clique/);
  for (const name of ["highlights", "shadows", "whites", "blacks", "temperature"])
    assert.match(PAGE23(), new RegExp(`<label[^>]*for="ctrl-${name}"[^>]*id="lbl-${name}"`));
});

test("F23: the editing bench keeps its buttons in a fixed footer after the sections", async () => {
  const html = PAGE23();
  const footer2 = html.split('id="step2-actions"')[1].split("</div>\n        </aside>")[0];
  for (const id of ["apply-mode", "btn-apply-group", "btn-apply-single"])
    assert.ok(footer2.includes(`id="${id}"`), id);
  assert.match(html, /id="step2-actions"[^>]*class="[^"]*panel-footer/);
  assert.ok(html.indexOf('id="step2-actions"') > html.indexOf('id="crop-panel"'), "the footer comes after the sections");
});

test("F23: the page is a window-height shell and only the panels scroll", () => {
  const css = CSS23();
  assert.ok(/body\s*\{[^}]*height:\s*100dvh[^}]*overflow:\s*hidden/.test(css), String(/body\s*\{[^}]*height:\s*100dvh[^}]*overflow:\s*hidden/));
  assert.ok(/\.panel-scroll\s*\{[^}]*overflow-y:\s*auto/.test(css), String(/\.panel-scroll\s*\{[^}]*overflow-y:\s*auto/));
  assert.ok(/\.panel-footer\s*\{[^}]*flex:\s*none/.test(css), String(/\.panel-footer\s*\{[^}]*flex:\s*none/));
  assert.ok(/\.filmstrip\s*\{[^}]*overflow-x:\s*auto/.test(css), String(/\.filmstrip\s*\{[^}]*overflow-x:\s*auto/));
  assert.ok(/\.bench \.btn\s*\{[^}]*min-height:\s*32px/.test(css), String(/\.bench \.btn\s*\{[^}]*min-height:\s*32px/));
  assert.ok(/\.film-thumb\.current\s*\{/.test(css), String(/\.film-thumb\.current\s*\{/));
  assert.ok(/\.pan-viewport img\s*\{[^}]*object-fit:\s*contain/.test(css), String(/\.pan-viewport img\s*\{[^}]*object-fit:\s*contain/));
  assert.ok(!/\.studio-grid|\.neighbors-|\.members-strip|\.merge-select/.test(css), String(/\.studio-grid|\.neighbors-|\.members-strip|\.merge-select/));
  const html = PAGE23();
  assert.match(html, /<section[^>]*id="step-2"[^>]*class="[^"]*\bbench\b/);
  assert.match(html, /<section[^>]*id="step-3"[^>]*class="[^"]*\bbench\b/);
  assert.match(html, /id="filmstrip"[^>]*role="listbox"[^>]*tabindex="0"/);
});

test("F23: shortcuts are written on the screen and in the hints, in plain words", () => {
  const html = PAGE23();
  const bar = html.split('id="filmstrip-bar"')[1].split("</section>")[0];
  const line = bar.replace(/<[^>]+>/g, " ");
  assert.match(line, /Espaço/);
  assert.match(line, /← →|setas/i);
  assert.match(html, /id="btn-toggle-compare"[^>]*title="[^"]*Espaço/);
  assert.match(html, /id="btn-leave-out"[^>]*title="[^"]*tecla X/);
  assert.match(line, /R: cortar e girar/);
  assert.match(line, /X: não gravar/);
  assert.doesNotMatch(line, /aprovar|revisar/i);
  const steps = "<x" + html.split('id="step-2"')[1].split("<!-- PASSO 4")[0] + "<x" + bar;
  const visible = steps.replace(/<[^>]+>/g, " ") + (steps.match(/(?:aria-label|title|placeholder)="[^"]*"/g) || []).join(" ");
  const bad = /filmstrip|thumbnail|\bslot\b|virtual|\bcache\b|\bjson\b|\bapi\b|\btoken\b|scroll|layout|sidebar|toggle|default/i;
  assert.doesNotMatch(visible, bad);
  const code = APP23().split("FILMSTRIP-UI-BEGIN")[1].split("FILMSTRIP-UI-END")[0];
  const strings = (code.match(/"(?:[^"\\\n]|\\.)*"/g) || []).filter((t) => /\s/.test(t) && t.length >= 10).join(" ");
  assert.ok(strings.length > 100);
  assert.doesNotMatch(strings, bad);
});

/* ALERTS-UI-TESTS-BEGIN ---------- F24: avisos que dizem o que fazer ---------- */
const aCard = (name, over = {}) => ({
  aviso: name,
  titulo: name,
  explicacao: `Explicação de ${name}.`,
  o_que_fazer: `O que fazer com ${name}.`,
  estado: "pendente",
  pode_dispensar: name !== "Falha de leitura",
  regiao: null,
  correcao: null,
  ...over,
});
const aFix = (over = {}) => ({
  rotulo: "Clarear o rosto",
  resolve: true,
  controles: { exposure_ev: 0.7, shadows: 0.2 },
  mudancas: [{ controle: "Exposição", de: "+0,20", para: "+0,70" }],
  texto: "Exposição de +0,20 para +0,70.",
  ...over,
});
/* A small stand-in for the alert routes of the contract, with its own memory per photo. */
function alertServer(h, cards, over = {}) {
  const photoOf = (pid) => h.data.photos.find((p) => p.id === pid);
  const sync = (pid) => {
    const photo = photoOf(pid);
    const list = cards[pid] || [];
    photo.alerts = list.map((c) => c.aviso);
    photo.avisos_pendentes = list.filter((c) => c.estado === "pendente").map((c) => c.aviso);
    photo.avisos_dispensados = list.filter((c) => c.estado === "dispensado").map((c) => c.aviso);
  };
  const bodyOf = (pid) => {
    const list = cards[pid] || [];
    return {
      source_id: pid,
      recipe_revision_id: photoOf(pid).recipe_revision_id,
      pendentes: list.filter((c) => c.estado === "pendente").length,
      dispensados: list.filter((c) => c.estado === "dispensado").length,
      avisos: list.map((c) => ({ ...c })),
    };
  };
  Object.keys(cards).forEach(sync);
  h.alerts(async (path, method, body) => {
    if (over.handler) {
      const out = await over.handler(path, method, body);
      if (out) return out;
    }
    const [, pid, action] = path.match(/^\/photos\/([^/]+)\/alerts(?:\/(\w+))?$/);
    if (method === "GET") return OK(bodyOf(pid));
    const card = (cards[pid] || []).find((c) => c.aviso === body.aviso);
    if (!card) return { status: 400, body: { erro: "Esta foto não tem este aviso." } };
    const photo = photoOf(pid);
    h.data.summary = { ...h.data.summary, can_undo: true };
    if (action === "fix") {
      cards[pid] = cards[pid].filter((c) => c !== card);
      photo.recipe_revision_id += 10;
      photo.controls = card.correcao.controles;
      photo.is_exception = true;
      sync(pid);
      return OK({ texto: "Rosto clareado. " + card.correcao.texto, avisos: bodyOf(pid), state: h.data });
    }
    card.estado = action === "dismiss" ? "dispensado" : "pendente";
    sync(pid);
    return OK({
      texto: action === "dismiss" ? "Aviso dispensado nesta foto." : "Este aviso voltou a valer nesta foto.",
      avisos: bodyOf(pid),
      photo: { ...photo },
      summary: h.data.summary,
      groups: h.data.groups,
    });
  });
  return { cards, sync, bodyOf };
}
async function alertBench(step, cards, over = {}) {
  const h = harness(over.opts || {});
  benchData(h);
  h.data.photos.forEach((p) => Object.assign(p, { alerts: [], avisos_pendentes: [], avisos_dispensados: [] }));
  h.data.summary = { can_undo: false };
  if (over.prepare) over.prepare(h);
  h.srv = alertServer(h, cards, over);
  await settle();
  if (step === 2 || step === 3) await goBench(h);
  await settle();
  return h;
}
const alertBox = (h, step = 2) => h.el(`alerts-card-${step}`);
const alertCards = (h, step = 2) =>
  walk(alertBox(h, step)).filter((n) => /(^| )alert-card( |$)/.test(n.className || ""));
const alertCardOf = (h, name, step = 2) => alertCards(h, step).find((n) => n.attrs["data-alert"] === name);
const alertText = (h, step = 2) => textsOf(alertBox(h, step)).join(" | ");
async function press(node, label) {
  const button = findButton(node, label);
  assert.ok(button, `no button "${label}" among: ${labelsOf(node).join(", ")}`);
  assert.notEqual(button.disabled, true, `button "${label}" is disabled`);
  await button.emit("click");
  await settle();
}
const alertPosts = (h, action) =>
  h.alertCalls.filter((c) => c.method === "POST" && c.path.endsWith(`/alerts/${action}`));
const alertGets = (h, pid) =>
  h.alertCalls.filter((c) => c.method === "GET" && c.path === `/photos/${pid}/alerts`);
const hasAlertMark = (h, id) =>
  marksOf(stripThumbs(h).find((t) => t.attrs["data-photo"] === id)).includes("film-mark-alert");
const SIX = () => ({
  p1: [aCard("Rosto escuro", { correcao: aFix() })],
  p2: [aCard("Branco sem detalhe", { correcao: aFix({ rotulo: "Recuperar os claros" }) })],
  p3: [aCard("Cor incerta", { correcao: aFix({ rotulo: "Usar a cor da referência" }) })],
  p4: [aCard("Corte próximo")],
  p5: [aCard("Luz diferente da referência", { correcao: aFix({ rotulo: "Copiar a referência" }) })],
});
























/* ALERTS-UI-TESTS-END */

/* OVERVIEW-TESTS-BEGIN (F25): visão geral em grade, seleção, ações em massa e gravação automática */
/* A small stand-in for the L05 routes, working over h.data the way the program does. */
function l05Server(h, over = {}) {
  const log = [];
  let rev = 100;
  const pend = (p) => p.avisos_pendentes ?? p.alerts ?? [];
  const ready = (p) => Boolean(p.readable) && pend(p).length === 0;
  const status = (p) => (p.approval ? p.approval.status : null);
  const byId = (id) => h.data.photos.find((p) => p.id === id);
  const counts = () => ({
    to_record_photos: h.data.photos.filter((p) => p.readable && !p.left_out).length,
    left_out_photos: h.data.photos.filter((p) => p.left_out).length,
  });
  const ordered = () => {
    const out = [];
    for (const g of h.data.groups) for (const id of g.member_ids) if (byId(id)) out.push(byId(id));
    for (const p of h.data.photos) if (!out.includes(p)) out.push(p);
    return out;
  };
  const position = (gid) => h.data.groups.findIndex((g) => g.id === gid) + 1;
  let sid = "s";
  const whole = () => ({ ...h.data, session_id: sid, summary: { ...h.data.summary, ...counts() } });
  const item = (p) => ({
    id: p.id,
    nome: p.filename,
    legivel: Boolean(p.readable),
    grupo_id: p.readable ? p.group_id : null,
    grupo_posicao: p.readable ? position(p.group_id) : null,
    grupo_rotulo: p.readable ? "camera" : null,
    referencia: Boolean(p.is_reference),
    avisos_pendentes: pend(p),
    avisos_dispensados: p.avisos_dispensados || [],
    excecao: Boolean(p.is_exception),
    aprovacao: status(p),
    fora_da_gravacao: Boolean(p.left_out),
    pronta: ready(p),
    revisao: p.readable ? p.recipe_revision_id : null,
    numero_revisao: 1,
    automatica: !p.is_exception,
    miniatura: p.readable
      ? `/api/sessions/${sid}/photos/${p.id}/thumb?rev=${p.recipe_revision_id}`
      : null,
  });
  const filters = {
    todas: () => true,
    falhas: (p) => !p.readable,
    prontas: ready,
    aprovadas: (p) => status(p) === "approved",
    nao_aprovadas: (p) => status(p) !== "approved",
    fora: (p) => Boolean(p.left_out),
  };
  const approvable = (p) => ready(p) && !status(p);
  const resumo = () => {
    const all = h.data.photos;
    return {
      total: all.length,
      prontas: all.filter(ready).length,
      precisam_atencao: all.filter((p) => !ready(p)).length,
      aprovadas: all.filter((p) => status(p) === "approved").length,
      falhas_leitura: all.filter((p) => !p.readable).length,
      prontas_para_aprovar: all.filter(approvable).length,
      marcadas_revisar: all.filter((p) => status(p) === "review").length,
      fora_da_gravacao: all.filter((p) => p.left_out).length,
      a_gravar: all.filter((p) => p.readable && !p.left_out).length,
      amostra: { total: 0, aprovadas: 0 },
      pode_desfazer: Boolean(h.data.summary.can_undo),
      texto: "resumo do programa",
    };
  };
  const grupos = () =>
    h.data.groups.map((g, i) => {
      const mine = g.member_ids.map(byId).filter(Boolean);
      return {
        id: g.id,
        posicao: i + 1,
        rotulo: g.camera_label,
        total: mine.length,
        precisam_atencao: mine.filter((p) => !ready(p)).length,
        aprovadas: mine.filter((p) => status(p) === "approved").length,
        referencia: g.reference_source_id,
      };
    });
  const touched = () => (h.data.summary = { ...h.data.summary, ...counts(), can_undo: true });
  h.data.summary = { ...h.data.summary, ...counts() };
  /* F46, contract C3: only the photos that changed, the counts and the groups; no "state". */
  const short = (ids) => structuredClone({
    fotos: ids.map(byId), summary: h.data.summary, groups: h.data.groups,
  });
  const OK = (body) => ({ status: 200, body });
  const reach = (body) => {
    const ids = [...new Set(body.source_ids)];
    const chosen = ids.map(byId);
    const kept = chosen.filter((p) => p.is_exception && !body.incluir_excecoes && p.id !== body.reference_source_id);
    const targets = chosen.filter((p) => p.readable && !kept.includes(p));
    return { ids, kept, targets };
  };
  h.extra(async (path, method, body) => {
    const m = path.match(/^\/api\/sessions\/([^/]+)\/(.+)$/);
    if (!m) return null;
    sid = m[1];
    const [route, query = ""] = m[2].split("?");
    const q = Object.fromEntries(new URLSearchParams(query));
    const entry = { route, method, body, q };
    log.push(entry);
    if (over[route]) {
      const out = await over[route](entry);
      if (out) return out;
    }
    if (route === "overview") {
      let list = ordered().filter(filters[q.filtro || "todas"]);
      if (q.grupo) list = list.filter((p) => p.readable && p.group_id === q.grupo);
      if (q.so_ids === "1") return OK({ filtro: q.filtro || "todas", ids: list.map((p) => p.id), resumo: resumo(), grupos: grupos() });
      const offset = Number(q.offset || 0);
      const limit = Number(q.limit || 200);
      const page = list.slice(offset, offset + limit);
      return OK({
        filtro: q.filtro || "todas",
        grupo: q.grupo || null,
        offset,
        limit,
        total_filtrado: list.length,
        proximo_offset: offset + limit < list.length ? offset + limit : null,
        itens: page.map(item),
        resumo: resumo(),
        grupos: grupos(),
      });
    }
    if (route === "left-out") {  // F26: several photos at once, one undo step
      const ids = body.source_ids.filter((id) => byId(id) && byId(id).readable);
      const moving = ids.filter((id) => Boolean(byId(id).left_out) !== body.fora);
      for (const id of moving) byId(id).left_out = body.fora;
      if (moving.length) touched();
      return OK({ mudaram: moving.length, sem_leitura: 0, ...short(moving) });
    }
    const one = route.match(/^photos\/([^/]+)\/(left-out|follow-group)$/);
    if (one) {
      const p = byId(one[1]);
      if (one[2] === "left-out") p.left_out = body.fora;
      else p.is_exception = false;
      touched();
      if (one[2] === "left-out") return OK({ mudou: true, ...short([p.id]) });
      return OK({ mudou: true, state: whole() });
    }
    if (route === "approve-ready") {
      const scope = body && body.source_ids ? body.source_ids.map(byId) : h.data.photos;
      const will = scope.filter(approvable);
      const out = {
        aprovadas: will.length,
        ja_aprovadas: scope.filter((p) => status(p) === "approved").length,
        com_aviso: scope.filter((p) => p.readable && !ready(p)).length,
        falhas_leitura: scope.filter((p) => !p.readable).length,
        marcadas_revisar: scope.filter((p) => status(p) === "review").length,
        simulado: Boolean(body && body.simular),
        texto: `${will.length} fotos aprovadas pelo programa.`,
      };
      if (body && body.simular) return OK(out);
      for (const p of will) p.approval = { status: "approved" };
      if (will.length) touched();
      return OK({ ...out, state: whole() });
    }
    if (route === "selection/preview-apply" || route === "selection/apply") {
      const r = reach(body);
      const out = {
        modo: body.modo || "copiar",
        selecionadas: r.ids.length,
        sem_mudanca: 0,
        excecoes_preservadas: r.kept.length,
        aprovadas_que_perdem: r.targets.filter((p) => status(p) === "approved").length,
        ignoradas: 0,
        alvo_ids: r.targets.map((p) => p.id),
        excecao_ids: r.kept.map((p) => p.id),
      };
      if (route.endsWith("preview-apply"))
        return OK({ ...out, vao_mudar: r.targets.length, texto: `${r.targets.length} fotos vão mudar, diz o programa.` });
      const ref = byId(body.reference_source_id);
      for (const p of r.targets) {
        if (p !== ref) p.controls = { ...ref.controls };
        p.recipe_revision_id = ++rev;
        p.approval = null;
      }
      touched();
      return OK({ ...out, alteradas: r.targets.length, texto: `${r.targets.length} fotos ajustadas, diz o programa.`, state: whole() });
    }
    const auto = route.match(/^photos\/([^/]+)\/autosave$/);
    if (auto) {
      const p = byId(auto[1]);
      if (body.recipe_revision_id !== p.recipe_revision_id)
        return { status: 409, body: { erro: "A foto mudou. Recarregue a página." } };
      /* DETALHE: the server merges the detail block family by family */
      const detail = { ...(p.controls.detail || {}), ...(body.controls.detail || {}) };
      for (const family of Object.keys(detail)) if (detail[family] === null) delete detail[family];
      p.controls = { ...p.controls, ...body.controls };
      if (Object.keys(detail).length) p.controls.detail = { v: 1, ...detail };
      else delete p.controls.detail;
      p.recipe_revision_id = ++rev;
      p.is_exception = true;
      p.approval = null;
      if (p.modelo && Object.keys(body.controls).some((k) => k !== "geometry")) p.modelo = null;
      touched();
      return OK({ gravou: true, fundiu: false, photo: { ...p }, summary: h.data.summary, groups: h.data.groups });
    }
    return null;
  });
  return {
    log,
    of: (re) => log.filter((e) => re.test(e.route)),
    lists: () => log.filter((e) => e.route === "overview" && e.q.so_ids !== "1"),
  };
}
function ovData(h) {
  const mk = (id, group, extra = {}) => ({
    id,
    filename: `${id}.jpg`,
    readable: true,
    group_id: group,
    controls: {},
    alerts: [],
    recipe_revision_id: 1,
    ...extra,
  });
  h.data.photos = [
    mk("p1", "g", { is_reference: true, alerts: ["Rosto escuro"], avisos_pendentes: ["Rosto escuro"] }),
    mk("p2", "g", { controls: { exposure_ev: 0.5 }, recipe_revision_id: 2, is_exception: true }),
    mk("p3", "g"),
    mk("p4", "g2", { is_reference: true }),
    mk("p5", "g2"),
    mk("p6", "g2", { alerts: ["Corte próximo"], avisos_pendentes: [], avisos_dispensados: ["Corte próximo"] }),
    mk("p7", "g3", { is_reference: true, left_out: true }),
    mk("p8", "g3"),
    mk("x1", null, { readable: false, alerts: ["Falha de leitura"], avisos_pendentes: ["Falha de leitura"] }),
  ];
  const grp = (id, members) => ({
    id,
    member_ids: members,
    reference_source_id: members[0],
    exception_ids: [],
    camera_label: "camera",
    alerted_count: 0,
  });
  h.data.groups = [grp("g", ["p1", "p2", "p3"]), grp("g2", ["p4", "p5", "p6"]), grp("g3", ["p7", "p8"])];
}
async function overview(opts = {}, prepare = ovData, over = {}) {
  const h = harness(opts);
  prepare(h);
  const srv = l05Server(h, over);
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  return { h, srv };
}
const cells = (h) => h.el("ov-grid-track").children.filter((c) => /\bov-cell\b/.test(c.className || ""));
const cellIds = (h) => cells(h).map((c) => c.attrs["data-photo"]);
const cellOf = (h, id) => {
  const found = cells(h).find((c) => c.attrs["data-photo"] === id);
  assert.ok(found, `photo ${id} is not in the grid: ${cellIds(h).join(",")}`);
  return found;
};
const cellsWith = (h, cls) =>
  cells(h)
    .filter((c) => new RegExp(`\\b${cls}\\b`).test(c.className))
    .map((c) => c.attrs["data-photo"]);
const picked = (h) => cellsWith(h, "selected");
async function cellClick(h, id, mods = {}) {
  await cellOf(h, id).emit("click", mods);
  await settle();
}
async function keyWith(h, key, extra = {}) {
  for (const f of h.listeners.keydown || [])
    f({ key, code: "", target: { tagName: "BODY" }, preventDefault() {}, ...extra });
  await settle();
}
const saves = (h) => h.bodies.filter((b) => /\/autosave$/.test(b.path));
async function slide(h, name, value, release = true) {
  h.el(`ctrl-${name}`).value = String(value);
  await h.el(`ctrl-${name}`).emit("input");
  if (release) await h.el(`ctrl-${name}`).emit("change");
  await settle();
}
const APP25 = () => readStatic("app.js");
const PAGE25 = () => fs.readFileSync("fotolote/static/index.html", "utf8");
const CSS25 = () => readStatic("styles.css");

test("F25: the editing step opens on a grid with every photo, already edited, and its marks", async () => {
  const { h, srv } = await overview();
  assert.equal(hasClass(h, "overview"), false, "the overview is what she sees first");
  assert.equal(hasClass(h, "step2-bench"), true);
  assert.equal(hasClass(h, "filmstrip-bar"), true, "the grid is the photo chooser here");
  assert.deepEqual(cellIds(h), ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "x1"]);
  assert.equal(srv.lists().length, 1);
  assert.deepEqual(srv.lists()[0].q, { filtro: "todas", offset: "0", limit: "200" });
  const img = (id) => nodes(cellOf(h, id)).find((n) => n.tagName === "IMG");
  assert.equal(img("p2").src, "/api/sessions/s/photos/p2/thumb?rev=2", "the small edited picture");
  assert.equal(img("p2").getAttribute("loading"), "lazy");
  assert.equal(img("x1"), undefined);
  assert.match(textsOf(cellOf(h, "x1")).join(" "), /não foi possível ler/);
  assert.match(textsOf(cellOf(h, "x1")).join(" "), /Tentar ler de novo/);
  assert.deepEqual(marksOf(cellOf(h, "p1")), ["film-mark-ref"]);
  assert.deepEqual(marksOf(cellOf(h, "p2")), ["film-mark-single"]);
  assert.deepEqual(marksOf(cellOf(h, "p5")), []);
  assert.deepEqual(marksOf(cellOf(h, "p6")), [], "a warning she dismissed does not mark the photo");
  assert.deepEqual(marksOf(cellOf(h, "p7")), ["film-mark-ref", "film-mark-out"]);
  assert.match(cellOf(h, "p7").className, /left-out/, "the photo is dimmed on the grid");
  assert.match(cellOf(h, "p7").attrs["aria-label"], /fora da gravação/);
  assert.deepEqual(marksOf(cellOf(h, "x1")), []);
  const groupTag = (id) => nodes(cellOf(h, id)).filter((n) => /ov-cell-group/.test(n.className || "")).map((n) => n.textContent);
  assert.deepEqual(groupTag("p1"), ["Grupo 1"]);
  assert.deepEqual(groupTag("p2"), [], "the group name shows once, where the group starts");
  assert.deepEqual(groupTag("p4"), ["Grupo 2"]);
  assert.match(cellOf(h, "p5").title, /Grupo 2/);
  assert.match(textsOf(cellOf(h, "p3")).join(" "), /p3\.jpg/);
  assert.equal(h.calls.filter((p) => /\/preview\//.test(p)).length, 0, "no big photo is asked for the grid");
});

test("F25: the summary says in words what is done and offers the next step", async () => {
  const { h } = await overview();
  assert.equal(h.el("ov-summary").textContent, "O programa editou 8 fotos. 1 fica fora da gravação.");
  assert.match(h.el("ov-guide").textContent, /dois cliques/);
  assert.match(h.el("ov-guide").textContent, /olhe as fotos.*grave/);
  assert.doesNotMatch(h.el("ov-guide").textContent, /aprov|revis/i);
  assert.equal(h.el("btn-ov-attention").textContent, "Falhas de leitura (1)");
  assert.equal(h.el("btn-ov-export").textContent, "Ir para Gravar (7 fotos)");
  assert.equal(hasClass(h, "btn-ov-export", "btn-primary"), true, "the main button of the moment");
  assert.equal(hasClass(h, "btn-ov-attention", "btn-primary"), false);
  for (const id of ["btn-ov-attention", "btn-ov-export"]) assert.equal(hasClass(h, id), false);
  await h.el("btn-ov-attention").emit("click");
  await settle();
  assert.equal(hasClass(h, "step-3"), true, "the attention queue is a filter of the overview, not a step");
  assert.equal(h.el("ov-filter-falhas").getAttribute("aria-pressed"), "true");
  assert.deepEqual(cellIds(h), ["x1"]);

  const done = await overview({}, (hh) => {
    ovData(hh);
    hh.data.photos = hh.data.photos.filter((p) => p.id !== "x1" && p.id !== "p1");
    hh.data.groups[0].member_ids = ["p2", "p3"];
  });
  assert.equal(done.h.el("ov-summary").textContent, "O programa editou 7 fotos. 1 fica fora da gravação.");
  assert.equal(hasClass(done.h, "btn-ov-export", "btn-primary"), true);
  assert.equal(hasClass(done.h, "btn-ov-attention"), true, "nothing asks for attention: the button is gone");
  assert.equal(done.h.el("btn-ov-export").textContent, "Ir para Gravar (6 fotos)");
  await done.h.el("btn-ov-export").emit("click");
  await settle();
  assert.equal(hasClass(done.h, "step-4"), false);
});

test("F25: filters show their counts and ask the program for that list", async () => {
  const { h, srv } = await overview();
  const count = (name) => h.el(`ov-count-${name}`).textContent;
  assert.deepEqual(["todas", "falhas", "fora"].map(count), ["9", "1", "1"]);
  assert.equal(h.el("ov-filter-todas").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("ov-count").textContent, "9 fotos");
  await h.el("ov-filter-falhas").emit("click");
  await settle();
  assert.deepEqual(cellIds(h), ["x1"]);
  assert.equal(srv.lists().at(-1).q.filtro, "falhas");
  assert.equal(h.el("ov-filter-falhas").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("ov-filter-todas").getAttribute("aria-pressed"), "false");
  assert.equal(h.el("ov-count").textContent, "1 foto");
  await h.el("ov-filter-fora").emit("click");
  await settle();
  assert.deepEqual(cellIds(h), ["p7"]);
  assert.equal(h.el("ov-count").textContent, "1 foto");
  assert.equal(srv.lists().at(-1).q.filtro, "fora");
  await h.el("ov-filter-todas").emit("click");
  await settle();
  assert.deepEqual(cellIds(h), ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "x1"]);
  const options = h.el("ov-group").children.map((o) => [o.value, o.textContent]);
  assert.deepEqual(options.map((o) => o[0]), ["", "g", "g2", "g3"]);
  assert.match(options[2][1], /Grupo 2 · camera \(3\)/);
  h.el("ov-group").value = "g2";
  await h.el("ov-group").emit("change");
  await settle();
  assert.deepEqual(cellIds(h), ["p4", "p5", "p6"]);
  assert.deepEqual(srv.lists().at(-1).q, { filtro: "todas", grupo: "g2", offset: "0", limit: "200" });
  assert.deepEqual(["todas", "falhas", "fora"].map(count), ["3", "0", "0"], "counts follow the chosen group");
  await h.el("ov-filter-falhas").emit("click");
  await settle();
  assert.deepEqual(cellIds(h), []);
  assert.equal(hasClass(h, "ov-empty"), false);
  assert.match(h.el("ov-empty").textContent, /Nenhuma foto/);
});

test("F25: with 2,000 photos the grid builds only what is on screen and loads pages as she scrolls", async () => {
  const { h, srv } = await overview({}, manyPhotos(2000));
  const first = cellIds(h);
  assert.ok(first.length >= 12 && first.length <= 120, `window of ${first.length}`);
  assert.equal(first[0], "q0");
  assert.equal(srv.lists().length, 1, "one page is enough for the first screen");
  assert.equal(h.el("ov-count").textContent, "2.000 fotos");
  const perRow = cells(h).filter((c) => c.style.top === cells(h)[0].style.top).length;
  const rowHeight = parseFloat(cells(h)[perRow].style.top) - parseFloat(cells(h)[0].style.top);
  assert.ok(perRow >= 3 && rowHeight >= 80);
  assert.ok(parseFloat(h.el("ov-grid-track").style.height) >= Math.ceil(2000 / perRow) * rowHeight);
  h.el("ov-grid").scrollTop = Math.floor(1000 / perRow) * rowHeight;
  await h.el("ov-grid").emit("scroll");
  await settle();
  const middle = cellIds(h);
  assert.ok(middle.length <= 120);
  assert.ok(middle.includes("q1000") && !middle.includes("q0"));
  const asked = srv.lists().map((e) => e.q.offset);
  assert.ok(asked.includes("1000") || asked.includes("800"), `pages asked: ${asked.join(",")}`);
  assert.ok(asked.length <= 3, "only the pages she is looking at");
  assert.ok(srv.lists().every((e) => e.q.limit === "200"));
});

test("F25: the size of the pictures can be changed and is remembered", async () => {
  const { h } = await overview({}, manyPhotos(300));
  const perRow = () => cells(h).filter((c) => c.style.top === cells(h)[0].style.top).length;
  const before = perRow();
  h.el("ov-size").value = "240";
  await h.el("ov-size").emit("input");
  await settle();
  assert.ok(perRow() < before, "bigger pictures, fewer in each row");
  assert.equal(h.storage.get("fotolote.tamanhoGrade"), "240");
  const again = await overview({ storage: { "fotolote.tamanhoGrade": "240" } }, manyPhotos(300));
  assert.equal(again.h.el("ov-size").value, "240");
  const blocked = await overview({ noStorage: true }, manyPhotos(300));
  assert.ok(cellIds(blocked.h).length > 0);
});

test("F25: a double click or Enter opens the photo on the bench; G and Esc go back to the grid", async () => {
  const { h } = await overview();
  await cellOf(h, "p5").emit("dblclick");
  await settle();
  assert.equal(hasClass(h, "overview"), true);
  assert.equal(hasClass(h, "step2-bench"), false);
  assert.equal(hasClass(h, "filmstrip-bar"), false);
  assert.equal(h.el("step2-photo-name").textContent, "p5.jpg");
  assert.deepEqual(stripIds(h), ["p4", "p5", "p6"], "the strip shows her group");
  assert.ok(h.calls.some((p) => /\/preview\/p5\?variant=after/.test(p)));
  await h.key("g");
  assert.equal(hasClass(h, "overview"), false);
  assert.equal(hasClass(h, "filmstrip-bar"), true);
  assert.deepEqual(cellsWith(h, "current"), ["p5"], "the photo she came from stays marked");
  await cellClick(h, "p8");
  await h.key("Enter");
  assert.equal(hasClass(h, "overview"), true);
  assert.equal(h.el("step2-photo-name").textContent, "p8.jpg");
  await h.key("Escape");
  assert.equal(hasClass(h, "overview"), false);
  await h.key("e");
  assert.equal(hasClass(h, "overview"), true, "E opens the marked photo");
  assert.equal(h.el("step2-photo-name").textContent, "p8.jpg");
  await h.el("btn-bench-grid").emit("click");
  await settle();
  assert.equal(hasClass(h, "overview"), false);
  await h.el("btn-view-photo").emit("click");
  await settle();
  assert.equal(hasClass(h, "overview"), true);
  await h.key("g", { tagName: "INPUT", type: "text" });
  assert.equal(hasClass(h, "overview"), true, "typing a G in a field is just typing");
  await h.step.emit("click");
  await settle();
  await h.el("btn-edit-in-step2").emit("click");
  await settle();
  assert.equal(hasClass(h, "step2-bench"), false, "from the checking step she lands on the photo, not on the grid");
});

test("F25: a photo that could not be read does not open and says why", async () => {
  const { h } = await overview();
  await cellOf(h, "x1").emit("dblclick");
  await settle();
  assert.equal(hasClass(h, "overview"), false);
  assert.match(h.el("status-banner").textContent, /Não foi possível ler esta foto/);
});

test("F25: click, Shift and Ctrl select photos in the grid, and Esc clears", async () => {
  const { h, srv } = await overview();
  assert.equal(hasClass(h, "selection-bar"), true);
  await cellClick(h, "p2");
  assert.deepEqual(picked(h), ["p2"]);
  assert.deepEqual(cellsWith(h, "current"), ["p2"]);
  assert.equal(hasClass(h, "selection-bar"), false);
  assert.equal(h.el("sel-count").textContent, "1 foto selecionada");
  await cellClick(h, "p5", { shiftKey: true });
  assert.deepEqual(picked(h), ["p2", "p3", "p4", "p5"]);
  assert.deepEqual(cellsWith(h, "current"), ["p2"], "the photo whose adjustments count stays the first one");
  assert.equal(h.el("sel-count").textContent, "4 fotos selecionadas");
  assert.match(h.el("sel-source").textContent, /p2\.jpg/);
  await cellClick(h, "p8", { ctrlKey: true });
  await cellClick(h, "p3", { metaKey: true });
  assert.deepEqual(picked(h), ["p2", "p4", "p5", "p8"]);
  assert.equal(cellOf(h, "p8").getAttribute("aria-selected"), "true");
  assert.equal(cellOf(h, "p3").getAttribute("aria-selected"), "false");
  await cellClick(h, "p7");
  assert.deepEqual(picked(h), ["p7"], "a plain click starts over");
  await h.el("btn-sel-group").emit("click");
  await settle();
  assert.deepEqual(picked(h), ["p7", "p8"]);
  assert.deepEqual(srv.of(/^overview$/).at(-1).q, { filtro: "todas", grupo: "g3", so_ids: "1" });
  await h.key("Escape");
  assert.deepEqual(picked(h), []);
  assert.equal(hasClass(h, "selection-bar"), true);
  assert.equal(hasClass(h, "overview"), false, "Esc only cleared the selection");
  await h.el("ov-filter-falhas").emit("click");
  await settle();
  await keyWith(h, "a", { ctrlKey: true });
  assert.deepEqual(picked(h), ["x1"], "Ctrl+A takes the whole filter");
  assert.equal(h.approvals.length, 0, "Ctrl+A is never the A of approving");
  assert.deepEqual(srv.of(/^overview$/).at(-1).q, { filtro: "falhas", so_ids: "1" });
  await h.el("btn-sel-clear").emit("click");
  await settle();
  assert.deepEqual(picked(h), []);
});

test("F25: Shift across pages that are not loaded yet asks the program for the order", async () => {
  const { h, srv } = await overview({}, manyPhotos(2000));
  await cellClick(h, "q3");
  const perRow = cells(h).filter((c) => c.style.top === cells(h)[0].style.top).length;
  const rowHeight = parseFloat(cells(h)[perRow].style.top) - parseFloat(cells(h)[0].style.top);
  h.el("ov-grid").scrollTop = Math.floor(1500 / perRow) * rowHeight;
  await h.el("ov-grid").emit("scroll");
  await settle();
  await cellClick(h, "q1500", { shiftKey: true });
  assert.equal(h.el("sel-count").textContent, "1.498 fotos selecionadas");
  assert.equal(srv.of(/^overview$/).filter((e) => e.q.so_ids === "1").length, 1);
});

test("F25: the strip also selects with Ctrl and Shift without changing the open photo", async () => {
  const { h } = await overview();
  await cellOf(h, "p1").emit("dblclick");
  await settle();
  assert.equal(hasClass(h, "selection-bar"), true, "one open photo is not a selection to act on");
  const thumb = (id) => stripThumbs(h).find((t) => t.attrs["data-photo"] === id);
  await thumb("p3").emit("click", { shiftKey: true });
  await settle();
  assert.deepEqual(stripCurrent(h), ["p1"]);
  assert.equal(h.el("sel-count").textContent, "3 fotos selecionadas");
  assert.equal(hasClass(h, "selection-bar"), false);
  assert.match(thumb("p2").className, /\bselected\b/);
  await thumb("p2").emit("click", { ctrlKey: true });
  await settle();
  assert.equal(h.el("sel-count").textContent, "2 fotos selecionadas");
  assert.doesNotMatch(thumb("p2").className, /\bselected\b/);
  await h.key("Escape");
  assert.equal(hasClass(h, "selection-bar"), true);
  assert.equal(hasClass(h, "step2-bench"), false, "the first Esc only clears the selection");
  await keyWith(h, "a", { metaKey: true });
  assert.equal(h.el("sel-count").textContent, "3 fotos selecionadas", "Cmd+A takes the photos of the strip");
  await stripGo(h, "p2");
  assert.deepEqual(stripCurrent(h), ["p2"]);
  assert.equal(hasClass(h, "selection-bar"), true, "opening another photo starts over");
});

test("F25: applying to the selected sends only them, shows what will change first and can be undone", async () => {
  const { h, srv } = await overview();
  await cellClick(h, "p2");
  await cellClick(h, "p4", { shiftKey: true });
  await cellClick(h, "p8", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  const asked = srv.of(/^selection\/preview-apply$/);
  assert.equal(asked.length, 1);
  assert.deepEqual(asked[0].body, { source_ids: ["p2", "p3", "p4", "p8"], reference_source_id: "p2", modo: "adaptar" });
  assert.equal(srv.of(/^selection\/apply$/).length, 0, "nothing is written before she confirms");
  assert.equal(hasClass(h, "group-modal"), false);
  assert.match(modalText(h), /4 fotos vão mudar, diz o programa\./);
  assert.match(modalText(h), /p2\.jpg/);
  assert.match(modalText(h), /Desfazer/);
  assert.equal(hasClass(h, "modal-option-row"), true, "no photo with its own adjustment besides the source");
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  const sent = srv.of(/^selection\/apply$/);
  assert.equal(sent.length, 1);
  assert.deepEqual(sent[0].body, asked[0].body);
  assert.equal(hasClass(h, "bulk-result"), false);
  assert.match(h.el("bulk-result-text").textContent, /4 fotos ajustadas, diz o programa\./);
  assert.equal(h.el("btn-undo").disabled, false);
  assert.equal(nodes(cellOf(h, "p3")).find((n) => n.tagName === "IMG").src.endsWith(`rev=${h.data.photos[2].recipe_revision_id}`), true, "the grid shows the new edit");
  await h.el("btn-bulk-undo").emit("click");
  await settle();
  assert.equal(h.calls.filter((p) => p.endsWith("/undo")).length, 1);
  assert.equal(hasClass(h, "bulk-result"), true);
});

test("F25: copy or adapt is her choice, photos with their own adjustment are kept unless she says so", async () => {
  const { h, srv } = await overview();
  h.data.photos[2].is_exception = true;
  await cellClick(h, "p1");
  await cellClick(h, "p3", { shiftKey: true });
  assert.equal(h.el("sel-apply-mode").value, "adaptar");
  h.el("sel-apply-mode").value = "copiar";
  await h.el("sel-apply-mode").emit("change");
  assert.equal(h.el("apply-mode-copiar").checked, false, "its own choice: the one of the group stays as she left it");
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(srv.of(/preview-apply$/)[0].body.modo, "copiar");
  assert.equal(hasClass(h, "modal-option-row"), false);
  assert.match(h.el("modal-option-text").textContent, /2 fotos com ajuste só delas/);
  assert.equal(h.el("modal-option").checked, false);
  h.el("modal-option").checked = true;
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(srv.of(/^selection\/apply$/)[0].body.incluir_excecoes, true);
  await h.el("btn-sel-apply").emit("click");
  await settle();
  await h.el("btn-modal-cancel").emit("click");
  await settle();
  assert.equal(srv.of(/^selection\/apply$/).length, 1, "cancelling writes nothing");
  assert.equal(hasClass(h, "modal-option-row"), true, "the extra choice never leaks into other confirmations");
});

test("F25: when the preview hands back its plan, the apply returns it so nothing is computed twice", async () => {
  const { h, srv } = await overview({}, ovData, {
    "selection/preview-apply": () => ({
      status: 200,
      body: { modo: "adaptar", selecionadas: 2, vao_mudar: 2, excecoes_preservadas: 0, excecao_ids: [], texto: "2 fotos vão mudar.", plano: "abc123abc123abc123" },
    }),
  });
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.deepEqual(srv.of(/^selection\/apply$/)[0].body, {
    source_ids: ["p3", "p4"],
    reference_source_id: "p3",
    modo: "adaptar",
    plano: "abc123abc123abc123",
  });
});

test("F25: a refused apply says why in plain words and leaves the selection as it was", async () => {
  const { h, srv } = await overview({}, ovData, {
    "selection/preview-apply": () => ({ status: 400, body: { erro: "Não consegui ler a foto de referência." } }),
  });
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(h.el("status-banner").textContent, "Não consegui ler a foto de referência.");
  assert.equal(hasClass(h, "group-modal"), true);
  assert.deepEqual(picked(h), ["p2", "p3"]);
  assert.equal(h.el("btn-sel-apply").disabled, false);
  assert.equal(srv.of(/^selection\/apply$/).length, 0);
});

test("F26: Não gravar leaves the marked photos out in one step and Voltar a gravar puts them back", async () => {
  const { h, srv } = await overview();
  await cellClick(h, "p2");
  await cellClick(h, "p3", { shiftKey: true });
  assert.equal(h.el("btn-sel-leave").textContent, "Não gravar");
  await h.el("btn-sel-leave").emit("click");
  await settle();
  assert.deepEqual(srv.of(/^left-out$/).map((e) => e.body), [{ source_ids: ["p2", "p3"], fora: true }]);
  assert.match(h.el("bulk-result-text").textContent, /2 fotos ficam fora da gravação\./);
  assert.equal(h.el("ov-summary").textContent, "O programa editou 8 fotos. 3 ficam fora da gravação.");
  assert.equal(h.el("btn-ov-export").textContent, "Ir para Gravar (5 fotos)");
  for (const id of ["p2", "p3"]) {
    assert.ok(marksOf(cellOf(h, id)).includes("film-mark-out"), id);
    assert.match(cellOf(h, id).className, /left-out/);
  }
  assert.equal(h.el("btn-sel-leave").textContent, "Voltar a gravar");
  await h.el("btn-sel-leave").emit("click");
  await settle();
  assert.deepEqual(srv.of(/^left-out$/)[1].body, { source_ids: ["p2", "p3"], fora: false });
  assert.match(h.el("bulk-result-text").textContent, /2 fotos voltam a ser gravadas\./);
  assert.equal(h.el("ov-count-fora").textContent, "1");
  assert.equal(srv.of(/^approve-ready$/).length, 0, "no approval route is used");
  assert.equal(h.approvals.length, 0);
});

test("F26: X on the grid acts on the marked photos, or on the open one, and a refusal is said in plain words", async () => {
  const { h, srv } = await overview();
  await keyWith(h, "x");
  assert.deepEqual(srv.of(/^photos\/[^/]+\/left-out$/).map((e) => e.body.fora), [true]);
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await keyWith(h, "x");
  assert.deepEqual(srv.of(/^left-out$/)[0].body, { source_ids: ["p2", "p3"], fora: true });

  const bad = await overview({}, ovData, {
    "left-out": () => ({ status: 400, body: { erro: "A lista de fotos é inválida." } }),
  });
  await cellClick(bad.h, "p2");
  await bad.h.el("btn-sel-leave").emit("click");
  await settle();
  assert.equal(bad.h.el("status-banner").textContent, "A lista de fotos é inválida.");
  assert.deepEqual(picked(bad.h), ["p2"]);
  assert.equal(bad.h.el("btn-sel-leave").disabled, false);
});

test("F26: the overview has no approval buttons, filters, marks or texts", async () => {
  const { h } = await overview();
  const page = PAGE25();
  const app = APP25();
  for (const word of [/btn-ov-approve-ready/, /btn-sel-approve/, /id="btn-approve"/, /btn-mark-review/, /ov-filter-aprovadas/, /ov-filter-nao_aprovadas/]) {
    assert.doesNotMatch(page, word);
  }
  assert.doesNotMatch(app, /submitApproval|sendApproval|ovApprove|approve-ready|Amostra 10%|\/approval"/);
  const visible = page.replace(/<!--[\s\S]*?-->/g, "").replace(/<[^>]+>/g, " ");
  assert.doesNotMatch(visible, /[Aa]provar|[Aa]provad|Precisa revisar|Amostra/);
  assert.equal(h.approvals.length, 0);
});

test("F25: a list that fails to load says so and offers to try again", async () => {
  let fail = true;
  const { h, srv } = await overview({}, ovData, {
    overview: () => (fail ? { status: 400, body: { erro: "Não foi possível concluir a operação solicitada." } } : null),
  });
  assert.equal(hasClass(h, "ov-error"), false);
  assert.match(h.el("ov-error-text").textContent, /Não foi possível/);
  assert.equal(srv.lists().length, 1, "it does not keep asking by itself");
  fail = false;
  await h.el("btn-ov-retry").emit("click");
  await settle();
  assert.equal(hasClass(h, "ov-error"), true);
  assert.equal(cellIds(h).length, 9);
});

test("F25: a late list from the previous filter never replaces the current one", async () => {
  const late = deferred();
  let hold = false;
  const { h } = await overview({}, ovData, {
    overview: (e) => (hold && e.q.filtro === "aprovadas" ? late.promise : null),
  });
  hold = true;
  await h.el("ov-filter-aprovadas").emit("click");
  await settle();
  await h.el("ov-filter-falhas").emit("click");
  await settle();
  assert.deepEqual(cellIds(h), ["x1"]);
  late.resolve({ status: 200, body: { total_filtrado: 1, itens: [{ id: "p5", nome: "p5.jpg", legivel: true, avisos_pendentes: [], revisao: 1, miniatura: "/m" }] } });
  await settle();
  assert.deepEqual(cellIds(h), ["x1"]);
});

/* ---- gravação automática do ajuste da foto ---- */
async function benchOn(id = "p3", over = {}) {
  const made = await overview({}, ovData, over);
  await cellOf(made.h, id).emit("dblclick");
  await settle();
  return made;
}

test("F25: letting go of a control saves it by itself, once, and X is never held back", async () => {
  const { h } = await benchOn("p3");
  h.el("ctrl-exposure").value = "0.4";
  await h.el("ctrl-exposure").emit("input");
  h.el("ctrl-exposure").value = "0.8";
  await h.el("ctrl-exposure").emit("input");
  await settle();
  assert.equal(saves(h).length, 0, "nothing is written while she is still dragging");
  assert.equal(h.el("status-banner").textContent, "", "no line telling her to save");
  await h.el("ctrl-exposure").emit("change");
  assert.equal(h.el("autosave-status").textContent, "Guardando…");
  await settle();
  assert.deepEqual(saves(h).map((b) => [b.path, b.body]), [
    ["/api/sessions/s/photos/p3/autosave", { controls: { exposure_ev: 0.8 }, chave: "exposure_ev", recipe_revision_id: 1, resposta: "curta" }],
  ]);
  assert.equal(h.el("autosave-status").textContent, "Ajustes guardados");
  assert.equal(h.bodies.filter((b) => /\/controls$/.test(b.path)).length, 0);
  assert.equal(h.el("ctrl-exposure").value, "0.8", "the control stays where she left it");
  assert.equal(h.el("btn-undo").disabled, false);
  assert.match(textsOf(h.el("step2-photo-badges")).join(" "), /Ajuste só nesta foto/);
  await sleep(160);
  await settle();
  assert.equal(h.drafts.at(-1).body.controls.exposure_ev, 0.8, "she sees the photo with the new value");
  await h.key("x");
  assert.equal(h.approvals.length, 0);
});

test("F26: an X pressed right after letting go waits for the save and leaves out the saved photo", async () => {
  const { h, srv } = await benchOn("p3");
  await slide(h, "shadows", 30);
  h.el("ctrl-shadows").value = "40";
  await h.el("ctrl-shadows").emit("input");
  await h.el("ctrl-shadows").emit("change");
  await h.key("x");
  await sleep(200);
  await settle();
  assert.equal(saves(h).length, 2);
  assert.deepEqual(saves(h)[1].body, { controls: { shadows: 0.4 }, chave: "shadows", recipe_revision_id: 101, resposta: "curta" });
  assert.deepEqual(srv.of(/photos\/p3\/left-out$/)[0].body, { fora: true, recipe_revision_id: 102 });
});

test("F25: saves go one at a time, each with the revision the previous one returned", async () => {
  const gates = [deferred(), deferred()];
  let n = 0;
  const { h } = await benchOn("p3", { "photos/p3/autosave": () => gates[n++].promise.then(() => null) });
  await slide(h, "exposure", 0.5);
  await slide(h, "highlights", -20);
  assert.equal(saves(h).length, 1, "the second waits for the first");
  gates[0].resolve();
  await settle();
  assert.equal(saves(h).length, 2);
  assert.equal(saves(h)[1].body.recipe_revision_id, 101);
  assert.deepEqual(saves(h)[1].body.controls, { highlights: 0.2 }, "Realces keeps the sign of the slider");
  assert.equal(h.el("autosave-status").textContent, "Guardando…");
  gates[1].resolve();
  await settle();
  assert.equal(h.el("autosave-status").textContent, "Ajustes guardados");
});

test("F25: changing photo while a save is on its way never loses it and never crosses photos", async () => {
  const gate = deferred();
  const { h } = await benchOn("p1", { "photos/p1/autosave": () => gate.promise.then(() => null) });
  await slide(h, "exposure", 1.2);
  await stripGo(h, "p2");
  await settle();
  assert.equal(h.el("ctrl-exposure").value, "0.5", "the other photo shows its own values");
  await slide(h, "shadows", 25);
  assert.equal(saves(h).length, 1);
  gate.resolve();
  await settle();
  assert.deepEqual(saves(h).map((b) => [b.path.split("/photos/")[1], b.body.controls, b.body.recipe_revision_id]), [
    ["p1/autosave", { exposure_ev: 1.2 }, 1],
    ["p2/autosave", { shadows: 0.25 }, 2],
  ]);
  assert.equal(h.el("ctrl-exposure").value, "0.5", "the late answer of the first photo does not touch the screen of the second");
  assert.equal(h.el("ctrl-shadows").value, "25");
  assert.equal(h.el("step2-photo-name").textContent, "p2.jpg");
  assert.equal(h.data.photos[0].controls.exposure_ev, 1.2);
  assert.equal(h.data.photos[1].controls.exposure_ev, 0.5);
  await stripGo(h, "p1");
  assert.equal(h.el("ctrl-exposure").value, "1.2", "back on the first photo, its saved value is there");
});

test("F25: a control moved but not let go is saved on its own photo when she changes photo or step", async () => {
  const { h } = await benchOn("p1");
  await slide(h, "exposure", 1.5, false);
  await slide(h, "blacks", -10, false);
  await stripGo(h, "p2");
  await sleep(160);
  await settle();
  assert.deepEqual(saves(h).map((b) => [b.path.split("/photos/")[1], b.body.controls]), [
    ["p1/autosave", { exposure_ev: 1.5, blacks: -0.1 }],
  ]);
  assert.equal(h.drafts.filter((d) => /\/preview\/p2$/.test(d.path)).length, 0, "the other photo never gets her draft");
  assert.equal(h.el("ctrl-exposure").value, "0.5");
  await slide(h, "whites", 12, false);
  await h.el("btn-bench-grid").emit("click");
  await settle();
  assert.deepEqual(saves(h).at(-1).body.controls, { whites: 0.12 });
  assert.match(saves(h).at(-1).path, /\/photos\/p2\/autosave$/);
  await cellOf(h, "p4").emit("dblclick");
  await settle();
  await slide(h, "temperature", 9, false);
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.match(saves(h).at(-1).path, /\/photos\/p4\/autosave$/);
  assert.deepEqual(stripCurrent(h), ["p7"]);
  assert.equal(h.bodies.filter((b) => /\/(controls|apply)$/.test(b.path)).length, 0, "nothing is applied to the group by itself");
});

test("F25: black and white, zero all and the double click on a name are saved too", async () => {
  const { h } = await benchOn("p3");
  await h.el("btn-bw-toggle").emit("click");
  await settle();
  assert.deepEqual(saves(h).at(-1).body.controls, { bw: true });
  assert.equal(saves(h).at(-1).body.chave, "bw");
  await slide(h, "exposure", 1);
  await h.el("lbl-exposure").emit("dblclick");
  await settle();
  assert.deepEqual(saves(h).at(-1).body.controls, { exposure_ev: 0 });
  await h.el("btn-reset-controls").emit("click");
  await settle();
  assert.deepEqual(saves(h).at(-1).body.controls, { exposure_ev: 0, highlights: 0, shadows: 0, whites: 0, blacks: 0, contrast: 0, temperature: 0, tint: 0, vibrance: 0, bw: false });
  assert.equal(saves(h).at(-1).body.chave, "zerar");
});

test("F25: Undo waits for the save on its way and undoes that step", async () => {
  const gate = deferred();
  const { h } = await benchOn("p3", { "photos/p3/autosave": () => gate.promise.then(() => null) });
  await slide(h, "exposure", 0.7);
  await keyWith(h, "z", { ctrlKey: true });
  assert.equal(h.calls.filter((p) => p.endsWith("/undo")).length, 0, "not before the save is in");
  gate.resolve();
  await settle();
  assert.equal(h.calls.filter((p) => p.endsWith("/undo")).length, 1);
  assert.ok(h.calls.findIndex((p) => p.endsWith("/autosave")) < h.calls.findIndex((p) => p.endsWith("/undo")));
  await h.el("btn-undo").emit("click");
  await settle();
  assert.equal(h.calls.filter((p) => p.endsWith("/undo")).length, 2);
});

test("F25: a photo that changed elsewhere is reloaded instead of saved over, and a failed save is said", async () => {
  let stale = true;
  const { h } = await benchOn("p3", {
    "photos/p3/autosave": () => {
      if (!stale) return null;
      stale = false;
      h.data.photos[2].recipe_revision_id = 50;
      h.data.photos[2].controls = { exposure_ev: -0.3 };
      return { status: 409, body: { erro: "A foto mudou. Recarregue a página." } };
    },
  });
  await slide(h, "exposure", 0.9);
  assert.equal(saves(h).length, 1);
  assert.match(h.el("status-banner").textContent, /mudou/);
  assert.equal(h.el("ctrl-exposure").value, "-0.3", "she sees the photo as it really is now");
  assert.match(h.el("autosave-status").textContent, /guardado sozinho/);
  await slide(h, "exposure", 0.2);
  assert.equal(saves(h).at(-1).body.recipe_revision_id, 50);

  const bad = await benchOn("p3", { "photos/p3/autosave": () => ({ status: 400, body: { erro: "Os valores dos ajustes são inválidos." } }) });
  await slide(bad.h, "exposure", 0.9);
  assert.equal(bad.h.el("status-banner").textContent, "Os valores dos ajustes são inválidos.");
  assert.match(bad.h.el("autosave-status").textContent, /não conseguiu guardar/);
  bad.h.netFail(true);
  await slide(bad.h, "exposure", 1);
  assert.match(bad.h.el("status-banner").textContent, /Não foi possível falar com o programa/);
});

test("F25: Só esta foto and Aplicar a este grupo keep a clear meaning with the automatic save", async () => {
  const { h } = await benchOn("p3");
  await slide(h, "exposure", 0.6);
  await h.el("btn-apply-single").emit("click");
  await settle();
  assert.equal(h.bodies.filter((b) => /\/controls$/.test(b.path)).length, 0, "already saved on this photo: nothing to write again");
  assert.match(h.el("status-banner").textContent, /já estão guardados/);
  await stripGo(h, "p1");
  await h.el("btn-apply-single").emit("click");
  await settle();
  assert.equal(h.bodies.filter((b) => /\/controls$/.test(b.path)).length, 1, "an untouched photo can still be set apart from the group");
  let seen = null;
  h.group(async (route, body) => {
    seen = { route, body };
    return { status: 200, body: adaptPreview() };
  });
  await slide(h, "shadows", 10);
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(seen.route, "preview-apply");
  assert.equal(seen.body.controls.shadows, 0.1);
  assert.ok(h.calls.findIndex((p) => /p1\/autosave$/.test(p)) < h.calls.findIndex((p) => /preview-apply$/.test(p)));
  const foot = PAGE25().split('id="step2-actions"')[1].split("</aside>")[0];
  assert.match(foot, /id="autosave-status"[^>]*role="status"/);
});

test("F25: the line asking to save before approving is gone", () => {
  const all = APP25() + PAGE25();
  assert.doesNotMatch(all, /Salve os ajustes/);
  assert.doesNotMatch(all, /antes de aprovar ou revisar\.[^"]*grupo/);
  assert.doesNotMatch(APP25(), /Salve os ajustes e tente novamente/);
});

test("F25: from the folder to the recording without opening a single group", async () => {
  const h = harness();
  ovData(h);
  const srv = l05Server(h);
  await settle();
  h.el("folder-input").value = "/fotos/evento";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  const before = h.calls.length;
  await h.el("btn-go-step2").emit("click");
  await settle();
  assert.equal(cellIds(h).length, 9);
  assert.equal(h.el("btn-ov-export").textContent, "Ir para Gravar (7 fotos)", "no approval step on the way");
  await h.el("btn-ov-export").emit("click");
  await settle();
  assert.equal(hasClass(h, "step-4"), false);
  assert.equal(hasClass(h, "step-2"), true);
  const made = h.calls.slice(before);
  assert.equal(made.filter((p) => /\/preview\/|\/groups\/|\/photos\//.test(p)).length, 0, `she never had to open a photo or a group: ${made.join(" ")}`);
  assert.ok(srv.log.every((e) => e.route !== "overview" || e.method === "GET"));
  assert.ok(made.every((p) => p.includes("/sessions/s2/") || p === "/api/sessions"), `everything went to the folder she opened: ${made.join(" ")}`);
});

test("F25: opening another folder forgets the selection, the filter and the old list", async () => {
  const { h, srv } = await overview();
  await h.el("ov-filter-falhas").emit("click");
  await settle();
  await cellClick(h, "x1");
  h.el("folder-input").value = "/fotos/outra";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  assert.equal(hasClass(h, "selection-bar"), true);
  assert.equal(h.el("ov-filter-todas").getAttribute("aria-pressed"), "true");
  assert.equal(srv.lists().at(-1).q.filtro, "todas");
  assert.equal(cellIds(h).length, 9);
});

test("F25: arrows move in the grid and never act while she types", async () => {
  const { h } = await overview({}, manyPhotos(300));
  await cellClick(h, "q0");
  const perRow = cells(h).filter((c) => c.style.top === cells(h)[0].style.top).length;
  await h.key("ArrowRight");
  assert.deepEqual(cellsWith(h, "current"), ["q1"]);
  assert.deepEqual(picked(h), ["q1"]);
  await h.key("ArrowDown");
  assert.deepEqual(cellsWith(h, "current"), [`q${1 + perRow}`]);
  await h.key("ArrowUp");
  await h.key("ArrowLeft");
  await h.key("ArrowLeft");
  assert.deepEqual(cellsWith(h, "current"), ["q0"]);
  await h.key("ArrowRight", { tagName: "INPUT", type: "range" });
  assert.deepEqual(cellsWith(h, "current"), ["q0"]);
  await h.key("a");
  await h.key("r");
  assert.equal(h.approvals.length, 0, "A and R belong to the open photo, not to the grid");
});

test("F25: the grid lives inside the window and its words are plain", () => {
  const css = CSS25();
  assert.match(css, /OVERVIEW-UI-BEGIN/);
  assert.ok(/\.ov-grid\s*\{[^}]*overflow-y:\s*auto/.test(css));
  assert.ok(/\.overview\s*\{[^}]*min-height:\s*0/.test(css));
  assert.ok(/\.ov-cell\.selected\s*\{/.test(css) && /\.ov-cell\.current\s*\{/.test(css));
  const html = PAGE25();
  assert.match(html, /<section[^>]*id="overview"/);
  assert.ok(html.indexOf('id="overview"') > html.indexOf('id="step-2"') && html.indexOf('id="overview"') < html.indexOf('id="step2-bench"'));
  assert.match(html, /id="ov-grid"[^>]*role="listbox"[^>]*aria-multiselectable="true"/);
  for (const id of ["step-1", "step-2", "step-3", "step-4"]) assert.ok(html.includes(`id="${id}"`));
  const part = "<x" + html.split('id="overview"')[1].split('id="step2-bench"')[0] + "<x" + html.split('id="selection-bar"')[1].split("</section>")[0] + "<x" + html.split('id="bulk-result"')[1].split("</section>")[0];
  const visible = part.replace(/<[^>]+>/g, " ") + (part.match(/(?:aria-label|title|placeholder)="[^"]*"/g) || []).join(" ");
  const bad = /filmstrip|thumbnail|\bslot\b|virtual|\bcache\b|\bjson\b|\bapi\b|\btoken\b|scroll|layout|sidebar|toggle|default|autosave|overview|\bgrid\b|\bbatch\b|\bundo\b/i;
  assert.doesNotMatch(visible, bad);
  for (const word of [/Grade/, /Foto/, /\(G\)/, /\(E\)/, /Falhas de leitura/, /Fora da gravação/, /Fotos parecidas/, /Todas/, /Tamanho/]) assert.match(visible, word);
  const js = APP25();
  const code = js.split("OVERVIEW-UI-BEGIN")[1].split("OVERVIEW-UI-END")[0] + js.split("AUTOSAVE-UI-BEGIN")[1].split("AUTOSAVE-UI-END")[0];
  const strings = (code.match(/"(?:[^"\\\n]|\\.)*"/g) || []).filter((t) => /\s/.test(t) && t.length >= 10).join(" ");
  assert.ok(strings.length > 300);
  assert.doesNotMatch(strings, bad);
  assert.ok(!js.includes("confirm(") && !js.includes("alert("));
});

test("F25: redoing the automatic edit asks first, shows it is working and can be undone", async () => {
  const gate = deferred();
  const { h, srv } = await overview({}, ovData, {
    "redo-automatic": () =>
      gate.promise.then(() => {
        h.data.summary = { ...h.data.summary, can_undo: true };
        return { status: 200, body: { mudadas: 3, preservadas: 5, sem_leitura: 1, texto: "A edição automática foi refeita em 3 fotos.", state: h.data } };
      }),
  });
  const button = h.el("btn-ov-redo-auto");
  assert.match(PAGE25(), /id="btn-ov-redo-auto"[^>]*>\s*Refazer a edição automática das fotos sem ajuste à mão/);
  await button.emit("click");
  await settle();
  assert.equal(srv.of(/^redo-automatic$/).length, 0, "nothing happens before she confirms");
  assert.equal(hasClass(h, "group-modal"), false);
  assert.match(modalText(h), /não mexeu/);
  assert.match(modalText(h), /ficam como estão/);
  assert.match(modalText(h), /Desfazer/);
  const working = h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.deepEqual(srv.of(/^redo-automatic$/).map((e) => [e.method, e.body]), [["POST", {}]]);
  assert.equal(button.disabled, true);
  assert.equal(button.textContent, "Refazendo…");
  await button.emit("click");
  await settle();
  assert.equal(hasClass(h, "group-modal"), true, "a second click while it works does nothing");
  gate.resolve();
  await working;
  await settle();
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, "Refazer a edição automática das fotos sem ajuste à mão");
  assert.equal(h.el("bulk-result-text").textContent, "A edição automática foi refeita em 3 fotos.");
  assert.equal(hasClass(h, "bulk-result"), false);
  await h.el("btn-bulk-undo").emit("click");
  await settle();
  assert.equal(h.calls.filter((p) => p.endsWith("/undo")).length, 1);

  const bad = await overview({}, ovData, {
    "redo-automatic": () => ({ status: 400, body: { erro: "Não encontrei a pasta das fotos deste ensaio. Ela pode ter mudado de lugar." } }),
  });
  await bad.h.el("btn-ov-redo-auto").emit("click");
  await settle();
  await bad.h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.match(bad.h.el("status-banner").textContent, /Não encontrei a pasta/);
  assert.equal(bad.h.el("btn-ov-redo-auto").disabled, false);
  assert.equal(hasClass(bad.h, "bulk-result"), true);
});
/* OVERVIEW-TESTS-END */

/* INTEG-TESTS-BEGIN (L05 integração): pontas entre a bancada (F23), os avisos (F24) e a visão geral (F25) */
const GONE_FOLDER = "Não encontrei a pasta das fotos deste ensaio. Ela pode ter mudado de lugar.";
const HARD_LIGHT_TEXT = "O programa não conseguiu medir bem a luz do assunto nesta foto, então clareou com cuidado.";
const stepLabels = (html) =>
  [...html.matchAll(/class="step-btn[^"]*" data-step="(\d)"[^>]*>([^<]+)</g)].map((m) => m[2].trim());

test("L05: the three steps are called Fotos, Editar as fotos and Gravar everywhere", () => {
  const html = PAGE25();
  assert.deepEqual(stepLabels(html), ["1. Fotos", "2. Editar as fotos", "3. Gravar"]);
  for (const id of ["step-1", "step-2", "step-3", "step-4"]) assert.ok(html.includes(`id="${id}"`));
  assert.match(html, /id="btn-go-step2"[^>]*>\s*Continuar para 2\. Editar as fotos/);
  const words = html.replace(/<!--[\s\S]*?-->/g, "") + APP25();
  assert.doesNotMatch(words, /Ajustar luzes|Revisar avisos|4\. Exportar|1\. Escolher pasta/);
  assert.doesNotMatch(words, /\bno passo [1-4]\b|\bao passo [1-4]\b/i, "steps are called by their names");
});


test("L05: the overview offers to read again every photo that failed, and says what happened", async () => {
  let answer = null;
  const { h, srv } = await overview({}, ovData, { "retry-read": () => answer() });
  const button = h.el("btn-ov-retry-read");
  assert.equal(hasClass(h, "btn-ov-retry-read"), false);
  assert.equal(button.textContent, "Tentar novamente");
  answer = () => ({ status: 200, body: { lidas: 0, continuam: 1, texto: "1 foto continua sem leitura: confira se o arquivo abre no computador.", state: h.data } });
  await button.emit("click");
  await settle();
  assert.deepEqual(srv.of(/^retry-read$/).map((e) => [e.method, e.body]), [["POST", {}]]);
  assert.match(h.el("bulk-result-text").textContent, /1 foto continua sem leitura/);
  assert.equal(hasClass(h, "bulk-result"), false);
  assert.equal(hasClass(h, "btn-bulk-undo"), true, "reading again is not something to undo");
  answer = () => {
    Object.assign(h.data.photos[8], { readable: true, group_id: "g3", alerts: [], avisos_pendentes: [] });
    h.data.groups[2].member_ids.push("x1");
    return { status: 200, body: { lidas: 1, continuam: 0, texto: "1 foto voltou a ser lida.", state: h.data } };
  };
  await button.emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "1 foto voltou a ser lida.");
  assert.equal(hasClass(h, "btn-ov-retry-read"), true, "nothing left to read again");
  assert.equal(hasClass(h, "attention-indicator"), true);
  const two = await overview({}, (hh) => {
    ovData(hh);
    hh.data.photos.push({ id: "x2", filename: "x2.jpg", readable: false, group_id: null, controls: {}, alerts: ["Falha de leitura"], avisos_pendentes: ["Falha de leitura"], recipe_revision_id: null });
  }, { "retry-read": () => ({ status: 400, body: { erro: GONE_FOLDER } }) });
  assert.equal(two.h.el("btn-ov-retry-read").textContent, "Tentar novamente (2)");
  await two.h.el("btn-ov-retry-read").emit("click");
  await settle();
  assert.equal(two.h.el("status-banner").textContent, GONE_FOLDER);
  assert.equal(two.h.el("btn-ov-retry-read").disabled, false);
  assert.equal(hasClass(two.h, "origin-notice"), false, "the place to show where the folder is opens by itself");
});



test("L05: photos that changed while the program was working are counted for her, in the selection and in the group", async () => {
  const { h } = await overview({}, ovData, {
    "selection/apply": () => ({ status: 200, body: { modo: "adaptar", alteradas: 1, mudaram_no_meio: 2, texto: "1 foto ajustada.", state: h.data } }),
  });
  await cellClick(h, "p3");
  await cellClick(h, "p4", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "1 foto ajustada. 2 fotos mudaram enquanto o programa calculava e ficaram como estão.");
  const told = await overview({}, ovData, {
    "selection/apply": () => ({ status: 200, body: { alteradas: 1, mudaram_no_meio: 1, texto: "1 foto ajustada. 1 foto mudou enquanto o programa calculava e ficou como está.", state: told.h.data } }),
  });
  await cellClick(told.h, "p3");
  await cellClick(told.h, "p4", { ctrlKey: true });
  await told.h.el("btn-sel-apply").emit("click");
  await settle();
  await told.h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(told.h.el("bulk-result-text").textContent, "1 foto ajustada. 1 foto mudou enquanto o programa calculava e ficou como está.", "never said twice");
  const grp = await benchOn("p3");
  grp.h.group(async (route) =>
    route === "preview-apply"
      ? { status: 200, body: adaptPreview() }
      : { status: 200, body: { texto: "2 fotos ajustadas pela referência.", mudaram_no_meio: 1, no_limite: 0, state: grp.h.data } });
  await grp.h.el("btn-apply-group").emit("click");
  await settle();
  await grp.h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(grp.h.el("status-banner").textContent, "2 fotos ajustadas pela referência. 1 foto mudou enquanto o programa calculava e ficou como está.");
});

test("L05: with the photo folder away, an adjustment stays on the screen, the save line says why and tries again when she moves", async () => {
  let away = true;
  const { h } = await benchOn("p3", {
    "photos/p3/autosave": () => (away ? { status: 400, body: { erro: GONE_FOLDER } } : null),
  });
  await slide(h, "exposure", 0.9);
  assert.equal(h.el("ctrl-exposure").value, "0.9", "what she did stays on the screen");
  assert.equal(h.el("status-banner").textContent, GONE_FOLDER);
  assert.match(h.el("autosave-status").textContent, /não conseguiu guardar/);
  assert.match(h.el("autosave-status").textContent, /Não encontrei a pasta das fotos/);
  assert.match(h.el("autosave-status").textContent, /tenta de novo/);
  assert.equal(hasClass(h, "autosave-status", "autosave-failed"), true);
  assert.equal(hasClass(h, "origin-notice"), false, "she is shown where to say the folder is now");
  assert.match(h.el("origin-text").textContent, /Não encontrei a pasta/);
  assert.equal(h.el("step2-photo-name").textContent, "p3.jpg");
  await h.key("x");
  await sleep(200);
  await settle();
  assert.equal(h.approvals.length, 0);
  assert.match(h.el("status-banner").textContent, /não foi guardado/, "an unsaved adjustment is never left behind by X");
  away = false;
  await slide(h, "shadows", 20);
  assert.deepEqual(saves(h).at(-1).body.controls, { exposure_ev: 0.9, shadows: 0.2 }, "the one that failed goes with the next");
  assert.equal(saves(h).at(-1).body.chave, "varios");
  assert.equal(h.el("autosave-status").textContent, "Ajustes guardados");
  assert.equal(hasClass(h, "autosave-status", "autosave-failed"), false);
  assert.equal(h.data.photos[2].controls.exposure_ev, 0.9);
  assert.equal(hasClass(h, "origin-notice"), true, "the folder answered again: the notice goes away by itself");
});

test("L05: the original picture that went missing comes back with the revision the photo has now", async () => {
  const { h } = await benchOn("p3", {
    "photos/p3/autosave": () => ({
      status: 200,
      body: { gravou: true, fundiu: false, photo: { ...h.data.photos[2], recipe_revision_id: 777, is_exception: true }, summary: h.data.summary, groups: h.data.groups },
    }),
  });
  h.mode("fail");
  await slide(h, "exposure", 0.4, false);
  await sleep(200);
  await settle();
  assert.equal(h.el("img-before").src, "", "the failed picture cleared both sides");
  h.mode("ok");
  await slide(h, "exposure", 0.6);
  await sleep(200);
  await settle();
  /* TELA-RAPIDA: the original no longer changes with the revision and is kept in the page, so
     it comes back without a new request; any request made after the failure uses 777. */
  const asked = h.calls.filter((p) => /\/preview\/p3\?variant=before/.test(p));
  assert.ok(asked.slice(1).every((p) => /rev=777$/.test(p)), "never the revision the photo had when she started moving");
  assert.match(h.el("img-before").src, /^blob:/);
});

test("L05: an adjustment that could not be saved is tried once more when she leaves the photo", async () => {
  let fail = true;
  const { h } = await benchOn("p3", {
    "photos/p3/autosave": () => (fail ? { status: 400, body: { erro: GONE_FOLDER } } : null),
  });
  await slide(h, "exposure", 0.9);
  fail = false;
  await stripGo(h, "p1");
  await settle();
  assert.equal(saves(h).length, 2);
  assert.match(saves(h)[1].path, /\/photos\/p3\/autosave$/);
  assert.deepEqual(saves(h)[1].body.controls, { exposure_ev: 0.9 });
  assert.equal(h.data.photos[2].controls.exposure_ev, 0.9);
  assert.equal(h.el("step2-photo-name").textContent, "p1.jpg");
});

test("L05: with the folder away, applying to the selection and fixing an alert refuse in plain words and lose nothing", async () => {
  const { h, srv } = await overview({}, ovData, {
    "selection/preview-apply": () => ({ status: 400, body: { erro: GONE_FOLDER } }),
  });
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(h.el("status-banner").textContent, GONE_FOLDER);
  assert.deepEqual(picked(h), ["p2", "p3"]);
  assert.equal(srv.of(/^selection\/apply$/).length, 0);
  assert.equal(hasClass(h, "origin-notice"), false);
});



test("L05: every Desfazer on the screen is off when there is nothing to undo", async () => {
  const { h } = await overview({}, ovData, {
    "redo-automatic": () => ({ status: 200, body: { mudadas: 0, preservadas: 9, sem_leitura: 0, texto: "Nenhuma foto precisou mudar.", state: h.data } }),
  });
  assert.equal(h.el("btn-undo").disabled, true);
  await h.el("btn-ov-redo-auto").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "Nenhuma foto precisou mudar.");
  assert.equal(h.el("btn-bulk-undo").disabled, true, "nothing was written, so nothing to undo");
  assert.equal(h.el("btn-undo").disabled, true);
  await cellClick(h, "p2");
  await h.el("btn-sel-leave").emit("click");
  await settle();
  assert.equal(h.el("btn-bulk-undo").disabled, false);
  assert.equal(hasClass(h, "btn-bulk-undo"), false);
  assert.equal(h.el("btn-undo").disabled, false);
});

test("L05: the guide of the overview names the way: look, fix what she wants, record", async () => {
  const start = await overview();
  assert.match(start.h.el("ov-guide").textContent, /dois cliques/);
  assert.match(start.h.el("ov-guide").textContent, /olhe as fotos, corrija o que quiser/);
  assert.match(start.h.el("ov-guide").textContent, /grave/);
  const none = await overview({}, (hh) => {
    ovData(hh);
    hh.data.photos = hh.data.photos.filter((p) => !p.readable);
    hh.data.groups = [];
  });
  assert.equal(none.h.el("ov-summary").textContent, "O programa não conseguiu ler a foto. Confira se a pasta das fotos está ligada e tente ler de novo.");
  assert.equal(none.h.el("btn-ov-retry-read").textContent, "Tentar novamente");
  assert.equal(none.h.el("ov-guide").textContent, "", "nothing to record: no guide for the way on");
  assert.equal(hasClass(none.h, "btn-ov-export"), true);
  const done = await overview({}, (hh) => {
    ovData(hh);
    hh.data.photos = hh.data.photos.filter((p) => p.id !== "x1" && p.id !== "p1");
    hh.data.groups[0].member_ids = ["p2", "p3"];
  });
  assert.equal(hasClass(done.h, "btn-ov-export", "btn-primary"), true);
  assert.equal(done.h.el("btn-ov-export").textContent, "Ir para Gravar (6 fotos)");
});

test("L05: shortcuts and help are up to date, nothing asks her to save the light, and the selection bar is short", () => {
  const html = PAGE25();
  const js = APP25();
  const strip = html.split('id="filmstrip-bar"')[1].split("</section>")[0].replace(/<[^>]+>/g, " ");
  for (const word of [/← →|[Ss]etas/, /Espaço/, /\bR\b[^·]*cortar e girar/, /\bX\b[^·]*não gravar/, /\bG\b[^·]*grade/, /Ctrl\+Z/]) assert.match(strip, word);
  assert.doesNotMatch(strip, /aprovar|revisar/i);
  const grid = html.split('id="overview"')[1].split('id="step2-bench"')[0];
  const gridWords = grid.replace(/<[^>]+>/g, " ") + (grid.match(/title="[^"]*"/g) || []).join(" ");
  for (const word of [/\(G\)/, /\(E\)/, /Enter/, /[Ss]etas/, /Shift/, /Ctrl/, /⌘/, /Dois cliques/]) assert.match(gridWords, word);
  assert.match(html, /id="btn-undo"[^>]*title="[^"]*Ctrl\+Z[^"]*⌘Z/);
  assert.doesNotMatch(js, /Ajuste salvo|guarde ou desfaça|Salve os ajustes|[Ss]alve (a|o) (luz|ajuste)/);
  const light = html.split('id="sec-light"')[1].split("<!-- CROP-UI-BEGIN")[0] + html.split('id="step2-actions"')[1].split("</aside>")[0];
  assert.doesNotMatch(light.replace(/<[^>]+>/g, " "), /[Ss]alv/);
  assert.doesNotMatch(html + js, /Unir grupos|unir os grupos|btn-merge/i);
  const bar = html.split('id="selection-bar"')[1].split("</section>")[0];
  const buttons = [...bar.matchAll(/<button[^>]*id="(btn-sel-[a-z]+)"([^>]*)>([^<]*)</g)];
  assert.equal(buttons.length, 4);
  for (const b of buttons) assert.match(b[2], /title="[^"]{20,}"/, `${b[1]} explains itself on hover`);
  const labels = buttons.map((b) => b[3].trim());
  assert.deepEqual(labels, ["Selecionar o grupo", "Aplicar os ajustes da foto atual às selecionadas", "Não gravar", "Limpar (Esc)"]);
  assert.ok(labels.join("").length <= 90, "short enough for one line on a small screen");
  assert.match(CSS25(), /\.selection-bar\s*\{[^}]*flex-wrap:\s*nowrap/);
  const ids = html.match(/\sid="[^"]+"/g) || [];
  assert.equal(new Set(ids).size, ids.length, "no id is used twice");
});

test("L05: the confirmation button says what it is going to do, and the source photo is named as staying", async () => {
  const { h } = await overview();
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(h.el("btn-modal-confirm").textContent, "Aplicar às selecionadas");
  assert.match(modalText(h), /Os ajustes vêm da foto p2\.jpg, que fica como está\./);
  await h.el("btn-modal-cancel").emit("click");
  await h.el("btn-ov-redo-auto").emit("click");
  await settle();
  assert.equal(h.el("btn-modal-confirm").textContent, "Refazer a edição automática");
  await h.el("btn-modal-cancel").emit("click");
  await cellOf(h, "p3").emit("dblclick");
  await settle();
  h.group(async () => ({ status: 200, body: adaptPreview() }));
  await h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(h.el("btn-modal-confirm").textContent, "Confirmar aplicação", "the other confirmations keep their words");
});

test("L05: photos marked on the grid do not stay marked, out of sight, when she opens one photo", async () => {
  const { h } = await overview();
  await cellClick(h, "p2");
  await cellClick(h, "p4", { shiftKey: true });
  assert.equal(hasClass(h, "selection-bar"), false);
  await h.step.emit("click");
  await settle();
  assert.equal(hasClass(h, "step-2"), false);
  assert.equal(hasClass(h, "selection-bar"), true, "one photo open starts with nothing marked");
});
/* INTEG-TESTS-END */

/* DELIVER-TESTS-BEGIN (L05/F23): steps 1 and 4 fit the window, the main button never scrolls away */
const DELIVER_PAGE = () => fs.readFileSync("fotolote/static/index.html", "utf8");
const DELIVER_CSS = () => readStatic("styles.css");
const STEP4_HTML = () => DELIVER_PAGE().split('id="step-4"')[1].split("<!-- SELECAO-INICIO")[0];
const STEP1_HTML = () => DELIVER_PAGE().split('id="step-1"')[1].split("<!-- PASSO 2")[0];
const cssRule = (selector) => {
  const at = DELIVER_CSS().indexOf(`\n${selector} {`);
  assert.ok(at >= 0, `no rule for ${selector}`);
  return DELIVER_CSS().slice(at).split("}")[0];
};
const EXPORT_SECTIONS = ["sec-export-types", "sec-export-sign", "sec-export-later"];
const OLD_STEP1_IDS =
  "folder-form folder-input-help folder-input btn-pick-folder btn-open-folder folder-pick-note session-summary-box sum-readable sum-groups sum-failures export-done-notice btn-export-view-result btn-go-step2";
const OLD_STEP4_IDS =
  "exp-torecord exp-leftout export-empty-notice export-form export-dest-input btn-pick-export-dest export-pick-note export-dest-help export-dest-estimate export-extras export-extra-1 export-extra-1-dest btn-pick-extra-1 export-extra-1-note export-extra-1-type export-extra-1-help export-extra-1-print-row export-extra-1-print export-extra-1-warn export-extra-1-estimate btn-remove-extra-1 export-extra-2 export-extra-2-dest btn-pick-extra-2 export-extra-2-note export-extra-2-type export-extra-2-help export-extra-2-print-row export-extra-2-print export-extra-2-warn export-extra-2-estimate btn-remove-extra-2 export-extra-3 export-extra-3-dest btn-pick-extra-3 export-extra-3-note export-extra-3-type export-extra-3-help export-extra-3-print-row export-extra-3-print export-extra-3-warn export-extra-3-estimate btn-remove-extra-3 btn-add-dest export-profile-title btn-profile-pen btn-profile-banlek btn-profile-prova btn-profile-impressao export-profile-help export-print-row chk-print export-print-help export-creator-input export-copyright-input btn-export-check btn-export-start btn-export-queue export-queue-message export-start-hint export-estimate export-message export-progress-box export-progress-title export-progress export-progress-fill export-progress-text export-dest-list export-reason export-progress-actions btn-export-pause btn-export-resume btn-export-cancel export-cancel-confirm export-cancel-question btn-export-cancel-no btn-export-cancel-yes export-result export-failures";

test("Gravar: no id of steps 1 and 4 went away with the new layout, and each stays in its step", () => {
  const ids = (part) => (part.match(/\sid="[^"]+"/g) || []).map((x) => x.trim().slice(4, -1));
  const step1 = ids(STEP1_HTML());
  const step4 = ids(STEP4_HTML());
  for (const id of OLD_STEP1_IDS.split(" ")) assert.ok(step1.includes(id), `${id} left step 1`);
  for (const id of OLD_STEP4_IDS.split(" ")) assert.ok(step4.includes(id), `${id} left step 4`);
});

test("Gravar: the main button lives in a footer that never scrolls, with progress and result beside it", () => {
  const step = STEP4_HTML();
  assert.match(DELIVER_PAGE(), /<section[^>]*id="step-4"[^>]*class="[^"]*\bdeliver\b/);
  const side = step.split('id="export-side"')[1].split("</aside>")[0];
  assert.match(step, /<footer[^>]*id="export-footer"[^>]*class="[^"]*\bpanel-footer\b/);
  const footer = side.split('id="export-footer"')[1].split("</footer>")[0];
  assert.match(footer, /id="btn-export-start"[^>]*>\s*Gravar as fotos\s*</);
  assert.match(footer, /id="btn-export-check"/);
  assert.match(footer, /id="export-start-hint"/);
  const body = side.split('id="export-footer"')[0];
  for (const id of ["export-summary-text", "export-summary-out", "export-summary-dests", "exp-torecord",
    "export-empty-notice", "export-estimate", "export-message", "export-progress-box", "export-result"])
    assert.ok(body.includes(`id="${id}"`), `${id} is not in the fixed column, above the button`);
  const left = step.split('id="export-side"')[0];
  for (const id of ["export-dest-input", "btn-add-dest", "btn-profile-pen", "btn-profile-banlek"])
    assert.ok(left.includes(`id="${id}"`), `${id} is not in the left column`);
  assert.match(cssRule(".step-panel.deliver"), /overflow:\s*hidden/);
  assert.match(cssRule(".deliver-left"), /overflow-y:\s*auto/);
  assert.match(cssRule(".deliver-side-body"), /overflow-y:\s*auto/);
  assert.match(cssRule(".deliver-right"), /flex-direction:\s*column/);
  assert.doesNotMatch(cssRule(".panel-footer"), /overflow|position/);
});

test("Gravar: the less used options are sections that start closed, each with its controls inside", () => {
  const step = STEP4_HTML();
  const inside = {
    "sec-export-types": ["btn-profile-prova", "btn-profile-impressao", "chk-print", "export-profile-help"],
    "sec-export-sign": ["export-creator-input", "export-copyright-input"],
    "sec-export-later": ["btn-export-queue", "export-queue-message"],
  };
  for (const id of EXPORT_SECTIONS) {
    assert.match(step, new RegExp(`<details[^>]*id="${id}"(?![^>]*\\bopen\\b)[^>]*class="[^"]*\\bpanel-section\\b`));
    const part = step.split(`id="${id}"`)[1].split("</details>")[0];
    assert.match(part, new RegExp(`<summary>[^<]+<span[^>]*id="${id}-state"[^>]*class="[^"]*\\bhidden\\b`));
    for (const child of inside[id]) assert.ok(part.includes(`id="${child}"`), `${child} is not in ${id}`);
  }
  assert.match(step, /Prova para a cliente e impressão/);
  assert.match(step, /Assinatura nas fotos \(opcional\)/);
  assert.match(step, /Gravar mais tarde/);
  assert.ok(step.indexOf('id="sec-export-types"') < step.indexOf('id="export-side"'));
});

test("Gravar: with nothing set the sections stay closed and say nothing", async () => {
  const h = harness();
  await ready(h);
  await fillDest(h);
  for (const id of EXPORT_SECTIONS) {
    assert.notEqual(h.el(id).open, true, `${id} opened with nothing in it`);
    assert.equal(hasClass(h, `${id}-state`), true);
  }
});

test("Gravar: a section opens by itself when something in it is on, so nothing stays on out of sight", async () => {
  const saved = harness({ storage: { "fotolote.nome-fotografa": "Maria" } });
  await ready(saved);
  assert.equal(saved.el("sec-export-sign").open, true);
  assert.equal(hasClass(saved, "sec-export-sign-state"), false);
  assert.notEqual(saved.el("sec-export-types").open, true);

  const proof = harness();
  const back = twoStatus("pausada", "pausada");
  back.destinos[0] = { ...back.destinos[0], perfil: "prova", rotulo: "Prova com marca" };
  proof.api(async () => ({ status: 200, body: back }));
  await ready(proof);
  assert.equal(proof.el("btn-profile-prova").getAttribute("aria-pressed"), "true");
  assert.equal(proof.el("sec-export-types").open, true, "a recording brought back with a type kept in the section");

  const print = harness();
  await ready(print);
  print.el("chk-print").checked = true;
  await print.el("chk-print").emit("change");
  assert.equal(print.el("sec-export-types").open, true);
  assert.equal(hasClass(print, "sec-export-types-state"), false);
  print.el("sec-export-types").open = false;
  await fillDest(print);
  assert.equal(print.el("sec-export-types").open, false, "she closed it: it is not forced open at every change");
  assert.equal(hasClass(print, "sec-export-types-state"), false, "but the title keeps saying it is in use");
  await print.el("btn-profile-prova").emit("click");
  assert.equal(hasClass(print, "sec-export-types-state"), false);
  await print.el("btn-profile-pen").emit("click");
  print.el("chk-print").checked = false;
  await print.el("chk-print").emit("change");
  assert.equal(hasClass(print, "sec-export-types-state"), true);
  await print.el("btn-profile-impressao").emit("click");
  assert.equal(print.el("sec-export-types").open, true, "turned on again: opens again");
});

test("Gravar: the queue section opens when this session is already waiting in the queue", async () => {
  const waiting = qBody({ entradas: [qEntry(1, "aguardando", { sessao: "s" })] });
  const h = harness({ queue: queueOf(waiting) });
  await ready(h);
  assert.equal(h.el("sec-export-later").open, true);
  assert.equal(hasClass(h, "sec-export-later-state"), false);
  const other = harness({ queue: queueOf(qBody({ entradas: [qEntry(1, "aguardando")] })) });
  await ready(other);
  assert.notEqual(other.el("sec-export-later").open, true, "another session in the queue is not this one");
  const done = harness({ queue: queueOf(qBody({ entradas: [qEntry(1, "pronta", { sessao: "s" })] })) });
  await ready(done);
  assert.notEqual(done.el("sec-export-later").open, true);
});

test("Gravar: the summary says in words what will be recorded, what stays out and why, and where it goes", async () => {
  const h = harness();
  await settle();
  h.data.summary = { total_photos: 18, to_record_photos: 15, left_out_photos: 2, read_failures: 1 };
  await h.goStep4();
  assert.equal(h.el("export-summary-text").textContent, "15 fotos serão gravadas.");
  assert.equal(
    h.el("export-summary-out").textContent,
    "3 ficam de fora: 2 que você deixou de fora e 1 que o programa não conseguiu ler.",
  );
  assert.equal(h.el("btn-export-start").textContent, "Gravar as 15 fotos");
  assert.deepEqual(textsOf(h.el("export-summary-dests")), ["Pen Drive: falta escolher a pasta."]);
  await fillDest(h, "/Volumes/PEN/prontas");
  await addRow(h, "/Volumes/PEN/provas", "prova");
  assert.deepEqual(textsOf(h.el("export-summary-dests")), [
    "Pen Drive: /Volumes/PEN/prontas",
    "Prova com marca: /Volumes/PEN/provas",
  ]);
  await addRow(h);
  assert.equal(textsOf(h.el("export-summary-dests"))[2], "Pen Drive: falta escolher a pasta.");

  h.data.summary = { total_photos: 1, to_record_photos: 1, left_out_photos: 0, read_failures: 0 };
  await h.goStep4();
  assert.equal(h.el("export-summary-text").textContent, "1 foto será gravada.");
  assert.equal(h.el("btn-export-start").textContent, "Gravar a foto");
  assert.equal(h.el("export-summary-out").textContent, "Nenhuma foto fica de fora.");
  h.data.summary = { total_photos: 3, to_record_photos: 2, left_out_photos: 1, read_failures: 0 };
  await h.goStep4();
  assert.equal(h.el("export-summary-out").textContent, "1 fica de fora: 1 que você deixou de fora.");
  h.data.summary = { total_photos: 2, to_record_photos: 0, left_out_photos: 0, read_failures: 2 };
  await h.goStep4();
  assert.equal(h.el("export-summary-text").textContent, "", "the notice says it once");
  assert.equal(
    h.el("export-summary-out").textContent,
    "2 ficam de fora: 2 que o programa não conseguiu ler.",
  );
  assert.match(h.el("export-empty-why").textContent, /ficaram de fora ou não puderam ser lidas/);
  assert.doesNotMatch(h.el("export-empty-why").textContent, /aprov/i);
  h.data.summary = { to_record_photos: 2 };
  await h.goStep4();
  assert.equal(h.el("export-summary-out").textContent, "", "no total, no guess");
});

test("Fotos: the folder and the way forward come first", () => {
  const step = STEP1_HTML();
  assert.match(DELIVER_PAGE(), /<section[^>]*id="step-1"[^>]*class="[^"]*\bstart\b/);
  const order = ["btn-pick-folder", "btn-open-folder", "btn-go-step2", "sum-readable"].map((id) => step.indexOf(`id="${id}"`));
  assert.deepEqual([...order].sort((a, b) => a - b), order, "choose the folder, go on, numbers");
  assert.match(step, /As fotos originais nunca são alteradas\./);
  assert.match(STEP4_HTML(), /As fotos originais nunca são alteradas\./);
  assert.match(STEP4_HTML(), /Nunca escolha a pasta das fotos originais\./);
});
test("Gravar: while it records, pause and cancel sit in the fixed footer and the recap makes room for the progress", async () => {
  const side = STEP4_HTML().split('id="export-side"')[1].split("</aside>")[0];
  const footer = side.split('id="export-footer"')[1].split("</footer>")[0];
  for (const id of ["export-progress-actions", "btn-export-pause", "btn-export-resume", "btn-export-cancel", "export-cancel-confirm"])
    assert.ok(footer.includes(`id="${id}"`), `${id} can scroll out of sight`);
  assert.match(DELIVER_CSS(), /\.deliver-right\.recording \.summary-grid,\s*\.deliver-right\.recording \.deliver-dests \{\s*display:\s*none/);
  const h = harness();
  await ready(h);
  assert.equal(hasClass(h, "export-side", "recording"), false);
  h.api(async (path) => (path.endsWith("/estimate") ? { status: 200, body: fits } : { status: 202, body: running(0, 2) }));
  await fillDest(h);
  await h.el("btn-export-start").emit("click");
  await settle();
  assert.equal(hasClass(h, "export-side", "recording"), true);
  assert.equal(hasClass(h, "btn-export-pause"), false);
  h.api(async () => ({ status: 200, body: { ...running(2, 0), estado: "concluida" } }));
  await h.tick();
  assert.equal(hasClass(h, "export-side", "recording"), false, "done: the recap is back beside the result");
  assert.match(h.el("export-result").textContent, /^Pronto! 2 fotos gravadas\./);
});
/* DELIVER-TESTS-END */

/* L05-REPAIR-TESTS-BEGIN: regressions found by the independent review of the L05 screens */
const winEmit = async (h, name, ev = {}) => {
  for (const f of h.listeners[name] || []) await f({ target: { tagName: "BODY" }, preventDefault() {}, ...ev });
  await settle();
};
const keyOn = async (h, key, target, extra = {}) => {
  const ev = { key, code: key === " " ? "Space" : "", target, prevented: false, preventDefault() { ev.prevented = true; }, ...extra };
  for (const f of h.listeners.keydown || []) f(ev);
  await settle();
  return ev;
};
const autosavePosts = (h) => h.fetchLog.filter((c) => /\/autosave$/.test(c.path));

test("REPARO 1b: 'Só esta foto' and 'Copiar para as selecionadas' act on the photo she was on, never on the next one", async () => {
  const gate = deferred();
  const { h } = await benchOn("p3", { "photos/p3/autosave": async () => { await gate.promise; return null; } });
  h.data.photos.push({ id: "p9", filename: "p9.jpg", readable: true, group_id: "g", controls: {}, alerts: [], recipe_revision_id: 1 });
  h.data.groups[0].member_ids.push("p9");
  await slide(h, "exposure", 0.6);
  const click = h.el("btn-apply-single").emit("click");
  await h.key("ArrowRight");
  assert.equal(h.el("step2-photo-name").textContent, "p9.jpg");
  gate.resolve();
  await click;
  await settle();
  assert.equal(h.bodies.filter((b) => /\/photos\/p9\/controls$/.test(b.path)).length, 0, "the next photo is never written with the controls of the other");
});

test("REPARO 2: a control moved with the mouse gives the keyboard back; with Tab the arrows stay on the control", async () => {
  const { h } = await benchOn("p3");
  await winEmit(h, "pointerdown");
  await slide(h, "exposure", 0.4);
  assert.ok(h.blurLog.includes("ctrl-exposure"), "after the mouse lets go, the arrows change photo again");
  h.el("chk-side-by-side").checked = false;
  await h.el("chk-side-by-side").emit("change");
  assert.ok(h.blurLog.includes("chk-side-by-side"));
  h.blurLog.length = 0;
  await h.key("Tab");
  await slide(h, "exposure", 0.45);
  assert.deepEqual(h.blurLog, [], "who walks with Tab keeps the control, to use the arrows on it");
  const grid = await overview();
  await winEmit(grid.h, "pointerdown");
  grid.h.el("ov-group").value = "g2";
  await grid.h.el("ov-group").emit("change");
  await settle();
  assert.ok(grid.h.blurLog.includes("ov-group"));
});

test("REPARO 3: two photos whose save failed are both kept, both said and both tried again", async () => {
  const { h } = await benchOn("p2");
  h.netFail(true);
  await slide(h, "exposure", 0.9);
  await h.key("ArrowRight");
  assert.equal(h.el("step2-photo-name").textContent, "p3.jpg");
  await slide(h, "shadows", 30);
  const line = () => h.el("autosave-status").textContent;
  assert.match(line(), /2 fotos/);
  assert.match(line(), /ainda não guardado/);
  assert.doesNotMatch(line(), /Ajustes guardados/);
  assert.equal(hasClass(h, "autosave-status", "autosave-failed"), true);
  h.netFail(false);
  await slide(h, "whites", 10);
  await settle();
  const p2 = h.data.photos.find((p) => p.id === "p2");
  const p3 = h.data.photos.find((p) => p.id === "p3");
  assert.equal(p2.controls.exposure_ev, 0.9, "the first photo was not lost");
  assert.equal(p3.controls.shadows, 0.3);
  assert.equal(p3.controls.whites, 0.1);
  assert.equal(line(), "Ajustes guardados");
  assert.equal(hasClass(h, "autosave-status", "autosave-failed"), false);
});

test("REPARO 3: when the connection comes back the pending adjustments go by themselves, and a failed save never reads 'guardados'", async () => {
  const { h } = await benchOn("p2");
  h.netFail(true);
  await slide(h, "exposure", 0.9);
  await h.key("ArrowRight");
  await settle();
  assert.match(h.el("autosave-status").textContent, /1 foto está com ajuste ainda não guardado/);
  assert.doesNotMatch(h.el("autosave-status").textContent, /Ajustes guardados/);
  h.netFail(false);
  await winEmit(h, "online");
  await settle();
  assert.equal(h.data.photos.find((p) => p.id === "p2").controls.exposure_ev, 0.9);
  assert.equal(h.el("autosave-status").textContent, "Ajustes guardados");
});

test("REPARO 4: photos marked and no longer in sight are unmarked when the filter or the group changes, and she is told", async () => {
  const { h } = await overview();
  await cellClick(h, "p1");
  await cellClick(h, "p3", { shiftKey: true });
  assert.deepEqual(picked(h), ["p1", "p2", "p3"]);
  await h.el("ov-filter-fora").emit("click");
  await settle();
  assert.deepEqual(picked(h), []);
  assert.equal(hasClass(h, "selection-bar"), true);
  assert.match(h.el("status-banner").textContent, /3 fotos .*desmarcadas/);
  await h.el("ov-filter-todas").emit("click");
  await settle();
  await cellClick(h, "p4");
  await cellClick(h, "p5", { ctrlKey: true });
  h.el("ov-group").value = "g";
  await h.el("ov-group").emit("change");
  await settle();
  assert.deepEqual(picked(h), []);
});

test("REPARO 5: copying to the marked photos is refused while the last adjustment of the source photo is not saved", async () => {
  const { h, srv } = await benchOn("p2");
  await stripThumbs(h).find((t) => t.attrs["data-photo"] === "p3").emit("click", { ctrlKey: true });
  await settle();
  h.netFail(true);
  await slide(h, "exposure", 1.2);
  h.netFail(false);
  let away = true;
  h.extra(((inner) => inner)(null));
  const again = l05Server(h, { "photos/p2/autosave": () => (away ? { status: 400, body: { erro: "Os valores dos ajustes são inválidos." } } : null) });
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(again.of(/^selection\//).length + srv.of(/^selection\//).length, 0, "old values never travel in silence");
  assert.match(h.el("status-banner").textContent, /p2\.jpg/);
  assert.match(h.el("status-banner").textContent, /ainda não foi guardado/);
  assert.equal(hasClass(h, "group-modal"), true);
  away = false;
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(again.of(/^selection\/preview-apply$/).length, 1, "once it is saved the copy goes on");
});


test("REPARO 7: adjustments still waiting go out when the page is closed, and every save survives the closing", async () => {
  const gate = deferred();
  const { h } = await benchOn("p3", { "photos/p3/autosave": async () => { await gate.promise; return null; } });
  await slide(h, "exposure", 0.5);
  await slide(h, "shadows", 20);
  await slide(h, "whites", 10, false);
  assert.equal(autosavePosts(h).length, 1, "one is on its way, the others wait");
  assert.equal(autosavePosts(h)[0].keepalive, true);
  await winEmit(h, "pagehide");
  const sent = autosavePosts(h);
  assert.equal(sent.length, 2, "what waited goes in one request for the photo");
  assert.equal(sent[1].keepalive, true);
  assert.match(sent[1].path, /\/photos\/p3\/autosave$/);
  const body = JSON.parse(sent[1].body);
  assert.deepEqual(body.controls, { shadows: 0.2, whites: 0.1 });
  assert.equal(body.recipe_revision_id, undefined, "the save on its way changes the revision: this one does not depend on it");
  gate.resolve();
  await settle();
  assert.equal(autosavePosts(h).length, 2, "nothing is sent twice");
});

test("REPARO 7: closing the program first sends what she had not let go of", async () => {
  const { h } = await benchOn("p3");
  h.misc(async () => ({ status: 200, body: {} }));
  await slide(h, "exposure", 0.7, false);
  await h.el("btn-close-app").emit("click");
  await h.el("btn-close-yes").emit("click");
  await settle();
  assert.equal(saves(h).length, 1);
  assert.ok(h.calls.findIndex((p) => p.endsWith("/autosave")) < h.calls.indexOf("/api/shutdown"));
});

test("REPARO 8: the confirmation holds the focus, turns the rest off and gives the focus back", async () => {
  const { h, srv } = await overview();
  h.el("btn-ov-redo-auto").focus();
  await h.el("btn-ov-redo-auto").emit("click");
  await settle();
  assert.equal(hasClass(h, "group-modal"), false);
  assert.equal(h.focusLog.at(-1), "btn-modal-cancel", "the safe button has the focus");
  assert.equal(h.el("app-main").inert, true);
  assert.equal(h.el("app-top").inert, true);
  assert.equal(h.el("app-main").getAttribute("aria-hidden"), "true");
  const tab = await keyOn(h, "Tab", h.el("btn-modal-confirm"));
  assert.equal(tab.prevented, true);
  assert.equal(h.focusLog.at(-1), "btn-modal-cancel", "Tab goes round inside the window");
  await keyOn(h, "Tab", h.el("btn-modal-cancel"), { shiftKey: true });
  assert.equal(h.focusLog.at(-1), "btn-modal-confirm");
  const before = srv.log.length;
  await keyOn(h, "a", { tagName: "BODY" });
  await keyOn(h, "ArrowRight", { tagName: "BODY" });
  await keyOn(h, "g", { tagName: "BODY" });
  assert.equal(srv.log.length, before, "no shortcut acts behind the window");
  await keyOn(h, "Escape", h.el("btn-modal-cancel"));
  assert.equal(hasClass(h, "group-modal"), true);
  assert.equal(h.el("app-main").inert, false);
  assert.equal(h.el("app-main").getAttribute("aria-hidden"), "false");
  assert.equal(h.focusLog.at(-1), "btn-ov-redo-auto", "the focus goes back to where she was");
  assert.equal(srv.of(/^redo-automatic$/).length, 0);
  assert.match(PAGE25(), /<header[^>]*id="app-top"/);
  assert.match(PAGE25(), /<main[^>]*id="app-main"/);
});

test("REPARO 9: Space and Enter on a focused button, link or field belong to it, not to the shortcuts", async () => {
  const { h } = await benchOn("p3");
  const side = () => h.el("step2-stage").classList.contains("side-by-side");
  assert.equal(side(), true);
  for (const tagName of ["BUTTON", "SUMMARY", "A", "SELECT", "INPUT"]) {
    const ev = await keyOn(h, " ", { tagName, type: "range" });
    assert.equal(ev.prevented, false, tagName);
    assert.equal(side(), true, `${tagName}: Space did not flip before and after`);
  }
  await keyOn(h, " ", { tagName: "BODY" });
  assert.equal(side(), false, "with nothing focused the shortcut still works");
  const grid = await overview();
  await cellClick(grid.h, "p3");
  const enter = await keyOn(grid.h, "Enter", { tagName: "BUTTON" });
  assert.equal(enter.prevented, false);
  assert.equal(hasClass(grid.h, "step2-bench"), true, "Enter on a button does not open the photo");
  await keyOn(grid.h, "Enter", { tagName: "DIV" });
  assert.equal(hasClass(grid.h, "step2-bench"), false);
});

test("REPARO 10: applying to the group names the photo, holds the photo while it calculates and counts in good Portuguese", async () => {
  const h = harness();
  const gate = deferred();
  await f21(h, async (kind) => {
    if (kind !== "preview-apply") return null;
    await gate.promise;
    return adaptPreview({ preserved_exceptions: 1 });
  });
  const click = h.el("btn-apply-group").emit("click");
  await settle();
  assert.equal(h.el("btn-apply-group").textContent, "Calculando…");
  await h.key("ArrowRight");
  assert.equal(h.el("step2-photo-name").textContent, "p1", "the photo does not change while the program calculates");
  assert.match(h.el("status-banner").textContent, /Aguarde/);
  gate.resolve();
  await click;
  await settle();
  const t = modalText(h);
  assert.match(t, /Os ajustes vêm da foto p1\./);
  assert.doesNotMatch(t, /que está aberta agora/);
  assert.match(t, /1 foto que você ajustou à mão fica como está\./);
  assert.doesNotMatch(t, /As 1 fotos/);
  await h.el("btn-modal-cancel").emit("click");
  await h.key("ArrowRight");
  assert.equal(h.el("step2-photo-name").textContent, "p2", "afterwards the arrows work again");

  const copy = harness();
  await f21(copy, async (kind) => (kind === "preview-apply" ? { status: 200, body: { will_update: 1, total_in_group: 2, preserved_exceptions: 3 } } : null));
  copy.el("apply-mode-copiar").checked = true;
  await copy.el("apply-mode-copiar").emit("change");
  await copy.el("btn-apply-group").emit("click");
  await settle();
  assert.match(modalText(copy), /aplicados em 1 das 2 fotos deste grupo\./);
  assert.match(modalText(copy), /3 fotos que você ajustou à mão ficam como estão\./);
  assert.match(modalText(copy), /Os ajustes vêm da foto p1\./);
});

test("REPARO 12: the failed-save line at the top goes away when the save works", async () => {
  const { h } = await benchOn("p2");
  h.netFail(true);
  await slide(h, "exposure", 0.9);
  assert.match(h.el("status-banner").textContent, /Não foi possível falar com o programa/);
  h.netFail(false);
  await slide(h, "exposure", 0.8);
  assert.equal(h.el("status-banner").textContent, "", "the reason is gone, so is the line");
});

test("REPARO 14: while the grid is being scrolled fast no small picture is asked for; they come when it stops", async () => {
  const { h } = await overview({}, manyPhotos(600));
  const imgs = () => cells(h).map((c) => nodes(c).find((n) => n.tagName === "IMG")).filter(Boolean);
  assert.ok(imgs().every((i) => i.src), "standing still, the pictures are asked for at once");
  const first = new Set(imgs());
  for (const top of [900, 1800, 2700]) {
    h.el("ov-grid").scrollTop = top;
    await h.el("ov-grid").emit("scroll");
    await settle();
    const fresh = imgs().filter((i) => !first.has(i));
    assert.ok(fresh.length > 0);
    assert.ok(fresh.every((i) => !i.src), "cells that fly past ask for nothing");
  }
  await sleep(220);
  await settle();
  assert.ok(imgs().every((i) => /thumb\?rev=/.test(i.src)), "at rest, what is on screen gets its picture");
});

test("REPARO 15: holding the arrow does not ask for a big picture per photo, and the one left behind is cancelled", async () => {
  const h = await bench(2, {}, manyPhotos(30));
  h.el("chk-side-by-side").checked = false;
  await h.el("chk-side-by-side").emit("change");
  await settle();
  /* TELA-RAPIDA: the next photo is now fetched ahead, quietly and without a way to call it off.
     Only the requests of the bench itself (they carry one) are counted, and the next photo is
     changed first so its adjusted picture must still be asked (its original was fetched ahead). */
  const previews = () => h.fetchLog.filter((c) => /\/preview\//.test(c.path) && c.signal);
  h.data.photos[1].recipe_revision_id = 2;
  const start = previews().length;
  await h.key("ArrowRight");
  assert.equal(previews().length, start + 1, "one press shows the photo at once (the original was ready)");
  const single = previews().at(-1);
  for (let i = 0; i < 8; i += 1) await keyOn(h, "ArrowRight", { tagName: "BODY" }, { repeat: true });
  assert.equal(previews().length, start + 1, "while the key is held no big picture is asked for");
  assert.equal(single.signal && single.signal.aborted, true, "the picture of the photo left behind is cancelled");
  await sleep(180);
  await settle();
  assert.equal(previews().length, start + 3, "when she stops, only the photo she stopped on is asked for");
  assert.match(previews().at(-1).path, new RegExp(`/preview/${stripCurrent(h)[0]}\\?`));
  assert.notEqual(stripCurrent(h)[0], single.path.match(/preview\/([^?]+)/)[1]);
});

test("REPARO 16/17: the way of copying in the selection bar is its own, and the count says the source photo is in it", async () => {
  const { h, srv } = await overview();
  await cellClick(h, "p2");
  await cellClick(h, "p3", { ctrlKey: true });
  h.el("sel-apply-mode").value = "copiar";
  await h.el("sel-apply-mode").emit("change");
  assert.equal(h.el("apply-mode-adaptar").checked, true, "the choice of the group is not changed behind her back");
  assert.equal(h.el("apply-mode-copiar").checked, false);
  await h.el("btn-sel-apply").emit("click");
  await settle();
  assert.equal(srv.of(/^selection\/preview-apply$/)[0].body.modo, "copiar");
  assert.match(modalText(h), /Os ajustes vêm da foto p2\.jpg/);
});


test("REPARO 19/21: the legend of the marks is reachable by keyboard, and Ctrl+A marks every photo even from a slider", async () => {
  const html = PAGE25();
  for (const id of ["btn-legend-grid", "btn-legend-strip"])
    assert.match(html, new RegExp(`<button[^>]*id="${id}"[^>]*aria-expanded="false"[^>]*aria-controls="legend-pop"`));
  assert.match(html, /id="legend-pop"[^>]*class="[^"]*\bhidden\b/);
  const { h, srv } = await overview();
  h.el("legend-pop").classList.add("hidden");
  await h.el("btn-legend-grid").emit("click");
  assert.equal(hasClass(h, "legend-pop"), false);
  assert.equal(h.el("btn-legend-grid").getAttribute("aria-expanded"), "true");
  await h.el("btn-legend-grid").emit("click");
  assert.equal(hasClass(h, "legend-pop"), true);
  const ev = await keyOn(h, "a", { tagName: "INPUT", type: "range" }, { ctrlKey: true });
  assert.equal(ev.prevented, true);
  assert.equal(srv.of(/^overview$/).filter((e) => e.q.so_ids === "1").length, 1);
  const typed = await keyOn(h, "a", { tagName: "INPUT", type: "text" }, { ctrlKey: true });
  assert.equal(typed.prevented, false, "in a text field Ctrl+A stays with the text");
});

test("CLAREZA: the photo the adjustments come from is marked in the grid and named on the button", async () => {
  const { h } = await overview();
  await cellClick(h, "p2");
  const tag = (id) => nodes(cellOf(h, id)).filter((n) => /ov-cell-source/.test(n.className || "")).map((n) => n.textContent);
  assert.deepEqual(tag("p2"), [], "alone, there is nowhere to copy to");
  await cellClick(h, "p3", { ctrlKey: true });
  await cellClick(h, "p4", { ctrlKey: true });
  assert.deepEqual(tag("p2"), ["ajustes saem desta"]);
  assert.deepEqual(tag("p3"), []);
  assert.match(cellOf(h, "p2").className, /\bcurrent\b/);
  assert.equal(h.el("btn-sel-apply").textContent, "Copiar os ajustes de p2.jpg para as outras 2");
  assert.match(CSS25(), /\.ov-cell\.current\s*\{[^}]*outline:\s*2px/);
  assert.match(CSS25(), /\.ov-cell-source\s*\{/);
  await cellClick(h, "p2", { ctrlKey: true });
  assert.equal(h.el("btn-sel-apply").textContent, "Copiar os ajustes de p2.jpg para as 2 marcadas");
});

test("CLAREZA: a photo with its own adjustment says so, and 'Só esta foto' is only offered when it means something", async () => {
  const { h } = await benchOn("p3");
  assert.equal(hasClass(h, "btn-apply-single"), false);
  assert.equal(hasClass(h, "single-note"), true);
  await slide(h, "exposure", 0.6);
  assert.equal(hasClass(h, "btn-apply-single"), true, "touched: it already is on its own");
  assert.equal(hasClass(h, "single-note"), false);
  assert.match(h.el("single-note").textContent, /ajuste só dela/);
  assert.match(h.el("single-note").textContent, /Aplicar a este grupo/);
});

test("CLAREZA: the screen speaks as 'o programa', never in the first person", () => {
  /* The blocks of the ready-made models and of straightening are being rewritten elsewhere. */
  const cut = (text, from, to) => text.split(from)[0] + (text.split(to)[1] || "");
  const js = cut(cut(APP25(), "PRESETS-UI-BEGIN", "PRESETS-UI-END"), "GEOMETRY-UI-BEGIN", "GEOMETRY-UI-END");
  const said = (js.match(/"(?:[^"\\\n]|\\.)*"/g) || []).join("\n");
  const page = PAGE25().replace(/<[^>]+>/g, " ");
  for (const word of [/Não consegui/, /\beu (tento|calculava)\b/, /\b[Cc]lareei\b/]) {
    assert.doesNotMatch(said, word);
    assert.doesNotMatch(page, word);
  }
});
/* L05-REPAIR-TESTS-END */

/* VIEWER-ZOOM-TESTS-BEGIN (F26 visor): same scale and same centre on both sides, group opens on
   its first photo, the top banner leaves. */
const VW = 600,
  VH = 500;
function sizeViewer(h, { before = [1600, 1000], after = [1000, 1500], review = [1000, 1500] } = {}) {
  for (const vp of h.viewports) {
    vp.clientWidth = VW;
    vp.clientHeight = VH;
    vp.getBoundingClientRect = () => ({ left: 0, top: 0, width: VW, height: VH });
    vp.setPointerCapture = () => {};
  }
  const sizes = { "img-before": before, "img-after": after, "img-review": review };
  for (const [id, [w, hh]] of Object.entries(sizes)) {
    h.el(id).naturalWidth = w;
    h.el(id).naturalHeight = hh;
  }
}
async function loaded(h) {
  for (const id of ["img-before", "img-after", "img-review"]) await h.el(id).emit("load");
  await settle();
}
/* The drawn rectangle of one side: the before side is drawn by its wrapper. */
function drawn(h, side) {
  const box = h.el(side === "before" ? "geo-wrap" : side === "after" ? "img-after" : "img-review");
  const n = (v) => parseFloat(v);
  return {
    left: n(box.style.left),
    top: n(box.style.top),
    w: n(box.style.width),
    h: n(box.style.height),
  };
}
const centreOf = (r) => ({ x: (VW / 2 - r.left) / r.w, y: (VH / 2 - r.top) / r.h });
const vpOf = (h, pane) => h.viewports.find((v) => v.attrs["data-pane"] === pane);
async function viewerBench(sizes) {
  const h = await bench(2);
  sizeViewer(h, sizes);
  await loaded(h);
  return h;
}
async function setZoom(h, value) {
  h.el("zoom-range").value = String(value);
  await h.el("zoom-range").emit("input");
  await settle();
}
const near = (a, b, msg, eps = 0.6) => assert.ok(Math.abs(a - b) <= eps, `${msg}: ${a} vs ${b}`);

test("F26 viewer: fitted, each side shows its whole photo inside its pane without bars of other scale", async () => {
  const h = await viewerBench();
  const before = drawn(h, "before");
  const after = drawn(h, "after");
  near(before.w, 600, "landscape original fills the width");
  near(before.h, 375, "landscape original keeps its shape");
  near(after.h, 500, "portrait adjusted fills the height");
  near(after.w, 333.33, "portrait adjusted keeps its shape");
  near(before.left, 0, "centred");
  near(after.left, (VW - after.w) / 2, "centred");
});

test("F26 viewer: side by side at 300% both sides use the same scale and the same centre", async () => {
  const h = await viewerBench();
  const before0 = drawn(h, "before");
  const after0 = drawn(h, "after");
  await setZoom(h, 300);
  const before = drawn(h, "before");
  const after = drawn(h, "after");
  near(before.w / before0.w, 3, "original is three times its fit");
  near(after.w / after0.w, 3, "adjusted is three times its fit");
  assert.ok(before.w >= VW && before.h >= VH, "no bars on the original");
  assert.ok(after.w >= VW && after.h >= VH, "no bars on the adjusted");
  near(centreOf(before).x, 0.5, "same centre x", 0.001);
  near(centreOf(after).x, 0.5, "same centre x", 0.001);
  near(centreOf(before).y, centreOf(after).y, "same centre y", 0.001);
});

test("F26 viewer: a photo with turn or crop never leaves the original in another scale", async () => {
  const h = await viewerBench({ before: [1600, 1000], after: [900, 1400] });
  for (const z of [150, 220, 300]) {
    await setZoom(h, z);
    const b = drawn(h, "before");
    const a = drawn(h, "after");
    near(b.w / (600), z / 100, `original at ${z}%`, 0.01);
    near(a.h / (500), z / 100, `adjusted at ${z}%`, 0.01);
    assert.ok(b.w >= VW && b.h >= VH && a.h >= VH, `no bars at ${z}%`);
  }
});

test("F26 viewer: dragging one side moves the other by the same part of the photo", async () => {
  const h = await viewerBench();
  await setZoom(h, 300);
  const vp = vpOf(h, "after");
  await vp.emit("pointerdown", { clientX: 300, clientY: 250, pointerId: 1 });
  await vp.emit("pointermove", { clientX: 200, clientY: 200, pointerId: 1 });
  await vp.emit("pointerup", { clientX: 200, clientY: 200, pointerId: 1 });
  const cb = centreOf(drawn(h, "before"));
  const ca = centreOf(drawn(h, "after"));
  assert.ok(ca.x > 0.5 && ca.y > 0.5, "dragging left and up shows the lower right part");
  near(cb.x, ca.x, "same x", 0.001);
  near(cb.y, ca.y, "same y", 0.001);
  const w = drawn(h, "after").w;
  near((ca.x - 0.5) * w, 100, "moved by the drag", 0.6);
});

test("F26 viewer: the panning never opens a bar inside a zoomed photo", async () => {
  const h = await viewerBench();
  await setZoom(h, 200);
  const vp = vpOf(h, "after");
  await vp.emit("pointerdown", { clientX: 500, clientY: 450, pointerId: 1 });
  await vp.emit("pointermove", { clientX: -5000, clientY: -5000, pointerId: 1 });
  await vp.emit("pointerup", { clientX: -5000, clientY: -5000, pointerId: 1 });
  for (const side of ["before", "after"]) {
    const r = drawn(h, side);
    assert.ok(r.left + r.w >= VW - 0.5 && r.top + r.h >= VH - 0.5, `${side} still covers the pane`);
    assert.ok(r.left <= 0.5 && r.top <= 0.5, `${side} still covers the pane`);
  }
});

test("F26 viewer: the Fit and 100% buttons", async () => {
  const h = await viewerBench({ after: [800, 1200] });
  h.mode("pending");
  await h.el("btn-zoom-actual").emit("click");
  await settle();
  const a = drawn(h, "after");
  assert.ok(a.w > 800 && a.h > 1200, "100% of the detail picture is bigger than the screen picture");
  assert.ok(Number(h.el("zoom-range").value) > 240);
  await h.el("btn-zoom-reset").emit("click");
  await settle();
  near(drawn(h, "after").h, 500, "Fit shows the whole photo again");
  assert.equal(h.el("zoom-range").value, "100");
});

test("F26 viewer: a click toggles Fit and 100% at the clicked point, dragging does not", async () => {
  const h = await viewerBench({ after: [800, 1200] });
  const vp = vpOf(h, "after");
  const fit = drawn(h, "after");
  /* normalised point (0.6, 0.4) of the photo */
  const px = fit.left + 0.6 * fit.w;
  const py = fit.top + 0.4 * fit.h;
  await vp.emit("pointerdown", { clientX: px, clientY: py, pointerId: 1 });
  await vp.emit("pointerup", { clientX: px, clientY: py, pointerId: 1 });
  await settle();
  near(drawn(h, "after").w, 800, "zoomed to 100%");
  const c = centreOf(drawn(h, "after"));
  near(c.x, 0.6, "centred on the clicked point", 0.001);
  near(c.y, 0.4, "centred on the clicked point", 0.001);
  const cb = centreOf(drawn(h, "before"));
  near(cb.x, 0.6, "the original follows", 0.001);
  await vp.emit("pointerdown", { clientX: 300, clientY: 250, pointerId: 1 });
  await vp.emit("pointermove", { clientX: 250, clientY: 250, pointerId: 1 });
  await vp.emit("pointerup", { clientX: 250, clientY: 250, pointerId: 1 });
  assert.ok(drawn(h, "after").w > 700, "a drag is not a click");
  await vp.emit("pointerdown", { clientX: 300, clientY: 250, pointerId: 1 });
  await vp.emit("pointerup", { clientX: 300, clientY: 250, pointerId: 1 });
  await settle();
  near(drawn(h, "after").h, 500, "the next click goes back to Fit");
  assert.equal(vp.listeners.dblclick, undefined, "a double click does nothing else");
});

test("F26 viewer: only Ctrl or Cmd with the wheel zooms, the plain wheel is left alone", async () => {
  const h = await viewerBench();
  const vp = vpOf(h, "after");
  let stopped = 0;
  await vp.emit("wheel", { deltaY: -100, clientX: 300, clientY: 250, preventDefault: () => stopped++ });
  assert.equal(stopped, 0, "the plain wheel is not taken");
  assert.equal(h.el("zoom-range").value, "100");
  await vp.emit("wheel", { deltaY: -100, ctrlKey: true, clientX: 300, clientY: 250, preventDefault: () => stopped++ });
  assert.equal(stopped, 1);
  assert.ok(Number(h.el("zoom-range").value) > 100, "Ctrl and wheel zoom in");
  await vp.emit("wheel", { deltaY: -100, metaKey: true, clientX: 300, clientY: 250, preventDefault() {} });
  const z = Number(h.el("zoom-range").value);
  await vp.emit("wheel", { deltaY: 400, metaKey: true, clientX: 300, clientY: 250, preventDefault() {} });
  assert.ok(Number(h.el("zoom-range").value) < z, "Cmd and wheel zoom out");
  assert.ok(Number(h.el("zoom-range").value) >= 100);
});

test("F26 viewer: a new photo opens fitted and the single viewer follows the same rules", async () => {
  const h = await viewerBench();
  await setZoom(h, 250);
  await stripGo(h, "p2");
  await settle();
  await loaded(h);
  assert.equal(h.el("zoom-range").value, "100", "a new photo starts fitted");
  await h.step.emit("click");
  await settle();
  await loaded(h);
  await setZoom(h, 300);
  const r = drawn(h, "review");
  near(r.w / (333.33), 3, "review view at 300%", 0.01);
  const vp = vpOf(h, "review");
  await vp.emit("pointerdown", { clientX: 300, clientY: 250, pointerId: 1 });
  await vp.emit("pointermove", { clientX: 280, clientY: 250, pointerId: 1 });
  await vp.emit("pointerup", { clientX: 280, clientY: 250, pointerId: 1 });
  assert.ok(centreOf(drawn(h, "review")).x > 0.5);
});

test("F26 viewer: no stylesheet rule still fits the photo by its own shape once it is placed", async () => {
  const css = CSS23();
  assert.match(css, /VIEWER-ZOOM-BEGIN/);
  assert.match(css, /\.viewer-box\b/);
  assert.match(PAGE23(), /id="btn-zoom-actual"/);
});

/* Groups: always the first photo of the group. */
function refNotFirst(h) {
  benchData(h);
  h.data.groups[0].reference_source_id = "p3";
  h.data.groups[1].reference_source_id = "p5";
}
test("F26 groups: the Next group button opens the first photo, not the reference", async () => {
  const h = await bench(2, {}, refNotFirst);
  assert.deepEqual(stripCurrent(h), ["p1"], "step 2 opens on the first photo of the first group");
  h.el("filmstrip").scrollLeft = 300;
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p4"]);
  assert.equal(h.el("filmstrip").scrollLeft, 0, "the strip is back at the start");
  await h.el("btn-strip-group-prev").emit("click");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p1"]);
});

test("F26 groups: choosing a group in the left list opens its first photo", async () => {
  const h = await bench(2, {}, refNotFirst);
  await stripGo(h, "p3");
  await h.el("groups-list").children[1].emit("click");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p4"]);
  await h.el("groups-list").children[0].emit("click");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p1"]);
  assert.equal(h.el("step2-photo-name").textContent, "p1.jpg");
});

test("F26 groups: when the first photo cannot be read the first readable one opens", async () => {
  const h = await bench(2, {}, (hh) => {
    refNotFirst(hh);
    hh.data.photos[3].readable = false;
  });
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.deepEqual(stripCurrent(h), ["p5"]);
});

/* Top banner: it leaves. */
const bannerText = (h) => h.el("status-banner").textContent;
const bannerShown = (h) => !h.el("status-banner").classList.contains("hidden");
async function undoWith(h, fail) {
  h.data.summary.can_undo = true;
  h.netFail(Boolean(fail));
  await h.el("btn-undo").emit("click");
  await settle();
  h.netFail(false);
}
test("F26 banner: a message of information leaves by itself after a few seconds", async () => {
  const h = await bench(2);
  await undoWith(h, false);
  assert.match(bannerText(h), /desfeita/);
  assert.ok(bannerShown(h));
  await h.tick();
  assert.equal(bannerShown(h), false);
  assert.equal(bannerText(h), "");
});

test("F26 banner: an error stays until it is closed, with the x button", async () => {
  const h = await bench(2);
  await undoWith(h, true);
  assert.ok(bannerShown(h));
  const shown = bannerText(h);
  await h.tick();
  assert.ok(bannerShown(h), "an error does not expire");
  assert.equal(bannerText(h), shown);
  assert.match(PAGE23(), /id="btn-banner-close"/);
  await h.el("btn-banner-close").emit("click");
  assert.equal(bannerShown(h), false);
});

test("F26 banner: it leaves on a new photo, a new group and a new step", async () => {
  const h = await bench(2);
  await undoWith(h, true);
  await stripGo(h, "p2");
  await settle();
  assert.equal(bannerShown(h), false, "new photo");
  await undoWith(h, true);
  await h.el("btn-strip-group-next").emit("click");
  await settle();
  assert.equal(bannerShown(h), false, "new group");
  await undoWith(h, true);
  await h.step.emit("click");
  await settle();
  assert.equal(bannerShown(h), false, "new step");
});

test("F26 banner: a banner tied to a condition leaves when the condition ends", async () => {
  const h = await bench(2);
  h.el("ctrl-exposure").value = "1";
  await h.el("ctrl-exposure").emit("input");
  await settle();
  /* whatever message is held there, it has to be gone once the photo is settled and shown */
  await sleep(300);
  await h.tick();
  await settle();
  assert.equal(bannerShown(h), false);
});

/* ---- F26 visor, segunda parte: real scale with crop and turn, and the detail picture ---- */
async function geoBench(geometria, sizes) {
  const h = await bench(2, {}, (hh) => {
    benchData(hh);
    hh.data.photos[0].geometria = geometria;
  });
  sizeViewer(h, sizes);
  await loaded(h);
  return h;
}
const detailCalls = (h) => h.fetchLog.filter((c) => /[?&]size=detalhe/.test(c.path));
async function clickScenePoint(h, px, py) {
  h.mode("pending"); /* the detail is still on its way: the zoom is the one she asked for */
  const before = drawn(h, "before");
  const vp = vpOf(h, "before");
  const x = before.left + px * before.w;
  const y = before.top + py * before.h;
  await vp.emit("pointerdown", { clientX: x, clientY: y, pointerId: 1 });
  await vp.emit("pointerup", { clientX: x, clientY: y, pointerId: 1 });
  await settle();
}

test("F26 visor 2: with a crop both sides zoomed show the same detail at the same size on screen", async () => {
  /* original 1.6 x 1 units; the crop [0.25, 0.1, 0.75, 0.9] shows 0.8 x 0.8 units */
  const h = await geoBench(
    { rotate_deg: 0, crop: [0.25, 0.1, 0.75, 0.9], origem: "manual" },
    { before: [1600, 1000], after: [800, 800] },
  );
  const fitBefore = drawn(h, "before");
  const fitAfter = drawn(h, "after");
  near(fitBefore.w, 600, "the original still fits its pane");
  near(fitAfter.w, 500, "the cropped photo still fits its pane");
  near(fitAfter.h, 500, "the cropped photo still fits its pane");
  for (const z of [150, 200, 300]) {
    await setZoom(h, z);
    const b = drawn(h, "before");
    const a = drawn(h, "after");
    const perUnit = 625 * (z / 100); /* the cropped photo fitted: 600/0.8 and 500/0.8 -> 625 */
    near(b.w / 1.6, perUnit, `original, screen pixels per unit at ${z}%`, 0.05);
    near(a.w / 0.8, perUnit, `adjusted, screen pixels per unit at ${z}%`, 0.05);
    near(b.h / 1, perUnit, `original height at ${z}%`, 0.05);
    near(a.h / 0.8, perUnit, `adjusted height at ${z}%`, 0.05);
  }
});

test("F26 visor 2: with a crop the same scene point is at the centre of both panes", async () => {
  const h = await geoBench(
    { rotate_deg: 0, crop: [0.25, 0.1, 0.75, 0.9], origem: "manual" },
    { before: [1600, 1000], after: [800, 800] },
  );
  await clickScenePoint(h, 0.6, 0.4);
  const cb = centreOf(drawn(h, "before"));
  const ca = centreOf(drawn(h, "after"));
  near(cb.x, 0.6, "original centred on the clicked point", 0.001);
  near(cb.y, 0.4, "original centred on the clicked point", 0.001);
  /* scene (0.6, 0.4) is ((0.6-0.25)/0.5, (0.4-0.1)/0.8) = (0.7, 0.375) of the cropped photo */
  near(ca.x, 0.7, "adjusted shows the same point", 0.001);
  near(ca.y, 0.375, "adjusted shows the same point", 0.001);
  const b = drawn(h, "before");
  const a = drawn(h, "after");
  near(b.w / 1.6, a.w / 0.8, "same scale", 0.05);
  /* dragging the adjusted side moves the original by the same distance in screen pixels */
  const vp = vpOf(h, "after");
  const x0 = centreOf(drawn(h, "before")).x * drawn(h, "before").w;
  await vp.emit("pointerdown", { clientX: 300, clientY: 250, pointerId: 1 });
  await vp.emit("pointermove", { clientX: 240, clientY: 250, pointerId: 1 });
  await vp.emit("pointerup", { clientX: 240, clientY: 250, pointerId: 1 });
  const x1 = centreOf(drawn(h, "before")).x * drawn(h, "before").w;
  near(x1 - x0, 60, "the original moves 60 screen pixels like the adjusted", 0.5);
});

test("F26 visor 2: with a turn the centre follows the turned frame and the scale stays real", async () => {
  const deg = 10;
  const h = await geoBench(
    { rotate_deg: deg, crop: [0.5, 0.3, 0.9, 0.7], origem: "manual" },
    { before: [1600, 1000], after: [640, 400] },
  );
  /* crop centre in the turned canvas: (0.7 * 1.6, 0.5) units; the frame centre is (0.8, 0.5) */
  const c = Math.cos((deg * Math.PI) / 180);
  const s = Math.sin((deg * Math.PI) / 180);
  const dx = 0.7 * 1.6 - 0.8;
  const scene = { x: (0.8 + c * dx) / 1.6, y: 0.5 + -s * dx };
  await clickScenePoint(h, scene.x, scene.y);
  const ca = centreOf(drawn(h, "after"));
  near(ca.x, 0.5, "the crop centre is at the centre of the adjusted pane", 0.003);
  near(ca.y, 0.5, "the crop centre is at the centre of the adjusted pane", 0.003);
  const b = drawn(h, "before");
  const a = drawn(h, "after");
  near(b.w / 1.6, a.w / 0.64, "same scale although turned", 0.05);
  near(centreOf(b).x, scene.x, "the original is centred on the same point", 0.001);
});

test("F26 visor 2: a turn without a crop uses the largest straight rectangle", async () => {
  const deg = 10;
  const c = Math.cos((deg * Math.PI) / 180);
  const s = Math.sin((deg * Math.PI) / 180);
  const k = Math.min(1.6 / (1.6 * c + s), 1 / (1.6 * s + c));
  const h = await geoBench(
    { rotate_deg: deg, crop: null, origem: "manual" },
    { before: [1600, 1000], after: [Math.round(1600 * k), Math.round(1000 * k)] },
  );
  await setZoom(h, 200);
  const b = drawn(h, "before");
  const a = drawn(h, "after");
  near(b.w / 1.6, a.w / (1.6 * k), "same scale", 0.05);
});

test("F26 visor 2: without turn or crop the two sides keep the same relative zoom", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [1600, 1000] });
  await setZoom(h, 250);
  const b = drawn(h, "before");
  const a = drawn(h, "after");
  near(b.w, a.w, "same size", 0.05);
  near(b.w, 1500, "250% of the fit", 0.05);
});

test("F26 visor 2: zooming in asks once for the detail of both sides and swaps without moving", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [1600, 1000] });
  assert.equal(detailCalls(h).length, 0, "nothing big is asked while the photo is fitted");
  await setZoom(h, 200);
  await settle();
  const asked = detailCalls(h).map((c) => c.path.match(/variant=(\w+)/)[1]).sort();
  assert.deepEqual(asked, ["after", "before"]);
  for (const c of detailCalls(h)) assert.match(c.path, /\/preview\/p1\?variant=\w+&rev=1&size=detalhe$/);
  await setZoom(h, 300);
  await h.el("img-after").emit("load");
  await settle();
  assert.equal(detailCalls(h).length, 2, "zooming further does not ask again");
  /* the detail arrives: bigger pixels, same place and same size on screen */
  const before = { after: drawn(h, "after"), c: centreOf(drawn(h, "after")) };
  const src = h.el("img-after").src;
  h.el("img-after").naturalWidth = 2400;
  h.el("img-after").naturalHeight = 1500;
  h.el("img-before").naturalWidth = 2400;
  h.el("img-before").naturalHeight = 1500;
  await h.el("img-after").emit("load");
  await h.el("img-before").emit("load");
  await settle();
  const now = drawn(h, "after");
  near(now.w, before.after.w, "same size on screen", 0.05);
  near(centreOf(now).x, before.c.x, "same centre", 0.001);
  assert.equal(h.el("zoom-range").value, "300");
  assert.ok(src, "an image is on show while the detail is loaded");
});

test("F26 visor 2: the detail is asked only for the sides on show and at most two at once", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [1600, 1000] });
  h.mode("pending");
  await setZoom(h, 200);
  await settle();
  assert.equal(detailCalls(h).length, 2);
  assert.equal(h.pending.length, 2, "two requests in flight, never more");
  await setZoom(h, 250);
  await setZoom(h, 300);
  assert.equal(detailCalls(h).length, 2, "no extra request while they are in flight");
  assert.equal(h.el("viewer-detail-note").classList.contains("hidden"), false);
  assert.match(PAGE23(), /id="viewer-detail-note"[^>]*>carregando detalhe…</);
  h.mode("ok");
  for (const d of h.pending) d.resolve({ ok: true, blob: async () => ({}) });
  await settle();
  assert.equal(h.el("viewer-detail-note").classList.contains("hidden"), true);
});

test("F26 visor 2: going back to Fit or changing photo cancels the detail still on its way", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [1600, 1000] });
  h.mode("pending");
  await setZoom(h, 200);
  await settle();
  const first = detailCalls(h);
  assert.equal(first.length, 2);
  await h.el("btn-zoom-reset").emit("click");
  await settle();
  assert.ok(first.every((c) => c.signal && c.signal.aborted), "back to Fit cancels both");
  assert.equal(h.el("viewer-detail-note").classList.contains("hidden"), true);
  await setZoom(h, 200);
  await settle();
  const second = detailCalls(h).slice(2);
  assert.equal(second.length, 2, "zooming again asks again");
  await stripGo(h, "p2");
  await settle();
  assert.ok(second.every((c) => c.signal && c.signal.aborted), "a new photo cancels them");
  /* a late answer for the photo left behind is ignored */
  h.mode("ok");
  const src = h.el("img-after").src;
  for (const d of h.pending.slice(0, 4)) d.resolve({ ok: true, blob: async () => ({}) });
  await settle();
  assert.equal(h.el("img-after").src, src, "the late detail of the photo left behind is ignored");
  assert.equal(detailCalls(h).filter((c) => /preview\/p2\?/.test(c.path)).length, 0, "fitted: nothing asked");
});

test("F26 visor 2: 100% means one point of the detail picture per point of the screen", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [800, 1200] });
  h.mode("pending");
  await h.el("btn-zoom-actual").emit("click");
  await settle();
  assert.equal(detailCalls(h).length, 2, "100% asks for the detail");
  /* the detail arrives with its real size: 1600 x 2400 for the adjusted side */
  h.el("img-after").naturalWidth = 1600;
  h.el("img-after").naturalHeight = 2400;
  h.mode("ok");
  for (const d of h.pending) d.resolve({ ok: true, blob: async () => ({}) });
  await settle();
  near(drawn(h, "after").w, 1600, "one detail point per screen point", 1);
  near(drawn(h, "after").h, 2400, "one detail point per screen point", 1);
  h.win.devicePixelRatio = 2;
  await h.el("btn-zoom-reset").emit("click");
  await h.el("btn-zoom-actual").emit("click");
  await settle();
  near(drawn(h, "after").w, 800, "on a sharp screen a point is two pixels", 1);
  assert.match(PAGE23().split('id="btn-zoom-actual"')[1].split("</button>")[0], /ampliad/i);
});

test("F26 visor 2: the toolbar groups Fit and 100% and keeps short labels", () => {
  const html = PAGE23();
  const tools = html.split("VIEWER-ZOOM-BEGIN -->")[1].split("VIEWER-ZOOM-END")[0];
  assert.match(tools, /class="zoom-pair"[\s\S]*id="btn-zoom-reset"[\s\S]*id="btn-zoom-actual"/);
  assert.match(tools, /id="viewer-detail-note"/);
  assert.doesNotMatch(tools, /<span>Ampliação<\/span>/);
  const css = CSS23();
  assert.match(css, /\.zoom-pair\b/);
  const range = css.match(/\.zoom-control input\[type="range"\]\s*\{([^}]*)\}/)[1];
  assert.ok(parseInt(range.match(/width:\s*(\d+)px/)[1], 10) <= 96, "a short slider");
});

/* VIEWER-ZOOM-TESTS-END */

/* ---- F26: cortar e girar (CROP-UI-TESTS) ---- */
const CROP_AUTO = {
  rotate_deg: 3,
  crop: [0.05, 0.06, 0.95, 0.94],
  perda_pct: 8,
  confianca: "alta",
  exige_aceite: true,
  texto: "Girar 3,0° para a direita e cortar 8% das bordas.",
};
function cropGeoServer(h, proposta = CROP_AUTO, atual = null) {
  h.geo(async (path, method) => {
    if (method === "GET")
      return {
        status: 200,
        body: { atual, proposta, lente: { ligada: false, texto: "" }, quadro: { largura: 6000, altura: 4000 } },
      };
    return { status: 404, body: { erro: "?" } };
  });
}
async function cropBench(opts = {}) {
  const made = await benchOn(opts.id || "p3");
  cropGeoServer(made.h, opts.proposta === undefined ? CROP_AUTO : opts.proposta);
  made.h.el("crop-stage").getBoundingClientRect = () => ({ left: 0, top: 0, width: 800, height: 500 });
  return made;
}
/* A key press the way a browser delivers it: listeners in order, until one stops it. */
async function cropKey(h, key, target = { tagName: "BODY" }, extra = {}) {
  let stopped = false;
  const ev = {
    key, code: "", target, preventDefault() {}, ...extra,
    stopImmediatePropagation() { stopped = true; },
  };
  for (const f of h.listeners.keydown || []) {
    f(ev);
    if (stopped) break;
  }
  await settle();
}
async function cropOpen(h) {
  await cropKey(h, "r");
  await sleep(30);
  await settle();
}
const cPx = (v) => parseFloat(String(v));
const cPc = (v) => parseFloat(String(v)) / 100;
function cropBox(h) {
  const s = h.el("crop-canvas").style;
  return { left: cPx(s.left), top: cPx(s.top), width: cPx(s.width), height: cPx(s.height) };
}
function cropRect(h) {
  const s = h.el("crop-frame").style;
  const l = cPc(s.left), t = cPc(s.top);
  return [l, t, l + cPc(s.width), t + cPc(s.height)];
}
async function cropDrag(h, from, to, { up = true } = {}) {
  const stage = h.el("crop-stage");
  const ev = (p) => ({ clientX: p[0], clientY: p[1], pointerId: 1, button: 0, buttons: 1 });
  await stage.emit("pointerdown", ev(from));
  const steps = 4;
  for (let i = 1; i <= steps; i++)
    await stage.emit("pointermove", ev([from[0] + ((to[0] - from[0]) * i) / steps, from[1] + ((to[1] - from[1]) * i) / steps]));
  if (up) await stage.emit("pointerup", ev(to));
  await settle();
}
const cAt = (h, u, v) => {
  const b = cropBox(h);
  return [b.left + u * b.width, b.top + v * b.height];
};
const cropSaves = (h) => saves(h).filter((b) => b.body.controls && "geometry" in b.body.controls);
const cNear = (a, b, eps = 0.004) => assert.ok(Math.abs(a - b) <= eps, `${a} is not near ${b}`);

test("F26: the old straighten panel, suggestions and the 'save the turn' line are gone", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const js = readStatic("app.js");
  for (const gone of [/id="geo-panel"/, /Salvar este giro/, /Girar à mão/, /Sugestão do programa/, /Endireitar as fotos deste grupo/, /btn-geo-/])
    assert.doesNotMatch(html, gone);
  for (const gone of [/Salve o giro/, /accept-safe/, /preview-safe/, /proposta_geometria/])
    assert.doesNotMatch(js, gone);
  assert.match(html, /id="btn-crop-open"[^>]*>\s*Cortar e girar/);
  for (const id of ["crop-stage", "crop-frame", "crop-angle", "btn-crop-auto", "btn-crop-reset", "btn-crop-done", "btn-crop-flip", "btn-crop-lock"])
    assert.match(html, new RegExp(`id="${id}"`));
  assert.equal((html.match(/crop-handle crop-h-/g) || []).length, 8);
});

test("F26: R opens the tool over the whole photo with the frame all around, and R closes it", async () => {
  const { h } = await cropBench();
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  await cropOpen(h);
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false);
  assert.equal(h.el("crop-controls").classList.contains("hidden"), false);
  assert.equal(h.el("btn-crop-open").getAttribute("aria-pressed"), "true");
  const whole = h.drafts.at(-1).body.controls.geometry;
  assert.deepEqual(whole, { rotate_deg: 0, crop: null }, "the whole picture is asked for, not the crop");
  const r = cropRect(h);
  [0, 0, 1, 1].forEach((v, i) => cNear(r[i], v));
  const box = cropBox(h);
  cNear(box.width / box.height, 1.5, 0.01);
  assert.ok(box.width <= 800 && box.height <= 500);
  assert.equal(h.approvals.length, 0, "R no longer marks the photo to review");
  await cropKey(h, "r");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  assert.equal(h.el("crop-controls").classList.contains("hidden"), true);
});

test("F26: R does nothing while she types in a text field, and the button opens it too", async () => {
  const { h } = await cropBench();
  await cropKey(h, "r", { tagName: "INPUT", type: "text" });
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  await cropKey(h, "r", { tagName: "TEXTAREA" });
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  await h.el("btn-crop-open").emit("click");
  await settle();
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false);
  await h.el("btn-crop-open").emit("click");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
});

test("F26: dragging a corner resizes the frame and writes once, only when she lets go", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await h.el("btn-crop-ratio-livre").emit("click"); // F68: abre em 3:2
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.2, 0.1), { up: false });
  let r = cropRect(h);
  cNear(r[0], 0.2, 0.01);
  cNear(r[1], 0.1, 0.01);
  cNear(r[2], 1);
  assert.equal(cropSaves(h).length, 0, "nothing is written while she is still dragging");
  await h.el("crop-stage").emit("pointerup", { clientX: 0, clientY: 0, pointerId: 1 });
  await settle();
  assert.equal(cropSaves(h).length, 1);
  const sent = cropSaves(h)[0];
  assert.match(sent.path, /\/photos\/p3\/autosave$/);
  assert.match(sent.body.chave, /^corte/);
  const geo = sent.body.controls.geometry;
  assert.equal(geo.rotate_deg, 0);
  cNear(geo.crop[0], 0.2, 0.01);
  cNear(geo.crop[1], 0.1, 0.01);
  assert.deepEqual(geo.crop.slice(2), [1, 1]);
  assert.equal(Object.keys(sent.body.controls).length, 1, "only the crop travels");
  assert.equal(h.el("status-banner").textContent, "", "no line on top of the screen");
});

test("F26: dragging inside the frame moves it and never leaves the picture", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0.5, 0.5), cAt(h, 0.5, 0.5));
  const before = cropSaves(h).length;
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.5, 0.5));
  await cropDrag(h, cAt(h, 0.75, 0.75), cAt(h, 0.9, 0.9));
  let r = cropRect(h);
  cNear(r[2] - r[0], 0.5, 0.01);
  assert.ok(r[0] >= 0 && r[1] >= 0 && r[2] <= 1.0001 && r[3] <= 1.0001);
  cNear(r[2], 1, 0.01);
  await cropDrag(h, cAt(h, 0.75, 0.75), cAt(h, 0.2, 0.2));
  r = cropRect(h);
  cNear(r[0], 0, 0.02);
  assert.ok(cropSaves(h).length > before);
});

test("F26: a locked proportion keeps its shape while she drags a corner or a side", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await h.el("btn-crop-ratio-4x5").emit("click");
  await settle();
  const shape = () => {
    const r = cropRect(h);
    return ((r[2] - r[0]) * 6000) / ((r[3] - r[1]) * 4000);
  };
  cNear(shape(), 1.25, 0.02); // a wide photo gives the wide 5:4 first
  assert.equal(h.el("btn-crop-ratio-4x5").getAttribute("aria-pressed"), "true");
  assert.equal(h.el("btn-crop-ratio-livre").getAttribute("aria-pressed"), "false");
  const saved = cropSaves(h).length;
  assert.equal(saved, 1, "choosing a proportion is one write");
  let r = cropRect(h);
  await cropDrag(h, cAt(h, r[2], r[3]), cAt(h, r[2] - 0.15, r[3] - 0.05));
  cNear(shape(), 1.25, 0.02);
  r = cropRect(h);
  await cropDrag(h, cAt(h, (r[0] + r[2]) / 2, r[1]), cAt(h, (r[0] + r[2]) / 2, r[1] + 0.08));
  cNear(shape(), 1.25, 0.02);
  await h.el("btn-crop-flip").emit("click");
  await settle();
  cNear(shape(), 0.8, 0.02);
});

test("F26: the ruler turns the picture live and writes one step when she lets go", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  for (const v of ["1.0", "2.5", "4.2"]) {
    h.el("crop-angle").value = v;
    await h.el("crop-angle").emit("input");
  }
  assert.match(h.el("crop-img").style.transform, /rotate\(4\.2deg\)/);
  assert.equal(h.el("crop-angle-num").value, "4.2");
  assert.equal(cropSaves(h).length, 0);
  const r = cropRect(h);
  assert.ok(r[2] - r[0] < 1 && r[3] - r[1] < 1, "the frame shrinks so no empty corner shows");
  await h.el("crop-angle").emit("change");
  await settle();
  assert.equal(cropSaves(h).length, 1);
  const geo = cropSaves(h)[0].body.controls.geometry;
  assert.equal(geo.rotate_deg, 4.2);
  assert.equal(geo.crop.length, 4);
  await h.el("crop-angle").emit("dblclick");
  await settle();
  assert.equal(h.el("crop-angle").value, "0");
  assert.equal(cropSaves(h).length, 2);
  assert.deepEqual(cropSaves(h)[1].body.controls.geometry, { rotate_deg: 0, crop: null });
});

test("F26: dragging outside the frame turns the picture like in Lightroom", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.2, 0.1));
  await cropDrag(h, cAt(h, 0.5, 0.0), cAt(h, 0.5, 0.0));
  const before = cropSaves(h).length;
  const b = cropBox(h);
  const c = [b.left + b.width / 2, b.top + b.height / 2];
  const rad = 300;
  const start = [c[0] - rad, c[1]];
  const end = [c[0] - rad * Math.cos((6 * Math.PI) / 180), c[1] - rad * Math.sin((6 * Math.PI) / 180)];
  await cropDrag(h, start, end);
  assert.equal(cropSaves(h).length, before + 1);
  cNear(Number(h.el("crop-angle").value), 6, 0.3);
  assert.match(h.el("crop-img").style.transform, /rotate\(/);
});

test("F26: a turn never leaves an empty corner for any angle or proportion", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  const inside = (r, deg, w = 6000, ht = 4000) => {
    const a = (deg * Math.PI) / 180, co = Math.cos(a), si = Math.sin(a);
    return [[r[0], r[1]], [r[2], r[1]], [r[0], r[3]], [r[2], r[3]]].every(([u, v]) => {
      const dx = (u - 0.5) * w, dy = (v - 0.5) * ht;
      return Math.abs(co * dx + si * dy) <= w / 2 + 1e-6 && Math.abs(-si * dx + co * dy) <= ht / 2 + 1e-6;
    });
  };
  for (const ratio of ["livre", "original", "1x1", "4x5", "3x2", "16x9"]) {
    await h.el(`btn-crop-ratio-${ratio}`).emit("click");
    for (const deg of [-45, -30.5, -7, 0.1, 12, 33.3, 45]) {
      h.el("crop-angle").value = String(deg);
      await h.el("crop-angle").emit("input");
      await h.el("crop-angle").emit("change");
      await settle();
      const r = cropRect(h);
      assert.ok(inside(r, deg), `${ratio} at ${deg}: ${r}`);
      assert.ok(r[2] - r[0] >= 0.19 && r[3] - r[1] >= 0.19);
    }
  }
});

test("F26: Automatico uses the suggestion of this photo when it is sure, else says so", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  assert.equal(h.el("btn-crop-auto").disabled, false);
  await h.el("btn-crop-auto").emit("click");
  await settle();
  assert.equal(h.el("crop-angle").value, "3");
  assert.equal(cropSaves(h).length, 1);
  assert.equal(cropSaves(h)[0].body.controls.geometry.rotate_deg, 3);
  const none = await cropBench({ proposta: null });
  await cropOpen(none.h);
  await none.h.el("btn-crop-auto").emit("click");
  await settle();
  assert.match(none.h.el("crop-auto-note").textContent, /linha/);
  assert.equal(cropSaves(none.h).length, 0);
  const unsure = await cropBench({ proposta: { ...CROP_AUTO, confianca: "baixa" } });
  await cropOpen(unsure.h);
  await unsure.h.el("btn-crop-auto").emit("click");
  await settle();
  assert.equal(cropSaves(unsure.h).length, 0);
  assert.match(unsure.h.el("crop-auto-note").textContent, /confi/);
});

test("F26: 'Voltar ao original' takes the crop and the turn away in one write", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  assert.equal(h.el("btn-crop-reset").disabled, true, "nothing to undo yet");
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.3, 0.3));
  h.el("crop-angle").value = "-2";
  await h.el("crop-angle").emit("input");
  await h.el("crop-angle").emit("change");
  await settle();
  assert.equal(h.el("btn-crop-reset").disabled, false);
  const before = cropSaves(h).length;
  await h.el("btn-crop-reset").emit("click");
  await settle();
  assert.equal(cropSaves(h).length, before + 1);
  assert.deepEqual(cropSaves(h).at(-1).body.controls.geometry, { rotate_deg: 0, crop: null });
  assert.equal(h.el("crop-angle").value, "0");
  const r = cropRect(h);
  [0, 0, 1, 1].forEach((v, i) => cNear(r[i], v));
  assert.equal(h.el("btn-crop-reset").disabled, true);
});

test("F26: switching photo closes the tool and what was done stays on the photo it was done on", async () => {
  const { h } = await cropBench({ id: "p3" });
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.25, 0.25));
  assert.equal(cropSaves(h).length, 1);
  await stripGo(h, "p2");
  await settle();
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  assert.equal(cropSaves(h).length, 1, "nothing is written for the new photo");
  assert.match(cropSaves(h)[0].path, /photos\/p3\/autosave$/);
  assert.equal(h.data.photos.find((p) => p.id === "p2").controls.geometry, undefined);
  await cropOpen(h);
  const r = cropRect(h);
  [0, 0, 1, 1].forEach((v, i) => cNear(r[i], v));
  await cropKey(h, "r");
});

test("F26: a gesture in the middle of a drag is written to the photo she was on", async () => {
  const { h } = await cropBench({ id: "p3" });
  await cropOpen(h);
  await cropDrag(h, cAt(h, 1, 1), cAt(h, 0.7, 0.7), { up: false });
  await stripGo(h, "p2");
  await settle();
  assert.ok(cropSaves(h).every((b) => /photos\/p3\//.test(b.path)));
  assert.equal(cropSaves(h).length <= 1, true);
});

test("F26: a saved crop opens as it was left, and Undo takes it back one step", async () => {
  const { h } = await cropBench({ id: "p3" });
  h.data.photos.find((p) => p.id === "p3").geometria = { rotate_deg: 2, crop: [0.1, 0.2, 0.7, 0.8], origem: "manual" };
  await stripGo(h, "p2");
  await stripGo(h, "p3");
  await cropOpen(h);
  const r = cropRect(h);
  [0.1, 0.2, 0.7, 0.8].forEach((v, i) => cNear(r[i], v));
  assert.equal(h.el("crop-angle").value, "2");
  assert.equal(h.el("btn-crop-reset").disabled, false);
  h.data.summary = { ...h.data.summary, can_undo: true };
  h.data.photos.find((p) => p.id === "p3").geometria = null;
  await keyWith(h, "z", { ctrlKey: true });
  await settle();
  assert.ok(h.calls.some((c) => c.endsWith("/undo")));
  const back = cropRect(h);
  [0, 0, 1, 1].forEach((v, i) => cNear(back[i], v));
  assert.equal(h.el("crop-angle").value, "0");
});

test("F26: Enter finishes, Escape in the middle of a drag gives it up", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.3, 0.3), { up: false });
  await cropKey(h, "Escape");
  const r = cropRect(h);
  [0, 0, 1, 1].forEach((v, i) => cNear(r[i], v));
  await h.el("crop-stage").emit("pointerup", { clientX: 0, clientY: 0, pointerId: 1 });
  await settle();
  assert.equal(cropSaves(h).length, 0, "a given-up gesture writes nothing");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false, "the tool stays open");
  await cropKey(h, "Enter");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
});

test("F26: 'Concluir' closes the tool and shows the cropped photo again", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.3, 0.3));
  const fetched = h.calls.length;
  await h.el("btn-crop-done").emit("click");
  await settle();
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  assert.ok(h.calls.slice(fetched).some((c) => /\/preview\/p3\?variant=after/.test(c)), "the picture is loaded again");
});

test("F26: the tool never blocks other keys and shows no 'save the turn' line", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  h.el("crop-angle").value = "3";
  await h.el("crop-angle").emit("input");
  assert.equal(h.el("status-banner").textContent, "");
  assert.doesNotMatch(h.el("autosave-status").textContent, /[Ss]alv(e|ar) o giro/);
});

test("F26: the texts of the tool use plain words", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const js = readStatic("app.js");
  const panel = (html.split("CROP-UI-BEGIN: cortar e girar")[1] || "").split("CROP-UI-END")[0];
  const code = (js.split("CROP-UI-BEGIN")[1] || "").split("CROP-UI-END")[0];
  assert.ok(panel.length > 500 && code.length > 1500);
  const strings = (code.match(/"([^"\n]{4,})"/g) || []).filter((x) => /\s/.test(x));
  const visible = panel.replace(/<[^>]+>/g, " ") + " " + strings.join(" ");
  for (const word of [/adobe\s*rgb/i, /\bsrgb\b/i, /\bperfil\b/i, /\bjob\b/i, /\bbatch\b/i, /\bpreset\b/i, /\bjson\b/i, /\bhash\b/i, /\bcache\b/i, /\bcrop\b/i, /geometria/i, /\bpixel/i])
    assert.doesNotMatch(visible, word);
});

test("F26: apply to group and only this photo never send the crop of the photo", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  h.el("crop-angle").value = "2";
  await h.el("crop-angle").emit("input");
  await h.el("crop-angle").emit("change");
  await settle();
  await cropKey(h, "r");
  await h.el("btn-apply-single").emit("click");
  await settle();
  await h.el("btn-apply-group").emit("click");
  await settle();
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  const sent = h.bodies.filter((b) => /\/(controls|preview-apply|apply)$/.test(b.path));
  assert.ok(sent.length >= 1);
  for (const b of sent) assert.equal("geometry" in (b.body.controls || {}), false, b.path);
});

test("F26: a small mark shows on photos that were cropped or turned, and nothing for suggestions", async () => {
  const h = harness();
  h.data.photos[0].geometria = { rotate_deg: 1.2, crop: null, origem: "manual" };
  await settle();
  await goBench(h);
  await settle();
  const owner = () =>
    stripThumbs(h)
      .filter((t) => nodes(t).some((n) => /film-mark-geo/.test(n.className || "")))
      .map((t) => t.attrs["data-photo"]);
  assert.deepEqual(owner(), ["p1"]);
  const mark = nodes(h.el("filmstrip-track")).find((n) => /film-mark-geo/.test(n.className || ""));
  assert.equal(mark.getAttribute("aria-label"), "Foto cortada ou girada");
});

/* F26-TESTS-BEGIN: no approval, three steps, leaving a photo out, similar photos from the overview */
test("F26: the navigation has three steps and none is called Conferir", () => {
  const html = PAGE25();
  assert.deepEqual(stepLabels(html), ["1. Fotos", "2. Editar as fotos", "3. Gravar"]);
  assert.doesNotMatch(html.split("</nav>")[0], /Conferir/);
  assert.doesNotMatch(html, /data-step="3"/);
  assert.ok(html.includes('id="step-3"'), "the similar photos keep their section");
  assert.ok(html.includes('id="step-4"'), "recording keeps its section");
});

test("F26: Fotos parecidas opens from the overview with a button and Voltar às fotos comes back", async () => {
  const h = harness();
  stackPhotos(h);
  l05Server(h);
  h.stacks(async () => ({ status: 200, body: stackBody() }));
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  assert.equal(hasClass(h, "btn-ov-stacks"), false, "the button is on the overview");
  assert.match(PAGE25(), /id="btn-ov-stacks"[^>]*>Fotos parecidas</);
  await h.el("btn-ov-stacks").emit("click");
  await settle();
  assert.equal(hasClass(h, "step-3"), false);
  assert.equal(hasClass(h, "stacks-view"), false);
  assert.equal(hasClass(h, "step-2"), true);
  assert.equal(h.stacksCalls.filter((c) => c.method === "GET").length >= 1, true);
  await h.el("btn-stacks-back").emit("click");
  await settle();
  assert.equal(hasClass(h, "step-3"), true);
  assert.equal(hasClass(h, "step-2"), false);
  assert.equal(h.el("ov-count-stacks").textContent, " (1)", "the overview counts the groups");
  assert.equal(h.approvals.length, 0);
  const step3 = PAGE25().split('id="step-3"')[1].split("<!-- PASSO 4")[0];
  assert.doesNotMatch(step3.replace(/<[^>]+>/g, " "), /[Aa]prov|[Rr]evis|Conferi/);
});

test("F26: an older ensaio with photos marked to review says once that they are out of the recording", async () => {
  const h = harness();
  ovData(h);
  h.data.summary = { ...h.data.summary, left_out_old_photos: 1 };
  l05Server(h);
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  assert.equal(
    h.el("bulk-result-text").textContent,
    '1 foto estava marcada para revisar e ficou fora da gravação. Veja em "Fora da gravação".',
  );
  assert.equal(h.storage.get("fotolote.avisoFora.s"), "1");
});

test("F26: only this photo has a way back, Voltar a seguir o grupo, and only when it makes sense", async () => {
  const h = harness();
  const srv = l05Server(h);
  await settle();
  await goBench(h);
  assert.equal(hasClass(h, "btn-follow-group"), true, "a photo that follows the group has nothing to undo");
  assert.equal(hasClass(h, "single-note"), true);
  h.el("ctrl-exposure").value = "1.5";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await sleep(200);
  await settle();
  assert.equal(hasClass(h, "btn-follow-group"), false);
  assert.match(h.el("single-note").textContent, /ajuste só dela.*não muda esta foto/);
  assert.match(textsOf(h.el("step2-photo-badges")).join(" "), /Ajuste só nesta foto/);
  await h.el("btn-follow-group").emit("click");
  await settle();
  assert.deepEqual(srv.of(/photos\/p1\/follow-group$/)[0].body, { recipe_revision_id: 101 });
  assert.equal(hasClass(h, "btn-follow-group"), true);
  assert.equal(hasClass(h, "single-note"), true);
  assert.equal(hasClass(h, "btn-apply-single"), false, "the button to set it apart is back");
  assert.equal(h.el("ctrl-exposure").value, "1.5", "the adjustments stay as they are");
});

test("F26: the page carries no approval, review or sample vocabulary and the filmstrip legend says why a photo is dimmed", () => {
  const html = PAGE25().replace(/<!--[\s\S]*?-->/g, "");
  const visible = html.replace(/<[^>]+>/g, " ") + (html.match(/(?:title|aria-label)="[^"]*"/g) || []).join(" ");
  assert.doesNotMatch(visible, /[Aa]prov(ar|ad|aç)|Precisa revisar|Amostra|tecla A\b/);
  assert.match(visible, /fora da gravação/i);
  assert.match(CSS25(), /\.ov-cell\.left-out/);
  assert.match(CSS25(), /\.film-mark-out/);
});
/* F26-TESTS-END */

/* F27-TESTS-BEGIN */
function updateServer(state, extra = {}) {
  const calls = [];
  const api = async (path, method, body) => {
    if (!/^\/api\/update/.test(path)) return null;
    calls.push({ path, method, body });
    const key = method + " " + path;
    if (extra[key]) return extra[key](body);
    return { status: 200, body: state };
  };
  return { api, calls };
}
const NEW_STATE = {
  versao_atual: "0.1.0",
  procurar: true,
  nova: { versao: "0.2.0", notas: "Melhor corte <b>novo</b>" },
  pode_atualizar: true,
  motivo: null,
  anterior: null,
};

test("F27: a new version shows a quiet notice with the notes as plain text", async () => {
  const srv = updateServer(NEW_STATE);
  const h = harness({ extra: srv.api });
  h.el("update-notice").classList.add("hidden");
  await ready(h);
  assert.equal(hasClass(h, "update-notice"), false);
  assert.equal(h.el("update-title").textContent, "Há uma versão nova (0.2.0). Atualizar agora?");
  assert.equal(h.el("update-notes").textContent, "Melhor corte <b>novo</b>");
  assert.equal(h.el("update-notes").innerHTML === undefined || h.el("update-notes").innerHTML === "", true);
  assert.equal(h.el("update-version").textContent, "Versão 0.1.0");
  assert.equal(h.el("btn-update-apply").disabled, false);
});

test("F27: Depois hides the notice and Atualizar asks the server", async () => {
  const srv = updateServer(NEW_STATE, {
    "POST /api/update/apply": () => ({ status: 200, body: { texto: "Versão nova pronta." } }),
  });
  const h = harness({ extra: srv.api });
  h.el("update-notice").classList.add("hidden");
  await ready(h);
  await h.el("btn-update-apply").emit("click");
  await settle();
  assert.equal(h.el("update-message").textContent, "Versão nova pronta.");
  assert.equal(srv.calls.filter((c) => c.method === "POST").length, 1);
  await h.el("btn-update-later").emit("click");
  assert.equal(hasClass(h, "update-notice"), true);
});

test("F27: a refused update says why and lets the photographer try again later", async () => {
  const srv = updateServer(NEW_STATE, {
    "POST /api/update/apply": () => ({ status: 409, body: { erro: "Há gravação em andamento." } }),
  });
  const h = harness({ extra: srv.api });
  h.el("update-notice").classList.add("hidden");
  await ready(h);
  await h.el("btn-update-apply").emit("click");
  await settle();
  assert.equal(h.el("update-message").textContent, "Há gravação em andamento.");
  assert.equal(h.el("btn-update-apply").disabled, false);
});

test("F27: when the server cannot update here the button is off and the reason shows", async () => {
  const reason = "Para atualizar, baixe o instalador novo.";
  const h = harness({ extra: updateServer({ ...NEW_STATE, pode_atualizar: false, motivo: reason }).api });
  h.el("update-notice").classList.add("hidden");
  await ready(h);
  assert.equal(h.el("btn-update-apply").disabled, true);
  assert.equal(h.el("update-message").textContent, reason);
});

test("F27: no new version, an error or a foreign answer keeps the notice hidden", async () => {
  for (const reply of [
    { status: 200, body: { ...NEW_STATE, nova: null } },
    { status: 500, body: { erro: "x" } },
    { status: 200, body: { photos: [] } },
  ]) {
    const h = harness({ extra: async (path) => (/^\/api\/update/.test(path) ? reply : null) });
    h.el("update-notice").classList.add("hidden");
    await ready(h);
    assert.equal(hasClass(h, "update-notice"), true);
  }
});

test("F27: the preference switch saves and undoes itself when the server refuses", async () => {
  const srv = updateServer(NEW_STATE, {
    "POST /api/update/preference": (body) =>
      body.procurar ? { status: 409, body: { erro: "Não foi possível guardar." } } : { status: 200, body: { ...NEW_STATE, procurar: false, nova: null } },
  });
  const h = harness({ extra: srv.api });
  h.el("update-notice").classList.add("hidden");
  await ready(h);
  h.el("chk-update-check").checked = false;
  await h.el("chk-update-check").emit("change");
  await settle();
  assert.deepEqual(srv.calls.filter((c) => c.method === "POST")[0].body, { procurar: false });
  assert.equal(h.el("chk-update-check").checked, false);
  assert.equal(hasClass(h, "update-notice"), true);
  h.el("chk-update-check").checked = true;
  await h.el("chk-update-check").emit("change");
  await settle();
  assert.equal(h.el("chk-update-check").checked, false);
  assert.equal(h.el("update-pref-message").textContent, "Não foi possível guardar.");
});

test("F27: the page has the notice, the switch and the version line", () => {
  const html = PAGE25();
  assert.match(html, /id="update-notice"[^>]*role="status"/);
  assert.match(html, /id="chk-update-check"/);
  assert.match(html, /Procurar versão nova ao abrir/);
  assert.match(html, /id="update-version"/);
  assert.match(CSS25(), /\.update-notice/);
});
/* F27-TESTS-END */

/* ---- F26 repair: second round of findings ---- */
const leftOutCalls = (srv) => srv.of(/^photos\/[^/]+\/left-out$/).length;

test("F26 repair: with the crop tool open X, G, E, the arrows and Space do nothing but what the tool says", async () => {
  const { h, srv } = await cropBench({ id: "p3" });
  await cropOpen(h);
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false);
  for (const key of ["x", "X", "g", "e", "ArrowLeft", "ArrowRight", "Home", "End", " "]) {
    await cropKey(h, key, { tagName: "BODY" }, key === " " ? { code: "Space" } : {});
  }
  assert.equal(leftOutCalls(srv), 0, "X never leaves the photo out behind the tool");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false, "the tool stays open");
  assert.equal(h.el("step2-photo-name").textContent, "p3.jpg", "the arrows do not change photo");
  await cropKey(h, "Enter");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  await cropKey(h, "x");
  assert.equal(leftOutCalls(srv), 1, "closed, X works again");
});

test("F26 repair: Enter with the focus on a button of the tool finishes the tool, not the button", async () => {
  const { h } = await cropBench({ id: "p3" });
  await cropOpen(h);
  let pressed = false;
  const button = { tagName: "BUTTON", type: "button" };
  const ev = {
    key: "Enter", code: "Enter", target: button, preventDefault() { pressed = true; },
    stopImmediatePropagation() { this.stopped = true; },
  };
  for (const f of h.listeners.keydown || []) {
    f(ev);
    if (ev.stopped) break;
  }
  await settle();
  assert.equal(ev.stopped, true);
  assert.equal(pressed, true, "the default action of the button is cancelled");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
});

test("F26 repair: Ctrl+Z in a number field belongs to the field, not to the photo", async () => {
  const { h } = await benchOn("p3");
  let undone = 0;
  const base = () => ({ key: "z", ctrlKey: true, code: "KeyZ", altKey: false, metaKey: false, preventDefault() { undone += 1; } });
  const count = async (target) => {
    undone = 0;
    for (const f of h.listeners.keydown || []) f({ ...base(), target });
    await settle();
    return undone;
  };
  assert.equal(await count({ tagName: "INPUT", type: "number" }), 0);
  assert.equal(await count({ tagName: "INPUT", type: "search" }), 0);
  assert.equal(await count({ tagName: "TEXTAREA" }), 0);
  assert.equal(await count({ tagName: "DIV", isContentEditable: true }), 0);
  assert.equal(await count({ tagName: "INPUT", type: "range" }), 1, "a slider has no text to undo");
  assert.equal(await count({ tagName: "BODY" }), 1);
});

test("F26 repair: Cortar e girar is on the bar above the photo, models come first and open", async () => {
  const page = PAGE25();
  const bar = page.split('class="viewer-toolbar"')[1].split("</section>")[0];
  assert.match(bar, /id="btn-crop-open-bar"[^>]*>Cortar e girar \(R\)</);
  assert.ok(bar.indexOf("btn-crop-open-bar") < bar.indexOf("btn-leave-out"));
  const { h } = await cropBench({ id: "p3" });
  await h.el("btn-crop-open-bar").emit("click");
  await sleep(30);
  await settle();
  assert.equal(h.el("crop-stage").classList.contains("hidden"), false);
  assert.equal(h.el("btn-crop-open-bar").getAttribute("aria-pressed"), "true");
  await h.el("btn-crop-open-bar").emit("click");
  assert.equal(h.el("crop-stage").classList.contains("hidden"), true);
  assert.equal(h.el("btn-crop-open-bar").getAttribute("aria-pressed"), "false");
  assert.match(CSS25(), /\.bench \.presets-list\s*\{[^}]*flex-direction:\s*row/);
});


test("F26 repair: 'Aplicar a este grupo' goes away with the crop tool open and in a group of one photo", async () => {
  const { h } = await cropBench({ id: "p3" });
  assert.equal(h.el("apply-mode").classList.contains("hidden"), false);
  assert.equal(h.el("apply-actions").classList.contains("hidden"), false);
  await cropOpen(h);
  assert.equal(h.el("apply-mode").classList.contains("hidden"), true);
  assert.equal(h.el("apply-actions").classList.contains("hidden"), true);
  await cropKey(h, "Enter");
  assert.equal(h.el("apply-actions").classList.contains("hidden"), false);
  const alone = await benchOn("p3", {});
  alone.h.data.groups[0].member_ids = ["p3"];
  alone.h.data.groups[0].reference_source_id = "p3";
  await alone.h.el("btn-bench-grid").emit("click");
  await settle();
  await cellOf(alone.h, "p3").emit("dblclick");
  await settle();
  assert.equal(alone.h.el("apply-mode").classList.contains("hidden"), true);
  assert.equal(alone.h.el("apply-actions").classList.contains("hidden"), true);
});

test("F26 repair: the zoom readout never contradicts the 100% button", async () => {
  const h = await viewerBench({ after: [800, 1200] });
  assert.equal(h.el("zoom-value").textContent, "Inteira");
  await setZoom(h, 150);
  assert.equal(h.el("zoom-value").textContent, "×1,5");
  assert.doesNotMatch(h.el("zoom-value").textContent, /%/);
  assert.match(PAGE25(), /id="btn-zoom-actual"[^>]*>Ampliar</); /* F30: "100%" was a preview */
});

test("F26 repair: the single view asks for the detail only of the side on show", async () => {
  const h = await geoBench(null, { before: [1600, 1000], after: [1600, 1000] });
  h.el("chk-side-by-side").checked = false;
  await h.el("chk-side-by-side").emit("change");
  await settle();
  h.mode("pending");
  await setZoom(h, 200);
  await settle();
  const variants = detailCalls(h).map((c) => c.path.match(/variant=(\w+)/)[1]);
  assert.deepEqual(variants, ["after"], "one side on show, one request");
  await h.el("btn-toggle-compare").emit("click");
  await settle();
  const later = detailCalls(h).map((c) => c.path.match(/variant=(\w+)/)[1]);
  assert.equal(later.includes("before"), true, "the original is asked when it is the one shown");
  assert.equal(h.pending.length <= 2, true);
});

test("F26 repair: the grid cell of a photo that cannot be read says so and offers to read it again", async () => {
  let asked = 0;
  const { h, srv } = await overview({}, ovData, {
    "retry-read": () => {
      asked += 1;
      return { status: 200, body: { lidas: 0, continuam: 1, texto: "1 foto continua sem leitura.", state: h.data } };
    },
  });
  const cell = cellOf(h, "x1");
  const words = textsOf(cell).join(" ");
  assert.match(words, /não foi possível ler/);
  const again = nodes(cell).find((n) => /ov-cell-retry/.test(n.className || ""));
  assert.ok(again, "the button is in the cell");
  assert.equal(again.textContent, "Tentar ler de novo");
  await again.emit("click");
  await settle();
  assert.equal(asked, 1);
  assert.equal(srv.of(/^retry-read$/).length, 1);
  await cell.emit("dblclick");
  assert.match(h.el("status-banner").textContent, /Não foi possível ler esta foto.*Tentar ler de novo/);
});

test("F26 repair: the recording summary names the photos recorded before that are no longer part of it", async () => {
  const h = harness();
  const text = "2 fotos gravadas antes continuam na pasta e não fazem mais parte desta gravação: a.jpg, b.jpg.";
  assert.match(PAGE25(), /id="export-summary-kept"/);
  h.data.summary = { total_photos: 5, to_record_photos: 3, left_out_photos: 2, read_failures: 0 };
  h.exportStatus = { estado: "concluida", resumo: { texto: "x", na_pasta_texto: text } };
  assert.match(APP25(), /summary\.na_pasta_texto/);
  assert.match(APP25(), /status\.resumo\s*\n?\s*&& status\.resumo\.na_pasta_texto/);
});

test("F26 repair: Nenhum says it takes the model off, and a later adjustment is told, never hidden", async () => {
  const h = harness();
  await openPresets(h);
  assert.equal(pickNode(h, "none").children[0].textContent, "Nenhum (tirar o modelo)");
  await pick(h, "palco");
  assert.match(h.el("presets-status").textContent, /Palco/);
  /* the server dropped the model because she moved a slider: the values stay */
  h.data.photos.find((p) => p.id === "p1").modelo = null;
  await h.el("presets-panel").emit("toggle");
  await settle();
  assert.equal(h.el("presets-status").textContent, "Você ajustou esta foto depois do modelo; os ajustes ficaram.");
  assert.deepEqual(pickChecked(h), ["none"]);
});

test("F26 repair: an autosave that takes the model off the photo shows Nenhum at once", async () => {
  const { h } = await benchOn("p3");
  presetServer(h);
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  await pick(h, "palco");
  assert.deepEqual(pickChecked(h), ["palco"]);
  await slide(h, "shadows", 40);
  assert.deepEqual(pickChecked(h), ["none"], "the list tells the truth after the adjustment");
  assert.equal(h.el("presets-status").textContent, "Você ajustou esta foto depois do modelo; os ajustes ficaram.");
});

/* TELA-RAPIDA-BEGIN: abertura com andamento, bancada sem tela vazia, rascunho "o último vale",
   prévias guardadas na página, avisos de trabalho e pequenos acertos (desempenho no Windows). */
const openState = (estado, over = {}) => ({
  trabalho: "t1",
  estado,
  texto: over.texto || "Lendo as fotos: 120 de 318",
  feitas: 120,
  total: 318,
  fracao: 0.25,
  segundos_passados: 20,
  segundos_restantes: null,
  foto_atual: "DSC_0120.JPG",
  session_id: null,
  erro: null,
  ...over,
});
/* A fake opening service: the answers for the job come from a list, one per poll. */
function openServer(h, { post, polls = [], atual = null, cancel } = {}) {
  const seen = [];
  h.extra(async (path, method, body) => {
    if (path === "/api/sessions" && method === "POST") {
      seen.push({ path, method, body });
      return post || { status: 202, body: openState("procurando", { texto: "Procurando as fotos na pasta…", fracao: 0.01, feitas: 0, total: 0, foto_atual: null }) };
    }
    if (path === "/api/open-jobs/atual") {
      seen.push({ path, method });
      return atual ? { status: 200, body: atual } : { status: 200, body: { trabalho: null } };
    }
    if (/^\/api\/open-jobs\/t1\/cancel$/.test(path)) {
      seen.push({ path, method });
      return cancel || { status: 200, body: openState("parando", { texto: "Parando…" }) };
    }
    if (/^\/api\/open-jobs\/t1$/.test(path)) {
      seen.push({ path, method });
      const next = polls.length > 1 ? polls.shift() : polls[0];
      return typeof next === "function" ? next() : next;
    }
    if (path === "/api/sessions/s9" && method === "GET") {
      seen.push({ path, method });
      return { status: 200, body: { ...h.data, session_id: "s9" } };
    }
    return undefined;
  });
  return { seen, polls: () => seen.filter((c) => /open-jobs\/t1$/.test(c.path)) };
}
async function startOpening(h, folder = "D:\\Fotos\\Casamento Ana") {
  h.el("folder-input").value = folder;
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
}
const POLL_WAIT = 760;

test("TELA-RAPIDA: opening a folder shows a progress panel with the folder name, the bar and the photo", async () => {
  const h = harness();
  await settle();
  const srv = openServer(h, { post: { status: 202, body: openState("lendo") }, polls: [{ status: 200, body: openState("lendo") }] });
  await startOpening(h);
  assert.equal(srv.seen[0].body.token, "choice");
  assert.equal(hasClass(h, "open-progress"), false, "the panel is on show");
  assert.equal(hasClass(h, "folder-form"), true, "the form waits behind the panel");
  assert.equal(h.el("open-progress-title").textContent, "Abrindo a pasta Casamento Ana");
  assert.doesNotMatch(h.el("open-progress-title").textContent, /Fotos|\\/, "no path, only the name");
  assert.equal(h.el("open-progress-text").textContent, "Lendo as fotos: 120 de 318");
  assert.equal(h.el("open-progress-fill").style.width, "25%");
  assert.equal(h.el("open-progress-bar").getAttribute("aria-valuenow"), "25");
  assert.equal(h.el("open-progress-eta").textContent, "Calculando o tempo…");
  assert.match(h.el("open-progress-photo").textContent, /DSC_0120\.JPG/);
  assert.equal(h.el("status-banner").textContent, "", "no fixed line: the panel says it all");
});

test("TELA-RAPIDA: asks every ~200 ms, one at a time, and says the time left plainly", async () => {
  const h = harness();
  await settle();
  const srv = openServer(h, {
    post: { status: 202, body: openState("lendo") },
    polls: [
      { status: 200, body: openState("lendo", { fracao: 0.5, segundos_restantes: 170 }) },
      { status: 200, body: openState("editando", { texto: "Editando: 200 de 318", fracao: 0.8, segundos_restantes: 42 }) },
    ],
  });
  await startOpening(h);
  assert.equal(srv.polls().length, 0);
  await sleep(300);
  await settle();
  assert.equal(srv.polls().length, 1);
  assert.equal(h.el("open-progress-fill").style.width, "50%");
  assert.equal(h.el("open-progress-eta").textContent, "Falta cerca de 3 minutos");
  await sleep(200);
  await settle();
  assert.equal(h.el("open-progress-text").textContent, "Editando: 200 de 318");
  assert.equal(h.el("open-progress-eta").textContent, "Falta cerca de 45 segundos");
  /* A slow answer: nothing else is asked until it arrives. */
  let slow = 0;
  h.extra(async (path) => {
    if (!/^\/api\/open-jobs\/[^/]+$/.test(path) || /atual$/.test(path)) return undefined;
    slow += 1;
    return new Promise(() => {});
  });
  await sleep(900);
  assert.equal(slow, 1);
});

test("TELA-RAPIDA: when the opening ends the session is loaded and the panel goes away", async () => {
  const h = harness();
  await settle();
  const srv = openServer(h, {
    post: { status: 202, body: openState("editando") },
    polls: [{ status: 200, body: openState("concluido", { texto: "Pronto! 318 fotos abertas.", fracao: 1, session_id: "s9" }) }],
  });
  await startOpening(h);
  await sleep(POLL_WAIT);
  await settle();
  assert.ok(srv.seen.some((c) => c.path === "/api/sessions/s9"), "the new session is read");
  assert.equal(hasClass(h, "open-progress"), true);
  assert.equal(hasClass(h, "folder-form"), false);
  assert.equal(hasClass(h, "session-summary-box"), false);
  assert.equal(h.el("status-banner").textContent, "Pasta aberta com sucesso.");
  assert.equal(h.el("btn-open-folder").disabled, false);
  const before = srv.polls().length;
  await sleep(POLL_WAIT);
  await settle();
  assert.equal(srv.polls().length, before, "no more asking once it ended");
});

test("TELA-RAPIDA: Parar asks first, then cancels, and the form comes back with the server words", async () => {
  const h = harness();
  await settle();
  const srv = openServer(h, {
    post: { status: 202, body: openState("lendo") },
    polls: [{ status: 200, body: openState("parado", { texto: "Abertura cancelada. Nenhuma foto foi alterada." }) }],
  });
  await startOpening(h);
  await h.el("btn-open-stop").emit("click");
  await settle();
  assert.equal(hasClass(h, "group-modal"), false, "she is asked before it stops");
  assert.equal(h.el("modal-title").textContent, "Parar de abrir esta pasta?");
  assert.equal(h.el("modal-reach-text").textContent, "Nenhuma foto é alterada.");
  assert.equal(srv.seen.filter((c) => /cancel$/.test(c.path)).length, 0);
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.equal(srv.seen.filter((c) => /cancel$/.test(c.path) && c.method === "POST").length, 1);
  assert.equal(h.el("open-progress-text").textContent, "Parando…");
  assert.equal(h.el("btn-open-stop").disabled, true);
  await sleep(POLL_WAIT);
  await settle();
  assert.equal(hasClass(h, "open-progress"), true);
  assert.equal(hasClass(h, "folder-form"), false);
  assert.equal(h.el("status-banner").textContent, "Abertura cancelada. Nenhuma foto foi alterada.");
});

test("TELA-RAPIDA: a failed opening shows the error in plain words and gives the form back", async () => {
  const h = harness();
  await settle();
  openServer(h, {
    post: { status: 202, body: openState("lendo") },
    polls: [{ status: 200, body: openState("falhou", { texto: "Não deu para abrir a pasta.", erro: "Não consegui ler a pasta." }) }],
  });
  await startOpening(h);
  await sleep(POLL_WAIT);
  await settle();
  assert.equal(hasClass(h, "open-progress"), true);
  assert.equal(hasClass(h, "folder-form"), false);
  assert.equal(h.el("status-banner").textContent, "Não consegui ler a pasta.");
});

test("TELA-RAPIDA: a 409 on opening shows the server message and no panel", async () => {
  const h = harness();
  await settle();
  openServer(h, { post: { status: 409, body: { erro: "Já estou abrindo uma pasta. Aguarde terminar." } } });
  await startOpening(h);
  assert.equal(h.el("status-banner").textContent, "Já estou abrindo uma pasta. Aguarde terminar.");
  assert.equal(hasClass(h, "open-progress"), true);
  assert.equal(h.el("btn-open-folder").disabled, false);
});

test("TELA-RAPIDA: reloading the page in the middle brings the bar back", async () => {
  const h = harness({
    storage: { "fotolote.abrindo": JSON.stringify({ trabalho: "t1", nome: "Formatura" }) },
    extra: async (path) =>
      path === "/api/open-jobs/atual" ? { status: 200, body: openState("separando", { texto: "Separando por luz parecida…", fracao: 0.6 }) } : undefined,
  });
  await settle();
  await settle();
  assert.equal(hasClass(h, "open-progress"), false);
  assert.equal(h.el("open-progress-title").textContent, "Abrindo a pasta Formatura");
  assert.equal(h.el("open-progress-text").textContent, "Separando por luz parecida…");
  assert.equal(h.el("open-progress-fill").style.width, "60%");
});

test("TELA-RAPIDA: three failed questions in a row slow the asking down to every 3 s", async () => {
  const h = harness();
  await settle();
  const srv = openServer(h, {
    post: { status: 202, body: openState("lendo") },
    polls: [{ status: 500, body: { erro: "?" } }],
  });
  await startOpening(h);
  await sleep(POLL_WAIT * 3 + 100);
  await settle();
  const after3 = srv.polls().length;
  assert.equal(after3, 3);
  assert.equal(hasClass(h, "open-progress"), false, "the panel stays: the work goes on");
  await sleep(1500);
  await settle();
  assert.equal(srv.polls().length, after3, "it waits longer before asking again");
});

test("TELA-RAPIDA: the folder example follows the system of the computer", () => {
  const html = PAGE25();
  assert.match(html, /id="folder-input"[^>]*placeholder="Exemplo: \/Users\/Fotografa\/Fotos\/Evento"/);
  const h = harness();
  assert.equal(h.el("folder-input").placeholder, undefined, "not Windows: the page example stays");
  assert.match(APP25(), /Exemplo: C:\\\\Fotos\\\\Evento/);
  assert.match(APP25(), /function onWindows\(\)[\s\S]{0,300}navigator/);
});

/* ---- bench: the picture never goes blank ---- */
const stripImg = (h, id) => {
  const node = stripThumbs(h).find((t) => t.attrs["data-photo"] === id);
  return node && node.children.find((c) => c.tagName === "IMG");
};
const isProvisional = (h, id = "img-after") => h.el(id).classList.contains("provisional");

test("TELA-RAPIDA: opening another photo shows its strip thumbnail at once, marked, with the decisions held", async () => {
  const h = harness();
  await settle();
  await h.step.emit("click");
  await settle();
  const first = h.el("img-after").src;
  assert.ok(first);
  assert.equal(h.el("step2-stage").getAttribute("aria-busy"), "false");
  const thumb = stripImg(h, "p2");
  assert.ok(thumb && thumb.src, "the strip already has the small picture of p2");
  /* p2 changed since its picture was fetched ahead: its new picture must come from the server */
  h.data.photos.find((p) => p.id === "p2").recipe_revision_id = 2;
  h.mode("pending");
  await stripGo(h, "p2");
  assert.equal(h.el("img-after").src, thumb.src, "the small picture fills the place at once");
  assert.equal(isProvisional(h), true);
  assert.equal(h.el("step2-stage").getAttribute("aria-busy"), "true", "nothing can be decided yet");
  assert.equal(hasClass(h, "viewer-loading"), true, "the note waits 250 ms before showing");
  await sleep(300);
  assert.equal(hasClass(h, "viewer-loading"), false);
  assert.equal(h.el("viewer-loading").textContent, "Carregando a foto…");
  h.pending.forEach((d) => d.resolve({ ok: true, blob: async () => ({}) }));
  await settle();
  await settle();
  assert.notEqual(h.el("img-after").src, thumb.src);
  assert.equal(isProvisional(h), false);
  assert.equal(hasClass(h, "viewer-loading"), true);
  assert.equal(h.el("step2-stage").getAttribute("aria-busy"), "false");
});

test("TELA-RAPIDA: the same photo again keeps its picture and asks the server for nothing", async () => {
  const h = harness();
  await settle();
  await h.step.emit("click");
  await settle();
  const shown = h.el("img-after").src;
  const asked = h.calls.filter((c) => /\/preview\//.test(c)).length;
  h.mode("pending");
  await h.step.emit("click");
  await settle();
  assert.ok(h.el("img-after").src, "never blank");
  assert.equal(h.calls.filter((c) => /\/preview\//.test(c)).length, asked, "both pictures come from the page memory");
  assert.equal(h.pending.length, 0);
  assert.notEqual(h.el("img-after").src, "");
  void shown;
});

test("TELA-RAPIDA: a new adjustment of the same photo asks only for the adjusted picture, never the original again", async () => {
  const h = harness();
  await settle();
  await openPresets(h);
  const origin = () => h.calls.filter((c) => /\/preview\/p1\?variant=before/.test(c)).length;
  const was = origin();
  assert.equal(was, 1);
  h.mode("pending");
  await pickNode(h, "palco").emit("click");
  await settle();
  assert.ok(h.el("img-after").src, "the old adjusted picture stays until the new one comes");
  assert.equal(origin(), was, "the original is the same: not asked again");
  assert.equal(h.calls.filter((c) => /\/preview\/p1\?variant=after/.test(c)).length, 2);
});

test("TELA-RAPIDA: after a photo opens, the next and the previous adjusted pictures are fetched quietly", async () => {
  const h = harness();
  ovData(h);
  l05Server(h);
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  await cellOf(h, "p2").emit("dblclick");
  await settle();
  await settle();
  const quiet = h.thumbCalls.filter((c) => /\/preview\//.test(c));
  assert.ok(quiet.some((c) => /\/preview\/p3\?variant=after&rev=1/.test(c)), "next: " + quiet.join(" "));
  assert.ok(quiet.some((c) => /\/preview\/p1\?variant=after&rev=1/.test(c)), "previous");
  const loud = h.calls.length;
  await stripGo(h, "p3");
  await settle();
  assert.equal(h.calls.filter((c, i) => i >= loud && /\/preview\/p3\?variant=after/.test(c)).length, 0, "the next one was ready");
});

/* ---- light controls: one draft at a time, the last one wins ---- */
test("TELA-RAPIDA: while a draft is on its way only the last position of the controls goes next", async () => {
  const { h } = await benchOn("p3");
  h.mode("pending");
  await slide(h, "shadows", 10, false);
  await sleep(150);
  await settle();
  assert.equal(h.drafts.length, 1);
  await slide(h, "shadows", 20, false);
  await sleep(150);
  await slide(h, "shadows", 30, false);
  await sleep(150);
  await settle();
  assert.equal(h.drafts.length, 1, "never two drafts at once");
  const first = h.pending.find(Boolean);
  assert.ok(h.fetchLog.filter((c) => c.method === "POST" && /\/preview\//.test(c.path)).every((c) => c.signal), "each draft can be called off");
  h.pending.splice(0).forEach((d) => d.resolve({ ok: true, blob: async () => ({}) }));
  void first;
  await settle();
  await settle();
  assert.equal(h.drafts.length, 2, "then only the last one");
  assert.equal(h.drafts[1].body.controls.shadows, 0.3);
});

test("TELA-RAPIDA: a replaced draft (409) is dropped in silence", async () => {
  const { h } = await benchOn("p3");
  const shown = h.el("img-after").src;
  h.mode("pending");
  await slide(h, "shadows", 10, false);
  await sleep(150);
  await settle();
  h.pending.splice(0).forEach((d) => d.resolve({ ok: false, status: 409, json: async () => ({ erro: "Prévia substituída." }) }));
  await settle();
  await settle();
  assert.equal(h.el("status-banner").textContent, "");
  assert.equal(h.el("img-after").src, shown, "the picture on show stays");
});

/* REPARO-RASCUNHO-BEGIN: only the slider draft asks the server to drop an older one. */
test("REPARO-RASCUNHO: a slider draft asks for 'the last one counts'; other pictures on the route do not", async () => {
  const { h } = await benchOn("p3");
  await slide(h, "shadows", 10, false);
  await sleep(150);
  await settle();
  assert.equal(h.drafts.length, 1);
  assert.equal(h.drafts[0].body.ultimo_vale, true, "the slider draft can be replaced");
  const src = readStatic("app.js");
  const helper = src.match(/async function fetchDraftImageBlob\([^)]*\) \{[\s\S]*?\n  \}/)[0];
  assert.doesNotMatch(helper, /true/, "crop picture and alert-fix preview are never replaced");
});
/* REPARO-RASCUNHO-END */

/* REPARO-ABERTURA-BEGIN: a folder opening in the background ends while she edits another. */
test("REPARO-ABERTURA: when an opening ends during editing, the control still held is saved on its own photo first", async () => {
  const { h } = await benchOn("p3");
  const srv = openServer(h, {
    post: { status: 202, body: openState("editando") },
    polls: [{ status: 200, body: openState("concluido", { texto: "Pronto!", fracao: 1, session_id: "s9" }) }],
  });
  await startOpening(h);
  await slide(h, "shadows", 40, false); // moved, not let go yet
  assert.equal(saves(h).length, 0);
  await sleep(POLL_WAIT);
  await settle();
  await settle();
  assert.ok(srv.seen.some((c) => c.path === "/api/sessions/s9"), "the new session was loaded");
  const saved = saves(h);
  assert.equal(saved.length, 1, "the last adjustment was not lost");
  assert.match(saved[0].path, /\/photos\/p3\/autosave$/);
  assert.equal(saved[0].body.controls.shadows, 0.4);
  assert.equal(h.el("status-banner").textContent, "Pasta aberta com sucesso.");
});
/* REPARO-ABERTURA-END */

test("TELA-RAPIDA: opening another photo calls off the draft still on its way", async () => {
  const { h } = await benchOn("p3");
  h.mode("pending");
  await slide(h, "shadows", 10, false);
  await sleep(150);
  await settle();
  const draft = h.fetchLog.filter((c) => c.method === "POST" && /\/preview\/p3$/.test(c.path)).at(-1);
  assert.ok(draft.signal);
  assert.equal(draft.signal.aborted, false);
  await stripGo(h, "p2");
  await settle();
  assert.equal(draft.signal.aborted, true);
});

/* ---- signs of work ---- */
test("TELA-RAPIDA: choosing a model says it is working and holds the list until it ends", async () => {
  const h = harness();
  let release;
  await openPresets(h, {
    handler: (path) => (/\/palco\/photo$/.test(path) ? new Promise((r) => (release = r)).then(() => undefined) : undefined),
  });
  const going = pickNode(h, "palco").emit("click");
  await settle();
  assert.equal(h.el("presets-status").textContent, "Aplicando o modelo…");
  assert.equal(h.el("presets-list").getAttribute("aria-busy"), "true");
  assert.equal(pickNode(h, "quadra").disabled, true);
  release();
  await going;
  await settle();
  assert.equal(h.el("presets-list").getAttribute("aria-busy"), "false");
  assert.match(h.el("presets-status").textContent, /Palco/);
});

test("TELA-RAPIDA: 'Ajustes guardados' gets a check mark and leaves by itself after 3 s", async () => {
  const { h } = await benchOn("p3");
  await slide(h, "shadows", 30);
  await settle();
  assert.equal(h.el("autosave-status").textContent, "Ajustes guardados");
  assert.equal(hasClass(h, "autosave-status", "autosave-saved"), true);
  assert.match(CSS25(), /\.autosave-saved::after\s*\{[^}]*content:\s*" ✓"/);
  await sleep(3100);
  assert.equal(hasClass(h, "autosave-status", "autosave-saved"), false);
  assert.match(h.el("autosave-status").textContent, /guardado sozinho/);
});

test("TELA-RAPIDA: an action on many photos says how many are being done while it works", async () => {
  let release;
  const { h } = await overview({}, ovData, {
    "left-out": () => new Promise((r) => (release = r)).then(() => undefined),
  });
  await cellClick(h, "p3");
  await cellClick(h, "p5", { ctrlKey: true });
  const going = h.el("btn-sel-leave").emit("click");
  await settle();
  assert.equal(h.el("bulk-result-text").textContent, "Aplicando a 2 fotos…");
  assert.equal(hasClass(h, "bulk-result"), false);
  release();
  await going;
  await settle();
  assert.match(h.el("bulk-result-text").textContent, /2 fotos ficam fora da gravação/);
});

/* ---- small ones ---- */
test("TELA-RAPIDA: the crop frame darkens the outside with four plain masks, not a huge shadow", async () => {
  assert.doesNotMatch(CSS25(), /box-shadow:\s*0 0 0 9999px/);
  assert.match(PAGE25(), /id="crop-mask-top"/);
  const { h } = await cropBench();
  await cropOpen(h);
  await cropDrag(h, cAt(h, 0, 0), cAt(h, 0.3, 0.3));
  const r = cropRect(h);
  cNear(cPc(h.el("crop-mask-left").style.width) - 3, r[0]);
  cNear(cPc(h.el("crop-mask-right").style.left), r[2]);
  cNear(cPc(h.el("crop-mask-top").style.height) - 3, r[1]);
  cNear(cPc(h.el("crop-mask-bottom").style.top), r[3]);
});

test("TELA-RAPIDA: the list of photos is built once per state, not on every move of the pointer", () => {
  assert.match(APP25(), /function photosMap\(\)\s*\{[^}]*photosMemo/);
});
/* TELA-RAPIDA-END */
/* PRESENCA-BEGIN: the program may only leave by itself when the page is really gone. */
test("PRESENCA: the page says it is there every 30 s for as long as it is open, apart from the update check", () => {
  const src = readStatic("app.js");
  const block = src.match(/\/\* PRESENCA-BEGIN[\s\S]*?PRESENCA-END \*\//);
  assert.ok(block, "a block of its own");
  assert.match(block[0], /setInterval\([\s\S]*"\/api\/presenca"[\s\S]*30000\)/);
  assert.doesNotMatch(block[0], /clearInterval|document\.hidden/, "never stops while the page is open");
});
/* PRESENCA-END */

// F35-BEGIN
test("F35: aesthetic controls and requests disappear", async () => {
  const h = harness();
  await settle();
  assert.equal(h.el("attention-indicator").classList.contains("hidden"), true);
  assert.equal(h.alertCalls.length, 0);
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.doesNotMatch(html, /Avisos desta foto|Tem aviso para você olhar|Com aviso \(/);
});
// F35-END

// F29-BEGIN
test("F29: temperature is labeled as relative heat with an accessible reset", () => {
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  const css = readStatic("styles.css");
  const app = readStatic("app.js");
  assert.match(html, /Temperatura \(Calor\)/);
  assert.match(html, /Frio/);
  assert.match(html, /Quente/);
  assert.match(html, /aria-label="Voltar Temperatura ao zero"/);
  assert.match(css, /temperature-track/);
  assert.match(app, /temperature: \(parseInt\(byId\("ctrl-temperature"\)\.value, 10\) \|\| 0\) \/ 100/);
  const reset = app.match(/byId\("btn-temperature-zero"\)[\s\S]*?\/\/ F29-END/);
  assert.ok(reset);
  assert.match(reset[0], /dispatchEvent\(new Event\("change"/);
  assert.match(app, /input\.addEventListener\("change", function \(\) \{ autosaveCommit\(saveKey\); \}\)/);
});
// F29-END

// F32-BEGIN
test("F32: folder submission shows the selection before opening and cancel discards it", async () => {
  const h = harness();
  await settle();
  const seen = [];
  h.extra(async (path, method, body) => {
    seen.push({path, body});
    if (path === "/api/selection") return {status: 200, body: {
      token: "selection1", total: 1, offset: 0,
      itens: [{id: "file1", nome: "foto.jpg", formato: "JPG"}]
    }};
    if (path === "/api/selection/cancel") return {status: 200, body: {cancelado: true}};
  });
  h.el("folder-input").value = "/synthetic";
  await h.el("folder-form").emit("submit");
  await settle();
  assert.equal(h.el("selection-panel").classList.contains("hidden"), false);
  assert.equal(h.el("selection-grid").children.length, 1);
  assert.equal(seen.some(x => x.path === "/api/sessions"), false);
  const label = h.el("selection-grid").children[0];
  label.children[1].onerror();
  assert.equal(label.children[3].textContent, "Não foi possível ler a prévia");
  await h.el("selection-cancel").emit("click");
  assert.equal(h.el("selection-panel").classList.contains("hidden"), true);
  assert.equal(h.el("selection-grid").children.length, 0);
  assert.equal(seen.some(x => x.path === "/api/selection/cancel"), true);
});
// F32-END

// F36-BEGIN
test("F36: whole session destination exposes fields, direct preset and transactional preview", () => {
  const app = readStatic("app.js");
  const html = fs.readFileSync("fotolote/static/index.html", "utf8");
  assert.match(html, /id="all-fields"/);
  assert.match(html, /id="all-preset"/);
  assert.match(html, /id="all-intensity"/);
  const all = app.slice(app.indexOf("/* F36-BEGIN"), app.indexOf("/* F36-END"));
  assert.match(all, /await autosaveIdle\(\)/);
  assert.match(all, /\/all\/preview-apply/);
  assert.match(all, /\/all\/apply/);
  assert.match(all, /plano: reach.plano/);
  assert.match(all, /if \(allCancelled\) return/);
  assert.match(all, /requestDraftBlob\(example.source_id, example.controles\)/);
  assert.match(all, /Todas as/);
  assert.doesNotMatch(all, /source_ids:|sel\.ids/);
});
// F36-END

// F36-BEGIN
test("F36: preview reads current slider after save and stale confirmation offers new preview", async () => {
  const h = harness();
  await settle();
  h.el("all-fields").querySelectorAll = () => [{checked: true, dataset: {field: "temperature", value: "0.2"}}];
  h.el("ctrl-temperature").value = "60";
  h.el("all-preset").value = "";
  let sent;
  h.extra(async (url, method, body) => {
    if (url.endsWith("/all/preview-apply")) {
      sent = body;
      return {status: 200, body: {plano: "frozen", exemplos: [], ignoradas: 0, fora: 0,
        excecoes_preservadas: 0, sem_mudanca: 0, vao_mudar: 2}};
    }
    if (url.endsWith("/all/apply")) return {status: 409, body: {erro: "Nova prévia necessária."}};
  });
  await h.el("btn-all-preview").emit("click");
  await settle();
  assert.equal(sent.controls.temperature, 0.6);
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  assert.match(h.el("status-banner").textContent, /nova prévia/i);
});
// F36-END

/* F33-BEGIN: "Seus ensaios" and the saved state */
const ISO = (daysAgo, hour = 14, minute = 32) => {
  const d = new Date();
  d.setDate(d.getDate() - daysAgo);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString().replace("Z", "123+00:00");
};
const clock = (iso) => {
  const d = new Date(iso);
  return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
};
const ensaio = (id, over = {}) => ({
  id, nome: "Ensaio " + id, local: "Clientes", total: 14, modo: "pasta", ultimo_uso: ISO(0),
  salvo_em: ISO(0), etapa: null, foto: null, oculto: false, situacao: "disponivel", ...over,
});
const texts = (node) => [node.textContent || "", ...(node.children || []).map(texts)].join(" ");
const findAll = (node, match, out = []) => {
  if (match(node)) out.push(node);
  (node.children || []).forEach((c) => findAll(c, match, out));
  return out;
};
const rows = (h) => h.el("library-list").children;
const button = (node, text) =>
  findAll(node, (n) => n.tagName === "BUTTON" && n.textContent === text)[0];
/* A fake program with a list of ensaios and their sessions. */
function libServer(h, { items = [ensaio("a")], aberta = null, open, sessions = {}, over } = {}) {
  const log = [];
  const state = { items: items.map((i) => ({ ...i })), aberta };
  const sessionOf = (id) => {
    const item = state.items.find((i) => i.id === id) || ensaio(id);
    return {
      ...h.data,
      session_id: id,
      summary: { read_failures: 0 },
      biblioteca: { nome: item.nome, salvo_em: item.salvo_em, etapa: item.etapa, foto: item.foto },
      ...(sessions[id] || {}),
    };
  };
  h.library(async () => ({ status: 200, body: { aberta: state.aberta, ensaios: state.items.map((i) => ({ ...i })) } }));
  h.extra(async (path, method, body) => {
    log.push({ path, method, body });
    if (over) {
      const out = await over(path, method, body);
      if (out) return out;
    }
    let m = path.match(/^\/api\/library\/([^/]+)\/(open|hide|place)$/);
    if (m && m[2] === "hide") {
      state.items.find((i) => i.id === m[1]).oculto = body.oculto;
      return { status: 200, body: { ensaios: state.items.map((i) => ({ ...i })) } };
    }
    if (m && m[2] === "place") return { status: 200, body: {} };
    if (m) return open ? open(m[1]) : { status: 200, body: openState("concluido", { session_id: m[1] }) };
    m = path.match(/^\/api\/sessions\/([^/]+)$/);
    if (m && method === "GET") return { status: 200, body: sessionOf(m[1]) };
    return undefined;
  });
  return { log, state, sessionOf, of: (re) => log.filter((c) => re.test(c.path)) };
}
/* The fake program must exist before the page starts: it is given through opts. */
function booted(server = {}, opts = {}) {
  let srv = null;
  const lazy = {};
  const h = harness({
    ...opts,
    library: async () => ({
      status: 200,
      body: { aberta: server.aberta || null, ensaios: (server.items || [ensaio("a")]).map((i) => ({ ...i })) },
    }),
    extra: async (path, method, body) => (lazy.fn ? lazy.fn(path, method, body) : null),
  });
  const real = h.extra;
  h.extra = (fn) => (lazy.fn = fn);
  srv = libServer(h, server);
  h.extra = real;
  if (opts.library) h.library(opts.library);
  return { h, srv };
}
const libReady = async (server, opts) => {
  const made = booted(server, opts);
  await settle();
  await settle();
  return made;
};

test("F33: a fresh start shows Seus ensaios and never reads the last ensaio", async () => {
  const { h } = await libReady();
  assert.equal(h.fetchLog.some((c) => c.path === "/api/sessions/latest"), false);
  assert.equal(h.fetchLog.some((c) => /^\/api\/sessions\//.test(c.path)), false);
  assert.equal(hasClass(h, "library-panel"), false);
  assert.equal(hasClass(h, "folder-form"), true);
  assert.equal(h.el("start-title").textContent, "Seus ensaios");
  assert.equal(rows(h).length, 1);
});

test("F33: without any ensaio the start screen is the one of before", async () => {
  const { h } = await libReady({ items: [] });
  assert.equal(hasClass(h, "library-panel"), true);
  assert.equal(hasClass(h, "folder-form"), false);
  assert.match(h.el("start-title").textContent, /Escolha a pasta/);
});

test("F33: reloading with an ensaio open goes on with it", async () => {
  const { h, srv } = await libReady({ aberta: "a" });
  assert.equal(srv.of(/^\/api\/sessions\/a$/).length, 1);
  assert.equal(h.el("session-name").textContent, "Ensaio a");
  assert.equal(h.fetchLog.some((c) => c.path === "/api/sessions/latest"), false);
  assert.match(texts(h.el("library-list")), /Aberto agora/);
});

test("F33: each ensaio says place, photos, last use in words and only real problems", async () => {
  const old = new Date(2020, 11, 18, 9, 5).toISOString();
  const { h } = await libReady({
    items: [
      ensaio("a"),
      ensaio("b", { ultimo_uso: ISO(1), total: 1 }),
      ensaio("c", { ultimo_uso: old, situacao: "localizar" }),
      ensaio("d", { situacao: "sem_resposta" }),
    ],
  });
  const [a, b, c, d] = rows(h).map(texts);
  assert.match(a, /em Clientes/);
  assert.match(a, /14 fotos/);
  assert.match(a, new RegExp("Usado hoje às " + clock(ISO(0))));
  assert.doesNotMatch(a, /localizad|não respondeu/);
  assert.match(b, /1 foto(?!s)/);
  assert.match(b, /Usado ontem/);
  assert.match(c, /18\/12\/2020/);
  assert.match(c, /A pasta precisa ser localizada/);
  assert.match(d, /O disco não respondeu/);
  assert.match(button(rows(h)[0], "Continuar").className, /btn-primary/);
  assert.match(button(rows(h)[2], "Localizar pasta").className, /btn-primary/);
  assert.match(button(rows(h)[2], "Continuar").className, /btn-secondary/);
});

test("F33: the search shows only with more than 5 and ignores accents and capitals", async () => {
  const few = await libReady({ items: [1, 2, 3, 4, 5].map((n) => ensaio("e" + n)) });
  assert.equal(hasClass(few.h, "library-search-row"), true);
  const items = [1, 2, 3, 4, 5].map((n) => ensaio("e" + n));
  items.push(ensaio("g", { nome: "Gestação João" }));
  const { h } = await libReady({ items });
  assert.equal(hasClass(h, "library-search-row"), false);
  h.el("library-search").value = "GESTACAO joao";
  await h.el("library-search").emit("input");
  assert.equal(rows(h).length, 1);
  assert.match(texts(rows(h)[0]), /Gestação João/);
  h.el("library-search").value = "nada";
  await h.el("library-search").emit("input");
  assert.equal(rows(h).length, 0);
  assert.equal(hasClass(h, "library-empty"), false);
});

test("F33: Ocultar dos recentes can be undone, shown again and never deletes", async () => {
  const { h, srv } = await libReady({ items: [ensaio("a"), ensaio("b")] });
  await button(rows(h)[0], "Ocultar dos recentes").emit("click");
  await settle();
  assert.deepEqual(srv.of(/library\/a\/hide$/)[0].body, { oculto: true });
  assert.equal(rows(h).length, 1);
  assert.equal(hasClass(h, "library-undo"), false);
  assert.match(h.el("library-undo-text").textContent, /Ensaio a.*nada foi apagado/i);
  await h.el("btn-library-undo").emit("click");
  await settle();
  assert.deepEqual(srv.of(/library\/a\/hide$/)[1].body, { oculto: false });
  assert.equal(rows(h).length, 2);
  await button(rows(h)[0], "Ocultar dos recentes").emit("click");
  await settle();
  assert.equal(h.el("btn-library-hidden").textContent, "Mostrar ocultos (1)");
  await h.el("btn-library-hidden").emit("click");
  await button(rows(h).find((r) => /Ensaio a/.test(texts(r))), "Voltar a mostrar").emit("click");
  await settle();
  assert.equal(srv.of(/library\/a\/hide$/).at(-1).body.oculto, false);
});

test("F33: Abrir outro brings the folder form and there is a way back", async () => {
  const { h } = await libReady();
  await h.el("btn-library-new").emit("click");
  assert.equal(hasClass(h, "folder-form"), false);
  assert.equal(hasClass(h, "library-panel"), true);
  assert.equal(hasClass(h, "btn-library-back"), false);
  await h.el("btn-library-back").emit("click");
  assert.equal(hasClass(h, "library-panel"), false);
  assert.equal(hasClass(h, "folder-form"), true);
});

test("F33: Continuar shows the bar of the ensaio and goes back to the saved photo", async () => {
  let polls = 0;
  const { h, srv } = await libReady({
    items: [ensaio("a", { etapa: "2", foto: "p2" })],
    open: () => ({ status: 202, body: openState("conferindo", { texto: "Conferindo as fotos: 1 de 2" }) }),
    over: async (path) => {
      if (path === "/api/open-jobs/t1") {
        polls += 1;
        return { status: 200, body: openState("concluido", { session_id: "a" }) };
      }
      return null;
    },
    sessions: { a: { summary: { read_failures: 3 } } },
  });
  await button(rows(h)[0], "Continuar").emit("click");
  await settle();
  assert.equal(h.el("open-progress-title").textContent, "Abrindo o ensaio Ensaio a");
  assert.equal(hasClass(h, "open-progress"), false);
  assert.equal(hasClass(h, "library-panel"), true, "the list waits behind the bar");
  await sleep(POLL_WAIT);
  await settle();
  assert.equal(polls, 1);
  assert.equal(srv.of(/library\/a\/open$/).length, 1);
  assert.equal(hasClass(h, "step-2"), false);
  assert.equal(h.el("viewer-filename") && stripCurrent(h)[0], "p2");
  assert.match(h.el("status-banner").textContent, /Ensaio aberto\. 3 fotos não puderam ser lidas/);
});

test("F33: an already open answer, the old step 3 and no saved place land on step 2", async () => {
  for (const [etapa, step] of [["3", "step-2"], [null, "step-2"], ["4", "step-4"]]) {
    const { h } = await libReady({ items: [ensaio("a", { etapa, foto: null })] });
    await button(rows(h)[0], "Continuar").emit("click");
    await settle();
    await settle();
    assert.equal(hasClass(h, step), false, "etapa " + etapa);
  }
});

test("F33: Localizar pasta opens the ensaio and shows the relink panel", async () => {
  const { h } = await libReady({ items: [ensaio("a", { situacao: "localizar" })] });
  await button(rows(h)[0], "Localizar pasta").emit("click");
  await settle();
  await settle();
  assert.equal(hasClass(h, "origin-notice"), false);
  assert.equal(hasClass(h, "step-1"), false);
});

test("F33: a second Continuar while one is opening is ignored", async () => {
  const { h, srv } = await libReady({
    items: [ensaio("a"), ensaio("b")],
    open: () => ({ status: 202, body: openState("conferindo") }),
  });
  const second = button(rows(h)[1], "Continuar");
  await button(rows(h)[0], "Continuar").emit("click");
  await settle();
  await second.emit("click");
  await settle();
  assert.equal(srv.of(/\/open$/).length, 1);
});

test("F33: a late answer of the old ensaio ends before the new one takes the screen", async () => {
  const gate = deferred();
  const made = await libReady({
    aberta: "s",
    items: [ensaio("s"), ensaio("b")],
    over: async (path) => (/groups\/split$/.test(path) ? gate.promise : null),
  });
  const { h, srv } = made;
  await goBench(h);
  const split = h.el("btn-split-group").emit("click");
  await settle();
  const going = button(rows(h).find((r) => /Ensaio b/.test(texts(r))), "Continuar").emit("click");
  await settle();
  assert.equal(srv.of(/\/open$/).length, 0, "it waits for the action on its way");
  gate.resolve({ status: 200, body: srv.sessionOf("s") });
  await split;
  await going;
  await settle();
  assert.equal(srv.of(/library\/b\/open$/).length, 1);
  assert.equal(h.el("session-name").textContent, "Ensaio b");
});

test("F33: a stale list answer never replaces a newer one", async () => {
  const { h, srv } = await libReady({ items: [ensaio("a"), ensaio("b")] });
  const slow = deferred();
  let n = 0;
  h.library(async () => {
    n += 1;
    if (n === 1) return slow.promise;
    return { status: 200, body: { aberta: null, ensaios: [ensaio("novo")] } };
  });
  const one = h.el("btn-library-back").emit("click");
  const two = h.el("btn-library-back").emit("click");
  await settle();
  slow.resolve({ status: 200, body: { aberta: null, ensaios: [ensaio("velho")] } });
  await Promise.all([one, two]);
  await settle();
  assert.match(texts(h.el("library-list")), /Ensaio novo/);
  assert.doesNotMatch(texts(h.el("library-list")), /Ensaio velho/);
});

/* ---- saved state ---- */
const AT = (h) => h.el("save-state").textContent;
const openBench = async (server = {}, opts) => {
  const made = await libReady({ aberta: "s", items: [ensaio("s")], ...server }, opts);
  await goBench(made.h);
  return made;
};
const move = async (h, value = "1.5") => {
  h.el("ctrl-exposure").value = value;
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await settle();
};
const saved = (h, iso) => ({
  status: 200,
  body: { photo: h.data.photos[0], summary: {}, groups: h.data.groups, salvo_em: iso },
});

test("F33: the saved time comes from the server and Salvo waits for the answer", async () => {
  const gate = deferred();
  const later = ISO(0, 15, 47);
  let h;
  const made = await openBench({
    over: async (path) => (/autosave$/.test(path) ? gate.promise : null),
  });
  h = made.h;
  assert.equal(AT(h), "Salvo neste computador às " + clock(ISO(0)));
  assert.equal(h.el("session-name").textContent, "Ensaio s");
  await move(h);
  assert.equal(AT(h), "Salvando…");
  gate.resolve(saved(h, later));
  await settle();
  await settle();
  assert.equal(AT(h), "Salvo neste computador às " + clock(later));
  assert.equal(hasClass(h, "btn-save-retry"), true);
});

test("F33: a control moved and not released is never called saved", async () => {
  const { h } = await openBench();
  h.el("ctrl-exposure").value = "1";
  await h.el("ctrl-exposure").emit("input");
  assert.doesNotMatch(AT(h), /Salvo/);
});

test("F33: a failed adjustment says so, keeps the value and Tentar novamente sends it again", async () => {
  let fail = true;
  const later = ISO(0, 16, 1);
  const made = await openBench({
    over: async (path) =>
      /autosave$/.test(path)
        ? fail
          ? { status: 503, body: { erro: "Não foi possível salvar. Tente.", nao_salvo: true } }
          : saved(made.h, later)
        : null,
  });
  const { h, srv } = made;
  await move(h);
  assert.equal(AT(h), "Não foi possível salvar");
  assert.equal(hasClass(h, "btn-save-retry"), false);
  assert.equal(h.el("ctrl-exposure").value, "1.5");
  fail = false;
  await h.el("btn-save-retry").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/autosave$/).length, 2);
  assert.deepEqual(srv.of(/autosave$/)[1].body.controls, { exposure_ev: 1.5 });
  assert.equal(AT(h), "Salvo neste computador às " + clock(later));
});

const splitServer = (answers) => {
  const made = { split: 0 };
  made.over = async (path) => {
    if (!/groups\/split$/.test(path)) return null;
    const next = answers[Math.min(made.split, answers.length - 1)];
    made.split += 1;
    return typeof next === "function" ? next() : next;
  };
  return made;
};
const NOT_SAVED = { status: 503, body: { erro: "Não foi possível salvar.", nao_salvo: true } };

test("F33: a group action that could not be saved is repeated once by Tentar novamente", async () => {
  const later = ISO(0, 16, 30);
  const s = splitServer([NOT_SAVED, { status: 200, body: {} }]);
  const made = await openBench({ over: (p) => s.over(p) });
  const { h } = made;
  await h.el("btn-split-group").emit("click");
  await settle();
  assert.equal(AT(h), "Não foi possível salvar");
  assert.doesNotMatch(h.el("autosave-status").textContent, /guardad(o|os) ✓|Ajustes guardados/);
  made.srv.state.items[0].salvo_em = later;
  await h.el("btn-save-retry").emit("click");
  await settle();
  await settle();
  assert.equal(s.split, 2);
  assert.match(AT(h), /^Salvo neste computador/);
  assert.equal(hasClass(h, "btn-save-retry"), true);
});

test("F33: after a lost answer the program is asked first; what it wrote is not sent twice", async () => {
  const later = ISO(0, 16, 40);
  const s = splitServer([() => { throw new TypeError("Failed to fetch"); }, { status: 200, body: {} }]);
  const made = await openBench({ over: (p) => s.over(p) });
  const { h, srv } = made;
  await h.el("btn-split-group").emit("click");
  await settle();
  assert.equal(AT(h), "Não foi possível salvar");
  srv.state.items[0].salvo_em = later;
  await h.el("btn-save-retry").emit("click");
  await settle();
  await settle();
  assert.equal(s.split, 1, "the server had written it");
  assert.match(h.el("status-banner").textContent, /Confira/);
  assert.match(AT(h), /^Salvo neste computador/);
});

test("F33: after a lost answer with nothing written the request goes once more", async () => {
  const s = splitServer([() => { throw new TypeError("Failed to fetch"); }, { status: 200, body: {} }]);
  const made = await openBench({ over: (p) => s.over(p) });
  await made.h.el("btn-split-group").emit("click");
  await settle();
  await made.h.el("btn-save-retry").emit("click");
  await settle();
  await settle();
  assert.equal(s.split, 2);
});

test("F33: a failed action is not replayed over newer changes", async () => {
  const s = splitServer([NOT_SAVED]);
  const made = await openBench({
    over: async (path) => (/autosave$/.test(path) ? saved(made.h, ISO(0, 17, 0)) : s.over(path)),
  });
  const { h } = made;
  await h.el("btn-split-group").emit("click");
  await settle();
  await move(h);
  assert.equal(AT(h), "Não foi possível salvar", "the newer save does not hide the failure");
  await h.el("btn-save-retry").emit("click");
  await settle();
  await settle();
  assert.equal(s.split, 1);
  assert.match(h.el("status-banner").textContent, /faça de novo/);
});

test("F33: a refusal by rule is not a saving failure", async () => {
  const s = splitServer([{ status: 400, body: { erro: "Este grupo não pode ser dividido." } }]);
  const made = await openBench({ over: (p) => s.over(p) });
  await made.h.el("btn-split-group").emit("click");
  await settle();
  assert.match(AT(made.h), /^Salvo/);
  assert.equal(hasClass(made.h, "btn-save-retry"), true);
});

test("F33: with an adjustment not saved another ensaio is not opened without her saying", async () => {
  const made = await openBench({
    items: [ensaio("s"), ensaio("b")],
    over: async (path) => (/autosave$/.test(path) ? NOT_SAVED : null),
  });
  const { h, srv } = made;
  await move(h);
  made.h.el("step-1").classList.remove("hidden");
  const target = rows(h).find((r) => /Ensaio b/.test(texts(r)));
  await button(target, "Continuar").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(hasClass(h, "switch-warning"), false);
  assert.match(h.el("switch-text").textContent, /1 foto.*(perde|salv)/i);
  const before = srv.of(/autosave$/).length;
  await h.el("btn-switch-retry").emit("click");
  await settle();
  await settle();
  assert.ok(srv.of(/autosave$/).length > before);
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(hasClass(h, "switch-warning"), false);
  await h.el("btn-switch-force").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/library\/b\/open$/).length, 1);
  assert.equal(h.el("session-name").textContent, "Ensaio b");
  assert.match(AT(h), /^Salvo/);
  assert.equal(hasClass(h, "switch-warning"), true);
});

test("F33: opening another folder also waits for the saving", async () => {
  const made = await openBench({
    over: async (path) => (/autosave$/.test(path) ? NOT_SAVED : null),
  });
  const { h, srv } = made;
  await move(h);
  await startOpening(h);
  await settle();
  assert.equal(srv.of(/selection\/open$|^\/api\/sessions$/).length, 0);
  assert.equal(hasClass(h, "switch-warning"), false);
});

const askServer = (answer) => ({
  items: [ensaio("a")],
  over: async (path, method, body) =>
    path === "/api/sessions" && method === "POST" ? answer(body) : null,
});
test("F33: the same folder asks and Continuar este ensaio is the default", async () => {
  const bodies = [];
  const { h, srv } = await libReady(askServer((body) => {
    bodies.push(body);
    return { status: 200, body: { ja_existe: ensaio("a", { nome: "Casamento Ana" }) } };
  }));
  await startOpening(h);
  assert.equal(hasClass(h, "group-modal"), false);
  assert.match(h.el("modal-reach-text").textContent, /Casamento Ana.*hoje às/s);
  assert.equal(h.el("btn-modal-confirm").textContent, "Continuar este ensaio");
  assert.equal(h.el("btn-modal-alt").textContent, "Começar um ensaio novo");
  assert.equal(h.focusLog.at(-1), "btn-modal-confirm");
  await h.el("btn-modal-confirm").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/library\/a\/open$/).length, 1);
  assert.equal(bodies.length, 1);
});

test("F33: Começar um ensaio novo repeats with novo and the same ids; Esc opens nothing", async () => {
  const bodies = [];
  const { h, srv } = await libReady(askServer((body) => {
    bodies.push(body);
    return body.novo
      ? { status: 202, body: openState("lendo") }
      : { status: 200, body: { ja_existe: ensaio("a") } };
  }));
  await startOpening(h);
  await h.key("Escape");
  assert.equal(hasClass(h, "group-modal"), true);
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(hasClass(h, "selection-panel"), false, "the choice stays on the screen");
  await h.el("selection-all").emit("click");
  await settle();
  await h.el("btn-modal-alt").emit("click");
  await settle();
  assert.equal(bodies.at(-1).novo, true);
  assert.equal(bodies.at(-1).token, "choice");
  assert.equal(hasClass(h, "open-progress"), false);
  assert.equal(h.el("btn-modal-alt").classList.contains("hidden"), true);
});

test("F33: closing says when another change was not saved", async () => {
  const s = splitServer([NOT_SAVED]);
  const made = await openBench({ over: (p) => s.over(p) });
  await made.h.el("btn-split-group").emit("click");
  await settle();
  await made.h.el("btn-close-app").emit("click");
  assert.match(made.h.el("close-confirm-text").textContent, /não foi salva.*perder/i);
});

test("F33: closing waits for the action on its way", async () => {
  const gate = deferred();
  const made = await openBench({
    over: async (path) => (/groups\/split$/.test(path) ? gate.promise : null),
  });
  const { h } = made;
  const posts = [];
  h.misc(async (path) => (posts.push(path), ok({})));
  const clicked = h.el("btn-split-group").emit("click");
  await settle();
  await h.el("btn-close-app").emit("click");
  const closing = h.el("btn-close-yes").emit("click");
  await settle();
  assert.deepEqual(posts, []);
  gate.resolve(NOT_SAVED);
  await clicked;
  await closing;
  await settle();
  await settle();
  assert.deepEqual(posts, [], "she was not told yet: nothing closes");
  assert.match(h.el("close-confirm-text").textContent, /não foi salva/i);
});

test("F33: the place is sent after a pause, once, and again on leaving the page", async () => {
  const made = await openBench({}, { place: true });
  const { h, srv } = made;
  await h.tick();
  const sent = () => srv.of(/library\/s\/place$/);
  assert.deepEqual(sent().at(-1).body, { etapa: "2", foto: "p1" });
  const n = sent().length;
  await h.el("btn-view-photo").emit("click");
  await h.tick();
  assert.equal(sent().length, n, "nothing changed, nothing sent");
  await stripGo(h, "p2");
  h.listeners.pagehide.forEach((f) => f());
  await settle();
  assert.deepEqual(sent().at(-1).body, { etapa: "2", foto: "p2" });
  assert.equal(h.fetchLog.filter((c) => /place$/.test(c.path)).at(-1).keepalive, true);
});

test("F33: a place that cannot be kept is silent", async () => {
  const made = await openBench(
    { over: async (p) => (/place$/.test(p) ? NOT_SAVED : null) },
    { place: true },
  );
  await made.h.tick();
  assert.match(AT(made.h), /^Salvo/);
  assert.doesNotMatch(made.h.el("status-banner").textContent || "", /salvar/i);
});

test("F33: the saved state is announced politely and Continuar is a real button", () => {
  assert.match(PAGE, /id="save-state"[^>]*role="status"[^>]*aria-live="polite"/);
  assert.match(PAGE, /id="btn-save-retry"[^>]*>Tentar novamente</);
  assert.match(PAGE, /id="library-search"/);
});
const SAVED_NOT_SHOWN = {
  status: 500,
  body: { erro: "A mudança foi salva, mas não consegui atualizar a tela. Recarregue a página.", ja_salvo: true },
};

test("F33: saved but not shown: the ensaio is read again, nothing is offered or repeated", async () => {
  const s = splitServer([SAVED_NOT_SHOWN]);
  const made = await openBench({ over: (p) => s.over(p) });
  const { h, srv } = made;
  const reads = srv.of(/^\/api\/sessions\/s$/).length;
  await h.el("btn-split-group").emit("click");
  await settle();
  assert.equal(s.split, 1);
  assert.equal(srv.of(/^\/api\/sessions\/s$/).length, reads + 1);
  assert.match(AT(h), /^Salvo/);
  assert.equal(hasClass(h, "btn-save-retry"), true);
  assert.equal(h.el("status-banner").textContent, "A mudança foi salva.");
});

test("F33: saved but not shown and the reading fails: the program's words are shown", async () => {
  let broken = false;
  const made = await openBench({
    over: async (path, method) => {
      if (/groups\/split$/.test(path)) {
        broken = true;
        return SAVED_NOT_SHOWN;
      }
      return broken && path === "/api/sessions/s" && method === "GET"
        ? { status: 500, body: { erro: "?" } }
        : null;
    },
  });
  await made.h.el("btn-split-group").emit("click");
  await settle();
  assert.match(made.h.el("status-banner").textContent, /foi salva.*Recarregue a página/);
  assert.equal(hasClass(made.h, "btn-save-retry"), true);
});

test("F33: an adjustment saved but not shown is not kept as failed nor sent again", async () => {
  const made = await openBench({ over: async (p) => (/autosave$/.test(p) ? SAVED_NOT_SHOWN : null) });
  const { h, srv } = made;
  await move(h);
  await settle();
  assert.equal(srv.of(/autosave$/).length, 1);
  assert.match(AT(h), /^Salvo/);
  assert.equal(hasClass(h, "btn-save-retry"), true);
});

test("F33: without the name of the place (network folder) the line leaves it out", async () => {
  const { h } = await libReady({ items: [ensaio("a", { local: "" })] });
  assert.doesNotMatch(texts(rows(h)[0]), /\bem\b/);
  assert.match(texts(rows(h)[0]), /14 fotos/);
});
/* F33 repair cycle */
const until = async () => {
  await sleep(10);
  await settle();
};
const warned = (h) => !hasClass(h, "switch-warning");
const twoEnsaios = (over) => ({ aberta: "s", items: [ensaio("s"), ensaio("b")], over });
const goB = (h) =>
  button(rows(h).find((r) => /Ensaio b/.test(texts(r))), "Continuar").emit("click");

test("F33-R1: Tentar novamente does not switch when it had to leave a change behind", async () => {
  const s = splitServer([NOT_SAVED]);
  const made = await openBench(
    twoEnsaios(async (path) => (/autosave$/.test(path) ? saved(made.h, ISO(0, 17, 0)) : s.over(path))),
  );
  const { h, srv } = made;
  await h.el("btn-split-group").emit("click");
  await settle();
  await move(h);
  await goB(h);
  await settle();
  await h.el("btn-switch-retry").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(warned(h), true);
  assert.match(h.el("switch-text").textContent, /faça de novo/i);
  assert.equal(hasClass(h, "btn-switch-retry"), true);
  assert.match(h.el("status-banner").textContent, /faça de novo/);
  await h.el("btn-switch-force").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/library\/b\/open$/).length, 1);
});

test("F33-R1: an adjustment the retry finds changed elsewhere does not switch either", async () => {
  let n = 0;
  const made = await openBench(
    twoEnsaios(async (path) => {
      if (!/autosave$/.test(path)) return null;
      n += 1;
      return n < 3 ? NOT_SAVED : { status: 409, body: { erro: "A foto mudou." } };
    }),
  );
  const { h, srv } = made;
  await move(h);
  await goB(h);
  await settle();
  assert.equal(warned(h), true);
  await h.el("btn-switch-retry").emit("click");
  await settle();
  await settle();
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(warned(h), true);
});

for (const [name, event] of [["release", "pointerup"], ["cancel", "pointercancel"],
  ["leaving", "blur"], ["key release", "keyup"]]) {
  test("F33-R2: the turn control let go without change (" + name + ") is not Salvando", async () => {
    const { h } = await openBench();
    h.el("crop-angle").value = "0";
    await h.el("crop-angle").emit("input");
    assert.equal(AT(h), "Salvando…");
    await h.el("crop-angle").emit(event);
    await until();
    assert.match(AT(h), /^Salvo/);
  });
}

test("F33-R2: closing the crop tool or changing ensaio drops the moving turn", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  h.el("crop-angle").value = "0";
  await h.el("crop-angle").emit("input");
  await cropKey(h, "r");
  assert.doesNotMatch(AT(h), /Salvando/);
  const made = await openBench(twoEnsaios());
  made.h.el("crop-angle").value = "0";
  await made.h.el("crop-angle").emit("input");
  await goB(made.h);
  await settle();
  await settle();
  assert.equal(made.h.el("session-name").textContent, "Ensaio b");
  assert.doesNotMatch(AT(made.h), /Salvando/);
});

for (const [name, event] of [["release", "pointerup"], ["cancel", "pointercancel"],
  ["leaving", "blur"]]) {
  test("F33-R3: a control back at its value and let go (" + name + ") is Salvo, no post", async () => {
    const { h, srv } = await openBench();
    for (const value of ["1", "0"]) {
      h.el("ctrl-exposure").value = value;
      await h.el("ctrl-exposure").emit("input");
    }
    await h.el("ctrl-exposure").emit(event);
    await until();
    assert.match(AT(h), /^Salvo/);
    assert.equal(srv.of(/autosave$/).length, 0);
  });
  test("F33-R3: a real adjustment with no change event (" + name + ") is saved", async () => {
    const made = await openBench({
      over: async (p) => (/autosave$/.test(p) ? saved(made.h, ISO(0, 17, 5)) : null),
    });
    const { h, srv } = made;
    h.el("ctrl-exposure").value = "1.5";
    await h.el("ctrl-exposure").emit("input");
    await h.el("ctrl-exposure").emit(event);
    await until();
    assert.deepEqual(srv.of(/autosave$/).map((c) => c.body.controls), [{ exposure_ev: 1.5 }]);
    assert.match(AT(h), /^Salvo/);
  });
}

test("F33-R3: release followed by change saves once", async () => {
  const made = await openBench({
    over: async (p) => (/autosave$/.test(p) ? saved(made.h, ISO(0, 17, 6)) : null),
  });
  const { h, srv } = made;
  h.el("ctrl-exposure").value = "1.5";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("pointerup");
  await h.el("ctrl-exposure").emit("change");
  await until();
  assert.equal(srv.of(/autosave$/).length, 1);
});

test("F33-R4: a list that cannot be read at start is said, with a way to try again", async () => {
  let broken = true;
  const { h, srv } = await libReady({ aberta: "a" }, {
    library: async () =>
      broken
        ? { status: 500, body: { erro: "Não consegui ler os ensaios." } }
        : { status: 200, body: { aberta: "a", ensaios: [ensaio("a")] } },
  });
  assert.equal(hasClass(h, "library-error"), false);
  assert.match(h.el("library-error-text").textContent, /Não consegui ler os ensaios\..*guardados/);
  broken = false;
  await h.el("btn-library-reload").emit("click");
  await settle();
  await settle();
  assert.equal(hasClass(h, "library-error"), true);
  assert.equal(rows(h).length, 1);
  assert.equal(srv.of(/^\/api\/sessions\/a$/).length, 1);
});

test("F33-R5: Abrir mesmo assim for a new folder is not asked again at the end", async () => {
  const made = await openBench(
    twoEnsaios(async (path, method) => {
      if (/autosave$/.test(path)) return NOT_SAVED;
      if (path === "/api/sessions" && method === "POST")
        return { status: 202, body: openState("lendo") };
      if (path === "/api/open-jobs/t1")
        return { status: 200, body: openState("concluido", { session_id: "b" }) };
      return null;
    }),
  );
  const { h } = made;
  await move(h);
  await startOpening(h);
  await h.el("btn-switch-force").emit("click");
  await settle();
  assert.match(h.storage.get("fotolote.abrindo"), /aceito/);
  await sleep(POLL_WAIT);
  await settle();
  await settle();
  assert.equal(warned(h), false);
  assert.equal(h.el("session-name").textContent, "Ensaio b");
});

test("L09: every state the program says while opening keeps the opening on the screen", async () => {
  const web = fs.readFileSync("fotolote/web.py", "utf8");
  const stages = web.match(/^OPEN_STAGES = \(([^)]*)\)/m)[1].match(/"([^"]+)"/g)
    .map((x) => x.slice(1, -1)).concat(web.match(/^CHECK_STAGE = "([^"]+)"/m)[1]);
  assert.equal(stages.includes("conferindo"), true);
  for (const stage of stages) {
    let asked = 0;
    const { h } = await openBench(twoEnsaios(async (path, method) => {
      if (path === "/api/sessions" && method === "POST")
        return { status: 202, body: openState("lendo") };
      if (path === "/api/open-jobs/t1") {
        asked += 1;
        return { status: 200, body: asked === 1
          ? openState(stage, { texto: "Conferindo as fotos: 104 de 104" })
          : openState("concluido", { session_id: "b" }) };
      }
      return null;
    }));
    await startOpening(h);
    await sleep(POLL_WAIT);
    await settle();
    await sleep(POLL_WAIT);
    await settle();
    await settle();
    assert.equal(asked, 2, stage);
    assert.equal(h.el("session-name").textContent, "Ensaio b", stage);
  }
});

test("F33-R6: on step 1 Ctrl+Z does nothing and Desfazer is off", async () => {
  const made = await openBench({ sessions: { s: { summary: { can_undo: true } } } });
  const { h, srv } = made;
  h.step.attrs["data-step"] = "1";
  await h.step.emit("click");
  await settle();
  assert.equal(h.el("btn-undo").disabled, true);
  for (const f of h.listeners.keydown)
    f({ key: "z", code: "", ctrlKey: true, target: { tagName: "BODY" }, preventDefault() {} });
  await settle();
  assert.equal(srv.of(/\/undo$/).length, 0);
  h.step.attrs["data-step"] = "2";
  await h.step.emit("click");
  await settle();
  assert.equal(h.el("btn-undo").disabled, false);
});

test("F33-R7: the warning updates and leaves when nothing is left unsaved", async () => {
  let fail = true;
  const made = await openBench(
    twoEnsaios(async (p) =>
      /autosave$/.test(p) ? (fail ? NOT_SAVED : saved(made.h, ISO(0, 17, 9))) : null,
    ),
  );
  const { h } = made;
  await move(h);
  await goB(h);
  await settle();
  assert.equal(warned(h), true);
  fail = false;
  await move(h, "1.7");
  await settle();
  assert.equal(warned(h), false);
});

test("F33-R8: dragging the crop frame is not Salvo", async () => {
  const { h } = await cropBench();
  await cropOpen(h);
  h.el("save-state").textContent = "Salvo";
  await h.el("crop-stage").emit("pointerdown", {
    clientX: cAt(h, 0, 0)[0], clientY: cAt(h, 0, 0)[1], pointerId: 1, button: 0,
  });
  assert.equal(AT(h), "Salvando…");
});

test("F33-R9: arriving keeps the saved step and never sends the step of the other one", async () => {
  const { h, srv } = await libReady(
    {
      aberta: "a",
      items: [ensaio("a"), ensaio("b", { etapa: "4", foto: "p2" })],
      open: () => ({ status: 202, body: openState("conferindo") }),
      over: async (path) =>
        path === "/api/open-jobs/t1"
          ? { status: 200, body: openState("concluido", { session_id: "b" }) }
          : null,
    },
    { place: true },
  );
  await goB(h);
  await settle();
  await goBench(h);
  await sleep(POLL_WAIT);
  await settle();
  await settle();
  await h.tick();
  assert.equal(hasClass(h, "step-4"), false);
  assert.deepEqual(srv.of(/library\/b\/place$/).map((c) => c.body.etapa).filter((e) => e !== "4"), []);
});

test("F33-R10: after Usar esta pasta the list is read again; one orange button on step 1", async () => {
  const made = await libReady({ aberta: "a", items: [ensaio("a", { situacao: "localizar" })] });
  const { h } = made;
  assert.doesNotMatch(button(rows(h)[0], "Continuar").className, /btn-primary/);
  assert.doesNotMatch(button(rows(h)[0], "Localizar pasta").className, /btn-primary/);
  assert.doesNotMatch(h.el("btn-library-new").className || "", /btn-primary/);
  assert.match(h.el("btn-library-new").className, /btn-secondary/);
  h.care(async (path, method) => ({
    status: 200,
    body: /apply$/.test(path)
      ? { texto: "Pronto.", state: null }
      : { estado: "pronta", resultado: { encontradas: 2 } },
  }));
  h.library(async () => ({
    status: 200,
    body: { aberta: "a", ensaios: [ensaio("a", { nome: "Nome novo" })] },
  }));
  h.el("relink-input").value = "/novo";
  await h.el("btn-relink-search").emit("click");
  await settle();
  await h.el("btn-relink-apply").emit("click");
  await settle();
  await settle();
  assert.match(texts(h.el("library-list")), /Nome novo/);
  assert.doesNotMatch(texts(h.el("library-list")), /precisa ser localizada/);
});
/* F33-END */

/* F34-BEGIN: menu of the ensaio, copy of the adjustments, restore and settings */
const PAGE34 = () => fs.readFileSync("fotolote/static/index.html", "utf8");
const APP34 = () => readStatic("app.js");
const part34 = (id, next) => (PAGE34().split(`id="${id}"`)[1] || "").split(next)[0];
const click = async (h, id) => {
  await h.el(id).emit("click");
  await settle();
  await settle();
};
const press34 = async (h, key, id, extra = {}) => {
  const seen = { prevented: false };
  for (const f of h.listeners.keydown || [])
    f({ key, code: "", target: id ? h.el(id) : { tagName: "BODY" },
      preventDefault() { seen.prevented = true; }, stopImmediatePropagation() {}, ...extra });
  await settle();
  return seen;
};
const focused = (h) => h.doc.activeElement && h.doc.activeElement.id;
const okBody = (body, status = 200) => ({ status, body });
const COPY = { em: "2026-12-21T14:32:00-03:00", arquivo: "ajustes-a.json",
  pasta: "D:\\Cópias", mudou_depois: true };
const INSPECT = { nome: "Casamento", criado_em: "2026-12-20T09:05:00-03:00", fotos: 318,
  aviso_motor: "Esta cópia dos ajustes foi feita por outra versão do programa.",
  aviso_escopo: "Esta cópia vale só para as 318 fotos escolhidas." };
/* the program always sends a sentence while it checks, as fotolote/archive.py does */
const WORKING34 = "Conferindo as fotos desta pasta.";
const run34 = (estado, over = {}) => ({ estado, conferidas: 0, total: 10,
  texto: estado === "conferindo" ? WORKING34 : "", resultado: null, sessao: null, ...over });
async function careServer(h, handlers = {}) {
  h.care(careApiFor({
    "GET /archive": () => okBody({ copia: null }),
    "GET /api/cache": () => okBody({ arquivos: 2, bytes: 5, texto: "As prévias ocupam 5 MB." }),
    "GET /api/archive/restore": () => okBody(run34("nenhuma")),
    ...handlers,
  }));
}
async function copyOpen(h, handlers) {
  await careServer(h, handlers);
  await click(h, "btn-ensaio-menu");
  await click(h, "btn-menu-copy");
}
async function restoreOpen(h, handlers, picks) {
  await careServer(h, handlers);
  if (picks) h.misc(async () => okBody({ caminho: picks }));
  await click(h, "btn-restore-window");
}
const posts = (h, re) => h.careCalls.filter((c) => c.method === "POST" && re.test(c.path));

test("F34: the care block left step 1 and each function has one place", () => {
  const page = PAGE34();
  assert.doesNotMatch(page, /care-details|care-summary|Cuidar deste ensaio/);
  assert.doesNotMatch(page, /id="btn-relink-open"/);
  const settings = part34("settings-window", "<!-- F34-SETTINGS-END");
  for (const id of ["cache-text", "btn-cache-clear", "cache-confirm", "btn-cache-yes",
    "btn-cache-no", "cache-message", "update-version", "chk-update-check", "btn-diagnostics",
    "diagnostics-note", "btn-settings-close"])
    assert.ok(settings.includes(`id="${id}"`), `${id} is not in the settings window`);
  assert.match(settings, /Armazenamento/);
  assert.match(settings, /Liberar espaço das prévias/);
  assert.match(settings, /Procurar versão nova ao abrir/);
  const top = page.split('id="app-top"')[1].split("</header>")[0];
  assert.doesNotMatch(top, /Configurações/, "the top line stays in one row on a small screen");
  const step = page.split('id="step-1"')[1].split("<!-- PASSO 2")[0];
  for (const id of ["btn-settings", "btn-settings-form"])
    assert.match(step, new RegExp(`id="${id}"[^>]*>\\s*Configurações\\s*<`));
  for (const id of ["settings-window", "copy-window", "restore-window"])
    assert.match(page, new RegExp(
      `id="${id}"[^>]*role="dialog"[^>]*aria-modal="true"[^>]*aria-labelledby="`));
});

test("F34: the menu of the ensaio works by keyboard and Esc gives the focus back", async () => {
  const h = harness();
  await ready(h);
  assert.match(PAGE34(), /id="btn-ensaio-menu"[^>]*aria-haspopup="menu"/);
  assert.match(part34("ensaio-menu", "</div>"), /Criar cópia dos ajustes[\s\S]*Localizar pasta/);
  await click(h, "btn-ensaio-menu");
  assert.equal(hasClass(h, "ensaio-menu"), false);
  assert.equal(h.el("btn-ensaio-menu").getAttribute("aria-expanded"), "true");
  assert.equal(focused(h), "btn-menu-copy");
  await press34(h, "ArrowDown", "btn-menu-copy");
  assert.equal(focused(h), "btn-menu-find");
  await press34(h, "ArrowDown", "btn-menu-find");
  assert.equal(focused(h), "btn-menu-copy");
  await press34(h, "End", "btn-menu-copy");
  assert.equal(focused(h), "btn-menu-find");
  await press34(h, "Escape", "btn-menu-find");
  assert.equal(hasClass(h, "ensaio-menu"), true);
  assert.equal(focused(h), "btn-ensaio-menu");
  assert.equal(h.el("btn-ensaio-menu").getAttribute("aria-expanded"), "false");
  await click(h, "btn-ensaio-menu");
  const tab = await press34(h, "Tab", "btn-menu-copy");
  assert.equal(tab.prevented, false);
  assert.equal(hasClass(h, "ensaio-menu"), true);
});

test("F34: Localizar pasta opens the relink panel and returns to the menu", async () => {
  const h = harness();
  await ready(h);
  await careServer(h);
  await click(h, "btn-ensaio-menu");
  await click(h, "btn-menu-find");
  assert.equal(hasClass(h, "ensaio-menu"), true);
  assert.equal(hasClass(h, "origin-notice"), false);
  assert.equal(focused(h), "relink-input");
  await click(h, "btn-relink-close");
  assert.equal(focused(h), "btn-ensaio-menu");
  assert.match(part34("origin-notice", "</section>"),
    /Vamos conferir as fotos antes de religar os ajustes\./);
});

test("F34: the copy window explains itself, shows the last copy and later changes", async () => {
  const h = harness();
  await ready(h);
  await copyOpen(h, { "GET /archive": () => okBody({ copia: COPY }) });
  assert.equal(hasClass(h, "copy-window"), false);
  const words = part34("copy-window", "<!-- F34-COPY-END").replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ");
  assert.match(words, /Salva um arquivo com suas decisões até agora\. Guarde as fotos separadamente\./);
  assert.match(words, /outro disco ou pen drive/);
  assert.match(words, /se o disco estragar/);
  assert.doesNotMatch(words, /backup|protegid/i);
  const last = h.el("copy-last").textContent;
  assert.match(last, /21\/12\/2026 às \d\d:\d\d/);
  assert.match(last, /ajustes-a\.json/);
  assert.ok(last.includes("D:\\Cópias"));
  assert.match(h.el("copy-changed").textContent, /mudanças depois dessa cópia/);
  await click(h, "btn-copy-close");
  await copyOpen(h, {});
  assert.match(h.el("copy-last").textContent, /Ainda não há cópia/);
  assert.equal(h.el("copy-changed").textContent, "");
});

test("F34: a last copy that cannot be read is said with the words of the program", async () => {
  const h = harness();
  await ready(h);
  const erro = "Não consegui ler a última cópia.";
  await copyOpen(h, { "GET /archive": () => okBody({ erro }, 503) });
  assert.equal(h.el("copy-last").textContent, erro);
});

test("F34: the copy is only asked for after the pending saving ends", async () => {
  const gate = deferred();
  const made = await openBench({
    over: async (path) => (/autosave$/.test(path) ? gate.promise : null),
  });
  const { h } = made;
  await careServer(h, { "POST /archive": () => okBody({ arquivo: "a.json", pasta: "E:\\x",
    texto: "Criei a cópia.", copia: { ...COPY, mudou_depois: false } }) });
  await move(h);
  await click(h, "btn-ensaio-menu");
  await click(h, "btn-menu-copy");
  h.el("archive-dest-input").value = "E:\\x";
  h.el("btn-archive-save").emit("click"); // it ends only after the saving
  await settle();
  assert.equal(posts(h, /archive$/).length, 0, "the adjustment is still on its way");
  assert.match(h.el("archive-message").textContent, /Salvando/);
  gate.resolve(saved(h, ISO(0, 15, 0)));
  await settle();
  await settle();
  await settle();
  assert.equal(posts(h, /archive$/).length, 1);
  assert.deepEqual(posts(h, /archive$/)[0].body, { pasta: "E:\\x" });
});

test("F34: when the saving failed no copy is made and the window says why", async () => {
  const made = await openBench({
    over: async (path) => (/autosave$/.test(path) ? NOT_SAVED : null),
  });
  const { h } = made;
  await careServer(h, {});
  await move(h);
  await click(h, "btn-ensaio-menu");
  await click(h, "btn-menu-copy");
  h.el("archive-dest-input").value = "E:\\x";
  await click(h, "btn-archive-save");
  assert.equal(posts(h, /archive$/).length, 0);
  assert.match(h.el("archive-message").textContent, /Não criei a cópia.*não (foi|foram) salv/);
  assert.equal(hasClass(h, "copy-window"), false);
  assert.equal(h.el("archive-dest-input").value, "E:\\x");
});

test("F34: a full disk keeps the window open with the destination filled", async () => {
  const h = harness();
  await ready(h);
  const erro = "O disco escolhido está cheio. Nenhum arquivo foi criado.";
  await copyOpen(h, { "POST /archive": () => okBody({ erro }, 400) });
  h.el("archive-dest-input").value = "  ";
  await click(h, "btn-archive-save");
  assert.equal(posts(h, /archive$/).length, 0);
  assert.match(h.el("archive-message").textContent, /pasta/);
  h.el("archive-dest-input").value = "E:\\cheio";
  await click(h, "btn-archive-save");
  assert.equal(h.el("archive-message").textContent, erro);
  assert.equal(h.el("app-main").inert, true, "the window is still the thing on screen");
  assert.equal(hasClass(h, "copy-window"), false);
  assert.equal(h.el("archive-dest-input").value, "E:\\cheio");
  assert.equal(h.el("btn-archive-save").disabled, false);
});

test("F34: success comes only with the answer and keeps the reservation", async () => {
  const h = harness();
  await ready(h);
  const gate = deferred();
  await copyOpen(h, { "POST /archive": () => gate.promise });
  h.el("archive-dest-input").value = "E:\\x";
  h.el("btn-archive-save").emit("click"); // it ends only with the answer
  await settle();
  assert.match(h.el("archive-message").textContent, /Criando a cópia/);
  assert.doesNotMatch(h.el("archive-message").textContent, /Criei|criada/);
  const texto = "A cópia foi criada e conferida, mas não consegui anotar isso no programa.";
  gate.resolve(okBody({ arquivo: "b.json", pasta: "E:\\x", texto, anotada: false,
    copia: { ...COPY, arquivo: "b.json", pasta: "E:\\x", mudou_depois: false } }));
  await settle();
  await settle();
  const said = h.el("archive-message").textContent;
  assert.equal(said, texto, "file and folder are said once, in the last copy");
  assert.match(h.el("copy-last").textContent, /b\.json\. Pasta: E:\\x/);
  assert.match(h.el("copy-changed").textContent, /Nenhuma mudança depois/);
});

test("F34: cancelling the folder or the file window changes nothing", async () => {
  const h = harness();
  await ready(h);
  await copyOpen(h, {});
  h.misc(async () => okBody({ caminho: null, cancelado: true }));
  h.el("archive-dest-input").value = "E:\\antes";
  await click(h, "btn-archive-pick");
  assert.equal(h.el("archive-dest-input").value, "E:\\antes");
  await click(h, "btn-copy-close");
  await restoreOpen(h, {});
  h.el("restore-file-input").value = "";
  await click(h, "btn-restore-file-pick");
  assert.equal(h.el("restore-file-input").value, "");
  assert.equal(posts(h, /inspect/).length, 0);
  h.misc(async () => okBody({ indisponivel: true, texto: "Cole o caminho do arquivo." }));
  await click(h, "btn-restore-file-pick");
  assert.equal(h.el("restore-file-note").textContent, "Cole o caminho do arquivo.");
});

test("F34: the copy is read and shown with its warnings before Restaurar is offered", async () => {
  const h = harness();
  await ready(h);
  await restoreOpen(h, { "POST /api/archive/inspect": () => okBody(INSPECT) }, "E:\\a.json");
  assert.equal(h.el("btn-restore-start").disabled, true);
  assert.equal(hasClass(h, "restore-folder-box"), true);
  await click(h, "btn-restore-file-pick");
  assert.deepEqual(posts(h, /inspect/)[0].body, { arquivo: "E:\\a.json" });
  assert.equal(hasClass(h, "restore-info"), false);
  const info = h.el("restore-info-text").textContent;
  assert.match(info, /Casamento/);
  assert.match(info, /20\/12\/2026/);
  assert.match(info, /318 fotos/);
  assert.equal(h.el("restore-engine").textContent, INSPECT.aviso_motor);
  assert.equal(h.el("restore-scope").textContent, INSPECT.aviso_escopo);
  assert.equal(h.el("btn-restore-start").disabled, false);
  assert.match(part34("restore-window", "<!-- F34-RESTORE-END"),
    /Um novo ensaio será criado sem substituir o atual\./);
  h.el("restore-file-input").value = "E:\\outro.json";
  await h.el("restore-file-input").emit("input");
  assert.equal(h.el("btn-restore-start").disabled, true);
  assert.equal(hasClass(h, "restore-info"), true);
});

test("F34: a refused file says why and offers nothing", async () => {
  const h = harness();
  await ready(h);
  const erro = "Este arquivo não é uma cópia dos ajustes.";
  await restoreOpen(h, { "POST /api/archive/inspect": () => okBody({ erro }, 400) });
  h.el("restore-file-input").value = "E:\\foto.json";
  await click(h, "btn-restore-read");
  assert.equal(h.el("restore-message").textContent, erro);
  assert.equal(hasClass(h, "restore-folder-box"), true);
  assert.equal(h.el("btn-restore-start").disabled, true);
  await click(h, "btn-restore-start");
  assert.equal(posts(h, /restore$/).length, 0);
});

test("F34: restoring shows progress and opens the new ensaio the way Continuar does", async () => {
  const made = await openBench({ items: [ensaio("s"), ensaio("novo", { nome: "Casamento" })] });
  const { h, srv } = made;
  let polls = 0;
  await restoreOpen(h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => okBody(run34("conferindo"), 202),
    "GET /api/archive/restore": () => {
      polls += 1;
      if (polls === 1) return okBody(run34("nenhuma"));
      if (polls === 2) return okBody(run34("conferindo", { conferidas: 4 }));
      return okBody(run34("aplicada", { texto: "Encontrei 9 de 10 fotos.", sessao: "novo",
        resultado: { texto: "Encontrei 9 de 10 fotos.", aviso_motor: null } }));
    },
  });
  h.el("restore-file-input").value = "E:\\a.json";
  await click(h, "btn-restore-read");
  h.el("restore-folder-input").value = "";
  await click(h, "btn-restore-start");
  assert.equal(posts(h, /restore$/).length, 0, "the folder is still missing");
  h.el("restore-folder-input").value = "E:\\fotos";
  await click(h, "btn-restore-start");
  assert.deepEqual(posts(h, /restore$/)[0].body, { arquivo: "E:\\a.json", pasta: "E:\\fotos" });
  await h.tick();
  assert.equal(h.el("restore-message").textContent, "Conferindo as fotos desta pasta. 4 de 10");
  assert.equal(hasClass(h, "btn-restore-open"), true);
  await h.tick();
  assert.equal(h.el("restore-message").textContent, "Encontrei 9 de 10 fotos.");
  assert.equal(hasClass(h, "btn-restore-open"), false);
  assert.equal(hasClass(h, "btn-restore-start"), true, "one main button");
  assert.equal(srv.of(/\/open$/).length, 0, "nothing opens by itself");
  const before = srv.log.length;
  await click(h, "btn-restore-open");
  const after = srv.log.slice(before).filter((c) => !/library$/.test(c.path));
  assert.equal(after[0].path, "/api/library/novo/open");
  assert.equal(hasClass(h, "restore-window"), true);
  assert.equal(h.el("session-name").textContent, "Casamento");
});

test("F34: a restore that fails leaves the open ensaio and the list as they were", async () => {
  const made = await openBench();
  const { h, srv } = made;
  const texto = "Não consegui restaurar os ajustes. Nada mudou no ensaio atual.";
  await restoreOpen(h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => okBody(run34("falhou", { texto }), 202),
  });
  h.el("restore-file-input").value = "E:\\a.json";
  await click(h, "btn-restore-read");
  h.el("restore-folder-input").value = "E:\\fotos";
  const lists = srv.of(/library$/).length;
  await click(h, "btn-restore-start");
  assert.equal(h.el("restore-message").textContent, texto);
  assert.equal(hasClass(h, "btn-restore-open"), true);
  assert.equal(h.el("session-name").textContent, "Ensaio s");
  assert.equal(srv.of(/\/open$/).length, 0);
  assert.equal(srv.of(/library$/).length, lists);
  assert.equal(h.el("btn-restore-start").disabled, false);
});

test("F34: cancel is only said when the program cancelled", async () => {
  const h = harness();
  await ready(h);
  let refuse = false;
  const committing = "Já estou terminando de restaurar os ajustes. Aguarde um instante.";
  await restoreOpen(h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => okBody(run34("conferindo"), 202),
    "POST /api/archive/restore/cancel": () => okBody(refuse
      ? run34("conferindo", { texto: committing, conferidas: 10 })
      : run34("cancelada", { texto: "Restauração cancelada. Nada mudou." })),
  });
  h.el("restore-file-input").value = "E:\\a.json";
  await click(h, "btn-restore-read");
  h.el("restore-folder-input").value = "E:\\fotos";
  await click(h, "btn-restore-start");
  assert.equal(hasClass(h, "btn-restore-cancel"), false);
  await click(h, "btn-restore-cancel");
  assert.equal(h.el("restore-message").textContent, "Restauração cancelada. Nada mudou.");
  assert.equal(h.pendingTimers(), 0);
  refuse = true;
  await click(h, "btn-restore-start");
  await click(h, "btn-restore-cancel");
  assert.equal(h.el("restore-message").textContent, committing);
  assert.doesNotMatch(h.el("restore-message").textContent, /cancel/i);
  assert.equal(hasClass(h, "btn-restore-cancel"), true);
  assert.equal(h.pendingTimers(), 1);
});

test("F34: preparing restarts the count with the sentence of the program, and can stop", async () => {
  const h = harness();
  await ready(h);
  const preparing = "Preparando as fotos para o ensaio restaurado.";
  let n = 0;
  await restoreOpen(h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => okBody(run34("conferindo", { conferidas: 9 }), 202),
    "GET /api/archive/restore": () => okBody(n++ === 0
      ? run34("nenhuma") : run34("conferindo", { texto: preparing, conferidas: 0 })),
    "POST /api/archive/restore/cancel": () => okBody(
      run34("cancelada", { texto: "Conferência cancelada. Nada foi alterado." })),
  });
  h.el("restore-file-input").value = "E:\\a.json";
  await click(h, "btn-restore-read");
  h.el("restore-folder-input").value = "E:\\fotos";
  await click(h, "btn-restore-start");
  await h.tick();
  assert.equal(h.el("restore-message").textContent, preparing + " 0 de 10");
  assert.equal(h.el("restore-bar").getAttribute("aria-valuenow"), "0");
  assert.equal(hasClass(h, "btn-restore-cancel"), false);
  await click(h, "btn-restore-cancel");
  assert.match(h.el("restore-message").textContent, /cancelada/);
});

test("F34: reloading in the middle finds the restore again", async () => {
  let polls = 0;
  const h = harness({
    extra: async (path) => {
      if (path !== "/api/archive/restore") return null;
      polls += 1;
      return okBody(run34("conferindo", { conferidas: polls }));
    },
  });
  await settle();
  await settle();
  assert.equal(hasClass(h, "restore-window"), false);
  assert.equal(h.el("restore-message").textContent, "Conferindo as fotos desta pasta. 1 de 10");
  assert.equal(h.pendingTimers(), 1);
  await h.tick();
  assert.equal(h.el("restore-message").textContent, "Conferindo as fotos desta pasta. 2 de 10");
});

test("F34: settings measure the previews and never show unknown as zero", async () => {
  const h = harness();
  await ready(h);
  await careServer(h, { "GET /api/cache": () => okBody({ arquivos: null, bytes: null,
    texto: "Não consegui medir o espaço das prévias agora." }) });
  assert.equal(h.careCalls.filter((c) => /cache/.test(c.path)).length, 0);
  await click(h, "btn-settings");
  assert.equal(hasClass(h, "settings-window"), false);
  assert.match(h.el("cache-text").textContent, /[Tt]amanho desconhecido/);
  assert.match(h.el("cache-text").textContent, /Não consegui medir/);
  assert.doesNotMatch(h.el("cache-text").textContent, /\b0\b/);
});

test("F34: freeing space confirms, shows what stayed in use and measures again", async () => {
  const h = harness();
  await ready(h);
  let used = "As prévias ocupam 178 MB neste computador.";
  const done = "Liberei 170 MB. 1 prévia não pôde ser removida (8 MB), talvez por estar em uso.";
  await careServer(h, {
    "GET /api/cache": () => okBody({ arquivos: 9, bytes: 9, texto: used }),
    "POST /api/cache/clear": () => {
      used = "As prévias ocupam 8 MB neste computador.";
      return okBody({ arquivos_removidos: 8, nao_removidos: 1, texto: done });
    },
  });
  await click(h, "btn-settings");
  await click(h, "btn-cache-clear");
  assert.equal(posts(h, /cache/).length, 0);
  assert.equal(hasClass(h, "cache-confirm"), false);
  assert.equal(hasClass(h, "btn-cache-clear"), true, "one orange button");
  assert.equal(focused(h), "btn-cache-no");
  await click(h, "btn-cache-no");
  assert.equal(focused(h), "btn-cache-clear");
  await click(h, "btn-cache-clear");
  await click(h, "btn-cache-yes");
  assert.equal(h.el("cache-message").textContent, done);
  assert.equal(h.el("cache-text").textContent, used);
});

test("F34: a busy program refuses the cleaning with its own words", async () => {
  const h = harness();
  await ready(h);
  const erro = "Há uma gravação em andamento. Espere terminar.";
  await careServer(h, { "POST /api/cache/clear": () => okBody({ erro }, 400) });
  await click(h, "btn-settings");
  await click(h, "btn-cache-clear");
  await click(h, "btn-cache-yes");
  assert.equal(h.el("cache-message").textContent, erro);
});

const WINDOWS34 = [
  ["settings-window", "btn-settings", null, "btn-settings-close"],
  ["settings-window", "btn-settings-form", null, "btn-settings-close"],
  ["copy-window", "btn-ensaio-menu", "btn-menu-copy", "btn-copy-close"],
  ["restore-window", "btn-restore-window", null, "btn-restore-close"],
  ["restore-window", "btn-restore-window-form", null, "btn-restore-close"],
];
test("F34: each window keeps the focus, closes with Esc and gives the focus back", async () => {
  for (const [win, opener, item, close] of WINDOWS34) {
    const h = harness();
    await ready(h);
    await careServer(h);
    await click(h, opener);
    if (item) await click(h, item);
    assert.equal(hasClass(h, win), false, win);
    assert.equal(h.el("app-main").inert, true, "the page behind is off");
    assert.equal(h.el("app-top").inert, true);
    const first = focused(h);
    assert.ok(first, `${win} takes the focus`);
    const seen = [];
    for (let i = 0; i < 12; i++) {
      const tab = await press34(h, "Tab", focused(h));
      assert.equal(tab.prevented, true, "Tab never leaves the window");
      seen.push(focused(h));
    }
    assert.ok(seen.includes(close) && seen.includes(first), `${win}: ${seen}`);
    await press34(h, "Escape", focused(h));
    assert.equal(hasClass(h, win), true, win);
    assert.equal(h.el("app-main").inert, false);
    assert.equal(focused(h), opener);
  }
});

test("F34: the shortcuts of the editor do nothing with a window or the menu open", async () => {
  for (const opener of ["btn-settings", "btn-ensaio-menu"]) {
    const { h, srv } = await openBench();
    await careServer(h);
    await click(h, opener);
    assert.equal(hasClass(h, opener === "btn-settings" ? "settings-window" : "ensaio-menu"),
      false);
    const before = h.calls.length;
    const panels = () => ["step-1", "step-2", "overview", "crop-controls"]
      .map((id) => hasClass(h, id)).join();
    const was = panels();
    for (const key of ["x", "g", "r", "e", "ArrowRight", "ArrowLeft", " "]) await press34(h, key);
    await press34(h, "z", null, { ctrlKey: true });
    assert.equal(h.calls.length, before, opener);
    assert.equal(srv.of(/left-out|undo/).length, 0);
    assert.equal(panels(), was);
  }
});

test("F34: the old words left the screen and the new windows speak plainly", () => {
  const page = PAGE34();
  const app = APP34();
  for (const old of ["Guardar as decisões", "Guardando as decisões", "Trazer decisões",
    "Ensaio trazido", "ensaio trazido", ">Trazer<", "arquivo de decisões", "Arquivo de decisões",
    "Mostrar onde", "Mostre onde a pasta", "onde a pasta das fotos está."])
    assert.ok(!page.includes(old) && !app.includes(old), `old words still there: ${old}`);
  const html = ["origin-notice", "settings-window", "copy-window", "restore-window"]
    .map((id) => part34(id, id === "origin-notice" ? "</section>" : "-END -->")).join(" ");
  const code = app.split("/* F34-BEGIN").slice(1).map((p) => p.split("/* F34-END")[0]).join(" ");
  assert.ok(html.length > 500 && code.length > 500);
  const visible = html.replace(/<[^>]+>/g, " ") + (code.match(/"[^"\n]{3,}"/g) || [])
    .filter((x) => !/^"\/api|^"[a-z0-9-]+"$/.test(x)).join(" ");
  for (const word of [/backup/i, /\bjson\b/i, /\bcache\b/i, /\bhash\b/i, /\bapi\b/i, /manifesto/i])
    assert.doesNotMatch(visible, word);
});
/* review repairs */
const DONE34 = () => run34("aplicada", { texto: "Encontrei 9.", sessao: "novo",
  resultado: { texto: "Encontrei 9.", aviso_motor: INSPECT.aviso_motor } });
async function restored(server = {}) {
  const made = await openBench({ items: [ensaio("s"), ensaio("novo")], ...server });
  let applied = false;
  await restoreOpen(made.h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => {
      applied = true;
      return okBody(DONE34(), 202);
    },
    "GET /api/archive/restore": () => okBody(applied ? DONE34() : run34("nenhuma")),
  });
  made.h.el("restore-file-input").value = "E:\\a.json";
  await click(made.h, "btn-restore-read");
  made.h.el("restore-folder-input").value = "E:\\fotos";
  await click(made.h, "btn-restore-start");
  return made;
}
const offersOpen = (h, why) => {
  assert.equal(hasClass(h, "btn-restore-open"), false, why);
  assert.equal(hasClass(h, "btn-restore-start"), true, why + ": no second restore");
};

test("F34-R1: a failed or abandoned opening keeps the restored ensaio on offer", async () => {
  const failed = await restored({ open: () => okBody({ erro: "Não consegui abrir." }, 500) });
  await click(failed.h, "btn-restore-open");
  await click(failed.h, "btn-restore-window");
  offersOpen(failed.h, "the opening failed");

  const stay = await restored({
    over: async (path) => (/autosave$/.test(path) ? NOT_SAVED : null),
  });
  await click(stay.h, "btn-restore-close");
  await move(stay.h);
  await click(stay.h, "btn-restore-window");
  await click(stay.h, "btn-restore-open");
  assert.equal(hasClass(stay.h, "switch-warning"), false);
  await click(stay.h, "btn-switch-stay");
  await click(stay.h, "btn-restore-window");
  offersOpen(stay.h, "she stayed");
});

test("F34-R1: once the restored ensaio is on screen the window starts clean", async () => {
  const { h } = await restored();
  await click(h, "btn-restore-open");
  await click(h, "btn-restore-window");
  assert.equal(hasClass(h, "btn-restore-open"), true);
  assert.equal(h.el("restore-file-input").value, "");
  assert.equal(h.el("restore-folder-input").value, "");
  assert.equal(hasClass(h, "restore-info"), true);
  assert.equal(h.el("restore-message").textContent, "");
});

test("F34-R2: an adjustment refused before the copy means no copy, and the reason", async () => {
  for (const status of [409, 404]) {
    const made = await openBench({
      over: async (path) => (/autosave$/.test(path)
        ? { status, body: { erro: "Esta foto mudou em outro lugar." } } : null),
    });
    const { h } = made;
    await careServer(h, { "POST /archive": () => okBody({ texto: "Criei.", copia: COPY }) });
    h.el("ctrl-exposure").value = "1.5";
    await h.el("ctrl-exposure").emit("input");
    await click(h, "btn-ensaio-menu");
    await click(h, "btn-menu-copy");
    h.el("archive-dest-input").value = "E:\\x";
    await click(h, "btn-archive-save");
    assert.equal(posts(h, /archive$/).length, 0, String(status));
    assert.match(h.el("archive-message").textContent,
      /Não criei a cópia: uma foto mudou em outro lugar/);
    await click(h, "btn-archive-save");
    assert.equal(posts(h, /archive$/).length, 1, "asked again, after being told");
  }
});

test("F34-R3: the finished restore can give way to another copy", async () => {
  const { h } = await restored();
  assert.equal(hasClass(h, "btn-restore-again"), false);
  await click(h, "btn-restore-again");
  assert.equal(h.el("restore-file-input").value, "");
  assert.equal(h.el("restore-folder-input").value, "");
  assert.equal(h.el("restore-message").textContent, "");
  assert.equal(hasClass(h, "btn-restore-open"), true);
  assert.equal(hasClass(h, "btn-restore-again"), true);
  assert.equal(focused(h), "restore-file-input");
  await click(h, "btn-restore-close");
  await click(h, "btn-restore-window");
  assert.equal(hasClass(h, "btn-restore-open"), true, "she already left that result");
  assert.match(part34("restore-window", "<!-- F34-RESTORE-END"),
    /id="btn-restore-again"[^>]*class="btn btn-secondary[^>]*>Restaurar outra cópia</);
});

test("F34-R3: after a reload the result comes with what it is about", async () => {
  const h = harness();
  await ready(h);
  await careServer(h, { "GET /api/archive/restore": () => okBody(DONE34()) });
  await click(h, "btn-restore-window");
  offersOpen(h, "not opened yet");
  assert.equal(h.el("restore-info-text").textContent,
    "A última restauração criou um ensaio novo, que ainda não foi aberto.");
  assert.equal(hasClass(h, "restore-info-text"), false);
  assert.equal(h.el("restore-engine").textContent, INSPECT.aviso_motor);
});

test("F34-R4: the focus survives the folder window and the end of the restore", async () => {
  const h = harness();
  await ready(h);
  const lose = async () => {
    h.doc.activeElement = null; // the browser drops it when the button goes grey
    return okBody({ caminho: null, cancelado: true });
  };
  await copyOpen(h, {});
  h.misc(lose);
  await click(h, "btn-archive-pick");
  assert.equal(focused(h), "btn-archive-pick");
  await click(h, "btn-copy-close");
  await restoreOpen(h, {
    "POST /api/archive/inspect": () => okBody(INSPECT),
    "POST /api/archive/restore": () => okBody(run34("conferindo"), 202),
    "GET /api/archive/restore": () => okBody(
      h.el("restore-folder-input").value === "E:\\fotos" ? DONE34() : run34("nenhuma")),
  });
  h.el("restore-file-input").value = "E:\\a.json";
  await click(h, "btn-restore-read");
  await click(h, "btn-restore-pick");
  assert.equal(focused(h), "btn-restore-pick");
  h.el("restore-folder-input").value = "E:\\fotos";
  h.el("btn-restore-start").focus(); // as a click or Tab leaves it
  await click(h, "btn-restore-start");
  assert.equal(focused(h), "btn-restore-cancel", "the start button is grey while it checks");
  await h.tick();
  assert.equal(focused(h), "btn-restore-open");
});

test("F34-R5: the warnings are announced and describe the Restaurar button", () => {
  const part = part34("restore-window", "<!-- F34-RESTORE-END");
  for (const id of ["restore-engine", "restore-scope"])
    assert.match(part, new RegExp(`id="${id}"[^>]*role="status"`));
  assert.match(part,
    /id="btn-restore-start"[^>]*aria-describedby="restore-engine restore-scope"/);
});

test("F34-R6: a long name shrinks with dots instead of breaking the top line", async () => {
  const css = readStatic("styles.css");
  const box = css.split("F34-BEGIN: menu of the ensaio")[1].split(".save-box {")[1].split("}")[0];
  assert.match(box, /flex:\s*1 1 \d+px/);
  assert.match(box, /min-width:\s*0/);
  assert.match(box, /grid-template-columns:\s*minmax\(0, max-content\) auto auto/);
  assert.match(css, /#restore-info \{[^}]*overflow-wrap:\s*anywhere/);
  const long = "N".repeat(79);
  const { h } = await openBench({ items: [ensaio("s", { nome: long })] });
  assert.equal(h.el("session-name").getAttribute("title"), long);
});
/* F34-END */

/* DETALHE-BEGIN (F30): the Detalhe panel, "Levar também" and the 100% view */
function cropAnswer(body, extra = {}) {
  const box = {
    x0: Math.round(body.x * 6000 - body.largura / 2),
    y0: Math.round(body.y * 4000 - body.altura / 2),
    largura: body.largura,
    altura: body.altura,
    foto_largura: 6000,
    foto_altura: 4000,
    ...extra,
  };
  return {
    ok: true,
    status: 200,
    headers: { get: (name) => (name === "X-Fotolote-Recorte" ? JSON.stringify(box) : null) },
    blob: async () => ({}),
  };
}
const SHARPEN0 = { amount: 0.3, radius: 1, detail: 0.25, mask: 0 };
const LUMA0 = { amount: 0.3, detail: 0.5, contrast: 0 };
const COLOR0 = { amount: 0.3, detail: 0.5, smooth: 0.5 };
const NO_DETAIL = { sharpen: null, luma: null, color: null };
/* Objects made inside the page have the page's prototypes: compared by their content. */
const plain = (value) => JSON.parse(JSON.stringify(value));
async function bench30(prepare = () => {}, over = {}) {
  const h = harness();
  prepare(h);
  const srv = l05Server(h, over);
  h.el("loupe-view").clientWidth = 400;
  h.el("loupe-view").clientHeight = 300;
  await settle();
  await goBench(h);
  return { h, srv };
}
async function det(h, family, param, value, release = true) {
  const el = h.el(`det-${family}-${param}`);
  el.value = String(value);
  await el.emit("input");
  if (release) await el.emit("change");
  await settle();
}
const press30 = async (h, id) => {
  await h.el(id).emit("click");
  await settle();
};
const tickBox = async (h, family) => {
  h.el(`det-take-${family}`).checked = true;
  await h.el(`det-take-${family}`).emit("change");
  await settle();
};
const detState = (h) => ["sharpen", "luma", "color"].map((f) => h.el(`det-${f}-state`).textContent);
const loupeShown = (h) => !h.el("loupe-stage").classList.contains("hidden");
const lastCrop = (h) => h.cropCalls[h.cropCalls.length - 1].body;
async function loupeKeyPress(h, key, target = { tagName: "DIV" }) {
  for (const f of h.listeners.keydown || []) f({ key, code: "", target, preventDefault() {} });
  await settle();
}
const groupRecorder = (h) => {
  const sent = [];
  h.group(async (action, body) => {
    sent.push(body);
    return { status: 200, body: { texto: "t", will_update: 1, total_in_group: 2 } };
  });
  return sent;
};
async function allPreview(h) {
  h.el("all-options").open = true;
  h.el("all-fields").querySelectorAll = () => [];
  await press30(h, "btn-all-preview");
  return h.bodies.filter((b) => /all\/preview-apply$/.test(b.path)).pop().body;
}

test("F30 tela: the Detalhe section starts closed, with plain names and advanced options", () => {
  const page = PAGE25();
  assert.match(
    page, /<details id="sec-detail" class="panel-section">\s*<summary>Detalhe<\/summary>/);
  for (const name of ["Nitidez", "Granulado", "Pontos de cor", "Opções avançadas", "Raio",
    "Máscara", "Contraste", "Suavidade", "Restaurar automático", "Ver a 100%", "Levar também"])
    assert.ok(page.includes(name), name);
  assert.match(page, /<details id="det-advanced"[^>]*>\s*<summary>Opções avançadas<\/summary>/);
  assert.doesNotMatch(page, /<details id="det-advanced"[^>]*\sopen/);
  assert.match(APP25(), /SECTION_IDS = \["sec-light", "sec-detail", "presets-panel", "sec-color", "sec-crop"\]/);
});

test("F30 tela: the old 100% button is now Ampliar", () => {
  const button = PAGE25().match(/<button[^>]*id="btn-zoom-actual"[^>]*>[^<]*<\/button>/)[0];
  assert.match(button, />Ampliar</);
  assert.match(button, /entre Ajustar e Ampliar/);
  assert.doesNotMatch(button, /100%/);
});

test("F30 tela: automatic is said in words and shows no number; manual zero shows 0", async () => {
  const { h } = await bench30();
  assert.deepEqual(detState(h), ["Automático", "Automático", "Automático"]);
  assert.equal(h.el("det-sharpen-radius-out").textContent, "Automático");
  assert.equal(h.el("det-luma-amount").getAttribute("aria-valuetext"), "Automático");
  await det(h, "luma", "amount", 0);
  assert.deepEqual(detState(h), ["Automático", "Manual · 0", "Automático"]);
  assert.equal(h.el("det-luma-contrast-out").textContent, "0");
  assert.equal(h.el("det-luma-detail-out").textContent, "50");
});

test("F30 tela: a saved manual family comes back on its sliders, per photo", async () => {
  const { h } = await bench30((h) => {
    const sharpen = { ...SHARPEN0, radius: 2, amount: 0.7 };
    h.data.photos[0].controls = { detail: { v: 1, sharpen } };
  });
  assert.deepEqual(detState(h), ["Manual · 70", "Automático", "Automático"]);
  assert.equal(h.el("det-sharpen-amount").value, "70");
  assert.equal(h.el("det-sharpen-radius-out").textContent, "2,0 px");
  await stripGo(h, "p2");
  await settle();
  assert.deepEqual(detState(h), ["Automático", "Automático", "Automático"]);
});

test("F30 tela: a gesture saves only the family, whole, once, without the light", async () => {
  const { h } = await bench30();
  await det(h, "sharpen", "amount", 40, false);
  assert.equal(saves(h).length, 0, "nothing is saved while she is still dragging");
  await det(h, "sharpen", "amount", 45);
  assert.equal(saves(h).length, 1);
  const sharpen = { ...SHARPEN0, amount: 0.45 };
  assert.deepEqual(saves(h)[0].body.controls, { detail: { sharpen } });
  assert.equal(saves(h)[0].body.chave, "detail_sharpen_amount");
  await det(h, "sharpen", "radius", 2.5);
  assert.deepEqual(saves(h)[1].body.controls.detail.sharpen,
    { ...SHARPEN0, amount: 0.45, radius: 2.5 });
  assert.equal(saves(h)[1].body.chave, "detail_sharpen_radius");
});

test("F30 tela: Restaurar automático sends null, per family and for the three", async () => {
  const { h } = await bench30();
  await det(h, "color", "amount", 80);
  await det(h, "luma", "amount", 10);
  await press30(h, "det-color-auto");
  assert.deepEqual(saves(h)[2].body.controls, { detail: { color: null } });
  assert.deepEqual(detState(h), ["Automático", "Manual · 10", "Automático"]);
  assert.equal(h.doc.activeElement, h.el("det-color-amount"), "the button that leaves hands over");
  await press30(h, "btn-detail-reset");
  assert.deepEqual(saves(h)[3].body.controls, { detail: NO_DETAIL });
  assert.deepEqual(detState(h), ["Automático", "Automático", "Automático"]);
});

test("F30 tela: two families that failed go again together, and leaving sends them", async () => {
  const { h } = await bench30(() => {}, {
    "photos/p1/autosave": () => ({ status: 500, body: { erro: "Não foi possível." } }),
  });
  await det(h, "sharpen", "amount", 50);
  await det(h, "luma", "amount", 60);
  for (const fn of h.listeners.pagehide) fn({});
  await settle();
  const last = h.fetchLog.filter((c) => /p1\/autosave$/.test(c.path)).pop();
  assert.equal(last.keepalive, true);
  const sent = JSON.parse(last.body).controls.detail;
  assert.equal(sent.sharpen.amount, 0.5);
  assert.equal(sent.luma.amount, 0.6);
});

test("F30 tela: a control being moved goes when the page is left, and before another photo", async () => {
  const { h } = await bench30();
  await det(h, "color", "smooth", 90, false);
  await stripGo(h, "p2");
  await settle();
  assert.match(saves(h)[0].path, /p1\/autosave$/);
  assert.deepEqual(saves(h)[0].body.controls, { detail: { color: { ...COLOR0, smooth: 0.9 } } });
  await det(h, "luma", "detail", 20, false);
  for (const fn of h.listeners.pagehide) fn({});
  await settle();
  const last = h.fetchLog.filter((c) => /p2\/autosave$/.test(c.path)).pop();
  assert.deepEqual(JSON.parse(last.body).controls, { detail: { luma: { ...LUMA0, detail: 0.2 } } });
});

test("F30 tela: coming back to a photo still being saved shows what she set", async () => {
  const gate = deferred();
  const { h } = await bench30(() => {}, {
    "photos/p1/autosave": async () => {
      await gate.promise;
      return null;
    },
  });
  await det(h, "sharpen", "amount", 90);
  await stripGo(h, "p2");
  await stripGo(h, "p1");
  assert.deepEqual(detState(h), ["Manual · 90", "Automático", "Automático"]);
  gate.resolve();
  await settle();
});

test("F30 tela: without Levar também, group, selection and all send exactly today's request", async () => {
  const { h } = await bench30((h) => {
    h.data.photos[0].controls = { detail: { v: 1, sharpen: SHARPEN0 } };
  });
  const group = groupRecorder(h);
  await press30(h, "btn-apply-group");
  assert.deepEqual(Object.keys(group[0].controls),
    ["exposure_ev", "highlights", "shadows", "whites", "blacks", "contrast", "temperature",
      "tint", "vibrance", "bw"]);
  assert.doesNotMatch(h.el("modal-reach-text").textContent, /Nitidez|Granulado|Pontos de cor/
  );
  await press30(h, "btn-modal-cancel");
  assert.deepEqual((await allPreview(h)).controls, {});
});

test("F30 tela: Levar também takes only the marked families; automatic goes as null and is said", async () => {
  const { h } = await bench30((h) => {
    h.data.photos[0].controls = { detail: { v: 1, sharpen: { ...SHARPEN0, amount: 0.8 } } };
  });
  for (const f of ["sharpen", "luma", "color"]) assert.equal(h.el(`det-take-${f}`).checked, false);
  await tickBox(h, "sharpen");
  await tickBox(h, "color");
  assert.match(h.el("det-take-note").textContent, /Pontos de cor.*Automático/);
  const group = groupRecorder(h);
  await press30(h, "btn-apply-group");
  const wanted = { sharpen: { ...SHARPEN0, amount: 0.8 }, color: null };
  assert.deepEqual(plain(group[0].controls.detail), wanted);
  assert.match(h.el("modal-reach-text").textContent, /Nitidez.*Pontos de cor/);
  await press30(h, "btn-modal-cancel");
  assert.deepEqual((await allPreview(h)).controls, { detail: wanted });
});

test("F30 tela: the selection takes the light of the source plus the marked detail", async () => {
  const { h, srv } = await overview({}, (h) => {
    ovData(h);
    /* p1 is the open photo: the source of the adjustments */
    h.data.photos[0].controls = { exposure_ev: 0.25, detail: { v: 1, luma: LUMA0 } };
  });
  const sent = () => srv.of(/^selection\/preview-apply$/).map((e) => e.body);
  await cellClick(h, "p5", { ctrlKey: true });
  await cellClick(h, "p3", { ctrlKey: true });
  await press30(h, "btn-sel-apply");
  assert.equal("controls" in sent()[0], false, "today's request: no controls at all");
  await press30(h, "btn-modal-cancel");
  await tickBox(h, "luma");
  await press30(h, "btn-sel-apply");
  assert.deepEqual(sent()[1].controls.detail, { luma: LUMA0 });
  assert.equal(sent()[1].controls.exposure_ev, 0.25);
  assert.equal("wb" in sent()[1].controls, false);
});

test("F30 tela: the boxes start unmarked again in another ensaio", async () => {
  const { h } = await bench30();
  await tickBox(h, "luma");
  h.el("folder-input").value = "/outra";
  await h.el("folder-form").emit("submit");
  await settle();
  await press30(h, "selection-all");
  assert.equal(h.el("det-take-luma").checked, false);
});

test("F30 tela: Ver a 100% asks the native piece at one photo pixel per screen pixel", async () => {
  const { h } = await bench30();
  h.win.devicePixelRatio = 2;
  h.el("btn-detail-view").focus();
  await press30(h, "btn-detail-view");
  assert.equal(loupeShown(h), true);
  assert.equal(h.cropCalls[0].path, "/api/sessions/s/photos/p1/recorte");
  assert.deepEqual(lastCrop(h), {
    controls: { detail: NO_DETAIL }, x: 0.5, y: 0.5, largura: 800, altura: 600,
    modo: "com", ultimo_vale: true,
  });
  assert.equal(h.el("loupe-img").style.width, "400px");
  assert.equal(h.el("loupe-img").style.height, "300px");
  assert.equal(h.el("loupe-img").style.left, "0px");
  assert.equal(h.doc.activeElement, h.el("loupe-view"));
  h.el("loupe-view").clientWidth = 1900;
  for (const fn of h.listeners.resize) fn({});
  await settle();
  assert.equal(lastCrop(h).largura, 1600, "never more than the server takes");
});

test("F30 tela: the view starts where she was looking when the photo is enlarged", async () => {
  const h = await viewerBench({ after: [800, 1200] });
  await setZoom(h, 300);
  const vp = vpOf(h, "after");
  await vp.emit("pointerdown", { button: 0, clientX: 300, clientY: 200 });
  await vp.emit("pointermove", { clientX: 300, clientY: 80 });
  await vp.emit("pointerup", { button: 0, clientX: 300, clientY: 80 });
  await settle();
  const seen = centreOf(drawn(h, "after"));
  await press30(h, "btn-detail-view");
  assert.ok(seen.y > 0.55, "she is looking below the middle");
  near(lastCrop(h).x, seen.x, "same place across", 0.01);
  near(lastCrop(h).y, seen.y, "same place down", 0.01);
});

test("F30 tela: moving Detalhe opens the view by itself without taking the slider's focus", async () => {
  const { h } = await bench30();
  h.el("det-sharpen-amount").focus();
  await det(h, "sharpen", "amount", 60);
  assert.equal(loupeShown(h), true);
  assert.equal(h.doc.activeElement, h.el("det-sharpen-amount"));
  assert.equal(lastCrop(h).controls.detail.sharpen.amount, 0.6);
  await loupeKeyPress(h, "Escape", h.el("det-sharpen-amount"));
  assert.equal(loupeShown(h), false);
  assert.equal(h.doc.activeElement, h.el("det-sharpen-amount"));
});

test("F30 tela: Esc closes, hands focus back, frees the picture, and stays on the photo", async () => {
  const { h } = await bench30();
  h.el("btn-detail-view").focus();
  await press30(h, "btn-detail-view");
  const url = h.el("loupe-img").src;
  assert.ok(url);
  await loupeKeyPress(h, "Escape", h.el("loupe-view"));
  assert.equal(loupeShown(h), false);
  assert.equal(h.doc.activeElement, h.el("btn-detail-view"));
  assert.ok(h.revoked.includes(url));
  assert.equal(h.el("step2-bench").classList.contains("hidden"), false, "still on the photo");
});

test("F30 tela: com/sem Detalhe and Ver máscara change the mode", async () => {
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  const first = h.el("loupe-img").src;
  await press30(h, "btn-loupe-compare");
  assert.equal(lastCrop(h).modo, "sem");
  assert.equal(h.el("btn-loupe-compare").textContent, "Ver com Detalhe");
  assert.ok(h.revoked.includes(first), "the picture left behind is freed");
  await press30(h, "btn-loupe-compare");
  assert.equal(lastCrop(h).modo, "com");
  await press30(h, "btn-loupe-mask");
  assert.equal(lastCrop(h).modo, "mascara");
  assert.equal(h.el("btn-loupe-mask").getAttribute("aria-pressed"), "true");
  assert.match(h.el("loupe-note").textContent, /toda branca/);
  await press30(h, "btn-loupe-mask");
  assert.equal(lastCrop(h).modo, "com");
});

test("F30 tela: arrows and dragging move the piece; the photo does not change", async () => {
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  await loupeKeyPress(h, "ArrowRight", h.el("loupe-view"));
  assert.ok(lastCrop(h).x > 0.5);
  await loupeKeyPress(h, "ArrowDown", h.el("loupe-view"));
  assert.ok(lastCrop(h).y > 0.5);
  assert.equal(h.el("step2-photo-name").textContent, "p1");
  const x = lastCrop(h).x;
  await h.el("loupe-view").emit("pointerdown", { button: 0, clientX: 100, clientY: 100 });
  await h.el("loupe-view").emit("pointermove", { clientX: 160, clientY: 100 });
  await h.el("loupe-view").emit("pointerup", {});
  await settle();
  assert.ok(Math.abs(lastCrop(h).x - (x - 60 / 6000)) < 1e-9);
  const before = h.cropCalls.length;
  await loupeKeyPress(h, "ArrowRight", { tagName: "INPUT", type: "range" });
  assert.equal(h.cropCalls.length, before, "the arrows of a slider stay with the slider");
});

test("F30 tela: one request at a time; an answer on the way shows, and the newest ends it", async () => {
  const { h } = await bench30();
  const waiting = [];
  h.crop((body) => {
    const d = deferred();
    waiting.push({ d, body });
    return d.promise;
  });
  await det(h, "luma", "amount", 10);
  await sleep(450); /* said only when it takes long */
  assert.match(h.el("loupe-status").textContent, /Carregando/);
  await det(h, "luma", "amount", 20);
  await det(h, "luma", "amount", 70);
  assert.equal(h.cropCalls.length, 1);
  waiting[0].d.resolve(cropAnswer(waiting[0].body));
  await settle();
  const between = h.el("loupe-img").src;
  assert.ok(between, "F82: the view follows the control instead of freezing until she lets go");
  assert.notEqual(h.el("loupe-status").textContent, "", "and still says the right one is coming");
  assert.equal(h.cropCalls.length, 2);
  assert.equal(lastCrop(h).controls.detail.luma.amount, 0.7);
  waiting[1].d.resolve(cropAnswer(waiting[1].body));
  await settle();
  assert.ok(h.el("loupe-img").src);
  assert.notEqual(h.el("loupe-img").src, between, "the newest takes its place");
  assert.equal(h.el("loupe-status").textContent, "");
});

test("F30 tela: errors are alerts without a path, and a repeated 409 ends in one", async () => {
  const { h } = await bench30();
  h.crop(async () => ({ ok: false, status: 409, json: async () => ({ erro: "antigo" }) }));
  await press30(h, "btn-detail-view");
  assert.match(h.el("loupe-error").textContent, /Não foi possível mostrar/);
  assert.equal(h.el("loupe-status").textContent, "");
  h.crop(async () => ({ ok: false, status: 400, json: async () => ({ erro: "Não deu." }) }));
  await press30(h, "btn-loupe-compare");
  assert.equal(h.el("loupe-error").textContent, "Não deu.");
  h.crop(async () => {
    throw new TypeError("C:\\segredo");
  });
  await press30(h, "btn-loupe-compare");
  assert.equal(h.el("loupe-error").textContent, "Não foi possível mostrar esta foto a 100%.");
  assert.match(PAGE25(), /id="loupe-error"[^>]*role="alert"/);
  assert.match(PAGE25(), /id="loupe-status"[^>]*role="status"/);
});

test("F30 tela: another photo with a request on the way closes the view and drops the answer", async () => {
  const { h } = await bench30();
  const d = deferred();
  h.crop(() => d.promise);
  await press30(h, "btn-detail-view");
  await stripGo(h, "p2");
  await settle();
  assert.equal(loupeShown(h), false);
  assert.equal(h.cropCalls[0].signal.aborted, true);
  d.resolve(cropAnswer(h.cropCalls[0].body));
  await settle();
  assert.equal(h.el("loupe-img").src, "");
});

test("F30 tela: crop, Antes/Depois, the grid and another step close the view", async () => {
  const closes = [
    ["btn-crop-open", "click"],
    ["btn-toggle-compare", "click"],
    ["chk-side-by-side", "change"],
    ["btn-bench-grid", "click"],
    ["btn-view-grid", "click"],
  ];
  for (const [id, event] of closes) {
    const { h } = await bench30();
    await press30(h, "btn-detail-view");
    assert.equal(loupeShown(h), true, id);
    await h.el(id).emit(event);
    await settle();
    assert.equal(loupeShown(h), false, id);
  }
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  await h.goStep4();
  assert.equal(loupeShown(h), false);
});

test("F30 tela: the view follows the light, and a model that changes the detail", async () => {
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  await slide(h, "exposure", 1);
  assert.equal(lastCrop(h).controls.exposure_ev, 1);
  const manual = { detail: { v: 1, color: { ...COLOR0, amount: 0.9 } } };
  const state = {
    ...h.data,
    photos: h.data.photos.map((p) => (p.id === "p1" ? { ...p, controls: manual } : p)),
  };
  h.presets((path, method) =>
    method === "GET"
      ? { status: 200, body: { modelos: [{ id: "m", nome: "Palco" }], sugestoes: {} } }
      : { status: 200, body: { state } });
  await h.el("presets-panel").emit("toggle");
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  const row = h.el("presets-list").children.find((c) => c.id === "preset-pick-m");
  await row.emit("click");
  await settle();
  assert.deepEqual(detState(h), ["Automático", "Automático", "Manual · 90"]);
  assert.equal(lastCrop(h).controls.detail.color.amount, 0.9);
});
/* DETALHE-END */

/* DETALHE-BEGIN: repair after the independent review */
const gated = () => {
  const gate = deferred();
  return { gate, route: async () => { await gate.promise; return null; } };
};
const pointer = (h) => {
  for (const f of h.listeners.pointerdown || []) f({ target: {} });
};
const keyboard = async (h, key, target) => loupeKeyPress(h, key, target);
const rangeOf = (h, id) => {
  const el = h.el(id);
  el.tagName = "INPUT";
  el.type = "range";
  el.blur = () => {
    h.blurLog.push(id);
    h.doc.activeElement = null;
  };
  return el;
};
const manualSharpen = (h) => {
  h.data.photos[0].controls = { detail: { v: 1, sharpen: { ...SHARPEN0, amount: 0.8 } } };
};
const WANTED_80 = { sharpen: { ...SHARPEN0, amount: 0.8 } };
async function changeWhileCalculating(h) {
  h.el("det-take-sharpen").checked = false;
  await h.el("det-take-sharpen").emit("change");
  await press30(h, "det-sharpen-auto");
}

for (const mode of ["adaptar", "copiar"]) {
  test(`F30 reparo A1: group (${mode}) words and body come from the same moment`, async () => {
    const { h } = await bench30(manualSharpen);
    await tickBox(h, "sharpen");
    h.el(`apply-mode-${mode}`).checked = true;
    await h.el(`apply-mode-${mode}`).emit("change");
    const gate = deferred();
    const sent = [];
    h.group(async (action, body) => {
      sent.push(plain(body));
      await gate.promise;
      return { status: 200, body: { texto: "t", will_update: 1, total_in_group: 2 } };
    });
    h.el("btn-apply-group").emit("click");
    await settle();
    await changeWhileCalculating(h);
    gate.resolve();
    await settle();
    assert.match(h.el("modal-reach-text").textContent, /vai junto: Nitidez\./);
    await press30(h, "btn-modal-confirm");
    assert.deepEqual(sent.map((b) => b.controls.detail), [WANTED_80, WANTED_80]);
  });
}

test("F30 reparo A1: all words and body come from the same moment", async () => {
  const gate = deferred();
  const { h, srv } = await bench30(manualSharpen, {
    "all/preview-apply": async () => {
      await gate.promise;
      return { status: 200, body: { ignoradas: 0, fora: 0, excecoes_preservadas: 0,
        sem_mudanca: 0, vao_mudar: 2, plano: "x" } };
    },
  });
  await tickBox(h, "sharpen");
  h.el("all-options").open = true;
  h.el("all-fields").querySelectorAll = () => [];
  h.el("all-preset").value = "";
  h.el("btn-all-preview").emit("click");
  await settle();
  await changeWhileCalculating(h);
  gate.resolve();
  await settle();
  assert.match(h.el("modal-reach-text").textContent, /vai junto: Nitidez\./);
  assert.deepEqual(srv.of(/^all\/preview-apply$/)[0].body.controls.detail, WANTED_80);
});

test("F30 reparo A1: selection words and body come from the same moment", async () => {
  const gate = deferred();
  const { h, srv } = await overview({}, (h) => {
    ovData(h);
    manualSharpen(h);
  }, {
    "selection/preview-apply": async () => {
      await gate.promise;
      return null;
    },
  });
  await tickBox(h, "sharpen");
  await cellClick(h, "p5", { ctrlKey: true });
  h.el("btn-sel-apply").emit("click");
  await settle();
  h.el("det-take-sharpen").checked = false;
  gate.resolve();
  await settle();
  assert.match(h.el("modal-reach-text").textContent, /vai junto: Nitidez\./);
  assert.deepEqual(srv.of(/^selection\/preview-apply$/)[0].body.controls.detail, WANTED_80);
});

test("F30 reparo M1: opened by dragging, Esc does not give the keyboard back to the slider", async () => {
  const { h } = await bench30();
  const slider = rangeOf(h, "det-sharpen-amount");
  pointer(h);
  slider.focus();
  await det(h, "sharpen", "amount", 60);
  await keyboard(h, "Escape", { tagName: "BODY" });
  assert.equal(loupeShown(h), false);
  assert.equal(h.doc.activeElement, null, "the arrows go back to changing photo");
});

test("F30 reparo M1: from the keyboard Esc goes back to the slider; from the button, to it", async () => {
  const { h } = await bench30();
  const slider = rangeOf(h, "det-sharpen-amount");
  pointer(h);
  await keyboard(h, "ArrowRight", slider);
  slider.focus();
  await det(h, "sharpen", "amount", 61);
  await keyboard(h, "Escape", slider);
  assert.equal(h.doc.activeElement, slider);
  pointer(h);
  h.el("btn-detail-view").focus();
  await press30(h, "btn-detail-view");
  await press30(h, "btn-loupe-close");
  assert.equal(h.doc.activeElement, h.el("btn-detail-view"));
});

test("F30 reparo M1: closing by mouse a view opened by dragging leaves nothing focused", async () => {
  const { h } = await bench30();
  const slider = rangeOf(h, "det-sharpen-amount");
  pointer(h);
  slider.focus();
  await det(h, "sharpen", "amount", 60);
  const close = h.el("btn-loupe-close");
  close.blur = () => { h.doc.activeElement = null; };
  close.focus();
  await press30(h, "btn-loupe-close");
  assert.equal(h.doc.activeElement, null);
});

const allLines = (h) => h.el("all-fields").children
  .filter((label) => !label.classList.contains("hidden"))
  .map((label) => label.children[1].textContent);
async function openAll(h) {
  h.el("all-options").open = true;
  h.el("all-fields").querySelectorAll = () =>
    h.el("all-fields").children.map((label) => label.children[0]);
  await h.el("all-options").emit("toggle");
  await settle();
}
const storedDetail = (detail) => (h) => {
  h.data.photos[0].controls = { sharpen: 0.3, denoise: 0.2, detail: { v: 1, ...detail } };
};

test("F30 reparo M2: the old lines say automática, and leave when the family is manual", async () => {
  const auto = await bench30(storedDetail({}));
  await openAll(auto.h);
  assert.ok(allLines(auto.h).includes("Nitidez (automática): 30%"), allLines(auto.h).join("|"));
  assert.ok(allLines(auto.h).includes("Redução de ruído (automática): 20%"));
  const manual = await bench30(storedDetail({ sharpen: SHARPEN0, luma: LUMA0 }));
  await openAll(manual.h);
  assert.ok(!allLines(manual.h).some((l) => l.startsWith("Nitidez")));
  assert.ok(allLines(manual.h).includes("Redução de ruído (automática): 20%"), "colour is automatic");
  await det(manual.h, "color", "amount", 40);
  assert.ok(!allLines(manual.h).some((l) => l.startsWith("Redução")), "follows the panel");
  assert.equal(allLines(manual.h).filter((l) => l.startsWith("Exposição")).length, 1);
});

test("F30 reparo M2: what a box covers does not go twice", async () => {
  const { h } = await bench30(storedDetail({}));
  await openAll(h);
  for (const family of ["sharpen", "luma", "color"]) await tickBox(h, family);
  await press30(h, "btn-all-preview");
  const body = h.bodies.filter((b) => /all\/preview-apply$/.test(b.path)).pop().body;
  assert.deepEqual(body.controls.detail, NO_DETAIL);
  assert.equal("sharpen" in body.controls, false);
  assert.equal("denoise" in body.controls, false);
});

test("F30 reparo M3: a 409 on a save shows what is stored, not what was refused", async () => {
  const { h } = await bench30(() => {}, {
    "photos/p1/autosave": () => ({ status: 409, body: { erro: "A foto mudou." } }),
  });
  await det(h, "sharpen", "amount", 90);
  assert.deepEqual(detState(h), ["Automático", "Automático", "Automático"]);
});

test("F30 reparo M3: a failed adjustment stays on screen when the ensaio is read again", async () => {
  const { h } = await bench30(() => {}, {
    "photos/p1/autosave": () => ({ status: 500, body: { erro: "Não foi possível." } }),
  });
  await det(h, "sharpen", "amount", 90);
  h.presets((path, method) =>
    method === "GET"
      ? { status: 200, body: { modelos: [{ id: "m", nome: "Palco" }], sugestoes: {} } }
      : { status: 200, body: { state: { ...h.data } } });
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  await h.el("presets-list").children.find((c) => c.id === "preset-pick-m").emit("click");
  await settle();
  assert.deepEqual(detState(h), ["Manual · 90", "Automático", "Automático"]);
});

test("F30 reparo M3: saved on the second try, the panel shows what was stored", async () => {
  let calls = 0;
  const { h } = await bench30(() => {}, {
    "photos/p1/autosave": () => {
      calls += 1;
      if (calls === 1) return { status: 500, body: { erro: "Não foi possível." } };
      const photo = { ...h.data.photos[0], recipe_revision_id: 7,
        controls: { detail: { v: 1, sharpen: { ...SHARPEN0, amount: 0.5 } } } };
      h.data.photos[0] = photo;
      return { status: 200, body: { gravou: true, photo, summary: {}, groups: h.data.groups } };
    },
  });
  await det(h, "sharpen", "amount", 90);
  for (const fn of h.listeners.online) fn({});
  await settle();
  assert.equal(detState(h)[0], "Manual · 50");
});

test("F30 reparo M3: moving frees the piece left behind; a later error leaves no old picture", async () => {
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  const first = h.el("loupe-img").src;
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  assert.notEqual(h.el("loupe-img").src, first);
  assert.ok(h.revoked.includes(first));
  h.crop(async () => ({ ok: false, status: 400, json: async () => ({ erro: "Não deu." }) }));
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  assert.equal(h.el("loupe-img").src, "");
});

test("F30 reparo M3: a piece asked while a save is on its way takes the light too", async () => {
  const { gate, route } = gated();
  const { h } = await bench30(() => {}, { "photos/p1/autosave": route });
  await det(h, "sharpen", "amount", 50);
  assert.equal(lastCrop(h).controls.exposure_ev, undefined, "asked before the save left");
  await press30(h, "btn-loupe-compare");
  assert.equal(lastCrop(h).controls.exposure_ev, 0);
  gate.resolve();
  await settle();
});

test("F30 reparo M3: letting go ends the drag", async () => {
  const { h } = await bench30();
  await press30(h, "btn-detail-view");
  for (const end of ["pointerup", "pointercancel"]) {
    await h.el("loupe-view").emit("pointerdown", { button: 0, clientX: 100, clientY: 100 });
    await h.el("loupe-view").emit(end, {});
    const count = h.cropCalls.length;
    await h.el("loupe-view").emit("pointermove", { clientX: 300, clientY: 300 });
    await settle();
    assert.equal(h.cropCalls.length, count, end);
  }
});

test("F30 reparo M3: every detail slider gives the keyboard back after the mouse", async () => {
  const { h } = await bench30();
  const ids = ["sharpen-amount", "luma-amount", "color-amount", "sharpen-radius", "sharpen-detail",
    "sharpen-mask", "luma-detail", "luma-contrast", "color-detail", "color-smooth"];
  for (const id of ids) {
    pointer(h);
    await h.el(`det-${id}`).emit("change");
    assert.ok(h.blurLog.includes(`det-${id}`), id);
  }
});

test("F30 reparo M3: let go without a change event still saves the detail", async () => {
  const { h } = await bench30();
  await det(h, "luma", "amount", 70, false);
  await h.el("det-luma-amount").emit("pointerup");
  await sleep(5);
  await settle();
  assert.equal(saves(h).length, 1);
});

test("F30 reparo M3/B4: Space closes the view and leaves the keyboard on something visible", async () => {
  const { h } = await bench30();
  h.el("btn-detail-view").focus();
  await press30(h, "btn-detail-view");
  for (const f of h.listeners.keydown)
    f({ key: " ", code: "Space", target: h.el("loupe-view"), preventDefault() {} });
  await settle();
  assert.equal(loupeShown(h), false);
  assert.equal(h.doc.activeElement, h.el("btn-toggle-compare"));
});

test("F30 reparo M3: a piece larger than asked keeps the centre where it can go", async () => {
  const h = await viewerBench({ after: [800, 1200] });
  await setZoom(h, 500);
  const vp = vpOf(h, "after");
  await vp.emit("pointerdown", { button: 0, clientX: 500, clientY: 300 });
  await vp.emit("pointermove", { clientX: -3000, clientY: 300 });
  await vp.emit("pointerup", { button: 0, clientX: -3000, clientY: 300 });
  await settle();
  assert.ok(centreOf(drawn(h, "after")).x > 0.7);
  h.crop((body) => cropAnswer(body, { largura: 4000, x0: 2000 }));
  await press30(h, "btn-detail-view");
  await keyboard(h, "ArrowLeft", h.el("loupe-view"));
  near(lastCrop(h).x, (4000 - 600) / 6000, "one step from the border of the piece", 0.001);
});

test("F30 reparo M3: an answer of another ensaio starts with nothing unsaved", async () => {
  const { gate, route } = gated();
  const { h } = await bench30(() => {}, { "photos/p1/autosave": route });
  const answer = deferred();
  h.presets((path, method) =>
    method === "GET"
      ? { status: 200, body: { modelos: [{ id: "m", nome: "Palco" }], sugestoes: {} } }
      : answer.promise);
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  h.el("presets-list").children.find((c) => c.id === "preset-pick-m").emit("click");
  await settle();
  await det(h, "sharpen", "amount", 90);
  answer.resolve({ status: 200, body: { state: { ...h.data, session_id: "s9" } } });
  await settle();
  await press30(h, "btn-view-photo");
  assert.equal(detState(h)[0], "Automático");
  gate.resolve();
  await settle();
});

for (const exception of [true, false]) {
  test(`F30 reparo B1: "Só esta foto" does not say saved over a failed detail (${exception})`, async () => {
    const { h } = await bench30((h) => { h.data.photos[0].is_exception = exception; }, {
      "photos/p1/autosave": () => ({ status: 500, body: { erro: "Não foi possível." } }),
    });
    await det(h, "sharpen", "amount", 90);
    await press30(h, "btn-apply-single");
    assert.match(h.el("status-banner").textContent, /não foi guardado/);
    assert.equal(h.calls.filter((c) => /p1\/controls$/.test(c)).length, 0);
  });
}

test("F30 reparo B2: after an error the button and the arrows ask again", async () => {
  const { h } = await bench30();
  const fail = async () => ({ ok: false, status: 400, json: async () => ({ erro: "Não deu." }) });
  h.crop(fail);
  await press30(h, "btn-detail-view");
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  assert.equal(h.cropCalls.length, 2, "arrow");
  h.crop(null);
  await press30(h, "btn-detail-view");
  assert.equal(h.cropCalls.length, 3, "button");
  assert.equal(h.el("loupe-error").textContent, "");
  assert.ok(h.el("loupe-img").src);
});

test("F30 reparo B3: a 409 on the current request is asked once more, then said", async () => {
  const { h } = await bench30();
  const conflict = { ok: false, status: 409, json: async () => ({}) };
  let left = 1;
  h.crop(async (body) => (left-- > 0 ? conflict : cropAnswer(body)));
  await press30(h, "btn-detail-view");
  assert.equal(h.cropCalls.length, 2);
  assert.ok(h.el("loupe-img").src);
  h.crop(async () => conflict);
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  assert.equal(h.cropCalls.length, 4, "no endless loop");
  assert.match(h.el("loupe-error").textContent, /Não foi possível mostrar/);
});

test("F30 reparo B5: a photo already saved is read from the program while another still saves", async () => {
  const { gate, route } = gated();
  const { h } = await bench30(() => {}, { "photos/p2/autosave": route });
  await det(h, "color", "amount", 20, false);
  await stripGo(h, "p2");
  await settle();
  await det(h, "luma", "amount", 30);
  await stripGo(h, "p1");
  await settle();
  const manual = { detail: { v: 1, color: { ...COLOR0, amount: 0.9 } } };
  const photos = h.data.photos.map((p) =>
    p.id === "p1" ? { ...p, controls: manual, recipe_revision_id: 99 } : p);
  const state = { ...h.data, photos };
  h.presets((path, method) =>
    method === "GET"
      ? { status: 200, body: { modelos: [{ id: "m", nome: "Palco" }], sugestoes: {} } }
      : { status: 200, body: { state } });
  h.el("presets-panel").open = true;
  await h.el("presets-panel").emit("toggle");
  await settle();
  h.el("presets-list").children.find((c) => c.id === "preset-pick-m").emit("click");
  await settle();
  gate.resolve();
  await settle();
  assert.equal(detState(h)[2], "Manual · 90");
});

test("F30 reparo B6: no two controls of Detalhe share a spoken name", () => {
  const part = PAGE25().split('<details id="sec-detail"')[1].split("DETALHE-END")[0];
  const names = [...part.matchAll(/<input[^>]*\sid="([^"]+)"[^>]*>/g)].map((m) => {
    const own = m[0].match(/aria-label="([^"]+)"/);
    const label = part.match(new RegExp(`<label for="${m[1]}">([^<]+)</label>`));
    return own ? own[1] : label ? label[1] : m[1];
  });
  assert.equal(names.length, 13);
  assert.deepEqual(names.filter((n, i) => names.indexOf(n) !== i), []);
  assert.ok(names.includes("Granulado: Detalhe"));
});

test("F30 reparo B7: Voltar ao automático is at least 24 px tall; advanced shows it opens", () => {
  const css = CSS25();
  assert.match(css, /\.det-auto \{[^}]*min-height:\s*(2[4-9]|[3-9]\d)px/);
  /* F37: one drawn chevron for every summary, this one included */
  assert.match(css, /(^|\n)summary::after \{[^}]*transform:\s*rotate\(-45deg\)/);
  assert.match(css, /(^|\n)details\[open\] > summary::after \{[^}]*transform:\s*rotate\(45deg\)/);
});

test("F30 reparo B8: loading is said only when it takes long, once per wait", async () => {
  const { h } = await bench30();
  let text = "";
  const said = [];
  Object.defineProperty(h.el("loupe-status"), "textContent", {
    get: () => text,
    set: (value) => {
      if (value !== text && value) said.push(value);
      text = value;
    },
  });
  await press30(h, "btn-detail-view");
  await sleep(450);
  assert.equal(said.length, 0, "a quick answer is never announced");
  const waiting = [];
  h.crop((body) => {
    const d = deferred();
    waiting.push({ d, body });
    return d.promise;
  });
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  assert.equal(text, "");
  await sleep(450);
  assert.match(text, /Carregando/);
  await keyboard(h, "ArrowRight", h.el("loupe-view"));
  waiting[0].d.resolve(cropAnswer(waiting[0].body));
  await settle();
  await sleep(450);
  waiting[1].d.resolve(cropAnswer(waiting[1].body));
  await settle();
  assert.equal(said.length, 1);
  assert.equal(text, "");
});
/* DETALHE-END */
/* F31-BEGIN: join similar groups — the window, the preview, apply and Desfazer */
const groups31 = () => [
  { id: "g1", member_ids: ["p1", "p2"], reference_source_id: "p1", exception_ids: [],
    camera_label: "camera" },
  { id: "g2", member_ids: ["p3"], reference_source_id: "p3", exception_ids: [],
    camera_label: "camera" },
  { id: "g3", member_ids: ["p4"], reference_source_id: "p4", exception_ids: [],
    camera_label: "camera" },
];
const union31 = (extra = {}) => ({
  fotos: 2,
  de: [{ id: "g2", numero: 2, fotos: 1 }, { id: "g3", numero: 3, fotos: 1 }],
  motivo: "Mesma luz em grupos vizinhos",
  tipica: "p3", escura: "p4", clara: null, cameras: ["Canon"], ...extra,
});
const preview31 = (extra = {}) => ({
  plano: "abc123", grupos_antes: 3, grupos_depois: 2, sozinhas_antes: 2, sozinhas_depois: 0,
  sem_medida: 0, unioes: [union31()], ...extra,
});
const status31 = (estado, extra = {}) => ({
  estado, feitas: estado === "pronta" ? 4 : 0, total: 4,
  texto: {
    calculando: "Comparando a luz das fotos: 1 de 4.",
    pronta: "Posso juntar os grupos parecidos: de 3 grupos ficariam 2. "
      + "Nada muda até você confirmar.",
    falhou: "Não consegui comparar os grupos. Nada mudou. Tente de novo.",
    nenhuma: "Ainda não comparei os grupos deste ensaio.",
  }[estado],
  previa: estado === "pronta" ? preview31() : null, ...extra,
});
const reply = (body, status = 200) => ({ status, body });
function joined31(h) {
  const data = h.data;
  data.groups = [groups31()[0],
    { ...groups31()[1], member_ids: ["p3", "p4"] }];
  data.photos.find((p) => p.id === "p4").group_id = "g2";
  data.summary = { ...data.summary, can_undo: true };
  return { ...data, session_id: "s" };
}
async function bench31(over = {}, { view = "photo", answers } = {}) {
  const h = harness();
  h.data.photos = ["p1", "p2", "p3", "p4"].map((id, i) => ({
    id, filename: id, readable: true, group_id: ["g1", "g1", "g2", "g3"][i], controls: {},
    alerts: [], recipe_revision_id: i + 1,
  }));
  h.data.groups = groups31();
  const gets = answers || [status31("calculando"), status31("pronta")];
  const srv = l05Server(h, {
    regroup: async (e) => (e.method === "POST"
      ? reply(status31("calculando"), 202)
      : reply(gets.length > 1 ? gets.shift() : gets[0])),
    "regroup/cancel": async () => reply(status31("nenhuma")),
    "regroup/apply": async () => reply({
      texto: "Juntei os grupos: agora são 2. Use Desfazer para voltar.", state: joined31(h),
    }),
    ...over,
  });
  await settle();
  await h.el("btn-go-step2").emit("click");
  await settle();
  if (view === "photo") {
    await h.el("btn-view-photo").emit("click");
    await settle();
  }
  h.srv = srv;
  return h;
}
const sent31 = (h) => h.srv.of(/^regroup/).map((c) => c.method + " " + c.route);
const open31 = async (h, id = "btn-regroup-left") => {
  h.el(id).focus();
  await click(h, id);
};
const ready31 = async (h) => {
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  await h.tick();
};
const shown31 = (h) => !h.el("regroup-window").classList.contains("hidden");
const lines31 = (h) => h.el("regroup-list").children.map((li) => textsOf(li).join(" | "));
const PAGE31 = () => fs.readFileSync("fotolote/static/index.html", "utf8");

test("F31: the two entries and the window say plainly what it does", () => {
  const page = PAGE31();
  const more = page.split('id="group-more"')[1].split("</details>")[0];
  assert.match(more, /id="btn-regroup-left"[^>]*>\s*Juntar grupos parecidos…\s*</);
  assert.match(more, /id="btn-split-group"[\s\S]*Dividir grupo nesta foto/);
  const filters = page.split('class="ov-filters"')[1].split('id="ov-count"')[0];
  assert.match(filters,
    /id="ov-group"[\s\S]*id="btn-regroup-grid"[^>]*>\s*Juntar grupos parecidos…/);
  const win = page.split('id="regroup-window"')[1].split("<!-- F31-END")[0];
  assert.match(page, /id="regroup-window"[^>]*role="dialog"[^>]*aria-modal="true"/);
  assert.match(win, /Juntar também câmeras diferentes/);
  assert.match(win, /Nada muda até você confirmar/);
  assert.match(win, /Os ajustes de cada foto não mudam/);
  assert.match(win, /Desfazer volta/);
  assert.doesNotMatch(win, /id="chk-regroup-cameras"[^>]*checked/);
  assert.match(win, /id="btn-regroup-apply"[^>]*btn-primary[^>]*>\s*Juntar grupos\s*</);
});

test("F31: opening asks nothing; Comparar grupos sends the box and shows the progress", async () => {
  const h = await bench31();
  await open31(h);
  assert.equal(shown31(h), true);
  assert.deepEqual(sent31(h), []);
  assert.equal(h.el("chk-regroup-cameras").checked, false);
  assert.equal(h.el("app-main").inert, true);
  assert.equal(focused(h), "btn-regroup-compare");
  await click(h, "btn-regroup-compare");
  assert.deepEqual(sent31(h), ["POST regroup"]);
  assert.deepEqual(plain(h.srv.of(/^regroup$/)[0].body), { cameras: false });
  assert.match(h.el("regroup-status").textContent, /1 de 4/);
  assert.equal(h.el("btn-regroup-stop").classList.contains("hidden"), false);
  assert.equal(h.el("btn-regroup-compare").classList.contains("hidden"), true);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
  assert.equal(h.el("chk-regroup-cameras").disabled, true);
  assert.equal(focused(h), "btn-regroup-stop");
});

test("F31: the box marked travels in the request", async () => {
  const h = await bench31();
  await open31(h);
  h.el("chk-regroup-cameras").checked = true;
  await h.el("chk-regroup-cameras").emit("change");
  await click(h, "btn-regroup-compare");
  assert.deepEqual(plain(h.srv.of(/^regroup$/)[0].body), { cameras: true });
});

test("F31: the consultation stops when the preview arrives", async () => {
  const h = await bench31({}, { answers: [status31("calculando", { feitas: 2 }),
    status31("pronta")] });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  await h.tick();
  const count = sent31(h).length;
  await h.tick();
  await h.tick();
  assert.equal(sent31(h).length, count);
  assert.equal(sent31(h).filter((x) => x === "GET regroup").length, 2);
  assert.equal(h.el("btn-regroup-stop").classList.contains("hidden"), true);
});

test("F31: the preview shows the counts, one line per union, thumbnails and the reason", async () => {
  const h = await bench31();
  const before = h.thumbCalls.length;
  await ready31(h);
  assert.match(h.el("regroup-status").textContent, /de 3 grupos ficariam 2/);
  assert.match(h.el("regroup-alone").textContent, /hoje 2, depois 0/);
  assert.equal(lines31(h).length, 1);
  assert.match(lines31(h)[0], /Grupo 2 \(1 foto\) e Grupo 3 \(1 foto\)/);
  assert.match(lines31(h)[0], /Mesma luz em grupos vizinhos/);
  assert.match(lines31(h)[0], /Típica[\s\S]*Mais escura/);
  assert.doesNotMatch(lines31(h)[0], /Mais clara|Câmeras/);
  const asked = h.thumbCalls.slice(before).filter((p) => /\/photos\/p[34]\/thumb\?rev=/.test(p));
  assert.equal(asked.some((p) => p.includes("/photos/p3/")), true);
  assert.equal(asked.some((p) => p.includes("/photos/p4/")), true);
  const images = nodes(h.el("regroup-list")).filter((n) => n.tagName === "IMG");
  assert.equal(images.length, 2);
  assert.match(images[0].src, /^blob:/);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), false);
  assert.equal(h.el("btn-regroup-keep").textContent, "Deixar como está");
  assert.equal(focused(h), "btn-regroup-keep");
  assert.equal(sent31(h).includes("POST regroup/apply"), false, "nothing changes by itself");
});

test("F31: unchanged singles are not said, two cameras are named, thumbs are freed", async () => {
  const pre = preview31({ sozinhas_antes: 1, sozinhas_depois: 1,
    unioes: [union31({ cameras: ["Canon", "Nikon"], clara: "p4" })] });
  const h = await bench31({}, { answers: [status31("pronta", { previa: pre })] });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  assert.equal(h.el("regroup-alone").classList.contains("hidden"), true);
  assert.match(lines31(h)[0], /Câmeras: Canon e Nikon/);
  assert.match(lines31(h)[0], /Mais clara/);
  const urls = nodes(h.el("regroup-list")).filter((n) => n.tagName === "IMG").map((n) => n.src);
  await click(h, "btn-regroup-keep");
  for (const url of urls) assert.equal(h.revoked.includes(url), true);
});

test("F31: nothing to join, restored ensaio and unmeasured photos are said, no Juntar", async () => {
  for (const texto of [
    "Não encontrei grupos vizinhos com a mesma luz para juntar.",
    "Estes grupos foram separados à mão ou vieram de uma cópia restaurada: mantenho as "
      + "separações. 1 foto não pôde ser lida ou mudou; o grupo dela fica como está.",
  ]) {
    const pre = preview31({ grupos_depois: 3, sozinhas_depois: 2, sem_medida: 1, unioes: [] });
    const h = await bench31({}, { answers: [status31("pronta", { texto, previa: pre })] });
    await open31(h);
    await click(h, "btn-regroup-compare");
    await h.tick();
    assert.equal(h.el("regroup-status").textContent, texto);
    assert.equal(lines31(h).length, 0);
    assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
    assert.equal(h.el("btn-regroup-keep").textContent, "Fechar");
  }
});

test("F31: a failed comparison says so and offers to compare again", async () => {
  const h = await bench31({}, { answers: [status31("falhou")] });
  await ready31(h);
  assert.match(h.el("regroup-status").textContent, /Não consegui comparar/);
  assert.equal(h.el("btn-regroup-compare").classList.contains("hidden"), false);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
  assert.equal(focused(h), "btn-regroup-compare");
});

test("F31: a lost consultation is tried again and said after five failures", async () => {
  const h = await bench31();
  await open31(h);
  await click(h, "btn-regroup-compare");
  h.netFail(true);
  for (let i = 0; i < 8; i++) await h.tick();
  assert.match(h.el("regroup-status").textContent, /Não foi possível falar com o programa/);
  assert.equal(h.el("btn-regroup-compare").classList.contains("hidden"), false);
  assert.equal(h.pendingTimers(), 0);
});

test("F31: Parar cancels and the consultation ends", async () => {
  const h = await bench31();
  await open31(h);
  await click(h, "btn-regroup-compare");
  await click(h, "btn-regroup-stop");
  assert.equal(sent31(h).at(-1), "POST regroup/cancel");
  const count = sent31(h).length;
  await h.tick();
  await h.tick();
  assert.equal(sent31(h).length, count);
  assert.match(h.el("regroup-status").textContent, /Parei a comparação/);
  assert.equal(shown31(h), true);
  assert.equal(focused(h), "btn-regroup-compare");
});

test("F31: closing while it calculates cancels, stops asking and gives the focus back", async () => {
  for (const how of ["esc", "button"]) {
    const h = await bench31();
    await open31(h);
    await click(h, "btn-regroup-compare");
    if (how === "esc") await press34(h, "Escape", "btn-regroup-stop");
    else await click(h, "btn-regroup-keep");
    await settle();
    assert.equal(shown31(h), false);
    assert.equal(sent31(h).at(-1), "POST regroup/cancel");
    assert.equal(focused(h), "btn-regroup-left");
    assert.equal(h.el("app-main").inert, false);
    const count = sent31(h).length;
    await h.tick();
    await h.tick();
    assert.equal(sent31(h).length, count);
  }
});

test("F31: closing before the start was answered still cancels, and in order", async () => {
  const gate = deferred();
  const h = await bench31({ regroup: async (e) => (e.method === "POST" ? gate.promise : null) });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await click(h, "btn-regroup-keep");
  assert.deepEqual(sent31(h), ["POST regroup"]);
  gate.resolve(reply(status31("calculando"), 202));
  await settle();
  await settle();
  assert.deepEqual(sent31(h), ["POST regroup", "POST regroup/cancel"]);
  assert.equal(h.pendingTimers(), 0);
});

test("F31: an old consultation answer arriving late is dropped", async () => {
  const gate = deferred();
  let asked = 0;
  const h = await bench31({ regroup: async (e) => {
    if (e.method === "POST") return reply(status31("calculando"), 202);
    asked += 1;
    return asked === 1 ? gate.promise : reply(status31("calculando"));
  } });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  await click(h, "btn-regroup-stop");
  gate.resolve(reply(status31("pronta")));
  await settle();
  await settle();
  assert.equal(lines31(h).length, 0);
  assert.match(h.el("regroup-status").textContent, /Parei a comparação/);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
  assert.equal(h.pendingTimers(), 0);
});

test("F31: already running on the program: it stops that one and starts with her box", async () => {
  let starts = 0;
  const h = await bench31({ regroup: async (e) => {
    if (e.method !== "POST") return null;
    starts += 1;
    return starts === 1
      ? reply({ erro: "Já estou comparando os grupos deste ensaio." }, 409)
      : reply(status31("calculando"), 202);
  } });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await settle();
  assert.deepEqual(sent31(h), ["POST regroup", "POST regroup/cancel", "POST regroup"]);
  assert.match(h.el("regroup-status").textContent, /1 de 4/);
});

test("F31: changing the box after the preview throws the preview away", async () => {
  const h = await bench31();
  await ready31(h);
  h.el("chk-regroup-cameras").checked = true;
  await h.el("chk-regroup-cameras").emit("change");
  await settle();
  assert.equal(lines31(h).length, 0);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
  assert.equal(h.el("btn-regroup-compare").classList.contains("hidden"), false);
  assert.match(h.el("regroup-status").textContent, /Compare de novo/);
  assert.equal(sent31(h).at(-1), "POST regroup/cancel");
  await h.el("btn-regroup-apply").emit("click");
  await settle();
  assert.equal(sent31(h).includes("POST regroup/apply"), false);
});

test("F31: changing the ensaio closes the window and drops what was on the way", async () => {
  const gate = deferred();
  let asked = 0;
  const h = await bench31({ regroup: async (e) => {
    if (e.method === "POST") return reply(status31("calculando"), 202);
    asked += 1;
    return gate.promise;
  } });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  h.el("folder-input").value = "/fotos/outro";
  await h.el("folder-form").emit("submit");
  await settle();
  await h.el("selection-all").emit("click");
  await settle();
  await settle();
  assert.equal(shown31(h), false);
  const cancel = h.fetchLog.filter((c) => /regroup\/cancel$/.test(c.path));
  assert.deepEqual(cancel.map((c) => c.path), ["/api/sessions/s/regroup/cancel"]);
  gate.resolve(reply(status31("pronta")));
  await settle();
  assert.equal(shown31(h), false);
  assert.equal(h.pendingTimers(), 0);
  assert.equal(asked, 1);
});

test("F31: the keyboard stays in the window and no shortcut acts behind it", async () => {
  const h = await bench31();
  await ready31(h);
  const before = h.fetchLog.length;
  for (const key of ["x", "g", "e", "ArrowRight", " "]) await press34(h, key);
  await press34(h, "z", null, { ctrlKey: true });
  assert.equal(h.fetchLog.length, before);
  const order = [];
  let id = "btn-regroup-apply";
  for (let i = 0; i < 5; i++) {
    await press34(h, "Tab", id);
    id = focused(h);
    order.push(id);
  }
  assert.deepEqual(order, ["chk-regroup-cameras", "regroup-list", "btn-regroup-keep",
    "btn-regroup-apply", "chk-regroup-cameras"]);
});

test("F31: Juntar sends the plan, keeps photo, selection, zoom and says it", async () => {
  const h = await bench31();
  await stripGo(h, "p2");
  h.el("zoom-range").value = "200";
  await h.el("zoom-range").emit("input");
  const zoom = h.el("zoom-value").textContent;
  await ready31(h);
  await click(h, "btn-regroup-apply");
  const apply = h.srv.of(/^regroup\/apply$/);
  assert.equal(apply.length, 1);
  assert.deepEqual(plain(apply[0].body), { plano: "abc123" });
  assert.equal(shown31(h), false);
  assert.equal(h.el("step2-photo-name").textContent, "p2");
  assert.equal(h.el("zoom-value").textContent, zoom);
  assert.equal(h.el("groups-list").children.length, 2);
  assert.match(h.el("status-banner").textContent, /agora são 2/);
  assert.match(h.el("save-state").textContent, /^Salvo/);
  assert.equal(focused(h), "btn-regroup-left");
  assert.equal(sent31(h).includes("POST regroup/cancel"), false);
});

test("F31: Juntar waits for the adjustment being saved", async () => {
  const gate = deferred();
  const h = await bench31({ "photos/p1/autosave": async () => gate.promise });
  await ready31(h);
  h.el("ctrl-exposure").value = "1";
  await h.el("ctrl-exposure").emit("input");
  await click(h, "btn-regroup-apply");
  assert.equal(sent31(h).includes("POST regroup/apply"), false);
  assert.equal(h.el("btn-regroup-apply").disabled, true);
  gate.resolve(reply({ state: { ...h.data, session_id: "s" } }));
  await settle();
  await settle();
  assert.equal(h.srv.of(/^regroup\/apply$/).length, 1);
});

test("F31: a second click while it applies sends nothing again", async () => {
  const gate = deferred();
  const h = await bench31({ "regroup/apply": async () => gate.promise });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await click(h, "btn-regroup-apply");
  assert.equal(h.srv.of(/^regroup\/apply$/).length, 1);
  await press34(h, "Escape", "btn-regroup-keep");
  assert.equal(sent31(h).includes("POST regroup/cancel"), false, "the plan on its way stays");
  gate.resolve(reply({ texto: "Juntei os grupos: agora são 2.", state: joined31(h) }));
  await settle();
  await settle();
  assert.equal(h.el("groups-list").children.length, 2);
});

test("F31: closing before the plan was sent keeps the groups as they are", async () => {
  const gate = deferred();
  const h = await bench31({ "photos/p1/autosave": async () => gate.promise });
  await ready31(h);
  h.el("ctrl-exposure").value = "1";
  await h.el("ctrl-exposure").emit("input");
  await click(h, "btn-regroup-apply");
  assert.equal(h.el("btn-regroup-apply").disabled, true, "the click was taken");
  await click(h, "btn-regroup-keep");
  assert.equal(shown31(h), false);
  gate.resolve(reply({ state: { ...h.data, session_id: "s" } }));
  await settle();
  await settle();
  assert.equal(sent31(h).includes("POST regroup/apply"), false);
});

test("F31: the grid shows the new number of a group that moved up", async () => {
  const h = await bench31({ "regroup/apply": async () => {
    const [first, second, third] = groups31();
    h.data.groups = [{ ...first, member_ids: ["p1", "p2", "p3"] }, third];
    h.data.photos.find((p) => p.id === "p3").group_id = "g1";
    assert.equal(second.id, "g2");
    return reply({ texto: "Juntei.", state: { ...h.data, session_id: "s" } });
  } }, { view: "grid" });
  const tags = () => nodes(h.el("ov-grid-track"))
    .filter((n) => /ov-cell-group/.test(n.className || "")).map((n) => n.textContent);
  assert.deepEqual(tags(), ["Grupo 1", "Grupo 2", "Grupo 3"]);
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await settle();
  assert.deepEqual(tags(), ["Grupo 1", "Grupo 2"]);
});

test("F31: the filter follows the group that took the photos of the one that left", async () => {
  const h = await bench31({}, { view: "grid" });
  h.el("ov-group").value = "g3";
  await h.el("ov-group").emit("change");
  await settle();
  await open31(h, "btn-regroup-grid");
  await click(h, "btn-regroup-compare");
  await h.tick();
  await h.tick();
  await click(h, "btn-regroup-apply");
  await settle();
  assert.equal(h.el("ov-group").value, "g2");
  assert.equal(h.srv.of(/^overview$/).at(-1).q.grupo, "g2");
  assert.equal(focused(h), "btn-regroup-grid");
});

test("F31: a filter whose group left with no heir falls to all groups", async () => {
  const h = await bench31({ "regroup/apply": async () => {
    const state = joined31(h);
    state.groups = [state.groups[0]];
    return reply({ texto: "ok", state });
  } }, { view: "grid" });
  h.el("ov-group").value = "g3";
  await h.el("ov-group").emit("change");
  await settle();
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await settle();
  assert.equal(h.el("ov-group").value, "");
  assert.equal(h.srv.of(/^overview$/).at(-1).q.grupo, undefined);
});

test("F31: the marked photos stay marked after joining", async () => {
  const h = await bench31();
  await stripThumbs(h).find((t) => t.attrs["data-photo"] === "p2")
    .emit("click", { ctrlKey: true });
  await settle();
  assert.match(h.el("sel-count").textContent, /^2 /);
  await ready31(h);
  await click(h, "btn-regroup-apply");
  assert.equal(h.srv.of(/^regroup\/apply$/).length, 1);
  assert.match(h.el("sel-count").textContent, /^2 /);
});

test("F31: groups changed since the preview: said, preview gone, compare again", async () => {
  const words = "Os grupos mudaram depois desta conferência. Confira de novo antes de juntar.";
  const h = await bench31({ "regroup/apply": async () => reply({ erro: words }, 409) });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  assert.equal(shown31(h), true);
  assert.equal(h.el("regroup-status").textContent, words);
  assert.equal(lines31(h).length, 0);
  assert.equal(h.el("btn-regroup-apply").classList.contains("hidden"), true);
  assert.equal(h.el("btn-regroup-compare").textContent, "Comparar de novo");
  assert.equal(focused(h), "btn-regroup-compare");
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
});

const unsaved31 = () => reply({ erro: "Não foi possível salvar.", nao_salvo: true }, 503);

test("F31: a save that failed is shown; Deixar como está gives the union up", async () => {
  const h = await bench31({ "regroup/apply": async () => unsaved31() });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  assert.equal(shown31(h), true);
  assert.match(h.el("regroup-status").textContent, /Não foi possível salvar/);
  assert.match(h.el("regroup-status").textContent, /Deixar como está desiste/);
  assert.equal(lines31(h).length, 1);
  assert.equal(h.el("btn-regroup-apply").disabled, false);
  assert.equal(focused(h), "btn-regroup-apply");
  assert.equal(h.el("save-state").textContent, "Não foi possível salvar");
  await click(h, "btn-regroup-keep");
  await settle();
  assert.equal(sent31(h).at(-1), "POST regroup/cancel");
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
  assert.notEqual(h.el("save-state").textContent, "Não foi possível salvar");
  await click(h, "btn-save-retry");
  assert.equal(h.srv.of(/^regroup\/apply$/).length, 1, "a refused union never goes by itself");
});

test("F31: while the union is on its way she cannot be told it was left out", async () => {
  const gate = deferred();
  const h = await bench31({ "regroup/apply": async () => gate.promise });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  assert.equal(h.el("btn-regroup-keep").disabled, true);
  assert.equal(focused(h), "regroup-list");
  await press34(h, "Escape", "regroup-list");
  assert.equal(shown31(h), true);
  gate.resolve(reply({ texto: "Juntei os grupos: agora são 2.", state: joined31(h) }));
  await settle();
  await settle();
  assert.equal(shown31(h), false);
  assert.equal(h.el("btn-regroup-keep").disabled, false);
});

test("F31: an answer that was lost: closing reads the groups again", async () => {
  const h = await bench31();
  await ready31(h);
  h.netFail(true);
  await click(h, "btn-regroup-apply");
  h.netFail(false);
  joined31(h);  /* the program had joined them */
  await click(h, "btn-regroup-keep");
  await settle();
  assert.equal(h.el("groups-list").children.length, 2);
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
});

test("F31: a preview refused after a failure leaves nothing waiting and shows the groups", async () => {
  let tries = 0;
  const h = await bench31({ "regroup/apply": async () => {
    tries += 1;
    if (tries === 1) return unsaved31();
    joined31(h);
    return reply({ erro: "Os grupos mudaram." }, 409);
  } });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await click(h, "btn-regroup-apply");
  await settle();
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
  assert.equal(h.el("groups-list").children.length, 2);
});

test("F31: lost consultations are only counted in a row", async () => {
  let asked = 0;
  const h = await bench31({ regroup: async (e) => {
    if (e.method === "POST") return reply(status31("calculando"), 202);
    asked += 1;
    return asked % 4 ? reply({ erro: "x" }, 500) : reply(status31("calculando"));
  } });
  await open31(h);
  await click(h, "btn-regroup-compare");
  for (let i = 0; i < 12; i++) await h.tick();
  assert.match(h.el("regroup-status").textContent, /1 de 4/);
});

test("F31: many groups in a row are said as a range", async () => {
  const some = (numbers, fotos) => numbers.map((n) => ({ id: "x" + n, numero: n, fotos }));
  const pre = preview31({ unioes: [
    union31({ fotos: 8, de: some([1, 2, 3, 4, 5, 9, 12, 13], 1) }),
    union31({ fotos: 15, de: some([20, 21, 22, 23, 24], 3) }),
  ] });
  const h = await bench31({}, { answers: [status31("pronta", { previa: pre })] });
  await open31(h);
  await click(h, "btn-regroup-compare");
  await h.tick();
  assert.match(lines31(h)[0], /^8 grupos \(1 a 5, 9, 12 e 13\) viram um grupo de 8 fotos/);
  assert.match(lines31(h)[1], /^5 grupos \(20 a 24\) viram um grupo de 15 fotos/);
});

test("F31: a second Juntar in the window also retries and clears the failure", async () => {
  let tries = 0;
  const h = await bench31({ "regroup/apply": async () => {
    tries += 1;
    return tries === 1
      ? reply({ erro: "Não foi possível salvar.", nao_salvo: true }, 503)
      : reply({ texto: "Juntei.", state: joined31(h) });
  } });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await click(h, "btn-regroup-apply");
  assert.equal(shown31(h), false);
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
});

test("F31: joining after a new comparison clears the older failure", async () => {
  let tries = 0;
  const h = await bench31({
    regroup: async (e) => (e.method === "POST"
      ? reply(status31("calculando"), 202)
      : reply(status31("pronta", { previa: preview31({ plano: "plan" + tries }) }))),
    "regroup/apply": async () => {
      tries += 1;
      return tries === 1
        ? reply({ erro: "Não foi possível salvar.", nao_salvo: true }, 503)
        : reply({ texto: "Juntei.", state: joined31(h) });
    },
  });
  await ready31(h);
  await click(h, "btn-regroup-apply");
  await click(h, "btn-regroup-keep");
  await ready31(h);
  await click(h, "btn-regroup-apply");
  assert.deepEqual(h.srv.of(/^regroup\/apply$/).map((c) => c.body.plano), ["plan0", "plan1"]);
  assert.equal(h.el("btn-save-retry").classList.contains("hidden"), true);
  assert.match(h.el("save-state").textContent, /^Salvo/);
});

test("F31: written but not sent back: read again, closed, never sent twice", async () => {
  const h = await bench31({ "regroup/apply": async () =>
    reply({ erro: "Recarregue a página.", ja_salvo: true }, 500) });
  await ready31(h);
  joined31(h);
  await click(h, "btn-regroup-apply");
  await settle();
  assert.equal(shown31(h), false);
  assert.match(h.el("status-banner").textContent, /A mudança foi salva/);
  assert.equal(h.el("groups-list").children.length, 2);
  assert.equal(h.srv.of(/^regroup\/apply$/).length, 1);
});

test("F31: Desfazer and Ctrl+Z bring everything back", async () => {
  for (const how of ["button", "keys"]) {
    const h = await bench31({ undo: async () => {
      h.data.groups = groups31();
      h.data.photos.find((p) => p.id === "p4").group_id = "g3";
      return reply({ ...h.data, session_id: "s" });
    } });
    await ready31(h);
    await click(h, "btn-regroup-apply");
    assert.equal(h.el("btn-undo").disabled, false);
    if (how === "button") await click(h, "btn-undo");
    else await press34(h, "z", null, { ctrlKey: true });
    await settle();
    assert.equal(h.srv.of(/^undo$/).length, 1);
    assert.equal(h.el("groups-list").children.length, 3);
  }
});
/* F31-END */

/* F37-BEGIN: visual identity, contrast, icons and the layout of step 2 */
const CSS37 = () => readStatic("styles.css").replace(/\r\n/g, "\n");
const PAGE37 = () => fs.readFileSync("fotolote/static/index.html", "utf8").replace(/\r\n/g, "\n");
const APP37 = () => readStatic("app.js").replace(/\r\n/g, "\n");

/* Flat list of the style rules; @media blocks are opened up. */
function rules37(css = CSS37()) {
  const out = [];
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const walk = (text) => {
    let i = 0;
    while (i < text.length) {
      const open = text.indexOf("{", i);
      if (open < 0) return;
      let depth = 1, j = open + 1;
      while (depth && j < text.length) {
        if (text[j] === "{") depth++;
        if (text[j] === "}") depth--;
        j++;
      }
      const selector = text.slice(i, open).trim();
      const body = text.slice(open + 1, j - 1);
      if (selector.startsWith("@")) walk(body);
      else out.push({ selector: selector.replace(/\s+/g, " "), body });
      i = j;
    }
  };
  walk(plain);
  return out;
}
const decls37 = (body) =>
  body.split(/;(?![^(]*\))/).map((d) => d.trim()).filter(Boolean).map((d) => {
    const at = d.indexOf(":");
    return [d.slice(0, at).trim(), d.slice(at + 1).trim()];
  });
/* Commas inside :not() or :is() do not separate selectors. */
const names37 = (selector) => selector.split(/,(?![^(]*\))/).map((x) => x.trim());
/* Every declaration of the rules that name exactly this selector, later ones winning. */
const style37 = (selector) =>
  Object.fromEntries(rules37()
    .filter((r) => names37(r.selector).includes(selector))
    .flatMap((r) => decls37(r.body)));
const root37 = () => style37(":root");

test("F37: the palette of the brief is in :root", () => {
  const root = root37();
  for (const [name, value] of Object.entries({
    "--bg": "#181818", "--panel": "#262626", "--card": "#303030", "--stage": "#1f1f1f",
    "--line": "#3d3d3d", "--control-line": "#8a8a8a", "--text": "#f2f2f2", "--muted": "#bbbbbb",
    "--accent": "#80c8ff", "--accent-text": "#0f1a22",
  }))
    assert.equal(root[name], value, name);
  assert.equal(root["color-scheme"], "dark");
});

test("F37: no colour is written outside :root, except the commented colours of the photo", () => {
  const colour = /#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?)\(|(?<![-\w.#])(white|black|red|blue|green|yellow|orange|gray|grey)(?![-\w])/;
  const css = CSS37()
    .replace(/:root\s*\{[^}]*\}/, "")
    .replace(/\/\* COR-DE-FOTO-BEGIN[\s\S]*?COR-DE-FOTO-END \*\//g, "");
  const loose = rules37(css).flatMap((r) => decls37(r.body)
    .filter(([, value]) => colour.test(value.replace(/var\([^)]*\)/g, "v")))
    .map(([prop, value]) => `${r.selector} { ${prop}: ${value} }`));
  assert.deepEqual(loose, []);
  assert.doesNotMatch(PAGE37(), /style="[^"]*(#[0-9a-f]{3}|rgb)/i);
  assert.doesNotMatch(APP37(), /\.style\.(color|background|borderColor)\b/);
  const used = [...CSS37().matchAll(/var\((--[\w-]+)/g)].map((m) => m[1]);
  const defined = new Set([...CSS37().matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));
  assert.deepEqual([...new Set(used)].filter((v) => !defined.has(v) && v !== "--photo-ratio"), []);
});

const lum37 = (hex) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const ratio37 = (a, b) => {
  const [x, y] = [lum37(a), lum37(b)].sort((m, n) => n - m);
  return (x + 0.05) / (y + 0.05);
};
const SURFACES37 = ["--bg", "--panel", "--card", "--stage", "--hover", "--pressed", "--selected"];
/* [foreground, backgrounds, minimum] */
const PAIRS37 = [
  ["--text", [...SURFACES37, "--danger-surface", "--warn-surface", "--ok-surface"], 4.5],
  ["--muted", SURFACES37, 4.5],
  ["--accent-text", ["--accent", "--accent-hover", "--accent-pressed"], 4.5],
  ["--accent", ["--bg", "--panel", "--card", "--stage"], 4.5],
  ["--danger", ["--bg", "--panel", "--card", "--danger-surface"], 4.5],
  ["--warn", ["--bg", "--panel", "--card", "--warn-surface"], 4.5],
  ["--ok", ["--bg", "--panel", "--card", "--ok-surface"], 4.5],
  ["--control-line", ["--bg", "--panel", "--card", "--stage", "--selected"], 3],
  ["--accent", SURFACES37, 3], /* focus ring, selection border, progress fill, mark */
  ["--danger", SURFACES37, 3],
  ["--accent", ["--brand-hole"], 3],
];
test("F37: text reaches 4.5:1 and borders, focus, tracks and the mark reach 3:1", (t) => {
  const root = root37();
  const low = [];
  for (const [fore, backs, min] of PAIRS37)
    for (const back of backs) {
      assert.match(root[fore] || "", /^#[0-9a-f]{6}$/, fore);
      assert.match(root[back] || "", /^#[0-9a-f]{6}$/, back);
      const value = ratio37(root[fore], root[back]);
      if (process.env.F37_TABLE) t.diagnostic(`${fore} ${back} ${value.toFixed(2)} min ${min}`);
      if (value < min) low.push(`${fore} on ${back}: ${value.toFixed(2)} < ${min}`);
    }
  assert.deepEqual(low, []);
  assert.equal(style37(":focus-visible").outline, "2px solid var(--accent)");
  assert.equal(style37(".progress-bar").border, "1px solid var(--control-line)");
});

test("F37: every button, field and menu has a base of its own, and the states exist", () => {
  const button = style37("button");
  assert.equal(button.background, "var(--card)");
  assert.equal(button.color, "var(--text)");
  assert.equal(button.border, "1px solid var(--control-line)");
  for (const selector of ["select", 'input:where(:not([type="range"], [type="checkbox"], [type="radio"]))']) {
    assert.equal(style37(selector).background, "var(--card)", selector);
    assert.equal(style37(selector).border, "1px solid var(--control-line)", selector);
  }
  assert.doesNotMatch(style37(".btn").border || "", /transparent/);
  for (const selector of [
    "button:where(:hover:not(:disabled))", "button:where(:active:not(:disabled))", "button:where(:disabled)",
    'button:where([aria-pressed="true"], [aria-current="true"])', '.btn[aria-pressed="true"]', ".btn-warn", ".btn-warn:hover:not(:disabled)",
    ".btn-primary:hover:not(:disabled)", ".btn-primary:active:not(:disabled)",
    ".btn-primary:disabled", "select:disabled", "input:disabled",
  ])
    assert.ok(Object.keys(style37(selector)).length, selector);
  assert.match(PAGE37(), /<button[^>]*id="selection-change" class="btn btn-secondary"/);
  assert.match(PAGE37(), /<button[^>]*id="selection-cancel" class="btn btn-quiet"/);
});

test("F37: system font, 16 px reading, nothing under 13 px and one corner radius", () => {
  assert.equal(style37("body")["font-size"], "16px");
  assert.match(style37("body")["font-family"], /Segoe UI/);
  const small = [...CSS37().matchAll(/font-size:\s*([\d.]+)px/g)].filter((m) => Number(m[1]) < 13);
  assert.deepEqual(small.map((m) => m[0]), []);
  assert.doesNotMatch(CSS37(), /@font-face/);
  assert.equal(root37()["--radius"], "8px");
  const radius = rules37().flatMap((r) => decls37(r.body))
    .filter(([p]) => p === "border-radius").flatMap(([, v]) => v.split(/\s+/));
  assert.deepEqual([...new Set(radius)].filter((v) => !["var(--radius)", "0"].includes(v)), []);
});

test("F37: nothing comes from outside", () => {
  for (const text of [PAGE37(), CSS37(), APP37()]) {
    assert.doesNotMatch(text, /url\(\s*["']?(https?:|\/\/)/i);
    assert.doesNotMatch(text, /@import/);
  }
  assert.doesNotMatch(PAGE37(), /\s(src|href|xlink:href)="(https?:|\/\/|data:)/i);
});

test("F37: the stylesheet puts no filter, blend or opacity on the picture of a photo", () => {
  const image = /(\bimg\b|\.crop-img|\.viewer-box|\.provisional|\.pan-viewport|\.film-thumb|\.ov-cell-photo|\.stacks-thumb|\.stacks-pane|\.image-pane|\.single-stage|\.geo-wrap|\.loupe-view|\.compare-stage)/;
  const bad = [];
  for (const rule of rules37())
    if (names37(rule.selector).some((s) => image.test(s)))
      for (const [prop] of decls37(rule.body))
        if (/^(filter|opacity|mix-blend-mode|backdrop-filter|background-blend-mode)$/.test(prop))
          bad.push(`${rule.selector} { ${prop} }`);
  assert.deepEqual(bad, []);
  assert.doesNotMatch(APP37(), /\.style\.(filter|opacity|mixBlendMode)\b/);
});

test("F37: the mark is the original diaphragm, drawn in the page with the colours of :root", () => {
  const brand = PAGE37().split('class="brand"')[1].split("</div>")[0];
  assert.match(brand, /<svg class="brand-mark" viewBox="0 0 64 64" aria-hidden="true"/);
  assert.match(brand, /<circle class="brand-disc" cx="32" cy="32" r="28"\s*\/>/);
  assert.match(brand, /<path class="brand-blade" d="M46 7\.8A28 28 0 0 1 18 56\.2C35 52 47 41 46 7\.8Z"\s*\/>/);
  assert.match(brand, /<path class="brand-hole" d="M44 14C46 32 36 46 20 50C18 32 28 18 44 14Z"\s*\/>/);
  assert.equal(style37(".brand-disc").fill, "var(--accent)");
  assert.equal(style37(".brand-blade").fill, "var(--brand-blade)");
  assert.equal(style37(".brand-hole").fill, "var(--brand-hole)");
  assert.equal(root37()["--brand-blade"], "#3b82b5");
  assert.equal(root37()["--brand-hole"], "#181818");
});

test("F37: the icons are one sprite of 24x24 strokes, and no letter stands for an icon", () => {
  const page = PAGE37();
  const ids = [...page.matchAll(/<symbol id="(i-[\w-]+)" viewBox="0 0 24 24"/g)].map((m) => m[1]);
  assert.equal((page.match(/<symbol /g) || []).length, ids.length);
  assert.equal((page.match(/class="icon-sprite"/g) || []).length, 1);
  const refs = [...page.matchAll(/<use href="#([\w-]+)"/g)].map((m) => m[1]);
  assert.ok(refs.length >= 15);
  const named = [...APP37().matchAll(/"(i-[\w-]+)"/g)].map((m) => m[1]);
  for (const id of [...refs, ...named]) assert.ok(ids.includes(id), id);
  for (const svg of page.match(/<svg class="icon[ "][^>]*>/g))
    assert.match(svg, /aria-hidden="true"/, svg);
  const icon = style37(".icon");
  assert.equal(icon.fill, "none");
  assert.equal(icon.stroke, "currentColor");
  assert.equal(icon["stroke-width"], "2");
  assert.equal(icon["stroke-linecap"], "round");
  /* The two lines of keyboard help name keys: words, not icons. */
  const words = page.replace(/<!--[\s\S]*?-->/g, "").replace(/(title|aria-label)="[^"]*"/g, "")
    .replace(/class="filmstrip-help"[\s\S]*?<\/span>/, "")
    .replace(/<p class="helper-text">Setas trocam[^<]*<\/p>/, "");
  assert.doesNotMatch(words, /[▾▸▦▭↶⟲×★✎✕◉‹›←→−]|>\s*[+?]\s*</);
  assert.doesNotMatch(APP37(), /["'][▾▸▦▭↶⟲★✎✕◉‹›←→]["']/);
});

test("F37: the triangles of every summary are the same drawn chevron", () => {
  const after = style37("summary::after");
  assert.equal(after.content, '""');
  assert.equal(after["border-right"], "2px solid currentColor");
  assert.ok(style37("details[open] > summary::after").transform);
  assert.doesNotMatch(CSS37(), /content:\s*"[▸▾▶▼]"/);
  assert.equal(style37("summary")["list-style"], "none");
});

test("F37: the marks on the thumbnails are icons that keep their spoken name", async () => {
  const h = await bench(2, {}, (x) => {
    benchData(x);
    x.data.photos[0].is_reference = true;
  });
  const mark = nodes(stripThumbs(h)[0]).find((n) => /film-mark-ref/.test(n.className || ""));
  assert.equal(mark.getAttribute("aria-label"), "Foto de referência do grupo");
  assert.ok(!mark.textContent);
  const use = nodes(mark).find((n) => n.tagName === "USE");
  assert.equal(use.getAttribute("href"), "#i-star");
});

/* ---- the groups on the left ---- */
const toggle37 = (h) => h.el("btn-left-toggle-2");
test("F37: the groups start open and the button names what it does", async () => {
  assert.match(PAGE37(), /<button type="button" id="btn-left-toggle-2"[^>]*aria-expanded="true"[^>]*aria-controls="groups-body"[^>]*aria-label="Esconder os grupos"/);
  const h = await bench(2);
  assert.equal(hasClass(h, "step-2", "left-collapsed"), false);
  assert.equal(toggle37(h).getAttribute("aria-label"), "Esconder os grupos");
  await toggle37(h).emit("click");
  assert.equal(toggle37(h).getAttribute("aria-label"), "Mostrar os grupos");
  assert.equal(toggle37(h).getAttribute("aria-expanded"), "false");
  assert.equal(h.storage.get("fotolote.painelEsquerdo"), "fechado");
  await toggle37(h).emit("click");
  assert.equal(toggle37(h).getAttribute("aria-label"), "Esconder os grupos");
  assert.equal(h.storage.get("fotolote.painelEsquerdo"), "aberto");
  assert.equal(style37(".left-collapsed .bench-main")["grid-template-columns"].split(" ")[0], "44px");
});

test("F37: a strange stored value means open", async () => {
  for (const value of ["", "true", "FECHADO", "{"]) {
    const h = await bench(2, { storage: { "fotolote.painelEsquerdo": value } });
    assert.equal(hasClass(h, "step-2", "left-collapsed"), false, value);
    assert.equal(toggle37(h).getAttribute("aria-expanded"), "true");
  }
});

test("F37: hiding the groups keeps the keyboard, the photo, the selection and the zoom", async () => {
  const h = await bench(2);
  await stripGo(h, "p2");
  h.el("zoom-range").value = "200";
  await h.el("zoom-range").emit("input");
  await settle();
  const zoom = h.el("zoom-value").textContent;
  const src = h.el("img-after").src;
  h.el("btn-split-group").focus(); /* it was inside the panel about to close */
  const calls = h.calls.length;
  await toggle37(h).emit("click");
  await settle();
  assert.equal(h.doc.activeElement, toggle37(h));
  assert.equal(h.el("zoom-value").textContent, zoom);
  assert.equal(h.el("img-after").src, src);
  assert.deepEqual(stripCurrent(h), ["p2"]);
  assert.equal(h.calls.length, calls, "nothing is asked again");
});

test("F37: hiding the groups lays the photo and the crop out again, as a resize does", () => {
  const wire = APP37().split("function wireBench()")[1].split("BENCH-UI-END")[0];
  assert.match(wire, /\.focus\(\);\s*benchRelayout\(\);/);
  assert.match(APP37(), /function benchRelayout\(\)\s*\{\s*viewerLayout\(\);\s*loupeResized\(\);\s*if \(!crop\.open\) return;\s*cropLayout\(\);\s*cropRender\(\);/);
});

/* ---- the panels on the right ---- */
const CONTROLS37 = ["ctrl-exposure", "ctrl-highlights", "ctrl-shadows", "ctrl-whites", "ctrl-blacks",
  "ctrl-temperature", "btn-temperature-zero", "btn-bw-toggle", "btn-reset-controls", "btn-crop-open"];
test("F37: Modelos, Luz, Cor, Detalhe and Corte are equal panels in that order", () => {
  const right = PAGE37().split('class="bench-right"')[1].split('id="step2-actions"')[0];
  const panels = [...right.matchAll(/<details id="([\w-]+)" class="[^"]*panel-section[^"]*"( open)?>\s*<summary>(?:<span[^>]*>)?([^<]*)</g)]
    .map((m) => [m[1], m[3], Boolean(m[2])])
    .filter(([id]) => id !== "sec-alerts-2");
  assert.deepEqual(panels, [
    ["presets-panel", "Modelos prontos", true], ["sec-light", "Luz", true], ["sec-color", "Cor", true],
    ["sec-detail", "Detalhe", false], ["sec-crop", "Corte", true],
  ]);
  for (const id of CONTROLS37)
    assert.equal(PAGE37().split(`id="${id}"`).length - 1, 1, id);
  const at = CONTROLS37.map((id) => right.indexOf(`id="${id}"`));
  assert.ok(at.every((v, i) => v > 0 && (!i || v > at[i - 1])), "the same Tab order");
  const part = (id, next) => right.slice(right.indexOf(`id="${id}"`), right.indexOf(`id="${next}"`));
  assert.ok(part("sec-light", "sec-color").includes('id="ctrl-blacks"'));
  assert.ok(!part("sec-light", "sec-color").includes('id="ctrl-temperature"'));
  assert.ok(part("sec-color", "sec-detail").includes('id="btn-bw-toggle"'));
  assert.match(right, /<details id="sec-crop"[\s\S]*<div id="crop-panel"/);
});

test("F37: the new panels are remembered and opening the crop opens Corte", async () => {
  const h = await bench(2, { storage: { "fotolote.secoes": '{"sec-color":false,"sec-crop":false}' } });
  assert.equal(h.el("sec-color").open, false);
  assert.equal(h.el("sec-crop").open, false);
  const { h: c } = await cropBench();
  c.el("sec-crop").open = false;
  await cropOpen(c);
  assert.equal(c.el("sec-crop").open, true);
  assert.ok(style37("#step2-bench.crop-active .panel-scroll > *:not(#sec-crop)").display);
  assert.equal(style37("#step2-bench.crop-active #sec-crop > summary").display, "none");
});

test("F37: Voltar ao automático does not make the line of Detalhe grow", () => {
  const head = style37(".det-head");
  const auto = style37(".det-auto");
  assert.ok(parseInt(head["min-height"], 10) >= parseInt(auto["min-height"], 10));
  assert.equal(head["align-items"], "center");
  assert.equal(head["flex-wrap"], "nowrap");
});

test("F37: one strong button at a time", () => {
  const page = PAGE37();
  for (const id of ["btn-loupe-close", "btn-cache-clear", "btn-update-apply"])
    assert.doesNotMatch(page.match(new RegExp(`<button[^>]*id="${id}"[^>]*>`))[0], /btn-primary/, id);
  const selectors = rules37().flatMap((r) => names37(r.selector));
  for (const selector of [
    ".start:has(#session-summary-box:not(.hidden)) #btn-open-folder",
    ".library-list > li ~ li .btn-primary",
    ".crop-active #btn-apply-group",
    ".workspace:has(#selection-bar:not(.hidden) #btn-sel-apply:not(:disabled)) #btn-ov-export",
  ])
    assert.ok(selectors.includes(selector), selector);
  assert.notEqual(style37(".step-btn.active").background, "var(--accent)");
});

test("F37: each recent ensaio has a neutral drawing, never a thumbnail", () => {
  const row = APP37().split("function libRow(item)")[1].split("function libRender")[0];
  assert.match(row, /iconNode\("i-folder"/);
  assert.doesNotMatch(row, /createElement\("img"\)/);
});

/* ---- repair after the review ---- */
test("F37 repair: no variable points at itself, and windows darken what is behind", () => {
  const root = root37();
  for (const [name, value] of Object.entries(root))
    if (name.startsWith("--")) assert.doesNotMatch(value, /var\(/, name);
  const alpha = (name) => Number(root[name].match(/^rgba\(0, 0, 0, ([\d.]+)\)$/)[1]);
  assert.ok(alpha("--backdrop") >= 0.6);
  assert.ok(alpha("--shadow") >= 0.3);
  assert.equal(style37(".modal-backdrop").background, "var(--backdrop)");
});

test("F37 repair: Gravar steps back only when the selection button can be used", () => {
  const rule = rules37().find((r) => /btn-ov-export/.test(r.selector) && /has\(/.test(r.selector));
  assert.match(rule.selector, /:has\(#selection-bar:not\(\.hidden\) #btn-sel-apply:not\(:disabled\)\) #btn-ov-export/);
});

test("F37 repair: a photo left out still shows that it is selected or current", () => {
  for (const s of [".ov-cell.selected.left-out .ov-cell-photo", ".ov-cell.current.left-out .ov-cell-photo",
    ".film-thumb.selected.left-out", ".film-thumb.current.left-out"])
    assert.equal(style37(s)["border-color"], "var(--accent)", s);
  for (const r of rules37())
    if (/left-out/.test(r.selector))
      for (const [prop] of decls37(r.body)) assert.doesNotMatch(prop, /^(opacity|filter)$/, r.selector);
});

test("F37 repair: closed groups, hidden things and the sprite are gone, and focus is never removed", () => {
  assert.equal(style37(".left-collapsed .left-body").display, "none");
  assert.match(style37(".hidden").display, /^none/);
  assert.notEqual(style37(".icon-sprite").display, "none"); /* <use> needs it drawn */
  for (const r of rules37())
    if (/:focus-visible/.test(r.selector))
      assert.ok(!decls37(r.body).some(([p, v]) => p === "outline" && /none|^0/.test(v)), r.selector);
});

test("F37 repair: a small window hides no command", () => {
  const css = CSS37().replace(/\/\*[\s\S]*?\*\//g, "");
  const hidden = [];
  for (const part of css.split("@media").slice(1)) {
    if (!/^[^{]*(max-height|max-width)/.test(part)) continue;
    let depth = 0, end = part.indexOf("{");
    for (let i = end; i < part.length; i++) {
      if (part[i] === "{") depth++;
      if (part[i] === "}" && !--depth) { end = i; break; }
    }
    for (const m of part.slice(part.indexOf("{") + 1, end).matchAll(/([^{}]+)\{([^{}]*)\}/g))
      if (/display:\s*none|visibility:\s*hidden/.test(m[2])) hidden.push(m[1].trim());
  }
  assert.deepEqual([...new Set(hidden)].sort(), HIDDEN37);
});
/* Keys and marks are explained by the "?" button too. */
const HIDDEN37 = [".filmstrip-help", ".filmstrip-legend", ".ov-foot .filmstrip-legend"];
/* F37-END */

// F37-BEGIN: a hint in two lines gets its own room under the crop frame.
test("F37: the crop frame stays clear of a hint that wraps in narrow windows", async () => {
  const bottomGap = async (hintHeight) => {
    const { h } = await cropBench();
    h.el("crop-hint").offsetHeight = hintHeight;
    await cropOpen(h);
    const box = cropBox(h);
    return 500 - (box.top + box.height);
  };
  cNear(await bottomGap(18), 24, 0.6);
  assert.ok((await bottomGap(36)) >= 44, "the frame runs under a two-line hint");
});
// F37-END

// F09-BEGIN: what the program learned, the photo she saw and the offer to redo the others
const HIDDEN09 = (h, id) => h.el(id).classList.contains("hidden");
const OFFER09 = { disponivel: true, correcoes: 4, texto: "Posso refazer as outras fotos." };
const PLAN09 = {
  plano: "plano-1", fotos: 3, texto: "3 fotos vão mudar.",
  exemplos: [{ id: "p1", controls: { exposure_ev: 0.2 } },
    { id: "p2", controls: { exposure_ev: 0.3 } }],
};
/* Routes of F09 only; every other path keeps the answer of the plain harness. */
function learn09(over = {}) {
  const srv = {
    log: [],
    learning: { ensaios: 3, usando: true, texto: "Aprendi com 3 ensaios.", correcoes: "Menos correções." },
    offer: { ...OFFER09 },
    preview: { status: 200, body: PLAN09 },
    apply: null,
    seen: { status: 200, body: { ok: true } },
    hold: {},
    ...over,
  };
  const h = harness();
  h.extra(async (path, method, body) => {
    const kind = path === "/api/learning" ? "learning"
      : /\/photos\/[^/]+\/seen$/.test(path) ? "seen"
      : /\/learning\/offer$/.test(path) ? "offer"
      : /\/learning\/offer\/preview$/.test(path) ? "preview"
      : /\/learning\/offer\/apply$/.test(path) ? "apply" : null;
    if (!kind) return null;
    srv.log.push({ kind, path, method, body });
    if (srv.hold[kind]) await srv.hold[kind].promise;
    if (kind === "seen") return srv.seen;
    if (kind === "preview") return srv.preview;
    if (kind === "apply")
      return srv.apply || { status: 200, body: { mudadas: 3, texto: "3 fotos refeitas.", state: { ...h.data, summary: { can_undo: true } } } };
    return { status: 200, body: srv[kind] };
  });
  srv.h = h;
  srv.of = (kind) => srv.log.filter((c) => c.kind === kind);
  return srv;
}
async function bench09(over) {
  const srv = learn09(over);
  await settle();
  await goBench(srv.h);
  return srv;
}
/* Back to the grid: the moment she is offered to redo the others. */
async function offered09(over) {
  const srv = await bench09(over);
  await srv.h.el("btn-view-grid").emit("click");
  await settle();
  return srv;
}

test("F09 settings: says what was learned, read only, asked at each opening", async () => {
  const srv = learn09();
  const h = srv.h;
  await settle();
  await h.el("btn-settings").emit("click");
  await settle();
  assert.equal(h.el("learn-text").textContent, "Aprendi com 3 ensaios.");
  assert.equal(h.el("learn-fixes").textContent, "Menos correções.");
  await h.el("btn-settings-close").emit("click");
  srv.learning = { ensaios: 4, usando: true, texto: "Aprendi com 4 ensaios.", correcoes: "" };
  await h.el("btn-settings").emit("click");
  await settle();
  assert.equal(h.el("learn-text").textContent, "Aprendi com 4 ensaios.");
  assert.equal(h.el("learn-fixes").textContent, "");
  assert.equal(srv.of("learning").length, 2);
  const page = PAGE37();
  const block = page.slice(page.indexOf("<!-- F09-SETTINGS-BEGIN"), page.indexOf("<!-- F09-SETTINGS-END"));
  assert.match(block, /O que o programa aprendeu/);
  assert.doesNotMatch(block, /<button|<input|<select/);
});
test("F09 settings: a failed request is one plain sentence", async () => {
  const h = harness();
  h.extra(async (path) => (path === "/api/learning" ? { status: 500, body: { erro: "Traceback C:\\x" } } : null));
  await settle();
  await h.el("btn-settings").emit("click");
  await settle();
  assert.equal(h.el("learn-text").textContent, "O programa não conseguiu consultar isso agora. Suas fotos e ajustes não mudam.");
  assert.equal(h.el("learn-fixes").textContent, "");
});

test("F09 seen: after 1.5 s on the bench, once per photo and revision, without touching Salvo", async () => {
  const srv = await bench09();
  const h = srv.h;
  assert.equal(srv.of("seen").length, 0, "not before the wait");
  const saved = h.el("save-state").textContent;
  const focus = h.focusLog.length;
  await h.tick();
  assert.equal(srv.of("seen").length, 1);
  assert.equal(srv.of("seen")[0].path, "/api/sessions/s/photos/p1/seen");
  assert.deepEqual(srv.of("seen")[0].body, { revision: 1 });
  assert.equal(h.el("save-state").textContent, saved);
  assert.equal(h.focusLog.length, focus);
  await stripGo(h, "p2");
  await settle();
  await h.tick();
  await stripGo(h, "p1");
  await settle();
  await h.tick();
  assert.deepEqual(srv.of("seen").map((c) => c.path.split("/")[5]), ["p1", "p2"]);
});
test("F09 seen: changing photo or leaving the bench before the time calls it off", async () => {
  const srv = await bench09();
  const h = srv.h;
  await stripGo(h, "p2");
  await settle();
  await h.tick();
  assert.deepEqual(srv.of("seen").map((c) => c.path.split("/")[5]), ["p2"]);
  const other = await bench09();
  await other.h.el("btn-view-grid").emit("click");
  await settle();
  await other.h.tick();
  assert.equal(other.of("seen").length, 0, "the grid is not the bench");
});
test("F09 seen: a hidden window does not count; showing it again starts the wait", async () => {
  const srv = await bench09();
  const h = srv.h;
  const show = async (state) => {
    h.doc.visibilityState = state;
    for (const fn of h.listeners.visibilitychange || []) fn({});
    await settle();
  };
  await show("hidden");
  await h.tick();
  assert.equal(srv.of("seen").length, 0);
  await show("visible");
  await h.tick();
  assert.equal(srv.of("seen").length, 1);
});
test("F09 seen: a failure is silent", async () => {
  for (const status of [404, 409, 500]) {
    const srv = await bench09({ seen: { status, body: { erro: "não" } } });
    await srv.h.tick();
    assert.equal(srv.of("seen").length, 1);
    assert.equal(srv.h.el("status-banner").textContent, "");
  }
});

test("F09 offer: nothing without one; with one it shows quietly in the overview", async () => {
  const none = await offered09({ offer: { disponivel: false, correcoes: 1, texto: "" } });
  assert.equal(none.of("offer").length >= 1, true);
  assert.equal(HIDDEN09(none.h, "ov-offer"), true);
  const srv = learn09();
  const h = srv.h;
  await settle();
  await goBench(h);
  const focus = h.focusLog.length;
  await h.el("btn-view-grid").emit("click");
  await settle();
  assert.equal(HIDDEN09(h, "ov-offer"), false);
  assert.equal(h.el("ov-offer-text").textContent, OFFER09.texto);
  assert.equal(h.focusLog.length, focus);
  assert.equal(srv.of("apply").length, 0);
  const page = PAGE37();
  assert.match(page, /id="ov-offer-text"[^>]*role="status"/);
});
test("F09 offer: asked after a saved adjustment, one question at a time", async () => {
  const srv = await bench09();
  const h = srv.h;
  const before = srv.of("offer").length;
  srv.hold.offer = deferred();
  h.el("ctrl-exposure").value = "0.5";
  await h.el("ctrl-exposure").emit("input");
  await h.el("ctrl-exposure").emit("change");
  await settle();
  assert.equal(srv.of("offer").length, before + 1);
  await h.el("btn-view-grid").emit("click");
  await settle();
  assert.equal(srv.of("offer").length, before + 1, "one on the way is enough");
});
test("F09 offer: Agora não hides until there are more corrections than before", async () => {
  const srv = await offered09();
  const h = srv.h;
  await h.el("btn-learn-later").emit("click");
  assert.equal(HIDDEN09(h, "ov-offer"), true);
  const again = async () => {
    await h.el("btn-view-photo").emit("click");
    await settle();
    await h.el("btn-view-grid").emit("click");
    await settle();
  };
  await again();
  assert.equal(HIDDEN09(h, "ov-offer"), true);
  srv.offer = { ...OFFER09, correcoes: 6 };
  await again();
  assert.equal(HIDDEN09(h, "ov-offer"), false);
});
test("F09 preview: up to four before and after pairs, focus on Cancelar, nothing applied", async () => {
  const many = { ...PLAN09, exemplos: ["p1", "p2", "p1", "p2", "p1"].map((id) => ({ id, controls: {} })) };
  const srv = await offered09({ preview: { status: 200, body: many } });
  const h = srv.h;
  const drafts = h.drafts.length;
  await h.el("btn-learn-view").emit("click");
  await settle();
  assert.equal(HIDDEN09(h, "learn-window"), false);
  assert.equal(h.doc.activeElement.id, "btn-learn-cancel");
  assert.equal(h.el("learn-examples").children.length, 4);
  assert.equal(h.drafts.length, drafts + 4);
  assert.match(h.drafts.at(-1).path, /\/api\/sessions\/s\/preview\/p2$/);
  assert.deepEqual(h.drafts.at(-1).body, { controls: {} });
  assert.equal(h.el("learn-window-text").textContent, "3 fotos vão mudar.");
  assert.equal(h.el("btn-learn-apply").textContent, "Refazer essas 3 fotos");
  assert.equal(h.el("btn-learn-apply").disabled, false);
  assert.equal(h.el("app-main").inert, true);
  assert.equal(srv.of("apply").length, 0);
});
test("F09 preview: Esc and Cancelar close, give the focus back, and keys act on nothing behind", async () => {
  const srv = await offered09();
  const h = srv.h;
  await h.el("btn-learn-view").emit("click");
  await settle();
  const calls = h.calls.length;
  await h.key("x");
  await h.key("e");
  assert.equal(h.calls.length, calls);
  await h.key("Tab", h.el("btn-learn-apply"));
  assert.equal(h.doc.activeElement.id, "btn-learn-cancel");
  await h.key("Escape", h.el("btn-learn-cancel"));
  assert.equal(HIDDEN09(h, "learn-window"), true);
  assert.equal(h.doc.activeElement.id, "btn-learn-view");
  assert.equal(HIDDEN09(h, "ov-offer"), false);
  assert.equal(h.revoked.length >= 4, true, "the pictures of the window are freed");
  await h.el("btn-learn-view").emit("click");
  await settle();
  await h.el("btn-learn-cancel").emit("click");
  assert.equal(HIDDEN09(h, "learn-window"), true);
  assert.equal(srv.of("apply").length, 0);
});
test("F09 apply: sends the plan once, takes the new state, says it and Desfazer stays", async () => {
  const srv = await offered09();
  const h = srv.h;
  await h.el("btn-learn-view").emit("click");
  await settle();
  srv.hold.apply = deferred();
  const first = h.el("btn-learn-apply").emit("click");
  await settle();
  assert.equal(h.el("btn-learn-apply").disabled, true);
  h.el("btn-learn-apply").emit("click");
  await settle();
  assert.equal(h.el("save-state").textContent, "Salvando…");
  srv.hold.apply.resolve();
  await first;
  await settle();
  assert.equal(srv.of("apply").length, 1);
  assert.deepEqual(srv.of("apply")[0].body, { plano: "plano-1" });
  assert.equal(HIDDEN09(h, "learn-window"), true);
  assert.equal(HIDDEN09(h, "ov-offer"), true);
  assert.equal(h.el("bulk-result-text").textContent, "3 fotos refeitas.");
  assert.equal(HIDDEN09(h, "btn-bulk-undo"), false);
  assert.equal(h.el("btn-undo").disabled, false);
  assert.equal(h.doc.activeElement.id, "ov-grid");
});
test("F09 apply: a 409 says why and closes the window; a refused preview too", async () => {
  const srv = await offered09({ apply: { status: 409, body: { erro: "As fotos mudaram." } } });
  const h = srv.h;
  await h.el("btn-learn-view").emit("click");
  await settle();
  await h.el("btn-learn-apply").emit("click");
  await settle();
  assert.equal(HIDDEN09(h, "learn-window"), true);
  assert.equal(HIDDEN09(h, "ov-offer"), true);
  assert.equal(h.el("status-banner").textContent, "As fotos mudaram.");
  const bad = await offered09({ preview: { status: 409, body: { erro: "Nada a refazer." } } });
  await bad.h.el("btn-learn-view").emit("click");
  await settle();
  assert.equal(HIDDEN09(bad.h, "learn-window"), true);
  assert.equal(bad.h.el("status-banner").textContent, "Nada a refazer.");
});
test("F09 preview: a picture that cannot be fetched is said in plain words", async () => {
  const srv = await offered09();
  const h = srv.h;
  h.mode("fail");
  await h.el("btn-learn-view").emit("click");
  await settle();
  assert.equal(HIDDEN09(h, "learn-window"), true);
  assert.match(h.el("status-banner").textContent, /^Não foi possível falar com o programa/);
});
test("F09 offer: another ensaio clears it, closes the window and late answers are ignored", async () => {
  const srv = await offered09();
  const h = srv.h;
  await h.el("btn-learn-view").emit("click");
  await settle();
  await h.el("btn-learn-cancel").emit("click");
  srv.offer = { disponivel: false, correcoes: 0, texto: "" };  /* the other one has none */
  h.data.summary = { can_undo: true };
  h.data.session_id = "outro";
  for (const fn of h.listeners.keydown || [])
    fn({ key: "z", ctrlKey: true, code: "", target: { tagName: "BODY" }, preventDefault() {} });
  await settle();
  assert.equal(HIDDEN09(h, "ov-offer"), true);
  assert.equal(h.el("ov-offer-text").textContent, "");

  const late = await bench09();
  late.hold.offer = deferred();
  await late.h.el("btn-view-grid").emit("click");
  await settle();
  const gate = late.hold.offer;
  delete late.hold.offer;
  late.offer = { disponivel: false, correcoes: 0, texto: "" };
  late.h.data.summary = { can_undo: true };
  late.h.data.session_id = "outro";
  for (const fn of late.h.listeners.keydown || [])
    fn({ key: "z", ctrlKey: true, code: "", target: { tagName: "BODY" }, preventDefault() {} });
  await settle();
  late.offer = { ...OFFER09 };  /* what the old question brings */
  gate.resolve();
  await settle();
  assert.equal(HIDDEN09(late.h, "ov-offer"), true);
});
test("F09 layout: the notice takes its own height from the grid and keeps one strong button", () => {
  const style = style37(".ov-offer");
  assert.equal(style.flex, "none");
  const page = PAGE37();
  const block = page.slice(page.indexOf("<!-- F09-OFFER-BEGIN"), page.indexOf("<!-- F09-OFFER-END"));
  assert.ok(page.indexOf("<!-- F09-OFFER-BEGIN") < page.indexOf('id="ov-grid"'));
  assert.doesNotMatch(block, /btn-primary/);
  assert.match(page, /id="btn-learn-apply" class="btn btn-primary/);
});
// F09-END

// F09-REPARO-BEGIN: the notice follows the state; big images of step 3 count as seen
const undo09 = async (h) => {
  for (const fn of h.listeners.keydown || [])
    fn({ key: "z", ctrlKey: true, code: "", target: { tagName: "BODY" }, preventDefault() {} });
  await settle();
};
test("F09 offer: asked again when the ensaio changes in the overview, and only then", async () => {
  const srv = await offered09();
  const h = srv.h;
  const before = srv.of("offer").length;
  h.data.summary = { can_undo: true };
  await undo09(h);
  assert.equal(srv.of("offer").length, before, "same state: no question");
  srv.offer = { disponivel: false, correcoes: 0, texto: "" };
  h.data.photos[1].recipe_revision_id = 9;
  h.data.summary = { can_undo: true };
  await undo09(h);
  assert.equal(srv.of("offer").length, before + 1);
  assert.equal(HIDDEN09(h, "ov-offer"), true);
});
test("F09 offer: a change while a question is on the way asks once more afterwards", async () => {
  const srv = await offered09();
  const h = srv.h;
  const before = srv.of("offer").length;
  srv.hold.offer = deferred();
  for (const revision of [9, 10, 11]) {
    h.data.photos[1].recipe_revision_id = revision;
    h.data.summary = { can_undo: true };
    await undo09(h);
  }
  assert.equal(srv.of("offer").length, before + 1, "one on the way at a time");
  const gate = srv.hold.offer;
  delete srv.hold.offer;
  gate.resolve();
  await settle();
  assert.equal(srv.of("offer").length, before + 2);
});
test("F09 seen: both big pictures of the comparison count after 1.5 s", async () => {
  const srv = learn09();
  const h = srv.h;
  await settle();
  await openCompare(h);
  assert.equal(srv.of("seen").length, 0, "not before the wait");
  await h.tick();
  assert.deepEqual(srv.of("seen").map((c) => c.path.split("/")[5]).sort(), ["p1", "p2"]);
  await h.tick();
  assert.equal(srv.of("seen").length, 2);
});
test("F09 seen: a comparison closed before the time counts nothing", async () => {
  const srv = learn09();
  const h = srv.h;
  await settle();
  await openCompare(h);
  await h.el("stacks-compare-close").emit("click");
  await h.tick();
  assert.equal(srv.of("seen").length, 0);
});
// F09-REPARO-END
test("F09 preview: Antes is the edit she has now, never the original photo", () => {
  const app = readStatic("app.js");
  const code = app.slice(app.indexOf("async function offerPreview"), app.indexOf("function learnLeave"));
  assert.match(code, /previewBlob\(photo, "after"\)/);
  assert.doesNotMatch(code, /previewBlob\(photo, "before"\)/);
});
