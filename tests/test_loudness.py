"""How loud she answers and rings, against what stock Alice did on the same stations."""

import math
from array import array

import pytest

from alice_mcp import loudness
from alice_mcp.station_commands import MINI1

MINI3, PRO = "station-mini3", "station-mini3-pro"


def room(model: str, decibels: float) -> bytes:
    """A second of the microphone in a room that loud, a fifth of it still, the rest speech."""
    full = 32768 * 10 ** ((decibels - loudness.MICROPHONE[model]) / 20) * math.sqrt(2)
    return array("h", (round(full * (1 if at < 3200 else 50) * math.sin(at / 3)
                             + (at * 7 % 10 / 10 if full < 10 else 0))
                       for at in range(16000))).tobytes()


@pytest.mark.parametrize("model", [MINI1, MINI3, PRO])
def test_the_noise_of_a_room_is_what_is_left_between_the_words(model: str) -> None:
    for decibels in (45, 60):
        assert abs(loudness.noise(model, room(model, decibels)) - decibels) < 0.5
    assert loudness.noise(model, bytes(9600)) < 45  # Still, but not a crash.


@pytest.mark.parametrize("amplitude, click, loud", [(100, 0, -25), (100, 20000, -49.8),
                                                    (32000, 0, -3.2), (0, 0, None)])
def test_a_phrase_is_made_clear(amplitude: int, click: int, loud: float | None) -> None:
    sound = array("h", (round(amplitude * math.sin(at)) for at in range(16000)))
    sound[8000] = click or sound[8000]
    made = array("h", loudness.clear(sound.tobytes()))
    assert len(made) == 16000 - 1600 + 2 * 3200 and not any(made[:3200]) and not any(made[-3200:])
    assert max(map(abs, made)) <= 32000
    tone = made[3300:9000].tobytes()  # Without the click.
    assert loud is None or abs(10 * math.log10(loudness.loudest(tone)) - loud) < 0.6
    assert loud is not None or not any(made)


@pytest.mark.parametrize("model, half, decibels, wanted", [
    # As the stations' own logs have it: 35 % and 26.6 dB make 40, 95 % and 34.9 dB make 80.
    (PRO, 7, 26.6, 4), (MINI3, 19, 34.9, 8), (MINI1, 20, 40, 7),
    (PRO, 7, 50, 6), (PRO, 0, 30, 1), (PRO, 20, 80, 10),
    (MINI3, 6, 40, 3), (MINI3, 6, 45, 5), (MINI3, 14, 50, 5), (MINI3, 14, 60, 7),
    (MINI3, 0, 70, 1), (MINI3, 2, 45, 3), (MINI1, 20, 65, 10), (MINI1, 14, 50, 5)])
def test_an_answer_fits_the_room(model: str, half: int, decibels: float, wanted: int) -> None:
    scale = loudness.SCALE[model]
    pcm = room(model, decibels) if decibels > 40 else bytes(32000)  # Too quiet for whole numbers.
    assert loudness.answer(pcm, model, scale[half]) == scale[wanted * 2]


def test_whoever_has_just_set_the_volume_gets_it() -> None:
    for model in (MINI1, MINI3):
        scale = loudness.SCALE[model]
        assert [loudness.answer(b"", model, value) for value in scale[1:]] == list(scale[1:])
        assert loudness.answer(b"", model, 0) == scale[2]
    scale = loudness.SCALE[PRO]  # It answers at whole levels only.
    assert [loudness.answer(b"", PRO, scale[half]) for half in (6, 7, 8)] == [
        scale[6], scale[8], scale[8]]


@pytest.mark.parametrize("model", [MINI1, MINI3, PRO])
def test_every_value_of_the_mixer_has_a_level(model: str) -> None:
    scale = loudness.SCALE[model]
    assert len(scale) == 21 and list(scale) == sorted(scale) and scale[0] == 0
    assert [loudness.level(model, scale[level * 2]) for level in range(10)] == list(range(10))
    for value in range(scale[20] + 1):
        assert 0 <= loudness.level(model, value) <= 10
        for pcm in (b"", bytes(3200), room(model, 75)):
            assert 0 < loudness.answer(pcm, model, value) <= scale[20]


def test_an_alarm_rises_as_hers_and_a_timer_is_loud_at_once() -> None:
    scale = loudness.SCALE[MINI3]
    assert [scale.index(loudness.rising(seconds, 7, MINI3, 200)) / 2
            for seconds in (0, 9.6, 19.4, 60, 117, 600)] == [1, 1.5, 2, 4, 7, 7]
    assert [loudness.least(MINI3, scale[half]) for half in (0, 6, 14, 18)] == [
        scale[14], scale[14], scale[14], scale[18]]


