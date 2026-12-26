#!/usr/bin/env python3
"""Build the K1 Christmas performance: one card script that dances and sings.

The shape of the show is the point. The usual k1 routine plays a stunt and
*then* some audio, and starting either one cancels the other. So this is not a
routine at all: it is a single `.sh` script, the same file type the factory
dances use, whose first record carries an audio id (`0b xx` -> `11/0xx.mp3`).
The firmware plays the trajectory with its own balance controller and starts
the track with it, which is the only route we have to choreography and singing
that share a clock.

Both halves are generated from one table of beats:

  * the music is synthesised here (pad, bass, drums, sleigh bells, a glock
    doubling the vocal) at 120 BPM, 40 bars, in B flat major;
  * the vocal is the Windows SAPI voice, one word per note, pitch-shifted to
    the written note and stretched into its slot;
  * the dance is a collage of the nine factory `Action/*.sh` dances. Their
    keyframes are magnitudes, already at the right scale and direction, so a
    run of them can be lifted onto the beat grid unchanged. Every factory
    dance begins and ends at rest, and the collage only cuts at the low-magnitude
    keys, so each phrase starts and ends in a safe stance.

Timing is the hard part, so it is measured rather than assumed. `shdecode`
fits the firmware's per-record time to byte 28 alone: `travel_ms(speed)`, with
a ~110 ms lead on the first record. The tool picks a speed per record to land
on the beat grid, writes the mix so beat 0 lands on the first keyframe, then
checks itself against the robot's own progress trace. `--analyse` fits the
observed clock back onto the model so the full show can be regenerated with
the real numbers.

    # calibration first: a 16 s metronome and a pose on every beat
    python tools/christmas.py --cal
    python tools/christmas.py --copy-cal D:\\

    # after the robot trace is saved
    python tools/christmas.py --analyse build/xmas/cal/trace.json

    # the show
    python tools/christmas.py
    python tools/christmas.py --copy D:\\

The card is FAT and has no undo, so `--copy` refuses to replace a file it did
not make unless `--force` is given, and backs up whatever it does replace.

Audio reaches the card, never the repo: `build/` is gitignored. The song chart
and the generated mix are local only, for the same reason.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import random
import re
import shutil
import statistics
import struct
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT / ".audio-libs"))

import shdecode  # noqa: E402
import pitch_shifter  # noqa: E402
import story  # noqa: E402
import christmas_de  # noqa: E402

RATE = story.RATE_HZ
BPM = 120
BEAT_S = 60.0 / BPM
BAR_BEATS = 4
BARS = 40
TOTAL_BEATS = BARS * BAR_BEATS
SONG_NAME = 'santa'   # instrumental base: 'santa', 'wish' or 'jingle'
VOCAL_NAME = 'santa'  # full chart choice, including the German versions

# Beat 0 is not at sample 0: the script's first record needs a lead-in (a
# little over half a second), so the mix opens with that much intro. If the
# firmware starts the track at the action command - which the calibration
# checks - the first keyframe and the first beat arrive together.
MUSIC_OFFSET_S = 0.5
TAIL_S = 2.0

# Safety ceiling, not factory behaviour: no single joint may move faster than
# this many magnitude counts per millisecond (200 counts/s). The factory dances
# themselves reach several counts/ms, but the collage never needs to: capping
# the rate keeps every transition in this show in the same gentle band as the
# slowest factory phrases. It costs a handful of late arrivals, never a jump.
RATE_CAP = 0.20

FINAL_AUDIO_ID = 0x53          # decimal 83 -> 11/083.mp3 (082 is the last factory clip)
CAL_AUDIO_ID = 0x54            # 11/084.mp3, so calibration never clobbers the show

BUILD = ROOT / "build" / "xmas"
WORK = BUILD / "_work"
WORDS = WORK / "words"
BANK = BUILD / "action"
CAL = BUILD / "cal"
TIMING = BUILD / "timing.json"

# The nine factory dances are silent choreography; the phone supplies their
# music. Their keyframes are therefore safe to lift out and re-time.
TRACKS = {
    "AI": "Artificial Intelligence",
    "BO": "Boogaloo",
    "CP": "Cyberpunk",
    "DN": "Digital Night",
    "FW": "Funky Wiggle",
    "LB": "Lay Back",
    "MB": "Mechanical Beats",
    "RT": "Robot Talk",
    "RS": "Rocking Soul",
}

# Set list: (first bar, phrase, bars). A phrase is "TRACK:first-last" inclusive
# record indices. Both endpoints sit at or near factory rest (max magnitude
# <= 40), so a phrase can follow any other without a wild transition. The
# choice is an energy arc: slow arm/head shapes in the intro, short punchy
# phrases through the verses, the widest movements under the last chorus.
SHOW = [
    (0, "RT:4-17", 4),          # intro: slow, small, a machine waking up
    (4, "LB:1-10", 4),          # verse 1
    (8, "CP:1-6", 2),
    (10, "MB:35-39", 2),
    (12, "BO:49-63", 4),        # verse 2: wide boogaloo arms
    (16, "DN:8-15", 2),
    (18, "CP:6-11", 2),
    (20, "LB:10-17", 2),        # bridge: groove, not leaps
    (22, "RT:17-23", 2),
    (24, "DN:3-8", 2),
    (26, "MB:44-48", 2),
    (28, "RS:16-23", 2),        # final verse: the busiest material
    (30, "BO:43-48", 2),
    (32, "FW:63-74", 4),
    (36, "RT:59-66", 2),        # outro
    (38, "BO:1-5", 2),
]

# ---------------------------------------------------------------------------
# notes
# ---------------------------------------------------------------------------
SEMITONE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "Eb": 3, "E": 4, "F": 5,
            "F#": 6, "Gb": 6, "G": 7, "Ab": 8, "A": 9, "Bb": 10, "B": 11}


def hz(name: str) -> float:
    """'Bb3' -> 233.08. The chart is written in scientific pitch."""
    m = re.fullmatch(r"([A-G][b#]?)(-?\d)", name)
    if not m:
        raise ValueError(f"not a note: {name!r}")
    midi = 12 * (int(m.group(2)) + 1) + SEMITONE[m.group(1)]
    return 440.0 * 2 ** ((midi - 69) / 12.0)


# One word, one note. The melody is the well-known chart transposed into B
# flat and sung an octave below the page, which puts Zira's 146 Hz voice within
# a 1.0x-1.8x shift of every note instead of two octaves away.
VERSE = [
    [("You", "F3", 0.5), ("better", "D3", 1.0), ("watch", "F3", 0.5), ("out", "F3", 2.0)],
    [("You", "F3", 0.5), ("better", "G3", 1.0), ("not", "A3", 0.5), ("cry", "Bb3", 2.0)],
    [("You", "D3", 0.5), ("better", "Eb3", 1.0), ("not", "F3", 0.5), ("pout", "F3", 2.0)],
    [("I'm", "F3", 0.5), ("telling", "G3", 1.0), ("you", "F3", 0.5), ("why", "Eb3", 2.0)],
]
CHORUS = [
    [("Santa", "D3", 1.0), ("Claus", "Bb3", 1.0), ("is", "D3", 0.5),
     ("coming", "Eb3", 1.0), ("to", "A3", 0.5), ("town", "Bb3", 4.0)],
]
BRIDGE = [
    [("He", "Bb3", 0.5), ("sees", "C4", 0.5), ("you", "Bb3", 0.5),
     ("when", "A3", 0.5), ("you're", "Bb3", 0.5), ("sleeping", "G3", 1.5)],
    [("He", "Bb3", 0.5), ("knows", "C4", 0.5), ("when", "Bb3", 0.5),
     ("you're", "A3", 0.5), ("awake", "Bb3", 1.5)],
    [("He", "C4", 0.5), ("knows", "C4", 0.5), ("if", "C4", 0.5), ("you've", "B3", 0.5),
     ("been", "C4", 0.5), ("bad", "A3", 0.5), ("or", "A3", 0.5), ("good", "A3", 0.5)],
    [("So", "A3", 0.5), ("be", "Bb3", 0.5), ("good", "C4", 0.5), ("for", "Bb3", 0.5),
     ("goodness", "A3", 0.5), ("sake", "F3", 1.5)],
]

# We Wish You a Merry Christmas (EN/FR) - distinct from Santa backing
WISH_CHORUS = [
    [("We", "F3", 0.5), ("wish", "Bb3", 0.5), ("you", "Bb3", 0.5), ("a", "C4", 0.5), ("merry", "Bb3", 0.5), ("Christ", "A3", 0.5), ("mas", "G3", 1.0)],
    [("We", "G3", 0.5), ("wish", "C4", 0.5), ("you", "C4", 0.5), ("a", "D4", 0.5), ("merry", "C4", 0.5), ("Christ", "Bb3", 0.5), ("mas", "A3", 1.0)],
    [("We", "F3", 0.5), ("wish", "D4", 0.5), ("you", "D4", 0.5), ("a", "Eb4", 0.5), ("merry", "D4", 0.5), ("Christ", "C4", 0.5), ("mas", "Bb3", 1.0)],
    [("and", "F3", 0.5), ("a", "F3", 0.5), ("happy", "G3", 1.0), ("new", "C4", 1.0), ("year", "A3", 1.0)],
]
WISH_VERSE = [
    [("Good", "F3", 0.5), ("tidings", "Bb3", 1.0), ("we", "Bb3", 0.5), ("bring", "Bb3", 1.0), ("to", "A3", 0.5), ("you", "Bb3", 0.5)],
    [("and", "Bb3", 0.5), ("your", "A3", 0.5), ("kin", "Bb3", 1.0), ("good", "C4", 0.5), ("tidings", "A3", 1.0), ("for", "G3", 0.5)],
    [("Christ", "F3", 1.0), ("mas", "D4", 1.0), ("and", "C4", 0.5), ("a", "C4", 0.5), ("happy", "Bb3", 0.5), ("new", "A3", 0.5)],
    [("year", "G3", 2.0), ("", "F3", 2.0)],
]

WISH_CHORUS_FR = [
    [("On", "F3", 0.5), ("vous", "Bb3", 0.5), ("sou", "Bb3", 0.5), ("haite", "C4", 0.5), ("un", "Bb3", 0.5), ("joy", "A3", 0.5), ("eux", "G3", 1.0)],
    [("No", "G3", 0.5), ("ël", "C4", 0.5), ("on", "C4", 0.5), ("vous", "D4", 0.5), ("sou", "C4", 0.5), ("haite", "Bb3", 0.5), ("un", "A3", 1.0)],
    [("joy", "F3", 0.5), ("eux", "D4", 0.5), ("No", "D4", 0.5), ("ël", "Eb4", 0.5), ("et", "D4", 0.5), ("bonne", "C4", 0.5), ("an", "Bb3", 1.0)],
    [("née", "F3", 0.5), ("heur", "F3", 0.5), ("reuse", "G3", 1.0), ("à", "C4", 1.0), ("tous", "A3", 1.0)],
]
WISH_VERSE_FR = [
    [("De", "F3", 0.5), ("bons", "Bb3", 1.0), ("vœux", "Bb3", 0.5), ("pour", "Bb3", 1.0), ("vous", "A3", 0.5), ("et", "Bb3", 0.5)],
    [("les", "Bb3", 0.5), ("vô", "A3", 0.5), ("tres", "Bb3", 1.0), ("de", "C4", 0.5), ("bons", "A3", 1.0), ("vœux", "G3", 0.5)],
    [("pour", "F3", 1.0), ("No", "D4", 1.0), ("ël", "C4", 0.5), ("et", "C4", 0.5), ("bonne", "Bb3", 0.5), ("an", "A3", 0.5)],
    [("née", "G3", 2.0), ("", "F3", 2.0)],
]

# French version: "Le père Noël arrive" (Santa Claus Is Coming to Town)
VERSE_FR = [
    [("Re", "F3", 0.5), ("garde", "D3", 1.0), ("bien", "F3", 0.5), ("toi", "F3", 2.0)],
    [("Ne", "F3", 0.5), ("pleure", "G3", 1.0), ("pas", "A3", 0.5), ("non", "Bb3", 2.0)],
    [("Ne", "D3", 0.5), ("fais", "Eb3", 1.0), ("pas", "F3", 0.5), ("ça", "F3", 2.0)],
    [("Je", "F3", 0.5), ("te", "G3", 1.0), ("dis", "F3", 0.5), ("pourquoi", "Eb3", 2.0)],
]
CHORUS_FR = [
    [("Le", "D3", 1.0), ("père", "Bb3", 1.0), ("No", "D3", 0.5),
     ("ël", "Eb3", 1.0), ("ar", "A3", 0.5), ("rive", "Bb3", 4.0)],
]
BRIDGE_FR = [
    [("Il", "Bb3", 0.5), ("te", "C4", 0.5), ("voit", "Bb3", 0.5),
     ("quand", "A3", 0.5), ("tu", "Bb3", 0.5), ("dors", "G3", 1.5)],
    [("Il", "Bb3", 0.5), ("sait", "C4", 0.5), ("quand", "Bb3", 0.5),
     ("tu", "A3", 0.5), ("veilles", "Bb3", 1.5)],
    [("Il", "C4", 0.5), ("sait", "C4", 0.5), ("si", "C4", 0.5), ("tu", "B3", 0.5),
     ("as", "C4", 0.5), ("é", "A3", 0.5), ("té", "A3", 0.5), ("sage", "A3", 0.5)],
    [("Sois", "A3", 0.5), ("donc", "Bb3", 0.5), ("sage", "C4", 0.5), ("pour", "Bb3", 0.5),
     ("lui", "A3", 0.5), ("plaire", "F3", 1.5)],
]

# Jingle Bells (James Lord Pierpont), same Bb major / low octave for Zira.
JINGLE_VERSE = [
    [("Dashing", "D3", 0.5), ("through", "Bb3", 0.5), ("the", "A3", 0.5), ("snow", "G3", 1.0), ("in", "D3", 1.5)],
    [("a", "D3", 0.25), ("one", "D3", 0.25), ("horse", "D3", 0.5), ("open", "Bb3", 0.5), ("sleigh", "A3", 0.5), ("hey", "G3", 1.0), ("", "Eb3", 1.0)],
    [("O'er", "Eb3", 0.5), ("the", "C4", 0.5), ("fields", "Bb3", 0.5), ("we", "A3", 0.5), ("go", "F3", 2.0)],
    [("laughing", "D4", 0.5), ("all", "D4", 0.5), ("the", "C4", 0.5), ("way", "A3", 0.5), ("ha", "Bb3", 1.0), ("ha", "F3", 1.0)],
]
# Second half of verse melody
JINGLE_VERSE2 = [
    [("Dashing", "D3", 0.5), ("through", "Bb3", 0.5), ("the", "A3", 0.5), ("snow", "G3", 1.0), ("in", "D3", 1.5)],
    [("a", "D3", 0.25), ("one", "D3", 0.25), ("horse", "D3", 0.5), ("open", "Bb3", 0.5), ("sleigh", "A3", 0.5), ("hey", "G3", 1.0), ("", "Eb3", 1.0)],
    [("O'er", "Eb3", 0.5), ("the", "C4", 0.5), ("fields", "Bb3", 0.5), ("we", "A3", 0.5), ("go", "F3", 1.0), ("", "F3", 1.0)],
    [("laughing", "D4", 0.5), ("all", "D4", 0.5), ("the", "C4", 0.5), ("way", "A3", 0.5), ("ha", "Bb3", 2.0)],
]
JINGLE_CHORUS = [
    [("Jingle", "D3", 0.5), ("bells", "D3", 0.5), ("jingle", "D3", 1.0), ("bells", "D3", 1.0)],
    [("jingle", "D3", 0.5), ("all", "F3", 0.5), ("the", "Bb2", 0.75), ("way", "C3", 0.25), ("", "D3", 2.0)],
    [("Oh", "Eb3", 0.5), ("what", "Eb3", 0.5), ("fun", "Eb3", 0.5), ("it", "Eb3", 0.5), ("is", "Eb3", 0.5), ("to", "D3", 0.5), ("ride", "D3", 0.5), ("", "D3", 0.5)],
    [("in", "D3", 0.5), ("a", "C3", 0.5), ("one", "C3", 0.5), ("horse", "D3", 0.5), ("sleigh", "C3", 1.0), ("hey", "F3", 1.0)],
]
JINGLE_CHORUS2 = [
    [("Jingle", "D3", 0.5), ("bells", "D3", 0.5), ("jingle", "D3", 1.0), ("bells", "D3", 1.0)],
    [("jingle", "D3", 0.5), ("all", "F3", 0.5), ("the", "Bb2", 0.75), ("way", "C3", 0.25), ("", "D3", 2.0)],
    [("Oh", "Eb3", 0.5), ("what", "Eb3", 0.5), ("fun", "Eb3", 0.5), ("it", "Eb3", 0.5), ("is", "Eb3", 0.5), ("to", "D3", 0.5), ("ride", "D3", 0.5), ("", "D3", 0.5)],
    [("in", "D3", 0.5), ("a", "C3", 0.5), ("one", "C3", 0.5), ("horse", "D3", 0.5), ("sleigh", "C3", 1.0), ("", "Bb2", 1.0)],
]

# Chords per bar. Two bars each in the verses, one bar each to open and close.
CHORDS = {
    "Bb": ["Bb3", "D4", "F4"],
    "Gm": ["G3", "Bb3", "D4"],
    "Cm": ["C4", "Eb4", "G4"],
    "F7": ["F3", "A3", "C4", "Eb4"],
    "Eb": ["Eb3", "G3", "Bb3"],
}
ROOT_NOTE = {"Bb": "Bb2", "Gm": "G2", "Cm": "C3", "F7": "F3", "Eb": "Eb2"}
VERSE_PROG = ["Bb", "Bb", "Gm", "Gm", "Cm", "Cm", "F7", "F7"]
BRIDGE_PROG = ["Eb", "Eb", "Cm", "Cm", "F7", "F7", "Bb", "Bb"]
INTRO_PROG = ["Bb", "Bb", "F7", "F7"]
OUTRO_PROG = ["Eb", "F7", "Bb", "Bb"]

SECTION_BARS = [(0, 4), (4, 8), (12, 8), (20, 8), (28, 8), (36, 4)]


def chord_plan() -> list[str]:
    plan = [""] * BARS
    if SONG_NAME in ('wish', 'wish_fr'):
        # We Wish You a Merry Christmas: brighter Bb/Eb/F progression
        prog = (["Bb","Bb","Eb","F7",        # intro
                 "Bb","Eb","C7","F7",         # chorus
                 "Bb","Eb","F7","Bb",         # verse
                 "Bb","Eb","C7","F7",         # chorus
                 "Bb","Eb","F7","Bb",         # chorus
                 "Bb","Eb","C7","F7",         # verse
                 "Bb","Eb","F7","Bb",         # chorus
                 "Bb","Eb","C7","F7",         # verse
                 "Bb","Eb","F7","Bb",         # chorus
                 "Eb","F7","Bb","Bb"])        # outro
        # C7 not in CHORDS? fall back to Cm/F7 feel
        prog = [("Cm" if c=="C7" else c) for c in prog]
        for i,c in enumerate(prog[:BARS]):
            plan[i]=c
        return plan
    if SONG_NAME == 'jingle':
        # Simple Jingle Bells harmony: mostly Bb and F7 (I-V), with Eb.
        prog = (["Bb","Bb","Bb","Bb",        # intro
                 "Bb","Bb","Bb","Bb",         # verse
                 "Bb","Bb","Eb","Bb",         # chorus
                 "Bb","Bb","F7","Bb",         # verse
                 "Bb","Bb","Eb","F7",         # chorus
                 "Bb","Bb","Bb","Bb",         # verse
                 "Bb","Bb","Eb","Bb",         # chorus
                 "Bb","Bb","F7","Bb",         # verse
                 "Bb","Bb","Eb","F7",         # chorus
                 "Bb","Eb","F7","Bb"])        # outro
        for i,c in enumerate(prog[:BARS]):
            plan[i]=c
        return plan
    intro = SECTION_BARS[0][0]
    verse1 = SECTION_BARS[1][0]
    verse2 = SECTION_BARS[2][0]
    bridge = SECTION_BARS[3][0]
    verse3 = SECTION_BARS[4][0]
    outro = SECTION_BARS[5][0]
    for i, c in enumerate(INTRO_PROG):
        plan[intro + i] = c
    for i, c in enumerate(VERSE_PROG):
        plan[verse1 + i] = c
        plan[verse2 + i] = c
        plan[verse3 + i] = c
    for i, c in enumerate(BRIDGE_PROG):
        plan[bridge + i] = c
    for i, c in enumerate(OUTRO_PROG):
        plan[outro + i] = c
    return plan


SECTION_BARS = [(0, 4), (4, 8), (12, 8), (20, 8), (28, 8), (36, 4)]


def vocal_events() -> list[dict]:
    """(start beat, beats, text, note) for every sung or spoken word."""
    ev: list[dict] = []

    def lines(table, start: float) -> float:
        at = start
        for line in table:
            for text, note, beats in line:
                if text and text.strip():
                    ev.append({"beat": at, "beats": beats, "text": text, "note": note})
                at += beats
        return at

    if VOCAL_NAME in ('santa_de', 'wish_de', 'jingle_de'):
        christmas_de.add_german_events(VOCAL_NAME, ev, lines)
        return ev

    if SONG_NAME == 'jingle':
        # Jingle Bells: verse/chorus alternating, fits 40 bars at 120 BPM.
        # Intro 4 bars instrumental (0-15 beats), then vocals.
        lines(JINGLE_VERSE, 16.0)        # bars 4-7
        lines(JINGLE_CHORUS, 32.0)      # bars 8-11
        lines(JINGLE_VERSE2, 48.0)      # bars 12-15
        lines(JINGLE_CHORUS2, 64.0)     # bars 16-19
        lines(JINGLE_VERSE, 80.0)       # bars 20-23
        lines(JINGLE_CHORUS, 96.0)      # bars 24-27
        lines(JINGLE_VERSE2, 112.0)     # bars 28-31
        lines(JINGLE_CHORUS2, 128.0)    # bars 32-35
        lines(JINGLE_CHORUS, 144.0)     # outro chorus bars 36-39
        ev.append({"beat": 152.0, "beats": 8.0,
                   "text": "Merry Christmas and happy new year!", "note": None})
        return ev

    # We Wish You a Merry Christmas (EN/FR) - distinct arrangement
    if SONG_NAME in ('wish', 'wish_fr'):
        is_fr = SONG_NAME == 'wish_fr'
        verse = WISH_VERSE_FR if is_fr else WISH_VERSE
        chorus = WISH_CHORUS_FR if is_fr else WISH_CHORUS
        outro = ("Bonne année et joyeux Noël !" if is_fr
                 else "We wish you a merry Christmas!")
        # chorus/verse alternating, fits 40 bars
        lines(chorus, 16.0)
        lines(verse, 32.0)
        lines(chorus, 48.0)
        lines(chorus, 64.0)
        lines(verse, 80.0)
        lines(chorus, 96.0)
        lines(verse, 112.0)
        lines(chorus, 128.0)
        lines(chorus, 144.0)
        ev.append({"beat": 152.0, "beats": 8.0, "text": outro, "note": None})
        return ev

    # default: Santa Claus Is Coming To Town (EN or FR)
    is_fr = SONG_NAME == 'santa_fr'
    verse = VERSE_FR if is_fr else VERSE
    chorus = CHORUS_FR if is_fr else CHORUS
    bridge = BRIDGE_FR if is_fr else BRIDGE
    outro = ("Ho ho ho ! Joyeux Noël !" if is_fr
             else "Ho ho ho! Merry Christmas!")

    lines(verse, 16.0)                 # verse 1, bars 4-7
    lines(chorus, 32.0)                # chorus, bars 8-9
    # (bars 10-11 instrumental - avoid back-to-back chorus repeat)

    lines(verse, 48.0)                 # verse 2
    lines(chorus, 64.0)
    # (bars 18-19 instrumental)

    lines(bridge, 80.0)                # bridge, sung twice: 8 bars
    lines(bridge, 96.0)

    lines(verse, 112.0)                # verse 3
    lines(chorus, 128.0)
    # (bars 34-35 instrumental)

    lines(chorus, 144.0)               # outro chorus
    ev.append({"beat": 152.0, "beats": 8.0,
               "text": outro, "note": None})
    return ev



# ---- synthesis primitives (reconstructed) ----
CHORDS = {
    "Bb": ["Bb3", "D4", "F4"],
    "Gm": ["G3", "Bb3", "D4"],
    "Cm": ["C4", "Eb4", "G4"],
    "F7": ["F3", "A3", "C4", "Eb4"],
    "Eb": ["Eb3", "G3", "Bb3"],
}
ROOT_NOTE = {"Bb": "Bb2", "Gm": "G2", "Cm": "C3", "F7": "F3", "Eb": "Eb2"}
VERSE_PROG = ["Bb", "Bb", "Gm", "Gm", "Cm", "Cm", "F7", "F7"]
BRIDGE_PROG = ["Eb", "Eb", "Cm", "Cm", "F7", "F7", "Bb", "Bb"]
INTRO_PROG = ["Bb", "Bb", "F7", "F7"]
OUTRO_PROG = ["Eb", "F7", "Bb", "Bb"]


def tone(freq: float, dur: float, amp: float = 0.2, harmonics=((1, 1.0),),
         attack: float = 0.01, release: float = 0.1, decay: float = 0.0,
         sustain: float = 1.0) -> list[float]:
    n = max(1, int(dur * RATE))
    out = [0.0] * n
    for h, w in harmonics:
        f = freq * h
        if f <= 0:
            continue
        step = 2 * math.pi * f / RATE
        for i in range(n):
            out[i] += w * math.sin(step * i)
    # normalize harmonics
    m = max((abs(v) for v in out), default=1.0) or 1.0
    env_attack = max(1, int(attack * RATE))
    env_release = max(1, int(release * RATE))
    for i in range(n):
        t = i / RATE
        env = 1.0
        if i < env_attack:
            env = i / env_attack
        elif decay > 0:
            # decay toward sustain
            dt = (i - env_attack) / RATE
            env = sustain + (1.0 - sustain) * math.exp(-dt / max(0.001, decay))
        else:
            env = sustain if sustain < 1.0 else 1.0
        tail = (n - i) / env_release
        if tail < 1.0:
            env *= max(0.0, tail)
        out[i] = out[i] / m * amp * env
    return out


def kick(dur: float = 0.18) -> list[float]:
    n = int(dur * RATE)
    out = [0.0] * n
    for i in range(n):
        t = i / RATE
        f = 90 * math.exp(-t * 45) + 45
        env = math.exp(-t * 28)
        out[i] = math.sin(2 * math.pi * f * t) * env
    return out


def snare(rng: random.Random, dur: float = 0.18) -> list[float]:
    n = int(dur * RATE)
    out = [0.0] * n
    prev = 0.0
    for i in range(n):
        t = i / RATE
        noise = rng.uniform(-1.0, 1.0)
        tonep = math.sin(2 * math.pi * 180 * t) * math.exp(-t * 30) * 0.4
        out[i] = (noise - prev) * 0.5 * math.exp(-t * 18) * 0.7 + tonep
        prev = noise
    return out


def hat(rng: random.Random, dur: float = 0.05) -> list[float]:
    n = int(dur * RATE)
    out = [0.0] * n
    prev = 0.0
    for i in range(n):
        t = i / RATE
        noise = rng.uniform(-1.0, 1.0)
        out[i] = (noise - prev) * 0.5 * math.exp(-t * 90.0)
        prev = noise
    return out


def crash(rng: random.Random, dur: float = 1.4) -> list[float]:
    n = int(dur * RATE)
    out = [0.0] * n
    prev = 0.0
    for i in range(n):
        t = i / RATE
        noise = rng.uniform(-1.0, 1.0)
        out[i] = (noise - prev) * 0.5 * math.exp(-t * 2.6)
        prev = noise
    return out


def jingle(rng: random.Random, dur: float = 0.55) -> list[float]:
    """A handful of detuned high partials - sleigh bells, not a cymbal."""
    n = int(dur * RATE)
    out = [0.0] * n
    partials = [(2600 + rng.uniform(-260, 260), rng.uniform(0.5, 1.0))
                for _ in range(5)]
    for i in range(n):
        t = i / RATE
        v = 0.0
        for f, w in partials:
            v += w * math.sin(2 * math.pi * f * t)
        out[i] = v * math.exp(-t * 6.0) * 0.08
    return out
class Mix:
    """A mono float buffer with a couple of placement helpers."""

    def __init__(self, seconds: float):
        self.samples = [0.0] * int(round(seconds * RATE))

    def add(self, at_s: float, clip: list[float], gain: float = 1.0):
        if not clip:
            return
        start = int(round(at_s * RATE))
        if start < 0:
            clip = clip[-start:]
            start = 0
        end = min(len(self.samples), start + len(clip))
        buf = self.samples
        for i in range(end - start):
            buf[start + i] += clip[i] * gain


def beat_time(beat: float) -> float:
    return MUSIC_OFFSET_S + beat * BEAT_S


def build_instrumental(plan: list[str], rng: random.Random) -> Mix:
    mix = Mix(beat_time(TOTAL_BEATS) + TAIL_S)

    # pad: one chord per two bars (one per bar at the edges)
    bar = 0
    while bar < BARS:
        span = 1 if (bar < 4 or bar >= 36) else 2
        chord = plan[bar] or "Bb"
        dur = span * BAR_BEATS * BEAT_S
        for note in CHORDS[chord]:
            mix.add(beat_time(bar * BAR_BEATS),
                    tone(hz(note), dur, amp=0.085,
                         harmonics=((1, 1.0), (2, 0.30), (3, 0.12)),
                         attack=0.18, release=0.45, sustain=0.85),
                    gain=1.0)
        bar += span

    # bass: root on every beat, with an octave lift on the last beat of a bar
    for bar in range(BARS):
        chord = plan[bar] or "Bb"
        root = hz(ROOT_NOTE[chord])
        for beat in range(BAR_BEATS):
            f = root * (2.0 if beat == 3 else 1.0)
            dur = BEAT_S * 0.92
            mix.add(beat_time(bar * BAR_BEATS + beat),
                    tone(f, dur, amp=0.16,
                         harmonics=((1, 1.0), (2, 0.45), (3, 0.12)),
                         attack=0.004, release=0.06,
                         decay=0.22, sustain=0.15))

    # drums
    for bar in range(BARS):
        base = bar * BAR_BEATS
        full = 4 <= bar < 36
        for beat in range(BAR_BEATS):
            if full or beat in (0, 2):
                mix.add(beat_time(base + beat), kick(), 0.42)
            if full and beat in (1, 3):
                mix.add(beat_time(base + beat), snare(rng), 0.20)
        for eighth in range(8):
            if bar < 1:
                continue
            mix.add(beat_time(base + eighth * 0.5), hat(rng),
                    0.05 if eighth % 2 else 0.035)

    # sleigh bells
    if SONG_NAME == 'jingle':
        bell_bars = set(range(0, BARS))  # constant sleigh bells = instantly Jingle Bells
    else:
        bell_bars = set(range(0, 4)) | {8, 10, 16, 18, 24, 26, 32, 34, 36, 38}
    for bar in sorted(bell_bars):
        mix.add(beat_time(bar * BAR_BEATS), jingle(rng), 0.5)

    # front crash and a last one on the outro downbeat
    mix.add(beat_time(0), crash(rng), 0.45)
    mix.add(beat_time(36 * BAR_BEATS), crash(rng), 0.55)

    # Glock hook in intro so the tune is recognizable before vocals.
    if SONG_NAME in ('wish', 'wish_fr'):
        # "We wish you a merry Christmas" melody hook (Bb major)
        hook = [("F4",0.5),("Bb4",0.5),("Bb4",0.5),("C5",0.5),("Bb4",0.5),("A4",0.5),("G4",1.0),
                ("G4",0.5),("C5",0.5),("C5",0.5),("D5",0.5),("C5",0.5),("Bb4",0.5),("A4",1.0),
                ("F4",0.5),("D5",0.5),("D5",0.5),("Eb5",0.5),("D5",0.5),("C5",0.5),("Bb4",1.0),
                ("F4",0.5),("F4",0.5),("G4",1.0),("C5",1.0),("A4",1.0),("Bb4",2.0)]
        for at in (0.0, 16.0, 64.0, 128.0):
            t = at
            for note, beats in hook:
                mix.add(beat_time(t),
                        tone(hz(note), beats * BEAT_S * 0.82, amp=0.12,
                             harmonics=((1, 1.0), (2, 0.4), (3, 0.18)),
                             attack=0.002, release=0.10, decay=0.5, sustain=0.0),
                        gain=1.0)
                t += beats
    elif SONG_NAME == 'jingle':
        # "Jingle bells, jingle bells, jingle all the way / oh what fun..." melody
        hook = [("D4",0.5),("D4",0.5),("D4",1.0), ("D4",0.5),("D4",0.5),("D4",1.0),
                ("D4",0.5),("F4",0.5),("Bb3",0.75),("C4",0.25),("D4",2.0),
                ("Eb4",0.5),("Eb4",0.5),("Eb4",0.5),("Eb4",0.5),("Eb4",0.5),("D4",0.5),("D4",0.5),("D4",0.5),
                ("D4",0.5),("C4",0.5),("C4",0.5),("D4",0.5),("C4",1.0),("F4",1.0)]
        for repeat, at in ((0, 0.0), (1, 16.0), (2, 64.0), (3, 128.0)):
            t = at
            for note, beats in hook:
                mix.add(beat_time(t),
                        tone(hz(note), beats * BEAT_S * 0.82, amp=0.12,
                             harmonics=((1, 1.0), (2, 0.4), (3, 0.18)),
                             attack=0.002, release=0.10, decay=0.5, sustain=0.0),
                        gain=1.0)
                t += beats
    else:
        # The intro carries the chorus hook on a glock, so the tune is in the room
        # before anybody sings it.
        for repeat, at in ((0, 0.0), (1, 8.0)):
            lines_ = CHORUS[0]
            t = at
            for text, note, beats in lines_:
                mix.add(beat_time(t),
                        tone(hz(note) * 2.0, beats * BEAT_S * 0.8, amp=0.10,
                             harmonics=((1, 1.0), (2, 0.4), (3, 0.18)),
                             attack=0.002, release=0.10, decay=0.5, sustain=0.0),
                        gain=1.0)
                t += beats
    return mix


# ---------------------------------------------------------------------------
# the voice
# ---------------------------------------------------------------------------
def _f0(samples: list[float], fallback: float = 146.5) -> float:
    """Median YIN pitch of the voiced parts of one word.

    Zira's intonation moves within a word, and the chart is one pitch per
    word, so the median is the centre to shift. Measuring instead of assuming
    matters: a 20 Hz error is more than a semitone here.

    YIN, not plain autocorrelation. The obvious estimator octave-jumps on
    short words - it read "So" at 320 Hz and "town" at 302 Hz, exactly twice
    their real pitch - and a doubled reading halves the shift and drops the
    sung note an octave. The cumulative mean normalised difference picks the
    first period, so harmonics do not fool it. Decimated by four: 1 % at
    150 Hz is a sixth of a semitone, and this runs on every word.

    Only loud, confidently-periodic frames vote. A word opens with a quiet
    consonant (and "So" then glides 167 -> 140 Hz), and those frames have no
    YIN minimum below the threshold; including them made the median fall to
    the noise floor of the difference function (79 Hz on a properly shifted
    "So") and under-reported the shift by an octave.
    """
    step = 4
    sr = RATE / step
    win = int(0.04 * sr)
    lo = max(2, int(sr / 400.0))
    hi = min(int(sr / 70.0), win // 2)
    if hi <= lo:
        return fallback
    # Evenly spaced frames over the whole word: a long held note must not be
    # judged only by its attack, and a 2 s "town" has more windows than the
    # old first-eight cap ever looked at.
    span = max(1, len(samples) - win * step)
    starts = sorted({int(span * n / 11) // (win * step) * (win * step)
                     for n in range(12)})
    frames = []
    for start in starts:
        x = samples[start:start + win * step:step]
        if len(x) < win:
            continue
        mean = sum(x) / len(x)
        x = [v - mean for v in x]
        energy = sum(v * v for v in x) / len(x)
        if energy < 2e-4:
            continue
        diff = [0.0] * (hi + 1)
        for lag in range(1, hi + 1):
            s = 0.0
            for i in range(win - lag):
                d = x[i] - x[i + lag]
                s += d * d
            diff[lag] = s
        run, cmnd = 0.0, [1.0] * (hi + 1)
        for lag in range(1, hi + 1):
            run += diff[lag]
            cmnd[lag] = diff[lag] * lag / run if run > 1e-12 else 1.0
        best = None
        for lag in range(lo, hi):
            if cmnd[lag] < 0.16:
                while lag + 1 <= hi and cmnd[lag + 1] < cmnd[lag]:
                    lag += 1
                best = lag
                break
        if best is None:
            best = min(range(lo, hi), key=lambda lag: cmnd[lag])
        frames.append((energy, cmnd[best], sr / best))
    if not frames:
        return fallback
    peak = max(e for e, _, _ in frames)
    loud = [f for f in frames if f[0] >= 0.08 * peak]
    confident = [f for f in loud if f[1] <= 0.25]
    use = confident or loud
    return statistics.median(f[2] for f in use)


def default_voice() -> str:
    if VOCAL_NAME in ("santa_de", "wish_de", "jingle_de"):
        return christmas_de.KATJA
    return "Microsoft Hortense Desktop" if SONG_NAME in ("santa_fr", "wish_fr") else story.VOICE


def word_clip(text: str, note: str | None, dur_s: float,
              fallback_f0: float, voice: str | None = None) -> tuple[list[float], float, float]:
    """Synthesise one word, shift it to the note, and fit its slot."""
    # Slow the voice down for long notes first: WSOLA can stretch, but a word
    # stretched four times over sounds like a moan, not a held note.
    rate = 0 if dur_s < 0.9 else (-3 if dur_s < 1.5 else -6)
    voice = voice or default_voice()
    key = hashlib.sha1(f"{text}|{rate}|{voice}".encode()).hexdigest()[:12]
    wav = WORDS / f"{key}.wav"
    if not wav.exists():
        WORDS.mkdir(parents=True, exist_ok=True)
        story.say(text, wav, voice=voice, rate=rate)
    samples = story.trim(story.read_wav(wav))
    if not samples:
        return [], fallback_f0, fallback_f0
    samples = story.normalize(samples, 0.85)
    f0 = _f0(samples, fallback_f0)
    out_f0 = f0
    if note:
        ratio = max(0.55, min(2.4, hz(note) / max(60.0, f0)))
        samples = pitch_shifter.pitch_shift(samples, ratio, RATE)
        out_f0 = _f0(samples, hz(note))
    want = max(1, int(round(dur_s * RATE)))
    factor = want / len(samples)
    factor = max(0.55, min(2.3, factor))
    samples = pitch_shifter.stretch(samples, factor, RATE)
    # Compression has a floor: a two-syllable word cannot become an eighth
    # note without disappearing. Let it spill into the next slot (up to 1.25x)
    # rather than slicing off its last consonant; singing overlaps anyway.
    # Spoken lines (no note) get more room so phrases aren't chopped.
    limit = 3.0 if note is None else 1.25
    if len(samples) > int(want * limit):
        samples = samples[:int(want * limit)]
    # Short fades so independently-synthesised words never click together.
    fade = min(int(0.008 * RATE), len(samples) // 3)
    for i in range(fade):
        g = i / fade
        samples[i] *= g
        samples[-1 - i] *= g
    return samples, f0, out_f0


def build_vocal(events: list[dict], clock=beat_time, beat_s: float = BEAT_S,
                length_s: float | None = None) -> Mix:
    mix = Mix(length_s if length_s is not None else beat_time(TOTAL_BEATS) + TAIL_S)
    f0s, worst, off = [], 0.0, None
    for n, ev in enumerate(events, 1):
        dur = ev["beats"] * beat_s
        clip, f0, out = word_clip(ev["text"], ev["note"], dur, 146.5,
                                  ev.get("voice") or default_voice())
        f0s.append(f0)
        if ev["note"]:
            cents = abs(1200.0 * math.log2(out / hz(ev["note"])))
            if cents > worst:
                worst, off = cents, (ev["text"], ev["note"], out)
        mix.add(clock(ev["beat"]), clip, 0.9)
        print(f"  voice {n:3d}/{len(events)}  {ev['text']:<12} "
              f"{ev['note'] or 'spoken':>5}  {dur:4.2f}s  F0 {f0:5.1f} Hz",
              flush=True)
    if f0s:
        print(f"  median source F0: {statistics.median(f0s):.1f} Hz")
        if off:
            print(f"  worst note error: {worst:.0f} cents "
                  f"({off[0]} -> {off[1]}, measured {off[2]:.1f} Hz)")
        (WORK / "f0.json").write_text(json.dumps(f0s), encoding="utf-8")
    return mix


def duck(inst: list[float], vox: list[float], amount: float = 0.35,
         attack_s: float = 0.12, release_s: float = 0.35) -> list[float]:
    """Pull the band back under the voice, like a compressor's sidechain."""
    hop = max(1, int(0.02 * RATE))
    smooth = 0.0
    up = 1.0 / max(1.0, attack_s / 0.02)
    down = 1.0 / max(1.0, release_s / 0.02)
    for start in range(0, len(inst), hop):
        end = min(len(inst), start + hop)
        peak = 0.0
        for i in range(start, end):
            v = abs(vox[i])
            if v > peak:
                peak = v
        target = min(1.0, peak * 4.0)
        smooth += (target - smooth) * (up if target > smooth else down)
        g = 1.0 - amount * smooth
        for i in range(start, end):
            inst[i] *= g
    return inst


