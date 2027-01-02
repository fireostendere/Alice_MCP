"""Radio and the home's own music: what is meant, what sounds, and who makes way for whom."""

from __future__ import annotations

import http.client
import http.server
import io
import json
import queue
import subprocess
import sys
import threading
import time
import wave
from array import array
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import audius, decoder, music, radio, songs


def row(name: str, tags: str = "", url: str = "") -> dict[str, Any]:
    return {"name": name, "url": url or f"http://radio.test/{len(name)}/{name}", "tags": tags}


ROWS = [row("Европа плюс"), row("Русское Радио"), row("Радио Маяк", "news,talk"), row("DFM"),
        row("Relax FM Chillout", "chillout"), row("Modern Talking Radio"), row("NRJ Russia"),
        row("Радио JAZZ 89.1 256kbps", "jazz"), row("Smooth Jazz Lounge", "jazz,lounge"),
        row("STUDIO 21"), row("Radio Beograd 202"), row("Радио 7 на семи холмах"),
        row("ДИСКОТЕКА 90-Х", "90s"), row("Radio Sloboda Kraljevo"), row("Classic FM", "classical"),
        row("Радио Маяк", url="http://radio.test/another"), row("Radio X", url="rtsp://no.test"),
        row("Russian Rock", "rock,russian"), row("Хит", "pop"), row("Europa Plus K-Pop", "pop")]
KNOWN = radio.stations(ROWS)


@pytest.mark.parametrize("said, wish", [
    ("включи радио", ("radio", "")),
    ("включи радио маяк", ("radio", "маяк")),
    ("вруби радио европа плюс пожалуйста", ("radio", "европа плюс")),
    ("поставь мне русское радио", ("radio", "русское")),
    ("радио маяк", ("radio", "маяк")),
    ("включи европу плюс", ("radio", "европу плюс")),
    ("включи авторадио", ("radio", "авторадио")),
    ("включи radio energy", ("radio", "energy")),
    ("включи студию двадцать один", ("radio", "студию двадцать один")),
    ("давай послушаем радио", ("radio", "")),
    ("включи какое нибудь радио", ("radio", "")),
    ("найди радио шансон", ("radio", "шансон")),
    ("переключи на радио рекорд", ("radio", "рекорд")),
    ("включи джазовое радио", ("radio", "джазовое")),
    ("включи другое радио", ("next", "")),
    ("следующая станция", ("next", "")),
    ("включи предыдущую станцию", ("previous", "")), ("верни прошлую песню", ("previous", "")),
    ("переключи станцию", ("next", "")), ("переключись на другую станцию", ("next", "")),
    ("что сейчас играет", ("now", "")), ("что это игра", ("now", "")),  # Its end is often lost.
    ("что это за песня", ("now", "")),
    ("кто это поет", ("now", "")),
    ("какое радио сейчас включено", ("now", "")),
    ("какие радиостанции ты знаешь", ("names", "")),
    ("выключи радио", ("off", "")),
    ("включи эту песню еще раз", ("first", "")),
    ("начни сначала", ("first", "")), ("перемотай на начало", ("first", "")),
    ("включи музыку", ("any", "")),
    ("музыку", ("any", "")),
    ("хочу послушать какую нибудь хорошую музыку", ("any", "")),
    ("включи что нибудь", ("any", "")),
    ("включи джаз", ("any", "джаз")),
    ("поставь спокойную музыку для сна", ("any", "спокойную для сна")),
    ("включи тихую и спокойную музыку", ("any", "тихую спокойную")),
    ("включи рок или джаз", ("any", "рок джаз")),
    ("давай русский рок", ("any", "русский рок")),
    ("музыку включи", ("any", "")),
    ("поставь что нибудь для сна", ("any", "для сна")),
    ("включи музыку для гостей", ("any", "для гостей")),
    ("включи что нибудь под ужин", ("any", "под ужин")),
    ("включи музыку под уборку", ("any", "под уборку")),
    ("включи музыку для романтического ужина", ("any", "для романтического ужина")),
    ("джаз давай", ("any", "джаз")),
    ("включи нам что нибудь послушать", ("any", "")),
    ("включи звуки природы", ("any", "звуки природы")),
    *((said, ("any", "")) for said in (
        "сделай музыку", "музыка нужна", "мне нужна музыка", "можешь поставить музыку",
        "давай включим музыку", "заиграй что нибудь", "поиграй музыку", "пусть поиграет музыка",
        "включи уже музыку", "включи музыку снова", "включи музыку здесь", "включи крутую музыку",
        "включи что нибудь музыкальное", "поставь что нибудь для души")),
    # As the recognizer writes them.
    ("включи lo fi", ("any", "lo fi")),
    ("включи deep house", ("any", "deep house")),
    ("включи indie rock", ("any", "indie rock")),
    ("включи джазик", ("any", "джазик")),
    ("включи детям музыку", ("any", "детям")),
    ("сделай музыку повеселее", ("any", "повеселее")),
    ("включи музыку для работы", ("any", "для работы")),
    ("включи другую музыку", ("next", "")),
    ("включи что нибудь другое", ("next", "")),
    ("смени песню", ("next", "")),
    ("поставь музыку с сервера", ("music", "")),
    ("включи мою музыку", ("music", "")),
    ("включи музыку в спальне", ("music", "музыку в спальне")),
    ("включи песню группа крови", ("music", "песню группа крови")),
    ("включи группу кино", ("music", "группу кино")),
    # Not for this, or not yet.
    *((said, ("", "")) for said in (
        "включи свет", "включи мою волну", "что такое радио", "кто изобрел радио",
        # More than a kind of music: a band, a film, a lamp, or a wish that no station fulfils.
        "включи металлику", "включи спокойной ночи малыши", "включи новогоднюю гирлянду",
        "включи детскую", "включи музыкальную шкатулку", "включи новости", "включи новую",
        "мне не нужна музыка", "мне нужно что нибудь легкое", "хочу что нибудь спокойное",
        "сделай музыку тише", "сделай музыку тихой", "сделай что нибудь", "что нибудь играет",
        "играй", "поиграй со мной", "продолжи музыку", "надо выключить музыку",
        "включи классный фильм", "включи плейлист дня", "давай поиграем", "хочу джинсы",
        "включи романтический", "включи вечеринку", "переключись на русский", "хорошая музыка",
        "давай что нибудь", "включи когда нибудь", "включи пожалуйста", "включи для детей",
        "хочу расслабиться", "хочу веселья", "включи девяностые", "давай тихо",
        "сделай радио громче", "повтори", "хочу спать", "кто играет главную роль",
        "какая станция метро ближайшая", "что поет группа кино", "включи звук", "громче",
        "что сейчас включено")),  # That may be the heater.
])
def test_what_is_meant_for_the_player(said: str, wish: tuple[str, str]) -> None:
    assert music.asked(said) == wish


@pytest.mark.parametrize("said, name", [
    ("маяк", "Радио Маяк"), ("мияк", "Радио Маяк"), ("европу плюс", "радио Европа плюс"),
    ("релакс фм", "Relax FM Chillout"), ("ди эф эм", "радио DFM"), ("дфм", "радио DFM"),
    ("d fm", "радио DFM"), ("dfm ф м", "радио DFM"), ("energy", "радио NRJ Russia"),
    ("ди фм", "радио DFM"), ("relax фм", "Relax FM Chillout"),
    ("модерн токинг", "Modern Talking Radio"),
    ("студия двадцать один", "радио Studio 21"), ("белград двести два", "Radio Beograd 202"),
    ("семь", "Радио 7 на семи холмах"), ("дискотека девяностых", "радио Дискотека 90-Х"),
    ("джаз", "Радио JAZZ"), ("русское", "Русское Радио"),
    *((said, None) for said in ("дискотека восьмидесятых", "свобода", "лайк фм", "белград",
                                "на кухне", "")),
])
def test_a_station_is_found_by_the_sound_of_its_name(said: str, name: str | None) -> None:
    found = radio.find(KNOWN, said)
    assert (None if found is None else KNOWN[found].said) == name


