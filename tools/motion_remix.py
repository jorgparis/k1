#!/usr/bin/env python3
r"""Safely remix K1 .sh movements across all 17 joints / all body parts.

Every operation starts from real card scripts decoded with `tools/shdecode.py`.
No joint value is invented: `mirror` swaps the proven left/right pairs and
flips the head side bit (byte 3 bit 7), `retime` scales only speed/flag bytes,
`scale` moves magnitudes only within corpus-observed maxima and servo travel,
`repeat` expands the byte-29 marked block, and `concat` joins complete factory
components in order with interior tags neutralised. Generated files are written
under `build/motion/remix/` - nothing here talks to BLE or writes to a card.

    python3 tools/motion_remix.py --source K1Pro/ProAction/Wave\ Hands.sh \
        --op mirror --out build/motion/remix/wave_mirror.sh
    python3 tools/motion_remix.py --source K1Pro/ProAction/Wave\ Hands.sh \
        --op retime --speed-factor 1.3
    python3 tools/motion_remix.py --source K1Pro/ProAction/Wave\ Hands.sh \
        --op scale --parts arms,legs --factor 0.8
    python3 tools/motion_remix.py --concat "Wave Hands,Swing Arms" --tag 0b53

Derived trajectories are proposals only. Test one variable at a time on the
floor with `autoStand` ON, clear space, pillows down and ready to catch.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import motion_data  # noqa: E402
import shdecode  # noqa: E402
from k1lib import spec  # noqa: E402

ORDER = shdecode.ORDER
INDEX = {name: i for i, name in enumerate(ORDER)}
RECORD = shdecode.RECORD
JOIN_AT = shdecode.JOIN_AT
SPEED_AT = shdecode.SPEED_AT
FLAG_AT = 29
TAG_AT = shdecode.TAG_AT
MAX_RECORDS = 2048
SILENT_TAG = "0b53"
MIRROR_PAIRS = [
    ("leftThigh", "rightThigh"), ("leftCalf", "rightCalf"),
    ("leftAnkle", "rightAnkle"), ("leftShoulder", "rightShoulder"),
    ("leftHip", "rightHip"), ("leftFoot", "rightFoot"),
    ("leftArm", "rightArm"), ("leftHand", "rightHand"),
]
AUDIO_TAG_PREFIXES = (b"\x0b", b"\x01")
END_TAG = b"\xfb\xfb"
NORMAL_TAG = b"\xfc\xfc"


def rec_mag(rec: bytearray, name: str) -> int:
    return rec[JOIN_AT + INDEX[name]]


def set_mag(rec: bytearray, name: str, value: int) -> None:
    rec[JOIN_AT + INDEX[name]] = value


def tag_hex(rec: bytes) -> str:
    return rec[TAG_AT:TAG_AT + 2].hex()


def set_tag(rec: bytearray, hex_tag: str) -> None:
    raw = bytes.fromhex(hex_tag.replace("0x", ""))
    if len(raw) != 2:
        raise ValueError(f"tag must be two hex bytes, got {hex_tag!r}")
    rec[TAG_AT:TAG_AT + 2] = raw


def parse_tag(text: str) -> str:
    raw = bytes.fromhex(text.replace("0x", ""))
    if len(raw) != 2:
        raise argparse.ArgumentTypeError(f"expected two hex bytes, got {text!r}")
    return raw.hex()


def corpus_limits() -> dict[str, int]:
    """Per-joint safe ceiling: observed card maximum, never above servo travel."""
    limits = {}
    for name in ORDER:
        j = spec.joints()[name]
        travel = max(j["max"] - j["neutral"], j["neutral"] - j["min"])
        limits[name] = min(255, travel)
    mirrors = motion_data.default_mirrors()
    if mirrors:
        _, summary = motion_data.build_rows(mirrors)
        for name in ORDER:
            observed = summary["joints"][name]["max"]
            limits[name] = max(0, min(limits[name], observed))
    return limits


def corpus_ranges() -> tuple[int, int, int, int]:
    mirrors = motion_data.default_mirrors()
    if not mirrors:
        return 1, 100, 0, 85
    _, summary = motion_data.build_rows(mirrors)
    return (summary["speeds"]["min"], summary["speeds"]["max"],
            summary["flags"]["min"], summary["flags"]["max"])


def sources() -> list[tuple[str, str, Path]]:
    mirrors = motion_data.default_mirrors()
    return motion_data.script_files(mirrors)


def resolve_source(name: str) -> tuple[str, Path, list[bytes]]:
    files = sources()  # (robot, source, path)
    matches = [(source, path) for _, source, path in files
               if source == name or source[:-3] == name]
    if not matches:
        matches = [(source, path) for _, source, path in files
                   if shdecode.norm(Path(source).stem) == shdecode.norm(name)]
    if not matches:
        sample = [s for _, s, _ in files[:8]]
        raise SystemExit(
            f"source {name!r} not found. Examples: " + ", ".join(sample))
    source, path = matches[0]
    return source, path, shdecode.records(path)


def to_bytearrays(recs: list[bytes]) -> list[bytearray]:
    return [bytearray(r) for r in recs]


def to_bytes(recs: list[bytearray]) -> list[bytes]:
    return [bytes(r) for r in recs]


def mirror(recs: list[bytearray]) -> int:
    """Swap left/right slot pairs and flip the head's byte-3 side bit."""
    changed = 0
    for rec in recs:
        vals = {name: rec_mag(rec, name) for name in ORDER}
        for left, right in MIRROR_PAIRS:
            set_mag(rec, left, vals[right])
            set_mag(rec, right, vals[left])
        rec[3] ^= 0x80
        changed += 1
    return changed


