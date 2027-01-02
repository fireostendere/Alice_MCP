"""When somebody rang at the door and when things were on, for vega_past.yaml.

    python3 vega_past.py 1767250000 1767290000 automation.door light.one=on,light.two=off

From when until when, as seconds since 1970; what rings, as an automation or an event; and behind
them the things, each as it is now, those that count as one joined by commas. It prints as JSON the
`rings`, for every thing in that order the times that it was `on`, and since when there is a
record. A time is null if it began before all that, or if it is still on. Behind them stands
whether that is only when it was last heard of: it does not answer any more.

It only reads what Home Assistant's recorder keeps anyway, about these and nothing else. What does
not answer for a while has not been switched: a cloud is often away.
"""

import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

HISTORY = Path("/config/home-assistant_v2.db")
OFF = {"off", "docked", "idle", "paused", "returning", "error"}
AWAY = {None, "", "unavailable", "unknown"}
STARTS_S = 300
ONE_RING_S = 60  # Who presses twice has rung once.
Spans = list[tuple[float | None, float | None, bool]]


def is_on(state: str | None) -> bool | None:
    return None if state in AWAY else state not in OFF


def started(db: sqlite3.Connection, at: float) -> bool:
    """Whether Home Assistant had just begun: then it writes down everything as it is."""
    return bool(db.execute("SELECT 1 FROM recorder_runs WHERE ? - unixepoch(start) BETWEEN 0 AND ?",
                           (at, STARTS_S)).fetchone())


def spans(db: sqlite3.Connection, thing: str, state: str, since: float, until: float) -> Spans:
    """When that one thing was on."""
    of = ("FROM states JOIN states_meta USING (metadata_id) WHERE states_meta.entity_id = ?"
          " AND last_updated_ts ")
    before = db.execute(f"SELECT state, last_updated_ts {of} <= ?"
                        " AND state NOT IN ('unavailable', 'unknown')"
                        " ORDER BY last_updated_ts DESC LIMIT 1", (thing, since)).fetchone()
    rows = db.execute(f"SELECT state, last_updated_ts {of} > ? ORDER BY last_updated_ts, state_id",
                      (thing, since)).fetchall()
    begun = gone = None
    if before:
        on = is_on(before[0])
        gone = db.execute(f"SELECT min(last_updated_ts) {of} > ? AND last_updated_ts <= ?",
                          (thing, before[1], since)).fetchone()[0]
    elif rows and (is_on(rows[0][0]) is None or started(db, rows[0][1])):
        on = next((on for on in (is_on(was) for was, _ in rows) if on is not None), is_on(state))
    else:  # What was before is forgotten, but a row is written when something changes.
        on = not is_on(rows[0][0]) if rows else is_on(state)
    found: Spans = []
    # What has changed in the last seconds is not written down yet.
    for now_on, at in [*((is_on(was), at) for was, at in rows), (is_on(state), None)]:
        at = datetime.now().timestamp() if at is None else at
        if now_on is None:
            gone = gone or at
        elif now_on != on:
            if on:
                found.append((begun, gone or at, False))
            on, begun = now_on, at
        gone = None if now_on is not None else gone
    if on:  # A lamp that does not answer has no power.
        found.append((begun, gone, gone is not None and not thing.startswith("light.")))
    return [(a, None, False) if b and b > until else (a, b, lost) for a, b, lost in found
            if (a or 0) <= until and (b is None or b > since)]


def together(every: list[Spans]) -> Spans:
    """Several things as one: it is on while any of them is."""
    joined: list[tuple[float, float, bool]] = []
    for a, b, lost in sorted((a or 0, b or float("inf"), lost) for one in every
                             for a, b, lost in one):
        if joined and a <= joined[-1][1]:
            joined[-1] = (joined[-1][0], *max(joined[-1][1:], (b, lost)))
        else:
            joined.append((a, b, lost))
    return [(a or None, None if b == float("inf") else b, lost) for a, b, lost in joined]


def rings(db: sqlite3.Connection, bells: set[str], since: float, until: float) -> list[float]:
    """An automation has rung when it has run, an event when it says so itself."""
    found = [at for at, data in db.execute(
        "SELECT time_fired_ts, shared_data FROM events JOIN event_data USING (data_id)"
        " WHERE event_type_id = (SELECT event_type_id FROM event_types WHERE event_type"
        " = 'automation_triggered') AND time_fired_ts BETWEEN ? AND ?", (since, until))
        if json.loads(data).get("entity_id") in bells]
    for bell in bells:
        for (when,) in db.execute(
                "SELECT DISTINCT state FROM states JOIN states_meta USING (metadata_id)"
                " WHERE states_meta.entity_id = ? AND last_updated_ts >= ?", (bell, since)):
            try:
                at = datetime.fromisoformat(when or "").timestamp()
            except ValueError:
                continue
            found += [at] * (since <= at <= until)
    told: list[float] = []
    for at in sorted(found):
        if not told or at - told[-1] >= ONE_RING_S:
            told.append(at)
    return told


def main(words: list[str]) -> dict[str, object]:
    since, until = float(words[0]), float(words[1])
    bells = {word for word in words[2:] if "=" not in word}
    with closing(sqlite3.connect(f"{HISTORY.as_uri()}?mode=ro", uri=True, timeout=5)) as db:
        return {"since": db.execute("SELECT min(last_updated_ts) FROM states").fetchone()[0],
                "rings": rings(db, bells, since, until),
                "on": [together([spans(db, *one.split("="), since, until)
                                 for one in word.split(",")]) for word in words[2:] if "=" in word]}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
