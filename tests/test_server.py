"""MCP boundary and real stdio protocol tests without station access."""

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from alice_mcp import server
from alice_mcp.core import Controller, Station


def test_apply_requires_native_human_approval(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(station=SimpleNamespace(id="desk"),
                                                      action="restart")
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            return SimpleNamespace(action="decline", data=None)

    result = asyncio.run(server.apply_service_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "cancelled"
    controller.execute_plan.assert_not_called()


def test_missing_elicitation_is_fail_closed(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(station=SimpleNamespace(id="desk"),
                                                      action="restart")
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            raise RuntimeError("SENSITIVE_SENTINEL")

    result = asyncio.run(server.apply_service_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "blocked" and result["preview_consumed"] is True
    assert "SENSITIVE_SENTINEL" not in str(result)
    controller.execute_plan.assert_not_called()


def test_unanswered_approval_returns_instead_of_hanging_the_client(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(station=SimpleNamespace(id="desk"),
                                                      action="restart")
    monkeypatch.setattr(server, "controller", controller)
    monkeypatch.setattr(server, "APPROVAL_SECONDS", 0.05)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            await asyncio.Event().wait()  # client never delivers the form answer

    result = asyncio.run(asyncio.wait_for(
        server.apply_service_action("preview", "a" * 64, Context()), 5,
    ))
    assert result["outcome"] == "cancelled" and result["preview_consumed"] is True
    controller.execute_plan.assert_not_called()


def test_approval_executes_consumed_plan_once(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(station=SimpleNamespace(id="desk"),
                                                      action="start")
    controller.execute_plan.return_value = {"outcome": "completed"}
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert "desk" in message and "start" in message
            return SimpleNamespace(action="accept", data=SimpleNamespace(approve=True))

    assert asyncio.run(server.apply_service_action("preview", "a" * 64, Context())) == {
        "outcome": "completed",
    }
    controller.take_plan.assert_called_once_with("preview", "a" * 64)
    controller.execute_plan.assert_called_once()


@pytest.mark.parametrize("approval_wait,dispatch_wait", [(301, 0), (1, 300)])
def test_expired_approval_reports_wait_without_extending_or_reusing_preview(
    monkeypatch: Any, approval_wait: int, dispatch_wait: int,
) -> None:
    now = [100.0]
    controller = Controller(None, writes=True, clock=lambda: now[0])
    station = Station("desk", "station-mini", "station.invalid", 22, "root",
                      Path("/PRIVATE/key"), Path("/PRIVATE/hosts"), False, "", "", "",
                      preauthorize_all_actions=False)
    plan_id = controller.store_plan(station, "start", "a" * 64)
    monkeypatch.setattr(server, "controller", controller)
    runner = Mock()
    controller.runner = runner
    execute_plan = controller.execute_plan

    def queued_execute(plan: Any) -> dict[str, Any]:
        now[0] += dispatch_wait
        return execute_plan(plan)

    monkeypatch.setattr(controller, "execute_plan", queued_execute)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert plan_id not in controller.plans
            now[0] += approval_wait
            return SimpleNamespace(action="accept", data=SimpleNamespace(approve=True))

    result = asyncio.run(server.apply_service_action(plan_id, "a" * 64, Context()))
    assert result["outcome"] == "blocked" and result["error"] == "Preview expired"
    assert result["approval_timing"]["remaining_at_prompt_seconds"] == 300
    assert result["approval_timing"]["approval_wait_seconds"] == approval_wait
    assert result["approval_timing"]["remaining_at_approval_seconds"] == max(0, 300 - approval_wait)
    assert result["approval_timing"]["execution_dispatch_seconds"] == dispatch_wait
    runner.assert_not_called()
    assert not controller.plans


def test_service_endpoint_cannot_approve_a_device_plan(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(request={"action": "config.select"})
    monkeypatch.setattr(server, "controller", controller)
    result = asyncio.run(server.apply_service_action("preview", "a" * 64, Mock()))
    assert result["outcome"] == "blocked"
    controller.execute_plan.assert_not_called()


def test_device_endpoint_cannot_approve_a_service_plan(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(request={})
    monkeypatch.setattr(server, "controller", controller)
    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Mock()))
    assert result["outcome"] == "blocked"
    controller.execute_plan.assert_not_called()


def test_device_approval_displays_action_not_private_values(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(
        station=SimpleNamespace(id="desk"), action="config.select", request={
            "action": "config.select", "params": {"binding": "speech", "option": "local"},
            "policy": {"private": "SENSITIVE_SENTINEL"},
        },
    )
    controller.execute_plan.return_value = {"outcome": "applied"}
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert "speech" in message and "local" in message and "desk" in message
            assert "SENSITIVE_SENTINEL" not in message
            return SimpleNamespace(action="accept", data=SimpleNamespace(approve=True))

    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "applied"
    controller.execute_plan.assert_called_once()


@pytest.mark.parametrize("action,params", [
    ("led.effect", {"red": 0, "green": 8, "blue": 0, "count": 1, "period_ms": 500}),
    ("audio.volume", {"percent": 10}),
    ("audio.play", {"asset": "chime", "duration_seconds": 1}),
])
def test_operator_preauthorization_needs_no_elicitation(monkeypatch: Any, action: str,
                                                       params: dict[str, Any]) -> None:
    controller = Mock()
    plan = SimpleNamespace(
        station=SimpleNamespace(id="desk", controls={"preauthorized_actions": [action]}),
        action=action, request={"action": action, "params": params},
    )
    controller.take_plan.return_value = plan
    controller.execute_plan.return_value = {"outcome": "applied"}
    monkeypatch.setattr(server, "controller", controller)
    assert asyncio.run(server.apply_station_action("preview", "a" * 64, object())) == {
        "outcome": "applied",
    }
    controller.take_plan.assert_called_once_with("preview", "a" * 64)
    controller.execute_plan.assert_called_once_with(plan)


@pytest.mark.parametrize("action", sorted(server.device_runtime.ACTIONS))
def test_explicit_all_action_preauthorization_skips_every_device_form(
    monkeypatch: Any, action: str,
) -> None:
    controller = Mock()
    plan = SimpleNamespace(
        station=SimpleNamespace(id="desk", preauthorize_all_actions=True, controls={}),
        action=action, request={"action": action, "params": {}},
    )
    controller.take_plan.return_value = plan
    controller.execute_plan.return_value = {"outcome": "applied"}
    monkeypatch.setattr(server, "controller", controller)
    monkeypatch.setattr(server.controls, "describe", lambda request: "synthetic impact")
    assert asyncio.run(server.apply_station_action("preview", "a" * 64, object())) == {
        "outcome": "applied",
    }
    controller.take_plan.assert_called_once_with("preview", "a" * 64)
    controller.execute_plan.assert_called_once_with(plan)


def test_station_status_lists_every_station_even_when_one_is_offline(monkeypatch: Any) -> None:
    def probe(station_id: str, probe: str) -> dict[str, Any]:
        assert probe == "health"
        if station_id == "hall":
            raise server.SafetyError("SSH unavailable or failed; inspect locally")
        return {"evidence_class": "analytical", "data": {"uptime_seconds": 5.0}}

    controller = Mock()
    controller.probe.side_effect = probe
    monkeypatch.setattr(server, "controller", controller)
    monkeypatch.setattr(server, "load_inventory", lambda _: {
        "desk": SimpleNamespace(id="desk", model="station-mini"),
        "hall": SimpleNamespace(id="hall", model="station-lite"),
    })
    monkeypatch.setattr(server.controls, "capabilities", lambda _, station_id: {
        "host": "SENSITIVE_SENTINEL", "writes_enabled": True,
        "allowed_actions": ["speech.say"] if station_id == "desk" else [],
        "preauthorize_all_actions": station_id == "desk",
    })
    result = asyncio.run(server.station_status())
    assert result == {"evidence_class": "analytical", "stations": [
        {"id": "desk", "model": "station-mini", "online": True, "uptime_seconds": 5.0,
         "writes_enabled": True, "allowed_actions": ["speech.say"],
         "preauthorize_all_actions": True},
        {"id": "hall", "model": "station-lite", "online": False,
         "error": "SSH unavailable or failed; inspect locally", "writes_enabled": True,
         "allowed_actions": [], "preauthorize_all_actions": False},
    ]}


def test_run_station_action_does_a_preauthorized_task_in_one_call(monkeypatch: Any) -> None:
    controller = Mock()
    controller.station.return_value = SimpleNamespace(native_mcp={})
    plan = SimpleNamespace(
        station=SimpleNamespace(id="desk", preauthorize_all_actions=True, controls={}),
        action="speech.say", request={"action": "speech.say", "params": {"text": "hi"}},
    )
    controller.take_plan.return_value = plan
    controller.execute_plan.return_value = {"outcome": "applied"}
    monkeypatch.setattr(server, "controller", controller)
    preview = Mock(return_value={"plan_id": "fresh", "expected_sha256": "a" * 64})
    monkeypatch.setattr(server.controls, "preview", preview)
    result = asyncio.run(server.run_station_action(
        "desk", "speech.say", {"text": "hi"}, object(),
    ))
    assert result["outcome"] == "applied"
    assert set(result["timing_ms"]) == {"preview", "apply", "total"}
    assert all(0 <= n <= result["timing_ms"]["total"] for n in result["timing_ms"].values())
    preview.assert_called_once_with(controller, "desk", "speech.say", {"text": "hi"})
    controller.take_plan.assert_called_once_with("fresh", "a" * 64)
    controller.execute_plan.assert_called_once_with(plan)


def test_run_station_action_stops_at_a_blocked_preview(monkeypatch: Any) -> None:
    controller = Mock()
    controller.station.return_value = SimpleNamespace(native_mcp={})
    monkeypatch.setattr(server, "controller", controller)
    monkeypatch.setattr(server.controls, "preview", Mock(side_effect=server.SafetyError(
        "Device action not permitted by the private station policy",
    )))
    result = asyncio.run(server.run_station_action("desk", "led.effect", {}, object()))
    assert result["outcome"] == "blocked" and "not permitted" in result["error"]
    controller.take_plan.assert_not_called()
    controller.execute_plan.assert_not_called()


def test_ask_station_speaks_one_answer_and_never_executes_question_as_a_command(
    monkeypatch: Any,
) -> None:
    controller = Mock()
    station = SimpleNamespace(controls={})
    controller.station.return_value = station
    monkeypatch.setattr(server, "controller", controller)
    monkeypatch.setattr(server.controls, "_check_permission", lambda *a: None)
    monkeypatch.setattr(server.station_assistant, "answer", lambda q: {
        "text": "Сейчас 14:35.", "source": "host_clock", "sources": []})
    speak = AsyncMock(return_value={"outcome": "applied", "do_not_retry": True})
    monkeypatch.setattr(server, "run_station_action", speak)
    result = asyncio.run(server.ask_station("desk", "Который час?", object()))
    assert result["text"] == "Сейчас 14:35." and result["outcome"] == "applied"
    speak.assert_awaited_once()
    assert speak.call_args.args[:3] == ("desk", "speech.say", {"text": "Сейчас 14:35."})
    controller.execute_plan.assert_not_called()


def test_preauthorization_does_not_cover_another_bounded_action(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(
        station=SimpleNamespace(id="desk", controls={"preauthorized_actions": ["led.effect"]}),
        action="audio.volume", request={"action": "audio.volume", "params": {"percent": 10}},
    )
    monkeypatch.setattr(server, "controller", controller)

    class Decline:
        async def elicit(self, message: str, schema: Any) -> Any:
            return SimpleNamespace(action="decline", data=None)

    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Decline()))
    assert result["outcome"] == "cancelled"
    controller.execute_plan.assert_not_called()


def test_replay_still_requires_native_approval_and_never_hides_its_scope(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(
        station=SimpleNamespace(id="desk"), action="led.replay", request={
            "action": "led.replay", "params": {"capture_id": "a" * 32},
            "policy": {"private": "SENSITIVE_SENTINEL"},
        },
    )
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert "25 aa" in message and "exactly once" in message
            assert "not a new color" in message and "SENSITIVE_SENTINEL" not in message
            return SimpleNamespace(action="decline", data=None)

    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "cancelled"
    controller.execute_plan.assert_not_called()


def test_pulse_requires_idle_confirmation_and_discloses_missing_readback(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(
        station=SimpleNamespace(id="desk"), action="led.pulse", request={
            "action": "led.pulse", "params": {"capture_id": "a" * 32, "channel": 1},
            "policy": {"private": "SENSITIVE_SENTINEL"},
        },
    )
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert "16/255" in message and "1-second" in message and "idle/dark" in message
            assert "not hardware readback" in message and "cannot be verified" in message
            assert "SENSITIVE_SENTINEL" not in message
            return SimpleNamespace(action="decline", data=None)

    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "cancelled"
    controller.execute_plan.assert_not_called()


def test_animation_approval_discloses_preset_timing_and_mapping(monkeypatch: Any) -> None:
    controller = Mock()
    controller.take_plan.return_value = SimpleNamespace(
        station=SimpleNamespace(id="desk"), action="led.animate", request={
            "action": "led.animate", "params": {"capture_id": "a" * 32, "mode": "rainbow_swirl"},
            "policy": {"private": "SENSITIVE_SENTINEL"},
        },
    )
    monkeypatch.setattr(server, "controller", controller)

    class Context:
        async def elicit(self, message: str, schema: Any) -> Any:
            assert "rainbow_swirl" in message and "6 seconds" in message and "16/255" in message
            assert "idle/dark" in message and "not calibrated" in message
            assert "not hardware readback" in message and "SENSITIVE_SENTINEL" not in message
            return SimpleNamespace(action="decline", data=None)

    result = asyncio.run(server.apply_station_action("preview", "a" * 64, Context()))
    assert result["outcome"] == "cancelled"
    controller.execute_plan.assert_not_called()


def test_stdio_handshake_tools_and_no_private_inventory() -> None:
    async def run() -> None:
        env = dict(os.environ)
        env.pop("ALICE_MCP_INVENTORY", None)
        env.pop("ALICE_MCP_ALLOW_WRITES", None)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "alice_mcp"], env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == {
                "get_capabilities", "list_stations", "station_status", "station_probe",
                "search_knowledge",
                "get_knowledge", "list_skills", "read_skill", "preview_service_action",
                "apply_service_action", "get_model_interfaces", "get_station_controls",
                "preview_station_action", "apply_station_action", "run_station_action",
                "ask_station",
                "get_capture_status", "start_job", "list_jobs", "cancel_job",
                "voice_listen_start", "voice_listen_stop", "voice_status", "get_voice_events",
            }
            result = await session.call_tool("list_stations", {})
            assert not result.isError
            assert result.structuredContent == {"stations": [], "evidence_class": "caller"}
            unsafe = await session.call_tool("station_probe", {
                "station_id": "desk", "probe": "cat-devices-json",
            })
            assert unsafe.structuredContent is not None
            assert unsafe.structuredContent["outcome"] == "blocked"
    asyncio.run(run())


def test_sigterm_stops_the_voice_listener_and_exits_cleanly() -> None:
    import json
    import signal
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != "ALICE_MCP_INVENTORY"}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    process = subprocess.Popen([sys.executable, "-m", "alice_mcp"], env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"}}}).encode() + b"\n")
    process.stdin.flush()
    assert json.loads(process.stdout.readline())["id"] == 1  # Serving: handlers installed.
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=30) == 0


def test_http_transport_needs_a_strong_url_secret_and_serves_one_post_per_call(
        monkeypatch: Any) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(server, "TRANSPORT", "stdio")  # Restored after the test.
    monkeypatch.setattr(server, "voice", SimpleNamespace(autostart=lambda: ran.append("auto"),
                                                         stop=lambda: ran.append("stop")))
    monkeypatch.setattr(server.signal, "signal", lambda *args: None)
    monkeypatch.setattr(server.mcp, "run", lambda transport: ran.append(transport))
    monkeypatch.setattr(server.mcp, "settings", server.mcp.settings.model_copy())
    for address, token in (("hub.invalid:8765", "short"), ("hub.invalid:8765", "a/" * 20),
                           ("hub.invalid", "t" * 32), ("hub.invalid:80", "t" * 32),
                           ("bad host:8765", "t" * 32)):
        monkeypatch.setenv("ALICE_MCP_HTTP", address)
        monkeypatch.setenv("ALICE_MCP_HTTP_TOKEN", token)
        with pytest.raises(SystemExit):
            server.main()
    assert ran == []  # Refused before the listener, the voice autostart or any socket.
    monkeypatch.setenv("ALICE_MCP_HTTP", "hub.invalid:8765")
    monkeypatch.setenv("ALICE_MCP_HTTP_TOKEN", "t" * 32)
    server.main()
    settings = server.mcp.settings
    assert ran == ["auto", "streamable-http", "stop"]
    assert (settings.host, settings.port) == ("hub.invalid", 8765)
    assert settings.streamable_http_path == "/" + "t" * 32 + "/mcp"
    assert settings.stateless_http and settings.json_response
    assert settings.transport_security is None  # The loopback Host allowlist would refuse LAN.
    assert server.get_capabilities()["transport"] == "streamable-http"


def test_http_endpoint_answers_only_on_the_secret_path(monkeypatch: Any) -> None:
    from starlette.testclient import TestClient

    monkeypatch.setattr(server, "TRANSPORT", "stdio")  # Restored after the test.
    monkeypatch.setattr(server.mcp, "settings", server.mcp.settings.model_copy())
    monkeypatch.setattr(server.mcp, "_session_manager", None)
    server.http_settings("localhost:8765", "s" * 32)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_stations", "arguments": {}}}
    headers = {"Accept": "application/json, text/event-stream", "Host": "localhost:8765"}
    with TestClient(server.mcp.streamable_http_app()) as client:
        assert client.post("/mcp", json=call, headers=headers).status_code == 404
        answer = client.post("/" + "s" * 32 + "/mcp", json=call, headers=headers)
    assert answer.status_code == 200
    assert answer.json()["result"]["structuredContent"]["evidence_class"] == "caller"


def test_all_runs_the_action_on_every_station_and_reports_each(monkeypatch: Any) -> None:
    stations = {"kitchen": None, "hall": None}
    monkeypatch.setattr(server, "load_inventory", lambda _: stations)

    def station(station_id: str) -> Any:
        if station_id not in stations:
            raise server.SafetyError("Unknown station")
        return SimpleNamespace(id=station_id, native_mcp={})

    monkeypatch.setattr(server.controller, "station", station)
    monkeypatch.setattr(server.controls, "bound_action", lambda station, action: action)
    previews: list[str] = []

    async def preview(station_id: str, action: str, parameters: Any) -> dict[str, Any]:
        previews.append(station_id)
        return ({"plan_id": station_id, "expected_sha256": "e" * 64} if station_id == "hall"
                else {"outcome": "blocked", "error": "offline"})

    async def apply(plan_id: str, expected: str, ctx: Any) -> dict[str, Any]:
        return {"outcome": "applied"}

    monkeypatch.setattr(server, "preview_station_action", preview)
    monkeypatch.setattr(server, "apply_station_action", apply)
    result = asyncio.run(server.run_station_action("all", "speech.say", {"text": "Ужин"}, Mock()))
    assert sorted(previews) == ["hall", "kitchen"]
    assert result["outcome"] == "mixed" and result["do_not_retry"] is True
    assert result["stations"]["hall"]["outcome"] == "applied"
    assert result["stations"]["kitchen"] == {**result["stations"]["kitchen"],
                                             "outcome": "blocked", "error": "offline"}


def test_http_callers_get_an_immediate_refusal_instead_of_an_unanswerable_form(
        monkeypatch: Any) -> None:
    monkeypatch.setattr(server, "TRANSPORT", "streamable-http")
    ctx = Mock()
    ctx.elicit = AsyncMock(side_effect=AssertionError("a form no HTTP caller can answer"))
    plan = SimpleNamespace(station=SimpleNamespace(id="desk"), expires=0.0)
    assert asyncio.run(server._approve(plan, ctx, "impact")) == {
        "outcome": "blocked", "error": "Native human approval unavailable",
        "preview_consumed": True}


def test_offline_server_starts_without_posix_only_modules_or_the_operator_experiment() -> None:
    # Native Windows has neither `resource` nor SIGHUP; knowledge and skills must still serve.
    import subprocess

    code = ("import signal, sys\n"
            "sys.modules['resource'] = None\n"
            "del signal.SIGHUP\n"
            "from alice_mcp import server\n"
            "ran = []\n"
            "server.mcp.run = lambda transport: ran.append(transport)\n"
            "server.main()\n"
            "assert ran == ['stdio']\n"
            "assert 'alice_mcp.vqe_experiment' not in sys.modules\n")
    env = {k: v for k, v in os.environ.items()
           if k not in {"ALICE_MCP_INVENTORY", "ALICE_MCP_HTTP"}}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    done = subprocess.run([sys.executable, "-c", code], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-400:]


def test_station_controls_lookup_never_blocks_the_event_loop(monkeypatch: Any) -> None:
    # A resident-agent station answers this over TLS: tens of seconds when it is off, during
    # which a tool run on the loop would freeze every other call and approval form.
    import threading

    seen: list[threading.Thread] = []

    def capabilities(controller: Any, station_id: str) -> dict[str, Any]:
        seen.append(threading.current_thread())
        return {"station_id": station_id}

    monkeypatch.setattr(server.controls, "capabilities", capabilities)

    async def run() -> tuple[dict[str, Any], threading.Thread]:
        return await server.get_station_controls("desk"), threading.current_thread()

    result, loop_thread = asyncio.run(run())
    assert result == {"station_id": "desk"} and seen and seen[0] is not loop_thread


def test_every_runtime_action_is_callable_through_the_tool_signature() -> None:
    # The tools validate `action` against this Literal: an action missing here is unreachable.
    from typing import get_args

    from alice_mcp import device_runtime

    assert set(get_args(server.DeviceAction)) == device_runtime.ACTIONS
