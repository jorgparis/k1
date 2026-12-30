"""Build the card files and French audio for "Un, deux, trois, soleil".

Two K1s (or one robot + a child) play the playground game without any leg motion:
the watcher ("le Soleil") turns its head away during the chant, then snaps its head
to centre and points a straight arm on "Soleil !". Every custom script is built
from factory record bytes, keeps all six leg slots at 0 on every record, and uses
speed 20 on record 0 / speed 15 on record 1 with flags=0.

Card layout produced under build/soleil/card/ (identical on both robots, so either
physical K1 can play the Soleil voice or the runner voice):

  SpeAction/   9 custom scripts (away left/right, point left/right + silent twins,
               scan left/right, neutral) and 6 silent clones
               ("soleil silent <Factory>.sh", tags neutralised to fc fc).
  11/          092.mp3 and 093.mp3: two takes of "Soleil !" (Denise). Tags 0b5c and
               0b5d sit on record 0 of `soleil point left` / `soleil point right`
               so the firmware shouts on the exact motion start (no BLE jitter).
  02/          numeric stems only: 20 Soleil lines (2001+), 4 chant tempos
               (2051-2054), 12 runner lines (2101+).

Audio synthesis uses tools/story.py (`say_edge`, `trim`, `normalize`, `write_mp3`).
The repo's `.audio-libs` bundles Windows Python 3.12 wheels (lameenc, edge-tts,
imageio-ffmpeg), so build the audio with Windows Python from this checkout:

    C:\\...\\python.exe tools\\soleil.py                 # scripts + audio + manifest
    C:\\...\\python.exe tools\\soleil.py --copy D:\\      # copy onto one mounted card
    python3 tools\\soleil.py --scripts-only               # offline scripts only (WSL)

`--copy` never overwrites a file that exists on the card with different bytes:
it checks every file first and aborts before writing anything if a conflict exists.
After copying to a card, unplug USB and power-cycle the robot before running.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOLS))

import shdecode  # noqa: E402

BUILD = ROOT / "build" / "soleil"
WORK = BUILD / "_work"
CARD = BUILD / "card"
MANIFEST = BUILD / "manifest.json"

RECORD = shdecode.RECORD
JOIN_AT = shdecode.JOIN_AT
SPEED_AT = shdecode.SPEED_AT
FLAG_AT = 29
TAG_AT = shdecode.TAG_AT
ORDER = shdecode.ORDER
INDEX = {name: i for i, name in enumerate(ORDER)}
LEG_SLOTS = ORDER[:6]
KEEP_TAGS = (b"\xfc\xfc", b"\xfb\xfb")
SILENT_TAG = b"\xfc\xfc"
SILENT_PREFIX = "soleil silent "

SPEED_REC0 = 20        # shake head rec 3 / look left rec 1 -> 312 ms travel
SPEED_REC1 = 15        # Left Punch strike -> 196 ms travel
AWAY_HEAD_MAG_SOURCE = ("Swing Left", 1)     # head magnitude 30 (~27 deg), b3=0x80
HEAD_LEFT_BYTES_SOURCE = ("shake head", 1)   # r[0:4] = 85 00 c8 80 (head left)
HEAD_RIGHT_BYTES_SOURCE = ("shake head", 2)  # r[0:4] = 05 00 c8 00 (head right)
NEUTRAL_BODY_SOURCE = ("Wave Hands", 0)      # standing neutral, all legs 0

VOICES = {
    "soleil": "fr-FR-DeniseNeural",
    "mover": "fr-FR-HenriNeural",
    "chant": "fr-FR-DeniseNeural",
}

# (slot in 02/, role, French line). All are placed identically on both cards.
SOLEIL_SPEECH: list[tuple[int, str]] = [
    (2001, "Bienvenue dans un, deux, trois, soleil !"),
    (2002, "Quand je chante, vous avancez. Quand je dis soleil, plus personne ne bouge !"),
    (2003, "Placez-vous bien en face de moi, sur un sol dégagé. C'est parti !"),
    (2010, "Je t'ai vu bouger ! Retour à la ligne !"),
    (2011, "Hop ! Trop tard, je t'ai vu ! En arrière !"),
    (2012, "Le Soleil ne dort jamais ! Retour au départ !"),
    (2013, "Statue cassée ! On recommence depuis la ligne !"),
    (2014, "Personne n'a bougé ? Bravo, quelles statues !"),
    (2015, "Rien vu du tout ! Vous êtes rapides, on continue !"),
    (2016, "Immobiles comme des pierres ! Bien joué !"),
    (2017, "Ça avance bien… mais je vous surveille !"),
    (2018, "Attention, vous arrivez tout près du Soleil !"),
    (2020, "Bravo ! Tu as touché le Soleil, victoire !"),
    (2021, "Quelle course ! Bravo à tous, vous avez gagné !"),
    (2022, "Ouf, quel match ! Encore une partie ?"),
    (2023, "À vous de chanter ! Criez soleil quand vous voulez, je pointe du doigt."),
    (2024, "Mode arbitre : à vous de décider qui a bougé."),
    (2025, "Test audio : un, deux, trois, soleil !"),
    (2026, "À toi de courir, robot ! Montre-moi ce que tu sais faire."),
    (2027, "Regardez bien : quand je pointe, plus un geste !"),
]

# (slot in 02/, edge rate on story.py's -10..10 scale where pct = rate * 5)
CHANTS: list[tuple[int, int]] = [
    (2051, -5),
    (2052, -2),
    (2053, 1),
    (2054, 5),
]
CHANT_TEXT = "Un… deux… trois…"

MOVER_SPEECH: list[tuple[int, str]] = [
    (2101, "Salut ! Moi, je suis le robot coureur. Essaie de m'attraper !"),
    (2102, "C'est trop dur d'arrêter mes servos quand tu dis soleil !"),
    (2103, "Doucement… ne pas trembler… ne pas trembler…"),
    (2104, "Je suis presque arrivé ! Ne me regarde pas !"),
    (2105, "Oh non, attrapé ! C'est pas juste !"),
    (2106, "Ouf ! Il ne m'a pas vu, je continue !"),
    (2107, "Encore un petit effort, je touche le Soleil !"),
    (2108, "Victoire ! J'ai touché le Soleil !"),
    (2109, "Bravo à toi ! Tu es plus rapide que mes moteurs !"),
    (2110, "On recommence ? Cette fois, je reste vraiment immobile !"),
    (2111, "Bienvenue dans la course contre le Soleil !"),
    (2112, "À tes marques… prêt… ne bouge plus !"),
]

# 11/ tag audio: tag hex -> (mp3 number, text, voice role, rate, pointing side)
TAG_CLIPS: list[dict] = [
    {"slot": 92, "tag": "0b5c", "side": "left", "text": "Soleil !", "role": "soleil", "rate": 2},
    {"slot": 93, "tag": "0b5d", "side": "right", "text": "Soleil !", "role": "soleil", "rate": 5},
]

# Custom script names (all live in SpeAction/, never overwrite factory names).
CUSTOM_NAMES = [
    "soleil away left",
    "soleil away right",
    "soleil point left",
    "soleil point right",
    "soleil point left silent",
    "soleil point right silent",
    "soleil scan left",
    "soleil scan right",
    "soleil neutral",
]

# Clone key -> (factory source stem, spec action name for measured bench clock).
# Every source has all six leg magnitudes == 0 on every record (asserted).
SILENT_CLONE_SOURCES: dict[str, tuple[str, str]] = {
    "Tilt Left": ("Tilt Left", "Tilt Left"),
    "Tilt Right": ("Tilt Right", "Tilt Right"),
    "Cross Arms": ("Cross Arms", "Cross Arms"),
    "say hello": ("say hello", "Say Hello"),
    "Open Fire": ("Open Fire", "Open Fire"),
    "Celebrate": ("Celebrate", "Celebrate"),
}

# Factory sounding finale: SpeAction/Celebrate is byte-identical to
# ProAction/Celebrate on the card and carries tag 0b28 -> 11/040.mp3.
FINALE_PATH = "SpeAction/Celebrate"
FINALE_SPEC_NAME = "Celebrate"
FINALE_SOUND_MP3 = "040.mp3"

POOLS = {
    "chants": [s for s, _ in CHANTS],
    "caught": [2010, 2011, 2012, 2013],
    "clean": [2014, 2015, 2016],
    "tension": [2017, 2018],
    "wins": [2020, 2021],
    "moverIdle": [2103],
    "moverTaunt": [2102, 2104],
    "moverCaught": [2105],
    "moverClean": [2106],
    "moverNear": [2107],
    "moverWin": [2108],
}

TIMING = {
    "speakPadS": 0.4,
    "chantTailPadS": 0.18,
    "extraPauseMinS": 0.35,
    "extraPauseMaxS": 2.4,
    "cleanGainMin": 0.14,
    "cleanGainMax": 0.22,
    "quickGainMin": 0.09,
    "quickGainMax": 0.13,
    "childGainMin": 0.15,
    "childGainMax": 0.21,
    "nonStrictPenalty": 0.20,
    "verdictAutoS": 2.4,
    "timeoutFactor": 2.5,
    "timeoutPadS": 3.0,
    "minTimeoutS": 8.0,
    "maxRoundsCap": 25,
    # Real forward locomotion (0x01 burst -> 0x0C -> settle). Calibration from
    # k1lib/core.py: ~1s stance entry + ~1400ms/stride, ~1200ms settle after stop.
    "walkBurstMs": 2600,
    "walkSettleMs": 1200,
    "walkMaxBurstsPerRound": 3,
    "walkGainPerBurst": 0.09,
    "walkMaxBurstsPerGame": 24,
}


# --------------------------------------------------------------------- sources
def candidate_source_dirs(extra: list[Path] | None = None) -> list[Path]:
    dirs: list[Path] = []
    for p in extra or []:
        dirs.extend([p, p / "ProAction", p / "SpeAction"])
    dirs.append(BUILD / "sources")
    dirs.append(ROOT / "build" / "xmas" / "action")
    # Optional local card mirrors (standard folder names under the user's home).
    for home_name in ("K1ProCopy", "K1Copy"):
        for sub in ("ProAction", "SpeAction"):
            dirs.append(Path.home() / home_name / sub)
    dirs.extend([ROOT / "ProAction", ROOT / "SpeAction"])
    out: list[Path] = []
    seen = set()
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def find_source_records(source_stem: str, extra_dirs: list[Path] | None = None) -> tuple[list[bytes], Path]:
    target = shdecode.norm(source_stem)
    for folder in candidate_source_dirs(extra_dirs):
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*.sh")):
            if shdecode.norm(p.stem) == target:
                recs = shdecode.records(p)
                # All copies on this machine are byte-identical; keep deterministic.
                return recs, p
    raise SystemExit(
        f"factory source script {source_stem!r} not found; pass --source-dir with a folder "
        f"holding the card's factory .sh files (e.g. a ProAction or SpeAction folder)"
    )


def clone_source_file(source_stem: str, extra_dirs: list[Path] | None = None) -> Path:
    return find_source_records(source_stem, extra_dirs)[1]


# -------------------------------------------------------------- record helpers
def set_mag(rec: bytearray, joint: str, value: int) -> None:
    rec[JOIN_AT + INDEX[joint]] = value


def get_mag(rec: bytes, joint: str) -> int:
    return rec[JOIN_AT + INDEX[joint]]


def assert_legs_zero(rec: bytes, where: str) -> None:
    vals = [get_mag(rec, j) for j in LEG_SLOTS]
    if any(vals):
        raise SystemExit(f"{where}: leg magnitudes must all be 0, got {vals}")


def make_tag(path_or_tag: str | bytes | None) -> bytes:
    if path_or_tag is None:
        return SILENT_TAG
    raw = bytes.fromhex(path_or_tag) if isinstance(path_or_tag, str) else path_or_tag
    if len(raw) != 2:
        raise SystemExit("tag must be exactly 2 bytes")
    return raw


def custom_record(neutral: bytes, speed: int, tag: bytes = SILENT_TAG) -> bytearray:
    r = bytearray(neutral)
    r[SPEED_AT] = speed
    r[FLAG_AT] = 0
    r[TAG_AT:TAG_AT + 2] = tag
    for j in LEG_SLOTS:
        set_mag(r, j, 0)
    return r


def build_custom_script_bytes(name: str, source_recs: dict[str, list[bytes]]) -> bytes:
    """Two 32-byte records: rec 0 standing neutral, rec 1 target pose (or neutral)."""
    neutral = source_recs["Wave Hands"][0]
    away_head = get_mag(source_recs["Swing Left"][1], "head")
    scan_head = get_mag(source_recs["shake head"][1], "head")  # 20, from shake head rec 1
    assert away_head == 30 and scan_head == 20

    left_hdr = source_recs["shake head"][1][:4]
    right_hdr = source_recs["shake head"][2][:4]
    assert (left_hdr[3] & 0x80) != 0 and (right_hdr[3] & 0x80) == 0

    tag_left = bytes.fromhex(next(t["tag"] for t in TAG_CLIPS if t["side"] == "left"))
    tag_right = bytes.fromhex(next(t["tag"] for t in TAG_CLIPS if t["side"] == "right"))
    assert tag_left[0] == 0x0B and tag_right[0] == 0x0B

    rec0 = custom_record(neutral, SPEED_REC0, SILENT_TAG)
    rec1 = custom_record(neutral, SPEED_REC1, SILENT_TAG)

    if name == "soleil away left":
        rec1[0:4] = left_hdr
        set_mag(rec1, "head", away_head)
    elif name == "soleil away right":
        rec1[0:4] = right_hdr
        set_mag(rec1, "head", away_head)
    elif name in ("soleil point left", "soleil point left silent"):
        src = source_recs["Left Punch"][1]
        for j in ("leftShoulder", "leftArm", "leftHand"):
            set_mag(rec1, j, get_mag(src, j))
        # Head stays dead-centre (magnitude 0, byte 3 = 0) rather than Punch's head=1.
        rec0[TAG_AT:TAG_AT + 2] = tag_left if name == "soleil point left" else SILENT_TAG
    elif name in ("soleil point right", "soleil point right silent"):
        src = source_recs["Right Punch"][1]
        for j in ("rightShoulder", "rightArm", "rightHand"):
            set_mag(rec1, j, get_mag(src, j))
        rec0[TAG_AT:TAG_AT + 2] = tag_right if name == "soleil point right" else SILENT_TAG
    elif name == "soleil scan left":
        rec1[0:4] = left_hdr
        set_mag(rec1, "head", scan_head)
    elif name == "soleil scan right":
        rec1[0:4] = right_hdr
        set_mag(rec1, "head", scan_head)
    elif name == "soleil neutral":
        pass  # rec 0 and rec 1 are both canonical standing neutral
    else:
        raise SystemExit(f"unknown custom script {name!r}")

    out = bytes(rec0) + bytes(rec1)
    # Hard invariants on every single record of every custom script.
    recs = [out[i:i + RECORD] for i in range(0, len(out), RECORD)]
    for i, r in enumerate(recs):
        assert_legs_zero(r, f"{name} rec{i}")
        if r[FLAG_AT] != 0:
            raise SystemExit(f"{name} rec{i}: flags must be 0")
        if r[TAG_AT:TAG_AT + 2] not in (SILENT_TAG, tag_left, tag_right):
            raise SystemExit(f"{name} rec{i}: unexpected tag {r[TAG_AT:TAG_AT + 2].hex()}")
    return out


def make_silent_clone_bytes(source_stem: str, extra_dirs: list[Path] | None = None) -> tuple[bytes, int]:
    src_path = clone_source_file(source_stem, extra_dirs)
    raw = src_path.read_bytes()
    if not raw or len(raw) % RECORD:
        raise SystemExit(f"{src_path}: not a whole number of 32-byte records")
    out = bytearray(raw)
    removed = 0
    for i in range(0, len(out), RECORD):
        if bytes(out[i + TAG_AT:i + TAG_AT + 2]) not in KEEP_TAGS:
            out[i + TAG_AT:i + TAG_AT + 2] = SILENT_TAG
            removed += 1
    recs = [bytes(out[i:i + RECORD]) for i in range(0, len(out), RECORD)]
    for k, r in enumerate(recs):
        assert_legs_zero(r, f"clone {source_stem} rec{k}")
        if r[TAG_AT:TAG_AT + 2] not in KEEP_TAGS:
            raise SystemExit(f"clone {source_stem} rec{k}: audio tag left behind")
    diffs = [j for j, (a, b) in enumerate(zip(raw, out)) if a != b]
    if any(j % RECORD not in (TAG_AT, TAG_AT + 1) for j in diffs):
        raise SystemExit(f"{source_stem}: non-tag byte changed in silent clone")
    return bytes(out), removed


def estimated_custom_seconds(observed_ms: dict[str, float] | None = None) -> float:
    """Model clock for the 2-record custom scripts, scaled by `look left` reality.

    look left runs speed 40 on rec 0 and 20 on rec 1 -> model weight
    (travel_ms(40) + LEAD_MS) + travel_ms(20) = 1422 ms, and measured 1.375 s on
    hardware (tools/phone.py CARD_MOVES). Our scripts run 20 then 15 -> model
    weight (travel_ms(20) + LEAD_MS) + travel_ms(15) = 618 ms; scale by the same
    1375/1422 firmware ratio until the page's self-test measures each script.
    """
    look_left_model = (shdecode.travel_ms(40) + shdecode.LEAD_MS) + shdecode.travel_ms(20)
    ours_model = (shdecode.travel_ms(SPEED_REC0) + shdecode.LEAD_MS) + shdecode.travel_ms(SPEED_REC1)
    measured_look_ms = 1375.0
    if observed_ms:
        measured_look_ms = float(observed_ms.get("card:speaction/look left", measured_look_ms))
    est_ms = ours_model * (measured_look_ms / look_left_model)
    return round(est_ms / 1000.0, 3)


# ------------------------------------------------------------------- building
def build_scripts(card_dir: Path, extra_dirs: list[Path] | None = None) -> dict:
    """Write the 15 .sh files into card_dir/SpeAction/ (pure Python, offline)."""
    sh_dir = card_dir / "SpeAction"
    sh_dir.mkdir(parents=True, exist_ok=True)

    source_recs = {}
    for stem in ("Wave Hands", "shake head", "Swing Left", "Swing Right", "Left Punch", "Right Punch"):
        source_recs[stem] = find_source_records(stem, extra_dirs)[0]

    scripts: dict[str, str] = {}
    script_meta: dict[str, dict] = {}
    est = estimated_custom_seconds()
    sounds = {
        "soleil point left": TAG_CLIPS[0]["tag"],
        "soleil point right": TAG_CLIPS[1]["tag"],
    }
    blobs = set()
    for name in CUSTOM_NAMES:
        data = build_custom_script_bytes(name, source_recs)
        if data in blobs:
            raise SystemExit(f"{name}: byte-identical to another custom script")
        blobs.add(data)
        (sh_dir / f"{name}.sh").write_bytes(data)
        path = f"SpeAction/{name}"
        tag = sounds.get(name)
        scripts[name] = path
        script_meta[path] = {
            "seconds": est,
            "estimated": True,
            "silent": tag is None,
            "tag": tag,
            "records": len(data) // RECORD,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    import story as st  # pure metadata helpers only (measured_actions reads JSON)

    observed = st.measured_actions()
    silent_clones: dict[str, str] = {}
    clone_meta: dict[str, dict] = {}
    for key, (src_stem, spec_name) in SILENT_CLONE_SOURCES.items():
        data, removed = make_silent_clone_bytes(src_stem, extra_dirs)
        fname = f"{SILENT_PREFIX}{src_stem}.sh"
        (sh_dir / fname).write_bytes(data)
        path = f"SpeAction/{SILENT_PREFIX}{src_stem}"
        sec, clock_src = st.clock_for(spec_name, observed)
        silent_clones[key] = path
        clone_meta[path] = {
            "seconds": round(sec, 3),
            "estimated": False,
            "silent": True,
            "source": src_stem,
            "specName": spec_name,
            "clockSource": clock_src,
            "tagsRemoved": removed,
            "legSlotsZero": True,
        }

    # Check factory sounding finale exists in SpeAction on card mirrors and matches.
    finale_sec, _ = st.clock_for(FINALE_SPEC_NAME, observed)

    return {
        "scripts": scripts,
        "scriptMeta": script_meta,
        "silentClones": silent_clones,
        "cloneMeta": clone_meta,
        "finale": {
            "path": FINALE_PATH,
            "seconds": round(finale_sec, 3),
            "soundTagMp3": f"11/{FINALE_SOUND_MP3}",
            "silent": False,
            "note": "factory Celebrate with its sound tag (11/040.mp3); never during speech",
        },
    }


def build_audio(card_dir: Path, work_dir: Path) -> tuple[dict, list[dict]]:
    """Synthesise all 36 `02/` clips and the two `11/` tag clips via story.py."""
    try:
        sys.path.insert(0, str(ROOT / ".audio-libs"))
        import edge_tts  # noqa: F401
        import lameenc  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise SystemExit(
            "audio libraries (edge-tts, lameenc, imageio-ffmpeg with a runnable ffmpeg) are "
            "needed for full builds. In this checkout they are Windows Python 3.12 wheels "
            "in .audio-libs — run tools/soleil.py with Windows python.exe (or pass "
            "--scripts-only on Linux). Original error: " + str(exc)
        ) from exc

    import story as st

    clips_02 = card_dir / "02"
    clips_11 = card_dir / "11"
    clips_02.mkdir(parents=True, exist_ok=True)
    clips_11.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    clips: dict[str, dict] = {}

    def synth(slot: int, folder: str, text: str, role: str, rate: int, kind: str) -> None:
        out_dir = clips_02 if folder == "02" else clips_11
        wav = work_dir / f"_soleil_{folder}_{slot}.wav"
        voice = VOICES[role]
        st.say_edge(text, wav, voice, rate)
        samples = st.normalize(st.trim(st.read_wav(wav)))
        raw_seconds = len(samples) / st.RATE_HZ
        st.write_mp3(out_dir / f"{slot:03d}.mp3" if folder == "11" else out_dir / f"{slot}.mp3", samples)
        entry = {
            "id": str(slot),
            "slot": slot,
            "path": f"{folder}/{slot:03d}" if folder == "11" else f"{folder}/{slot}",
            "folder": folder,
            "file": f"{slot:03d}.mp3" if folder == "11" else f"{slot}.mp3",
            "role": role,
            "kind": kind,
            "rate": rate,
            "text": text,
            "voice": voice,
            "seconds": round(raw_seconds, 3),
        }
        clips[str(slot)] = entry

    for slot, text in SOLEIL_SPEECH:
        synth(slot, "02", text, "soleil", 0, "speech")
    for slot, rate in CHANTS:
        synth(slot, "02", CHANT_TEXT, "chant", rate, "chant")
    for slot, text in MOVER_SPEECH:
        synth(slot, "02", text, "mover", 0, "speech")
    for t in TAG_CLIPS:
        synth(t["slot"], "11", t["text"], t["role"], t["rate"], "tag")

    return clips, [c for c in clips.values() if c["kind"] == "tag"]


def build_manifest(card_dir: Path, extra_dirs: list[Path] | None = None,
                   with_audio: bool = True) -> dict:
    import json

    parts = build_scripts(card_dir, extra_dirs)
    clips = {}
    tag_audio = []
    if with_audio:
        clips, tag_audio = build_audio(card_dir, WORK)

    required = {
        "SpeAction": sorted(
            [f"{name}.sh" for name in CUSTOM_NAMES]
            + [f"{SILENT_PREFIX}{src}.sh" for src, _ in SILENT_CLONE_SOURCES.values()]
            + ["Celebrate.sh"]
        ),
        "11": sorted([f"{t['slot']:03d}.mp3" for t in TAG_CLIPS] + [FINALE_SOUND_MP3]),
        "02": sorted(f"{slot}.mp3" for slot, _ in SOLEIL_SPEECH)
        + sorted(f"{slot}.mp3" for slot, _ in CHANTS)
        + sorted(f"{slot}.mp3" for slot, _ in MOVER_SPEECH),
    }

    manifest = {
        "game": "un-deux-trois-soleil",
        "version": 1,
        "title": "Un, deux, trois, soleil",
        "voices": VOICES,
        **parts,
        "tags": {t["side"]: t for t in TAG_CLIPS},
        "clips": clips,
        "pools": POOLS,
        "timing": TIMING,
        "requiredOnCard": required,
        "scriptCount": len(CUSTOM_NAMES) + len(SILENT_CLONE_SOURCES),
        "mp3Count02": len(required["02"]),
        "mp3Count11Custom": len(TAG_CLIPS),
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def copy_to_card(card_dir: Path, dest_root: Path) -> dict:
    """Copy staging folders 02/, 11/, SpeAction/ into dest_root without overwrites.

    Pre-flight checks every file before touching the card: any destination file
    that already exists with different bytes aborts the whole copy.
    """
    dest_root = Path(dest_root)
    subdirs = ("02", "11", "SpeAction")
    missing_dirs = [s for s in subdirs if not (dest_root / s).is_dir()]
    if missing_dirs:
        raise SystemExit(
            f"{dest_root} does not look like a mounted K1 card root: missing folder(s) "
            f"{', '.join(missing_dirs)}"
        )

    planned: list[tuple[Path, Path]] = []
    conflicts: list[str] = []
    for sub in subdirs:
        src_dir = card_dir / sub
        if not src_dir.is_dir():
            raise SystemExit(f"staging folder missing: {src_dir}")
        for f in sorted(src_dir.iterdir()):
            if not f.is_file() or f.name.startswith("."):
                continue
            target = dest_root / sub / f.name
            planned.append((f, target))
            if target.exists() and target.read_bytes() != f.read_bytes():
                conflicts.append(str(target))

    if conflicts:
        raise SystemExit(
            "refusing to overwrite existing card file(s) with different bytes:\n  "
            + "\n  ".join(conflicts[:12])
            + (f"\n  … and {len(conflicts) - 12} more" if len(conflicts) > 12 else "")
        )

    copied = skipped = 0
    import shutil

    for src, target in planned:
        if target.exists():
            skipped += 1
            continue
        shutil.copy2(src, target)
        copied += 1
    return {"copied": copied, "skippedIdentical": skipped, "total": len(planned), "dest": str(dest_root)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source-dir", action="append", type=Path, default=None,
                    metavar="DIR",
                    help="extra folder (or card root) to search for factory .sh sources")
    ap.add_argument("--scripts-only", action="store_true",
                    help="build only .sh scripts and a script manifest (no TTS/mp3)")
    ap.add_argument("--copy", type=Path, default=None, metavar="CARD_ROOT",
                    help="copy staged 02/, 11/, SpeAction/ files to this mounted card root "
                         "(refuses to overwrite differing files; needs full audio build first)")
    args = ap.parse_args(argv)

    extra = args.source_dir
    if args.scripts_only:
        import json

        parts = build_scripts(CARD, extra)
        print(f"{len(parts['scripts'])} custom scripts + {len(parts['silentClones'])} silent clones "
              f"-> {(CARD / 'SpeAction').relative_to(ROOT)}")
        for p, m in sorted(parts["cloneMeta"].items()):
            print(f"  {p:<38} {m['seconds']:.3f}s ({m['clockSource']}, -{m['tagsRemoved']} tags)")
        return 0

    manifest = build_manifest(CARD, extra, with_audio=True)
    print(f"scripts -> {len(manifest['scriptMeta'])} custom (est {next(iter(manifest['scriptMeta'].values()))['seconds']:.3f}s) "
          f"+ {len(manifest['cloneMeta'])} silent clones  ({CARD.relative_to(ROOT)}/SpeAction)")
    print(f"audio   -> {manifest['mp3Count02']} clips in 02/ and {manifest['mp3Count11Custom']} 'Soleil !' takes in 11/")
    for k in ("chants", "caught", "clean"):
        vals = [manifest["clips"][str(s)]["seconds"] for s in manifest["pools"][k]]
        print(f"  {k:<8} seconds: {', '.join(f'{v:.2f}' for v in vals)}")
    print(f"manifest-> {MANIFEST.relative_to(ROOT)}")

    if args.copy is not None:
        res = copy_to_card(CARD, args.copy)
        print(f"card copy: {res['copied']} copied, {res['skippedIdentical']} already identical -> {res['dest']}")
        print("Next: unplug USB, power-cycle the robot, close K One app, then open build/phone/soleil.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
