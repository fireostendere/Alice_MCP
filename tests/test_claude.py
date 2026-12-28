"""Anthropic's side is imitated here: its Messages API is a server on this host."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from alice_mcp import claude

pytest.importorskip("anthropic")


class Anthropic:
    """What it writes for each request that comes, in turn: a text, or what it searches for."""

    def __init__(self) -> None:
        self.asked: list[tuple[dict[str, str], dict[str, Any]]] = []
        self.does: list[str | dict[str, Any]] = []  # None left: it is overloaded.
        self.url = ""
        self.notes: list[dict[str, Any]] = []

    def note(self, event: str, **fields: Any) -> None:
        self.notes.append({"event": event, **fields})


@pytest.fixture
def anthropic() -> Iterator[Anthropic]:
    imitated = Anthropic()

    class Site(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            given = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            imitated.asked.append(({k.lower(): v for k, v in self.headers.items()}, given))
            if not imitated.does:
                self.send_error(400)
                return
            does = imitated.does.pop(0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            block, deltas, stop = ({"type": "text", "text": ""}, [
                {"type": "text_delta", "text": word + " "} for word in does.split()
            ], "end_turn") if isinstance(does, str) else ({
                "type": "tool_use", "id": "toolu_1", "name": "search", "input": {}}, [
                {"type": "input_json_delta", "partial_json": json.dumps(does)}], "tool_use")
            for event in (
                {"type": "message_start", "message": {
                    "id": "msg_1", "type": "message", "role": "assistant", "model": "synthetic",
                    "content": [], "stop_reason": None, "stop_sequence": None,
                    "usage": {"input_tokens": 1, "output_tokens": 1}}},
                {"type": "content_block_start", "index": 0, "content_block": block},
                *({"type": "content_block_delta", "index": 0, "delta": each} for each in deltas),
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                 "usage": {"output_tokens": 2}}, {"type": "message_stop"}):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

        def log_message(self, *args: Any) -> None: ...

    site = ThreadingHTTPServer(("localhost", 0), Site)
    imitated.url = f"http://localhost:{site.server_port}"
    threading.Thread(target=site.serve_forever, args=(0.02,), daemon=True).start()
    yield imitated
    site.shutdown()
    site.server_close()


TURNS = [("user", "сколько лет президенту"), ("assistant", "Семьдесят."), ("user", "а жене")]


@pytest.mark.parametrize("model", [claude.HARD, claude.EASY])
def test_it_looks_for_what_is_new_and_then_answers_piece_by_piece(
    anthropic: Anthropic, model: dict[str, Any],
) -> None:
    thinker = claude.Claude("synthetic", anthropic.note, anthropic.url)
    anthropic.does, searched = [{"query": "жена президента"}, "Ей сорок."], list[str]()

    def found(query: str) -> list[str]:
        searched.append(query)
        return ["Ей 40", "Свадьба"]

    told = thinker.answer(TURNS, "Сейчас понедельник.", found, threading.Event(), model)
    assert list(told) == ["Ей ", "сорок. "] and searched == ["жена президента"]
    headers, first = anthropic.asked[0]
    assert headers["x-api-key"] == "synthetic" and first["model"] == model["model"]
    assert first["messages"] == [{"role": role, "content": text} for role, text in TURNS]
    assert first["system"] == "Сейчас понедельник." and first["tools"] == [claude.SEARCH]
    again = anthropic.asked[1][1]
    assert again["messages"][:2] == first["messages"][:2] and "tools" not in again
    assert again["messages"][2] == {"role": "user", "content": (
        "а жене\n\nНайдено в интернете, больше не ищи:\nЕй 40\nСвадьба")}
    assert anthropic.notes == []


def test_whatever_goes_wrong_nobody_waits(
    anthropic: Anthropic,
) -> None:
    thinker, hush = claude.Claude("synthetic", anthropic.note, anthropic.url), threading.Event()

    def away(query: str) -> list[str]:
        raise OSError

    anthropic.does = [{"query": "x"}, "Не знаю."]
    assert list(thinker.answer(TURNS, "", away, hush, claude.EASY)) == ["Не ", "знаю. "]
    assert "не работает" in str(anthropic.asked[1][1]["messages"][-1])
    assert list(thinker.answer(TURNS, "", away, hush, claude.EASY)) == []
    assert anthropic.notes == [{"event": "claude has not answered", "error": "BadRequestError",
                                "model": claude.EASY["model"]}]
    anthropic.does = ["Раз два три"]
    told = thinker.answer(TURNS, "", None, hush, claude.HARD)
    assert next(told) == "Раз " and "tools" not in anthropic.asked[-1][1]
    hush.set()
    assert list(told) == []  # Somebody has called her again.
