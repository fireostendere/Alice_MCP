"""Messages between Telegram and the stations: what is one, whom it is for, and what may go out."""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import owners, phone

CHATS = {"12345": "Саша", "23456": "Маша"}
# Who it is for (empty: whom she may write to is told, ?name: not allowed), and the words.
WRITES = {
"Саша|ужин готов": """
    Ответь Саше, что ужин готов.; ответь саше что ужин готов; напиши саше ужин готов
    Вега, напиши, пожалуйста, Саше в телеграм, что ужин готов.; давай напиши саше что ужин готов
    напиши в телеграм саше что ужин готов; напиши саше в телеграме что ужин готов
    напиши саше через телеграм что ужин готов; напиши саше в телегу что ужин готов
    напишите саше что ужин готов; отправь саше сообщение что ужин готов
    отправь сообщение саше что ужин готов; отправь саше в телеграм ужин готов
    отправь в телеграм сообщение для саши что ужин готов; напиши сообщение для саши что ужин готов
    напиши сообщение саше ужин готов; отправь саше что ужин готов
    пошли саше сообщение что ужин готов
    скинь саше в телеграм что ужин готов; скинь саше на телефон что ужин готов
    кинь саше сообщение что ужин готов; передай саше в телеграм что ужин готов
    передай через телеграм саше что ужин готов; передай саше на телефон что ужин готов
    скажи саше в телеграм что ужин готов; сообщи в телеграм саше что ужин готов
    напиши саше на телефон что ужин готов; ответь ему что ужин готов; ответь ей, что ужин готов
    напиши ему что ужин готов; отправь ответ саше что ужин готов; напиши ответ саше что ужин готов
    ответь что ужин готов; напиши что ужин готов; отправь ответ что ужин готов
    напиши в ответ что ужин готов; ответь в телеграме что ужин готов
    напиши ответ что ужин готов; отпишись саше что ужин готов; черкни саше что ужин готов
    маякни саше что ужин готов; отправь смс саше что ужин готов
    отправь саше эсэмэску что ужин готов; отправь эсэмэску саше ужин готов""",
"Саша|когда ты будешь?": """
    Спроси у Саши в Телеграме, когда он будет.; спроси в телеграме у саши когда он будет
    спроси сашу в телеграме когда он будет; узнай у саши по телеграму когда он будет
    спроси, пожалуйста, у Саши в телеграм, когда он будет; спроси у него в телеграме когда он будет
    можешь спросить у саши в телеграме когда он будет""",
"Саша Маша|кто будет ужинать?": "спроси у всех в телеграме кто будет ужинать",
"?пете|где ты?": "узнай у пети в телеграме где он; спроси петю в телеграме где он",
"|": "отправь сообщение; напиши сообщение; вега напиши пожалуйста сообщение",
"Саша|поезд в 18:05": "Напиши Саше, что поезд в 18:05.; Ответь, что поезд в 18:05",
"Саша|в группе карантин": "Напиши Саше, что в группе карантин.",
"Саша|маша в группе риска": "напиши саше что маша в группе риска",
"Саша|мы едем": "напиши саше в чат что мы едем",
"Саша|нужно 1,5 литра молока": "Напиши Саше, что нужно 1,5 литра молока.",
"Саша|ужин готов и купи хлеб": "напиши саше что ужин готов и купи хлеб",
"Саша|ты где?": "Напиши Саше: ты где?; Напиши Саше, ты где?",
"Саша|что купить?": """Напиши Саше, что купить?; Ответь ему, что купить?
    Спроси Сашу в телеграме, что купить.""",
"Саша|что ты хочешь на ужин": "напиши саше что ты хочешь на ужин",
"Саша|Просят, чтобы купил молоко": "Напиши Саше, чтобы купил молоко.; ответь чтобы купил молоко",
"Саша|пусть купит молоко": "напиши саше пусть купит молоко",
"Саша|да": "ответь да; ответь саше да; напиши ему да",
"Саша|да, конечно": "Ответь: да, конечно.",
"Саша|я уже еду": "ответь я уже еду; напиши саше что я уже еду; напиши ответ я уже еду",
"Саша|мы согласны": "ответь что мы согласны; ответь ей что мы согласны",
"Саша|": """ответь; ответь саше; ответь ему; ответь на сообщение; ответь на сообщение саши
    напиши саше; напиши саше сообщение; отправь саше сообщение; напиши саше сообщение в телеграм
    ответь саше на вопрос; напиши ему что-нибудь""",
"Маша|спокойной ночи": "напиши маше спокойной ночи; отправь маше в телеграм спокойной ночи",
"Маша|я задержусь": """
    Можешь написать Маше, что я задержусь?; надо написать маше что я задержусь
    хочу написать маше в телеграм что я задержусь; ты можешь ответить маше что я задержусь
    мне нужно отправить маше сообщение что я задержусь; отпиши маше что я задержусь
    напиши-ка Маше, что я задержусь; давай напишем маше что я задержусь
    напиши, пожалуйста, Маше: я задержусь
    можно написать маше что я задержусь; нужно передать маше в телеграм что я задержусь""",
"Маша Саша|ужин в семь": """
    Напиши Маше и Саше, что ужин в семь.; напиши маше и саше ужин в семь
    отправь маше и саше в телеграм что ужин в семь; напиши маше и саше: ужин в семь
    передай в телеграм маше и саше что ужин в семь""",
"Саша Маша|ужин в семь": """
    Напиши всем, что ужин в семь.; отправь всем в телеграм что ужин в семь
    передай всем в телеграм что ужин в семь; напиши всем: ужин в семь
    напиши в семейный чат что ужин в семь; Отправь в наш общий чат, что ужин в семь.""",
"Саша|маша уже дома": "напиши саше маша уже дома; напиши саше что маша уже дома",
"Саша|что купить, хлеб или молоко?": "Можешь написать Саше, что купить, хлеб или молоко?",
"?пете|ужин в семь": "напиши маше и пете что ужин в семь; напиши маше и пете: ужин в семь",
"?пете|мы вышли": """напиши пете что мы вышли; ответь пете что мы вышли
    напиши в телеграм пете мы вышли
    напиши пете в телеграм что мы вышли; отправь пете сообщение что мы вышли""",
"?маме|я доехал": "напиши маме что я доехал; напиши маме в телеграм я доехал",
}
OTHERS = {
"read": """
    что там писали; что там написали; что там пишут; что написал саша; что пишет саша
    что ответил саша; что там саша написал; кто писал; кто там писал; кто мне писал; мне писали
    что пришло в телеграм; что в телеграме; что там в телеграме; что нового в телеграме
    есть сообщения в телеграме; есть ли новые сообщения в телеграме; кто писал в телеграм
    прочитай последнее сообщение из телеграма; прочитай мне сообщение из телеграма
    проверь телеграм; прочитай телеграм; повтори сообщение; повтори последнее сообщение
    повтори сообщение саши; прочитай еще раз сообщение саши; повтори что там писали
    прочитай что написал саша; какое было сообщение; что за сообщение пришло; что за сообщение
    что было в сообщении; от кого сообщение; от кого было сообщение; мне кто нибудь писал
    что он написал; что она написала; когда он написал; когда писал саша
    писал ли саша; саша писал; саша что то писал; саша ничего не писал; маша ответила
    пришел ответ от саши; есть что нибудь от саши; есть сообщения от саши""",
"allowed": """
    кому ты можешь написать; кому можно написать в телеграм; кому я могу написать
    с кем ты можешь переписываться; кому ты можешь отправить сообщение
    кто есть в телеграме; кто у нас есть в телеграме; кто подключен к телеграму""",
"listed": """
    пришли мне на телефон список покупок; пришли мне список покупок
    скинь мне список покупок на телефон
    скинь список покупок в телеграм; отправь список покупок мне в телеграм
    отправь саше список покупок
    отправь маше на телефон список покупок; отправь список покупок саше
    пришли список дел на телефон
    можешь прислать мне на телефон список покупок; отправь покупки мне на телефон""",
}
NOT = """
    напиши маше через час что я выхожу; напиши саше завтра в семь чтобы встретил нас
    ответь на вопрос; ответь мне на вопрос; ответь коротко; ответь честно; ответь кто ты
    ответь что такое любовь; ответь как дела; ответь на звонок; ответь на телефон; ответь правду
    ответь что больше солнце или луна; ответь что тяжелее вата или железо; ответь что ты умеешь
    ответь что нового в мире; ответь что будет завтра; ответь что делать если болит голова
    ответь что приготовить на ужин; ответь сколько времени; ответь еще раз; ответь одним словом
    напиши стихотворение; напиши рассказ; напиши песню про лето; напиши сочинение про осень
    напиши песню чтобы все плакали; напиши меню чтобы похудеть; напиши поздравление маме
    напиши письмо деду морозу; напиши программу на питоне; напиши мне; напиши рецепт борща
    напиши что такое интернет; напиши что мне делать; напиши слово мама; напиши саша плюс маша
    напиши список покупок; что такое телеграм; кто создал телеграм; включи телеграм
    новости телеграма; где мой телефон; позвони саше; позвони на телефон саше; какой телефон у саши
    напомни написать саше; напомни мне в семь написать саше что ужин готов
    передай саше что ужин готов; передай саше сообщение; передай всем что ужин готов
    передай привет саше; скажи саше что ужин готов; скажи ему что ужин готов; скажи всем что обед
    сообщи всем что обед; отправь сообщение в спальню; отправь сообщение на кухню что чай готов
    есть для меня сообщения; есть сообщения; прочитай сообщения; отмени сообщение
    кто мне оставил сообщение; что в списке покупок; прочитай список покупок
    добавь в список покупок телефон; отправь список дел в спальню; отправь робота на базу
    пошли гулять; пошли домой; пошли саше привет; пришли мне такси; скинь громкость; кинь монетку
    что написал пушкин; кто написал войну и мир; кто написал каштанку; что писал саша черный
    что ответил колобок лисе; что написано на коробке; повтори; повтори еще раз; прочитай новости
    саша дома; где саша; кто такой саша; маша пишет книгу; кому можно верить
    кому на руси жить хорошо; как написать в телеграм; прочитай саше сказку
    спроси у саши когда он будет; спроси у алисы в телеграме который час; спроси меня в телеграме
    когда он родился; что она написала в дневнике; кто есть дома"""
