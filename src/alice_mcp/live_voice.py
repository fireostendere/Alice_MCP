"""Direct Realtime sessions from the station, the way a browser talks to the model.

The host mints a one-session client secret (60 s to connect, settings bound server-side), so
the API key never leaves this PC. A pinned station client (native/live_client.c) connects to
OpenAI itself, streams the echo-cancelled `vqe_0` microphone and plays the reply through one
continuous `pcm_player --stream`. Server VAD barge-in drops queued reply audio at once. No
audio is stored anywhere; the station keeps the secret only in process memory.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice_mcp import io_channel_pilot as iop
from alice_mcp import native_transport, quasar_client, station_asr, station_assistant
from alice_mcp import wake_pilot as wp
from alice_mcp.core import Controller, SafetyError, SSHInput, _ssh, ssh_argv
from alice_mcp.wake_simulate import read_pinned

# ARM32 glibc 2.23 builds; host paths are private policy (`voice.live_player/live_client`).
PLAYER_SHA256 = "6caee5b7e86478024c8c0f5c9e1e35d6acec3fa77d00e891a64f26867810fefe"
CLIENT_SHA256 = "c05fa81b4f0cc6827288424db1cf803df6a31d7abad42560a55a159af0c6087d"
WARM_CLIENT_SHA256 = "a8eca25455a65b9406c25716cd8bbcb7b458b6c429132b33ba394c512c7aa691"
SMART_CLIENT_SHA256 = "8c58160a7bb0b537d70d97071a59c1afa2d5d668e43c20fac894f1e080713364"
FAST_LED_CLIENT_SHA256 = "5d84e74ba1c2703022a18fb38f66f8c96d9d8c931a6476b78fb65c404d7022b4"
ONESHOT_CLIENT_SHA256 = "c64164b24e1cff594426c81fc091cae68f6268e577bfc2893ff19871c75856d7"
LIMIT = 64 * 1024
SCRIPT = r"""set -u
umask 077
exec 2>/dev/null
check=$1; firmware=$2; psize=$3; ppin=$4; csize=$5; cpin=$6; root=$7; capin=$8; model=$9
shift 9; seconds=$1; idle=$2
end() { printf '{"event":"end","reason":"%s"}\n' "$1"; exit 0; }
[ "$(id -u)" = 0 ] || end not_owner
case "$model" in gpt-realtime-*) ;; *) end invalid_request;; esac
case "$psize$csize$seconds$idle" in ''|*[!0-9]*) end invalid_request;; esac
case "$root" in -|/bkupgrade/data/opt/alice-local-asr-*) ;; *) end invalid_request;; esac
DIR=$(mktemp -d /tmp/alice-mcp-live.XXXXXX) || end tmp_unavailable
trap 'rm -rf "$DIR"' EXIT
trap 'exit 0' HUP INT TERM
# bs=1: busybox head over-reads a pipe, and the secret follows these bytes on stdin.
dd bs=1 count="$psize" of="$DIR/player" 2>/dev/null
dd bs=1 count="$csize" of="$DIR/client" 2>/dev/null
[ "$(sha256sum "$DIR/player" | cut -d ' ' -f 1)" = "$ppin" ] || end pin_mismatch
[ "$(sha256sum "$DIR/client" | cut -d ' ' -f 1)" = "$cpin" ] || end pin_mismatch
[ "$root" = - ] || [ "$(sha256sum "$root/capture" | cut -d ' ' -f 1)" = "$capin" ] ||
 end pin_mismatch
# verified: the host matched the resident's firmware/boot/Quasar stamp to a full check.
[ "$check" = verified ] ||
 [ "$(sha256sum /system/vendor/quasar/maind | cut -d ' ' -f 1)" = "$firmware" ] ||
 end firmware_mismatch
