"""Host-synthesized speech streamed over SSH to the firmware player; synthetic only."""

import hashlib
import io
import json
import os
import threading
import time
import wave
from array import array
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import controls, core, local_tts, models, pcm_pilot, speech_stream
from alice_mcp import device_runtime as rt
from alice_mcp.core import Controller, SafetyError, SSHInput, SSHStream

READY = '{"outcome":"ready","state_sha256":"' + "b" * 64 + '"}\n'
PLAYED = '{"outcome":"played","player_exit":0,"quasar_running":true}\n'
CHANGED = '{"outcome":"blocked","error_code":"preview_state_changed"}\n'
SAY = {"command": ["/PRIVATE/say"]}


def _wav(seconds: int = 1) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(22050)
        audio.writeframes(b"\x01\x00" * 22050 * seconds)
    return stream.getvalue()


def _controller(tmp_path: Path, runner: Any, model: str = "station-lite",
                **extra: Any) -> Controller:
    key, hosts = tmp_path / "identity", tmp_path / "hosts"
    key.touch(mode=0o600)
    hosts.touch()
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps({"stations": [{
        "id": "desk", "model": model, "host": "station.invalid", "port": 2222, "user": "root",
        "identity_file": str(key), "known_hosts_file": str(hosts),
        "preauthorize_all_actions": True,
        "controls": {"firmware_sha256": "a" * 64, "local_tts": SAY, **extra},
    }]}))
    path.chmod(0o600)
    return Controller(path, writes=True, runner=runner)


def _here(monkeypatch: Any, quasar: Path, *changes: tuple[str, str]) -> None:
    """The station script on this PC, over the real transport with a shell in place of ssh."""
    source = speech_stream.SCRIPT
    # Only the synthetic fixture changes paths/checks; production exposes no source argument.
    for old, new in (("OWNER_UID=0", f"OWNER_UID={os.getuid()}"),
                     ("Q=/system/vendor/quasar", f"Q={quasar}"),
                     ("pidof maind >/dev/null", "true"), *changes):
        assert old in source
        source = source.replace(old, new)
    monkeypatch.setattr(speech_stream, "SCRIPT", source)
    monkeypatch.setattr(core, "ensure_ssh", lambda station: None)
    monkeypatch.setattr(core, "ssh_argv", lambda station, command: ["sh", "-c", command.command])


def _run(*args: str, audio: bytes = b"") -> dict[str, Any]:
    station: Any = None
    return dict(json.loads(core.run_ssh(station, speech_stream._launch(*args, audio=audio))))


def _say(controller: Controller) -> dict[str, Any]:
    plan = controls.preview(controller, "desk", "speech.say", {"text": "synthetic words"})
    assert "own synthesizer" in plan["impact"] and "Yandex" not in plan["impact"]
    return controller.execute_plan(controller.take_plan(plan["plan_id"], plan["expected_sha256"]))


@pytest.mark.parametrize("played,outcome", [
    ('{"outcome":"played","player_exit":0,"quasar_running":true}', "applied"),
    ('{"outcome":"played","player_exit":137,"quasar_running":true}', "unknown"),
    ('{"outcome":"blocked","error_code":"preview_state_changed"}', "blocked"),
    ('{"outcome":"played","player_exit":0,"quasar_running":true,"x":"PRIVATE"}', "unknown"),
    ("PRIVATE noise", "unknown")])
def test_speech_say_without_an_agent_streams_host_audio_to_the_firmware_player(
    tmp_path: Path, monkeypatch: Any, played: str, outcome: str,
) -> None:
    audio = _wav()
    monkeypatch.setattr(local_tts, "command_wav", lambda text, command: audio)
    seen: list[Any] = []

    def runner(station: Any, command: Any) -> str:
        seen.append(command)
        return played + "\n" if command.data else READY

    result = _say(_controller(tmp_path, runner))
    assert result["outcome"] == outcome and result["do_not_retry"]
    assert "PRIVATE" not in str(result)
    assert result.get("playback_completed", False) == (outcome == "applied")
    # Preview and revalidation carry no audio; only the apply call streams it.
    assert [type(c) for c in seen] == [SSHStream] * 3
    assert [c.data for c in seen] == [b"", b"", audio]
    assert all("synthetic words" not in c.command and len(c.command) <= 4096 for c in seen)