def retime(recs: list[bytearray], speed_factor: float, flags_factor: float,
           smin: int, smax: int, fmin: int, fmax: int) -> dict:
    clamped = 0
    for rec in recs:
        if speed_factor != 1.0:
            value = int(round(rec[SPEED_AT] * speed_factor))
            value = max(smin, min(smax, value))
            if value != rec[SPEED_AT]:
                clamped += 1
            rec[SPEED_AT] = value
        if flags_factor != 1.0:
            value = int(round(rec[FLAG_AT] * flags_factor))
            value = max(fmin, min(fmax, value))
            if value != rec[FLAG_AT]:
                clamped += 1
            rec[FLAG_AT] = value
    return {"clamped": clamped}


def scale(recs: list[bytearray], parts: list[str], factor: float,
          limits: dict[str, int]) -> dict:
    joints = [j for part in parts for j in motion_data.PARTS[part]]
    changed = clamped = 0
    for rec in recs:
        for name in joints:
            old = rec_mag(rec, name)
            value = int(round(old * factor))
            ceiling = limits[name]
            if value > ceiling:
                value = ceiling
                clamped += 1
            value = max(0, min(255, value))
            if value != old:
                set_mag(rec, name, value)
                changed += 1
    return {"joints": joints, "changed": changed, "clamped": clamped}


def repeat_block(recs: list[bytearray], times: int) -> list[bytearray]:
    """Repeat the byte-29 marked block, preserving every source byte."""
    fr = {"name": "remix", "records": [
        {"i": i, "mag": {}, "speed": r[SPEED_AT], "tag": tag_hex(r),
         "extra": list(r[:JOIN_AT]), "flags": r[FLAG_AT]}
        for i, r in enumerate(recs)
    ]}
    block = shdecode.marked_block(fr)
    if block is None:
        raise SystemExit("no byte-29 marked block to repeat")
    s, e = block
    order = list(range(s)) + list(range(s, e + 1)) * times + list(range(e + 1, len(recs)))
    return [bytearray(recs[i]) for i in order]


def neutralise_interior(recs: list[bytearray]) -> int:
    """Interior audio/end tags become fcfc; the final end tag stays."""
    changed = 0
    for rec in recs[:-1]:
        raw = bytes(rec[TAG_AT:TAG_AT + 2])
        if raw[:1] in AUDIO_TAG_PREFIXES or raw == END_TAG:
            rec[TAG_AT:TAG_AT + 2] = NORMAL_TAG
            changed += 1
    return changed


