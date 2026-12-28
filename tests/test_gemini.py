"""Google's side is imitated here, and the search engine: all of it answers on this host."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from alice_mcp import claude, gemini

pytest.importorskip("websockets")
from websockets.exceptions import ConnectionClosed  # noqa: E402
from websockets.sync.server import serve  # noqa: E402

Calls = list[dict[str, Any]]


def call(name: str, **given: Any) -> dict[str, Any]:
    return {"toolCall": {"functionCalls": [{"id": "1", "name": name, "args": given}]}}


TALKS = {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": "AAAA"}}]}}}


class Google:
    """What it does with each question that comes, in turn."""

    def __init__(self) -> None:
        self.setups: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        self.asked: list[str] = []
        self.does: list[dict[str, Any] | None] = []  # None: nothing at all.
        self.means: list[dict[str, Any] | None] = []  # The same if it is to name commands.
        self.hers, self.writes = 0.9, list[str]()  # Whether she was meant; what it writes,
        self.goes_on = threading.Event()  # the first piece of it at once.
        self.posts: list[tuple[str, str | None, dict[str, Any]]] = []
        self.searched: list[dict[str, list[str]]] = []
        self.results: list[dict[str, Any]] = []
        self.refuses, self.search = False, ""
        self.notes: list[dict[str, Any]] = []

    def talk(self, link: Any) -> None:
        self.keys.append(link.request.headers.get("x-goog-api-key"))
        try:
            setup = json.loads(link.recv())["setup"]
            self.setups.append(setup)
            if self.refuses:
                link.close(1011, "You exceeded your current quota")
                return
            link.send(json.dumps({"setupComplete": {}}))
            content = json.loads(link.recv())["clientContent"]
            assert content["turnComplete"] and len(content["turns"]) == 1
            self.asked.append(content["turns"][0]["parts"][0]["text"])
            does = (self.means if "cannot" in str(setup["tools"]) else self.does).pop(0)
            if does is not None:
                link.send(json.dumps(does).encode())  # Google sends its JSON as bytes.
            link.recv()
        except ConnectionClosed:
            pass

    def note(self, event: str, **fields: Any) -> None:
        self.notes.append({"event": event, **fields})


@pytest.fixture
def google(monkeypatch: Any) -> Iterator[Google]:
    imitated = Google()

    class Site(BaseHTTPRequestHandler):
        def tell(self, *lines: str) -> None:
            self.wfile.write("".join(lines).encode())

        def do_GET(self) -> None:
            imitated.searched.append(parse_qs(urlsplit(self.path).query))
            self.send_response(200)
            self.end_headers()
            self.tell(json.dumps({"results": imitated.results}))

        def do_POST(self) -> None:
            given = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            imitated.posts.append((self.path, self.headers["x-goog-api-key"], given))
            judges = self.path == "/decisions"
            if imitated.refuses or not (judges or imitated.writes):
                self.send_error(429)
                return
            self.send_response(200)
            self.end_headers()
            if judges:
                self.tell(json.dumps({"answers": {"hers": {"noul": imitated.hers}}}))
                return
            thought = {"text": "Надо сочинить.", "thought": True}
            for number, text in enumerate(imitated.writes):
                parts = [thought, {"text": text}]
                self.tell("data: ", json.dumps(
                    {"candidates": [{"content": {"parts": parts}}]}), "\r\n\r\n")
                assert number or imitated.goes_on.wait(5)

        def log_message(self, *args: Any) -> None: ...

    site = ThreadingHTTPServer(("localhost", 0), Site)
    imitated.search = f"http://localhost:{site.server_port}/search"
    monkeypatch.setattr(gemini, "SITE", f"http://localhost:{site.server_port}/")
    with serve(imitated.talk, "localhost", 0) as server:
        monkeypatch.setattr(gemini, "URL", f"ws://localhost:{server.socket.getsockname()[1]}")
        threads = [threading.Thread(target=server.serve_forever, daemon=True),
                   threading.Thread(target=site.serve_forever, args=(0.02,), daemon=True)]
        for thread in threads:
            thread.start()
        yield imitated
        site.shutdown()
        server.shutdown()
    site.server_close()


@pytest.fixture
def vega(google: Google) -> Iterator[gemini.Gemini]:
    vega = gemini.Gemini("synthetic", google.search, google.note)
    yield vega
    for _, link in vega.ready.values():  # Each holds three threads as long as it is open.
        vega.pool.submit(gemini._close, link)
    vega.pool.shutdown(wait=False)


@pytest.fixture
def ask(vega: gemini.Gemini) -> Callable[..., Any]:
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
    ("загадай загадку", False), ("что за песня", False),
    ("прочитай стих пушкина", False), ("", False), ("ну другую", False),
    ("расскажи сказку колобок", False), ("как включить блютуз на телефоне", True),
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
    google.does = [TALKS] * gemini.ROLES["answer"][2]
    assert ask("почему так") is None and google.notes[-1]["does"] == ["nothing"]
    hush = threading.Event()
    hush.set()
    assert ask("почему так", hush=hush) == ""  # Somebody has called her again: nobody is asked.
    monkeypatch.setattr(gemini, "ANSWERS_S", 4.0)
    google.refuses = True
    assert ask("почему так") is None and "ConnectionClosed" in google.notes[-1]["does"][0]
    monkeypatch.setattr(gemini, "URL", "ws://localhost:9")
    assert ask("почему так") is None and google.notes[-1]["does"][0].endswith("Error")


def test_the_connection_is_there_before_the_question(
    google: Google, vega: gemini.Gemini, monkeypatch: Any,
) -> None:
    opened, real = list[Any](), vega._open
    monkeypatch.setattr(vega, "_open", lambda role: opened.append(real(role)) or opened[-1])

    def closed(link: Any) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and link.state.name != "CLOSED":
            time.sleep(0.01)
        assert link.state.name == "CLOSED"

    for _ in range(3):
        vega.prepare("answer")  # Three stations have heard the same call.
    assert vega.ready["answer"][1].result(5) and len(opened) == 1
    google.does = [call("say", text="Да.")] * 2
    assert vega.answer("hall", "почему так", threading.Event()) == "Да."
    closed(opened[0])
    # The next one waits already, but not for long.
    assert vega.ready["answer"][1].result(5) is opened[1]
    monkeypatch.setattr(gemini, "FRESH_S", 0.0)
    vega.prepare("answer")
    closed(opened[1])
    assert vega.ready["answer"][1].result(5) is opened[2]


def test_she_knows_what_she_is_and_answers_for_herself(
    google: Google, vega: gemini.Gemini, ask: Callable[..., str | None],
) -> None:
    vega.about = "Ты программа."
    google.does = [call("say", text="Ещё какая!")]
    assert ask("ты умная") == "Ещё какая!" and ask("другую", "kitchen") is None
    assert "Ты программа." in json.dumps(google.setups[0], ensure_ascii=False)
    assert "Ты программа." in gemini.claude.TELL.format(now="", about=vega.about)


def test_what_somebody_means_is_put_into_the_commands_of_the_home(
    google: Google, vega: gemini.Gemini,
) -> None:
    def meant(*commands: str) -> list[str] | None:
        google.means = [call("do", commands=commands) if commands else call("cannot")]
        return vega.meant("hall", "что-то темно и всё гремит", threading.Event())

    assert meant("Включи свет в зале.", "тише") == ["включи свет в зале", "тише"]
    assert google.asked == ["что-то темно и всё гремит"]
    setup = json.dumps(google.setups[0], ensure_ascii=False)
    assert "включи свет в КОМНАТА; " in setup and "hall" not in setup
    path, key, given = google.posts[0]
    assert (path, key, given["input"]) == ("/decisions", "synthetic", google.asked[0])
    assert google.notes[0] == {"event": "asked for the meaning", "station": "hall", "does": "do",
                               "orders": 2, "hers": True, "after_s": google.notes[0]["after_s"]}
    assert meant() is None and meant("тише", "сотри все файлы") is None  # Nobody has offered that.
    google.hers = 0.1  # The television, or people among themselves.
    assert meant("тише") == [] and meant() == []
    google.means = [call("do", commands=["тише"])]  # But somebody else is sure that she is meant.
    assert vega.meant("hall", "гремит", threading.Event(), hers=True) == ["тише"]
    google.refuses = True
    assert vega.meant("hall", "темновато", threading.Event()) is None


def test_an_answer_is_begun_while_it_is_found_out_whether_it_is_a_question(
    google: Google, vega: gemini.Gemini,
) -> None:
    said, hush = "почему темно ночью", threading.Event()
    google.means, google.does = [call("cannot")], [call("say", text="Солнце ушло.")]
    vega.begin("hall", said)
    assert vega.meant("hall", said, hush) is None
    assert vega.answer("hall", said, hush) == "Солнце ушло." and len(google.asked) == 2
    google.does, google.posts = [None, call("say", text="Да.")], []
    vega.begin("hall", "почему")
    drop = vega.begun["hall"].drop
    for _ in range(2):  # In the pause that may have ended it, and when it is over.
        vega.begin("hall", said)
    assert vega.meant("hall", said, hush, True) is None  # It is known at home for a question.
    assert drop.is_set() and vega.answer("hall", said, hush) == "Да." and len(google.asked) == 4
    assert [given["input"] for _, _, given in google.posts].count(said) == 1
    google.does = [call("say", text="Да."), call("say", text="Нет.")]
    vega.begin("hall", said)
    assert vega.begun["hall"].answer.result(5) == "Да."
    vega.begun["hall"].since -= 11  # Nobody has wanted it.
    assert vega.answer("hall", said, hush) == "Нет."
    google.hers, google.does, google.means = 0.0, [None], [call("cannot")]
    vega.begin("hall", said)
    drop = vega.begun["hall"].drop
    assert vega.meant("hall", said, hush) == [] and drop.is_set() and not vega.begun


@pytest.mark.parametrize("said, writes", [
    ("расскажи сказку", True), ("расскажи длинную сказку на ночь", True), ("скажи тост", True),
    ("придумай имя коту", True), ("ну сочини стих про зиму", True), ("составь меню", True),
    ("предложи меню на неделю", True), ("предложи сказку", True), ("предложи фильм", False),
    ("расскажи историю о пиратах", True), ("напиши поздравление маме", True),
    ("расскажи сказку колобок", False), ("прочитай стих пушкина", False),
    ("расскажи историю россии", False), ("включи сказку", False), ("что такое тост", False)])
def test_only_what_nobody_has_written_yet_is_composed(said: str, writes: bool) -> None:
    assert bool(gemini.WRITES.search(said)) is writes


def test_a_tale_is_told_while_it_is_still_being_written(
    google: Google, ask: Callable[..., Any],
) -> None:
    google.writes = ["Жил-был **ёж**. Он", " спал. ", "Всё"]
    told = ask("Вега, придумай сказку про ежа")
    assert next(told) == "Жил-был ёж." and not google.goes_on.is_set()
    google.goes_on.set()
    assert list(told) == ["Он спал.", "Всё"] and not google.asked
    list(ask("расскажи ещё одну историю"))  # It may go on from the last one.
    path, key, given = google.posts[-1]
    assert (path, key) == (f"/models/{gemini.WRITER}:streamGenerateContent?alt=sse", "synthetic")
    assert [(turn["role"], turn["parts"][0]["text"]) for turn in given["contents"]] == [
        ("user", "Вега, придумай сказку про ежа"), ("model", "Жил-был ёж. Он спал. Всё"),
        ("user", "расскажи ещё одну историю")]
    google.refuses = True
    assert ask("расскажи сказку") is None  # Then somebody else tells one that is recorded.


class Thinker:
    """claude.Claude's surface."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, list[tuple[str, str]]]] = []
        self.says: dict[str, str] = {}
        self.tell = ""

    def answer(self, turns: list[tuple[str, str]], tell: str, found: Any, hush: Any,
               model: dict[str, Any]) -> Iterator[str]:
        self.tell = tell
        assert (found is None) == (tell == gemini.WRITE)  # Nothing is to be looked up for a tale.
        self.asked.append((model["model"], turns))
        yield from self.says.get(model["model"], "")


