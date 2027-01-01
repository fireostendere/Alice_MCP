"""The light modes of a ring: which words mean them, and what they look like."""

from __future__ import annotations

import re
import threading
import time
from typing import Any

import pytest

from alice_mcp import modes
from alice_mcp.modes import CANDLE, COLOURS, LAVA, NIGHT, SCREEN, STRING, Wish

BLUE, WARM = COLOURS["синий"], COLOURS["теплый"]


@pytest.mark.parametrize("said, wish", [
    *((said, Wish("on", LAVA)) for said in (
        "включи лава лампу", "включи лаву лампу", "включи лавалампу", "включи лава лампа",
        "включи лавовую лампу", "включи пожалуйста лава лампу", "запусти режим лава лампа",
        "режим лава лампы", "включи лава лампу на колонке", "включить лава лампу",
        # What the recognizer writes for it: it does not know such a thing.
        "включи лавала", "включи лава лапу", "включи лама лампу", "включи ламалампу",
        "включи lavalampa", "включи lava lamp", "включи lava lampa", "включи лава лампы")),
    *((said, Wish("on", CANDLE)) for said in (
        "включи свечу", "зажги свечу", "включи свечку", "включи свеча", "режим свеча",
        "включи режим свеча", "включи режим свечи", "поставь режим свеча",
        "перейди в режим свечи", "переключись на режим свеча", "включи свечи на колонке")),
    *((said, Wish("on", NIGHT)) for said in (
        "режим ночник", "включи режим ночник", "включи режим ночника", "включи ночник на колонке",
        "включи на колонке ночник", "включи ночник на этой колонке", "ночник на станции",
        "включи ночник на станции")),
    *((said, Wish("on", STRING)) for said in (
        "включи гирлянду", "зажги гирлянду", "режим гирлянда", "включи новогоднюю гирлянду",
        "включи новогоднюю подсветку", "зажги праздничные огни", "включи гирлянду на колонке")),
    ("включи синюю гирлянду на час", Wish("on", STRING, BLUE, seconds=3600)),
    ("выключи лава лампу через час", Wish("off", LAVA, seconds=3600)),
    ("через полчаса выключи гирлянду", Wish("off", STRING, seconds=1800)),
    ("выключи гирлянду", Wish("off", STRING)),
    ("включи лава лампу на полчаса", Wish("on", LAVA, seconds=1800)),
    ("включи на полчаса лава лампу", Wish("on", LAVA, seconds=1800)),
    ("включи свечу на полтора часа", Wish("on", CANDLE, seconds=5400)),
    ("режим ночник на час", Wish("on", NIGHT, seconds=3600)),
    ("включи ночник на колонке на сорок минут", Wish("on", NIGHT, seconds=2400)),
    ("сделай свечу ярче", Wish("on", CANDLE, brighter=1)),
    ("сделай свечу темнее", Wish("on", CANDLE, brighter=-1)),
    ("сделай свечу немного темнее", Wish("on", CANDLE, brighter=-1)),
    ("лава лампу поярче", Wish("on", LAVA, brighter=1)),
    ("сделай чуть тусклее лава лампу", Wish("on", LAVA, brighter=-1)),
    ("сделай ночник на колонке светлее", Wish("on", NIGHT, brighter=1)),
    ("режим ночник потемнее", Wish("on", NIGHT, brighter=-1)),
    ("сделай ночник на колонке синим", Wish("on", NIGHT, BLUE)),
    ("сделай на колонке синий ночник", Wish("on", NIGHT, BLUE)),
    ("включи синюю лава лампу", Wish("on", LAVA, BLUE)),
    ("включи лава лампу синего цвета", Wish("on", LAVA, BLUE)),
    ("сделай свечу синей", Wish("on", CANDLE, BLUE)),
    ("поменяй цвет свечи на синий", Wish("on", CANDLE, BLUE)),
    ("включи режим ночник теплым светом", None),  # That is more than is known here.
    ("включи теплый ночник на колонке на час", Wish("on", NIGHT, WARM, seconds=3600)),
    *((said, Wish("off", LAVA)) for said in (
        "выключи лава лампу", "отключи лава лампу", "убери лава лампу", "останови лава лампу",
        "выключи режим лава лампа", "выключи лава лампу на колонке")),
    *((said, Wish("off", CANDLE)) for said in (
        "выключи свечу", "погаси свечу", "потуши свечку", "задуй свечу", "отключи режим свеча",
        "выключи режим свечи")),
    *((said, Wish("off", NIGHT)) for said in (
        "выключи режим ночник", "выключи ночник на колонке", "погаси ночник на станции")),
    *((said, Wish("off", "")) for said in (
        "погаси колонку", "потуши станцию", "погаси подсветку на колонке",
        "выключи свет на колонке", "выключи подсветку колонки")),
    *((said, Wish("off", SCREEN)) for said in (
        "погаси экран", "выключи экран", "потуши дисплей", "выключи часы на экране",
        "выключи часы", "убери часы", "погаси экран на колонке", "убери время на экране")),
    *((said, Wish("on", SCREEN)) for said in (
        "включи экран", "покажи часы", "верни часы", "включи часы на дисплее",
        "покажи время на экране")),
])
def test_what_names_the_mode_or_the_station_is_understood(said: str, wish: Wish | None) -> None:
    assert modes.asked(said) == wish


