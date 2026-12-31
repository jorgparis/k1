#!/usr/bin/env node
/* Run the real built "Un, deux, trois, soleil" page against fake K1s, a fake
 * Web Audio engine and a tiny DOM — no browser, no robot, no network.
 *
 *     node tools/phone/check_soleil.js [htmlPath]
 *
 * Default htmlPath is build/phone/soleil.html. The three <script> blocks of the
 * page (frames.js, embedded manifest + MP3s, soleil.js) are executed verbatim in
 * one Node vm context per test section, so the checks cover the actual bytes a
 * phone loads, including synchronized robot + phone speaker playback.
 */
"use strict";

var fs = require("fs");
var path = require("path");
var vm = require("vm");
var util = require("util");
var F = require("./frames.js");

var ROOT = path.resolve(__dirname, "../..");
var HTML_PATH = process.argv[2] ? path.resolve(process.argv[2]) : path.join(ROOT, "build", "phone", "soleil.html");

var failures = 0;
var checks = 0;

function check(label, ok, extra) {
  checks += 1;
  if (!ok) failures += 1;
  console.log((ok ? "PASS" : "FAIL") + "  " + label + (extra && !ok ? "  " + extra : ""));
  return ok;
}

function waitFor(fn, label, timeout) {
  var limit = timeout || 8000;
  return new Promise(function (resolve, reject) {
    var t0 = Date.now();
    var id = setInterval(function () {
      var value;
      try { value = fn(); } catch (err) { clearInterval(id); reject(err); return; }
      if (value) { clearInterval(id); resolve(value); return; }
      if (Date.now() - t0 > limit) { clearInterval(id); reject(new Error("timeout: " + label)); }
    }, 15);
  });
}

function sleep(ms) { return new Promise(function (r) { setTimeout(r, Math.max(0, ms)); }); }

function mulberry32(seed) {
  var a = seed >>> 0;
  return function () {
    a = (a + 0x6D2B79F5) >>> 0;
    var t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ------------------------------------------------------------------ HTML load
var html = fs.readFileSync(HTML_PATH, "utf8");
var blocks = [];
var reScript = /<script>([\s\S]*?)<\/script>/g;
var m;
while ((m = reScript.exec(html)) !== null) blocks.push(m[1]);
if (blocks.length !== 3) {
  console.error("expected 3 inline <script> blocks in " + HTML_PATH + ", got " + blocks.length);
  process.exit(1);
}
var dataStart = html.indexOf("window.K1_DATA = ");
var dataEnd = dataStart >= 0 ? html.indexOf(";\n</script>", dataStart) : -1;
if (dataStart < 0 || dataEnd < 0) {
  console.error("could not locate window.K1_DATA in " + HTML_PATH);
  process.exit(1);
}
var STATIC_DATA = JSON.parse(html.slice(dataStart + "window.K1_DATA = ".length, dataEnd));

// ------------------------------------------------------------------- fake DOM
function El(tag) {
  this.tagName = tag || "div";
  this.children = [];
  this._text = "";
  this._html = "";
  this.className = "";
  this.id = "";
  this.attrs = {};
  this.hidden = false;
  this.disabled = false;
  this.checked = false;
  this.value = "";
  this.style = {};
  this.scrollTop = 0;
  this.scrollHeight = 0;
  this.handlers = {};
  var self = this;
  var classes = {};
  this.classList = {
    add: function (c) { classes[c] = true; },
    remove: function (c) { delete classes[c]; },
    contains: function (c) { return !!classes[c]; },
    toggle: function (c, on) {
      if (on === undefined) on = !classes[c];
      if (on) classes[c] = true; else delete classes[c];
      return !!on;
    }
  };
  this.parentNode = { classList: this.classList };
}
Object.defineProperty(El.prototype, "textContent", {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(""); },
  set: function (v) { this._text = String(v); this.children = []; }
});
Object.defineProperty(El.prototype, "innerText", {
  get: function () { return this.textContent; },
  set: function (v) { this.textContent = v; }
});
Object.defineProperty(El.prototype, "innerHTML", {
  get: function () { return this._html; },
  set: function (v) { this._html = String(v); this.children = []; }
});
Object.defineProperty(El.prototype, "childElementCount", {
  get: function () { return this.children.length; }
});
Object.defineProperty(El.prototype, "firstChild", {
  get: function () { return this.children[0] || null; }
});
El.prototype.appendChild = function (child) { this.children.push(child); return child; };
El.prototype.removeChild = function (child) {
  this.children = this.children.filter(function (x) { return x !== child; });
  return child;
};
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return this.attrs[k] !== undefined ? this.attrs[k] : null; };
El.prototype.addEventListener = function (type, fn) {
  if (!this.handlers[type]) this.handlers[type] = [];
  this.handlers[type].push(fn);
};
El.prototype.removeEventListener = function (type, fn) {
  this.handlers[type] = (this.handlers[type] || []).filter(function (f) { return f !== fn; });
};
El.prototype.dispatchEvent = function (event) {
  event = event || { type: "click" };
  var fns = (this.handlers[event.type] || []).slice();
  event.target = event.target || this;
  return Promise.all(fns.map(function (fn) { return fn(event); }));
};
El.prototype.click = function () {
  if (this.disabled) return Promise.resolve(false);
  return this.dispatchEvent({ type: "click" });
};
El.prototype.querySelectorAll = function () { return []; };

function buildDom() {
  var els = {};
  var re = /<([a-zA-Z][\w-]*)([^>]*?)>/g;
  var hit;
  while ((hit = re.exec(html)) !== null) {
    var tag = hit[1].toLowerCase();
    var attrs = {};
    var reAttr = /([a-zA-Z_:][\w:.-]*)(?:\s*=\s*"([^"]*)")?/g;
    var a;
    while ((a = reAttr.exec(hit[2])) !== null) attrs[a[1].toLowerCase()] = a[2] !== undefined ? a[2] : "";
    if (attrs.id === undefined) continue;
    var el = new El(tag);
    el.id = attrs.id;
    el.attrs = attrs;
    el.hidden = attrs.hidden !== undefined;
    el.disabled = attrs.disabled !== undefined;
    el.checked = attrs.checked !== undefined;
    el.value = attrs.value !== undefined ? attrs.value : "";
    if (tag === "select") {
      var tail = html.slice(re.lastIndex, html.indexOf("</select>", re.lastIndex));
      var opts = [];
      var reOpt = /<option\b([^>]*)>/g;
      var o;
      while ((o = reOpt.exec(tail)) !== null) {
        var v = /value="([^"]*)"/.exec(o[1]);
        if (v) opts.push({ value: v[1], selected: /\bselected\b/.test(o[1]) });
      }
      var sel = opts.filter(function (x) { return x.selected; })[0] || opts[0];
      el.value = sel ? sel.value : "";
    }
    els[el.id] = el;
  }
  var document = {
    readyState: "complete",
    hidden: false,
    getElementById: function (id) { return els[id] || null; },
    querySelectorAll: function () { return []; },
    createElement: function (tag) { return new El(tag); },
    createTextNode: function (text) { return { textContent: String(text) }; },
    addEventListener: function () {}
  };
  return { els: els, document: document };
}

// ------------------------------------------------------- fake Web Audio engine
function signature(ab) {
  var u8 = new Uint8Array(ab);
  var s = String(u8.length) + ":";
  for (var i = 0; i < Math.min(24, u8.length); i++) s += u8[i].toString(16) + ",";
  for (var j = Math.max(0, u8.length - 12); j < u8.length; j++) s += u8[j].toString(16) + ",";
  return s;
}