def test_failed_synthesis_sends_nothing_and_names_only_the_fixed_reason(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    def fail(text: str, command: list[str]) -> bytes:
        raise local_tts.SpeechCommandError("TTS command failed")

    monkeypatch.setattr(local_tts, "command_wav", fail)
    seen: list[Any] = []

    def runner(station: Any, command: Any) -> str:
        seen.append(command)
        return READY

    result = _say(_controller(tmp_path, runner))
    assert result["outcome"] == "blocked" and "TTS command failed" in result["error"]
    assert [c.data for c in seen] == [b"", b""]


def test_stream_bound_is_one_canonical_utterance_and_helpers_keep_theirs() -> None:
    SSHStream("true", bytes(1920044))
    for kind, size in ((SSHStream, 1920045), (SSHInput, 192 * 1024 + 1)):
        with pytest.raises(SafetyError):
            kind("true", bytes(size))


def test_any_buildroot_speaker_takes_local_tts_and_the_matrix_says_generic(
    tmp_path: Path,
) -> None:
    policy = {"firmware_sha256": "a" * 64, "local_tts": SAY}
    for model in ("station-lite", "station-mini2", "station-2", "station-street"):
        assert rt.validate_parameters("speech.say", {"text": "x"}, policy, model)
        assert models.actions(model)["speech.say"] == "generic"
        with pytest.raises(ValueError):  # Without host synthesis there is nothing to call.
            rt.validate_parameters("speech.say", {"text": "x"}, {"tts_client": {}}, model)
    assert models.actions("station-mini")["speech.say"] == "adapter"
    assert models.actions("yandex-hub")["speech.say"] == "none"
    assert models.actions("station-max")["speech.say"] == "none"
    with pytest.raises(SafetyError):  # Android: no write path at all.
        _say(_controller(tmp_path, lambda station, command: READY, "station-max"))


def test_local_media_still_needs_the_resident_agent(tmp_path: Path) -> None:
    controller = _controller(tmp_path, lambda station, command: READY, local_media={
        "chime": {"file": "/PRIVATE/chime.wav", "sha256": "c" * 64}})
    with pytest.raises(SafetyError):
        controller.station("desk")


def test_station_script_binds_firmware_and_state_and_feeds_only_the_player(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    quasar = tmp_path / "quasar"
    quasar.mkdir()
    player = quasar / "maind"
    # It still plays for a moment after the last of the audio has come.
    player.write_text('#!/bin/sh\n# --gst-launch\necho "$@" > "$0.args"\ncat > "$0.heard"\n'
                      'sleep 0.3\nexit "$(cat "$0.code")"\n')
    player.chmod(0o700)
    (quasar / "maind.code").write_text("0")
    _here(monkeypatch, quasar)
    firmware = hashlib.sha256(player.read_bytes()).hexdigest()

    def run(mode: str, expected: str = "", digest: str = firmware,
            audio: bytes = b"") -> dict[str, Any]:
        return _run(mode, digest, "c" * 64, expected, audio=audio)

    assert run("inspect", digest="d" * 64) == {
        "outcome": "blocked", "error_code": "firmware_mismatch"}
    state = run("inspect")["state_sha256"]
    assert run("apply", "e" * 64, audio=_wav())["error_code"] == "preview_state_changed"
    assert not (quasar / "maind.heard").exists()
    assert run("apply", state, audio=_wav()) == {
        "outcome": "played", "player_exit": 0, "quasar_running": True}
    assert (quasar / "maind.heard").read_bytes() == _wav()
    assert (quasar / "maind.args").read_text() == (
        "--gst-launch fdsrc fd=0 ! queue2 max-size-bytes=2000000 max-size-buffers=0 "
        "max-size-time=0 ! decodebin ! audioconvert ! audioresample ! alsasink device=default\n")
    (quasar / "maind.code").write_text("3")
    assert run("apply", state, audio=_wav())["player_exit"] == 3


def test_firmware_without_that_player_uses_the_agents_reviewed_one_or_says_so(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    quasar, own = tmp_path / "quasar", tmp_path / "pcm-player"
    quasar.mkdir()
    (quasar / "maind").write_text('#!/bin/sh\necho "Usage" > "$0.args"\nexit 1\n')
    own.write_text('#!/bin/sh\necho "$@" > "$0.args"\ncat > "$0.heard"\n')
    for program in (quasar / "maind", own):
        program.chmod(0o700)
    firmware, pin = (hashlib.sha256(f.read_bytes()).hexdigest() for f in (quasar / "maind", own))
    _here(monkeypatch, quasar, (speech_stream.PLAYER, str(own)), (pcm_pilot.PLAYER_SHA256, pin))

    def run(mode: str, expected: str = "", audio: bytes = b"") -> dict[str, Any]:
        return _run(mode, firmware, "c" * 64, expected, audio=audio)

    state = run("inspect")["state_sha256"]
    assert run("apply", state, _wav()) == {
        "outcome": "played", "player_exit": 0, "quasar_running": True}
    assert (tmp_path / "pcm-player.heard").read_bytes() == _wav()
    assert (tmp_path / "pcm-player.args").read_text() == "--play\n"
    # No player at all, or one nobody reviewed: said before any sound is sent.
    missing = {"outcome": "blocked", "error_code": "player_missing"}
    own.write_text(own.read_text() + "# changed\n")
    assert run("inspect") == missing == speech_stream._result(json.dumps(missing))
    own.unlink()
    assert run("inspect") == missing and not (quasar / "maind.args").exists()


def test_a_stopped_sound_ends_at_once_with_its_player_and_a_known_outcome(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    player, stop = tmp_path / "maind", threading.Event()
    player.write_text('#!/bin/sh\n# --gst-launch\ncat > "$0.heard"\necho $$ > "$0.pid"\n'
                      'echo > "$0.plays"\nexec sleep 20\n')
    player.chmod(0o700)
    _here(monkeypatch, tmp_path)
    monkeypatch.setattr(speech_stream, "_ready", {})
    controller = _controller(tmp_path, core.run_ssh,
                             firmware_sha256=hashlib.sha256(player.read_bytes()).hexdigest())
    silenced = {"outcome": "applied", "playback_completed": False, "quasar_running": True,
                "tts_backend": "host_stream"}
    heard, audio = tmp_path / "maind.heard", _wav(10)  # Far more than fits into the pipes.

    def hush() -> None:
        while not (tmp_path / "maind.plays").exists():
            time.sleep(0.01)
        stop.set()

    threading.Thread(target=hush, daemon=True).start()
    began = time.monotonic()
    assert speech_stream.play(controller, "desk", audio, stop) == silenced
    assert time.monotonic() - began < 5 and heard.read_bytes() == audio
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "maind.pid").read_text()), 0)
    heard.unlink()
    assert speech_stream.play(controller, "desk", audio, stop) == silenced
    assert not heard.exists() or heard.read_bytes() == b""  # Nothing was sent any more.


def test_a_killed_player_leaves_no_sound_channel_that_the_next_sound_would_hang_in(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    player, table, stop = tmp_path / "maind", tmp_path / "shm", threading.Event()
    player.write_text('#!/bin/sh\n# --gst-launch\ncat > /dev/null\nexec sleep 20\n')
    (tmp_path / "ipcrm").write_text('#!/bin/sh\necho "$@" >> "$0.d"\n')
    for program in (player, tmp_path / "ipcrm"):
        program.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    _here(monkeypatch, tmp_path, ("SHM=/proc/sysvipc/shm", f"SHM={table}"))
    monkeypatch.setattr(speech_stream, "_ready", {})
    controller = _controller(tmp_path, core.run_ssh,
                             firmware_sha256=hashlib.sha256(player.read_bytes()).hexdigest())

    def play(users: int) -> list[str]:
        # The channel and its mixing buffer; the last line belongs to another program.
        table.write_text("key shmid perms size cpid lpid nattch uid\n" + "".join(
            f"{key:10} {number:10}   600        496 27604  1778 {attached:6}     0\n"
            for key, number, attached in ((1024, 32778, users), (1025, 32779, users), (7, 5, 0))))
        stop.clear()
        assert speech_stream.play(controller, "desk", _wav(10), stop, lambda note: stop.set())[
            "outcome"] == "applied"
        done = tmp_path / "ipcrm.d"
        return done.read_text().splitlines() if done.exists() else []

    assert play(users=1) == []  # Quasar plays something in it: it goes on.
    assert play(users=0) == ["-m 32778 -m 32779"]


def test_the_stations_own_ear_ends_a_sound_on_a_quick_word_and_tells_of_the_volume(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    player, log, stop = tmp_path / "maind", tmp_path / "maind.log", threading.Event()
    player.write_text('#!/bin/sh\n# --gst-launch\ncat >/dev/null\nexec sleep 8\n')
    player.chmod(0o700)
    log.write_text("[now] Command phrase spotted: хватит\n", encoding="utf-8")  # Long ago.
    _here(monkeypatch, tmp_path, ("LOG=/data/quasar/daemons_logs/maind.log", f"LOG={log}"))
    monkeypatch.setattr(speech_stream, "_ready", {})
    controller = _controller(tmp_path, core.run_ssh,
                             firmware_sha256=hashlib.sha256(player.read_bytes()).hexdigest())
    notes: list[str] = []

    def told(note: str) -> None:
        notes.append(note)
        if note == "hushed":
            stop.set()  # As the satellite does: nothing more of this answer is wanted.

    def talk() -> None:
        while not notes:
            time.sleep(0.01)
        with log.open("a", encoding="utf-8") as lines:
            for word in ("громче", "дальше", "тише", "хватит"):
                time.sleep(0.15)
                print("[now] Command phrase spotted:", word, file=lines, flush=True)

    threading.Thread(target=talk, daemon=True).start()
    began = time.monotonic()
    result = speech_stream.play(controller, "desk", _wav(), stop, told)
    assert time.monotonic() - began < 5  # Not the player's eight seconds.
    assert result["outcome"] == "applied" and not result["playback_completed"]
    assert notes == ["playing", "louder", "quieter", "hushed"]
    log.unlink()  # A firmware without that log plays all the same.
    stop.clear()
    player.write_text(player.read_text().replace("exec sleep 8", "sleep 0.1"))
    controller = _controller(tmp_path, core.run_ssh,
                             firmware_sha256=hashlib.sha256(player.read_bytes()).hexdigest())
    notes.clear()
    assert speech_stream.play(controller, "desk", _wav(), stop, told)["playback_completed"]
    assert notes == ["playing"]


def test_a_hubs_audio_plays_after_one_inspection_that_every_play_rechecks(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(speech_stream, "_ready", {})
    seen: list[Any] = []
    replies = [READY, PLAYED, PLAYED, CHANGED, READY, PLAYED]

    def runner(station: Any, command: Any) -> str:
        seen.append(command)
        return replies.pop(0)

    controller = _controller(tmp_path, runner, "station-mini3-pro")
    audio = _wav()
    for _ in range(2):
        assert speech_stream.play(controller, "desk", audio)["outcome"] == "applied"
    assert [c.data for c in seen] == [b"", audio, audio]  # One inspection, then only sound.
    # Rebooted: the station refused before any sound, so this one is inspected and played.
    assert speech_stream.play(controller, "desk", audio)["outcome"] == "applied"
    assert [c.data for c in seen[3:]] == [audio, b"", audio] and replies == []


@pytest.mark.parametrize("model,loudest", [
    ("station-mini", 8191), ("station-lite", 8191), ("station-mini3", 26000),
    ("station-mini3-pro", 26000)])
def test_a_hubs_audio_is_no_louder_than_the_player_or_stock_alice(
    tmp_path: Path, monkeypatch: Any, model: str, loudest: int,
) -> None:
    monkeypatch.setattr(speech_stream, "_ready", {})
    controller = _controller(tmp_path, lambda station, command: PLAYED if command.data else READY,
                             model)

    def sound(peak: int) -> bytes:
        return local_tts._wav(22050, array("h", [peak, -peak] * 11025).tobytes())

    assert speech_stream.play(controller, "desk", sound(loudest))["outcome"] == "applied"
    with pytest.raises(SafetyError):
        speech_stream.play(controller, "desk", sound(loudest + 1))


def test_a_hubs_audio_is_bounded_permitted_and_never_replayed(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(speech_stream, "_ready", {})
    seen: list[Any] = []

    def runner(station: Any, command: Any) -> str:
        seen.append(command)
        return "PRIVATE noise" if command.data else READY

    controller = _controller(tmp_path, runner)
    with pytest.raises(SafetyError):  # Louder or longer than the player's bound.
        speech_stream.play(controller, "desk", _wav()[:44] + b"\xff\x7f" * 22050)
    assert seen == []
    result = speech_stream.play(controller, "desk", _wav())
    assert result["outcome"] == "unknown" and "PRIVATE" not in str(result)
    assert [c.data for c in seen] == [b"", _wav()]
    controller.writes = False
    with pytest.raises(SafetyError):
        speech_stream.play(controller, "desk", _wav())
    denied = _controller(tmp_path, runner, allowed_actions=["led.show"])
    with pytest.raises(SafetyError):
        speech_stream.play(denied, "desk", _wav())
    assert len(seen) == 2
