"""Google's side is imitated here: a WebSocket server and a search engine on this host."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from alice_mcp import gemini

pytest.importorskip("websockets")
from websockets.exceptions import ConnectionClosed  # noqa: E402
from websockets.sync.server import serve  # noqa: E402

Calls = list[dict[str, Any]]


def call(name: str, **given: str) -> dict[str, Any]:
    return {"toolCall": {"functionCalls": [{"id": "1", "name": name, "args": given}]}}


TALKS = {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": "AAAA"}}]}}}


class Google:
    """What it does with each question that comes, in turn."""

    def __init__(self) -> None:
        self.setups: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        self.asked: list[str] = []
        self.does: list[dict[str, Any] | None] = []  # None: nothing at all.
        self.searched: list[dict[str, list[str]]] = []
        self.results: list[dict[str, Any]] = []
        self.refuses, self.search = False, ""
        self.notes: list[dict[str, Any]] = []

    def talk(self, link: Any) -> None:
        self.keys.append(link.request.headers.get("x-goog-api-key"))
        try:
            self.setups.append(json.loads(link.recv())["setup"])
            if self.refuses:
                link.close(1011, "You exceeded your current quota")
                return
            link.send(json.dumps({"setupComplete": {}}))
            content = json.loads(link.recv())["clientContent"]
            assert content["turnComplete"] and len(content["turns"]) == 1
            self.asked.append(content["turns"][0]["parts"][0]["text"])
            if (does := self.does.pop(0)) is not None:
                link.send(json.dumps(does).encode())  # Google sends its JSON as bytes.
            link.recv()
        except ConnectionClosed:
            pass

    def note(self, event: str, **fields: Any) -> None:
        self.notes.append({"event": event, **fields})


@pytest.fixture
def google(monkeypatch: Any) -> Iterator[Google]:
    imitated = Google()

    class Search(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            imitated.searched.append(parse_qs(urlsplit(self.path).query))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"results": imitated.results}).encode())

        def log_message(self, *args: Any) -> None: ...

    site = HTTPServer(("localhost", 0), Search)
    imitated.search = f"http://localhost:{site.server_port}/search"
    with serve(imitated.talk, "localhost", 0) as server:
        monkeypatch.setattr(gemini, "URL", f"ws://localhost:{server.socket.getsockname()[1]}")
        threads = [threading.Thread(target=each.serve_forever, daemon=True)
                   for each in (server, site)]
        for thread in threads:
            thread.start()
        yield imitated
        site.shutdown()
        server.shutdown()
    site.server_close()


@pytest.fixture
def ask(google: Google) -> Callable[..., str | None]:
    vega = gemini.Gemini("synthetic", google.search, google.note)
    return lambda said, station="hall", hush=None: vega.answer(
        station, said, hush or threading.Event())


def test_a_question_is_answered_with_a_text_and_only_its_words_leave_the_home(
    google: Google, ask: Callable[..., str | None],
) -> None:
    google.does = [call("say", text="**Рассеянный** свет. 😀 См. https://x.org/a [1]")]
    assert ask("почему небо голубое") == "Рассеянный свет. См. 1"
    assert set(google.keys) == {"synthetic"}
    assert google.asked == ["Человек сейчас: почему небо голубое"]
    setup = json.dumps(google.setups[0], ensure_ascii=False)
    assert "hall" not in setup and time.strftime("%d.%m.%Y") in setup
    assert google.notes[0]["does"] == ["say"] and google.notes[0]["answered"]
    assert "небо" not in str(google.notes) and "свет" not in str(google.notes)


def test_what_may_have_changed_is_searched_for_and_answered_in_a_talk_of_its_own(
    google: Google, ask: Callable[..., str | None],
) -> None:
    google.results = [{"title": "Президент", "content": "и. о. с ноября " * 50},
                      {"title": "Выборы"}]
    google.does = [
        call("search", query="президент сейчас"), TALKS, call("say", text="Сейчас и. о.")]
    assert ask("кто президент") == "Сейчас и. о."  # What it says aloud is not waited for.
    assert google.searched == [{"q": ["президент сейчас"], "format": ["json"], "language": ["ru"]}]
    assert google.asked[1] == google.asked[2] and google.asked[2].endswith("\nВыборы")
    assert "и. о. с ноября" in google.asked[2] and len(google.asked[2]) < 500
    assert google.notes[0]["does"] == ["search", "say"]
    google.does = [call("search", query="снова")] * gemini.STEPS
    assert ask("кто президент") is None  # It never ends that by itself.
    google.does, google.results = [call("search", query="снова")], []
    vega = gemini.Gemini("synthetic", google.search + "?engines=a,b", google.note)
    assert vega.answer("hall", "кто президент", threading.Event()) is None
    assert google.notes[-1]["does"] == ["search"]
    assert google.searched[-1] == google.searched[-2] | {"engines": ["a,b"]}


def test_the_next_question_may_go_on_from_the_last_answers_on_that_station_alone(
    google: Google, ask: Callable[..., str | None], monkeypatch: Any,
) -> None:
    google.does = [call("say", text=text) for text in ("Толстой.", "35.", "Кому?", "Да.")]
    ask("кто написал войну и мир")
    ask("а сколько ему было лет")
    assert google.asked[1] == ("Человек раньше: кто написал войну и мир\nТы ответила: Толстой.\n"
                               "Человек сейчас: а сколько ему было лет")
    ask("а сколько ему было лет", "kitchen")
    monkeypatch.setattr(gemini, "RECALLS_S", 0.0)
    ask("а сколько ему было лет")
    assert google.asked[2:] == ["Человек сейчас: а сколько ему было лет"] * 2


@pytest.mark.parametrize("said, leaves", [
    ("включи джаз", False), ("Вега, а выключи свет", False), ("вызови такси", False),
    ("расскажи сказку", False), ("загадай загадку", False), ("что за песня", False),
    ("прочитай стих пушкина", False), ("", False), ("ну другую", False),
    ("придумай сказку про ежа", True), ("как включить блютуз на телефоне", True),
    ("что такое стихия", True), ("сколько стоит нефть", True)])
def test_an_order_does_not_leave_the_home(
    google: Google, ask: Callable[..., str | None], said: str, leaves: bool,
) -> None:
    google.does = [call("hand_over")]
    assert ask(said) is None  # The model gives back what it takes for one.
    assert bool(google.asked) is leaves and len(google.notes) == leaves


def test_whatever_goes_wrong_somebody_else_may_be_asked(
    google: Google, ask: Callable[..., str | None], monkeypatch: Any,
) -> None:
    monkeypatch.setattr(gemini, "LATE_S", 0.2)
    google.does = [None, call("say", text="Потому.")]
    assert ask("почему так") == "Потому."  # It is asked again beside one that does not answer.
    monkeypatch.setattr(gemini, "ANSWERS_S", 0.8)
    google.does = [TALKS] * gemini.TRIES
    assert ask("почему так") is None and google.notes[-1]["does"] == ["nothing"]
    hush = threading.Event()
    hush.set()
    assert ask("почему так", hush=hush) == ""  # Somebody has called her again: nobody is asked.
    monkeypatch.setattr(gemini, "ANSWERS_S", 4.0)
    google.refuses = True
    assert ask("почему так") is None and "ConnectionClosed" in google.notes[-1]["does"][0]
    monkeypatch.setattr(gemini, "URL", "ws://localhost:9")
    assert ask("почему так") is None and google.notes[-1]["does"][0].endswith("Error")


def test_the_connection_is_there_before_the_question(google: Google, monkeypatch: Any) -> None:
    vega = gemini.Gemini("synthetic", "", google.note)
    opened, real = list[Any](), vega._open
    monkeypatch.setattr(vega, "_open", lambda: opened.append(real()) or opened[-1])

    def closed(link: Any) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and link.state.name != "CLOSED":
            time.sleep(0.01)
        assert link.state.name == "CLOSED"

    for _ in range(3):
        vega.prepare()  # Three stations have heard the same call.
    assert vega.ready is not None and vega.ready.result(5) and len(opened) == 1
    google.does = [call("say", text="Да.")] * 2
    assert vega.answer("hall", "почему так", threading.Event()) == "Да."
    closed(opened[0])
    assert vega.ready.result(5) is opened[1]  # The next one waits already, but not for long.
    monkeypatch.setattr(gemini, "FRESH_S", 0.0)
    vega.prepare()
    closed(opened[1])
    assert vega.ready.result(5) is opened[2]
