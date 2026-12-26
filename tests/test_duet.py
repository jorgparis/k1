"""The two-robot German Christmas duet.

`routines/duet_weihnachten.json` is a beat-based routine: each beat holds two
independent step lists, one per role. The runner starts both halves together and
waits for both before the next beat, so one robot can speak while the other
gestures, and both can speak in unison at the end.

The checks that matter for a two-robot run:

  - only factory trajectories (and verified silent looks), with no fall-risk or
    leg-motion stunts;
  - no movement sound effect while the *other* robot is speaking: any overlap
    uses a silent clone (byte-identical except neutralised audio tags), while
    sound effects are allowed in beats where nobody speaks;
  - no `speak` cancelled by a stunt on the same robot (every `speak` is followed
    by a `wait` at least as long as the clip);
  - clip ids disjoint from every story version on the cards, and every generated
    mp3 / silent clone present;
  - two independent cores really can run the same beat concurrently in sim mode.
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, Report  # noqa: E402
from k1lib import spec  # noqa: E402
from k1lib.robot import K1  # noqa: E402

ROUTINE = ROOT / "routines" / "duet_weihnachten.json"
MANIFEST = ROOT / "build" / "duet" / "manifest.json"
CLIPS = ROOT / "build" / "duet" / "02"
CLONES = ROOT / "build" / "duet" / "SpeAction"
FACTORY = ROOT / "build" / "xmas" / "action"
RUNNER = ROOT / "tools" / "duet_run.py"
LOOKS = {"SpeAction/look left", "SpeAction/look right"}
SILENT_PREFIX = "duet silent "
KEEP_TAGS = (b"\xfc\xfc", b"\xfb\xfb")
ROLES = ("A", "B")
LEGS = {"left kick", "right kick"}


def clip_seconds() -> dict[str, float]:
    return {c["id"]: float(c["seconds"]) for c in
            json.loads(MANIFEST.read_text(encoding="utf-8"))["clips"]}


def is_silent(path: str, clones: set[str]) -> bool:
    return path in LOOKS or path in clones


def check_routine(report: Report, routine: dict, manifest: dict, seconds: dict) -> None:
    beats = routine["beats"]
    clones = set(manifest.get("silent_clones", {}).values())
    clone_files = {Path(v).name for v in clones}
    clone_paths = {v.removesuffix(".sh") for v in clones}
    allowed_paths = LOOKS | clone_paths
    report.section("shape")
    report.check("17 beats", len(beats) == 17, str(len(beats)))
    report.check("two roles declared", set(routine.get("roles", {})) == set(ROLES))
    report.check("every beat has exactly A and B",
                 all(set(b) == set(ROLES) for b in beats))
    report.check("both roles speak", all(
        any("speak" in s for b in beats for s in b[r]) for r in ROLES))
    report.check("both roles act", all(
        any("action" in s or "actionPath" in s for b in beats for s in b[r])
        for r in ROLES))
    report.check("unison line at the end",
                 any("speak" in s for s in beats[-2]["A"]) and
                 any("speak" in s for s in beats[-2]["B"]))
    report.check("alternating dialogue, not monologue",
                 sum("speak" in s for b in beats for s in b["A"]) > 4 and
                 sum("speak" in s for b in beats for s in b["B"]) > 4)

    report.section("safety: factory motion only")
    actions = set()
    paths = set()
    for beat in beats:
        for role in ROLES:
            for step in beat[role]:
                if "action" in step:
                    actions.add(step["action"])
                if "actionPath" in step:
                    paths.add(step["actionPath"])
    report.check("every action is in robot.json",
                 actions <= set(spec.actions()), str(sorted(actions - set(spec.actions()))))
    report.check("no fall-risk action",
                 not any(spec.is_fall_risk(a) for a in actions),
                 str(sorted(a for a in actions if spec.is_fall_risk(a))))
    report.check("no leg/stunt motion",
                 not any(a.lower() in LEGS for a in actions))
    report.check("only verified looks and silent clones by path",
                 paths <= allowed_paths, str(sorted(paths - allowed_paths)))
    clone_names = [p.rsplit("/", 1)[-1].removeprefix(SILENT_PREFIX) for p in clone_paths]
    report.check("every silent clone derives from a safe factory action",
                 all(n in spec.actions() and not spec.is_fall_risk(n)
                     and n.lower() not in LEGS for n in clone_names),
                 str(clone_names))
    report.check("every stunt step has a measured grace",
                 all("grace" in s for b in beats for r in ROLES for s in b[r]
                     if "action" in s or "actionPath" in s))

    report.section("sound effects vs speech")
    noisy = []
    silent_moves = 0
    sounding_moves = 0
    for i, beat in enumerate(beats, 1):
        anyone_speaking = any("speak" in s for r in ROLES for s in beat[r])
        for role in ROLES:
            for step in beat[role]:
                if "action" in step:
                    if anyone_speaking:
                        noisy.append(
                            f"beat {i} {role}: sounding {step['action']} during speech")
                    else:
                        sounding_moves += 1
                elif "actionPath" in step:
                    if is_silent(step["actionPath"], clone_paths):
                        silent_moves += 1
                    else:
                        noisy.append(f"beat {i} {role}: sounding {step['actionPath']}")
    report.check("no movement sound effect overlaps anyone speaking", not noisy,
                 "; ".join(noisy))
    report.check("silent moves are used during dialogue", silent_moves >= 8,
                 str(silent_moves))
    report.check("factory sound effects still play when nobody speaks",
                 sounding_moves >= 3, str(sounding_moves))

    report.section("audio pacing")
    spoken = []
    unsafe = []
    for i, beat in enumerate(beats, 1):
        for role in ROLES:
            for j, step in enumerate(beat[role]):
                if "speak" not in step:
                    continue
                path = step["speak"]
                stem = path.rsplit("/", 1)[-1]
                spoken.append(stem)
                nxt = beat[role][j + 1] if j + 1 < len(beat[role]) else {}
                wait = float(nxt.get("wait", 0))
                if wait < seconds.get(stem, 0):
                    unsafe.append(f"beat {i} {role}: {stem} followed by {wait}s wait")
    report.check("every spoken line is followed by a full wait on the same robot",
                 not unsafe, "; ".join(unsafe))
    report.check("manifest clips match routine", set(spoken) == set(seconds),
                 str(sorted(set(spoken) ^ set(seconds))))
    report.check("manifest clip count", len(manifest["clips"]) == len(spoken),
                 str(len(manifest["clips"])))
    report.check("every speaker name matches its role",
                 all(c["speaker"] == routine["roles"][c["role"]]["name"]
                     for c in manifest["clips"]))

    report.section("card clips")
    ids = sorted(int(s) for s in set(spoken))
    report.check("clip ids are contiguous", ids == list(range(ids[0], ids[-1] + 1)),
                 f"{ids[0]}–{ids[-1]}")
    # Every generated story clip on the cards uses 301..1728.
    story_ids = set()
    for folder in (ROOT / "build" / "story").iterdir():
        d = folder / "02"
        if d.is_dir():
            story_ids.update(int(p.stem) for p in d.glob("*.mp3") if p.stem.isdigit())
    story_ids.update(int(p.stem) for p in (ROOT / "build" / "story" / "02").glob("*.mp3")
                     if p.stem.isdigit())
    report.check("clip ids disjoint from all stories",
                 not (story_ids & set(ids)), str(sorted(story_ids & set(ids))))
    report.check("all duet mp3 files exist",
                 all((CLIPS / f"{s}.mp3").is_file() and
                     (CLIPS / f"{s}.mp3").stat().st_size > 1000 for s in spoken))
    report.check("all silent clones exist",
                 all((CLONES / c).is_file() for c in clone_files),
                 str(sorted(c for c in clone_files if not (CLONES / c).is_file())))


def check_silent_clones(report: Report, manifest: dict) -> None:
    report.section("silent clone bytes")
    clones = manifest.get("silent_clones", {})
    report.check("manifest lists the clones", len(clones) >= 6, str(len(clones)))
    for name, filename in sorted(clones.items()):
        src = FACTORY / f"{name}.sh"
        dst = CLONES / Path(filename).name
        if not (src.is_file() and dst.is_file()):
            report.check(f"{name}: source and clone exist", False)
            continue
        a, b = src.read_bytes(), dst.read_bytes()
        diffs = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        tags = [b[i:i + 2] for i in range(30, len(b), 32)
                if b[i:i + 2] not in KEEP_TAGS]
        label = f"{name}"
        report.check(f"{label}: 32-byte records, same length",
                     len(a) == len(b) and len(b) % 32 == 0)
        report.check(f"{label}: only tag bytes changed",
                     all(i % 32 in (30, 31) for i in diffs))
        report.check(f"{label}: no audio tags left", not tags,
                     str(sorted({t.hex() for t in tags})))
        report.check(f"{label}: did have an audio tag", len(diffs) >= 2,
                     f"{len(diffs)} bytes")


def check_two_sim_cores(report: Report, routine: dict) -> None:
    report.section("two cores in one event loop")
    a, b = K1("sim"), K1("sim")

    async def main():
        try:
            await asyncio.gather(a.connect(), b.connect())
            results = await asyncio.gather(
                a.core.i_routine(routine["beats"][0]["A"], gap=0.0),
                b.core.i_routine(routine["beats"][0]["B"], gap=0.0),
            )
            return results
        finally:
            await asyncio.gather(a.close(), b.close(), return_exceptions=True)

    results = asyncio.run(main())
    report.check("both cores executed beat 1 in parallel",
                 all(r["steps"] > 0 for r in results),
                 str([r["steps"] for r in results]))
    report.check("cores kept separate state",
                 a.core.bus is not b.core.bus and a.core is not b.core)


def check_dry_run(report: Report) -> None:
    report.section("runner CLI")
    proc = subprocess.run([sys.executable, str(RUNNER), "--dry-run"],
                          capture_output=True, text=True)
    report.check("--dry-run succeeds", proc.returncode == 0, proc.stderr.strip())
    report.check("--dry-run lists both roles",
                 "A=Lena" in proc.stdout and "B=Nikolaus" in proc.stdout)


def main() -> int:
    report = Report("two-robot duet")
    seconds = clip_seconds()
    routine = json.loads(ROUTINE.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    check_routine(report, routine, manifest, seconds)
    check_silent_clones(report, manifest)
    check_two_sim_cores(report, routine)
    check_dry_run(report)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
