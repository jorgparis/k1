"""German Christmas charts (additional slots, never replacing EN/FR/Jingle).

Three German performances:
  * santa_de  - "Der Weihnachtsmann kommt" on the Santa backing
  * wish_de   - "Wir wünschen euch fröhliche Weihnachten" on the distinct Wish backing
  * jingle_de - German sung lyrics layered on the real Kevin MacLeod Jingle Bells
                track (11/085.mp3, CC BY 3.0), aligned to its 180 BPM beat grid.

Vocals use the same neural de-DE voices as the German stories: Katja (female)
and Conrad (male), alternating roles by section.
"""

from __future__ import annotations

import re
import subprocess
import wave
from pathlib import Path

KATJA = "edge:de-DE-KatjaNeural"
CONRAD = "edge:de-DE-ConradNeural"

# ------------------------------------------ Der Weihnachtsmann kommt (Santa)
SANTA_VERSE_DE = [
    [("Du", "F3", 0.5), ("solltest", "D3", 1.0), ("dich", "F3", 0.5), ("hüten", "F3", 2.0)],
    [("Du", "F3", 0.5), ("solltest", "G3", 1.0), ("nicht", "A3", 0.5), ("weinen", "Bb3", 2.0)],
    [("Du", "D3", 0.5), ("solltest", "Eb3", 1.0), ("nicht", "F3", 0.5), ("schmollen", "F3", 2.0)],
    [("Ich", "F3", 0.5), ("sag", "G3", 1.0), ("dir", "F3", 0.5), ("warum", "Eb3", 2.0)],
]
SANTA_CHORUS_DE = [
    [("Der", "D3", 1.0), ("Weihnachts", "Bb3", 1.0), ("mann", "D3", 0.5),
     ("kommt", "Eb3", 1.0), ("zu", "A3", 0.5), ("dir", "Bb3", 4.0)],
]
SANTA_BRIDGE_DE = [
    [("Er", "Bb3", 0.5), ("sieht", "C4", 0.5), ("dich", "Bb3", 0.5),
     ("wenn", "A3", 0.5), ("du", "Bb3", 0.5), ("schläfst", "G3", 1.5)],
    [("Er", "Bb3", 0.5), ("weiß", "C4", 0.5), ("wenn", "Bb3", 0.5),
     ("du", "A3", 0.5), ("wach", "Bb3", 1.5)],
    [("Er", "C4", 0.5), ("weiß", "C4", 0.5), ("ob", "C4", 0.5), ("du", "B3", 0.5),
     ("warst", "C4", 0.5), ("böse", "A3", 0.5), ("oder", "A3", 0.5), ("gut", "A3", 0.5)],
    [("Sei", "A3", 0.5), ("also", "Bb3", 0.5), ("gut", "C4", 0.5), ("um", "Bb3", 0.5),
     ("des", "A3", 0.5), ("Himmels", "F3", 1.5)],
]

# ------------------------------ Wir wünschen euch fröhliche Weihnachten (Wish)
WISH_CHORUS_DE = [
    [("Wir", "F3", 0.5), ("wün", "Bb3", 0.5), ("schen", "Bb3", 0.5),
     ("euch", "C4", 0.5), ("fröh", "Bb3", 0.5), ("liche", "A3", 0.5), ("Weihnacht", "G3", 1.0)],
    [("und", "G3", 0.5), ("ein", "C4", 0.5), ("glück", "C4", 0.5),
     ("liches", "D4", 0.5), ("neues", "C4", 0.5), ("Jahr", "Bb3", 0.5), ("für", "A3", 1.0)],
    [("alle", "F3", 0.5), ("die", "D4", 0.5), ("auf", "D4", 0.5),
     ("der", "Eb4", 0.5), ("Welt", "D4", 0.5), ("jetzt", "C4", 0.5), ("sind", "Bb3", 1.0)],
    [("Wir", "F3", 0.5), ("wün", "F3", 0.5), ("schen", "G3", 1.0),
     ("euch", "C4", 1.0), ("Freude", "A3", 1.0)],
]
WISH_VERSE_DE = [
    [("Frohe", "F3", 0.5), ("Kunde", "Bb3", 1.0), ("bringen", "Bb3", 0.5),
     ("wir", "Bb3", 1.0), ("für", "A3", 0.5), ("euch", "Bb3", 0.5)],
    [("und", "Bb3", 0.5), ("eure", "A3", 0.5), ("Lieben", "Bb3", 1.0),
     ("frohe", "C4", 0.5), ("Kunde", "A3", 1.0), ("heut", "G3", 0.5)],
    [("Weih", "F3", 1.0), ("nachten", "D4", 1.0), ("und", "C4", 0.5),
     ("ein", "C4", 0.5), ("glück", "Bb3", 0.5), ("li", "A3", 0.5)],
    [("ches", "G3", 2.0), ("Jahr", "F3", 2.0)],
]