def test_the_list_is_one_name_with_its_addresses_and_only_for_the_web() -> None:
    names = [station.name for station in KNOWN]
    assert len(names) == len(set(names)) == len(ROWS) - 2
    assert KNOWN[2].sources == (ROWS[2]["url"], "http://radio.test/another")
    assert [KNOWN[at].said for at in radio.genre(KNOWN, "джазовое")] == [
        "Радио JAZZ", "радио Smooth Jazz Lounge"]
    assert [station.said for station in radio.stations([
        row("РАДИО ВАНЯ"), row("ХИТ FM 🎵 HQ"), row("Эхо online"), row("DFM 128k")])] == [
        "Радио ВАНЯ", "ХИТ FM", "радио Эхо", "радио DFM"]


@pytest.mark.parametrize("wish, plays", [
    ("", "радио Европа плюс"), ("джаз", "Радио JAZZ"), ("классику", "Classic FM"),
    ("спокойный джаз", "радио Smooth Jazz Lounge"), ("русский рок", "радио Russian Rock"),
    ("девяностых", "радио Дискотека 90-Х"), ("поп", "радио Хит"), ("новую", "радио Хит"),
    ("k pop", "радио Europa Plus K-Pop"),
    ("детский джаз", None), ("блюз", None),  # That would be something else than was asked for.
])
def test_a_kind_of_music_is_on_the_radio_if_the_home_has_none(
    tmp_path: Path, wish: str, plays: str | None,
) -> None:
    stations = radio.Radio(tmp_path / "radio.json", ["RU"], print)
    stations.known = KNOWN
    choice = music.Library(stations, None).any(wish)
    assert (choice and choice[0]) == (plays and f"Включаю {plays}.")
    files = SimpleNamespace(stirred=threading.Event(), names=[], all=[
        songs.Song("/music/1.mp3", "Своя песня", "", "", "", 0)])
    own = music.Library(stations, files).any(wish)  # type: ignore[arg-type]
    assert own == choice if wish else own and own[1][0].said == "Своя песня"
    assert music.Library(None, None).any(wish) is None


def test_the_list_is_fetched_once_a_week_and_outlives_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def answer(request: Any, timeout: float) -> io.BytesIO:
        asked.append(request.full_url)
        if "de1" in request.full_url:
            raise http.client.IncompleteRead(b"synthetic")
        rows = [{"name": name, "url": "", "url_resolved": f"http://radio.test/{name}", "tags": "",
                 "clickcount": clicks} for name, clicks in (("Тихая", 1), ("Громкая", 7))]
        return io.BytesIO(json.dumps(rows).encode())

    monkeypatch.setattr(radio.urllib.request, "urlopen", answer)
    told: list[Any] = []
    closing = threading.Event()
    stations = radio.Radio(tmp_path / "radio.json", ["RS"], lambda *what, **more: told.append(what))
    threading.Thread(target=stations.run, args=(closing,), daemon=True).start()
    until(lambda: told)
    closing.set()
    assert len(asked) == 2 and "countrycode=RS" in asked[1]
    assert [station.name for station in stations.known] == ["Громкая", "Тихая"]
    library = music.Library(stations, None)
    choice = library.tuned("тихая")
    assert choice is not None and choice[0] == "Включаю радио Тихая." and choice[2] == 1
    stations.chosen("радио Тихая")
    again = music.Library(radio.Radio(stations.path, ["RS"], print), None)
    assert (again.tuned("") or [None])[0] == "Включаю радио Тихая."  # As the last time.
    assert again.tuned("громкая") and again.tuned("неизвестная") is None
    assert again.names() == "Например, радио Громкая, радио Тихая."
    assert again.stations and again.stations.since > time.time() - 60  # Nothing to fetch yet.