function b64Signature(b64) {
  var buf = Buffer.from(String(b64).replace(/[^A-Za-z0-9+/=]/g, ""), "base64");
  return signature(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
}

function makeAudio(sandbox, opts) {
  var DATA = STATIC_DATA;
  var sigToId = {};
  Object.keys(DATA.phoneAudio || {}).forEach(function (id) {
    sigToId[b64Signature(DATA.phoneAudio[id])] = String(id);
  });
  var log = opts.log;
  var epoch = Date.now();
  function clipSeconds(id) {
    var live = sandbox.K1_DATA && sandbox.K1_DATA.clips && sandbox.K1_DATA.clips[id];
    return Number((live || DATA.clips[id] || {}).seconds) || 0.2;
  }
  var ctx = {
    state: "suspended",
    sampleRate: 44100,
    destination: {},
    __resumeCount: 0,
    get currentTime() { return (Date.now() - epoch) / 1000; },
    resume: function () {
      this.__resumeCount += 1;
      this.state = "running";
      return Promise.resolve();
    },
    createGain: function () {
      return {
        gain: {
          value: 1,
          setValueAtTime: function () {},
          linearRampToValueAtTime: function () {},
          exponentialRampToValueAtTime: function () {}
        },
        connect: function () {},
        disconnect: function () {}
      };
    },
    createOscillator: function () {
      var span = { startWall: null, stopWall: null };
      log.oscSpans.push(span);
      return {
        frequency: {
          value: 440,
          setValueAtTime: function () {},
          linearRampToValueAtTime: function () {},
          exponentialRampToValueAtTime: function () {}
        },
        type: "sine",
        connect: function () {},
        disconnect: function () {},
        start: function (when) { span.startWall = epoch + (Number(when) || 0) * 1000; },
        stop: function (when) { if (span.stopWall === null) span.stopWall = epoch + (Number(when) || 0) * 1000; }
      };
    },
    createBuffer: function (ch, len, rate) {
      return { numberOfChannels: ch, length: len, sampleRate: rate, duration: len / rate };
    },
    createBufferSource: function () {
      var src = {
        buffer: null,
        onended: null,
        connect: function () {},
        disconnect: function () {},
        start: function (when) {
          var buf = this.buffer;
          var at = Number(when);
          if (!isFinite(at)) at = ctx.currentTime;
          var startWall = epoch + at * 1000;
          var dur = buf && isFinite(buf.duration) ? buf.duration * 1000 : 0;
          var endWall = startWall + dur;
          var id = buf && buf._clipId ? buf._clipId : null;
          if (id) {
            log.phonePlayLog.push({
              id: id, via: "webaudio", startWall: startWall, endWall: endWall,
              scheduledWhen: at, ctxTimeAtSchedule: ctx.currentTime, ctxState: ctx.state,
              durationMs: dur
            });
          }
          var delayMs = Math.max(0, at - ctx.currentTime) * 1000 + dur + (opts.phoneEndExtraMs || 0);
          var self = this;
          var timer = setTimeout(function () {
            if (self.onended) {
              if (id) log.phoneStopLog.push({ id: id, why: "ended", at: Date.now() });
              self.onended();
            }
          }, delayMs);
          this._stop = function (whenStop) {
            clearTimeout(timer);
            if (id) {
              var stopWall = whenStop ? epoch + whenStop * 1000 : Date.now();
              var pl = log.phonePlayLog.filter(function (p) { return p.id === id; }).pop();
              if (pl) pl.endWall = Math.min(pl.endWall, stopWall);
              log.phoneStopLog.push({ id: id, why: "stopped", at: Date.now() });
            }
            if (self.onended) {
              var cb = self.onended;
              self.onended = null;
              setTimeout(cb, 0);
            }
          };
        },
        stop: function (whenStop) {
          if (this._stop) this._stop(whenStop);
        }
      };
      return src;
    },
    decodeAudioData: function (ab, ok, bad) {
      var id = sigToId[signature(ab)];
      var buf = null;
      if (id) {
        var seconds = clipSeconds(id);
        buf = ctx.createBuffer(1, Math.max(1, Math.round(seconds * ctx.sampleRate)), ctx.sampleRate);
        buf._clipId = id;
      }
      return new Promise(function (resolve, reject) {
        setTimeout(function () {
          if (buf) { if (ok) ok(buf); resolve(buf); }
          else { var err = new Error("unknown audio bytes"); if (bad) bad(err); reject(err); }
        }, 0);
      });
    }
  };

  function FakeAudio(src) {
    this.src = String(src);
    this.volume = 1;
    this.onended = null;
    this.onerror = null;
    var self = this;
    var clipId = null;
    var b64 = /data:audio\/mpeg;base64,([A-Za-z0-9+/=]+)/.exec(this.src);
    var durMs = 0;
    if (b64) clipId = sigToId[b64Signature(b64[1])] || null;
    if (clipId) durMs = clipSeconds(clipId) * 1000;
    log.htmlAudioLog.push({ id: clipId, src: this.src.slice(0, 40), silentWav: !b64 });
    this.play = function () {
      setTimeout(function () {
        if (clipId) log.phonePlayLog.push({
          id: clipId, via: "htmlaudio", startWall: Date.now(), endWall: Date.now() + durMs,
          scheduledWhen: ctx.currentTime, ctxTimeAtSchedule: ctx.currentTime, ctxState: ctx.state,
          durationMs: durMs
        });
        setTimeout(function () {
          if (clipId) log.phoneStopLog.push({ id: clipId, why: "ended", at: Date.now() });
          if (self.onended) self.onended();
        }, durMs);
      }, 0);
      return Promise.resolve();
    };
    this.pause = function () {
      if (clipId) log.phoneStopLog.push({ id: clipId, why: "stopped", at: Date.now() });
      if (self.onended) { var cb = self.onended; self.onended = null; setTimeout(cb, 0); }
    };
  }
  return { ctx: ctx, Audio: FakeAudio };
}

// ------------------------------------------------------------- fake BLE radio
function makeRadio(sandbox, opts) {
  opts = opts || {};
  var DATA = STATIC_DATA;
  var log = opts.log;
  var pathToClip = {};
  Object.keys(DATA.clips).forEach(function (id) { pathToClip[DATA.clips[id].path] = String(id); });
  function liveField(getter, fallback) {
    var live = getter(sandbox.K1_DATA);
    return live === undefined || live === null ? fallback : live;
  }

  var device = {
    name: opts.name || "K1-TEST-A",
    id: opts.id || "fake-k1-a",
    txLog: [],
    writeAttempts: [],
    notify: null,
    char: null,
    handlers: {},
    addEventListener: function (type, fn) {
      if (!this.handlers[type]) this.handlers[type] = [];
      this.handlers[type].push(fn);
    },
    disconnectEvent: function () {
      (this.handlers["gattserverdisconnected"] || []).forEach(function (fn) { fn(); });
    },
    gatt: {
      connected: true,
      connect: function () {
        return Promise.resolve({
          getPrimaryService: function () {
            return Promise.resolve({ getCharacteristic: function () { return Promise.resolve(device.char); } });
          }
        });
      },
      disconnect: function () { this.connected = false; device.disconnectEvent(); }
    }
  };

  function emitFrame(frame) {
    if (!device.notify) return;
    var u8 = Uint8Array.from(frame);
    device.notify({ target: { value: new DataView(u8.buffer, u8.byteOffset, u8.byteLength) } });
  }
  function emitRaw(bytes) { emitFrame(Uint8Array.from(bytes)); }
  function emitProgress(pct) { emitFrame(F.encode(23, [pct])); }
  function emitFolderFrame(name, withNul) {
    return F.encode(0xe2, withNul ? (name + "\0") : name);
  }
  function clockMsFor(path) {
    if (typeof opts.clockMs === "function") return opts.clockMs(path);
    if (typeof opts.clockMs === "number") return opts.clockMs;
    return Math.max(60, (sandbox.K1Soleil.clockFor(path) || 0.2) * 1000);
  }

  function onWrite(pkt, via) {
    var t = Date.now();
    var payload = F.text(pkt.data);
    if (pkt.type === 0x0f) {
      var autoStand = opts.autoStand === undefined ? 1 : opts.autoStand;
      setTimeout(function () { emitFrame(F.encode(15, [0, 69, 140, 0, autoStand, 0, 0, 1])); }, 4);
    } else if (pkt.type === 0x17 && pkt.data.length > 1) {
      var path = payload;
      var clock = clockMsFor(path);
      var mode = opts.progressMode || "normal";
      if (/Celebrate/.test(path)) mode = "normal";  // finale must complete even in no-progress fakes
      if (mode === "normal") setTimeout(function () { emitProgress(100); }, 2);  // unprovoked, must be ignored
      if (mode !== "unprovoked-only") {
        setTimeout(function () { emitProgress(15); }, 18);
        setTimeout(function () { emitProgress(60); }, Math.max(25, Math.round(clock / 2)));
      }
      if (mode !== "no-progress" && mode !== "unprovoked-only") {
        setTimeout(function () { emitProgress(100); }, clock);
      }
      // Finale's factory audio tag 0b28 -> 11/040.mp3 (firmware-side sound).
      if (path === DATA.finale.path) {
        log.robotTagBusy.push({
          path: path, startWall: t,
          endWall: t + Number(liveField(function (d) { return d && d.finale && d.finale.seconds; },
            DATA.finale.seconds || 0.2)) * 1000
        });
      }
    } else if (pkt.type === 0x19) {
      var clipId = pathToClip[payload];
      if (clipId) {
        var sec = Number(liveField(function (d) {
          return d && d.clips && d.clips[clipId] && d.clips[clipId].seconds;
        }, (DATA.clips[clipId] || {}).seconds)) || 0.2;
        log.robotSpeechBusy.push({ id: clipId, path: payload, startWall: t, endWall: t + sec * 1000 });
      }
    } else if (pkt.type === 0xe2) {
      var folder = payload;
      var names = opts.cardDirs && opts.cardDirs[folder]
        ? opts.cardDirs[folder]
        : (DATA.requiredOnCard[folder] || []).concat([".", ".."]);
      if (opts.dirMixedCase) {
        names = names.map(function (n, i) { return i % 2 ? n.toUpperCase() : n; });
      }
      var frames = names.map(function (n) { return emitFolderFrame(n, !!opts.dirNulPad); });
      if (opts.dirVariant === "fa") frames.push(F.encode(0xfa, "OK"));
      var schedule = function () {
        if (opts.dirBatched) {
          var total = frames.reduce(function (n, f) { return n + f.length; }, 0);
          var all = new Uint8Array(total);
          var off = 0;
          frames.forEach(function (f) { all.set(f, off); off += f.length; });
          emitFrame(all);
        } else if (opts.dirSplit) {
          frames.forEach(function (f, idx) {
            var cut = Math.max(1, Math.floor(f.length / 2));
            setTimeout(function () { emitRaw(f.subarray(0, cut)); }, 15 + idx * 4);
            setTimeout(function () { emitRaw(f.subarray(cut)); }, 17 + idx * 4);
          });
        } else {
          frames.forEach(function (f, idx) { setTimeout(function () { emitFrame(f); }, 15 + idx * 4); });
        }
      };
      setTimeout(schedule, 6);
    }
  }

  function deliver(frame, via) {
    var u8 = Uint8Array.from(frame);
    var pkt = F.parse(u8);
    if (!pkt) return Promise.reject(new Error("invalid frame"));
    device.txLog.push({
      t: Date.now(), type: pkt.type, hex: F.hex(u8),
      data: Array.from(pkt.data), text: F.text(pkt.data), via: via
    });
    onWrite(pkt, via);
    return Promise.resolve();
  }

  device.char = {
    properties: { write: true, writeWithoutResponse: true, notify: true },
    startNotifications: function () { return Promise.resolve(); },
    addEventListener: function (type, fn) {
      if (type === "characteristicvaluechanged") { device.notify = fn; }
    },
    writeValueWithoutResponse: function (frame) {
      var u8 = Uint8Array.from(frame);
      var pkt = F.parse(u8);
      var fail = opts.failAllWrites ||
        (opts.failAllWritesType !== undefined && pkt && pkt.type === opts.failAllWritesType) ||
        (opts.failNextWriteType !== undefined && pkt && pkt.type === opts.failNextWriteType &&
         !opts._failedOnce);
      if (opts.failNextWriteType !== undefined && pkt && pkt.type === opts.failNextWriteType) {
        opts._failedOnce = true;
      }
      if (fail) {
        device.writeAttempts.push({ t: Date.now(), type: pkt ? pkt.type : -1, via: "noResponse", failed: true });
        return Promise.reject(new Error("GATT write failed"));
      }
      if (opts.noResponseUnsupported) {
        device.writeAttempts.push({ t: Date.now(), type: pkt ? pkt.type : -1, via: "noResponse", name: "NotSupportedError" });
        var err = new Error("This stack will not write without a response");
        err.name = "NotSupportedError";
        return Promise.reject(err);
      }
      device.writeAttempts.push({ t: Date.now(), type: pkt ? pkt.type : -1, via: "noResponse", failed: false });
      return deliver(frame, "noResponse");
    },
    writeValueWithResponse: function (frame) {
      var u8 = Uint8Array.from(frame);
      var pkt = F.parse(u8);
      var fail = opts.failAllWrites ||
        (opts.failAllWritesType !== undefined && pkt && pkt.type === opts.failAllWritesType) ||
        (opts.failNextWriteType !== undefined && pkt && pkt.type === opts.failNextWriteType &&
         !opts._failedOnce);
      if (opts.failNextWriteType !== undefined && pkt && pkt.type === opts.failNextWriteType) {
        opts._failedOnce = true;
      }
      if (fail) {
        device.writeAttempts.push({ t: Date.now(), type: pkt ? pkt.type : -1, via: "withResponse", failed: true });
        return Promise.reject(new Error("GATT write failed"));
      }
      device.writeAttempts.push({ t: Date.now(), type: pkt ? pkt.type : -1, via: "withResponse", failed: false });
      return deliver(frame, "withResponse");
    }
  };
  device.emitProgress = emitProgress;
  device.emitFrame = emitFrame;
  return device;
}

// ------------------------------------------------------- fresh page per section
function makePage(opts) {
  opts = opts || {};
  var dom = buildDom();
  var log = {
    phonePlayLog: [], phoneStopLog: [], htmlAudioLog: [], robotSpeechBusy: [],
    robotTagBusy: [], oscSpans: []
  };
  var storage = {};
  var localStorage = {
    getItem: function (k) { return Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null; },
    setItem: function (k, v) { storage[k] = String(v); },
    removeItem: function (k) { delete storage[k]; }
  };
  var chooserQueue = (opts.devices || []).slice();
  var navigatorFake = {
    userAgent: "k1-soleil-test",
    bluetooth: {
      requestDevice: function () {
        var d = chooserQueue.shift();
        return d ? Promise.resolve(d) : Promise.reject(new Error("no more devices in chooser queue"));
      }
    },
    clipboard: { writeText: function () { return Promise.resolve(); } },
    wakeLock: { request: function () { return Promise.resolve({ release: function () {} }); } }
  };
  var sandbox = {
    console: console,
    document: dom.document,
    navigator: navigatorFake,
    localStorage: localStorage,
    TextEncoder: util.TextEncoder,
    TextDecoder: util.TextDecoder,
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    setInterval: setInterval,
    clearInterval: clearInterval,
    isSecureContext: true
  };
  sandbox.window = sandbox;
  sandbox.self = sandbox;
  var audio = makeAudio(sandbox, Object.assign({}, opts, { log: log }));
  if (!opts.noAudioContext) {
    sandbox.AudioContext = function () { return audio.ctx; };
    sandbox.webkitAudioContext = sandbox.AudioContext;
  } else {
    sandbox.AudioContext = undefined;
    sandbox.webkitAudioContext = undefined;
  }
  sandbox.Audio = audio.Audio;
  var ctx = vm.createContext(sandbox);
  blocks.forEach(function (body, i) {
    vm.runInContext(body, ctx, { filename: "soleil.html#script" + (i + 1) });
  });
  var K1Soleil = sandbox.K1Soleil;
  if (!K1Soleil) throw new Error("K1Soleil did not initialize");

  // Shrink all durations so the whole harness runs in a few seconds while
  // preserving the exact sync / lock / ordering semantics.
  var D = K1Soleil.data;
  Object.assign(D.timing, {
    speakPadS: 0.03, chantTailPadS: 0.02,
    extraPauseMinS: 0.03, extraPauseMaxS: 0.06,
    verdictAutoS: 0.12, timeoutFactor: 3, timeoutPadS: 0.2, minTimeoutS: 0.45,
    walkBurstMs: 30, walkSettleMs: 12, walkMaxBurstsPerRound: 1,
    walkGainPerBurst: 0.20, walkMaxBurstsPerGame: 24
  });
  Object.keys(D.clips).forEach(function (id) {
    var c = D.clips[id];
    c.seconds = (D.pools.chants || []).map(String).indexOf(String(id)) !== -1 ? 0.22
      : (id === "92" || id === "93") ? 0.18 : 0.15;
  });
  Object.keys(D.scriptsByPath).forEach(function (p) { D.scriptsByPath[p].seconds = 0.12; });
  if (D.finale) D.finale.seconds = 0.12;

  var devices = {};
  (opts.deviceSpecs || []).forEach(function (spec) {
    spec.log = log;
    devices[spec.id] = makeRadio(sandbox, spec);
  });
  chooserQueue = (opts.chooser || []).map(function (key) { return devices[key]; });
  navigatorFake.bluetooth.requestDevice = function () {
    var d = chooserQueue.shift();
    return d ? Promise.resolve(d) : Promise.reject(new Error("no more devices in chooser queue"));
  };

  return {
    sandbox: sandbox, K1Soleil: K1Soleil, els: dom.els, log: log,
    devices: devices, audioCtx: audio.ctx, storage: storage
  };
}

function allTx(page) {
  return Object.keys(page.devices).reduce(function (out, k) {
    return out.concat(page.devices[k].txLog.map(function (e) { return Object.assign({ device: k }, e); }));
  }, []);
}
function txOfType(page, type, deviceKey) {
  return allTx(page).filter(function (e) {
    return e.type === type && (!deviceKey || e.device === deviceKey);
  });
}
function hasPath(page, type, name, deviceKey) {
  return txOfType(page, type, deviceKey).some(function (e) { return e.text === name; });
}

// Effect clusters: group oscillator spans with gap < 50 ms into one sound.
function effectClusters(log) {
  var spans = log.oscSpans.filter(function (s) { return s.startWall !== null && s.stopWall !== null; })
    .slice().sort(function (a, b) { return a.startWall - b.startWall; });
  var clusters = [];
  spans.forEach(function (s) {
    var last = clusters[clusters.length - 1];
    if (last && s.startWall <= last.endWall + 50) last.endWall = Math.max(last.endWall, s.stopWall);
    else clusters.push({ startWall: s.startWall, endWall: s.stopWall });
  });
  return clusters;
}

var OVERLAP_TOL = 15;
function overlaps(a, b) {
  return a.startWall < b.endWall - OVERLAP_TOL && b.startWall < a.endWall - OVERLAP_TOL;
}
function soundInvariants(page, label) {
  var log = page.log;
  var clips = log.phonePlayLog.slice().sort(function (a, b) { return a.startWall - b.startWall; });
  var clusters = effectClusters(log);
  var issues = [];

  for (var i = 1; i < clips.length; i++) {
    if (overlaps(clips[i - 1], clips[i])) {
      issues.push("phone clips overlap: " + clips[i - 1].id + " & " + clips[i].id);
    }
  }
  clusters.forEach(function (c) {
    if (clips.some(function (p) { return overlaps(c, p); })) issues.push("phone effect overlaps a phone clip");
    if (log.robotSpeechBusy.some(function (r) { return overlaps(c, r); })) issues.push("phone effect overlaps robot speech");
    if (log.robotTagBusy.some(function (r) { return overlaps(c, r); })) issues.push("phone effect overlaps robot sound tag");
  });
  clips.forEach(function (p) {
    log.robotSpeechBusy.forEach(function (r) {
      if (overlaps(p, r) && r.id !== p.id) {
        issues.push("phone clip " + p.id + " overlaps different robot clip " + r.id);
      }
    });
  });
  check(label, issues.length === 0, issues.slice(0, 6).join("; "));
  return { clips: clips, clusters: clusters, issues: issues };
}

// --------------------------------------------------------------- test sections
async function testCodecAndAllowlist() {
  console.log("\n-- frame codec & TX allowlist --");
  var page = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  var F2 = page.sandbox.K1Frames;
  var vectors = [
    ["0x0F request", F2.hex(F2.encode(0x0f, [])), "ffff020f11"],
    ["0x0F reply autoStand=1", F2.hex(F2.encode(15, [0, 69, 140, 0, 1, 0, 0, 1])), "ffff0a0f00458c0001000001ec"],
    ["0xE2 SpeAction", F2.hex(F2.encode(0xe2, "SpeAction")), "ffff0be2537065416374696f6e73"],
    ["0x17 point left", F2.hex(F2.encode(0x17, "SpeAction/soleil point left")),
     "ffff1d17537065416374696f6e2f736f6c65696c20706f696e74206c65667486"],
    ["0x19 02/2010", F2.hex(F2.encode(0x19, "02/2010")), "ffff091930322f3230313076"],
    ["0x19 11/092", F2.hex(F2.encode(0x19, "11/092")), "ffff081931312f3039324d"],
    ["0x0C stop", F2.hex(F2.encode(0x0c, [])), "ffff020c0e"],
    ["0x01 forward", F2.hex(F2.encode("forward", null)), "ffff020103"],
    ["progress 50", F2.hex(F2.encode(23, [50])), "ffff0317324c"],
    ["0xFA OK", F2.hex(F2.encode(0xfa, "OK")), "ffff04fa4f4b98"]
  ];
  vectors.forEach(function (v) { check("codec " + v[0], v[1] === v[2], v[1] + " != " + v[2]); });
  check("ALLOWED_TX is exactly {1,12,15,23,25,226}",
    Object.keys(page.K1Soleil._test.ALLOWED_TX).map(Number).sort(function (a, b) { return a - b; }).join(",") === "1,12,15,23,25,226");
  check("frames.js autoStand code exists but is unused by soleil.js",
    F2.CODES.autoStand === 17 && !/0x11/i.test(blocks[2]) && !/["']autoStand["']/.test(blocks[2]));

  await page.els.btnConnectSoleil.click();
  var before = allTx(page).length;
  var refused = 0;
  try { await page.K1Soleil.sendFrame(page.K1Soleil.linkA, "autoStand", true); } catch (e) { refused++; }
  try { await page.K1Soleil.sendFrame(page.K1Soleil.linkA, 17, true); } catch (e) { refused++; }
  try { await page.K1Soleil.sendFrame(page.K1Soleil.linkA, "backward", null); } catch (e) { refused++; }
  check("posture toggle & non-forward locomotion refused before GATT",
    refused === 3 && allTx(page).length === before);
}

async function testRadioAndSafety() {
  console.log("\n-- radio: state, directory streaming, progress, write fallback, failures --");
  var page = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", dirVariant: "fa", dirBatched: true, dirMixedCase: true, dirNulPad: true },
      { id: "B", name: "K1-BETA", dirVariant: "quiet", dirSplit: true, progressMode: "partial", clockMs: 120 }
    ],
    chooser: ["A", "B"]
  });
  await page.els.btnConnectBoth.click();
  check("connectBoth reaches two distinct robots",
    page.K1Soleil.linkA.connected && page.K1Soleil.linkB.connected &&
    page.K1Soleil.linkA.device !== page.K1Soleil.linkB.device);
  check("read-only 0x0F state parsed (autoStand=1)",
    page.K1Soleil.linkA.autoStand === 1 && page.els.autostandWarn.hidden === true &&
    hasPath(page, 15, "", "A"));

  // 0xE2: batched frames, mixed case, ".", "..", NUL padding, 0xFA terminator.
  var folderA = await page.K1Soleil._test.checkFolder(page.K1Soleil.linkA, "SpeAction", true);
  check("0xE2 batched + mixed case + NUL + 0xFA on A", folderA.ok && folderA.missing.length === 0,
    JSON.stringify(folderA.missing));
  // 0xE2: split frames across notifications + 650 ms quiet fallback (no 0xFA).
  var folderB = await page.K1Soleil._test.checkFolder(page.K1Soleil.linkB, "SpeAction", true);
  check("0xE2 split frames + quiet-gap fallback on B",
    folderB.ok && folderB.missing.length === 0 &&
    page.K1Soleil.getLogText().indexOf("silence après les entrées") !== -1,
    JSON.stringify(folderB.missing));

  // Progress: unprovoked 100 ignored, real 15 -> 60 -> 100, measured clock persisted.
  var res = await page.K1Soleil.doAction(page.K1Soleil.linkA, "SpeAction/soleil neutral", {});
  check("unprovoked progress-100 ignored; real 100 resolves",
    res && res.outcome === "progress-100" && res.fwMs > 60, JSON.stringify(res));
  check("measured clock persisted to localStorage after real move",
    !!page.K1Soleil.state.measuredClocks["SpeAction/soleil neutral"] &&
    !!page.storage["k1.soleil.clocks.v1"]);
  check("0x0F never polled while a stunt is in flight (A)",
    txOfType(page, 15, "A").every(function (q) { return q.t <= res.fwMs + 100 || q.t < 200; }) ||
    txOfType(page, 15, "A").length <= 1);

  // queryState queues behind taskChain: no 0x0F is sent while a stunt is in flight.
  var qBefore = txOfType(page, 15, "A").length;
  var actP = page.K1Soleil.doAction(page.K1Soleil.linkA, "SpeAction/soleil neutral", {});
  await sleep(25);
  var qMid = txOfType(page, 15, "A").length;
  var st = await page.K1Soleil.queryState(page.K1Soleil.linkA);
  await actP;
  check("queryState waits for in-flight stunt (no 0x0F mid-stunt)",
    qMid === qBefore && st && st.autoStand === 1 &&
    txOfType(page, 15, "A").length === qBefore + 1);

  // Simulated action: real phone audio allowed, zero GATT writes, no clock record.
  var simPage = makePage({});
  simPage.els.chkRehearse.checked = true;
  simPage.els.chkRehearse.dispatchEvent({ type: "change" });
  await simPage.els.btnConnectSoleil.click();
  simPage.K1Soleil.state.measuredClocks = {};
  var simRes = await simPage.K1Soleil.doAction(simPage.K1Soleil.linkA, "SpeAction/soleil neutral", {});
  var simVoice = await simPage.K1Soleil.speak(simPage.K1Soleil.linkA, "2001", {});
  check("rehearsal: zero GATT writes, real phone clip, no clock record",
    simRes.simulated === true && simVoice.outcome === "spoken" &&
    simPage.log.phonePlayLog.some(function (p) { return p.id === "2001"; }) &&
    Object.keys(simPage.K1Soleil.state.measuredClocks).length === 0);

  // Write fallback: no-response refused -> with-response.
  var fb = makePage({
    deviceSpecs: [{ id: "A", name: "K1-FALLBACK", noResponseUnsupported: true, clockMs: 80 }],
    chooser: ["A"]
  });
  await fb.els.btnConnectSoleil.click();
  var fbRes = await fb.K1Soleil.doAction(fb.K1Soleil.linkA, "SpeAction/soleil neutral", {});
  check("NotSupportedError falls back to writeValueWithResponse",
    fbRes.outcome === "progress-100" &&
    txOfType(fb, 23, "A").some(function (e) { return e.via === "withResponse"; }) &&
    fb.devices.A.writeAttempts.some(function (a) { return a.name === "NotSupportedError"; }));

  // Hard write failure: needsReconnect, stop game, NOTHING else sent (no 0x0C).
  var fail = makePage({
    deviceSpecs: [{ id: "A", name: "K1-FAIL", failAllWritesType: 23, clockMs: 80 }],
    chooser: ["A"]
  });
  await fail.els.btnConnectSoleil.click();
  var failed = false;
  try { await fail.K1Soleil.doAction(fail.K1Soleil.linkA, "SpeAction/soleil neutral", {}); }
  catch (e) { failed = true; }
  var failCount = allTx(fail).length;
  await sleep(120);
  check("failed GATT write => needsReconnect and no other frame (not even 0x0C)",
    failed && fail.K1Soleil.linkA.needsReconnect === true &&
    allTx(fail).length === failCount && txOfType(fail, 12).length === 0,
    "failed=" + failed + " needsReconnect=" + fail.K1Soleil.linkA.needsReconnect +
    " tx=" + JSON.stringify(allTx(fail).map(function (e) { return e.type + ":" + e.text; })));

  // Progress timeout: needsReconnect, lastTimeout, no frame sent afterwards.
  var to = makePage({
    deviceSpecs: [{ id: "A", name: "K1-TIMEOUT", progressMode: "no-progress", clockMs: 80 }],
    chooser: ["A"]
  });
  await to.els.btnConnectSoleil.click();
  var timedOut = false;
  try { await to.K1Soleil.doAction(to.K1Soleil.linkA, "SpeAction/soleil neutral", {}); }
  catch (e) { timedOut = /timeout/.test(String(e && e.message)); }
  var toCount = allTx(to).length;
  await sleep(120);
  check("progress timeout => needsReconnect, lastTimeout, no further frames",
    timedOut && to.K1Soleil.linkA.needsReconnect === true &&
    !!to.K1Soleil.state.lastTimeout && allTx(to).length === toCount &&
    txOfType(to, 12).length === 0);

  // Distinct physical devices required for A and B.
  var same = makePage({
    deviceSpecs: [{ id: "A", name: "K1-SAME" }, { id: "B", name: "K1-BETA" }],
    chooser: ["A", "A"]
  });
  await same.els.btnConnectBoth.click();
  check("same physical device refused for A and B",
    same.K1Soleil.linkA.connected && !same.K1Soleil.linkB.connected &&
    same.K1Soleil.getLogText().indexOf("même robot") !== -1);

  // autoStand gate (never toggles posture).
  var as = makePage({
    deviceSpecs: [{ id: "A", name: "K1-AS0", autoStand: 0 }], chooser: ["A"]
  });
  await as.els.btnConnectSoleil.click();
  as.els.modeSelect.value = "manual";
  await as.els.btnStartGame.click();
  check("autoStand=0 blocks startGame and shows warning without any 0x11",
    as.K1Soleil.linkA.autoStand === 0 && as.els.autostandWarn.hidden === false &&
    txOfType(as, 17).length === 0 && txOfType(as, 23).length === 0);
  as.els.chkAllowAutoStand0.checked = true;
  await as.els.btnStartGame.click();
  check("chkAllowAutoStand0 permits play without toggling posture",
    txOfType(as, 0x19).some(function (e) { return e.text === "02/2023"; }) &&
    txOfType(as, 17).length === 0,
    "tx=" + JSON.stringify(allTx(as).map(function (e) { return e.type + ":" + e.text; })) +
    " log=" + as.K1Soleil.getLogText().slice(-500));
}

