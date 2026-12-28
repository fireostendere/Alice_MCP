"""What neither the home nor its encyclopedia knows, Google's Gemini is asked, and «Вега» says it.

Only the words of such a phrase leave the home, with the last answers that she had from there: no
sound, no names, nothing that the home knows. Three things are asked at once. Was that said to her
at all? Which of the home's own commands may it mean? And what is the answer, if it is a question?
The live model hands all that it has to say to a function within half a second; what it says itself
comes no faster than speech. If that may have changed since it was trained, it wants a search, for
which there is the home's own SearXNG. A tale or a poem comes from a text model, as it is written.
What needs more thought is left to Claude (claude.py), if there is a key for that.
"""

from __future__ import annotations

import contextlib
import json
import queue
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime
from itertools import chain
from typing import Any
from urllib.parse import urlencode

from alice_mcp import claude, router, signs

URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
MODEL = "models/gemini-4-live"  # Its free tier has no limit a day, only 65,000 tokens a minute.
SITE = "https://generativelanguage.googleapis.com/v1beta/"
JUDGE, WRITER = "gemini-decision-2", "gemini-3.1-flash-lite"
JUDGES_S, WRITES_S = 1.5, 8.0  # Mostly 0.35 s; the first sentence of a tale takes 0.7 to 4 s.
OPENS_S, SEARCHES_S = 3.0, 4.0
ANSWERS_S, LATE_S = 4.0, 1.2  # For each of its steps: most take 0.3 to 0.7 s.
ORDERS_S = 1.5  # The longest of 83 translations into orders took 0.65 s.
FRESH_S = 60.0  # A connection that nothing is said on is ended by Google after 120 s.
STEPS = 4  # Two searches and their answers.
RECALLS_S, RECALLS = 180.0, 3  # A question may go on from so many answers of hers.
KEEPS_S = 10.0  # An answer that was begun so long ago is for another time.
FOUND, PART, LONGEST = 8, 300, 2000  # Results, and signs of one and of an answer.
MOST = 4  # Commands in one phrase.
UNSAID = re.compile(r"https?://\S+|[*_#`|<>{}\\~^\[\]\u2600-\u27bf\ufe0f\U00010000-\U0010ffff]")
DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
TELL = """Ты «Вега», голосовая помощница в домашней колонке: умная, спокойная, с лёгким юмором,
когда он к месту. Отвечай по-русски, на «вы», тепло и коротко: одно-три предложения, как в живом
разговоре. Рецепт или подробный рассказ, если о нём просят, может быть длиннее. Всё это будет
произнесено вслух: никакой разметки, списков, ссылок и смайликов. Числа, даты и единицы пиши
словами, иностранные слова — русскими буквами, как они звучат. Не здоровайся, не повторяй вопрос и
ничего не предлагай: ты умеешь только рассказывать. Вопрос записан на слух и может быть с ошибками.
Не знаешь — так и скажи. Отвечай только вызовом функции. {about} Сейчас {now}."""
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
COMMANDS = """Ты переводишь просьбы людей к домашней колонке в команды, которые дом умеет
выполнять. Всегда отвечай только вызовом функции. Сейчас {now}. В записи речи нет знаков препинания,
вопрос может выглядеть как утверждение: «свет в спальне горит», «принтер выключен», «в детской не
холодно», «пылесос закончил» значат вопрос о доме, а не приказ. Дом умеет:
{commands}
Названо только неудобство или намёк («темно», «сыро», «мы без молока») — выбери команду, которая
помогает: жарко — «включи кондиционер на охлаждение», холодно — «включи обогреватель», слишком сухо
или не хватает влаги — «выключи осушитель». Прибор могут назвать неточно:
люстра, торшер и гирлянда — это свет, увлажнитель — осушитель. Но цвет, число, место и режим терять
нельзя: если их некуда поставить, это cannot. У света есть режимы: рассвет, закат, вечеринка, игра,
вечерний, романтика, свеча, северное сияние, сказочные огни, рождество, чтение; «клубный свет» — это
«включи режим вечеринка». Не назвали комнату — не пиши её. Приветствие,
прощание, благодарность и разговор — не команды. Нет команды именно о том, о чём просят или
спрашивают, — тоже cannot. Не добавляй команд, о которых не просили, и не меняй их слов. Числа и
время пиши словами: «на семь тридцать»."""
DOES: list[dict[str, Any]] = [
    {"name": "do", "description": "Одна или несколько команд из списка, по порядку. Слова "
        "ЗАГЛАВНЫМИ замени нужным, остальное не меняй.", "parameters": {
            "type": "OBJECT", "required": ["commands"], "properties": {
                "commands": {"type": "ARRAY", "items": {"type": "STRING"}}}}},
    {"name": "cannot", "description": "Ни одна команда из списка не подходит."}]
