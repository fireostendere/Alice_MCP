"""What «Вега» shows on a station with a display; a synthetic one, never a real device."""

from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from array import array
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import alarms, voice_player
from alice_mcp import device_runtime as rt
from alice_mcp import voice_lights as vl
from alice_mcp.core import SafetyError

SOURCE = Path(voice_player.__file__).parent / "native/voice_lights.c"
NODES = [f"{letter}{digit}" for digit in range(4) for letter in "ABCDEFG"] + [
    "DEGREE", "DH", "DL", "DM"]
RING, BUTTON, CLOCK = range(3)
NEVER, LATER = 0xffff, 1 << 24
STILL = b"\x20\x40\xc0" * 16  # A mode that does not move.
SOCKET = f"alice-lights-{os.getpid()}"  # Several of these tests may run at once.
# The driver of the ring and the button: their LEDs get what is in the memory when that is sent.
# Here they are a file beside it, which one of both programs at a time can send to, and if there is
# another one what was sent before ends later. (To write or to read the real one sends what was
# there before.) As often as a file `.fails` is long nothing gets through.
DRIVER = r"""
#include <fcntl.h>
#include <linux/fb.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
ssize_t readlink(const char *name, char *path, size_t size);
ssize_t pread(int file, void *data, size_t size, off_t at);
int truncate(const char *path, off_t size);
int ioctl(int file, unsigned long request, ...) {
    char name[64], path[512] = "", busy[520], levels[48];
    if (request != FBIOPAN_DISPLAY) return 0;
    snprintf(name, sizeof name, "/proc/self/fd/%d", file);
    if (readlink(name, path, sizeof path - 6) < 0) return -1;
    snprintf(busy, sizeof busy, "%s.fails", path);
    struct stat fails;
    if (!stat(busy, &fails) && fails.st_size) return truncate(busy, fails.st_size - 1) - 1;
    snprintf(busy, sizeof busy, "%s.busy", path);
    if (!unlink(busy)) return 0;
    const int leds = open(strcat(path, ".leds"), O_WRONLY);
    flock(leds, LOCK_EX);
    const ssize_t size = pread(file, levels, sizeof levels, 0);
    const int sent = write(leds, levels, (size_t)size) == size ? 0 : -1;
    close(leds);
    return sent;
}
"""


def segments(text: str, level: int = 255, dot: bool = False) -> bytes:
    """«07:42» on the display; without a colon that is dark, too."""
    digits = text.replace(":", "")
    lit = {f"{letter}{at}" for at, digit in enumerate(digits) for letter in rt.SEGMENTS[digit]}
    lit |= {"DH", "DL"} if ":" in text else set()
    lit |= {"DEGREE"} if dot else set()
    return bytes(level * (node in lit) for node in NODES)


def local(ahead: float = 0) -> str:
    """The time that this station shows, an hour before UTC."""
    minute = int(time.time() + ahead) // 60 + 23 * 60
    return f"{minute // 60 % 24:02}:{minute % 60:02}"


class Minute:
    """This one or the last one on the display, where the time stays as Quasar has written it."""

    def __init__(self, level: int = 90, dot: bool = False) -> None:
        self.level, self.dot = level, dot

    def __eq__(self, there: object) -> bool:
        return there in {segments(local(-ago), self.level, self.dot) for ago in (0, 60)}

    def hex(self) -> str:
        return segments(local(), self.level, self.dot).hex()


