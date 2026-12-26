"""The seated story and the renewal rule.

`Take A Seat`'s record 4 is a transient frame, not a rest pose. A seated run is
only safe while that frame keeps being re-commanded: the 55 s hardware test held
because `sit look left/right` re-send it roughly every 6 s. With `autoStand` off
the same pose ended supine on the floor, so this is not a style choice.

Two hardware findings shape the checks:

  1. every narration line in the generated story is followed by a seated look,
     which is also the renewal;
  2. the look must be the fast wording (the standing look's timing bytes), or
     the story spends ~9.4 s per look in silence. With the fast wording it is
     ~1.4 s and the narration has no blanks.

Two direction patterns are validated on hardware: alternating left/right (the
preferred one) and all-left (kept as a variant). Both are checked here so a
regeneration cannot silently lose either shape.

The Santa music is a bookend: `sit music` and `stand music` carry the `0b5b`
record-0 tag (11/091.mp3, a 10.1 s faded excerpt of the Santa show track) so
the music starts as the robot sits down and again as it stands up at the end,
fading out with the movement. Every interior `sit look`/`sit show hand` is
`fcfc`, and the first `speak` replaces the intro track, so there is no music
during the narration.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, Report  # noqa: E402

LOOKS = {"SpeAction/sit look left", "SpeAction/sit look right"}
SIT = "SpeAction/sit"
SHOW = "SpeAction/sit show hand"
STAND = "SpeAction/stand"
SIT_MUSIC = "SpeAction/sit music"
STAND_MUSIC = "SpeAction/stand music"
SIT_STARTS = {SIT, SIT_MUSIC}
STAND_ENDS = {STAND, STAND_MUSIC}
MUSIC_TAG = bytes.fromhex("0b5b")
MAX_GAP_S = 5.0     # the tested wait between renewals (55 s hold, 5 s waits)
MAX_SEATED_S = 60.0


def steps(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["steps"]


def seated_span(steps: list[dict], clocks: dict[str, float]) -> float:
    """Seconds from the end of `sit` to the start of `stand`."""
    span = 0.0
    inside = False
    for step in steps:
        if step.get("actionPath") in SIT_STARTS:
            span = 0.0
            inside = True
            continue
        if step.get("actionPath") in STAND_ENDS:
            inside = False
            continue
        if not inside:
            continue
        if "wait" in step:
            span += float(step["wait"])
        elif "actionPath" in step:
            span += clocks.get(step["actionPath"], 2.0)
    return span


def check_shape(report: Report, story: list[dict], where: str) -> list[str]:
    """Shared checks for any seated routine; returns its look paths."""
    paths = [s["actionPath"] for s in story if "actionPath" in s]
    report.check(f"{where}: starts seated", paths[0] in SIT_STARTS, paths[0])
    report.check(f"{where}: ends standing", paths[-1] in STAND_ENDS, paths[-1])
    allowed = LOOKS | SIT_STARTS | STAND_ENDS | {SHOW}
    report.check(f"{where}: only the verified seated scripts are used",
                 set(paths) <= allowed,
                 str(sorted(set(paths) - allowed)))

    sits = [i for i, s in enumerate(story) if s.get("actionPath") in SIT_STARTS]
    stands = [i for i, s in enumerate(story) if s.get("actionPath") in STAND_ENDS]
    report.check(f"{where}: one sit and one stand, with narration between",
                 len(sits) == 1 and len(stands) == 1 and sits[0] < stands[0]
                 and any("speak" in s for s in story[sits[0]:stands[0]]),
                 f"sit={sits} stand={stands}")
    # Music is carried only by the sit/stand tags, never by a mid-story clip.
    report.check(f"{where}: no extra audio bookend clips",
                 not any("speak" in s and not str(s["speak"]).startswith("02/")
                         for s in story))

    speaks = [i for i, s in enumerate(story) if "speak" in s]
    looks = [i for i, s in enumerate(story) if s.get("actionPath") in LOOKS]
    renews = [i for i, s in enumerate(story)
              if s.get("actionPath") in LOOKS or s.get("actionPath") == SHOW]
    report.check(f"{where}: every line is followed by a renewal before the next line",
                 all(any(s < r < (speaks[i + 1] if i + 1 < len(speaks) else stands[0])
                         for r in renews)
                     for i, s in enumerate(speaks)),
                 f"{len(speaks)} lines, {len(renews)} renewals")
    skipped = [i for i, s in enumerate(speaks)
               if not any(s < look < (speaks[i + 1] if i + 1 < len(speaks) else stands[0])
                          for look in looks)]
    first_action_after = (next((x for x in story[speaks[skipped[0]]:] if "actionPath" in x), {})
                          if skipped else {})
    report.check(f"{where}: only the hand-show cue skips the head turn",
                 len(skipped) == 1
                 and first_action_after.get("actionPath") == SHOW,
                 f"{len(speaks)} lines, {len(looks)} looks")

    # A wait right after `speak` is the clip playing, not silence. Only bare
    # waits inside the seated span are dead air that could drop the pose.
    silent_waits = [float(s["wait"]) for i, s in enumerate(story)
                    if "wait" in s and sits[0] < i < stands[0]
                    and "speak" not in story[i - 1]]
    longest_wait = max(silent_waits, default=0.0)
    report.check(f"{where}: no silence longer than {MAX_GAP_S} s while seated",
                 longest_wait <= MAX_GAP_S, f"longest {longest_wait:.2f}s")
    return [s["actionPath"] for s in story if s.get("actionPath") in LOOKS]


def main() -> int:
    report = Report("seated story and renewal rule")
    clocks = {"SpeAction/sit": 7.625, "SpeAction/stand": 10.094,
              "SpeAction/sit music": 7.625, "SpeAction/stand music": 10.094,
              "SpeAction/sit look left": 1.375,
              "SpeAction/sit look right": 1.375,
              "SpeAction/sit show hand": 3.578}

    print("\n-- story_seated.json (alternating) --")
    story = steps(ROOT / "routines" / "story_seated.json")
    look_paths = check_shape(report, story, "story_seated.json")
    want = (["SpeAction/sit look left", "SpeAction/sit look right"]
            * len(look_paths))[:len(look_paths)]
    report.check("head turns alternate left/right", look_paths == want,
                 " ".join(look_paths))
    span = seated_span(story, clocks)
    report.check(f"seated run under {MAX_SEATED_S} s", span <= MAX_SEATED_S, f"{span:.1f}s")
    hand_at = [i for i, s in enumerate(story) if s.get("actionPath") == SHOW]
    speaks_at = [i for i, s in enumerate(story) if "speak" in s]
    report.check("the hand show is in the story once", len(hand_at) == 1,
                 str(hand_at))
    report.check("the hand show sits between the kids' ask and their reaction",
                 len(speaks_at) == 10 and len(hand_at) == 1
                 and speaks_at[7] < hand_at[0] < speaks_at[8])
    report.check("intro/outro music bookends",
                 story[0].get("actionPath") == SIT_MUSIC
                 and story[-1].get("actionPath") == STAND_MUSIC,
                 f"{story[0].get('actionPath')} ... {story[-1].get('actionPath')}")

    print("\n-- story_seated_onedir.json (single direction) --")
    one = steps(ROOT / "routines" / "story_seated_onedir.json")
    one_looks = check_shape(report, one, "story_seated_onedir.json")
    report.check("all head turns look left",
                 set(one_looks) == {"SpeAction/sit look left"},
                 " ".join(one_looks))
    report.check("intro/outro music bookends",
                 one[0].get("actionPath") == SIT_MUSIC
                 and one[-1].get("actionPath") == STAND_MUSIC)

    print("\n-- story_seated_de.json (German) --")
    de = steps(ROOT / "routines" / "story_seated_de.json")
    check_shape(report, de, "story_seated_de.json")
    report.check("intro/outro music bookends",
                 de[0].get("actionPath") == SIT_MUSIC
                 and de[-1].get("actionPath") == STAND_MUSIC)

    print("\n-- routines/sit.json --")
    short = steps(ROOT / "routines" / "sit.json")
    short_paths = [s["actionPath"] for s in short if "actionPath" in s]
    report.check("starts seated", short_paths[0] == SIT)
    report.check("ends standing", short_paths[-1] == STAND)
    report.check("no idle gap inside the short sequence",
                 not any("wait" in s for s in short))
    report.check("look shows both directions",
                 LOOKS <= set(short_paths), str(sorted(set(short_paths))))

    print("\n-- routines/sit_show_hand.json --")
    hand = steps(ROOT / "routines" / "sit_show_hand.json")
    hand_paths = [s["actionPath"] for s in hand if "actionPath" in s]
    report.check("starts seated", hand_paths[0] == SIT, hand_paths[0])
    report.check("ends standing", hand_paths[-1] == STAND, hand_paths[-1])
    report.check("the hand show is the first beat after sitting",
                 len(hand_paths) > 1 and hand_paths[1] == SHOW, " ".join(hand_paths))
    report.check("only seated moves are played while seated",
                 set(hand_paths[1:-1]) <= LOOKS | {SHOW},
                 str(sorted(set(hand_paths[1:-1]) - LOOKS - {SHOW})))
    show_at = hand_paths.index(SHOW)
    report.check("a renewal look follows the hand show",
                 show_at + 1 < len(hand_paths) - 1
                 and hand_paths[show_at + 1] in LOOKS, " ".join(hand_paths))
    report.check("no idle gap inside the short sequence",
                 not any("wait" in s for s in hand))
    report.check("the hand show gets a generous grace",
                 any(s.get("actionPath") == SHOW
                     and float(s.get("grace", 0)) >= 18 for s in hand))

    print("\n-- story tables (tools/story.py, tools/story_de.py) --")
    sys.path.insert(0, str(ROOT / "tools"))
    import story as story_tool  # noqa: E402
    import story_de as story_de_tool  # noqa: E402

    for name, table in (("SEATED", story_tool.SEATED),
                        ("SEATED_DE", story_de_tool.SEATED_DE)):
        kinds = [beat[0] for beat in table]
        report.check(f"{name} starts with sit music and ends with stand music",
                     kinds[0] == "actionPath" and table[0][1] == SIT_MUSIC
                     and kinds[-1] == "actionPath" and table[-1][1] == STAND_MUSIC)
        say_at = [i for i, k in enumerate(kinds) if k == "say"]
        report.check(f"{name}: every say is followed by a renew or the hand show",
                     all(i + 1 < len(kinds)
                         and (kinds[i + 1] == "renew"
                              or (kinds[i + 1] == "actionPath"
                                  and table[i + 1][1] == SHOW))
                         for i in say_at))
        renew_sides = [table[i][1] for i in range(len(kinds) - 1)
                       if kinds[i] == "renew"]
        report.check(f"{name}: renews alternate left/right",
                     all(a != b for a, b in zip(renew_sides, renew_sides[1:])),
                     " ".join(renew_sides))

    print("\n-- bookend audio tags (music only on sit/stand, not narration) --")
    excerpt = ROOT / "build" / "sit" / "091.mp3"
    report.check("short Santa bookend clip exists for 11/091.mp3",
                 excerpt.is_file() and 50000 < excerpt.stat().st_size < 250000,
                 str(excerpt.stat().st_size) + "B" if excerpt.is_file() else "missing")
    sit_dir = ROOT / "build" / "sit" / "final"
    look_dir = ROOT / "build" / "look" / "final"
    for d in (sit_dir, look_dir):
        for f in sorted(d.glob("*.sh")):
            data = f.read_bytes()
            actual = [(i // 32, data[i:i + 2])
                      for i in range(30, len(data), 32)
                      if data[i:i + 2] not in (b"\xfc\xfc", b"\xfb\xfb")]
            expected = [(0, MUSIC_TAG)] if f.name in ("sit music.sh", "stand music.sh") else []
            report.check(f"{d.name}/{f.name} audio tags", actual == expected,
                         str([(rec, tag.hex()) for rec, tag in actual]))
    for base, music in (("sit.sh", "sit music.sh"),
                        ("stand.sh", "stand music.sh")):
        a = (sit_dir / base).read_bytes()
        b = (sit_dir / music).read_bytes()
        diffs = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        report.check(f"{music} differs from {base} only in the record-0 tag",
                     len(a) == len(b) and diffs == [30, 31], str(diffs))

    print()
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
