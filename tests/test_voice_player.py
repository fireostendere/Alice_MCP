"""The satellite's player and its session; a synthetic card and station, never a real device."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import signal
import struct
import subprocess
import threading
import time
from array import array
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import voice_player
from alice_mcp.core import Controller, SafetyError

SOURCE = Path(voice_player.__file__).parent / "native/voice_player.c"
# A card with about 0.1 s of memory that begins to sound, in real time, only when this is full,
# as a Mini 1's does: what it was told and what it sounded.
CARD = r'''
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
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
    fwrite(data, 4, frames, sound); fflush(sound);
    written += frames;
    if (began <= 0 && written >= MEMORY) began = now();
    return (long)frames;
}
int snd_pcm_prepare(void *pcm) { (void)pcm; note("late"); written = 0; began = 0; return 0; }
int snd_pcm_drop(void *pcm) { (void)pcm; return 0; }
int snd_pcm_close(void *pcm) { (void)pcm; note("closed"); return 0; }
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
                            "CARD_NOTES": str(folder / "notes"),
                            "CARD_SOUND": str(folder / "sound")}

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
    for name, *arguments in (("voice-player", SOURCE, "-Wconversion", "-ldl", "-lm"),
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

    def __init__(self, card: Card, *own: str) -> None:
        self.process = subprocess.Popen(
            [card.player, card.log, card.library, *own], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, env=card.environment)
        assert self.says() == "ready"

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
                     ("LOG=/data/quasar/daemons_logs/maind.log", f"LOG={card.log}"),
                     ("pidof maind >/dev/null", "true"),
                     ("for t in /tmp /run /dev/shm /var/run", f"for t in {memory}"),
                     ("$2 == m && $3 == \"tmpfs\"", "1")):
        assert old in source
        source = source.replace(old, new)
    monkeypatch.setattr(voice_player, "SCRIPT", source)
    monkeypatch.setattr(voice_player, "ensure_ssh", lambda station: None)
    monkeypatch.setattr(voice_player, "ssh_argv", lambda station, command: ["sh", "-c", command])
    monkeypatch.setattr(voice_player, "PLAYER_SHA256",
                        hashlib.sha256(card.player.read_bytes()).hexdigest())
    monkeypatch.setattr(voice_player, "OWN", {"station-mini3": (str(card.library), "")})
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
            (note, time.monotonic()))) == {"outcome": "applied", "playback_completed": True}
        note, at = told.pop()
        assert told == [] and note == "playing" and at - began < 0.4
        voice.keep()
    assert voice.process is process and len(card.sound()) > 95000
    process.kill()
    process.wait()
    assert voice.play(16000, [tone(0.2, 16000)], hush, lambda note: None)["playback_completed"]
    assert voice.process is not process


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
        "outcome": "applied", "playback_completed": False}
    assert time.monotonic() - silent[0] < 0.1 and 9000 < len(card.sound()) < 24000
    assert voice.play(22050, [tone(1)], hush, told) == {
        "outcome": "applied", "playback_completed": False}
    assert len(silent) == 1  # What was silenced before it began is not even sent.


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
