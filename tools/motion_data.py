#!/usr/bin/env python3
"""Export the K1 movement corpus as a training-ready JSONL dataset.

One row per 32-byte `.sh` keyframe record, decoded with `tools/shdecode.py`
(the robot's own card format, not an invented pose model) and covering **all
17 joints / all body parts**:

    python3 tools/motion_data.py                     # -> build/motion/movements.jsonl
    python3 tools/motion_data.py --out data.jsonl --summary data-summary.json
    python3 tools/motion_data.py --mirror K1Pro=/path/to/K1ProCopy

Fields per row:
    id          stable source id, e.g. "K1Pro/ProAction/Wave Hands.sh#0"
    robot       mirror label (K1, K1Pro, or derived) - never a serial
    action, norm, folder, source
    clock       "trace" (1:1 hardware progress), "declared" (robot.json) or
                "estimated" (card-only script, derived length)
    duration_ms total action clock; confirmed  human yes/no verdict, if any
    i, t        record index and keyframe arrival in seconds
    speed, flags, tag, extra   bytes 28, 29, 30..31 and 0..3
    mag         all 17 named magnitudes (robot.json order, distance from neutral)
    parts       body-part groups active in this frame (legs, arms, core, head)

`summary.json` holds per-joint ranges, per-part coverage, speed/flag ranges and
clock provenance, so a generator can validate candidates against the corpus.

The dataset is sanitised: no serial, BLE name, MAC or personal path is ever
read from bench notes or written to the output; `source` is a relative id.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import shdecode  # noqa: E402
from k1lib import spec  # noqa: E402

ORDER = shdecode.ORDER
PARTS = {
    "legs": ("leftThigh", "leftCalf", "leftAnkle",
             "rightThigh", "rightCalf", "rightAnkle"),
    "arms": ("leftShoulder", "rightShoulder",
             "leftArm", "leftHand", "rightArm", "rightHand"),
    "core": ("leftHip", "leftFoot", "rightHip", "rightFoot"),
    "head": ("head",),
}
assert sorted(j for js in PARTS.values() for j in js) == sorted(ORDER)

DEFAULT_OUT = ROOT / "build" / "motion" / "movements.jsonl"
DEFAULT_SUMMARY = ROOT / "build" / "motion" / "summary.json"
TIMINGS = ROOT / "webgl" / "k1" / "test" / "timings.json"
BENCH = ROOT / "build" / "bench" / "all68.json"
FALLBACK_MS_PER_RECORD = 700


def default_mirrors() -> list[tuple[str, Path]]:
    home = Path.home()
    return [(label, home / folder)
            for label, folder in (("K1", "K1Copy"), ("K1Pro", "K1ProCopy"))
            if (home / folder).is_dir()]


def derived_dirs() -> list[tuple[str, Path]]:
    """Custom scripts derived from factory files, built inside the checkout."""
    out = []
    for name in ("sit", "look", "wave"):
        d = ROOT / "build" / name / "final"
        if d.is_dir():
            out.append((f"derived/{name}", d))
    return out


def load_timings() -> dict[str, dict]:
    """1:1 hardware progress traces (name -> ms per record), sanitised file."""
    if not TIMINGS.is_file():
        return {}
    data = json.loads(TIMINGS.read_text(encoding="utf-8"))
    return {shdecode.norm(v["name"]): v for v in data.get("actions", {}).values()}


def load_bench() -> dict[str, dict]:
    """Only numeric fields and human yes/no verdicts - never bench free text."""
    if not BENCH.is_file():
        return {}
    rows = json.loads(BENCH.read_text(encoding="utf-8")).get("rows", [])
    out = {}
    for row in rows:
        out[shdecode.norm(row["name"])] = {
            "confirmed": row.get("confirmed"),
            "firmware_ms": row.get("firmware_ms"),
            "declared_ms": row.get("declared_ms"),
        }
    return out


def measured_ms_per_record(by_norm: dict[str, Path]) -> float:
    """Median ms/record of measured card-only moves, or 700 ms fallback."""
    import phone

    values = []
    for move in phone.move_entries(spec.actions()):
        if move["group"] != "Card" or move["source"] != "measured":
            continue
        path = by_norm.get(shdecode.norm(move["name"]))
        if path:
            recs = len(path.read_bytes()) // shdecode.RECORD
            if recs:
                values.append(move["seconds"] * 1000.0 / recs)
    return statistics.median(values) if values else FALLBACK_MS_PER_RECORD


def index_scripts(mirrors: list[tuple[str, Path]]) -> dict[str, Path]:
    by_norm = {}
    for _, root in mirrors:
        for path in sorted(root.glob("*/*.sh")):
            by_norm.setdefault(shdecode.norm(path.stem), path)
    for _, root in derived_dirs():
        for path in sorted(root.glob("*.sh")):
            by_norm.setdefault(shdecode.norm(path.stem), path)
    return by_norm


def script_files(mirrors: list[tuple[str, Path]]) -> list[tuple[str, str, Path]]:
    """(robot label, relative source id, path) in deterministic order."""
    files = []
    for label, root in mirrors:
        for path in sorted(root.glob("*/*.sh")):
            rel = f"{label}/{path.parent.name}/{path.name}"
            files.append((label, rel, path))
    for label, root in derived_dirs():
        for path in sorted(root.glob("*.sh")):
            files.append(("derived", f"{label}/{path.name}", path))
    return files


def active_parts(mag: dict[str, int]) -> list[str]:
    return [part for part, joints in PARTS.items() if any(mag[j] for j in joints)]


def build_rows(mirrors: list[tuple[str, Path]]) -> tuple[list[dict], dict]:
    by_norm = index_scripts(mirrors)
    timings = load_timings()
    bench = load_bench()
    per_record = measured_ms_per_record(by_norm)

    rows: list[dict] = []
    for robot, source, path in script_files(mirrors):
        fr = shdecode.frames(path)
        recs = fr["records"]
        key = shdecode.norm(fr["name"])
        trace = timings.get(key)
        use_trace = bool(trace and len(trace["trace"]) == len(recs))
        declared = shdecode.declare_ms(fr["name"])
        verdict = bench.get(key, {}).get("confirmed")

        if use_trace:
            clock = "trace"
            times = [ms / 1000.0 for ms in trace["trace"]]
            duration_ms = int(round(trace["firmware_ms"]))
        else:
            if declared:
                clock = "declared"
                duration_ms = declared
            else:
                clock = "estimated"
                duration_ms = int(round(len(recs) * per_record))
            times = [ms / 1000.0 for ms in shdecode.durations(fr, duration_ms)]

        for r, t in zip(recs, times):
            rows.append({
                "id": f"{source}#{r['i']}",
                "robot": robot,
                "action": fr["name"],
                "norm": key,
                "folder": fr["folder"],
                "source": source,
                "clock": clock,
                "duration_ms": duration_ms,
                "confirmed": verdict,
                "i": r["i"],
                "t": round(t, 3),
                "speed": r["speed"],
                "flags": r["flags"],
                "tag": r["tag"],
                "extra": r["extra"],
                "mag": r["mag"],
                "parts": active_parts(r["mag"]),
            })

    summary = summarize(rows)
    return rows, summary


def summarize(rows: list[dict]) -> dict:
    joints = {}
    for name in ORDER:
        vals = [r["mag"][name] for r in rows if r["mag"][name]]
        joints[name] = {
            "min": min(vals) if vals else 0,
            "max": max(vals) if vals else 0,
            "mean": round(statistics.mean(vals), 2) if vals else 0,
            "nonzero": len(vals),
            "travel": (lambda j: max(j["max"] - j["neutral"],
                                     j["neutral"] - j["min"]))(spec.joints()[name]),
        }
    parts = {p: {"joints": list(js),
                 "active_frames": sum(1 for r in rows if p in r["parts"])}
             for p, js in PARTS.items()}
    clocks = {}
    robots = {}
    for r in rows:
        clocks[r["clock"]] = clocks.get(r["clock"], 0) + 1
        robots[r["robot"]] = robots.get(r["robot"], 0) + 1
    return {
        "format": "k1-motion/1",
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "order": ORDER,
        "parts": parts,
        "counts": {
            "rows": len(rows),
            "moves": len({r["source"] for r in rows}),
            "actions": len({r["norm"] for r in rows}),
        },
        "robots": robots,
        "clock_sources": clocks,
        "speeds": {
            "min": min(r["speed"] for r in rows),
            "max": max(r["speed"] for r in rows),
            "values": sorted({r["speed"] for r in rows}),
        },
        "flags": {
            "min": min(r["flags"] for r in rows),
            "max": max(r["flags"] for r in rows),
        },
        "joints": joints,
        "note": ("Decoded from the robots' own SD card .sh scripts; mag is "
                 "magnitude of travel from servo neutral, not an absolute "
                 "angle. No executed joint state exists over BLE."),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY)
    ap.add_argument("--mirror", action="append", default=[], metavar="LABEL=PATH",
                    help="add/replace a card mirror (default: ~/K1Copy, ~/K1ProCopy)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    mirrors = default_mirrors()
    for item in args.mirror:
        if "=" not in item:
            ap.error(f"--mirror needs LABEL=PATH, got {item!r}")
        label, path = item.split("=", 1)
        mirrors = [(k, v) for k, v in mirrors if k != label]
        mirrors.append((label, Path(path).expanduser()))
    if not mirrors:
        raise SystemExit("no card mirrors found; pass --mirror LABEL=PATH")

    rows, summary = build_rows(mirrors)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if not args.quiet:
        print(f"dataset   {args.out}  ({len(rows)} keyframes, {summary['counts']['moves']} scripts)")
        print(f"summary   {args.summary}")
        print(f"robots    {summary['robots']}")
        print(f"clocks    {summary['clock_sources']}")
        print(f"parts     {summary['parts']}")
        print(f"speeds    {summary['speeds']['min']}..{summary['speeds']['max']}  "
              f"flags {summary['flags']['min']}..{summary['flags']['max']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