function testPlanner() {
  console.log("\n-- pure mover planner --");
  var page = makePage({});
  var plan = page.K1Soleil._test.planMoverMove;
  var allPaths = [];
  var ok = true;
  ["facile", "normal", "difficile"].forEach(function (diff) {
    for (var seed = 1; seed <= 12; seed++) {
      var p = plan(0.22, diff, mulberry32(seed));
      var keys = Object.keys(p).sort().join(",");
      var gainRange = p.kind === "quick" ? (p.gain >= 0.09 - 1e-6 && p.gain <= 0.13 + 1e-6)
        : (p.gain >= 0.14 - 1e-6 && p.gain <= 0.22 + 1e-6);
      if (keys !== "clock,gain,kind,label,path,startDelay" || !gainRange ||
          !page.K1Soleil.isSilentPath(p.path) || !(p.clock > 0) || p.startDelay < 0) ok = false;
      allPaths.push(p.path);
    }
  });
  check("plan keys, gain ranges, silent paths, clock >= 0 across 36 seeds", ok);
  check("planMoverMove source never mentions extraPause",
    !/extraPause/.test(plan.toString()));
  var p1 = plan(0.22, "normal", mulberry32(7));
  var p2 = plan(0.22, "normal", mulberry32(7));
  check("planner is deterministic / independent of game state", JSON.stringify(p1) === JSON.stringify(p2));
}

