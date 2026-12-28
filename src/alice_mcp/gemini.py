"""What neither the home nor its encyclopedia knows, Google's Gemini is asked, and «Вега» says it.

Only the words of such a question leave the home, with the last ones that she had from there: no
sound, no names, nothing that the home knows. The live model hands its whole answer to a function
within half a second; what it says itself comes no faster than speech. If that may have changed
since it was trained, it wants a search, for which there is the home's own SearXNG. An order it
gives back.
"""

from __future__ import annotations

import contextlib
import json
import queue
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from alice_mcp import signs

URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
MODEL = "models/gemini-4-live"  # Its free tier has no limit a day, only 65,000 tokens a minute.
OPENS_S, SEARCHES_S = 3.0, 4.0
ANSWERS_S, LATE_S = 4.0, 1.2  # For each of its steps: most take 0.3 to 0.7 s.
FRESH_S = 60.0  # A connection that nothing is said on is ended by Google after 120 s.
STEPS, TRIES = 4, 4  # Two searches and their answers; so many talks at once, of about seven.
RECALLS_S, RECALLS = 180.0, 3  # A question may go on from so many answers of hers.
FOUND, PART, LONGEST = 8, 300, 2000  # Results, and signs of one and of an answer.
UNSAID = re.compile(r"https?://\S+|[*_#`|<>{}\\~^\[\]\u2600-\u27bf\ufe0f\U00010000-\U0010ffff]")
DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
TELL = """Ты «Вега», голосовая помощница в домашней колонке. Отвечай по-русски, тепло и коротко:
одно-три предложения, как в разговоре. Рецепт или подробный рассказ, если о нём просят, может быть
длиннее. Всё это будет произнесено вслух: никакой разметки, списков, ссылок и смайликов. Числа, даты
и единицы пиши словами, иностранные слова — русскими буквами, как они звучат. Не здоровайся, не
повторяй вопрос и ничего не предлагай: ты умеешь только рассказывать. Вопрос записан на слух и может
быть с ошибками. Не знаешь — так и скажи. Отвечай только вызовом функции. Сейчас {now}."""
FUNCTIONS: list[dict[str, Any]] = [
    {"name": "say", "description": "Произнести ответ вслух.", "parameters": {
        "type": "OBJECT", "required": ["text"], "properties": {
            "text": {"type": "STRING", "description": "Весь ответ целиком"}}}},
    {"name": "search", "description":
        "Поискать в интернете, если ответ мог измениться за последние два года или ты не уверена:"
        " кто занимает должность, последние события и результаты, новинки, цены, расписание.",
     "parameters": {"type": "OBJECT", "required": ["query"], "properties": {
         "query": {"type": "STRING", "description": "Запрос для поисковика"}}}},
    {"name": "hand_over", "description":
        "Передать другой помощнице, если просят не рассказать, а сделать: включить или выключить"
        " прибор, музыку, фильм, позвонить, вызвать такси, заказать, спеть, поиграть; или"
        " спрашивают о том, чего ты не можешь знать: что сейчас играет, где телефон или посылка,"
        " что рядом с домом, какие пробки, что в календаре; или непонятно, о чём речь."}]
# What needs no such question: an order, and what Alice has recorded.
HERS = {*signs.ORDERS, *"""вызови закажи купи найди позвони набери сыграй играй поиграй давай спой
    покажи повтори почитай прочитай прочти""".split()}
RECORDED = re.compile(r"\b(?:сказк|стих(?:а|и|ов|отвор\w+)?\b|пес(?:н|ен)|подкаст|аудиокниг"
                      r"|анекдот|шутк|загад)")
POLITE = {"а", "и", "ну", "вега", "пожалуйста", "можешь", "ты"}


