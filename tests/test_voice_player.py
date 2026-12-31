"""The satellite's player and its session; a synthetic card and station, never a real device."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
from array import array
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import voice_player
from alice_mcp.core import Controller, SafetyError

SOURCE = Path(voice_player.__file__).parent / "native/voice_player.c"
SCALE = voice_player.loudness.SCALE["station-mini3"]
SOCKET = f"alice-lights-player-{os.getpid()}"  # Several of these tests may run at once.
# A card with about 0.1 s of memory that begins to sound, in real time, only when this is full,
# as a Mini 1's does: what it was told and what it sounded. Once it may be late in the middle of a
# write, or never answer.
CARD = r'''
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/i2c-dev.h>
#include <sound/asound.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
enum { MEMORY = 5000 };
static FILE *notes, *sound;
static unsigned long written;
static double began;
static void note(const char *text) { fprintf(notes, "%s\n", text); fflush(notes); }
static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}
static unsigned long played(void) {
    return began > 0 ? (unsigned long)((now() - began) * 48000) : 0;
}
__attribute__((constructor)) static void start(void) {
    notes = fopen(getenv("CARD_NOTES"), "a");
    sound = fopen(getenv("CARD_SOUND"), "a");
}
int snd_config_update(void) { return 0; }
int snd_config_top(void **config) { *config = (void *)2; return 0; }
int snd_input_buffer_open(void **input, const char *text, long size) {
    (void)text; (void)size; *input = (void *)3; return 0;
}
int snd_config_load(void *config, void *input) { (void)config; (void)input; return 0; }
int snd_pcm_open(void **pcm, const char *name, int stream, int mode) {
    if (!access(getenv("CARD_BUSY"), F_OK)) return -EBUSY;
    note(name);
    written = 0; began = 0; *pcm = (void *)1;
    return stream == 0 && mode == 1 ? 0 : -EINVAL;
}
int snd_pcm_open_lconf(void **pcm, const char *name, int stream, int mode, void *config) {
    return config == (void *)2 ? snd_pcm_open(pcm, name, stream, mode) : -EINVAL;
}
int snd_pcm_set_params(void *pcm, int format, int access, unsigned channels, unsigned rate,
                       int resample, unsigned latency) {
    (void)pcm; (void)resample;
    return format == 2 && access == 3 && channels == 2 && rate == 48000 && latency == 100000
        ? 0 : -EINVAL;
}
long snd_pcm_avail_update(void *pcm) {
    (void)pcm;
    return played() > written ? -EPIPE : (long)(MEMORY - (written - played()));
}
long snd_pcm_writei(void *pcm, const void *data, unsigned long frames) {
    (void)pcm;
    if (!access(getenv("CARD_HANGS"), F_OK)) for (;;) pause();
    if (!unlink(getenv("CARD_LATE"))) { written = 0; began = 1e-9; return -EPIPE; }
    for (double until = now() + atof(getenv("CARD_SLOW")); now() < until;) {}
    fwrite(data, 4, frames, sound); fflush(sound);
    written += frames;
    if (began <= 0 && written >= MEMORY) began = now();
    return (long)frames;
}
int snd_pcm_prepare(void *pcm) { (void)pcm; note("late"); written = 0; began = 0; return 0; }
int snd_pcm_drop(void *pcm) { (void)pcm; return 0; }
int snd_pcm_close(void *pcm) { (void)pcm; note("closed"); return 0; }
/* Preloaded, it is a mixer, too: its volume is a file, which the test may change as Quasar does.
 * So is the ring of a Mini 1, which keeps all that is written to it. */
static int mixer = -1, ring = -1;
int open(const char *path, int flags, ...) {
    va_list rest;
    va_start(rest, flags);
    int mode = va_arg(rest, int);
    va_end(rest);
    if (!strcmp(path, "/dev/snd/controlC0"))
        return mixer = (int)syscall(SYS_openat, AT_FDCWD, getenv("CARD_VOLUME"), flags, mode);
    if (!strcmp(path, "/dev/i2c-0"))
        return ring = (int)syscall(SYS_openat, AT_FDCWD, getenv("CARD_RING"), flags | O_APPEND);
    if (!strcmp(path, "/proc/asound/card0/pcm0p/sub0/status")) path = getenv("CARD_STATUS");
    return (int)syscall(SYS_openat, AT_FDCWD, path, flags, mode);
}
int ioctl(int file, unsigned long order, ...) {
    va_list rest;
    va_start(rest, order);
    void *data = va_arg(rest, void *);
    va_end(rest);
    if (file >= 0 && file == ring) return order == I2C_SLAVE && (long)data == 0x3c ? 0 : -1;
    if (file < 0 || file != mixer) return (int)syscall(SYS_ioctl, file, order, data);
    char text[16] = "", told[32];
    struct snd_ctl_elem_info *about = data;
    long *value = ((struct snd_ctl_elem_value *)data)->value.integer.value;
    if (order == SNDRV_CTL_IOCTL_ELEM_INFO) {
        if (strcmp((char *)about->id.name, "Master")) return errno = ENOENT, -1;
        about->type = SNDRV_CTL_ELEM_TYPE_INTEGER;
        about->count = 2;
    } else if (order == SNDRV_CTL_IOCTL_ELEM_READ) {
        if (pread(file, text, 15, 0) < 1) return -1;
        value[0] = value[1] = atol(text);
    } else {
        if (order != SNDRV_CTL_IOCTL_ELEM_WRITE || value[0] != value[1]) return -1;
        snprintf(told, sizeof told, "volume=%ld", value[0]);
        note(told);
        snprintf(text, sizeof text, "%-4ld", value[0]);
        if (pwrite(file, text, 4, 0) != 4) return -1;
    }
    return 0;
}
'''


def tone(seconds: float, rate: int = 22050, level: int = 8000) -> bytes:
    return array("h", (round(level * math.sin(2 * math.pi * 440 * i / rate))
                       for i in range(round(seconds * rate)))).tobytes()


class Card:
    def __init__(self, folder: Path) -> None:
        self.folder, self.player = folder, folder / "voice-player"
        self.library, self.log = folder / "libasound.so", folder / "maind.log"
        self.log.write_text("spotted стоп, long ago\n")
        self.environment = {**os.environ, "CARD_BUSY": str(folder / "busy"),
                            "CARD_HANGS": str(folder / "hangs"),
                            "CARD_LATE": str(folder / "late"), "CARD_SLOW": "0",
                            "CARD_NOTES": str(folder / "notes"),
                            "CARD_SOUND": str(folder / "sound"),
                            "CARD_RING": str(folder / "ring"),
                            "CARD_STATUS": str(folder / "status"),
                            "CARD_VOLUME": str(folder / "volume")}

    def notes(self) -> list[str]:
        return (self.folder / "notes").read_text().split()

    def sound(self) -> array[int]:
        """The left channel; the right one is the same."""
        stereo = array("h", (self.folder / "sound").read_bytes())
        assert stereo[::2] == stereo[1::2]
        return stereo[::2]


@pytest.fixture(scope="module")
def built(tmp_path_factory: Any) -> Path:
    compiler, folder = shutil.which("cc"), tmp_path_factory.mktemp("built")
    if not compiler:
        pytest.skip("The synthetic card requires an existing C compiler")
    (folder / "card.c").write_text(CARD)
    for name, *arguments in (("voice-player", SOURCE, "-Wconversion", "-ldl", "-lm",
                              f'-DLIGHTS="\\0{SOCKET}"'),
                             ("libasound.so", folder / "card.c", "-shared", "-fPIC")):
        subprocess.run([compiler, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", *arguments,
                        "-o", folder / name], check=True, timeout=60)
    return folder


@pytest.fixture
def card(built: Path, tmp_path: Path) -> Card:
    for name in ("voice-player", "libasound.so"):
        shutil.copy(built / name, tmp_path / name)
    return Card(tmp_path)


class Player:
    """The program itself, without a host."""

    def __init__(self, card: Card, *own: str, first: str = "ready") -> None:
        self.process = subprocess.Popen(
            [card.player, card.log, card.library, *own], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, env=card.environment)
        assert self.says() == first

    def says(self) -> str:
        assert self.process.stdout is not None
        return self.process.stdout.readline().decode().strip()

    def hears(self, letter: str, number: int = 0, data: bytes = b"") -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(struct.pack("<cI", letter.encode(), number) + data)
        self.process.stdin.flush()

    def sound(self, pcm: bytes) -> None:
        for at in range(0, len(pcm), 2048):
            self.hears("A", len(pcm[at:at + 2048]), pcm[at:at + 2048])

    def floods(self) -> None:
        """More than may wait there: the host's clock is ahead, or the link was away."""
        with contextlib.suppress(BrokenPipeError):
            self.sound(tone(14, 48000))
        while (said := self.says()) != "failed input 0":
            assert said in {"playing", "loud 27"}
        assert self.process.wait(timeout=5) == 2

    def passes_on(self, text: str) -> None:
        """Exactly this from the station's log comes next, in one piece or more."""
        got = b""
        assert self.process.stdout is not None
        while len(got) < len(text.encode()):
            word, size = self.says().split()
            assert word == "log"
            got += self.process.stdout.read(int(size))
        assert got.decode() == text