@pytest.mark.parametrize("title, told", [
    ("Кино - Группа крови (remastered)", "Кино - Группа крови"),
    ("Кино - Группа крови".encode("cp1251"), "Кино - Группа крови"),
    ("Новости", ""), ('{"a": "b - c"}', ""), ("", ""), (None, ""),
])
def test_a_station_tells_what_it_plays(title: str | bytes | None, told: str) -> None:
    class Station(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            assert self.headers["Icy-MetaData"] == "1"
            self.send_response(200)
            if title is not None:
                self.send_header("icy-metaint", "100")
            self.end_headers()
            text = title if isinstance(title, bytes) else (title or "").encode()
            text = b"StreamTitle='" + text + b"';StreamUrl='';"
            self.wfile.write(bytes(100) + bytes([len(text) // 16 + 1])
                             + text.ljust((len(text) // 16 + 1) * 16, b"\0") + bytes(500))

        def log_message(self, *_: Any) -> None: ...

    server = http.server.HTTPServer(("localhost", 0), Station)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        assert radio.now(f"http://localhost:{server.server_port}/") == told
    finally:
        server.server_close()


FILES = {
    "/m/Кино/Группа крови/02 - Закрой.mp3": {"title": "Закрой за мной дверь", "artist": "Кино",
                                             "album": "Группа крови", "track": "2/11"},
    "/m/Кино/Группа крови/01.mp3": {"title": "Группа крови", "artist": "Кино",
                                    "album": "Группа крови", "track": "1/11", "genre": "Рок"},
    "/m/Земфира - Хочешь.flac": {},
    "/m/Boney M/Daddy Cool.m4a": {"title": "Daddy Cool", "artist": "Boney M."},
    "/m/звонок.mp3": {"seconds": 3},
}


@pytest.fixture
def files(tmp_path: Path) -> songs.Songs:
    path = tmp_path / "songs.json"
    path.write_text(json.dumps({name: [0, 0, {"seconds": 200, **tags}]
                                for name, tags in FILES.items()}))
    return songs.Songs(path, [], print)


@pytest.mark.parametrize("wish, says, first, many", [
    ("", "Включаю вашу музыку.", None, 4),
    ("группу кино", "Включаю Кино.", None, 2),
    ("кино", "Включаю Кино.", None, 2),
    ("группа крови", "Включаю: Кино, Группа крови.", "/m/Кино/Группа крови/01.mp3", 2),
    ("альбом группа крови", "Включаю альбом Группа крови.", "/m/Кино/Группа крови/01.mp3", 2),
    ("песни земфиры", "Включаю Земфира.", "/m/Земфира - Хочешь.flac", 1),
    ("песню хочешь", "Включаю: Земфира, Хочешь.", "/m/Земфира - Хочешь.flac", 1),
    ("дэдди кул", "Включаю: Boney M., Daddy Cool.", "/m/Boney M/Daddy Cool.m4a", 1),
    ("бони эм", "Включаю: Boney M..", "/m/Boney M/Daddy Cool.m4a", 1),
    ("музыку рок", "Включаю рок.", "/m/Кино/Группа крови/01.mp3", 1),
    ("альбом земфира", None, None, 0), ("свет", None, None, 0), ("звонок", None, None, 0),
])
def test_a_file_is_found_by_its_tags_or_its_name(
    files: songs.Songs, wish: str, says: str | None, first: str | None, many: int,
) -> None:
    choice = music.Library(None, files).found(wish)
    assert (choice and choice[0]) == says
    if choice:
        assert len(choice[1]) == many and all(item.whole for item in choice[1])
        assert first in {None, choice[1][0].sources[0]}
    assert files.stirred.is_set()  # There may be new ones.


@pytest.mark.parametrize("said, says", [
    ("включи группу крови", "Включаю: Кино, Группа крови."), ("включи кино", "Включаю Кино."),
    ("включи пожалуйста дэдди кул", "Включаю: Boney M., Daddy Cool."),
    *((said, None) for said in ("включи дверь", "включи кул", "включи радио кино",
                                "включи кино фм", "кино", "включи свет")),
])
def test_what_nobody_knew_may_be_music(
    station: Station, said: str, says: str | None,
) -> None:
    work = station.music.bare(said)
    assert (work and work()) == says


def test_people_are_called_by_a_part_of_their_name_but_songs_only_if_it_is_clear() -> None:
    known = songs.names([songs.Song("/m/1", "Скалолазка", "Владимир Высоцкий", "", "", 0),
                         songs.Song("/m/2", "Песня о друге", "Владимир Высоцкий", "", "", 0)])
    for sure in (True, False):
        assert songs.find(known, "высоцкого", sure=sure)[0] == "Владимир Высоцкий"
    assert songs.find(known, "о друге")[0] and songs.find(known, "о друге", sure=False)[1] == []


def test_the_homes_own_music_is_known_by_its_kind_and_nobody_is_heard_all_the_time(
    files: songs.Songs,
) -> None:
    files.all = [songs.Song(f"/m/{genre}/{artist}/{number}", f"{number}", artist, "", genre, 0)
                 for genre, artist, many in (
                     ("Классическая музыка", "Фредерик Шопен", 90),
                     ("Классическая музыка", "Александр Бородин", 2), ("Джаз", "A", 3),
                     ("Эмбиент", "B", 3), ("Хип-хоп", "C", 3), ("Фортепиано", "D", 3))
                 for number in range(many)]
    files.names = songs.names(files.all)
    library = music.Library(None, files)

    def kinds(wish: str) -> tuple[str, set[str]] | None:
        choice = library.any(wish)
        return choice and (choice[0], {item.sources[0].split("/")[2] for item in choice[1]})

    assert kinds("классику") == ("Включаю классическую музыку.", {"Классическая музыка"})
    assert kinds("джазовую") == ("Включаю джаз.", {"Джаз"})
    assert kinds("рэп") == kinds("хип хоп") == ("Включаю хип-хоп.", {"Хип-хоп"})
    assert kinds("спокойную") == ("Включаю эмбиент.", {"Эмбиент"})
    assert kinds("фортепианную") == ("Включаю фортепиано.", {"Фортепиано"})
    assert kinds("спокойный джаз") is kinds("регги") is None
    everything = library.any("")
    assert everything and len(everything[1]) == 104
    first = [item.sources[0].split("/")[2:4] for item in everything[1][:15]]
    assert all(sorted(kind for kind, _ in first[at:at + 5]) == [
        "Джаз", "Классическая музыка", "Фортепиано", "Хип-хоп", "Эмбиент"] for at in (0, 5, 10))
    assert {who for _, who in first[:10]} >= {"Фредерик Шопен", "Александр Бородин"}
    chopin = library.found("шопена")
    assert chopin and chopin[0] == "Включаю: Фредерик Шопен." and len(chopin[1]) == 90


def heard(number: int, title: str = "", **other: Any) -> dict[str, Any]:
    """A song as Audius tells of it."""
    who = {"name": "Label \U0001f525", "is_verified": True, "follower_count": 0,
           **other.pop("user", {})}
    return {"id": f"s{number}", "title": title or f"Song {number}", "duration": 200, "user": who,
            "is_streamable": True, "is_stream_gated": False, "favorite_count": 0, **other}


def test_songs_of_each_kind_are_asked_for_once_a_week_and_nobody_learns_what_was_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    rows = [heard(1, "C\u0327ag\u0306r\u0131 - Blue (feat. Leo) [Remix]"), heard(2, duration=3600),
            heard(3, is_stream_gated=True), heard(4, user={"is_verified": False}),
            heard(5, user={"is_verified": False, "follower_count": 900}, favorite_count=50),
            heard(6, duration=None)]

    def answer(request: Any, timeout: float) -> io.BytesIO:
        asked.append(request.full_url)
        if "genre=Metal" in request.full_url:
            raise http.client.IncompleteRead(b"synthetic")
        return io.BytesIO(json.dumps({"data": rows}).encode())

    monkeypatch.setattr(audius.urllib.request, "urlopen", answer)
    told: list[dict[str, Any]] = []
    closing = threading.Event()
    streams = audius.Audius(tmp_path / "audius.json", lambda _, **more: told.append(more))
    threading.Thread(target=streams.run, args=(closing,), daemon=True).start()
    until(lambda: told)
    closing.set()
    assert told == [{"songs": 2 * (len(audius.KINDS) - 1), "lost": 1}]
    assert len(asked) == audius.PAGES * (len(audius.KINDS) - 1) + 1
    assert -3700 < streams.since + radio.WEEK_S - time.time() - 7200 < 0  # Once more in an hour.
    again = audius.Audius(streams.path, print)
    assert again.all == streams.all and [each.said for each in again.all[:2]] == [
        "Çağrı, Blue", "Label, Song 5"]
    library = music.Library(None, None, None, again)
    choice = library.any("что нибудь спокойное")
    assert choice and choice[0] == "Включаю спокойную музыку." and len(choice[1]) == 2
    assert all(item.sources[0].startswith("https://") and item.whole and item.step == 1
               for item in choice[1])


@pytest.mark.parametrize("kind", audius.KINDS)
def test_a_kind_is_known_by_what_she_calls_it(kind: str, tmp_path: Path) -> None:
    streams = audius.Audius(tmp_path / "audius.json", print)
    streams.all = [songs.Song(f"https://a.test/{each}", "", "", "", each, 0)
                   for each in audius.KINDS]
    assert kind in {song.genre for song in streams.choice(kind.replace("-", " "))[1]}


def test_streamed_songs_come_before_files_and_these_before_the_radio(
    files: songs.Songs, tmp_path: Path,
) -> None:
    streams = audius.Audius(tmp_path / "audius.json", print)
    streams.all = [songs.Song(f"https://a.test/{kind}/{number}", "A", "B", "", kind, 0)
                   for kind in ("джаз", "рок", "метал") for number in range(3)]
    stations = SimpleNamespace(known=KNOWN, last="", chosen=print)
    library = music.Library(stations, files, None, streams)  # type: ignore[arg-type]

    def first(said: str) -> str:
        what, kind = music.asked(said)
        choice = library.any(kind) if what == "any" else library.found(kind)
        assert choice
        return choice[0]

    assert first("включи джаз") == "Включаю джаз." and first("включи музыку") == "Включаю музыку."
    everything = library.any("")
    assert everything and len(everything[1]) == 6  # No metal, unless somebody wants that.
    assert first("включи мою музыку") == "Включаю вашу музыку."
    assert first("включи классику") == "Включаю Classic FM."
    assert everything[1][0].kind == "" and library.instead(everything[1][0])
    assert first("включи джаз") == "Включаю Радио JAZZ." and first("включи музыку") == (
        "Включаю вашу музыку.")  # Audius has not answered, so it is left alone for a while.
    streams.back = 0.0
    assert first("включи джаз") == "Включаю джаз."
    assert library.instead(music.Item("Радио", ("http://radio.test/",))) is None


def streamed(station: Station, kind: str, path: Path) -> list[str]:
    """It plays such songs, and these are their addresses."""
    streams = station.music.library.streams = audius.Audius(path / "audius.json", print)
    streams.all = [songs.Song(f"https://a.test/{number}", f"{number}", "B", "", kind, 0)
                   for number in range(20)]
    assert station.says(f"включи {kind}") == f"Включаю {kind}."
    return [item.sources[0] for item in station.music.items]


def test_the_next_song_is_opened_before_it_is_its_turn(station: Station, tmp_path: Path) -> None:
    known = streamed(station, "рок", tmp_path)

    def plays(turn: int) -> None:
        """This one, and the one after it is there already."""
        until(lambda: len(station.sources) == turn + 1)
        assert station.sources[turn].arguments == (known[turn], "0.0", "whole")
        assert station.music.items[station.music.at].sources == (known[turn - 1],)

    station.sounds(1)
    plays(1)
    station.sources[1].sound.put(b"\1" * 100)
    station.music.obey("next")
    plays(2)
    assert station.sources[0].killed and not station.sources[1].killed
    station.sources[2].sound.put(b"\1" * 100)
    station.sources[1].ends()  # And so it goes on.
    plays(3)
    assert [fields for event, fields in station.logged if event == "plays"] == 2 * [
        {"after_ms": pytest.approx(500, abs=500)}]  # The first one, and what was asked for.
    station.music.obey("pause")
    assert station.sources[3].killed
    station.music.obey("resume")
    until(lambda: len(station.sources) == 5)
    assert station.sources[4].arguments[0] == known[2]
    station.sources[4].sound.put(b"\1" * 100)
    until(lambda: len(station.sources) == 6)
    station.says("включи радио")
    until(lambda: len(station.sources) == 7)
    assert station.sources[5].killed and not station.sources[6].killed


def test_a_streamed_song_that_does_not_open_is_passed_over(
    station: Station, tmp_path: Path,
) -> None:
    known = streamed(station, "рок", tmp_path)
    until(lambda: station.sources)
    station.sources[0].sound.put(b"broken")
    until(lambda: len(station.sources) == 2)
    assert station.sources[1].arguments[:2] == (known[1], "0.0")
    station.sources[1].sound.put(b"\1" * 100)
    until(lambda: len(station.sources) == 3)
    station.sources[1].sound.put(b"broken")  # It breaks off: once more from there.
    until(lambda: len(station.sources) == 4)
    assert station.sources[3].arguments[0] == known[1]
    station.sources[3].sound.put(b"\1" * 100)
    until(lambda: len(station.sources) == 5)
    station.sources[4].sound.put(b"broken")  # The one after it is not there, either.
    station.sources[3].ends()
    until(lambda: len(station.sources) == 6)
    assert station.sources[5].arguments[:2] == (known[3], "0.0")
    assert not station.failed and station.music.playing


def test_music_goes_on_from_elsewhere_if_the_catalogue_does_not_answer(
    station: Station, tmp_path: Path,
) -> None:
    streamed(station, "джаз", tmp_path)
    tried = 0
    while len(station.sources) == tried or "a.test" in station.sources[tried].arguments[0]:
        if len(station.sources) > tried:
            station.sources[tried].sound.put(b"broken")
            tried += 1
        time.sleep(0.001)
    assert tried == music.PASSED + len(music.WAITS)
    assert station.sounds(tried + 1).arguments[0] == KNOWN[7].sources[0]
    assert not station.failed and station.music.now() == "Играет Радио JAZZ."


def test_without_the_internet_only_the_first_song_is_tried(
    station: Station, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music.internet, "there", lambda: False)
    streamed(station, "джаз", tmp_path)
    until(lambda: station.sources)
    station.sources[0].sound.put(b"broken")
    until(lambda: len(station.sources) == 2)
    station.sources[1].sound.put(b"broken")
    until(lambda: station.failed)
    assert [source.arguments[0] for source in station.sources][1:] == [KNOWN[7].sources[0]]


def test_songs_that_come_no_more_are_followed_by_others_of_that_kind(
    station: Station, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    streamed(station, "джаз", tmp_path)
    until(lambda: station.sources)
    station.sources[0].sound.put(b"\1" * 100)
    until(lambda: len(station.sources) == 2)
    monkeypatch.setattr(music.internet, "there", lambda: False)
    station.sources[1].sound.put(b"broken")
    station.sources[0].ends()
    assert station.sounds(3).arguments[0] == KNOWN[7].sources[0]
    assert not station.failed


def test_new_files_are_read_once_and_one_that_ends_the_reader_costs_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "Музыка"
    (folder / ".trash").mkdir(parents=True)
    for name in ("a.mp3", "bad.mp3", "c.FLAC", "text.txt", ".hidden.mp3", ".trash/d.mp3"):
        (folder / name).write_bytes(b"x")
    reader = ("import json, sys\nprint('ready', flush=True)\nfor line in sys.stdin:\n"
              " name = json.loads(line)\n if 'bad' in name: sys.exit(1)\n"
              " print(json.dumps({'seconds': 99, 'title': name[-5:]}), flush=True)")
    readers = []

    def started(*arguments: str, stdin: int) -> subprocess.Popen[bytes]:
        readers.append(arguments)
        return subprocess.Popen([sys.executable, "-c", reader], stdin=stdin,
                                stdout=subprocess.PIPE)

    monkeypatch.setattr(decoder, "started", started)
    known = songs.Songs(tmp_path / "songs.json", [folder], lambda *_, **__: None)
    known._look(threading.Event())
    assert sorted(each.title for each in known.all) == [".FLAC", "a.mp3"]
    runs = len(readers)
    songs.Songs(known.path, [folder], print)._look(threading.Event())
    assert len(readers) == runs, "they were read again"
    (folder / "a.mp3").unlink()
    known._look(threading.Event())
    assert [each.title for each in known.all] == [".FLAC"]


def tone(path: Path, seconds: float, level: float) -> Path:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(44100)
        period = array("h", (int(32767 * level * (1 if at < 50 else -1))
                             for at in range(100) for _ in range(2)))
        file.writeframes(period.tobytes() * int(seconds * 441))
    return path


def test_whatever_sounds_comes_out_equally_loud_from_any_place(tmp_path: Path) -> None:
    pytest.importorskip("av")
    ends = []
    for level in (0.05, 0.9):
        path = tone(tmp_path / f"{level}.wav", 8, level)
        with decoder.started(str(path), "0") as process:
            assert process.stdout is not None
            sound = array("h", process.stdout.read())
        assert abs(len(sound) / decoder.RATE - 8) < 0.1
        ends.append(max(sound[-decoder.RATE // 2:]))
    assert 0.8 < ends[0] / ends[1] < 1.25, ends
    later = b"".join(decoder.sound(str(tmp_path / "0.9.wav"), 6))
    assert abs(len(later) / 2 / decoder.RATE - 2) < 0.2
    (tmp_path / "no.mp3").write_bytes(b"nothing of music")
    assert decoder.tags(str(tmp_path / "no.mp3")) == decoder.tags("/there/is/none") == {}
    assert decoder.tags(str(path)) == {"seconds": 8}


def test_old_tags_are_written_in_cp1251() -> None:
    raw = "Любэ".encode("cp1251")
    for text in ("Любэ", raw.decode("latin-1"), raw.decode("utf-8", "surrogateescape")):
        assert decoder.plain(text) == "Любэ"
    assert decoder.plain(" Café  del Mar") == "Café del Mar"


def until(what: Callable[[], object]) -> None:
    deadline = time.monotonic() + 20  # GitHub's machines take longer than five at times.
    while not what():
        assert time.monotonic() < deadline, "it never came"
        time.sleep(0.005)


class Source:
    """A decoder: it gives what a test puts into it, until that or somebody ends it."""

    def __init__(self, *arguments: str) -> None:
        self.arguments, self.stdout = arguments, self
        self.sound: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self.killed = False

    def read(self, size: int) -> bytes:
        return self.sound.get(timeout=10)

    def ends(self) -> Source:
        self.sound.put(b"")
        return self

    def kill(self) -> None:
        self.killed = True
        self.sound.put(b"")

    def close(self) -> None: ...

    def wait(self) -> None: ...


class Player:
    """The second player on a station."""

    def __init__(self) -> None:
        self.softer = self.kept = 0
        self.dark, self.mode = False, (0, b"")
        self.journal: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self.turn = threading.Lock()
        self.told: Callable[[str], None] = lambda note: None
        self.closed = False

    def soften(self, decibels: int, dark: bool) -> None:
        self.softer, self.dark = decibels, dark

    def keep(self) -> None:
        self.kept += 1

    def cut(self, hush: threading.Event) -> None: ...

    def close(self) -> None:
        self.closed = True

    def play(self, rate: int, pieces: Iterable[bytes], hush: threading.Event,
             told: Callable[[str], None]) -> dict[str, Any]:
        with self.turn:
            self.told, sounds = told, False
            for piece in pieces:
                if piece == b"broken":
                    return {"outcome": "unknown", "error": "lost"}
                if not sounds:
                    told("playing")
                sounds = True
            return {"outcome": "applied", "playback_completed": not hush.is_set()}


class Station:
    """One of them with its music, a library and all that it tells and is told."""

    def __init__(self, files: songs.Songs | None, monkeypatch: pytest.MonkeyPatch,
                 sources: list[Source] | None = None) -> None:
        self.sources: list[Source] = [] if sources is None else sources
        self.ended: list[bool] = []  # How often stock Alice was told to end; whether by a press.
        self.failed: list[str] = []
        self.signs: list[str] = []  # What the station has shown of all this.
        self.logged: list[tuple[str, dict[str, Any]]] = []
        self.heard: list[str] = []  # Words without a name.
        self.closing = threading.Event()
        stations = SimpleNamespace(known=KNOWN, last="", chosen=lambda said: setattr(
            stations, "last", said))
        self.player = Player()
        self.music = music.Music(
            self.player, music.Library(stations, files),  # type: ignore[arg-type]
            self.ended.append, lambda item: self.failed.append(item.said), self.signs.append,
            lambda event, **fields: self.logged.append((event, fields)), self.closing,
            self.heard.append)
        monkeypatch.setattr(decoder, "started", self.started)
        monkeypatch.setattr(music.internet, "there", lambda: True)
        self.thread = threading.Thread(target=self.music.run)
        self.thread.start()

    def started(self, *arguments: str) -> Source:
        self.sources.append(Source(*arguments))
        return self.sources[-1]

    def says(self, words: str) -> str | None:
        work = self.music.wish(words)
        return work() if work else None

    def sounds(self, times: int) -> Source:
        """So many sources were opened by now, and the last one is heard."""
        until(lambda: len(self.sources) >= times)
        assert len(self.sources) == times
        self.sources[-1].sound.put(b"\1" * 100)
        until(lambda: self.music.began is not None)
        return self.sources[-1]

    def notes(self, line: str) -> None:
        """What the station's program writes into its log, in whatever pieces."""
        text = f"[2026-12-27 10:00:00] {line}\n".encode()
        self.player.journal.put(text[:30])
        self.player.journal.put(text[30:])


@pytest.fixture
def station(files: songs.Songs, monkeypatch: pytest.MonkeyPatch) -> Iterator[Station]:
    monkeypatch.setattr(music, "WAITS", (0, 0, 0))
    station = Station(files, monkeypatch)
    yield station
    station.closing.set()
    station.thread.join(5)
    assert station.player.closed and not station.music.playing


def test_radio_plays_until_somebody_pauses_it_and_goes_on_live(station: Station) -> None:
    assert station.says("включи радио джаз до утра") is None  # Two requests: later.parts.
    assert station.says("включи радио маяк на полчаса") == (
        "Включаю Радио Маяк на тридцать минут.")
    assert station.music.until and 1790 < station.music.until - time.monotonic() < 1801
    first = station.sounds(1)
    assert first.arguments == (KNOWN[2].sources[0], "0.0") and station.ended == [False]
    assert station.music.means("pause") and station.music.means("next")
    assert station.music.obey("pause") == "" and station.music.until is None
    until(lambda: first.killed and not station.player.turn.locked())
    assert not station.music.means("stop")  # This one is meant for Alice.
    until(lambda: station.player.kept)  # The button may be pressed, whenever that is.
    station.music.obey("resume")
    station.sounds(2)
    assert station.says("следующая станция") == "Радио DFM."
    assert station.sounds(3).arguments[0] == KNOWN[3].sources[0]
    assert station.music.obey("previous") == "Радио Маяк."
    assert station.sounds(4).arguments[0] == KNOWN[2].sources[0]
    assert station.says("включи радио") == "Включаю Радио Маяк."  # The last one.
    station.sounds(5)
    assert station.says("выключи радио") == ""
    until(lambda: not station.player.turn.locked())
    assert not station.failed and station.says("включи радио неизвестное") is None
    assert station.signs == ["pause", "resume", "next", "previous", "pause"]


@pytest.mark.parametrize("said", ["другую станцию", "переключи станцию", "следующее радио"])
def test_another_station_is_any_while_nothing_plays(station: Station, said: str) -> None:
    assert (station.says(said) or "").startswith("Включаю ")
    assert station.says("следующая станция") is not None and station.signs == ["next"]


@pytest.mark.parametrize(("plays", "ends"), [
    ("включи радио маяк", "выключи маяк"), ("включи радио маяк", "выключи радио маяк"),
    ("включи джаз", "выключи джаз"), ("включи группу кино", "останови кино"),
    ("включи песню хочешь", "выключи эту земфиру"), ("включи музыку рок", "выруби рок")])
def test_what_plays_is_ended_by_its_name(station: Station, plays: str, ends: str) -> None:
    assert station.says(ends) is None  # That is somebody else's.
    assert station.says(plays)
    station.sounds(1)
    for other in ("выключи свет", "выключи все", "выключи", "выключи тв", "выключи джазовую лампу"):
        assert station.says(other) is None
    for when in ("через час", "в одиннадцать вечера", "в девять утра"):
        assert station.music.plainly(f"{ends} {when}") == f"выключи музыку {when}"
    assert station.music.playing and station.says(ends) == ""
    until(lambda: not station.player.turn.locked() and not station.music.playing)
    assert station.says(ends) is None  # It may be stock Alice's that plays now.


def test_the_player_waits_there_for_a_mode_of_the_ring_too(
    station: Station, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music, "TICK_S", 0.01)
    monkeypatch.setattr(music, "KEEP_S", 0)
    station.notes("nothing of ours")
    time.sleep(0.1)
    assert not station.player.kept
    station.player.mode = 1000 << 16 | 18, bytes(18)  # It lights the ring for hours.
    until(lambda: station.player.kept > 1)


def test_a_stream_that_breaks_off_begins_anew_at_another_address(station: Station) -> None:
    station.says("включи радио маяк")
    station.sounds(1).sound.put(b"broken")
    assert station.sounds(2).arguments[0] == "http://radio.test/another"
    station.sources[-1].sound.put(b"")  # It ends, as a stream never should.
    assert station.sounds(3).arguments[0] == KNOWN[2].sources[0]
    station.sources[-1].sound.put(b"broken")
    until(lambda: not station.music.playing)
    assert not station.failed and not station.music.items  # Music may play for hours: silently.


def test_nobody_waits_in_silence_for_one_more_attempt(
    station: Station, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music, "WAITS", (0, 0, music.NEVER_S + 1, 0))
    station.says("включи радио маяк")
    for at in range(2):
        until(lambda at=at: len(station.sources) > at)  # type: ignore[misc]
        station.sources[at].sound.put(b"")
    until(lambda: station.failed)
    assert len(station.sources) == 2 and not station.music.items


def test_a_station_that_never_answers_is_given_up_aloud(station: Station) -> None:
    station.says("включи радио маяк")
    for at in range(3):
        until(lambda at=at: len(station.sources) > at)  # type: ignore[misc]
        station.sources[at].sound.put(b"")
    until(lambda: station.failed)
    assert station.failed == ["Радио Маяк"] and not station.music.items
    assert station.logged[-1][1]["why"] == "source"


def test_a_station_that_nobody_has_named_is_passed_over_if_it_keeps_silent(
    station: Station,
) -> None:
    def silent(number: int, said: str) -> None:
        until(lambda: len(station.sources) == number)
        assert station.music.item.said == said
        station.sources[-1].ends()

    station.says("включи радио маяк")
    station.sounds(1)
    assert station.says("следующая станция") == "Радио DFM."
    silent(2, "радио DFM")
    station.sounds(3)
    assert station.music.item.said == KNOWN[4].said == station.music.library.stations.last  # type: ignore[union-attr]
    station.music.obey("previous")
    silent(4, "радио DFM")
    station.sounds(5)
    assert station.music.item.said == "Радио Маяк"
    assert station.says("включи джаз") == "Включаю Радио JAZZ."
    silent(6, "Радио JAZZ")
    station.sounds(7)
    assert station.music.item.said == "радио Smooth Jazz Lounge" and not station.failed
    station.says("включи джаз")
    for number in range(8, 8 + music.PASSED + len(music.WAITS)):  # Nothing is there any more.
        until(lambda number=number: len(station.sources) == number)  # type: ignore[misc]
        station.sources[-1].ends()
    until(lambda: station.failed)
    assert not station.music.items


def test_an_address_that_keeps_silent_is_left_for_the_next(
    station: Station, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music, "BEGINS_S", 0.05)
    station.says("включи радио маяк")
    until(lambda: len(station.sources) == 2)
    assert station.sources[0].killed
    station.sounds(2)
    time.sleep(0.1)
    assert station.music.playing and not station.sources[1].killed  # Later it may take its time.
    station.says("включи музыку")
    until(lambda: len(station.sources) == 3)
    time.sleep(0.1)
    assert not station.sources[2].killed  # A disk may, too.


def test_songs_follow_each_other_and_go_on_where_they_were(
    station: Station, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert station.says("включи альбом группа крови") == "Включаю альбом Группа крови."
    station.sounds(1)
    assert station.says("что это за песня") == "Играет Кино, Группа крови."
    station.music.since += 40  # So long has it been heard.
    station.music.pause()
    station.music.resume()
    assert 40 <= float(station.sounds(2).arguments[1]) < 42
    station.music.obey("previous")  # That begins it again, and this at once.
    assert station.sounds(3).arguments == ("/m/Кино/Группа крови/01.mp3", "0.0")
    station.sources[-1].sound.put(b"broken")
    assert station.sounds(4).arguments[0].endswith("01.mp3")
    station.sources[-1].sound.put(b"")
    assert station.sounds(5).arguments == ("/m/Кино/Группа крови/02 - Закрой.mp3", "0.0")
    station.music.obey("previous")
    assert station.sounds(6).arguments[0].endswith("01.mp3")
    assert station.says("повтори песню") == ""
    assert station.sounds(7).arguments[0].endswith("01.mp3")
    station.music.obey("next")
    station.sounds(8).sound.put(b"")
    until(lambda: not station.music.items)  # That was all.
    assert not station.failed and station.says("что играет") is None


@pytest.mark.parametrize("said, place", [
    ("перемотай на пять минут вперед", 400), ("перемотай назад на минуту", 40),
    ("вега промотай минут на пять", 400), ("назад на полторы минуты", 10),
    ("отмотай на час", 0), ("перемотай вперед", 130), ("перемотай еще немного назад", 70),
    ("на минуту вперед", 160)])
def test_what_is_a_file_can_be_wound(station: Station, said: str, place: float) -> None:
    station.says("включи альбом группа крови")
    station.sounds(1)
    station.music.pause()
    station.music.since = 100.0
    assert station.says("перемотай на джаз") is None and station.says(said) == ""
    assert float(station.sounds(2).arguments[1]) == pytest.approx(place, abs=0.1)


def test_a_broadcast_cannot_be_wound(station: Station) -> None:
    assert station.says("перемотай на минуту вперед") is None  # It may be meant for Alice.
    station.says("включи радио джаз")
    station.sounds(1)
    assert station.says("перемотай на минуту вперед") == "Это нельзя перемотать."
    assert len(station.sources) == 1


def test_a_song_waits_for_the_doorbell_and_a_broadcast_is_silent(station: Station) -> None:
    station.says("включи радио маяк")
    station.sounds(1)
    station.music.halt(True)
    assert station.music.playing and station.player.softer == music.SILENT
    station.music.halt(False)
    assert station.player.softer == 0
    station.says("включи песню группа крови")
    station.sounds(2)
    station.music.until = later = time.monotonic() + 60  # «Выключи музыку через минуту».
    station.music.since = 30.0
    station.music.halt(True)
    assert not station.music.playing and station.music.until == later
    station.music.halt(False)
    assert "30" in " ".join(station.sounds(3).arguments)  # From there on.
    station.music.halt(True)
    station.music.pause()  # Now it was told to.
    station.music.halt(False)
    assert not station.music.playing and station.music.items


def test_alice_makes_it_softer_ends_it_or_takes_its_place(station: Station) -> None:
    station.says("включи радио маяк")
    station.sounds(1)
    station.notes("onAliceStateChanged: LISTENING")
    until(lambda: station.player.softer == music.SOFTER)
    assert station.player.dark
    station.music.soften(True)
    station.notes("onAliceStateChanged: IDLE")
    time.sleep(0.05)
    assert station.player.softer == music.SOFTER  # «Вега» speaks, too.
    station.music.soften(True, by=0)  # On a Mini 1 all but her voice is softer already.
    assert (station.player.softer, station.player.dark) == (0, True)
    station.music.soften(False)
    assert (station.player.softer, station.player.dark) == (0, False)
    stops = "Parsed frames=[personal_assistant.scenarios.player.pause]"
    station.notes(stops)  # This program has typed that itself.
    time.sleep(0.05)
    assert station.music.playing
    station.notes("onPhraseSpotted: x")
    station.notes(stops)
    until(lambda: not station.music.playing)
    assert station.music.items
    station.music.resume()
    station.sounds(2)
    station.notes("Music session changed to player_start: reason music")
    until(lambda: not station.music.items)
    assert not station.music.playing and station.ended == [False]
    assert station.signs == ["pause", "resume"]  # Hers begins without a sign.
    station.notes("Button click: activate")  # From now on it is hers again.
    time.sleep(0.05)
    assert station.ended == [False] and len(station.sources) == 2


def test_the_button_is_for_what_was_played_last(station: Station) -> None:
    station.says("включи радио маяк")
    station.sounds(1)
    station.notes("Button click: activate")
    until(lambda: len(station.ended) == 2)
    assert not station.music.playing and station.ended[1]
    station.notes("Button click: activate")
    station.sounds(2)
    station.notes("Music session changed to player_start: reason music")  # Hers was faster.
    until(lambda: len(station.ended) == 4)
    assert station.music.playing
    station.player.told("hushed")  # «Хватит» without a name, which Quasar has heard.
    assert not station.music.playing and station.music.items


def test_what_the_station_has_heard_without_a_name_is_passed_on(station: Station) -> None:
    called = station.music.called
    station.notes("Command phrase spotted: громче")  # Nothing plays here: that is all hers.
    station.notes("onPhraseSpotted: x")
    until(lambda: station.music.called != called)  # Both have been read by now.
    station.says("включи радио маяк")
    station.sounds(1)
    station.notes("[info] [x.cpp:300] Command phrase spotted: дальше")
    until(lambda: station.heard)
    assert station.heard == ["дальше"] and station.music.playing


def test_it_ends_by_itself_when_it_was_told_to(station: Station) -> None:
    now = datetime(2026, 12, 27, 22, 30)
    station.says("включи радио маяк")
    station.sounds(1)
    assert station.music.sleeps("выключи радио через час", now) == "Хорошо, выключу через час."
    assert station.music.until and 3590 < station.music.until - time.monotonic() < 3601
    assert station.music.sleeps("выключись в одиннадцать вечера", now) == (
        "Хорошо, выключу сегодня в одиннадцать вечера.")
    assert 1790 < station.music.until - time.monotonic() < 1801
    assert station.music.sleeps("отмени таймер сна", now) == "Таймер сна отменён."
    assert station.music.until is None
    assert station.music.sleeps("выключись после дождя", now).startswith("Не поняла")
    station.music.until = time.monotonic()
    until(lambda: not station.music.playing)
    assert station.music.items  # «Продолжи» in the morning.


def test_it_gets_softer_in_the_last_minute_and_is_as_loud_as_before_after_that(
    station: Station, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music, "TICK_S", 0.01)
    now = datetime(2026, 12, 27, 22, 0)
    station.says("включи радио маяк")
    station.sounds(1)
    assert station.music.sleeps("выключи радио через двадцать минут", now) == (
        "Хорошо, выключу через двадцать минут.")
    time.sleep(0.05)
    assert station.player.softer == 0
    assert station.music.until is not None
    station.music.until = time.monotonic() + 30
    until(lambda: station.player.softer == music.FADED / 2)
    assert not station.player.dark  # Nobody speaks: its light goes on.
    station.music.soften(True, by=30)
    assert (station.player.softer, station.player.dark) == (30, True)
    station.music.soften(False)
    assert station.player.softer < 30
    assert station.music.sleeps("не выключай радио", now) == "Хорошо, не выключу."
    until(lambda: station.player.softer == 0)
    station.music.sleeps("выключись через две секунды", now)  # All of so short a time.
    time.sleep(0.05)
    assert 0 < station.player.softer < 10
    station.music.until = time.monotonic()
    until(lambda: not station.music.playing and station.player.softer == 0)
    assert station.music.items  # «Продолжи» is as loud as ever.


@pytest.mark.parametrize("said, answer", [
    ("поставь таймер сна на тридцать минут", "через тридцать минут"),
    ("поставь таймер сна на полчаса", "через тридцать минут"),
    ("таймер сна на двадцать", "через двадцать минут"),
    ("поставь таймер для сна на час", "через час"),
    ("через двадцать минут выключи радио", "через двадцать минут"),
    ("выключи музыку минут через двадцать", "через двадцать минут"),
    ("выключи через час", "через час"), ("отключись через полчаса", "через тридцать минут"),
    ("засни через десять минут", "через десять минут"),
    ("останови музыку через сорок минут", "через сорок минут"),
    ("выключи шум моря через час", "через час"),
    ("играй еще полчаса", "через тридцать минут"),
    ("пусть играет еще двадцать минут", "через двадцать минут"),
    ("пусть музыка играет еще час", "через час"),
    ("поиграй еще десять минут", "через десять минут"),
    ("играй до полуночи", "сегодня в двенадцать ночи"),
    ("пусть радио играет до одиннадцати", "сегодня в одиннадцать вечера"),
    ("выключи радио в одиннадцать вечера", "сегодня в одиннадцать вечера"),
    ("выключись в полночь", "сегодня в двенадцать ночи")])
def test_when_it_shall_end_is_said_in_many_ways(station: Station, said: str, answer: str) -> None:
    now = datetime(2026, 12, 27, 22, 0)
    station.says("включи радио маяк")
    assert music.sleepy(said, now)
    assert station.music.sleeps(said, now) == f"Хорошо, выключу {answer}."
    assert station.music.until is not None


@pytest.mark.parametrize("said", [
    "поставь таймер на полчаса", "таймер на пиццу на десять минут", "поставь таймер",
    "сколько осталось", "отмени таймер", "добавь десять минут к таймеру",
    "выключи свет через час", "выключи телевизор через двадцать минут",
    "выключи кондиционер в полночь", "выключи все через час",
    "включи радио через час", "включи джаз на полчаса", "включи музыку до полуночи",
    "разбуди меня через двадцать минут", "напомни через полчаса выключить радио",
    "выключи радио", "выключись", "играй", "продолжи", "не выключай свет", "играй джаз полчаса",
    "выключи радио и свет через час", "сколько будет до полуночи", "засеки двадцать минут",
    "поиграй со мной десять минут", "поставь будильник на семь", "какая погода через час",
    "расскажи сказку на полчаса"])
def test_what_has_nothing_to_do_with_its_end_is_left_alone(said: str) -> None:
    assert not music.sleepy(said, datetime(2026, 12, 27, 22, 0))


def test_a_sleep_timer_can_be_asked_about_and_made_longer(station: Station) -> None:
    now = datetime(2026, 12, 27, 22, 0)
    station.says("включи радио маяк")
    for said in ("поставь таймер сна", "включи таймер сна"):
        assert music.sleepy(said, now) and station.music.sleeps(said, now) == music.HOW_LONG
    assert station.music.until is None
    asks = ("сколько осталось до выключения", "сколько осталось на таймере сна",
            "когда ты выключишься")
    assert {station.music.sleeps(said, now) for said in asks} == {"Таймер сна не стоит."}
    station.music.sleeps("таймер сна полчаса", now)
    for said in asks:
        assert music.sleepy(said, now)
        assert station.music.sleeps(said, now) == "Выключу через тридцать минут."
    for said in ("продли таймер сна на десять минут", "добавь к таймеру сна десять минут"):
        assert music.sleepy(said, now)
        station.music.sleeps(said, now)
    assert station.music.sleeps(asks[0], now) == "Выключу через пятьдесят минут."
    for said in ("отмени таймер сна", "не выключай музыку", "не выключайся"):
        assert music.sleepy(said, now)
        station.music.sleeps(said, now)
        assert station.music.until is None


def told(sound: Iterable[bytes]) -> int:
    """So many samples a station gets of it."""
    return sum(map(len, sound)) // 2


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> Source:
    """What the next feed gets its sound from, as fast as a file."""
    source = Source()
    monkeypatch.setattr(decoder, "started", lambda *arguments: source)
    monkeypatch.setattr(music, "RESERVE_S", 0.1)
    return source


@pytest.mark.parametrize("late", [0.0, 0.07, -0.05])
def test_stations_that_play_the_same_do_so_at_the_same_moment(source: Source, late: float) -> None:
    for number in range(100):
        source.sound.put(bytes([number, 1]) * (music.PIECE // 2))
    feed, hush = music.Feed(music.Item("Радио Маяк", ("a",)), "a", 0), threading.Event()
    began = time.monotonic()
    first = iter(music.Share(feed, hush, lambda: began))
    for _ in range(15):  # It is heard, and sets the time for the others.
        next(first)
    assert feed.zero == began
    time.sleep(0.3)
    joined = time.monotonic()
    other = music.Share(feed, hush, lambda: joined + music.SOON_S + late)  # Not as was expected.
    rest = threading.Thread(target=lambda: source.sound.put(b""))
    rest.start()
    samples = told(other)
    # So much of the whole was over when the first of these samples was heard.
    assert (100 * music.SAMPLES - samples) / decoder.RATE == pytest.approx(
        joined + music.SOON_S + late - began, abs=0.02)
    assert not other.broke and feed.over
    assert told(first) == 85 * music.SAMPLES  # The one that came first goes on to the end.


def test_a_feed_ends_when_nothing_is_left_to_be_heard(source: Source) -> None:
    for _ in range(12):
        source.sound.put(bytes(music.PIECE))
    feed, hush = music.Feed(music.Item("Радио Маяк", ("a",)), "a", 0), threading.Event()
    began = time.monotonic()
    share = music.Share(feed, hush, lambda: began)
    assert told(share) == 12 * music.SAMPLES
    assert 1.1 < time.monotonic() - began < 1.6 and share.broke and feed.over and source.killed


def test_whoever_is_silenced_leaves_the_others_their_sound(source: Source) -> None:
    source.sound.put(bytes(music.PIECE))
    feed = music.Feed(music.Item("Радио Маяк", ("a",)), "a", 0)
    hush = threading.Event()
    one, other = (music.Share(feed, each, lambda: None) for each in (hush, threading.Event()))
    pieces = iter(one)
    next(pieces)
    hush.set()
    assert not list(pieces) and not feed.over
    one.close()
    one.close()
    assert not source.killed
    other.close()
    assert feed.over and source.killed


@pytest.fixture
def two(files: songs.Songs, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Station]]:
    """Two stations, and all that was opened for both."""
    monkeypatch.setattr(music, "WAITS", (0, 0, 0))
    monkeypatch.setattr(music, "RESERVE_S", 0.05)
    sources: list[Source] = []
    two = [Station(files, monkeypatch, sources) for _ in range(2)]
    yield two
    for station in two:
        station.closing.set()
        station.thread.join(5)


def everywhere(two: list[Station], said: str) -> str:
    work: Any = two[0].music.wish(said)
    return str(work(others=[two[1].music]))


def test_one_decoder_is_enough_for_all_stations(two: list[Station]) -> None:
    one, other = two
    assert everywhere(two, "включи радио маяк на полчаса") == (
        "Включаю Радио Маяк везде на тридцать минут.")
    one.sounds(1)
    until(lambda: other.music.began is not None)
    assert one.ended == [False] and other.ended == [True]  # Nobody has called that one.
    assert one.music.until and other.music.until
    one.music.obey("pause")
    time.sleep(0.05)
    assert other.music.playing and not one.sources[0].killed
    one.music.obey("resume")  # In step again.
    one.sources[0].sound.put(bytes(music.PIECE))
    until(lambda: one.music.began is not None)
    assert len(one.sources) == 1
    one.music.obey("next")  # Only here.
    one.sounds(2)
    assert one.music.item.said == "радио DFM" and other.music.item.said == "Радио Маяк"
    other.music.pause()
    until(lambda: one.sources[0].killed)
    assert one.music.playing


def test_songs_follow_each_other_everywhere(two: list[Station]) -> None:
    one, other = two
    assert everywhere(two, "включи альбом группа крови") == "Включаю альбом Группа крови везде."
    one.sounds(1)
    until(lambda: other.music.began is not None)
    one.sources[0].sound.put(b"")
    until(lambda: len(one.sources) == 2)
    one.sounds(2)
    until(lambda: other.music.began is not None)
    assert one.music.at == other.music.at == 1 and len(one.sources) == 2
    one.sources[1].sound.put(b"")
    until(lambda: not (one.music.items or other.music.items))


def test_whoever_winds_a_song_that_sounds_everywhere_does_so_alone(
    two: list[Station], monkeypatch: pytest.MonkeyPatch,
) -> None:
    one, other = two
    everywhere(two, "включи альбом группа крови")
    one.sounds(1)
    until(lambda: other.music.began is not None)
    assert one.music.group is not None and one.music.group.feed is not None
    monkeypatch.setattr(one.music.group.feed, "place", lambda moment: 100 * decoder.RATE)
    assert one.says("перемотай на минуту вперед") == ""
    assert float(one.sounds(2).arguments[1]) == pytest.approx(160, abs=0.5)
    assert other.music.playing and not one.sources[0].killed


def test_a_song_goes_on_from_where_all_of_them_were(
    two: list[Station], monkeypatch: pytest.MonkeyPatch,
) -> None:
    one, other = two
    everywhere(two, "включи альбом группа крови")
    one.sounds(1)
    until(lambda: other.music.began is not None)
    one.music.obey("pause")  # The other one goes on meanwhile.
    one.music.obey("resume")
    one.sources[0].sound.put(bytes(music.PIECE))
    until(lambda: one.music.began is not None)
    for times, more, place in ((2, 100, 100), (3, 20, 120)):
        assert one.music.group is not None and one.music.group.feed is not None
        monkeypatch.setattr(
            one.music.group.feed, "place", lambda now, more=more: more * decoder.RATE)
        for station in two:
            station.music.obey("pause")
        one.music.obey("resume")
        assert float(one.sounds(times).arguments[1]) == pytest.approx(place, abs=0.5)
        other.music.obey("resume")
        until(lambda: other.music.began is not None)


def test_what_plays_in_one_room_goes_on_in_another(two: list[Station]) -> None:
    one, other = two
    assert other.says("включи радио маяк")
    other.sounds(1)
    one.says("включи альбом группа крови")
    one.sounds(2)
    one.music.obey("next")
    one.sounds(3)
    one.says("перемотай на минуту вперед")
    one.sounds(4)
    one.music.sleeps("выключи музыку через час", datetime.now())
    ends, named = one.music.until, one.music.item.said
    assert other.music.takes(one.music, False) == ""
    until(lambda: other.ended == [False, True])  # Nobody has called that one.
    assert float(other.sounds(5).arguments[1]) == pytest.approx(60, abs=0.5)
    assert other.music.item.said == named and other.music.at == 1 and other.music.until == ends
    assert not one.music.items and one.sources[3].killed and one.sources[0].killed
    other.music.obey("pause")  # Nor need it play.
    assert one.music.takes(other.music, True) == ""
    assert float(one.sounds(6).arguments[1]) == pytest.approx(60, abs=0.5)
    other.music.forget()
    assert one.music.takes(other.music, True) == "Сейчас ничего не играет."
    assert one.music.playing and not any(one.ended)


def test_what_plays_in_one_room_goes_on_in_others_as_well(two: list[Station]) -> None:
    one, other = two
    one.says("включи альбом группа крови")
    one.sounds(1)
    one.says("перемотай на минуту вперед")
    one.sounds(2)
    one.music.sleeps("выключи музыку через час", datetime.now())
    assert one.music.lead("", [other.music]) == ""
    assert other.music.until and 3590 < other.music.until - time.monotonic() < 3601
    assert float(one.sounds(3).arguments[1]) == pytest.approx(60, abs=0.5)
    until(lambda: other.music.began is not None)
    assert one.music.item.said == other.music.item.said and len(one.sources) == 3


def test_a_tale_begins_everywhere_when_she_has_finished_where_it_was_asked_for(
    two: list[Station],
) -> None:
    one, other = two
    one.music.soften(True)
    one.music.begin(("", [music.Item("сказку", ("a",), True, "tale")], 0), 0, [other.music])
    time.sleep(0.2)
    assert not (one.player.turn.locked() or other.player.turn.locked())
    one.music.soften(False)
    one.sounds(1)
    until(lambda: other.music.began is not None)


def test_only_where_it_was_asked_for_is_it_told_that_nothing_comes(
    two: list[Station], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(decoder, "started", lambda *arguments: Source(*arguments).ends())
    everywhere(two, "включи радио маяк")
    until(lambda: not (two[0].music.items or two[1].music.items))
    until(lambda: two[0].failed)
    assert (two[0].failed, two[1].failed) == (["Радио Маяк"], [])


def test_a_station_that_is_off_does_not_stop_the_others(
    two: list[Station], monkeypatch: pytest.MonkeyPatch,
) -> None:
    def off(*_: Any) -> dict[str, Any]:
        raise BrokenPipeError

    monkeypatch.setattr(two[1].player, "play", off)
    everywhere(two, "включи радио маяк")
    two[0].sounds(1)
    until(lambda: not two[1].music.items)
    assert two[0].music.playing and not two[0].sources[0].killed and not two[1].failed


def test_all_begin_anew_in_step_now_and_then(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(music, "RENEW_S", 1.5)

    def plays(quiet: int | None, hearers: int) -> list[int]:
        """How many pieces each of them plays, one after the other."""
        source, began = Source(), time.monotonic()
        monkeypatch.setattr(decoder, "started", lambda *arguments: source)
        for number in range(80):
            source.sound.put((b"\0\0" if number == quiet else b"\0\x20") * music.SAMPLES)
        source.sound.put(b"")
        feed = music.Feed(music.Item("Радио Маяк", ("a",)), "a", 0)
        shares = [music.Share(feed, threading.Event(), lambda: began) for _ in range(hearers)]
        return [told(share) // music.SAMPLES for share in shares]

    assert plays(20, 1) == [80]  # There is nobody with whom it could get out of step.
    one, other = plays(20, 2)
    assert one == 21 and other > 60  # In a moment of silence, and never two at a time,
    assert plays(None, 2)[0] == 31  # but not much later if there is none.


def test_the_first_address_that_sounds_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(music, "BEGINS_S", 0.5)
    sources = {"a": Source(), "b": Source(), "c": Source()}
    monkeypatch.setattr(decoder, "started", lambda source, *_: sources[source])
    sources["a"].sound.put(b"")  # That one is refused at once,
    sources["b"].sound.put(bytes(music.PIECE))
    feed = music.begun(music.Item("Радио Маяк", ("a", "b")), threading.Event())
    assert feed and feed.sound.process is sources["b"]
    began = time.monotonic()
    assert music.begun(music.Item("Радио Маяк", ("c",)), threading.Event()) is None  # this hangs.
    assert 0.4 < time.monotonic() - began < 1 and sources["c"].killed
    feed.end()


def test_what_has_just_sounded_is_known(source: Source) -> None:
    for number in range(40):
        source.sound.put(array("h", [number * 300] * music.SAMPLES).tobytes())
    feed = music.Feed(music.Item("Радио Маяк", ("a",)), "a", 0)
    share = music.Share(feed, threading.Event(), time.monotonic)
    assert share.lately(1) == b""  # Nobody has heard anything yet.
    pieces = iter(share)
    for _ in range(35):  # Those behind the last ones wait on the station.
        next(pieces)
    feed.zero = time.monotonic() - 3.05
    heard = array("h", share.lately(1))
    assert {*heard} == {number * 300 for number in range(20, 31)}
    assert len(heard) == 11 * music.SAMPLES // 3  # At the rate that recognizers need.
    feed.end()


@pytest.mark.parametrize("words, says", [
    ("радио", "Включаю радио Европа плюс."), ("радио маяк", "Включаю Радио Маяк."),
    ("радио маяком", "Включаю Радио Маяк."), ("русским радио", "Включаю Русское Радио."),
    ("европой плюс", "Включаю радио Европа плюс."),
    ("радио релакс фм", "Включаю Relax FM Chillout."),
    ("джаз", "Включаю Радио JAZZ."), ("джазом", "Включаю Радио JAZZ."),
    ("классической музыкой", "Включаю Classic FM."), ("музыку", "Включаю вашу музыку."),
    ("музыкой", "Включаю вашу музыку."), ("музыкальный", "Включаю вашу музыку."),
    ("песню группа крови", "Включаю: Кино, Группа крови."),
    ("песней группа крови", "Включаю: Кино, Группа крови."),
    ("альбомом группа крови", "Включаю альбом Группа крови."),
    ("альбом группа крови", "Включаю альбом Группа крови."),
    ("группу кино", "Включаю Кино."), ("группой кино", "Включаю Кино.")])
def test_an_alarm_may_play_whatever_can_be_switched_on(
    station: Station, words: str, says: str,
) -> None:
    choice = station.music.wakes(words, False)
    assert choice and choice[0] == says and not station.music.items


@pytest.mark.parametrize("words", [
    "повтором", "вибрацией", "работу", "на работу", "школу", "мамы", "понедельника по пятницу",
    "громким звуком", "кофе", "светом", "будильником", "любовью", "тихо", "джаз на полчаса",
    "следующую песню", "что играет", "таймер", "моцарта", "радио моцарт", "песню моцарта"])
def test_an_alarm_plays_nothing_that_is_not_there(station: Station, words: str) -> None:
    station.says("включи радио маяк")
    assert station.music.wakes(words, False) is None


def test_only_after_that_word_a_bare_name_is_music(station: Station) -> None:
    for words in ("кино", "маяк", "земфиру"):
        assert station.music.wakes(words, False) is None
        assert station.music.wakes(words, True) is not None
    assert station.music.wakes("моцарта", True) is None


def test_what_there_is_to_be_woken_by(files: songs.Songs) -> None:
    there = SimpleNamespace(known=KNOWN, last="")
    for some, said in (((there, files), "радио или вашу музыку"), ((there, None), "радио"),
                       ((None, None), ""), ((there, files, 1), "радио, вашу музыку или шум моря")):
        assert music.Library(*some).possible() == said  # type: ignore[arg-type]