async function testSecretPauseAndMover() {
  console.log("\n-- secret pause & B mover outcomes --");
  var plan = makePage({}).K1Soleil._test.planMoverMove;
  function findSeed(diff, pred) {
    for (var s = 1; s < 4000; s++) {
      var p = plan(0.22, diff, mulberry32(s));
      if (pred(p)) return s;
    }
    return null;
  }
  function makeOutcomePage(seed, bClockMs) {
    var p = makePage({
      deviceSpecs: [
        { id: "A", name: "K1-ALPHA", clockMs: 80 },
        { id: "B", name: "K1-BETA", clockMs: bClockMs, progressMode: "partial" }
      ],
      chooser: ["A", "B"]
    });
    p.K1Soleil._test.setRng(mulberry32(seed));
    return p;
  }

  // Secret pause scan: no numeric pause or window log in DOM/state before point.
  var sClean = findSeed("facile", function (p) { return p.startDelay < 0.12; });
  var cleanPage = makeOutcomePage(sClean, 40);
  await cleanPage.els.btnConnectBoth.click();
  cleanPage.els.difficulty.value = "facile";
  var secretViolations = [];
  var secretP = cleanPage.K1Soleil._test.chantSequence({ withMoverB: true, chantId: "2051" })
    .then(function (res) { return res; });
  var scan = setInterval(function () {
    var st = cleanPage.K1Soleil.state;
    var keys = Object.keys(st).concat(Object.keys(st.links.A)).concat(Object.keys(st.links.B));
    if (keys.some(function (k) { return /extra|pause|fen[eê]tre|window/i.test(k); })) {
      secretViolations.push("state key leaks pause");
    }
    var pointSent = txOfType(cleanPage, 23, "A").some(function (e) {
      return /^SpeAction\/soleil point /.test(e.text);
    });
    if (!pointSent) {
      ["caption", "captionSub", "stageState", "stageTitle", "log", "phoneSoundStatus"].forEach(function (id) {
        var t = cleanPage.els[id] ? cleanPage.els[id].textContent : "";
        if (/fen[eê]tre aveugle|s apr[eè]s le chant/.test(t)) secretViolations.push("DOM " + id + " leaks window");
      });
    }
  }, 12);
  var cleanRes = await secretP;
  clearInterval(scan);
  check("secret pause never exposed in state or DOM before point", secretViolations.length === 0,
    secretViolations.slice(0, 4).join("; "));
  check("post-reveal log mentions the blind window only after point",
    cleanPage.K1Soleil.getLogText().indexOf("fenêtre aveugle") !== -1 &&
    cleanRes.point.outcome === "progress-100");
  check("clean outcome when B finishes before tSoleil",
    cleanRes.attempt.outcomeAtSoleil === "clean" && cleanRes.attempt.movedAtSoleil === true);

  // Caught outcome: B starts before tSoleil, finishes to completion (no 0x0C).
  var sCaught = findSeed("facile", function (p) { return p.startDelay > 0.05 && p.startDelay < 0.14; });
  var caughtPage = makeOutcomePage(sCaught, 400);
  await caughtPage.els.btnConnectBoth.click();
  caughtPage.els.difficulty.value = "facile";
  var caughtRes = await caughtPage.K1Soleil._test.chantSequence({ withMoverB: true, chantId: "2051" });
  await caughtRes.attempt.promise;
  check("caught outcome: B started but did not finish at tSoleil",
    caughtRes.attempt.outcomeAtSoleil === "caught" && caughtRes.attempt.movedAtSoleil === true &&
    caughtRes.attempt.finishedAtSoleil === false,
    "outcome=" + caughtRes.attempt.outcomeAtSoleil + " moved=" + caughtRes.attempt.movedAtSoleil +
    " finished=" + caughtRes.attempt.finishedAtSoleil + " plan=" + JSON.stringify(caughtRes.attempt.plan) +
    " act=" + JSON.stringify(caughtRes.attempt.action && {
      sentAt: caughtRes.attempt.action.sentAt, moved: caughtRes.attempt.action.moved,
      done: caughtRes.attempt.action.done, started: caughtRes.attempt.action.started
    }) + " tSoleil=" + caughtRes.attempt.tSoleil +
    " dispatchedAt=" + caughtRes.attempt.dispatchedAt +
    " cancelled=" + caughtRes.attempt.cancelled +
    " phone2051=" + JSON.stringify(caughtPage.log.phonePlayLog.filter(function (p) { return p.id === "2051"; })) +
    " log=" + caughtPage.K1Soleil.getLogText().slice(-1400));
  check("caught mover finishes its stunt to completion; no 0x0C sent",
    caughtRes.attempt.action && caughtRes.attempt.action.done === true &&
    txOfType(caughtPage, 12, "B").length === 0 &&
    hasPath(caughtPage, 23, caughtRes.attempt.path, "B"),
    "done=" + (caughtRes.attempt.action && caughtRes.attempt.action.done) +
    " stop=" + txOfType(caughtPage, 12, "B").length +
    " txB=" + JSON.stringify(txOfType(caughtPage, 23, "B").map(function (e) { return e.text; })));

  // No-move outcome: late plan cancelled before start, zero 0x17 on B.
  var sLate = findSeed("facile", function (p) { return p.startDelay > 0.36; });
  var latePage = makeOutcomePage(sLate, 80);
  await latePage.els.btnConnectBoth.click();
  latePage.els.difficulty.value = "facile";
  var lateRes = await latePage.K1Soleil._test.chantSequence({ withMoverB: true, chantId: "2051" });
  await lateRes.attempt.promise;
  check("no-move outcome: late B action cancelled, zero 0x17 on B",
    lateRes.attempt.outcomeAtSoleil === "no-move" &&
    txOfType(latePage, 23, "B").every(function (e) { return e.data.length === 1; }),
    "outcome=" + lateRes.attempt.outcomeAtSoleil + " plan=" + JSON.stringify(lateRes.attempt.plan) +
    " txB=" + JSON.stringify(txOfType(latePage, 23, "B").map(function (e) { return e.text; })));
}