# What goes out of what is said at home, without her name, just after a message from Саша.
ANSWERS = {
"Хорошо": "Хорошо.", "ладно": "ладно", "Да": "Да.", "Нет": "Нет.", "Ок": "Ок", "Ждём": "Ждём!",
"Спасибо": "Спасибо.", "Поняла": "Поняла.", "Да, хорошо": "Да, хорошо.",
"Нет, спасибо": "Нет, спасибо.",
"ужин в восемь": """Ответь, что ужин в восемь.; Ответь ему, что ужин в восемь.
    ответь что ужин в восемь
    Ответь Саше, что ужин в восемь.; Скажи ему, что ужин в восемь.; Напиши: ужин в восемь.
    Напиши, что ужин в восемь.; Передай, что ужин в восемь.; Передай ему, что ужин в восемь.
    Вега, ответь, что ужин в восемь.; Напиши ему в телеграм, что ужин в восемь.""",
"пусть купит хлеб": "Скажи ему, пусть купит хлеб.", "мы ждём": "Скажи ему, мы ждём.",
"Просят, чтобы купил хлеб": "Передай, чтобы купил хлеб.; Напиши, чтобы купил хлеб.",
}
STAYS = """
    Опять он опаздывает.; Ну вот, через час.; Кто это написал?; Слышал? Через час будет.
    Скажи папе, чтобы шёл есть.; Скажи маме, что Саша задержится.; Скажи, который час.
    Скажи, что там с погодой.; Скажи мне, что он написал.; Скажи, что он написал.; Скажи ему.
    Скажи ему сам.; Напиши ему сама.; Ответь ему сам, я занята.; Сам ему напиши.; Ответь ты.
    Передай соль, пожалуйста.; Передай мне хлеб.; Передай ему привет.; Ответь на звонок.
    Ответь мне, ты сделал уроки?; Ответь, что такое интеграл.; Ответь, что больше, пять или семь.
    Напиши мне номер.; Напиши домашнее задание.; Напиши сочинение.; Напиши, что он сказал.
    Напиши ему что-нибудь.; Напиши Маше, что Саша будет через час.; Ответь, что он там делает.
    Хорошо, что он написал.; Хорошо живём.; Ладно, пойдём есть.; Да я не слышала.; Да ну его.
    Нет, ты слышал?; Нет, не хочу суп.; Спасибо, что помыл посуду.; Поняла, сейчас приду.
    Да нет.; Да нет, наверное.; Хорошо, хорошо, хорошо, иду уже.; Ок, гугл.; Жду не дождусь.
    Давай; Ага; Алло; Что?; Включи свет.; Отправь его за хлебом.; Он будет через час.; ;
    Вернёмся после рекламы.; Ждём ваших звонков."""


