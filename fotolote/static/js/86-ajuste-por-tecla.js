  /* AJUSTE-TECLA-BEGIN: she corrects light and colour looking only at the photo (F52). With one
     photo the keys move its control, as a drag does; with several marked they pile up what
     will be added to each one, in a bar. Values here are the ones on the screen (Realces runs
     the other way in what is stored). */
  const NUDGE = [
    { key: "exposure_ev", id: "exposure", name: "Exposição", small: 0.1, big: 0.5, max: 3 },
    { key: "highlights", id: "highlights", name: "Realces", small: 5, big: 20, max: 100,
      stored: -100 },
    { key: "shadows", id: "shadows", name: "Sombras", small: 5, big: 20, max: 100 },
    { key: "whites", id: "whites", name: "Brancos", small: 5, big: 20, max: 100 },
    { key: "blacks", id: "blacks", name: "Pretos", small: 5, big: 20, max: 100 },
    { key: "contrast", id: "contrast", name: "Contraste", small: 5, big: 20, max: 100 },
    { key: "temperature", id: "temperature", name: "Temperatura", small: 5, big: 20, max: 100 },
    { key: "tint", id: "tint", name: "Matiz", small: 5, big: 20, max: 100 },
    { key: "vibrance", id: "vibrance", name: "Vibração", small: 5, big: 20, max: 100 },
  ];
  const NUDGE_STEPS = { "-": -1, _: -1, "=": 1, "+": 1 };
  const NUDGE_QUIET_MS = 300;
  const NUDGE_WHEEL_PX = 100;  /* a notch of the mouse is one step; a touchpad adds up to it */
  const NUDGE_WHEEL_MS = 150;  /* and never steps faster than she can follow */
  const SUM_ENTER_MS = 600;  /* an Enter pressed again right after applying is the same one */
  const SUM_UNKNOWN = "Não dá para saber se a soma entrou. "
    + "Confira as fotos antes de somar de novo.";
  const nudge = { at: 0, held: new Set(), timer: null, wheel: 0, wheelAt: 0 };
  const sum = {
    on: false, delta: {}, sig: "", ids: [], seq: 0, timer: null, job: null, reach: "",
    applying: false, drawn: null, unsure: null, enterHeld: false, enterUntil: 0,
  };

  function nudgeStored(control) {
    return control.stored || (control.key === "exposure_ev" ? 1 : 100);
  }

  function nudgeRound(value) {
    return Math.round(value * 10000) / 10000;
  }

  function nudgeClamp(value, max) {
    return Math.min(max, Math.max(-max, nudgeRound(value)));
  }

  /* Where the keys and the wheel work at all. */
  function nudgeAllowed() {
    return Boolean(state.data && state.sessionId) && state.currentStep === 2 && !stacksMode()
      && !crop.open && !loupe.open && !applyUi.busy
      && byId("group-modal").classList.contains("hidden");
  }

  function nudgeMark() {
    NUDGE.forEach(function (control, i) {
      ["lbl-", "ctrl-"].forEach(function (lead) {
        byId(lead + control.id).classList.toggle("ctrl-active", i === nudge.at);
      });
    });
  }

  /* The control the keys move stays in sight, name and slider, however the panel was scrolled. */
  function nudgeShow() {
    if (ovGridActive()) return;
    ["lbl-", "ctrl-"].forEach(function (lead) {
      const el = byId(lead + NUDGE[nudge.at].id);
      if (typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" });
    });
  }

  function nudgePick(way) {
    nudge.at = (nudge.at + way + NUDGE.length) % NUDGE.length;
    nudgeMark();
    const colour = ["temperature", "tint", "vibrance"].indexOf(NUDGE[nudge.at].id) >= 0;
    byId(colour ? "sec-color" : "sec-light").open = true;
    nudgeShow();
    if (sel.ids.size > 1 && sumReady()) {
      sumStart();
      sumRender();
    }
  }

  /* ---- one photo: the way of the drag (draft, then the autosave) ---- */
  function nudgePhoto(amount) {
    const control = NUDGE[nudge.at];
    const photo = currentPhoto();
    if (!photo || !photo.readable || byId("ctrl-" + control.id).disabled) return;
    const values = readSliders();
    const scale = nudgeStored(control);
    const now = values[control.key] * scale;
    const next = nudgeClamp(now + amount, control.max);
    if (next === nudgeRound(now)) return;  /* already at the end of the range */
    values[control.key] = nudgeRound(next / scale);
    populateSliders(values);
    autosaveTouch(control.key);
    scheduleDraftPreview();
    nudge.held.add(control.key);
  }

  /* The key came up (or the wheel rested): the same as letting go of the control. */
  function nudgeRelease() {
    if (nudge.timer) clearTimeout(nudge.timer);
    nudge.timer = null;
    if (!nudge.held.size) return;
    draftRelease();
    nudge.held.forEach(autosaveRelease);
    nudge.held.clear();
  }

  function nudgeBy(way, big) {
    nudgeShow();
    if (sel.ids.size > 1) {
      sumAdd(way, big);
    } else if (!ovGridActive()) {
      nudgePhoto(way * NUDGE[nudge.at][big ? "big" : "small"]);
    }
  }

  function nudgeWheel(ev) {
    if (!nudgeAllowed()) return;
    ev.preventDefault();
    /* Shift turns the wheel sideways on some systems. */
    const turned = Number(ev.deltaY) || Number(ev.deltaX) || 0;
    if (Date.now() - nudge.wheelAt < NUDGE_WHEEL_MS) return;  /* what came too soon is dropped */
    if (turned * nudge.wheel < 0) nudge.wheel = 0;
    nudge.wheel += turned * (ev.deltaMode === 1 ? 40 : 1);
    if (Math.abs(nudge.wheel) < NUDGE_WHEEL_PX) return;
    const way = nudge.wheel < 0 ? 1 : -1;
    nudge.wheel = 0;
    nudge.wheelAt = Date.now();
    nudgeBy(way, false);
    if (nudge.timer) clearTimeout(nudge.timer);
    nudge.timer = setTimeout(nudgeRelease, NUDGE_QUIET_MS);
  }

  /* ---- V: the light of the photo before, on the open one ---- */

  /* Out of the recording as she sees it: her last X may still be on its way. */
  function nudgeOut(photo) {
    const way = leftOutPending.get(photo.id);
    return way ? way.out : Boolean(photo.left_out);
  }

  function nudgePrevious(photo) {
    const group = state.data.groups.find(function (g) { return g.id === photo.group_id; });
    const ids = group ? group.member_ids : [];
    const map = photosMap();
    for (let i = ids.indexOf(photo.id) - 1; i >= 0; i -= 1) {
      const other = map[ids[i]];
      if (other && other.readable && !nudgeOut(other)) return other;
    }
    return null;
  }

  /* The controls of a photo as she left them, with the saves still on their way. */
  function nudgeLatest(photo) {
    return [auto.flying].concat(auto.waiting).reduce(function (controls, job) {
      return job && job.epoch === auto.epoch && job.photoId === photo.id
        ? autosaveMerge(controls, job.controls) : controls;
    }, photo.controls || {});
  }

  /* All at once, with no wait: what she presses next comes after it, on top of it. */
  function nudgeRepeat() {
    const photo = currentPhoto();
    if (!photo || !photo.readable) return;
    const before = nudgePrevious(photo);
    if (!before) {
      showBanner("Não há foto anterior neste grupo para repetir.");
      return;
    }
    const hold = autosaveSourceHold(before);  /* before the flush, which tries it again */
    if (hold) {
      showBanner(hold);
      return;
    }
    autosaveFlush();
    const saved = nudgeLatest(before);
    const values = { bw: Boolean(saved.bw) };
    NUDGE.forEach(function (control) { values[control.key] = Number(saved[control.key]) || 0; });
    populateSliders(values);
    scheduleDraftPreview();
    draftRelease();
    autosaveEnqueue(photo.id, autosaveMerge(autosaveTakeFailed(photo.id), values), "repetir");
    showBanner("Luz e cor da foto " + before.filename + " repetidas nesta.");
  }

  /* ---- several marked: the bar ---- */
  function sumSig() {
    return JSON.stringify([state.sessionId, state.currentStep, Array.from(sel.ids).sort()]);
  }

  function sumStart() {
    if (sum.on || sum.applying) return;
    sum.on = true;
    sum.delta = {};
    sum.ids = Array.from(sel.ids);
    sum.sig = sumSig();
    sum.job = null;
    sum.reach = "";
    sum.shown = state.selectedPhotoId;
  }

  function sumControls() {
    const controls = {};
    NUDGE.forEach(function (control) {
      const value = sum.delta[control.key];
      if (value) controls[control.key] = nudgeRound(value / nudgeStored(control));
    });
    return controls;
  }

  function sumWords() {
    const words = [];
    NUDGE.forEach(function (control, i) {
      const value = sum.delta[control.key] || 0;
      if (!value && i !== nudge.at) return;
      const number = control.key === "exposure_ev"
        ? value.toFixed(2).replace(".", ",") : String(value);
      words.push(control.name + " " + (value > 0 ? "+" : "") + (value ? number : "0"));
    });
    return "Somar às " + formatCount(sum.ids.length) + " marcadas: " + words.join(", ");
  }

  function sumRender() {
    byId("sum-bar").classList.toggle("hidden", !sum.on);
    if (!sum.on) return;
    byId("sum-text").textContent = sumWords();
    byId("sum-reach").textContent = sum.applying ? "Somando…" : sum.reach;
    byId("btn-sum-apply").disabled = sum.applying;
    byId("btn-sum-cancel").disabled = sum.applying;
  }

  /* Whether this photo shows what it will become: open, marked, with the bar holding a sum. */
  function sumShows(photo) {
    return sum.on && state.currentStep === 2 && !ovGridActive()
      && Boolean(photo && photo.readable) && sel.ids.has(photo.id) && sum.sig === sumSig()
      && Object.keys(sumControls()).length > 0;
  }

  /* Every draft of the open photo goes through here: actual plus difference. Nothing is saved. */
  function sumOver(controls) {
    const photo = currentPhoto();
    if (!sumShows(photo)) return controls;
    const added = sumControls();
    Object.keys(added).forEach(function (key) {
      controls[key] = nudgeClamp(controls[key] + added[key], key === "exposure_ev" ? 3 : 1);
    });
    sum.drawn = photo.id;
    return controls;
  }

  function sumDraw(full) {
    const photo = currentPhoto();
    if (!sumShows(photo)) return;
    const reqSeq = ++viewerRequestSeq;
    draftRun.lastSeq = reqSeq;
    draftRun.owed = null;
    draftRun.want = { photo: photo, controls: draftControls(), reqSeq: reqSeq };
    if (draftDebounceTimer) clearTimeout(draftDebounceTimer);
    /* MOTOR-LIGADO: a tap is drawn by the card; the complete picture comes once she stops. */
    if (motorMove() && !full) draftDrop();
    else draftSend(full);
  }

  /* Back to the saved picture of the photo that was showing the sum. */
  function sumUndraw() {
    const drawn = sum.drawn;
    sum.drawn = null;
    if (drawn && drawn === state.selectedPhotoId && !ovGridActive() && state.currentStep === 2) {
      refreshViewerImages();
    }
  }

  function sumClose() {
    if (sum.timer) clearTimeout(sum.timer);
    sum.timer = null;
    sum.on = false;
    sum.delta = {};
    sum.job = null;
    sum.seq += 1;
    sumRender();
  }

  function sumCancel() {
    if (!sum.on) return;
    sumClose();
    sumUndraw();
  }

  /* Called with every repaint of the selection: other marks, another ensaio or another step
     cancel what was piled up. What she confirmed with Enter goes all the same. */
  function sumSync() {
    if (!sum.on || sum.applying) return;
    if (sel.ids.size > 1 && !stacksMode() && sum.sig === sumSig()) return;
    const some = Object.keys(sumControls()).length > 0;
    sumCancel();
    if (some) showBanner("Soma cancelada.");
  }

  function sumPath(action) {
    return "/api/sessions/" + encodeURIComponent(state.sessionId) + "/selection/" + action;
  }

  /* What is piled up now, as it goes to the program. */
  function sumRequest() {
    return {
      seq: sum.seq,
      path: sumPath("preview-apply"),
      body: { source_ids: sum.ids.slice(), controls: sumControls(), modo: "somar" },
    };
  }

  /* The reach of `request`. `queued`: asked from inside the line of the saves. */
  function sumAsk(queued, request) {
    if (sum.timer) clearTimeout(sum.timer);
    sum.timer = null;
    const seq = request.seq;
    const job = { seq: seq, plan: null, done: -1 };
    job.run = (async function () {
      if (!queued) await autosaveIdle();
      job.done = saveUi.done;  /* what she saves after this makes the plan old */
      const res = await requestServer(
        request.path, "POST", request.body, queued ? { queued: true } : undefined
      );
      job.plan = res.plano;
      if (sum.on && seq === sum.seq) {
        sum.reach = res.texto || "";
        sumRender();
      }
      return job;
    })();
    job.run.catch(function (err) {
      if (sum.job === job) sum.job = null;
      if (sum.on && seq === sum.seq) {
        sum.reach = err.message;
        sumRender();
      }
    });
    if (seq === sum.seq) sum.job = job;
    return job.run;
  }

  function sumPause() {
    sum.timer = null;
    if (!sum.on || sum.applying || !Object.keys(sumControls()).length) return;
    sumDraw(true);
    sumAsk(false, sumRequest()).catch(function () { /* said in the bar */ });
  }

  /* What is piled up changed: the old reach says nothing about it. */
  function sumChanged() {
    sum.seq += 1;
    sum.job = null;
    const some = Object.keys(sumControls()).length > 0;
    sum.reach = some ? "Conferindo…" : "";
    if (sum.timer) clearTimeout(sum.timer);
    sum.timer = some ? setTimeout(sumPause, NUDGE_QUIET_MS) : null;
    sumRender();
  }

  function sumAdd(way, big) {
    if (sum.applying || !sumReady()) return;
    sumStart();
    const control = NUDGE[nudge.at];
    const now = sum.delta[control.key] || 0;
    sum.delta[control.key] = nudgeClamp(now + way * control[big ? "big" : "small"], control.max);
    const shown = sum.drawn;
    sumChanged();
    if (sumShows(currentPhoto())) sumDraw(false);
    else if (shown) sumUndraw();  /* back to zero: the saved picture again */
  }

  /* What each photo has and what it should have once the sum is written. */
  function sumExpected(ids, added) {
    const map = photosMap();
    return ids.filter(function (id) { return map[id] && map[id].readable; }).map(function (id) {
      const controls = map[id].controls || {};
      const after = {};
      let changes = false;
      Object.keys(added).forEach(function (key) {
        const now = Number(controls[key]) || 0;
        after[key] = nudgeClamp(now + added[key], key === "exposure_ev" ? 3 : 1);
        if (Math.abs(after[key] - now) > 0.0005) changes = true;
      });
      return { id: id, revision: map[id].recipe_revision_id, after: after, changes: changes };
    }).filter(function (photo) { return photo.changes; });
  }

  function sumVerdict(expected) {
    const map = photosMap();
    const entered = expected.some(function (photo) {
      const now = map[photo.id];
      return now && now.recipe_revision_id !== photo.revision
        && Object.keys(photo.after).every(function (key) {
          return Math.abs((Number((now.controls || {})[key]) || 0) - photo.after[key]) < 0.0005;
        });
    });
    if (entered) return "A soma entrou: as fotos já estão ajustadas. Ctrl+Z desfaz.";
    const same = expected.every(function (photo) {
      return map[photo.id] && map[photo.id].recipe_revision_id === photo.revision;
    });
    return same ? "A soma não entrou: nada mudou. Se quiser, faça de novo." : SUM_UNKNOWN;
  }

  /* An apply that got no answer: the ensaio is read again, and only then she adds again. */
  async function sumCheck() {
    const check = sum.unsure;
    if (!check || check.running) return;
    check.running = true;
    if (check.sid === state.sessionId) {
      try {
        await saveReload(check.sid);
      } catch (_e) {
        check.running = false;
        showBanner("Ainda não dá para saber se a soma entrou. Confira se o programa continua "
          + "aberto antes de somar de novo.");
        return;
      }
    }
    sum.unsure = null;
    if (check.sid !== state.sessionId) return;
    /* Known now: the lost request is not one more thing to save. */
    saveUi.failed = saveUi.failed.filter(function (job) { return job.path !== check.path; });
    saveRender();
    showBanner(sumVerdict(check.expected));
  }

  function sumReady() {
    if (!sum.unsure) return true;
    sumCheck();
    return false;
  }

  /* Enter: one apply, in its turn after what she did before, so a Ctrl+Z after it undoes it.
     Photos, differences and ensaio are the ones of this moment, whatever she does next. */
  async function sumApply() {
    if (!sum.on || sum.applying) return;
    if (!Object.keys(sumControls()).length) {
      showBanner("Nada para somar: a mudança está em zero.");
      return;
    }
    if (ov.busy) {
      showBanner("Aguarde o programa terminar a outra ação e aperte Enter de novo.");
      return;
    }
    autosaveFlush();
    const sid = state.sessionId;
    const path = sumPath("apply");
    const request = sumRequest();
    const body = Object.assign({}, request.body);
    let asked = sum.job;
    if (asked && asked.plan && asked.done === saveUi.done) body.plano = asked.plan;
    let sent = null;
    sum.applying = true;
    if (sum.timer) clearTimeout(sum.timer);
    sum.timer = null;
    ovSetBusy(true);
    sumRender();
    const job = lineAdd({ path: path, body: body });
    const mark = lineLast = { done: false, failed: false };
    try {
      await autosaveAfter(async function () {
        try {
          if (asked) await asked.run.catch(function () { asked = null; });
          if (!asked || asked.done !== saveUi.done) asked = await sumAsk(true, request);
          if (!lineTake(job)) return;  /* the closing page sent it */
          body.plano = asked.plan;
          sent = sumExpected(body.source_ids, body.controls);
          const res = await requestServer(path, "POST", body, lineKept(body));
          sumApplied(sid, res);
        } catch (err) {
          lineTake(job);
          mark.failed = !err.saved;
          throw err;
        } finally {
          mark.done = true;
        }
      });
    } catch (err) {
      await sumFailed(sid, err, path, sent);
    } finally {
      sum.applying = false;
      ovSetBusy(false);
      sumRender();
    }
  }

  function sumApplied(sid, res) {
    if (sid !== state.sessionId) return;
    sumClose();
    sum.drawn = null;  /* the answer brings the picture that counts */
    sum.enterUntil = Date.now() + SUM_ENTER_MS;
    ovShowResult(ovMovedText(res, res.texto || "Fotos ajustadas."), !res.alteradas);
    if (res.state) {
      const touched = auto.touched;  /* a control she is holding now stays hers */
      ingestSessionState(res.state);
      auto.touched = touched;
    }
  }

  /* A refusal wrote nothing: the bar stays and shows the reach again; applying is her call.
     `sent`, when the apply itself left and got no answer, is what to look for. */
  async function sumFailed(sid, err, path, sent) {
    if (sid !== state.sessionId) return;
    showBanner(err.message);
    const lost = Boolean(sent) && !err.saved && !(err.status >= 400 && err.status < 500);
    if (err.saved || lost || sum.sig !== sumSig()) sumCancel();
    if (lost) {
      sum.unsure = { sid: sid, path: path, expected: sent, running: false };
      await sumCheck();
      return;
    }
    if (!sum.on) return;
    sum.job = null;
    sum.seq += 1;
    sum.reach = "Conferindo…";
    sumAsk(false, sumRequest()).catch(function () { /* said in the bar */ });
  }

  /* ---- the keyboard ---- */

  /* Enter and Esc belong to the bar while it is open. True when dealt with here. */
  function sumKey(ev) {
    /* The Enter the bar took stays taken until the key comes up. */
    if (ev.key === "Enter" && !isTextEntry(ev.target)
        && (sum.enterHeld || Date.now() < sum.enterUntil)) {
      sum.enterHeld = true;
      ev.preventDefault();
      return true;
    }
    if (!sum.on || (ev.key !== "Enter" && ev.key !== "Escape")) return false;
    /* IGUALAR: its Enter opens its own question, which drops the sum. */
    if (ev.key === "Enter" && ev.target === byId("btn-even")) return false;
    if (ev.ctrlKey || ev.metaKey || ev.altKey || !nudgeAllowed() || isTextEntry(ev.target)) {
      return false;
    }
    /* On its own buttons the key does what the button says. */
    const own = ev.target === byId("btn-sum-apply") || ev.target === byId("btn-sum-cancel");
    if (ev.key === "Enter") sum.enterHeld = true;
    if (ev.key === "Enter" && own) return true;
    ev.preventDefault();
    if (ev.repeat) return true;  /* a key held down counts once */
    if (ev.key === "Enter") sumApply();
    else if (!sum.applying) sumCancel();
    return true;
  }

  function nudgeKey(ev, tag) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || tag === "select" || !nudgeAllowed()) return false;
    const key = String(ev.key || "");
    const several = sel.ids.size > 1;
    if (ovGridActive() && !several) return false;
    if (key === "," || key === ".") {
      ev.preventDefault();
      nudgePick(key === "." ? 1 : -1);
    } else if (Object.prototype.hasOwnProperty.call(NUDGE_STEPS, key)) {
      ev.preventDefault();
      nudgeBy(NUDGE_STEPS[key], Boolean(ev.shiftKey));
    } else if (key.toLowerCase() === "v" && !ovGridActive()) {
      ev.preventDefault();
      if (ev.repeat) return true;
      if (several) showBanner("V repete a luz numa foto só. Desmarque as outras antes.");
      else nudgeRepeat();
    } else {
      return false;
    }
    return true;
  }

  window.addEventListener("keyup", function (ev) {
    if (ev.key === "Enter") sum.enterHeld = false;
    nudgeRelease();
  });
  window.addEventListener("blur", function () {
    sum.enterHeld = false;
    nudgeRelease();
  });
  byId("btn-sum-apply").addEventListener("click", sumApply);
  byId("btn-sum-cancel").addEventListener("click", sumCancel);
  nudgeMark();
  sumRender();
  /* AJUSTE-TECLA-END */
