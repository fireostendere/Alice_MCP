"""The satellite's player waits on its station, so her answer sounds while it is being made.

`native/voice_player.c` goes into the station's memory once per session, after the firmware and
the program have been checked against their pins, and leaves it with the session. One pinned SSH
connection then carries one utterance after another. Quasar keeps running, nothing is installed,
and neither sound nor words are kept or logged. `speech.say` keeps its own way (speech_stream.py).
"""

from __future__ import annotations

import math
import queue
import shlex
import struct
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from alice_mcp import controls
from alice_mcp.core import Controller, SafetyError, _ssh, ensure_ssh, ssh_argv
from alice_mcp.wake_stream import TMPFS

PLAYER_SHA256 = "495c0ee3773416b418bac05d2bdc0a96ce584976422d5f316fcb3341b2fa0ba0"
# The highest sample of her voice: then she is as loud as stock Alice's own phrases, -19 LUFS, at
# the same level of the station.
LOUDEST = 26000
AHEAD_S = 5.0  # So much may wait on the station: «стоп» must not wait behind more.
FRAME = 8192
OPEN_S = 15.0  # Until the station has checked and loaded the player: mostly 1 s.
LATE_S = 5.0  # A station that is silent for so long after the last sound is lost.
STUCK_S = 0.2
# The sound library, where it is not the system's own, and the player's route to the card.
OWN = {"station-mini": ("/system/vendor/quasar/libs/libasound.so.2", "own")}
NOTES = frozenset({"playing", "hushed", "louder", "quieter"})
ERRORS = frozenset({"not_owner", "runtime_tools_missing", "firmware_mismatch",
                    "quasar_not_running", "tmpfs_unavailable", "temporary_path_busy",
                    "helper_transfer_failed"})
SCRIPT = r'''OWNER_UID=0
Q=/system/vendor/quasar
LOG=/data/quasar/daemons_logs/maind.log
exec 2>/dev/null
LC_ALL=C; export LC_ALL
umask 077
firmware=$1; pin=$2; size=$3; library=$4; own=$5
blocked() { echo "failed $1"; exit 0; }
[ "$(id -u)" = "$OWNER_UID" ] || blocked not_owner
for c in awk chmod cut head kill ls mkdir pidof rm rmdir sha256sum sleep; do
    command -v "$c" >/dev/null 2>&1 || blocked runtime_tools_missing
done
[ -f "$Q/maind" ] && [ ! -L "$Q/maind" ] || blocked firmware_mismatch
[ "$(sha256sum "$Q/maind" | cut -d ' ' -f 1)" = "$firmware" ] || blocked firmware_mismatch
pidof maind >/dev/null || blocked quasar_not_running
''' + TMPFS + r'''DIR=$TMPFS/alice-mcp-voice
# Left by a host that lost its connection: there is one player on a station, and it closes the
# card itself.
old=$(ls -l /proc/[0-9]*/exe | awk -v p="$DIR/player" '$NF == p' | cut -d / -f 3)
[ -z "$old" ] || { kill $old; sleep 1; }
[ -L "$DIR" ] || rm -f "$DIR/player"
rmdir "$DIR"
mkdir "$DIR" || blocked temporary_path_busy
if (set -C; head -c "$size" > "$DIR/player") && chmod 500 "$DIR/player" &&
    [ "$(sha256sum "$DIR/player" | cut -d ' ' -f 1)" = "$pin" ]
then
    "$DIR/player" "$LOG" "$library" $own
else
    echo "failed helper_transfer_failed"
fi
rm -f "$DIR/player"; rmdir "$DIR"
'''


