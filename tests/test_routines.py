"""What one sentence in the morning, in the evening and at the door asks for."""

from __future__ import annotations

import pytest

from alice_mcp import routines


@pytest.mark.parametrize(("said", "which"), [
    ("доброе утро", "morning"), ("вега доброе утро", "morning"), ("с добрым утром", "morning"),
    ("я проснулся", "morning"), ("утреннее шоу", "morning"), ("включи сводку дня", "morning"),
    ("доброе утро что у нас сегодня", "morning"), ("доброе утро что нового", "morning"),
    ("спокойной ночи", "night"), ("всем спокойной ночи", "night"), ("я спать", "night"),
    ("я ложусь спать", "night"), ("мы пошли спать", "night"),
    ("я ухожу", "leaving"), ("мы уходим на работу", "leaving"), ("ну я пошел", "leaving"),
    ("меня не будет дома", "leaving"),
    ("разбуди меня утром", None), ("я ушел в себя", None), ("пожелай жене спокойной ночи", None),
    ("что нового", None), ("спать", None), ("я пошла кошка сама по себе", None),
    ("доброе утро страна это передача", None), ("я не ухожу", None)])
def test_which_of_them_is_meant(said: str, which: str | None) -> None:
    assert routines.meant(said) == which


@pytest.mark.parametrize(("reply", "does"), [
    *((yes, "выключи все перед сном") for yes in ("да", "давай", "ну да конечно", "выключи все",
                                                  "да выключи пожалуйста")),
    *((no, "") for no in ("нет", "не надо", "да нет потом", "", "пусть горит", "не выключай")),
    # Whoever wants something else gets that.
    ("только свет", "выключи свет"), ("да только свет в зале", "выключи свет в зале"),
    ("выключи обогреватель", "выключи обогреватель"), ("который час", "который час")])
def test_what_somebody_wants_who_is_asked(reply: str, does: str) -> None:
    assert routines.wanted(reply, "выключи все перед сном") == does


@pytest.mark.parametrize(("said", "asked"), [
    ("спокойной ночи выключи свет", ("night", "выключи свет")),
    ("спокойной ночи все выключай", ("night", "")), ("выключи все спокойной ночи", ("night", "")),
    ("я спать выключи везде свет и все остальное", ("night", "")),
    ("выключи свет и спокойной ночи", ("night", "выключи свет")),
    ("я спать разбуди меня в семь", ("night", "разбуди меня в семь")),
    ("я ухожу выключи все", ("leaving", "")),
    ("мы уходим запусти пылесос", ("leaving", "запусти пылесос")),
    ("доброе утро включи свет", ("morning", "включи свет")),
    ("доброе утро какая сегодня погода", ("morning", "какая сегодня погода")),
    *((said, None) for said in (
        "спокойной ночи", "спокойной ночи малыши", "включи песню спокойной ночи",
        "пожелай маше спокойной ночи", "скажи всем доброе утро", "доброе утро страна",
        "я пошла гулять с собакой", "выключи все", "доброе утро выключи все"))])
def test_something_is_asked_for_together_with_a_greeting(
    said: str, asked: tuple[str, str] | None,
) -> None:
    assert routines.also(said) == asked


def test_she_greets_by_the_clock() -> None:
    assert [routines.hello("morning", hour) for hour in (7, 13, 20)] == [
        "Доброе утро!", "Добрый день!", "Добрый вечер!"]
    assert [routines.hello("leaving", hour) for hour in (7, 19, 1)] == [
        "Хорошего дня!", "Хорошего вечера!", "Хорошего вечера!"]


def test_what_the_hub_tells_becomes_a_sentence() -> None:
    assert [*map(routines.sentence, ("Идёт дождь", "Да.", "Что?", ""))] == [
        "Идёт дождь.", "Да.", "Что?", ""]
