"""Calls between two rooms: who is called, who agrees to it, and what is heard of whom."""

from __future__ import annotations

import math
import random
import threading
from array import array
from typing import Any

import pytest

from alice_mcp import intercom, loudness
from alice_mcp.station_commands import MINI1

HOME = ["кабинет", "зал", "спальня"]
PIECE = 2560  # Bytes, 80 ms.


@pytest.mark.parametrize(("words", "room"), [
    ("позвони в спальню", "спальня"), ("вызови зал", "зал"), ("набери спальню", "спальня"),
    ("соедини меня со спальней", "спальня"), ("свяжись с залом", "зал"),
    ("хочу поговорить со спальней", "спальня"), ("звонок в гостиную", "зал"),
    ("позвони на колонку в спальне", "спальня"), ("включи рацию со спальней", "спальня"),
    ("соедини меня с теми кто в спальне", "спальня"), ("давай позвони в зал", "зал"),
    ("позвони маше в спальню", "спальня"), ("позвони тёте оле в зал", "зал"),
    ("набери номер спальни", "спальня"),
])
def test_a_room_is_called_by_its_name(words: str, room: str) -> None:
    assert intercom.asked(words, HOME, "кабинет") == (room, "")


@pytest.mark.parametrize("words", [
    "вызови такси", "набери ванну", "набери воду в ванную", "позвони в полицию",
    "какая погода в зале", "поговори со мной", "соедини меня с алисой", "хочу поговорить",
    "позвони в дверь", "позвони в пиццерию", "позвони маме в школу", "позвони врачу",
])
def test_whoever_is_no_room_is_for_somebody_else(words: str) -> None:
    assert intercom.asked(words, HOME, "кабинет") is None


def test_only_another_room_with_a_station_can_be_called() -> None:
    assert intercom.asked("позвони в кабинет", HOME, "кабинет") == ("", intercom.HERE)
    assert intercom.asked("позвони на кухню", HOME, "кабинет") == (
        "", "Там нет моей колонки. Я есть в зале, в спальне и в кабинете.")
    assert intercom.asked("позвони в другую комнату", HOME, "кабинет") == ("", intercom.WHERE)
    assert intercom.asked("позвони в другую комнату", HOME[1:], "зал") == ("спальня", "")
    assert intercom.asked("позвони в спальню", ["спальня"], "спальня") is None


@pytest.mark.parametrize("words", [
    "позвони маме", "позвони саше", "набери мужа", "позвони тёте оле", "позвони бабушке пожалуйста",
    "набери номер мамы"])
def test_nobody_is_called_by_telephone(words: str) -> None:
    assert intercom.asked(words, HOME, "кабинет") == (
        "", "По телефону звонить я не умею, только в другие комнаты: в зал и в спальню.")


def test_all_rooms_cannot_be_called_at_once() -> None:
    assert intercom.asked("позвони всем", HOME, "кабинет") == ("", intercom.WHERE)
    assert intercom.asked("позвони в зал и в спальню", HOME, "кабинет") == ("", intercom.WHERE)


def test_it_is_told_there_who_calls() -> None:
    assert intercom.rings("кабинет", "") == "Звонок из кабинета. Ответить?"
    assert intercom.rings("кухня", "Маша") == "Маша звонит с кухни. Ответить?"
    assert intercom.sure("спальня", True) == "Сейчас ночь. Точно позвонить в спальню?"
    assert intercom.sure("спальня", False).startswith("В спальне просили не беспокоить.")


@pytest.mark.parametrize(("words", "takes"), [
    ("алло", True), ("ну алло слушаю тебя", True), ("да да говори", True),
    ("ответь", True), ("возьми трубку", True), ("привет что случилось", True),
    ("да", True), ("да да привет мам", True), ("конечно соединяй уже скорее с ними", True),
    ("нет", False), ("да нет не сейчас", False), ("я занят", False), ("давай потом", False),
    ("не отвечай", False), ("и тогда он сказал ей", None), ("завтра ожидается дождь", None),
    ("да вы что с ума все сошли", None), ("хорошо тогда поехали на вокзал", None),
])
def test_only_whoever_agrees_is_heard(words: str, takes: bool | None) -> None:
    refuses = intercom.REFUSES.fullmatch(words) is not None
    assert (None if not refuses and not intercom.TAKES.fullmatch(words) else not refuses) is takes


@pytest.mark.parametrize("words", [
    "положи трубку", "закончи звонок", "отбой", "хватит", "хватит разговаривать", "конец связи",
    "ну все отключи связь", "стоп",
])
def test_a_call_is_ended_by_her_name_and_these(words: str) -> None:
    assert intercom.ENDS.fullmatch(words)


def test_a_call_is_taken_by_her_name_and_these() -> None:
    for words, takes in (("возьми труп", True), ("да ответь на звонок", True), ("алло", True),
                         ("не бери трубку", False), ("который час", None)):
        assert intercom.taken(words) is takes, words