class Voice:
    """One station's player. Any thread may silence what another one plays."""

    def __init__(self, controller: Controller, station_id: str, player: bytes) -> None:
        self.controller, self.station_id, self.player = controller, station_id, player
        self.process: subprocess.Popen[bytes] | None = None
        self.ends: queue.SimpleQueue[str] = queue.SimpleQueue()  # How each utterance ended.
        self.lock = threading.Lock()  # A frame at a time.
        self.hush: threading.Event | None = None  # Belongs to what plays now.
        self.told: Callable[[str], None] = lambda note: None
        self.sounded = False

    def keep(self) -> None:
        """To be called now and then while nobody speaks: the player waits, or a new one does."""
        with self.controller.execution_lock(self.station_id):
            try:
                self._send(b"K")
            except OSError:
                self._open()

    def play(self, rate: int, pieces: Iterable[bytes], hush: threading.Event,
             told: Callable[[str], None]) -> dict[str, Any]:
        """Mono S16 as it comes. `told` hears «playing» when it begins to sound, and what
        Quasar's own quick words did meanwhile: «hushed» when one of them ended it, «louder» and
        «quieter» when Quasar changes the volume. Whoever sets `hush` calls `cut`, too."""
        self._permitted()
        if not 16000 <= rate <= 48000 or 48000 // math.gcd(48000, rate) > 320:
            raise SafetyError("Unknown sample rate; nothing was played")
        with self.controller.execution_lock(self.station_id):
            if self.process is None or self.process.poll() is not None:
                self._open()
            self.told, self.sounded = told, False
            with self.lock:
                self.hush = hush
            try:
                ended = self._utter(rate, pieces, hush)
            except (OSError, queue.Empty):
                ended = "lost"
            finally:
                with self.lock:
                    self.hush = None
            if ended == "lost" and self.process is not None:
                self.process.kill()
        if ended in {"done", "cut"}:
            return {"outcome": "applied", "playback_completed": ended == "done"}
        # What may have sounded is never sent again.
        return {"outcome": "unknown" if self.sounded else "blocked", "error": ended}

    def _utter(self, rate: int, pieces: Iterable[bytes], hush: threading.Event) -> str:
        with self.lock:
            if hush.is_set():
                return "cut"
            self._write(b"B", rate)
        sent, began = 0.0, time.monotonic()
        for piece in pieces:
            for at in range(0, len(piece), FRAME):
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

    def close(self) -> None:
        """The player ends with its input, and its folder on the station with the player."""
        process, self.process = self.process, None
        if process is None:
            return
        assert process.stdin is not None
        try:
            process.stdin.close()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=5)

    def _permitted(self) -> None:
        station = self.controller.station(self.station_id)
        controls._check_permission(self.controller, station, "speech.say")
        if not station.preauthorize_all_actions:
            raise SafetyError("Station has no standing authorization; nothing was played")

    def _open(self) -> None:
        self._permitted()
        self.close()
        station = self.controller.station(self.station_id)
        ssh = _ssh(station)
        library = OWN.get(station.model, ("libasound.so.2", ""))
        arguments = (station.controls["firmware_sha256"], PLAYER_SHA256, str(len(self.player)),
                     *library)
        ensure_ssh(ssh)
        self.ends = ends = queue.SimpleQueue[str]()
        reason = "lost"
        try:
            self.process = subprocess.Popen(
                ssh_argv(ssh, shlex.join(["sh", "-c", SCRIPT, "sh", *arguments])),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True)
            threading.Thread(target=self._read, args=(self.process, ends), daemon=True).start()
            assert self.process.stdin is not None
            self.process.stdin.write(self.player)
            self.process.stdin.flush()
            reason = ends.get(timeout=OPEN_S)
        except (OSError, queue.Empty):
            pass
        if reason != "ready":
            self.close()
            code = reason.removeprefix("failed ")
            raise SafetyError("The player did not start" + (f": {code}" if code in ERRORS else ""))

    def _read(self, process: subprocess.Popen[bytes], ends: queue.SimpleQueue[str]) -> None:
        assert process.stdout is not None
        while line := process.stdout.readline(256):
            word = line.decode("utf-8", "replace").strip()
            if word in NOTES:
                self.sounded = True
                self.told(word)
            else:
                ends.put(word)
        ends.put("lost")

    def _send(self, letter: bytes, number: int = 0, data: bytes = b"") -> None:
        with self.lock:
            self._write(letter, number, data)

    def _write(self, letter: bytes, number: int = 0, data: bytes = b"") -> None:
        if self.process is None or self.process.stdin is None:
            raise BrokenPipeError
        self.process.stdin.write(struct.pack("<cI", letter, number) + data)
        self.process.stdin.flush()