async function testSyncAudio() {
  console.log("\n-- synchronized phone + robot sound --");
  var page = makePage({
    deviceSpecs: [{ id: "A", name: "K1-ALPHA", clockMs: 80 }],
    chooser: ["A"]
  });
  await page.els.btnConnectSoleil.click();
  check("phoneSoundMode defaults to sync",
    page.K1Soleil.voiceMode() === "sync" && page.els.syncOffsetMs.value === "60");

  // Positive voice offset: phone buffer scheduled +60 ms, robot 0x19 same clip.
  await page.K1Soleil.speak(page.K1Soleil.linkA, "2001", {});
  var ph = page.log.phonePlayLog.filter(function (p) { return p.id === "2001"; }).pop();
  var rr = txOfType(page, 0x19, "A").filter(function (e) { return e.text === "02/2001"; }).pop();
  check("sync voice: same MP3 on robot (0x19) and phone", !!ph && !!rr,
    "phone=" + JSON.stringify(page.log.phonePlayLog.map(function (p) { return p.id; })) +
    " tx19=" + JSON.stringify(txOfType(page, 0x19, "A").map(function (e) { return e.text; })) +
    " speechTxCount=" + page.K1Soleil.linkA.speechTxCount +
    " lastSpeech=" + JSON.stringify(page.K1Soleil.linkA.lastSpeech) +
    " simulate=" + page.els.chkRehearse.checked +
    " log=" + page.K1Soleil.getLogText().slice(-600));
  check("positive offset schedules phone ~+60 ms",
    ph && Math.abs((ph.scheduledWhen - ph.ctxTimeAtSchedule) * 1000 - 60) < 35,
    ph ? "scheduled=" + ((ph.scheduledWhen - ph.ctxTimeAtSchedule) * 1000) : "missing");

  // Negative voice offset: phone starts now, robot 0x19 delayed ~80 ms.
  page.els.syncOffsetMs.value = "-80";
  page.els.syncOffsetMs.dispatchEvent({ type: "input" });
  check("offset label shows signed value", page.els.syncOffsetVal.textContent === "-80");
  await page.K1Soleil.speak(page.K1Soleil.linkA, "2002", {});
  var ph2 = page.log.phonePlayLog.filter(function (p) { return p.id === "2002"; }).pop();
  var rr2 = txOfType(page, 0x19, "A").filter(function (e) { return e.text === "02/2002"; }).pop();
  check("negative offset: phone starts immediately and robot 0x19 delayed ~80 ms",
    ph2 && rr2 &&
    Math.abs((ph2.scheduledWhen - ph2.ctxTimeAtSchedule) * 1000) < 30 &&
    Math.abs((rr2.t - ph2.startWall) - 80) < 45,
    ph2 && rr2 ? "delay=" + (rr2.t - ph2.startWall) : "missing ph=" + JSON.stringify(ph2) + " rr=" + JSON.stringify(rr2));

  page.els.syncOffsetMs.value = "60";
  page.els.syncOffsetMs.dispatchEvent({ type: "input" });
  page.els.pointSyncOffsetMs.value = "40";
  page.els.pointSyncOffsetMs.dispatchEvent({ type: "input" });
  var seq = await page.K1Soleil._test.chantSequence({ chantId: "2051", pointSide: "left" });
  var pointFrame = txOfType(page, 23, "A").filter(function (e) {
    return /^SpeAction\/soleil point left$/.test(e.text);
  }).pop();
  var pointPhone = page.log.phonePlayLog.filter(function (p) { return p.id === "92"; }).pop();
  check("point in sync: sounding .sh path + phone shout 92",
    seq.pointPath === "SpeAction/soleil point left" && !!pointFrame && !!pointPhone);
  check("point phone shout anchored ~+40 ms to 0x17 write",
    pointFrame && pointPhone && Math.abs((pointPhone.startWall - pointFrame.t) - 40) < 45,
    pointFrame && pointPhone ? "delay=" + (pointPhone.startWall - pointFrame.t) : "missing");

  // Negative point offset: phone starts ~60 ms BEFORE the 0x17 write.
  page.els.pointSyncOffsetMs.value = "-60";
  page.els.pointSyncOffsetMs.dispatchEvent({ type: "input" });
  await page.K1Soleil._test.chantSequence({ chantId: "2052", pointSide: "right" });
  var pointFrame2 = txOfType(page, 23, "A").filter(function (e) {
    return /^SpeAction\/soleil point right$/.test(e.text);
  }).pop();
  var pointPhone2 = page.log.phonePlayLog.filter(function (p) { return p.id === "93"; }).pop();
  check("negative point offset: phone shout starts ~60 ms before 0x17",
    pointFrame2 && pointPhone2 && Math.abs((pointFrame2.t - pointPhone2.startWall) - 60) < 50,
    pointFrame2 && pointPhone2 ? "lead=" + (pointFrame2.t - pointPhone2.startWall) : "missing frame=" + JSON.stringify(pointFrame2) + " phone=" + JSON.stringify(pointPhone2));

  soundInvariants(page, "sync section keeps all sounds non-overlapping");

  // Chant waits for phone onended (not just the robot estimate).
  var ext = makePage({ phoneEndExtraMs: 110, deviceSpecs: [{ id: "A", name: "K1-EXT" }], chooser: ["A"] });
  await ext.els.btnConnectSoleil.click();
  var extRes = await ext.K1Soleil._test.chantSequence({ chantId: "2051", pointSide: "left" });
  var chantPhoneEnd = ext.log.phoneStopLog.filter(function (s) { return s.id === "2051" && s.why === "ended"; })
    .map(function (s) { return s.at; }).pop();
  var extPointPhone = ext.log.phonePlayLog.filter(function (p) { return p.id === "92"; }).pop();
  check("chant waits for phone onended before point shout",
    chantPhoneEnd && extPointPhone && extPointPhone.startWall >= chantPhoneEnd - 10,
    chantPhoneEnd && extPointPhone ? "gap=" + (extPointPhone.startWall - chantPhoneEnd) : "missing");
  void extRes;

  // Motion-free sync test button: 2 x 11/092 via 0x19, zero 0x17.
  page.els.pointSyncOffsetMs.value = "40";
  page.els.pointSyncOffsetMs.dispatchEvent({ type: "input" });
  var txBefore = allTx(page).length;
  await page.els.btnPhoneSoundTest.click();
  var speechTx = allTx(page).slice(txBefore).filter(function (e) {
    return e.type === 0x19 && e.text === "11/092";
  });
  var motionTx = allTx(page).slice(txBefore).filter(function (e) { return e.type === 23; });
  var phone92 = page.log.phonePlayLog.filter(function (p) { return p.id === "92"; });
  check("btnPhoneSoundTest plays 11/092 twice on robot + phone, zero motion",
    speechTx.length === 2 && phone92.length >= 2 && motionTx.length === 0 &&
    page.els.phoneSoundStatus.textContent.indexOf("Test terminé") !== -1,
    "0x19=" + speechTx.length + " phone=" + phone92.length + " 0x17=" + motionTx.length +
    " allTx19=" + JSON.stringify(txOfType(page, 0x19).map(function (e) { return e.text; })) +
    " status=" + page.els.phoneSoundStatus.textContent);
  soundInvariants(page, "sync test still has no overlapping sounds");

  // Explicit phone-only buttons work with zero robots connected.
  var bare = makePage({});
  await bare.els.mBtnPhoneSoleil.click();
  await bare.els.mBtnWhistle.click();
  await bare.els.btnPhoneFxTest.click();
  check("mBtnPhoneSoleil + mBtnWhistle + btnPhoneFxTest work with zero robots",
    bare.log.phonePlayLog.some(function (p) { return p.id === "92" || p.id === "93"; }) &&
    bare.log.oscSpans.length >= 4 && allTx(bare).length === 0);
  soundInvariants(bare, "phone-only referee buttons never overlap");

  // pointSoundTest runs both sounding point .sh paths and phone shouts 92/93.
  var pst = makePage({ deviceSpecs: [{ id: "A", name: "K1-PST" }], chooser: ["A"] });
  await pst.els.btnConnectSoleil.click();
  await pst.els.btnPointSoundTest.click();
  check("btnPointSoundTest emits both sounding point paths + phone 92/93",
    hasPath(pst, 23, "SpeAction/soleil point left", "A") &&
    hasPath(pst, 23, "SpeAction/soleil point right", "A") &&
    txOfType(pst, 0x19).length === 0 &&
    pst.log.phonePlayLog.some(function (p) { return p.id === "92"; }) &&
    pst.log.phonePlayLog.some(function (p) { return p.id === "93"; }),
    "tx=" + JSON.stringify(allTx(pst).map(function (e) { return e.type + ":" + e.text; })) +
    " phone=" + JSON.stringify(pst.log.phonePlayLog.map(function (p) { return p.id; })));
  soundInvariants(pst, "point sound test keeps all sounds non-overlapping");
}

