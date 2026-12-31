"""The satellite's player waits on its station, so her answer sounds while it is being made.

`native/voice_player.c` goes into the station's memory once per session, after the firmware and
the program have been checked against their pins, and leaves it with the session. One pinned SSH
connection then carries one utterance after another, each as loud as it is meant to be
(loudness.py): the station has its own volume back when it is over. Quasar keeps running, nothing
is installed, and neither sound nor words are kept or logged. `speech.say` keeps its own way
(speech_stream.py).
"""

from __future__ import annotations

import contextlib
import math
import queue
import shlex
import struct
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from alice_mcp import controls, loudness
from alice_mcp.core import Controller, SafetyError, Station, _ssh, ensure_ssh, ssh_argv
from alice_mcp.wake_stream import TMPFS

LOG = "/data/quasar/daemons_logs/maind.log"
PLAYER_SHA256 = "db933eda35cffc5fe3cfb70e6368f931c9f82f16279fe70ca2c749f4c38bfa98"
# The highest sample of her voice: then she is as loud as stock Alice's own phrases, -19 LUFS, at
# the same level of the station.
LOUDEST = 26000
AHEAD_S = 5.0  # So much may wait on the station: «стоп» must not wait behind more.
FRAME = 8192
OPEN_S = 15.0  # Until the station has checked and loaded the player: mostly 1 s.
LATE_S = 5.0  # A station that is silent for so long after the last sound is lost.
STUCK_S = 0.2
SILENT_S = 2.0  # Until the station says that nobody else is heard: mostly 0.02 s.
SOON_S, RETRY_S = 1.0, 30.0  # Before a station that has failed is tried again.
# The sound library, where it is not the system's own, and the player's route to the card.
OWN = {"station-mini": ("/system/vendor/quasar/libs/libasound.so.2", "own")}
NOTES = frozenset({"playing", "hushed", "pressed", "louder", "quieter"})
ANY = 0xffff  # In the upper half of a V: whatever the volume is, and whoever else sounds.
ERRORS = frozenset({"not_owner", "runtime_tools_missing", "firmware_mismatch",
                    "quasar_not_running", "tmpfs_unavailable", "temporary_path_busy",
                    "helper_transfer_failed"})
# A program on its standard input goes into the station's memory and runs there with these
# arguments, none of which has a space, until its input ends.
SCRIPT = r'''OWNER_UID=0
Q=/system/vendor/quasar
exec 2>/dev/null
LC_ALL=C; export LC_ALL
umask 077
firmware=$1; pin=$2; size=$3; name=$4; arguments=$5
blocked() { echo "failed $1"; exit 0; }
[ "$(id -u)" = "$OWNER_UID" ] || blocked not_owner
for c in awk chmod cut head kill ls mkdir pidof rm rmdir sha256sum sleep; do
    command -v "$c" >/dev/null 2>&1 || blocked runtime_tools_missing
done
[ -f "$Q/maind" ] && [ ! -L "$Q/maind" ] || blocked firmware_mismatch
[ "$(sha256sum "$Q/maind" | cut -d ' ' -f 1)" = "$firmware" ] || blocked firmware_mismatch
pidof maind >/dev/null || blocked quasar_not_running
''' + TMPFS + r'''DIR=$TMPFS/alice-mcp-$name
# Left by a host that lost its connection: there is one player on a station, and it closes the
# card itself. So it is with the lights.
old=$(ls -l /proc/[0-9]*/exe | awk -v p="$DIR/player" '$NF == p' | cut -d / -f 3)
[ -z "$old" ] || { kill $old; sleep 1; }
[ -L "$DIR" ] || rm -f "$DIR/player"
rmdir "$DIR"
mkdir "$DIR" || blocked temporary_path_busy
if (set -C; head -c "$size" > "$DIR/player") && chmod 500 "$DIR/player" &&
    [ "$(sha256sum "$DIR/player" | cut -d ' ' -f 1)" = "$pin" ]
then
    "$DIR/player" $arguments
else
    echo "failed helper_transfer_failed"
fi
rm -f "$DIR/player"; rmdir "$DIR"
'''


def loaded(station: Station, name: str, program: bytes, pin: str,
           *arguments: str) -> subprocess.Popen[bytes]:
    """This program, checked and started on the station. It says «ready» itself, or the script
    says why it is not."""
    ssh = _ssh(station)
    ensure_ssh(ssh)
    process = subprocess.Popen(
        ssh_argv(ssh, shlex.join(["sh", "-c", SCRIPT, "sh", station.controls["firmware_sha256"],
                                  pin, str(len(program)), name, " ".join(arguments)])),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=True)
    assert process.stdin is not None
    with contextlib.suppress(OSError):  # Whoever reads its output will notice.
        process.stdin.write(program)
        process.stdin.flush()
    return process


