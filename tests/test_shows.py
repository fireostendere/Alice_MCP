"""Sounds, recorded tales and podcasts: what is meant, what is played and what is fetched."""

from __future__ import annotations

import http.server
import json
import re
import socket
import threading
import time
from array import array
from collections.abc import Iterator
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_music import Station, tone, until

from alice_mcp import decoder, music, shows
from alice_mcp import satellite as sat

LIST = json.loads(files("alice_mcp").joinpath("shows.json").read_text(encoding="utf-8"))
GENTLE = {row["said"] for row in LIST["tales"] if row.get("gentle")}
YEAR = datetime.now().year


def urls(shelf: str, said: str) -> tuple[str, ...]:
    return tuple(row["url"] for row in LIST[shelf] if row["said"] == said)


@pytest.fixture
def known(tmp_path: Path) -> shows.Shows:
    return shows.Shows(tmp_path / "shows", lambda *_, **__: None, tmp_path / "places.json")


@pytest.fixture
def station(known: shows.Shows, monkeypatch: pytest.MonkeyPatch) -> Iterator[Station]:
    monkeypatch.setattr(music, "WAITS", (0, 0, 0))
    station = Station(None, monkeypatch)
    station.music.library.shows = known
    yield station
    station.closing.set()
    station.thread.join(5)


def test_the_list_names_who_has_made_each_file_and_on_which_terms(known: shows.Shows) -> None:
    rows = [row for shelf in ("sounds", "lullabies", "calm", "tales") for row in LIST[shelf]
            if not row["url"].startswith("anoisesrc=")]
    for row in [*rows, *LIST["books"]]:
        assert row["url"].startswith("https://") and "?" not in row["url"] and row["by"]
        assert re.fullmatch(r"https://creativecommons\.org/(?:licenses/by/[34]\.0"
                            r"|publicdomain/(?:mark|zero)/1\.0)/", row["licence"])
    assert all(row["reader"] for shelf in ("tales", "books") for row in LIST[shelf])
    names = [known._path(url).name for url in (
        *(row["url"] for row in rows),
        *(row["url"] + file for row in LIST["books"] for file, *_ in row["parts"]))]
    assert len({*names}) == len(names)  # Each has a place of its own in the folder.
    assert not any(name.endswith("mus.mp3") for name in names)  # Whose music that is, nobody knows.
    assert all(row["feed"].startswith("http") for row in LIST["podcasts"])


@pytest.mark.parametrize("said, says, first", [
    ("включи звуки природы", "звуки природы", "шум леса"),
    ("включи шум дождя", "шум дождя", "шум дождя"),
    ("вега поставь пожалуйста шум моря", "шум моря", "шум моря"),
    ("давай звук прибоя", "шум моря", "шум моря"),
    ("шум леса включи", "шум леса", "шум леса"),
    ("включи шум костра", "треск костра", "треск костра"),
    ("включи шум ветра", "шум ветра", "шум ветра"),
    ("хочу послушать шум ручья", "шум ручья", "шум ручья"),
    ("звуки грозы", "шум грозы", "шум грозы"),
    ("включи пение птиц", "пение птиц", "пение птиц"),
    ("включи белый шум для сна", "белый шум", "белый шум"),
    ("включи малышу белый шум на всю ночь", "белый шум", "белый шум"),
    ("включи розовый шум", "розовый шум", "розовый шум"),
    ("коричневый шум", "коричневый шум", "коричневый шум"),
    ("включи шум фена", "шум вентилятора", "шум вентилятора"),
    ("включи колыбельную", "колыбельную", None),
    ("поставь ребенку колыбельную песню", "колыбельную", None),
    ("что нибудь для сна", "спокойную музыку", None),
    ("поставь мне что нибудь спокойное перед сном", "спокойную музыку", None),
    ("включи сказку дюймовочка", "сказку Дюймовочка", "Дюймовочка"),
    ("расскажи сказку про принцессу", "сказку Принцесса на горошине", "Принцесса на горошине"),
    ("расскажи детям сказку на ночь про соловья", "сказку Соловей", "Соловей"),
    ("включи сказку о коньке горбунке", "сказку Конёк-Горбунок", "Конёк-Горбунок"),
    ("поставь аудиосказку про оловянного солдатика", "сказку Стойкий оловянный солдатик",
     "Стойкий оловянный солдатик"),
    ("сказку про бабу ягу расскажи", "сказку Баба-Яга", "Баба-Яга"),
    ("расскажи сказку о розе", "сказку Жаба и роза", "Жаба и роза"),
    ("включи сказку царевна лягушка", "сказку Царевна-лягушка", "Царевна-лягушка"),
    ("расскажи сказку про кащея бессмертного", "сказку Кощей Бессмертный", "Кощей Бессмертный"),
    ("включи аудиокнигу русалочка", "сказку Русалочка", "Русалочка"),
])
def test_what_is_in_the_list_is_known_in_other_words_too(
    known: shows.Shows, said: str, says: str, first: str | None,
) -> None:
    choice = known.wish(said)
    assert isinstance(choice, tuple) and choice[0] == f"Включаю {says}."
    assert first in {None, choice[1][choice[2]].said}