def build_song(audio_id: int, stems: bool = False):
    """Return (mix, words, chord plan, dry band, voice), stems only if asked.

    The stems are for listening tests: a wrong note or a chopped word is much
    easier to hear in the voice alone than through a full mix.
    """
    plan = chord_plan()
    events = vocal_events()
    rng = random.Random(20261225)
    if VOCAL_NAME == 'jingle_de':
        # Real Jingle Bells (Kevin MacLeod, CC BY 3.0), already trimmed/faded
        # to the 68.5 s show duration in 11/085.mp3, with German sung lyrics
        # aligned to its 180 BPM beat grid.
        print("real Jingle Bells + German vocals ...", flush=True)
        real = christmas_de.load_real_jingle(BUILD / "11" / "085.mp3", RATE)
        mix = Mix(len(real) / RATE)
        mix.samples = list(real)
        vox = build_vocal(events, clock=christmas_de.real_beat_time,
                          beat_s=christmas_de.REAL_BEAT_S,
                          length_s=len(real) / RATE)
        duck(mix.samples, vox.samples, amount=0.42)
        for i, v in enumerate(vox.samples):
            mix.samples[i] += v * 0.9
        top = max((abs(v) for v in mix.samples), default=0.0)
        if top > 1e-6:
            mix.samples = [v * 0.92 / top for v in mix.samples]
        return mix, events, plan, None, None

    print("instrumental ...", flush=True)
    inst = build_instrumental(plan, rng)
    print("voice ...", flush=True)
    vox = build_vocal(events)
    dry = list(inst.samples) if stems else None
    duck(inst.samples, vox.samples, amount=0.32)
    voice = list(vox.samples) if stems else None
    for i, v in enumerate(vox.samples):
        inst.samples[i] += v
    del vox
    top = max((abs(v) for v in inst.samples), default=0.0)
    if top > 1e-6:
        g = 0.92 / top
        inst.samples = [v * g for v in inst.samples]
        if stems:
            dry = [v * g for v in dry]
            voice = [v * g for v in voice]
    return inst, events, plan, dry, voice