# ------------------------------------- Schlittenfahrt (Jingle Bells in German)
JINGLE_VERSE_DE = [
    [("Durch", "D3", 0.5), ("den", "Bb3", 0.5), ("Schnee", "A3", 0.5),
     ("im", "G3", 1.0), ("Schlitten", "D3", 1.5)],
    [("mit", "D3", 0.25), ("Pferd", "D3", 0.25), ("und", "D3", 0.5),
     ("schnell", "Bb3", 0.5), ("dahin", "A3", 0.5), ("hey", "G3", 1.0), ("", "Eb3", 1.0)],
    [("Über", "Eb3", 0.5), ("die", "C4", 0.5), ("Felder", "Bb3", 0.5),
     ("geht", "A3", 0.5), ("es", "F3", 2.0)],
    [("lustig", "D4", 0.5), ("alle", "D4", 0.5), ("Weile", "C4", 0.5),
     ("dabei", "A3", 0.5), ("ha", "Bb3", 1.0), ("ha", "F3", 1.0)],
]
JINGLE_VERSE2_DE = [
    [("Durch", "D3", 0.5), ("den", "Bb3", 0.5), ("Schnee", "A3", 0.5),
     ("im", "G3", 1.0), ("Schlitten", "D3", 1.5)],
    [("mit", "D3", 0.25), ("Pferd", "D3", 0.25), ("und", "D3", 0.5),
     ("schnell", "Bb3", 0.5), ("dahin", "A3", 0.5), ("hey", "G3", 1.0), ("", "Eb3", 1.0)],
    [("Über", "Eb3", 0.5), ("die", "C4", 0.5), ("Felder", "Bb3", 0.5),
     ("geht", "A3", 0.5), ("es", "F3", 1.0), ("", "F3", 1.0)],
    [("lustig", "D4", 0.5), ("alle", "D4", 0.5), ("Weile", "C4", 0.5),
     ("dabei", "A3", 0.5), ("ha", "Bb3", 2.0)],
]
JINGLE_CHORUS_DE = [
    [("Schlitten", "D3", 0.5), ("fahrt", "D3", 0.5),
     ("Schlitten", "D3", 1.0), ("fahrt", "D3", 1.0)],
    [("fröhlich", "D3", 0.5), ("geht", "F3", 0.5),
     ("es", "Bb2", 0.75), ("dahin", "C3", 0.25), ("", "D3", 2.0)],
    [("Ach", "Eb3", 0.5), ("wie", "Eb3", 0.5), ("lustig", "Eb3", 0.5), ("ist", "Eb3", 0.5),
     ("es", "Eb3", 0.5), ("doch", "D3", 0.5), ("im", "D3", 0.5), ("", "D3", 0.5)],
    [("Schnee", "D3", 0.5), ("mit", "C3", 0.5), ("Pferd", "C3", 0.5),
     ("und", "D3", 0.5), ("Schlitten", "C3", 1.0), ("hey", "F3", 1.0)],
]
JINGLE_CHORUS2_DE = [
    [("Schlitten", "D3", 0.5), ("fahrt", "D3", 0.5),
     ("Schlitten", "D3", 1.0), ("fahrt", "D3", 1.0)],
    [("fröhlich", "D3", 0.5), ("geht", "F3", 0.5),
     ("es", "Bb2", 0.75), ("dahin", "C3", 0.25), ("", "D3", 2.0)],
    [("Ach", "Eb3", 0.5), ("wie", "Eb3", 0.5), ("lustig", "Eb3", 0.5), ("ist", "Eb3", 0.5),
     ("es", "Eb3", 0.5), ("doch", "D3", 0.5), ("im", "D3", 0.5), ("", "D3", 0.5)],
    [("Schnee", "D3", 0.5), ("mit", "C3", 0.5), ("Pferd", "C3", 0.5),
     ("und", "D3", 0.5), ("Schlitten", "C3", 1.0), ("", "Bb2", 1.0)],
]

# The real Kevin MacLeod Jingle Bells track (11/085.mp3) runs at 180 BPM,
# 3x the chart's 120 BPM beat grid; onset correlation against the synth chart
# gives real_time = (2/3) * beat_time(beat) + 0.37 = 0.7033 + beat/3.
REAL_BEAT0_S = 0.7033
REAL_BEAT_S = 1.0 / 3.0


