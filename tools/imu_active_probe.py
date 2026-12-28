"""Test whether 0xF1 emits the 0xF0 telemetry stream only during active modes.

    python tools/imu_active_probe.py --dry-run
    python tools/imu_active_probe.py --sim
    python tools/imu_active_probe.py --mode action --name-a X   # gentle factory action
    python tools/imu_active_probe.py --mode walk --name-a X     # ONE forward step
    python tools/imu_active_probe.py --mode program --name-a X  # 0xE6 programming mode

The earlier idle-only probes (tools/imu_probe.py) got silence from 0xF1 on both
units. This tests whether 0xF1 is gated on an action, a walking gait, or the
programming mode. Outbound frames are strictly allowlisted per mode:
  - 0xF1 (read-only query) plus one gentle vendor-authored factory action;
  - or 0xF1 plus one forward walk step (0x01) and its stop (0x0C);
  - or 0xF1 plus enter/exit programming mode (0xE6 / 0xE7).
No joint, audio, card-write or arbitrary gait frame is constructible here.

Active mode runs to completion (never interrupted); 0xF1 queries are interleaved
before, during and after it, and every inbound notification is captured raw and
parsed with timestamps. Keep the K One app closed, the floor clear, and stay
ready to catch for walk mode.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from k1lib import protocol  # noqa: E402
from k1lib.bus import BleBus, NotFound, scan_once  # noqa: E402
from k1lib.core import LOCOMOTION_SETTLE_MS, MOVE_SETTLE_MS, STEP_MS  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
from imu_probe import SimProbeBus, safe_frame  # noqa: E402

# Vendor-authored actions only, with observed/spec durations in seconds.
# 'shake head' is a silent card script measured at 4.47 s on hardware.
ACTIVE_ACTIONS: dict[str, tuple[str, float]] = {
    "shake head": ("SpeAction/shake head", 4.47),
    "say hello": ("ProAction/Say Hello", 6.4),
}
DEFAULT_OFFSETS = (0.15, 0.6, 1.2, 2.0, 3.0)
MODES = ("action", "walk", "program")


def action_frame(key: str) -> bytes:
    """Build the single allowlisted factory action frame."""
    if key not in ACTIVE_ACTIONS:
        raise ValueError(f"action {key!r} is not in the allowlist "
                         f"{sorted(ACTIVE_ACTIONS)}")
    return protocol.packet("17", ACTIVE_ACTIONS[key][0])


def mode_frames(mode: str, action_key: str) -> tuple[str, bytes, bytes | None, float, float]:
    """Return (label, start frame, optional end frame, active s, settle s)."""
    if mode == "action":
        path, duration = ACTIVE_ACTIONS[action_key]
        return path, action_frame(action_key), None, duration, 1.5
    if mode == "walk":
        # One forward stride, using the borrowed (unmeasured) step calibration.
        ms = MOVE_SETTLE_MS + STEP_MS
        return f"walk forward 1 step ({ms} ms)", protocol.packet("01"), \
            protocol.packet("0c"), ms / 1000, LOCOMOTION_SETTLE_MS / 1000
    if mode == "program":
        # Exact empty-payload frames from robosen_block's explorer. Never build
        # 0xE6 via protocol.packet: spec declares a 25-byte joint struct, and an
        # all-zero pose would command all 17 servos.
        return "program mode (0xE6 -> 0xE7)", b"\xff\xff\x02\xe6\xe8", \
            b"\xff\xff\x02\xe7\xe9", 3.0, 0.8
    raise ValueError(f"unknown mode {mode!r}; choose from {MODES}")


class CaptureProbeBus(SimProbeBus):
    """SimBus with synthetic 0xF0 telemetry, for testing the capture path."""

    name = "sim-active"


def _describe(pkt) -> dict:
    return {
        "type": pkt.type,
        "num_bytes": pkt.num_bytes,
        "valid": pkt.valid,
        "data_len": len(pkt.data),
        "data_hex": pkt.data.hex(" ").upper(),
        "raw": pkt.raw.hex(" ").upper(),
    }


async def probe_active(bus, label: str, mode: str, action_key: str,
                       offsets: tuple[float, ...], wait: float,
                       settle: float | None = None) -> dict:
    """Idle -> active mode + interleaved 0xF1 queries -> post-mode 0xF1."""
    mode_label, start, end, duration, default_settle = mode_frames(mode, action_key)
    settle = default_settle if settle is None else settle
    query = safe_frame("f1")
    raw_rx: list[dict] = []
    packets: list[dict] = []
    sent: list[dict] = []
    loop = asyncio.get_running_loop()
    t0 = loop.time()

    def now() -> float:
        return round(loop.time() - t0, 4)

    state = {"phase": "idle"}
    orig_notify = getattr(bus, "_notify", None)

    if orig_notify is not None:
        def notify(sender, data: bytearray):
            raw_rx.append({"t": now(), "phase": state["phase"],
                           "hex": bytes(data).hex(" ").upper()})
            return orig_notify(sender, data)
        bus._notify = notify

    def on_packet(pkt):
        packets.append({"t": now(), "phase": state["phase"], **_describe(pkt)})
    bus.on_packet = on_packet

    async def write(kind: str, data: bytes):
        sent.append({"t": now(), "phase": state["phase"], "kind": kind,
                     "frame": data.hex(" ").upper()})
        await bus.write(data)

    await bus.open()
    try:
        # Idle baseline: the same condition that previously returned silence.
        state["phase"] = "idle"
        for _ in range(3):
            await write("f1", query)
            await asyncio.sleep(wait)

        # One active mode; interleave read-only 0xF1 queries.
        state["phase"] = "active"
        await write("start", start)
        start_t = sent[-1]["t"]
        for offset in offsets:
            delay = (start_t + offset) - (loop.time() - t0)
            if delay > 0:
                await asyncio.sleep(delay)
            state["phase"] = "active"
            await write("f1", query)

        # Let the active mode finish completely before teardown / anything else.
        remain = (start_t + duration) - (loop.time() - t0)
        if remain > 0:
            await asyncio.sleep(remain)
        if end is not None:
            await write("end", end)
            await asyncio.sleep(settle)

        state["phase"] = "post"
        await write("f1", query)
        await asyncio.sleep(wait)
    finally:
        await bus.close()

    summary = {}
    for ph in ("idle", "active", "post"):
        types = Counter(p["type"] for p in packets if p["phase"] == ph)
        summary[ph] = {
            "sent": sum(1 for s in sent if s["phase"] == ph and s["kind"] == "f1"),
            "frames": sum(types.values()),
            "types": dict(sorted(types.items())),
            "f0_count": types.get("f0", 0),
        }
    return {
        "label": label,
        "mode": mode,
        "active": mode_label,
        "duration_s": duration,
        "sent": sent,
        "received": packets,
        "raw_notifications": raw_rx,
        "summary": summary,
    }


def print_report(reports: list[dict]):
    for res in reports:
        print(f"\n{res['label']}  {res['mode']}: {res['active']} ({res['duration_s']} s)")
        for ph in ("idle", "active", "post"):
            s = res["summary"][ph]
            print(f"  {ph:<7} 0xF1 sent={s['sent']}  inbound={s['frames']:>3}  "
                  f"0xF0={s['f0_count']:>3}  types={s['types'] or 'silence'}")
        for p in res["received"]:
            if p["type"] == "f0" or p["phase"] == "idle":
                print(f"    t={p['t']:>7.3f} [{p['phase']:<6}] 0x{p['type'].upper()} "
                      f"len={p['num_bytes']} valid={p['valid']} "
                      f"data={p['data_hex'][:120]}")
        print(f"  raw notifications: {len(res['raw_notifications'])}")


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name-a", default="K1", help="BLE name fragment")
    ap.add_argument("--one", action="store_true", help="probe only one robot")
    ap.add_argument("--sim", action="store_true", help="offline simulator test")
    ap.add_argument("--dry-run", action="store_true", help="print frames, send nothing")
    ap.add_argument("--mode", choices=MODES, default="action")
    ap.add_argument("--action", choices=sorted(ACTIVE_ACTIONS), default="shake head")
    ap.add_argument("--at", nargs="+", type=float, default=list(DEFAULT_OFFSETS),
                    help="0xF1 query offsets in seconds after the active mode starts")
    ap.add_argument("--wait", type=float, default=0.6,
                    help="seconds to listen after each idle/post query")
    ap.add_argument("--settle", type=float, default=None,
                    help="seconds after the end frame before the post query")
    ap.add_argument("--timeout", type=float, default=8.0, help="BLE scan seconds")
    ap.add_argument("--out", type=Path, help="write the raw capture JSON here")
    args = ap.parse_args()

    query = safe_frame("f1")
    mode_label, start, end, duration, _ = mode_frames(args.mode, args.action)
    if args.dry_run:
        print(f"idle/post 0xF1  {query.hex(' ').upper()}")
        print(f"start          {start.hex(' ').upper()}  {mode_label}")
        if end is not None:
            print(f"end            {end.hex(' ').upper()}")
        print(f"0xF1 at {args.at} s (active {duration} s)")
        return 0

    offsets = tuple(args.at)
    if args.sim:
        reports = [await probe_active(CaptureProbeBus(), "sim", args.mode,
                                      args.action, offsets, 0.05, 0.05)]
    else:
        found = await scan_once("K1", timeout=args.timeout)
        print(f"K1 devices seen: {len(found)}")
        for address, name, rssi in found:
            print(f"  {name:<24} rssi={rssi}")
        picks = [args.name_a] if (args.one or args.name_a != "K1") else (
            [found[0][1]] if found else ["K1"])
        reports = []
        for name in picks:
            try:
                reports.append(await probe_active(
                    BleBus(name_contains=name, scan_timeout=args.timeout),
                    name, args.mode, args.action, offsets, args.wait, args.settle))
            except NotFound as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 1

    print_report(reports)
    if args.out:
        args.out.write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