def each(phrases: str) -> list[str]:
    return [" ".join(phrase.split()) for phrase in phrases.replace("\n", ";").split(";")]


@pytest.fixture
def notes() -> list[Any]:
    return []


@pytest.fixture
def letterbox(notes: list[Any], tmp_path: Path) -> phone.Phone:
    made = phone.Phone("1:key", "first", tmp_path / "phone.json",
                       lambda event, **more: notes.append((event, more)), threading.Event())
    made.chats = dict(CHATS)
    made.heard(made._told("12345", "буду через час"), datetime.now())
    return made


@pytest.fixture
def telegram(letterbox: phone.Phone, monkeypatch: Any) -> list[tuple[str, str]]:
    """What Telegram has got, which takes everything."""
    got = list[tuple[str, str]]()

    def call(method: str, **data: Any) -> Any:
        if method == "sendMessage":
            got.append((str(data["chat_id"]), data["text"]))
        elif method == "setMessageReaction":
            got.append((str(data["chat_id"]), data["reaction"][0]["emoji"]))
        return {"username": "home_bot"}

    monkeypatch.setattr(letterbox, "_call", call)
    return got


def writes(letterbox: phone.Phone, chat: int, text: str, waits: str = "",
           tell: Any = lambda *_: [], **more: Any) -> None:
    letterbox._hears({"chat": {"id": chat, "type": "private"}, "message_id": 7, "text": text,
                      "date": datetime.now().timestamp(), **more}, lambda: waits, tell)