class Station:
    """Its lights are files. Quasar, if it is one of these, writes there, too."""

    def __init__(self, program: Path | None, folder: Path, *, button: bool = True) -> None:
        self.ring, self.button = folder / "fb1", folder / "fb0"
        for output, size in (RING, 48), (BUTTON, 18):
            self.draws(output, bytes(size))
        self.nodes = [folder / f"x:clock{node}/brightness" for node in NODES]
        for node in self.nodes:
            node.parent.mkdir()
            node.write_text("0\n")
        self.quasar(segments(local(), 90))
        if program is None:
            return
        self.process = subprocess.Popen(
            [program, folder / "x:clock", self.ring, "48",
             *([self.button, "18"] if button else [])],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert self.process.stdout is not None
        assert self.process.stdout.readline() == b"ready\n"

    def quasar(self, levels: bytes) -> None:
        for node, level in zip(self.nodes, levels, strict=True):
            with node.open("r+") as file:
                file.write(f"{level}\n")

    def draws(self, output: int, levels: bytes) -> None:
        memory = (self.ring, self.button)[output]
        for path in memory, Path(f"{memory}.leds"):
            path.touch()
            with path.open("r+b", buffering=0) as file:
                fcntl.flock(file, fcntl.LOCK_EX)
                # Somebody may have drawn over it before it is sent.
                file.write(levels if path == memory else memory.read_bytes())

    def clock(self) -> bytes:
        return bytes(int(node.read_text().split()[0]) for node in self.nodes)

    def hears(self, letter: str, number: int = 0, data: bytes = b"") -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(struct.pack("<cI", letter.encode(), number) + data)
        self.process.stdin.flush()

    def learns(self, number: int, output: int, frames: list[tuple[int, bytes]],
               again: int = 0) -> None:
        data = struct.pack("<BBH", number, output, again) + b"".join(
            struct.pack("<H", ms) + levels for ms, levels in frames)
        self.hears("A", len(data), data)

    @contextlib.contextmanager
    def plays(self, *levels: int) -> Iterator[None]:
        """Music, as its player tells of it: four bands and all of it."""
        over = threading.Event()

        def tells() -> None:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as player:
                while not over.wait(0.04):
                    player.sendto(bytes(levels), f"\0{SOCKET}".encode().ljust(108, b"\0"))

        thread = threading.Thread(target=tells)
        thread.start()
        try:
            yield
        finally:
            over.set()
            thread.join()

    def shows(self, output: int, wanted: bytes | Minute, within: float = 5.0) -> float:
        """When it is there. A busy computer may need long: whoever wants it soon measures that."""
        late = time.monotonic() + within
        while (there := self.sees(output)) != wanted:
            assert time.monotonic() < late, (there.hex(), wanted.hex())
            time.sleep(0.002)
        return time.monotonic()

    def fails(self, output: int) -> None:
        """The next frame does not get through to the lights."""
        Path(f"{(self.ring, self.button)[output]}.fails").write_text("1")

    def sees(self, output: int) -> bytes:
        """What shines there, whatever is in the memory."""
        return self.clock() if output == CLOCK else Path(
            f"{(self.ring, self.button)[output]}.leds").read_bytes()

    def turns(self, wanted: bytes, within: float = 3.0) -> None:
        """The ring shows that in the end, and much else on the way there: it is no jump."""
        seen, late = {self.sees(RING)}, time.monotonic() + within
        while (there := self.sees(RING)) != wanted:
            assert time.monotonic() < late, there.hex()
            seen.add(there)
            time.sleep(0.002)
        assert len(seen) > 6  # Of 30, for a busy computer misses some.

    def stays(self, output: int, wanted: Callable[[bytes], bool], seconds: float) -> None:
        late = time.monotonic() + seconds
        while time.monotonic() < late:
            assert wanted(there := self.sees(output)), there.hex()
            time.sleep(0.005)


@pytest.fixture(scope="module")
def program(tmp_path_factory: Any) -> Path:
    compiler, folder = shutil.which("cc"), tmp_path_factory.mktemp("built")
    if not compiler:
        pytest.skip("The synthetic station requires an existing C compiler")
    (folder / "driver.c").write_text(DRIVER)
    subprocess.run([compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wconversion",
                    f'-DLIGHTS="\\0{SOCKET}"', SOURCE, folder / "driver.c",
                    "-o", folder / "voice-lights"], check=True, timeout=60)
    return Path(folder / "voice-lights")


@pytest.fixture
def station(program: Path, tmp_path: Path) -> Iterator[Station]:
    station = Station(program, tmp_path)
    yield station
    station.process.kill()
    station.process.wait()


def test_a_scene_goes_round_until_another_or_nothing_takes_its_place(station: Station) -> None:
    first, second = bytes(range(48)), bytes(range(100, 148))
    station.learns(3, RING, [(60, bytes(48)), (60, first), (60, second)], again=1)
    station.learns(3, BUTTON, [(1000, bytes(range(18)))])
    station.learns(3, CLOCK, [(1000, segments("88:88"))])
    station.learns(4, BUTTON, [(20, bytes(range(18, 36)))], again=NEVER)
    station.hears("S", 0x030303)
    began = station.shows(RING, first)
    # The display is as bright as Quasar has made the time for this light.
    assert station.shows(CLOCK, segments("88:88", 90)) - began < 0.05
    station.shows(BUTTON, bytes(range(18)))
    assert 0.04 < station.shows(RING, second) - began < 0.1
    assert 0.1 < station.shows(RING, first) - began < 0.17  # The first frame was an opening.
    station.hears("S", LATER)
    station.hears("S", 0x030303)  # So the dark between two scenes is never seen.
    station.stays(CLOCK, segments("88:88", 90).__eq__, 0.2)
    station.hears("S", 0x0400 | LATER)
    began = time.monotonic()
    station.shows(BUTTON, bytes(range(18, 36)))
    station.shows(RING, bytes(48))
    station.shows(BUTTON, bytes(18))
    # The time comes back half a second after all the rest has gone.
    station.stays(CLOCK, bytes(32).__eq__, 0.4)
    assert 0.6 < station.shows(CLOCK, Minute()) - began < 0.85


def test_the_light_of_a_voice_is_as_bright_as_the_voice(station: Station) -> None:
    station.learns(1, RING, [(1000, b"\xff\xff\x00" * 16)])
    station.hears("V")
    station.hears("V", 2, bytes([102, 204]))
    station.hears("V", 1, bytes([51]))
    station.hears("S", 1)
    seen: list[int] = []
    late = time.monotonic() + 0.2
    while time.monotonic() < late:
        there = station.sees(RING)
        assert there == bytes([there[0], there[0], 0]) * 16
        if there[0] != (seen or [0])[-1]:
            seen.append(there[0])
        time.sleep(0.002)
    assert seen == [102, 204, 51, 15]  # And hardly at all when nothing more is known.


def bars(*levels: tuple[int, int, int]) -> bytes:
    """How bright the lowest, the middle and the highest part of each digit are."""
    lit = {f"{letter}{digit}": level for digit, parts in enumerate(levels)
           for letter, level in zip("DGA", parts, strict=True)}
    return bytes(lit.get(node, 0) for node in NODES)


def test_music_moves_four_bars_while_nothing_else_is_on_the_display(station: Station) -> None:
    station.learns(30, CLOCK, [(1000, bars(*[tuple(255 * (at == step) for at in range(3))] * 4))
                               for step in range(3)])  # type: ignore[arg-type]
    station.learns(3, CLOCK, [(1000, segments("88:88"))])
    station.shows(CLOCK, Minute())
    playing = bars((90, 90, 90), (90, 46, 0), (54, 0, 0), (0, 0, 0))
    with station.plays(255, 128, 51, 0, 255):
        station.shows(CLOCK, playing)
        station.stays(RING, bytes(48).__eq__, 0.1)  # This one has no light for the ring.
        station.quasar(segments(local(), 90))  # A new minute is hardly seen.
        station.shows(CLOCK, playing, 0.1)
        station.hears("S", 3 << 16)
        station.shows(CLOCK, segments("88:88", 90))
        station.hears("S", LATER)
        station.shows(CLOCK, playing, 0.5)  # At once: only the time waits for a moment.
        left, whole = 65_000, 90_000
        station.hears("T", 8, struct.pack("<II", left, whole))
        time.sleep(0.1)
        assert station.sees(CLOCK) in {segments(f"01:0{second}", 90) for second in (4, 5)}
        station.hears("T", 8, bytes(8))
        station.shows(CLOCK, playing)
    station.shows(CLOCK, bytes(32))  # It falls slowly, and then the time comes back.
    station.stays(CLOCK, bytes(32).__eq__, 0.4)
    station.shows(CLOCK, Minute())


def test_the_light_of_music_waits_for_a_program_whose_host_has_gone(
        program: Path, tmp_path: Path) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as old:
        old.bind(f"\0{SOCKET}".encode().ljust(108, b"\0"))
        station = Station(program, tmp_path)
        station.learns(30, RING, [(1000, b"\xff" * 48)])
        station.stays(RING, bytes(48).__eq__, 0.1)
    station.hears("K")
    try:
        with station.plays(0, 0, 0, 0, 255):
            station.shows(RING, b"\xff" * 48)
    finally:
        station.process.kill()
        station.process.wait()


def test_what_alice_shows_of_a_press_is_hidden_but_no_new_volume(station: Station) -> None:
    station.learns(30, CLOCK, [(1000, bars(*[(255, 255, 255)] * 4))])
    station.learns(9, CLOCK, [(60, bytes(32)), (200, segments("11:77")), (600, bytes(32))], NEVER)
    station.shows(CLOCK, Minute())
    station.hears("H", 2000)
    began = time.monotonic()
    violet, playing = b"\xf3\0\xe8" * 16, bars(*[(90, 90, 90)] * 4)
    sign = bytes(90 * (node in {"B1", "C1", "E2", "F2"}) for node in NODES)
    both = bytes(map(max, sign, segments("2   ", 90)))  # Of the time there was a digit left.
    for drawn in sign, bytes(32), both:
        station.draws(RING, violet)
        station.quasar(drawn)
        station.shows(RING, bytes(48))
        station.shows(CLOCK, Minute())
    with station.plays(255, 255, 255, 255, 255):
        station.shows(CLOCK, playing)
        station.quasar(sign)
        station.shows(CLOCK, playing)
        station.hears("S", 9 << 16)  # The end of a sign is dark: there the music goes on.
        at = station.shows(CLOCK, segments("11:77", 90))
        assert station.shows(CLOCK, playing) - at < 0.6
        volume = segments("5   ", 90)
        station.draws(RING, b"\0\x20\x40" * 16)
        time.sleep(0.02)
        station.quasar(volume)
        station.stays(CLOCK, volume.__eq__, 0.2)
        station.draws(RING, bytes(48))
        station.quasar(segments(local(), 90))
        station.shows(CLOCK, playing)
        for node, level in reversed(list(zip(station.nodes, both, strict=True))):
            node.write_text(f"{level}\n")  # In any order.
            time.sleep(0.002)
        station.shows(CLOCK, playing, 0.1)
        time.sleep(max(began + 2.1 - time.monotonic(), 0))
        station.stays(CLOCK, playing.__eq__, 0.1)  # That is forgotten with the rest.
    station.shows(CLOCK, Minute(), 2)
    station.draws(RING, violet)
    station.quasar(sign)
    station.stays(CLOCK, sign.__eq__, 0.2)
    assert station.sees(RING) == violet
    station.draws(RING, bytes(48))
    station.quasar(segments(local(), 90))


def test_music_lights_the_ring_as_bright_as_it_is_loud(station: Station) -> None:
    first, second = bytes(range(100, 148)), bytes(range(200, 248))
    station.learns(30, RING, [(40, first), (40, second)])
    station.learns(3, RING, [(1000, b"\7" * 48)])
    station.learns(2, RING, [(1000, b"\5" * 48)])
    half = [bytes(level * 128 // 255 for level in levels) for levels in (first, second)]
    began = time.monotonic()
    with station.plays(0, 0, 0, 0, 128):
        station.shows(RING, half[0])
        assert time.monotonic() - began > 0.13  # It has grown.
        for wanted in half[1], half[0], half[1]:
            assert station.shows(RING, wanted) - began < 1
        station.stays(CLOCK, Minute().__eq__, 0.1)
        station.hears("S", 3)
        station.shows(RING, b"\7" * 48)
        station.hears("S", 0)
        station.shows(RING, half[0])
        # What Quasar draws there stays until it has put it out.
        station.draws(RING, b"\x30\x0d\xdf" * 16)
        station.stays(RING, (b"\x30\x0d\xdf" * 16).__eq__, 0.2)
        station.draws(RING, bytes(48))
        station.shows(RING, half[0])
        station.hears("T", 8, struct.pack("<II", 300_000, 600_000))
        station.shows(RING, b"\5" * 48)
        station.hears("T", 8, bytes(8))
        station.shows(RING, half[1])
    station.shows(RING, bytes(48))


def test_each_frame_of_a_mode_goes_over_into_the_next(station: Station) -> None:
    station.learns(32, RING, [(400, b"\0\0\x10" * 16), (400, b"\0\0\xd0" * 16)])
    station.stays(RING, lambda there: there[2] < 0x60, 0.2)  # It begins softly.
    time.sleep(1.2)
    seen: set[int] = set()
    station.stays(RING, lambda there: there == bytes([0, 0, there[2]]) * 16
                  and seen.add(there[2]) is None, 1.6)
    assert min(seen) < 0x30 and max(seen) > 0xb0 and len(seen) > 10


def test_a_mode_is_behind_her_lights_and_comes_back_softly(station: Station) -> None:
    station.learns(32, RING, [(1000, STILL)])
    station.turns(STILL)
    station.learns(3, RING, [(1000, b"\xf0\xf0\0" * 16)])
    station.hears("S", 0x0303)
    station.shows(RING, b"\xf0\xf0\0" * 16, 0.2)
    station.hears("S", LATER)
    while (there := station.sees(RING)) != STILL:
        assert there[0] and there[1]  # It was never dark between them.
    assert station.sees(BUTTON) == bytes(18)
    other = bytes(reversed(STILL))
    station.learns(32, RING, [(1000, other)])
    station.turns(other)
    station.learns(32, RING, [])
    station.turns(bytes(48))
    station.stays(RING, bytes(48).__eq__, 0.2)


def test_a_mode_makes_way_for_what_quasar_draws(station: Station) -> None:
    purple, green = b"\xff\x0f\x33" * 16, b"\x01\x89\x14" * 16
    station.learns(32, RING, [(1000, STILL)])
    station.turns(STILL)
    for _ in range(2):  # Alice, whose light may be dark for a moment.
        station.draws(RING, purple)
        station.stays(RING, purple.__eq__, 0.3)
        station.draws(RING, bytes(48))
        station.stays(RING, bytes(48).__eq__, 0.15)
    station.turns(STILL)
    station.draws(RING, bytes(48))  # If only that is put out it is there again at once.
    station.shows(RING, STILL, 0.2)
    station.quasar(segments("  40", 90))
    station.draws(RING, green)
    station.stays(RING, green.__eq__, 1)
    station.draws(RING, bytes(48))
    station.quasar(segments(local(), 90))
    station.turns(STILL)
    station.draws(RING, purple)
    time.sleep(0.1)
    station.learns(32, RING, [])  # It ends meanwhile.
    station.stays(RING, purple.__eq__, 0.3)
    station.draws(RING, bytes(48))
    station.stays(RING, bytes(48).__eq__, 0.5)


def test_music_and_a_timer_go_before_a_mode(station: Station) -> None:
    station.learns(32, RING, [(1000, STILL)])
    station.turns(STILL)
    with station.plays(255, 255, 255, 255, 255):
        station.stays(RING, STILL.__eq__, 0.3)  # A Mini 3 has no such light on its ring.
        station.learns(30, RING, [(1000, b"\xff" * 48)])
        station.shows(RING, b"\xff" * 48)
    station.turns(STILL)
    station.learns(2, RING, [(1000, b"\5" * 48)])
    station.hears("T", 8, struct.pack("<II", 300_000, 600_000))
    station.shows(RING, b"\5" * 48)
    station.hears("T", 8, bytes(8))
    station.turns(STILL)


def test_a_dark_display_shows_only_what_is_drawn_there(station: Station) -> None:
    station.learns(3, CLOCK, [(1000, segments("88:88"))])
    station.learns(30, CLOCK, [(1000, bars(*[(255, 255, 255)] * 4))])
    station.hears("N", 1)
    station.shows(CLOCK, bytes(32), 0.1)
    station.hears("D", 1)
    station.hears("T", 8, struct.pack("<II", 65_000, 90_000))
    with station.plays(255, 255, 255, 255, 255):
        station.stays(CLOCK, bytes(32).__eq__, 0.4)
    station.hears("T", 8, bytes(8))
    station.quasar(segments(local(), 90))  # A new minute is hardly seen.
    station.shows(CLOCK, bytes(32), 0.1)
    station.hears("S", 3 << 16)
    station.shows(CLOCK, segments("88:88", 90))
    station.hears("S", LATER)
    station.shows(CLOCK, bytes(32))
    volume = segments("5   ", 90)
    station.quasar(volume)
    station.stays(CLOCK, volume.__eq__, 0.4)
    station.quasar(segments(local(), 90))
    station.shows(CLOCK, bytes(32), 0.1)
    station.stays(CLOCK, bytes(32).__eq__, 1.2)
    station.hears("N")
    station.shows(CLOCK, Minute(dot=True))


def test_a_drawing_goes_before_a_scene_and_before_the_time(station: Station) -> None:
    station.learns(3, RING, [(1000, b"\x01" * 48)])
    station.learns(3, CLOCK, [(1000, segments("88:88"))])
    for again in NEVER, 1:
        station.learns(20, CLOCK, [(120, segments("0  4")), (50, bytes(32))], again)
        station.hears("S", 0x030003)
        station.hears("P", 20)
        began = station.shows(CLOCK, segments("0  4", 90))
        if again == 1:  # It belongs to the scene:
            assert station.shows(CLOCK, bytes(32)) - began > 0.1
            station.stays(CLOCK, bytes(32).__eq__, 0.2)
            station.hears("P", 20)
            station.shows(CLOCK, segments("0  4", 90))
            station.hears("S")  # it is over with that, however much of it is left.
            station.shows(CLOCK, Minute(), 0.05)
            continue
        assert 0.15 < station.shows(CLOCK, segments("88:88", 90)) - began < 0.25
        station.hears("S")
        station.shows(CLOCK, Minute())
        station.hears("P", 20)  # Without a scene it is shown as well,
        began = station.shows(CLOCK, segments("0  4", 90))
        assert 0.1 < station.shows(CLOCK, Minute()) - began < 0.35
        station.hears("P", 20)
        station.shows(CLOCK, segments("0  4", 90))
        station.hears("P")  # unless somebody ends it.
        station.shows(CLOCK, Minute(), 0.12)


def test_a_timer_counts_down_and_an_alarm_is_a_dot(station: Station) -> None:
    station.learns(2, RING, [(20, bytes([left] * 48)) for left in (200, 100, 50, 0)])
    station.hears("D", 1)
    station.shows(CLOCK, Minute(90, dot=True))
    station.quasar(segments(local(), 30))  # Quasar shows a new minute, or the room gets dark.
    station.shows(CLOCK, Minute(30, dot=True))
    station.hears("T", 8, struct.pack("<II", 3600_000 + 700, 7200_000))
    station.stays(CLOCK, Minute(30, dot=True).__eq__, 0.4)
    station.shows(CLOCK, segments("59:59", 30), 2)
    began = station.shows(CLOCK, segments("59:58", 30), 1.2)
    station.quasar(segments(local(), 60))
    station.shows(CLOCK, segments("59:58", 60), 0.1)
    assert 0.9 < station.shows(CLOCK, segments("59:57", 60), 1.2) - began < 1.1
    station.learns(3, CLOCK, [(100, segments("88:88"))])
    station.hears("S", 0x030000)
    station.shows(CLOCK, segments("88:88", 60))
    station.hears("S")
    station.shows(CLOCK, segments("59:56", 60), 1.2)
    assert station.sees(RING) == bytes(48)
    station.hears("T", 8, bytes(8))
    station.hears("D", 0)
    # The time comes back as after a scene.
    began = station.shows(CLOCK, bytes(32), 0.1)
    assert 0.5 < station.shows(CLOCK, Minute(60)) - began < 0.7


def test_a_station_without_that_ring_only_waits_meanwhile(station: Station) -> None:
    station.hears("T", 8, struct.pack("<II", 500_000, 600_000))
    station.stays(RING, bytes(48).__eq__, 1)
    ticks = Path(f"/proc/{station.process.pid}/stat").read_text().rsplit(") ", 1)[1].split()
    assert int(ticks[11]) + int(ticks[12]) < 0.2 * os.sysconf("SC_CLK_TCK")


def test_the_ring_shows_the_last_ten_minutes_of_a_timer(station: Station) -> None:
    station.learns(2, RING, [(20, bytes([left] * 48)) for left in (200, 100, 50, 0)])
    station.hears("T", 8, struct.pack("<II", 600_000 + 400, 1200_000 + 800))
    station.stays(RING, bytes(48).__eq__, 0.3)
    station.shows(RING, bytes([50] * 48), 0.4)  # And how much of all of it has gone.
    station.hears("T", 8, struct.pack("<II", 2500, 10_000))
    station.shows(CLOCK, segments("00:02", 90))
    station.shows(RING, bytes(48))
    began = station.shows(CLOCK, segments("00:00", 90), 1.8)
    assert 0.9 < station.shows(CLOCK, bytes(32), 1.2) - began < 1.1


def test_quasar_shows_a_volume_and_alice_whatever_she_does(station: Station) -> None:
    mine, green, purple = b"\xff\xff\x00" * 16, b"\x01\x89\x14" * 16, b"\xff\x0f\x33" * 16
    other = b"\xfe\xfe\x00" * 16
    station.learns(3, RING, [(20, mine), (20, other)])
    station.learns(3, CLOCK, [(20, segments("88:88")), (20, segments("8  8"))])
    station.hears("S", 0x030003)
    station.shows(RING, mine)
    station.quasar(segments("  40", 90))
    station.draws(RING, green)
    began = time.monotonic()
    station.stays(RING, green.__eq__, 1)
    station.stays(CLOCK, segments("  40", 90).__eq__, 1)
    station.draws(RING, bytes(48))
    station.quasar(segments(local(), 90))
    assert 2 < station.shows(RING, mine, 0.05) - began < 2.15
    station.hears("S")
    station.shows(RING, bytes(48))
    station.draws(RING, purple)  # Alice, while nothing else is shown.
    station.stays(RING, purple.__eq__, 0.3)
    station.shows(CLOCK, Minute())


def test_alices_light_is_drawn_over_at_once(station: Station) -> None:
    """She answers there unheard, and her frames come as fast as her own ones."""
    for output, size in (RING, 48), (BUTTON, 18):
        station.learns(3, output, [(5000, b"\xff\xff\x00" * (size // 3))])
    station.hears("S", 0x0303)
    station.shows(BUTTON, b"\xff\xff\x00" * 6)
    purple, seen, looks = 0, 0, 0
    for frame in range(25):
        light = bytes([0xff - frame, 0x0f, 0x33])
        station.draws(RING, light * 16)
        station.draws(BUTTON, light * 6)
        late = time.monotonic() + 0.02
        while time.monotonic() < late:
            looks += 1
            purple += station.sees(RING)[2] != 0
            seen += station.sees(BUTTON)[2] != 0
    assert purple < looks / 4 and seen < looks / 4
    station.shows(RING, b"\xff\xff\x00" * 16, 0.05)
    station.shows(BUTTON, b"\xff\xff\x00" * 6, 0.05)


def test_what_alice_draws_meanwhile_is_cyan(station: Station) -> None:
    """As bright as it was and as long: her pulse after «стоп», which stock Alice shows, too."""
    for output, leds in (RING, 16), (BUTTON, 6):
        station.learns(9, output, [(1000, cyan(1, leds))])
    station.hears("S", 0x0909)
    for output, leds in (RING, 16), (BUTTON, 6):
        station.shows(output, cyan(1, leds))  # So it has begun.
    for level in 0x40, 0xf0, 0x05, 0x00:
        for output, leds in (RING, 16), (BUTTON, 6):
            for _ in range(2):  # If one is seen half drawn, the next one comes soon.
                station.draws(output, bytes([level, level // 16, level // 5]) * leds)
                time.sleep(0.02)
            station.shows(output, cyan(level, leds))
        station.stays(RING, cyan(level, 16).__eq__, 0.15)
    sun = b"\x08\x60\x80" * 6 + bytes(30)  # A picture has its own colours.
    station.draws(RING, sun)
    station.stays(RING, sun.__eq__, 0.15)
    station.draws(RING, b"\x01\x89\x14" * 16)  # A new volume.
    station.stays(RING, (b"\x01\x89\x14" * 16).__eq__, 0.3)


def test_what_alice_draws_on_both_at_once_is_lost_on_neither(station: Station) -> None:
    """Else a light that she puts out after a while stays on."""
    for output, leds in (RING, 16), (BUTTON, 6):
        station.learns(9, output, [(1000, cyan(1, leds))])
    station.hears("S", 0x0909)
    for output, leds in (RING, 16), (BUTTON, 6):
        station.shows(output, cyan(1, leds))  # So it has begun.
    for level in 0x40, 0x00:
        station.process.send_signal(signal.SIGSTOP)  # It sees both frames in one look.
        os.waitid(os.P_PID, station.process.pid, os.WSTOPPED)
        for output, leds in (RING, 16), (BUTTON, 6):
            station.draws(output, bytes([level, level // 16, level // 5]) * leds)
        station.process.send_signal(signal.SIGCONT)
        for output, leds in (RING, 16), (BUTTON, 6):
            station.shows(output, cyan(level, leds))
        station.stays(BUTTON, cyan(level, 6).__eq__, 0.15)


def test_her_frame_does_not_stay_if_it_comes_after_ours(station: Station) -> None:
    """The driver may still be sending it then. Nothing in the memory tells of that."""
    station.learns(3, RING, [(1000, cyan(0x80, 16))])
    station.hears("S", 3)
    station.shows(RING, cyan(0x80, 16))
    busy = Path(f"{station.ring}.busy")
    busy.touch()
    station.draws(RING, b"\xff\x0f\x33" * 16)
    station.shows(RING, cyan(0x80, 16))
    assert not busy.exists()


@pytest.mark.parametrize("picture", [
    bytes(12) + b"\x00\x01\x01" * 3 + bytes(27), b"\x00\x1b\x6b\x00\x6c\xba" * 5 + bytes(18),
], ids=["sun", "music"])
def test_a_sun_or_the_light_of_music_is_no_new_volume(station: Station, picture: bytes) -> None:
    """That has one colour on the whole ring. All else makes way for her light, as Alice does."""
    station.learns(3, RING, [(1000, cyan(0x80, 16))])
    station.hears("S", 3)
    station.shows(RING, cyan(0x80, 16))
    for _ in range(5):
        station.draws(RING, picture)
        station.shows(RING, cyan(0x80, 16))
        time.sleep(0.02)
    for after in picture, b"\xdf\x0d\x30" * 16:  # Some frames of a picture are even, too.
        for _ in range(4):  # As Quasar does: while Alice draws one alone may be seen half drawn.
            station.draws(RING, b"\x00\x1f\x26" * 16)
            time.sleep(0.02)
        station.stays(RING, (b"\x00\x1f\x26" * 16).__eq__, 0.1)
        station.draws(RING, after)
        station.shows(RING, cyan(0x80, 16))
        time.sleep(0.02)


def test_alices_drawing_holds_nothing_up(station: Station) -> None:
    """Quasar sends what is in the memory only where she draws, and only while she does."""
    first, last = b"\x09\x09\x00" * 16, b"\x08\x08\x00" * 16
    station.learns(3, RING, [(100, first), (5000, last)])
    station.learns(3, BUTTON, [(20, bytes([level, level, 0]) * 6) for level in range(1, 31)])
    station.hears("S", 0x0303)
    began, seen = station.shows(RING, first), set()
    while time.monotonic() < began + 0.095:
        station.draws(RING, b"\xff\x0f\x33" * 16)
        time.sleep(0.015)
        seen.add(station.sees(BUTTON))
    assert len(seen) > 2
    station.shows(RING, last, 0.5)


@pytest.mark.parametrize("number", ["  40", "30  "])
def test_what_quasar_has_put_back_itself_stays(station: Station, number: str) -> None:
    """The volume when it has grown stands on the right, else on the left."""
    station.learns(3, CLOCK, [(20, segments("88:88"))])
    station.hears("S", 0x030000)
    station.shows(CLOCK, segments("88:88", 90))
    station.quasar(segments(number, 90))
    station.stays(CLOCK, segments(number, 90).__eq__, 1)
    station.hears("S")
    station.stays(CLOCK, segments(number, 90).__eq__, 1.2)
    station.quasar(segments(local(), 90))
    station.stays(CLOCK, Minute().__eq__, 0.5)


def test_what_alice_draws_stays_until_she_shows_the_time(station: Station) -> None:
    """She writes to the display only when something changes there."""
    for picture in segments("   4", 90, dot=True), segments("0  0", 90), bytes(32):
        station.quasar(picture)
        station.stays(CLOCK, picture.__eq__, 0.4)  # Her own «4°», and nobody else has anything.
        station.quasar(segments(local(), 90))
        station.hears("T", 8, struct.pack("<II", 599_500, 600_000))
        late = time.monotonic() + 1
        while station.clock() not in (count := {segments(f"09:{second}", 90)
                                                for second in range(50, 60)}):
            assert time.monotonic() < late
        time.sleep(0.02)  # Not in the very moment in which that is written.
        station.quasar(picture)
        station.stays(CLOCK, picture.__eq__, 1.3)
        station.quasar(segments(local(), 90))
        late = time.monotonic() + 0.3
        while station.clock() not in count:
            assert time.monotonic() < late
        # After a scene it is there at once.
        station.learns(3, CLOCK, [(20, segments("88:88"))])
        station.hears("S", 0x030000)
        station.shows(CLOCK, segments("88:88", 90))
        station.hears("S")
        late = time.monotonic() + 0.2
        while station.clock() not in count:
            assert time.monotonic() < late
        station.hears("T", 8, bytes(8))
        station.shows(CLOCK, Minute())


def test_what_quasar_puts_out_lights_again_at_once(station: Station) -> None:
    for output, size in (RING, 48), (BUTTON, 18):
        station.learns(3, output, [(20, b"\x07" * size)] * 2)
    station.hears("S", 0x0303)
    station.shows(RING, b"\x07" * 48)
    station.draws(BUTTON, bytes(18))
    station.draws(RING, bytes(48))
    station.shows(RING, b"\x07" * 48, 0.2)
    station.shows(BUTTON, b"\x07" * 18, 0.2)


@pytest.mark.parametrize("how", ["asked", "left", "nonsense"])
def test_it_leaves_the_station_as_it_was(program: Path, tmp_path: Path, how: str) -> None:
    station = Station(program, tmp_path, button=False)
    station.learns(3, BUTTON, [(20, bytes(18))])  # Not here.
    station.learns(3, RING, [(1000, b"\x07" * 48)])
    station.learns(3, CLOCK, [(1000, segments("88:88"))])
    station.learns(32, RING, [(1000, STILL)])
    station.hears("N", 1)
    station.hears("D", 1)
    station.hears("S", 0x030303)
    station.shows(RING, b"\x07" * 48)
    station.shows(CLOCK, segments("88:88", 90))
    if how == "asked":
        station.process.send_signal(signal.SIGTERM)
    elif how == "left":
        assert station.process.stdin is not None
        station.process.stdin.close()
    else:
        station.hears("Q")
    assert station.process.wait(timeout=2) == 0
    assert station.sees(RING) == bytes(48) and station.clock() == Minute()


@pytest.mark.parametrize("letter, data", [
    ("A", b""), ("A", bytes([0, 0, 0, 0, 20, 0]) + bytes(48)), ("A", bytes([3, 3, 0, 0])),
    ("A", bytes([3, 0, 0, 0, 20, 0]) + bytes(47)), ("A", bytes([3, 0, 0, 0, 0, 0]) + bytes(48)),
    ("T", bytes(7))])
def test_what_it_does_not_understand_ends_it(station: Station, letter: str, data: bytes) -> None:
    station.hears(letter, len(data), data)
    assert station.process.wait(timeout=2) == 0


def test_without_its_files_it_says_so(program: Path, tmp_path: Path) -> None:
    told = subprocess.run([program, tmp_path / "none", os.devnull, "48"], capture_output=True)
    assert told.stdout == b"failed files\n" and told.returncode == 1


CYAN = b"\xff\xff\x00"
# Made up: how bright each of the station's own patterns is, on all LEDs at once.
BRIGHT = {vl.LISTENS: 0x80, vl.THINKS: 0x40, vl.SPEAKS: 0x60, vl.RINGS: 0x08}


def cyan(level: int, leds: int) -> bytes:
    return bytes([level, level, 0]) * leds


def record(levels: bytes, ms: int, loop: bool = False) -> bytes:
    return bytes([loop]) + levels + ms.to_bytes(2, "big")


class Home:
    """The host's side of a Mini 3 or a Mini 3 Pro."""

    def __init__(self, model: str, program: Path, folder: Path, patch: Any) -> None:
        self.station, self.pro = Station(None, folder), model.endswith("pro")
        self.leds = 16 if self.pro else 6  # Of the ring, which a Mini 3 has in the other file.
        self.output = RING if self.pro else BUTTON
        clock, outputs = f"{folder}/x:clock", [(str(self.station.button), "oknix", 6)]
        patch.setattr(vl, "MODELS", {model: (
            clock, [(str(self.station.ring), "ring", 16)] * self.pro + outputs)})
        patch.setattr(vl, "PATTERNS", str(folder / "patterns"))
        patch.setattr(vl, "CACHE", str(folder / "cache"))
        patch.setattr(vl, "_ssh", lambda station: station)
        patch.setattr(vl.voice_player, "loaded", self.loaded)
        patch.setitem(sys.modules, "compression.zstd", SimpleNamespace(decompress=bytes))
        for name, leds in ("ring", 16), ("oknix", 6):
            (folder / "patterns" / name).mkdir(parents=True)
            for effect, level in BRIGHT.items():
                color = "000800 " if effect == vl.RINGS else f"{level // 4:02x}00{level:02x} "
                (folder / "patterns" / name / f"{effect}.led").write_text(
                    f"loop\n{color * leds}20\n")
            if self.pro:
                (folder / "patterns" / name / f"{vl.OUT}.led").write_text(
                    f"{'000020 ' * leds}100\n")
            for sign, level in zip(vl.SIGNS.values(), (0x90, 0xa0, 0xb0, 0xc0), strict=True):
                (folder / "patterns" / name / f"{sign}.led").write_text(
                    f"{f'{level:02x}00{level // 2:02x} ' * leds}200\n")
        (folder / "patterns/clock").mkdir()
        if not self.pro:
            for sign, text in ("pause", "11:77"), ("next", "11:11"), ("previous", "77:11"):
                (folder / f"patterns/clock/{vl.SIGNS[sign]}.binscled.zst").write_bytes(
                    record(segments(text), 200))
        for name, text in ((vl.LISTENS, "11:11"), (vl.THINKS, "22:22"), (vl.SPEAKS, "33:33"),
                           ("ringing", "44:44")):
            levels = bytes(32) if self.pro and name != "ringing" else segments(text)
            (folder / f"patterns/clock/{name}.binscled.zst").write_bytes(
                record(levels, 20, True) + record(bytes(32), 20))
        (folder / "cache").mkdir()
        (folder / "cache/https:,,x,weather,rain,x,rain_ring.led").write_text(
            f"{'001f4c ' * 16}20\n")
        self.program, self.opened, self.failed = program, 0, list[str]()
        self.device = SimpleNamespace(id="kitchen", model=model, preauthorize_all_actions=True,
                                      controls={"allowed_actions": "all"})
        controller = SimpleNamespace(
            writes=True, station=lambda station_id: self.device, runner=lambda station, command:
            subprocess.run(["sh", "-c", command], capture_output=True, text=True).stdout)
        self.kept = alarms.Alarms(
            folder / "alarms.json", lambda seconds: None, lambda: None, contextlib.nullcontext,
            str, lambda: False, lambda *event, **fields: None, threading.Event())
        self.night = False
        self.lights = vl.Lights(controller, "kitchen", b"program",  # type: ignore[arg-type]
                                self.kept, lambda error: self.failed.append(str(error)),
                                lambda: self.night)
        self.thread = threading.Thread(target=self.lights.run, daemon=True)
        self.thread.start()

    def loaded(self, station: Any, name: str, program: bytes, pin: str,
               *arguments: str) -> subprocess.Popen[bytes]:
        assert (name, program, pin) == ("lights", b"program", vl.LIGHTS_SHA256)
        self.opened += 1
        self.process = subprocess.Popen(
            [self.program, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self.process

    def wishes(self, *wishes: tuple[str, str]) -> None:
        for effect, item in wishes:
            self.lights.wish(effect, item, 20)

    def keeps(self, said: str) -> None:
        """What is said about timers and alarms, before she answers it."""
        assert self.kept.said(said)
        self.wishes((vl.SPEAKS, "ready"))

    def shows(self, ring: bytes, clock: bytes | Minute, within: float = 5.0) -> None:
        self.station.shows(self.output, ring, within)
        self.station.shows(CLOCK, clock, within)


@pytest.fixture(params=["station-mini3", "station-mini3-pro"])
def home(request: Any, program: Path, tmp_path: Path, monkeypatch: Any) -> Iterator[Home]:
    home = Home(request.param, program, tmp_path, monkeypatch)
    yield home
    home.wishes((vl.LISTENS, "stop"))
    home.thread.join(5)
    assert not home.thread.is_alive()
    home.shows(bytes(3 * home.leds), Minute())


def test_she_shows_what_alice_shows_there_in_cyan(home: Home) -> None:
    dark, minute = bytes(3 * home.leds), Minute()
    home.wishes((vl.LISTENS, "guess"), (vl.LISTENS, "on"))
    home.shows(cyan(0x80, home.leds), minute if home.pro else segments("11:11", 90))
    home.wishes((vl.LISTENS, "off"), (vl.THINKS, "on"))
    if home.pro:  # Its ring is dark for a moment.
        home.station.shows(BUTTON, cyan(0x40, 6))
        home.shows(cyan(0x40, 16), minute)
    else:
        home.shows(cyan(0x40, 6), bytes(32))  # And so is the display of the other one,
        home.station.shows(CLOCK, segments("22:22", 90), 1.3)  # for longer.
    assert list(home.lights.speaks(16000, [bytes(6400)], None)) == [bytes(6400)]
    home.wishes((vl.SPEAKS, "on"), (vl.THINKS, "off"))
    if home.pro:  # How bright her voice is, which says nothing here.
        home.station.shows(BUTTON, cyan(0x60, 6))
        home.shows(cyan(15, 16), minute)
    else:
        home.shows(cyan(0x60, 6), segments("33:33", 90))
    home.wishes((vl.SPEAKS, "off"))
    home.shows(dark, minute)
    home.wishes((vl.RINGS, "on"))
    home.shows(bytes([0, 8, 0]) * home.leds, segments("44:44", 90))  # That is not hers.
    home.wishes((vl.RINGS, "away"))
    home.shows(dark, minute)
    home.wishes((vl.LISTENS, "on"))
    home.shows(cyan(0x80, home.leds), minute if home.pro else segments("11:11", 90))
    home.wishes((vl.LISTENS, "off"))  # Nobody has said anything.
    if home.pro:
        home.station.shows(RING, cyan(0x20, 16))
    home.shows(dark, minute)
    home.wishes((vl.HERS, "on"))
    late = time.monotonic() + 1
    while home.station.sees(home.output) != cyan(0xdf, home.leds):  # Whatever Alice draws herself.
        assert time.monotonic() < late
        home.station.draws(home.output, b"\xdf\x0d\x30" * home.leds)
        time.sleep(0.02)
    home.wishes((vl.HERS, "off"))
    home.shows(dark, minute)
    assert (home.opened, home.failed) == (1, [])


def test_at_night_what_she_shows_is_dim_but_not_what_rings(home: Home, monkeypatch: Any) -> None:
    monkeypatch.setattr(vl, "ALIVE_S", 0.05)
    dark, minute = bytes(3 * home.leds), Minute()
    home.night = True
    home.wishes((vl.LISTENS, "on"))
    home.shows(cyan(0x80 // 8, home.leds), minute if home.pro else segments("11:11", 90))
    home.night = False  # That changes nothing before she is done.
    home.station.stays(home.output, cyan(0x80 // 8, home.leds).__eq__, 0.3)
    home.wishes((vl.LISTENS, "off"))
    home.shows(dark, minute)
    time.sleep(0.3)
    home.wishes((vl.THINKS, "on"))
    home.station.shows(BUTTON, cyan(0x40, 6))
    home.night = True
    home.wishes((vl.THINKS, "off"))
    home.shows(dark, minute)
    time.sleep(0.3)
    home.wishes((vl.THINKS, "on"))
    home.station.shows(BUTTON, cyan(0x40 // 8, 6))
    home.wishes((vl.THINKS, "off"), (vl.RINGS, "on"))
    home.shows(bytes([0, 8, 0]) * home.leds, segments("44:44", 90))
    home.wishes((vl.RINGS, "away"), (vl.DOOR, "on"))
    late = time.monotonic() + 2
    while max(home.station.sees(home.output)) < 150:
        assert time.monotonic() < late
    home.wishes((vl.DOOR, "off"))
    assert (home.opened, home.failed) == (1, [])


def test_the_homes_own_music_has_alices_signs_and_lights(home: Home) -> None:
    dark, minute = bytes(3 * home.leds), Minute()
    home.wishes((vl.SPEAKS, "ready"))  # Now its program runs.
    began = time.monotonic()
    home.lights.sign("pause")
    home.shows(cyan(0x90, home.leds), minute if home.pro else segments("11:77", 90))
    home.shows(dark, minute)
    assert time.monotonic() - began < 0.9  # After a sign the time is there at once.
    for order, level, text in (("next", 0xb0, "11:11"), ("next", 0xb0, "11:11"),
                               ("previous", 0xc0, "77:11"), ("resume", 0xa0, "")):
        home.lights.sign(order)  # Each takes the place of the last one, also of its like.
        home.shows(cyan(level, 16) if home.pro else dark,  # That has other songs only there:
                   segments(text, 90) if text and not home.pro else minute)
        if not home.pro:
            home.station.stays(home.output, dark.__eq__, 0.05)
        if order == "next":
            home.shows(dark, minute)
    home.shows(dark, minute)
    home.lights.sign("pressed")
    home.lights.sign("resume")  # and «продолжи» shows nothing at all there, unlike the button.
    home.shows(cyan(0xa0, home.leds), minute)
    home.shows(dark, minute)
    with home.station.plays(255, 0, 0, 0, 255):
        late = time.monotonic() + 1
        while home.pro:
            lit = [max(there) for there in zip(*[iter(home.station.sees(RING))] * 3, strict=True)]
            if sorted(lit)[-3] > 150:  # Three lights, with darkness between them.
                assert min(lit) < 12
                break
            assert time.monotonic() < late
        home.station.shows(CLOCK, bars((90, 90, 90), *[(0, 0, 0)] * 3))
    home.shows(dark, minute, 2)
    assert (home.opened, home.failed) == (1, [])


def test_somebody_at_the_door_has_a_light_of_their_own(home: Home) -> None:
    home.wishes((vl.DOOR, "on"), (vl.SPEAKS, "on"))  # The chime is played as her voice is.
    outputs = {(BUTTON, 6), (home.output, home.leds)}
    seen, late = set[tuple[int, int]](), time.monotonic() + 1.7
    while time.monotonic() < late:
        for output, leds in outputs:
            there = home.station.sees(output)
            for blue, green, red in zip(*[iter(there)] * 3, strict=True):  # Gold, nothing else.
                assert blue <= green <= red and (red < 40 or blue < red / 4 < green)
            half = 3 * leds // 2
            sides = sum(there[2:half:3]), sum(there[half:][2::3])
            if max(there) > 150 and max(sides) > 1.5 * min(sides):
                seen.add((output, sides.index(max(sides))))
    # It strikes on one side and on the other.
    assert seen == {(output, side) for output, _ in outputs for side in range(2)}
    assert home.station.clock() == Minute()
    home.wishes((vl.LISTENS, "on"))  # Her name goes before that,
    home.station.shows(home.output, cyan(0x80, home.leds))
    home.wishes((vl.LISTENS, "off"), (vl.DOOR, "off"))
    home.station.shows(BUTTON, cyan(0x60, 6))
    home.wishes((vl.SPEAKS, "off"))


def test_a_mode_and_a_dark_display_come_back_with_a_new_connection(
    home: Home, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(vl.voice_player, "RETRY_S", 0)
    still = STILL[:3 * home.leds]
    home.lights.shine(1000, [still])
    home.lights.blank(True)
    for opened in 1, 2:
        home.shows(still, bytes(32), 4)
        assert (home.opened, home.station.sees(BUTTON) == bytes(18)) == (opened, home.pro)
        if opened == 1:
            home.process.kill()
            home.process.wait()
            home.station.draws(home.output, bytes(3 * home.leds))
            home.station.quasar(segments(local(), 90))
    home.lights.shine()
    home.lights.blank(False)
    home.shows(bytes(3 * home.leds), Minute(), 3)
    for allowed in ["led.show"], ["display.show"]:  # Without both this station shows nothing:
        home.device.controls["allowed_actions"] = allowed
        for refused in lambda: home.lights.shine(1000, [still]), lambda: home.lights.blank(True):
            with pytest.raises(SafetyError):  # then nobody is told that it does.
                refused()
    home.device.controls["allowed_actions"] = "all"


def test_the_weather_is_on_the_display_and_on_a_big_ring(home: Home) -> None:
    list(home.lights.speaks(16000, [], ("-12°", "rain")))
    home.wishes((vl.SPEAKS, "on"))
    if home.pro:
        home.station.shows(BUTTON, cyan(0x60, 6))
    home.shows(b"\x4c\x1f\x00" * 16 if home.pro else cyan(0x60, 6), segments(" -12", 90, True), 2)
    home.wishes((vl.SPEAKS, "off"))
    if home.pro:  # There it ends with her voice.
        home.station.shows(CLOCK, Minute(), 0.2)
        return
    home.station.stays(CLOCK, segments(" -12", 90, True).__eq__, 0.3)  # It is shown to its end,
    home.wishes((vl.LISTENS, "on"))  # unless she listens on.
    home.station.shows(CLOCK, segments("11:11", 90))


def test_timers_and_alarms_stand_on_the_display(home: Home) -> None:
    assert home.lights.news() is None
    home.keeps("поставь таймер на 10 минут")
    assert home.lights.news() is None  # It counts down there anyway.
    late = time.monotonic() + 3
    while home.station.clock() not in {
            segments(f"09:{second}", 90) for second in range(50, 60)}:
        assert time.monotonic() < late
        time.sleep(0.01)
    home.keeps("поставь таймер на 2 часа")
    assert home.lights.news() == ("02:00", "")
    home.keeps("поставь первый таймер на паузу")
    home.station.shows(CLOCK, Minute(90, dot=True), 3)
    home.keeps("отмени все таймеры")
    home.station.shows(CLOCK, Minute(), 3)
    home.keeps("разбуди меня в 7 утра")
    assert home.lights.news() == ("07:00", "") and home.lights.news() is None
    home.station.shows(CLOCK, Minute(90, dot=True), 3)
    home.keeps("отмени будильник")


def test_a_broken_connection_is_replaced_at_once_and_a_missing_one_later(
    home: Home, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(vl.voice_player, "RETRY_S", 0)
    home.wishes((vl.THINKS, "on"))
    home.station.shows(home.output, cyan(0x40, home.leds))
    home.process.kill()
    home.process.wait()
    home.wishes((vl.LISTENS, "on"))
    home.station.shows(home.output, cyan(0x80, home.leds))
    assert (home.opened, len(home.failed)) == (2, 1)
    monkeypatch.setattr(vl.voice_player, "RETRY_S", 30)
    home.device.preauthorize_all_actions = False
    home.process.kill()
    home.process.wait()
    home.wishes((vl.LISTENS, "off"), (vl.LISTENS, "on"), (vl.LISTENS, "stop"))
    home.thread.join(5)
    assert (home.opened, len(home.failed)) == (2, 3)  # It broke, and may not begin again:
    assert "no standing authorization" in home.failed[-1]  # that is not tried over and over.
    home.station.draws(RING, bytes(48))  # What a killed one leaves behind.
    home.station.draws(BUTTON, bytes(18))
    home.station.quasar(segments(local(), 90))


def test_without_the_unpacker_the_display_keeps_the_time(home: Home, monkeypatch: Any) -> None:
    monkeypatch.setitem(sys.modules, "compression.zstd", None)
    home.wishes((vl.LISTENS, "on"))
    home.shows(cyan(0x80, home.leds), Minute())
    assert home.failed == []


def test_a_pattern_is_read_as_the_stations_own_player_does() -> None:
    text = "# x\nno_size_optimization\n7f00ff 000000 40\nloop\n102030 040404 20\n"
    assert vl.rendered(text, 2, True) == (
        1, [(40, cyan(255, 1) + bytes(3)), (20, cyan(0x30, 1) + cyan(4, 1))])
    assert vl.rendered(text, 2, False)[1][1] == (20, bytes([0x30, 0x20, 0x10, 4, 4, 4]))
    text = "gammacorrection\nsmooth 1\ngradient 0 ff0000 1 ff0000 100\nsmooth 0\n000000 000000 7\n"
    assert vl.rendered(text, 2, False) == (NEVER, [
        (50, bytes([0, 0, 37] * 2)), (50, bytes([0, 0, 255] * 2)), (7, bytes(6))])
    for wrong in "000000 20\n", "gradient 0 ff0000 1 00ff00 9\n", "unknown 1 2\n":
        with pytest.raises(ValueError):
            vl.rendered(wrong, 2, False)


def test_the_light_of_music_has_six_lamps_on_a_mini_1() -> None:
    _, frames = vl.wandering(6, 0.58)
    assert len(frames) == 1000 and {len(levels) for _, levels in frames} == {18}
    for (_, before), (_, levels) in zip(frames, frames[1:] + frames[:1], strict=True):
        assert max(abs(new - old) for new, old in zip(levels, before, strict=True)) < 60
        assert max(levels[2::3]) > 150 and all(
            max(lamp) == lamp[2] for lamp in zip(*[iter(levels)] * 3, strict=True))


def test_the_light_of_music_wanders_without_a_jump() -> None:
    again, frames = vl.wandering()
    assert (again, {ms for ms, _ in frames}, sum(ms for ms, _ in frames)) == (0, {40}, 40_000)
    colours = set()
    for (_, before), (_, levels) in zip(frames, frames[1:] + frames[:1], strict=True):
        assert max(abs(new - old) for new, old in zip(levels, before, strict=True)) < 60
        leds = list(zip(*[iter(levels)] * 3, strict=True))
        assert all(max(led) == led[2] for led in leds) and max(led[2] for led in leds) > 180
        assert min(map(max, leds)) < 12  # Darkness is between them.
        blue, green, red = max(leds, key=max)
        colours.add("orange" if green > red / 2 else "red" if green < red / 20 else "between")
    assert colours == {"orange", "red", "between"}


def shown(animation: vl.Animation, at: int) -> set[str] | None:
    """What is lit then, None if it is over."""
    for ms, levels in animation[1]:
        at -= ms
        if at < 0:
            return {node for node, level in zip(NODES, levels, strict=True) if level}
    return None


EYES, SMILING = "A0 B0 F0 G0 A3 B3 F3 G3", "A0 B0 F0 A3 B3 F3"


@pytest.mark.parametrize("what, pro, seen", [
    ("4°", False, {10: "", 100: "DEGREE", 2900: "DEGREE B3 C3 F3 G3", 3990: "DEGREE", 4020: None}),
    ("4°", True, {5900: "DEGREE B3 C3 F3 G3", 7500: ""}),  # Then it waits until she has finished.
    ("11:11", False, {1300: "B0 C0 B1 C1 DH DL B2 C2 B3 C3", 2900: "B3 C3", 3265: "DEGREE",
                      3605: "", 3950: "DEGREE", 4300: None}),
    ("11:11", True, {3950: "DEGREE", 4300: None}),  # That does not wait.
    ("=17°", True, {30: "B3 C3", 60: "A3 B3 C3", 300: "B2 C2 A3 B3 C3 DEGREE",
                    2950: "B2 C2 A3 B3 C3", 3100: "B3 C3", 3140: None}),
    ("=60", True, {300: "A2 C2 D2 E2 F2 G2 A3 B3 C3 D3 E3 F3",
                   2990: "A2 C2 D2 G2 A3 B3 C3 D3 E3 F3", 3140: None}),
    ("shy", True, {500: EYES, 1000: "A0 B0 A3 F3", 4000: EYES, 4500: "", 4800: None}),
    ("wink", False, {500: EYES, 1500: "A0 B0 F0 G0 G3", 2000: EYES, 3600: None}),
    ("happy", False, {500: EYES, 2000: "A0 B0 F0 A3 B3 F3", 4000: EYES, 4300: "", 4780: None}),
    ("glances", True, {500: EYES, 1100: "G0 G3", 1500: "A0 F0 A3 F3", 2000: "A0 B0 A3 B3",
                    5500: EYES, 6540: None}),
    # Her own have a mouth.
    ("smile", True, {500: EYES, 1500: f"{SMILING} E1 D1 D2 C2", 2400: "G0 G3 E1 D1 D2 C2",
                     4500: "", 4820: None}),
    ("laugh", False, {1230: f"{SMILING} E1 D1 D2 C2", 1100: f"{SMILING} E1 D1 D2 C2 G1 G2"}),
    ("sad", False, {1000: f"{EYES} E1 G1 G2 C2", 1800: f"{EYES} E1 G1 G2 C2 E0",
                    2200: f"{EYES} E1 G1 G2 C2 D0", 4820: None}),
    ("angry", True, {1000: "F0 G0 B3 G3 D1 D2", 4500: ""}),
    ("surprised", True, {1000: f"{SMILING} C0 D0 E0 C3 D3 E3 E1 D1 D2 C2 G1 G2", 4500: ""}),
    ("asleep", False, {500: EYES, 1200: "G0 G3", 5300: "G0 G3", 7350: "", 7420: None})])
def test_a_drawing_comes_and_goes_as_on_alice(
    what: str, pro: bool, seen: dict[int, str | None],
) -> None:
    drawing = vl.drawing(what, pro)
    assert {at: shown(drawing, at) for at in seen} == {
        at: None if nodes is None else set(nodes.split()) for at, nodes in seen.items()}


def test_a_voice_is_a_light_that_swells_with_each_syllable(home: Home) -> None:
    def tone(level: int, seconds: float) -> bytes:
        return array("h", [level, -level] * int(8000 * seconds)).tobytes()

    sent: list[tuple[bytes, int, bytes]] = []
    pieces = [tone(100, 0.1), tone(20000, 0.05), tone(100, 0.6), tone(5000, 0.5), b""]
    home.lights._send = lambda *order: sent.append(order)  # type: ignore[method-assign, assignment]
    assert list(home.lights.speaks(16000, pieces, None)) == pieces
    time.sleep(0.1)
    sent = [order for order in sent if order[0] == b"V"]
    levels = b"".join(order[2] for order in sent[1:])
    if not home.pro:
        assert levels == b""
        return
    assert len(levels) == 62 and sent[0] == (b"V",)
    assert set(levels[:5]) == {15} and max(levels) == 87
    assert levels.index(87) == 11 and set(levels[27:37]) == {15}  # A loud one is up in 0.14 s,
    assert levels[37:].index(87) == 11  # a soft one in 0.24 s.


@pytest.mark.parametrize("answer, picture", [
    ("Сейчас 4 градуса тепла, пасмурно.", ("4°", "cloudy")),
    ("Завтра от 2 до 5 градусов мороза, снег.", ("-2°", "")),
    ("Во вторник ночью 1 градус мороза, ясно.", ("-1°", "clear")),
    ("В пятницу от -3 до +4 градусов, небольшой дождь.", ("4°", "rain")),
    ("Сейчас 4 градуса, ясно. Сегодня от 1 до 5 градусов, дождь.", ("4°", "rain")),
    ("В Нью-Йорке сейчас 3 градуса мороза, пасмурно.", ("-3°", "cloudy")),
    ("В Москве завтра от 1 до 3 градусов мороза, пасмурно, снег.", ("-1°", "cloudy")),
    ("Да, завтра от 0 до 4 градусов: нужны тёплая куртка и шапка", ("4°", "")),
    ("Завтра на 5 градусов холоднее, чем сегодня: от 1 до 3 градусов мороза", ("-1°", "")),
    ("В субботу почти как сегодня: от 2 до 6 градусов", ("6°", "")),
    ("Сегодня возможен гололёд: от -2 до +3 градусов, осадки", ("3°", "")),
    ("Через неделю, 7 января, от -2 до +1 градуса, пасмурно", ("1°", "cloudy")),
    ("9 марта от 2 до 13 градусов тепла, ясно", ("13°", "clear")),
    ("В гостиной 26,5 градуса", None), ("Гостиная: 26 градусов", None),
    ("Сто градусов по фаренгейту это 38 градусов по Цельсию", None),
    ("Сегодня от 1 до 5 градусов, ясно. Завтра от 2 до 6 градусов, ясно. Послезавтра от 0 до 3"
     " градусов, ясно.", None),  # A whole week is only told.
    # In Alice's words:
    ("Сейчас в Белграде +1, сегодня от +1 до +16, дождь.", ("1°", "rain")),
    ("Завтра днём в Ростове-на-Дону от −5 до −1, ясно.", ("-1°", "clear")),
    ("Сегодня 27 декабря, воскресенье.", None), ("Сейчас в Белграде 4 часа 46 минут.", None),
    ("В спальне 22 градуса.", None), ("Да, сегодня дождь днём.", None)])
def test_the_weather_has_a_temperature_and_a_sky(answer: str, picture: Any) -> None:
    assert vl.weather(answer) == picture


@pytest.mark.parametrize("said, eyes", [
    ("ты супер", "shy"), ("какая ты у меня умница", "shy"), ("я тебя очень люблю", "shy"),
    ("молодец", "shy"), ("покажи глазки", "glances happy wink"),
    ("подмигни мне", "glances happy wink"), ("красивая", ""),
    ("люблю музыку", ""), ("покажи погоду", ""), ("молодец включи свет", ""),
    ("улыбнись", "smile"), ("покажи весёлую мордочку", "smile"), ("посмейся", "laugh"),
    ("сделай грустное лицо", "sad"), ("покажи как ты злишься", "angry"),
    ("покажи удивление", "surprised"), ("покажи мне сонную рожицу", "asleep"),
    ("покажи мордочку", "angry asleep glances happy laugh sad shy smile surprised wink"),
    ("какие эмоции ты умеешь показывать", "smile"), ("какие у тебя есть мордочки", "smile"),
    ("покажи радугу", ""), ("покажи сердце", ""), ("сделай грустную музыку", ""),
    ("весело", ""), ("покажи время", "")])
def test_praise_has_eyes_for_an_answer(said: str, eyes: str) -> None:
    smiles = [smile for _ in range(100) if (smile := vl.smile(said))]
    assert {picture[0] for _, picture in smiles} == set(eyes.split())


@pytest.mark.parametrize("answer, face", [
    ("Доброе утро! Сейчас 4 градуса тепла.", "wakes"), ("Спокойной ночи.", "asleep"),
    ("И вас с Новым годом! Пусть сбудется то, что вы загадали.", "smile"),
    ("Верно, это правда. Дальше?", "smile"), ("Не получилось включить джаз.", "sad"),
    ("Нет связи с интернетом.", "sad"), ("Ха-ха-ха!", "laugh"),
    ("Сейчас 4 градуса тепла, пасмурно.", "4°"), ("Верность нужна в дружбе.", None),
    ("Сейчас 12 часов 4 минуты.", None), ("С новыми силами.", None)])
def test_what_she_says_has_a_face(answer: str, face: str | None) -> None:
    assert (vl.face(answer) or (None,))[0] == face


def test_the_morning_has_the_stations_own_waking_eyes(home: Home, tmp_path: Path) -> None:
    (tmp_path / "patterns/clock/boot.binscled.zst").write_bytes(
        record(bytes(32), 3000) + record(segments("-  -"), 100))
    list(home.lights.speaks(16000, [], ("wakes", "")))
    home.wishes((vl.SPEAKS, "on"))
    home.station.shows(CLOCK, segments("-  -", 90))
    home.station.shows(CLOCK, segments("33:33", 90) if not home.pro else Minute())
    home.wishes((vl.SPEAKS, "off"))


def test_a_frame_that_did_not_get_through_leaves_no_light_on(station: Station) -> None:
    station.learns(3, RING, [(1000, b"\x07" * 48)])
    station.learns(3, BUTTON, [(1000, b"\x07" * 18)])
    station.learns(30, RING, [(1000, b"\xff" * 48)])
    for output, size in (RING, 48), (BUTTON, 18):
        station.hears("S", 3 << 8 * output)
        station.shows(output, b"\x07" * size)
        station.fails(output)
        station.hears("S", 0)
        for _ in range(4):  # The host says so every 2 s.
            time.sleep(0.6)
            station.hears("K")
        station.shows(output, bytes(size))
    with station.plays(0, 0, 0, 0, 255):
        station.shows(RING, b"\xff" * 48)
    while station.ring.read_bytes() == b"\xff" * 48:  # It falls.
        time.sleep(0.001)
    station.fails(RING)
    station.shows(RING, bytes(48), 3)  # It goes on falling.
    station.hears("S", 3)
    station.shows(RING, b"\x07" * 48)
    station.fails(RING)
    assert station.process.stdin is not None
    station.process.stdin.close()  # And at the end nobody comes back to it.
    assert station.process.wait(timeout=2) == 0 and station.sees(RING) == bytes(48)