THINK = {"name": "think", "description":
         "Передать вопрос той, что умеет считать и рассуждать. Обязательно, если нужно хоть что-то"
         " посчитать или прикинуть: числа, даты, деньги, время, сколько чего купить; если это "
         "задача или загадка на логику, сравнение и выбор, совет, от которого что-то зависит, "
         "план, спорное или запутанное."}
# In so many talks at once: Google allows about seven.
ROLES = {"answer": (TELL, FUNCTIONS, 4, ANSWERS_S), "orders": (COMMANDS, DOES, 2, ORDERS_S)}
# Whether it was said to her at all. With this wording and limit 13 of 14 scraps of other people's
# talk were known for what they were, and none of 128 requests was taken for one.
ASIDE, HARDLY = {
    "type": "noul", "instructions":
        "The speaker thought that its name was called and then heard this. Could a person at home "
        "want something from the speaker with these words, even if only hinted, asked in passing "
        "or very short?",
    "criteria": {
        "true_description":
            "Possible: an order, a question about the home, weather, time, news, the world, a "
            "complaint about light, air, warmth or loudness, a wish, a greeting.",
        "false_description":
            "Impossible: people talk to each other, on the phone or on television, or it is "
            "advertising; nothing here can be done or answered by a speaker."}}, 0.16
WRITE = """Ты «Вега», голосовая помощница в домашней колонке, и тебя просят что-то сочинить. Начни
сразу, без вступления, и ничего не спрашивай в конце. Всё это будет произнесено вслух: только слова
и знаки препинания, никакой разметки, заголовков, списков и смайликов. Числа пиши словами,
иностранные слова — русскими буквами. Сказка и рассказ добрые, на полторы минуты, не длиннее
полутора тысяч знаков; остальное короче."""
# Not a tale or a poem that somebody else has written: «расскажи сказку колобок».
WRITES = re.compile(
    r"^(?:\w+ ){0,2}?(?:(?:сочини|придумай|напиши)\b"
    r"|(?:расскажи|скажи|сделай|составь|подготовь|предложи) "
    r"(?:\w+ ){0,4}?(?:(?:сказк\w+|стих|стишок|истори\w+|рассказ)(?: (?:на ночь|про|о|об|для)\b|$)"
    r"|тост\b|поздравлени|меню\b))")
THINKS = re.compile(r"^(?:(?:а|ну|вега|пожалуйста) )*(?:подумай|обдумай|порассуждай|поразмысли)\b")
SENTENCE = re.compile(r"[.!?…]+[»\")]*\s")
# One of 60 answers went on in Hindi. What her voice cannot say is no answer.
STRANGE = re.compile(r"[^\W\d_A-\u024f\u0370-\u04ff]")
# What needs no such question: an order, and what Alice has recorded.
HERS = {*signs.ORDERS, *"""вызови закажи купи найди позвони набери сыграй играй поиграй давай спой
    покажи повтори почитай прочитай прочти""".split()}
RECORDED = re.compile(r"\b(?:сказк|стих(?:а|и|ов|отвор\w+)?\b|пес(?:н|ен)|подкаст|аудиокниг"
                      r"|анекдот|шутк|загад)")