pidof maind >/dev/null || end quasar_not_running
chmod 500 "$DIR/player" "$DIR/client"
set -- --player "$DIR/player" --model "$model" --max-seconds "$seconds" --idle-ms "$idle"
[ "$root" = - ] || set -- "$@" --capture "$root/capture"
LD_LIBRARY_PATH=/system/vendor/quasar/libs "$DIR/client" "$@"
"""
BLOCKED = frozenset({"not_owner", "invalid_request", "tmp_unavailable", "pin_mismatch",
                     "firmware_mismatch", "quasar_not_running", "player_unavailable",
                     "not_prepared"})
CLOUD = frozenset({"api_error", "response_failed", "connect_failed", "tls_failed",
                    "tls_unavailable", "ca_unavailable", "handshake_rejected"})
# Everything the fixed scripts and native/live_client.c can report; the rest is "unknown".
REASONS = BLOCKED | CLOUD | frozenset({
    "idle", "deadline", "stopped", "failed", "player_failed", "output_limit",
    "unexpected_warm_event", "invalid_control", "wake_failed", "wake_unverified"})
STANDBY_SECONDS = 3540  # The detector's one-hour audio bound includes capture restarts.
KILL_MARGIN = 30.0  # Host kill after a session's own bound: a stuck remote holds no lock.


def load_client(path: Path) -> tuple[bytes, str]:
    """Exact reviewed builds; older deployments retain their existing protocol."""
    try:
        with path.open("rb") as source:
            data = source.read(LIMIT + 1)
        pin = hashlib.sha256(data).hexdigest()
        if len(data) > LIMIT or pin not in {
                CLIENT_SHA256, WARM_CLIENT_SHA256, SMART_CLIENT_SHA256, FAST_LED_CLIENT_SHA256,
                ONESHOT_CLIENT_SHA256}:
            raise ValueError
        return data, pin
    except (ValueError, OSError):
        raise SafetyError("Live client is not a reviewed pinned build") from None


def _stamp(controller: Controller, station: Any) -> str:
    """The resident's firmware/boot/Quasar stamp, or "-" so the station hashes fully.

    The resident serves one call at a time and the ring's wake check may hold it. This
    read-only query is safely retried; the stamp only lets the station skip a hash.
    """
    for _ in range(10 if station.native_mcp else 0):
        try:
            return native_transport._state(controller, station, "led.show")
        except SafetyError as error:
            if "state unavailable" in str(error):
                break  # The resident is not running (e.g. after a reboot): no point waiting.
            time.sleep(0.15)
    return "-"


def mint(key: str, session: dict[str, Any], timeout: float, ttl: int = 60) -> str:
    import httpx

    response = httpx.post("https://api.openai.com/v1/realtime/client_secrets",
                          headers={"Authorization": f"Bearer {key}"}, trust_env=False,
                          json={"expires_after": {"anchor": "created_at", "seconds": ttl},
                                "session": session}, timeout=timeout)
    response.raise_for_status()
    secret = response.json()["value"]
    if not (isinstance(secret, str) and secret.startswith("ek_") and len(secret) <= 4096
            and all("!" <= c <= "~" for c in secret)):
        raise ValueError("invalid client secret")
    return secret


def run(controller: Controller, station_id: str, key: str, session: dict[str, Any],
        text: str, *, listen: bool, deadline: float, cancel: threading.Event,
        on_event: Callable[[dict[str, Any]], None] = lambda _: None,
        minter: Callable[[str, dict[str, Any], float], str] = mint,
        popen: Callable[..., Any] = subprocess.Popen,
        tool: Callable[[str, dict[str, Any]], str] | None = None) -> dict[str, Any]:
    """One station-side session; returns its end event. `cancel` stops it at once.

    The model's function calls arrive as `tool` events; `tool(name, arguments)` runs them
    on this PC and its text goes back as the call's output. Every call gets an answer.
    """
    started = time.monotonic()
    timing: dict[str, int] = {}
    station = controller.station(station_id)
    if listen:
        iop._permitted(controller, station)
    else:  # Speak-only: the permission its preview checked; approval is the caller's.
        from alice_mcp import controls

        controls._check_permission(controller, station, "speech.openai")
    voice = station.controls["voice"]
    player = read_pinned(Path(voice["live_player"]), PLAYER_SHA256, LIMIT)
    client, client_pin = load_client(Path(voice["live_client"]))
    stamp = _stamp(controller, station)
    verified = stamp != "-" and quasar_client._verified.get(station.id) == stamp
    timing["prepared"] = round((time.monotonic() - started) * 1000)
    seconds = min(900, int(deadline - time.monotonic()))
    if seconds < 1:
        raise SafetyError("deadline_exceeded")
    command, source = quasar_client._loader(SCRIPT, (
        "verified" if verified else "full", station.controls["firmware_sha256"],
        str(len(player)), PLAYER_SHA256, str(len(client)), client_pin,
        voice["asr_directory"] if listen else "-", station_asr.MANIFEST["capture"],
        session["model"], str(seconds), "7000" if listen else "200"))
    launch = SSHInput(command, source + player + client)
    end: dict[str, Any] = {"event": "end", "reason": "unknown"}
    connected = False
    with popen(ssh_argv(_ssh(station), launch), stdin=subprocess.PIPE,
               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        timer = threading.Timer(seconds + KILL_MARGIN, process.kill)
        timer.daemon = True
        timer.start()
        try:
            # The station checks pins and firmware while this PC mints the secret.
            # SSH that ended first (station off) breaks these writes: the client refuses
            # a secret or opening line without its newline, so nothing was spoken.
            try:
                process.stdin.write(launch.data)
                process.stdin.flush()
                try:
                    secret = minter(key, session,
                                    max(1.0, min(15.0, deadline - time.monotonic())))
                except Exception:
                    raise SafetyError("api_error") from None
                process.stdin.write(secret.encode() + b"\n" + " ".join(text.split()).encode()
                                    + b"\n")
                process.stdin.flush()
            except OSError:
                raise SafetyError("live_unavailable") from None
            del secret
            timing["dispatched"] = round((time.monotonic() - started) * 1000)
            lock = threading.Lock()

            def send(line: bytes) -> None:
                with lock, contextlib.suppress(OSError, ValueError):
                    process.stdin.write(line)
                    process.stdin.flush()

            def stopper() -> None:
                while process.poll() is None:
                    if cancel.wait(0.05):
                        send(b"stop\n")
                        return

            threading.Thread(target=stopper, name="alice-live-stop", daemon=True).start()
            for raw in iter(lambda: process.stdout.readline(8192), b""):
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if type(event) is not dict or not isinstance(event.get("event"), str):
                    continue
                if event["event"] == "end":
                    end = event
                    break
                connected = connected or event["event"] == "connected"
                if event["event"] in {"connected", "first_audio"}:
                    timing.setdefault(event["event"], round((time.monotonic() - started) * 1000))
                if event["event"] == "tool":
                    threading.Thread(target=_answer, args=(send, event.get("message"), tool,
                                                           b"stop\n"),
                                     name="alice-live-tool", daemon=True).start()
                on_event(event)
        finally:
            timer.cancel()
            with contextlib.suppress(OSError, ValueError):
                process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
    if connected and stamp != "-":
        quasar_client._verified[station.id] = stamp  # The station's full check passed.
    timing["total"] = round((time.monotonic() - started) * 1000)
    return {**_outcome(end, cancel), "speech_runtime": {
        "transport": "cold", "secret_source": "minted", "timing_ms": timing}}


def _answer(send: Callable[[bytes], None], message: Any,
            tool: Callable[[str, dict[str, Any]], str] | None, abort: bytes) -> None:
    """Every function call gets an output line; an unanswerable one ends the session."""
    call = message if type(message) is dict else {}
    call_id, name, raw = call.get("call_id"), call.get("name"), call.get("arguments")
    if not (isinstance(call_id, str) and 0 < len(call_id) <= 128):
        send(abort)
        return
    try:
        arguments = json.loads(raw) if isinstance(raw, str) and len(raw) <= 4096 else 0
        if tool is None or not isinstance(name, str) or type(arguments) is not dict:
            raise ValueError
        output = str(tool(name, arguments))[:4000]
    except Exception:
        output = "Инструмент сейчас недоступен."
    send(b"tool " + json.dumps({"type": "conversation.item.create", "item": {
        "type": "function_call_output", "call_id": call_id, "output": output}},
        ensure_ascii=False, separators=(",", ":")).encode() + b"\n")


def _reason(value: Any) -> str:
    return value if isinstance(value, str) and value in REASONS else "unknown"


def _outcome(end: dict[str, Any], cancel: threading.Event) -> dict[str, Any]:
    """Station lines are untrusted: fixed reasons and typed fields only reach the result."""
    reason = _reason(end.get("reason"))
    raw: dict[str, Any] = end["player"] if type(end.get("player")) is dict else {}
    report: dict[str, Any] = {
        k: raw[k] for k in ("frames_written", "flushes", "underruns_recovered")
        if type(raw.get(k)) is int and raw[k] >= 0}
    if isinstance(raw.get("outcome"), str) and raw["outcome"] in {
            "complete", "unknown", "blocked"}:
        report["outcome"] = raw["outcome"]
    if type(raw.get("cleanup_verified")) is bool:
        report["cleanup_verified"] = raw["cleanup_verified"]
    barge_ins = end.get("barge_ins")
    finished = reason in {"idle", "deadline"} or reason == "stopped" and cancel.is_set()
    outcome = ("blocked" if reason in BLOCKED else "cloud_failed" if reason in CLOUD
               else "complete" if finished and report.get("outcome") == "complete"
               else "unknown")  # Playback may have happened: never retried.
    mic: dict[str, Any] = end["mic"] if type(end.get("mic")) is dict else {}
    return {"outcome": outcome, "reason": reason,
            "barge_ins": barge_ins if type(barge_ins) is int and barge_ins >= 0 else 0,
            "mic": {k: mic[k] for k in ("buffered_ms", "sent_ms", "peak", "sent_peak",
                                        "mean_square")
                    if type(mic.get(k)) is int},
            "player": report}


STANDBY_SCRIPT = r"""set -u
umask 077
exec 2>/dev/null
check=$1; firmware=$2; psize=$3; ppin=$4; csize=$5; cpin=$6; root=$7; capin=$8; detpin=$9
shift 9; seconds=$1
end() { printf '{"event":"end","reason":"%s"}\n' "$1"; exit 0; }
[ "$(id -u)" = 0 ] || end not_owner
case "$psize$csize$seconds" in ''|*[!0-9]*) end invalid_request;; esac
case "$root" in /bkupgrade/data/opt/alice-local-asr-*) ;; *) end invalid_request;; esac
DIR=$(mktemp -d /tmp/alice-mcp-live.XXXXXX) || end tmp_unavailable
trap 'rm -rf "$DIR"' EXIT
trap 'exit 0' HUP INT TERM
# bs=1: busybox head over-reads a pipe, and the secret follows these bytes on stdin.
dd bs=1 count="$psize" of="$DIR/player" 2>/dev/null
dd bs=1 count="$csize" of="$DIR/client" 2>/dev/null
[ "$(sha256sum "$DIR/player" | cut -d ' ' -f 1)" = "$ppin" ] || end pin_mismatch
[ "$(sha256sum "$DIR/client" | cut -d ' ' -f 1)" = "$cpin" ] || end pin_mismatch
[ "$(sha256sum "$root/capture" | cut -d ' ' -f 1)" = "$capin" ] || end pin_mismatch
[ "$(sha256sum "$root/wake-detector" | cut -d ' ' -f 1)" = "$detpin" ] || end pin_mismatch
# verified: the host matched the resident's firmware/boot/Quasar stamp to a full check.
[ "$check" = verified ] ||
 [ "$(sha256sum /system/vendor/quasar/maind | cut -d ' ' -f 1)" = "$firmware" ] ||
 end firmware_mismatch
