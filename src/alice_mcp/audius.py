"""Songs as a stream and without an account: those of Audius, a catalogue that is open to everybody.

What is heard most of each kind is asked there once a week and kept here. So «включи джаз» begins
at once, and Audius learns which songs are played, but never what somebody has said. Its charts are
full of what programs have uploaded: only those whom others follow are believed.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
import unicodedata
import urllib.request
from collections.abc import Callable
from dataclasses import astuple
from http.client import HTTPException
from pathlib import Path
from typing import Any

from alice_mcp import alarms, radio, songs

API, APP = "https://api.audius.co/v1/tracks", "app_name=home-music"
PAGES, PAGE = 3, 100
SECONDS = range(75, 481)  # Neither a jingle nor somebody's whole evening.
FOLLOWED, LIKED = 300, 30
REST_S = 600.0  # When it does not answer something else is played for so long.
_CLUB = "genre=Electronic&genre=House&genre=Deep%20House"
_MILD = "genre=Pop&genre=R%26B/Soul&genre=Alternative&genre=Acoustic"
# As she says it, in words that radio.MUSIC knows, and what that is there. «Включи музыку» is some
# of each of these.
ANY = {
    "поп-музыку": "genre=Pop", "рок": "genre=Rock", "инди": "genre=Alternative",
    "джаз": "genre=Jazz", "соул": "genre=R%26B/Soul", "фанк": "genre=Funk",
    "диско": "genre=Disco", "регги": "genre=Reggae", "латиноамериканскую музыку": "genre=Latin",
    "лоу фай": "genre=Lo-Fi", "электронную музыку": f"{_CLUB}&genre=Techno"}
KINDS = ANY | {
    "спокойную музыку": "genre=Ambient&genre=Downtempo&genre=Lo-Fi"
                        "&mood=Peaceful&mood=Easygoing&mood=Tender",
    "танцевальную музыку": f"{_CLUB}&genre=Disco&genre=Pop&genre=Latin"
                           "&mood=Energizing&mood=Upbeat",
    "грустную музыку": f"{_MILD}&mood=Melancholy&mood=Yearning&mood=Brooding",
    "романтичную музыку": f"{_MILD}&genre=Jazz&mood=Romantic&mood=Tender",
    "музыку для тренировки": f"{_CLUB}&genre=Drum%20%26%20Bass&genre=Trap"
                             "&mood=Energizing&mood=Fiery",
    "рэп": "genre=Hip-Hop/Rap", "метал": "genre=Metal", "панк": "genre=Punk",
    "транс": "genre=Trance", "дабстеп": "genre=Dubstep",
    "драм энд бейс": "genre=Drum%20%26%20Bass", "блюз": "genre=Blues", "кантри": "genre=Country",
    "гитарную музыку": "genre=Acoustic"}
_ASIDE = re.compile(r"\([^()]*\)|\[[^][]*\]|[^\w\s.,&'’!?/+-]")


def song(row: dict[str, Any], kind: str) -> songs.Song | None:
    """Nothing if it is not free to be heard, or nobody follows whoever has uploaded it."""
    who = row["user"]
    if (not row["is_streamable"] or row["is_stream_gated"] or row["duration"] not in SECONDS
            or not (who["is_verified"] or who["follower_count"] >= FOLLOWED
                    and row["favorite_count"] >= LIKED)):
        return None
    name, title = (" ".join(_ASIDE.sub(" ", unicodedata.normalize("NFC", str(text))).split())
                   for text in (who["name"], row["title"]))
    artist, _, rest = title.partition(" - ")  # A label uploads the songs of many.
    return songs.Song(f"{API}/{row['id']}/stream?{APP}", rest or title, artist if rest else name,
                      "", kind, 0)


class Audius:
    """What is played of it, the same for all stations of this program."""

    def __init__(self, path: Path, log: Callable[..., None]) -> None:
        self.path, self.log = path, log
        self.all: list[songs.Song] = []
        self.since = self.back = 0.0
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            kept = json.loads(path.read_text(encoding="utf-8"))
            self.all = [songs.Song(*each) for each in kept["songs"]]
            self.since = float(kept["since"])

    def run(self, closing: threading.Event) -> None:
        while not closing.wait(max(self.since + radio.WEEK_S - time.time(), 0)):
            found, lost = list[songs.Song](), 0
            for kind, query in KINDS.items():
                try:
                    found += self._asked(kind, query)
                except (OSError, ValueError, KeyError, TypeError, HTTPException):
                    found += [each for each in self.all if each.genre == kind]
                    lost += 1
                if closing.is_set():
                    return
            self.all = found
            self.since = time.time() - (radio.WEEK_S - radio.RETRY_S if lost else 0)
            alarms.saved(self.path, {"since": self.since, "songs": [*map(astuple, found)]})
            self.log("catalogue", songs=len(found), lost=lost)

    def _asked(self, kind: str, query: str) -> list[songs.Song]:
        found = []
        for page in range(PAGES):
            with urllib.request.urlopen(urllib.request.Request(
                    f"{API}/search?{query}&sort_method=popular&limit={PAGE}&offset={page * PAGE}"
                    f"&{APP}", headers=radio.AGENT), timeout=20) as reply:
                found += [song(row, kind) for row in json.load(reply)["data"]]
        return list(dict.fromkeys(filter(None, found)))

    def choice(self, kind: str) -> tuple[str, list[songs.Song]]:
        """Songs of this kind or, without one, of the usual ones, and how she says that. Nothing if
        there are none, or if it did not answer just now."""
        if time.monotonic() < self.back:
            return "", []
        if kind:
            return songs.kind(self.all, kind)
        return "музыку", songs.shuffled([each for each in self.all if each.genre in ANY])

    def lost(self, source: str) -> str:
        """It does not answer. Of which kind that song was, nothing if it is none of these."""
        kind = next((each.genre for each in self.all if each.path == source), "")
        self.back = time.monotonic() + REST_S if kind else self.back
        return kind
