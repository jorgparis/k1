/* "Un, deux, trois, soleil" — two-robot / child playground game on Web Bluetooth.
 *
 * Safety invariants baked into this file:
 *   - Only six frame types can ever leave sendFrame: 0x01 (forward locomotion),
 *     0x17 (action), 0x19 (audio), 0x0c (end-of-walk / emergency stop / disconnect),
 *     0x0f (read state, only when idle on taskChain) and 0xe2 (card folder list).
 *     The posture toggle command is refused by an explicit allowlist and never
 *     constructed.
 *   - Lock order is always global audioChain (outer) -> per-link taskChain
 *     (inner). Silent scripts and directory/state reads never take audioChain;
 *     sounding scripts and speech always hold audioChain so two voices/tags
 *     never overlap and speech never overlaps a stunt on the same robot.
 *   - Never interrupt a running stunt: a caught player's move finishes. A
 *     forward walk ends with its own 0x0c + settle; the red emergency button
 *     sends 0x0c immediately and blocks all motion until the user visually
 *     confirms the robot is still and presses btnReady.
 *   - On a progress timeout or a failed GATT write, mark that link
 *     needsReconnect, stop the game, and send NOTHING else automatically (not
 *     even a stop frame) until that link has been freshly reconnected.
 *   - Secret extra pause before the point is a local variable inside
 *     chantSequenceLocked: never put in state, DOM, or pre-reveal logs.
 *   - Phone audio (phoneSoundMode): "sync" (default) plays the SAME embedded MP3
 *     on both the robot speaker and the phone speaker simultaneously, with
 *     sample-accurate Web Audio scheduling and a tunable offset; "robot" uses
 *     robot speakers only; "phone" uses phone speakers only (robots run fc fc
 *     silent paths and never receive 0x19). audioChain is held until ALL active
 *     outputs finish, so two different sounds never overlap.
 */