OTHERS = [
    "включи свет", "включи лампу", "включи камин", "включи дождь", "включи ночник для сна",
    "включи звук", "звук", "включи шум", "шум", "что за шум", "убери шум", "выключи шум дождя",
    "откуда шум моря", "сделай шум дождя потише", "что такое белый шум", "включи музыку для сна",
    "включи шум дождя в спальне", "поставь будильник со звуком дождя", "спой колыбельную",
    # Somebody else tells these, and a word more may be what matters.
    "расскажи сказку про колобка", "включи сказку гадкий утенок", "расскажи сказку о царе салтане",
    "расскажи сказку про морозко", "расскажи сказку про волка и семерых козлят",
    "включи сказку три поросенка", "расскажи короткую сказку",
    "сочини сказку", "придумай сказку про лису", "расскажи страшную сказку", "сказка",
    "какая сказка самая длинная", "расскажи историю",
    "включи аудиокнигу мастер и маргарита", "почитай новости", "прочитай сообщение",
    "прочитай список покупок", "почитай стихи пушкина", "включи роман", "включи комедию", "книга",
    "продолжи сказку", "продолжи подкаст", "следующая глава",
    "включи мой любимый подкаст", "включи подкаст про космос", "дальше",
    "включи последний выпуск новостей", "следующий выпуск", "предыдущий выпуск",
    "что такое подкаст"]


def test_what_is_not_in_it_is_left_to_others(station: Station) -> None:
    station.music.library.stations = None
    assert [said for said in OTHERS if station.says(said) is not None] == []


def test_a_tale_without_a_name_is_a_gentle_one_and_not_the_last_again(
    known: shows.Shows,
) -> None:
    last = ""
    for said in ["расскажи сказку", "почитай мне сказку перед сном", "другую сказку",
                 "расскажи еще одну сказку", "включи какую нибудь добрую детскую сказку",
                 "хочу сказку", "включи детские сказки", "можешь рассказать сказку"] * 5:
        choice = known.wish(said)
        assert isinstance(choice, tuple) and choice[2] == 0
        name = choice[0].removeprefix("Включаю сказку ").rstrip(".")
        assert name in GENTLE and name != last
        assert len({item.said for item in choice[1]}) >= len(GENTLE) - 1
        last = name


def test_who_has_written_a_tale_and_who_reads_it_is_known(station: Station) -> None:
    asks = ("кто читает", "кто это сейчас читает", "чей это голос", "кто рассказывает эту сказку",
            "кто написал эту сказку", "кто автор", "чья это сказка")
    assert {station.says(said) for said in asks} == {None}
    station.says("включи сказку дюймовочка")
    station.sounds(1)
    assert [station.says(said) for said in asks] == ["Читает Юрий Каретин."] * 4 + [
        "Автор — Ханс Кристиан Андерсен."] * 3
    assert station.says("кто написал муму") is None
    station.says("включи шум дождя")
    station.sounds(2)
    assert station.says("кто это читает") is None
    for row in (*LIST["tales"], *LIST["books"]):  # She can say each of these names.
        assert not re.search("[A-Za-z]", shows.READERS.get(row["reader"], row["reader"])), row


def test_what_is_on_the_disk_is_played_from_there_and_comes_first(known: shows.Shows) -> None:
    known.folder.mkdir()
    [url] = urls("tales", "Свинопас")
    path = known._path(url)
    path.write_bytes(b"synthetic")
    choice = known.wish("расскажи сказку")
    assert isinstance(choice, tuple) and choice[1][0] == music.Item(
        "Свинопас", (str(path), url), True, "tale", of="Свинопас")
    assert choice[1][1].sources[0].startswith("https://")  # Not there yet.


def test_a_sound_goes_on_until_somebody_ends_it(station: Station) -> None:
    assert station.says("включи шум дождя на полчаса") == "Включаю шум дождя на тридцать минут."
    assert station.music.until and 1790 < station.music.until - time.monotonic() < 1801
    assert station.sounds(1).arguments == (urls("sounds", "шум дождя")[0], "0.0", "again")
    assert station.says("что сейчас играет") == "Играет шум дождя."
    station.sources[-1].sound.put(b"broken")
    assert station.sounds(2).arguments[0] == urls("sounds", "шум дождя")[1]
    assert station.music.obey("next") == "Пение птиц."
    station.sounds(3)
    assert station.music.library.stations
    assert station.music.library.stations.last == ""  # «Включи радио» is no sound.
    assert station.says("выключи шум") == ""
    assert not station.music.playing and station.music.items
    assert station.says("включи белый шум") == "Включаю белый шум."
    assert station.sounds(4).arguments == ("anoisesrc=color=white", "0.0", "again")
    assert station.says("включи радио маяк") == "Включаю Радио Маяк."
    station.sounds(5)
    assert station.says("выключи шум") is None  # That is none.


def test_it_ends_by_itself_as_the_radio_does(station: Station) -> None:
    device: Any = SimpleNamespace(music=station.music, modes=None,
                                  peace=SimpleNamespace(wish=lambda words: None))
    hour = "Хорошо, выключу через час."
    wishes = {"через час выключи": hour, "выключи шум дождя через час": hour,
              "выключи белый шум через час": hour, "выключи звуки природы через час": hour,
              "выключи пение птиц через час": hour, "выключи колыбельную через час": hour,
              "через сорок пять минут выключи": "Хорошо, выключу через сорок пять минут.",
              "через час свет выключи": None, "через час выключи свет": None}
    assert not any(sat.Satellite.sounds(device, said) for said in wishes)  # Nothing is on.
    station.says("включи шум дождя")
    station.sounds(1)
    for said, says in wishes.items():
        work = sat.Satellite.sounds(device, said)
        assert (work and work()) == says, said


def ends(station: Station) -> None:
    """What plays has been heard for a while, and that was all of it."""
    assert station.music.began is not None
    station.music.began -= music.STEADY_S + 1
    station.sources[-1].sound.put(b"")


def test_lullabies_follow_each_other_and_begin_again_after_the_last(station: Station) -> None:
    assert station.says("включи колыбельную") == "Включаю колыбельную."
    many = len(LIST["lullabies"])
    for at in range(1, many + 2):
        source = station.sounds(at)
        assert len(source.arguments) == 2
        ends(station)
    assert station.sources[many].arguments[0] == station.sources[0].arguments[0]
    assert len({source.arguments[0] for source in station.sources}) == many
    station.sounds(many + 2)
    assert station.says("выключи колыбельную") == ""