def test_a_mode_may_last_until_a_time() -> None:
    wish = modes.asked("включи лава лампу до утра")
    assert wish and wish[:2] == ("on", LAVA) and 0 < wish.seconds <= 86400


@pytest.mark.parametrize("said", """включи лампу
включи свет
включи ночник
выключи ночник
зажги ночник
включи ночник на полчаса
сделай ночник ярче
сделай ночник синим
включи синий ночник
включи ночник в спальне
включи свечи
зажги свечи
сделай свечи ярче
свечу
свеча
лава лампа
ночник
включи лампу в спальне
включи красную лампу
включи песню свеча
включи музыку для свечи
поставь свечу
поставь свечу зажигания
поменяй свечу
купи свечу
купи лава лампу
добавь свечу в список покупок
погаси свет
погаси лампу
потуши свет на кухне
выключи колонку
включи колонку
выключи подсветку
включи подсветку на колонке
ночной режим
включи ночной режим
спящий режим
режим тишины
включи режим сушки
включи режим вечеринка
выключи режим
выключи режим вечеринка
включи свет в режиме свеча
сделай свет как свеча
сделай ярче
сделай поярче на колонке
расскажи про лаву
что такое лава лампа
сколько стоит лава лампа
не включай лава лампу
включи лава лампу через час
включи свечу через час
включи свечу на
включи свечу и свет
включи красно синюю лава лампу
выключи свечу на час
свеча горела на столе
хватит музыки
хватит
выключи экран телевизора
выключи экран на час
сделай экран ярче
погаси монитор
останови часы
покажи время
который час
часы
экран""".splitlines())
def test_what_only_sounds_like_that_is_left_to_others(said: str) -> None:
    # Not even while all of it is on.
    kept = modes.Modes(lambda *_: None, lambda _: None, 6)
    kept.dark = True
    for kept.on in LAVA, CANDLE, NIGHT:
        assert kept.wish(said) is None


class Ring:
    """What a station was told."""

    def __init__(self, leds: int = 6) -> None:
        self.light: list[bytes] = []
        self.ms, self.blank, self.told = 0, False, 0
        self.out = threading.Event()
        self.modes = modes.Modes(self.shine, self.dark, leds)

    def shine(self, ms: int = 0, frames: Any = ()) -> None:
        self.ms, self.light, self.told = ms, list(frames), self.told + 1
        self.out.clear() if frames else self.out.set()

    def dark(self, on: bool) -> None:
        self.blank = on

    def hears(self, said: str) -> str | None:
        work = self.modes.wish(said, lamps=False)
        return work and work()

    @property
    def most(self) -> int:
        return max(map(max, self.light))


def test_a_mode_is_on_until_somebody_ends_it() -> None:
    ring = Ring()
    assert ring.hears("выключи свечу") is None  # It may be a lamp, or Alice's own.
    assert ring.hears("погаси колонку") is None
    assert ring.hears("включи свечу") == "on"
    assert (ring.ms, len(ring.light)) == (80, 1500)
    assert ring.hears("выключи лава лампу") is None
    assert ring.hears("выключи свечу") == "off" and not ring.light
    assert ring.hears("выключи свечу") is None
    for said in "погаси колонку", "выключи подсветку на колонке", "выключи режим ночник":
        assert ring.hears("режим ночник") == "on" and len(ring.light) == 1
        assert ring.hears(said) == "off" and not ring.light


