#!/usr/bin/env node
/* Run the real player.js against fake K1s, with no browser and no robot.
 *
 *     node tools/phone/check_player.js
 *
 * This is the offline proof of the parts that are awkward to watch on hardware:
 * the progress rules (a 100 without a start packet is ignored), the write
 * fallback (no-response → with-response for a 24-byte action frame), the
 * rehearsal path (no writes at all), Stop / ready, and the two-robot duet:
 * two independent BLE links, distinct devices for A and B, barrier beats, and
 * no cross-talk between their progress streams. A tiny DOM stands in for the
 * real page; every BLE packet still goes through frames.js.
 */
"use strict";

var fs = require("fs");
var path = require("path");
var vm = require("vm");
var F = require("./frames.js");

var here = __dirname;
var failures = 0;
var checks = 0;

function check(label, ok, extra) {
  checks += 1;
  if (!ok) failures += 1;
  console.log((ok ? "PASS" : "FAIL") + "  " + label + (extra && !ok ? "  " + extra : ""));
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
    }, 20);
  });
}

// ------------------------------------------------------------------- fake DOM
function El(tag) {
  this.tagName = tag || "div";
  this.children = [];
  this._text = "";
  this.className = "";
  this.id = "";
  this.hidden = false;
  this.disabled = false;
  this.checked = false;
  this.value = "";
  this.style = {};
  this.scrollTop = 0;
  this.scrollHeight = 0;
  this.handlers = {};
  this.classList = { toggle: function () {} };
  this.parentNode = { classList: { toggle: function () {} } };
}
Object.defineProperty(El.prototype, "textContent", {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(""); },
  set: function (v) { this._text = String(v); this.children = []; }
});
Object.defineProperty(El.prototype, "innerText", {
  get: function () { return this.textContent; }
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
El.prototype.addEventListener = function (type, fn) { this.handlers[type] = fn; };
El.prototype.querySelectorAll = function () { return []; };

var els = {};
var ids = [
  "statusText", "statusDot", "connectHint", "btnConnect", "btnDisconnect",
  "btnConnectDuet", "btnDisconnectDuet", "btnPlayDuet", "duetInfo", "duetHint",
  "chkAll", "chkRehearse", "chkWithResponse", "stories", "stage", "stageTitle", "stageState",
  "caption", "captionSub", "barFill", "timeNow", "timeTotal", "btnStop",
  "btnReady", "log", "diag", "envWarn", "btnCopyLog", "btnClearLog",
  "moveCount", "moveSearch", "moveGrid", "moveAll", "moveCard",
  "moveProAction", "moveAction", "walkMs"
];
ids.forEach(function (id) {
  var el = new El("div");
  el.id = id;
  els[id] = el;
});

var document = {
  readyState: "complete",
  getElementById: function (id) { return els[id] || null; },
  querySelectorAll: function () { return []; },
  createElement: function (tag) { return new El(tag); },
  createTextNode: function (text) {
    var node = { textContent: String(text) };
    return node;
  },
  addEventListener: function () {}
};

// --------------------------------------------------------------- fake radio
var sent = [];
var progressByDevice = {};
var failNoResponse = false;

function notifyOf(char) { return char._notify; }

function emitProgress(pct, notify) {
  var receiver = notify;
  if (!receiver) throw new Error("the player never subscribed to notifications");
  var frame = F.encode("action", [pct]);
  receiver({ target: { value: new DataView(frame.buffer, frame.byteOffset, frame.byteLength) } });
}

function makeChar(name) {
  var notify = null;
  progressByDevice[name] = 0;
  return {
    properties: { write: true, writeWithoutResponse: true, notify: true },
    writeValueWithoutResponse: function (frame) {
      if (failNoResponse) {
        var err = new Error("This stack will not write without a response");
        err.name = "NotSupportedError";
        return Promise.reject(err);
      }
      sent.push(F.hex(frame));
      onActionWrite(frame, notify, name);
      return Promise.resolve();
    },
    writeValueWithResponse: function (frame) {
      sent.push(F.hex(frame));
      onActionWrite(frame, notify, name);
      return Promise.resolve();
    },
    startNotifications: function () { return Promise.resolve(); },
    addEventListener: function (type, fn) {
      if (type === "characteristicvaluechanged") {
        notify = fn;
        this._notify = fn;
      }
    }
  };
}

function onActionWrite(frame, notify, name) {
  var pkt = F.parse(new Uint8Array(frame));
  // Outgoing action frames carry a text path; the progress notifications we
  // inject carry one byte. Ignore the former's length and answer the latter.
  if (!pkt || pkt.type !== F.CODES.action || pkt.data.length === 1) return;
  progressByDevice[name] = (progressByDevice[name] || 0) + 1;
  // The first stunt in the test story deliberately opens with an unprovoked
  // 100 (the late-packet bug), then streams a real 15 → 60 → 100.
  setTimeout(function () { emitProgress(100, notify); }, 10);
  setTimeout(function () { emitProgress(15, notify); }, 45);
  setTimeout(function () { emitProgress(60, notify); }, 85);
  setTimeout(function () { emitProgress(100, notify); }, 180);
}

function makeDevice(name, id) {
  var char = makeChar(name);
  return {
    name: name,
    id: id,
    char: char,
    addEventListener: function () {},
    gatt: {
      connected: true,
      connect: function () {
        return Promise.resolve({
          getPrimaryService: function () {
            return Promise.resolve({
              getCharacteristic: function () { return Promise.resolve(char); }
            });
          }
        });
      },
      disconnect: function () { this.connected = false; }
    }
  };
}

var deviceA = makeDevice("K1-ALPHA", "fake-k1-a");
var deviceB = makeDevice("K1-BETA", "fake-k1-b");
var chooserQueue = [deviceA, deviceB, deviceA, deviceB];

var navigator = {
  bluetooth: {
    requestDevice: function () {
      var d = chooserQueue.shift() || deviceA;
      return Promise.resolve(d);
    }
  },
  userAgent: "k1-phone-test"
};

// ------------------------------------------------------------------ the data
var DATA = {
  gap: 0.35,
  settle: 6.0,
  service: "0000ffe0-0000-1000-8000-00805f9b34fb",
  characteristic: "0000ffe1-0000-1000-8000-00805f9b34fb",
  actions: { "Say Hello": "ProAction/Say Hello" },
  moves: [
    {
      name: "Say Hello", path: "ProAction/Say Hello", group: "ProAction",
      seconds: 15.0, grace: 30.0, source: "measured", verified: "yes", note: ""
    },
    {
      name: "sit", path: "SpeAction/sit", group: "Card",
      seconds: 7.625, grace: 22.6, source: "measured", verified: "yes",
      note: "leaves it seated; the pose is transient"
    }
  ],
  stories: [
    {
      id: "test", title: "Test", language: "EN", blurb: "",
      steps: [{ speak: "02/1" }, { wait: 0.02 }, { action: "Say Hello", grace: 15.5 }],
      notes: ["hello", null, "Say Hello"],
      expected: 1.0, preview_seconds: 0.6, stunt_count: 1, clip_count: 1,
      clip_range: "1-1", voice: "test"
    },
    {
      id: "fallback", title: "Fallback", language: "EN", blurb: "",
      steps: [{ speak: "02/9" }, { wait: 0.02 }],
      notes: ["fallback", null],
      expected: 0.4, preview_seconds: 0.02, stunt_count: 0, clip_count: 1,
      clip_range: "9-9", voice: "test"
    },
    {
      id: "rehearse", title: "Rehearse", language: "EN", blurb: "",
      steps: [{ action: "Say Hello", grace: 15.6 }],
      notes: ["Say Hello"],
      expected: 0.95, preview_seconds: 0.6, stunt_count: 1, clip_count: 0,
      clip_range: "-", voice: "test"
    },
    {
      id: "hold", title: "Hold", language: "EN", blurb: "",
      steps: [{ speak: "02/2" }, { wait: 5 }],
      notes: ["hold", null],
      expected: 6, preview_seconds: 5, stunt_count: 0, clip_count: 1,
      clip_range: "2-2", voice: "test"
    }
  ],
  duet: {
    id: "duet_weihnachten",
    title: "Weihnachtsduet: Lena & Nikolaus",
    language: "DE",
    blurb: "",
    roles: { A: { name: "Lena" }, B: { name: "Nikolaus" } },
    captions: { "1801": "Lena — Hallo!", "1802": "Nikolaus — Frohe Weihnachten!" },
    expected: 2.0,
    clip_range: "1801–1814",
    beat_count: 2,
    beats: [
      {
        A: [{ speak: "02/1801" }, { wait: 0.02 }],
        B: [{ action: "Say Hello", grace: 15.5 }]
      },
      {
        A: [{ actionPath: "SpeAction/duet silent Wave Hands", grace: 15.5 }],
        B: [{ speak: "02/1802" }, { wait: 0.02 }]
      }
    ]
  }
};

// ------------------------------------------------------------------ sandbox
var sandbox = {
  console: console,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  setInterval: setInterval,
  clearInterval: clearInterval,
  performance: performance,
  TextEncoder: TextEncoder,
  TextDecoder: TextDecoder,
  document: document,
  location: { origin: "http://localhost:8000" },
  isSecureContext: true,
  navigator: navigator
};
sandbox.window = sandbox;
sandbox.self = sandbox;
sandbox.K1_DATA = DATA;
vm.createContext(sandbox);

vm.runInContext(fs.readFileSync(path.join(here, "frames.js"), "utf8"), sandbox, { filename: "frames.js" });
vm.runInContext(fs.readFileSync(path.join(here, "player.js"), "utf8"), sandbox, { filename: "player.js" });

var player = sandbox.K1Player;
var audioHex = F.hex(F.encode("audio", "02/1"));
var actionHex = F.hex(F.encode("action", "ProAction/Say Hello"));
var autoStandHex = F.hex(F.encode("autoStand", true));
var stopHex = F.hex(F.encode("stop", null));

function logText() { return els.log.textContent; }

async function main() {
  check("player loaded", !!player, "window.K1Player missing");
  check("story cards were built", els.stories.children.length === DATA.stories.length,
        els.stories.children.length + " cards");

  console.log("\n-- connect --");
  player.connect();
  await waitFor(function () { return player.state.connected; }, "connect");
  check("notifications subscribed", !!notifyOf(deviceA.char));
  check("autoStand is enabled on connect, like K1.connect()",
        autoStandHex === "ffff03110115" && sent.indexOf(autoStandHex) !== -1,
        "sent " + sent.join(","));
  check("status says connected", els.statusText.textContent === "Connected",
        JSON.stringify(els.statusText.textContent));

  console.log("\n-- a stunt waits for real progress --");
  player.play("test");
  await waitFor(function () { return !player.state.running; }, "story finish");
  check("audio frame sent", sent.indexOf(audioHex) !== -1);
  check("24-byte action frame sent", sent.indexOf(actionHex) !== -1,
        "sent " + sent.join(","));
  check("an unprovoked 100 is ignored",
        logText().indexOf("ignored an unprovoked 100%") !== -1);
  check("the real stream completes the stunt",
        logText().indexOf("Say Hello 100% after") !== -1);
  check("the story reports finished", logText().indexOf("story finished") !== -1);
  check("nothing is blocked after a clean run", player.state.blocked === false);

  console.log("\n-- long writes fall back to with-response --");
  failNoResponse = true;
  var before = sent.length;
  player.play("fallback");
  await waitFor(function () { return !player.state.running; }, "fallback finish");
  check("the fallback frame was written", sent.length > before);
  check("the fallback is reported",
        logText().indexOf("with response; no-response failed") !== -1);
  failNoResponse = false;

  console.log("\n-- forced with-response --");
  els.chkWithResponse.checked = true;
  var forcedBefore = sent.length;
  player.play("fallback");
  await waitFor(function () { return !player.state.running; }, "forced finish");
  check("the forced frame was written", sent.length > forcedBefore);
  check("forced mode is reported", logText().indexOf("with response; forced") !== -1);
  els.chkWithResponse.checked = false;

  console.log("\n-- rehearsal sends nothing --");
  els.chkRehearse.checked = true;
  var quiet = sent.length;
  player.play("rehearse");
  await waitFor(function () { return !player.state.running; }, "rehearsal finish");
  check("no frame was sent", sent.length === quiet, (sent.length - quiet) + " sent");
  check("rehearsal is named in the log", logText().indexOf("(rehearsal)") !== -1);

  console.log("\n-- stop and ready --");
  els.chkRehearse.checked = false;
  player.play("hold");
  await waitFor(function () { return player.state.running; }, "hold starts");
  await new Promise(function (r) { setTimeout(r, 250); });
  player.stop();
  await waitFor(function () { return !player.state.running; }, "stop settles");
  check("the stop frame was sent", sent.indexOf(stopHex) !== -1);
  check("story stopped", logText().indexOf("story stopped") !== -1);
  check("play is blocked until the robot is acknowledged", player.state.blocked === true);
  player.ready();
  check("ready clears the block", player.state.blocked === false);

  console.log("\n-- the moves menu plays one action --");
  player.state.lastActionEnd = null;
  var moveBefore = sent.length;
  player.playMove(player.data.moves[0]);
  await waitFor(function () { return !player.state.running; }, "move finish");
  check("menu move sent an action frame", sent.length > moveBefore);
  check("menu move waited for progress",
        logText().indexOf("Say Hello 100% after") !== -1);
  check("menu move reports finished", logText().indexOf("move finished") !== -1);

  console.log("\n-- duet connects two distinct devices --");
  player.disconnect();
  chooserQueue = [deviceA, deviceB, deviceA, deviceB];
  player.connectDuet();
  await waitFor(function () { return player.state.duet.connected; }, "duet connect");
  check("both links are connected",
        player.state.duet.A.connected && player.state.duet.B.connected);
  check("A and B bound to different devices",
        player.state.duet.A.device !== player.state.duet.B.device &&
        player.state.duet.A.device.name === "K1-ALPHA" &&
        player.state.duet.B.device.name === "K1-BETA");
  check("both links notified and enabled autoStand",
        !!notifyOf(deviceA.char) && !!notifyOf(deviceB.char) &&
        sent.indexOf(autoStandHex) !== -1);
  check("duet link info shows both names",
        els.duetInfo.textContent.indexOf("K1-ALPHA") !== -1 &&
        els.duetInfo.textContent.indexOf("K1-BETA") !== -1,
        els.duetInfo.textContent);
  check("status reports two robots", els.statusText.textContent === "Duet linked (2)",
        els.statusText.textContent);

  console.log("\n-- duet runs both halves in parallel --");
  var preDuet = sent.length;
  var progressA = progressByDevice["K1-ALPHA"];
  var progressB = progressByDevice["K1-BETA"];
  player.playDuet();
  await waitFor(function () { return !player.state.running; }, "duet finish");
  var duetSent = sent.slice(preDuet);
  check("A received its own speech clip",
        duetSent.indexOf(F.hex(F.encode("audio", "02/1801"))) !== -1,
        duetSent.join(","));
  check("B received its own speech clip",
        duetSent.indexOf(F.hex(F.encode("audio", "02/1802"))) !== -1,
        duetSent.join(","));
  check("B received the Say Hello action",
        duetSent.indexOf(actionHex) !== -1, duetSent.join(","));
  check("A received the silent Wave Hands clone",
        duetSent.indexOf(F.hex(F.encode("action", "SpeAction/duet silent Wave Hands"))) !== -1,
        duetSent.join(","));
  check("progress came from both links independently",
        progressByDevice["K1-ALPHA"] > progressA &&
        progressByDevice["K1-BETA"] > progressB,
        JSON.stringify(progressByDevice));
  check("role-tagged log lines were emitted",
        logText().indexOf("[A]") !== -1 && logText().indexOf("[B]") !== -1);
  check("role captions were shown",
        logText().indexOf("Lena — Hallo!") !== -1 &&
        logText().indexOf("Nikolaus — Frohe Weihnachten!") !== -1);
  check("the duet reports finished", logText().indexOf("duet finished") !== -1);
  check("no blocked state after a clean duet", player.state.blocked === false);

  console.log("\n-- duet stop sends stop to both --");
  var realDuet = DATA.duet;
  DATA.duet = {
    id: "duet_hold", title: "Hold", language: "DE", blurb: "",
    roles: realDuet.roles, captions: {}, expected: 8,
    clip_range: "-", beat_count: 1,
    beats: [{ A: [{ wait: 8 }], B: [{ wait: 8 }] }]
  };
  var stopBefore = sent.length;
  player.playDuet();
  await waitFor(function () { return player.state.running; }, "duet hold starts");
  await new Promise(function (r) { setTimeout(r, 250); });
  player.stop();
  await waitFor(function () { return !player.state.running; }, "duet stop settles");
  var stopFrames = sent.slice(stopBefore).filter(function (h) { return h === stopHex; });
  check("one stop frame per link", stopFrames.length === 2,
        stopFrames.length + " stop frames");
  check("duet stopped", logText().indexOf("duet stopped") !== -1);
  player.ready();
  DATA.duet = realDuet;

  console.log("\n-- duet rehearsal sends nothing --");
  els.chkRehearse.checked = true;
  var duetQuiet = sent.length;
  player.playDuet();
  await waitFor(function () { return !player.state.running; }, "duet rehearsal finish");
  check("duet rehearsal wrote no frames", sent.length === duetQuiet,
        (sent.length - duetQuiet) + " sent");
  check("duet rehearsal is named in the log",
        logText().indexOf("(rehearsal, no robots)") !== -1);
  els.chkRehearse.checked = false;

  console.log("\n-- duplicate device for A and B is refused --");
  player.disconnectDuet();
  chooserQueue = [deviceA, deviceA, deviceA, deviceB];
  player.connectDuet();
  await new Promise(function (r) { setTimeout(r, 120); });
  check("duet did not connect the same robot twice",
        player.state.duet.connected === false);
  check("duplicate is reported", logText().indexOf("two different robots") !== -1);

  console.log("\n-- disconnect both --");
  chooserQueue = [deviceA, deviceB, deviceA, deviceB];
  player.connectDuet();
  await waitFor(function () { return player.state.duet.connected; }, "duet reconnect");
  player.disconnectDuet();
  check("both links cleared",
        !player.state.duet.A.connected && !player.state.duet.B.connected &&
        !player.state.duet.connected && !deviceA.gatt.connected && !deviceB.gatt.connected);
  check("duet info cleared", els.duetInfo.textContent === "");

  console.log("\n" + (failures ? failures + " FAILURE(S)" : "ALL PASS") +
              "  (" + checks + " checks)");
  process.exit(failures ? 1 : 0);
}

main().catch(function (err) {
  console.error("HARNESS ERROR: " + (err && err.stack || err));
  console.error("running=" + (player && player.state.running) +
                " blocked=" + (player && player.state.blocked) +
                " connected=" + (player && player.state.connected) +
                " duet=" + (player && player.state.duet.connected));
  console.error("--- page log ---\n" + logText());
  process.exit(1);
});