def refused(what: str, reason: str) -> SafetyError:
    code = reason.removeprefix("failed ")
    return SafetyError(f"{what} did not start" + (f": {code}" if code in ERRORS else ""))


def finished(process: subprocess.Popen[bytes] | None) -> None:
    """It ends with its input, and its folder on the station with it."""
    if process is None:
        return
    assert process.stdin is not None
    try:
        process.stdin.close()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=5)


def playable(rate: int) -> bool:
    return 16000 <= rate <= 48000 and 48000 // math.gcd(48000, rate) <= 320


class Tries:
    """For how long a station that has failed is left alone: most are back in a moment, but one that
    is not is tried less and less often."""

    def __init__(self) -> None:
        self.wait, self.last = 0.0, -math.inf

    def again(self) -> float:
        now = time.monotonic()
        if now - self.last > self.wait + RETRY_S:  # It has been there since.
            self.wait = 0.0
        self.wait, self.last = min(RETRY_S, max(SOON_S, 2 * self.wait)), now
        return self.wait


class Voice:
    """One station's player. Any thread may silence what another one plays."""

    name = "voice"  # Of its folder on the station.

    def __init__(self, controller: Controller, station_id: str, player: bytes) -> None:
        self.controller, self.station_id, self.player = controller, station_id, player
        self.process: subprocess.Popen[bytes] | None = None
        self.ends: queue.SimpleQueue[str] = queue.SimpleQueue()  # How each utterance ended.
        self.lock = threading.Lock()  # A frame at a time.
        self.hush: threading.Event | None = None  # Belongs to what plays now.
        self.told: Callable[[str], None] = lambda note: None
        self.sounded = False
        # What `alone` waits for, and the station's log since then.
        self.silent: queue.SimpleQueue[queue.SimpleQueue[bytes]] = queue.SimpleQueue()
        self.journal: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        # The mixer's value there, the one that is usual, when somebody last changed it, and its
        # value for what plays now if that has one of its own.
        self.level: int | None = None
        self.usual: int | None = None
        self.since = -loudness.BY_HAND_S
        self.mine: int | None = None

    @property
    def turn(self) -> threading.Lock:
        """One sound after the other."""
        return self.controller.execution_lock(self.station_id)

    def keep(self) -> None:
        """To be called now and then while nobody speaks: the player waits, or a new one does."""
        with self.turn:
            self._wait()

    def _wait(self) -> None:
        try:
            self._send(b"K")
        except OSError:
            self._open()

    def play(self, rate: int, pieces: Iterable[bytes], hush: threading.Event,
             told: Callable[[str], None],
             loud: Callable[[str, int], int] = lambda model, value: value,
             ring: bool = False) -> dict[str, Any]:
        """Mono S16 as it comes. `told` hears «playing» when it begins to sound, and what
        Quasar's own quick words did meanwhile: «hushed» when one of them ended it, «pressed» when
        the station's button did, «louder» and «quieter» when Quasar changes the volume. `loud`
        tells how loud it shall be, from the model and the mixer's value; what already sounds
        there is left as it is, but not for a `ring`. Whoever sets `hush` calls `cut`, too."""
        station = self._permitted()
        if not playable(rate):
            raise SafetyError("Unknown sample rate; nothing was played")
        with self.turn:
            if self.process is None or self.process.poll() is not None:
                self._open()
            self.told, self.sounded = told, False
            with self.lock:
                self.hush = hush
            try:
                ended = self._utter(rate, pieces, hush, self._volume(station, loud, ring))
            except (OSError, queue.Empty):
                ended = "lost"
            finally:
                with self.lock:
                    self.hush = None
                level, self.mine = self.mine or self.level, None
            if ended == "lost" and self.process is not None:
                self.process.kill()
        if ended in {"done", "cut"}:
            return {"outcome": "applied", "playback_completed": ended == "done", "mixer": level}
        # What may have sounded is never sent again.
        return {"outcome": "unknown" if self.sounded else "blocked", "error": ended}

    def _utter(self, rate: int, pieces: Iterable[bytes], hush: threading.Event,
               volume: int | None) -> str:
        with self.lock:
            if hush.is_set():
                return "cut"
            self._write(b"B", rate)
            if volume is not None:
                self._write(b"V", volume)
        sent, began = 0.0, time.monotonic()
        for piece in pieces:
            for at in range(0, len(piece), FRAME):
                # What comes late is played late, and nothing makes up for that.
                began = max(began, time.monotonic() - sent)
                ahead = sent - (time.monotonic() - began)
                if hush.wait(max(ahead - AHEAD_S, 0)) or not self.ends.empty():
                    break
                self._send(b"A", len(piece[at:at + FRAME]), piece[at:at + FRAME])
                sent += len(piece[at:at + FRAME]) / rate / 2
            if hush.is_set() or not self.ends.empty():
                break
        self._send(b"F" if hush.is_set() else b"E")
        return self.ends.get(timeout=max(sent - (time.monotonic() - began), 0) + LATE_S)

    def cut(self, hush: threading.Event) -> None:
        """What belongs to this one falls silent now."""
        if not self.lock.acquire(timeout=STUCK_S):  # Nothing gets through any more.
            if self.process is not None:
                self.process.kill()
            return
        try:
            if self.hush is hush:
                self._write(b"F")
        except OSError:
            pass  # The connection has ended, and so has the sound.
        finally:
            self.lock.release()

    def glow(self, colours: bytes) -> None:
        """What this plays from now on lights the ring of a Mini 1 in these, as bright as it is
        loud, or not at all."""
        with contextlib.suppress(SafetyError, OSError):  # Then it sounds in the dark.
            self._lights()
            if colours:
                self._send(b"C", len(colours), colours)
            self._send(b"L", bool(colours))

    def duck(self, on: bool) -> bool:
        """Everything else that sounds there becomes softer, or as loud as it was. False where
        the volume is that of the card: her voice would be softer, too."""
        station = self.controller.station(self.station_id)
        if station.model not in OWN:
            return False
        if self._most(station) is not None:
            with contextlib.suppress(OSError):
                self._send(b"D", on)
        return True

    @contextlib.contextmanager
    def alone(self, seconds: int) -> Iterator[queue.SimpleQueue[bytes]]:
        """Meanwhile nobody else is heard on the station, for so long at most, and what its program
        writes into its log comes here. Where the volume is that of the card, she would not be
        heard either: there she speaks after this."""
        station = self._permitted()
        if self._most(station) is None:
            raise SafetyError("The volume of this station may not be changed")
        self.keep()
        with (contextlib.nullcontext() if "own" in OWN.get(station.model, ())
              else self.turn):
            self.silent = silent = queue.SimpleQueue[queue.SimpleQueue[bytes]]()
            try:
                self._send(b"S", seconds)
                try:
                    journal = silent.get(timeout=SILENT_S)
                except queue.Empty:
                    raise SafetyError("The station did not fall silent") from None
                yield journal
            finally:
                with contextlib.suppress(OSError):  # Then its player ends, and this with it.
                    self._send(b"S")

    def _volume(self, station: Station, loud: Callable[[str, int], int],
                ring: bool) -> int | None:
        """What a V says, None if this shall be as loud as the station is."""
        value, wanted = self.level, self._within(station, loud)
        if value is None or wanted is None:
            return None
        if ring:  # Told in any case: on a Mini 1 a palm that turns it down ends a ring.
            return ANY << 16 | wanted
        return None if wanted == value else value << 16 | wanted

    def within(self, loud: Callable[[str, int], int]) -> int | None:
        """The mixer's value for what is to be so loud, None if that is not to be changed."""
        return self._within(self.controller.station(self.station_id), loud)

    def _within(self, station: Station, loud: Callable[[str, int], int]) -> int | None:
        value, most = self.level, self._most(station)
        return None if value is None or most is None else min(
            loud(station.model, value), max(most, value))

    def _most(self, station: Station) -> int | None:
        """The loudest that the owner allows, None if this may not change the volume at all."""
        with contextlib.suppress(SafetyError):
            controls._check_permission(self.controller, station, "quasar.volume")
            if station.model in loudness.SCALE:
                half: int = station.controls.get("max_volume", 30) // 5
                return loudness.SCALE[station.model][half]
        return None

    def beside(self, way: str) -> str | int:
        """One level `louder` or `quieter` than what plays now, if that has a volume of its own:
        then the station must be told this level, for its own is another one."""
        mine, station = self.mine, self.controller.station(self.station_id)
        if mine is None or (most := self._most(station)) is None:
            return way
        level = loudness.level(station.model, mine) + (1 if way == "louder" else -1)
        level = min(max(level, 0), 10)
        self.mine = min(loudness.SCALE[station.model][level * 2], max(most, mine))
        with contextlib.suppress(OSError):
            self._send(b"V", self.mine)
        return level

    def by_hand(self) -> bool:
        """Whether somebody has set the volume in the last minutes. Stock Alice does so, too,
        while she speaks, but then it is the usual one again."""
        if time.monotonic() - self.since > loudness.BY_HAND_S:
            self.usual = self.level
        return self.level != self.usual

    def touched(self) -> None:
        """Somebody has just set it, and be it to the usual one."""
        self.usual, self.since = None, time.monotonic()

    def _changed(self, level: int) -> None:
        if self.level is None:
            self.usual = level
        elif level != self.level:
            self.by_hand()  # What has held so long was usual.
            self.since = time.monotonic()
        self.level = level

    def close(self) -> None:
        process, self.process = self.process, None
        finished(process)

    def _permitted(self) -> Station:
        station = self.controller.station(self.station_id)
        controls._check_permission(self.controller, station, "speech.say")
        if not station.preauthorize_all_actions:
            raise SafetyError("Station has no standing authorization; nothing was played")
        return station

    def _lights(self) -> None:
        """Whether the owner allows that."""
        controls._check_permission(
            self.controller, self.controller.station(self.station_id), "led.show")

    def _open(self) -> None:
        station = self._permitted()
        self.close()
        self.ends = ends = queue.SimpleQueue[str]()
        reason = "lost"
        with contextlib.suppress(OSError, queue.Empty):
            self.process = loaded(station, self.name, self.player, PLAYER_SHA256, LOG,
                                  *OWN.get(station.model, ("libasound.so.2",)))
            threading.Thread(target=self._read, args=(self.process, ends), daemon=True).start()
            reason = ends.get(timeout=OPEN_S)
        if reason != "ready":
            self.close()
            raise refused("The player", reason)

    def _read(self, process: subprocess.Popen[bytes], ends: queue.SimpleQueue[str]) -> None:
        assert process.stdout is not None
        while line := process.stdout.readline(256):
            word, _, number = line.decode("utf-8", "replace").strip().partition(" ")
            if word in NOTES:
                self.sounded = True
                self.told(word)
            elif word == "level":
                self._changed(int(number))
            elif word == "loud":
                self.mine = int(number)
            elif word == "silent":
                self.journal = queue.SimpleQueue()
                self.silent.put(self.journal)
            elif word == "log":
                self.journal.put(process.stdout.read(int(number)))
            else:
                ends.put(f"{word} {number}".strip())
        ends.put("lost")

    def _send(self, letter: bytes, number: int = 0, data: bytes = b"") -> None:
        with self.lock:
            self._write(letter, number, data)

    def _write(self, letter: bytes, number: int = 0, data: bytes = b"") -> None:
        if self.process is None or self.process.stdin is None:
            raise BrokenPipeError
        self.process.stdin.write(struct.pack("<cI", letter, number) + data)
        self.process.stdin.flush()


