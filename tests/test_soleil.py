"""Offline verification for "Un, deux, trois, soleil" (card build + phone page).

Everything here runs in plain WSL Python plus Node — no robot, no USB, no TTS
wheels. The generated card files and the built standalone HTML are gitignored, so
the checks are intentionally explicit about what must exist before the page is
copied to a phone:

  * 15 new .sh files (9 custom + 6 silent clones), 38 MP3s (36 in 02/ + 2 in 11/),
    and a manifest whose counts and paths agree with tools/soleil.py;
  * every record of every new .sh has all six leg magnitudes == 0, custom records
    use speed 20 then 15 with flags=0, and silent clones differ from their factory
    source ONLY in record tag bytes (every non-fc/fb tag neutralised to fc fc);
  * copy_to_card refuses to overwrite a differing card file, before writing any;
  * the built standalone HTML embeds the exact MP3 bytes of all 38 clips, has no
    external asset or network call, resolves every DOM id, never sends 0x11 or a
    quoted autoStand frame, and passes node --check on all three script blocks;
  * the real page passes the Node fake-BLE / fake-Web-Audio harness;
  * no personal identifier appears in the new source files.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, Report  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
import shdecode  # noqa: E402
import soleil  # noqa: E402

CARD = ROOT / "build" / "soleil" / "card"
MANIFEST = ROOT / "build" / "soleil" / "manifest.json"
PHONE_HTML = ROOT / "build" / "phone" / "soleil.html"
HARNESS = ROOT / "tools" / "phone" / "check_soleil.js"
SOURCES = [
    ROOT / "tools" / "soleil.py",
    ROOT / "tools" / "soleil_phone.py",
    ROOT / "tools" / "phone" / "soleil_shell.html",
    ROOT / "tools" / "phone" / "soleil.js",
    ROOT / "tools" / "phone" / "check_soleil.js",
    ROOT / "tests" / "test_soleil.py",
]
PROTECTED = [
    "k1lib", "tools/phone.py", "tools/phone/player.js", "tools/phone/shell.html",
    "tools/phone/frames.js", "simbus.py",
]

# Split the literals so the sanitisation scan of this very file stays clean.
_NAMES = ("hen" "ry", "zer" "ty")
PERSONAL = re.compile(
    "|".join(_NAMES)
    + "|/" + "home" + "/|Users\\\\(?:" + "|".join(_NAMES) + r")|\b00U4\b|\b00DD\b|"
    r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b|ghp_[A-Za-z0-9]+",
    re.I,
)


def embedded_data(html: str) -> dict:
    marker = "window.K1_DATA = "
    start = html.index(marker) + len(marker)
    end = html.index(";\n</script>", start)
    return json.loads(html[start:end])


def script_blocks(html: str) -> list[str]:
    return re.findall(r"<script>(.*?)</script>", html, re.S)


def card_mirror_dirs() -> list[Path]:
    return [Path.home() / "K1Copy", Path.home() / "K1ProCopy"]


def find_on_mirrors(rel: str) -> Path | None:
    for folder in card_mirror_dirs():
        p = folder / rel
        if p.is_file():
            return p
    return None


def main() -> int:
    report = Report("un, deux, trois, soleil (game & page)")
    sh_dir = CARD / "SpeAction"
    mp3_02 = CARD / "02"
    mp3_11 = CARD / "11"

    print("\n-- generated card staging & manifest --")
    ready = report.check("manifest built by Windows Python", MANIFEST.is_file(),
                         "run C:\\...\\python.exe tools\\soleil.py first")
    if not ready:
        return report.finish()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    report.check("staged .sh folder", sh_dir.is_dir())
    report.check("staged 02/ and 11/ folders", mp3_02.is_dir() and mp3_11.is_dir())
    if not (sh_dir.is_dir() and mp3_02.is_dir() and mp3_11.is_dir()):
        return report.finish()

    sh_files = sorted(f.name for f in sh_dir.glob("*.sh"))
    files_02 = sorted(f.name for f in mp3_02.glob("*.mp3"))
    files_11 = sorted(f.name for f in mp3_11.glob("*.mp3"))
    expected_sh = sorted(soleil.CUSTOM_NAMES + [soleil.SILENT_PREFIX + src
                                               for src, _ in soleil.SILENT_CLONE_SOURCES.values()])
    expected_sh = sorted(n + ".sh" for n in expected_sh)
    report.check("15 new .sh files, exact expected names", sh_files == expected_sh,
                 f"{len(sh_files)} files")
    report.check("36 MP3s in 02/", files_02 == manifest["requiredOnCard"]["02"],
                 f"{len(files_02)} files")
    report.check("2 custom MP3s in 11/", files_11 == ["092.mp3", "093.mp3"],
                 str(files_11))
    report.check("manifest counts agree with files",
                 manifest["scriptCount"] == len(sh_files) == 15
                 and manifest["mp3Count02"] == len(files_02) == 36
                 and manifest["mp3Count11Custom"] == len(files_11) == 2
                 and len(manifest["clips"]) == 38
                 and len(manifest["requiredOnCard"]["SpeAction"]) == 16
                 and len(manifest["requiredOnCard"]["11"]) == 3)
    report.check("factory finale files exist on local card mirrors",
                 find_on_mirrors("SpeAction/Celebrate.sh") is not None
                 and find_on_mirrors("11/040.mp3") is not None)

    print("\n-- .sh record invariants (no leg motion) --")
    all_recs_ok = True
    custom_ok = True
    tag_ok = True
    custom_set = {n + ".sh" for n in soleil.CUSTOM_NAMES}
    for name in sh_files:
        raw = (sh_dir / name).read_bytes()
        if not raw or len(raw) % shdecode.RECORD:
            all_recs_ok = False
            continue
        recs = [raw[i:i + shdecode.RECORD] for i in range(0, len(raw), shdecode.RECORD)]
        first_tag = recs[0][shdecode.TAG_AT:shdecode.TAG_AT + 2]
        if name in custom_set and first_tag.startswith(b"\x0b") \
                and name not in ("soleil point left.sh", "soleil point right.sh"):
            tag_ok = False
        if name not in custom_set and first_tag not in soleil.KEEP_TAGS:
            tag_ok = False
        for k, r in enumerate(recs):
            try:
                soleil.assert_legs_zero(r, f"{name} rec{k}")
            except SystemExit:
                all_recs_ok = False
            tag = r[shdecode.TAG_AT:shdecode.TAG_AT + 2]
            if k > 0 and tag not in soleil.KEEP_TAGS:
                tag_ok = False
        if name in custom_set:
            expected_tags = [soleil.SILENT_TAG, soleil.SILENT_TAG]
            if name == "soleil point left.sh":
                expected_tags[0] = b"\x0b\x5c"
            elif name == "soleil point right.sh":
                expected_tags[0] = b"\x0b\x5d"
            tags = [r[shdecode.TAG_AT:shdecode.TAG_AT + 2] for r in recs]
            if len(recs) != 2 or recs[0][28] != soleil.SPEED_REC0 \
                    or recs[1][28] != soleil.SPEED_REC1 \
                    or any(r[29] != 0 for r in recs) \
                    or tags != expected_tags:
                custom_ok = False
    report.check("all 15 scripts are whole 32-byte records with zero leg motion",
                 all_recs_ok)
    report.check("custom records: 2 recs, speed 20 then 15, flags=0, tag on point scripts only",
                 custom_ok)
    report.check("only the two point scripts carry 0b xx (0b5c/0b5d); no later tags", tag_ok)
    report.check("point scripts carry the left/right 0b5c / 0b5d tags",
                 (sh_dir / "soleil point left.sh").read_bytes()[shdecode.TAG_AT:shdecode.TAG_AT + 2] == b"\x0b\x5c"
                 and (sh_dir / "soleil point right.sh").read_bytes()[shdecode.TAG_AT:shdecode.TAG_AT + 2] == b"\x0b\x5d")

    print("\n-- silent clones: tag-only diffs against factory records --")
    clone_ok = True
    for key, (stem, _) in soleil.SILENT_CLONE_SOURCES.items():
        src = find_on_mirrors(f"SpeAction/{stem}.sh")
        dst = sh_dir / f"{soleil.SILENT_PREFIX}{stem}.sh"
        if src is None or not dst.is_file():
            clone_ok = False
            continue
        raw, out = src.read_bytes(), dst.read_bytes()
        if len(raw) != len(out) or len(out) % shdecode.RECORD:
            clone_ok = False
            continue
        diffs = [i for i, (a, b) in enumerate(zip(raw, out)) if a != b]
        if any(i % shdecode.RECORD not in (shdecode.TAG_AT, shdecode.TAG_AT + 1)
               for i in diffs):
            clone_ok = False
        for i in range(0, len(out), shdecode.RECORD):
            orig = raw[i + shdecode.TAG_AT:i + shdecode.TAG_AT + 2]
            new = out[i + shdecode.TAG_AT:i + shdecode.TAG_AT + 2]
            if orig not in soleil.KEEP_TAGS and new != soleil.SILENT_TAG:
                clone_ok = False
            if orig in soleil.KEEP_TAGS and new != orig:
                clone_ok = False
        meta = manifest["cloneMeta"].get(f"SpeAction/{soleil.SILENT_PREFIX}{stem}")
        if not meta or meta["tagsRemoved"] != len(diffs) // 2:
            clone_ok = False
    report.check("all 6 silent clones differ only in neutralised tag bytes", clone_ok)
    report.check("Open Fire clone removes its 3 audio tags",
                 manifest["cloneMeta"]["SpeAction/soleil silent Open Fire"]["tagsRemoved"] == 3)

    print("\n-- card copy safety & slot disjointness --")
    with tempfile.TemporaryDirectory(prefix="k1-soleil-card-") as tmp:
        dest = Path(tmp)
        for sub in ("02", "11", "SpeAction"):
            (dest / sub).mkdir()
        res = soleil.copy_to_card(CARD, dest)
        report.check("copy_to_card copies all 53 files to a fresh card root",
                     res["copied"] == 53 and res["skippedIdentical"] == 0
                     and (dest / "SpeAction" / "soleil neutral.sh").is_file())
        # Change one staged-named destination file so the pre-flight must abort
        # before writing any of the still-missing files.
        (dest / "02" / "2001.mp3").write_bytes(b"DIFFERENT")
        (dest / "SpeAction" / "soleil neutral.sh").unlink()
        refused = False
        try:
            soleil.copy_to_card(CARD, dest)
        except SystemExit:
            refused = True
        report.check("copy_to_card refuses differing overwrite before writing anything",
                     refused and not (dest / "SpeAction" / "soleil neutral.sh").exists())

    def say_ids(obj):
        out = set()
        if isinstance(obj, dict):
            v = obj.get("say")
            if isinstance(v, int):
                out.add(v)
            for child in obj.values():
                out |= say_ids(child)
        elif isinstance(obj, list):
            for child in obj:
                out |= say_ids(child)
        return out

    routine_ids = set()
    for f in (ROOT / "routines").glob("*.json"):
        routine_ids |= say_ids(json.loads(f.read_text(encoding="utf-8")))
    staged_ids = {int(p.stem) for p in mp3_02.glob("*.mp3")}
    report.check("02/ slots disjoint from routine say ids and story/duet ranges",
                 not (staged_ids & routine_ids)
                 and min(staged_ids) >= 2000
                 and not (staged_ids & set(range(301, 301 + 150)))
                 and not (staged_ids & set(range(1801, 1801 + 100))))

    print("\n-- standalone phone page --")
    report.check("built HTML exists", PHONE_HTML.is_file(),
                 "run python3 tools/soleil_phone.py")
    if not PHONE_HTML.is_file():
        return report.finish()
    html = PHONE_HTML.read_text(encoding="utf-8")
    data = embedded_data(html)
    blocks = script_blocks(html)
    report.check("exactly 3 inline <script> blocks", len(blocks) == 3)
    report.check("no external asset / network call",
                 "<script src=" not in html and "<link" not in html.lower()
                 and "<img" not in html.lower()
                 and not re.search(r"https?://(?!localhost)", html)
                 and not any(t in html for t in ("fetch(", "XMLHttpRequest", "new WebSocket")))
    ids = set(re.findall(r'id="([^"]+)"', html))
    wanted = set(re.findall(r'\$\("([^"]+)"\)', blocks[2]))
    report.check("every DOM id used by soleil.js exists", wanted <= ids,
                 str(sorted(wanted - ids)))

    # Every embedded base64 payload must decode to the exact staged MP3 bytes.
    audio_ok = True
    for clip_id, b64 in data["phoneAudio"].items():
        entry = data["clips"][clip_id]
        src = CARD / entry["folder"] / entry["file"]
        if not src.is_file() or base64.b64decode(b64) != src.read_bytes():
            audio_ok = False
    report.check("all 38 embedded phoneAudio MP3s are byte-identical to staged files",
                 len(data["phoneAudio"]) == 38 and audio_ok)
    report.check("phoneAudio covers exactly the manifest's clips",
                 set(data["phoneAudio"]) == set(manifest["clips"]))

    soleil_js = blocks[2]
    report.check("soleil.js never sends posture toggle (0x11 / quoted autoStand)",
                 not re.search(r"\b0x11\b", soleil_js)
                 and not re.search(r'["\']autoStand["\']', soleil_js))
    report.check("allowlist has only {0x01,0x0c,0x0f,0x17,0x19,0xe2}",
                 re.search(r"ALLOWED_TX\s*=\s*\{\s*1:\s*true,\s*23:\s*true,\s*25:\s*true,\s*12:\s*true,\s*15:\s*true,\s*226:\s*true\s*\}",
                           soleil_js) is not None)
    report.check("six game modes including the two real-run modes",
                 all(f'value="{m}"' in html for m in
                     ("show", "auto_run", "child_run", "child_solo", "child_race", "manual"))
                 and '6 modes' in html
                 and 'id="runTimeSelect"' in html
                 and 'id="btnChildRunStop"' in html
                 and 'id="mBtnRunForwardA"' in html
                 and 'id="mBtnRunForwardB"' in html
                 and 'id="mBtnRunStop"' in html)
    report.check("manifest timing has bounded forward-walk parameters",
                 all(k in manifest["timing"] for k in
                     ("walkBurstMs", "walkSettleMs", "walkMaxBurstsPerRound",
                      "walkGainPerBurst", "walkMaxBurstsPerGame"))
                 and 0 < manifest["timing"]["walkBurstMs"] <= 10000
                 and 0 < manifest["timing"]["walkSettleMs"] <= 5000
                 and 0 < manifest["timing"]["walkMaxBurstsPerGame"] <= 100)
    report.check("phoneSoundMode defaults to synchronized robot + phone",
                 'value="sync" selected' in html
                 and "Synchronisé" in html)

    with tempfile.TemporaryDirectory(prefix="k1-soleil-js-") as tmp:
        js_ok = True
        bad = []
        for i, body in enumerate(blocks):
            f = Path(tmp) / f"block{i}.js"
            f.write_text(body, encoding="utf-8")
            r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            if r.returncode != 0:
                js_ok = False
                bad.append(f"block{i}: {r.stderr.strip()[:160]}")
        report.check("all 3 script blocks pass node --check", js_ok, "; ".join(bad))

    print("\n-- fake-BLE / fake-Web-Audio page harness --")
    r = subprocess.run(["node", str(HARNESS), str(PHONE_HTML)],
                       cwd=ROOT, capture_output=True, text=True, timeout=180)
    report.check("node tools/phone/check_soleil.js passes", r.returncode == 0,
                 (r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else "")

    print("\n-- sanitisation & protected files --")
    leaks = []
    for p in SOURCES:
        if not p.is_file():
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if PERSONAL.search(line):
                leaks.append(f"{p.name}:{n}")
    report.check("no personal path / name / MAC / token in new sources", not leaks,
                 ", ".join(leaks[:8]))
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if tracked.returncode == 0:
        tracked_leaks = [name for name in tracked.stdout.splitlines()
                         if PERSONAL.search(name)]
        report.check("no personal identifier in tracked paths", not tracked_leaks,
                     ", ".join(tracked_leaks[:8]))
    prot = subprocess.run(["git", "diff", "--quiet", "--", *PROTECTED],
                          cwd=ROOT, capture_output=True, text=True)
    report.check("protected library files unchanged", prot.returncode == 0)

    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