def test_after_a_tale_there_is_silence_and_another_one_is_a_word_away(station: Station) -> None:
    assert station.says("включи сказку принцесса на горошине")
    [url] = urls("tales", "Принцесса на горошине")
    assert station.sounds(1).arguments == (url, "0.0")
    station.music.since += 40
    assert station.says("сначала") == ""
    assert station.sounds(2).arguments == (url, "0.0")
    station.music.since += 40
    station.music.obey("pause")
    assert station.says("продолжи сказку") == ""
    assert 40 <= float(station.sounds(3).arguments[1]) < 42
    other = station.music.obey("next").removesuffix(".")
    assert other in GENTLE - {"Принцесса на горошине"}
    station.sounds(4)
    station.says("включи сказку принцесса на горошине")
    station.sounds(5).sound.put(b"")
    until(lambda: not station.music.items)
    assert not station.failed and len(station.sources) == 5
    assert "горошине" not in (station.says("другую сказку") or "горошине")
    station.sounds(6)
    assert station.says("выключи сказку") == ""


def test_the_parts_of_a_long_tale_belong_together(station: Station) -> None:
    station.says("включи сказку конек горбунок")
    for at, url in enumerate(urls("tales", "Конёк-Горбунок"), 1):
        assert station.sounds(at).arguments[0] == url
        ends(station)
    until(lambda: not station.music.items)


def test_a_stream_that_breaks_off_goes_on_from_there(station: Station) -> None:
    [url] = urls("tales", "Принцесса на горошине")
    station.says("включи сказку принцесса на горошине")
    source: Any = station.sounds(1)
    source.wait = lambda: 1  # The decoder has failed.
    station.music.since += 40
    ends(station)
    source = station.sounds(2)
    assert source.arguments[0] == url and 60 <= float(source.arguments[1]) < 70
    ends(station)  # And this was all of it.
    until(lambda: not station.music.items)
    assert len(station.sources) == 2


def test_a_tale_begins_when_she_has_finished(station: Station) -> None:
    station.music.soften(True)
    station.says("расскажи сказку")
    until(lambda: station.sources)
    station.sources[0].sound.put(b"\1" * 100)
    time.sleep(0.2)
    assert station.music.began is None
    station.music.soften(False)
    until(lambda: station.music.began is not None)
    station.music.soften(True)  # A question in the middle of it.
    assert station.player.softer == music.SOFTER and station.music.playing
    station.says("включи шум моря")
    station.sounds(2)  # A sound has no words to be missed.


@pytest.mark.parametrize("said, says", [
    ("включи книгу дубровский", "Дубровский, главы 1–2"),
    ("включи аудиокнигу евгений онегин", "Евгений Онегин, глава 1"),
    ("почитай евгения онегина", "Евгений Онегин, глава 1"),
    ("давай почитаем горе от ума", "Горе от ума, действие 1, явления 1–4"),
    ("включи книгу предложение", "Предложение"),
    ("включи рассказ бежин луг", "Записки охотника, Бежин луг"),
    ("почитай метель пушкина", "Повести Белкина, Метель"),
    ("прочитай мне рассказ про лягушку путешественницу",
     "Рассказы для детей и взрослых, Лягушка-путешественница"),
    ("включи рассказ зверь лескова", "Святочные рассказы, Зверь: главы 1–9"),
    ("почитай тэффи", "Карусель, Маляр"),
    ("почитай льва толстого", "Детство, глава 1. Учитель Карл Иваныч"),
    ("расскажи сказку про щелкунчика", "Щелкунчик и мышиный король, Рождественский вечер"),
    ("расскажи сказку о диком помещике", "Сказки Салтыкова-Щедрина, Дикий помещик"),
])
def test_a_book_is_known_by_its_name_a_story_in_it_or_its_writer(
    known: shows.Shows, said: str, says: str,
) -> None:
    choice = known.wish(said)
    assert isinstance(choice, tuple) and choice[0] == f"Включаю: {says}."
    assert choice[1][choice[2]].said == says and choice[1][choice[2]].since == 0


def test_a_bare_name_is_enough_if_nothing_else_can_be_meant(known: shows.Shows) -> None:
    for said, says in (("дюймовочку", "сказку Дюймовочка"), ("онегина", "Евгений Онегин, глава 1"),
                       ("метель пушкина", "Повести Белкина, Метель")):
        choice = known.titled(said)
        assert choice and choice[0].endswith(f" {says}.")
    for said in ("метель", "детство", "карусель", "снежная королева", "свет", "сказку"):
        assert known.titled(said) is None, said


def test_a_book_without_a_name_is_asked_about(known: shows.Shows) -> None:
    for said in ("включи аудиокнигу", "почитай мне книгу", "почитай", "давай почитаем",
                 "включи другую книгу", "продолжи книгу"):
        asks: Any = known.wish(said)
        words = asks()
        assert words.startswith("Есть ") and words.endswith(f" и другие. {shows.WHICH_BOOK}")
        second: Any = known.wish("включи книгу вторую")
        assert known.asked[1] in words and second[1][0].of == known.asked[1]
    asks = known.wish("почитай пушкина")
    assert asks() == f"Есть Евгений Онегин, Повести Белкина и Дубровский. {shows.WHICH_BOOK}"
    third: Any = known.wish("включи книгу третью")
    assert third[0] == "Включаю: Дубровский, главы 1–2."