def test_a_lamp_is_the_candle_unless_the_ring_is_one_already() -> None:
    ring = Ring()
    for said in ("включи свечу", "режим свеча", "сделай свечу ярче", "зажги свечу на час",
                 "включи гирлянду", "включи новогоднюю подсветку"):
        assert ring.modes.wish(said) is None and ring.modes.wish(said, lamps=False), said
    assert ring.modes.wish("режим ночник") and ring.modes.wish("включи лава лампу")
    assert (work := ring.modes.wish("включи свечу на колонке")) and work() == "on"
    assert ring.modes.wish("сделай свечу ярче") and ring.modes.wish("выключи свечу")


def test_what_a_change_says_nothing_about_stays() -> None:
    ring = Ring()
    ring.hears("включи синюю лава лампу")
    usual = ring.light
    assert ring.hears("лава лампу поярче") == "on"
    # The same clouds are at the same place: only brighter.
    assert ring.most > 1.5 * max(map(max, usual))
    assert all(blue >= red for frame in ring.light for blue, red in zip(
        frame[::3], frame[2::3], strict=True))
    brightest, told = ring.light, ring.told
    assert ring.hears("сделай лава лампу ярче") == "Ярче уже некуда." and ring.told == told
    assert ring.hears("сделай лава лампу синей") == "on" and ring.light == brightest
    assert ring.hears("включи лава лампу") == "on"  # It is as usual again.
    assert ring.most < 0.6 * 255
    assert any(red > blue for frame in ring.light for blue, red in zip(
        frame[::3], frame[2::3], strict=True))


def test_it_gets_darker_but_never_dark() -> None:
    for mode, words in ((LAVA, "лава лампу"), (CANDLE, "свечу"), (NIGHT, "ночник на колонке"),
                        (STRING, "гирлянду")):
        ring, steps = Ring(), 0
        while ring.hears(f"сделай {words} темнее") == "on":
            steps += 1
        assert steps == modes.USUAL[mode] - modes.LEAST[mode] and min(map(max, ring.light)) > 3
        assert ring.hears(f"сделай {words} темнее") == "Темнее уже некуда."
        assert ring.hears(f"сделай {words} ярче") == "on"


def test_a_mode_ends_by_itself_unless_there_is_another_one_by_then(monkeypatch: Any) -> None:
    ring = Ring()
    monkeypatch.setattr(modes.moments, "duration", lambda said: (
        0.2, re.sub(" (?:на|через) минуту", "", said)))
    monkeypatch.setattr(modes.moments, "length", lambda seconds: f"{seconds}")
    assert ring.hears("включи свечу на минуту") == "Включаю на 0.2."
    assert not ring.out.wait(0.05) and ring.out.wait(2) and not ring.modes.on
    ring.hears("включи свечу на минуту")
    assert ring.hears("сделай свечу темнее") == "on"  # The time stays.
    assert ring.out.wait(2)
    ring.hears("включи свечу на минуту")
    ring.hears("включи свечу")  # For good now.
    time.sleep(0.3)
    assert ring.light
    ring.hears("включи свечу на минуту")
    ring.hears("включи лава лампу")
    time.sleep(0.3)
    assert ring.light and ring.modes.on == LAVA
    assert ring.hears("выключи свечу через минуту") is None  # Another one is on.
    ring.out.clear()
    assert ring.hears("выключи лава лампу через минуту") == "Выключу через 0.2."
    assert ring.light and ring.out.wait(2) and not ring.modes.on


def test_the_display_has_its_time_back_only_if_it_is_dark() -> None:
    ring = Ring()
    assert ring.hears("включи экран") is None  # Alice has a clock of her own.
    assert ring.hears("погаси экран") == "off" and ring.blank
    assert ring.hears("покажи часы") == "on" and not ring.blank
    without = modes.Modes(ring.shine, None, 6)
    assert without.wish("погаси экран") is None and without.wish("режим ночник") is not None


def steps(frames: list[bytes], apart: int = 1) -> list[list[int]]:
    """How far each lamp goes in that many frames, over the seam as well."""
    return [[abs(new - old) for old, new in zip(frames[at - apart], frames[at], strict=True)]
            for at in range(len(frames))]