def test_what_is_left_for_a_room_where_nobody_answers_is_only_the_message() -> None:
    assert intercom.PASSES.sub("", "Да, передай, что ужин готов.") == "ужин готов."
    assert intercom.PASSES.sub("", "Да.") == ""


def noise(seconds: float, decibels: float) -> bytes:
    """A sound as loud as that below full scale."""
    level, some = 32768 * 10 ** (decibels / 20), random.Random(7)
    return array("h", (round(level * some.choice((-1, 1)))
                       for _ in range(int(seconds * 16000)))).tobytes()


class Sound:
    def __init__(self) -> None:
        self.pcm, self.over = b"", False

    def add(self, pcm: bytes) -> None:
        assert not self.over
        self.pcm += pcm

    def end(self) -> None:
        self.over = True


class Station:
    """One room of a call, as quiet as -85 dB."""

    def __init__(self, model: str) -> None:
        self.model, self.recent, self.idle = model, bytearray(noise(4, -85)), threading.Event()
        self.known = self.asking = False
        self.sounds: list[Sound] = []
        self.echo, self.lit, self.loud = 0.0, 0, 55.9

    def relayed(self) -> Sound | None:
        if self.known:
            return None
        self.sounds.append(Sound())
        return self.sounds[-1]

    def echoes(self) -> float:
        return self.echo

    def volume(self) -> float:
        return self.loud

    def relit(self) -> None:
        self.lit += 1


@pytest.fixture
def call() -> tuple[intercom.Line, Station, Station]:
    one, other = Station("station-mini3"), Station(loudness.PRO)
    line = intercom.Line(one, other)
    line.connect(other, b"")
    return line, one, other


def sounds(line: intercom.Line, *rooms: tuple[Station, bytes]) -> list[bytes]:
    """These at the same time; what was said and is over by now."""
    said = []
    for at in range(0, max(len(pcm) for _, pcm in rooms), PIECE):
        for room, pcm in rooms:
            if words := line.heard(room, pcm[at:at + PIECE]):  # type: ignore[arg-type]
                said.append(words)
    return said


def test_what_is_said_in_one_room_sounds_in_the_other_as_loud_as_her_voice(call: Any) -> None:
    line, one, other = call
    said = sounds(line, (one, noise(1, -85) + noise(1.2, -45) + noise(1, -85)),
                  (other, noise(3.2, -85)))
    assert len(other.sounds) == 1 and other.sounds[0].over and one.sounds == []
    heard = other.sounds[0].pcm
    assert 1.2 < len(heard) / 32000 < 2  # Its begin is not lost, and the silence is not played.
    assert loudness.loudest(heard) == pytest.approx(intercom.Ear.TARGET, rel=0.2)
    assert len(said) == 1 and loudness.loudest(said[0]) == pytest.approx(10 ** -4.5, rel=0.2)


def test_a_click_is_nobody_who_speaks(call: Any) -> None:
    line, one, other = call
    sounds(line, (one, noise(1, -85) + noise(0.05, -30) + noise(1, -85)))
    assert other.sounds == []


def test_nobody_has_to_wait_for_the_other_but_no_station_hears_itself(call: Any) -> None:
    line, one, other = call
    one.echo = 10 ** -5.5
    sounds(line, (one, noise(1, -85) + noise(2, -58) + noise(1, -85)))  # What it plays.
    assert other.sounds == []
    sounds(line, (one, noise(1, -45) + noise(1, -85)))  # Somebody speaks over that.
    assert len(other.sounds) == 1


def test_the_begin_of_what_a_station_plays_may_be_heard_much_louder(call: Any) -> None:
    line, one, other = call  # -36 dB for a quarter of a second, measured at a Mini 3 Pro.
    sounds(line, (one, noise(1, -85)))
    one.echo = 10 ** -6.7
    sounds(line, (one, noise(0.25, -36) + noise(1, -85)))
    assert other.sounds == []
    line.ears[id(one)].silent -= 1  # type: ignore[index]  # Somebody speaks into it later.
    sounds(line, (one, noise(0.25, -36) + noise(1, -85)))
    assert len(other.sounds) == 1


def test_whoever_is_heard_through_the_door_does_not_speak_here(call: Any) -> None:
    line, one, other = call
    loud = noise(1, -85) + noise(1, -40) + noise(1, -85)
    sounds(line, (one, loud), (other, noise(1, -85) + noise(1, -58) + noise(1, -85)))
    assert len(other.sounds) == 1 and one.sounds == []
    # But both may speak at once. That station hears everybody 10 dB softer.
    sounds(line, (one, loud), (other, noise(1, -85) + noise(1, -50) + noise(1, -85)))
    assert len(other.sounds) == 2 and len(one.sounds) == 1


