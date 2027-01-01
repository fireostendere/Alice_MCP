"""What is left for an owner until she hears that voice."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import letters, owners
from alice_mcp.letters import Wish

NOW = datetime(2026, 12, 23, 15, 40)


@pytest.fixture
def left(tmp_path: Path) -> letters.Letters:
    def log(event: str, **fields: Any) -> None:
        logged.append(event)

    logged: list[str] = []
    people = owners.Owners(tmp_path / "owners.json", lambda pcm: [1.0], "", log)
    people.change(set(), {name: {"": [1, 1.0]} for name in ("Маша", "Алёна", "Иван")})
    return letters.Letters(tmp_path / "letters.json", people, log)


@pytest.mark.parametrize(("said", "wish"), [
    ("Передай Маше, что ужин готов.", Wish("leave", "Маша", "ужин готов")),
    ("вега скажи ивану что я в магазине", Wish("leave", "Иван", "я в магазине")),
    ("скажи алёне чтобы купила хлеб", Wish("leave", "Алёна", "чтобы купила хлеб")),
    ("передай алене привет", Wish("leave", "Алёна", "привет")),
    ("передай привет Маше", Wish("leave", "Маша", "привет")),
    ("передай маше", Wish("leave", "Маша")), ("передай маше что", Wish("leave", "Маша")),
    ("передай сообщение маше", Wish("leave", "Маша")),
    ("оставь маше сообщение", Wish("leave", "Маша")),
    ("оставь сообщение для маши ключи у соседки", Wish("leave", "Маша", "ключи у соседки")),
    ("передай маше когда она придет что суп в холодильнике",
     Wish("leave", "Маша", "суп в холодильнике", True)),
    ("скажи ивану потом что звонил папа", Wish("leave", "Иван", "звонил папа", True)),
    ("как только услышишь машу передай ей что я ушёл", Wish("leave", "Маша", "я ушёл", True)),
    # For both of them, and what has to happen before is a part of it.
    ("передай маше и ивану что ужин готов", Wish("leave", "Маша и Иван", "ужин готов")),
    ("Скажи Ивану, Маше и Алёне, чтобы шли ужинать.",
     Wish("leave", "Иван и Маша и Алёна", "чтобы шли ужинать")),
    ("передай большой привет маше и ивану", Wish("leave", "Маша и Иван", "большой привет")),
    ("скажи маше когда приедет такси пусть спускается",
     Wish("leave", "Маша", "когда приедет такси пусть спускается")),
    ("скажи маше когда приедет пусть позвонит", Wish("leave", "Маша", "пусть позвонит", True)),
    ("передай маше что когда придёт папа пусть откроет дверь",
     Wish("leave", "Маша", "когда придёт папа пусть откроет дверь")),
    ("когда придёт курьер скажи маше чтобы открыла",
     Wish("leave", "Маша", "чтобы открыла когда придёт курьер")),
    ("когда маша придёт домой скажи ей что обед на плите",
     Wish("leave", "Маша", "обед на плите", True)),
    ("когда маша придёт из школы скажи ей что обед на плите",
     Wish("leave", "Маша", "обед на плите", True)),
    ("передай маше когда она придёт спасибо", Wish("leave", "Маша", "спасибо", True)),
    ("маша придёт скажи ей что обед на плите", None),
    ("когда я приду скажи ей что я дома", None), ("сообщи ей что я ушёл", None),
    ("Когда придёт Маша, скажи ей, что суп в холодильнике.",
     Wish("leave", "Маша", "суп в холодильнике", True)),
    ("когда иван проснётся скажи ему чтобы позвонил мне",
     Wish("leave", "Иван", "чтобы позвонил мне", True)),
    ("есть сообщения", Wish("read")), ("есть ли для меня сообщения", Wish("read")),
    ("какие у меня сообщения", Wish("read")), ("прочитай мои сообщения", Wish("read")),
    ("что мне просили передать", Wish("read")), ("мне что нибудь передавали", Wish("read")),
    ("мне никто ничего не передавал", Wish("read")),
    ("кто нибудь мне что нибудь оставлял", Wish("read")),
    ("отмени сообщение", Wish("drop")), ("удали сообщение для маши", Wish("drop", "Маша")),
    ("не передавай ивану", Wish("drop", "Иван")),
    ("не передавай ивану ничего", Wish("drop", "Иван")),
    # Something else, or for somebody whom she does not know.
    ("передай пете что ужин готов", None), ("передай в спальню что чай готов", None),
    ("скажи всем что я ушёл", None), ("передай жене что я ушёл", None),
    ("скажи машину помыть", None), ("скажи мне что ты умеешь", None), ("скажи ей что я ушёл", None),
    ("передай показания счётчиков", None), ("удали сообщение для пети", None),
    ("какая погода", None), ("", None)])
def test_what_is_left_and_for_whom(left: letters.Letters, said: str, wish: Wish | None) -> None:
    assert left.wish(said) == wish


def test_without_an_owner_nobody_gets_messages(left: letters.Letters) -> None:
    left.people.change({*left.people.voices})
    for said in ("есть сообщения", "отмени сообщение", "передай маше что ужин готов"):
        assert left.wish(said) is None


def test_a_message_waits_on_the_disk_for_its_owner_alone(left: letters.Letters) -> None:
    mine = [letters.letter("Маша", "Иван", NOW.replace(hour=9, minute=30), "я буду в семь"),
            letters.letter("Маша", "", NOW.replace(day=22, hour=21, minute=0),
                           "чтобы вы позвонили маме"),
            letters.letter("Маша", "", NOW.replace(day=20, hour=8, minute=0), "суп готов")]
    assert left.change([], [*mine, letters.letter("Иван", "Маша", NOW, "привет")])
    again = letters.Letters(left.path, left.people, left.log)
    assert again.of("Маша") == mine and again.of("Алёна") == []
    assert letters.told(mine, NOW) == (
        "Маша, Иван просит передать: я буду в семь. Сказано в девять тридцать утра. "
        "Вас просят, чтобы вы позвонили маме. Сказано вчера в девять вечера. "
        "Вам просили передать: суп готов. Сказано двадцатого декабря в восемь утра.")
    assert letters.told(again.of("Иван"), NOW) == "Иван, Маша просит передать: привет."


@pytest.mark.parametrize(("said", "heard"), [
    ("Спасибо!", True), ("иду", True), ("хорошо сейчас приду", True), ("да поняла", True),
    ("её нет", False), ("она спит", False), ("она ушла да", False), ("что", False), ("", False),
    ("в эфире новости", False)])
def test_only_a_reply_of_somebody_who_has_heard_it_ends_it(said: str, heard: bool) -> None:
    assert bool(letters.HEARD.fullmatch(said)) is heard