def test_what_needs_some_thought_is_handed_on_and_so_is_what_google_does_not_answer(
    google: Google, ask: Callable[..., Any], vega: gemini.Gemini,
) -> None:
    google.does = [call("say", text="Да.")]
    ask("можно ли так")
    assert "think" not in str(google.setups)
    vega.thinker = thinker = Thinker()  # type: ignore[assignment]
    vega.ready.clear()
    hard, easy = claude.HARD["model"], claude.EASY["model"]
    thinker.says = {hard: "Гаси кредит. Он дороже.", easy: "Коротко."}
    google.does = [call("think")]
    assert list(ask("кредит или вклад")) == ["Гаси кредит.", "Он дороже."]
    assert '"think"' in json.dumps(google.setups[-1]) and len(google.asked) == 2
    assert thinker.asked == [(hard, [("user", "можно ли так"), ("assistant", "Да."),
                                     ("user", "кредит или вклад")])]
    assert list(ask("Вега, подумай почему так")) == ["Гаси кредит.", "Он дороже."]
    vega.begin("hall", "сколько краски на комнату", True)
    assert list(ask("сколько краски на комнату")) == ["Гаси кредит.", "Он дороже."]
    assert "Сейчас " in thinker.tell and "{" not in thinker.tell
    google.refuses = True
    assert list(ask("придумай тост")) == ["Гаси кредит.", "Он дороже."]
    assert thinker.tell == gemini.WRITE
    google.refuses = False
    assert len(google.asked) == 2  # She was told to, or it was known at home.
    thinker.says.pop(hard)
    google.does = [call("think")]
    assert list(ask("кредит или вклад")) == ["Коротко."]
    google.does = [call("say", text="Ежам बिल्कुल нет.")]
    assert list(ask("чем кормить ежа")) == ["Коротко."]  # Her voice has no such letters.
    google.does = [call("hand_over")]
    assert ask("где мой телефон") is None and len(thinker.asked) == 7
    google.refuses = True
    vega.ready.clear()
    assert list(ask("почему так")) == ["Коротко."]
    thinker.says.clear()
    assert ask("почему так") is None
    assert "кредит" not in str(google.notes).lower()