async function testModeIsolation() {
  console.log("\n-- robot-only, phone-only, preflight & calibration --");
  var specs = [
    { id: "A", name: "K1-ALPHA", dirVariant: "fa",
      cardDirs: { SpeAction: STATIC_DATA.requiredOnCard.SpeAction.concat([".", ".."]), "02": [], "11": [] } },
    { id: "B", name: "K1-BETA", dirVariant: "fa",
      cardDirs: { SpeAction: STATIC_DATA.requiredOnCard.SpeAction.concat([".", ".."]), "02": [], "11": [] } }
  ];

  // Phone mode: only SpeAction required, zero 0x19 ever, silent point + phone 92/93.
  var ph = makePage({ deviceSpecs: specs, chooser: ["A", "B"] });
  await ph.els.btnConnectBoth.click();
  ph.els.phoneSoundMode.value = "phone";
  ph.els.phoneSoundMode.dispatchEvent({ type: "change" });
  var pf = await ph.K1Soleil.preflight({ force: true });
  check("phone mode preflight OK with empty 02/ and 11/ folders",
    Array.isArray(pf) && pf.length === 2 && pf.every(function (r) { return r.ok; }) &&
    txOfType(ph, 226).every(function (e) { return e.text === "SpeAction"; }) &&
    ph.els.preflightResult.textContent.indexOf("SpeAction") !== -1,
    "pf=" + JSON.stringify(pf) + " e2=" + JSON.stringify(txOfType(ph, 226).map(function (e) { return e.text; })) +
    " result=" + ph.els.preflightResult.textContent);
  ph.els.modeSelect.value = "show";
  ph.els.roundsSelect.value = "1";
  ph.els.chkSpokenVerdicts.checked = false;
  await ph.els.btnStartGame.click();
  check("phone mode sends zero 0x19 on any robot",
    txOfType(ph, 0x19).length === 0);
  check("phone mode: silent point .sh + phone shout 92/93 + phone chant",
    txOfType(ph, 23).some(function (e) { return /soleil point (left|right) silent$/.test(e.text); }) &&
    ph.log.phonePlayLog.some(function (p) { return p.id === "92" || p.id === "93"; }) &&
    ph.log.phonePlayLog.some(function (p) { return STATIC_DATA.pools.chants.map(String).indexOf(p.id) !== -1; }));
  check("phone mode finale: silent Celebrate clone + phone fanfare",
    txOfType(ph, 23).some(function (e) { return /soleil silent Celebrate$/.test(e.text); }) &&
    effectClusters(ph.log).length >= 1);
  soundInvariants(ph, "phone mode keeps all sounds non-overlapping");
  // Manual "sayMover" works in phone mode even without B connected.
  var phBare = makePage({});
  phBare.els.phoneSoundMode.value = "phone";
  phBare.els.phoneSoundMode.dispatchEvent({ type: "change" });
  await phBare.els.mBtnSayMover.click();
  check("phone mode permits Henri's voice without B connected",
    phBare.log.phonePlayLog.length > 0 && allTx(phBare).length === 0);

  // Robot mode: gameplay sends 0x19, zero phone clips/effects (effects off).
  var rb = makePage({
    deviceSpecs: [{ id: "A", name: "K1-ALPHA", dirVariant: "fa" }],
    chooser: ["A"]
  });
  await rb.els.btnConnectSoleil.click();
  rb.els.phoneSoundMode.value = "robot";
  rb.els.phoneSoundMode.dispatchEvent({ type: "change" });
  rb.els.chkPhoneEffects.checked = false;
  await rb.K1Soleil.speak(rb.K1Soleil.linkA, "2001", {});
  await rb.K1Soleil._test.chantSequence({ chantId: "2051", pointSide: "left" });
  check("robot mode: 0x19 on robot, zero phone clips/effects from gameplay",
    hasPath(rb, 0x19, "02/2001", "A") &&
    txOfType(rb, 0x19).some(function (e) { return e.text === "02/2051"; }) &&
    hasPath(rb, 23, "SpeAction/soleil point left", "A") &&
    rb.log.phonePlayLog.length === 0 && rb.log.oscSpans.length === 0,
    "tx19=" + JSON.stringify(txOfType(rb, 0x19).map(function (e) { return e.text; })) +
    " tx23=" + JSON.stringify(txOfType(rb, 23).map(function (e) { return e.text; })) +
    " phone=" + JSON.stringify(rb.log.phonePlayLog.map(function (p) { return p.id; })) +
    " osc=" + rb.log.oscSpans.length);
  await rb.els.mBtnPhoneSoleil.click();
  await rb.els.mBtnWhistle.click();
  check("robot mode still allows explicit phone referee buttons",
    rb.log.phonePlayLog.some(function (p) { return p.id === "92" || p.id === "93"; }) &&
    rb.log.oscSpans.length > 0);

  // Calibration in phone mode skips 11/ sounding point check.
  var cal = makePage({
    deviceSpecs: [{ id: "A", name: "K1-ALPHA", dirVariant: "fa",
      cardDirs: { SpeAction: STATIC_DATA.requiredOnCard.SpeAction.concat([".", ".."]), "02": [], "11": [] } }],
    chooser: ["A"]
  });
  await cal.els.btnConnectSoleil.click();
  cal.els.phoneSoundMode.value = "phone";
  cal.els.phoneSoundMode.dispatchEvent({ type: "change" });
  cal.els.calSound.checked = true;
  await cal.els.btnCalibrate.click();
  check("calibration in phone mode checks only SpeAction",
    txOfType(cal, 226).every(function (e) { return e.text === "SpeAction"; }));
}

async function testVerdictsAndFinale() {
  console.log("\n-- referee effects, verdicts & finale ordering --");
  var page = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 400, progressMode: "partial" }
    ],
    chooser: ["A", "B"]
  });
  await page.els.btnConnectBoth.click();
  page.els.modeSelect.value = "show";
  page.els.roundsSelect.value = "1";
  page.els.chkSpokenVerdicts.checked = true;
  page.els.chkPhoneEffects.checked = true;
  await page.els.btnStartGame.click();
  check("full show round finishes and reaches winSequence finale",
    page.K1Soleil.getLogText().indexOf("partie terminée") !== -1 &&
    hasPath(page, 23, "SpeAction/Celebrate", "A"),
    "lastResult=" + JSON.stringify(page.K1Soleil.state.lastResult) +
    " tx23=" + JSON.stringify(txOfType(page, 23).map(function (e) { return e.text; })) +
    " log=" + page.K1Soleil.getLogText().slice(-1200));
  var inv = soundInvariants(page, "full show round: no overlapping sounds");
  var fanfare = inv.clusters[inv.clusters.length - 1];
  var finaleTx = txOfType(page, 23, "A").filter(function (e) { return e.text === "SpeAction/Celebrate"; }).pop();
  check("sync finale plays phone fanfare BEFORE robot Celebrate sound tag",
    !!fanfare && !!finaleTx && finaleTx.t >= fanfare.endWall - 25,
    finaleTx && fanfare ? "gap=" + (finaleTx.t - fanfare.endWall) : "missing");

  // Human verdict enqueues whistle/chime BEFORE the spoken verdict line.
  var vd = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await vd.els.btnConnectSoleil.click();
  vd.els.modeSelect.value = "child_solo";
  vd.els.roundsSelect.value = "1";
  vd.els.chkAutoVerdict.checked = false;
  vd.els.chkSpokenVerdicts.checked = true;
  vd.els.chkPhoneEffects.checked = true;
  var gameP = vd.els.btnStartGame.click();
  await waitFor(function () { return vd.els.verdictRow.hidden === false; }, "verdict row");
  vd.els.btnVerdictCaught.click();
  await gameP;
  var whistle = effectClusters(vd.log)[0];
  var speech = vd.log.robotSpeechBusy.slice().sort(function (a, b) { return a.startWall - b.startWall; }).pop();
  check("verdict('caught') plays referee whistle before spoken verdict line",
    !!whistle && !!speech && whistle.endWall <= speech.startWall + 25,
    whistle && speech ? "gap=" + (speech.startWall - whistle.endWall) : "missing");
  soundInvariants(vd, "verdict whistle never overlaps a voice");
}

async function testStopSoftStopAndDisconnect() {
  console.log("\n-- STOP, softStop & unexpected disconnect --");
  // stop(): 0x0C on connected links, phone audio cancelled, blocked until ready().
  var st = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await st.els.btnConnectSoleil.click();
  var speakP = st.K1Soleil.speak(st.K1Soleil.linkA, "2001", {});
  await sleep(25);
  await st.els.btnStop.click();
  await speakP.catch(function () {});
  check("stop() sends 0x0C immediately and stops phone playback",
    txOfType(st, 12, "A").length === 1 && st.K1Soleil.state.phoneLive.length === 0 &&
    st.log.phoneStopLog.some(function (s) { return s.id === "2001" && s.why === "stopped"; }));
  check("stop() blocks motion until ready()",
    st.K1Soleil.state.blocked === true && st.K1Soleil.state.abort === true);
  await st.els.btnReady.click();
  var afterReady = await st.K1Soleil.doAction(st.K1Soleil.linkA, "SpeAction/soleil neutral", {});
  check("ready() re-arms motion", afterReady.outcome === "progress-100" &&
    st.K1Soleil.state.blocked === false);

  // softStop(): no 0x0C, current phone speech finishes naturally.
  var soft = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await soft.els.btnConnectSoleil.click();
  var softP = soft.K1Soleil.speak(soft.K1Soleil.linkA, "2001", {});
  await sleep(25);
  soft.K1Soleil.softStop();
  await softP;
  check("softStop never sends 0x0C and lets current phone speech end naturally",
    txOfType(soft, 12).length === 0 &&
    soft.log.phoneStopLog.some(function (s) { return s.id === "2001" && s.why === "ended"; }) &&
    !soft.log.phoneStopLog.some(function (s) { return s.why === "stopped"; }));

  // softStop during game exits without win line or finale, and never sends 0x0C.
  var sg = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await sg.els.btnConnectSoleil.click();
  sg.els.modeSelect.value = "child_solo";
  sg.els.roundsSelect.value = "5";
  sg.els.chkSpokenVerdicts.checked = false;
  var sgP = sg.els.btnStartGame.click();
  await waitFor(function () { return sg.els.verdictRow.hidden === false; }, "softstop verdict");
  sg.els.btnSoftStop.click();
  await sgP;
  check("softStop exits game without finale and without 0x0C",
    sg.K1Soleil.state.lastResult && sg.K1Soleil.state.lastResult.stopped === "soft" &&
    txOfType(sg, 12).length === 0 && !hasPath(sg, 23, "SpeAction/Celebrate", "A"));

  // Unexpected BLE disconnect mid-stunt: phone audio stopped, needsReconnect.
  var disc = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await disc.els.btnConnectSoleil.click();
  var discP = disc.K1Soleil.speak(disc.K1Soleil.linkA, "2001", {});
  await sleep(25);
  disc.devices.A.gatt.disconnect();
  await discP.catch(function () {});
  check("unexpected gattserverdisconnected stops phone audio and requires reconnect",
    disc.K1Soleil.linkA.needsReconnect === true && disc.K1Soleil.state.abort === true &&
    disc.K1Soleil.state.phoneLive.length === 0);
}