# ---------------------------------------------------------------------------
# the dance
# ---------------------------------------------------------------------------
def load_bank(folder: Path) -> dict[str, list[dict]]:
    if not folder.is_dir():
        raise SystemExit(
            f"{folder} has no factory dances. Copy the card's Action/*.sh there "
            f"(or pass --bank), then run again.")
    out = {}
    for path in sorted(folder.glob("*.sh")):
        out[path.stem] = shdecode.frames(path)["records"]
    return out


def phrase_poses(bank: dict[str, list[dict]], code: str) -> list[dict]:
    m = re.fullmatch(r"([A-Z]{2}):(\d+)-(\d+)", code)
    if not m:
        raise SystemExit(f"bad phrase {code!r}; expected e.g. LB:1-10")
    track, a, b = TRACKS.get(m.group(1)), int(m.group(2)), int(m.group(3))
    if track is None or track not in bank:
        raise SystemExit(f"phrase {code}: no track {m.group(1)} in the bank")
    recs = bank[track]
    if not (0 <= a <= b < len(recs)):
        raise SystemExit(f"phrase {code}: indices out of range (0..{len(recs) - 1})")
    return [dict(r["mag"]) for r in recs[a:b + 1]]


def dance_events(bank: dict[str, list[dict]]) -> list[tuple[float, dict]]:
    """Flatten the set list onto the beat grid.

    Each phrase is laid over its bars with its own keyframes, so a phrase with
    more keys moves faster. The last key of a phrase and the first key of the
    next both land on the bar line and are both near factory rest, so the
    duplicate is dropped and the join costs one small transition.
    """
    events: list[tuple[float, dict]] = []
    for start_bar, code, bars in SHOW:
        poses = phrase_poses(bank, code)
        n = len(poses) - 1
        span = bars * BAR_BEATS
        for j, pose in enumerate(poses):
            beat = start_bar * BAR_BEATS + round(span * j / n * 2.0) / 2.0
            if events and beat <= events[-1][0]:
                continue
            events.append((float(beat), pose))
    events.sort(key=lambda e: e[0])
    # One last all-zero record, after the music, so the robot is standing.
    last_beat = events[-1][0]
    events.append((float(max(TOTAL_BEATS, math.ceil(last_beat)) + 1.0),
                   {name: 0 for name in shdecode.ORDER}))
    return events