class Background(Voice):
    """A second player, for music. It takes no turns: it sounds beside everything else, softer
    behind a voice, and tells what the station's program writes into its log meanwhile, and the
    station's lights (voice_lights.py), if they run, how loud the music is. A Mini 1 has none of
    these: there it lights the `ring` itself, in the colours that this tells for now, but not while
    somebody speaks, and while no music is heard it shows a mode there (modes.py)."""

    name = "music"

    def __init__(self, controller: Controller, station_id: str, player: bytes,
                 ring: Callable[[], bytes] = bytes) -> None:
        super().__init__(controller, station_id, player)
        self.busy, self.softer, self.dark, self.ring = threading.Lock(), 0, False, ring
        self.colours = b""  # What the last C said,
        self.mode = 0, b""  # and what an M says.

    @property
    def turn(self) -> threading.Lock:
        return self.busy

    def keep(self) -> None:
        if self.turn.acquire(blocking=False):  # Else it plays, perhaps for hours.
            try:
                self._wait()
            finally:
                self.turn.release()

    def shine(self, ms: int = 0, frames: Iterable[bytes] = ()) -> None:
        """That mode is on: these frames, over and over. Without any it goes out."""
        light = b"".join(frames)
        if light:
            self._lights()
            self.keep()
        self.mode = ms << 16 | len(light), light
        with contextlib.suppress(OSError):  # The next player begins so.
            self._send(b"M", *self.mode)

    def soften(self, decibels: int, dark: bool) -> None:
        self.softer, self.dark = decibels, dark
        with contextlib.suppress(OSError):  # Then the next one begins so.
            self._tell()

    def _tell(self) -> None:
        if (colours := self.ring()) != self.colours:
            self._send(b"C", len(colours), colours)
            self.colours = colours
        self._send(b"G", self.softer)
        self._send(b"L", not (colours and self.dark))

    def _open(self) -> None:
        super()._open()
        self.colours = b""
        if self.ring():
            self._send(b"M", *self.mode)
        self._send(b"W", 1)
        self._tell()