class Gemini:
    """One for all stations."""

    def __init__(self, key: str, search: str, log: Callable[..., None]) -> None:
        self.key, self.search, self.log = key, search, log
        self.pool = ThreadPoolExecutor(4)
        self.lock = threading.RLock()
        self.ready: Future[Any] | None = None  # A connection for the next question,
        self.since = 0.0  # opened then.
        self.past: dict[str, list[tuple[float, str, str]]] = {}  # What each station was told.

    def prepare(self) -> None:
        """A question may come in a moment: then it does not wait for the connection."""
        with self.lock:
            old = self.ready
            if old is not None and time.monotonic() - self.since < FRESH_S:
                return
            self.since, self.ready = time.monotonic(), self.pool.submit(self._open)
        if old is not None:
            self.pool.submit(lambda: old.result().close())

    def answer(self, station: str, said: str, hush: threading.Event) -> str | None:
        """What she says to that: nothing if `hush` is set meanwhile, None if this is not for
        Google or no answer came."""
        began, does = time.monotonic(), list[str]()
        past = [turn for turn in self.past.get(station, []) if began - turn[0] < RECALLS_S]
        words = [word for word in re.findall(r"\w+", said.lower()) if word not in POLITE]
        # One word, such as «другую», means what Alice does now, if it goes on from nothing here.
        if len(words) < 1 + (not past) or words[0] in HERS or (
                words[0] not in {"придумай", "сочини"} and RECORDED.search(said.lower())):
            return None
        # As turns of a talk these would tempt the model to talk, too, instead of calling `say`.
        before = "".join(f"Человек раньше: {asked}\nТы ответила: {told}\n"
                         for _, asked, told in past[-RECALLS:])
        question, text = f"{before}Человек сейчас: {said}", ""
        found = ""
        try:
            for _ in range(STEPS):
                name, given = self._called(question + found, hush)
                does.append(name)
                if name == "search" and (results := self._found(given["query"])):
                    found = "\nНайдено в интернете, больше не ищи, а ответь вызовом say:\n" + (
                        "\n".join(results))
                    continue
                if name == "say":
                    text = _plain(given["text"])
                    self.past[station] = [*past, (time.monotonic(), said, text)]
                break
        except Exception as error:  # The search engine is away.
            does.append(type(error).__name__)
        self.log("asked google", station=station, does=does, answered=bool(text),
                 after_s=round(time.monotonic() - began, 1))
        return "" if hush.is_set() else text or None

    def _called(self, question: str, hush: threading.Event) -> tuple[str, dict[str, str]]:
        """The function that the model calls for that, and what it gives to it. At times it talks
        first and calls it later or never: then it is asked once more beside that."""
        events, over = queue.SimpleQueue[tuple[str, dict[str, str] | None]](), threading.Event()
        until, late, tries, name = time.monotonic() + ANSWERS_S, 0.0, 0, ""
        try:
            while time.monotonic() < until and not hush.is_set():
                if tries < TRIES and (name or time.monotonic() > late):
                    tries, late = tries + 1, time.monotonic() + LATE_S
                    threading.Thread(target=self._ask, args=(question, events, over),
                                     daemon=True).start()
                elif name not in {"", "talk"}:
                    return name, {}  # It cannot be asked.
                name = ""
                with contextlib.suppress(queue.Empty):
                    name, given = events.get(timeout=0.1)
                    if given is not None:
                        return name, given
            return "nothing", {}
        finally:
            over.set()

    def _ask(self, question: str, events: queue.SimpleQueue[tuple[str, dict[str, str] | None]],
             over: threading.Event) -> None:
        """What the model does about it: a function with what it gives to it, or anything else."""
        try:
            with self.lock:
                self.prepare()
                ready, self.ready = self.ready, None
                self.prepare()  # For another attempt, or for the answer after a search.
            assert ready is not None
            link, talks = ready.result(OPENS_S), False
            try:
                link.send(json.dumps({"clientContent": {"turnComplete": True, "turns": [
                    {"role": "user", "parts": [{"text": question}]}]}}))
                while not over.is_set():
                    try:
                        message = json.loads(link.recv(timeout=0.1))
                    except TimeoutError:
                        continue
                    for call in message.get("toolCall", {}).get("functionCalls", []):
                        events.put((call["name"], call.get("args", {})))
                        return
                    if not talks and message.get("serverContent"):
                        talks = True
                        events.put(("talk", None))
            finally:
                link.close()
        except Exception as error:  # No internet, no quota, no such model.
            events.put((type(error).__name__, None))

    def _open(self) -> Any:
        from websockets.sync.client import connect

        # Its own way to be closed is `close`; as a context it belongs to no single block here.
        link = connect(URL, additional_headers={"x-goog-api-key": self.key}, open_timeout=OPENS_S,
                       close_timeout=1, max_size=1 << 20).__enter__()
        now = datetime.now()
        link.send(json.dumps({"setup": {
            "model": MODEL, "generationConfig": {"responseModalities": ["AUDIO"]},
            "systemInstruction": {"parts": [{"text": TELL.format(
                now=f"{DAYS[now.weekday()]}, {now:%d.%m.%Y, %H:%M}")}]},
            "tools": [{"functionDeclarations": FUNCTIONS}]}}))
        if "setupComplete" not in json.loads(link.recv(timeout=OPENS_S)):
            raise ConnectionError
        return link

    def _found(self, query: str) -> list[str]:
        about = urlencode({"q": query[:PART], "format": "json", "language": "ru"})
        address = f"{self.search}{'&' if '?' in self.search else '?'}{about}"
        with urllib.request.urlopen(address, timeout=SEARCHES_S) as answer:
            results = json.load(answer)["results"][:FOUND]
        return [" ".join(filter(None, (
            result.get("publishedDate"), result["title"], result.get("content"))))[:PART]
            for result in results]


def _plain(text: str) -> str:
    """As it can be said, whatever the model has written."""
    text = " ".join(UNSAID.sub(" ", text).split())
    return text if len(text) <= LONGEST else text[:text.rfind(".", 0, LONGEST) + 1]
