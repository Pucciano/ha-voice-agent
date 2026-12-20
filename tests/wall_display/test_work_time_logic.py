"""Work time dashboard: the pure JavaScript functions.

The functions between the work-lib markers in the template `wd_work_base`
run in Node with the time zone of the displays (Europe/Berlin). Skipped when
Node is not installed.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
ROOM = REPO / "config/homeassistant/dashboards/work_time.yaml"
NODE = shutil.which("node")
TZ = ZoneInfo("Europe/Berlin")
HOUR = 3_600_000

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _lib_source():
    data = yaml.safe_load(ROOM.read_text(encoding="utf-8"))
    code = data["button_card_templates"]["wd_work_base"]["variables"]["store"]["value"]
    match = re.search(r"// work-lib:begin\n(.*)// work-lib:end", code, re.S)
    assert match, "work-lib markers missing"
    return match.group(1)


LIB = _lib_source() if NODE else ""


def run(expression, **inputs):
    """Evaluate `expression` with `lib` and the given JSON inputs in scope."""
    script = (
        LIB
        + "const input = JSON.parse(process.argv[1]);\n"
        + "const { "
        + ", ".join(inputs)
        + " } = input;\n"
        + f"process.stdout.write(JSON.stringify({expression}));\n"
    )
    env = dict(os.environ, TZ="Europe/Berlin")
    out = subprocess.run(
        [NODE, "-e", script, json.dumps(inputs)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return json.loads(out.stdout)


def ms(*args):
    return int(datetime(*args, tzinfo=TZ).timestamp() * 1000)


def event(start, end, summary="Office"):
    return {
        "summary": summary,
        "start": {"dateTime": datetime.fromtimestamp(start / 1000, TZ).isoformat()},
        "end": {"dateTime": datetime.fromtimestamp(end / 1000, TZ).isoformat()},
    }


def test_stays_are_sorted_and_invalid_events_dropped():
    events = [
        event(ms(2026, 11, 10, 9), ms(2026, 11, 10, 17), "B"),
        event(ms(2026, 11, 9, 8, 56), ms(2026, 11, 9, 14, 41), "A"),
        event(ms(2026, 11, 9, 10), ms(2026, 11, 9, 10), "empty"),
        {"summary": "broken", "start": {}, "end": {}},
    ]

    stays = run("lib.stays(events)", events=events)

    assert [s["place"] for s in stays] == ["A", "B"]
    assert stays[0]["end"] - stays[0]["start"] == (5 * 60 + 45) * 60_000


def test_week_runs_monday_to_sunday_and_splits_at_midnight():
    now = ms(2026, 11, 11, 12)  # Wednesday
    stays = run(
        "lib.stays(events)",
        events=[
            event(ms(2026, 11, 9, 8), ms(2026, 11, 9, 16)),  # Mon 8 h
            event(ms(2026, 11, 10, 22), ms(2026, 11, 11, 2)),  # Tue 2 h + Wed 2 h
            event(ms(2026, 11, 8, 9), ms(2026, 11, 8, 12)),  # Sunday before: other week
        ],
    )

    days = run("lib.week(stays, now)", stays=stays, now=now)

    assert [d["ms"] for d in days[:3]] == [8 * HOUR, 2 * HOUR, 2 * HOUR]
    assert [d["ms"] for d in days[3:]] == [None] * 4
    assert [d["today"] for d in days] == [False, False, True, False, False, False, False]
    assert days[0]["start"] == ms(2026, 11, 9)


def test_running_stay_counts_only_up_to_now():
    now = ms(2026, 11, 11, 12)
    stays = [{"start": ms(2026, 11, 11, 9), "end": ms(2026, 11, 11, 17), "place": "X", "open": True}]

    days = run("lib.week(stays, now)", stays=stays, now=now)

    assert days[2]["ms"] == 3 * HOUR


def test_previous_weeks_with_iso_numbers():
    now = ms(2026, 11, 11, 12)  # ISO week 46
    stays = run(
        "lib.stays(events)",
        events=[
            event(ms(2026, 11, 2, 8), ms(2026, 11, 2, 15, 30)),  # week 45
            event(ms(2026, 11, 6, 8), ms(2026, 11, 6, 12)),  # week 45
            event(ms(2026, 10, 27, 8), ms(2026, 10, 27, 9)),  # week 44
        ],
    )

    weeks = run("lib.weeks(stays, now, 3)", stays=stays, now=now)

    assert [w["week"] for w in weeks] == [45, 44, 43]
    assert [w["ms"] for w in weeks] == [11.5 * HOUR, 1 * HOUR, 0]


def test_week_across_dst_change_has_seven_local_days():
    now = ms(2026, 10, 28, 12)  # week of the change on Sunday 25.10.
    starts = run("lib.week([], now).map((d) => d.start)", now=now)
    prev = run("lib.weeks([], now, 1)[0].start", now=now)

    assert starts[0] == ms(2026, 10, 26)
    assert prev == ms(2026, 10, 19)
    assert run("lib.isoWeek(t)", t=ms(2027, 1, 1, 12)) == 53


def test_formatting():
    assert run("lib.fmt.hm(ms)", ms=(7 * 60 + 5) * 60_000) == "7:05 h"
    assert run("lib.fmt.hm(ms)", ms=29_000) == "0:00 h"
    assert run("lib.fmt.day(t)", t=ms(2026, 11, 9, 8)) == "Mo 09.11."
    assert run("lib.fmt.clock(t)", t=ms(2026, 11, 9, 8, 56)) == "08:56"