def check_output(recs: list[bytes], limits: dict[str, int]) -> list[str]:
    warnings = []
    if not recs or len(recs) > MAX_RECORDS:
        raise SystemExit(f"output has {len(recs)} records (limit {MAX_RECORDS})")
    for i, rec in enumerate(recs):
        if len(rec) != RECORD:
            raise SystemExit(f"record {i}: {len(rec)} bytes, expected {RECORD}")
        for name in ORDER:
            if rec_mag(rec, name) > limits[name]:
                warnings.append(f"record {i} {name} exceeds safe ceiling {limits[name]}")
        if rec[TAG_AT:TAG_AT + 2][:1] not in (b"\x0b", b"\xfc", b"\xfb"):
            warnings.append(f"record {i} unusual tag {tag_hex(rec)}")
    return warnings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", help="source script id, e.g. K1Pro/ProAction/Wave Hands.sh")
    ap.add_argument("--concat", help="comma-separated complete factory components, in order")
    ap.add_argument("--op", choices=("copy", "mirror", "retime", "scale", "repeat"),
                    default="copy")
    ap.add_argument("--parts", default="all",
                    help="body parts for scale: legs,arms,core,head or all (default: all)")
    ap.add_argument("--factor", type=float, default=1.0, help="scale factor (> 0)")
    ap.add_argument("--speed-factor", type=float, default=1.0)
    ap.add_argument("--flags-factor", type=float, default=1.0)
    ap.add_argument("--times", type=int, default=2, help="repeat count for --op repeat")
    ap.add_argument("--tag", type=parse_tag, default=None,
                    help=f"first-record tag (default {SILENT_TAG}, silent)")
    ap.add_argument("--keep-audio", action="store_true",
                    help="keep the source's first-record audio tag")
    ap.add_argument("--out", type=Path, help="output .sh path")
    ap.add_argument("--report", type=Path, help="write the change report as JSON")
    args = ap.parse_args(argv)

    if bool(args.source) == bool(args.concat):
        ap.error("give exactly one of --source or --concat")
    if args.factor <= 0 or args.speed_factor <= 0 or args.flags_factor <= 0:
        ap.error("factors must be > 0")
    if args.op == "repeat" and args.times < 1:
        ap.error("--times must be >= 1")

    parts = list(motion_data.PARTS) if args.parts == "all" else [
        p.strip() for p in args.parts.split(",") if p.strip()]
    unknown = [p for p in parts if p not in motion_data.PARTS]
    if unknown:
        ap.error(f"unknown body part(s): {', '.join(unknown)}")

    limits = corpus_limits()
    smin, smax, fmin, fmax = corpus_ranges()
    details: dict = {}

    if args.concat:
        names = [n.strip() for n in args.concat.split(",") if n.strip()]
        if not names:
            ap.error("--concat needs at least one component")
        loaded = [resolve_source(n) for n in names]
        recs = to_bytearrays([r for _, _, rs in loaded for r in rs])
        details["components"] = [s for s, _, _ in loaded]
        details["interior_tags_neutralised"] = neutralise_interior(recs)
    else:
        source, path, raw = resolve_source(args.source)
        recs = to_bytearrays(raw)
        details["source"] = source
        if args.op == "mirror":
            details["mirror"] = mirror(recs)
        elif args.op == "retime":
            details.update(retime(recs, args.speed_factor, args.flags_factor,
                                  smin, smax, fmin, fmax))
        elif args.op == "scale":
            details.update(scale(recs, parts, args.factor, limits))
        elif args.op == "repeat":
            recs = repeat_block(recs, args.times)
            details["repeat"] = {"times": args.times, "records": len(recs)}

    if not args.keep_audio:
        set_tag(recs[0], args.tag or SILENT_TAG)
    elif args.tag:
        set_tag(recs[0], args.tag)

    out_bytes = to_bytes(recs)
    warnings = check_output(out_bytes, limits)
    report = {
        "op": args.concat and "concat" or args.op,
        "records": len(out_bytes),
        "first_tag": tag_hex(out_bytes[0]),
        "last_tag": tag_hex(out_bytes[-1]),
        "details": details,
        "warnings": warnings,
        "safety": ("Proposal only. Do not copy to a card without review; "
                   "test with autoStand ON, clear floor and ready to catch."),
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(b"".join(out_bytes))
        report["out"] = str(args.out)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