def test_how_much_comes_through_the_doors_is_heard_while_it_rings() -> None:
    def doors(talks: float = -90) -> float:
        heard = [(loud, 10 ** (power / 10) + 10 ** (talks / 10)) for loud, power in (
            [(65.0, -60)] * 20 + [(65.0, -90)] * 9  # Her words there, and their pauses,
            + [(61.4, -50)] * 5 + [(0.0, -90)] * 20)]  # another sound before, and silence after.
        return 10 * math.log10(intercom.doors(heard, "station-mini3") + 1e-30)

    assert doors() == pytest.approx(-60 + 6 + 14.5 - 65, abs=0.5)
    assert doors(-62) == pytest.approx(doors(), abs=0.5)  # Somebody talks here all the time.
    assert intercom.doors([], MINI1) == intercom.doors([(0.0, 1e-5)], MINI1) == 0  # Nothing rang.


@pytest.mark.parametrize("known", [True, False])
def test_what_comes_back_through_the_doors_does_not_go_round_for_ever(
    call: Any, known: bool,
) -> None:
    line, one, other = call
    other.loud = 74.4  # Somebody has made that one as loud as it can be.
    line.doors = 10 ** -11.33 * known
    # Measured between two rooms, where some tones come through better than the rest.
    some, back = random.Random(3), 10 ** ((74.4 - 113.3 + 6) / 20)
    speech = noise(1, -85) + b"".join(
        noise(0.05, some.choice((-45, -50, -55, -70))) for _ in range(40)) + noise(12, -85)
    heard, last = bytearray(7680), 0  # All of it sounds here 0.56 s later.
    for at in range(0, len(speech) // 512 * 512, 512):
        other.echo = 1e-5 * (at < len(heard) + 9600)
        echo = array("h", bytes(heard[at:at + 512]).ljust(512, b"\0"))
        line.heard(one, array("h", (each + round(again * back) for each, again in zip(
            array("h", speech[at:at + 512]), echo, strict=True))).tobytes())
        if new := b"".join(each.pcm for each in other.sounds):
            heard += bytes(max(0, at + 7680 - len(heard))) + new
            last = at
            for each in other.sounds:
                each.pcm = b""
    # Else it is cut off as soon as it surely is that, and softer from then on.
    assert last / 32000 < (5 if known else 10)
    assert line.ears[id(one)].limit == 63 if known else line.ears[id(one)].limit < 20


def test_a_long_speech_is_heard_to_its_end(call: Any) -> None:
    line, one, other = call
    breath = noise(0.15, -80)
    sounds(line, (one, (noise(1.5, -50) + breath) * 18 + noise(1, -85)))
    assert len(other.sounds) == 1 and len(other.sounds[0].pcm) / 32000 > 29


def test_what_is_for_her_the_other_room_does_not_hear(call: Any) -> None:
    line, one, other = call
    sounds(line, (one, noise(1, -85) + noise(0.5, -50)))
    assert not other.sounds[0].over
    one.known = True  # Her name was heard.
    sounds(line, (one, noise(1, -50)))
    assert other.sounds[0].over and len(other.sounds) == 1
    one.known, other.known = False, True  # Nor is anything played where she listens.
    sounds(line, (one, noise(1, -85) + noise(1, -50) + noise(1, -85)))
    assert len(other.sounds) == 1


def test_the_first_that_is_heard_is_who_has_answered() -> None:
    one, other = Station(MINI1), Station("station-mini3")
    line = intercom.Line(one, other)
    assert line.heard(other, noise(1, -50)) == b"" and not one.sounds  # Nobody hears it ring.
    answer = noise(1, -85) + noise(0.6, -50) + noise(0.6, -85)
    other.recent += answer
    line.connect(other, answer)
    assert len(one.sounds) == 1 and one.sounds[0].over


def test_it_ends_when_both_have_said_goodbye(call: Any, monkeypatch: Any) -> None:
    line, one, other = call
    monkeypatch.setattr(intercom, "PARTS_S", 0.3)
    line.told("ну все пока")
    line.told("нет подожди я забыла спросить")
    assert line.parting == 0
    line.told("пока пока")
    line.told("пока")
    assert line.lasts() == "bye" and one.lit and other.lit


def test_how_people_say_goodbye() -> None:
    for said in ("пока мам", "пока солнышко", "ну все давай", "до свидания", "до встречи",
                 "давай до вечера", "ладно до завтра", "все увидимся", "мам пока",
                 "ну все мам пока целую", "все все давай пока", "до свидания бабушка"):
        assert intercom.BYE.fullmatch(said), said
    for said in ("давай", "ну давай", "ладно давай", "до вечера", "до завтра", "пока нет",
                 "пока не знаю", "пока готовлю", "все хорошо", "мам", "все", "увидимся где"):
        assert not intercom.BYE.fullmatch(said), said


def test_it_ends_by_itself(call: Any, monkeypatch: Any) -> None:
    line, one, _ = call
    monkeypatch.setattr(intercom, "QUIET_S", 0.1)
    assert line.lasts() == "silence"
    one.idle.set()
    assert line.lasts() == "lost"  # Somebody has switched that microphone off.
    line.over.set()
    assert line.lasts() == "ended"
    assert not line.open and line.heard(one, noise(1, -40)) == b""