@pytest.mark.parametrize("room", [5, 40])
@pytest.mark.parametrize("sounds, begins", [
    (((400, 1000), (600, 0)), 2000), (((1300, 1000), (600, 0)), 2000),
    (((200, 1000), (100, 0), (300, 1000), (600, 0)), 2000),  # «Да-льше».
    (((60, 1000), (600, 0)), None), (((2500, 1000), (600, 0)), None),  # A knock, and talk.
    (((400, 1000), (200, 0)), None),  # Nobody knows yet whether that was all.
    (((2500, 1000), (200, 0), (400, 1000), (600, 0)), None)])  # The last word of a sentence.
def test_a_word_of_its_own_has_silence_around_it(
    sounds: tuple[tuple[int, int], ...], begins: int | None, room: int,
) -> None:
    apart, passed, found = loudness.Apart(), 0, []
    for milliseconds, level in ((2000, room), *sounds):
        for _ in range(milliseconds // 10):
            passed += 10
            if since := apart.heard(array("h", [level or room, -(level or room)] * 80).tobytes()):
                found.append(passed - since // 32)
    assert len(found) == (begins is not None)
    assert begins is None or abs(found[0] - begins) <= 100


@pytest.mark.parametrize("sounds, begins", [
    (((400, 1000), (450, 0), (700, 1000), (900, 0)), [2000, 2000]),  # «Нет… на десять».
    (((100, 1000), (450, 0), (700, 1000), (900, 0)), [2000]),  # «А… в зале».
    (((400, 1000), (1000, 0), (700, 1000), (900, 0)), [2000, 3400]),  # That is another one.
    (((3500, 1000), (900, 0)), [2000]),  # «Добавь молоко и хлеб в список покупок».
    (((4700, 1000), (400, 0), (700, 1000), (900, 0)), []),  # Somebody talks.
    (((1500, 1000), (450, 0), (3500, 1000), (400, 0), (700, 1000), (900, 0)), [2000])])
def test_a_phrase_is_told_again_with_each_part_that_follows(
    sounds: tuple[tuple[int, int], ...], begins: list[int],
) -> None:
    apart, passed, found = loudness.Apart(), 0, []
    for milliseconds, level in ((2000, 5), *sounds):
        for _ in range(milliseconds // 10):
            passed += 10
            pcm = array("h", [level or 5, -(level or 5)] * 80).tobytes()
            if since := apart.heard(pcm, phrase=True):
                found.append(passed - since // 32)
    assert found == [pytest.approx(at, abs=100) for at in begins]


def test_of_what_was_heard_before_only_the_silence_counts() -> None:
    def room(milliseconds: int, level: int) -> bytes:
        return array("h", [level, -level] * (8 * milliseconds)).tobytes()

    def soon(before: bytes, noise: int = 5, first: bytes = b"") -> bool:
        apart = loudness.Apart(before)
        pcm = first + room(50, noise) + room(400, 1000) + room(600, noise)
        return [bool(apart.heard(pcm[at:at + 320])) for at in range(0, len(pcm), 320)][-31:].count(
            True) == 1

    assert soon(room(1000, 5)) and not soon(b"")
    assert soon(room(1000, 2)) and soon(bytes(32000), 1)  # So a Mini 3 Pro does while she speaks.
    assert soon(room(500, 200) + room(400, 5))  # Her own voice, as far as the microphone hears it.
    assert soon(room(700, 5) + room(300, 200))  # And if somebody replies at once.
    # The noise of a Mini 3 Pro rises then for a second.
    assert soon(room(600, 200) + room(400, 2), 2, room(200, 2) + room(300, 5))
    assert not soon(room(1000, 5), 5, room(400, 1000) + room(380, 5))  # But that is talk.


def test_what_goes_on_rises_like_an_alarm_that_rings_again_and_again() -> None:
    for model in (MINI1, MINI3, PRO):
        scale = loudness.SCALE[model]
        softer = [loudness.below(seconds, model, scale[14]) for seconds in (0, 60, 90, 120, 600)]
        # Levels 1, 4, 5.5 and 7 of a scale that is known in decibels.
        assert softer == pytest.approx([29.4, 13.1, 6.35, 0, 0])
        assert loudness.below(0, model, scale[6]) == pytest.approx(10.9)  # The owner allows 3.
        assert loudness.below(0, model, 0) == 0
    pcm = array("h", [20000, -20000, 7]).tobytes()
    assert array("h", loudness.softer(pcm, 20)).tolist() == [2000, -2000, 1]
    assert loudness.softer(pcm, 0) == pcm