async function testModesAndFallbacks() {
  console.log("\n-- child_solo / child_race / manual / rehearsal / HTMLAudio fallback --");
  // child_solo auto verdict with chip + B silent cheerleader.
  var solo = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await solo.els.btnConnectBoth.click();
  solo.els.modeSelect.value = "child_solo";
  solo.els.roundsSelect.value = "1";
  solo.els.chkAutoVerdict.checked = true;
  solo.els.chkSpokenVerdicts.checked = false;
  await solo.els.btnStartGame.click();
  check("child_solo auto verdict finishes with child progress and B silent cheer",
    solo.K1Soleil.state.pos.child > 0 &&
    txOfType(solo, 23, "B").some(function (e) { return /soleil silent /.test(e.text); }) &&
    solo.K1Soleil.state.lastResult && solo.K1Soleil.state.lastResult.rounds === 1,
    "pos=" + JSON.stringify(solo.K1Soleil.state.pos) +
    " lastResult=" + JSON.stringify(solo.K1Soleil.state.lastResult) +
    " txB=" + JSON.stringify(txOfType(solo, 23, "B").map(function (e) { return e.text; })) +
    " log=" + solo.K1Soleil.getLogText().slice(-1100));
  soundInvariants(solo, "child_solo keeps all sounds non-overlapping");

  // child_race tie goes to the child (both bars reach 100 % on the same round).
  var planRace = makePage({}).K1Soleil._test.planMoverMove;
  var tieSeed = 1;
  for (tieSeed = 1; tieSeed < 4000; tieSeed++) {
    if (planRace(0.22, "normal", mulberry32(tieSeed)).startDelay < 0.10) break;
  }
  var race = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 40, progressMode: "partial" }
    ], chooser: ["A", "B"]
  });
  await race.els.btnConnectBoth.click();
  race.els.modeSelect.value = "child_race";
  race.els.roundsSelect.value = "1";
  race.els.chkAutoVerdict.checked = false;
  race.els.chkSpokenVerdicts.checked = false;
  race.K1Soleil._test.setRng(mulberry32(tieSeed));
  var raceP = race.els.btnStartGame.click();
  await waitFor(function () { return race.els.verdictRow.hidden === false; }, "race verdict");
  race.K1Soleil.state.pos.child = 1;
  race.K1Soleil.state.pos.B = 1;
  race.els.btnVerdictClean.click();
  await raceP;
  check("child_race tie goes to child",
    race.K1Soleil.state.lastResult && race.K1Soleil.state.lastResult.winner === "child" &&
    race.K1Soleil.state.pos.child >= 1 && race.K1Soleil.state.pos.B >= 1,
    "pos=" + JSON.stringify(race.K1Soleil.state.pos) +
    " lastResult=" + JSON.stringify(race.K1Soleil.state.lastResult) +
    " log=" + race.K1Soleil.getLogText().slice(-900));
  check("child win congratulates via Henri 2109", hasPath(race, 0x19, "02/2109", "B"),
    "tx19=" + JSON.stringify(txOfType(race, 0x19).map(function (e) { return e.text; })));
  soundInvariants(race, "child_race keeps all sounds non-overlapping");

  // manual mode startGame speaks 2023 and leaves gameRunning=false.
  var man = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await man.els.btnConnectSoleil.click();
  man.els.modeSelect.value = "manual";
  await man.els.btnStartGame.click();
  check("manual mode intro 2023 leaves gameRunning false",
    hasPath(man, 0x19, "02/2023", "A") && man.K1Soleil.state.gameRunning === false);
  await man.els.mBtnPhoneSoleil.click();
  man.els.mBtnChantSoleil.click();
  await sleep(30);
  check("manualBusy refuses btnPhoneSoundTest",
    man.K1Soleil.state.manualBusy === true);
  var refusedTest = await man.els.btnPhoneSoundTest.click();
  check("btnPhoneSoundTest returns false during manualBusy", refusedTest === false ||
    man.els.phoneSoundStatus.textContent.indexOf("Arrêtez") !== -1);

  // HTMLAudioElement fallback when Web Audio is unavailable.
  var fb = makePage({ noAudioContext: true });
  var fbRes = await fb.K1Soleil.playPhoneClipNow("2001", 0);
  check("HTMLAudioElement fallback plays the embedded MP3 when AudioContext is absent",
    fbRes.why === "ended" &&
    fb.log.htmlAudioLog.some(function (e) { return e.id === "2001" && !e.silentWav; }) &&
    fb.K1Soleil.getPhoneCtx() === null);
  await fb.K1Soleil.unlockPhoneAudio();
  check("unlockPhoneAudio plays silent WAV even without Web Audio",
    fb.log.htmlAudioLog.some(function (e) { return e.silentWav; }));

  // Web Audio unlock resumes suspended AudioContext.
  var un = makePage({});
  await un.els.mBtnPhoneSoleil.click();
  check("onClick gesture unlocks Web Audio (ctx running)",
    un.K1Soleil.getPhoneCtx() && un.K1Soleil.getPhoneCtx().state === "running" &&
    un.K1Soleil.getPhoneCtx().__resumeCount > 0 &&
    un.log.htmlAudioLog.some(function (e) { return e.silentWav; }));

  // Rehearsal in sync mode: real phone clips with zero GATT writes.
  var reh = makePage({});
  reh.els.chkRehearse.checked = true;
  reh.els.chkRehearse.dispatchEvent({ type: "change" });
  await reh.els.btnConnectSoleil.click();
  await reh.K1Soleil._test.chantSequence({ chantId: "2051", pointSide: "left" });
  check("rehearsal in sync mode plays phone chant + point with zero GATT",
    allTx(reh).length === 0 &&
    reh.log.phonePlayLog.some(function (p) { return p.id === "2051"; }) &&
    reh.log.phonePlayLog.some(function (p) { return p.id === "92"; }) &&
    reh.K1Soleil.linkA.simTxCount > 0);
  soundInvariants(reh, "rehearsal sync keeps all sounds non-overlapping");
}

