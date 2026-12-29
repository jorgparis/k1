"""Build the standalone phone page for "Un, deux, trois, soleil".

One self-contained HTML file (build/phone/soleil.html) with no network requests,
no external assets, and no serial names or personal paths baked in. It embeds
tools/phone/frames.js verbatim, tools/phone/soleil.js, and the manifest produced
by tools/soleil.py.

    python3 tools/soleil.py            # with Windows Python for TTS/mp3 (see its docstring)
    python3 tools/soleil_phone.py      # WSL python3 or Windows python.exe both work
    python3 tools/soleil_phone.py --out /tmp/soleil.html

This is deliberately separate from tools/phone.py / k1-story.html so the verified
Christmas story player is never touched.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
PHONE_DIR = TOOLS / "phone"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOLS))

from k1lib import spec  # noqa: E402
from phone import json_for_script, script_body  # noqa: E402

MANIFEST = ROOT / "build" / "soleil" / "manifest.json"
DEFAULT_OUT = ROOT / "build" / "phone" / "soleil.html"


def load_manifest(path: Path = MANIFEST) -> dict:
    if not path.is_file():
        raise SystemExit(
            f"manifest missing at {path}; run tools/soleil.py first (with Windows python.exe "
            f"for the French TTS/mp3 build)"
        )
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if len(manifest.get("clips", {})) != manifest.get("mp3Count02") + manifest.get("mp3Count11Custom"):
        raise SystemExit(
            f"{path} has incomplete clips ({len(manifest.get('clips', {}))}); run the full "
            f"tools/soleil.py audio build first (not --scripts-only)"
        )
    return manifest


def phone_audio_map(manifest: dict, card_dir: Path) -> dict:
    """Base64-encoded MP3 bytes for phone-side playback, keyed by clip id.

    Uses the exact same MP3 files as the card (chants 2051-2054, Soleil! tags
    92/93 = 11/092.mp3 and 11/093.mp3, verdict/intro voices 02/*.mp3) so the
    phone speaker and the robot speaker play the identical waveform.
    """
    out: dict[str, str] = {}
    for clip_id, meta in sorted(manifest["clips"].items(), key=lambda kv: str(kv[0])):
        mp3 = card_dir / (meta["path"] + ".mp3")
        if not mp3.is_file():
            raise SystemExit(
                f"missing MP3 for phone audio at {mp3}; run the full tools/soleil.py "
                f"audio build first"
            )
        out[str(clip_id)] = base64.b64encode(mp3.read_bytes()).decode("ascii")
    return out


def page_data(manifest: dict, phone_audio: dict | None = None) -> dict:
    script_meta = manifest["scriptMeta"]
    clone_meta = manifest["cloneMeta"]
    finale = manifest["finale"]
    scripts_by_path = {
        **script_meta,
        **clone_meta,
        finale["path"]: {
            "seconds": finale["seconds"],
            "estimated": False,
            "silent": False,
            "tag": "0b28",
            "note": finale["note"],
        },
    }
    silent_paths = [p for p, m in script_meta.items() if m["silent"]] + sorted(clone_meta)
    sounding_paths = [p for p, m in script_meta.items() if not m["silent"]] + [finale["path"]]
    return {
        "game": manifest["game"],
        "title": manifest["title"],
        "service": spec.service_uuid(),
        "characteristic": spec.characteristic_uuid(),
        "voices": manifest["voices"],
        "scripts": manifest["scripts"],
        "scriptMeta": script_meta,
        "silentClones": manifest["silentClones"],
        "cloneMeta": clone_meta,
        "finale": finale,
        "scriptsByPath": scripts_by_path,
        "silentPaths": sorted(silent_paths),
        "soundingPaths": sorted(sounding_paths),
        "tags": manifest["tags"],
        "clips": manifest["clips"],
        "pools": manifest["pools"],
        "timing": manifest["timing"],
        "requiredOnCard": manifest["requiredOnCard"],
        "phoneAudio": phone_audio if phone_audio is not None else {},
    }


def build(out: Path = DEFAULT_OUT, manifest_path: Path = MANIFEST) -> dict:
    manifest = load_manifest(manifest_path)
    phone_audio = phone_audio_map(manifest, manifest_path.parent / "card")
    data = page_data(manifest, phone_audio)

    shell = (PHONE_DIR / "soleil_shell.html").read_text(encoding="utf-8")
    frames = script_body((PHONE_DIR / "frames.js").read_text(encoding="utf-8"))
    soleil = script_body((PHONE_DIR / "soleil.js").read_text(encoding="utf-8"))

    for token, body in (("/*__FRAMES__*/", frames),
                        ("/*__SOLEIL_DATA__*/", json_for_script(data)),
                        ("/*__SOLEIL__*/", soleil)):
        if token not in shell:
            raise SystemExit(f"soleil_shell.html is missing the {token} slot")
        shell = shell.replace(token, body, 1)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(shell, encoding="utf-8")
    return {"path": out, "bytes": len(shell.encode("utf-8")), "data": data}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT,
                    help=f"output HTML path (default: {DEFAULT_OUT.relative_to(ROOT)})")
    args = ap.parse_args(argv)

    res = build(args.out)
    out = res["path"]
    try:
        label = str(out.relative_to(ROOT))
    except ValueError:
        label = str(out)
    print(f"soleil phone page -> {label}  ({res['bytes'] / 1024:.0f} KB)")
    text = str(out)
    if text.startswith("/mnt/c/"):
        print(f"Windows path -> C:\\{text[len('/mnt/c/'):].replace('/', chr(92))}")
    print()
    print("Open on Android Chrome from a secure context (e.g. Termux: `python -m http.server 8000`,")
    print("then http://localhost:8000/soleil.html). Close K One app first. Never toggles posture.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