def at(*replies: str, who: str = "", hub: str | None = None, waits: Any = ()) -> Any:
    left, kept = [*replies], [*waits]

    def unsaid(begins: tuple[str, ...], said: bool = False) -> list[tuple[str, datetime]]:
        found = [each for each in kept if each[0].startswith(begins)]
        kept[:] = [each for each in kept if not (said and each in found)]
        return found

    return SimpleNamespace(ask=lambda text, **_: (left.pop(0), b"") if left else None,
                           speaker=lambda: who, through=lambda words, quiet: hub, unsaid=unsaid)


@pytest.mark.parametrize("meant", WRITES)
def test_whom_she_writes_to_and_what(letterbox: phone.Phone, meant: str) -> None:
    whom, _, text = meant.partition("|")
    for said in filter(None, each(WRITES[meant])):
        work = letterbox.wish(said, at())
        assert work is not None and work.func == letterbox.write, said  # type: ignore[attr-defined]
        told = work.args[0]  # type: ignore[attr-defined]
        who = f"?{told.whom}" if told.whom else " ".join(CHATS[chat] for chat in told.chats)
        assert (said, who, told.text) == (said, whom, text)


@pytest.mark.parametrize("way", OTHERS)
def test_what_else_is_asked_of_her(letterbox: phone.Phone, way: str) -> None:
    for said in filter(None, each(OTHERS[way])):
        work = letterbox.wish(said, at())
        assert (said, getattr(getattr(work, "func", work), "__name__", "")) == (said, way)


def test_what_only_sounds_like_it_is_somebody_elses(letterbox: phone.Phone) -> None:
    for said in each(NOT):
        assert (said, letterbox.wish(said, at())) == (said, None)


def test_what_goes_out_of_what_is_said_at_home_without_her_name(
    letterbox: phone.Phone, telegram: list[tuple[str, str]],
) -> None:
    for text, phrases in ANSWERS.items():
        for said in filter(None, each(phrases)):
            assert letterbox.answered("12345", [], said).startswith("Ответила: "), said
            assert telegram.pop() == ("12345", text)
    for said in each(STAYS):
        assert (said, letterbox.answered("12345", [], said), telegram) == (said, "", [])


def test_what_two_rooms_hear_goes_out_once(
    letterbox: phone.Phone, telegram: list[tuple[str, str]],
) -> None:
    """The next room may hear, through the door, who answers or how she repeats that."""
    answers = list[Callable[[str], str]]()
    writes(letterbox, 12345, "буду через час", tell=lambda _, asks: answers.append(asks) or [""])
    assert answers[0]("Хорошо, ждём.") == "Ответила: Хорошо, ждём."
    assert answers[0]("хорошо") == answers[0]("ответила хорошо ждём") == ""
    assert answers[0]("Ответь, что ужин в восемь.") == "Ответила: ужин в восемь."
    writes(letterbox, 12345, "еду", tell=lambda _, asks: answers.append(asks) or [""])
    assert answers[1]("Хорошо, ждём.") == "Ответила: Хорошо, ждём."
    assert [text for _, text in telegram if text != "👍"] == [
        "Хорошо, ждём", "ужин в восемь", "Хорошо, ждём"]