pidof maind >/dev/null || end quasar_not_running
chmod 500 "$DIR/player" "$DIR/client"
set -- --player "$DIR/player" --max-seconds "$seconds" --idle-ms 7000 \
 --capture "$root/capture" --wake-detector "$root/wake-detector"
LD_LIBRARY_PATH=/system/vendor/quasar/libs "$DIR/client" "$@"
"""


# The running standby per station, so speech.openai can reuse its warm process.
ACTIVE: dict[str, Standby] = {}


class Standby:
    """The station listener: microWakeWord there, then one direct session per wake.

    One station process captures `vqe_0` once, feeds the pinned wake detector and keeps
    eight seconds in RAM, so the command said right after «компьютер» reaches the model
    from the wake word on while the session connects. Microphone audio stays local before
    this PC answers a wake. Idle TTS preparation is text-only. Detector lines stay untrusted.
    """

    def __init__(self, controller: Controller, station_id: str, key: str,
                 sink: Callable[[dict[str, Any]], None], stop: threading.Event, *,
                 popen: Callable[..., Any] = subprocess.Popen,
                 minter: Callable[..., str] = mint) -> None:
        self.controller, self.station_id, self.key = controller, station_id, key
        self.sink, self.stop, self.popen, self.minter = sink, stop, popen, minter
        self.process: Any = None
        self.events: queue.Queue[dict[str, Any]] | None = None
        self.lock = threading.Lock()
        self.busy = threading.Lock()  # Held for the one session the standby runs at a time.
        # Legacy clients keep a spare secret; the new pinned build prepares the socket itself.
        self.spare: tuple[str, float] | None = None
        self.spare_used = threading.Event()
        self.connected = False
        self.warm_supported = False
        self.command_supported = False
        self.warm_until = 0.0
        self.preparing_at: float | None = None
        self.warm_retry_at = 0.0
        self.launched_station: Any = None
        self.session_cancel: threading.Event | None = None
        self.weather_at = 0.0
        self.news_at = 0.0

    def send(self, line: bytes) -> None:
        with self.lock, contextlib.suppress(OSError, ValueError, AttributeError):
            self.process.stdin.write(line)
            self.process.stdin.flush()

    def run(self) -> dict[str, Any]:
        """One bounded (< 1 h) station listener; returns how it ended."""
        station = self.controller.station(self.station_id)
        iop._permitted(self.controller, station)
        voice = station.controls["voice"]
        player = read_pinned(Path(voice["live_player"]), PLAYER_SHA256, LIMIT)
        client, client_pin = load_client(Path(voice["live_client"]))
        self.warm_supported = client_pin in {
            WARM_CLIENT_SHA256, SMART_CLIENT_SHA256, FAST_LED_CLIENT_SHA256, ONESHOT_CLIENT_SHA256}
        self.command_supported = client_pin == ONESHOT_CLIENT_SHA256
        self.launched_station = station
        stamp = _stamp(self.controller, station)
        verified = stamp != "-" and quasar_client._verified.get(station.id) == stamp
        command, source = quasar_client._loader(STANDBY_SCRIPT, (
            "verified" if verified else "full", station.controls["firmware_sha256"],
            str(len(player)), PLAYER_SHA256, str(len(client)), client_pin,
            voice["asr_directory"], station_asr.MANIFEST["capture"], wp.FT_DETECTOR_SHA256,
            str(STANDBY_SECONDS)))
        launch = SSHInput(command, source + player + client)
        wakes = station_asr.WakeEvents()
        end: dict[str, Any] = {"reason": "unknown"}
        with self.popen(ssh_argv(_ssh(station), launch), stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            timer = threading.Timer(STANDBY_SECONDS + KILL_MARGIN, process.kill)
            timer.daemon = True
            timer.start()
            try:
                process.stdin.write(launch.data)
                process.stdin.flush()
                self.process = process
                ACTIVE[station.id] = self

                def stopper() -> None:
                    while process.poll() is None and not self.stop.wait(0.2):
                        pass
                    self.send(b"stop\n")

                threading.Thread(target=stopper, name="alice-live-standby", daemon=True).start()
                threading.Thread(target=self._keep_spare, args=(process,),
                                 name="alice-live-spare", daemon=True).start()
                for raw in iter(lambda: process.stdout.readline(16384), b""):
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        continue
                    if type(event) is not dict or not isinstance(event.get("event"), str):
                        continue
                    if event["event"] == "end":
                        end = event
                        break
                    if event["event"] == "prepared":
                        if self.preparing_at is not None:
                            self.warm_until = self.preparing_at + 100  # Native bound is 120 s.
                            self.preparing_at = None
                        continue
                    if event["event"] == "prepare_end":
                        self.warm_until, self.preparing_at = 0.0, None
                        self.warm_retry_at = time.monotonic() + (
                            0 if event.get("reason") in {"deadline", "replaced"} else 30)
                        continue
                    if event["event"] == "detector":
                        try:
                            wake = wakes.accept(json.dumps(event.get("line")).encode())
                        except SafetyError:
                            end = {"reason": "wake_unverified"}
                            self.send(b"stop\n")
                            continue
                        if wakes.events[-1]["event"] == "ready" and len(wakes.events) == 1:
                            self.sink({"event": "ready", "wake_source": "station_mww"})
                        if wake is not None:
                            self.sink(wake)
                        continue
                    events = self.events
                    if events is not None:
                        events.put(event)
            finally:
                timer.cancel()
                self.process = None
                self.warm_until, self.preparing_at = 0.0, None
                if ACTIVE.get(station.id) is self:
                    del ACTIVE[station.id]
                with contextlib.suppress(OSError, ValueError):
                    process.stdin.close()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
        if self.connected and stamp != "-":
            quasar_client._verified[station.id] = stamp
        reason = end.get("reason")
        done = reason == "deadline" or reason == "stopped" and self.stop.is_set()
        return {"outcome": "complete" if done else "unknown", "reason": _reason(reason)}

    def session(self, session: dict[str, Any], text: str, *, listen: bool, deadline: float,
                cancel: threading.Event,
                on_event: Callable[[dict[str, Any]], None] = lambda _: None,
                tool: Callable[[str, dict[str, Any]], str] | None = None,
                one_shot: bool = False) -> dict[str, Any]:
        """RealtimeTurn's `direct`: the standby connects and hears the owner from the wake."""
        if not listen or one_shot and not self.command_supported:
            raise SafetyError("live_unavailable")
        return self._run_session("ask" if one_shot else "session", session, "", deadline,
                                 cancel, on_event, tool)

    def _keep_spare(self, process: Any) -> None:
        """One idle text-only connection, or a spare secret for the old pinned client."""
        from alice_mcp import realtime_voice as rv

        while self.process is process and not self.stop.is_set():
            now = time.monotonic()
            if self.command_supported and not self.busy.locked() and now >= self.weather_at:
                result = station_assistant.weather(timeout=5, refresh=True)
                self.weather_at = now + (300 if result["source"] == "open_meteo" else 30)
            if self.command_supported and not self.busy.locked() and now >= self.news_at:
                result = station_assistant.news(timeout=5, refresh=True)
                self.news_at = now + (300 if result["source"] == "bbc_rss" else 30)
            if self.warm_supported:
                self._prepare_speech()
                self.stop.wait(0.5)
                continue
            spare = self.spare
            if spare is None or time.monotonic() - spare[1] > 480:
                try:
                    self.spare = (self.minter(self.key, rv.speak_session(), 15, 600),
                                  time.monotonic())
                except Exception:
                    self.spare = None  # A say mints on demand instead.
                    self.stop.wait(30)
                    continue
            self.spare_used.wait(5)
            self.spare_used.clear()

    def _prepare_speech(self) -> None:
        """Prepare at most one text-only socket; no text, player or microphone is dispatched."""
        from alice_mcp import controls
        from alice_mcp import realtime_voice as rv

        now = time.monotonic()
        if self.warm_until or now < self.warm_retry_at or self.busy.locked():
            return
        if self.preparing_at is not None:
            if now - self.preparing_at > 15 and self.busy.acquire(blocking=False):
                try:
                    if self.preparing_at is not None:
                        self.send(b"cancel\n")
                        self.preparing_at = None
                        self.warm_retry_at = now + 30
                finally:
                    self.busy.release()
            return
        try:
            station = self.controller.station(self.station_id)
            controls._check_permission(self.controller, station, "speech.openai")
            if station != self.launched_station or not station.preauthorize_all_actions:
                raise SafetyError("Speech preparation policy changed")
            secret = self.minter(self.key, rv.speak_session(), 10)
            if not self.busy.acquire(blocking=False):
                return  # A foreground command wins; this unused secret is never sent.
            try:
                fresh = self.controller.station(self.station_id)
                controls._check_permission(self.controller, fresh, "speech.openai")
                if fresh != station or self.stop.is_set() or self.process is None:
                    return
                self.preparing_at = time.monotonic()
                self.send(f"prepare {rv.TTS_MODEL} 120 {secret}\n".encode())
            finally:
                self.busy.release()
        except Exception:
            self.warm_retry_at = time.monotonic() + 30

    def say(self, text: str, *, deadline: float, cancel: threading.Event) -> dict[str, Any]:
        """speech.openai through the running standby: no SSH launch, firmware hash or mic."""
        from alice_mcp import realtime_voice as rv

        return self._run_session("say", rv.speak_session(), " " + " ".join(text.split()),
                                 deadline, cancel, lambda _: None, None)

    def interrupt(self) -> None:
        """Stop only this process's active turn, including speech requested from chat."""
        cancel = self.session_cancel
        if cancel is not None:
            cancel.set()

    def _run_session(self, verb: str, session: dict[str, Any], text: str, deadline: float,
                     cancel: threading.Event, on_event: Callable[[dict[str, Any]], None],
                     tool: Callable[[str, dict[str, Any]], str] | None) -> dict[str, Any]:
        started = time.monotonic()
        timing: dict[str, int] = {}
        secret_source = "minted"
        process = self.process
        seconds = min(900, int(deadline - time.monotonic()))
        if process is None or process.poll() is not None:
            raise SafetyError("live_unavailable")
        if seconds < 1:
            raise SafetyError("deadline_exceeded")
        if not self.busy.acquire(blocking=False):
            raise SafetyError("live_busy")  # One station session at a time: never overlap.
        self.session_cancel = cancel
        events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.events = events
        end: dict[str, Any] = {"reason": "unknown"}
        continued = False

        def current() -> bool:
            return (self.events is events and self.session_cancel is cancel
                    and self.process is process and not cancel.is_set())

        def send_current(line: bytes) -> None:
            nonlocal continued
            with self.lock:
                continuing = line.startswith(b"continue ")
                if not current() or continuing and continued:
                    return
                if continuing:
                    continued = True  # A transition is sent once, never retried.
                with contextlib.suppress(OSError, ValueError, AttributeError):
                    process.stdin.write(line)
                    process.stdin.flush()

        def call_current(name: str, arguments: dict[str, Any]) -> str:
            with self.lock:
                if not current() or tool is None:
                    raise SafetyError("live_unavailable")
            output = tool(name, arguments)
            if verb == "ask" and name == "start_conversation" and not arguments:
                config = json.dumps(session, ensure_ascii=False, separators=(",", ":"))
                send_current(b"continue " + config.encode() + b"\n")
            return output

        try:
            warm = verb in {"say", "ask"} and time.monotonic() < self.warm_until
            self.warm_until, self.preparing_at = 0.0, None
            if (self.warm_supported
                    and self.controller.station(self.station_id) != self.launched_station):
                raise SafetyError("live_unavailable")
            try:
                spare, self.spare = (self.spare, None) if verb == "say" else (None, self.spare)
                if warm:
                    secret_source = "preconnected"
                    secret = ""
                elif spare is not None and time.monotonic() - spare[1] < 540:
                    secret = spare[0]
                    secret_source = "spare"
                    self.spare_used.set()  # Mint the next one in the background.
                else:
                    secret = self.minter(self.key, session,
                                         max(1.0, min(15.0, deadline - time.monotonic())))
            except Exception:
                raise SafetyError("api_error") from None
            if cancel.is_set():
                return {"outcome": "blocked", "reason": "cancelled_before_dispatch",
                        "player": {}, "interrupted": True}
            if warm and verb == "ask":
                config = json.dumps(session, ensure_ascii=False, separators=(",", ":"))
                self.send(f"askwarm {min(seconds, 180)} {config}\n".encode())
            else:
                self.send((f"speak {min(seconds, 180)}{text}\n" if warm else
                           f"{verb} {session['model']} {seconds} {secret}{text}\n").encode())
            del secret
            timing["dispatched"] = round((time.monotonic() - started) * 1000)
            cancelled = False
            limit = time.monotonic() + seconds + KILL_MARGIN
            while True:
                if time.monotonic() >= limit:
                    # Past the session's own bound: end the stuck transport so no late
                    # end reaches a later session. The outcome stays unknown, no retry.
                    process.kill()
                    break
                if cancel.is_set() and not cancelled:
                    self.send(b"cancel\n")
                    cancelled = True
                try:
                    event = events.get(timeout=0.05)
                except queue.Empty:
                    if self.process is not process:
                        break  # The standby ended mid-session.
                    continue
                if event["event"] == "session_end":
                    end = event
                    break
                self.connected = self.connected or event["event"] == "connected"
                if event["event"] in {"connected", "first_audio"}:
                    timing.setdefault(event["event"], round((time.monotonic() - started) * 1000))
                if event["event"] == "tool":
                    threading.Thread(target=_answer, args=(send_current, event.get("message"),
                                                           call_current,
                                                            b"cancel\n"),
                                     name="alice-live-tool", daemon=True).start()
                on_event(event)
        finally:
            with self.lock:
                self.events = None
                self.session_cancel = None
            self.busy.release()
        timing["total"] = round((time.monotonic() - started) * 1000)
        result = _outcome(end, cancel)
        return {**result, "speech_runtime": {
            "transport": "standby", "secret_source": secret_source, "timing_ms": timing},
            "interrupted": result["outcome"] == "complete"
            and cancel.is_set() and end.get("reason") == "stopped"}


