"""Probe two K1s over two parallel BLE connections, without moving either one.

    python tools/duet_probe.py                       # scan + auto-pick two K1s
    python tools/duet_probe.py --name-a X --name-b Y # pick by name fragment

Reports each unit's `info()` and `state()`, then disconnects. Nothing is sent
that makes a robot move. The K One app must be closed and both robots powered
on; Windows BLE allows only one client per device, and two scans on one adapter
must be sequential.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from k1lib.bus import scan_once  # noqa: E402
from k1lib.robot import K1  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name-a", default="K1", help="BLE name fragment for A")
    ap.add_argument("--name-b", default="K1", help="BLE name fragment for B")
    ap.add_argument("--timeout", type=float, default=8.0, help="BLE scan seconds")
    args = ap.parse_args()

    found = await scan_once("K1", timeout=args.timeout)
    print(f"K1 devices seen: {len(found)}")
    for address, name, rssi in found:
        print(f"  {name:<24} rssi={rssi}")

    if args.name_a == args.name_b:
        if len(found) < 2:
            print("Need two distinct K1 devices advertising; power both on "
                  "and close the K One app.", file=sys.stderr)
            return 1
        # Pick the two strongest distinct advertised names.
        seen = set()
        picks = []
        for _, name, _ in found:
            if name not in seen:
                seen.add(name)
                picks.append(name)
            if len(picks) == 2:
                break
        name_a, name_b = picks
    else:
        name_a, name_b = args.name_a, args.name_b

    print(f"\nA fragment={name_a!r}  B fragment={name_b!r}")
    a, b = K1("ble", name_contains=name_a, auto_stand=False), \
           K1("ble", name_contains=name_b, auto_stand=False)
    label_a = await a.connect()
    label_b = await b.connect()
    if label_a == label_b:
        print(f"ERROR: both fragments matched {label_a}; pass distinct ones.",
              file=sys.stderr)
        await asyncio.gather(a.close(), b.close(), return_exceptions=True)
        return 1
    try:
        print(f"A -> {label_a}")
        print(json.dumps(await a.info(), indent=2))
        print(json.dumps(await a.state(), indent=2))
        print(f"B -> {label_b}")
        print(json.dumps(await b.info(), indent=2))
        print(json.dumps(await b.state(), indent=2))
    finally:
        await asyncio.gather(a.close(), b.close(), return_exceptions=True)
    print("two connections OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