def test_nothing_is_hers_while_there_is_no_bot(letterbox: phone.Phone) -> None:
    letterbox.chats = {}
    for said in ("напиши саше что ужин готов", "что в телеграме", "кому можно написать"):
        assert letterbox.wish(said, at()) is None


def test_without_a_message_no_answer_is_meant_unless_somebody_is_named(
    letterbox: phone.Phone,
) -> None:
    now = datetime.now()
    for letterbox.last in (None, phone.Message(
            "12345", "привет", now, now - phone.LATELY - timedelta(seconds=0.5))):
        for said in ("ответь что такое дождь", "ответь", "ответь на звонок", "напиши стих"):
            assert letterbox.wish(said, at()) is None
        assert letterbox.wish("напиши саше что купим", at()) is not None
    letterbox.last = None
    assert letterbox.wish("кто писал", at()) is None
    told = letterbox.wish("что в телеграме", at())
    assert told is not None and told() == phone.NEWS


def test_she_asks_for_words_and_says_what_she_has_sent(
    letterbox: phone.Phone, telegram: list[tuple[str, str]],
) -> None:
    def says(said: str, replies: Any = (), **more: Any) -> str:
        work = letterbox.wish(said, at(*replies, **more))
        assert work is not None
        return work()

    assert says("Напиши Маше, что мы вышли.") == "Написала Маше: мы вышли."
    assert says("напиши маше", replies=["Мы вышли."]) == "Написала Маше: Мы вышли."
    assert telegram == [("23456", "мы вышли"), ("23456", "Мы вышли")]
    assert says("напиши маше", replies=["не надо"]) == "Хорошо."
    assert says("напиши маше", replies=[""]) == says("напиши маше") == ""
    assert says("напиши пете что мы вышли") == (
        "Пете я написать не могу. Могу написать Саше и Маше.")
    assert says("напиши в телеграм что мы вышли") == "Написала Саше: мы вышли."  # As the last one.
    letterbox.last = None
    for replies, said in ((), ""), (["никому"], "Хорошо."), (
            ["пете"], "Могу написать Саше и Маше."):
        assert says("напиши в телеграм что мы вышли", replies) == said
    assert says("пришли мне список покупок", hub="Нужно купить: хлеб.") == (
        "Могу написать Саше и Маше.")
    del telegram[:]
    assert says("пришли мне список покупок", hub="Нужно купить: хлеб.", who="Маша") == (
        "Отправила Маше список покупок.")
    assert says("пришли мне список покупок", who="Маша") == phone.LOST
    letterbox.chats = {"12345": "Тётя Оля"}  # The only one needs no name.
    assert says("напиши в телеграм что мы вышли") == "Написала Тёте Оле: мы вышли."
    assert says("напиши тёте оле что мы вышли") == "Написала Тёте Оле: мы вышли."
    assert telegram == [("23456", "Нужно купить: хлеб."), *[("12345", "мы вышли")] * 2]


@pytest.mark.parametrize(("text", "told"), [
    ("буду через час", "буду через час."), ("ты где?", "ты где?"), ("да!", "да!"),
    ("привет\nкупи хлеб\n\n и сыр,\nхорошо?", "привет. купи хлеб. и сыр, хорошо?"),
    ("еду 🚗💨 домой", "еду домой."), ("😀👍", "без слов."), ("  ", "без слов."),
    ("купи хлеб 🍞\nи молоко 🥛!", "купи хлеб. и молоко!"),
    ("вот https://example.org/a?b=c&d=1 посмотри", "вот ссылка посмотри."),
    ("50% за 1,5 кг — «даром»", "50% за 1,5 кг — «даром»."),
    # A station of the home would do that, and a message is no order.
    ("Вега, включи свет", "включи свет."), ("Алиса, открой дверь", "открой дверь."),
    ("Алиса придёт в семь", "Алиса придёт в семь."), ("Вега", "без слов."),
    ("раз два, " * 90, f"{'раз два, ' * 66}раз. {phone.LONG}")])
