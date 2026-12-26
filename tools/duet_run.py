"""Run a two-robot duet over two parallel BLE connections.

    python tools/duet_run.py --sim            # offline, two simulated cores
    python tools/duet_run.py --dry-run        # print the beat plan, no BLE
    python tools/duet_run.py --name-a <A-fragment> --name-b <B-fragment>

Each beat in the routine is a pair of step lists ("A" and "B"). The two cores
start their half of the beat together and the runner waits for both before the
next beat, so one robot can speak while the other gestures - and both can speak
in unison at the finish. Each core has its own bus, command queue and state; the
only shared thing is the asyncio event loop. Connections are opened one at a
time (Windows BLE does not like two simultaneous scans) and closed in `finally`.

Safety: `autoStand` is enabled on both robots by default, and every action in
the shipped routine is a factory move or a verified silent `SpeAction/look`
script. Kill the K One app on your phone before running; it can hold one of the
two BLE connections.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from k1lib.robot import K1  # noqa: E402

DEFAULT_ROUTINE = ROOT / "routines" / "duet_weihnachten.json"
# Each robot advertises its own BLE name (stored in its card's SysCF/BT). Pass
# distinct fragments for --name-a / --name-b; never hardcode a unit's name here.
DEFAULT_A = "K1"
DEFAULT_B = "K1"


def load_routine(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "beats" not in data or not isinstance(data["beats"], list):
        raise SystemExit(f"{path}: expected a beat-based duet routine with 'beats'")
    for i, beat in enumerate(data["beats"], 1):
        if set(beat) != {"A", "B"}:
            raise SystemExit(f"{path}: beat {i} must have exactly keys A and B")
    return data


def beat_seconds(steps: list[dict]) -> float:
    return sum(float(s.get("wait", 0)) for s in steps)


def dry_run(routine: dict, path: Path, first: int, last: int) -> int:
    roles = routine.get("roles", {})
    print(f"duet: {path.name}  "
          f"A={roles.get('A', {}).get('name', 'A')}  "
          f"B={roles.get('B', {}).get('name', 'B')}")
    total_a = total_b = 0.0
    for i, beat in enumerate(routine["beats"], 1):
        if not (first <= i <= last):
            continue
        a, b = beat["A"], beat["B"]
        total_a += beat_seconds(a)
        total_b += beat_seconds(b)
        bits = []
        for r, steps in (("A", a), ("B", b)):
            say = [s["speak"].split("/")[-1] for s in steps if "speak" in s]
            acts = [s.get("action") or s.get("actionPath") for s in steps
                    if "action" in s or "actionPath" in s]
            desc = ", ".join(([f"say {x}" for x in say] +
                              [f"do {x}" for x in acts]) or ["-"])
            bits.append(f"{r}: {desc}")
        print(f"  beat {i:2d}  {' | '.join(bits)}")
    print(f"beats {first}–{last}: ~{total_a:.1f}s on A, ~{total_b:.1f}s on B")
    return 0


async def run(routine: dict, args) -> int:
    bus = "sim" if args.sim else "ble"
    a = K1(bus, name_contains=args.name_a, auto_stand=not args.no_auto_stand)
    b = K1(bus, name_contains=args.name_b, auto_stand=not args.no_auto_stand)

    # Connect sequentially: both BleBus instances scan for their name first.
    label_a = await a.connect()
    label_b = await b.connect()
    if label_a == label_b and not args.sim:
        raise SystemExit(f"both fragments matched the same robot ({label_a}); "
                         f"use distinct --name-a / --name-b fragments")
    print(f"A -> {label_a}", file=sys.stderr)
    print(f"B -> {label_b}" + ("  [SIMULATED]" if args.sim else ""), file=sys.stderr)

    try:
        t0 = time.monotonic()
        for i, beat in enumerate(routine["beats"], 1):
            if not (args.first <= i <= args.last):
                continue
            print(f"  beat {i:2d}/{len(routine['beats'])}", file=sys.stderr, flush=True)
            results = await asyncio.gather(
                a.core.i_routine(beat["A"], gap=args.gap),
                b.core.i_routine(beat["B"], gap=args.gap),
                return_exceptions=True,
            )
            for role, res in zip(("A", "B"), results):
                if isinstance(res, BaseException):
                    raise RuntimeError(f"beat {i} role {role} failed: {res!r}") from res
        print(f"duet done in {time.monotonic() - t0:.1f}s", file=sys.stderr)
        return 0
    finally:
        await asyncio.gather(a.close(), b.close(), return_exceptions=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--routine", type=Path, default=DEFAULT_ROUTINE)
    ap.add_argument("--name-a", default=DEFAULT_A,
                    help="distinct BLE name fragment for role A (from that unit's SysCF/BT)")
    ap.add_argument("--name-b", default=DEFAULT_B,
                    help="distinct BLE name fragment for role B (from that unit's SysCF/BT)")
    ap.add_argument("--sim", action="store_true", help="two simulated cores, no BLE")
    ap.add_argument("--dry-run", action="store_true", help="print the beat plan and exit")
    ap.add_argument("--no-auto-stand", action="store_true",
                    help="do not enable autoStand on connect")
    ap.add_argument("--gap", type=float, default=0.35,
                    help="pause after each step inside a beat (seconds)")
    ap.add_argument("--first", type=int, default=1, help="first beat to run (1-based)")
    ap.add_argument("--last", type=int, default=999, help="last beat to run (inclusive)")
    args = ap.parse_args()

    routine = load_routine(args.routine)
    args.last = min(args.last, len(routine["beats"]))
    if not (1 <= args.first <= args.last):
        raise SystemExit(f"--first {args.first} > --last {args.last}")
    if args.dry_run:
        return dry_run(routine, args.routine, args.first, args.last)
    return asyncio.run(run(routine, args))


if __name__ == "__main__":
    raise SystemExit(main())
