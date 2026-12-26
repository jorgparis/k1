"""Build a two-robot German Christmas duet.

Two K1s side by side, each with its own part: Lena (de-DE-KatjaNeural, role A)
and Nikolaus (de-DE-ConradNeural, role B). One beat is a pair of ordinary step
lists - one per robot - that the runner (`tools/duet_run.py`) starts at the same
time and waits out together. So a line from one robot can play while the other
gestures, and both can speak in unison at the end.

Every movement is a byte-identical copy of a factory `.sh` script; nothing new is
invented for the joints. Because the firmware plays the audio tag embedded in a
movement script, any move that overlaps the *other* robot's speech uses a silent
clone: same trajectory, all audio tags neutralised to `fc fc`. Moves in beats
where nobody speaks keep the factory sound effects. Speech clips live in
`02/1801+` (clear of every existing story's range) and are generated for both
roles so either physical robot can play either part.

    python tools/duet.py                 # build clips, silent clones + routine
    python tools/duet.py --copy D:\\      # then copy both to D:\\02 and D:\\SpeAction
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT / ".audio-libs"))

import story as st  # noqa: E402

BUILD = ROOT / "build" / "duet"
WORK = BUILD / "_work"
CARD_DIR = BUILD / "02"
CLONE_DIR = BUILD / "SpeAction"
ROUTINE = ROOT / "routines" / "duet_weihnachten.json"
MANIFEST = BUILD / "manifest.json"
PREVIEW = BUILD / "preview.mp3"
FIRST_ID = 1801
SILENT_PREFIX = "duet silent "
KEEP_TAGS = (b"\xfc\xfc", b"\xfb\xfb")

# role -> (name, edge voice, rate)
ROLES = {
    "A": ("Lena", "de-DE-KatjaNeural", 0),
    "B": ("Nikolaus", "de-DE-ConradNeural", 0),
}

# The duet. Each beat has steps for "A", "B" or "both" (expanded to both
# robots). Items are ("say", text), ("action", factory name),
# ("silent", factory name), ("actionPath", card script) or ("wait", seconds).
# A "silent" item is a byte-identical clone of the factory script with every
# audio tag neutralised, used whenever the *other* robot is speaking in that
# beat. Within one robot's list a `say` is always followed by its own measured
# `wait`, so the firmware never cancels the clip by starting a stunt on that
# same robot.
SCRIPT: list[dict[str, list[tuple]]] = [
    {"both": [("action", "Say Hello")]},

    {"A": [("say", "Hallo! Ich bin Lena, der Weihnachtshelfer.")],
     "B": [("actionPath", "SpeAction/look left")]},
    {"B": [("say", "Und ich bin Nikolaus. Schön, dass du da bist, Lena.")],
     "A": [("actionPath", "SpeAction/look right")]},

    {"A": [("say", "Ich habe die Lichter geprüft. Eins, zwei, drei: alle an!")],
     "B": [("silent", "Appreciation")]},
    {"B": [("say", "Wunderbar. Und wie sieht es mit den Geschenken aus?")],
     "A": [("silent", "Swing Arms")]},

    {"A": [("say", "Ich habe sie gezählt. Sechsundzwanzig Stück. Aber eins fehlt!")],
     "B": [("silent", "Crazy")]},
    {"B": [("say", "Eins fehlt? Das darf nicht sein. Wo kann es nur stecken?")],
     "A": [("actionPath", "SpeAction/look left")]},

    {"A": [("say", "Warte mal ... unter dem Baum bewegt sich etwas.")],
     "B": [("wait", 0.4), ("actionPath", "SpeAction/look left")]},
    {"B": [("say", "Das ist der kleine Tannenbaum selbst! Er wackelt vor Freude.")],
     "A": [("silent", "Wave Hands")]},

    {"A": [("say", "Dann ist also doch alles da. Frohe Weihnachten, Nikolaus!")],
     "B": [("silent", "Celebrate")]},
    {"both": [("action", "Wave Hands")]},

    {"B": [("say", "Frohe Weihnachten, Lena. Und danke für deine Hilfe.")],
     "A": [("silent", "Appreciation")]},
    {"A": [("say", "Ich habe noch eine Überraschung: ein Lied für alle!")],
     "B": [("silent", "Cross Arms")]},
    {"both": [("action", "Swing Arms")]},

    {"B": [("say", "Sollen wir es jetzt gemeinsam sagen? Eins, zwei, drei!")],
     "A": [("actionPath", "SpeAction/look right")]},
    {"both": [("say", "Frohe Weihnachten!")]},
    {"both": [("action", "Celebrate")]},
]


def silent_path(name: str) -> str:
    return f"SpeAction/{SILENT_PREFIX}{name}"


def source_script(name: str) -> Path:
    assert name in st.spec.actions(), f"unknown factory action {name!r}"
    # build/xmas/action holds byte-identical copies of the factory trajectories
    # used by the Christmas shows, so silent clones can be built without a card.
    for folder in (ROOT / "build" / "xmas" / "action",
                   ROOT / "ProAction", ROOT / "SpeAction", ROOT / "Action"):
        for spelling in (name, name.lower()):
            p = folder / f"{spelling}.sh"
            if p.is_file():
                return p
    raise SystemExit(f"no factory script found for {name!r}")


def make_silent_clone(name: str) -> tuple[str, int]:
    """Copy a factory script, neutralising only its audio tag bytes.

    Returns the card path and the number of audio tags removed.
    """
    src = source_script(name)
    raw = src.read_bytes()
    if not raw or len(raw) % 32:
        raise SystemExit(f"{src}: not a whole number of 32-byte records")
    out = bytearray(raw)
    removed = 0
    for i in range(0, len(out), 32):
        tag = bytes(out[i + 30:i + 32])
        if tag not in KEEP_TAGS:
            out[i + 30:i + 32] = b"\xfc\xfc"
            removed += 1
    # Only tag bytes may differ; servo, speed and flag bytes stay factory.
    diffs = [j for j, (a, b) in enumerate(zip(raw, out)) if a != b]
    if any(j % 32 not in (30, 31) for j in diffs):
        raise SystemExit(f"{name}: non-tag byte changed")
    CLONE_DIR.mkdir(parents=True, exist_ok=True)
    dest = CLONE_DIR / f"{SILENT_PREFIX}{name}.sh"
    dest.write_bytes(bytes(out))
    return silent_path(name), removed


def build(copy_to: Path | None = None) -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    observed = st.measured_actions()

    beats: list[dict[str, list[dict]]] = []
    clips: list[dict] = []
    clones: dict[str, int] = {}
    next_id = FIRST_ID
    preview: list[list[float]] = []

    for beat_no, beat in enumerate(SCRIPT, 1):
        out: dict[str, list[dict]] = {"A": [], "B": []}
        for target, items in beat.items():
            roles = ("A", "B") if target == "both" else (target,)
            assert target in ("A", "B", "both"), f"beat {beat_no}: bad target {target}"
            for role in roles:
                _, voice, rate = ROLES[role]
                for item in items:
                    kind = item[0]
                    if kind == "say":
                        text = item[1]
                        wav = WORK / f"_duet_{next_id}_{role}.wav"
                        st.say_edge(text, wav, voice, rate)
                        samples = st.normalize(st.trim(st.read_wav(wav)))
                        stem = str(next_id)
                        st.write_mp3(CARD_DIR / f"{stem}.mp3", samples)
                        duration = len(samples) / st.RATE_HZ + st.PAD_S
                        out[role].append({"speak": f"02/{stem}"})
                        out[role].append({"wait": round(duration, 2)})
                        clips.append({"id": stem, "role": role,
                                      "speaker": ROLES[role][0], "text": text,
                                      "seconds": round(duration, 2)})
                        # Local preview: one track per role, lines in beat order.
                        while len(preview) <= {"A": 0, "B": 1}[role]:
                            preview.append([])
                        gap = [0.0] * int(0.4 * st.RATE_HZ)
                        preview[{"A": 0, "B": 1}[role]] += gap + samples + gap
                        next_id += 1
                    elif kind in ("action", "silent"):
                        name = item[1]
                        duration, _ = st.clock_for(name, observed)
                        grace = round(duration + st.GRACE_S, 1)
                        if kind == "action":
                            out[role].append({"action": name, "grace": grace})
                        else:
                            path, removed = make_silent_clone(name)
                            clones[name] = removed
                            out[role].append({"actionPath": path, "grace": grace})
                    elif kind == "actionPath":
                        path = item[1]
                        duration, _ = st.clock_for(path, observed)
                        out[role].append({"actionPath": path,
                                          "grace": round(duration + st.GRACE_S, 1)})
                    elif kind == "wait":
                        out[role].append({"wait": round(float(item[1]), 2)})
                    else:
                        raise SystemExit(f"beat {beat_no}: unknown item {item!r}")
        beats.append(out)

    routine = {
        "name": "duet_weihnachten",
        "description": "Zwei Roboter, ein Weihnachtsabend: Lena (A, Katja) und "
                       "Nikolaus (B, Conrad) erzählen abwechselnd, gestikulieren "
                       "gemeinsam und sagen am Ende im Chor Frohe Weihnachten. "
                       "Nur Werkstatt-Bewegungen, stille Klone während der "
                       "Rede des anderen Roboters und die geprüften stillen Blicke.",
        "roles": {r: {"name": v[0], "voice": v[1]} for r, v in ROLES.items()},
        "beats": beats,
    }
    ROUTINE.write_text(json.dumps(routine, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")

    total = sum(max((sum(float(s.get("wait", 0)) for s in b[r])
                     for r in ROLES), default=0.0) for b in beats)
    MANIFEST.write_text(json.dumps({
        "clips": clips,
        "clip_range": f"{FIRST_ID}–{next_id - 1}",
        "beats": len(beats),
        "silent_clones": {k: f"{silent_path(k)}.sh" for k in sorted(clones)},
        "estimated_seconds": round(total, 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for r, samples in zip(ROLES, preview):
        st.write_mp3(PREVIEW if r == "A" else BUILD / "preview_b.mp3",
                     st.normalize(samples))

    print(f"{len(clips)} speech clips -> {CARD_DIR.relative_to(ROOT)}  "
          f"({FIRST_ID}–{next_id - 1})")
    print(f"{len(clones)} silent clones -> {CLONE_DIR.relative_to(ROOT)}  "
          f"({', '.join(f'{k}:-{n}' for k, n in sorted(clones.items()))})")
    print(f"routine          -> {ROUTINE.relative_to(ROOT)}  "
          f"({len(beats)} beats, ~{total:.1f}s)")
    print(f"previews         -> {PREVIEW.relative_to(ROOT)}, "
          f"{(BUILD / 'preview_b.mp3').relative_to(ROOT)}")

    if copy_to is not None:
        dest_mp3 = Path(copy_to) / "02"
        dest_sh = Path(copy_to) / "SpeAction"
        if not (dest_mp3.is_dir() and dest_sh.is_dir()):
            raise SystemExit(f"{copy_to} does not look like a mounted K1 card "
                             f"(need 02/ and SpeAction/)")
        fs = sorted(CARD_DIR.glob("*.mp3"))
        for f in fs:
            shutil.copy2(f, dest_mp3 / f.name)
        ss = sorted(CLONE_DIR.glob("*.sh"))
        for f in ss:
            shutil.copy2(f, dest_sh / f.name)
        print(f"copied {len(fs)} files to {dest_mp3}, {len(ss)} files to {dest_sh}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--copy", metavar="PATH",
                    help="also copy build/duet/02/*.mp3 and build/duet/SpeAction/*.sh "
                         "to PATH (the SD card)")
    args = ap.parse_args()
    return build(Path(args.copy) if args.copy else None)


if __name__ == "__main__":
    raise SystemExit(main())