POLITE = {"а", "и", "ну", "вега", "пожалуйста", "можешь", "ты"}


class Gemini:
    """One for all stations."""

    def __init__(self, key: str, search: str, log: Callable[..., None],
                 thinker: claude.Claude | None = None, about: str = "") -> None:
        self.key, self.search, self.log, self.thinker = key, search, log, thinker
        self.about = about  # What either is told of her, or it would make something up.
        self.pool = ThreadPoolExecutor(16)
        self.lock = threading.RLock()
        # A connection for the next question in each role, and when it was opened.
        self.ready: dict[str, tuple[float, Future[Any]]] = {}
        self.past: dict[str, list[tuple[float, str, str]]] = {}  # What each station was told.
        self.begun: dict[str, _Begun] = {}  # While it is not known yet whether one is wanted.

    def prepare(self, *roles: str) -> None:
        """A question may come in a moment: then it does not wait for the connection."""
        for role in roles or ROLES:
            with self.lock:
                since, old = self.ready.get(role, (0.0, None))
                if old is not None and time.monotonic() - since < FRESH_S:
                    continue
                self.ready[role] = time.monotonic(), self.pool.submit(self._open, role)
            if old is not None:
                self.pool.submit(_close, old)

    def begin(self, station: str, said: str, hard: bool = False) -> None:
        """The answer to what may turn out to be a question, while that is found out, or while
        somebody may go on. If it is known already that this one is `hard`, whoever can think is
        asked at once."""
        begun = self._begun(station, said)
        if begun is None:
            begun = _Begun(self, station, said, hard)
            begun.aside = self.pool.submit(self._aside, said)
        self.begun[station] = begun

    def _begun(self, station: str, said: str) -> _Begun | None:
        """What was begun for these very words. Anything else is dropped."""
        begun = self.begun.pop(station, None)
        if begun and (begun.said != said or time.monotonic() - begun.since > KEEPS_S):
            begun.drop.set()
            return None
        return begun

    def meant(self, station: str, said: str, hush: threading.Event,
              question: bool = False, hers: bool = False) -> list[str] | None:
        """The home's own commands that mean this: none if it was hardly said to her, unless it is
        known to be `hers`, None if it is no such request, or known to be a `question`."""
        began, name, given = time.monotonic(), "", dict[str, Any]()
        begun = self.begun.get(station)
        aside = (begun.aside if begun and begun.said == said
                 else self.pool.submit(self._aside, said))
        if not question:
            name, given = self._called(said, hush, "orders")
        orders = [router.known(str(each)) for each in given.get("commands", [])][:MOST]
        if not all(orders):
            orders = []  # Nothing that nobody has offered.
        hers = hers or not aside.result()
        if (orders or not hers) and (begun := self.begun.pop(station, None)):
            begun.drop.set()
        self.log("asked for the meaning", station=station, does=name, orders=len(orders), hers=hers,
                 after_s=round(time.monotonic() - began, 1))
        return [] if not hers else orders or None

    def _aside(self, said: str) -> bool:
        """Whether this was hardly said to her: people talk, or a television."""
        try:
            with self._post("decisions", JUDGES_S, {
                    "model": JUDGE, "input": said, "questions": {"hers": ASIDE}}) as told:
                return bool(json.load(told)["answers"]["hers"]["noul"] < HARDLY)
        except Exception as error:
            self.log("not judged", error=type(error).__name__)
            return False

    def _post(self, path: str, seconds: float, content: dict[str, Any]) -> Any:
        return urllib.request.urlopen(urllib.request.Request(
            SITE + path, json.dumps(content).encode(),
            {"x-goog-api-key": self.key, "Content-Type": "application/json"}), timeout=seconds)

    def answer(self, station: str, said: str, hush: threading.Event) -> str | Iterator[str] | None:
        """What she says to that, or its sentences while they are still being written: nothing if
        `hush` is set meanwhile, None if this is for nobody here or no answer came."""
        begun = self._begun(station, said) or _Begun(self, station, said, False)
        while not wait([begun.answer], 0.05).done:
            if hush.is_set():
                begun.drop.set()
                return ""
        told = begun.answer.result()
        if hush.is_set():
            return ""
        if isinstance(told, str):
            self._keep(station, said, told)
        return told if told is None or isinstance(told, str) else self._kept(station, said, told)

    def _kept(self, station: str, said: str, sentences: Iterator[str]) -> Iterator[str]:
        told = []
        try:
            for each in sentences:
                told.append(each)
                yield each
        finally:
            self._keep(station, said, " ".join(told))

    def _keep(self, station: str, said: str, told: str) -> None:
        self.past[station] = [*self._recent(station), (time.monotonic(), said, told)]

    def _recent(self, station: str) -> list[tuple[float, str, str]]:
        now = time.monotonic()
        return [turn for turn in self.past.get(station, []) if now - turn[0] < RECALLS_S][-RECALLS:]

    def _answer(self, station: str, said: str, hush: threading.Event,
                hard: bool) -> str | Iterator[str] | None:
        began, does, past = time.monotonic(), list[str](), self._recent(station)
        turns = [turn for _, asked, told in past for turn in (("user", asked), ("assistant", told))]
        turns, low = [*turns, ("user", said)], " ".join(re.findall(r"\w+", said.lower()))

        def written(who: str, pieces: Iterator[str]) -> Iterator[str] | None:
            """Its sentences, as soon as there is one."""
            sentences = _sentences(pieces)
            first = next(sentences, None)
            self.log("writes", station=station, who=who, does=does, answered=first is not None,
                     after_s=round(time.monotonic() - began, 1))
            return None if first is None else chain([first], sentences)

        def thought(model: dict[str, Any], tell: str = claude.TELL) -> Iterator[str] | None:
            return self.thinker and written(model["model"], self.thinker.answer(
                turns, tell.format(now=_now(), about=self.about),
                None if tell == WRITE else self._found, hush, model)) or None

        if (hard or THINKS.search(low)) and (answer := thought(claude.HARD)):
            return answer
        if WRITES.search(low) and (answer := written(WRITER, self._composed(turns, hush))
                                   or thought(claude.HARD, WRITE)):  # It can rhyme.
            return answer
        words = [word for word in low.split() if word not in POLITE]
        # One word, such as «другую», means what Alice does now, if it goes on from nothing here,
        # but «ты гугл» is a question to «Вега».
        alone = len(words) == 1 and not past and "ты" not in low.split()
        if not words or alone or words[0] in HERS or (
                words[0] not in {"придумай", "сочини"} and RECORDED.search(low)):
            return None
        # As turns of a talk these would tempt the model to talk, too, instead of calling `say`.
        before = "".join(f"Человек раньше: {asked}\nТы ответила: {told}\n"
                         for _, asked, told in past)
        question, text, name = f"{before}Человек сейчас: {said}", "", ""
        found = ""
        try:
            for _ in range(STEPS):
                name, given = self._called(question + found, hush)
                does.append(name)
                if name == "search" and (results := self._found(given["query"])):
                    found = "\nНайдено в интернете, больше не ищи, а ответь вызовом say:\n" + (
                        "\n".join(results))
                    continue
                if name == "say" and not STRANGE.search(given["text"]):
                    text = _plain(given["text"])
                break
        except Exception as error:  # The search engine is away.
            does.append(type(error).__name__)
        self.log("asked google", station=station, does=does, answered=bool(text),
                 after_s=round(time.monotonic() - began, 1))
        if hush.is_set() or text or name == "hand_over":
            return "" if hush.is_set() else text or None
        return name == "think" and thought(claude.HARD) or thought(claude.EASY)

    def _composed(self, turns: list[tuple[str, str]], hush: threading.Event) -> Iterator[str]:
        """A tale, a poem, a toast: piece by piece, as it is being written."""
        try:
            with self._post(f"models/{WRITER}:streamGenerateContent?alt=sse", WRITES_S, {
                    "systemInstruction": {"parts": [{"text": WRITE}]},
                    "contents": [{"role": "user" if role == "user" else "model",
                                  "parts": [{"text": words}]} for role, words in turns],
                    "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}}}) as lines:
                for line in lines:
                    if hush.is_set():
                        return
                    if line.startswith(b"data:"):
                        for part in json.loads(line[5:])["candidates"][0].get("content", {}).get(
                                "parts", []):
                            if not part.get("thought"):
                                yield part.get("text", "")
        except Exception as error:  # What has been written so far is told.
            self.log("not composed", error=type(error).__name__)

    def _called(self, question: str, hush: threading.Event,
                role: str = "answer") -> tuple[str, dict[str, Any]]:
        """The function that the model calls for that, and what it gives to it. At times it talks
        first and calls it later or never: then it is asked once more beside that."""
        events, over = queue.SimpleQueue[tuple[str, dict[str, Any] | None]](), threading.Event()
        _, _, most, seconds = ROLES[role]
        until, late, tries, name = time.monotonic() + seconds, 0.0, 0, ""
        try:
            while time.monotonic() < until and not hush.is_set():
                if tries < most and (name or time.monotonic() > late):
                    tries, late = tries + 1, time.monotonic() + LATE_S
                    threading.Thread(target=self._ask, args=(question, role, events, over),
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

    def _ask(self, question: str, role: str,
             events: queue.SimpleQueue[tuple[str, dict[str, Any] | None]],
             over: threading.Event) -> None:
        """What the model does about it: a function with what it gives to it, or anything else."""
        try:
            with self.lock:
                self.prepare(role)
                _, ready = self.ready.pop(role)
                if role == "answer":
                    self.prepare(role)  # For another attempt, or for the answer after a search.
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

    def _open(self, role: str) -> Any:
        from websockets.sync.client import connect

        # Its own way to be closed is `close`; as a context it belongs to no single block here.
        link = connect(URL, additional_headers={"x-goog-api-key": self.key}, open_timeout=OPENS_S,
                       close_timeout=1, max_size=1 << 20).__enter__()
        tell, functions, _, _ = ROLES[role]
        link.send(json.dumps({"setup": {
            "model": MODEL, "generationConfig": {"responseModalities": ["AUDIO"]},
            "systemInstruction": {"parts": [{"text": tell.format(
                now=_now(), about=self.about, commands="; ".join(router.offers()))}]},
            "tools": [{"functionDeclarations": [
                *functions, *([THINK] if self.thinker and role == "answer" else [])]}]}}))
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


class _Begun:
    """An answer in the making, which may be dropped."""

    aside: Future[bool]  # Whether it was hardly wanted from her, if that is not known yet.

    def __init__(self, google: Gemini, station: str, said: str, hard: bool) -> None:
        self.said, self.since, self.drop = said, time.monotonic(), threading.Event()
        self.answer = google.pool.submit(google._answer, station, said, self.drop, hard)


def _close(link: Future[Any]) -> None:
    link.result().close()


def _now() -> str:
    now = datetime.now()
    return f"{DAYS[now.weekday()]}, {now:%d.%m.%Y, %H:%M}"


def _sentences(pieces: Iterator[str]) -> Iterator[str]:
    """As they can be said, whatever the model has written."""
    text = ""
    for piece in chain(pieces, ("\n",)):
        text += piece
        while end := SENTENCE.search(text):
            if sentence := _plain(text[:end.end()]):
                yield sentence
            text = text[end.end():]
    if rest := _plain(text):
        yield rest


def _plain(text: str) -> str:
    """As it can be said, whatever the model has written."""
    text = " ".join(UNSAID.sub("", text).split())
    return text if len(text) <= LONGEST else text[:text.rfind(".", 0, LONGEST) + 1]
