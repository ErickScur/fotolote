  /* F09-BEGIN: what the program learned from her (read only), the photo she saw on the bench
     and the offer to redo the photos she did not touch. Nothing is applied without her click. */
  const SEEN_MS = 1500;
  const LEARN_MAX_EXAMPLES = 4;
  const LEARN_FAILED = "O programa não conseguiu consultar isso agora. Suas fotos e ajustes não mudam.";
  const seenUi = { timers: new Map(), sent: new Set() };
  const learnUi = {
    offer: null, asking: null, asked: null, later: new Map(), away: false,
    seq: 0, settingsSeq: 0, plan: null, busy: false, urls: [],
  };

  /* The photos she is looking at large, with their pictures on the screen: the one on the
     bench, or the two sides of the comparison of similar photos. */
  function seenNow() {
    if (!state.sessionId || document.visibilityState === "hidden") return [];
    const shown = [];
    if (state.currentStep === 2 && !ovGridActive()) {
      const photo = currentPhoto();
      if (photo && slotPhoto.after === photo.id) shown.push(photo);
    } else if (state.currentStep === 3 && stacksUi.cmp.open) {
      CMP_SIDES.forEach(function (side) {
        const photo = photosMap()[stacksUi.cmp[side]];
        const loaded = photo ? photo.id + "|" + photo.recipe_revision_id : null;
        if (photo && stacksUi.cmp.loaded[side] === loaded) shown.push(photo);
      });
    }
    return shown.filter(function (photo) {
      return photo.readable && photo.recipe_revision_id;
    }).map(function (photo) {
      return {
        sid: state.sessionId, photoId: photo.id, revision: photo.recipe_revision_id,
        key: state.sessionId + "|" + photo.id + "|" + photo.recipe_revision_id,
      };
    });
  }

  /* Called whenever what is large on the screen may have changed: the same photo keeps its
     clock, one that left loses it. */
  function seenWatch() {
    const keys = seenNow().map(function (now) { return now.key; });
    seenUi.timers.forEach(function (timer, key) {
      if (keys.indexOf(key) >= 0) return;
      clearTimeout(timer);
      seenUi.timers.delete(key);
    });
    keys.forEach(function (key) {
      if (seenUi.sent.has(key) || seenUi.timers.has(key)) return;
      seenUi.timers.set(key, setTimeout(function seenSend() { seenReport(key); }, SEEN_MS));
    });
  }

  /* Sent apart from requestServer: it is not a save, and a failure is nobody's business. */
  function seenReport(key) {
    seenUi.timers.delete(key);
    const now = seenNow().find(function (entry) { return entry.key === key; });
    if (!now) return;
    if (f34.win || !byId("group-modal").classList.contains("hidden")) return;  /* covered */
    seenUi.sent.add(key);
    fetch("/api/sessions/" + encodeURIComponent(now.sid) + "/photos/"
      + encodeURIComponent(now.photoId) + "/seen", {
      method: "POST",
      headers: { "X-Fotolote-Token": authKey, "Content-Type": "application/json" },
      body: JSON.stringify({ revision: now.revision }),
    }).catch(function () { /* silent */ });
  }

  window.addEventListener("visibilitychange", seenWatch);

  async function learnSettingsLoad() {
    const seq = ++learnUi.settingsSeq;
    byId("learn-text").textContent = "Consultando…";
    byId("learn-fixes").textContent = "";
    let text = LEARN_FAILED;
    let fixes = "";
    try {
      const out = await requestServer("/api/learning", "GET");
      if (out && out.texto) {
        text = out.texto;
        fixes = out.correcoes || "";
      }
    } catch (_e) {
      /* the plain sentence stays */
    }
    if (seq !== learnUi.settingsSeq) return;
    byId("learn-text").textContent = text;
    byId("learn-fixes").textContent = fixes;
  }

  function offerRender() {
    const offer = learnUi.offer;
    const later = learnUi.later.get(state.sessionId);
    const show = Boolean(offer && offer.disponivel
      && (later === undefined || Number(offer.correcoes) > later));
    const box = byId("ov-offer");
    const changed = box.classList.contains("hidden") === show;
    box.classList.toggle("hidden", !show);
    saveSetText(byId("ov-offer-text"), show ? String(offer.texto || "") : "");
    if (changed && ovGridActive()) drawGrid();  /* the grid has another height now */
  }

  /* What the offer depends on; unchanged means there is nothing new to ask. */
  function offerSignature() {
    const photos = (state.data && state.data.photos) || [];
    return JSON.stringify([state.sessionId].concat(photos.map(function (p) {
      return [p.id, p.recipe_revision_id, Boolean(p.left_out), p.approval || null];
    })));
  }

  /* One question at a time. With a save on its way, the end of that save asks. */
  async function offerAsk() {
    const sid = state.sessionId;
    if (!sid || auto.pending || learnUi.asking === sid) return;
    learnUi.asking = sid;
    learnUi.asked = offerSignature();
    let offer = null;
    try {
      offer = await requestServer(ovBase() + "/learning/offer", "GET");
    } catch (_e) {
      /* no notice; the next change asks again */
    }
    if (learnUi.asking === sid) learnUi.asking = null;
    if (sid !== state.sessionId) return;
    if (offer) {
      learnUi.offer = offer;
      offerRender();
    }
    offerWatch();  /* it changed while the question was on the way */
  }

  /* The ensaio may have changed with the overview on the screen: leave out, Desfazer, a copy,
     an ensaio opened again. */
  function offerWatch() {
    if (state.currentStep !== 2 || !ovGridActive()) return;
    if (offerSignature() !== learnUi.asked) offerAsk();
  }

  /* Step 2 shows the grid or one photo: coming back to the grid asks again. */
  function offerViewShown(grid) {
    const back = grid && learnUi.away;
    learnUi.away = !grid;
    if (back) offerAsk();
  }

  function offerReset() {
    learnUi.offer = null;
    learnUi.asked = null;
    learnUi.away = false;
    offerRender();
  }

  function offerDrop() {
    learnUi.offer = null;
    offerRender();
  }

  function learnWindowClosed() {
    ++learnUi.seq;
    learnUi.plan = null;
    learnUi.urls.forEach(function (url) { URL.revokeObjectURL(url); });
    learnUi.urls = [];
    byId("learn-examples").replaceChildren();
  }

  function learnFigure(blob, words) {
    const figure = document.createElement("figure");
    const image = document.createElement("img");
    const url = URL.createObjectURL(blob);
    learnUi.urls.push(url);
    image.src = url;
    image.alt = words;
    const caption = document.createElement("figcaption");
    caption.textContent = words;
    figure.append(image, caption);
    return figure;
  }

  async function offerPreview() {
    const sid = state.sessionId;
    if (!sid || f34.win || learnUi.busy) return;
    learnWindowClosed();
    const seq = learnUi.seq;
    const stale = function () {
      return seq !== learnUi.seq || sid !== state.sessionId;
    };
    byId("learn-window-text").textContent = "Preparando os exemplos…";
    byId("btn-learn-apply").textContent = "Refazer essas fotos";
    byId("btn-learn-apply").disabled = true;
    f34Open("learn", "btn-learn-view");
    try {
      const out = await requestServer(ovBase() + "/learning/offer/preview", "POST", {});
      if (stale()) return;
      for (const example of (out.exemplos || []).slice(0, LEARN_MAX_EXAMPLES)) {
        const photo = photosMap()[example.id];
        if (!photo) continue;
        const pair = await Promise.all([
          previewBlob(photo, "after"),  /* the edit she has now */
          requestDraftBlob(example.id, example.controls),
        ]).catch(function (err) {
          if (err.said) return [];  /* refused: this example is left out, the offer stays */
          throw new Error(LOST_TEXT);  /* a failed fetch has no words of its own */
        });
        if (stale()) return;
        if (!pair[0] || !pair[1] || pair[1] === DRAFT_REPLACED) continue;
        const row = document.createElement("div");
        row.className = "learn-pair";
        row.append(learnFigure(pair[0], "Antes"), learnFigure(pair[1], "Depois"));
        byId("learn-examples").appendChild(row);
      }
      const count = Number(out.fotos) || 0;
      learnUi.plan = out.plano;
      byId("learn-window-text").textContent = out.texto || "";
      byId("btn-learn-apply").textContent = count === 1
        ? "Refazer essa foto" : "Refazer essas " + formatCount(count) + " fotos";
      byId("btn-learn-apply").disabled = !(count && out.plano);
    } catch (err) {
      if (stale()) return;
      learnLeave();
      offerDrop();
      byId("ov-grid").focus();
      showBanner(err.message);
    }
  }

  function learnLeave() {
    if (f34.win === "learn") f34Close();
  }

  async function offerApply() {
    const sid = state.sessionId;
    if (!sid || learnUi.busy || !learnUi.plan) return;
    learnUi.busy = true;
    byId("btn-learn-apply").disabled = true;
    try {
      const out = await requestServer(
        ovBase() + "/learning/offer/apply", "POST", { plano: learnUi.plan }
      );
      if (sid !== state.sessionId) return;
      learnLeave();
      offerDrop();
      if (out.state) ingestSessionState(out.state);
      ovShowResult(out.texto || "Fotos refeitas.", !out.mudadas);
      byId("ov-grid").focus();
    } catch (err) {
      if (sid !== state.sessionId) return;
      learnLeave();
      if (err.status === 409 || err.status === 400) {
        offerDrop();
        byId("ov-grid").focus();
      }
      showBanner(err.message);
    } finally {
      learnUi.busy = false;
    }
  }

  byId("btn-learn-view").addEventListener("click", offerPreview);
  byId("btn-learn-later").addEventListener("click", function () {
    if (learnUi.offer) learnUi.later.set(state.sessionId, Number(learnUi.offer.correcoes) || 0);
    offerRender();
    byId("ov-grid").focus();
  });
  byId("btn-learn-cancel").addEventListener("click", learnLeave);
  byId("btn-learn-apply").addEventListener("click", offerApply);
  /* F09-END */