def lower_octave(table) -> list:
    """Drop a sung line one octave for the male voice (Conrad ~110 Hz).

    The Santa/Wish charts are written in the female register (~190 Hz), so
    without this his words need a ~2x pitch shift and the estimator often
    octave-jumps.
    """
    out = []
    for line in table:
        new = []
        for text, note, beats in line:
            m = re.fullmatch(r"([A-G][b#]?)(-?\d)", note)
            new.append((text, f"{m.group(1)}{int(m.group(2)) - 1}" if m else note, beats))
        out.append(new)
    return out


def add_german_events(name: str, ev: list[dict], lines) -> None:
    """Append German vocal_events in the same format as the English/French charts."""
    if name == 'santa_de':
        p = [
            (lower_octave(SANTA_VERSE_DE), 16.0, CONRAD),
            (SANTA_CHORUS_DE, 32.0, KATJA),
            (lower_octave(SANTA_VERSE_DE), 48.0, CONRAD),
            (SANTA_CHORUS_DE, 64.0, KATJA),
            (lower_octave(SANTA_BRIDGE_DE), 80.0, CONRAD),
            (SANTA_BRIDGE_DE, 96.0, KATJA),
            (lower_octave(SANTA_VERSE_DE), 112.0, CONRAD),
            (SANTA_CHORUS_DE, 128.0, KATJA),
            (SANTA_CHORUS_DE, 144.0, KATJA),
        ]
        for table, start, voice in p:
            before = len(ev)
            lines(table, start)
            for item in ev[before:]:
                item["voice"] = voice
        ev.append({"beat": 152.0, "beats": 8.0,
                   "text": "Ho ho ho! Frohe Weihnachten!", "note": None,
                   "voice": CONRAD})
        return

    if name == 'wish_de':
        p = [
            (WISH_CHORUS_DE, 16.0, KATJA),
            (lower_octave(WISH_VERSE_DE), 32.0, CONRAD),
            (WISH_CHORUS_DE, 48.0, KATJA),
            (lower_octave(WISH_CHORUS_DE), 64.0, CONRAD),
            (WISH_VERSE_DE, 80.0, KATJA),
            (lower_octave(WISH_CHORUS_DE), 96.0, CONRAD),
            (WISH_VERSE_DE, 112.0, KATJA),
            (WISH_CHORUS_DE, 128.0, KATJA),
            (lower_octave(WISH_CHORUS_DE), 144.0, CONRAD),
        ]
        for table, start, voice in p:
            before = len(ev)
            lines(table, start)
            for item in ev[before:]:
                item["voice"] = voice
        ev.append({"beat": 152.0, "beats": 8.0,
                   "text": "Frohe Weihnachten und ein gutes neues Jahr!",
                   "note": None, "voice": KATJA})
        return

    if name == 'jingle_de':
        p = [
            (JINGLE_VERSE_DE, 16.0, CONRAD),
            (JINGLE_CHORUS_DE, 32.0, KATJA),
            (JINGLE_VERSE2_DE, 48.0, CONRAD),
            (JINGLE_CHORUS2_DE, 64.0, KATJA),
            (JINGLE_VERSE_DE, 80.0, CONRAD),
            (JINGLE_CHORUS_DE, 96.0, KATJA),
            (JINGLE_VERSE2_DE, 112.0, CONRAD),
            (JINGLE_CHORUS2_DE, 128.0, KATJA),
            (JINGLE_CHORUS_DE, 144.0, KATJA),
        ]
        for table, start, voice in p:
            before = len(ev)
            lines(table, start)
            for item in ev[before:]:
                item["voice"] = voice
        ev.append({"beat": 152.0, "beats": 8.0,
                   "text": "Frohe Weihnachten!", "note": None, "voice": KATJA})
        return

    raise ValueError(f"unknown German chart {name!r}")


def real_beat_time(beat: float) -> float:
    """Chart beat -> seconds in the real Jingle Bells MP3 (180 BPM)."""
    return REAL_BEAT0_S + beat * REAL_BEAT_S


def load_real_jingle(path: Path, rate: int) -> list[float]:
    """Decode the real Jingle Bells MP3 to mono float samples at `rate`."""
    import imageio_ffmpeg

    wav = path.parent / "_jingle_decode.wav"
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
         "-i", str(path), "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le",
         str(wav)],
        check=True, capture_output=True,
    )
    with wave.open(str(wav), "rb") as fh:
        n = fh.getnframes()
        raw = fh.readframes(n)
    import array
    pcm = array.array("h")
    pcm.frombytes(raw)
    return [v / 32768.0 for v in pcm]
