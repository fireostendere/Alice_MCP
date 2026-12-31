"""Poems without a station: which one is meant, and what is said."""

from __future__ import annotations

import random
import re

import pytest

from alice_mcp import games, poems


def names(said: str) -> set[str]:
    return {f"{poem['by'].split()[-1]}: {poem['title']}" for poem in poems.asked(said)}


@pytest.mark.parametrize(("said", "name"), [
    ("прочитай Бородино", "Лермонтов: Бородино"), ("расскажи Парус", "Лермонтов: Парус"),
    ("прочитай Парус Лермонтова", "Лермонтов: Парус"), ("прочти Незнакомку", "Блок: Незнакомка"),
    ("расскажи стих Зимнее утро", "Пушкин: Зимнее утро"),
    ("прочитай стихотворение осень Лермонтова", "Лермонтов: Осень"),
    ("стихотворение берёза", "Есенин: Берёза"),
    ("прочитай «Мороз и солнце»", "Пушкин: Зимнее утро"),
    ("прочитай мороз и солнце день чудесный", "Пушкин: Зимнее утро"),
    ("расскажи стих вот моя деревня", "Суриков: Детство"),
    ("прочитай у лукоморья дуб зелёный", "Пушкин: У лукоморья дуб зелёный"),
    ("расскажи я помню чудное мгновенье", "Пушкин: Я помню чудное мгновенье"),
    ("прочитай ворону и лисицу", "Крылов: Ворона и лисица"),
    ("расскажи басню стрекоза и муравей", "Крылов: Стрекоза и муравей"),
    ("стихи о войне", "Лермонтов: Бородино")])
def test_the_very_poem_that_was_named(said: str, name: str) -> None:
    assert names(said) == {name}


@pytest.mark.parametrize(("said", "has", "lacks"), [
    ("расскажи стих", "Фет: Печальная берёза", "Лермонтов: Бородино"),  # Too long to be any.
    ("вега давай ещё один какой-нибудь стих", "Фет: Печальная берёза", "Лермонтов: Бородино"),
    ("прочитай стихи Пушкина", "Пушкин: Узник", "Есенин: Берёза"),
    ("почитай мне Александра Блока", "Блок: Ветхая избушка", "Есенин: Берёза"),
    ("почитай ясенина", "Есенин: Берёза", "Блок: Ветхая избушка"),
    ("расскажи стих фита", "Фет: Печальная берёза", "Блок: Ветхая избушка"),
    ("расскажи стих Есенина про зиму", "Есенин: Берёза", "Есенин: Черёмуха"),
    ("расскажи стих про зиму", "Суриков: Зима", "Плещеев: Весна"),
    ("расскажи стих про зиму", "Пушкин: Зимнее утро", "Плещеев: Весна"),
    ("новогодний стих", "Фет: Мама! Глянь-ка из окошка", "Плещеев: Весна"),
    ("расскажи стих на новый год", "Тютчев: Чародейкою зимою", "Плещеев: Весна"),
    ("расскажи ребёнку стишок", "Чёрный: Скрут", "Блок: Ночь, улица, фонарь, аптека"),
    ("расскажи стишок", "Чёрный: Скрут", "Блок: Ночь, улица, фонарь, аптека"),
    ("расскажи короткий стих", "Тютчев: Умом Россию не понять", "Крылов: Квартет"),
    ("расскажи длинный стих о любви", "Пушкин: Я помню чудное мгновенье", "Пушкин: Я вас любил"),
    ("расскажи смешной стих", "Крылов: Квартет", "Блок: Ночь, улица, фонарь, аптека"),
    ("расскажи басню про обезьяну", "Крылов: Мартышка и очки", "Крылов: Слон и моська"),
    ("стих про кошку", "Фет: Кот поёт, глаза прищуря", "Крылов: Слон и моська")])
def test_any_poem_like_that(said: str, has: str, lacks: str) -> None:
    assert has in names(said) and lacks not in names(said)


@pytest.mark.parametrize("said", [
    "сочини стих", "придумай стихотворение про кота", "напиши стих маме", "выучи стих",
    "не надо стихов", "ветер стих", "дождь стих", "расскажи стих Чуковского",
    "расскажи стих про трактор", "расскажи про Пушкина", "расскажи о Блоке", "расскажи осень",
    "расскажи детство", "расскажи сказку", "расскажи новости", "расскажи", "прочитай",
    "прочитай сообщения", "расскажи что-нибудь", "кто такой Есенин", "Пушкин", "берёза", ""])
def test_what_is_no_wish_for_a_poem_that_she_knows(said: str) -> None:
    assert not poems.asked(said)
    play = games.Games().begun(said)
    assert play is None or play.play is not games.poem


def test_all_of_them_are_told_before_one_comes_again() -> None:
    mine, told = games.Games(random.Random(3)), []
    for said in ("расскажи стих саши черного", "ещё", "расскажи ещё один", "давай другой"):
        game = mine.begun(said)
        assert game is not None and game.play is games.poem, said
        text = game.turn("")
        assert text is not None and not text[1]
        told.append(text[0])
    assert len(set(told[:3])) == 3 and told[3] in told[:3]
    assert all(text.startswith("Саша Чёрный. ") for text in told)


def test_after_the_one_that_was_named_another_is_any() -> None:
    mine = games.Games(random.Random(3))
    first, second = (mine.begun(said) for said in ("прочитай Парус", "ещё один"))
    assert first is not None and second is not None
    text, more = first.turn(""), second.turn("")
    assert text is not None and more is not None
    # Its name is not said twice.
    assert text[0].startswith("Михаил Лермонтов. Парус. Белеет парус") and "Парус" not in more[0]


def test_whose_it_is_and_its_name_unless_it_begins_with_that() -> None:
    poem = next(poem for poem, _, _ in poems.every() if poem["title"] == "Я вас любил")
    assert poems.told(poem).startswith("Александр Пушкин. Я вас любил: любовь")


def test_what_poems_she_knows() -> None:
    for said in ("какие стихи ты знаешь", "а чьи стихи ты знаешь", "сколько стихов ты знаешь"):
        game = games.Games().begun(said)
        assert game is not None and game.turn("") == (poems.WHICH, False), said


def test_what_is_in_the_book() -> None:
    every = [poem for poem, _, _ in poems.every()]
    assert len(every) > 90 and len({(poem["by"], poem["title"]) for poem in every}) == len(every)
    for poem in every:
        assert re.fullmatch(r"[А-Яа-яЁё\s.,;:!?…—«»()-]+", poem["text"]), poem["title"]
        # What the station listens for while she speaks.
        assert not re.search(r"\b(?:стоп|хватит|замолчи|пауза|(?:по)?тише|(?:по)?громче|алиса)\b",
                             poem["text"], re.IGNORECASE), poem["title"]
        assert all(poem.values()) and len(poem["text"]) < 2100
    known = {word for _, words, _ in poems.every() for word in words}
    assert set(poems._MEANS.values()) <= known  # Each kind that can be asked for is there.
