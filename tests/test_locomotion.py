"""Locomotion helpers and the read-only 0xF1/0xE2 probe (no hardware)."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, Report  # noqa: E402

from k1lib import protocol  # noqa: E402
from k1lib.bus import BleBus, SimBus  # noqa: E402
from k1lib.core import (  # noqa: E402
    LOCOMOTION_SETTLE_MS, MOVE_SETTLE_MS, STEP_MS, IntentError, RobotCore,
    STEP_INTENTS,
)
from k1lib.robot import K1  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
from imu_probe import SAFE_OPCODES, SimProbeBus, probe_bus, safe_frame  # noqa: E402
from imu_active_probe import (  # noqa: E402
    ACTIVE_ACTIONS, MODES, CaptureProbeBus, action_frame, mode_frames, probe_active,
)


async def connected_sim():
    core = RobotCore(SimBus())
    core.time_scale = 0.002
    await core.start()
    return core


def main() -> int:
    r = Report("locomotion helpers + read-only probe")

    r.section("allowlist")
    check = r.check
    check("f1 query frame", safe_frame("f1").hex(" ").upper() == "FF FF 02 F1 F3")
    check("e2 root frame", safe_frame("e2").hex(" ").upper() == "FF FF 02 E2 E4")
    check("e3 with path is valid",
          protocol.parse(safe_frame("e3", "ProAction/Left Kick")).valid)
    check("only read-only opcodes allowed", set(SAFE_OPCODES) ==
          {"f1", "e2", "e3", "0f", "0b", "f6", "f7", "f8"})
    for bad in ("01", "17", "e9", "0c", "19"):
        try:
            safe_frame(bad)
            check(f"refuses 0x{bad}", False)
        except ValueError:
            check(f"refuses 0x{bad}", True)
    for bad in ("ProAction/\x00", "x" * 65, "nonascii\u00e9"):
        try:
            safe_frame("e2", bad)
            check(f"refuses path {bad[:12]!r}", False)
        except ValueError:
            check(f"refuses path {bad[:12]!r}", True)

    r.section("simulated probe capture")
    res = asyncio.run(probe_bus(SimProbeBus(), "sim",
                                ["f1", "e2", "e3", "0f", "f6"], 0.02))
    sent = [s["opcode"] for s in res["sent"]]
    check("sent exactly the requested queries", sent == ["f1", "e2", "e3", "0f", "f6"])
    types = [p["type"] for p in res["received"]]
    check("captured synthetic 0xF0 50-byte telemetry",
          "f0" in types and len(next(p for p in res["received"] if p["type"] == "f0")["data_hex"].split()) == 50)
    check("captured synthetic 0xE2 listing", "e2" in types)
    check("unverified 0xE3 was silent", "e3" not in types)
    check("declared info queries still answered", "0f" in types and "f6" in types)
    check("every captured frame has a valid checksum", all(p["valid"] for p in res["received"]))

    r.section("batched BLE notifications (observed on hardware)")
    # Real 0xE2 dirList reply: 17 frames in a single 212-byte notification.
    batch = bytes.fromhex(
        "ffff1be253797374656d20566f6c756d6520496e666f726d6174696f6ec0ffff"
        "0ae24170705379734d53ecffff0be250726f416374696f6e7cffff06e2534852"
        "3005ffff0be2537065416374696f6e73ffff07e25379734346b1ffff07e25379"
        "734d53c8ffff07e25379734f53caffff0be25761726e5379734d5364ffff1ae2"
        "5761726e696e6720696e737472756374696f6e732e747874b5ffff04e2303046"
        "ffff04e2303147ffff04e2303248ffff04e2313148ffff08e2416374696f6e48"
        "ffff0ae241707050726f4d53deffff04fa4f4b98"
    )
    check("split_frames finds all 17 frames", len(protocol.split_frames(batch)) == 17,
          str(len(protocol.split_frames(batch))))
    check("every split frame has a valid checksum",
          all(protocol.parse(f).valid for f in protocol.split_frames(batch)))
    check("parse validates the first frame despite trailing frames",
          protocol.parse(batch).valid)
    check("parse finds the correct checksum byte",
          protocol.parse(batch).checksum == 0xC0)
    got = []
    bus = BleBus()
    bus.on_packet = lambda pkt: got.append(pkt)
    bus._notify(None, batch)
    check("BleBus._notify dispatches every frame in the batch",
          len(got) == 17 and got[-1].type == "fa",
          f"{len(got)} frames, last={got[-1].type if got else None}")
    check("BleBus._notify reports no bad checksums", all(p.valid for p in got))
    # Split that same stream across notifications, with cut points mid-frame.
    got2 = []
    bus2 = BleBus()
    bus2.on_packet = lambda pkt: got2.append(pkt)
    bus2._notify(None, batch[:17])
    bus2._notify(None, batch[17:60])
    bus2._notify(None, batch[60:])
    check("reassembly across notifications recovers every valid frame",
          [p.raw for p in got2] == [p.raw for p in got],
          f"{len(got2)} of {len(got)} frames")
    got3 = []
    bus3 = BleBus()
    bus3.on_packet = lambda pkt: got3.append(pkt)
    bus3._notify(None, b"\x12\x34" + batch[:30])  # garbage before a valid frame
    check("leading garbage before FF FF is skipped",
          len(got3) == 1 and got3[0].valid and got3[0].raw == batch[:30])

    r.section("step / degree locomotion")
    core = asyncio.run(connected_sim())

    async def steps():
        out = await core.i_moveSteps("forward", 2)
        frames = [bytes.fromhex(f).hex(" ").upper() for f in core.bus.hexlog()]
        return out, frames

    out, frames = asyncio.run(steps())
    check("2 strides: duration = stance + 2*STEP_MS",
          out["ms"] == MOVE_SETTLE_MS + 2 * STEP_MS, str(out))
    check("2 strides: settle reported", out["settle_ms"] == LOCOMOTION_SETTLE_MS)
    check("2 strides: forward + stop on wire",
          frames == ["FF FF 02 01 03", "FF FF 02 0C 0E"], str(frames))
    check("2 strides: posture marked stale", core._stale is True)

    async def turns():
        core.bus.session.clear()
        left = await core.i_moveDegrees("left", 90)
        left_frames = [bytes.fromhex(f).hex(" ").upper() for f in core.bus.hexlog()]
        core.bus.session.clear()
        right = await core.i_moveDegrees("right", 90)
        right_frames = [bytes.fromhex(f).hex(" ").upper() for f in core.bus.hexlog()]
        return left, left_frames, right, right_frames

    left, lf, right, rf = asyncio.run(turns())
    check("left 90deg uses turn left (0x08)", lf[0] == "FF FF 02 08 0A", str(lf))
    check("right 90deg uses turn right (0x02)", rf[0] == "FF FF 02 02 04", str(rf))
    check("turn right motion takes 2x turn left motion",
          (right["ms"] - MOVE_SETTLE_MS) == 2 * (left["ms"] - MOVE_SETTLE_MS),
          f"left={left['ms']} right={right['ms']}")

    async def bad_inputs():
        results = []
        for method, kwargs in (
            ("moveSteps", {"direction": "turn left", "steps": 2}),
            ("moveSteps", {"direction": "forward", "steps": 0}),
            ("moveSteps", {"direction": "forward", "steps": 11}),
            ("moveSteps", {"direction": "forward", "steps": "two"}),
            ("moveDegrees", {"direction": "forward", "degrees": 90}),
            ("moveDegrees", {"direction": "left", "degrees": 10}),
            ("moveDegrees", {"direction": "left", "degrees": 200}),
        ):
            try:
                await core.execute(method, kwargs)
                results.append((method, kwargs, False))
            except IntentError:
                results.append((method, kwargs, True))
        return results

    bad = asyncio.run(bad_inputs())
    check("invalid locomotion inputs all rejected", all(ok for _, _, ok in bad),
          str([(m, k) for m, k, ok in bad if not ok]))

    r.section("intents, handlers and routine integration")
    check("moveSteps and moveDegrees registered as intents",
          "moveSteps" in RobotCore.HANDLERS and "moveDegrees" in RobotCore.HANDLERS)
    check("steps / degrees in STEP_INTENTS and STEP_KEYS",
          "steps" in STEP_INTENTS and "degrees" in STEP_INTENTS
          and "steps" in RobotCore.STEP_KEYS and "degrees" in RobotCore.STEP_KEYS)

    async def routine():
        c = await connected_sim()
        res = await c.i_routine([
            {"steps": "forward", "count": 1},
            {"degrees": "left", "angle": 45},
        ], gap=0.0)
        return res, [bytes.fromhex(f).hex(" ").upper() for f in c.bus.hexlog()]

    res, frames = asyncio.run(routine())
    check("routine runs both new step types", len(res["results"]) == 2,
          str(res)[:120])
    check("routine emitted forward, left turn and two stops",
          frames == ["FF FF 02 01 03", "FF FF 02 0C 0E",
                     "FF FF 02 08 0A", "FF FF 02 0C 0E"], str(frames))

    async def facade():
        k1 = K1(SimBus())
        k1.core.time_scale = 0.002
        await k1.connect()
        s = await k1.move_steps("right", 1)
        d = await k1.move_degrees("right", 45)
        await k1.close()
        return s, d

    s, d = asyncio.run(facade())
    check("facade move_steps / move_degrees work",
          s["steps"] == 1 and d["degrees"] == 45)

    r.section("active-state IMU hypothesis probe")
    check("f1 query frame unchanged",
          safe_frame("f1").hex(" ").upper() == "FF FF 02 F1 F3")
    check("action frame targets allowlisted factory script",
          action_frame("shake head") ==
          protocol.packet("17", "SpeAction/shake head") and
          set(ACTIVE_ACTIONS) == {"shake head", "say hello"})
    for bad in ("ProAction/Left Kick", "SpeAction/stand", "", "do a flip"):
        try:
            action_frame(bad)
            check(f"refuses action {bad!r}", False)
        except ValueError:
            check(f"refuses action {bad!r}", True)

    check("three allowlisted active modes", set(MODES) == {"action", "walk", "program"})
    check("walk mode frames and duration",
          mode_frames("walk", "shake head")[1:4] ==
          (b"\xff\xff\x02\x01\x03", b"\xff\xff\x02\x0c\x0e", 2.4))
    check("program mode frames and duration",
          mode_frames("program", "shake head")[1:4] ==
          (b"\xff\xff\x02\xe6\xe8", b"\xff\xff\x02\xe7\xe9", 3.0))
    try:
        mode_frames("fly", "shake head")
        check("refuses unknown mode", False)
    except ValueError:
        check("refuses unknown mode", True)

    res = asyncio.run(probe_active(CaptureProbeBus(), "sim", "action", "shake head",
                                   (0.1, 0.2), 0.02, 0.02))
    check("one action frame sent",
          [s["kind"] for s in res["sent"]].count("start") == 1)
    check("f1 sent before, during and after the action",
          [res["summary"][p]["sent"] for p in ("idle", "active", "post")] ==
          [3, 2, 1])
    check("f0 telemetry captured in all three phases",
          all(res["summary"][p]["f0_count"] > 0 for p in ("idle", "active", "post")))
    check("idle queries precede the action",
          max(s["t"] for s in res["sent"] if s["phase"] == "idle") <
          min(s["t"] for s in res["sent"] if s["phase"] == "active") <
          min(s["t"] for s in res["sent"] if s["phase"] == "post"))

    class RawNotifyBus(CaptureProbeBus):
        """Mimics BleBus: inbound frames arrive through _notify, not _emit."""

        def _emit(self, frame: bytes):
            self._notify(None, frame)

        def _notify(self, _sender, data: bytearray):
            from k1lib.bus import Bus
            Bus._emit(self, bytes(data))

    raw_res = asyncio.run(probe_active(RawNotifyBus(), "sim", "action", "shake head",
                                       (0.1,), 0.02, 0.02))
    check("raw notification capture path works",
          len(raw_res["raw_notifications"]) == len(raw_res["received"]) and
          all(entry["phase"] in ("idle", "active", "post")
              for entry in raw_res["raw_notifications"]))

    return r.finish()


if __name__ == "__main__":
    raise SystemExit(main())