def test_what_there_is_to_be_heard_is_named(station: Station) -> None:
    books = played(station, "какие книги у тебя есть")
    assert "Евгений Онегин" in books and books.endswith(f" Всего книг {len(LIST['books'])}.")
    tales = played(station, "какие сказки ты знаешь").removeprefix("Например, ").rstrip(".")
    assert len(GENTLE & {*tales.split(", ")}) == 6


def test_the_chapters_of_a_book_are_asked_for_in_many_ways(station: Station) -> None:
    station.says("включи книгу записки из подполья")
    station.sounds(1)
    for said, says in (
            ("следующая глава", "часть 1, главы 3–4"),
            ("включи следующую главу", "часть 1, глава 5"),
            ("предыдущая глава", "часть 1, главы 3–4"), ("включи седьмую главу", None),
            ("глава десять", "часть 1, главы 9–10"), ("включи главу номер одиннадцать", None),
            ("следующую главу", "часть 2, глава 1"), ("пятая глава", "часть 2, глава 5"),
            ("перейди к третьей главе", "часть 2, глава 3")):
        words = station.says(said)
        assert says is None or words == f"Записки из подполья, {says}.", said
        station.sounds(len(station.sources) + 1)
    assert station.says("какая это глава") == "Играет Записки из подполья, часть 2, глава 3."
    assert station.says("что ты читаешь") == "Играет Записки из подполья, часть 2, глава 3."
    assert station.says("кто это читает") == "Читает Валерий Яковлев."
    assert station.says("а кто автор этой книги") == "Автор — Фёдор Достоевский."
    assert station.says("глава двадцать") == "Такой главы здесь нет."
    assert station.says("включи десятую главу") == "Записки из подполья, часть 2, глава 10."
    station.sounds(len(station.sources) + 1)
    assert station.says("следующая глава") == "Это конец книги."
    assert station.says("хватит читать") is None  # The station's program knows that by itself.
    assert station.says("останови книгу") == ""
    assert not station.music.playing


def test_a_book_goes_on_tomorrow_where_somebody_has_broken_off(
    station: Station, known: shows.Shows, monkeypatch: pytest.MonkeyPatch,
) -> None:
    station.says("включи книгу дубровский")
    station.sounds(1)
    station.says("следующая глава")
    station.sounds(2)
    station.music.since = 754.0
    assert station.says("останови книгу") == ""
    until(lambda: known.left.get("Дубровский", {}).get("at") == 754)
    station.says("включи сказку дюймовочка")
    station.sounds(3)
    station.music.since += 5
    station.music.forget()  # Something else is played there.
    assert known.places
    until(lambda: "Дюймовочка" in json.loads(known.places.read_bytes()))
    assert known.places.stat().st_mode & 0o77 == 0
    after = shows.Shows(known.folder, known.log, known.places)  # The program was started anew.
    for said, name, since in (("продолжи книгу", "Дубровский, главы 3–5", 744),
                              ("включи книгу", "Дубровский, главы 3–5", 744),
                              ("включи книгу дубровский", "Дубровский, главы 3–5", 744),
                              ("продолжи дубровского", "Дубровский, главы 3–5", 744),
                              ("продолжи сказку", "Дюймовочка", 0),
                              ("читай дальше", "Дюймовочка", 0)):  # The last of all.
        choice: Any = after.wish(said)
        assert choice[0] == f"Продолжаю: {name}.", said
        assert choice[1][choice[2]].since == since
    for said in ("включи книгу дубровский с начала", "почитай дубровского сначала"):
        choice = after.wish(said)
        assert choice[0] == "Включаю: Дубровский, главы 1–2." and choice[1][0].since == 0
    station.music.library.shows = after
    assert station.says("продолжи книгу") == "Продолжаю: Дубровский, главы 3–5."
    assert station.sounds(4).arguments[1] == "744.0"
    station.music.obey("next")
    station.sounds(5)
    monkeypatch.setattr(music, "KEEP_S", 0)  # It is written down now and then, too.
    station.music.since += 99
    until(lambda: after.left["Дубровский"]["at"] >= 99)


def test_what_goes_on_is_what_was_named_and_not_the_last_thing_that_was_played(
    station: Station, known: shows.Shows,
) -> None:
    station.says("включи книгу дубровский")
    station.sounds(1)
    station.says("включи сказку дюймовочка")
    station.sounds(2)
    station.says("выключи сказку")
    until(lambda: len(known.left) == 2)
    assert station.says("продолжи книгу") == "Продолжаю: Дубровский, главы 1–2."
    station.sounds(3)
    assert station.says("продолжи сказку") == "Продолжаю: Дюймовочка."
    station.sounds(4)
    station.music.obey("pause")
    assert station.says("продолжи сказку") == station.says("читай дальше") == ""
    station.sounds(5)
    station.says("включи шум дождя")
    station.sounds(6)
    station.music.obey("pause")
    assert station.says("продолжи шум дождя") == ""
    station.sounds(7)
    assert station.says("продолжи книгу") == "Продолжаю: Дубровский, главы 1–2."
    station.sounds(8)