def calibration_events() -> list[tuple[float, dict]]:
    """8 bars of a head nod on every beat, nothing else moves.

    The point of calibration is to see whether a keyframe lands on the audible
    beat. A head nod is as readable as a full pose and has no body clearance
    problem: every arm, leg, knee, ankle and foot slot stays at zero for the
    whole script. The downbeat is marked by a deeper nod (60 counts) rather
    than by moving an arm, because an invented arm target is exactly what ran
    the left forearm into the torso on the first attempt.
    """
    rest = {name: 0 for name in shdecode.ORDER}
    events = []
    for beat in range(32):
        pose = dict(rest)
        if beat % 2 == 0:
            pose["head"] = 60 if beat % 4 == 0 else 40
        events.append((float(beat), pose))
    # Finish standing, exactly on the grid, so the last arrival is measurable.
    events.append((32.0, dict(rest)))
    return events


# ---------------------------------------------------------------------------
# timing
# ---------------------------------------------------------------------------
def load_timing() -> dict:
    """Optional calibration: a scale/offset on travel_ms, or per-speed times."""
    if TIMING.exists():
        data = json.loads(TIMING.read_text(encoding="utf-8"))
        print(f"timing: {TIMING.relative_to(ROOT)} scale={data.get('scale', 1.0)} "
              f"offset={data.get('offset', 0.0)}")
        return data
    return {}


