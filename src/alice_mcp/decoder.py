"""What sounds at an address or in a file, for voice_player.py: mono S16 at 48 kHz.

    python -m alice_mcp.decoder SOURCE SECONDS [again]   its sound from there on, over and over
    python -m alice_mcp.decoder SOURCE SECONDS whole     the same, but first all of it is fetched
    python -m alice_mcp.decoder                  the tags of the files that are named on the input

A process of its own, without any rights: it opens whatever somebody has put on the internet, and
what a broken stream does to it is not done to the satellite. PyAV brings the libraries of ffmpeg
(`alice-mcp[music]`). Radio stations differ by 15 dB, and files, too: all of them come out equally
loud.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import re
import resource
import ssl
import subprocess
import sys
import urllib.request
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

RATE = 48000
# Yandex Music plays at -14 LUFS in stereo, which is this much from one loudspeaker: 2 dB louder
# than her voice.
LOUDNESS = -17.0
USUAL = -14.0  # What is not known yet counts as this loud. Most stations are even louder.
QUIETEST, LOUDEST = -20.0, 9.0  # So far is anything changed, in dB,
AT_FIRST, LATER = 0.8, 0.05  # and so much every 0.1 s: soon in the first seconds, then unheard.
FIRST_S = 4.0
MEMORY = 256 << 20  # Mostly it needs 12 MB.
NOBODY = 65534
SONG = 64 << 20  # No song has more bytes.
WEB = {"user_agent": "Mozilla/5.0", "reconnect": "1", "reconnect_streamed": "1",
       "reconnect_delay_max": "4", "protocol_whitelist": "http,https,tcp,tls,crypto",
       "ca_file": ssl.get_default_verify_paths().cafile or ""}
NOISE = "anoisesrc="  # A sound that ffmpeg makes itself, by the name of its filter.
TAGS = {"title", "artist", "album", "album_artist", "genre", "track"}


def started(*arguments: str, stdin: int = subprocess.DEVNULL) -> subprocess.Popen[bytes]:
    """This module in a process of its own, which gets neither rights nor secrets."""
    rights: dict[str, Any] = {} if os.geteuid() else {
        "user": NOBODY, "group": NOBODY, "extra_groups": ()}
    return subprocess.Popen(
        [sys.executable, "-m", "alice_mcp.decoder", *arguments], stdin=stdin,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/",
        env={name: value for name, value in os.environ.items() if name.startswith("PYTHON")},
        **rights)


def fetched(source: str) -> io.BytesIO:
    """A song begins sooner that way: ffmpeg asks for its end, too, before it gives a sound. And
    nobody would keep a connection open until the song before it has ended."""
    with urllib.request.urlopen(urllib.request.Request(
            source, headers={"User-Agent": WEB["user_agent"]}), timeout=12) as reply:
        return io.BytesIO(reply.read(SONG))


def sound(source: str, seconds: float, again: bool = False, whole: bool = False) -> Iterator[bytes]:
    av = importlib.import_module("av")
    with (av.open(fetched(source)) if whole
          else av.open(source, options=WEB, timeout=(8, 12)) if "://" in source
          else av.open(source, format="lavfi") if source.startswith(NOISE)
          else av.open(Path(source))) as file:
        stream = file.streams.audio[0]
        if seconds > 0:
            file.seek(round(seconds * 1_000_000))
        graph, gain = av.filter.Graph(), LOUDNESS - USUAL
        shape = f"sample_rates={RATE}:channel_layouts=mono:sample_fmts="
        chain = [graph.add_abuffer(template=stream), *(graph.add(*each) for each in (
            ("aformat", f"{shape}flt"), ("ebur128", "metadata=1:framelog=quiet"),
            ("volume", f"{gain}dB"), ("alimiter", "limit=0.9:level=0"),
            ("aformat", f"{shape}s16"), ("abuffersink", "")))]
        for one, other in pairwise(chain):
            one.link_to(other)
        graph.configure()
        samples = 0
        for frame in _frames(av, file, stream, again):
            chain[0].push(frame)
            while True:
                try:
                    out = chain[-1].pull()
                except (av.error.BlockingIOError, av.error.EOFError):
                    break
                samples += out.samples
                loud = float(out.metadata.get("lavfi.r128.I", -70))
                aim = min(max(LOUDNESS - (loud if loud > -60 else USUAL), QUIETEST), LOUDEST)
                most = (AT_FIRST if samples < FIRST_S * RATE else LATER) * out.samples / RATE * 10
                if abs(aim - gain) > 0.05:
                    gain += min(max(aim - gain, -most), most)
                    chain[3].process_command("volume", f"{gain:.2f}dB")
                yield bytes(out.planes[0])[:out.samples * 2]


def _frames(av: Any, file: Any, stream: Any, again: bool) -> Iterator[Any]:
    """A damaged piece is left out, and at the end comes the mark that it was the end, unless it
    shall begin `again`."""
    sounds = True
    while sounds:
        sounds = False
        for packet in file.demux(stream):
            try:
                for frame in packet.decode():
                    frame.pts = None if again else frame.pts  # Or time would go back.
                    yield frame
                    sounds = again
            except av.error.InvalidDataError:
                continue
        if sounds:
            file.seek(0)
    yield None


def plain(text: str) -> str:
    """Old files have their tags in cp1251 without a word about it."""
    with contextlib.suppress(UnicodeError):
        if re.search("[\udc80-\udcff]", text):
            text = text.encode("utf-8", "surrogateescape").decode("cp1251")
        elif re.search("[À-ÿ]{3}", text) and not re.search("[А-я]", text):
            text = text.encode("latin-1").decode("cp1251")
    return " ".join(text.split())


def tags(path: str) -> dict[str, Any]:
    """Nothing if it is no music. A picture on the cover is a stream, too."""
    av = importlib.import_module("av")
    try:
        with av.open(Path(path)) as file:
            if not file.streams.audio:
                return {}
            known = {**file.streams.audio[0].metadata, **file.metadata}
            return {"seconds": round((file.duration or 0) / 1_000_000), **{
                name.lower(): plain(text) for name, text in known.items() if name.lower() in TAGS}}
    except (av.error.FFmpegError, ValueError, IndexError):
        return {}


def main(argv: list[str]) -> int:
    resource.setrlimit(resource.RLIMIT_DATA, (MEMORY, MEMORY))
    if not argv:
        importlib.import_module("av")
        print("ready", flush=True)
        for line in sys.stdin:
            print(json.dumps(tags(json.loads(line))), flush=True)
        return 0
    source, seconds, *way = argv
    with contextlib.suppress(BrokenPipeError):
        for piece in sound(source, float(seconds), "again" in way, "whole" in way):
            sys.stdout.buffer.write(piece)
            sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