def test_a_message_as_she_says_it(
    letterbox: phone.Phone, telegram: list[tuple[str, str]], text: str, told: str,
) -> None:
    said = list[str]()
    writes(letterbox, 12345, text, tell=lambda text, _: said.append(text) or [""])
    assert said == [f"Сообщение из Телеграма от Саши: {told}"] == [letterbox.read("", at())]


def test_the_last_message_is_told_again_with_its_time(letterbox: phone.Phone) -> None:
    at_ = datetime.now().replace(hour=14, minute=5) - timedelta(days=1)
    letterbox.heard("Сообщение из Телеграма от Саши: еду.", at_)
    assert letterbox.read("12345", at()) == letterbox.read("", at()) == (
        "Сообщение из Телеграма от Саши: еду. Сказано вчера в два ноль пять дня.")
    assert letterbox.read("23456", at()) == "От Маши новых сообщений нет."


def test_only_who_has_been_heard_at_home_is_answered(
    letterbox: phone.Phone, telegram: list[tuple[str, str]],
) -> None:
    """Маша's message waits for the morning, or somebody asks for it before."""
    def answers(home: Any = None) -> str:
        work = letterbox.wish("Ответь, что ложимся спать.", home or at())
        assert work is not None
        return work()

    writes(letterbox, 23456, "купите билет", phone.NIGHT, lambda *_: None)
    assert answers() == "Написала Саше: ложимся спать."
    told = letterbox._told("23456", "купите билет")
    home = at(waits=[(told, datetime.now() - timedelta(hours=13))])
    work = letterbox.wish("что там писали", home)  # To look at that changes nothing.
    assert work is not None and answers(home) == "Написала Саше: ложимся спать."
    assert work().startswith(f"{told} Сказано ") and home.unsaid(("",)) == []
    assert answers() == "Написала Маше: ложимся спать."
    letterbox.last = None  # After a restart nobody knows who is meant.
    work = letterbox.wish("Ответь, что ложимся спать.", at("Маше и Саше."))
    assert work is not None and work() == "Написала Маше и Саше: ложимся спать."
    work = letterbox.wish("кто писал", at(waits=[(told, datetime.now())]))
    assert work is not None and work() == told


def test_the_same_goes_to_somebody_else_too(
    letterbox: phone.Phone, telegram: list[tuple[str, str]], monkeypatch: Any,
) -> None:
    assert letterbox.wish("и маше", at()) is None
    for said, answer in (("напиши саше что ужин готов", "Написала Саше: ужин готов."),
                         ("и маше", "Написала Маше: ужин готов."),
                         ("и маше тоже", "Написала Маше: ужин готов.")):
        work = letterbox.wish(said, at())
        assert work is not None and work() == answer
    for said in "и маша", "а маша дома", "маше", "и ей", "и пете":
        assert (letterbox.wish(said, at()) is None) == (said != "маше")
    monkeypatch.setattr(phone, "TOO_S", 0.0)
    assert letterbox.wish("и маше", at()) is None


def test_who_did_not_get_it_is_named(letterbox: phone.Phone, monkeypatch: Any) -> None:
    for got, told in (({"12345": True, "23456": False},
                       "Написала Саше и Маше: еду. Маше отправить не получилось."),
                      ({"12345": True, "23456": None}, phone.UNSURE),
                      ({"12345": False, "23456": False}, phone.LOST)):
        monkeypatch.setattr(letterbox, "send", lambda chat, text, got=got: got[chat])
        work = letterbox.wish("напиши всем что еду", at())
        assert work is not None and work() == told


@pytest.mark.parametrize("said, two", [
    ("Напиши Саше, что я задержусь, и поставь чайник.",
     ["Напиши Саше, что я задержусь", "поставь чайник."]),
    ("напиши саше что ужин готов и потом включи свет и музыку",
     ["напиши саше что ужин готов", "включи свет и музыку"]),
    ("напиши саше что ужин готов и купи хлеб", []), ("напиши саше: приезжай и включи свет", []),
    ("напиши кому-нибудь, что ужин готов, и включи свет", []),
    ("напомни, что ужин готов, и включи свет", [])])
def test_an_order_behind_a_message_is_hers(
    letterbox: phone.Phone, said: str, two: list[str],
) -> None:
    assert letterbox.cut(said) == two