def test_every_owner_has_a_place_of_their_own(
    station: Station, known: shows.Shows, monkeypatch: pytest.MonkeyPatch,
) -> None:
    speaks = [""]
    monkeypatch.setattr(station.music, "who", lambda: speaks[0])
    station.says("включи книгу дубровский")
    station.sounds(1)
    for count, (who, said, since, kept) in enumerate((
            ("Маша", "третья глава", 100.0, 1), ("Маша", "включи книгу дубровский", 100.0, 2),
            ("Саша", "включи книгу дубровский с начала", 200.0, 3),
            ("Саша", "включи книгу белые ночи", 300.0, 5),
            ("", "включи сказку дюймовочка", 30.0, 6)), 2):
        speaks[0] = who
        station.says(said)
        station.sounds(count)
        station.music.since = since
        station.says("выключи сказку" if "сказку" in said else "останови книгу")
        until(lambda kept=kept: len(known.left) == kept)
    with known.lock:  # The last of them is on the disk, too.
        pass
    after, night = shows.Shows(known.folder, known.log, known.places), "Белые ночи, ночь первая"
    for who, said, name, begins in (
            ("Маша", "продолжи мою книгу", "Дубровский, главы 3–5", 90),
            ("Саша", "продолжи книгу", night, 290),
            ("Саша", "включи книгу дубровский", "Дубровский, главы 1–2", 190),
            ("Маша", "включи книгу белые ночи", night, 290),  # As anybody has left it.
            ("", "продолжи книгу", night, 290), ("Ира", "продолжи книгу", night, 290),
            ("", "включи книгу дубровский", "Дубровский, главы 1–2", 190),
            ("Маша", "продолжи сказку", "Дюймовочка", 20)):
        choice: Any = after.wish(said, lambda who=who: who)
        assert choice[0] == f"Продолжаю: {name}.", (who, said)
        assert choice[1][choice[2]].since == begins, (who, said)
    named: Any = after.titled("дубровского", lambda: "Маша")
    assert named[1][named[2]].since == 90
    over = music.Item("", ("",), kind="chapter", of="Белые ночи", whose="Саша")
    after.leaves(over, -1)
    again: Any = after.wish("продолжи книгу", lambda: "Саша")
    assert again[0] == "Продолжаю: Дубровский, главы 1–2." and "Белые ночи" not in after.left


def test_their_own_book_takes_the_place_of_somebody_elses(
    station: Station, known: shows.Shows, monkeypatch: pytest.MonkeyPatch,
) -> None:
    speaks = ["Саша"]
    monkeypatch.setattr(station.music, "who", lambda: speaks[0])
    station.says("включи книгу белые ночи")
    station.sounds(1)
    station.music.since = 300.0
    until(lambda: known.left.get("Белые ночи", {}).get("at", 0) >= 300)
    speaks[0] = "Маша"
    station.says("включи книгу дубровский")
    station.sounds(2)
    for who, said in (("Маша", "продолжи мою книгу"), ("Саша", "продолжи книгу"),
                      ("Саша", "продолжи эту книгу"), ("", "продолжи мою книгу")):
        speaks[0] = who
        assert station.says(said) == "" and station.music.item.of == "Дубровский", (who, said)
    speaks[0] = "Саша"
    assert station.says("продолжи мою книгу") == "Продолжаю: Белые ночи, ночь первая."
    station.sounds(3)


def test_nobody_hears_at_every_chapter_who_reads_it_for_whom(
    station: Station, known: shows.Shows,
) -> None:
    book = next(row for row in LIST["books"] if row["said"] == "Поездка в Полесье")
    one, two, three = (part[2] for part in book["parts"])
    assert all(5 < start < 40 for row in LIST["books"] for _, _, *starts in row["parts"]
               for start in starts)

    def begins(turn: int, at: float) -> None:
        assert float(station.sounds(turn).arguments[1]) == at

    station.says("включи книгу поездка в полесье")
    begins(1, one)
    ends(station)
    begins(2, two)  # That one came by itself.
    station.music.since += 100
    station.music.obey("pause")
    until(lambda: known.left.get("Поездка в Полесье", {}).get("at", 0) > two + 99)
    station.music.obey("resume")
    assert two + 100 <= float(station.sounds(3).arguments[1]) < two + 101
    station.music.wind(-600)
    begins(4, two)
    station.music.obey("next")
    begins(5, three)
    station.says("включи книгу поездка в полесье с начала")
    begins(6, one)
    tale = next(row for row in LIST["tales"] if row["said"] == "Лягушка-путешественница")
    station.says("включи сказку лягушка путешественница")
    begins(7, tale["skips"])
    station.says("включи сказку дюймовочка")  # Who reads that begins with it.
    begins(8, 0)


def test_a_book_that_was_read_to_its_end_begins_anew(station: Station, known: shows.Shows) -> None:
    station.says("включи книгу поездка в полесье")
    for at, says in enumerate(("часть 1", "часть 2", "часть 3"), 1):
        station.sounds(at)
        assert station.music.now() == f"Играет Поездка в Полесье, {says}."
        ends(station)
        if at < 3:
            until(lambda after=f"part{at + 1}_": after in str(known.left))
    until(lambda: not station.music.items and not known.left)
    choice: Any = known.wish("включи книгу поездка в полесье")
    assert choice[0] == "Включаю: Поездка в Полесье, часть 1."


NOWHERE = "http:" + "//[/4.mp3"
FEED = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Радио-Т</title>
<item><title>Выпуск 2?!</title><itunes:title>другое</itunes:title>
 <pubDate>Sat, 07 Mar {YEAR} 20:00:00 +0000</pubDate>
 <enclosure type="audio/mpeg" length="1" url="https://x.test/2.mp3?a=1&amp;b=2"/></item>