def travel(speed: int, timing: dict) -> float:
    per = timing.get("per_speed") or {}
    if str(speed) in per:
        return float(per[str(speed)])
    return shdecode.travel_ms(speed) * float(timing.get("scale", 1.0)) + \
        float(timing.get("offset", 0.0))


def lead_ms(timing: dict) -> float:
    """Measured delay before the first keyframe; shdecode only guessed it."""
    return float(timing.get("lead_ms", shdecode.LEAD_MS))


def choose_speeds(events: list[tuple[float, dict]], timing: dict,
                  rate_cap: float = RATE_CAP) -> list[int]:
    """Pick byte 28 per record to land on the target clock.

    Greedy is enough because every step can get within half a 64 Hz tick: the
    grid gaps are 250 ms multiples and the travel table has entries either
    side of each. Absolute error is what the next choice sees, so a 483 ms
    record followed by a 513 ms one averages to the 500 ms beat.

    `rate_cap` is a safety ceiling, not factory behaviour: no joint may change
    faster than that many magnitude counts per millisecond. It excluded a
    speed only when the shortest travel the table offers would still be too
    fast for this particular pose change, so the cost is a few late arrivals
    rather than a different dance.
    """
    targets = [beat_time(beat) * 1000.0 for beat, _ in events]
    speeds, at = [], 0.0
    if len(targets) > 1:
        gaps = [targets[i] - targets[i - 1] for i in range(1, len(targets))]
        typical = statistics.median(gaps)
        centre = min(range(15, 51), key=lambda s: abs(travel(s, timing) - typical))
    else:
        centre = 27
    prev = None
    for i, (target, (_, pose)) in enumerate(zip(targets, events)):
        need = 0.0
        if prev is not None and rate_cap > 0:
            delta = max(abs(pose[name] - prev[name]) for name in pose)
            need = delta / rate_cap
        best = None
        for speed in range(15, 51):
            dur = travel(speed, timing)
            if dur + 1e-9 < need:
                continue
            reach = at + dur + (lead_ms(timing) if i == 0 else 0.0)
            err = abs(reach - target)
            # A tiny nudge towards the phrase's typical speed, so equal-error
            # choices do not flip between 26 and 28 for no musical reason.
            err += abs(speed - centre) * 0.02
            if best is None or err < best[0]:
                best = (err, speed, reach)
        if best is None:
            # Even the slowest record is faster than the cap allows. Nothing
            # safer exists in this file format, so take the slowest and let it
            # arrive late rather than silently break the ceiling.
            speed = 50
            reach = at + travel(speed, timing) + (lead_ms(timing) if i == 0 else 0.0)
            best = (abs(reach - target), speed, reach)
        _, speed, reach = best
        speeds.append(speed)
        at = reach
        prev = pose
    return speeds


def write_script(path: Path, events: list[tuple[float, dict]],
                 audio_id: int, timing: dict,
                 rate_cap: float = RATE_CAP) -> list[dict]:
    targets = [beat_time(beat) * 1000.0 for beat, _ in events]
    speeds = choose_speeds(events, timing, rate_cap)
    data = bytearray()
    rows = []
    for i, ((beat, pose), speed) in enumerate(zip(events, speeds)):
        rec = bytearray(32)
        for k, name in enumerate(shdecode.ORDER):
            rec[4 + k] = max(0, min(255, int(pose.get(name, 0))))
        rec[28] = speed
        rec[29] = 0
        if i == 0:
            rec[30], rec[31] = 0x0B, audio_id & 0xFF
        elif i == len(events) - 1:
            rec[30] = rec[31] = 0xFB
        else:
            rec[30] = rec[31] = 0xFC
        data += rec
        rows.append({
            "i": i, "beat": beat, "t_ms": round(targets[i]),
            "speed": speed, "tag": rec[30:32].hex(),
            "mag": max(pose.values()) if pose else 0,
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data))
    return rows


# ---------------------------------------------------------------------------
# preview and artifacts
# ---------------------------------------------------------------------------
def write_timeline(path: Path, rows: list[dict], events: list[dict],
                   plan: list[str]) -> None:
    bars = len(plan)
    lines = ["# Christmas performance timeline", "",
             f"{bars} bars at {BPM} BPM = {bars * BAR_BEATS} beats = "
             f"{bars * BAR_BEATS * BEAT_S:.1f}s, audio beat 0 at "
             f"{MUSIC_OFFSET_S:.2f}s", "",
             "| # | beat | clock | speed | max |", "|--:|-----:|------:|------:|----:|"]
    for r in rows:
        lines.append(f"| {r['i']} | {r['beat']:5.1f} | {r['t_ms'] / 1000:6.2f}s | "
                     f"{r['speed']:2d} | {r['mag']:3d} |")
    lines += ["", "## words", "", "| beat | clock | note | beats | word |",
              "|-----:|------:|------|------:|------|"]
    for ev in events:
        lines.append(f"| {ev['beat']:5.1f} | {beat_time(ev['beat']):6.2f}s | "
                     f"{ev['note'] or '-':<4} | {ev['beats']:4.1f} | {ev['text']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_actions_js(path: Path, rows: list[dict],
                     events: list[tuple[float, dict]]) -> None:
    """A K1ACTIONS-shaped module, so the WebGL page can preview the dance.

    Load `webgl/k1/src/actions.js` first, then this file: it appends one move
    and its name to the phone's list. The page times each frame from the same
    record model the card uses.
    """
    frames = []
    for (beat, pose), row in zip(events, rows):
        frames.append({"t": round(beat_time(beat), 3),
                       "mag": {k: int(pose.get(k, 0)) for k in shdecode.ORDER}})
    doc = {
        "name": "Xmas Show",
        "folder": "SpeAction",
        "source": "SpeAction/xmas",
        "order": list(shdecode.ORDER),
        "duration_ms": round(beat_time(TOTAL_BEATS) * 1000),
        "clock": "generated",
        "frames": frames,
    }
    text = ("/* Generated by tools/christmas.py - not committed. */\n"
            "window.K1ACTIONS = window.K1ACTIONS || {};\n"
            f"window.K1ACTIONS[\"xmasshow\"] = {json.dumps(doc)};\n"
            "window.K1ACTION_LIST = (window.K1ACTION_LIST || []).concat([\"xmashow\"]);\n")
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# card copy
# ---------------------------------------------------------------------------
def copy_to_card(card: Path, files: list[tuple[Path, Path]], force: bool) -> int:
    if not (card / "Warning instructions.txt").exists():
        raise SystemExit(f"{card} does not look like a K1 card "
                         f"(no 'Warning instructions.txt'). Is the robot plugged in?")
    backup = BUILD / "backup"
    for src, rel in files:
        dest = card / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            same = dest.read_bytes() == src.read_bytes()
            if same:
                print(f"already there  {rel}")
                continue
            if not force:
                raise SystemExit(
                    f"{dest} exists and is not this build. Refusing to replace a "
                    f"factory file without --force (it would also be backed up).")
            saved = backup / rel
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, saved)
            print(f"backed up      {rel} -> {saved.relative_to(ROOT)}")
        shutil.copy2(src, dest)
        print(f"copied         {rel}  ({src.stat().st_size} bytes)")
    return 0


