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

from alice_mcp import decoder, music, radio, songs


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
    ("включи предыдущую станцию", ("previous", "")),
    ("что сейчас играет", ("now", "")), ("что это игра", ("now", "")),  # Its end is often lost.
    ("что это за песня", ("now", "")),
    ("кто это поет", ("now", "")),
    ("какое радио сейчас включено", ("now", "")),
    ("какие радиостанции ты знаешь", ("names", "")),
    ("выключи радио", ("off", "")),
    ("включи эту песню еще раз", ("first", "")),
    ("включи музыку", ("any", "")),
    ("музыку", ("any", "")),
    ("хочу послушать какую нибудь хорошую музыку", ("any", "")),
    ("включи что нибудь", ("any", "")),
    ("включи джаз", ("any", "джаз")),
    ("поставь спокойную музыку для сна", ("any", "спокойную для сна")),
    ("давай русский рок", ("any", "русский рок")),
    ("музыку включи", ("any", "")),
    ("поставь что нибудь для сна", ("any", "для сна")),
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
    files = SimpleNamespace(
        stirred=threading.Event(), names=[],
        all=[SimpleNamespace(said="Своя песня", path="/music/1.mp3")])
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
    ("бони эм", "Включаю Boney M..", "/m/Boney M/Daddy Cool.m4a", 1),
    ("музыку рок", "Включаю Рок.", "/m/Кино/Группа крови/01.mp3", 1),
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
    deadline = time.monotonic() + 5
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

    def __init__(self, files: songs.Songs | None, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sources: list[Source] = []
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


def test_a_station_that_never_answers_is_given_up_aloud(station: Station) -> None:
    station.says("включи радио маяк")
    for at in range(3):
        until(lambda at=at: len(station.sources) > at)  # type: ignore[misc]
        station.sources[at].sound.put(b"")
    until(lambda: station.failed)
    assert station.failed == ["Радио Маяк"] and not station.music.items
    assert station.logged[-1][1]["why"] == "source"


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
    station.notes("Command phrase spotted: громче")  # Nothing plays here: that is all hers.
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