@pytest.fixture
def mixer(card: Card) -> Iterator[tuple[Path, Player]]:
    """A station at volume 32 of its own."""
    volume = card.folder / "volume"
    volume.write_text("32  ")
    card.environment["LD_PRELOAD"] = str(card.library)
    player = Player(card, first="level 32")
    assert player.says() == "ready"
    yield volume, player
    player.process.kill()
    player.process.wait()


def test_an_answer_has_a_volume_of_its_own_and_leaves_the_stations_as_it_was(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    player.hears("B", 22050)
    player.hears("V", 32 << 16 | 27)
    assert card.notes() == []  # Not before she speaks.
    player.sound(tone(0.3))
    player.hears("E")
    assert [player.says() for _ in range(3)] == ["loud 27", "playing", "done"]
    assert card.notes() == ["default", "volume=27", "closed", "volume=32"]
    player.hears("K")  # What it does itself is no news.
    volume.write_text("20  ")
    player.hears("K")
    assert player.says() == "level 20"


def test_a_volume_that_somebody_else_changes_is_left_to_them(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    volume.write_text("20  ")
    for order, says in ((32 << 16 | 27, "level 20"),  # The host did not know that yet.
                        (20 << 16 | 14, "loud 14")):
        player.hears("B", 22050)
        player.hears("V", order)
        player.sound(tone(0.5))
        player.hears("E")
        assert [player.says(), player.says()] == [says, "playing"]
        if says == "loud 14":
            volume.write_text("25  ")
        assert player.says() == "done"
    assert card.notes() == ["default", "closed", "default", "volume=14", "closed"]
    assert volume.read_text() == "25  "
    player.hears("K")
    assert player.says() == "level 25"


def test_only_a_ring_changes_the_volume_of_what_already_sounds(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    for status, instead, loud in (("state: RUNNING\n", 32, False),
                                  ("state: RUNNING\n", 0xffff, True), ("closed\n", 32, True)):
        (card.folder / "status").write_text(status)
        player.hears("B", 22050)
        player.hears("V", instead << 16 | 11)
        player.sound(tone(0.5))
        assert not loud or player.says() == "loud 11"
        assert player.says() == "playing" and volume.read_text() == ("11  " if loud else "32  ")
        if status == "closed\n":
            player.process.terminate()  # However it ends.
        else:
            player.hears("F")
        assert player.says() == "cut" and volume.read_text() == "32  "


def test_a_step_counts_from_what_is_heard_and_not_from_the_stations_own_volume(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    player.hears("B", 22050)
    player.hears("V", 32 << 16 | 27)
    player.sound(tone(2))
    player.hears("E")
    assert [player.says(), player.says()] == ["loud 27", "playing"]
    volume.write_text("31  ")  # Quasar has heard «тише», and was at ten.
    player.hears("V", 24)
    time.sleep(0.1)
    assert volume.read_text() == "24  "
    volume.write_text("31  ")  # Or it is later than the host.
    time.sleep(0.1)
    assert volume.read_text() == "24  "
    assert player.says() == "done" and volume.read_text() == "24  "
    player.hears("K")
    assert player.says() == "level 24"


def test_on_a_mini_1_she_and_the_others_have_a_volume_each(card: Card) -> None:
    volume = card.folder / "volume"
    volume.write_text("24  ")
    card.environment["LD_PRELOAD"] = str(card.library)
    player = Player(card, "own", first="level 24")
    assert player.says() == "ready"
    for turn, order, level, says in ((0, 0, 24, []), (1, 0, 24, []), (1, 13, 13, ["loud 13"])):
        (card.folder / "sound").write_bytes(b"")
        player.hears("D", turn)
        player.hears("B", 22050)
        if order:
            player.hears("V", 24 << 16 | order)
        player.sound(tone(0.3))
        player.hears("E")
        assert [player.says() for _ in range(2 + len(says))] == [*says, "playing", "done"]
        # She is as loud as softvol would make her, whatever the others are meanwhile.
        assert max(card.sound()) == pytest.approx(8000 * 10 ** ((level - 32) * 1.875 / 20), rel=.02)
        assert volume.read_text() == ("12  " if turn else "24  ")
    player.hears("D", 0)
    player.hears("K")
    time.sleep(0.1)
    assert volume.read_text() == "24  "
    player.hears("D", 1)
    time.sleep(0.1)
    volume.write_text("20  ")  # Somebody has set it: that is the volume now.
    player.hears("D", 0)
    player.hears("K")
    assert player.says() == "level 20" and volume.read_text() == "20  "
    player.hears("D", 1)
    assert player.process.stdin is not None
    player.process.stdin.close()  # The host is lost.
    assert player.process.wait(timeout=2) == 0 and volume.read_text() == "20  "


@pytest.mark.parametrize("own, low", [((), 20), (("own",), 9)])
def test_nobody_else_is_heard_for_a_while_and_the_stations_log_is_told_meanwhile(
    card: Card, own: tuple[str, ...], low: int,
) -> None:
    volume = card.folder / "volume"
    volume.write_text("24  ")
    card.environment["LD_PRELOAD"] = str(card.library)
    player = Player(card, *own, first="level 24")
    assert player.says() == "ready"
    player.hears("D", 1)
    player.hears("S", 20)
    assert player.says() == "silent" and volume.read_text() == "0   "
    with card.log.open("a") as log:
        for text in ("SPEAKING, 'Два\nсло", "ва'\n", "x" * 20000):
            log.write(text)
            log.flush()
            player.passes_on(text)
        log.write("the end of this one\n")
        card.log.rename(card.folder / "maind.log.1")
        card.log.write_text("another\n")
    player.passes_on("the end of this one\nanother\n")
    volume.write_text("20  ")  # Quasar has its own idea of it.
    time.sleep(0.1)
    assert volume.read_text() == "0   "
    player.hears("K")
    assert player.says() == "level 20"
    if own:  # She has a volume of her own there.
        player.hears("B", 22050)
        player.sound(tone(0.3))
        player.hears("E")
        assert [player.says(), player.says()] == ["playing", "done"]
        assert max(card.sound()) == pytest.approx(8000 * 10 ** (-12 * 1.875 / 20), rel=.02)
    player.hears("S", 0)
    time.sleep(0.1)
    assert volume.read_text() == f"{low:<4}"
    with card.log.open("a") as log:
        log.write("nobody asks for this\n")
    for ends in (lambda: player.hears("S", 0), lambda: time.sleep(1.1),
                 player.process.terminate):  # However it ends.
        player.hears("S", 1)
        assert player.says() == "silent" and volume.read_text() == "0   "
        ends()
        time.sleep(0.1)
        assert volume.read_text() == (f"{low:<4}" if player.process.poll() is None else "20  ")
    assert player.process.wait(timeout=2) == 0


@pytest.fixture
def player(card: Card) -> Iterator[Player]:
    player = Player(card)
    yield player
    player.process.kill()
    player.process.wait()


def test_an_utterance_sounds_while_the_rest_of_it_is_still_being_made(
    card: Card, player: Player,
) -> None:
    assert card.notes() == []  # The card is free as long as she says nothing.
    pcm = tone(1)
    player.hears("B", 22050)
    player.sound(pcm[:8000])  # 0.18 s are not enough to begin with.
    time.sleep(0.1)
    assert card.notes() == []
    player.sound(pcm[8000:12000])
    began = time.monotonic()
    assert player.says() == "playing" and time.monotonic() - began < 0.1
    player.sound(pcm[12000:])
    player.hears("E")
    assert player.says() == "done" and 0.7 < time.monotonic() - began < 1.3
    assert card.notes() == ["default", "closed"]


@pytest.mark.parametrize("rate", [16000, 22050, 24000, 48000])
def test_every_rate_goes_out_as_the_same_sound_at_the_rate_of_the_card(
    card: Card, player: Player, rate: int,
) -> None:
    player.hears("B", rate)
    player.sound(tone(0.3, rate))
    player.hears("E")
    assert [player.says(), player.says()] == ["playing", "done"]
    heard, wanted = card.sound(), array("h", tone(0.3, 48000))
    # Except for the first and last moments, which the filter rounds off.
    assert max(abs(a - b) for a, b in zip(heard[200:], wanted[200:-200], strict=False)) < 60
    assert not any(heard[len(wanted) + 200:]) and len(heard) > len(wanted) + 4000


def test_silence_comes_at_once_and_takes_the_rest_of_the_utterance_with_it(
    card: Card, player: Player,
) -> None:
    player.hears("B", 22050)
    player.sound(tone(5))
    assert player.says() == "playing"
    began = time.monotonic()
    player.hears("F")
    assert player.says() == "cut" and time.monotonic() - began < 0.05
    player.sound(tone(1))  # The host had this on its way already.
    player.hears("E")
    player.hears("B", 16000)
    player.sound(tone(0.3, 16000))
    player.hears("E")
    assert [player.says(), player.says()] == ["playing", "done"]
    assert card.notes() == ["default", "closed"] * 2
    assert len(card.sound()) < 48000


def test_after_a_gap_it_waits_for_a_second_of_speech_or_for_its_end(
    card: Card, player: Player,
) -> None:
    player.hears("B", 22050)
    player.sound(tone(0.3))
    assert player.says() == "playing"
    time.sleep(0.5)
    player.sound(tone(0.5))
    time.sleep(0.1)
    assert card.notes() == ["default", "late"] and len(card.sound()) < 15000
    player.hears("E")
    assert player.says() == "done"
    assert 0.79 * 48000 < len(card.sound()) < 0.93 * 48000


def test_a_busy_card_costs_only_this_utterance(card: Card, player: Player) -> None:
    (card.folder / "busy").touch()
    player.hears("B", 22050)
    player.sound(tone(0.3))
    assert player.says() == "failed card -16"
    (card.folder / "busy").unlink()
    player.hears("E")
    player.hears("B", 22050)
    player.hears("E")
    assert player.says() == "done" and not (card.folder / "notes").read_text()
    player.hears("B", 22050)
    player.sound(tone(0.1))
    player.hears("E")
    assert [player.says(), player.says()] == ["playing", "done"]


def test_quasars_own_quick_words_are_told_and_a_stop_ends_the_sound(
    card: Card, player: Player,
) -> None:
    player.hears("B", 22050)
    player.sound(tone(5))
    assert player.says() == "playing"
    with card.log.open("a") as log:
        for text in ("x" * 9000 + "\n", "spotted 'громче'\nspotted ", "'тише'\n", "громче\n",
                     "spotted 'хватит'\nspotted 'громче'\n"):
            log.write(text)
            log.flush()
            time.sleep(0.03)
    assert [player.says() for _ in range(4)] == ["louder", "quieter", "hushed", "cut"]


def test_the_stations_button_ends_the_sound_unless_the_host_sees_that_itself(
    card: Card, player: Player,
) -> None:
    pressed = "x y Button click: activate\n"
    for music in 0, 1:
        player.hears("W", music)
        player.hears("B", 48000)
        player.sound(tone(3, 48000))
        assert player.says() == "playing"
        with card.log.open("a") as log:
            log.write(pressed)
        if music:
            player.passes_on(pressed)
            player.hears("F")
        else:
            assert player.says() == "pressed"
        assert player.says() == "cut"


def test_its_log_may_begin_anew_while_she_speaks(card: Card, player: Player) -> None:
    player.hears("B", 22050)
    player.sound(tone(5))
    assert player.says() == "playing"
    card.log.rename(card.folder / "maind.log.1")
    card.log.write_text("something else\nspotted 'стоп'\n")
    assert [player.says(), player.says()] == ["hushed", "cut"]


def test_music_gets_softer_behind_a_voice_and_the_log_is_told_with_it_and_without(
    card: Card, player: Player,
) -> None:
    def write(text: str) -> None:
        with card.log.open("a") as log:
            log.write(text)

    write("nobody asks for this\n")
    player.hears("W", 1)
    player.hears("B", 48000)
    player.sound(tone(3, 48000))
    assert player.says() == "playing"
    time.sleep(0.5)
    player.hears("G", 20)
    write("Button click: activate\n")
    player.passes_on("Button click: activate\n")
    time.sleep(0.5)
    loud = len(card.sound())
    player.hears("G", 0)
    time.sleep(0.5)
    player.hears("F")
    assert player.says() == "cut"
    heard = card.sound()
    assert max(heard[:20000]) == pytest.approx(8000, rel=.02)
    assert max(heard[loud - 4000:loud]) == pytest.approx(800, rel=.1)  # 20 dB less by then.
    assert max(heard[-4000:]) == pytest.approx(8000, rel=.02)
    assert max(abs(a - b) for a, b in zip(heard, heard[1:], strict=False)) < 600  # No click.
    write("onAliceStateChanged: IDLE\n")  # And while it pauses.
    player.passes_on("onAliceStateChanged: IDLE\n")
    player.hears("W", 0)
    for text in "", "nor for this\n":  # Once it has obeyed.
        write(text)
        player.hears("B", 48000)
        player.hears("E")
        assert player.says() == "done"


def test_the_lights_are_told_how_loud_the_music_is_that_is_heard(player: Player) -> None:
    def note(hertz: float, level: int, seconds: float = 0.4) -> bytes:
        return array("h", (round(level * math.sin(2 * math.pi * hertz * i / 48000))
                           for i in range(round(seconds * 48000)))).tobytes()

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lights:
        lights.bind(f"\0{SOCKET}".encode().ljust(108, b"\0"))
        lights.settimeout(2)
        player.hears("B", 48000)  # Her voice has a light of its own.
        player.sound(note(60, 12000))
        player.hears("E")
        assert [player.says(), player.says()] == ["playing", "done"]
        player.hears("L", 1)
        player.hears("B", 48000)
        began = time.monotonic()
        player.sound(b"".join(note(hertz, 5000) for hertz in (60, 300, 1200, 9000))
                     + bytes(38400))
        player.hears("E")
        told = [(lights.recv(9), time.monotonic() - began) for _ in range(44)]
        assert [player.says(), player.says()] == ["playing", "done"]
    assert {len(levels) for levels, _ in told} == {5}
    assert 1.5 < told[-1][1] - told[0][1] < 2.1  # As it sounds and not as it comes.
    # In the middle of each note its own band is the loudest, and all are equally loud.
    for at, band in (5, 0), (15, 1), (25, 2), (35, 3):
        levels = told[at][0]
        assert levels[band] == max(levels[:4]) > 40, (at, list(levels))
        assert levels[4] == pytest.approx(48, abs=8), (at, list(levels))
    assert told[-1][0] == bytes(5)


def shown(card: Card) -> list[bytes]:
    """What the ring of a Mini 1 got, frame by frame, each of them made visible at once."""
    got = (card.folder / "ring").read_bytes()
    frames = [got[at:at + 21] for at in range(0, len(got), 21)]
    assert all(frame[:1] == b"\1" and frame[19:] == b"\x25\xaa" for frame in frames)
    return [frame[1:19] for frame in frames]


@pytest.fixture
def mini(card: Card) -> Iterator[Player]:
    """A Mini 1 whose music has a blue frame and a red one by turns."""
    (card.folder / "volume").write_text("20  ")
    (card.folder / "ring").touch()
    card.environment["LD_PRELOAD"] = str(card.library)
    player = Player(card, "own", first="level 20")
    assert player.says() == "ready"
    colours = bytes([255, 0, 0] * 6 + [0, 0, 255] * 6)
    player.hears("C", len(colours), colours)
    player.hears("L", 1)
    yield player
    player.process.kill()
    player.process.wait()


def test_a_mini_1_has_no_such_program_and_its_ring_moves_with_the_music(
    card: Card, mini: Player,
) -> None:
    mini.hears("B", 48000)
    mini.sound(tone(0.6, 48000, 16000) + bytes(96000) + tone(0.4, 48000, 16000))
    mini.hears("E")
    assert [mini.says(), mini.says()] == ["playing", "done"]
    frames = shown(card)
    assert {(any(frame[1::3]), frame[::3] == frame[:1] * 6) for frame in frames} == {(False, True)}
    assert all(not (frame[0] and frame[2]) for frame in frames)
    light = [max(frame) for frame in frames]
    assert light[:4] == [32, 64, 96, 128] and max(light) > 130  # It rises in steps,
    fall = light[light.index(max(light)):]
    assert all(a - b <= 16 for a, b in zip(fall, fall[1:], strict=False) if a > b and b)
    assert 0 in fall[:-5] and light[-1] == 0  # goes out in the pause and at the end.
    last = [frame[:3] for frame in frames[:4]]
    assert [bool(colour[0]) for colour in last] in ([True, False] * 2, [False, True] * 2)


def test_that_ring_makes_way_for_a_voice_and_for_a_new_volume(card: Card, mini: Player) -> None:
    def news(seconds: float = 0.4) -> list[bytes]:
        before = len(shown(card))
        time.sleep(seconds)
        return shown(card)[before:]

    mini.hears("B", 48000)
    mini.sound(tone(6, 48000))
    assert mini.says() == "playing" and len(news()) > 5
    mini.hears("L", 0)  # Somebody speaks: her light belongs there now.
    time.sleep(0.1)
    assert shown(card)[-1] == bytes(18) and not news()
    mini.hears("L", 1)
    assert len(news()) > 5
    (card.folder / "volume").write_text("22  ")  # Quasar shows that, and nothing puts it out.
    time.sleep(0.1)
    assert shown(card)[-1] != bytes(18) and not news(1.5)
    time.sleep(0.6)
    assert len(news()) > 5


def test_a_palm_that_turns_a_mini_1_down_ends_a_ring_and_no_answer(
    card: Card, mini: Player,
) -> None:
    volume = card.folder / "volume"
    for instead, ends in (20, False), (0xffff, True), (None, False):
        volume.write_text("20  ")
        mini.hears("B", 48000)
        if instead is not None:
            mini.hears("V", instead << 16 | 27)
        mini.sound(tone(1, 48000))
        while (said := mini.says()) != "playing":
            assert said in {"loud 27", "level 9", "level 20"}
        volume.write_text("18  ")  # One step less is no palm.
        time.sleep(0.1)
        volume.write_text("9   ")
        if ends:
            assert mini.says() == "hushed"
        else:
            mini.hears("F")
        while (said := mini.says()) != "cut":
            assert said == "level 9"


def test_that_ring_never_stays_lit(card: Card, mini: Player) -> None:
    volume = card.folder / "volume"
    for turn, happens in enumerate(("next", "next", "stands still", "turned down", "new volume")):
        before = len(shown(card))
        mini.hears("B", 48000)
        mini.sound(tone(1.2 if happens == "stands still" else 6, 48000, 16000))
        while mini.says() != "playing":  # Else a level.
            pass
        time.sleep(0.5)
        assert max(shown(card)[before]) == 32, turn  # Each time it rises from the dark.
        if happens == "stands still":  # The network or the station does.
            time.sleep(1.5)
        elif happens == "turned down":  # By the other player, just before that is told here.
            volume.write_text("9   ")
            time.sleep(0.05)
            mini.hears("L", 0)
            time.sleep(0.2)
            assert not any(shown(card)[-1])
            time.sleep(1.9)  # So long the ring is Quasar's.
            mini.hears("L", 1)
        elif happens == "new volume":
            volume.write_text("18  ")
            time.sleep(0.1)
        assert happens != "stands still" or not any(shown(card)[-1])
        mini.hears("F")
        while mini.says() != "cut":
            pass
        time.sleep(0.05)
        assert not any(shown(card)[-1]), happens


STILL = bytes([32, 64, 192] * 6)


def news(card: Card, seconds: float) -> list[bytes]:
    """What that ring gets from now on."""
    before = len(shown(card))
    time.sleep(seconds)
    return shown(card)[before:]


def rises(frames: list[bytes], top: bytes = STILL) -> bool:
    """It comes out of the dark, and nothing on the way is a jump."""
    red = [frame[2] for frame in frames]
    return red[0] < 20 and red == sorted(red) and len(set(red)) > 6 and frames[-1] == top


def test_a_mode_is_on_that_ring_while_no_music_is(card: Card, mini: Player) -> None:
    mini.hears("M", 1000 << 16 | 18, STILL)
    assert rises(news(card, 1.7))
    mini.hears("B", 48000)
    assert set(news(card, 0.3)) == {STILL}  # Not before it is heard.
    before = len(shown(card))
    mini.sound(tone(0.6, 48000, 16000))
    mini.hears("E")
    assert [mini.says(), mini.says()] == ["playing", "done"]
    time.sleep(1.7)
    frames = [frame for frame in shown(card)[before:] if frame != STILL]
    music = [frame for frame in frames if not frame[1]]
    assert max(map(max, music)) > 100 and max(music[0]) == 32
    assert rises([*frames[frames.index(bytes(18)):], STILL])
    mini.hears("L", 0)  # Somebody speaks.
    time.sleep(0.1)
    assert shown(card)[-1] == bytes(18) and not news(card, 0.3)
    mini.hears("L", 1)
    assert rises(news(card, 1.7))
    (card.folder / "volume").write_text("22  ")
    time.sleep(0.1)
    assert not news(card, 1.5)
    assert rises(news(card, 2.3))
    mini.hears("M")
    fall = news(card, 1.7)
    assert rises([*reversed(fall), STILL]) and fall[-1] == bytes(18)
    assert not news(card, 0.3)


def test_each_frame_of_a_mode_goes_over_into_the_next(card: Card, mini: Player) -> None:
    frames = bytes([0, 0, 16] * 6 + [0, 0, 208] * 6)
    mini.hears("M", 400 << 16 | len(frames), frames)
    time.sleep(1.4)
    seen = {frame[2] for frame in news(card, 1.6)}
    assert min(seen) < 0x30 and max(seen) > 0xb0 and len(seen) > 8


def test_a_mode_is_not_drawn_before_all_of_it_has_come(card: Card, mini: Player) -> None:
    frames = bytes([192, 64, 32] * 6) * 40 + STILL * 40  # The network brings it in two pieces.
    mini.hears("M", 60_000 << 16 | len(frames), frames[:1000])
    assert not news(card, 0.3)
    assert mini.process.stdin is not None
    mini.process.stdin.write(frames[1000:])
    mini.process.stdin.flush()
    assert news(card, 0.3)


@pytest.mark.parametrize("how", ["asked", "left", "nonsense", "cut"])
def test_a_mode_never_outlives_that_program(card: Card, mini: Player, how: str) -> None:
    mini.hears("M", 1000 << 16 | 18, STILL)
    time.sleep(1.5)
    if how == "cut":  # Before that has sounded: it goes on as if nothing had been.
        mini.hears("B", 48000)
        mini.hears("F")
        assert mini.says() == "cut" and set(news(card, 0.3)) == {STILL}
    if how == "asked":
        mini.process.terminate()
    elif how == "nonsense":
        mini.hears("M", 1000 << 16 | 17)
    else:
        assert mini.process.stdin is not None
        mini.process.stdin.close()
    mini.process.wait(timeout=2)
    assert shown(card)[-1] == bytes(18)


def test_more_sound_than_may_wait_leaves_the_station_as_it_was(card: Card, mini: Player) -> None:
    mini.hears("D", 1)
    mini.hears("B", 48000)
    mini.sound(tone(1, 48000, 16000))
    assert mini.says() == "playing"
    time.sleep(0.3)
    mini.floods()
    assert not any(shown(card)[-1]) and card.notes()[-1] == "volume=20"
    assert card.notes()[-2] == "closed"


def test_the_others_get_softer_on_a_mini_1_without_a_click(card: Card, mini: Player) -> None:
    def steps() -> int:
        heard = card.sound()
        return max(abs(a - b) for a, b in zip(heard, heard[1:], strict=False))

    volume = card.folder / "volume"
    volume.write_text("32  ")
    mini.hears("B", 48000)
    mini.sound(tone(3, 48000, 16000))
    assert [mini.says(), mini.says()] == ["level 32", "playing"]
    time.sleep(0.5)
    calm = steps()
    for value in "21  ", "32  ", "21  ", "32  ":  # The other player does that.
        volume.write_text(value)
        time.sleep(0.31)
    assert steps() < 1.5 * calm


def test_a_level_that_somebody_sets_while_the_others_are_soft_stays(
    card: Card, mini: Player,
) -> None:
    volume = card.folder / "volume"
    levels = voice_player.loudness.SCALE[voice_player.loudness.MINI1][::2]
    for level in levels:
        for wanted in levels:
            volume.write_text(f"{level:<4}")
            mini.hears("D", 1)
            time.sleep(0.03)
            softer = int(volume.read_text())
            assert softer == level or softer not in levels, (level, softer)
            volume.write_text(f"{wanted:<4}")
            mini.hears("D", 0)
            time.sleep(0.03)
            assert int(volume.read_text()) == wanted, (level, wanted)


@pytest.fixture
def beside(voice: voice_player.Voice, card: Card, monkeypatch: Any) -> Iterator[
        voice_player.Background]:
    """The player of a Mini 1's music."""
    (card.folder / "volume").write_text("20  ")
    (card.folder / "ring").touch()
    monkeypatch.setenv("LD_PRELOAD", str(card.library))
    monkeypatch.setattr(voice_player, "OWN", {"station-mini3": (str(card.library), "own")})
    music = voice_player.Background(
        voice.controller, "desk", voice.player, lambda: bytes([0, 9, 255] * 6))
    yield music
    music.close()


def test_a_mode_waits_for_no_music_and_comes_back_with_a_new_player(
    beside: voice_player.Background, card: Card,
) -> None:
    for turn in range(2):
        if turn:
            assert beside.process is not None
            beside.process.kill()
            beside.process.wait()
            beside.keep()  # As music.py does now and then.
        else:
            beside.shine(1000, [STILL, STILL])
        assert news(card, 1.7)[-1] == STILL
    beside.soften(0, True)
    time.sleep(0.1)
    assert shown(card)[-1] == bytes(18)
    beside.soften(0, False)
    assert news(card, 1.7)[-1] == STILL
    beside.shine()
    assert news(card, 1.7)[-1] == bytes(18)
    beside.close()
    beside.keep()
    assert not news(card, 0.3)  # It is forgotten.


def test_nobody_is_told_that_a_mode_is_on_if_it_is_not(
    beside: voice_player.Background, voice: voice_player.Voice, card: Card,
) -> None:
    allow(voice, allowed_actions=["speech.say"])
    with pytest.raises(SafetyError):
        beside.shine(1000, [STILL])
    allow(voice, allowed_actions="all")
    beside.player += b" of another version"
    with pytest.raises(SafetyError):
        beside.shine(1000, [STILL])
    assert not beside.mode[1] and shown(card) == []


def test_the_doorbell_lights_that_ring_as_loud_as_it_sounds(
    beside: voice_player.Background, voice: voice_player.Voice, card: Card,
) -> None:
    for gold in bytes([10, 100, 200] * 6), b"":
        voice.keep()
        before = len(shown(card))
        voice.glow(gold)
        assert voice.play(48000, pieces(tone(0.5, 48000, 16000)), threading.Event(),
                          lambda note: None, ring=True)["playback_completed"]
        frames = shown(card)[before:]
        assert any(frame[2] > 90 and frame[0] < frame[1] < frame[2] for frame in frames) is (
            gold != b"")
        assert not frames or frames[-1] == bytes(18)
    before = len(shown(card))
    allow(voice, allowed_actions=["speech.say"])
    voice.glow(STILL)  # The owner allows no light: then it rings in the dark.
    voice.play(48000, pieces(tone(0.3, 48000, 16000)), threading.Event(), lambda note: None)
    assert len(shown(card)) == before


def test_the_music_of_a_mini_1_lights_its_ring_unless_somebody_speaks(
    beside: voice_player.Background, card: Card,
) -> None:
    music = beside
    hush, sounds = threading.Event(), threading.Event()
    playing = threading.Thread(target=music.play, args=(
        48000, pieces(tone(20, 48000)), hush, lambda note: sounds.set()))
    playing.start()
    try:
        assert sounds.wait(5)
        for dark in (False, True, False):
            music.soften(0, dark)
            time.sleep(0.3)
            assert (shown(card)[-1] == bytes(18)) is dark
        assert shown(card)[-1][:3][0] == 0 and shown(card)[-1][2] > 100
    finally:
        hush.set()
        music.cut(hush)
        playing.join(5)


def test_that_light_is_another_one_as_soon_as_the_player_is_told_anything(
    beside: voice_player.Background, card: Card,
) -> None:
    beside.keep()
    beside.ring = lambda: bytes([0, 2, 32] * 6)  # It is night now.
    beside.soften(0, False)  # Somebody has called her.
    before = len(shown(card))
    beside.play(48000, pieces(tone(0.5, 48000)), threading.Event(), lambda note: None)
    lit = shown(card)[before:]
    assert 0 < max(map(max, lit)) <= 32 and lit[-1] == bytes(18)


def test_whatever_ends_the_program_it_closes_the_card_itself(card: Card) -> None:
    for how in ("asked", "unheard"):
        player = Player(card)
        player.hears("B", 22050)
        player.sound(tone(5))
        assert player.says() == "playing" and card.notes()[-1] == "default"
        assert player.process.stdin is not None and player.process.stdout is not None
        if how == "asked":
            player.process.terminate()
        else:  # Nobody reads any more what it says.
            player.process.stdout.close()
            player.hears("F")
            player.process.stdin.close()
        assert player.process.wait(timeout=2) == 0 and card.notes()[-1] == "closed"


def test_the_sound_ends_with_the_host_and_nonsense_ends_the_program(card: Card) -> None:
    for own, device in ((), "default"), (("own",), "alice_playback"):
        player = Player(card, *own)
        player.hears("B", 22050)
        player.sound(tone(5))
        assert player.says() == "playing" and card.notes()[-1] == device
        assert player.process.stdin is not None
        player.process.stdin.close()
        assert player.says() == "cut" and player.process.wait(timeout=2) == 0
        assert card.notes()[-1] == "closed"
    for letter, number in (("X", 0), ("B", 11025), ("B", 96000), ("A", 3)):
        player = Player(card)
        player.hears(letter, number)
        assert player.says() == "failed input 0" and player.process.wait(timeout=2) == 2
    player = Player(card)
    player.hears("B", 48000)
    with pytest.raises(BrokenPipeError):  # More than a host may send ahead.
        player.sound(tone(30, 48000))


def test_more_sound_than_may_wait_gives_the_volume_back(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    player.hears("B", 48000)
    player.hears("V", 32 << 16 | 27)
    player.floods()
    assert (card.notes()[-2:], volume.read_text()) == (["closed", "volume=32"], "32  ")


def test_a_driver_that_never_answers_does_not_keep_her_volume(
    card: Card, mixer: tuple[Path, Player],
) -> None:
    volume, player = mixer
    player.hears("B", 48000)
    player.hears("V", 0xffff << 16 | 60)
    player.sound(tone(4, 48000))
    assert [player.says(), player.says()] == ["loud 60", "playing"]
    (card.folder / "hangs").touch()
    time.sleep(0.1)
    player.process.send_signal(signal.SIGALRM)  # As the kernel does after 30 s.
    assert player.process.wait(timeout=5) == 14 and volume.read_text() == "32  "


def test_a_gap_that_shows_only_in_the_write_is_no_end(card: Card, player: Player) -> None:
    player.hears("B", 48000)
    player.sound(tone(2, 48000))
    player.hears("E")
    assert player.says() == "playing"
    time.sleep(0.2)
    (card.folder / "late").touch()
    assert player.says() == "done" and "late" in card.notes()


def test_a_slow_card_does_not_keep_it_from_what_it_is_told(card: Card) -> None:
    card.environment["CARD_SLOW"] = "60e-6"  # Longer than a sample lasts: there is always room.
    player = Player(card)
    player.hears("B", 48000)
    threading.Thread(target=lambda: (player.sound(tone(4, 48000)), player.hears("F"))).start()
    began = time.monotonic()
    assert [player.says(), player.says()] == ["playing", "cut"]
    assert time.monotonic() - began < 1
    player.process.kill()
    player.process.wait()


def test_a_host_that_reads_no_more_stops_neither_the_sound_nor_its_end(
    card: Card, player: Player,
) -> None:
    player.hears("W", 1)
    player.hears("B", 48000)
    player.sound(tone(6, 48000))
    assert player.says() == "playing"
    with card.log.open("a") as log:
        log.write(("x" * 99 + "\n") * 2400)  # More than a pipe holds.
    time.sleep(0.5)
    before = len(card.sound())
    time.sleep(0.5)
    assert len(card.sound()) - before > 10000
    player.process.terminate()
    assert player.process.wait(timeout=2) == 0 and card.notes()[-1] == "closed"


@pytest.fixture
def voice(card: Card, monkeypatch: Any) -> Iterator[voice_player.Voice]:
    """The station script on this PC, over the real session with a shell in place of ssh."""
    quasar, memory = card.folder / "quasar", card.folder / "memory"
    quasar.mkdir()
    memory.mkdir(mode=0o700)
    (quasar / "maind").write_text("synthetic")
    source = voice_player.SCRIPT
    for old, new in (("OWNER_UID=0", f"OWNER_UID={os.getuid()}"),
                     ("Q=/system/vendor/quasar", f"Q={quasar}"),
                     ("pidof maind >/dev/null", "true"),
                     ("for t in /tmp /run /dev/shm /var/run", f"for t in {memory}"),
                     ("$2 == m && $3 == \"tmpfs\"", "1")):
        assert old in source
        source = source.replace(old, new)
    monkeypatch.setattr(voice_player, "SCRIPT", source)
    monkeypatch.setattr(voice_player, "LOG", str(card.log))
    monkeypatch.setattr(voice_player, "ensure_ssh", lambda station: None)
    monkeypatch.setattr(voice_player, "ssh_argv", lambda station, command: ["sh", "-c", command])
    monkeypatch.setattr(voice_player, "PLAYER_SHA256",
                        hashlib.sha256(card.player.read_bytes()).hexdigest())
    monkeypatch.setattr(voice_player, "OWN", {"station-mini3": (str(card.library),)})
    for name, value in card.environment.items():
        monkeypatch.setenv(name, value)
    key, hosts = card.folder / "identity", card.folder / "hosts"
    key.touch(mode=0o600)
    hosts.touch()
    inventory = card.folder / "inventory.json"
    inventory.write_text(json.dumps({"stations": [{
        "id": "desk", "model": "station-mini3", "host": "station.invalid", "port": 2222,
        "user": "root", "identity_file": str(key), "known_hosts_file": str(hosts),
        "preauthorize_all_actions": True, "controls": {
            "firmware_sha256": hashlib.sha256(b"synthetic").hexdigest(),
            "local_tts": {"command": ["/PRIVATE/say"]}}}]}))
    inventory.chmod(0o600)
    voice = voice_player.Voice(Controller(inventory, writes=True), "desk",
                               card.player.read_bytes())
    yield voice
    voice.close()
    assert list(memory.iterdir()) == []  # Nothing stays on the station.


def pieces(pcm: bytes, every: float = 0.0) -> Iterator[bytes]:
    for at in range(0, len(pcm), 2048):
        time.sleep(every)
        yield pcm[at:at + 2048]


def test_one_session_carries_one_utterance_after_another(
    voice: voice_player.Voice, card: Card,
) -> None:
    voice.keep()  # It waits already when the first word comes.
    process, told, hush = voice.process, list[tuple[str, float]](), threading.Event()
    for _ in range(2):
        began = time.monotonic()
        # Made only a little faster than it sounds.
        assert voice.play(22050, pieces(tone(1), 0.03), hush, lambda note: told.append(
            (note, time.monotonic()))) == {
                "outcome": "applied", "playback_completed": True, "mixer": None}
        note, at = told.pop()
        assert told == [] and note == "playing" and at - began < 0.4
        voice.keep()
    assert voice.process is process and len(card.sound()) > 95000
    process.kill()
    process.wait()
    assert voice.play(16000, [tone(0.2, 16000)], hush, lambda note: None)["playback_completed"]
    assert voice.process is not process


def allow(voice: voice_player.Voice, **policy: Any) -> None:
    """The owner changes the private inventory."""
    path = voice.controller.inventory
    inventory = json.loads(path.read_text())
    inventory["stations"][0]["controls"].update(policy)
    path.write_text(json.dumps(inventory))


def test_an_utterance_is_as_loud_as_it_is_meant_to_be_and_the_owner_allows(
    voice: voice_player.Voice, card: Card, monkeypatch: Any,
) -> None:
    volume, within = card.folder / "volume", list[int | None]()
    volume.write_text(str(SCALE[6]))
    monkeypatch.setenv("LD_PRELOAD", str(card.library))

    def said(half: int, ring: bool = False) -> int:
        def loud(model: str, value: int) -> int:
            assert (model, value) == ("station-mini3", SCALE[6])
            return SCALE[half]

        within.append(voice.within(loud))
        result = voice.play(22050, [tone(0.3)], threading.Event(), lambda note: None, loud, ring)
        assert result["outcome"] == "applied" and int(volume.read_text()) == SCALE[6]
        return SCALE.index(result["mixer"])

    allow(voice, max_volume=100)
    voice.keep()
    assert [said(half) for half in (10, 4, 6)] == [10, 4, 6]
    (card.folder / "status").write_text("RUNNING\n")  # Music, and it is not to get louder.
    assert [said(10), said(10, ring=True)] == [6, 10]
    allow(voice, max_volume=40)
    assert [said(half, ring=True) for half in (10, 2)] == [8, 2]
    allow(voice, max_volume=20)  # The station is above that already, and not by her doing.
    assert said(10, ring=True) == 6
    assert [half and SCALE.index(half) for half in within] == [10, 4, 6, 10, 10, 8, 2, 6]
    allow(voice, allowed_actions=["speech.say"])
    assert said(2, ring=True) == 6 and within.pop() is None


def test_a_step_during_an_answer_is_from_its_own_volume(
    voice: voice_player.Voice, card: Card, monkeypatch: Any,
) -> None:
    volume, steps = card.folder / "volume", list[Any]()
    volume.write_text(str(SCALE[4]))
    monkeypatch.setenv("LD_PRELOAD", str(card.library))
    allow(voice, max_volume=100)

    def told(note: str) -> None:
        steps.extend(voice.beside(way) for way in ("quieter", "quieter", "louder"))

    voice.keep()
    assert voice.beside("louder") == "louder"  # Nothing sounds: Quasar takes it by itself.
    assert voice.play(22050, [tone(0.5)], threading.Event(), told,
                      lambda model, value: SCALE[8])["mixer"] == SCALE[6]
    assert steps == [3, 2, 3] and int(volume.read_text()) == SCALE[6]


def test_who_sets_the_volume_by_hand_is_told_from_stock_alice(
    voice: voice_player.Voice, card: Card, monkeypatch: Any,
) -> None:
    volume, clock = card.folder / "volume", [1000.0]
    monkeypatch.setenv("LD_PRELOAD", str(card.library))
    monkeypatch.setattr(voice_player, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def is_now(value: int, after: float) -> bool:
        clock[0] += after
        volume.write_text(f"{value:<4}")
        voice.keep()
        deadline = time.monotonic() + 5
        while voice.level != value:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return voice.by_hand()

    assert not is_now(66, 0)
    assert is_now(100, 10) and not is_now(66, 3)  # She spoke louder for a moment.
    assert is_now(100, 10) and is_now(100, 299) and not is_now(100, 2)
    assert is_now(66, 10)
    voice.touched()  # Set to what it was before, but set.
    assert is_now(66, 299) and not is_now(66, 2)


def test_what_the_station_writes_down_comes_while_nobody_else_is_heard(
    voice: voice_player.Voice, card: Card, monkeypatch: Any,
) -> None:
    volume = card.folder / "volume"
    volume.write_text("32  ")
    monkeypatch.setenv("LD_PRELOAD", str(card.library))

    def write(text: str) -> None:
        with card.log.open("a") as log:
            log.write(text)

    answers = ThreadPoolExecutor(1)
    for text in ("first ответ\n", "second\n"):
        with voice.alone(20) as journal:
            assert volume.read_text() == "0   "
            write(text)
            assert journal.get(timeout=5).decode() == text
            # What is said now waits, and is not lost.
            answer = answers.submit(voice.play, 22050, [tone(0.3)], threading.Event(),
                                    lambda note: None)
            time.sleep(0.3)
            assert "default" not in card.notes()
        assert answer.result(5)["playback_completed"] and volume.read_text() == "32  "
        (card.folder / "notes").write_text("")
        write("between\n")
    voice.close()
    monkeypatch.setattr(voice_player, "OWN", {"station-mini3": (str(card.library), "own")})
    with voice.alone(20):  # Her own volume is another one there.
        assert voice.play(22050, [tone(0.3)], threading.Event(),
                          lambda note: None)["playback_completed"]
        assert volume.read_text() == "0   "
    allow(voice, allowed_actions=["speech.say"])
    with pytest.raises(SafetyError, match="may not be changed"), voice.alone(20):
        pass
    allow(voice, allowed_actions=["speech.say", "quasar.volume"])
    monkeypatch.setattr(voice_player, "SILENT_S", 0.2)
    volume.unlink()  # There is no such control any more.
    voice.close()
    with pytest.raises(SafetyError, match="did not fall silent"), voice.alone(20):
        pass


def test_a_player_whose_host_is_gone_makes_way_for_the_next(
    voice: voice_player.Voice, card: Card,
) -> None:
    voice.keep()
    gone, voice.process = voice.process, None
    assert gone is not None and gone.poll() is None
    assert voice.play(22050, [tone(0.3)], threading.Event(), lambda note: None)[
        "playback_completed"]
    assert gone.wait(timeout=1) == 0


def test_whoever_silences_it_waits_for_nothing(voice: voice_player.Voice, card: Card) -> None:
    hush, other, silent = threading.Event(), threading.Event(), list[float]()

    def told(note: str) -> None:
        voice.cut(other)  # This one belongs to another utterance.
        time.sleep(0.2)
        hush.set()
        voice.cut(hush)
        silent.append(time.monotonic())

    # The host has sent only a part of these 20 s by then.
    assert voice.play(22050, pieces(tone(20)), hush, told) == {
        "outcome": "applied", "playback_completed": False, "mixer": None}
    assert time.monotonic() - silent[0] < 0.1 and 9000 < len(card.sound()) < 24000
    assert voice.play(22050, [tone(1)], hush, told) == {
        "outcome": "applied", "playback_completed": False, "mixer": None}
    assert len(silent) == 1  # What was silenced before it began is not even sent.


def test_what_comes_late_is_played_late_and_no_more_waits_on_the_station_for_that(
    voice: voice_player.Voice, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(voice_player, "AHEAD_S", 0.3)
    taken = list[float]()

    def stream() -> Iterator[bytes]:
        for at in range(30):
            time.sleep(at == 1)  # It stands still for a second, and then there is plenty.
            taken.append(time.monotonic())
            yield tone(0.1, 48000)

    assert voice.play(48000, stream(), threading.Event(), lambda note: None)["playback_completed"]
    assert taken[-1] - taken[1] > 2.2  # 2.8 s of sound, of which 0.3 s may wait there.


def test_music_has_a_player_of_its_own_that_takes_no_turns(
    voice: voice_player.Voice, card: Card,
) -> None:
    music = voice_player.Background(voice.controller, "desk", voice.player)
    hush, sounds = threading.Event(), threading.Event()
    music.soften(20, True)  # Nothing plays yet, but she speaks already.
    playing = threading.Thread(target=music.play, args=(
        48000, pieces(tone(20, 48000)), hush, lambda note: sounds.set()))
    playing.start()
    try:
        assert sounds.wait(5)
        time.sleep(0.2)
        assert max(card.sound()) == pytest.approx(800, rel=.1)
        music.keep()  # It does not wait for the end of that,
        voice.keep()  # and neither does she.
        assert None not in {music.process, voice.process} and music.process is not voice.process
        for text in ("Button click: activate\n", "onAliceStateChanged: BUSY\n"):
            with card.log.open("a") as log:
                log.write(text)
            assert music.journal.get(timeout=5).decode() == text
            hush.set()
            music.cut(hush)
            playing.join(5)
            music.close()
            music.keep()  # The next one tells the same, too.
    finally:
        music.close()


@pytest.mark.parametrize("change, reason", [
    (lambda voice, card: (card.folder / "quasar/maind").write_text("another"),
     "The player did not start: firmware_mismatch"),
    (lambda voice, card: setattr(voice, "player", b"another program"),
     "The player did not start: helper_transfer_failed"),
    (lambda voice, card: card.library.unlink(), "The player did not start"),
    (lambda voice, card: setattr(voice.controller, "writes", False), "Device writes disabled"),
])
def test_a_station_or_a_player_that_changed_is_refused_before_any_sound(
    voice: voice_player.Voice, card: Card, change: Callable[..., object], reason: str,
) -> None:
    change(voice, card)
    with pytest.raises(SafetyError, match=reason):
        voice.play(22050, [tone(1)], threading.Event(), lambda note: None)
    with pytest.raises(SafetyError, match=reason):
        voice.keep()
    assert not (card.folder / "sound").exists() or card.sound() == array("h")


def test_a_sound_that_may_have_been_heard_is_not_called_failed(
    voice: voice_player.Voice, card: Card,
) -> None:
    def told(note: str) -> None:
        assert voice.process is not None
        os.killpg(voice.process.pid, signal.SIGKILL)  # The connection is gone, and with it all.

    assert voice.play(22050, pieces(tone(3)), threading.Event(), told) == {
        "outcome": "unknown", "error": "lost"}
    (card.folder / "busy").touch()
    assert voice.play(22050, [tone(1)], threading.Event(), told) == {
        "outcome": "blocked", "error": "failed card -16"}
    with pytest.raises(SafetyError):
        voice.play(17999, [tone(1)], threading.Event(), told)