def test_a_message_is_told_and_its_sender_hears_why_it_waits(
    letterbox: phone.Phone, telegram: list[tuple[str, str]], notes: list[Any],
) -> None:
    told, heard = list[str](), ["Ладно."]

    def tell(text: str, asks: Any) -> list[str] | None:
        told.append(text)
        told.extend(map(asks, heard))
        return [*heard] or None

    writes(letterbox, 23456, "буду через час", tell=tell)
    assert told == ["Сообщение из Телеграма от Маши: буду через час.", "Ответила: Ладно."]
    assert telegram == [("23456", "Ладно"), ("23456", "👍")]  # That she has said it.
    heard.clear()
    del telegram[:], told[:]
    writes(letterbox, 23456, "буду через час", phone.NIGHT, tell)
    writes(letterbox, 23456, "буду через час", "", tell)  # But no room has a voice.
    assert telegram == [("23456", phone.NIGHT), ("23456", phone.LATER)] and len(told) == 2
    writes(letterbox, 23456, "", tell=tell)
    writes(letterbox, 23456, "", tell=tell, caption="наш кот")  # Under a picture.
    assert telegram[2:] == [("23456", phone.ONLY_TEXT), ("23456", phone.LATER)]
    assert told[2:] == ["Сообщение из Телеграма от Маши: наш кот."]
    letterbox._hears({"chat": {"id": 23456, "type": "group"}, "text": "привет"}, str, tell)
    assert len(told) == 3 and len(telegram) == 4
    assert not any(word in str(notes) for word in ("буду", "ладно", "Ладно", "Маш", "23456"))


def test_only_who_is_invited_may_write(
    letterbox: phone.Phone, telegram: list[tuple[str, str]], notes: list[Any], tmp_path: Path,
) -> None:
    def says(chat: int, text: str) -> str:
        del telegram[:]
        writes(letterbox, chat, text, tell=lambda text, _: told.append(text) or [])
        return " | ".join(text for to, text in telegram if to == str(chat))

    told = list[str]()
    letterbox.chats = {}
    assert [says(1, text) for text in ("привет", "/start", "/start wrong", "/invite")] == [""] * 4
    assert says(1, "/start first") == phone.NAME and says(2, "/start first") == ""
    for wrong in ("Sasha", "буду дома через час", "Ы", "Саша!", ""):
        assert says(1, wrong) == phone.NAME
    assert says(1, "Вега") == phone.TAKEN  # That would wake the stations.
    assert says(1, "саша") == phone.WELCOME.format("Саша") + phone.MORE_HELP and not told
    assert says(2, "/start first") == says(2, "привет") == ""
    link = says(1, "/invite")
    assert link.startswith("Перешлите") and "https://t.me/home_bot?start=" in link
    code = link.rpartition("=")[2]
    assert says(2, f"/start {code}") == phone.NAME and says(3, f"/start {code}") == ""
    assert says(2, "Саше") == phone.TAKEN and says(2, "тётя маша") == (
        phone.WELCOME.format("Тётя Маша"))
    assert says(2, "/invite") == phone.HELP != says(1, "/help")
    assert says(2, "привет") == "👍" and told == ["Сообщение из Телеграма от Тёти Маши: привет."]
    assert says(2, "/name") == phone.NAME and "Ольга" in says(2, "ольга")
    old = says(1, "/invite").rpartition("=")[2]
    letterbox.invites = {old: (datetime.now() - timedelta(seconds=0.1)).isoformat()}
    assert says(3, f"/start {old}") == "" and letterbox.invites == {}
    assert says(2, "/remove Саша") == phone.HELP and letterbox.chats == {"1": "Саша", "2": "Ольга"}
    again = phone.Phone("1:key", "first", letterbox.path, print, threading.Event())
    assert (again.chats, again.unnamed, again.invites) == (letterbox.chats, [], {})
    assert says(1, "/remove Ольгу").startswith("Хорошо, Ольга") and says(2, "привет") == ""
    assert letterbox.path.stat().st_mode & 0o777 == 0o600 and len(told) == 1
    letterbox.path.write_text("{")  # Then the first word lets nobody in, as if all were new.
    assert not phone.Phone("1:key", "first", letterbox.path, lambda *_, **more: None,
                           threading.Event())._invited("first")