# ---------------------------------------------------------------------------
# calibration analysis
# ---------------------------------------------------------------------------
def analyse(path: Path) -> int:
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = ast.literal_eval(raw)
    # `k1ctl.py routine --json` nests the trace in a step; `actionPath --json`
    # is one result with the trace at the top.
    trace = data.get("trace") if isinstance(data, dict) else None
    if not trace:
        steps = data.get("results") if isinstance(data, dict) else data
        if not isinstance(steps, list) or not steps:
            raise SystemExit(f"{path}: no routine results")
        for step in steps:
            if isinstance(step, dict) and step.get("trace"):
                trace = step["trace"]
                break
    if not trace:
        raise SystemExit(f"{path}: no progress trace in the result")
    if isinstance(trace[0], (list, tuple)):
        trace = [p[0] for p in trace]           # (ms offset, percent)
    print(f"{len(trace)} progress points from {path.name}")

    script = CAL / "SpeAction" / "xmas_cal.sh"
    if not script.exists():
        raise SystemExit(f"{script} is missing; rebuild the calibration first")
    speeds = [r[28] for r in shdecode.records(script)]
    model = [shdecode.travel_ms(s) for s in speeds]
    n = min(len(trace), len(model))
    if len(trace) != len(model):
        print(f"note: {len(trace)} points, script has {len(model)} records")
    print(f"{'#':>3} {'speed':>5} {'model':>8} {'trace':>8} {'err':>7}")
    errs = []
    at = 0.0
    for i in range(n):
        at += model[i] + (shdecode.LEAD_MS if i == 0 else 0.0)
        err = trace[i] - at
        errs.append(err)
        if i < 6 or i % 8 == 7 or i == n - 1:
            print(f"{i:3d} {speeds[i]:5d} {at/1000:7.3f}s {trace[i]/1000:7.3f}s "
                  f"{err:+6.0f}ms")
    print(f"mean model error {statistics.mean(errs):+.0f} ms, "
          f"drift {errs[-1] - errs[0]:+.0f} ms over {n} records")

    # Fit measured gaps against the model's own per-record travel, not against
    # the ideal 500 ms grid: the speeds deliberately alternate either side of
    # the beat, and that alternation is exactly what identifies the scale.
    gaps = [trace[i] - trace[i - 1] for i in range(1, n)]
    expected = model[1:n]
    if gaps and sum(m * m for m in expected) > 0:
        scale = (sum(g * m for g, m in zip(gaps, expected))
                 / sum(m * m for m in expected))
        offset = statistics.mean(g - scale * m for g, m in zip(gaps, expected))
        # With travel fitted, whatever is left of the first arrival is the
        # lead-in, which the model called 110 ms by assumption.
        lead = trace[0] - (scale * model[0] + offset)
        print(f"recommended timing: scale {scale:.4f}, offset {offset:+.1f} ms "
              f"per record, lead {lead:.0f} ms")
        TIMING.write_text(json.dumps({
            "scale": round(scale, 4),
            "offset": round(offset, 1),
            "lead_ms": round(lead, 1),
            "source": path.name,
        }, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {TIMING.relative_to(ROOT)}")
    return 0


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def run_plan(bank: dict[str, list[dict]], rate_cap: float = RATE_CAP) -> None:
    events = dance_events(bank)
    timing = load_timing()
    targets = [beat_time(b) * 1000.0 for b, _ in events]
    speeds = choose_speeds(events, timing, rate_cap)
    at, rows, worst = 0.0, [], 0
    for i, (beat, pose) in enumerate(events):
        at += travel(speeds[i], timing) + (lead_ms(timing) if i == 0 else 0.0)
        err = at - targets[i]
        worst = max(worst, abs(err))
        rows.append((i, beat, targets[i], at, speeds[i], max(pose.values()), err))
    print(f"{len(events)} keyframes over {TOTAL_BEATS} beats, "
          f"rate cap {rate_cap:g} counts/ms, worst error {worst:.0f} ms")
    fastest = (0.0, 0)
    for i in range(1, len(events)):
        delta = max(abs(events[i][1][name] - events[i - 1][1][name])
                    for name in events[i][1])
        dur = travel(speeds[i], timing)
        rate = delta / dur if dur else 0.0
        if rate > fastest[0]:
            fastest = (rate, i)
    print(f"fastest joint {fastest[0]:.3f} counts/ms at record {fastest[1]} "
          f"(beat {events[fastest[1]][0]:.1f})")
    for row in rows[:6] + rows[-6:]:
        print(f"  {row[0]:3d} beat {row[1]:5.1f}  target {row[2]/1000:6.3f}s  "
              f"pred {row[3]/1000:6.3f}s  err {row[6]:+4.0f}ms  speed {row[4]}")


def build_show(bank: dict[str, list[dict]], calibrate: bool,
               no_audio: bool, stems: bool = False,
               rate_cap: float = RATE_CAP) -> None:
    events = calibration_events() if calibrate else dance_events(bank)
    out = CAL if calibrate else BUILD
    audio_id = CAL_AUDIO_ID if calibrate else FINAL_AUDIO_ID
    name = "xmas_cal" if calibrate else "xmas"

    rows = write_script(out / "SpeAction" / f"{name}.sh", events,
                        audio_id, load_timing(), rate_cap)
    print(f"script  {out / 'SpeAction' / (name + '.sh')}  "
          f"{len(events)} records, {len(events) * 32} bytes")

    if no_audio:
        return
    print(f"music   {BARS if not calibrate else 8} bars ...", flush=True)
    if calibrate:
        # A bare metronome plus a soft bed: the kick is the beat, the bar
        # downbeat is brighter. Nothing to distract the eye from the pose.
        rng = random.Random(7)
        mix = Mix(beat_time(32) + TAIL_S)
        for beat in range(32):
            mix.add(beat_time(beat), kick(), 0.5)
            down = beat % 4 == 0
            mix.add(beat_time(beat),
                    tone(hz("Bb4" if down else "F4"), 0.12, amp=0.16,
                         harmonics=((1, 1.0), (2, 0.5)),
                         attack=0.001, release=0.05, decay=0.12, sustain=0.0),
                    1.0)
            if down:
                mix.add(beat_time(beat), jingle(rng), 0.55)
        for bar in range(8):
            for note in CHORDS["Bb"]:
                mix.add(beat_time(bar * 4), tone(hz(note), 4 * BEAT_S,
                                                 amp=0.05, attack=0.2,
                                                 release=0.4, sustain=0.8))
        events_v = []
        plan = ["Bb"] * 8
    else:
        mix, events_v, plan, dry, voice = build_song(audio_id, stems)

    mp3 = out / "11" / f"{audio_id:03d}.mp3"
    mp3.parent.mkdir(parents=True, exist_ok=True)
    try:
        story.write_mp3(mp3, mix.samples)
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"{exc}. MP3 encoding needs the Windows interpreter that has "
            f"lameenc in .audio-libs:\n  "
            f'$PY tools/christmas.py {"--cal" if calibrate else ""}') from exc
    print(f"audio   {mp3}  ({mp3.stat().st_size} bytes)")

    write_timeline(out / "timeline.md", rows, events_v, plan)
    (out / "timeline.json").write_text(json.dumps({
        "bpm": BPM, "bars": BARS if not calibrate else 8,
        "music_offset_s": MUSIC_OFFSET_S,
        "audio_id": audio_id,
        "records": rows,
        "words": events_v,
    }, indent=2) + "\n", encoding="utf-8")
    preview = out / "preview.mp3"
    story.write_mp3(preview, mix.samples)
    print(f"preview {preview}  ({len(mix.samples) / RATE:.1f}s)")
    if stems and not calibrate:
        story.write_mp3(out / "voice.mp3", voice)
        story.write_mp3(out / "band.mp3", dry)
        start = int(beat_time(16) * RATE)
        stop = int(beat_time(48) * RATE)
        story.write_mp3(out / "excerpt.mp3", mix.samples[start:stop])
        print(f"stems   voice.mp3, band.mp3, excerpt.mp3 "
              f"({(stop - start) / RATE:.1f}s from {start / RATE:.1f}s)")
    if not calibrate:
        write_actions_js(BUILD / "xmas_action.js", rows, events)
        print(f"webgl   {BUILD / 'xmas_action.js'}")


def bench_row(name: str) -> dict | None:
    """The robot's measured bench result for one action, if we have it."""
    path = ROOT / "build" / "bench" / "all68.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    for row in data.get("rows", []):
        if row.get("name") == name:
            return row
    return None


def measured_arrivals(name: str, count: int) -> list[float] | None:
    """Keyframe arrival times from the robot's own progress trace.

    The trace reports a percentage per record. Those percentages are not evenly
    spaced, so the first time each distinct value appears is the measured
    arrival for that record. Only use the trace when it has exactly as many
    distinct values as the file has records; otherwise fall back to the model.
    """
    row = bench_row(name)
    trace = (row or {}).get("trace")
    if not trace:
        return None
    first: dict[int, float] = {}
    for t, pct in trace:
        first.setdefault(int(pct), float(t))
    arrivals = [first[p] for p in sorted(first)]
    if len(arrivals) != count:
        return None
    return arrivals


def build_existing_dance(bank: dict[str, list[dict]], name: str,
                         no_audio: bool = False,
                         stems: bool = False) -> None:
    """Use one complete factory dance and change only its first audio tag.

    This is the safe alternative to re-timing a collage: every pose, speed and
    emphasis byte is the factory's own, in the factory's own order, so the
    robot performs a sequence its designers already ran. The only edit is bytes
    30..31 of record 0, which select the soundtrack. The dance keeps its own
    declared clock, so it lasts exactly as long as the factory dance does.
    """
    by_key = {k.lower(): k for k in bank}
    key = by_key.get(name.strip().lower())
    if key is None:
        raise SystemExit(f"no factory dance named {name!r}; choose from "
                         f"{', '.join(sorted(bank))}")
    src = BANK / f"{key}.sh"
    original = src.read_bytes()
    if not original or len(original) % shdecode.RECORD:
        raise SystemExit(f"{src}: not a whole number of records")
    records = shdecode.frames(src)["records"]

    built = bytearray(original)
    built[30:32] = bytes((0x0B, FINAL_AUDIO_ID & 0xFF))
    diffs = [i for i, (a, b) in enumerate(zip(original, built)) if a != b]
    unexpected = [i for i in diffs if i not in (30, 31)]
    if unexpected:
        raise SystemExit(f"refusing to write: bytes {unexpected} changed")

    out = BUILD / "SpeAction" / "xmas.sh"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(built))
    print(f"dance   {key}  {len(records)} records, {len(built)} bytes")
    print(f"script  {out}")
    print(f"edit    record 0 tag only -> {built[30:32].hex()} "
          f"(audio {FINAL_AUDIO_ID:03d}.mp3)")

    # The bench trace is the robot's own measured clock for this action. Use it
    # for the preview and report so the WebGL page matches what the card does,
    # including the factory's pauses, rather than our per-record model.
    arrivals = measured_arrivals(key, len(records))
    if arrivals:
        duration_ms = arrivals[-1]
        clock = "measured"
    else:
        timing = load_timing()
        arrivals, at = [], lead_ms(timing)
        for i, rec in enumerate(records):
            arrivals.append(at)
            at += travel(rec["speed"], timing) + shdecode.FLAG_MS * rec["flags"]
        duration_ms = arrivals[-1]
        clock = "modelled"

    legs = ["leftThigh", "leftCalf", "leftAnkle", "rightThigh", "rightCalf",
            "rightAnkle", "leftHip", "leftFoot", "rightHip", "rightFoot"]
    max_leg = max(r["mag"][j] for r in records for j in legs)
    rates = []
    for i in range(1, len(records)):
        delta = max(abs(records[i]["mag"][j] - records[i - 1]["mag"][j])
                    for j in records[i]["mag"])
        dur = shdecode.travel_ms(records[i]["speed"])
        rates.append((delta / dur, i))
    fastest = max(rates) if rates else (0.0, 0)

    row = bench_row(key) or {}
    report = {
        "source": key,
        "folder": src.parent.name,
        "records": len(records),
        "bytes": len(built),
        "unchanged_factory_bytes": len(original) - len(diffs),
        "changed_bytes": [30, 31],
        "first_tag": built[30:32].hex(),
        "audio_id": FINAL_AUDIO_ID,
        "declared_ms": row.get("declared_ms"),
        "measured_ms": row.get("measured_ms"),
        "clock": clock,
        "clock_end_ms": round(duration_ms, 1),
        "max_leg_slot": max_leg,
        "fastest_rate_counts_ms": round(fastest[0], 3),
        "fastest_at_record": fastest[1],
    }
    (BUILD / "dance.json").write_text(json.dumps(report, indent=2) + "\n",
                                      encoding="utf-8")
    print(f"clock   {clock}, ends {duration_ms / 1000:.2f}s "
          f"(factory declared {row.get('declared_ms', 0) / 1000:.2f}s)")
    print(f"legs    largest leg/foot slot {max_leg} counts; "
          f"fastest joint {fastest[0]:.2f} counts/ms")

    lines = ["# Factory dance as performed", "",
             f"- source: `{src.parent.name}/{key}.sh`",
             f"- records: {len(records)}",
             "- changed bytes: record 0 tag only (`" +
             built[30:32].hex() + "`); every pose, speed and flag byte is factory",
             f"- clock: {clock}, ends {duration_ms / 1000:.2f}s",
             f"- audio: `11/{FINAL_AUDIO_ID:03d}.mp3`", "",
             "| # | clock | speed | flags | max | tag |",
             "|--:|------:|------:|------:|----:|-----|"]
    for i, rec in enumerate(records):
        lines.append(f"| {i} | {arrivals[i] / 1000:6.2f}s | {rec['speed']:2d} | "
                     f"{rec['flags']:2d} | {max(rec['mag'].values()):3d} | "
                     f"{rec['tag']} |")
    (BUILD / "dance.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"report  {BUILD / 'dance.md'}")

    # A measured preview: the WebGL page times each factory keyframe from the
    # robot's own trace, so the dance and the preview agree.
    frames = [{"t": round(arrivals[i] / 1000.0, 3),
               "mag": {j: int(records[i]["mag"][j]) for j in shdecode.ORDER}}
              for i in range(len(records))]
    doc = {
        "name": key,
        "folder": "SpeAction",
        "source": "SpeAction/xmas",
        "order": list(shdecode.ORDER),
        "duration_ms": round(duration_ms),
        "clock": clock,
        "frames": frames,
    }
    text = ("/* Generated by tools/christmas.py - not committed. */\n"
            "window.K1ACTIONS = window.K1ACTIONS || {};\n"
            f"window.K1ACTIONS[\"xmasshow\"] = {json.dumps(doc)};\n"
            "window.K1ACTION_LIST = (window.K1ACTION_LIST || []).concat([\"xmashow\"]);\n")
    (BUILD / "xmas_action.js").write_text(text, encoding="utf-8")
    print(f"webgl   {BUILD / 'xmas_action.js'}")

    if no_audio:
        if not (BUILD / "11" / f"{FINAL_AUDIO_ID:03d}.mp3").exists():
            raise SystemExit("no audio yet; rerun without --no-audio")
        print("audio   kept existing mix")
        return
    print(f"music   {BARS} bars ...", flush=True)
    mix, events_v, plan, dry, voice = build_song(FINAL_AUDIO_ID, stems)
    mp3 = BUILD / "11" / f"{FINAL_AUDIO_ID:03d}.mp3"
    mp3.parent.mkdir(parents=True, exist_ok=True)
    try:
        story.write_mp3(mp3, mix.samples)
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"{exc}. MP3 encoding needs the Windows interpreter that has "
            f"lameenc in .audio-libs:\n  "
            f'$PY tools/christmas.py --dance "{key}"') from exc
    print(f"audio   {mp3}  ({mp3.stat().st_size} bytes)")
    write_timeline(BUILD / "timeline.md", [], events_v, plan)
    (BUILD / "timeline.json").write_text(json.dumps({
        "bpm": BPM, "bars": BARS, "music_offset_s": MUSIC_OFFSET_S,
        "audio_id": FINAL_AUDIO_ID, "dance": key, "records": [],
        "words": events_v,
    }, indent=2) + "\n", encoding="utf-8")
    story.write_mp3(BUILD / "preview.mp3", mix.samples)
    print(f"preview {BUILD / 'preview.mp3'}  "
          f"({len(mix.samples) / RATE:.1f}s)")
    if stems:
        story.write_mp3(BUILD / "voice.mp3", voice)
        story.write_mp3(BUILD / "band.mp3", dry)
        start = int(beat_time(16) * RATE)
        stop = int(beat_time(48) * RATE)
        story.write_mp3(BUILD / "excerpt.mp3", mix.samples[start:stop])