<item><title><![CDATA[Выпуск 3: <b>гости</b> &quot;и&quot; 🎙 https://x.test/a #радио]]></title>
 <enclosure url="http://x.test/3.mp3"/><pubDate>Sat, 14 Mar {YEAR} 20:00:00 GMT</pubDate></item>
<item><title>Старый</title><pubDate>Mon, 23 Dec 2024 12:00:00 +0300</pubDate>
 <enclosure url="https://x.test/1.mp3"/></item>
<item><title>Дома</title><pubDate>Sat, 28 Mar {YEAR} 20:00:00 GMT</pubDate>
 <enclosure url="http://home.test/4.mp3"/></item>
<item><title>Нигде</title><pubDate>Sat, 28 Mar {YEAR} 20:00:00 GMT</pubDate>
 <enclosure url="{NOWHERE}"/></item>
<item><title>Файл</title><pubDate>Sat, 21 Mar {YEAR} 20:00:00 GMT</pubDate>
 <enclosure url="file:///etc/passwd"/></item>
<item><title>Без даты</title><pubDate>вчера</pubDate><enclosure url="https://x.test/4.mp3"/></item>
<item><title>Без звука</title><pubDate>Sat, 21 Mar {YEAR} 20:00:00 GMT</pubDate></item>
"""
END = "</channel></rss>"
NEWEST = "выпуск от четырнадцатого марта: Выпуск 3: гости \"и\" радио"


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What is where on the internet: bytes, or what goes wrong there."""
    there: dict[str, Any] = {"asked": []}

    def read(url: str) -> bytes:
        there["asked"].append(url)
        answer = there.get(url, OSError("synthetic"))
        if isinstance(answer, Exception):
            raise answer
        return bytes(answer)

    monkeypatch.setattr(shows, "_read", read)
    monkeypatch.setattr(shows, "_public", lambda host: host == "x.test")
    return there


def played(station: Station, words: str) -> str:
    """As the satellite does it: what had to be fetched begins after that."""
    work: Any = station.music.wish(words)
    while callable(work):
        work = work()
    return str(work)


@pytest.mark.parametrize("said", [
    "включи подкаст радио т", "подкаст радиот", "включи последний выпуск подкаста радио т",
    "давай послушаем подкаст радио тэ пожалуйста", "включи новый выпуск радио т",
    "подкаст радио т включи", "включи подкаст радио т последний выпуск"])
def test_a_podcast_begins_with_its_newest_episode(
    station: Station, net: dict[str, Any], said: str,
) -> None:
    net[LIST["podcasts"][0]["feed"]] = (FEED + END).encode()
    work: Any = station.music.wish(said)
    assert net["asked"] == []  # Not while the microphone waits for it.
    begin = work()
    time.sleep(0.05)
    assert not station.music.playing  # Somebody may have said something else meanwhile.
    assert begin() == f"Включаю подкаст Радио-Т, {NEWEST}."
    assert station.sounds(1).arguments == ("http://x.test/3.mp3", "0.0")


def test_episodes_follow_each_other_by_their_dates(station: Station, net: dict[str, Any]) -> None:
    net[LIST["podcasts"][0]["feed"]] = (FEED + END).encode()
    played(station, "включи подкаст радио т")
    station.sounds(1)
    station.music.since += 40
    assert station.says("следующий выпуск") == "Это самый новый выпуск."
    assert station.music.obey("next") == "Это самый новый выпуск."
    assert station.says("предыдущий выпуск") == "Выпуск от седьмого марта: Выпуск 2."
    assert station.sounds(2).arguments[0] == "https://x.test/2.mp3?a=1&b=2"
    station.music.since += 40
    again = station.music.obey("previous")  # From its beginning.
    assert again == "Выпуск от седьмого марта: Выпуск 2."
    station.sounds(3)
    assert station.says("включи предыдущий выпуск") == (
        "Выпуск от двадцать третьего декабря 2024 года: Старый.")
    station.sounds(4)
    assert station.says("предыдущий выпуск") == "Более старых выпусков я не вижу."
    assert station.says("что играет") == (
        "Играет выпуск от двадцать третьего декабря 2024 года: Старый.")
    station.sources[-1].sound.put(b"")  # It ends, and the next newer one begins.
    assert station.sounds(5).arguments[0] == "https://x.test/2.mp3?a=1&b=2"
    assert station.says("выключи подкаст") == ""


def test_a_podcast_goes_on_with_the_episode_that_was_broken_off(
    station: Station, known: shows.Shows, net: dict[str, Any],
) -> None:
    net[LIST["podcasts"][0]["feed"]] = (FEED + END).encode()
    played(station, "включи подкаст радио т")
    station.sounds(1)
    station.says("предыдущий выпуск")
    station.sounds(2)
    station.music.since += 600
    station.music.forget()
    until(lambda: known.left.get("Радио-Т", {}).get("at") == 600)
    for at, said in enumerate(("продолжи подкаст", "продолжи радио т", "дослушаем подкаст"), 3):
        assert played(station, said) == "Продолжаю: выпуск от седьмого марта: Выпуск 2."
        since = str(610.0 - 10 * (at - 1))  # A little is said again each time.
        assert station.sounds(at).arguments == ("https://x.test/2.mp3?a=1&b=2", since)
        station.music.forget()
        until(lambda since=since: known.left["Радио-Т"]["at"] == float(since))


def test_only_so_many_places_are_kept(known: shows.Shows, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shows, "LEFT", 2)
    for name in ("Дубровский", "Детство", "Дубровский", "Белые ночи"):
        known.leaves(music.Item(name, ("https://x.test/a.mp3",), True, "chapter", of=name), 7)
    assert [*known.left] == ["Дубровский", "Белые ночи"]
    assert known.places
    known.places.write_text("{broken")  # Then nothing was broken off.
    assert shows.Shows(known.folder, known.log, known.places).left == {}


def test_what_comes_too_late_is_not_begun() -> None:
    said: list[str] = []
    device: Any = SimpleNamespace(say=lambda words, hush: said.append(words), signs={})
    hush = threading.Event()
    sat.Satellite.attune(device, lambda: lambda: "Включаю подкаст.", hush)
    sat.Satellite.attune(device, lambda: "Например.", hush)
    hush.set()  # She was called again, or silenced.
    sat.Satellite.attune(device, lambda: lambda: said.append("begun") or "", hush)
    assert said == ["Включаю подкаст.", "Например."]


def test_some_podcasts_are_named(station: Station) -> None:
    for said in ("какие подкасты ты знаешь", "какие есть подкасты", "список подкастов"):
        assert played(station, said).startswith("Например, Радио-Т, ")


def test_a_podcast_without_a_name_is_asked_about(known: shows.Shows) -> None:
    for said in ("включи подкаст", "хочу послушать подкаст", "поставь подкасты"):
        asks: Any = known.wish(said)
        assert asks().startswith("Есть Радио-Т, ") and asks().endswith(shows.WHICH_PODCAST)


def test_a_reply_may_count_what_was_named(known: shows.Shows) -> None:
    for place, said in enumerate(("первый", "второй", "третий")):
        found: Any = known.wish(f"включи подкаст {said}")
        assert found.args == (LIST["podcasts"][place]["said"], LIST["podcasts"][place]["feed"])


def test_a_name_that_was_badly_heard_is_the_nearest_of_the_list(
    station: Station, net: dict[str, Any],
) -> None:
    net[f"{shows.DIRECTORY}{shows.quote('волка')}"] = b'{"results": []}'
    net[next(row["feed"] for row in LIST["podcasts"] if row["said"] == "Полка")] = (
        FEED + END).encode()
    assert station.music.wish("включи подкаст волка") is None  # First its own name is looked for.
    begin: Any = station.music.bare("включи подкаст волка")
    while callable(begin):
        begin = begin()
    assert begin == f"Включаю подкаст Полка, {NEWEST}."


def test_any_podcast_is_one_of_the_list(known: shows.Shows) -> None:
    there = {*known.podcasts.values()}
    for said in ("включи любой подкаст", "включи какой нибудь подкаст", "другой подкаст",
                 "включи подкаст какой нибудь", "включи подкаст на твой выбор",
                 "включи подкаст все равно"):
        found: Any = known.wish(said)
        assert found.func == known.podcast and found.args in there, said
    assert known.wish("включи подкаст любовь") is None  # Somebody else may know one.


@pytest.mark.parametrize("raw, many", [
    ((FEED + END).encode(), 4), (FEED.encode(), 4),  # It was cut off.
    (FEED.encode() + b"<item><title>&nbsp;</title></item>", 4), (b"", 0), (b"<html><p>", 0),
    ((FEED + END).replace("UTF-8", "windows-1251").replace("🎙", "").encode("cp1251"), 4)])
def test_a_feed_is_read_as_far_as_it_goes(raw: bytes, many: int) -> None:
    assert [each[1] for each in shows.episodes(raw)] == [
        "Старый", "Выпуск 2", 'Выпуск 3: гости "и" радио', "Дома"][:many]


def test_a_feed_brings_no_entities_and_no_endless_title() -> None:
    for raw in (b'<!DOCTYPE x [<!ENTITY a "aaaa">]><rss/>', FEED.encode("utf-16")):
        with pytest.raises(ValueError):
            shows.episodes(raw)
    long = shows.episodes((FEED + END).replace("Старый", "очень длинно " * 999).encode())[0][1]
    assert 50 < len(long) < 200 and long.endswith(("очень", "длинно"))


def test_a_podcast_that_is_not_in_the_list_is_looked_for_by_its_name(
    station: Station, net: dict[str, Any],
) -> None:
    said = "включи подкаст как устроен мир"
    assert station.music.wish(said) is None
    for answer in (OSError("synthetic"), b"not JSON", b"{}", b'{"results": [{}, 5]}',
                   b'{"results": []}'):
        net[f"{shows.DIRECTORY}%D0%BA%D0%B0%D0%BA%20%D1%83%D1%81%D1%82%D1%80%D0%BE%D0%B5%D0%BD"
            "%20%D0%BC%D0%B8%D1%80"] = answer
        assert station.music.bare(said) is None and len(net["asked"]) == 1
        net["asked"].clear()
    rows = [{"collectionName": "Как был устроен мой гараж", "feedUrl": "https://x.test/no"},
            {"collectionName": "Как устроен мир?"},
            {"collectionName": "Как устроен мир. Подкаст 🎙", "feedUrl": "https://x.test/feed"}]
    net[next(iter({*net} - {"asked"}))] = json.dumps({"results": rows}).encode()
    assert station.music.bare(said) is None  # Its feed is not there.
    net["https://x.test/feed"] = b"<rss/>"
    assert station.music.bare(said) is None  # Nor is there anything in it.
    net["https://x.test/feed"] = (FEED + END).encode()
    begin: Any = station.music.bare(said)
    assert not station.music.playing
    while callable(begin):
        begin = begin()
    assert begin == f"Включаю подкаст Как устроен мир. Подкаст, {NEWEST}."
    net["asked"].clear()
    for other in ("включи свет", "включи последний выпуск новостей", "включи кино"):
        assert station.music.bare(other) is None and net["asked"] == []


def test_nothing_is_fetched_from_inside_the_home(monkeypatch: pytest.MonkeyPatch) -> None:
    here, there = "127.0.0" + ".1", ".".join("8888")
    found = {"public.test": [there], "both.test": [there, here], "six.test": [":" + ":1"],
             "home.test": ["192.168.0" + ".1"]}

    def looked_up(host: str, port: None) -> list[Any]:
        if host not in found:
            raise socket.gaierror
        return [(0, 0, 0, "", (address, 0)) for address in found[host]]

    monkeypatch.setattr(socket, "getaddrinfo", looked_up)
    good = "https://public.test/feed"
    assert shows._checked(good) == good and not shows._public("nowhere.test")
    turned = shows._Turns().redirect_request
    request: Any = shows.urllib.request.Request(good)
    assert turned(request, None, 302, "", {}, good + "/2").full_url == good + "/2"  # type: ignore
    for bad in ("http://home.test/", "http://both.test/a", "http://six.test/", "file:///etc/passwd",
                "ftp://public.test/a", "//public.test/", "http:///a", ""):
        with pytest.raises(ValueError):
            shows._checked(bad)
        with pytest.raises(ValueError):
            turned(request, None, 302, "", {}, bad)  # type: ignore[arg-type]


class Archive(http.server.BaseHTTPRequestHandler):
    """Gives whole files, files that break off, and none."""

    asked: list[str] = []
    broken: set[str] = set()

    def do_GET(self) -> None:
        self.asked.append(self.path)
        size = {"/many.mp3": 999, "/no.mp3": 0}.get(self.path, 100)
        self.send_response(200 if size else 404)
        if self.path != "/unknown.mp3":
            self.send_header("Content-Length", str(size))
        self.end_headers()
        self.wfile.write(b"x" * (50 if self.path in self.broken else size))

    def log_message(self, *_: Any) -> None: ...


def test_the_files_of_the_list_are_fetched_once_and_whole(
    known: shows.Shows, monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = http.server.HTTPServer(("localhost", 0), Archive)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://localhost:{server.server_port}"
    names = ["%D0%B0.mp3", "many.mp3", "broken.mp3", "no.mp3", "unknown.mp3", "b.mp3"]
    known.shelves = {"sounds": {"шум": [f"{base}/{name}" for name in names[:-1]],
                                "белый шум": ["anoisesrc=color=white"]}}
    known.books = {"Книга": {"url": f"{base}/", "parts": [[names[-1], "глава 1"]]}}
    monkeypatch.setattr(shows, "_checked", lambda url: url)
    monkeypatch.setattr(shows, "MOST", 500)
    monkeypatch.setattr(shows, "RETRY_S", 0.05)
    monkeypatch.setattr(shows.internet, "there", lambda: True)
    monkeypatch.setattr(Archive, "asked", [])
    monkeypatch.setattr(Archive, "broken", {"/broken.mp3"})
    told, closing = [], threading.Event()
    monkeypatch.setattr(known, "log", lambda what, **more: told.append(what))
    thread = threading.Thread(target=known.run, args=(closing,))
    thread.start()
    try:
        until(lambda: (known.folder / "b.mp3").exists())
        assert Archive.asked[:6] == [f"/{name}" for name in names] and len(told) == 4
        assert sorted(path.name for path in known.folder.iterdir() if path.suffix == ".mp3") == [
            "b.mp3", "а.mp3"]
        assert (known.folder / "а.mp3").read_bytes() == b"x" * 100
        Archive.broken.clear()  # It is tried again later.
        until(lambda: (known.folder / "broken.mp3").exists())
    finally:
        closing.set()
        thread.join(5)
        server.shutdown()
        server.server_close()
    assert Archive.asked.count("/b.mp3") == 1 and not [*known.folder.glob("*.part")]
    assert known._item("sound", "шум", [f"{base}/b.mp3"]).sources[0] == str(known.folder / "b.mp3")


def test_without_the_internet_only_the_first_of_the_files_is_tried(
    known: shows.Shows, monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[str] = []
    closing = threading.Event()

    def fetch(url: str, closing: threading.Event) -> None:
        closing.set()  # After this round.
        raise OSError

    monkeypatch.setattr(known, "log", lambda what, **more: told.append(what))
    monkeypatch.setattr(known, "_fetch", fetch)
    monkeypatch.setattr(shows.internet, "there", lambda: closing.clear())
    monkeypatch.setattr(closing, "wait", lambda seconds: closing.set())
    known.run(closing)
    assert told == ["a show was not fetched"]


def test_the_decoder_goes_on_with_a_file_from_its_beginning_and_makes_noise(
    tmp_path: Path,
) -> None:
    pytest.importorskip("av")
    path = str(tone(tmp_path / "1.wav", 1, 0.5))
    half = decoder.RATE  # Bytes: half a second.

    def seconds(sound: Iterator[bytes], most: int) -> bytes:
        got = b""
        while len(got) < most * half * 2 and (piece := next(sound, b"")):
            got += piece
        return got

    assert len(seconds(decoder.sound(path, 0), 3)) < 1.2 * half * 2
    looped = array("h", seconds(decoder.sound(path, 0, again=True), 3))
    assert len(looped) >= 3 * decoder.RATE
    assert max(map(abs, looped[-decoder.RATE // 2:])) > 1000
    with decoder.started("anoisesrc=color=pink", "0", "again") as process:
        assert process.stdout is not None
        noise = array("h", process.stdout.read(4 * decoder.RATE))
        process.kill()
    assert len(noise) == 2 * decoder.RATE and len(set(noise)) > 1000
    (tmp_path / "no.mp3").write_bytes(b"nothing of music")
    with pytest.raises(Exception):  # noqa: B017  (Whatever: it ends.)
        next(decoder.sound(str(tmp_path / "no.mp3"), 0, again=True))


@pytest.mark.parametrize("words, says", [
    ("шумом моря", "Включаю шум моря."), ("шум моря", "Включаю шум моря."),
    ("пением птиц", "Включаю пение птиц."), ("звуками природы", "Включаю звуки природы."),
    ("звуком дождя", "Включаю шум дождя."), ("белым шумом", "Включаю белый шум."),
    ("треском костра", "Включаю треск костра."), ("колыбельной", "Включаю колыбельную."),
    ("сказкой", None), ("сказку", None), ("подкастом", None), ("подкаст", None)])
def test_an_alarm_may_be_a_sound_but_no_tale(
    station: Station, words: str, says: str | None,
) -> None:
    choice = station.music.wakes(words, False)
    assert (choice and choice[0]) == says
