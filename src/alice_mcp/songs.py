"""The home's own music: files in a folder, by the names that their tags give them.

What is new there is noticed once an hour and whenever somebody asks for music. The files are only
read. Names are found by their sound, as those of radio stations are (radio.py).
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import re
import subprocess
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from operator import attrgetter
from pathlib import Path
from typing import Any

from alice_mcp import alarms, decoder, encyclopedia, radio

KINDS = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".wav", ".ape", ".aiff"}
HOUR_S = 3600.0
SHORTEST_S = 20  # Less than this is no music.
# «03. Песня»: what the name of a file without tags says besides.
_PLACE = re.compile(r"^\d{1,3}(?:[ ._-]+|$)(?=\S)")
# If a name is as much like one as like another, this is what was meant.
SURER = {"artist": 0.0, "title": 0.01, "album": 0.02, "genre": 0.03}


@dataclass(frozen=True)
class Song:
    path: str
    title: str
    artist: str
    album: str
    genre: str
    place: int  # In its album.

    @property
    def said(self) -> str:
        return f"{self.artist}, {self.title}" if self.artist else self.title


@dataclass(frozen=True)
class Name:
    """How somebody may ask for these, and as what: the `title`, the `artist` and so on."""

    kind: str
    said: str
    keys: tuple[str, str]
    songs: list[Song]


def song(path: str, tags: dict[str, Any]) -> Song:
    """What is missing in its tags the names of the file and of its folder may tell."""
    name = _PLACE.sub("", Path(path).stem.replace("_", " ")).strip()
    artist, _, title = name.rpartition(" - ")
    number = re.match(r"\d+", str(tags.get("track", "")) or Path(path).stem)
    return Song(path, tags.get("title") or title,
                tags.get("artist") or tags.get("album_artist") or artist,
                tags.get("album") or Path(path).parent.name, tags.get("genre", ""),
                int(number[0]) if number else 0)


def _keys(text: str) -> tuple[str, str]:
    """As it is and in no case: «песни Земфиры», «включи Нюшу»."""
    return radio.key(text), radio.key(" ".join(map(encyclopedia.stem, encyclopedia.words(text))))


def names(songs: list[Song]) -> list[Name]:
    known: dict[tuple[str, str], list[Song]] = {}
    for each in songs:
        for kind, name in (("artist", each.artist), ("album", each.album), ("title", each.title),
                           ("genre", each.genre), ("title", f"{each.title} {each.artist}"),
                           ("title", f"{each.artist} {each.title}")):
            if name.strip():
                known.setdefault((kind, name), []).append(each)
    return [Name(kind, name, _keys(name), songs) for (kind, name), songs in known.items()]


def find(known: list[Name], said: str, kind: str = "",
         sure: bool = True) -> tuple[str, list[Song]]:
    """What is meant, as she says it, and what is to be played: somebody's songs, an album, all of
    a kind, or a song and then others of the same people. Nothing if there is no such. If nobody
    is `sure` that music is meant, only people may be called by a part of their name: among many
    songs there is one with any word."""
    whole, bare = _keys(said)
    best, name = max(((max(radio.like(whole, name.keys[0], *part),
                           radio.like(bare, name.keys[1], *part) * 0.98) - SURER[name.kind], name)
                      for name in known
                      for part in [(0.9, 0.92) if sure or name.kind == "artist" else (0, 0)]
                      if not kind or name.kind == kind
                      or kind == "artist" and name.kind == "genre"),
                     key=lambda found: found[0], default=(0.0, None))
    if name is None or best < radio.enough(whole) - SURER[name.kind]:
        return "", []
    if name.kind == "album":
        return f"альбом {name.said}", sorted(name.songs, key=lambda each: (each.place, each.path))
    if name.kind == "title":
        first = name.songs[0]
        return first.said, [first, *shuffled([
            each for other in known if other.kind == "artist" and other.said == first.artist
            for each in other.songs if each is not first])]
    return _style(name.said) if name.kind == "genre" else name.said, shuffled(name.songs)


def kind(songs: list[Song], said: str) -> tuple[str, list[Song]]:
    """All of every kind that is named there, as radio.py knows them: «классику», «спокойную»."""
    wanted = [ways for ways in radio.MUSIC if ways[0].search(said)]
    chosen = shuffled([song for song in songs if wanted and all(
        any(way.search(song.genre.lower()) for way in ways) for ways in wanted)])
    return _style(chosen[0].genre) if chosen else "", chosen


def _style(genre: str) -> str:
    return re.sub(r"ая музыка$", "ую музыку", genre.lower())


def shuffled(songs: list[Song]) -> list[Song]:
    """In any order, but of every kind and of all its people in turn: somebody who has written a
    hundred pieces is not heard a hundred times as often as others."""
    songs = random.sample(songs, len(songs))
    for group in map(attrgetter, ("artist", "genre")):
        had = Counter[str]()
        turns = list[tuple[int, float]]()
        for song in songs:
            had[group(song)] += 1
            turns.append((had[group(song)], random.random()))
        songs = [song for _, song in sorted(zip(turns, songs, strict=True), key=lambda at: at[0])]
    return songs


class Songs:
    """The files of these folders, the same for all stations of this program."""

    def __init__(self, path: Path, folders: list[Path], log: Callable[..., None]) -> None:
        self.path, self.folders, self.log = path, folders, log
        self.stirred = threading.Event()  # Somebody has asked for music.
        self.known: dict[str, list[Any]] = {}  # When it was changed, its size and its tags.
        with contextlib.suppress(OSError, ValueError):
            self.known = json.loads(path.read_text(encoding="utf-8"))
        self.all: list[Song] = []
        self.names: list[Name] = []
        self._sort()

    def _sort(self) -> None:
        self.all = [song(path, tags) for path, (_, _, tags) in self.known.items()
                    if tags.get("seconds", 0) >= SHORTEST_S]
        self.names = names(self.all)

    def run(self, closing: threading.Event) -> None:
        while not closing.is_set():
            self.stirred.clear()
            try:
                self._look(closing)
            except (OSError, ValueError) as error:
                self.log("no music", error=type(error).__name__)
            self.stirred.wait(HOUR_S)
            closing.wait(1)

    def _look(self, closing: threading.Event) -> None:
        there: dict[str, tuple[float, int]] = {}
        for folder in self.folders:
            for place, folders, files in os.walk(folder):
                folders[:] = [name for name in folders if not name.startswith(".")]
                for name in files:
                    path = os.path.join(place, name)
                    if Path(name).suffix.lower() in KINDS and not name.startswith("."):
                        with contextlib.suppress(OSError, UnicodeError):
                            path.encode()  # Else it cannot be named to the reader.
                            about = os.stat(path)
                            there[path] = about.st_mtime, about.st_size
        known = {path: kept for path, kept in self.known.items()
                 if there.get(path) == (kept[0], kept[1])}
        new = [path for path in there if path not in known]
        if not new and len(known) == len(self.known):
            return
        while new and not closing.is_set():
            new = self._read(new, there, known, closing)
        self.known = known
        self._sort()
        alarms.saved(self.path, known)
        self.log("music", songs=len(self.all))

    def _read(self, new: list[str], there: dict[str, tuple[float, int]],
              known: dict[str, list[Any]], closing: threading.Event) -> list[str]:
        """Their tags. A file that ends the reader is no music, and the rest is for another one."""
        with decoder.started(stdin=subprocess.PIPE) as reader:
            assert reader.stdin is not None and reader.stdout is not None
            if reader.stdout.readline() != b"ready\n":
                raise OSError  # That is no fault of the files.
            for at, path in enumerate(new):
                if closing.is_set():
                    break
                tags = b""
                with contextlib.suppress(BrokenPipeError):
                    reader.stdin.write(json.dumps(path).encode() + b"\n")
                    reader.stdin.flush()
                    tags = reader.stdout.readline()
                known[path] = [*there[path], json.loads(tags or b"{}")]
                if not tags:
                    return new[at + 1:]
        return []