class Bot(BaseHTTPRequestHandler):
    """Telegram, which has updates for the bot and may refuse what it sends."""
    def do_POST(self) -> None:
        server: Any = self.server
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = self.path.removeprefix("/bot1:key/")
        server.asked.put((method, asked))
        new = [each for each in server.updates if each["update_id"] >= asked.get("offset", 0)]
        code = server.codes.pop(0) if server.codes else 200
        if method == "getUpdates" and code == 200 and not new or code == 0:
            time.sleep(0.3)  # It holds this until there is something.
        self.send_response(code or 200)
        self.end_headers()
        self.wfile.write(json.dumps({"ok": code == 200, "result": new}).encode())

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def bot(letterbox: phone.Phone) -> Iterator[Any]:
    server: Any = ThreadingHTTPServer(("localhost", 0), Bot)
    server.asked, server.updates, server.codes = queue.SimpleQueue(), [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    letterbox.url = f"http://localhost:{port}/bot1:key/"
    yield server
    letterbox.closing.set()
    server.shutdown()
    server.server_close()


def test_she_says_that_it_was_sent_only_if_telegram_has_taken_it(
    letterbox: phone.Phone, bot: Any, notes: list[Any], monkeypatch: Any,
) -> None:
    def says() -> str:
        work = letterbox.wish('напиши саше что мы "вышли" {{ 1 }}', at())
        assert work is not None
        return work()

    assert says() == 'Написала Саше: мы "вышли" {{ 1 }}.'
    assert bot.asked.get(timeout=5) == (
        "sendMessage", {"chat_id": 12345, "text": 'мы "вышли" {{ 1 }}'})
    bot.codes = [403]
    assert says() == phone.LOST  # Whoever has stopped the bot gets nothing.
    bot.codes = [0]
    monkeypatch.setattr(phone, "GONE_S", 0.1)
    monkeypatch.setattr(phone.Phone._call, "__defaults__", (0.1,))
    assert says() == phone.UNSURE
    letterbox.url = "http://localhost:9/"
    assert says() == phone.LOST and "вышли" not in str(notes) and "key" not in str(notes)


def test_every_message_is_heard_once_whatever_fails(
    letterbox: phone.Phone, bot: Any, notes: list[Any],
) -> None:
    told = queue.SimpleQueue[str]()

    def tell(text: str, _: Any) -> list[str]:
        told.put(text)
        if "один" in text:
            raise RuntimeError
        return []

    bot.updates = [{"update_id": 40 + at_, "message": {
        "chat": {"id": 12345, "type": "private"}, "message_id": at_, "text": text,
        "date": datetime.now().timestamp()}} for at_, text in enumerate(("один", "два"))]
    bot.updates.insert(1, {"update_id": 40, "edited_message": {}})
    bot.codes = [502]  # Telegram is not there at first.
    letterbox.next = 7
    threading.Thread(target=letterbox.run, args=(lambda: "", tell), daemon=True).start()
    assert bot.asked.get(timeout=5) == ("getUpdates", {
        "offset": 7, "timeout": phone.HOLDS_S, "allowed_updates": ["message"]})
    assert [told.get(timeout=5)[-5:] for _ in range(2)] == ["один.", " два."]
    while (asked := bot.asked.get(timeout=5))[1].get("offset") != 42:
        assert asked[0] in {"getUpdates", "setMessageReaction"}
    assert told.empty() and json.loads(letterbox.path.read_text())["next"] == 42
    assert notes[0] == ("telegram not reached", {"error": "HTTPError", "code": 502})
    assert ("fault", {"error": "RuntimeError"}) in notes


def test_a_name_is_declined_only_in_russian(letterbox: phone.Phone) -> None:
    letterbox.chats = {"1": "Саша", "2": "Sasha P.", "3": "Иван"}
    assert letterbox.allowed() == "Могу написать Саше, Sasha P. и Ивану."


@pytest.mark.parametrize(("name", "told"), [
    ("Саша", "Саши"), ("Иван", "Ивана"), ("Андрей", "Андрея"), ("Игорь", "Игоря"),
    ("Мария", "Марии"), ("Анна", "Анны"), ("Ольга", "Ольги"), ("Павел", "Павла"),
    ("Лев", "Льва"), ("Любовь", "Любови"), ("Тётя Оля", "Тёти Оли"), ("Илья", "Ильи"),
    ("Нико", "Нико"), ("Отец", "Отца"), ("Мать", "Матери"), ("Дочь", "Дочери"),
    ("Адель", "Адели"), ("Николь", "Николь")])
def test_whom_something_is_from(name: str, told: str) -> None:
    assert owners.of(name) == told
