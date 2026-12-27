"""Read-only BLE probe for the unverified 0xF1/0xF0 and 0xE2/0xE3 opcodes.

    python tools/imu_probe.py --dry-run                 # print frames only
    python tools/imu_probe.py --sim                     # offline simulator test
    python tools/imu_probe.py --name-a X --name-b Y     # both real robots
    python tools/imu_probe.py --one --name-a X          # one real robot

`robosen_block`'s deep explorer claims 0xF1 asks for a 50-byte 0xF0 IMU stream
and 0xE2/0xE3 list/check files on the SD card. Neither is in robot.json and
there are no captured samples in that repo, so this tool sends *only* those
read-only query opcodes plus the known read-only info opcodes, captures every
inbound frame raw, and reports what (if anything) answers. Nothing that can
move a joint, play audio, or write the card is ever constructed here.

Keep the K One app closed, both robots powered, and ready to catch: a query
that the firmware interprets differently is still a command we have not
verified. One frame in flight per robot, probes run sequentially.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from k1lib import protocol, spec  # noqa: E402
from k1lib.bus import BleBus, NotFound, SimBus, scan_once  # noqa: E402

# The entire outbound vocabulary of this tool. There is deliberately no way to
# build a movement, joint, audio, or file-write frame from here.
SAFE_OPCODES: dict[str, str] = {
    "f1": "imuQuery (unverified; expects 0xF0 stream)",
    "e2": "dirList (unverified)",
    "e3": "fileCheck (unverified)",
    "0f": "state (declared)",
    "0b": "handshake (declared)",
    "f6": "kind (declared)",
    "f7": "version (declared)",
    "f8": "date (declared)",
}
DEFAULT_QUERIES = ("f1", "e2", "e3", "0f", "0b", "f6", "f7", "f8")
MAX_PATH = 64


class UnsafeOpcode(ValueError):
    """Refused before anything reaches the wire."""


def safe_frame(code: str, path: str = "") -> bytes:
    """Build one allowlisted query frame with the normal K1 checksum."""
    code = code.lower().removeprefix("0x")
    if code not in SAFE_OPCODES:
        raise UnsafeOpcode(f"opcode {code!r} is not in the read-only allowlist "
                           f"{sorted(SAFE_OPCODES)}")
    payload = b""
    if code in ("e2", "e3") and path:
        raw = path.encode("ascii")
        if len(raw) > MAX_PATH or any(b < 0x20 or b > 0x7E for b in raw):
            raise ValueError("path must be <=64 printable ASCII characters")
        payload = raw
    length = bytes([1 + len(payload) + 1])
    body = length + bytes.fromhex(code) + payload
    return spec.header() + body + bytes([protocol.checksum(body)])


class SimProbeBus(SimBus):
    """SimBus with *synthetic* 0xF0 and 0xE2 answers, for offline testing only.

    Never used with real hardware. Its samples are invented 50-byte frames so
    the capture/report path can be exercised without a robot.
    """

    async def write(self, frame: bytes):
        pkt = protocol.parse(frame)
        code = pkt.type if pkt else ""
        if code == "f1":
            sample = bytes(range(1, 51))
            body = bytes([len(sample) + 2, 0xF0]) + sample
            self._emit(spec.header() + body + bytes([protocol.checksum(body)]))
        elif code == "e2":
            self._emit(protocol.packet("e2", "ProAction"))
        else:
            await super().write(frame)


def _describe(pkt) -> dict:
    return {
        "type": pkt.type,
        "name": spec.type_by_code(pkt.type)[0] if spec.type_by_code(pkt.type) else None,
        "num_bytes": pkt.num_bytes,
        "valid": pkt.valid,
        "data_len": len(pkt.data),
        "data_hex": pkt.data.hex(" ").upper(),
        "text": pkt.text() if all(0x20 <= b <= 0x7E or b in (9, 10, 13) for b in pkt.data) else None,
        "raw": pkt.raw.hex(" ").upper(),
    }


async def probe_bus(bus, label: str, queries: list[str], wait: float,
                    path: str = "") -> dict:
    """Send each allowlisted query, recording every inbound frame in between."""
    captured: list[dict] = []
    bus.on_packet = lambda pkt: captured.append(_describe(pkt))
    await bus.open()
    sent: list[dict] = []
    loop = asyncio.get_running_loop()
    try:
        for code in queries:
            frame = safe_frame(code, path)
            before = len(captured)
            await bus.write(frame)
            deadline = loop.time() + wait
            while loop.time() < deadline:
                await asyncio.sleep(0.02)
            replies = captured[before:]
            sent.append({
                "opcode": code,
                "meaning": SAFE_OPCODES[code],
                "frame": frame.hex(" ").upper(),
                "replies": len(replies),
                "reply_types": sorted({r["type"] for r in replies}),
            })
            types = ", ".join(sent[-1]["reply_types"]) or "silence"
            print(f"  {label}  0x{code.upper()} -> {types} "
                  f"({len(replies)} frame{'s' if len(replies) != 1 else ''})")
    finally:
        await bus.close()
    return {"label": label, "sent": sent, "received": captured}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name-a", default="K1", help="BLE name fragment for A")
    ap.add_argument("--name-b", default="K1", help="BLE name fragment for B")
    ap.add_argument("--one", action="store_true", help="probe only one robot")
    ap.add_argument("--sim", action="store_true", help="use the offline simulator")
    ap.add_argument("--dry-run", action="store_true", help="print frames, send nothing")
    ap.add_argument("--only", nargs="+", choices=sorted(SAFE_OPCODES),
                    default=list(DEFAULT_QUERIES), help="query opcodes")
    ap.add_argument("--path", default="", help="optional ASCII path for 0xE2/0xE3")
    ap.add_argument("--wait", type=float, default=0.8,
                    help="seconds to listen after each query (default 0.8)")
    ap.add_argument("--timeout", type=float, default=8.0, help="BLE scan seconds")
    ap.add_argument("--out", type=Path, help="write the raw capture JSON here")
    args = ap.parse_args()

    # Validate frames before doing anything else, including in --dry-run.
    frames = [(code, safe_frame(code, args.path if code in ("e2", "e3") else ""))
              for code in args.only]

    if args.dry_run:
        for code, frame in frames:
            print(f"0x{code.upper():<4} {SAFE_OPCODES[code]:<42} {frame.hex(' ').upper()}")
        return 0

    if args.sim:
        report = [await probe_bus(SimProbeBus(), "sim", args.only, 0.05, args.path)]
    else:
        found = await scan_once("K1", timeout=args.timeout)
        print(f"K1 devices seen: {len(found)}")
        for address, name, rssi in found:
            print(f"  {name:<24} rssi={rssi}")
        if args.one:
            picks = [args.name_a]
        elif args.name_a == args.name_b:
            if len(found) < 2:
                print("Need two distinct K1 devices advertising; power both on "
                      "and close the K One app.", file=sys.stderr)
                return 1
            seen, picks = set(), []
            for _, name, _ in found:
                if name not in seen:
                    seen.add(name)
                    picks.append(name)
                if len(picks) == 2:
                    break
        else:
            picks = [args.name_a, args.name_b]

        buses = [(name, BleBus(name_contains=name, scan_timeout=args.timeout))
                 for name in picks]
        # Sequential: one scan and one command in flight at a time.
        report = []
        labels = []
        for name, bus in buses:
            try:
                res = await probe_bus(bus, name, args.only, args.wait, args.path)
            except NotFound as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 1
            labels.append(res["label"])
            report.append(res)
        if len(set(labels)) != len(labels):
            print("ERROR: name fragments matched the same robot; pass distinct ones.",
                  file=sys.stderr)
            return 1

    for entry in report:
        print(f"\n{entry['label']}: {len(entry['received'])} inbound frames")
        for pkt in entry["received"]:
            print(f"  0x{pkt['type'].upper()} len={pkt['num_bytes']} "
                  f"valid={pkt['valid']} data={pkt['data_hex'][:120]}")
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