def extend_mix_with_outro(mix: Mix, total_s: float, plan: list[str]) -> Mix:
    """Append a gentle instrumental outro so the mix covers the full show."""
    need = int(round(total_s * RATE)) - len(mix.samples)
    if need <= 0:
        return mix
    out = Mix(total_s + 1.0)
    out.samples[:len(mix.samples)] = list(mix.samples)
    # Hold the final chord as a soft pad, with sparse bells, then fade.
    chord = plan[-1] if plan else "Bb"
    rng = random.Random(99)
    start_s = len(mix.samples) / RATE
    extra_s = need / RATE
    # pad: same voicing as the main song
    for note in CHORDS.get(chord, CHORDS["Bb"]):
        clip = tone(hz(note), extra_s + 1.0, amp=0.07,
                    harmonics=((1, 1.0), (2, 0.30), (3, 0.12)),
                    attack=0.18, release=0.8, sustain=0.85)
        out.add(start_s, clip, 1.0)
    # a soft bass root pulse every beat
    root = hz(ROOT_NOTE.get(chord, ROOT_NOTE["Bb"]))
    t = start_s
    beat = 0
    while t < total_s - 0.5:
        f = root * (2.0 if beat % 4 == 3 else 1.0)
        out.add(t, tone(f, BEAT_S * 0.9, amp=0.10,
                        harmonics=((1, 1.0), (2, 0.45), (3, 0.12)),
                        attack=0.01, release=0.12, decay=0.6, sustain=0.0), 1.0)
        t += BEAT_S
        beat += 1
    # a few soft bells
    t = start_s + 0.5
    while t < total_s - 1.5:
        out.add(t, jingle(rng), 0.16)
        t += 2.0
    # fade last 2 seconds
    fade_n = min(int(2.0 * RATE), len(out.samples))
    for i in range(fade_n):
        g = 1.0 - i / fade_n
        out.samples[len(out.samples) - fade_n + i] *= g
    return out


