"""Voice service in the MCP process: fake engines and stream, no station, model or audio."""

import asyncio
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import device_runtime as rt
from alice_mcp import io_channel_pilot as iop
from alice_mcp import server
from alice_mcp import voice_service as vs
from alice_mcp import wake_stream as ws
from alice_mcp.core import SafetyError, Station

CLIENT = b"\x7fELF synthetic client"
FIRMWARE = {"firmware_sha256": "a" * 64}


@pytest.fixture(autouse=True)
def no_private_cloud_key(monkeypatch: Any) -> None:
    monkeypatch.setattr(vs.rv, "api_key", lambda: None)
    monkeypatch.delenv("ALICE_MCP_OPENCODE", raising=False)


def voice(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    paths = {k: str(tmp_path / k) for k in ("client", "mww", "libvosk", "vosk_zip")}
    return {**paths, **extra}


def test_policy_accepts_voice_with_defaults_and_refuses_anything_else(tmp_path: Path) -> None:
    result = rt.validate_policy({**FIRMWARE, "voice": voice(tmp_path)}, "station-mini")
    assert result["voice"] == {**voice(tmp_path), "mww_model": "ft", "mode": "either",
                               "autostart": False, "source": "PC"}
    for bad, model in [(voice(tmp_path, autostart="yes"), "station-mini"),
                       (voice(tmp_path, mode="any"), "station-mini"),
                       (voice(tmp_path, mww_model="new"), "station-mini"),
                       (voice(tmp_path, extra="x"), "station-mini"),
                       (voice(tmp_path, source="cloud"), "station-mini"),
                       ({**voice(tmp_path), "client": "relative/client"}, "station-mini"),
                       ({**voice(tmp_path), "mww": str(tmp_path / ".." / "x")}, "station-mini"),
                       ({"client": "/a"}, "station-mini"),
                       (voice(tmp_path), "station-mini3")]:
        with pytest.raises(ValueError):
            rt.validate_policy({**FIRMWARE, "voice": bad}, model)


@pytest.mark.parametrize("value", [True, 199, 1001, "200"])
def test_command_endpointer_rejects_invalid_boundary_values(tmp_path: Path, value: Any) -> None:
    with pytest.raises(ValueError):
        rt.validate_policy({**FIRMWARE, "voice": voice(tmp_path, command_vad_silence_ms=value)},
                           "station-mini")


def test_command_endpointer_can_be_tuned_without_changing_conversation(tmp_path: Path) -> None:
    result = rt.validate_policy({**FIRMWARE, "voice": voice(
        tmp_path, command_vad_silence_ms=250, vad_silence_ms=500)}, "station-mini")
    assert result["voice"]["command_vad_silence_ms"] == 250
    assert result["voice"]["vad_silence_ms"] == 500


def test_station_source_needs_no_host_models_and_never_uses_ssh(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    controls = rt.validate_policy({**FIRMWARE, "voice": {"source": "station"}}, "station-mini")
    mini = station(tmp_path)
    from dataclasses import replace
    mini = replace(mini, controls=controls, native_mcp={"url": "synthetic"})
    voice_service = service(tmp_path, monkeypatch, mini)
    seen = threading.Event()

    def once(*args: Any) -> dict[str, Any]:
        voice_service.stop_event.set()
        seen.set()
        return {"outcome": "complete", "cleanup_verified": True, "quasar_unchanged": True,
                "events": [{"model": "komp", "t_ms": 1000, "probability": 0.99,
                            "trusted": False}]}

    monkeypatch.setattr(vs.station_wake, "listen_once", once)
    monkeypatch.setattr(vs.rv, "api_key", lambda: pytest.fail("station wake loaded cloud key"))
    monkeypatch.setattr(ws, "preview", lambda *a: pytest.fail("station source used SSH"))
    voice_service.start("mini1")
    assert seen.wait(5)
    wait(lambda: voice_service.status()["state"] == "stopped")
    event = voice_service.get_events()["events"][0]
    assert event["command"] == "" and event["trusted"] is False
    assert event["sources"] == ["station_mww"]


def test_switching_source_preserves_optional_pc_settings(tmp_path: Path) -> None:
    pc = voice(tmp_path)
    result = rt.validate_policy({**FIRMWARE, "voice": {**pc, "source": "station"}},
                                 "station-mini")
    assert all(result["voice"][key] == value for key, value in pc.items())


@pytest.mark.parametrize("source", ["PC", "station"])
def test_source_and_indicator_policies_compose_without_dropping_pc_settings(
        source: str, tmp_path: Path) -> None:
    pc = voice(tmp_path)
    indicator = {"backend": "ssh_led", "max_seconds": 5, "color": "red"}
    policy = {**FIRMWARE, "voice": {**pc, "source": source, "indicator": indicator}}
    result = rt.validate_policy(policy, "station-mini")["voice"]
    assert result["source"] == source and result["indicator"] == indicator
    assert all(result[k] == v for k, v in pc.items())


def test_sink_is_private_append_only_and_rotates(tmp_path: Path) -> None:
    sink = vs.Sink(tmp_path / "state" / "voice-events.jsonl", limit=120)
    for i in range(4):
        sink.write({"id": i, "command": "включи свет"})
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o700
    assert sink.path.stat().st_mode & 0o777 == 0o600
    rotated = sink.path.with_name("voice-events.jsonl.1")
    ids = [json.loads(line)["id"] for f in (rotated, sink.path)
           for line in f.read_text(encoding="utf-8").splitlines()]
    assert ids == [0, 1, 2, 3] and sink.path.stat().st_size <= 120
    sink.path.unlink()
    sink.path.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        sink.write({"id": 4})
    assert not (tmp_path / "elsewhere").exists()


def test_events_path_follows_xdg_state_home(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert vs.events_path() == tmp_path / "alice-mcp" / "voice-events.jsonl"
    monkeypatch.setenv("XDG_STATE_HOME", "relative")
    assert vs.events_path() == Path.home() / ".local/state/alice-mcp/voice-events.jsonl"


def station(tmp_path: Path, **extra: Any) -> Station:
    controls = rt.validate_policy({**FIRMWARE, "voice": voice(tmp_path, **extra)},
                                  "station-mini")
    return Station("mini1", "station-mini", "h", 22, "root", tmp_path, tmp_path, True, "",
                   "c" * 64, "t" * 64, controls)


class Recognizer:
    """Hears «компьютер включи свет» once, at 1.0-2.6 s of stream time."""

    def __init__(self) -> None:
        self.samples = 0
        self.done = False

    def accept(self, pcm: bytes) -> dict[str, Any] | None:
        self.samples += len(pcm) // 2
        if not self.done and self.samples >= 3.2 * 16000:
            self.done = True
            return {"text": "компьютер включи свет", "start": 1.0, "end": 2.6}
        return None

    def flush(self) -> dict[str, Any] | None:
        return None


@contextmanager
def engines(*args: Any) -> Iterator[Any]:
    yield Recognizer, None


def fake_stream(monkeypatch: Any, summary: dict[str, Any]) -> list[Any]:
    calls: list[Any] = []

    def preview(controller: Any, station_id: str, item: ws.Stream) -> dict[str, Any]:
        calls.append(("preview", station_id, item.client))
        return {"plan_id": "p", "expected_sha256": "e" * 64}

    def apply(controller: Any, plan_id: str, expected: str, item: ws.Stream, sink: Any, *,
              stop: threading.Event, live: dict[str, Any]) -> dict[str, Any]:
        live.update(chunks=1, handovers=0, gaps=0, failures=0, audio_bytes=0)
        for _ in range(40):  # 4 s of audio in 0.1 s blocks.
            sink(b"\0\1" * 1600)
            live["audio_bytes"] += 3200
        stop.wait(10)
        calls.append(("cleanup", stop.is_set()))
        return {"do_not_retry": True, **summary}

    monkeypatch.setattr(ws, "preview", preview)
    monkeypatch.setattr(ws, "apply", apply)
    return calls


def service(tmp_path: Path, monkeypatch: Any, mini: Station) -> vs.VoiceService:
    monkeypatch.setattr(iop, "HELPER_SHA256", hashlib.sha256(CLIENT).hexdigest())
    (tmp_path / "client").write_bytes(CLIENT)
    controller = SimpleNamespace(writes=True, inventory=None,
                                 station=lambda station_id: mini)
    return vs.VoiceService(controller, vs.Sink(tmp_path / "state" / "events.jsonl"),
                           engines=engines)


def wait(predicate: Any) -> None:
    for _ in range(200):
        if predicate():
            return
        threading.Event().wait(0.02)
    raise AssertionError("timed out")


def test_listener_lifecycle_events_and_verified_cleanup(tmp_path: Path, monkeypatch: Any) -> None:
    calls = fake_stream(monkeypatch, {"outcome": "complete", "reason": "stopped",
                                      "cleanup_verified": True, "quasar_unchanged": True,
                                      "quasar_running": True, "audio_s": 4.0})
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    started = voice_service.start("mini1")
    assert started["outcome"] == "started" and started["station"] == "mini1"
    with pytest.raises(SafetyError, match="already running"):
        voice_service.start("mini1")
    wait(lambda: voice_service.get_events()["events"])
    event = voice_service.get_events()["events"][0]
    assert {k: event[k] for k in ("station", "word", "command", "sources", "trusted")} == {
        "station": "mini1", "word": "компьютер", "command": "включи свет",
        "sources": ["vosk"], "trusted": False}
    assert voice_service.get_events(event["id"])["events"] == []
    status = voice_service.status()
    assert status["state"] == "listening" and status["chunks"] == 1 and status["running"]
    stopped = voice_service.stop()
    assert stopped["outcome"] == "stopped" and stopped["state"] == "stopped"
    assert stopped["last_session"]["cleanup_verified"] and stopped["last_error"] is None
    assert calls == [("preview", "mini1", CLIENT), ("cleanup", True)]
    lines = [json.loads(x) for x in voice_service.sink.path.read_text("utf-8").splitlines()]
    assert [x.get("state") or x["command"] for x in lines] == [
        "starting", "listening", "включи свет", "stopped"]
    assert [x["id"] for x in lines] == sorted({x["id"] for x in lines})
    assert str(tmp_path) not in json.dumps([stopped, lines, voice_service.get_events()])
    assert voice_service.stop()["outcome"] == "not_running"


def test_unverified_cleanup_is_reported(tmp_path: Path, monkeypatch: Any) -> None:
    fake_stream(monkeypatch, {"outcome": "unknown", "reason": "quasar_changed",
                              "cleanup_verified": False})
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service.start("mini1")
    wait(lambda: voice_service.status()["state"] == "listening")
    result = voice_service.stop()
    assert result["last_error"] == "Voice stream ended: quasar_changed"
    assert result["last_session"]["cleanup_verified"] is False


def test_start_fails_closed_without_policy_or_artifacts(tmp_path: Path, monkeypatch: Any) -> None:
    fake_stream(monkeypatch, {"outcome": "complete"})
    plain = Station("mini1", "station-mini", "h", 22, "root", tmp_path, tmp_path, True, "",
                    "c" * 64, "t" * 64, rt.validate_policy(FIRMWARE, "station-mini"))
    with pytest.raises(SafetyError, match="not configured"):
        service(tmp_path, monkeypatch, plain).start("mini1")
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service.controller.writes = False
    with pytest.raises(SafetyError):
        voice_service.start("mini1")
    voice_service.controller.writes = True
    (tmp_path / "client").write_bytes(b"tampered")
    voice_service.start("mini1")
    wait(lambda: voice_service.status()["state"] == "stopped")
    status = voice_service.status()
    assert "pinned" in status["last_error"] and str(tmp_path) not in json.dumps(status)


def test_autostart_starts_the_declared_station(tmp_path: Path, monkeypatch: Any) -> None:
    fake_stream(monkeypatch, {"outcome": "complete"})
    mini = station(tmp_path, autostart=True)
    voice_service = service(tmp_path, monkeypatch, mini)
    monkeypatch.setattr(vs, "load_inventory", lambda path: {"mini1": mini})
    voice_service.autostart()
    assert voice_service.status()["running"]
    voice_service.stop()


def test_start_reserves_listener_before_starting_worker(tmp_path: Path, monkeypatch: Any) -> None:
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    real_state = voice_service._state

    def concurrent_start(state: str) -> None:
        if state == "starting":
            with pytest.raises(SafetyError, match="already running"):
                voice_service.start("mini1")
        real_state(state)

    monkeypatch.setattr(voice_service, "_state", concurrent_start)
    fake_stream(monkeypatch, {"outcome": "complete"})
    voice_service.start("mini1")
    voice_service.stop()


def test_tools_wrap_the_service_and_main_stops_it_on_exit(monkeypatch: Any) -> None:
    calls: list[Any] = []
    fake = SimpleNamespace(
        start=lambda station_id: calls.append(("start", station_id)) or {"outcome": "started"},
        stop=lambda: calls.append("stop") or {"outcome": "stopped"},
        status=lambda: {"state": "stopped"},
        get_events=lambda after_id: {"events": [], "after": after_id},
        autostart=lambda: calls.append("autostart"))
    monkeypatch.setattr(server, "voice", fake)
    assert asyncio.run(server.voice_listen_start("mini1")) == {"outcome": "started"}
    assert asyncio.run(server.voice_listen_stop()) == {"outcome": "stopped"}
    assert server.voice_status() == {"state": "stopped"}
    assert server.get_voice_events(7) == {"events": [], "after": 7}

    def run(transport: str) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(server.mcp, "run", run)
    monkeypatch.setattr(server.signal, "signal", lambda *args: None)
    with pytest.raises(KeyboardInterrupt):
        server.main()
    assert calls == [("start", "mini1"), "stop", "autostart", "stop"]


def test_heard_commands_drive_the_ring_indicator(tmp_path: Path, monkeypatch: Any) -> None:
    fake_stream(monkeypatch, {"outcome": "complete", "reason": "stopped",
                              "cleanup_verified": True})
    made: list[Any] = []

    class Indicator:
        def __init__(self, controller: Any, station_id: str, *,
                     defer_preparation: bool = False) -> None:
            self.station_id, self.woken, self.closed = station_id, [], False
            made.append(self)

        def wake(self, event_id: int) -> None:
            self.woken.append(event_id)

        def status(self) -> dict[str, Any]:
            return {"backend": "ssh_led", "state": "red", "reason": None}

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(vs.vi, "Indicator", Indicator)
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    assert voice_service.status()["indicator"]["state"] == "off"
    voice_service.start("mini1")
    wait(lambda: voice_service.get_events()["events"])
    event = voice_service.get_events()["events"][0]
    voice_service._wake("mini1")({"word": "компьютер", "command": "", "sources": ["vosk"]})
    assert made[0].station_id == "mini1" and made[0].woken == [event["id"]]
    assert voice_service.status()["indicator"]["state"] == "red"
    voice_service.stop()
    assert made[0].closed


@pytest.mark.parametrize("opencode", [False, True])
def test_realtime_uses_early_wake_and_never_emits_a_second_agent_command(
        tmp_path: Path, monkeypatch: Any, opencode: bool) -> None:
    fake_stream(monkeypatch, {"outcome": "complete", "cleanup_verified": True})
    turns: list[Any] = []
    monkeypatch.setattr(vs.rv, "api_key", lambda: "synthetic")
    answer = lambda *a: {"mode": "command", "text": "Ответ"}  # noqa: E731
    bindings: list[Any] = []

    def agent(executable: str, station_id: str, directory: Path, tools: Any) -> Any:
        assert tools == ()
        bindings.append((executable, station_id, directory))
        return SimpleNamespace(answer=answer)

    monkeypatch.setattr(vs.ov, "Agent", agent)
    monkeypatch.delenv("ALICE_MCP_OPENCODE", raising=False)
    if opencode:
        monkeypatch.setenv("ALICE_MCP_OPENCODE", "/PRIVATE/opencode2")

    class Turn:
        active = False

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            assert kwargs["answer"] is (answer if opencode else None)
            assert kwargs["command_vad_silence_ms"] == 200
            assert kwargs["vad_silence_ms"] == 350
            self.closed, self.frames, self.wakes = False, 0, []
            turns.append(self)

        def wake(self, event_id: int) -> bool:
            self.wakes.append(event_id)
            self.active = True
            return True

        def feed(self, pcm: bytes) -> None:
            if self.active:
                self.frames += len(pcm)

        def endpoint(self) -> None:
            pass

        def status(self) -> dict[str, Any]:
            return {"model": "gpt-realtime-2.1"}

        def close(self) -> None:
            self.closed = True

    class Early(Recognizer):
        def partial(self) -> str:
            return "компьютер" if self.samples >= 1600 else ""

    @contextmanager
    def early_engines(*args: Any) -> Iterator[Any]:
        yield Early, None

    monkeypatch.setattr(vs.rv, "RealtimeTurn", Turn)
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service.engines = early_engines
    voice_service.start("mini1")
    wait(lambda: turns and turns[0].frames > 0)
    voice_service.stop()
    assert len(turns[0].wakes) == 1 and turns[0].closed
    assert voice_service.get_events()["events"] == []  # No OpenCode/Piper duplicate.
    assert voice_service.status()["realtime"]["model"] == "gpt-realtime-2.1"
    assert bindings == ([("/PRIVATE/opencode2", "mini1", Path.cwd())] if opencode else [])


def test_voice_model_cannot_switch_station_or_bypass_live_authorization(
        tmp_path: Path, monkeypatch: Any) -> None:
    configured = station(tmp_path)
    mini = Station(**{**configured.__dict__, "preauthorize_all_actions": False})
    voice_service = service(tmp_path, monkeypatch, mini)
    voice_service.station = "mini1"
    sent: list[Any] = []
    monkeypatch.setattr(vs.native_transport, "run_action",
                        lambda *args: sent.append(args) or {"outcome": "applied"})
    assert voice_service._action({"action": "audio.volume", "parameters": {"percent": 10},
                                  "station_id": "other"})["outcome"] == "blocked"
    assert voice_service._action({"action": "audio.volume", "parameters": {"percent": 10}
                                  })["outcome"] == "blocked"
    assert not sent


def test_dictation_events_are_ram_only(tmp_path: Path, monkeypatch: Any) -> None:
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service._record({"kind": "dictation", "station": "mini1", "text": "synthetic",
                            "trusted": False}, persist=False)
    assert voice_service.get_events()["events"][0]["text"] == "synthetic"
    assert not voice_service.sink.path.exists()


def test_on_station_asr_wakes_from_partial_then_delivers_local_finals(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    heard: list[str] = []
    wakes: list[int] = []
    speech: list[bool] = []

    class LocalTurn:
        active = False
        state = "idle"
        echo_until = 0.0

        def wake(self, event_id: int) -> bool:
            self.active, self.state = True, "transcribing"
            wakes.append(event_id)
            return True

        def transcript(self, text: str) -> bool:
            heard.append(text)
            return True

        def speech_started(self) -> None:
            speech.append(True)

    turn = LocalTurn()
    voice_service.realtime = turn  # type: ignore[assignment]
    voice_service.station = "mini1"
    voice_service._station_event({"event": "ready", "load_ms": 100})
    assert voice_service.state == "listening"
    voice_service._station_event({"event": "partial", "result": {"partial": "компьютер"}})
    assert not speech
    voice_service._station_event({"event": "partial", "result": {"partial": "компьютер давай"}})
    assert speech == [True]
    voice_service._station_event({"event": "final", "result": {"text": "компьютер"}})
    voice_service._station_event({"event": "final", "result": {"text": "давай попиздим"}})
    assert len(wakes) == 1 and heard == ["давай попиздим"]
    assert voice_service.get_events()["events"] == []
    turn.active, turn.state = False, "idle"
    voice_service._station_event({"event": "final", "result": {"text": "просто шум"}})
    assert len(wakes) == 1
    voice_service._station_event({"event": "partial", "result": {"partial": "компьютер"}})
    assert len(wakes) == 2
    turn.active, turn.state = False, "idle"  # The empty command timed out quietly.
    voice_service._station_event({"event": "final", "result": {"text": "компьютер"}})
    assert len(wakes) == 2  # Its delayed final must not wake the ring a second time.
    voice_service._station_event({"event": "partial", "result": {"partial": "компьютер"}})
    assert len(wakes) == 3


def test_station_asr_status_reports_actual_audio_progress(tmp_path: Path, monkeypatch: Any) -> None:
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service.source = "station_asr"
    voice_service.live.update(audio_ms=3200, elapsed_ms=3400, load_ms=10000)
    status = voice_service.status()
    assert status["audio_s"] == 3.2
    assert status["asr"] == {"load_ms": 10000, "lag_ms": 200, "wake_source": "station_vosk"}


@pytest.mark.parametrize("ready", [False, True])
def test_station_asr_only_owner_can_enable_indicator_preparation(
        tmp_path: Path, monkeypatch: Any, ready: bool) -> None:
    made: list[Any] = []

    class Indicator:
        def __init__(self, *args: Any, defer_preparation: bool = False) -> None:
            self.deferred = defer_preparation
            self.armed = not defer_preparation
            self.closed = False
            made.append(self)

        def listen_ready(self) -> None:
            self.armed = True

        def close(self) -> None:
            self.closed = True

        def status(self) -> dict[str, str]:
            return {"state": "idle"}

    def listen(controller: Any, station_id: str, sink: Any, *, stop: Any,
               **kwargs: Any) -> dict[str, Any]:
        assert not made[0].armed
        if not ready:
            raise SafetyError("source already owned")
        sink({"event": "ready", "wake_source": "station_mww"})
        assert made[0].armed
        stop.set()
        return {"outcome": "complete", "cleanup_verified": True}

    monkeypatch.setattr(vs.vi, "Indicator", Indicator)
    monkeypatch.setattr(vs.station_asr, "listen", listen)
    voice_service = service(tmp_path, monkeypatch, station(
        tmp_path, source="station_asr",
        asr_directory="/bkupgrade/data/opt/alice-local-asr-aaaaaaaaaaaa"))
    voice_service.start("mini1")
    wait(lambda: voice_service.state == "stopped")
    assert made[0].deferred and made[0].closed and made[0].armed == ready
    assert (voice_service.last_error is None) == ready


def test_fast_station_wake_starts_before_vosk_and_late_text_cannot_reactivate(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    heard = []
    wakes = []

    class Turn:
        active = False
        echo_until = 0.0

        def wake(self, event_id: int) -> bool:
            self.active = True
            wakes.append(event_id)
            return True

        def transcript(self, text: str) -> bool:
            heard.append(text)
            return True

        def speech_started(self) -> None:
            pass

    turn = Turn()
    voice.realtime = turn  # type: ignore[assignment]
    voice.station = "mini1"
    voice._station_event({"event": "ready", "wake_source": "station_mww"})
    voice._station_event({"event": "wake", "audio_ms": 500, "trusted": False})
    assert len(wakes) == 1
    voice._station_event({"event": "final", "result": {"text": "компьютер давай попиздим"}})
    assert heard == ["давай попиздим"]
    turn.active = False
    for kind in ("partial", "final"):
        voice._station_event({"event": kind, "result": {
            "partial" if kind == "partial" else "text": "компьютер"}})
    assert len(wakes) == 1
    turn.echo_until = time.monotonic() + 10
    voice._station_event({"event": "wake", "audio_ms": 4000, "trusted": False})
    assert len(wakes) == 1
    turn.echo_until = 0
    voice._station_event({"event": "wake", "audio_ms": 7000, "trusted": False})
    assert len(wakes) == 2


@pytest.mark.parametrize("text", ["стоп", "хватит", "замолчи", "компьютер стоп",
                                  "прекрати", "остановись", "хватит говорить"])
def test_emergency_words_interrupt_partials_during_playback_without_wake_or_echo_gate(
    tmp_path: Path, monkeypatch: Any, text: str,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn("synthetic", None, lambda _: {}, local_transcripts=True)
    turn.active, turn.state = True, "speaking"
    turn.echo_until = time.monotonic() + 20
    voice.realtime = turn
    voice._station_event({"event": "partial", "result": {"partial": text}})
    assert turn.cancel.is_set() and turn.text_stopped.is_set() and turn.error is None


def test_station_activity_keeps_a_lagging_command_open_but_ignores_wake_tail(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    voice.realtime = turn
    voice._station_event({'event': 'ready', 'wake_source': 'station_mww'})
    monkeypatch.setattr(voice, '_detected', lambda: None)
    voice._station_event({'event': 'wake', 'audio_ms': 1000, 'trusted': False})
    turn.active, turn.state = True, 'transcribing'
    voice._station_event({'event': 'activity', 'audio_ms': 1500, 'trusted': False})
    assert not turn.command_started.is_set()
    assert turn.last_input_at == 0
    voice._station_event({'event': 'activity', 'audio_ms': 1800, 'trusted': False})
    assert turn.last_input_at > 0 and not turn.command_started.is_set()
    last_input = turn.last_input_at
    turn.state = 'speaking'
    voice._station_event({'event': 'activity', 'audio_ms': 2000, 'trusted': False})
    assert turn.last_input_at == last_input and not turn.command_started.is_set()


def test_stock_spotter_stop_interrupts_and_other_phrases_are_only_reported(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    turn.active, turn.state = True, 'speaking'
    voice.realtime = turn
    voice._station_event({'event': 'spotter', 'phrase': 'громче', 'trusted': False})
    assert not turn.cancel.is_set() and turn.text.empty()
    voice._station_event({'event': 'spotter', 'phrase': 'хватит', 'trusted': False})
    assert turn.cancel.is_set() and turn.text_stopped.is_set() and turn.error is None
    events = voice.get_events()['events']
    assert [(e['kind'], e['phrase']) for e in events] == [('spotter', 'громче'),
                                                          ('spotter', 'хватит')]
    assert all(e['trusted'] is False and e['source'] == 'quasar_spotter' for e in events)


def test_spotter_watcher_feeds_station_events_and_renews_only_after_deadline(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    calls: list[str] = []

    def watch(controller: Any, station_id: str, sink: Any, *, stop: Any) -> dict[str, Any]:
        calls.append(station_id)
        sink({'event': 'spotter', 'phrase': 'тише', 'trusted': False})
        return {'event': 'end', 'outcome': 'complete',
                'reason': 'deadline' if len(calls) == 1 else 'stopped', 'spotted': 1}

    monkeypatch.setattr(vs.quasar_client, 'watch', watch)
    voice._watch_spotter('mini', threading.Event())
    assert calls == ['mini', 'mini'] and voice.live['spotter'] == 'stopped'
    assert [e['phrase'] for e in voice.get_events()['events']] == ['тише', 'тише']


def native(tmp_path: Path) -> Station:
    return Station(**{**station(tmp_path).__dict__, "preauthorize_all_actions": True,
                      "native_mcp": {"url": "https://h/mcp"}})


def quasar_actions(voice: vs.VoiceService, monkeypatch: Any) -> list[Any]:
    """Quasar IPC actions use the pinned SSH preview/apply path even on a resident station."""
    sent: list[Any] = []
    monkeypatch.setattr(vs.native_transport, "run_action",
                        lambda *args: pytest.fail("resident has no Quasar IPC adapter"))
    monkeypatch.setattr(vs.controls, "preview", lambda controller, station_id, action, params:
                        sent.append((action, params)) or {"plan_id": "p", "expected_sha256": "e"})
    voice.controller.take_plan = lambda plan_id, digest: (plan_id, digest)
    voice.controller.execute_plan = lambda plan: {"outcome": "applied", "previous_level": 3,
                                                  "level": 4}
    return sent


def test_stock_spotter_step_is_not_repeated_but_other_volume_changes_run(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, native(tmp_path))
    voice.station = "mini1"
    sent = quasar_actions(voice, monkeypatch)
    voice._station_event({'event': 'spotter', 'phrase': 'громче', 'trusted': False})
    louder = {"action": "quasar.volume", "parameters": {"step": "louder"}}
    assert voice._action(louder) == {"outcome": "applied", "source": "quasar_spotter"}
    assert not sent  # Quasar already stepped and showed its own ring.
    started = time.monotonic()
    assert voice._action({"action": "quasar.volume",
                          "parameters": {"step": "quieter"}})["outcome"] == "applied"
    assert time.monotonic() - started < 2  # Bounded wait for a late stock event.
    assert sent == [("quasar.volume", {"step": "quieter"})]


def test_spotter_watcher_ends_with_its_failed_listener_session(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    mini = Station(**{**native(tmp_path).__dict__, "controls": {
        **native(tmp_path).controls, "quasar_client": "/x/client"}})
    voice = service(tmp_path, monkeypatch, mini)
    voice.indicator = SimpleNamespace(close=lambda: None)
    watching = threading.Event()
    ended = threading.Event()

    def watch(controller: Any, station_id: str, sink: Any, *, stop: Any) -> dict[str, Any]:
        watching.set()
        assert stop.wait(5), "watcher kept running after its listener ended"
        ended.set()
        return {"event": "end", "outcome": "complete", "reason": "stopped", "spotted": 0}

    def listen(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert watching.wait(5)
        return {"outcome": "unknown", "reason": "decoder_start"}  # e.g. a busy ASR source

    monkeypatch.setattr(vs.quasar_client, "watch", watch)
    monkeypatch.setattr(vs.station_asr, "listen", listen)
    stop = threading.Event()
    voice._run("mini1", {"source": "station_asr"}, stop)
    assert ended.wait(5) and stop.is_set()


def test_keyless_volume_phrase_runs_locally_instead_of_reaching_the_agent(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, native(tmp_path))
    voice.station, voice.realtime = "mini1", None
    sent = quasar_actions(voice, monkeypatch)
    monkeypatch.setattr(voice, '_detected', lambda: None)
    voice._station_event({'event': 'final', 'result': {'text': 'компьютер громкость пять'}})
    assert sent == [("quasar.volume", {"level": 5})]
    assert not [e for e in voice.get_events()['events'] if e['kind'] == 'wake' and e['command']]


@pytest.mark.parametrize('kind,key', [('interrupt_partial','partial'), ('interrupt_final','text')])
def test_stop_grammar_output_can_only_interrupt_not_execute_commands(
    tmp_path: Path, monkeypatch: Any, kind: str, key: str,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    turn.active, turn.state = True, 'speaking'
    turn.echo_until = time.monotonic() + 10
    voice.realtime = turn
    voice._station_event({'event':kind, 'result':{key:'[unk] включи свет'}})
    assert not turn.cancel.is_set() and turn.text.empty()
    voice._station_event({'event':kind, 'result':{key:'[unk] стоп [unk]'}})
    assert turn.cancel.is_set() and turn.text_stopped.is_set()


def test_fast_wake_drops_a_vosk_word_fragment_until_post_wake_command_activity(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    voice.realtime = turn
    voice._station_event({'event':'ready','wake_source':'station_mww'})
    monkeypatch.setattr(voice, '_detected', lambda: None)
    voice._station_event({'event':'wake','audio_ms':1000,'trusted':False})
    turn.active,turn.state = True,'transcribing'
    # A decoder rotation during the wake word can decode only its last syllables.
    voice._station_event({'event':'partial','result':{'partial':'питер'}})
    voice._station_event({'event':'final','result':{'text':'питер'}})
    assert turn.text.empty() and not turn.command_started.is_set()
    voice._station_event({'event':'activity','audio_ms':2200,'trusted':False})
    voice._station_event({'event':'partial','result':{'partial':'давай поговорим'}})
    voice._station_event({'event':'final','result':{'text':'давай поговорим'}})
    assert turn.text.get_nowait() == 'давай поговорим'


def test_activity_from_the_other_channel_can_arrive_before_its_wake(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    voice.realtime = turn
    voice._station_event({'event':'ready','wake_source':'station_mww'})
    def detected():
        turn.active,turn.state = True,'transcribing'
    monkeypatch.setattr(voice, '_detected', detected)
    voice._station_event({'event':'activity','audio_ms':2000,'trusted':False})
    voice._station_event({'event':'wake','audio_ms':1000,'trusted':False})
    assert turn.last_input_at > 0 and not turn.command_started.is_set()
    voice._station_event({'event':'final','result':{'text':'давай поговорим'}})
    assert turn.text.get_nowait() == 'давай поговорим'


def test_speech_activity_prevents_false_seven_second_conversation_timeout(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    turn = vs.rv.RealtimeTurn('synthetic', None, lambda _: {}, local_transcripts=True)
    voice.realtime = turn
    voice._station_event({'event':'ready','wake_source':'station_mww'})
    turn.active,turn.mode,turn.state = True,'conversation','conversation'
    turn.conversation_idle_at = 100.0
    now = [106.5]
    monkeypatch.setattr(vs.rv.time,'monotonic',lambda:now[0])
    turn.socket = SimpleNamespace(recv=lambda **kw:json.dumps({'type':'response.created'}))
    voice._station_event({'event':'activity','audio_ms':20000,'trusted':False})
    now[0] = 107.0
    assert turn._receive(200) == {'type':'response.created'}


def test_only_one_mcp_process_per_pc_may_own_the_voice_listener(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    first = service(tmp_path, monkeypatch, station(tmp_path))
    second = vs.VoiceService(first.controller, vs.Sink(first.sink.path), engines=engines)
    first._claim_owner()
    with pytest.raises(SafetyError, match="another MCP"):
        second._claim_owner()
    first._release_owner()
    second._claim_owner()  # Free again once the owner stops (or its process exits).
    second._release_owner()


def test_station_live_listens_with_the_wake_detector_and_no_vosk(
        tmp_path: Path, monkeypatch: Any) -> None:
    made: list[Any] = []

    class Standby:
        def __init__(self, controller: Any, station_id: str, key: str, sink: Any,
                     stop: threading.Event) -> None:
            self.sink, self.stop = sink, stop
            made.append(self)

        def run(self) -> dict[str, Any]:
            self.sink({"event": "ready", "wake_source": "station_mww"})
            self.sink({"event": "wake", "audio_ms": 1500, "trusted": False})
            wait(lambda: bool(calls))
            self.stop.set()
            return {"outcome": "complete", "reason": "stopped"}

        def session(self, session: dict[str, Any], text: str, **options: Any) -> dict[str, Any]:
            assert session["audio"]["input"]["turn_detection"]["silence_duration_ms"] == 250
            calls.append((session["model"], text, options["listen"]))
            return {"outcome": "complete", "reason": "idle", "player": {"outcome": "complete"}}

    calls: list[Any] = []
    monkeypatch.setattr(vs.lv, "Standby", Standby)
    monkeypatch.setattr(vs.station_asr, "listen", lambda *a, **k: pytest.fail("Vosk started"))
    monkeypatch.setattr(vs.rv, "api_key", lambda: "sk-synthetic")
    monkeypatch.setattr(vs.vi, "Indicator", lambda *a, **k: SimpleNamespace(
        wake=lambda *a, **k: None, complete=lambda *a, **k: None, max_s=30, close=lambda: None,
        listen_ready=lambda: None, status=lambda: {"state": "idle"}))
    voice_service = service(tmp_path, monkeypatch, station(
        tmp_path, source="station_live",
        command_vad_silence_ms=250, vad_silence_ms=500,
        asr_directory="/bkupgrade/data/opt/alice-local-asr-aaaaaaaaaaaa",
        live_client="/private/c", live_player="/private/p"))
    voice_service.start("mini1")
    wait(lambda: voice_service.state == "stopped")
    assert calls == [(vs.rv.TTS_MODEL, "", True)]  # One short question, not free conversation.
    assert voice_service.last_error is None and len(made) == 1


def test_stock_step_after_the_wake_is_not_repeated_by_a_late_model_call(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, native(tmp_path))
    voice.station = "mini1"
    sent = quasar_actions(voice, monkeypatch)
    voice.realtime = SimpleNamespace(active=True, started_at=time.monotonic() - 10)
    voice._station_event({'event': 'spotter', 'phrase': 'громче', 'trusted': False})
    voice._spotted["громче"] -= 6  # Quasar acted 6 s ago, after this wake.
    louder = {"action": "quasar.volume", "parameters": {"step": "louder"}}
    assert voice._action(louder) == {"outcome": "applied", "source": "quasar_spotter"}
    assert not sent


def test_status_exposes_only_preconnection_readiness(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    voice._standby = SimpleNamespace(warm_supported=True, warm_until=time.monotonic() + 10,
                                     preparing_at=None, key="PRIVATE_SENTINEL")
    assert voice.status()["speech_connection"] == {
        "supported": True, "ready": True, "preparing": False}
    assert "PRIVATE_SENTINEL" not in json.dumps(voice.status())
    voice._standby.warm_until = 0
    assert voice.status()["speech_connection"]["ready"] is False


@pytest.mark.parametrize("phrase", ["стоп", "хватит"])
def test_stock_stop_cancels_chat_speech_even_when_no_voice_turn_is_active(
    tmp_path: Path, monkeypatch: Any, phrase: str,
) -> None:
    voice = service(tmp_path, monkeypatch, station(tmp_path))
    stopped: list[str] = []
    voice._standby = SimpleNamespace(interrupt=lambda: stopped.append("chat_speech"))
    voice.realtime = SimpleNamespace(emergency_stop=lambda: stopped.append("voice_turn"))
    voice._station_event({"event": "spotter", "phrase": phrase, "trusted": False})
    assert stopped == ["chat_speech", "voice_turn"]
    stopped.clear()
    voice._station_event({"event": "spotter", "phrase": "громче", "trusted": False})
    assert stopped == []


def test_worker_that_fails_before_listening_ends_stopped_and_can_restart(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    fake_stream(monkeypatch, {"outcome": "complete"})
    mini = station(tmp_path)
    voice_service = service(tmp_path, monkeypatch, mini)
    broken = [True]

    def lookup(station_id: str) -> Station:
        # The inventory became invalid between the start call and the worker's first read.
        if broken[0] and threading.current_thread().name == "alice-voice":
            raise SafetyError("Private inventory invalid")
        return mini

    voice_service.controller.station = lookup
    publish = voice_service._state

    def lingering(state: str) -> None:
        publish(state)
        if state == "stopped":
            time.sleep(0.2)  # "stopped" is visible before the worker thread has exited.

    voice_service._state = lingering
    voice_service.start("mini1")
    wait(lambda: voice_service.status()["state"] == "stopped")
    assert voice_service.status()["last_error"] == "Private inventory invalid"
    broken[0] = False
    voice_service.start("mini1")  # Not latched as "already running"; the PC claim was released.
    voice_service.stop()


def test_failed_start_closes_the_indicator_it_already_started(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    closed: list[bool] = []
    monkeypatch.setattr(vs.vi, "Indicator", lambda *args, **kwargs: SimpleNamespace(
        close=lambda: closed.append(True), status=lambda: {}))
    monkeypatch.setattr(vs.rv, "api_key", lambda: "synthetic")
    monkeypatch.setenv("ALICE_MCP_OPENCODE", "relative/opencode")

    def refuse(*args: Any) -> None:
        raise SafetyError("OpenCode executable must be absolute")

    monkeypatch.setattr(vs.ov, "Agent", refuse)
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    with pytest.raises(SafetyError, match="absolute"):
        voice_service.start("mini1")
    assert closed == [True] and voice_service.status()["state"] == "stopped"


def test_voice_requests_are_limited_to_bounded_actions(tmp_path: Path, monkeypatch: Any) -> None:
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service.station = "mini1"
    previewed: list[str] = []

    def preview(controller: Any, station_id: str, action: str, params: Any) -> dict[str, Any]:
        previewed.append(action)
        raise SafetyError("synthetic stop after the gate")

    monkeypatch.setattr(vs.controls, "preview", preview)
    # Text heard in the room or fetched from the web must not reach persistent edits.
    for action in ("sound.replace", "config.select", "media.upload", "restore",
                   "speech.listen", "led.capture", "led.replay", "led.pulse"):
        assert action not in vs.VOICE_ACTIONS
        assert voice_service._action({"action": action, "parameters": {}}) == {
            "outcome": "blocked", "error": "Station policy or runtime blocked action"}
    assert previewed == []
    voice_service._action({"action": "quasar.volume", "parameters": {"level": 2}})
    voice_service._action({"action": "audio.play", "parameters": {}})
    assert previewed == ["quasar.volume", "audio.play"]
    assert vs.VOICE_ACTIONS <= rt.ACTIONS


def test_pc_owner_claim_is_released_only_after_station_cleanup(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    order: list[str] = []
    monkeypatch.setattr(vs.vi, "Indicator", lambda *args, **kwargs: SimpleNamespace(
        close=lambda: order.append("indicator"), status=lambda: {}))
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    release = voice_service._release_owner
    monkeypatch.setattr(voice_service, "_release_owner",
                        lambda: (order.append("owner"), release())[1])
    (tmp_path / "client").write_bytes(b"tampered")  # The worker ends at once.
    voice_service.start("mini1")
    wait(lambda: voice_service.status()["state"] == "stopped")
    # Another MCP process may claim the PC only once this one has cleaned the ring.
    assert order == ["indicator", "owner"]


def test_cleanup_that_raises_still_ends_stopped_and_frees_the_pc_claim(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    def broken() -> None:
        raise RuntimeError("SENSITIVE_SENTINEL")

    monkeypatch.setattr(vs.vi, "Indicator", lambda *args, **kwargs: SimpleNamespace(
        close=broken, status=lambda: {}))
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    (tmp_path / "client").write_bytes(b"tampered")  # The worker ends at once.
    voice_service.start("mini1")
    # Otherwise start says "already running" and stop says "not running" until a restart.
    wait(lambda: voice_service.status()["state"] == "stopped")
    assert voice_service._owner_fd is None
    assert "SENSITIVE_SENTINEL" not in str(voice_service.status())
    assert "cleanup" in voice_service.status()["last_error"]


def test_agent_tools_policy_names_other_mcp_servers_never_station_or_builtin_tools(
        tmp_path: Path) -> None:
    allowed = ["home-assistant_*", "music_HassMediaPause"]
    result = rt.validate_policy({**FIRMWARE, "voice": voice(tmp_path, agent_tools=allowed)},
                                "station-mini")
    assert result["voice"]["agent_tools"] == allowed
    for bad in (["*"], ["alice_*"], ["shell"], ["home*"], "home-assistant_*", ["x_*"] * 17,
                ["Home_*"], [1]):
        with pytest.raises(ValueError):
            rt.validate_policy({**FIRMWARE, "voice": voice(tmp_path, agent_tools=bad)},
                               "station-mini")


def test_local_recognition_with_the_answer_agent_needs_no_cloud_key(
        tmp_path: Path, monkeypatch: Any) -> None:
    built: list[Any] = []
    monkeypatch.setenv("ALICE_MCP_OPENCODE", "/PRIVATE/opencode2")
    monkeypatch.setattr(vs.ov, "Agent", lambda *args: SimpleNamespace(answer=args))

    class Turn:
        active = False

        def __init__(self, key: str, *args: Any, **kwargs: Any) -> None:
            built.append((key, kwargs["answer"], kwargs["local_transcripts"]))

        def close(self) -> None:
            pass

        def status(self) -> dict[str, Any]:
            return {}

    monkeypatch.setattr(vs.rv, "RealtimeTurn", Turn)
    monkeypatch.setattr(vs.station_asr, "listen", lambda *a, **k: {"outcome": "stopped"})
    monkeypatch.setattr(vs.vi, "Indicator", lambda *a, **k: SimpleNamespace(
        close=lambda: None, status=lambda: {}))
    mini = station(tmp_path, source="station_asr", agent_tools=["home-assistant_*"],
                   asr_directory="/bkupgrade/data/opt/alice-local-asr-0123456789ab")
    voice_service = service(tmp_path, monkeypatch, mini)
    voice_service.start("mini1")
    wait(lambda: voice_service.state == "stopped")
    assert built == [("", ("/PRIVATE/opencode2", "mini1", Path.cwd(), ("home-assistant_*",)),
                      True)]


def test_events_reach_the_owner_webhook_except_dictated_text(
        tmp_path: Path, monkeypatch: Any) -> None:
    posted: list[Any] = []
    done = threading.Event()

    def post(url: str, **kwargs: Any) -> None:
        posted.append((url, kwargs["json"], kwargs["trust_env"]))
        done.set()
        raise OSError("a dead hub must never disturb the listener")

    import httpx

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("ALICE_MCP_EVENT_WEBHOOK", "http://hub.invalid/api/webhook/synthetic")
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    voice_service._record({"kind": "dictation", "station": "mini1", "text": "личное"},
                          persist=False)
    voice_service._record({"kind": "spotter", "station": "mini1", "phrase": "включи свет",
                           "trusted": False}, persist=False)
    assert done.wait(3) and len(posted) == 1
    url, body, trust_env = posted[0]
    assert url.endswith("/synthetic") and trust_env is False
    assert body["kind"] == "spotter" and body["phrase"] == "включи свет" and "id" in body
    monkeypatch.setenv("ALICE_MCP_EVENT_WEBHOOK", "file:///etc/passwd")
    assert service(tmp_path, monkeypatch, station(tmp_path)).webhook == ""
    # Caller text for stock Alice is an operator action; the voice set is the owner's to widen.
    assert "alice.ask" not in vs.VOICE_ACTIONS


def test_slow_webhook_drops_bursts_without_starting_more_threads(
        tmp_path: Path, monkeypatch: Any) -> None:
    import httpx

    entered, release = threading.Event(), threading.Event()
    workers: list[threading.Thread] = []
    thread = threading.Thread

    def worker(*args: Any, **kwargs: Any) -> threading.Thread:
        result = thread(*args, **kwargs)
        workers.append(result)
        return result

    def post(*args: Any, **kwargs: Any) -> None:
        entered.set()
        assert release.wait(3)
        raise OSError("delivery failed")

    monkeypatch.setenv("ALICE_MCP_EVENT_WEBHOOK", "http://hub.invalid/api/webhook/synthetic")
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(vs.threading, "Thread", worker)
    try:
        voice_service._record({"kind": "spotter"}, persist=False)
        assert entered.wait(3)
        for _ in range(30):
            voice_service._record({"kind": "spotter"}, persist=False)
        assert len(workers) == 1
        assert len(voice_service.events) == 31
    finally:
        release.set()
        for item in workers:
            item.join(3)
    entered.clear()
    voice_service._record({"kind": "spotter"}, persist=False)
    workers[-1].join(3)
    assert entered.is_set() and len(workers) == 2


def test_webhook_thread_start_failure_keeps_listener_and_next_delivery_working(
        tmp_path: Path, monkeypatch: Any) -> None:
    import httpx

    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setenv("ALICE_MCP_EVENT_WEBHOOK", "http://hub.invalid/api/webhook/synthetic")
    voice_service = service(tmp_path, monkeypatch, station(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(vs.threading, "Thread", unavailable)
        voice_service._record({"kind": "spotter"}, persist=False)
    delivered = threading.Event()
    monkeypatch.setattr(httpx, "post", lambda *a, **k: delivered.set())
    voice_service._record({"kind": "spotter"}, persist=False)
    assert delivered.wait(3) and len(voice_service.events) == 2