async function testLocomotionAndRunModes() {
  console.log("\n-- real forward locomotion (0x01 / 0x0C) & timed / child run modes --");

  // Manual single burst: 0x01 then 0x0C, no 0x0F or 0x17/0x19 mid-walk.
  var man = makePage({
    deviceSpecs: [{ id: "A", name: "K1-ALPHA" }, { id: "B", name: "K1-BETA" }],
    chooser: ["A", "B"]
  });
  await man.els.btnConnectBoth.click();
  await man.els.mBtnRunForwardA.click();
  var fwdA = txOfType(man, 1, "A");
  var stopA = txOfType(man, 12, "A");
  var midWalk = allTx(man).filter(function (e) {
    return e.device === "A" && e.t >= fwdA[0].t && e.t <= stopA[0].t;
  });
  check("manual forward burst sends 0x01 then 0x0C with nothing in between",
    fwdA.length === 1 && fwdA[0].hex === "ffff020103" && stopA.length === 1 &&
    midWalk.length === 2 && midWalk[0].type === 1 && midWalk[1].type === 12,
    "txA=" + JSON.stringify(allTx(man).filter(function (e) { return e.device === "A"; })
      .map(function (e) { return e.type + "@" + (e.t - fwdA[0].t); })));

  // Autonomous race against time/rounds: B physically runs, A never walks.
  var auto = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await auto.els.btnConnectBoth.click();
  auto.els.modeSelect.value = "auto_run";
  auto.els.roundsSelect.value = "8";
  auto.els.runTimeSelect.value = "120";
  auto.els.chkSpokenVerdicts.checked = false;
  await auto.els.btnStartGame.click();
  var fwdB = txOfType(auto, 1, "B");
  var fwdA2 = txOfType(auto, 1, "A");
  check("auto_run: B really walks forward in 0x01 bursts and reaches the Soleil",
    fwdB.length >= 4 && auto.K1Soleil.state.pos.B >= 1 &&
    auto.K1Soleil.state.lastResult && auto.K1Soleil.state.lastResult.winner === "B" &&
    txOfType(auto, 12, "B").length >= fwdB.length,
    "pos=" + JSON.stringify(auto.K1Soleil.state.pos) +
    " lastResult=" + JSON.stringify(auto.K1Soleil.state.lastResult) +
    " burstsB=" + fwdB.length +
    " log=" + auto.K1Soleil.getLogText().slice(-700));
  check("no end-of-game parade: A never walks in auto_run",
    fwdA2.length === 0 && auto.K1Soleil.getLogText().indexOf("défilé final") === -1,
    "fwdA=" + fwdA2.length + " fwdB=" + fwdB.length);
  check("auto_run never polls 0x0F while any robot walks",
    txOfType(auto, 15, "A").concat(txOfType(auto, 15, "B")).every(function (q) {
      return !fwdA2.concat(fwdB).some(function (w) {
        return w.device === q.device && q.t > w.t && q.t < w.t + 43;
      });
    }));
  soundInvariants(auto, "auto_run keeps all sounds non-overlapping");

  // Expired countdown stops the race as a draw (no 100 %), zero walk frames.
  var timed = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await timed.els.btnConnectBoth.click();
  timed.els.modeSelect.value = "auto_run";
  timed.els.roundsSelect.value = "8";
  timed.els.chkSpokenVerdicts.checked = false;
  Object.defineProperty(timed.K1Soleil.state, "runDeadlineMs", {
    configurable: true,
    get: function () { return Date.now() - 1000; },
    set: function () {}
  });
  await timed.els.btnStartGame.click();
  check("auto_run countdown expiry is a draw at 0 % (no 100 %, no win, no racing)",
    timed.K1Soleil.state.lastResult && timed.K1Soleil.state.lastResult.winner === "draw" &&
    timed.K1Soleil.state.pos.B === 0 && timed.K1Soleil.state.walkBurstsTotal === 0 &&
    timed.els.caption.textContent.indexOf("Match nul") !== -1 &&
    !txOfType(timed, 23).some(function (e) { return /Celebrate/.test(e.text); }) &&
    effectClusters(timed.log).length === 0 &&
    !["2020", "2021", "2108", "2109"].some(function (id) {
      return txOfType(timed, 25).some(function (e) { return e.text === "02/" + id; }) ||
             timed.log.phonePlayLog.some(function (p) { return p.id === id; });
    }),
    "lastResult=" + JSON.stringify(timed.K1Soleil.state.lastResult) +
    " pos=" + JSON.stringify(timed.K1Soleil.state.pos) +
    " bursts=" + timed.K1Soleil.state.walkBurstsTotal +
    " caption=" + timed.els.caption.textContent +
    " tx19=" + JSON.stringify(txOfType(timed, 25).map(function (e) { return e.text; })) +
    " phone=" + JSON.stringify(timed.log.phonePlayLog.map(function (p) { return p.id; })));
  soundInvariants(timed, "auto_run countdown draw keeps all sounds non-overlapping");

  // Child-controlled RUN/STOP: A is the autonomous Soleil, phone plays « Soleil ! ».
  var child = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await child.els.btnConnectBoth.click();
  child.els.modeSelect.value = "child_run";
  child.els.roundsSelect.value = "1";
  child.els.runTimeSelect.value = "120";
  child.els.chkSpokenVerdicts.checked = false;
  var childP = child.els.btnStartGame.click();
  await waitFor(function () { return !child.els.btnChildRunStop.disabled; }, "child RUN button enabled");
  await child.els.btnChildRunStop.click();     // arm RUN before the chant
  await childP;
  check("child_run: child RUN button makes B walk, phone plays chant + « Soleil ! »",
    child.K1Soleil.state.pos.B > 0 && txOfType(child, 1, "B").length >= 1 &&
    child.log.phonePlayLog.some(function (p) { return /^20(5[1-4])$/.test(p.id); }) &&
    child.log.phonePlayLog.some(function (p) { return p.id === "92" || p.id === "93"; }) &&
    child.els.btnChildRunStop.textContent.indexOf("STOP B") !== -1 &&
    child.K1Soleil.state.childRunWanted === true,
    "pos=" + JSON.stringify(child.K1Soleil.state.pos) +
    " fwdB=" + txOfType(child, 1, "B").length +
    " btn=" + child.els.btnChildRunStop.textContent +
    " wanted=" + child.K1Soleil.state.childRunWanted +
    " phone=" + JSON.stringify(child.log.phonePlayLog.map(function (p) { return p.id; })) +
    " log=" + child.K1Soleil.getLogText().slice(-700));
  soundInvariants(child, "child_run keeps all sounds non-overlapping");
  check("B stopped by 0x0C before « Soleil ! » is judged clean, not still running",
    child.K1Soleil.state.pos.B > 0 &&
    child.K1Soleil.getLogText().indexOf("arrêté avant « Soleil ! »") !== -1 &&
    child.K1Soleil.getLogText().indexOf("attrapé en pleine marche") === -1,
    "pos=" + JSON.stringify(child.K1Soleil.state.pos) +
    " log=" + child.K1Soleil.getLogText().slice(-500));

  // Child STOP B cuts the in-flight 0x01 burst promptly with 0x0C (no waiting
  // for the full burst) and B is judged clean if the stop lands before T_soleil.
  var cut = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await cut.els.btnConnectBoth.click();
  cut.K1Soleil.data.timing.walkBurstMs = 900;
  cut.els.modeSelect.value = "child_run";
  cut.els.modeSelect.dispatchEvent({ type: "change" });
  cut.els.roundsSelect.value = "1";
  cut.els.chkSpokenVerdicts.checked = false;
  await cut.els.btnChildRunStop.click();     // arm RUN before the game starts
  var cutP = cut.els.btnStartGame.click();
  await waitFor(function () { return txOfType(cut, 1, "B").length >= 1; }, "B started walking");
  await cut.els.btnChildRunStop.click();     // STOP B while the burst is in flight
  await cutP;
  var cutFwd = txOfType(cut, 1, "B")[0];
  var cutStop = txOfType(cut, 12, "B")[0];
  check("child STOP B ends the in-flight burst promptly with 0x0C and B is clean",
    cutStop && cutStop.t - cutFwd.t < 300 &&
    cut.K1Soleil.state.pos.B > 0 &&
    cut.K1Soleil.getLogText().indexOf("attrapé en pleine marche") === -1,
    "burst->stop=" + (cutStop && cutStop.t - cutFwd.t) + "ms" +
    " pos=" + JSON.stringify(cut.K1Soleil.state.pos) +
    " log=" + cut.K1Soleil.getLogText().slice(-500));

  // Caught while still running: the last step ends with 0x0C BEFORE A points.
  var caught = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await caught.els.btnConnectBoth.click();
  caught.K1Soleil.data.timing.walkBurstMs = 1200;  // burst definitely outlasts the blind window
  caught.els.modeSelect.value = "child_run";
  caught.els.roundsSelect.value = "1";
  caught.els.chkSpokenVerdicts.checked = false;
  var caughtP = caught.els.btnStartGame.click();
  await waitFor(function () { return !caught.els.btnChildRunStop.disabled; }, "caught RUN button enabled");
  await caught.els.btnChildRunStop.click();
  await caughtP;
  var bStops = txOfType(caught, 12, "B");
  var aPoints = txOfType(caught, 23, "A").filter(function (e) {
    return /^SpeAction\/soleil point /.test(e.text);
  });
  var lastBurstB = txOfType(caught, 1, "B").filter(function (e) {
    return aPoints.length && e.t < aPoints[0].t;
  }).slice(-1)[0];
  var lastStopB = bStops.filter(function (s) { return lastBurstB && s.t >= lastBurstB.t && s.t < aPoints[0].t; })[0];
  check("child_run caught: B finishes its step (0x0C) before A points, progress reset",
    caught.K1Soleil.state.pos.B === 0 && lastStopB && aPoints.length >= 1 &&
    lastStopB.t < aPoints[0].t && caught.K1Soleil.getLogText().indexOf("attrapé en pleine marche") !== -1,
    "pos=" + JSON.stringify(caught.K1Soleil.state.pos) +
    " lastBurst=" + (lastBurstB && lastBurstB.t) + " lastStop=" + (lastStopB && lastStopB.t) +
    " point=" + (aPoints[0] && aPoints[0].t) +
    " log=" + caught.K1Soleil.getLogText().slice(-700));
  soundInvariants(caught, "caught child_run keeps all sounds non-overlapping");

  // The child's RUN/STOP button mirrors their toggle: it must NOT flip back to
  // green automatically at T_soleil when STOP was never clicked, and B keeps
  // starting each round until STOP is actually pressed.
  var armed = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await armed.els.btnConnectBoth.click();
  armed.K1Soleil.data.timing.walkBurstMs = 1200;   // caught every round
  armed.els.modeSelect.value = "child_run";
  armed.K1Soleil.data.timing.extraPauseMinS = 0.05;
  armed.K1Soleil.data.timing.extraPauseMaxS = 0.10;
  armed.els.roundsSelect.value = "3";
  armed.els.chkSpokenVerdicts.checked = false;
  var armedP = armed.els.btnStartGame.click();
  await waitFor(function () { return !armed.els.btnChildRunStop.disabled; }, "armed RUN button enabled");
  await armed.els.btnChildRunStop.click();         // arm RUN once, never click STOP
  var redAfterPoint = false;
  var scan = setInterval(function () {
    if (txOfType(armed, 23, "A").some(function (e) { return /^SpeAction\/soleil point /.test(e.text); }) &&
        armed.els.btnChildRunStop.textContent.indexOf("STOP B") !== -1 &&
        armed.els.btnChildRunStop.className.indexOf("danger") !== -1) {
      redAfterPoint = true;
    }
  }, 15);
  await armedP;
  clearInterval(scan);
  check("child_run RUN button stays red across rounds without a STOP click",
    armed.K1Soleil.state.round === 3 && redAfterPoint &&
    armed.els.btnChildRunStop.textContent.indexOf("STOP B") !== -1 &&
    armed.els.btnChildRunStop.className.indexOf("danger") !== -1 &&
    armed.K1Soleil.state.childRunWanted === true &&
    txOfType(armed, 1, "B").length >= 3,
    "round=" + armed.K1Soleil.state.round +
    " fwdB=" + txOfType(armed, 1, "B").length +
    " btn=" + armed.els.btnChildRunStop.textContent +
    " wanted=" + armed.K1Soleil.state.childRunWanted +
    " log=" + armed.K1Soleil.getLogText().slice(-600));
  await armed.els.btnChildRunStop.click();         // explicit STOP B
  check("child STOP B flips the button back to green COURIR (B)",
    armed.K1Soleil.state.childRunWanted === false &&
    armed.els.btnChildRunStop.textContent.indexOf("COURIR") !== -1 &&
    armed.els.btnChildRunStop.className.indexOf("ok") !== -1,
    "btn=" + armed.els.btnChildRunStop.textContent +
    " wanted=" + armed.K1Soleil.state.childRunWanted);
  soundInvariants(armed, "armed child_run keeps all sounds non-overlapping");

  // If B never moves, 0 % must NOT be reported as a win: only 100 % wins.
  var idle = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await idle.els.btnConnectBoth.click();
  idle.els.modeSelect.value = "child_run";
  idle.els.roundsSelect.value = "2";
  idle.els.chkSpokenVerdicts.checked = false;
  await idle.els.btnStartGame.click();
  var winIds = ["2020", "2021", "2108", "2109"];
  check("child_run with B never moving is a draw at 0 % (no win, no celebration)",
    idle.K1Soleil.state.pos.B === 0 &&
    idle.K1Soleil.state.lastResult && idle.K1Soleil.state.lastResult.winner === "draw" &&
    txOfType(idle, 1, "B").length === 0 &&
    idle.els.caption.textContent.indexOf("Match nul") !== -1 &&
    !txOfType(idle, 23).some(function (e) { return /Celebrate/.test(e.text); }) &&
    effectClusters(idle.log).length === 0 &&
    !winIds.some(function (id) {
      return txOfType(idle, 25).some(function (e) { return e.text === "02/" + id; }) ||
             idle.log.phonePlayLog.some(function (p) { return p.id === id; });
    }),
    "lastResult=" + JSON.stringify(idle.K1Soleil.state.lastResult) +
    " caption=" + idle.els.caption.textContent +
    " tx23=" + JSON.stringify(txOfType(idle, 23).map(function (e) { return e.text; })) +
    " tx25=" + JSON.stringify(txOfType(idle, 25).map(function (e) { return e.text; })) +
    " phone=" + JSON.stringify(idle.log.phonePlayLog.map(function (p) { return p.id; })));
  soundInvariants(idle, "idle child_run keeps all sounds non-overlapping");

  // Hardware-realistic timing: with a 2.0s burst and real chant/pause lengths,
  // B must be able to win an autonomous race (regression for "B always loses").
  var real = makePage({
    deviceSpecs: [
      { id: "A", name: "K1-ALPHA", clockMs: 80 },
      { id: "B", name: "K1-BETA", clockMs: 80 }
    ], chooser: ["A", "B"]
  });
  await real.els.btnConnectBoth.click();
  real.K1Soleil._test.setRng(mulberry32(7));
  real.K1Soleil.data.timing.extraPauseMinS = 0.35;
  real.K1Soleil.data.timing.extraPauseMaxS = 2.4;
  real.K1Soleil.data.timing.walkBurstMs = 2000;
  real.K1Soleil.data.timing.walkSettleMs = 1200;
  Object.keys(real.K1Soleil.data.clips).forEach(function (id) {
    if ((real.K1Soleil.data.pools.chants || []).map(String).indexOf(String(id)) !== -1) {
      real.K1Soleil.data.clips[id].seconds = STATIC_DATA.clips[id].seconds;
    }
  });
  real.els.modeSelect.value = "auto_run";
  real.els.roundsSelect.value = "8";
  real.els.runTimeSelect.value = "120";
  real.els.chkSpokenVerdicts.checked = false;
  await real.els.btnStartGame.click();
  check("auto_run with hardware timings: B can win the race",
    real.K1Soleil.state.lastResult && real.K1Soleil.state.lastResult.winner === "B" &&
    real.K1Soleil.state.pos.B >= 1,
    "lastResult=" + JSON.stringify(real.K1Soleil.state.lastResult) +
    " pos=" + JSON.stringify(real.K1Soleil.state.pos) +
    " log=" + real.K1Soleil.getLogText().slice(-800));
  soundInvariants(real, "hardware-timed auto_run keeps all sounds non-overlapping");

  // Emergency STOP during a forward burst: 0x0C right away, no other frame, blocks until ready.
  var emerg = makePage({ deviceSpecs: [{ id: "A", name: "K1-ALPHA" }], chooser: ["A"] });
  await emerg.els.btnConnectSoleil.click();
  emerg.K1Soleil.data.timing.walkBurstMs = 600;
  var burstP = emerg.K1Soleil.runForwardBurst(emerg.K1Soleil.linkA).catch(function () { return "aborted"; });
  await sleep(50);
  await emerg.els.btnStop.click();
  var stopFrame = txOfType(emerg, 12, "A").slice(-1)[0];
  var burstRes = await burstP;
  var afterStop = allTx(emerg).filter(function (e) { return e.t > stopFrame.t; });
  check("red STOP during walk sends 0x0C and blocks all further frames until ready()",
    stopFrame && burstRes === "aborted" && afterStop.length === 0 && emerg.K1Soleil.state.blocked,
    "afterStop=" + afterStop.length + " blocked=" + emerg.K1Soleil.state.blocked);
  await emerg.els.btnReady.click();
  check("ready() re-arms after emergency stop during walk", emerg.K1Soleil.state.blocked === false);

  // Failed 0x01 write: needsReconnect, no compensating 0x0C frame.
  var fail = makePage({
    deviceSpecs: [{ id: "A", name: "K1-ALPHA", failAllWritesType: 1 }], chooser: ["A"]
  });
  await fail.els.btnConnectSoleil.click();
  var threw = false;
  try { await fail.K1Soleil.runForwardBurst(fail.K1Soleil.linkA); } catch (e) { threw = true; }
  check("failed 0x01 write => needsReconnect and no 0x0C sent",
    threw && fail.K1Soleil.linkA.needsReconnect && txOfType(fail, 12).length === 0,
    "threw=" + threw + " needsReconnect=" + fail.K1Soleil.linkA.needsReconnect +
    " tx=" + JSON.stringify(allTx(fail).map(function (e) { return e.type; })));
}

(async function main() {
  console.log("checking " + HTML_PATH);
  await testCodecAndAllowlist();
  await testRadioAndSafety();
  testPlanner();
  await testSecretPauseAndMover();
  await testSyncAudio();
  await testModeIsolation();
  await testVerdictsAndFinale();
  await testStopSoftStopAndDisconnect();
  await testModesAndFallbacks();
  await testLocomotionAndRunModes();
  console.log("\n" + checks + " checks, " + (failures ? failures + " FAILURE(S)" : "ALL PASS"));
  process.exit(failures ? 1 : 0);
})().catch(function (err) {
  console.error("HARNESS ERROR:", err && err.stack || err);
  process.exit(1);
});