def build_combined_dance(bank: dict[str, list[dict]], names: list[str],
                         no_audio: bool = False, stems: bool = False) -> None:
    """Concatenate complete factory dances/stunts; change only audio tags.

    All pose, speed and flag bytes are preserved byte-for-byte. The first
    record's tag becomes the Christmas audio id; any other 0bxx/01xx audio
    tags inside the combined stream are neutralised to fcfc so they cannot
    switch the soundtrack mid-show. The final record keeps its original end
    tag (fbfb/fcfc) from the last component.
    """
    components = []
    by_key = {k.lower(): k for k in bank}
    # also allow ProAction/SpeAction names not in the Action bank
    lookup = dict(by_key)
    card_candidates = [Path.home() / "K1Copy", ROOT / "K1Copy"]
    for card_root in card_candidates:
        for folder in ("ProAction", "SpeAction", "Action"):
            d = card_root / folder
            if d.exists():
                for p in d.glob("*.sh"):
                    lookup.setdefault(p.stem.lower(), p.stem)

    for raw in names:
        name = raw.strip()
        if not name:
            continue
        key = by_key.get(name.lower())
        src = BANK / f"{key}.sh" if key else None
        if src is None or not src.exists():
            # search other folders
            found = None
            card_candidates = [Path.home() / "K1Copy", ROOT / "K1Copy"]
            for card_root in card_candidates:
                for folder in ("ProAction", "SpeAction", "Action"):
                    q = card_root / folder / f"{name}.sh"
                    if q.exists():
                        found = q
                        key = q.stem
                        break
                    # case-insensitive
                    d = card_root / folder
                    if d.exists():
                        for qq in d.glob("*.sh"):
                            if qq.stem.lower() == name.lower():
                                found = qq
                                key = qq.stem
                                break
                    if found:
                        break
                if found:
                    break
            if found is None:
                raise SystemExit(f"no factory action named {name!r}")
            src = found
        original = src.read_bytes()
        if not original or len(original) % shdecode.RECORD:
            raise SystemExit(f"{src}: not a whole number of records")
        recs = list(shdecode.records(src))
        frames = shdecode.frames(src)["records"]
        components.append({
            "name": key, "src": src, "bytes": original, "recs": recs,
            "frames": frames,
        })

    if not components:
        raise SystemExit("no dance components given")

    # Build combined bytes.
    combined = bytearray()
    comp_offsets = []  # (start_record_index, component)
    for comp in components:
        comp_offsets.append((len(combined) // shdecode.RECORD, comp))
        combined.extend(comp["bytes"])

    total_records = len(combined) // shdecode.RECORD

    # Tag normalisation: first record gets Christmas audio tag.
    # Any other 0bxx/01xx audio tag becomes fcfc. fbfb preserved.
    def is_audio_tag(tag: bytes) -> bool:
        return len(tag) == 2 and tag not in (b"\xfc\xfc", b"\xfb\xfb")

    changed = []
    # set first record
    old0 = bytes(combined[30:32])
    combined[30:32] = bytes((0x0B, FINAL_AUDIO_ID & 0xFF))
    if bytes(combined[30:32]) != old0:
        changed.append((0, 30, old0, bytes(combined[30:32])))

    for i in range(1, total_records):
        off = i * shdecode.RECORD
        tag = bytes(combined[off + 30:off + 32])
        if is_audio_tag(tag):
            combined[off + 30:off + 32] = b"\xfc\xfc"
            changed.append((i, off + 30, tag, b"\xfc\xfc"))
        elif tag == b"\xfb\xfb" and i != total_records - 1:
            # interior end-marker would stop the show; neutralise it
            combined[off + 30:off + 32] = b"\xfc\xfc"
            changed.append((i, off + 30, tag, b"\xfc\xfc"))

    # Verify only tag bytes changed.
    rebuilt_orig = bytearray()
    for comp in components:
        rebuilt_orig.extend(comp["bytes"])
    diffs = [i for i, (a, b) in enumerate(zip(rebuilt_orig, combined)) if a != b]
    bad = [i for i in diffs if (i % shdecode.RECORD) not in (30, 31)]
    if bad:
        raise SystemExit(f"refusing to write: non-tag bytes changed at {bad[:10]}")
    # Also verify every changed byte is a tag byte
    for i in diffs:
        if (i % shdecode.RECORD) not in (30, 31):
            raise SystemExit(f"BUG: non-tag diff at {i}")

    out = BUILD / "SpeAction" / "xmas.sh"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(combined))
    names_label = " + ".join(c["name"] for c in components)
    print(f"dance   {names_label}")
    print(f"script  {out}  {total_records} records, {len(combined)} bytes")
    print(f"edit    record 0 tag -> 0b{FINAL_AUDIO_ID:02x}; "
          f"neutralised {len(changed)-1} interior audio tag(s) to fcfc")

    # Measured timing per component, stitched.
    timing = load_timing()
    arrivals = []
    cursor = 0.0
    comp_reports = []
    for idx, comp in enumerate(components):
        name = comp["name"]
        frames = comp["frames"]
        recs = comp["recs"]
        meas = measured_arrivals(name, len(recs))
        if meas:
            if idx == 0:
                comp_arr = list(meas)
            else:
                # seam: transition from previous last to this first is modelled
                seam = travel(frames[0]["speed"], timing) + shdecode.FLAG_MS * frames[0]["flags"]
                comp_arr = [cursor + seam + (t - meas[0]) for t in meas]
            clock = "measured"
            dur = comp_arr[-1] - (comp_arr[0] if idx == 0 else cursor)
        else:
            comp_arr = []
            at = cursor + (lead_ms(timing) if idx == 0 else travel(frames[0]["speed"], timing))
            for i, fr in enumerate(frames):
                if i == 0 and idx == 0:
                    at = lead_ms(timing)
                comp_arr.append(at)
                at += travel(fr["speed"], timing) + shdecode.FLAG_MS * fr["flags"]
            clock = "modelled"
            dur = comp_arr[-1] - comp_arr[0] if comp_arr else 0
        arrivals.extend(comp_arr)
        comp_reports.append({
            "name": name,
            "folder": comp["src"].parent.name,
            "records": len(recs),
            "clock": clock,
            "start_ms": round(comp_arr[0], 1),
            "end_ms": round(comp_arr[-1], 1),
            "duration_ms": round(comp_arr[-1] - (arrivals[0] if idx == 0 else arrivals[len(arrivals)-len(comp_arr)-1]), 1),
        })
        cursor = comp_arr[-1]
        print(f"  part  {name:24s} {len(recs):3d} recs  {clock:8s}  "
              f"{comp_arr[0]/1000:6.2f}s .. {comp_arr[-1]/1000:6.2f}s")

    duration_ms = arrivals[-1] if arrivals else 0.0

    # Safety stats across the full combined stream.
    all_frames = []
    for comp in components:
        all_frames.extend(comp["frames"])
    legs = ["leftThigh", "leftCalf", "leftAnkle", "rightThigh", "rightCalf",
            "rightAnkle", "leftHip", "leftFoot", "rightHip", "rightFoot"]
    max_leg = max((r["mag"].get(j, 0) for r in all_frames for j in legs), default=0)
    rates = []
    for i in range(1, len(all_frames)):
        delta = max(abs(all_frames[i]["mag"][j] - all_frames[i - 1]["mag"][j])
                    for j in all_frames[i]["mag"])
        dur = shdecode.travel_ms(all_frames[i]["speed"])
        rates.append((delta / dur, i, all_frames[i]["speed"]))
    fastest = max(rates) if rates else (0.0, 0, 0)

    report = {
        "components": comp_reports,
        "records": total_records,
        "bytes": len(combined),
        "audio_id": FINAL_AUDIO_ID,
        "clock_end_ms": round(duration_ms, 1),
        "max_leg_slot": max_leg,
        "fastest_rate_counts_ms": round(fastest[0], 3),
        "fastest_at_record": fastest[1],
        "tag_changes": [{"record": r, "offset": off, "from": a.hex(), "to": b.hex()}
                        for r, off, a, b in changed],
    }
    (BUILD / "dance.json").write_text(json.dumps(report, indent=2) + "\n",
                                      encoding="utf-8")
    print(f"clock   ends {duration_ms / 1000:.2f}s")
    print(f"legs    largest leg/foot slot {max_leg} counts; "
          f"fastest joint {fastest[0]:.2f} counts/ms (record {fastest[1]}, speed {fastest[2]})")

    # Report
    lines = ["# Combined factory dance", "",
             f"- components: {' + '.join(c['name'] for c in components)}",
             f"- records: {total_records}",
             f"- bytes: {len(combined)}",
             f"- audio: `11/{FINAL_AUDIO_ID:03d}.mp3`",
             f"- ends: {duration_ms / 1000:.2f}s",
             "",
             "Only tag bytes were changed (record 0 -> Christmas audio; interior audio tags neutralised to fcfc). All pose/speed/flag bytes are factory.",
             "",
             "| # | clock | speed | flags | max | tag | component |",
             "|--:|------:|------:|------:|----:|-----|-----------|"]
    rec_idx = 0
    for comp in components:
        for r in comp["frames"]:
            tag = bytes(combined[rec_idx * 32 + 30:rec_idx * 32 + 32]).hex()
            lines.append(f"| {rec_idx} | {arrivals[rec_idx] / 1000:6.2f}s | {r['speed']:2d} | "
                         f"{r['flags']:2d} | {max(r['mag'].values()):3d} | {tag} | {comp['name']} |")
            rec_idx += 1
    (BUILD / "dance.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # WebGL preview
    frames = []
    rec_idx = 0
    for comp in components:
        for r in comp["frames"]:
            frames.append({"t": round(arrivals[rec_idx] / 1000.0, 3),
                           "mag": {j: int(r["mag"][j]) for j in shdecode.ORDER}})
            rec_idx += 1
    doc = {
        "name": names_label,
        "folder": "SpeAction",
        "source": "SpeAction/xmas",
        "order": list(shdecode.ORDER),
        "duration_ms": round(duration_ms),
        "clock": "measured",
        "frames": frames,
    }
    text = ("/* Generated - not committed. */\n"
            "window.K1ACTIONS = window.K1ACTIONS || {};\n"
            f"window.K1ACTIONS[\"xmasshow\"] = {json.dumps(doc)};\n"
            "window.K1ACTION_LIST = (window.K1ACTION_LIST || []).concat([\"xmashow\"]);\n")
    (BUILD / "xmas_action.js").write_text(text, encoding="utf-8")
    print(f"webgl   {BUILD / 'xmas_action.js'}")
    print(f"report  {BUILD / 'dance.md'}")

    if no_audio:
        if not (BUILD / "11" / f"{FINAL_AUDIO_ID:03d}.mp3").exists():
            raise SystemExit("no audio yet; rerun without --no-audio")
        print("audio   kept existing mix")
        return

    # Build music and extend it to cover the combined duration if needed.
    print(f"music   {BARS} bars ...", flush=True)
    mix, events_v, plan, dry, voice = build_song(FINAL_AUDIO_ID, stems)
    total_s = duration_ms / 1000.0 + 1.0
    if VOCAL_NAME == 'jingle_de':
        # The real track is already cut/faded to the exact show length.
        total_s = min(total_s, len(mix.samples) / RATE)
    if len(mix.samples) / RATE < total_s:
        print(f"music   extending outro to cover {total_s:.1f}s show")
        mix = extend_mix_with_outro(mix, total_s, plan)
    mp3 = BUILD / "11" / f"{FINAL_AUDIO_ID:03d}.mp3"
    mp3.parent.mkdir(parents=True, exist_ok=True)
    try:
        story.write_mp3(mp3, mix.samples)
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"{exc}. MP3 encoding needs the Windows interpreter that has "
            f"lameenc in .audio-libs:\n  "
            f'$PY tools/christmas.py --dance "{names_label}"') from exc
    print(f"audio   {mp3}  ({mp3.stat().st_size} bytes, {len(mix.samples)/RATE:.1f}s)")
    story.write_mp3(BUILD / "preview.mp3", mix.samples)
    print(f"preview {BUILD / 'preview.mp3'}")
    (BUILD / "timeline.json").write_text(json.dumps({
        "bpm": BPM, "bars": BARS, "music_offset_s": MUSIC_OFFSET_S,
        "audio_id": FINAL_AUDIO_ID, "dance": names_label, "components": comp_reports,
        "duration_s": duration_ms / 1000.0,
        "words": events_v,
    }, indent=2) + "\n", encoding="utf-8")
    write_timeline(BUILD / "timeline.md", [], events_v, plan)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cal", action="store_true",
                    help="build the 16 s calibration script and metronome")
    ap.add_argument("--plan", action="store_true",
                    help="print the dance clock only; no audio")
    ap.add_argument("--no-audio", action="store_true",
                    help="write the .sh but skip the mix")
    ap.add_argument("--stems", action="store_true",
                    help="also write solo voice, dry band and a 16 s excerpt")
    ap.add_argument("--bank", type=Path, default=BANK,
                    help=f"folder of factory Action/*.sh (default {BANK.name})")
    ap.add_argument("--dance", metavar="NAME",
                    help="use one complete factory dance, changing only its "
                         "first audio tag; e.g. --dance \"Robot Talk\"")
    ap.add_argument("--song", choices=["santa", "santa_fr", "jingle", "wish", "wish_fr",
                                       "santa_de", "wish_de", "jingle_de"], default="santa",
                    help="song chart to generate (EN/FR/DE charts)")
    ap.add_argument("--rate-cap", type=float, default=RATE_CAP, metavar="COUNTS/ms",
                    help=f"joint-rate safety ceiling (default {RATE_CAP:g} = "
                         f"{RATE_CAP * 1000:.0f} counts/s; 0 disables)")
    ap.add_argument("--copy", metavar="D:\\", help="copy the show to a mounted card")
    ap.add_argument("--copy-cal", metavar="D:\\", help="copy the calibration to a card")
    ap.add_argument("--force", action="store_true",
                    help="replace a card file that is not this build (it is backed up)")
    ap.add_argument("--analyse", metavar="TRACE.json",
                    help="fit the calibration trace and write build/xmas/timing.json")
    args = ap.parse_args()
    global SONG_NAME, VOCAL_NAME
    VOCAL_NAME = args.song
    SONG_NAME = {"santa_de": "santa", "wish_de": "wish",
                 "jingle_de": "jingle"}.get(args.song, args.song)

    if args.analyse:
        return analyse(Path(args.analyse))

    if args.copy or args.copy_cal:
        card = Path(args.copy or args.copy_cal)
        files = []
        if args.copy_cal:
            files += [(CAL / "11" / f"{CAL_AUDIO_ID:03d}.mp3",
                       Path("11") / f"{CAL_AUDIO_ID:03d}.mp3"),
                      (CAL / "SpeAction" / "xmas_cal.sh",
                       Path("SpeAction") / "xmas_cal.sh")]
        if args.copy:
            files += [(BUILD / "11" / f"{FINAL_AUDIO_ID:03d}.mp3",
                       Path("11") / f"{FINAL_AUDIO_ID:03d}.mp3"),
                      (BUILD / "SpeAction" / "xmas.sh",
                       Path("SpeAction") / "xmas.sh")]
        missing = [str(s) for s, _ in files if not s.exists()]
        if missing:
            raise SystemExit(f"build first, missing: {missing}")
        return copy_to_card(card, files, args.force)

    bank = load_bank(args.bank)
    print(f"bank    {len(bank)} factory dances from {args.bank}")
    if args.dance:
        names = [n.strip() for n in args.dance.split('+') if n.strip()]
        if len(names) == 1:
            # single dance: keep the existing simple path
            build_existing_dance(bank, names[0], args.no_audio, args.stems)
        else:
            build_combined_dance(bank, names, args.no_audio, args.stems)
        return 0
    if args.plan:
        run_plan(bank, args.rate_cap)
        return 0
    build_show(bank, args.cal, args.no_audio, args.stems, args.rate_cap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
