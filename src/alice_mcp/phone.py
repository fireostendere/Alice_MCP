"""Messages between Telegram and the stations: «Сообщение из Телеграма от Саши: буду через час»
(docs/SMART_HOME.md).

This program asks a bot for what is new, so nothing of that passes Home Assistant and its history.
Only who was invited may write to it and gets something from it. What is written is private: none of
it is logged, and nobody else is told. Only the last message is kept, in memory.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import secrets
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from alice_mcp import alarms, letters, owners

Tell = Callable[[str, Callable[[str], str]], list[str] | None]
FAILS = (OSError, ValueError, http.client.HTTPException)
GONE_S = 15  # Telegram has taken it by then.
HOLDS_S = 50  # It answers so late if there is nothing new.
LATELY = timedelta(hours=12)  # So long «ответь, что …» needs no name.
NIGHT, CALM = "Сейчас ночь, скажу утром.", "Просили не беспокоить, скажу позже."
LATER = "Сейчас сказать не получается, скажу позже."
LOST, UNSURE = "Не получилось отправить.", "Телеграм не отвечает. Не знаю, ушло ли сообщение."
NEWS = "Новых сообщений из Телеграма нет."
# What the bot writes.
ONLY_TEXT = "Понимаю только текст."
NAME = "Как вас зовут дома? Напишите только имя, русскими буквами."
TAKEN = "Это имя уже занято. Напишите другое, которое дома ни с кем не спутают."
WELCOME = ("Хорошо, дома вы {}. Что вы сюда напишете, «Вега» скажет вслух во всех комнатах, а ответ"
           " придёт сюда. Имя меняет /name.")
HELP = "Напишите сообщение, и «Вега» скажет его дома. Имя меняет /name."
MORE_HELP = " Ссылку для кого-то из домашних даёт /invite, а «/remove Маша» её отнимает."
INVITES = ("Перешлите это тому, кого зовёте. Ссылка сработает один раз и до завтра:"
           " https://t.me/{}?start={}")
UNSAVED = "Не получилось сохранить. Попробуйте ещё раз."
LONG = "Дальше не читаю, сообщение длинное."
LONGEST = 600  # So many letters are read aloud.
_NAME = re.compile(r"[а-яё]{2,15}(?:[ -][а-яё]{2,15})?", re.IGNORECASE)
_WAKES = re.compile(r"(?:вега|алиса|яндекс)\b", re.IGNORECASE)  # The stations, whenever it is said.

_POLITE = r"(?:(?:а|и|ну|ка|вега|vega|пожалуйста|слушай|давай)\b\W*)*"
_WAY = r"(?:в|по|через|из) (?:телеграм\w*|телег\w*|тг)\b"
_MOBILE = r"на (?:телефон|мобильн\w+)\b"
# What may stand between the order and the words, in any order.
_FILLS = re.compile(rf"(?:(?P<way>{_WAY})|(?P<mobile>{_MOBILE})|(?P<thing>(?:мо[её] |последнее )?"
                    r"(?:сообщение|ответ)\b(?! (?:на|в|по)\b(?! теле)))"
                    r"|(?:в ответ|на (?:его |е[её] |это |последнее )?сообщение|для|ка"
                    r"|пожалуйста)\b)\W*", re.IGNORECASE)
_ORDER = re.compile(rf"\W*{_POLITE}(?P<do>напиши|ответь|отправь|пошли|скинь|кинь|передай|скажи"
                    r"|сообщи)(?:те)?\b(?P<so>\W*)", re.IGNORECASE)
_THAT = re.compile(r"(что|чтобы|пусть)\b(?!\W(?:нибудь|то|либо)\b)\W*", re.IGNORECASE)
_ANY = re.compile(r"(?:что\W(?:нибудь|то|либо)|на (?:\w+ )?вопрос\w*)", re.IGNORECASE)
_HIM = {"ему", "ей", "им"}
# «Ответь, что такое любовь» asks her, and nobody is to be told.
_ASKS = re.compile(
    r"(?:так(?:ое|ой|ая|ие)|значит|означает|за|делать|делает|нового|интересного|хорошего|находится"
    r"|происходит|произошло|случилось|это (?:такое|за|значит|было)|идет по|там (?:с|за|у|в|дела\w+)"
    r"|будет (?:завтра|если|дальше|потом|с)|было (?:вчера|дальше|потом|до|в)"
    r"|(?:(?:мне|тебе|нам|вам|лучше|еще|ещё) )?\w+(?:ть|ти|чь)"
    r"|(?:он|она|они|ты|вы) (?:там |сейчас )?(?:с?дела|сказал|говор|хоч|хот|ест\b|ел\b|напис|пиш"
    r"|дума|люб|уме|зна|мож|буде(?:шь|те)|купи|вид|слыш)\w*)\b"
    r"|(?:лучше|хуже|больше|меньше|\w+ее)\b.* или\b", re.IGNORECASE)
_SHORT = r"(?:хорошо|ладно|да|нет|ок|окей|жд[её]м|жду|спасибо|понял[аи]?|договорились|конечно)"
_SHORTLY = re.compile(rf"(?!\W*(?:да\W+нет|нет\W+да)\b)\W*{_SHORT}(?:\W+{_SHORT}){{0,2}}\W*",
                      re.IGNORECASE)
_WE = re.compile(r"(?:я|мы|уже|скоро|сейчас|через|буд(?:у|ем)|еду|едем|иду|ид[её]м|жд[её]м|жду"
                 r"|вс[её])\b", re.IGNORECASE)
_SELVES = re.compile(r"сам[аи]?\b", re.IGNORECASE)
# Whom one might write to by the look of it, and what one writes instead.
_WHOM = re.compile(r"(?!мне|нам|себе|всем|теб[ея]|вам|где|ее|его|еще|уже|лучше)[а-я]+(?:[еую]|ии)")
_WORK = re.compile(r"\w+(?:ние|тье|вью)|песню|сказку|истори[юи]|записку|заметку|программу|статью"
                   r"|загадку|шутку|поэму|речь|стихи|слов[оу]|книгу|открытку|инструкцию|рецензию"
                   r"|меню|новеллу|легенду|басню|оду|роль|код|текст\w*")
_LIST = re.compile(
    r"(?:(?:а|ну|вега|пожалуйста|можешь) )*(?:пришли|отправь|скинь|перешли|пошли|прислать|отправить"
    r"|скинуть|переслать)(?P<before>(?: \w+){0,4}?)(?: мой| наш| весь)? (?:список (?P<which>покупок"
    r"|продуктов|дел|задач)|покупки)(?P<after>(?: \w+){0,4})")
_WROTE = r"(?:(?:на)?пи(?:сал[аи]?|шет|шут)|(?:не )?отве(?:тил|чал|чает|тит)[аи]?)"
_AGAIN = r"(?:повтори|прочитай|прочти)(?: (?:еще раз|последнее|это|мне))* сообщение"
# «@» stands for anybody who may write; what is `sure` of a message needs one.
_READ = re.compile(
    rf"(?:(?:а|ну|вега|скажи|посмотри|проверь|прочитай|повтори|пожалуйста) )*(?:(?P<sure>"
    rf"(?:что|кто|чего)(?: (?:там|нам|мне|еще))* {_WROTE}(?: (?:там|нам|мне))?"
    rf"|(?:мне|нам)(?: (?:кто|что)(?: нибудь)?)? {_WROTE}|{_AGAIN}(?: еще раз)?"
    r"|(?:что|какое|от кого)(?: (?:там|за|это|было|пришло|последнее))* сообщение(?: пришло)?"
    r"|что (?:там )?(?:было )?в сообщении)"
    rf"|(?:что|чего)(?: там)? (?:{_WROTE} @|@ {_WROTE})|{_AGAIN}(?: от)? @"
    rf"|@(?: (?:что|ничего)(?: нибудь| то)?)?(?: не)? {_WROTE}|писал[аи]? ли @"
    r"|(?:при(?:шел|шло|шли)|есть|был[ои]?)(?: ли)? (?:ответ|сообщени[ея]|новости|что нибудь) от @"
    r"|(?:проверь|посмотри|прочитай|прочти) телеграм\w*"
    r"|(?:что|кто|есть|какие|нет|прочитай|прочти|повтори|проверь)(?: (?:ли|там|мне|нового|новые"
    rf"|новое|последнее|еще раз|пришло|(?:на)?писал[аи]?|пишут|сообщени[еяй]))* {_WAY})")
_WHO = re.compile(r"(?:(?:а|ну|вега|скажи) )*(?:кому|с кем)(?: (?:ты|я|мы|здесь|тут))*"
                  r" (?:мо(?:жешь|гу|жем)|можно|умеешь|надо|нужно)(?: (?:ты|я|мы))?"
                  r" (?:(?:на)?писать|ответить|переписываться|отправ(?:ить|лять) сообщени[ея])"
                  rf"(?: {_WAY})?")
# For her voice. A name that wakes a station is left out where somebody is called by it.
_LINK = re.compile(r"(?:https?://|www\.)\S+")
_DUMB = re.compile(r"[^\w\s.,:;!?…%№°€$₽«»“”„\"'()/+*=&@#—–-]")
_CALLS = re.compile(r"\b(?:вега|vega)\b\W*|\b(?:алиса|яндекс)\b\s*[,!]\s*", re.IGNORECASE)


class Message(NamedTuple):
    chat: str
    text: str
    at: datetime


class Station(Protocol):
    def ask(self, text: str, *, dictates: bool) -> tuple[str, bytes] | None: ...
    def speaker(self) -> str: ...
    def through(self, words: str, *, quiet: bool = False) -> str | None: ...


class Told(NamedTuple):
    """Words for somebody. `chat` is empty if it is not clear who; `whom` may not be written to."""
    chat: str
    text: str
    whom: str = ""


class Phone:
    """`key` is the bot's. Whoever says `start` to it is the first who may write; that one invites
    the others. All of that is in this file."""

    def __init__(self, key: str, start: str, path: Path, log: Callable[..., None],
                 closing: threading.Event, api: str = "https://api.telegram.org") -> None:
        self.url, self.start, self.path = f"{api}/bot{key}/", start, path
        self.log, self.closing = log, closing
        self.chats: dict[str, str] = {}  # The name of each person by the number of the chat.
        self.unnamed: list[str] = []  # Chats that have been asked for the name.
        self.invites: dict[str, str] = {}  # Until when each of these lets somebody in.
        self.next = 0  # The number of the next message.
        try:
            vars(self).update(json.loads(path.read_text("utf-8")))
        except FileNotFoundError:
            pass  # Nobody has written yet.
        except (OSError, ValueError) as error:
            self.start = ""  # Somebody has, so nobody else may begin.
            log("telegram not read", error=type(error).__name__)
        self.last: Message | None = None

    def _keep(self, **changed: Any) -> bool:
        """Whether that outlives this program."""
        vars(self).update(changed)
        return alarms.saved(self.path, {
            key: getattr(self, key) for key in ("chats", "unnamed", "invites", "next")})

    def _call(self, method: str, wait: float = GONE_S, **data: Any) -> Any:
        """What Telegram answers. The key is in the address, so of an error only the kind and the
        code may be logged."""
        with urllib.request.urlopen(urllib.request.Request(
                self.url + method, json.dumps(data).encode(),
                {"Content-Type": "application/json"}), timeout=wait) as answer:
            return json.load(answer)["result"]

    def run(self, waits: Callable[[], str], tell: Tell) -> None:
        """Hears until the end what is written to the bot, one message after the other. Why her
        voice `waits` its sender is told at once."""
        pause = 0.0
        while not self.closing.wait(pause):
            try:
                updates = self._call("getUpdates", HOLDS_S + GONE_S, offset=self.next,
                                     timeout=HOLDS_S, allowed_updates=["message"])
            except (*FAILS, KeyError) as error:
                if not pause:
                    self.log("telegram not reached", error=type(error).__name__,
                             code=getattr(error, "code", 0))
                pause = min(60.0, 2 * pause + 1)
                continue
            pause = 0.0
            for update in updates:
                try:
                    self._hears(update["message"], waits, tell)
                except Exception as error:
                    self.log("fault", error=type(error).__name__)
                self._keep(next=update["update_id"] + 1)

    def _hears(self, message: dict[str, Any], waits: Callable[[], str], tell: Tell) -> None:
        chat = str(message["chat"]["id"])
        text = str(message.get("text") or message.get("caption") or "")
        command, _, more = text.partition(" ")
        if message["chat"]["type"] != "private":
            return
        if chat not in self.chats and chat not in self.unnamed:
            if command == "/start" and self._invited(more.strip()):
                self._keep(unnamed=[*self.unnamed, chat])
                self.send(chat, NAME)
            return  # Nobody else learns that somebody is here.
        if text.startswith("/"):
            self._orders(chat, command, more)
        elif chat in self.unnamed:
            self._calls_itself(chat, " ".join(text.split()))
        elif not text:
            self.send(chat, ONLY_TEXT)
        else:
            self.last = Message(chat, text, datetime.fromtimestamp(message["date"]))
            why = waits()
            self.log("message", way="home", waits=bool(why))
            if why:
                self.send(chat, why)
            if tell(self._told(self.last), partial(self.answered, chat)) is None:
                if not why:
                    self.send(chat, LATER)
            else:
                with contextlib.suppress(*FAILS):
                    self._call("setMessageReaction", chat_id=int(chat), reaction=[
                        {"type": "emoji", "emoji": "👍"}], message_id=message["message_id"])

    def _invited(self, code: str) -> bool:
        now = datetime.now().isoformat()
        if code in self.invites:
            fresh = self.invites[code] > now
            self._keep(invites={each: until for each, until in self.invites.items()
                                if each != code and until > now})
            return fresh
        return bool(code) and code == self.start and not (self.chats or self.unnamed)

    def _calls_itself(self, chat: str, name: str) -> None:
        if not _NAME.fullmatch(name):
            self.send(chat, NAME)
        elif _WAKES.match(name) or any(
                owners._called(name.split()[0].lower(), other.split()[0])
                for each, other in self.chats.items() if each != chat):
            self.send(chat, TAKEN)
        else:
            self._keep(chats=self.chats | {chat: name.title()},
                       unnamed=[each for each in self.unnamed if each != chat])
            self.send(chat, WELCOME.format(name.title()) + MORE_HELP * self._first(chat))

    def _first(self, chat: str) -> bool:
        return chat == next(iter(self.chats), "")

    def _orders(self, chat: str, command: str, more: str) -> None:
        first = self._first(chat)
        other = self._called(more.strip().lower()) if first else ""
        if command == "/name":
            self._keep(unnamed=[*{*self.unnamed, chat}])
            self.send(chat, NAME)
        elif command == "/invite" and first:
            code = secrets.token_urlsafe(12)
            self._keep(invites=self.invites | {
                code: (datetime.now() + timedelta(days=1)).isoformat()})
            self.send(chat, INVITES.format(self._call("getMe")["username"], code))
        elif command == "/remove" and other not in {"", chat}:
            name = self.chats[other]
            kept = self._keep(chats={each: name for each, name in self.chats.items()
                                     if each != other})
            self.send(chat, f"Хорошо, {name} больше не может сюда писать." if kept else UNSAVED)
        else:
            self.send(chat, HELP + MORE_HELP * first)

    def _told(self, message: Message) -> str:
        """As she says it: «Сообщение из Телеграма от Саши: буду через час.»"""
        text = re.sub(r"(?<![.!?,:;])\s*\n\s*", ". ", message.text.strip())
        text = _CALLS.sub("", _DUMB.sub(" ", _LINK.sub("ссылка", text)))
        text = (re.sub(r"\s+([.,:;!?…])", r"\1", " ".join(text.split()))
                if re.search(r"\w", text) else "без слов")
        if len(text) > LONGEST:
            text = f"{text[:LONGEST].rpartition(' ')[0].rstrip('.,:;')}. {LONG}"
        return (f"Сообщение из Телеграма от {self._name(message.chat, owners.of)}: "
                f"{text}{'' if text[-1] in '.!?' else '.'}"
                + letters._when(message.at, datetime.now()))

    def _name(self, chat: str, case: Callable[[str], str]) -> str:
        name = self.chats.get(chat, "")
        return case(name) if re.fullmatch("[а-яё -]+", name, re.IGNORECASE) else name

    def send(self, chat: str, text: str) -> bool | None:
        """Whether Telegram has taken it, None if nobody knows."""
        sent: bool | None = True
        try:
            self._call("sendMessage", chat_id=int(chat), text=text[:4096])
        except urllib.error.URLError:  # It was refused, or never went out.
            sent = False
        except (*FAILS, KeyError):
            sent = None
        self.log("message", way="telegram", sent=sent)
        return sent

    def _sent(self, chat: str, text: str, how: str) -> str:
        if (sent := self.send(chat, text)) is None:
            return UNSURE
        return f"{how}: {text}{'' if text[-1] in '.!?' else '.'}" if sent else LOST

    def answered(self, chat: str, said: str) -> str:
        """What was said at home just after a message from there. Only what is clearly meant as an
        answer goes out; she says what it was, and nothing to anything else."""
        found = self._written(said, chat)
        return self._sent(chat, found.text, "Ответила") if (
            found and found.chat == chat and found.text) else ""

    def _called(self, word: str) -> str:
        """The chat of whom this may name, in whatever case."""
        fits = [chat for chat, name in self.chats.items() if owners._called(word, name.split()[0])]
        return fits[0] if len(fits) == 1 else ""

    def _written(self, said: str, just: str = "") -> Told | None:
        """Whom these words are for and which. `just` has written a moment ago, and nobody has
        called her: then it is less sure that she is meant at all."""
        if just and _SHORTLY.fullmatch(said):
            return Told(just, said.strip(" .,!"))
        if (found := _ORDER.match(said)) is None:
            return None
        do, rest, seen = found["do"].lower(), said[found.end():], set[str]()
        that = ":" if ":" in found["so"] else ""

        def fills(rest: str) -> str:
            while part := _FILLS.match(rest):
                seen.update(key for key, words in part.groupdict().items() if words)
                rest = rest[part.end():]
            return rest

        rest = fills(rest)
        word, _, more = rest.partition(" ")
        word = " ".join(alarms._words(word))
        recent = just or (self.last.chat if self.last is not None
                          and datetime.now() - self.last.at < LATELY else "")
        whom, chat = "", self._called(word) if word else ""
        if word in _HIM:
            chat = just or (self.last.chat if self.last else "")
        elif not (chat or that) and _WHOM.fullmatch(word) and not _WORK.fullmatch(word):
            whom = word
        named = bool(chat or whom or word in _HIM)
        if named:
            for other in self.chats.get(chat, "").split()[1:]:  # «Тёте Оле».
                if owners._called(more.partition(" ")[0], other):
                    more = more.partition(" ")[2]
            that = that or ":" * rest.partition(" ")[0].endswith(":")
            rest = fills(more)
        if (then := _THAT.match(rest)) is not None:
            that, rest = then[1].lower(), rest[then.end():]
        text = rest.strip(" .,!")
        asks = that == "что" and _ASKS.match(text) is not None
        if that == "чтобы" and text:
            text = f"Просят, чтобы {text}"
        elif that == "пусть" or asks or that == "что" and text.endswith("?"):
            text = f"{that} {text}"
        elif _ANY.fullmatch(text) and named:
            text = ""
        clear = bool(that or _SHORTLY.fullmatch(text) or _WE.match(text)) and not (
            _SELVES.match(text))
        if just:  # «Скажи папе, чтобы шёл есть», «скажи ему сам», «ответь на звонок».
            meant = clear and not asks and (chat == just if named else do in {
                "напиши", "ответь"} or do == "передай" and that != "")
            return Told(just, text) if meant else None
        if whom:
            return Told("", text, whom) if "way" in seen or that and do in {
                "напиши", "ответь"} or "thing" in seen and that else None
        if do in {"передай", "скажи", "сообщи"}:
            return Told(chat or self._only(recent), text) if (
                "way" in seen or chat and "mobile" in seen) else None
        if named:  # «Напиши: Саша плюс Маша» is not for Саша.
            exact = alarms._words(self._name(chat, owners.to))[:1]
            return Told(chat or self._only(""), text) if that or seen or not text or (
                do in {"напиши", "ответь"} and (word in _HIM or [word] == exact)) else None
        if "way" in seen:
            return Told(self._only(recent), text)
        if not recent or asks or "mobile" in seen:
            return None
        answers = do == "ответь" or "ответ" in said.lower()
        return Told(recent, text) if (
            answers and (clear or not text) or do == "напиши" and that == "что") else None

    def _only(self, recent: str) -> str:
        return next(iter(self.chats)) if len(self.chats) == 1 else recent

    def wish(self, said: str, at: Station) -> Callable[[], str] | None:
        """What a phrase with her name wants of this, None if it is about something else."""
        if not self.chats:
            return None
        phrase = " ".join(alarms._words(said))
        if _WHO.fullmatch(phrase):
            return self.allowed
        if (found := _LIST.fullmatch(phrase)) is not None:
            return self._lists(found, at)
        who = {word: chat for word in phrase.split() if (chat := self._called(word))}
        found = _READ.fullmatch(" ".join("@" if word in who else word for word in phrase.split()))
        if found is not None and (self.last is not None or not found["sure"]):
            return partial(self.read, next(iter(who.values()), ""))
        told = self._written(said)
        return None if told is None else partial(self.write, told, at)

    def _lists(self, found: re.Match[str], at: Station) -> Callable[[], str] | None:
        """«Пришли мне на телефон список покупок»."""
        where = f"{found['before']} {found['after']} "
        words = re.sub(rf"\b(?:мне|нам|пожалуйста|{_WAY}|{_MOBILE})", "", where).split()
        chat = self._called(words[0]) if len(words) == 1 else ""
        if words and not chat or not (chat or re.search(rf"мне|{_WAY}|{_MOBILE}", where)):
            return None
        which = "дел" if found["which"] in {"дел", "задач"} else "покупок"
        return partial(self.listed, chat, which, at)

    def listed(self, chat: str, which: str, at: Station) -> str:
        if not (chat := chat or self._only("") or self._called(at.speaker() or "?")):
            return self.allowed()
        if not (text := at.through(f"прочитай список {which}", quiet=True)):
            return LOST
        if (sent := self.send(chat, text)) is None:
            return UNSURE
        return f"Отправила {self._name(chat, owners.to)} список {which}." if sent else LOST

    def write(self, told: Told, at: Station) -> str:
        if told.whom:
            return f"{told.whom.capitalize()} я написать не могу. {self.allowed()}"
        if not (chat := told.chat):
            return self.allowed()
        if not (text := told.text):
            reply = at.ask("Что написать?", dictates=True)
            text = reply[0].strip(" .,!") if reply else ""
            if not text or owners.STOP.search(" ".join(alarms._words(text))):
                return "Хорошо." if text else ""
        return self._sent(chat, text, f"Написала {self._name(chat, owners.to)}")

    def read(self, chat: str) -> str:
        last = self.last
        if last is None or last.chat not in self.chats:
            return NEWS
        if chat not in {"", last.chat}:
            return f"От {self._name(chat, owners.of)} новых сообщений нет."
        return self._told(last)

    def allowed(self) -> str:
        """Whom she can write to."""
        names = [self._name(chat, owners.to) for chat in self.chats]
        return f"Могу написать {', '.join(names[:-1])}{' и ' * bool(names[1:])}{names[-1]}."