@pytest.mark.parametrize("leds, green", [(6, 1.0), (16, 1.0), (6, modes.GREEN)])
@pytest.mark.parametrize("seed", range(3))
def test_a_lava_lamp_flows_softly_and_is_never_grey(leds: int, green: float, seed: int) -> None:
    ms, frames = modes.drawn(LAVA, None, 6, leds, green, seed)
    assert ms * len(frames) == 600_000 and {len(frame) for frame in frames} == {3 * leds}
    assert max(max(step) for step in steps(frames)) * 1000 / ms < 60  # Of 143, in a second.
    seen = set()
    for frame in frames:
        for at in range(0, 3 * leds, 3):
            blue, middle, red = frame[at], frame[at + 1] / green, frame[at + 2]
            assert min(blue, middle, red) < 0.45 * max(blue, middle, red)  # A colour,
            assert max(blue, middle, red) > 25 and min(blue, middle, red) > 0  # but no pure one,
            assert not (red > 1.3 * middle and blue > 0.75 * red)  # and not Alice's.
            seen.add(max((blue, "blue"), (middle, "green"), (red, "red"))[1])
    assert seen == {"blue", "green", "red"}
    # In half a minute most of it looks different.
    moved = [sum(step) / len(step) for step in steps(frames, 60)]
    assert sorted(moved)[len(moved) // 10] > 8


@pytest.mark.parametrize("leds, green", [(6, 1.0), (16, 1.0), (6, modes.GREEN)])
@pytest.mark.parametrize("seed", range(3))
def test_a_candle_flickers_and_never_blinks(leds: int, green: float, seed: int) -> None:
    ms, frames = modes.drawn(CANDLE, None, 6, leds, green, seed)
    assert ms * len(frames) == 120_000
    most = max(map(max, frames))
    assert 110 < most <= 255 * modes.BRIGHT[6]  # So that it fits at the brightest step as well.
    whole = [sum(frame[2::3]) / leds for frame in frames]
    assert min(whole) > 0.55 * max(whole)
    assert max(max(step) for step in steps(frames)) < 0.25 * most
    for count, least in (25, 0.03), (125, 0.1):  # Never calm for two seconds, nor for ten.
        for at in range(0, len(whole) - count, 25):
            part = whole[at:at + count]
            assert max(part) - min(part) > least * most
    for frame in frames:
        for at in range(0, 3 * leds, 3):
            blue, middle, red = frame[at], frame[at + 1] / green, frame[at + 2]
            assert red > 45 and 0.18 < middle / red < 0.55 and blue < 0.12 * red


@pytest.mark.parametrize("leds", [6, 16])
def test_a_string_of_lights_glows_and_never_blinks(leds: int) -> None:
    ms, frames = modes.drawn(STRING, None, 6, leds, 1, 7)
    for before, after in zip(frames, [*frames[1:], frames[0]], strict=True):  # And has no seam.
        assert max(abs(a - b) for a, b in zip(before, after, strict=True)) <= 12
    for led in range(leds):  # Each lamp has all four colours: blue, green, red and both of these.
        most = {max(range(3), key=frame[led * 3:led * 3 + 3].__getitem__) for frame in frames}
        gold = [frame for frame in frames if frame[led * 3 + 1] > 90 < frame[led * 3 + 2]]
        assert ms == 100 and most == {0, 1, 2} and gold


def test_a_night_light_is_even_and_calm() -> None:
    for leds in 6, 16:
        _, (frame,) = modes.drawn(NIGHT, None, 2, leds, 1, 1)
        blue, green, red = frame[:3]
        assert frame == bytes([blue, green, red]) * leds and blue == 15 and 11 < red < green < 15


def test_every_colour_that_the_home_knows_looks_like_itself() -> None:
    assert COLOURS.keys() == set(modes.router.COLOURS.values())
    for name, first in {"красный": 2, "зеленый": 1, "синий": 0}.items():
        for mode in LAVA, CANDLE, NIGHT, STRING:
            for frame in modes.drawn(mode, COLOURS[name], 6, 6, 1, 1)[1][::50]:
                rest = [level for at, level in enumerate(frame[:3]) if at != first]
                assert frame[first] > 1.5 * max(rest)


def test_a_dim_light_has_the_same_colour_all_the_time() -> None:
    """A lamp that changed between 0 and 1 beside a red one of 20 would make it pink at times."""
    _, frames = modes.drawn(CANDLE, None, modes.LEAST[CANDLE], 16, modes.GREEN, 1)
    assert {level for frame in frames for level in frame[::3]} == {1}