(function () {
  "use strict";

  var DATA = window.K1_DATA;
  var F = window.K1Frames;
  if (!DATA || !F) return;

  var LS_KEY = "k1.soleil.clocks.v1";
  var FOLDERS = ["SpeAction", "11", "02"];
  var ALLOWED_TX = { 1: true, 23: true, 25: true, 12: true, 15: true, 226: true };  // 01,17,19,0c,0f,e2
  var WALK_DEFAULTS = {
    burstMs: 2000,
    settleMs: 1200,
    maxBurstsPerRound: 1,
    gainPerBurst: 0.20,
    maxBurstsPerGame: 24
  };
  var KEEP_REHEARSAL = true;
  void KEEP_REHEARSAL;
  var SILENT_WAV_URI = "data:audio/wav;base64,UklGRqQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==";

  function $(id) { return document.getElementById(id); }
  function now() { return Date.now(); }

  function describe(err) {
    if (!err) return "erreur inconnue";
    if (err.message) return String(err.message);
    return String(err);
  }

  function makeError(message, kind) {
    var e = new Error(message);
    e.k1Kind = kind || "error";
    return e;
  }
  function abortError() { return makeError("arrêt demandé", "abort"); }
  function softStopSignal() { return makeError("fin propre demandée", "softstop"); }
  function isAbortLike(err) {
    return !!(err && (err.k1Kind === "abort" || err.k1Kind === "softstop"));
  }

  function escHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function pad2(n) { return n < 10 ? "0" + n : String(n); }
  function stamp() {
    var d = new Date();
    return pad2(d.getHours()) + ":" + pad2(d.getMinutes()) + ":" + pad2(d.getSeconds());
  }

  function loadClocks() {
    try {
      var ls = window.localStorage || localStorage;
      var raw = ls.getItem(LS_KEY);
      if (!raw) return {};
      var obj = JSON.parse(raw);
      var clean = {};
      if (obj && typeof obj === "object") {
        Object.keys(obj).forEach(function (k) {
          var v = Number(obj[k]);
          if (isFinite(v) && v > 0.05 && v < 120) clean[k] = v;
        });
      }
      return clean;
    } catch (e) {
      return {};
    }
  }

  function saveClocks() {
    try {
      var ls = window.localStorage || localStorage;
      ls.setItem(LS_KEY, JSON.stringify(state.measuredClocks));
    } catch (e) { /* private mode / file origin: memory only */ }
  }

  function makeLink(tag) {
    return {
      tag: tag,
      role: tag === "A" ? "soleil" : "mover",
      device: null,
      server: null,
      char: null,
      connected: false,
      simulated: false,
      simAutoStand: 1,
      simMissing: [],
      simTimers: [],
      simActionCount: 0,
      stream: { remainder: null },
      action: null,
      walking: false,
      speaking: false,
      speechPending: 0,
      writeChain: Promise.resolve(),
      taskChain: Promise.resolve(),
      needsReconnect: false,
      aborted: false,
      autoStand: undefined,
      state: null,
      stateAt: 0,
      dirCollect: null,
      folderCache: {},
      lastChant: null,
      chantCount: 0
    };
  }

  var state = {
    links: { A: makeLink("A"), B: makeLink("B") },
    audioChain: Promise.resolve(),
    manualBusy: false,
    manualSeq: 0,
    gameRunning: false,
    gameSeq: 0,
    runId: 0,
    abort: false,
    blocked: false,
    softStop: false,
    needsReconnect: false,
    activeMode: "show",
    round: 0,
    maxRounds: 0,
    awayToggle: false,
    pointToggle: false,
    pos: { child: 0, B: 0 },
    verdictResolve: null,
    verdictTimer: null,
    measuredClocks: loadClocks(),
    rng: Math.random,
    logLines: [],
    lastResult: null,
    lastTimeout: null,
    wake: null,
    phoneSoundLog: [],
    phoneLive: [],
    phoneMediaUnlocked: false,
    phoneAudioCtxReady: false,
    phoneFxPending: false,
    phoneSpeakPending: false,
    runDeadlineMs: null,
    runClockTimer: null,
    childRunCtrl: null,
    childRunWanted: false,
    childRunOpen: false,
    walkBurstsTotal: 0
  };

  function isRehearse() {
    try { return !!($("chkRehearse") && $("chkRehearse").checked); } catch (e) { return false; }
  }
  function isSim(link) { return link.simulated || isRehearse(); }
  function isLinkUp(link) { return !!(link.connected || link.simulated); }
  function tagOf(link) { return "[" + link.tag + "] "; }
  function otherLink(link) { return link === state.links.A ? state.links.B : state.links.A; }

  function syncFlags() {
    state.needsReconnect = !!(state.links.A.needsReconnect || state.links.B.needsReconnect);
  }

  // ---------------------------------------------------------------- logging
  function log(msg, kind) {
    var line = stamp() + " " + msg;
    state.logLines.push(line);
    if (state.logLines.length > 800) state.logLines.splice(0, state.logLines.length - 800);
    try {
      var box = $("log");
      if (box) {
        var el = document.createElement("div");
        el.className = "entry " + (kind || "info");
        el.textContent = line;
        box.appendChild(el);
        while (box.childElementCount > 500 && box.firstChild) box.removeChild(box.firstChild);
        box.scrollTop = box.scrollHeight;
      }
    } catch (e) { /* headless tests */ }
  }

  function getLogText() { return state.logLines.join("\n"); }

  // ------------------------------------------------------------------- locks
  // chainOn(holder, prop, fn): serializes fn onto a promise chain; rejections do
  // not poison the chain for later callers, while fn's caller gets fn's result.
  function chainOn(holder, prop, fn) {
    var run = function () { return fn(); };
    var p = holder[prop].then(run, run);
    holder[prop] = p.then(function () {}, function () {});
    return p;
  }
  function withAudio(fn) { return chainOn(state, "audioChain", fn); }

  // ------------------------------------------------------------- paths/clocks
  function isSilentPath(path) {
    return DATA.silentPaths.indexOf(path) !== -1;
  }

  function clockFor(path) {
    var m = state.measuredClocks[path];
    if (typeof m === "number" && isFinite(m) && m > 0.02 && m < 120) return m;
    var meta = DATA.scriptsByPath[path];
    if (!meta && DATA.finale && path === DATA.finale.path) meta = DATA.finale;
    var sec = meta ? Number(meta.seconds) : NaN;
    return (isFinite(sec) && sec > 0) ? sec : 0.6;
  }

  function effectiveTimeoutS(pathOrClock) {
    var clock = typeof pathOrClock === "number" ? pathOrClock : clockFor(pathOrClock);
    var t = DATA.timing;
    return Math.max(clock * Number(t.timeoutFactor) + Number(t.timeoutPadS),
                    Number(t.minTimeoutS));
  }

  function clipEntry(clipId) {
    var id = String(clipId);
    var c = DATA.clips[id];
    if (!c) throw new Error("clip audio inconnu : " + clipId);
    var out = { id: id };
    Object.keys(c).forEach(function (k) { out[k] = c[k]; });
    return out;
  }

  function voiceMode() {
    var el = $("phoneSoundMode");
    var v = el && el.value ? el.value : "sync";
    return v === "robot" || v === "phone" ? v : "sync";
  }

  function pointAudioClipId(side) {
    var t = DATA.tags && DATA.tags[side];
    return t && t.slot !== undefined ? String(t.slot) : (side === "left" ? "92" : "93");
  }

  function pick(arr) {
    if (!arr || !arr.length) return null;
    return arr[Math.floor(state.rng() * arr.length) % arr.length];
  }

  function randRange(lo, hi) {
    var a = Number(lo), b = Number(hi);
    if (!isFinite(a)) a = 0;
    if (!isFinite(b)) b = a;
    return a + (b - a) * state.rng();
  }

  // Pure mover planner: NEVER receives extraPause or the sampled blind window.
  // Returns only kind/path/label/gain/startDelay/clock.
  function planMoverMove(chantSec, difficulty, rng) {
    var rand = typeof rng === "function" ? rng : Math.random;
    var diff = difficulty === "facile" || difficulty === "difficile" ? difficulty : "normal";
    var chant = isFinite(Number(chantSec)) && Number(chantSec) > 0 ? Number(chantSec) : 1.2;
    var t = DATA.timing;

    var quickProb = diff === "facile" ? 0.65 : diff === "difficile" ? 0.35 : 0.5;
    var kind = rand() < quickProb ? "quick" : "pose";
    var path, label, gain;
    if (kind === "quick") {
      var side = rand() < 0.5 ? "left" : "right";
      path = DATA.scripts["soleil scan " + side];
      label = "coup d'œil " + (side === "left" ? "gauche" : "droit");
      var qlo = Number(t.quickGainMin), qhi = Number(t.quickGainMax);
      gain = qlo + (qhi - qlo) * rand();
    } else {
      var keys = ["Tilt Left", "Tilt Right", "Cross Arms"];
      var key = keys[Math.floor(rand() * keys.length) % keys.length];
      path = DATA.silentClones[key];
      label = "pose " + key;
      var plo = Number(t.cleanGainMin), phi = Number(t.cleanGainMax);
      gain = plo + (phi - plo) * rand();
    }

    var delay;
    var u = rand();
    if (diff === "facile") {
      delay = 0.05 + 0.75 * u;                       // starts early during the chant
    } else if (diff === "normal") {
      delay = 0.3 + Math.max(0.2, chant * 0.7) * u;   // partway through the chant
    } else {
      // Gambles on starting right as the chant ends; caught if the pause is short.
      delay = Math.max(0, chant + Number(t.chantTailPadS) + (u * 1.0 - 0.15));
    }

    return {
      kind: kind,
      path: path,
      label: label,
      gain: Math.round(gain * 1000) / 1000,
      startDelay: Math.round(Math.max(0, delay) * 1000) / 1000,
      clock: clockFor(path)
    };
  }

  // ------------------------------------------------------- pure state helpers
  function parseStateData(data) {
    if (!data || data.length < 8) return null;
    return {
      battery: data[1],
      volume: data[2],
      progress: data[3],
      autoStand: data[4],
      autoTurn: data[5],
      autoPose: data[6],
      autoOff: data[7]
    };
  }

  function missingFromList(required, receivedNames) {
    var present = {};
    (receivedNames || []).forEach(function (n) {
      var s = String(n).replace(/\u0000+$/, "");
      if (s === "." || s === "..") return;
      present[s.toLowerCase()] = true;
    });
    return (required || []).filter(function (f) {
      return !present[String(f).toLowerCase()];
    });
  }

  // ------------------------------------------------------------- sleep/abort
  function sleepMs(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, Math.max(0, ms)); });
  }

  // Sleep for ms, rejecting with abortError as soon as state.abort becomes true.
  // An optional shouldStop predicate cuts the wait short cleanly (no abort).
  // softStop deliberately does NOT interrupt: the current speech/stunt finishes.
  function sleepCancellable(ms, shouldStop) {
    var deadline = now() + Math.max(0, ms);
    return new Promise(function (resolve, reject) {
      function tick() {
        if (state.abort) { reject(abortError()); return; }
        if (shouldStop && shouldStop()) { resolve(); return; }
        var left = deadline - now();
        if (left <= 0) { resolve(); return; }
        setTimeout(tick, Math.min(40, left));
      }
      tick();
    });
  }

  function sleepUntil(targetMs) {
    return sleepCancellable(Math.max(0, targetMs - now()));
  }

  function checkRunnable(link) {
    if (state.abort || link.aborted) throw abortError();
    if (state.blocked) throw new Error("mouvements bloqués : appuyez sur « Robot immobile — réarmer » après avoir vérifié le robot");
    if (link.needsReconnect) throw new Error("reconnexion Bluetooth obligatoire sur " + link.tag + " avant toute commande");
    if (!isLinkUp(link) && !isSim(link)) throw new Error("robot " + link.tag + " non connecté");
  }

  // ------------------------------------------------------------- GATT writes
  function sendFrame(link, type, payload, label) {
    var frame;
    try {
      frame = F.encode(type, payload);
    } catch (err) {
      return Promise.reject(err);
    }
    if (!ALLOWED_TX[frame[3]]) {
      log(tagOf(link) + "trame REFUSÉE par la liste blanche : type 0x" + frame[3].toString(16), "bad");
      return Promise.reject(new Error("frame type refused by soleil allowlist: 0x" + frame[3].toString(16)));
    }

    if (isSim(link)) {
      log(tagOf(link) + "(simulation) → " + (label || type) + "  " + F.hex(frame), "tx");
      link.simTxCount = (link.simTxCount || 0) + 1;
      return Promise.resolve();
    }

    var writeOne = function () { return writeNow(link, frame, label); };
    var next = link.writeChain.then(writeOne, writeOne);
    link.writeChain = next.then(function () {}, function () {});
    return next.then(function (v) {
      return v;
    }, function (err) {
      // A failed GATT write during motion/speech means we cannot know what the
      // robot is doing. Stop the game and require a fresh GATT connection.
      if (!state.abort) {
        link.needsReconnect = true;
        state.softStop = true;
        syncFlags();
        log(tagOf(link) + "écriture Bluetooth échouée (" + describe(err) +
            ") — arrêt du jeu, reconnexion obligatoire ; aucune autre trame envoyée.", "bad");
      }
      throw err;
    });
  }

  function writeNow(link, frame, label) {
    if (!link.connected || !link.char) return Promise.reject(new Error("liaison non connectée"));
    var props = link.char.properties || {};
    if (!props.writeWithoutResponse && !props.write) {
      return Promise.reject(new Error("caractéristique non accessible en écriture"));
    }

    var attempts = 0;
    var prefix = tagOf(link) + "→ " + (label || "trame");

    function retryable(err) {
      if (/already in progress/i.test(describe(err)) && attempts < 4) {
        attempts += 1;
        return sleepMs(180).then(function () { return run(); });
      }
      throw err;
    }

    function withResponse(note) {
      return link.char.writeValueWithResponse(frame).then(function () {
        log(prefix + "  " + F.hex(frame) + " (with response" + (note ? "; " + note : "") + ")", "tx");
      }).catch(retryable);
    }

    function withoutResponse() {
      return link.char.writeValueWithoutResponse(frame).then(function () {
        log(prefix + "  " + F.hex(frame), "tx");
      }).catch(function (first) {
        if (/already in progress/i.test(describe(first))) return retryable(first);
        return withResponse("no-response refused: " + describe(first));
      });
    }

    function run() {
      if ($("chkWithResponse") && $("chkWithResponse").checked) return withResponse("forced");
      return withoutResponse();
    }

    return run();
  }

  // ------------------------------------------------------------ notifications
  function onValue(link, event) {
    var view = event.target.value;
    var chunk = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
    var frames = F.splitStream(link.stream, chunk);
    for (var i = 0; i < frames.length; i++) {
      var pkt = F.parse(frames[i]);
      if (!pkt) continue;
      if (!pkt.valid) {
        log(tagOf(link) + "← checksum invalide  " + F.hex(frames[i]), "warn");
        continue;
      }
      if (pkt.type === 0x17 && pkt.data.length === 1) {
        handleProgress(link, pkt.data[0]);
      } else if (pkt.type === 0x0f) {
        handleStatePacket(link, pkt.data);
      } else if (pkt.type === 0xe2) {
        var name = F.text(pkt.data).replace(/\u0000+$/, "");
        if (link.dirCollect) {
          link.dirCollect.items.push(name);
          link.dirCollect.lastAt = now();
        }
      } else if (pkt.type === 0xfa) {
        if (link.dirCollect) {
          link.dirCollect.done = true;
          link.dirCollect.faAt = now();
          link.dirCollect.lastAt = now();
        }
      } else {
        log(tagOf(link) + "← type 0x" + pkt.type.toString(16) + " " + F.hex(pkt.data), "rx");
      }
    }
  }

  function handleStatePacket(link, data) {
    var st = parseStateData(data);
    if (!st) return;
    link.state = st;
    link.stateAt = now();
    link.autoStand = st.autoStand;
    log(tagOf(link) + "état : batterie " + st.battery + " %, volume " + st.volume +
        ", autoStand=" + st.autoStand + ", autoTurn=" + st.autoTurn +
        ", autoPose=" + st.autoPose, "rx");
    renderAutoStand();
    renderStatus();
  }

  function handleProgress(link, pct) {
    var a = link.action;
    var tag = tagOf(link);
    if (!a || a.done || a.cancelled) {
      log(tag + "progression " + pct + " % sans mouvement actif (ignorée)", "warn");
      return;
    }
    a.packets += 1;
    if (pct >= 100) {
      if (a.started) {
        a.done = true;
        a.doneAt = now();
        a.peak = 100;
        a.fwMs = a.doneAt - (a.sentAt || a.t0);
        log(tag + a.name + " → 100 % après " + (a.fwMs / 1000).toFixed(2) +
            " s (" + a.packets + " paquets)", "ok");
      } else {
        // Unprovoked 100 (late packet of a previous move): never finish on it.
        log(tag + "100 % prématuré ignoré pour " + a.name + " (aucun paquet de départ)", "warn");
      }
      return;
    }
    a.started = true;
    a.moved = true;
    if (a.first === null) a.first = pct;
    a.peak = a.peak === null ? pct : Math.max(a.peak, pct);
    if (pct >= a.lastLogged + 25) {
      a.lastLogged = pct;
      log(tag + "  " + a.name + " " + pct + " %", "progress");
    }
  }

  // ------------------------------------------------------- low-level actions
  function recordClock(path, seconds) {
    if (!(seconds > 0.05 && seconds < 120)) return;
    var rounded = Math.round(seconds * 1000) / 1000;
    state.measuredClocks[path] = rounded;
    saveClocks();
    renderCalTable();
  }

  function clearSimActionTimers(act) {
    if (!act || !act.timers) return;
    act.timers.forEach(function (id) { clearTimeout(id); });
    act.timers = [];
  }

  function rawAction(link, path, opts) {
    opts = opts || {};
    try {
      checkRunnable(link);
      if (opts.attempt && (opts.attempt.cancelled || opts.attempt.roundOver)) {
        return Promise.resolve({ skipped: true, outcome: "cancelled-before-start" });
      }
    } catch (err) {
      return Promise.reject(err);
    }

    var clock = clockFor(path);
    var timeoutS = effectiveTimeoutS(clock);
    var name = path.split("/").pop();
    var act = {
      name: name,
      path: path,
      started: false,
      moved: false,
      done: false,
      cancelled: false,
      packets: 0,
      peak: null,
      first: null,
      lastLogged: -10,
      t0: now(),
      sentAt: null,
      doneAt: null,
      fwMs: null,
      warned: false,
      timers: []
    };
    link.action = act;
    if (opts.attempt) opts.attempt.action = act;

    var exec;
    var preDelay = Number(opts.delayBeforeSendMs);
    if (!isFinite(preDelay) || preDelay <= 0) preDelay = 0;
    var fireAction = function () {
      return sendFrame(link, "action", path, "action " + path);
    };
    var preWait = preDelay > 0 ? function () { return sleepCancellable(preDelay); } : function () { return Promise.resolve(); };

    if (isSim(link)) {
      link.simActionCount += 1;
      exec = preWait().then(fireAction).then(function () {
        act.sentAt = now();
        if (opts.attempt) opts.attempt.dispatchedAt = act.sentAt;
        if (opts.onSent) { try { opts.onSent(act.sentAt); } catch (e) {} }
        var tStart = Math.max(10, Math.min(60, clock * 1000 * 0.25));
        var tEnd = Math.max(tStart + 25, clock * 1000);
        act.timers.push(setTimeout(function () {
          if (act.cancelled || act.done) return;
          act.started = true;
          act.moved = true;
          act.first = 5;
          act.peak = Math.max(act.peak || 0, 5);
          act.packets += 1;
        }, tStart));
        act.timers.push(setTimeout(function () {
          if (act.cancelled || act.done) return;
          act.done = true;
          act.doneAt = now();
          act.peak = 100;
          act.fwMs = act.doneAt - (act.sentAt || act.t0);
          act.packets += 1;
        }, tEnd));
      });
    } else {
      exec = preWait().then(fireAction).then(function () {
        act.sentAt = now();
        if (opts.attempt) opts.attempt.dispatchedAt = act.sentAt;
        if (opts.onSent) { try { opts.onSent(act.sentAt); } catch (e) {} }
        log(tagOf(link) + "action envoyée : " + path + " (horloge " + clock.toFixed(2) + " s, timeout " +
            timeoutS.toFixed(1) + " s)", "stunt");
      });
    }

    return exec.then(function () {
      var deadline = now() + timeoutS * 1000;
      var startedAt = act.sentAt || now();

      function poll() {
        if (state.abort || act.cancelled || link.aborted || (!isSim(link) && !link.connected)) {
          throw abortError();
        }
        if (act.done) {
          if (!isSim(link) && act.fwMs !== null) recordClock(path, act.fwMs / 1000);
          log(tagOf(link) + name + " terminé (progress-100, " + (act.fwMs / 1000).toFixed(2) + " s)", "ok");
          return { outcome: "progress-100", fwMs: act.fwMs, path: path, simulated: isSim(link) };
        }
        if (!act.warned && act.sentAt !== null && !act.started &&
            now() - startedAt > Math.min(12000, timeoutS * 500)) {
          act.warned = true;
          log(tagOf(link) + "aucun paquet de progression après le début de " + name +
              " — attente de confirmation, aucune commande envoyée", "warn");
        }
        if (now() >= deadline) {
          act.cancelled = true;
          clearSimActionTimers(act);
          // Do NOT send 0x0c or any frame here: the robot may still be moving.
          link.needsReconnect = true;
          state.softStop = true;
          state.lastTimeout = { link: link.tag, path: path, at: now() };
          syncFlags();
          setStageState("timeout", "bad");
          log(tagOf(link) + "TIMEOUT sur " + path + " (" + timeoutS.toFixed(1) +
              " s sans 100 %) — le robot peut encore bouger. Jeu arrêté, AUCUNE autre trame " +
              "envoyée automatiquement. Surveillez le robot et reconnectez-le à l'arrêt.", "bad");
          throw makeError("timeout " + path + " (" + timeoutS.toFixed(1) +
                          " s) — reconnexion obligatoire", "timeout");
        }
        return sleepMs(25).then(poll);
      }
      return poll();
    }).then(function (res) {
      clearSimActionTimers(act);
      if (link.action === act) link.action = null;
      return res;
    }, function (err) {
      clearSimActionTimers(act);
      act.cancelled = true;
      if (link.action === act) link.action = null;
      throw err;
    });
  }

  // Public doAction: silent scripts take only link.taskChain; sounding scripts
  // take audioChain (outer) then link.taskChain (inner). Never re-enter.
  function doAction(link, path, opts) {
    if (isSilentPath(path)) {
      return chainOn(link, "taskChain", function () { return rawAction(link, path, opts); });
    }
    return withAudio(function () {
      return chainOn(link, "taskChain", function () { return rawAction(link, path, opts); });
    });
  }

  // ---------------------------------------------------- real forward locomotion
  // 0x01 is a continuous walk, with no progress-100 notification: we drive it
  // with short timed bursts, always closed by 0x0C + settle, serialized on the
  // link's taskChain. Never poll 0x0F mid-walk (that suppresses 0x17 progress
  // on hardware). No audio is emitted by a walk.
  function walkCfg() {
    var t = DATA.timing || {};
    function val(k, def) {
      var v = Number(t[k]);
      return isFinite(v) && v > 0 ? v : def;
    }
    return {
      burstMs: val("walkBurstMs", WALK_DEFAULTS.burstMs),
      settleMs: val("walkSettleMs", WALK_DEFAULTS.settleMs),
      maxBurstsPerRound: Math.max(1, Math.floor(val("walkMaxBurstsPerRound", WALK_DEFAULTS.maxBurstsPerRound))),
      gainPerBurst: val("walkGainPerBurst", WALK_DEFAULTS.gainPerBurst),
      maxBurstsPerGame: Math.max(1, Math.floor(val("walkMaxBurstsPerGame", WALK_DEFAULTS.maxBurstsPerGame)))
    };
  }

  // Takes NO locks: caller must already hold link.taskChain.
  function runForwardBurstLocked(link, opts) {
    opts = opts || {};
    checkRunnable(link);
    var cfg = walkCfg();
    var burstMs = Math.max(50, Number(opts.burstMs) || cfg.burstMs);
    var settleMs = Number(opts.settleMs);
    if (!isFinite(settleMs) || settleMs < 0) settleMs = cfg.settleMs;
    link.walking = true;
    state.walkBurstsTotal += 1;
    log(tagOf(link) + "marche avant 0x01 (" + (burstMs / 1000).toFixed(2) +
        " s) — sol dégagé, prêt à rattraper", "stunt");

    return sendFrame(link, "forward", null, opts.label || "MARCHE AVANT 0x01").then(function () {
      if (opts.onStart) { try { opts.onStart(now()); } catch (e) {} }
      return sleepCancellable(burstMs, opts.shouldCut);
    }).then(function () {
      // Red STOP / disconnect / failed write already sent (or refused) 0x0C;
      // send nothing further on a blocked or reconnect-required link.
      if (state.abort || state.blocked || link.aborted || link.needsReconnect ||
          !isLinkUp(link)) return false;
      return sendFrame(link, "stop", null, "FIN DE MARCHE 0x0C").then(function () {
        var tStop = now();
        if (opts.onStopSent) { try { opts.onStopSent(tStop); } catch (e) {} }
        log(tagOf(link) + "impulsion terminée (0x0C), stabilisation " + settleMs + " ms", "ok");
        return true;
      });
    }).then(function (stopped) {
      if (!stopped) return false;
      if (settleMs > 0) return sleepCancellable(settleMs).then(function () { return true; });
      return true;
    }).then(function (res) {
      link.walking = false;
      return res;
    }, function (err) {
      link.walking = false;
      throw err;
    });
  }

  function runForwardBurst(link, opts) {
    return chainOn(link, "taskChain", function () {
      return runForwardBurstLocked(link, opts);
    });
  }

  // A forward-run controller: repeated short 0x01 bursts while `running`.
  // Every burst records the moment its 0x0C was actually written (`stopAt`), so
  // the Soleil verdict at T_soleil is based on the real robot state, not on
  // JavaScript bookkeeping that lags behind the GATT write.
  // `freeze()` is called at T_soleil: no further burst starts, and its promise
  // resolves only after the in-flight burst's 0x0C + settle (caught player
  // finishes its move before A points).
  function startForwardRunner(link, opts) {
    opts = opts || {};
    var cfg = walkCfg();
    var ctrl = {
      link: link,
      running: false,
      frozen: false,
      bursts: 0,
      inFlight: false,
      burst: null,            // { startedAt, stopAt: null } for the in-flight burst
      burstsDone: [],         // finished burst records
      cutRequested: false,
      inFlightPromise: null,
      maxBursts: Math.max(1, Number(opts.maxBursts) || cfg.maxBurstsPerRound),
      onCleanBurst: opts.onCleanBurst || null,
      promise: Promise.resolve()
    };
    function loop() {
      if (!ctrl.running || ctrl.frozen || state.abort || state.softStop ||
          !isLinkUp(link) || link.needsReconnect) {
        ctrl.running = false;
        return Promise.resolve();
      }
      if (ctrl.bursts >= ctrl.maxBursts ||
          state.walkBurstsTotal >= cfg.maxBurstsPerGame) {
        ctrl.running = false;
        log(tagOf(link) + "limite de sécurité atteinte (" +
            (state.walkBurstsTotal >= cfg.maxBurstsPerGame ? "impulsions totales" : "impulsions par manche") +
            ") — aucune nouvelle impulsion", "warn");
        return Promise.resolve();
      }
      ctrl.bursts += 1;
      ctrl.inFlight = true;
      ctrl.cutRequested = false;
      var rec = { startedAt: now(), stopAt: null };
      ctrl.burst = rec;
      var burstP = runForwardBurst(link, {
        label: opts.label || "COURSE AVANT 0x01",
        shouldCut: function () { return ctrl.cutRequested; },
        onStopSent: function (t) { rec.stopAt = t; }
      }).then(function (ok) {
        ctrl.inFlight = false;
        ctrl.burst = null;
        if (rec.stopAt !== null) {
          ctrl.burstsDone.push(rec);
          if (ctrl.onCleanBurst) ctrl.onCleanBurst(ctrl.burstsDone.length);
        }
        if (!ok) { ctrl.running = false; return; }
        return loop();
      }, function (err) {
        ctrl.inFlight = false;
        ctrl.burst = null;
        ctrl.running = false;
        if (isAbortLike(err)) return;
        throw err;
      });
      ctrl.inFlightPromise = burstP;
      return burstP;
    }
    ctrl.start = function () {
      if (ctrl.running || ctrl.frozen) return ctrl.promise;
      ctrl.running = true;
      ctrl.promise = loop();
      return ctrl.promise;
    };
    ctrl.stop = function () { ctrl.running = false; };
    // Child's STOP B: end the in-flight 0x01 burst promptly with 0x0C + settle.
    ctrl.cut = function () { ctrl.cutRequested = true; };
    ctrl.freeze = function () {
      ctrl.running = false;
      ctrl.frozen = true;
      var ps = [ctrl.promise, ctrl.inFlightPromise].filter(Boolean);
      return Promise.all(ps);
    };
    return ctrl;
  }

  // The button mirrors the child's RUN/STOP toggle, never an automatic
  // end-of-round reset: only a click (or stop / softStop / disconnect / mode
  // change) changes childRunWanted. At T_soleil the runner is frozen for safety
  // while RUN stays armed, so the button stays red until the child presses STOP.
  function updateChildRunButton() {
    var btn = $("btnChildRunStop");
    if (!btn) return;
    var active = state.childRunWanted;
    var open = state.childRunOpen;
    btn.className = active ? "danger verdictBtn" : "ok verdictBtn";
    btn.textContent = active
      ? (open ? "■ STOP B (avant « Soleil ! »)" : "■ STOP B (RUN armé)")
      : "▶ COURIR (B)";
    var txt = $("runStateText");
    if (txt) {
      txt.textContent = active
        ? (open
          ? "Robot B avance pendant le chant : appuyez sur STOP B avant que le Soleil ne crie « Soleil ! »."
          : "RUN reste armé : B s'est arrêté au « Soleil ! » sans que vous ayez appuyé sur STOP. Appuyez sur STOP B pour désarmer, ou laissez RUN actif pour la manche suivante.")
        : "Appuyez sur « COURIR » avant ou pendant « Un, deux, trois » pour faire avancer Robot B, puis sur « STOP B » avant « Soleil ! ».";
    }
  }

  function toggleChildRun() {
    if (currentMode() !== "child_run" || !isLinkUp(state.links.B) ||
        state.abort || state.blocked || state.softStop || state.links.B.needsReconnect) {
      log("bouton RUN/STOP actif uniquement en mode « Soleil auto + B au RUN/STOP » avec Robot B connecté", "warn");
      return false;
    }
    var ctrl = state.childRunCtrl;
    state.childRunWanted = !state.childRunWanted;
    if (state.childRunWanted) {
      if (ctrl && state.childRunOpen) ctrl.start();
      log(state.childRunOpen
        ? "enfant : RUN — Robot B avance vers le Soleil (0x01)"
        : "enfant : RUN armé pour la prochaine manche", "info");
    } else {
      if (ctrl) { ctrl.stop(); ctrl.cut(); }
      log(state.childRunOpen
        ? "enfant : STOP B — fin de l'impulsion en cours (0x0C)"
        : "enfant : STOP B — RUN désarmé", "info");
    }
    updateChildRunButton();
    return true;
  }

  // ------------------------------------------------------- phone audio engine
  // Pre-decoded Web Audio buffers give sample-accurate start(when) scheduling,
  // independent of JS timer jitter, plus exact onended callbacks. Only one
  // logical sound sequence ever runs at once (serialized by audioChain): in
  // "sync" mode the robot speaker and phone speaker playing the SAME clip count
  // as one logical sequence and audioChain is released only when both finish.
  var phoneCtx = null;
  var phoneMaster = null;
  var phoneBufs = {};        // id -> AudioBuffer | null
  var phoneBufPromises = {}; // id -> Promise<AudioBuffer|null>

  function syncOffsetMs(kind) {
    var id = kind === "point" ? "pointSyncOffsetMs" : "syncOffsetMs";
    var el = $(id);
    var v = el ? Number(el.value) : NaN;
    if (!isFinite(v)) v = kind === "point" ? 40 : 60;
    return Math.max(-200, Math.min(300, v));
  }

  function phoneVolume() {
    var el = $("phoneVolume");
    var v = el ? Number(el.value) : 100;
    if (!isFinite(v)) v = 100;
    return Math.max(0, Math.min(1, v / 100));
  }

  function ensurePhoneCtx() {
    if (phoneCtx) {
      if (phoneCtx.state === "suspended" && phoneCtx.resume) {
        try { var r = phoneCtx.resume(); if (r && r.catch) r.catch(function () {}); } catch (e) {}
      }
      if (phoneMaster && phoneMaster.gain) phoneMaster.gain.value = phoneVolume();
      state.phoneAudioCtxReady = phoneCtx.state !== "suspended";
      return phoneCtx;
    }
    var AC = (typeof window !== "undefined") && (window.AudioContext || window.webkitAudioContext);
    if (!AC) return null;
    try {
      phoneCtx = new AC();
      phoneMaster = phoneCtx.createGain();
      phoneMaster.gain.value = phoneVolume();
      phoneMaster.connect(phoneCtx.destination);
      if (phoneCtx.state === "suspended" && phoneCtx.resume) {
        try { var rp = phoneCtx.resume(); if (rp && rp.catch) rp.catch(function () {}); } catch (e) {}
      }
      state.phoneAudioCtxReady = phoneCtx.state !== "suspended";
    } catch (e) {
      phoneCtx = null;
      phoneMaster = null;
    }
    return phoneCtx;
  }

  function unlockPhoneAudio() {
    var ctx = ensurePhoneCtx();
    if (ctx) {
      try {
        var b = ctx.createBuffer(1, 1, ctx.sampleRate || 44100);
        var s = ctx.createBufferSource();
        s.buffer = b;
        s.connect(phoneMaster || ctx.destination);
        s.start(0);
      } catch (e) { /* ignore */ }
    }
    if (!state.phoneMediaUnlocked) {
      state.phoneMediaUnlocked = true;
      try {
        var el = new window.Audio(SILENT_WAV_URI);
        el.volume = 0;
        var p = el.play();
        if (p && p.catch) p.catch(function () {});
      } catch (e) { /* ignore */ }
    }
    return true;
  }

  var B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  function base64ToArrayBuffer(b64) {
    var clean = String(b64).replace(/[^A-Za-z0-9+/=]/g, "");
    var pad = clean.slice(-2) === "==" ? 2 : (clean.slice(-1) === "=" ? 1 : 0);
    var outLen = Math.max(0, Math.floor(clean.length * 3 / 4) - pad);
    var bytes = new Uint8Array(outLen);
    var o = 0;
    for (var i = 0; i + 3 < clean.length && o < outLen; i += 4) {
      var c0 = B64_CHARS.indexOf(clean.charAt(i));
      var c1 = B64_CHARS.indexOf(clean.charAt(i + 1));
      var c2 = clean.charAt(i + 2) === "=" ? 0 : B64_CHARS.indexOf(clean.charAt(i + 2));
      var c3 = clean.charAt(i + 3) === "=" ? 0 : B64_CHARS.indexOf(clean.charAt(i + 3));
      if (o < outLen) bytes[o++] = ((c0 << 2) | (c1 >> 4)) & 0xff;
      if (o < outLen) bytes[o++] = (((c1 & 15) << 4) | (c2 >> 2)) & 0xff;
      if (o < outLen) bytes[o++] = (((c2 & 3) << 6) | c3) & 0xff;
    }
    return bytes.buffer;
  }

  function decodePhoneClip(clipId) {
    var id = String(clipId);
    var b64 = DATA.phoneAudio && DATA.phoneAudio[id];
    if (!b64) return Promise.resolve(null);
    if (phoneBufs[id] !== undefined) return Promise.resolve(phoneBufs[id]);
    if (phoneBufPromises[id]) return phoneBufPromises[id];
    var ctx = ensurePhoneCtx();
    if (!ctx || !ctx.decodeAudioData) return Promise.resolve(null);
    var bufSrc;
    try { bufSrc = base64ToArrayBuffer(b64); } catch (e) { return Promise.resolve(null); }
    var p = new Promise(function (resolve) {
      var settled = false;
      function ok(buf) { if (!settled) { settled = true; phoneBufs[id] = buf || null; resolve(phoneBufs[id]); } }
      function bad() { if (!settled) { settled = true; phoneBufs[id] = null; resolve(null); } }
      try {
        var maybe = ctx.decodeAudioData(bufSrc, ok, bad);
        if (maybe && typeof maybe.then === "function") maybe.then(ok, bad);
      } catch (e) { bad(); }
    });
    phoneBufPromises[id] = p;
    return p;
  }

  function removeLive(handle) {
    var idx = state.phoneLive.indexOf(handle);
    if (idx !== -1) state.phoneLive.splice(idx, 1);
  }

  // Schedule an already-decoded AudioBuffer at ctx.currentTime + delayMs/1000.
  function startPhoneBuffer(buf, id, delayMs) {
    var dms = Math.max(0, delayMs || 0);
    var clipMeta = DATA.clips[id] || {};
    var estDur = Number(clipMeta.seconds) || 1.5;

    if (buf) {
      var ctx = ensurePhoneCtx();
      if (ctx) {
        return new Promise(function (resolve) {
          var src = ctx.createBufferSource();
          src.buffer = buf;
          src.connect(phoneMaster || ctx.destination);
          var doneFlag = false;
          var capTimer = null;
          var handle = {
            kind: "clip", id: id, node: src,
            stop: function () {
              if (doneFlag) return;
              try { src.stop(0); } catch (e) {}
              finish("stopped");
            }
          };
          function finish(why) {
            if (doneFlag) return;
            doneFlag = true;
            if (capTimer) clearTimeout(capTimer);
            try { src.disconnect(); } catch (e) {}
            removeLive(handle);
            resolve({ why: why, at: now() });
          }
          src.onended = function () { finish("ended"); };
          state.phoneLive.push(handle);
          try {
            src.start(ctx.currentTime + dms / 1000);
          } catch (e) {
            finish("start-error");
            return;
          }
          var dur = Number(buf.duration);
          if (!isFinite(dur) || dur <= 0) dur = estDur;
          capTimer = setTimeout(function () { finish("cap"); }, dms + dur * 1000 + 1500);
        });
      }
    }

    // Fallback when Web Audio or decoding is unavailable: HTMLAudioElement.
    return new Promise(function (resolve) {
      var b64 = (DATA.phoneAudio && DATA.phoneAudio[id]) || null;
      var el = null;
      var doneFlag = false;
      var startTimer = null;
      var capTimer = null;
      var handle = {
        kind: "clip-media", id: id,
        stop: function () {
          if (el) { try { el.pause(); } catch (e) {} }
          finish("stopped");
        }
      };
      function finish(why) {
        if (doneFlag) return;
        doneFlag = true;
        if (startTimer) clearTimeout(startTimer);
        if (capTimer) clearTimeout(capTimer);
        if (el) { el.onended = null; el.onerror = null; }
        removeLive(handle);
        resolve({ why: why, at: now() });
      }
      state.phoneLive.push(handle);
      startTimer = setTimeout(function () {
        if (!b64 || typeof window.Audio !== "function") { finish("no-audio"); return; }
        try {
          el = new window.Audio("data:audio/mpeg;base64," + b64);
          el.volume = phoneVolume();
          el.onended = function () { finish("ended"); };
          el.onerror = function () { finish("error"); };
          capTimer = setTimeout(function () { finish("cap"); }, estDur * 1000 + 2000);
          var p = el.play();
          if (p && p.catch) p.catch(function () { finish("play-rejected"); });
        } catch (e) { finish("throw"); }
      }, dms);
    });
  }

  function playPhoneClipNow(clipId, delayMs) {
    var id = String(clipId);
    return decodePhoneClip(id).then(function (buf) {
      var p = startPhoneBuffer(buf, id, delayMs || 0);
      state.phoneSoundLog.push({ kind: "clip", id: id, at: now(), scheduledDelayMs: Math.max(0, delayMs || 0) });
      return p;
    });
  }

  // Play phone clip alone under audioChain (no robot involved; safe without robots).
  function speakPhoneOnly(clipId, label) {
    var clip = clipEntry(clipId);
    log("téléphone seul : « " + (label || clip.text) + " » (" + clip.path + ")", "line");
    return withAudio(function () {
      return playPhoneClipNow(clip.id, 0);
    }).then(function (v) { return v; }, function (err) { throw err; });
  }

  function stopPhoneAudioNow() {
    var live = state.phoneLive.slice();
    live.forEach(function (h) {
      try { h.stop(); } catch (e) {}
    });
    state.phoneLive = [];
  }

  function rampParam(param, value, t, exp) {
    if (!param) return;
    try {
      if (exp && param.exponentialRampToValueAtTime) param.exponentialRampToValueAtTime(value, t);
      else if (param.linearRampToValueAtTime) param.linearRampToValueAtTime(value, t);
      else param.value = value;
    } catch (e) { try { param.value = value; } catch (e2) {} }
  }

  function setParamAt(param, value, t) {
    if (!param) return;
    try {
      if (param.setValueAtTime) param.setValueAtTime(value, t);
      else param.value = value;
    } catch (e) { try { param.value = value; } catch (e2) {} }
  }

  // Synthesized referee effects (whistle / chime / fanfare) — pure Web Audio, no asset.
  // Takes NO locks; caller wraps with audioChain (playFxSerialized).
  function runPhoneFx(kind) {
    var dur = kind === "whistle" ? 0.55 : kind === "fanfare" ? 1.3 : 0.38;
    state.phoneSoundLog.push({ kind: "fx", fx: kind, at: now(), seconds: dur });
    var ctx = ensurePhoneCtx();
    if (!ctx) return sleepMs(dur * 1000).then(function () { return false; });

    return new Promise(function (resolve) {
      var nodes = [];
      var doneFlag = false;
      var timer = null;
      var t0 = ctx.currentTime + 0.005;
      var out = ctx.createGain();
      out.connect(phoneMaster || ctx.destination);
      setParamAt(out.gain, 0.85, t0);

      var handle = {
        kind: "fx", fx: kind,
        stop: function () {
          nodes.forEach(function (n) { try { n.stop(0); } catch (e) {} });
          finish("stopped");
        }
      };
      function finish(why) {
        if (doneFlag) return;
        doneFlag = true;
        if (timer) clearTimeout(timer);
        try { out.disconnect(); } catch (e) {}
        removeLive(handle);
        resolve({ why: why, at: now() });
      }
      function tone(freq, startOff, len, type, peak, slideTo) {
        var osc = ctx.createOscillator();
        var g = ctx.createGain();
        osc.type = type || "sine";
        setParamAt(osc.frequency, freq, t0 + startOff);
        if (slideTo) rampParam(osc.frequency, slideTo, t0 + startOff + len, false);
        setParamAt(g.gain, 0.0001, t0 + startOff);
        rampParam(g.gain, peak, t0 + startOff + 0.018, false);
        rampParam(g.gain, 0.0001, t0 + startOff + len, true);
        osc.connect(g);
        g.connect(out);
        try { osc.start(t0 + startOff); osc.stop(t0 + startOff + len + 0.02); } catch (e) {}
        nodes.push(osc);
        return { osc: osc, g: g };
      }

      state.phoneLive.push(handle);
      if (kind === "whistle") {
        var w1 = tone(2580, 0, 0.52, "sine", 0.55, 2660);
        var w2 = tone(2700, 0, 0.52, "triangle", 0.3, 2780);
        var lfo = ctx.createOscillator();
        var lg = ctx.createGain();
        lfo.frequency.value = 34;
        lg.gain.value = 95;
        try {
          lfo.connect(lg);
          lg.connect(w1.osc.frequency);
          lg.connect(w2.osc.frequency);
          lfo.start(t0);
          lfo.stop(t0 + 0.54);
          nodes.push(lfo);
        } catch (e) { /* minimal fake ctx */ }
      } else if (kind === "fanfare") {
        var notes = [523.25, 659.25, 783.99, 1046.5];
        var offs = [0, 0.14, 0.28, 0.44];
        for (var i = 0; i < notes.length; i++) {
          tone(notes[i], offs[i], i === 3 ? 0.82 : 0.2, "triangle", 0.32);
          tone(notes[i] * 0.5, offs[i], i === 3 ? 0.82 : 0.2, "sine", 0.18);
        }
      } else {
        tone(659.25, 0, 0.24, "sine", 0.42);
        tone(987.77, 0.11, 0.27, "sine", 0.38);
      }
      timer = setTimeout(function () { finish("timer"); }, dur * 1000 + 120);
    });
  }

  // Effects never overlap voices or each other: serialized on audioChain, and
  // callers enqueue playFxSerialized BEFORE speak() so FIFO order plays the
  // effect first and the verdict sentence immediately after.
  function playFxSerialized(kind) {
    if (!kind || !effectsEnabled()) return Promise.resolve(false);
    return withAudio(function () { return runPhoneFx(kind); });
  }

  function effectsEnabled() {
    var el = $("chkPhoneEffects");
    return !!(el && el.checked);
  }

  // Combined robot + phone playback of one clip. Takes NO locks: caller must hold
  // audioChain (and link.taskChain when link is non-null). Resolves after BOTH
  // outputs (whichever are enabled) have completely finished + pad.
  function speakCombined(link, clip, cfg) {
    cfg = cfg || {};
    var withRobot = cfg.withRobot !== false && !!link;
    var withPhone = cfg.withPhone !== false;
    var seconds = Number(clip.seconds);
    if (!isFinite(seconds) || seconds < 0) seconds = 1;
    var padS = cfg.padS !== undefined ? Number(cfg.padS) : Number(DATA.timing.speakPadS);
    if (!isFinite(padS) || padS < 0) padS = 0;
    var offMs = Number(cfg.offsetMs) || 0;
    var phoneDelayMs = Math.max(0, offMs);
    var robotDelayMs = Math.max(0, -offMs);

    try { if (withRobot && link) checkRunnable(link); } catch (err) { return Promise.reject(err); }

    var decodeP = withPhone ? decodePhoneClip(clip.id) : Promise.resolve(null);
    return decodeP.then(function (buf) {
      var tAnchor = now();
      var phPromise = null;
      var robPromise = null;

      if (withPhone) {
        // Schedule phone buffer right now at tAnchor + phoneDelayMs on audio thread.
        var startP = startPhoneBuffer(buf, clip.id, phoneDelayMs);
        phPromise = startP.then(function () { return sleepCancellable(padS * 1000); });
      }

      if (cfg.onAnchor) {
        try { cfg.onAnchor(tAnchor + Math.min(phoneDelayMs, robotDelayMs)); } catch (e) {}
      }

      if (withRobot) {
        var preWait = robotDelayMs > 0
          ? sleepCancellable(robotDelayMs)
          : Promise.resolve();
        robPromise = preWait.then(function () {
          if (isSim(link)) {
            link.speechSimCount = (link.speechSimCount || 0) + 1;
            return Promise.resolve();
          }
          return sendFrame(link, "audio", clip.path, "audio " + clip.path).then(function () {
            link.speechTxCount = (link.speechTxCount || 0) + 1;
          });
        }).then(function () {
          return sleepCancellable(seconds * 1000 + padS * 1000);
        });
      }

      if (link) link.speaking = true;
      var all = Promise.all([
        phPromise || Promise.resolve(),
        robPromise || Promise.resolve()
      ]);
      return all.then(function () {
        if (link) link.speaking = false;
        return {
          outcome: "spoken", path: clip.path, seconds: seconds,
          simulated: link ? isSim(link) : true, phone: withPhone, robot: withRobot
        };
      }, function (err) {
        if (link) link.speaking = false;
        if (withPhone) stopPhoneClipInstances(clip.id);
        throw err;
      });
    });
  }

  function stopPhoneClipInstances(clipId) {
    state.phoneLive.slice().forEach(function (h) {
      if ((h.kind === "clip" || h.kind === "clip-media") && h.id === String(clipId)) {
        try { h.stop(); } catch (e) {}
      }
    });
  }

  function rawSpeak(link, clipId, opts) {
    opts = opts || {};
    var clip = clipEntry(clipId);
    var mode = voiceMode();
    var seconds = Number(clip.seconds) || 1;
    var pad = opts.padS !== undefined ? Number(opts.padS) : Number(DATA.timing.speakPadS);
    var withRobot = mode !== "phone";

    try { if (withRobot) checkRunnable(link); } catch (err) { return Promise.reject(err); }

    link.lastSpeech = { path: clip.path, id: String(clipId), at: now(), mode: mode };
    link.speechCount = (link.speechCount || 0) + 1;
    if (opts.caption !== false) setCaption(clip.text, "speech");
    var tagLabel = mode === "sync" ? "parole SYNCHRO robot+téléphone " : mode === "phone" ? "parole TÉLÉPHONE " : "parole ";
    log(tagOf(link) + tagLabel + clip.path + " — « " + clip.text + " » (" + seconds.toFixed(2) +
        " s" + (mode === "sync" ? ", décalage téléphone " + (syncOffsetMs("voice") >= 0 ? "+" : "") + syncOffsetMs("voice") + " ms" : "") + ")", "line");

    return speakCombined(link, clip, {
      withRobot: withRobot,
      withPhone: mode !== "robot",
      offsetMs: syncOffsetMs("voice"),
      padS: pad
    });
  }

  // Point on A (+ synchronized « Soleil ! » on phone in sync mode, or phone-only
  // in phone mode). Caller MUST already hold audioChain AND linkA.taskChain.
  function runPointLocked(linkA, pointSide, opts) {
    opts = opts || {};
    var mode = voiceMode();
    var silentExplicit = !!opts.silentPoint;
    var robotSounding = !silentExplicit && mode !== "phone";
    var phoneShout = !silentExplicit && mode !== "robot";
    var pointPath = DATA.scripts["soleil point " + pointSide + (robotSounding ? "" : " silent")];
    var phoneClipId = pointAudioClipId(pointSide);

    setCaption("Soleil !", "action");
    setStageSub(phoneShout
      ? (robotSounding ? "pointe + « Soleil ! » sur robot et téléphone ensemble" : "pointe muette du robot + « Soleil ! » du téléphone")
      : (robotSounding ? "« Soleil ! » par le robot (tag de la carte)" : "pointe silencieuse"));

    if (!phoneShout) {
      return rawAction(linkA, pointPath, {}).then(function (pointRes) {
        return { point: pointRes, pointPath: pointPath };
      });
    }

    var offMs = syncOffsetMs("point");
    var phoneDelayMs = Math.max(0, offMs);
    var robotDelayMs = Math.max(0, -offMs);
    var phResolve = null;
    var phReject = null;
    var phoneDoneP = new Promise(function (resolve, reject) {
      phResolve = resolve;
      phReject = reject;
    });
    var phSettled = false;
    function settlePh(ok, val) {
      if (phSettled) return;
      phSettled = true;
      if (ok) phResolve(val); else phReject(val);
    }

    var phoneStartedEarly = false;
    if (robotDelayMs > 0) {
      // Negative offset: the phone « Soleil ! » starts now, and the robot's 0x17
      // point is delayed by -offMs so the phone leads the physical point.
      phoneStartedEarly = true;
      startPhoneBufferPhoneClip(phoneClipId, 0).then(function (v) {
        settlePh(true, v);
      }, function (err) { settlePh(false, err); });
    }

    var pointP = rawAction(linkA, pointPath, {
      delayBeforeSendMs: robotDelayMs,
      onSent: function (sentAtWall) {
        if (phoneStartedEarly) return;
        var targetWall = sentAtWall + phoneDelayMs;
        var delayNowMs = Math.max(0, targetWall - now());
        startPhoneBufferPhoneClip(phoneClipId, delayNowMs).then(function (v) {
          settlePh(true, v);
        }, function (err) { settlePh(false, err); });
      }
    });

    // onSent runs synchronously during pointP's dispatch phase (before any
    // progress-100 can finish pointP), so by the time pointP resolves, phoneDoneP
    // is always bound to the real phone playback promise. Never resolve early.
    pointP.then(null, function (err) {
      stopPhoneClipInstances(phoneClipId);
      settlePh(false, err);
    });

    return Promise.all([pointP, phoneDoneP]).then(function (vals) {
      return { point: vals[0], pointPath: pointPath };
    });
  }

  function startPhoneBufferPhoneClip(clipId, delayMs) {
    return decodePhoneClip(clipId).then(function (buf) {
      var id = String(clipId);
      state.phoneSoundLog.push({ kind: "clip", id: id, at: now(), scheduledDelayMs: Math.max(0, delayMs || 0), role: "point" });
      return startPhoneBuffer(buf, id, delayMs);
    });
  }

  function speak(link, clipId, opts) {
    return withAudio(function () {
      return chainOn(link, "taskChain", function () { return rawSpeak(link, clipId, opts); });
    });
  }

  function speakGuarded(link, clipId, opts) {
    if (link.speechPending > 0) {
      log(tagOf(link) + "une prise de parole est déjà en file/en cours — clic supplémentaire ignoré", "info");
      return Promise.resolve(false);
    }
    if (!isLinkUp(link) && voiceMode() !== "phone") {
      log(tagOf(link) + "robot non connecté pour la voix", "warn");
      return Promise.resolve(false);
    }
    link.speechPending += 1;
    renderButtons();
    var p = speak(link, clipId, opts);
    var done = function (v) {
      link.speechPending -= 1;
      renderButtons();
      return v;
    };
    return p.then(done, function (err) {
      done();
      throw err;
    });
  }

  // ------------------------------------------------- read-only 0x0F and 0xE2
  function rawQueryState(link) {
    if (!isLinkUp(link)) return Promise.resolve(null);
    if (link.action && !link.action.done) {
      log(tagOf(link) + "lecture d'état refusée pendant un mouvement", "warn");
      return Promise.resolve(null);
    }
    if (isSim(link)) {
      var st = {
        battery: 100, volume: 100, progress: 0,
        autoStand: link.simAutoStand,
        autoTurn: 0, autoPose: 0, autoOff: 0
      };
      link.state = st;
      link.stateAt = now();
      link.autoStand = st.autoStand;
      return sleepMs(5).then(function () { renderAutoStand(); renderStatus(); return st; });
    }
    var reqAt = now();
    link.stateAt = 0;
    return sendFrame(link, 0x0f, [], "état 0x0F").then(function () {
      var deadline = now() + 1600;
      function poll() {
        if (state.abort || link.aborted) return null;
        if (link.stateAt >= reqAt && link.state) return link.state;
        if (now() >= deadline) {
          log(tagOf(link) + "pas de réponse à la lecture d'état (1,6 s)", "warn");
          return null;
        }
        return sleepMs(25).then(poll);
      }
      return poll();
    });
  }

  function queryState(link) {
    // taskChain serializes with stunts so 0x0F is never sent mid-action.
    return chainOn(link, "taskChain", function () { return rawQueryState(link); });
  }

  function rawListDir(link, folder) {
    if (!isLinkUp(link)) return Promise.reject(new Error("robot " + link.tag + " non connecté"));
    if (isSim(link)) {
      var req = (DATA.requiredOnCard[folder] || []).filter(function (f) {
        return link.simMissing.map(function (s) { return String(s).toLowerCase(); })
          .indexOf(f.toLowerCase()) === -1;
      });
      return sleepMs(10).then(function () {
        return req.concat([".", "..", folder === "SpeAction" ? "Wave Hands.sh" : "999.mp3"]);
      });
    }

    var col = { folder: folder, items: [], done: false, lastAt: 0, faAt: 0 };
    link.dirCollect = col;
    return sendFrame(link, 0xe2, folder, "liste dossier " + folder).then(function () {
      var t0 = now();
      var maxMs = 12000;     // 02/ can hold ~370 entries; allow a generous stream window
      function poll() {
        if (state.abort || link.aborted) throw abortError();
        var t = now();
        var quiet = col.lastAt ? t - col.lastAt : t - t0;
        if (col.done && t - col.faAt >= 90) return finishList(link, col, t0, "0xFA");
        if (!col.done && col.items.length > 0 && quiet >= 650 && t - t0 > 700) {
          return finishList(link, col, t0, "silence après les entrées");
        }
        if (t - t0 > maxMs) return finishList(link, col, t0, "plafond de temps");
        return sleepMs(40).then(poll);
      }
      return poll();
    }, function (err) {
      link.dirCollect = null;
      throw err;
    });
  }

  function finishList(link, col, t0, why) {
    link.dirCollect = null;
    log(tagOf(link) + "dossier " + col.folder + " : " + col.items.length +
        " noms reçus en " + ((now() - t0) / 1000).toFixed(2) + " s (" + why + ")", "info");
    return col.items.slice();
  }

  function listDir(link, folder) {
    return chainOn(link, "taskChain", function () { return rawListDir(link, folder); });
  }

  // In "phone" sound mode robots only execute .sh scripts (silent fc fc twins),
  // so only SpeAction is required on the SD card; 11/ and 02/ MP3s are skipped.
  function requiredOnCardNow() {
    if (voiceMode() === "phone") {
      return { SpeAction: DATA.requiredOnCard.SpeAction || [], "11": [], "02": [] };
    }
    return DATA.requiredOnCard;
  }

  function preflightOkText() {
    return voiceMode() === "phone"
      ? "SpeAction contient tous les scripts requis (dossiers 02 et 11 non requis en mode « Téléphone seul »)."
      : "SpeAction, 11 et 02 contiennent tous les fichiers requis.";
  }

  function checkFolder(link, folder, force) {
    var required = requiredOnCardNow()[folder] || [];
    var cached = link.folderCache[folder];
    if (cached && !force && cached.ok && !cached.skipped) {
      return Promise.resolve(cached);
    }
    if (!required.length) {
      return Promise.resolve({
        folder: folder, ok: true, skipped: true, missing: [], count: 0, at: now()
      });
    }
    return listDir(link, folder).then(function (names) {
      var missing = missingFromList(required, names);
      var res = { folder: folder, ok: missing.length === 0, missing: missing, count: names.length, at: now() };
      link.folderCache[folder] = res;
      return res;
    });
  }

  function preflightLink(link, opts) {
    opts = opts || {};
    if (!isLinkUp(link)) return Promise.resolve({ link: link.tag, skipped: true, ok: false, missingByFolder: {} });
    return queryState(link).then(function () {
      var chain = Promise.resolve([]);
      FOLDERS.forEach(function (folder) {
        chain = chain.then(function (acc) {
          return checkFolder(link, folder, opts.force).then(function (r) {
            acc.push(r);
            return acc;
          });
        });
      });
      return chain.then(function (checks) {
        var missingByFolder = {};
        var ok = true;
        checks.forEach(function (c) {
          missingByFolder[c.folder] = c.missing;
          if (!c.ok) ok = false;
        });
        return { link: link.tag, ok: ok, missingByFolder: missingByFolder, folders: checks, at: now() };
      });
    });
  }

  function formatMissing(missingByFolder, maxPerFolder) {
    var parts = [];
    FOLDERS.forEach(function (folder) {
      var m = missingByFolder && missingByFolder[folder];
      if (m && m.length) {
        var cap = maxPerFolder || 6;
        var shown = m.slice(0, cap).join(", ") + (m.length > cap ? " … (+" + (m.length - cap) + ")" : "");
        parts.push(folder + "/ : " + m.length + " manquant(s) [" + shown + "]");
      }
    });
    return parts.join(" | ");
  }

  function preflight(opts) {
    if (opts && typeof opts.force !== "boolean") opts = { force: false };  // tolerate click event
    opts = opts || {};
    var links = [];
    if (isLinkUp(state.links.A)) links.push(state.links.A);
    if (isLinkUp(state.links.B)) links.push(state.links.B);
    if (!links.length) {
      $("preflightResult").textContent = "Aucun robot connecté. Connectez le Soleil (A) (et Robot B si besoin), ou cochez Répétition sans robot.";
      return Promise.resolve([]);
    }
    var out = $("preflightResult");
    out.textContent = voiceMode() === "phone"
      ? "Vérification en cours (état puis dossier SpeAction ; 02 et 11 non requis en mode Téléphone seul)…"
      : "Vérification en cours (état puis dossiers SpeAction, 11, 02)…";
    var seq = links.map(function (l) { return preflightLink(l, opts); });
    return Promise.all(seq).then(function (results) {
      var lines = [];
      var allOk = true;
      results.forEach(function (r) {
        var who = r.link === "A" ? "Soleil (A)" : "Robot B";
        if (r.skipped) { lines.push(who + " : non connecté"); return; }
        if (r.ok) {
          lines.push(who + " : OK — " + preflightOkText());
        } else {
          allOk = false;
          var detail = formatMissing(r.missingByFolder, 6);
          lines.push(who + " : FICHIERS MANQUANTS — " + detail);
          log("[" + r.link + "] fichiers manquants sur la carte :\n  " +
              FOLDERS.map(function (f) {
                return r.missingByFolder[f].length ? f + "/: " + r.missingByFolder[f].join(", ") : "";
              }).filter(Boolean).join("\n  "), "bad");
        }
      });
      var text = lines.join("\n");
      if (!allOk) {
        text += "\n\nComment corriger : branchez la carte en USB sur le PC, copiez le contenu de " +
          "build/soleil/card/ (dossiers 02, 11, SpeAction — le script tools/soleil.py --copy D:\\ ne " +
          "remplace jamais un fichier existant différent), DÉBRANCHEZ le câble USB, puis éteignez et " +
          "rallumez le robot avant de recommencer ici.";
      } else {
        text += " Pré-vérification valable pour cette connexion.";
      }
      out.textContent = text;
      log("vérification carte : " + (allOk ? "OK sur " + results.length + " lien(s)" : "manquants détectés"), allOk ? "ok" : "bad");
      return results;
    });
  }

  // ------------------------------------------------------------- UI helpers
  function setStatus(text, kind) {
    $("statusText").textContent = text;
    $("statusDot").className = "dot" + (kind ? " " + kind : "");
  }

  function setCaption(text, kind) {
    var c = $("caption");
    c.textContent = text || "…";
    c.className = "caption" + (kind ? " " + kind : "");
  }

  function setStageState(text, kind) {
    var s = $("stageState");
    s.textContent = text;
    s.className = "chip" + (kind ? " " + kind : "");
  }

  function setStageSub(text) { $("captionSub").textContent = text || ""; }

  function currentMode() {
    return state.gameRunning ? state.activeMode : ($("modeSelect").value || "show");
  }

  var MODE_DESCRIPTIONS = {
    show: "Spectacle autonome à deux robots : le Soleil (A, voix Denise) chante la tête tournée puis crie « Soleil ! » en pointant. Le Robot B (voix Henri) avance virtuellement (barre 0→100 %, les deux robots restent sur place jambes neutres) grâce à des gestes muets. Si B termine son geste avant « Soleil ! », il gagne de l'avance ; s'il est surpris en plein geste, il est renvoyé à la ligne (ou recule de 20 % selon la règle).",
    auto_run: "Course auto contre la montre : les deux robots jouent seuls et Robot B AVANCE VRAIMENT vers le Soleil par impulsions de marche avant (0x01 / 0x0C) pendant que A chante la tête tournée puis pointe en criant « Soleil ! ». Si B termine ses impulsions avant la pointe, il gagne du terrain ; s'il est encore en train de marcher à « Soleil ! », il est attrapé (retour à la ligne ou recul de 20 %). Seul 100 % de progression donne la victoire : si le chronomètre ou les manches s'épuisent avant, c'est match nul. Sol dégagé obligatoire.",
    child_run: "Soleil automatique + Robot B commandé par l'enfant : A chante la tête tournée, le téléphone crie « Soleil ! » en même temps que la pointe, et l'enfant fait avancer B pour de vrai avec le bouton « ▶ COURIR (B) » / « ■ STOP B » (marche avant 0x01, arrêt 0x0C). Le bouton reflète votre choix RUN/STOP : il ne repasse pas tout seul au vert à la fin d'une manche, appuyez sur STOP B pour désarmer. Si B marche encore à « Soleil ! », il est attrapé. Seul 100 % de progression donne la victoire, sinon match nul. Sol dégagé obligatoire.",
    child_solo: "Un enfant joue contre le Soleil (A) : avancez physiquement quand A chante, et figez-vous dès que A pointe en criant « Soleil ! ». À chaque manche, indiquez sur le téléphone « Attrapé » ou « Immobile » (ou laissez le verdict automatique). Robot B n'est pas obligatoire : s'il est connecté, il encourage l'enfant avec des gestes silencieux pendant que A parle, et le félicite en Henri à la victoire.",
    child_race: "Course à deux vers le Soleil : l'enfant avance physiquement pendant que Robot B avance sur sa barre virtuelle (gestes silencieux). Les deux barres montent vers 100 % vers A. Le Soleil (A) juge les deux. En cas d'égalité parfaite sur la ligne d'arrivée, l'enfant gagne. Nécessite A et B.",
    manual: "Télécommande libre et mode arbitre humain. « Lancer » fait simplement annoncer les règles par A puis laisse la main à la télécommande ci-dessous (qui fonctionne de toute façon dès que A est connecté) : chant avec « Soleil ! » robot, chant seul en laissant la tête tournée (l'humain crie « Soleil ! » quand il veut puis clique sur Pointer), pointe muette ou sonore, tête gauche/droite, gestes silencieux au choix sur A ou B, voix, et marche avant réelle (0x01) sur A ou B."
  };

  function isRunMode(mode) {
    return mode === "auto_run" || mode === "child_run";
  }

  function renderMode() {
    var mode = $("modeSelect").value || "show";
    $("modeDesc").textContent = MODE_DESCRIPTIONS[mode] || "";
    $("autoOptions").hidden = mode === "manual" || isRunMode(mode);
    $("runOptions").hidden = !isRunMode(mode);
    $("runSafetyWarn").hidden = !isRunMode(mode);
    $("autoVerdictRow").hidden = isRunMode(mode);
    $("runControlRow").hidden = !(mode === "child_run");
    if (mode !== "child_run" && !state.gameRunning) {
      state.childRunWanted = false;
      state.childRunOpen = false;
    }
    updateChildRunButton();
    if (!state.gameRunning) {
      state.activeMode = mode;
      updateBarsUI();
    }
  }

  function fmtCountdown(msLeft) {
    var s = Math.max(0, Math.ceil(msLeft / 1000));
    var mm = Math.floor(s / 60);
    var ss = s % 60;
    return pad2(mm) + ":" + pad2(ss);
  }

  function updateBarsUI() {
    var mode = currentMode();
    var showChild = mode === "child_solo" || mode === "child_race";
    var showB = mode === "show" || mode === "child_race" || isRunMode(mode);
    $("barChildRow").hidden = !showChild;
    $("barBRow").hidden = !showB;
    $("barChildFill").style.width = (Math.max(0, Math.min(1, state.pos.child)) * 100).toFixed(1) + "%";
    $("barChildText").textContent = Math.round(state.pos.child * 100) + " %";
    $("barBFill").style.width = (Math.max(0, Math.min(1, state.pos.B)) * 100).toFixed(1) + "%";
    $("barBText").textContent = Math.round(state.pos.B * 100) + " %";
    $("barBLabel").textContent = isRunMode(mode)
      ? "Robot B (distance réelle parcourue vers le Soleil)"
      : mode === "child_race"
        ? "Robot B (progression du robot vers le Soleil)"
        : "Robot B (progression virtuelle vers le Soleil)";
    $("progressPanel").hidden = false;
    if (mode === "manual" && !state.gameRunning) {
      $("roundInfo").textContent = "Télécommande libre";
      $("scoreInfo").textContent = "";
    } else {
      var clock = isRunMode(mode) && state.runDeadlineMs
        ? " · " + fmtCountdown(state.runDeadlineMs - now()) + " restantes"
        : "";
      $("roundInfo").textContent = (state.round > 0
        ? ("Manche " + state.round + (state.maxRounds ? " / " + state.maxRounds : ""))
        : "Manche 0") + clock;
      $("scoreInfo").textContent = showChild && showB
        ? ("Enfant " + Math.round(state.pos.child * 100) + " % · B " + Math.round(state.pos.B * 100) + " %")
        : showChild
          ? ("Enfant " + Math.round(state.pos.child * 100) + " %")
          : showB ? ("B " + Math.round(state.pos.B * 100) + " %") : "";
    }
  }

  function renderAutoStand() {
    var rows = [];
    var anyBad = false;
    ["A", "B"].forEach(function (k) {
      var l = state.links[k];
      if (!isLinkUp(l)) return;
      var v = isSim(l) ? (l.simAutoStand !== undefined ? l.simAutoStand : l.autoStand) : l.autoStand;
      if (v === undefined || v === null) {
        rows.push(l.tag + " : état de posture inconnu (pas de réponse 0x0F)");
        anyBad = true;
      } else if (v !== 1) {
        rows.push(l.tag + " : posture automatique = " + v + " (≠ 1)");
        anyBad = true;
      } else {
        rows.push(l.tag + " : posture automatique = 1");
      }
    });
    $("autostandWarn").hidden = !anyBad;
    $("autoStandState").textContent = rows.join(" · ");
  }

  function checkAutoStandGate(links) {
    renderAutoStand();
    var bad = [];
    links.forEach(function (l) {
      var v = isSim(l) ? l.simAutoStand : l.autoStand;
      if (v !== 1) bad.push(l.tag + " (" + (v === undefined || v === null ? "inconnu" : v) + ")");
    });
    if (!bad.length) return true;
    if ($("chkAllowAutoStand0").checked) {
      log("case de dérogation cochée : jeu autorisé malgré autoStand ≠ 1 sur " + bad.join(", "), "warn");
      return true;
    }
    var msg = "Jeu automatique bloqué : réglage de posture (autoStand) ≠ 1 ou inconnu sur " +
      bad.join(", ") + ". Cette page ne bascule jamais ce réglage à votre place : ouvrez l'application K One, " +
      "activez « auto-stand » si vous le souhaitez, fermez complètement K One, puis reconnectez ce robot ici. " +
      "Ou cochez la case de dérogation « autoriser le jeu même si autoStand ≠ 1 ».";
    $("preflightResult").textContent = msg;
    setCaption("Vérifiez autoStand dans K One", "bad");
    setStageSub("le jeu n'a envoyé aucune commande de mouvement");
    log(msg, "bad");
    return false;
  }

  function renderStatus() {
    var a = state.links.A, b = state.links.B;
    var aName = a.simulated ? "simulation" : (a.device ? (a.device.name || a.device.id || "appareil") : null);
    var bName = b.simulated ? "simulation" : (b.device ? (b.device.name || b.device.id || "appareil") : null);
    $("soleilInfo").textContent = "Soleil (A, Denise) : " +
      (isLinkUp(a) ? aName + " — " + (isSim(a) && !a.connected ? "simulé" : "connecté") : "non connecté");
    $("moverInfo").textContent = "Robot B (Henri) : " +
      (isLinkUp(b) ? bName + " — " + (isSim(b) && !b.connected ? "simulé" : "connecté") : "non connecté");

    if (state.gameRunning) setStatus("En jeu (" + state.activeMode + ")", "ok");
    else if (isLinkUp(a) && isLinkUp(b)) setStatus("2 robots connectés", "ok");
    else if (isLinkUp(a)) setStatus("Soleil (A) connecté", "ok");
    else if (isLinkUp(b)) setStatus("Robot B seul", "warn");
    else setStatus("Déconnecté", "off");
  }

  function renderButtons() {
    var busy = state.gameRunning || state.manualBusy;
    var motionIds = [
      "mBtnChantSoleil", "mBtnSilentCycle", "mBtnChantOnly", "mBtnPointSilent",
      "mBtnPointSound", "mBtnNeutral", "mBtnAwayLeft", "mBtnAwayRight",
      "mBtnScanLeft", "mBtnScanRight", "mBtnTiltL", "mBtnTiltR", "mBtnCross",
      "mBtnHello", "mBtnFire", "mBtnCelebrateSilent",
      "mBtnRunForwardA", "mBtnRunForwardB", "mBtnRunStop"
    ];
    motionIds.forEach(function (id) { $(id).disabled = busy; });
    $("btnChildRunStop").disabled = !(currentMode() === "child_run" &&
      isLinkUp(state.links.B) && !state.softStop && !state.blocked &&
      !state.links.B.needsReconnect);
    $("mBtnSaySoleil").disabled = state.gameRunning || state.links.A.speechPending > 0;
    $("mBtnSayMover").disabled = state.gameRunning || state.links.B.speechPending > 0;
    $("btnStartGame").disabled = busy;
    $("btnSoftStop").disabled = !state.gameRunning;
    $("btnCalibrate").disabled = busy;
    $("btnReady").hidden = !state.blocked;
  }

  function renderCalTable() {
    var rows = [];
    rows.push("<tr><th>Script</th><th>Durée</th><th>Origine</th></tr>");
    var paths = [];
    Object.keys(DATA.scripts).forEach(function (k) { paths.push(DATA.scripts[k]); });
    Object.keys(DATA.silentClones).forEach(function (k) { paths.push(DATA.silentClones[k]); });
    paths.push(DATA.finale.path);
    var seen = {};
    paths.forEach(function (p) {
      if (seen[p]) return;
      seen[p] = true;
      var meta = DATA.scriptsByPath[p] || {};
      var measured = state.measuredClocks[p];
      var sec = clockFor(p);
      var src;
      if (measured) src = "mesuré téléphone";
      else if (p === DATA.finale.path || meta.clockSource) src = "banc (" + escHtml(meta.clockSource || "mesuré") + ")";
      else src = "estimation";
      var tag = isSilentPath(p) ? "muet" : "sonore";
      var nm = p.split("/").pop();
      rows.push("<tr><td>" + escHtml(nm) + "</td><td>" + sec.toFixed(3) + " s</td><td>" +
                src + (measured ? "" : " · " + tag) + "</td></tr>");
    });
    $("calTable").innerHTML = "<table>" + rows.join("") + "</table>";
  }

  function renderAll() {
    renderStatus();
    renderAutoStand();
    renderMode();
    updateBarsUI();
    renderButtons();
  }

  // ----------------------------------------------------------- BLE linking
  function bluetoothOptions() {
    var options = { optionalServices: [DATA.service] };
    if ($("chkAll").checked) options.acceptAllDevices = true;
    else options.filters = [{ namePrefix: "K1" }, { services: [DATA.service] }];
    return options;
  }

  function checkBluetoothAvailable() {
    if (typeof navigator === "undefined" || !navigator.bluetooth ||
        (typeof window !== "undefined" && window.isSecureContext === false)) {
      $("envWarn").hidden = false;
      log("Web Bluetooth indisponible : ouvrez dans Chrome (Android ou PC) via http://localhost ou https.", "bad");
      setStatus("Web Bluetooth indisponible", "bad");
      return false;
    }
    $("envWarn").hidden = true;
    return true;
  }

  function samePhysicalDevice(d1, d2) {
    if (!d1 || !d2) return false;
    if (d1.id && d2.id && d1.id === d2.id) return true;
    if (d1.name && d2.name && d1.name === d2.name) return true;
    return false;
  }

  function attachSimulated(link) {
    clearLinkSimTimers(link);
    link.simulated = true;
    link.connected = false;
    link.device = null;
    link.char = null;
    link.server = null;
    link.aborted = false;
    link.needsReconnect = false;
    link.autoStand = link.simAutoStand;
    link.folderCache = {};
    link.action = null;
    link.speaking = false;
    link.stream = { remainder: new Uint8Array(0) };
    syncFlags();
    log(tagOf(link) + "lien de simulation prêt (aucune trame Bluetooth ne sera envoyée)", "info");
    renderAll();
    return Promise.resolve(link);
  }

  function clearLinkSimTimers(link) {
    (link.simTimers || []).forEach(function (id) { clearTimeout(id); });
    link.simTimers = [];
    if (link.action && link.action.timers) clearSimActionTimers(link.action);
  }

  function cleanupLink(link) {
    clearLinkSimTimers(link);
    var device = link.device;
    link.connected = false;
    link.simulated = false;
    link.char = null;
    link.server = null;
    link.device = null;
    link.action = null;
    link.walking = false;
    link.speaking = false;
    link.dirCollect = null;
    link.folderCache = {};
    link.stream = { remainder: new Uint8Array(0) };
    link.autoStand = undefined;
    link.state = null;
    link.stateAt = 0;
    link.speechPending = 0;
    if (device && device.gatt && device.gatt.connected) {
      try { device.gatt.disconnect(); } catch (e) { /* already gone */ }
    }
  }

  function onLinkDisconnected(link, device) {
    if (link.device !== device) return;   // stale event from an earlier device
    var wasBusy = !!(link.action && !link.action.done) || link.walking || link.speaking ||
                  state.gameRunning || state.manualBusy;
    log(tagOf(link) + "liaison Bluetooth interrompue par l'appareil", "warn");
    cleanupLink(link);
    if (wasBusy) {
      stopPhoneAudioNow();
      link.needsReconnect = true;
      state.abort = true;
      state.blocked = true;
      state.softStop = true;
      state.runId += 1;
      resolveVerdict(null);
      log("connexion perdue en pleine activité : surveillez le robot. Une fois immobile, reconnectez puis réarmez.", "bad");
    }
    syncFlags();
    renderAll();
  }

  function connectReal(link) {
    if (!isLinkUp(link) || link.needsReconnect) {
      if (!checkBluetoothAvailable()) return Promise.reject(new Error("Web Bluetooth indisponible"));
    } else if (link.connected) {
      return Promise.resolve(link);
    }

    log(tagOf(link) + "ouverture du sélecteur Bluetooth — choisissez le robot du rôle " + link.tag, "info");
    setStatus("Choix Bluetooth pour " + link.tag + "…", "wait");
    var chosen = null;
    return navigator.bluetooth.requestDevice(bluetoothOptions()).then(function (device) {
      chosen = device;
      var other = otherLink(link);
      if (other.device && isLinkUp(other) && samePhysicalDevice(device, other.device)) {
        throw new Error("Vous avez choisi le même robot (" + (device.name || device.id) +
                        ") pour A et B. Choisissez deux robots différents.");
      }
      cleanupLink(link);   // drop any stale link object before rebinding
      link.device = device;
      device.addEventListener("gattserverdisconnected", function () {
        onLinkDisconnected(link, device);
      });
      log(tagOf(link) + "appareil choisi : " + (device.name || "(sans nom)"), "info");
      return device.gatt.connect();
    }).then(function (server) {
      link.server = server;
      return server.getPrimaryService(DATA.service);
    }).then(function (service) {
      return service.getCharacteristic(DATA.characteristic);
    }).then(function (ch) {
      link.char = ch;
      link.stream = { remainder: new Uint8Array(0) };
      return ch.startNotifications();
    }).then(function () {
      link.char.addEventListener("characteristicvaluechanged", function (event) {
        onValue(link, event);
      });
      link.connected = true;
      link.simulated = false;
      link.aborted = false;
      link.needsReconnect = false;
      link.preflightDone = false;
      syncFlags();
      log(tagOf(link) + "connecté et notifications actives (K One fermé ?). Aucune bascule de posture envoyée.", "ok");
      // Read-only state query on an idle link so the posture banner is honest.
      return queryState(link).then(function () { return link; }, function () { return link; });
    }).then(function (l) {
      renderAll();
      return l;
    }).catch(function (err) {
      log(tagOf(link) + "échec de connexion : " + describe(err), "bad");
      if (chosen && (!link.connected)) cleanupLink(link);
      setStatus("Déconnecté", "off");
      renderAll();
      throw err;
    });
  }

  function connectSoleil() {
    if (state.gameRunning) return Promise.resolve(state.links.A);
    var link = state.links.A;
    if (isRehearse() && !link.connected) return attachSimulated(link);
    return connectReal(link);
  }

  function connectMover() {
    if (state.gameRunning) return Promise.resolve(state.links.B);
    var link = state.links.B;
    if (isRehearse() && !link.connected) return attachSimulated(link);
    return connectReal(link);
  }

  // Sequential choosers: Windows/Android stacks dislike two simultaneous choosers.
  function connectBoth() {
    if (state.gameRunning) return Promise.resolve(false);
    return connectSoleil().then(function () {
      return connectMover();
    }).then(function () {
      return true;
    }).catch(function (err) {
      log("connexion des deux robots interrompue : " + describe(err), "bad");
      return false;
    });
  }

  function disconnect() {
    state.runId += 1;
    state.manualSeq += 1;
    if (state.runClockTimer) {
      clearInterval(state.runClockTimer);
      state.runClockTimer = null;
    }
    state.childRunWanted = false;
    state.childRunOpen = false;
    state.childRunCtrl = null;
    state.runDeadlineMs = null;
    var stops = [];
    [state.links.A, state.links.B].forEach(function (l) {
      if (isLinkUp(l) && (l.action || l.walking || l.speaking || state.gameRunning)) {
        stops.push(sendFrame(l, "stop", null, "stop avant déconnexion").then(function () {}, function () {}));
      }
    });
    state.abort = true;
    state.softStop = true;
    resolveVerdict(null);
    stopPhoneAudioNow();
    return Promise.all(stops).then(function () {
      return sleepMs(120);
    }).then(function () {
      cleanupLink(state.links.A);
      cleanupLink(state.links.B);
      state.gameRunning = false;
      state.manualBusy = false;
      state.abort = false;
      state.blocked = false;
      state.softStop = false;
      state.needsReconnect = false;
      syncFlags();
      setCaption("…", "");
      setStageState("en attente", "");
      setStageSub("");
      log("déconnecté", "info");
      renderAll();
      return true;
    });
  }

  // ---------------------------------------------------------- pre-game gates
  function ensureLinksForMode(mode) {
    var needA = true;
    var needB = mode === "show" || mode === "child_race" || isRunMode(mode);
    if (isRehearse()) {
      var jobs = [];
      if (needA && !isLinkUp(state.links.A)) jobs.push(attachSimulated(state.links.A));
      if (needB && !isLinkUp(state.links.B)) jobs.push(attachSimulated(state.links.B));
      return Promise.all(jobs).then(function () { return true; });
    }
    var missing = [];
    if (needA && !isLinkUp(state.links.A)) missing.push("le Soleil (A)");
    if (needB && !isLinkUp(state.links.B)) missing.push("Robot B (coureur)");
    if (missing.length) {
      var msg = "Ce scénario demande " + missing.join(" et ") +
        ". Connectez-le(s) d'abord (ou cochez « Répétition sans robot »).";
      $("preflightResult").textContent = msg;
      setCaption(msg, "bad");
      log(msg, "warn");
      return Promise.resolve(false);
    }
    return Promise.resolve(true);
  }

  function checkDistinctRobots() {
    var a = state.links.A, b = state.links.B;
    if (isLinkUp(a) && isLinkUp(b) && !a.simulated && !b.simulated &&
        samePhysicalDevice(a.device, b.device)) {
      log("A et B pointent vers le même appareil physique — refusé.", "bad");
      return false;
    }
    return true;
  }

  function gateAutoRun(links, opts) {
    opts = opts || {};
    if (!checkDistinctRobots()) return Promise.resolve(false);
    return preflightLinks(links, false).then(function (pfOk) {
      if (!pfOk) return false;
      if (!opts.skipAutoStandGate && !checkAutoStandGate(links)) return false;
      for (var i = 0; i < links.length; i++) {
        var l = links[i];
        if (l.needsReconnect || state.blocked || state.abort) {
          log("pré-jeu refusé : " + l.tag + " doit être reconnecté et/ou réarmé avant tout mouvement.", "bad");
          return false;
        }
      }
      return true;
    });
  }

  function preflightLinks(links, force) {
    var seq = links.map(function (l) { return preflightLink(l, { force: force }); });
    var missingAll = [];
    return Promise.all(seq).then(function (results) {
      var allOk = true;
      results.forEach(function (r) {
        if (r.skipped) { allOk = false; missingAll.push("lien " + r.link + " non connecté"); return; }
        if (!r.ok) {
          allOk = false;
          missingAll.push("[" + r.link + "] " + formatMissing(r.missingByFolder, 5));
          log("[" + r.link + "] détail fichiers manquants : " +
              FOLDERS.map(function (f) {
                return r.missingByFolder[f].length ? f + "/: " + r.missingByFolder[f].join(", ") : "";
              }).filter(Boolean).join(" | "), "bad");
        }
      });
      var out = $("preflightResult");
      if (allOk) {
        out.textContent = "Cartes vérifiées OK (" + links.map(function (l) { return l.tag; }).join(", ") +
                          ") : " + preflightOkText();
      } else {
        out.textContent = "Fichiers manquants sur la carte SD — AUCUN mouvement lancé.\n" + missingAll.join("\n") +
          "\n\nCorrection : branchez la carte en USB, copiez build/soleil/card/ (ou lancez tools/soleil.py --copy D:\\ " +
          "avec le Python Windows qui refuse d'écraser les fichiers différents), DÉBRANCHEZ l'USB, puis éteignez " +
          "et rallumez le robot avant de reconnecter ici.";
      }
      log(allOk ? "pré-vérification 0xE2 : OK" : "pré-vérification 0xE2 : fichiers manquants", allOk ? "ok" : "bad");
      return allOk;
    });
  }

  function queryAllStates() {
    var links = [];
    if (isLinkUp(state.links.A)) links.push(state.links.A);
    if (isLinkUp(state.links.B)) links.push(state.links.B);
    if (!links.length) {
      $("preflightResult").textContent = "Aucun robot connecté.";
      return Promise.resolve([]);
    }
    return Promise.all(links.map(function (l) { return queryState(l); })).then(function (sts) {
      var parts = [];
      sts.forEach(function (st, i) {
        var who = links[i].tag;
        if (!st) parts.push("[" + who + "] pas de réponse 0x0F");
        else parts.push("[" + who + "] batterie " + st.battery + " %, volume " + st.volume +
                        ", progression " + st.progress + ", autoStand=" + st.autoStand +
                        ", autoTurn=" + st.autoTurn + ", autoPose=" + st.autoPose + ", autoOff=" + st.autoOff);
      });
      $("preflightResult").textContent = parts.join("\n");
      renderAutoStand();
      return sts;
    });
  }

  // -------------------------------------------------------- chant + point
  function nextAwaySide() {
    state.awayToggle = !state.awayToggle;
    return state.awayToggle ? "left" : "right";
  }

  function nextPointSide() {
    state.pointToggle = !state.pointToggle;
    return state.pointToggle ? "right" : "left";
  }

  // Runs with audioChain AND linkA.taskChain already held by chantSequence.
  // B's attempt (if requested) uses only B's silent scripts on B.taskChain.
  function chantSequence(opts) {
    opts = opts || {};
    var linkA = state.links.A;
    return withAudio(function () {
      return chainOn(linkA, "taskChain", function () {
        return chantSequenceLocked(linkA, opts);
      });
    });
  }

  function chantSequenceLocked(linkA, opts) {
    checkRunnable(linkA);
    var awaySide = opts.awaySide || nextAwaySide();
    var pointSide = opts.pointSide || nextPointSide();
    var awayPath = DATA.scripts["soleil away " + awaySide];

    setCaption("Le Soleil se détourne…", "action");
    setStageSub("ne bougez pas encore — attendez le chant");

    return rawAction(linkA, awayPath, {}).then(function () {
      if (state.softStop) return { softStopped: true };

      var mode = voiceMode();
      var chantPool = DATA.pools.chants;
      var chantId = String(opts.chantId || pick(chantPool));
      var chantClip = clipEntry(chantId);
      var chantSec = Number(chantClip.seconds);
      var chantPath = chantClip.path;

      setCaption("Un… deux… trois…", "speech");
      setStageState("chant", "wait");
      setStageSub("tête de côté : avancez !");
      log(tagOf(linkA) + "chant " + (mode === "sync" ? "SYNCHRO robot+téléphone " :
                                      mode === "phone" ? "TÉLÉPHONE " : "robot ") +
          chantPath + " (" + chantSec.toFixed(2) + " s)", "line");

      var attempt = null;
      var chantDispatchedAt = now();
      linkA.speaking = true;
      linkA.chantCount += 1;
      linkA.lastChant = { path: chantPath, at: chantDispatchedAt, mode: mode };

      // Chant is "done" only when BOTH robot estimate and phone onended (+ tail
      // pad) have finished, so the blind window never starts while a speaker is
      // still saying "trois". Anchor t=0 at the first sound onset.
      var chantDoneP = speakCombined(linkA, chantClip, {
        withRobot: mode !== "phone",
        withPhone: mode !== "robot",
        offsetMs: syncOffsetMs("voice"),
        padS: Number(DATA.timing.chantTailPadS),
        onAnchor: function (tSoundStart) {
          chantDispatchedAt = tSoundStart;
          linkA.lastChant.at = tSoundStart;
          if (opts.withMoverB && isLinkUp(state.links.B) && !state.softStop && !state.abort) {
            attempt = startMoverAttempt(state.links.B, chantSec,
                                        $("difficulty").value || "normal", tSoundStart);
          }
          if (opts.runnerB && isLinkUp(state.links.B) && !state.softStop && !state.abort) {
            if (opts.childRun) {
              state.childRunOpen = true;
              updateChildRunButton();
              if (state.childRunWanted) opts.runnerB.start();
            } else {
              opts.runnerB.start();
            }
          }
        }
      });

      return chantDoneP.then(function () {
        linkA.speaking = false;
        if (state.softStop || state.abort) {
          if (attempt) { attempt.cancelled = true; attempt.roundOver = true; }
          if (opts.runnerB) opts.runnerB.freeze();
          if (opts.childRun) {
            // Keep the child's RUN/STOP choice; only the round window closes.
            state.childRunOpen = false;
            updateChildRunButton();
          }
          return { softStopped: true, attempt: attempt, chantId: chantId, chantSec: chantSec };
        }

        // Local-only secret pause: never stored on state, never shown in DOM,
        // never logged before T_soleil has passed.
        var extraPause = randRange(DATA.timing.extraPauseMinS, DATA.timing.extraPauseMaxS);
        setCaption("… silence …", "speech");
        setStageSub("immobile comme une statue");

        return sleepCancellable(extraPause * 1000).then(function () {
          // ---- T_soleil: synchronous snapshot BEFORE launching the point ----
          var tSoleil = now();
          if (attempt) {
            attempt.tSoleil = tSoleil;
            var act = attempt.action;
            var m = !!(act && act.sentAt !== null && act.sentAt !== undefined && act.sentAt <= tSoleil) ||
                     !!(act && act.moved);
            var f = !!(act && act.done && act.doneAt && act.doneAt <= tSoleil);
            attempt.movedAtSoleil = m;
            attempt.finishedAtSoleil = f;
            attempt.outcomeAtSoleil = !m ? "no-move" : (f ? "clean" : "caught");
            attempt.roundOver = true;
            if (!m) attempt.cancelled = true;   // cancel any not-yet-started late B move
          }
          setStageState("pointe !", "bad");
          setStageSub("plus personne ne bouge !");

          var runner = opts.runnerB || null;
          var runnerInfo = null;
          if (runner) {
            var tJudge = now();
            var actBurst = runner.burst;
            var stoppedBeforeSoleil = function (rec) {
              return !!(rec && rec.stopAt !== null && rec.stopAt <= tJudge);
            };
            // Caught ONLY if a 0x01 burst was still active (0x0C not yet sent)
            // when the Soleil shouted. A burst already stopped by 0x0C is clean
            // even if its settle timer or JS callback has not finished yet.
            var caught = !!(actBurst && !stoppedBeforeSoleil(actBurst));
            var cleanBursts = runner.burstsDone.filter(stoppedBeforeSoleil).length +
                              (stoppedBeforeSoleil(actBurst) ? 1 : 0);
            runnerInfo = {
              inFlight: !!runner.inFlight,
              cleanBursts: cleanBursts,
              bursts: runner.bursts,
              caught: caught
            };
            if (opts.childRun) {
              // T_soleil freezes the runner for safety but does NOT toggle the
              // child's RUN/STOP choice; the button must keep reflecting intent.
              state.childRunOpen = false;
              updateChildRunButton();
            }
            if (runnerInfo.caught) {
              log(tagOf(runner.link) + "attrapé en pleine marche à « Soleil ! » : fin de l'impulsion (0x0C) avant la pointe", "warn");
            } else if (cleanBursts > 0) {
              log(tagOf(runner.link) + "arrêté avant « Soleil ! » (" + cleanBursts +
                  " impulsion(s) propres) — B avance", "ok");
            }
          }
          // A caught runner finishes its current burst + 0x0C + settle before
          // A points: never interrupt a moving robot mid-stride.
          var settleP = runner ? runner.freeze() : Promise.resolve();
          return settleP.then(function () {
            if (state.softStop || state.abort) return { softStopped: true };
            return runPointLocked(linkA, pointSide, { silentPoint: !!opts.silentPoint }).then(function (pointOut) {
              var usedPointPath = pointOut.pointPath;
              // Post-reveal log only (point has already snapped): safe to log window.
              log("fenêtre aveugle de la manche = " +
                  ((chantSec + Number(DATA.timing.chantTailPadS) + extraPause)).toFixed(2) +
                  " s après le chant (" + chantSec.toFixed(2) + " s) ; pointe " + usedPointPath, "info");
              return {
                point: pointOut.point,
                attempt: attempt,
                runner: runnerInfo,
                chantId: chantId,
                chantSec: chantSec,
                pointPath: usedPointPath,
                awaySide: awaySide,
                pointSide: pointSide,
                tSoleil: tSoleil
              };
            });
          });
        });
      }, function (err) {
        linkA.speaking = false;
        if (attempt) { attempt.cancelled = true; attempt.roundOver = true; }
        if (opts.runnerB) opts.runnerB.freeze();
        if (opts.childRun) {
          state.childRunOpen = false;
          updateChildRunButton();
        }
        throw err;
      });
    });
  }

  // Chant only, then HOLD head aside indefinitely until user presses a point button.
  function chantOnlyLocked(linkA) {
    checkRunnable(linkA);
    var awaySide = nextAwaySide();
    var awayPath = DATA.scripts["soleil away " + awaySide];
    return rawAction(linkA, awayPath, {}).then(function () {
      var mode = voiceMode();
      var chantId = String(pick(DATA.pools.chants));
      var clip = clipEntry(chantId);
      setCaption("Un… deux… trois…", "speech");
      setStageState("chant", "wait");
      setStageSub("tête tournée — à vous de crier « Soleil ! » puis de cliquer sur « Pointer »");
      linkA.speaking = true;
      linkA.chantCount += 1;
      linkA.lastChant = { path: clip.path, at: now(), mode: mode };
      return speakCombined(linkA, clip, {
        withRobot: mode !== "phone",
        withPhone: mode !== "robot",
        offsetMs: syncOffsetMs("voice"),
        padS: Number(DATA.timing.chantTailPadS)
      }).then(function () {
        linkA.speaking = false;
        log(tagOf(linkA) + "chant terminé, tête maintenue de côté : le joueur humain décide du moment de « Soleil ! »", "info");
        setStageSub("tête tournée — cliquez « Pointer en silence » (humain crie) ou « Pointer + Soleil ! »");
        return { headHeldAside: true };
      }, function (err) {
        linkA.speaking = false;
        throw err;
      });
    });
  }

  function startMoverAttempt(linkB, chantSec, difficulty, startRefMs) {
    var plan = planMoverMove(chantSec, difficulty, state.rng);
    var attempt = {
      plan: plan,
      path: plan.path,
      action: null,
      cancelled: false,
      roundOver: false,
      dispatchedAt: null,
      tSoleil: null,
      movedAtSoleil: false,
      finishedAtSoleil: false,
      outcomeAtSoleil: "no-move",
      done: false,
      hardError: null,
      promise: null
    };
    log(tagOf(linkB) + "coureur B prépare : " + plan.label + " (gain " +
        (plan.gain * 100).toFixed(0) + " %, départ planifié à +" + plan.startDelay.toFixed(2) + " s du chant)", "info");

    attempt.promise = (function () {
      var targetMs = startRefMs + plan.startDelay * 1000;
      function waitTurn() {
        if (attempt.cancelled || attempt.roundOver || state.abort || state.softStop ||
            linkB.aborted || !isLinkUp(linkB)) return Promise.resolve(attempt);
        var left = targetMs - now();
        if (left <= 0) {
          if (attempt.cancelled || attempt.roundOver || state.abort || state.softStop) return Promise.resolve(attempt);
          return doAction(linkB, plan.path, { attempt: attempt }).then(function (res) {
            attempt.done = true;
            attempt.doneResult = res;
            return attempt;
          }, function (err) {
            attempt.cancelled = true;
            if (!isAbortLike(err)) attempt.hardError = err;
            log(tagOf(linkB) + "mouvement du coureur interrompu/échoué : " + describe(err), isAbortLike(err) ? "warn" : "bad");
            return attempt;
          });
        }
        return sleepMs(Math.min(25, Math.max(5, left))).then(waitTurn);
      }
      return waitTurn();
    })();

    return attempt;
  }

  // ----------------------------------------------------------- child verdict
  function clearVerdictTimers() {
    if (state.verdictTimer) {
      clearTimeout(state.verdictTimer);
      state.verdictTimer = null;
    }
  }

  function resolveVerdict(value) {
    var fn = state.verdictResolve;
    clearVerdictTimers();
    state.verdictResolve = null;
    $("verdictRow").hidden = true;
    if (fn) fn(value);
  }

  function verdict(value) {
    if (!state.verdictResolve) {
      log("aucune décision de verdict en attente (clic « " + value + " » ignoré)", "info");
      return false;
    }
    log("verdict humain : " + (value === "caught" ? "ATTRAPE (a bougé)" : "IMMOBILE"), "info");
    // Enqueue referee whistle/chime on audioChain BEFORE resolving the verdict,
    // so FIFO audioChain order plays the effect first and the line right after.
    var fxP = playFxSerialized(value === "caught" ? "whistle" : "chime");
    void fxP;
    resolveVerdict(value);
    return true;
  }

  function waitChildVerdict() {
    clearVerdictTimers();
    state.verdictResolve = null;
    $("verdictRow").hidden = false;
    var auto = $("chkAutoVerdict").checked;
    $("verdictHint").textContent = auto
      ? "L'enfant doit être immobile pendant que le Soleil pointe. Si personne n'appuie, verdict « Immobile » automatique dans " +
        Number(DATA.timing.verdictAutoS).toFixed(1) + " s."
      : "Arbitre humain : cliquez « Attrapé ! » si l'enfant a bougé, sinon « Immobile ! ». Aucun compte à rebours.";

    return new Promise(function (resolve) {
      state.verdictResolve = resolve;
      if (auto) {
        state.verdictTimer = setTimeout(function () {
          verdict("clean");
        }, Math.max(50, Number(DATA.timing.verdictAutoS) * 1000));
      }
    });
  }

  // ------------------------------------------------------------- game runner
  function gameCheck(gameSeq) {
    if (state.abort) throw abortError();
    if (state.gameSeq !== gameSeq) throw abortError();
    if (state.softStop) throw softStopSignal();
    if (state.blocked) throw makeError("mouvements bloqués", "blocked");
  }

  function acquireWake() {
    try {
      if (!navigator.wakeLock) return;
      navigator.wakeLock.request("screen").then(function (lock) {
        state.wake = lock;
      }, function () {});
    } catch (e) { /* optional */ }
  }

  function releaseWake() {
    try {
      if (state.wake) {
        state.wake.release();
        state.wake = null;
      }
    } catch (e) { /* ignore */ }
  }

  function silentCheerOnB() {
    var b = state.links.B;
    if (!isLinkUp(b)) return Promise.resolve();
    var keys = ["Tilt Left", "Tilt Right", "Cross Arms"];
    var key = pick(keys);
    return doAction(b, DATA.silentClones[key], {}).then(function () {}, function (err) {
      if (!isAbortLike(err) && !state.abort) log("[B] geste muet de soutien interrompu : " + describe(err), "warn");
    });
  }

  function sayIfEnabled(link, clipId) {
    if (!$("chkSpokenVerdicts").checked) {
      setCaption(clipEntry(clipId).text, "speech");
      return sleepCancellable(0.3 * 1000).then(function () { return null; });
    }
    return speak(link, clipId, {});
  }

  var STATUE_CLIPS = ["2014", "2016"];

  function runShowRound(gameSeq, roundNum) {
    return chantSequence({ withMoverB: true, silentPoint: false }).then(function (res) {
      if (res.softStopped) throw softStopSignal();
      gameCheck(gameSeq);
      var attempt = res.attempt;
      var afterB = attempt ? attempt.promise : Promise.resolve();
      return afterB.then(function () {
        if (attempt && attempt.hardError) throw attempt.hardError;
        gameCheck(gameSeq);

        var strict = $("chkStrictReset").checked;
        var oc = attempt ? attempt.outcomeAtSoleil : "no-move";
        var nextB = state.pos.B;
        var lineId = null;
        var moverReact = null;

        if (oc === "clean") {
          nextB = Math.min(1, state.pos.B + attempt.plan.gain);
          lineId = nextB >= 0.55 ? String(pick(DATA.pools.tension)) : "2015";
          setCaption("B est passé inaperçu !", "action");
          moverReact = DATA.pools.moverClean;
        } else if (oc === "caught") {
          nextB = strict ? 0 : Math.max(0, state.pos.B - Number(DATA.timing.nonStrictPenalty));
          lineId = String(pick(DATA.pools.caught));
          setCaption("Je t'ai vu bouger !", "bad");
          moverReact = DATA.pools.moverCaught;
        } else {
          nextB = state.pos.B;   // unchanged, no penalty
          lineId = String(pick(STATUE_CLIPS));
          setCaption("B est resté statue !", "done");
        }

        // Referee effect first (enqueued before A's line on audioChain, never
        // overlapping it); A's line next; B's bar update after B's move + line.
        var fxP = playFxSerialized(oc === "caught" ? "whistle" : oc === "clean" ? "chime" : null);
        void fxP;
        return sayIfEnabled(state.links.A, lineId).then(function () {
          gameCheck(gameSeq);
          state.pos.B = nextB;
          updateBarsUI();
          log("résultat manche " + roundNum + " : B " + oc + " → position " +
              (nextB * 100).toFixed(0) + " % (" + (attempt ? attempt.path : "-") + ")", "info");
          if (nextB >= 1 - 1e-9) return { winner: "B" };
          if (moverReact && $("chkSpokenVerdicts").checked && isLinkUp(state.links.B) &&
              (oc === "caught" || state.rng() < 0.25)) {
            return speak(state.links.B, String(pick(moverReact)), {}).then(function () {
              gameCheck(gameSeq);
              return { winner: null };
            });
          }
          return { winner: null };
        });
      });
    });
  }

  function runChildSoloRound(gameSeq, roundNum) {
    return chantSequence({ withMoverB: false, silentPoint: false }).then(function (res) {
      if (res.softStopped) throw softStopSignal();
      gameCheck(gameSeq);
      setCaption("Statue ! Ne bouge plus !", "action");
      return waitChildVerdict().then(function (v) {
        gameCheck(gameSeq);
        if (v !== "caught" && v !== "clean") throw softStopSignal();

        var strict = $("chkStrictReset").checked;
        var nextChild;
        var linePool;
        if (v === "caught") {
          nextChild = strict ? 0 : Math.max(0, state.pos.child - Number(DATA.timing.nonStrictPenalty));
          linePool = DATA.pools.caught;
          setCaption("Le Soleil t'a vu !", "bad");
        } else {
          nextChild = Math.min(1, state.pos.child + randRange(DATA.timing.childGainMin, DATA.timing.childGainMax));
          linePool = DATA.pools.clean;
          setCaption("Immobile, bravo !", "done");
        }
        state.pos.child = nextChild;
        updateBarsUI();

        // While A speaks the verdict, B (optional) runs a silent cheer gesture.
        var lineId = String(pick(linePool));
        var linePromise = sayIfEnabled(state.links.A, lineId);
        var cheerPromise = isLinkUp(state.links.B) ? silentCheerOnB() : Promise.resolve();

        return Promise.all([linePromise, cheerPromise]).then(function () {
          gameCheck(gameSeq);
          log("manche enfant " + roundNum + " : " + v + " → position enfant " +
              (nextChild * 100).toFixed(0) + " %", "info");
          if (nextChild >= 1 - 1e-9) return { winner: "child" };
          return { winner: null };
        });
      });
    });
  }

  function runChildRaceRound(gameSeq, roundNum) {
    return chantSequence({ withMoverB: true, silentPoint: false }).then(function (res) {
      if (res.softStopped) throw softStopSignal();
      gameCheck(gameSeq);
      var attempt = res.attempt;
      setCaption("Immobile, tous !", "action");
      var childVerdictP = waitChildVerdict();
      var bDoneP = attempt ? attempt.promise : Promise.resolve();

      return Promise.all([childVerdictP, bDoneP]).then(function (vals) {
        gameCheck(gameSeq);
        var v = vals[0];
        if (v !== "caught" && v !== "clean") throw softStopSignal();
        if (attempt && attempt.hardError) throw attempt.hardError;

        var strict = $("chkStrictReset").checked;
        var cNext = state.pos.child;
        if (v === "caught") cNext = strict ? 0 : Math.max(0, cNext - Number(DATA.timing.nonStrictPenalty));
        else cNext = Math.min(1, cNext + randRange(DATA.timing.childGainMin, DATA.timing.childGainMax));

        var oc = attempt ? attempt.outcomeAtSoleil : "no-move";
        var bNext = state.pos.B;
        if (oc === "caught") bNext = strict ? 0 : Math.max(0, bNext - Number(DATA.timing.nonStrictPenalty));
        else if (oc === "clean") bNext = Math.min(1, bNext + attempt.plan.gain);

        state.pos.child = cNext;
        state.pos.B = bNext;
        updateBarsUI();
        log("manche course " + roundNum + " : enfant " + v + " (" + (cNext * 100).toFixed(0) +
            " %), B " + oc + " (" + (bNext * 100).toFixed(0) + " %)", "info");

        var childWins = cNext >= 1 - 1e-9;
        var bWins = bNext >= 1 - 1e-9;
        // Ties go to the child.
        if (childWins || bWins) return { winner: childWins ? "child" : "B" };

        var lineId;
        if (v === "caught" || oc === "caught") lineId = String(pick(DATA.pools.caught));
        else if (oc === "no-move" && v === "clean") lineId = String(pick(STATUE_CLIPS));
        else lineId = String(pick(DATA.pools.clean));

        return sayIfEnabled(state.links.A, lineId).then(function () {
          gameCheck(gameSeq);
          return { winner: null };
        });
      });
    });
  }

  // Shared round resolution for the two real-locomotion race modes.
  function finishRunRound(gameSeq, roundNum, res, label) {
    gameCheck(gameSeq);
    var cfg = walkCfg();
    var rn = res.runner || { inFlight: false, cleanBursts: 0, bursts: 0, caught: false };
    var oc = rn.caught ? "caught" : (rn.cleanBursts > 0 ? "clean" : "no-move");
    var strict = $("chkStrictReset").checked;
    var nextB = state.pos.B;
    if (oc === "caught") {
      nextB = strict ? 0 : Math.max(0, state.pos.B - Number(DATA.timing.nonStrictPenalty));
      setCaption("Attrapé en pleine course !", "bad");
    } else if (oc === "clean") {
      nextB = Math.min(1, state.pos.B + rn.cleanBursts * cfg.gainPerBurst);
      setCaption("B a avancé de " + rn.cleanBursts + " impulsion(s) !", "action");
    } else {
      setCaption("B est resté sur la ligne", "done");
    }
    state.pos.B = nextB;
    updateBarsUI();
    log("manche " + label + " " + roundNum + " : B " + oc + " (" + rn.cleanBursts +
        " impulsions propres) → " + (nextB * 100).toFixed(0) + " %", "info");
    if (nextB >= 1 - 1e-9) return { winner: "B" };
    if (state.runDeadlineMs && now() >= state.runDeadlineMs) {
      log("chronomètre écoulé à " + (nextB * 100).toFixed(0) +
          " % : personne n'a atteint 100 %, match nul", "info");
      return { winner: "draw", timeUp: true };
    }
    var lineId = oc === "caught" ? String(pick(DATA.pools.caught))
      : oc === "clean" ? (nextB >= 0.55 ? String(pick(DATA.pools.tension)) : "2015")
      : String(pick(STATUE_CLIPS));
    var fxP = playFxSerialized(oc === "caught" ? "whistle" : oc === "clean" ? "chime" : null);
    void fxP;
    return sayIfEnabled(state.links.A, lineId).then(function () {
      gameCheck(gameSeq);
      return { winner: null };
    });
  }

  // Both robots autonomous: B really runs forward (0x01 bursts) while A is the
  // Soleil. Race against the countdown and the round limit.
  function runAutoRaceRound(gameSeq, roundNum) {
    var runner = startForwardRunner(state.links.B, {
      maxBursts: walkCfg().maxBurstsPerRound,
      label: "COURSE AUTO 0x01"
    });
    setCaption("Un… deux… trois…", "action");
    return chantSequence({ runnerB: runner, silentPoint: false }).then(function (res) {
      if (res.softStopped) throw softStopSignal();
      return finishRunRound(gameSeq, roundNum, res, "course auto");
    });
  }

  // A plays the Soleil autonomously; the child toggles B's real forward run
  // with btnChildRunStop; the phone plays « Soleil ! » synchronized with A's point.
  function runChildRunRound(gameSeq, roundNum) {
    state.childRunCtrl = startForwardRunner(state.links.B, {
      maxBursts: walkCfg().maxBurstsPerRound,
      label: "COURSE ENFANT 0x01"
    });
    setCaption("Un… deux… trois… (appuyez sur COURIR)", "action");
    return chantSequence({ runnerB: state.childRunCtrl, childRun: true, silentPoint: false }).then(function (res) {
      if (res.softStopped) throw softStopSignal();
      return finishRunRound(gameSeq, roundNum, res, "course enfant");
    });
  }

  function winSequence(winner, gameSeq) {
    gameCheck(gameSeq);
    var a = state.links.A, b = state.links.B;
    // Only 100 % progress wins. Time / round expiry is a draw: no victory
    // line, no celebration, no fanfare, just a neutral "Ouf, quel match !".
    var isDraw = winner === "draw";
    var lineId = isDraw ? "2022" : String(pick(DATA.pools.wins));
    var title = winner === "child" ? "Victoire de l'enfant !"
              : winner === "B" ? "Robot B touche le Soleil !"
              : "Match nul : personne n'a atteint 100 %";
    setCaption(title, "done");
    setStageState(isDraw ? "terminé" : "victoire", isDraw ? "warn" : "ok");
    setStageSub(isDraw
      ? "fin de partie sans vainqueur — seul 100 % donne la victoire"
      : "tout le monde peut souffler — célébration");

    var burst = [speak(a, lineId, {})];
    // B's celebration during A's line is ALWAYS a silent clone (fc fc tags).
    if (!isDraw && isLinkUp(b)) burst.push(doAction(b, DATA.silentClones["Celebrate"], {}));

    return Promise.all(burst).then(function () {
      gameCheck(gameSeq);
      // A returns to standing neutral after its own line (no walk).
      return doAction(a, DATA.scripts["soleil neutral"], {});
    }).then(function () {
      gameCheck(gameSeq);
      if (isDraw) return null;
      if (winner === "child" && isLinkUp(b)) {
        // Henri congratulates the winning child (sequential: nobody speaking now).
        return speak(b, "2109", {}).then(function () { gameCheck(gameSeq); });
      }
      if (winner === "B" && isLinkUp(b)) {
        return speak(b, String(pick(DATA.pools.moverWin)), {}).then(function () { gameCheck(gameSeq); });
      }
      return null;
    }).then(function () {
      gameCheck(gameSeq);
      if (isDraw) return null;
      // Finale inside ONE shared audioChain section, one taskChain per link:
      // - phone mode: robots run the silent Celebrate clone (no tags needed on
      //   card) together with the phone fanfare.
      // - sync/robot mode: phone fanfare plays first, then robots play the
      //   sounding factory Celebrate (with its 0b28 tag) — never overlapping.
      setCaption("Célébration !", "done");
      setStageState("bravo", "ok");
      var links = [a];
      if (isLinkUp(b)) links.push(b);
      var mode = voiceMode();
      if (mode === "phone") {
        log("finale téléphone (fanfare) + Celebrate muet sur " + links.length + " robot(s)", "stunt");
        return withAudio(function () {
          var parts = links.map(function (l) {
            return chainOn(l, "taskChain", function () {
              return rawAction(l, DATA.silentClones["Celebrate"], {});
            });
          });
          if (effectsEnabled()) parts.push(runPhoneFx("fanfare"));
          return Promise.all(parts);
        });
      }
      log("finale sonore " + DATA.finale.path + " sur " + links.length + " robot(s)" +
          (mode === "sync" ? " (+ fanfare téléphone avant)" : ""), "stunt");
      return withAudio(function () {
        var fxP = effectsEnabled() ? runPhoneFx("fanfare") : Promise.resolve();
        return fxP.then(function () {
          return Promise.all(links.map(function (l) {
            return chainOn(l, "taskChain", function () {
              return rawAction(l, DATA.finale.path, {});
            });
          }));
        });
      });
    });
  }

  function startGame() {
    if (state.gameRunning) return state.gamePromise || Promise.resolve(false);
    if (state.manualBusy) {
      log("une séquence télécommande/calibrage est en cours — attendez sa fin avant de lancer un scénario", "warn");
      return Promise.resolve(false);
    }
    if (state.abort || state.blocked) {
      log("mouvements bloqués : vérifiez que le robot est immobile puis appuyez sur « Robot immobile — réarmer »", "warn");
      return Promise.resolve(false);
    }

    var mode = $("modeSelect").value || "show";
    state.activeMode = mode;
    if (!checkDistinctRobots()) return Promise.resolve(false);
    unlockPhoneAudio();
    return ensureLinksForMode(mode).then(function (ok) {
      if (!ok) return false;
      if (!checkDistinctRobots()) return false;
      var links = [state.links.A];
      if (mode === "show" || mode === "child_race" || isLinkUp(state.links.B)) links.push(state.links.B);

      return preflightLinks(links, false).then(function (pfOk) {
        if (!pfOk) return false;
        if (mode !== "manual" || true) {
          // Gate posture on auto games AND on manual intro (never toggled).
          if (!checkAutoStandGate(links)) return false;
        }
        for (var i = 0; i < links.length; i++) {
          if (links[i].needsReconnect) {
            log("reconnexion requise sur " + links[i].tag + " avant de lancer un jeu.", "bad");
            return false;
          }
        }

        if (mode === "manual") {
          setStageState("télécommande", "ok");
          setStageSub("mode arbitre / télécommande libre prêt");
          return speak(state.links.A, "2023", {}).then(function () {
            setCaption("À vous de jouer !", "done");
            log("mode télécommande prêt — utilisez les boutons de la télécommande", "ok");
            renderAll();
            return true;
          });
        }

        var reqRounds = parseInt($("roundsSelect").value, 10);
        if (!isFinite(reqRounds) || reqRounds < 0) reqRounds = 8;
        var maxRounds = reqRounds === 0 ? Number(DATA.timing.maxRoundsCap || 25) : reqRounds;

        var mySeq = ++state.gameSeq;
        state.gameRunning = true;
        state.runId += 1;
        state.softStop = false;
        state.round = 0;
        state.maxRounds = maxRounds;
        state.pos = { child: 0, B: 0 };
        state.lastResult = null;
        state.walkBurstsTotal = 0;
        if (mode !== "child_run") state.childRunWanted = false;
        state.childRunOpen = false;
        state.childRunCtrl = null;
        state.runDeadlineMs = isRunMode(mode)
          ? now() + Math.max(10, Number($("runTimeSelect").value) || 120) * 1000
          : null;
        if (state.runClockTimer) clearInterval(state.runClockTimer);
        if (isRunMode(mode)) {
          state.runClockTimer = setInterval(updateBarsUI, 250);
          log("mode " + mode + " : marche avant réelle activée — " +
              (state.runDeadlineMs ? Math.round((state.runDeadlineMs - now()) / 1000) + " s" : "sans limite") +
              ", sol dégagé et prêt à rattraper", "warn");
        }
        renderAll();
        acquireWake();

        setCaption("Préparez-vous !", "action");
        setStageState("départ", "ok");
        setStageSub(isRunMode(mode)
          ? "ATTENTION : les robots avancent pour de vrai — sol dégagé, prêt à rattraper"
          : "sol dégagé, prêt à rattraper, écran au premier plan");

        var runP = (async function () {
          var winner = null;
          try {
            if ($("chkSpokenVerdicts").checked) {
              await speak(state.links.A, "2003", {});
              gameCheck(mySeq);
              if ((mode === "show" || mode === "child_race" || isRunMode(mode)) && isLinkUp(state.links.B)) {
                await speak(state.links.B, "2112", {});
                gameCheck(mySeq);
              }
            }

            for (var r = 1; r <= maxRounds; r++) {
              gameCheck(mySeq);
              if (state.runDeadlineMs && now() >= state.runDeadlineMs) {
                log("chronomètre écoulé avant la manche " + r + " à " +
                    (state.pos.B * 100).toFixed(0) + " % : match nul, personne n'a atteint 100 %", "info");
                winner = "draw";
                break;
              }
              state.round = r;
              updateBarsUI();
              setStageTitle("Manche " + r + (reqRounds === 0 ? " (jusqu'à victoire)" : " / " + maxRounds));

              var out;
              if (mode === "show") out = await runShowRound(mySeq, r);
              else if (mode === "child_solo") out = await runChildSoloRound(mySeq, r);
              else if (mode === "child_race") out = await runChildRaceRound(mySeq, r);
              else if (mode === "auto_run") out = await runAutoRaceRound(mySeq, r);
              else out = await runChildRunRound(mySeq, r);

              gameCheck(mySeq);
              if (out && out.winner) { winner = out.winner; break; }

              // Small breath + occasional robot B taunt between rounds (never
              // overlapping another voice: speak() serializes via audioChain).
              await sleepCancellable(0.35 * 1000);
              gameCheck(mySeq);
              if ((mode === "show" || mode === "child_race" || isRunMode(mode)) && isLinkUp(state.links.B) &&
                  $("chkSpokenVerdicts").checked && r < maxRounds && state.rng() < 0.22) {
                await speak(state.links.B, String(pick(DATA.pools.moverTaunt)), {});
              }
            }

            // In real-run modes 100 % is the ONLY win condition: time/round cap
            // without 100 % ends in a draw (no "Soleil wins" at 0 %). Virtual
            // show modes still close with the usual Soleil-held-the-line finale.
            if (!winner) winner = isRunMode(mode) ? "draw" : "soleil";
            await winSequence(winner, mySeq);
            gameCheck(mySeq);
            state.lastResult = {
              winner: winner,
              rounds: state.round,
              pos: { child: state.pos.child, B: state.pos.B }
            };
            setCaption(winner === "draw" ? "Match nul : aucun 100 %" : "Victoire !", "done");
            setStageSub("partie terminée — relancez quand vous voulez");
            log("partie terminée : " +
                (winner === "draw"
                  ? "match nul en " + state.round + " manche(s) — personne n'a atteint 100 %"
                  : "gagnant = " + winner + " en " + state.round + " manche(s)"), "ok");
            return true;
          } catch (err) {
            if (err && err.k1Kind === "softstop") {
              state.lastResult = { stopped: "soft" };
              setCaption("Arrêt propre", "done");
              setStageState("terminé", "ok");
              setStageSub("phase en cours terminée sans interruption");
              log("arrêt propre demandé : partie terminée à la fin de la phase en cours, sans nouvelle action", "warn");
              return true;
            }
            if (isAbortLike(err) || state.abort || state.gameSeq !== mySeq) {
              state.lastResult = { stopped: "abort" };
              log("partie interrompue (STOP / déconnexion) — aucune action supplémentaire", "warn");
              return false;
            }
            log("partie interrompue par une erreur : " + describe(err), "bad");
            if (!(state.links.A.needsReconnect || state.links.B.needsReconnect)) {
              state.blocked = true;   // unexpected error: verify robot still via btnReady
            }
            setStageState("arrêt erreur", "bad");
            setStageSub(describe(err));
            state.lastResult = { error: describe(err) };
            return false;
          } finally {
            if (state.runClockTimer) {
              clearInterval(state.runClockTimer);
              state.runClockTimer = null;
            }
            // Do not auto-clear childRunWanted: the button must keep showing
            // the child's RUN/STOP choice until they actually press STOP.
            state.childRunOpen = false;
            if (state.childRunCtrl) state.childRunCtrl.stop();
            if (state.gameSeq === mySeq) {
              state.gameRunning = false;
              resolveVerdict(null);
              releaseWake();
              renderAll();
            }
          }
        })();

        state.gamePromise = runP;
        return runP;
      });
    });
  }

  function setStageTitle(text) { $("stageTitle").textContent = text; }

  function softStop() {
    if (!state.gameRunning) {
      log("aucune partie automatique en cours", "info");
      return false;
    }
    state.softStop = true;
    state.childRunWanted = false;
    state.childRunOpen = false;
    if (state.childRunCtrl) state.childRunCtrl.stop();
    updateChildRunButton();
    resolveVerdict(null);
    setStageState("fin douce…", "warn");
    setStageSub("la parole ou le mouvement en cours se termine, puis arrêt");
    log("fin propre demandée par l'utilisateur : pas de 0x0C, fin de la phase en cours puis arrêt", "warn");
    renderAll();
    return true;
  }

  function stop() {
    state.abort = true;
    state.blocked = true;
    state.softStop = true;
    state.childRunWanted = false;
    state.childRunOpen = false;
    if (state.childRunCtrl) state.childRunCtrl.stop();
    updateChildRunButton();
    state.runId += 1;
    resolveVerdict(null);
    stopPhoneAudioNow();

    [state.links.A, state.links.B].forEach(function (l) {
      if (l.action) l.action.cancelled = true;
    });

    setStageState("STOP D'URGENCE", "bad");
    setCaption("STOP — vérifiez le robot", "bad");
    setStageSub("aucune commande ne partira avant « Robot immobile — réarmer »");
    log("STOP D'URGENCE : envoi de la commande d'arrêt (0x0C) sur chaque liaison connectée ; blocage jusqu'à réarmement manuel", "bad");

    var sent = [];
    [state.links.A, state.links.B].forEach(function (l) {
      if (isLinkUp(l)) {
        sent.push(sendFrame(l, "stop", null, "STOP 0x0C").then(function () {}, function (err) {
          log(tagOf(l) + "l'arrêt n'a pas pu partir : " + describe(err) + " — déconnectez la batterie/éteignez si nécessaire", "bad");
        }));
      }
    });
    renderAll();
    return Promise.all(sent);
  }

  function ready() {
    state.abort = false;
    state.blocked = false;
    state.softStop = false;
    state.runId += 1;
    state.links.A.action = null;
    state.links.B.action = null;
    setStageState("réarmé", "ok");
    setCaption("Prêt", "done");
    setStageSub(state.needsReconnect
      ? "réarmé ; certains robots demandent encore une reconnexion Bluetooth avant de rejouer"
      : "prêt à rejouer");
    log("réarmement manuel validé par l'utilisateur (robot confirmé immobile à l'œil)", "ok");
    renderAll();
    return true;
  }

  // ------------------------------------------------------------- calibration
  function calibrate() {
    if (state.gameRunning || state.manualBusy) return Promise.resolve(false);
    var phoneOnlySound = voiceMode() === "phone";
    var withSound = $("calSound").checked && !phoneOnlySound;
    return runManual("calibrage", function () {
      var linkA = state.links.A;
      var folders = withSound ? ["SpeAction", "11"] : ["SpeAction"];
      var checkChain = Promise.resolve(true);
      folders.forEach(function (folder) {
        checkChain = checkChain.then(function (okSoFar) {
          if (!okSoFar) return false;
          return checkFolder(linkA, folder, false).then(function (r) {
            if (r.ok) return true;
            log("[A] calibrage impossible : fichiers manquants dans " + folder + " : " + r.missing.join(", "), "bad");
            $("preflightResult").textContent = "Calibrage arrêté — fichiers manquants dans " + folder + " : " +
              r.missing.join(", ") + ". Copiez la carte en USB, débranchez, redémarrez.";
            return false;
          });
        });
      });
      return checkChain.then(function (okFolders) {
        if (!okFolders) return false;
        return queryState(linkA).then(function () {
          if (!checkAutoStandGate([linkA])) return false;
          var names = [
            "soleil scan left", "soleil scan right",
            "soleil away left", "soleil away right",
            "soleil point left silent", "soleil point right silent"
          ];
          if (withSound) names.push("soleil point left", "soleil point right");
          names.push("soleil neutral");

          var seq = Promise.resolve();
          names.forEach(function (nm) {
            seq = seq.then(function () {
              if (state.abort || state.blocked || linkA.needsReconnect) throw new Error("calibrage interrompu");
              var path = DATA.scripts[nm];
              setCaption("Calibrage : " + nm.replace("soleil ", ""), "action");
              setStageSub("mesure du 100 % réel du robot");
              return doAction(linkA, path, {});
            });
          });
          return seq.then(function () {
            return doAction(linkA, DATA.scripts["soleil neutral"], {});
          }).then(function () {
            setCaption("Calibrage terminé", "done");
            setStageSub("durées réelles enregistrées sur ce téléphone");
            log("calibrage terminé : chronos mesurés = " + JSON.stringify(state.measuredClocks), "ok");
            renderCalTable();
            return true;
          });
        });
      });
    });
  }

  function resetClocks() {
    state.measuredClocks = {};
    try {
      var ls = window.localStorage || localStorage;
      ls.removeItem(LS_KEY);
    } catch (e) { /* ignore */ }
    renderCalTable();
    log("chronos mesurés effacés — retour aux estimations/banc jusqu'au prochain 100 % réel", "info");
    return true;
  }

  // -------------------------------------------------------------- manual pad
  function runManual(label, fn) {
    if (state.gameRunning) {
      log("partie automatique en cours — arrêtez-la avant d'utiliser la télécommande", "warn");
      return Promise.resolve(false);
    }
    if (state.manualBusy) {
      log("une séquence manuelle tourne déjà — bouton « " + label + " » ignoré (pas de chevauchement)", "info");
      return Promise.resolve(false);
    }
    var linkA = state.links.A;
    if (!isLinkUp(linkA) && !isSim(linkA)) {
      log("connectez d'abord le Soleil (A) — ou cochez « Répétition sans robot »", "warn");
      setStatus("Connectez le Soleil (A)", "warn");
      return Promise.resolve(false);
    }
    if (state.abort || state.blocked || linkA.needsReconnect) {
      log("mouvements bloqués : réarmez (« Robot immobile ») ou reconnectez d'abord", "warn");
      return Promise.resolve(false);
    }

    state.manualBusy = true;
    var myManual = ++state.manualSeq;
    renderButtons();
    setStageTitle("Télécommande · " + label);

    var p;
    try {
      p = Promise.resolve().then(fn);
    } catch (err) {
      p = Promise.reject(err);
    }
    return p.then(function (v) {
      if (state.manualSeq === myManual) {
        state.manualBusy = false;
        renderAll();
      }
      return v === undefined ? true : v;
    }, function (err) {
      if (state.manualSeq === myManual) {
        state.manualBusy = false;
        renderAll();
      }
      if (isAbortLike(err) || state.abort) {
        log("séquence « " + label + " » interrompue par arrêt/déconnexion", "warn");
        return false;
      }
      log("séquence « " + label + " » en erreur : " + describe(err), "bad");
      return false;
    });
  }

  function manualTargetLink() {
    var which = $("manualTarget").value || "B";
    var link = which === "A" ? state.links.A : state.links.B;
    if (!isLinkUp(link)) return null;
    return link;
  }

  function manualClone(cloneKey, label) {
    return runManual(label || cloneKey, function () {
      var link = manualTargetLink();
      if (!link) {
        log("cible du geste muet absente : choisissez « Soleil (A) » ou connectez le Robot B", "warn");
        return false;
      }
      var path = DATA.silentClones[cloneKey];
      setCaption("Geste muet : " + label, "action");
      return doAction(link, path, {});
    });
  }

  var MANUAL = {
    chantSoleil: function () {
      return runManual("chant + Soleil !", function () {
        setStageSub("tête de côté, chant, pause, pointe avec « Soleil ! » de la carte");
        return chantSequence({ withMoverB: false, silentPoint: false });
      });
    },
    silentCycle: function () {
      return runManual("manche silencieuse", function () {
        setStageSub("chant du robot, pause, puis pointe muette (sans « Soleil ! »)");
        return chantSequence({ withMoverB: false, silentPoint: true });
      });
    },
    chantOnly: function () {
      return runManual("chant seul", function () {
        return withAudio(function () {
          return chainOn(state.links.A, "taskChain", function () {
            return chantOnlyLocked(state.links.A);
          });
        });
      });
    },
    pointSilent: function () {
      return runManual("pointe muette", function () {
        var side = nextPointSide();
        var path = DATA.scripts["soleil point " + side + " silent"];
        setCaption("Soleil ! (silencieux)", "action");
        setStageSub("le robot pointe sans aucun son — l'humain crie");
        return doAction(state.links.A, path, {});
      });
    },
    pointSound: function () {
      return runManual("pointe + Soleil !", function () {
        var side = nextPointSide();
        var linkA = state.links.A;
        return withAudio(function () {
          return chainOn(linkA, "taskChain", function () {
            return runPointLocked(linkA, side, { silentPoint: false });
          });
        });
      });
    },
    neutral: function () {
      return runManual("pose neutre", function () {
        setCaption("Pose neutre", "action");
        return doAction(state.links.A, DATA.scripts["soleil neutral"], {});
      });
    },
    awayLeft: function () {
      return runManual("tête à gauche", function () {
        return doAction(state.links.A, DATA.scripts["soleil away left"], {});
      });
    },
    awayRight: function () {
      return runManual("tête à droite", function () {
        return doAction(state.links.A, DATA.scripts["soleil away right"], {});
      });
    },
    scanLeft: function () {
      return runManual("regard gauche", function () {
        return doAction(state.links.A, DATA.scripts["soleil scan left"], {});
      });
    },
    scanRight: function () {
      return runManual("regard droit", function () {
        return doAction(state.links.A, DATA.scripts["soleil scan right"], {});
      });
    },
    tiltLeft: function () { return manualClone("Tilt Left", "penché gauche"); },
    tiltRight: function () { return manualClone("Tilt Right", "penché droit"); },
    cross: function () { return manualClone("Cross Arms", "bras croisés"); },
    hello: function () { return manualClone("say hello", "coucou"); },
    openFire: function () { return manualClone("Open Fire", "tir laser (long)"); },
    celebrateSilent: function () { return manualClone("Celebrate", "célébration muette"); },
    saySoleil: function () {
      var pool = ["2001", "2025", "2027", "2003"];
      return speakGuarded(state.links.A, pick(pool), {});
    },
    sayMover: function () {
      var link = state.links.B;
      var id = pick(DATA.pools.moverIdle.concat(DATA.pools.moverTaunt));
      if (!isLinkUp(link) && voiceMode() !== "phone") {
        log("Robot B n'est pas connecté — en mode « Robot seul » ou « Synchronisé », la voix de Henri a besoin du Robot B (ou passez en mode « Téléphone seul »)", "warn");
        return Promise.resolve(false);
      }
      return speakGuarded(link, String(id), {});
    },
    audioTestSoleil: function () {
      return runManual("test voix Soleil", function () {
        return speak(state.links.A, "2025", {});
      });
    },
    audioTestMover: function () {
      if (!isLinkUp(state.links.B)) {
        log("connectez Robot B d'abord pour tester sa voix Henri", "warn");
        return Promise.resolve(false);
      }
      if (state.gameRunning || state.manualBusy) return Promise.resolve(false);
      return speakGuarded(state.links.B, "2101", {});
    },
    pointSoundTest: function () {
      return runManual("test Soleil ! sonore", function () {
        var linkA = state.links.A;
        setCaption("Test pointe « Soleil ! » gauche puis droite", "action");
        return withAudio(function () {
          return chainOn(linkA, "taskChain", function () {
            return runPointLocked(linkA, "left", { silentPoint: false }).then(function () {
              return runPointLocked(linkA, "right", { silentPoint: false });
            }).then(function () {
              return rawAction(linkA, DATA.scripts["soleil neutral"], {});
            });
          });
        });
      });
    },
    // Phone-only « Soleil ! » (alternates 11/092 and 11/093). Works with zero
    // robots connected; serialized on audioChain so it never overlaps a voice.
    phoneSoleil: function () {
      if (state.phoneSpeakPending) {
        log("« Soleil ! » du téléphone déjà en cours — clic supplémentaire ignoré", "info");
        return Promise.resolve(false);
      }
      unlockPhoneAudio();
      var side = nextPointSide();
      var clipId = pointAudioClipId(side);
      state.phoneSpeakPending = true;
      return speakPhoneOnly(clipId, "Soleil ! (" + side + ")").then(function (v) {
        state.phoneSpeakPending = false;
        return v;
      }, function (err) {
        state.phoneSpeakPending = false;
        log("lecture téléphone « Soleil ! » impossible : " + describe(err), "warn");
        return false;
      });
    },
    whistle: function () {
      if (state.phoneFxPending) {
        log("un effet du téléphone est déjà en cours — sifflet ignoré", "info");
        return Promise.resolve(false);
      }
      unlockPhoneAudio();
      state.phoneFxPending = true;
      log("téléphone : sifflet d'arbitre (haut-parleur du téléphone uniquement)", "info");
      return withAudio(function () {
        return runPhoneFx("whistle");
      }).then(function (v) {
        state.phoneFxPending = false;
        return v;
      }, function (err) {
        state.phoneFxPending = false;
        log("sifflet téléphone en erreur : " + describe(err), "warn");
        return false;
      });
    },
    // Motion-free sync test on 11/092 (played via 0x19 on A if connected, and on
    // the phone speaker simultaneously), repeated twice 0.6 s apart.
    phoneSoundTest: function () {
      if (state.gameRunning || state.manualBusy) {
        setPhoneSoundStatus("Arrêtez la partie ou la séquence manuelle en cours avant de tester la synchro.");
        log("test synchro refusé : jeu ou télécommande en cours", "warn");
        return Promise.resolve(false);
      }
      if (state.phoneSpeakPending) {
        setPhoneSoundStatus("Test déjà en cours — écoutez les deux « Soleil ! ».");
        return Promise.resolve(false);
      }
      unlockPhoneAudio();
      var mode = voiceMode();
      var linkA = state.links.A;
      var withRobot = isLinkUp(linkA) && mode !== "phone";
      var clip = clipEntry(pointAudioClipId("left"));
      var off = syncOffsetMs("voice");
      state.phoneSpeakPending = true;
      setPhoneSoundStatus("Lecture test 1/2 « Soleil ! » (" +
        (withRobot ? "robot + téléphone" : "téléphone seul") + ", décalage " +
        (off >= 0 ? "+" : "") + off + " ms)…");
      log("test synchro SANS MOUVEMENT sur " + clip.path + " (mode " + mode + ", décalage voix " +
          (off >= 0 ? "+" : "") + off + " ms" + (withRobot ? "" : " — téléphone seul, connectez A pour doubler le son") +
          (mode === "robot" && withRobot ? ", téléphone activé pour ce test explicite" : "") + ")", "info");

      var runOnce = function () {
        if (withRobot) {
          return chainOn(linkA, "taskChain", function () {
            return speakCombined(linkA, clip, {
              withRobot: true, withPhone: true, offsetMs: off, padS: 0.25
            });
          });
        }
        return playPhoneClipNow(clip.id, Math.max(0, off)).then(function (v) {
          return sleepMs(250).then(function () { return v; });
        });
      };

      return withAudio(function () {
        return runOnce().then(function () {
          if (state.abort) return null;
          setPhoneSoundStatus("Lecture test 2/2 « Soleil ! » — ajustez le curseur « Décalage voix téléphone » si vous entendez un écho…");
          return sleepCancellable(600).then(runOnce);
        });
      }).then(function () {
        state.phoneSpeakPending = false;
        var msg = "Test terminé (aucun mouvement effectué). ";
        if (!withRobot) {
          msg += mode === "phone"
            ? "Mode Téléphone seul : aucun 0x19 n'est envoyé au robot."
            : "Téléphone seul (connectez Soleil (A) pour tester le haut-parleur du robot en même temps). ";
        } else {
          msg += "Robot + téléphone ont joué le même MP3 ensemble. ";
        }
        msg += "S'il y a un écho, ajustez « Décalage voix téléphone » (" + off + " ms actuellement) par pas de 10–20 ms ; " +
          "puis utilisez « Tester « Soleil ! » + pointe » avec « Décalage « Soleil ! » sur la pointe » (" +
          syncOffsetMs("point") + " ms) pour caler le tag de pointe.";
        setPhoneSoundStatus(msg);
        renderAll();
        return true;
      }, function (err) {
        state.phoneSpeakPending = false;
        setPhoneSoundStatus("Test synchro interrompu/échoué : " + describe(err));
        log("test synchro en erreur : " + describe(err), "warn");
        return false;
      });
    },
    runForwardA: function () {
      return runManual("marche avant A", function () {
        return runForwardBurst(state.links.A, { label: "MARCHE AVANT A 0x01" });
      });
    },
    runForwardB: function () {
      return runManual("marche avant B", function () {
        if (!isLinkUp(state.links.B)) {
          log("connectez Robot B pour le faire avancer", "warn");
          return false;
        }
        return runForwardBurst(state.links.B, { label: "MARCHE AVANT B 0x01" });
      });
    },
    runStop: function () {
      if (state.abort || state.blocked || state.needsReconnect) {
        log("mouvements bloqués : réarmez ou reconnectez d'abord", "warn");
        return Promise.resolve(false);
      }
      var links = [state.links.A, state.links.B].filter(isLinkUp);
      var walking = links.filter(function (l) { return l.walking; });
      var targets = walking.length ? walking : links;
      if (!targets.length) {
        log("aucun robot connecté pour la commande d'arrêt de marche", "info");
        return Promise.resolve(false);
      }
      log("arrêt de marche manuel (0x0C) sur " + targets.map(function (l) { return l.tag; }).join(", "), "info");
      return Promise.all(targets.map(function (l) {
        return chainOn(l, "taskChain", function () {
          return sendFrame(l, "stop", null, "ARRÊT MARCHE 0x0C").then(function () {}, function (err) {
            log(tagOf(l) + "arrêt de marche impossible : " + describe(err), "bad");
          });
        });
      })).then(function () { return true; });
    },
    phoneFxTest: function () {
      if (state.phoneFxPending) return Promise.resolve(false);
      unlockPhoneAudio();
      state.phoneFxPending = true;
      setPhoneSoundStatus("Test des effets du téléphone : sifflet d'arbitre puis carillon (aucun mouvement)…");
      return withAudio(function () {
        return runPhoneFx("whistle").then(function () {
          return sleepCancellable(200);
        }).then(function () {
          return runPhoneFx("chime");
        });
      }).then(function () {
        state.phoneFxPending = false;
        setPhoneSoundStatus("Effets OK (sifflet + carillon joués par le téléphone, sans aucun mouvement ni 0x19).");
        return true;
      }, function (err) {
        state.phoneFxPending = false;
        setPhoneSoundStatus("Test des effets interrompu : " + describe(err));
        return false;
      });
    }
  };

  function setPhoneSoundStatus(text) {
    var el = $("phoneSoundStatus");
    if (el) el.textContent = text;
  }

  function copyLog() {
    var text = getLogText();
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(function () {
          log("journal copié dans le presse-papiers (" + text.length + " caractères)", "ok");
          return true;
        }, function () {
          log("copie refusée par le navigateur — sélectionnez le texte du journal à la main", "warn");
          return false;
        });
      }
    } catch (e) { /* ignore */ }
    log("API presse-papiers absente — sélectionnez le texte du journal à la main", "warn");
    return Promise.resolve(false);
  }

  function clearLogBox() {
    var box = $("log");
    box.textContent = "";
    state.logLines = [];
    return true;
  }

  function init() {
    var req = [
      "statusDot", "statusText", "envWarn",
      "connectCard", "btnConnectSoleil", "btnConnectMover", "btnConnectBoth", "btnDisconnect",
      "soleilInfo", "moverInfo", "chkAll", "chkRehearse", "chkWithResponse",
      "autostandWarn", "autoStandState", "chkAllowAutoStand0",
      "preflightCard", "btnState", "btnPreflight", "preflightResult",
      "selfTestCard", "btnAudioTestSoleil", "btnAudioTestMover", "btnPointSoundTest",
      "calSound", "btnCalibrate", "btnCalReset", "calTable",
      "gameCard", "modeSelect", "modeDesc", "autoOptions", "runOptions",
      "runSafetyWarn", "autoVerdictRow", "runTimeSelect",
      "difficulty", "roundsSelect",
      "chkStrictReset", "chkSpokenVerdicts", "chkAutoVerdict",
      "btnStartGame", "btnSoftStop", "btnStop", "btnReady",
      "stage", "stageTitle", "stageState", "caption", "captionSub",
      "progressPanel", "roundInfo", "scoreInfo",
      "barChildRow", "barChildText", "barChildFill",
      "barBRow", "barBLabel", "barBText", "barBFill",
      "runControlRow", "runStateText", "btnChildRunStop",
      "verdictRow", "btnVerdictCaught", "btnVerdictClean", "verdictHint",
      "manualCard", "manualTarget",
      "mBtnChantSoleil", "mBtnSilentCycle", "mBtnChantOnly", "mBtnPointSilent",
      "mBtnPointSound", "mBtnNeutral", "mBtnAwayLeft", "mBtnAwayRight",
      "mBtnScanLeft", "mBtnScanRight",
      "mBtnTiltL", "mBtnTiltR", "mBtnCross", "mBtnHello", "mBtnFire", "mBtnCelebrateSilent",
      "mBtnRunForwardA", "mBtnRunForwardB", "mBtnRunStop",
      "mBtnSaySoleil", "mBtnSayMover", "mBtnPhoneSoleil", "mBtnWhistle",
      "phoneSoundCard", "phoneSoundMode", "syncOffsetMs", "syncOffsetVal",
      "pointSyncOffsetMs", "pointSyncOffsetVal", "phoneVolume", "phoneVolumeVal",
      "chkPhoneEffects", "btnPhoneSoundTest", "btnPhoneFxTest", "phoneSoundStatus",
      "diag", "btnCopyLog", "btnClearLog", "log"
    ];
    var missing = req.filter(function (id) { return !$(id); });
    if (missing.length) {
      // Still expose K1Soleil so tests can report which IDs are missing.
      log("éléments DOM manquants : " + missing.join(", "), "bad");
    }

    function onClick(id, fn) {
      var el = $(id);
      if (el) el.addEventListener("click", function () {
        // Every tap inside a real user gesture re-unlocks Web Audio / HTMLAudio
        // on mobile Chrome and Safari (resume() + silent sample + silent WAV).
        try { unlockPhoneAudio(); } catch (e) {}
        return fn();
      });
    }
    function onChange(id, fn) {
      var el = $(id);
      if (el) el.addEventListener("change", function () { return fn ? fn() : renderAll(); });
    }
    function onInput(id, fn) {
      var el = $(id);
      if (el) el.addEventListener("input", function () { return fn ? fn() : null; });
    }
    function fmtSigned(v) { return v > 0 ? "+" + v : String(v); }
    function refreshOffsetLabels() {
      var sv = $("syncOffsetVal");
      var pv = $("pointSyncOffsetVal");
      if (sv) sv.textContent = fmtSigned(syncOffsetMs("voice"));
      if (pv) pv.textContent = fmtSigned(syncOffsetMs("point"));
    }

    onClick("btnConnectSoleil", connectSoleil);
    onClick("btnConnectMover", connectMover);
    onClick("btnConnectBoth", connectBoth);
    onClick("btnDisconnect", disconnect);
    onChange("chkRehearse", function () {
      renderAll();
      log(isRehearse()
          ? "mode répétition activé : AUCUNE trame Bluetooth ne sera écrite sur les liaisons"
          : "mode répétition désactivé : écriture Bluetooth réelle", "info");
    });
    onChange("chkAllowAutoStand0", renderAutoStand);
    onChange("chkWithResponse", renderAll);
    onChange("chkAll", renderAll);

    onClick("btnState", queryAllStates);
    onClick("btnPreflight", function () { return preflight({ force: true }); });

    onClick("btnAudioTestSoleil", MANUAL.audioTestSoleil);
    onClick("btnAudioTestMover", MANUAL.audioTestMover);
    onClick("btnPointSoundTest", MANUAL.pointSoundTest);
    onClick("btnCalibrate", calibrate);
    onClick("btnCalReset", resetClocks);
    onChange("calSound", renderCalTable);

    onChange("modeSelect", renderAll);
    onChange("runTimeSelect", updateBarsUI);
    onClick("btnChildRunStop", toggleChildRun);
    onClick("btnStartGame", startGame);
    onClick("btnSoftStop", softStop);
    onClick("btnStop", stop);
    onClick("btnReady", ready);
    onClick("btnVerdictCaught", function () { return verdict("caught"); });
    onClick("btnVerdictClean", function () { return verdict("clean"); });

    onClick("mBtnChantSoleil", MANUAL.chantSoleil);
    onClick("mBtnSilentCycle", MANUAL.silentCycle);
    onClick("mBtnChantOnly", MANUAL.chantOnly);
    onClick("mBtnPointSilent", MANUAL.pointSilent);
    onClick("mBtnPointSound", MANUAL.pointSound);
    onClick("mBtnNeutral", MANUAL.neutral);
    onClick("mBtnAwayLeft", MANUAL.awayLeft);
    onClick("mBtnAwayRight", MANUAL.awayRight);
    onClick("mBtnScanLeft", MANUAL.scanLeft);
    onClick("mBtnScanRight", MANUAL.scanRight);
    onChange("manualTarget", renderAll);

    onClick("mBtnTiltL", MANUAL.tiltLeft);
    onClick("mBtnTiltR", MANUAL.tiltRight);
    onClick("mBtnCross", MANUAL.cross);
    onClick("mBtnHello", MANUAL.hello);
    onClick("mBtnFire", MANUAL.openFire);
    onClick("mBtnCelebrateSilent", MANUAL.celebrateSilent);
    onClick("mBtnSaySoleil", MANUAL.saySoleil);
    onClick("mBtnSayMover", MANUAL.sayMover);
    onClick("mBtnRunForwardA", MANUAL.runForwardA);
    onClick("mBtnRunForwardB", MANUAL.runForwardB);
    onClick("mBtnRunStop", MANUAL.runStop);
    onClick("mBtnPhoneSoleil", MANUAL.phoneSoleil);
    onClick("mBtnWhistle", MANUAL.whistle);

    onClick("btnPhoneSoundTest", MANUAL.phoneSoundTest);
    onClick("btnPhoneFxTest", MANUAL.phoneFxTest);
    onInput("syncOffsetMs", refreshOffsetLabels);
    onChange("syncOffsetMs", refreshOffsetLabels);
    onInput("pointSyncOffsetMs", refreshOffsetLabels);
    onChange("pointSyncOffsetMs", refreshOffsetLabels);
    onInput("phoneVolume", function () {
      var pv = $("phoneVolumeVal");
      if (pv) pv.textContent = String(Math.round(phoneVolume() * 100));
      if (phoneMaster && phoneMaster.gain) phoneMaster.gain.value = phoneVolume();
    });
    onChange("phoneVolume", function () {
      var pv = $("phoneVolumeVal");
      if (pv) pv.textContent = String(Math.round(phoneVolume() * 100));
      if (phoneMaster && phoneMaster.gain) phoneMaster.gain.value = phoneVolume();
    });
    onChange("phoneSoundMode", function () {
      renderAll();
      var mode = voiceMode();
      if (mode === "phone") {
        setPhoneSoundStatus("Mode « Téléphone seul » actif : les robots n'envoient aucune voix (scripts 100 % muets, aucun 0x19) et seul le dossier SpeAction est exigé sur la carte.");
      } else if (mode === "robot") {
        setPhoneSoundStatus("Mode « Robot seul » actif : la voix sort par la carte SD du robot (le téléphone reste muet pour le jeu).");
      } else {
        setPhoneSoundStatus("Mode « Synchronisé » actif : robot et téléphone jouent le même MP3 ensemble. Calibrez les deux curseurs avec les boutons de test.");
      }
    });

    onClick("btnCopyLog", copyLog);
    onClick("btnClearLog", clearLogBox);

    try {
      if (document.addEventListener) {
        document.addEventListener("visibilitychange", function () {
          if (document.hidden && state.gameRunning) {
            log("l'onglet passe en arrière-plan : Chrome peut ralentir le Bluetooth. Gardez la page visible !", "warn");
          }
        });
      }
    } catch (e) { /* optional */ }

    refreshOffsetLabels();
    renderCalTable();
    renderAll();

    // Background pre-decode of the most latency-critical clips first (chants and
    // point shouts), then all remaining clips, without blocking UI or clicks.
    setTimeout(function () {
      var priority = ["2051", "2052", "2053", "2054", pointAudioClipId("left"), pointAudioClipId("right")];
      var rest = Object.keys(DATA.clips || {}).filter(function (id) {
        return priority.indexOf(id) === -1;
      });
      var order = priority.concat(rest);
      var i = 0;
      function step() {
        if (i >= order.length) return;
        var id = order[i++];
        decodePhoneClip(id).then(function () {
          setTimeout(step, 25);
        }, function () {
          setTimeout(step, 25);
        });
      }
      step();
    }, 400);
  }

  window.K1Soleil = {
    data: DATA,
    state: state,
    linkA: state.links.A,
    linkB: state.links.B,
    connectSoleil: connectSoleil,
    connectMover: connectMover,
    connectBoth: connectBoth,
    disconnect: disconnect,
    preflight: preflight,
    queryState: queryState,
    calibrate: calibrate,
    resetClocks: resetClocks,
    startGame: startGame,
    softStop: softStop,
    stop: stop,
    ready: ready,
    verdict: verdict,
    doAction: doAction,
    speak: speak,
    sendFrame: sendFrame,
    manual: MANUAL,
    planMoverMove: planMoverMove,
    clockFor: clockFor,
    isSilentPath: isSilentPath,
    effectiveTimeoutS: effectiveTimeoutS,
    getLogText: getLogText,
    voiceMode: voiceMode,
    walkCfg: walkCfg,
    runForwardBurst: runForwardBurst,
    startForwardRunner: startForwardRunner,
    toggleChildRun: toggleChildRun,
    playFxSerialized: playFxSerialized,
    runPhoneFx: runPhoneFx,
    playPhoneClipNow: playPhoneClipNow,
    speakCombined: speakCombined,
    runPointLocked: runPointLocked,
    stopPhoneAudioNow: stopPhoneAudioNow,
    unlockPhoneAudio: unlockPhoneAudio,
    decodePhoneClip: decodePhoneClip,
    getPhoneCtx: function () { return phoneCtx; },
    _test: {
      ALLOWED_TX: ALLOWED_TX,
      planMoverMove: planMoverMove,
      parseStateData: parseStateData,
      missingFromList: missingFromList,
      attachSimulated: attachSimulated,
      handleProgress: handleProgress,
      handleStatePacket: handleStatePacket,
      requiredOnCardNow: requiredOnCardNow,
      checkFolder: checkFolder,
      preflightLinks: preflightLinks,
      syncOffsetMs: syncOffsetMs,
      setRng: function (fn) { state.rng = typeof fn === "function" ? fn : Math.random; },
      chantSequence: chantSequence,
      runManual: runManual,
      runForwardBurstLocked: runForwardBurstLocked,
      startForwardRunner: startForwardRunner,
      walkCfg: walkCfg
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