def invoke(controller: Controller, station: Any, request: dict[str, Any]) -> dict[str, Any]:
    """controls.invoke for speech.openai: preview binds the pinned builds, apply speaks once."""
    from alice_mcp import realtime_voice as rv

    voice = station.controls["voice"]
    key = rv.api_key()
    try:
        if not key:
            raise ValueError
        read_pinned(Path(voice["live_player"]), PLAYER_SHA256, LIMIT)
        _, client_pin = load_client(Path(voice["live_client"]))
    except (ValueError, OSError, KeyError):
        raise SafetyError("Live voice key or pinned builds unavailable") from None
    state = hashlib.sha256(repr((station.controls["firmware_sha256"], voice["live_player"],
                                  voice["live_client"], PLAYER_SHA256, client_pin)).encode())
    if request["mode"] == "inspect":
        return {"outcome": "ready", "state_sha256": state.hexdigest()}
    if request.get("expected_sha256") != state.hexdigest():
        return {"outcome": "blocked", "error_code": "preview_state_changed"}
    standby, deadline = ACTIVE.get(station.id), time.monotonic() + 180
    try:
        result = (standby.say(request["params"]["text"], deadline=deadline,
                              cancel=threading.Event()) if standby is not None else
                  run(controller, station.id, key, rv.speak_session(),
                      request["params"]["text"], listen=False, deadline=deadline,
                      cancel=threading.Event()))
    except SafetyError as error:  # Busy or gone before anything was sent: nothing spoken.
        return {"outcome": "blocked", "error_code": str(error)}
    # A cloud failure may follow partial speech, so only a clean end counts as applied.
    return {"outcome": "cancelled" if result.get("interrupted") else {
        "complete": "applied", "blocked": "blocked"}.get(result["outcome"], "unknown"),
            "reason": result["reason"], "playback": result["player"],
            "speech_runtime": result.get("speech_runtime", {})}
