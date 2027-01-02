"""One Wyoming satellite per station, over real local sockets; station, sound and wake synthetic."""

from __future__ import annotations

import contextlib
import email
import email.message
import io
import json
import math
import os
import queue
import socket
import sys
import threading
import time
import wave
from array import array
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import partial
from http.client import BadStatusLine
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_answers as log
from test_music import KNOWN, Player, Source

from alice_mcp import (
    alarms,
    answers,
    countdown,
    decoder,
    loudness,
    music,
    owners,
    recipes,
    reminders,
    scenes,
    shows,
    voice_player,
    whispers,
)
from alice_mcp import satellite as sat
from alice_mcp.core import SafetyError
from scripts import encyclopedia as builder


class Hub:
    """The Home Assistant side of one connection."""

    def __init__(self, port: int) -> None:
        self.socket = socket.create_connection(("localhost", port), timeout=5)
        self.stream = self.socket.makefile("rb")

    def send(self, kind: str, data: dict[str, Any] | None = None, payload: bytes = b"") -> None:
        # Home Assistant puts the data after the header line, not into it.
        body = json.dumps(data or {}).encode()
        self.socket.sendall(json.dumps({
            "type": kind, "version": "1", "data_length": len(body),
            "payload_length": len(payload)}).encode() + b"\n" + body + payload)

    def read(self) -> tuple[str, dict[str, Any], bytes]:
        event = sat.read_event(self.stream)
        assert event is not None, "the satellite closed the connection"
        return event

    def quiet(self) -> bool:
        """Nothing more arrives: a ping is answered at once and by nothing else."""
        self.send("ping", {"text": "still there"})
        return self.read()[:2] == ("pong", {"text": "still there"})

    def close(self) -> None:
        self.stream.close()
        self.socket.close()


class Detector:
    """mww's surface: fires once, `at` milliseconds into the audio it was given."""

    def __init__(self, at: int | None) -> None:
        self.at, self.fed, self.audio_ms, self.closed = at, 0, 0, False
        self.claims: list[tuple[int, int]] = []  # How sure it is, by time.

    def feed(self, pcm: bytes) -> None:
        self.fed += len(pcm)
        self.audio_ms = self.fed // 32

    def poll(self) -> list[tuple[Any, ...]]:
        claims = [("p", "vega", *claim) for claim in self.claims if claim[0] <= self.audio_ms]
        del self.claims[:len(claims)]
        if self.at is None or self.audio_ms < self.at:
            return claims
        at, self.at = self.at, None
        return [*claims, ("wake", "vega", at)]

    def alive(self) -> bool:
        return not self.closed

    def close(self) -> list[tuple[Any, ...]]:
        self.closed = True
        return []


class Light:
    """voice_indicator.Hold's surface: one player of the station's ring."""

    def __init__(self, did: list[str], works: bool = True) -> None:
        self.did, self.works, self.lost = did, works, False
        did.append("ready")

    def alive(self) -> bool:
        return not self.lost

    def start(self) -> bool:
        self.did.append("on")
        if not self.works:
            raise BrokenPipeError
        return True

    def renew(self) -> bool:
        self.did.append("renew")
        return self.works

    def again(self) -> bool:
        self.did.append("again")
        return self.works

    def release(self) -> dict[str, Any]:
        self.did.append("dark")
        return {"outcome": "applied" if self.works else "unknown"}


class Display:
    """voice_lights.Lights's surface, on a station that has one."""

    def __init__(self, kept: Any, failed: Callable[[Exception], None],
                 asleep: Callable[[], bool]) -> None:
        self.did: list[str] = []  # What each effect was to do,
        self.shown: list[Any] = []  # and the picture of every answer.
        self.hers: list[float] = []  # For how long Alice's own light is in cyan.
        self.new: Any = None  # What has been set since the last one.
        self.light: list[bytes] = []  # The frames of a mode,
        self.blind = False  # and whether the display is dark.
        self.over = threading.Event()

    def wish(self, effect: str, item: str, seconds: float) -> None:
        if effect == sat.vl.HERS:
            self.hers.append(seconds)
            return
        self.did.append(f"{effect.removeprefix('alice_')} {item}")
        if item == "stop":
            self.over.set()

    def speaks(self, rate: int, pieces: Iterable[bytes], picture: Any) -> Iterable[bytes]:
        self.shown.append(picture)
        return pieces

    def news(self) -> Any:
        return self.new

    def shine(self, ms: int = 0, frames: Iterable[bytes] = ()) -> None:
        self.light = list(frames)

    def blank(self, on: bool) -> None:
        self.blind = on

    def run(self) -> None:
        assert self.over.wait(60)


class AtOnce(Executor):
    """A recognizer that answers before the next sound: these rooms sound for seconds at once."""

    def submit(self, work: Callable[..., Any], /, *args: Any, **_: Any) -> Future[Any]:
        answer: Future[Any] = Future()
        try:
            answer.set_result(work(*args))
        except Exception as error:
            answer.set_exception(error)
        return answer


class Room:
    """What one satellite did to its (synthetic) station."""

    def __init__(self) -> None:
        self.sessions: list[tuple[Callable[[bytes], None], Any]] = []
        self.played: list[tuple[int, bytearray]] = []  # Every sound that has begun, by its rate.
        self.hush: Any = None  # What the one that sounds now belongs to,
        self.cuts = threading.Event()  # and whether it was cut short.
        self.turn = threading.Lock()  # One sound after the other.
        self.kept = 0  # How often the player was asked to wait for the next one.
        self.loud: list[tuple[int, bool]] = []  # How loud each was to be; whether it was a ring.
        self.mine: int | None = None  # The level of the one that sounds now, if it has its own.
        self.hand = False  # Somebody has just set the volume.
        self.closed = False
        self.notes: list[str] = []  # What the station notes in the middle of the next sound.
        self.lasts = 0.0  # Seconds that each sound takes.
        self.silenced: list[bool] = []  # Whether each ended sound was cut short.
        self.outcome = "applied"  # Or "unknown", or the station is "off".
        self.unheard = 0  # Sounds for a station that was off.
        self.detectors: list[Detector] = []
        self.fires: list[int | None] = []
        self.asked: list[bytes] = []
        self.verdicts: list[bool | Exception] = []
        self.words: str | Exception = ""  # What the recognizer hears besides the name.
        self.commands = 0  # How often it was asked for those.
        self.sounds: dict[int, str] = {}  # What the small one writes for a sound so loud.
        self.looks = 0
        self.orders: list[tuple[Any, ...]] = []  # What the station itself was told to do.
        self.level = 4.0
        self.ducks = False  # Whether the music there becomes softer without her voice.
        self.music: list[str] = []  # What happened to it, and what Alice was told.
        # What she answers to which request, "" if it never comes and "…" if she only thinks; any
        # other she only does. While nobody hears her the station's log is here.
        self.answers: dict[str, str] = {}
        self.written: dict[str, str] = {}  # What stands in the log if that is typed on a Mini 1.
        self.types = True  # There is a client for that.
        self.last = ""  # That is what she repeats.
        self.journal: queue.SimpleQueue[bytes] | None = None
        self.refuses = 0  # So many requests do not get through: the link's key is too old.
        self.reached = True  # Whether the internet and the hub's address answer.
        self.plays = False  # Whether something does while she answers.
        self.opened = threading.Semaphore(0)
        self.ring: list[str] = []  # What happened to the light of listening,
        self.mouth: list[str] = []  # to that of speaking,
        self.mind: list[str] = []  # to that of thinking,
        self.bell: list[str] = []  # and to that of a timer.
        self.lights: list[bool | Exception] = []  # Whether each next listening player works.
        self.cyan = {"#00ffff"}  # In which colour they may be.
        self.glows: list[bytes] = []  # In which colours a Mini 1 shows what it plays.
        self.player = b"player"

    def glow(self, colours: bytes) -> None:
        self.glows.append(colours)

    def keep(self) -> None:
        self.kept += 1
        if self.outcome == "off":
            raise SafetyError("synthetic")

    def cut(self, hush: Any) -> None:
        if hush is self.hush:
            self.cuts.set()

    def by_hand(self) -> bool:
        return self.hand

    def touched(self) -> None:
        self.hand = True

    def duck(self, on: bool) -> bool:
        if self.ducks:
            self.music.append("softer" if on else "as before")
        return self.ducks

    def pause(self, controller: Any, station_id: str, relay: str,
              paused: float | None = None) -> None:
        """What Home Assistant does about it, if it plays."""
        assert (station_id, relay) == ("kitchen", "http://hub/webhook")
        assert paused is None or 0.5 < paused < 10
        self.music.append("pauses" if paused is None else "goes on")

    def interrupt(self, controller: Any, station_id: str, relay: str, *,
                  sure: bool = False, music: bool = True) -> bool:
        assert (station_id, relay) == ("kitchen", "http://hub/webhook")
        self.music.append("alice falls silent" + " beside music" * (sure and music))
        if sure:
            assert self.journal is not None, "she was heard"
            self.journal.put((log.came(*log.STOPPED) + log.state("IDLE")).encode())
        return True

    @contextlib.contextmanager
    def alone(self, seconds: int) -> Iterator[queue.SimpleQueue[bytes]]:
        assert self.journal is None and seconds >= sat.ALICE_S
        self.journal = queue.SimpleQueue()
        try:
            yield self.journal
        finally:
            self.journal = None

    def ask(self, controller: Any, station_id: str, request: str, relay: str) -> dict[str, Any]:
        assert self.journal is not None, "she would be heard"
        if not (relay or self.types):
            raise SafetyError("synthetic")
        result = self.say(controller, station_id, request, relay)
        if self.refuses:
            self.refuses -= 1
            self.journal.put(log.linked(refused=True).encode())
            return result
        if not relay:
            written = self.written.get(request)
            self.journal.put((
                log.line("routeDirective (xx1)alice_request.TEXT_INPUT via AliceCapability")
                + ("" if written == "…" else log.came(*log.STREAMED[:1], old=True)
                   if written is None else
                   log.came(*log.STREAMED[:2], old=True) + log.grown(written, True))).encode())
            return result
        words = self.last if request == "повтори" else self.answers.get(request)
        self.last, plays = words or "", words == "Включаю"
        text = "" if words == "" else (
            log.line("routeDirective (xx1)alice_request.TEXT_INPUT via AliceCapability")
            + log.state("BUSY")) + (
            "" if words == "…" else
            log.came(*(log.PAUSED if request in {"стоп", "пауза"} else log.PAUSED[:1]))
            if words is None else
            log.came(*log.STREAMED) + log.grown(len(words.encode()), True) + log.state("SPEAKING")
            if len(words) > 60 and request != "повтори" else
            log.came(*(log.MUSIC if plays else log.SPOKEN), plays=self.plays)
            + log.state("SPEAKING", words))
        self.journal.put((text + log.state("IDLE") * plays).encode())
        return result

    def makes_way(self, *music: str) -> None:
        """Exactly this happened to the music since the last time, in this order."""
        deadline = time.monotonic() + 5
        while len(self.music) < len(music) and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        assert self.music == list(music)
        self.music.clear()

    def close(self) -> None:
        self.closed = True

    def beside(self, way: str) -> str | int:
        return way if self.mine is None else self.mine + (1 if way == "louder" else -1)

    def within(self, loud: Callable[[str, int], int]) -> int:
        return loud("station-mini3", loudness.SCALE["station-mini3"][6])

    def play(self, rate: int, pieces: Iterable[bytes], hush: Any, told: Callable[[str], None],
             loud: Callable[[str, int], int], ring: bool = False) -> dict[str, Any]:
        """voice_player.Voice's surface."""
        with self.turn:
            return self.sound(rate, pieces, hush, told, loud, ring)

    def sound(self, rate: int, pieces: Iterable[bytes], hush: Any, told: Callable[[str], None],
              loud: Callable[[str, int], int], ring: bool) -> dict[str, Any]:
        """It begins with 0.2 s of a sound, or with all of it."""
        if self.outcome == "off":
            self.unheard += 1
            raise SafetyError("synthetic")
        sound = bytearray()
        self.hush = hush
        self.cuts.clear()
        self.loud.append((loud("station-mini3", loudness.SCALE["station-mini3"][6]), ring))

        def begin() -> None:
            if not self.played or self.played[-1][1] is not sound:
                self.played.append((rate, sound))
                told("playing")

        for piece in pieces:
            sound += piece
            if len(sound) >= rate * 2 // 5:
                begin()
        if hush.is_set() or not sound:
            self.silenced += [True] * any(begun is sound for _, begun in self.played)
            return {"outcome": "applied", "playback_completed": False}
        begin()
        while self.notes:
            time.sleep(0.05)
            told(self.notes.pop(0))
        self.silenced.append(self.cuts.wait(self.lasts))
        return {"outcome": self.outcome, "playback_completed": not self.silenced[-1]}

    def light(self, controller: Any, station_id: str, color: str, seconds: int,
              effect: str) -> Light:
        assert station_id == "kitchen"
        assert color in ({"purple"} if effect == "timer" else self.cyan)
        if effect == "alice_speaking":
            assert seconds >= sat.ANSWER_S
            return Light(self.mouth)
        if effect == "alice_thinking":
            return Light(self.mind)
        if effect == "timer":
            return Light(self.bell)
        assert effect == "alice_listening" and seconds >= sat.PHRASE_S
        works = self.lights.pop(0) if self.lights else True
        if isinstance(works, Exception):
            self.ring.append("none")
            raise works
        self.lamp = Light(self.ring, works)
        return self.lamp

    def shows(self, *ring: str, speaking: bool = False, thinking: bool = False,
              bell: bool = False) -> None:
        """Exactly this happened to the ring since the last time, in this order."""
        did = (self.mouth if speaking else self.mind if thinking else self.bell if bell
               else self.ring)
        deadline = time.monotonic() + 5
        while len(did) < len(ring) and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        assert did == list(ring)
        did.clear()

    def speaks(self, sounds: int) -> None:
        """So many sounds have begun, and no more."""
        deadline = time.monotonic() + 5
        while len(self.played) < sounds and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(self.played) == sounds

    def falls_silent(self, sounds: int) -> None:
        """So many sounds were cut short, and none has ended by itself."""
        deadline = time.monotonic() + 5
        while len(self.silenced) < sounds and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.silenced == [True] * sounds

    def microphone(self, controller: Any, plan_id: str, expected: str, item: Any,
                   sink: Callable[[bytes], None], *, stop: Any) -> dict[str, Any]:
        assert (plan_id, expected) == ("plan", "digest")
        self.sessions.append((sink, stop))
        self.opened.release()
        assert stop.wait(10)
        return {"outcome": "complete", "reason": "stopped"}

    def detector(self) -> Detector:
        self.detectors.append(Detector(self.fires.pop(0) if self.fires else None))
        return self.detectors[-1]

    def named(self, pcm: bytes) -> bool:
        """The recognizer that is asked whether the detector was right."""
        self.asked.append(pcm)
        verdict = self.verdicts.pop(0) if self.verdicts else True
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    def recognized(self, pcm: bytes) -> str:
        self.commands += 1
        if isinstance(self.words, Exception):
            raise self.words
        return self.words

    def quick(self, pcm: bytes, hint: str = "") -> tuple[str, float]:
        """The small recognizer. With the hint it takes similar words for the name, too."""
        self.looks += 1
        words, at, last = [], 0, 0
        for level, sound in groupby(map(abs, array("h", pcm))):
            at += len(list(sound))
            if level in self.sounds:
                word = self.sounds[level]
                words.append("вега" if hint and word in {"телега", "века"} else word)
                last = at
        return " ".join(words), last / 16000

    def volume(self, controller: Any, station_id: str, order: str | float, relay: str, *,
               least: bool = False, word: str = "") -> dict[str, Any]:
        assert relay == "http://hub/webhook"
        before, step = self.level, {"louder": 1, "quieter": -1}
        self.level = before + step[order] if isinstance(order, str) else (
            max(before, order) if least else order)
        self.orders.append((station_id, order, *filter(None, [word])))
        return {"outcome": "applied", "before": before, "now": self.level}

    def say(self, controller: Any, station_id: str, order: str, relay: str) -> dict[str, Any]:
        self.orders.append((station_id, order, relay))
        self.music.append(order)
        if order in {"next", "дальше некуда"}:
            raise SafetyError("synthetic")
        return {"outcome": "sent"}

    def obeys(self, *orders: tuple[Any, ...]) -> None:
        """Exactly these orders reach the station, in this order."""
        deadline = time.monotonic() + 5
        while len(self.orders) < len(orders) and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        assert self.orders == list(orders)
        self.orders.clear()


@pytest.fixture
def room(monkeypatch: Any) -> Room:
    room = Room()

    monkeypatch.setattr(sat.iop, "_permitted", lambda controller, station, models: None)
    monkeypatch.setattr(sat.ws, "preview", lambda controller, station_id, item: {
        "plan_id": "plan", "expected_sha256": "digest"})
    monkeypatch.setattr(sat.ws, "apply", room.microphone)
    monkeypatch.setattr(sat.vi, "ready", room.light)
    monkeypatch.setattr(sat.station_commands, "volume", room.volume)
    monkeypatch.setattr(sat.station_commands, "say", room.say)
    monkeypatch.setattr(sat.station_commands, "ask", room.ask)
    monkeypatch.setattr(sat.station_commands, "music", room.pause)
    monkeypatch.setattr(sat.station_commands, "interrupt", room.interrupt)
    monkeypatch.setattr(sat, "LINK_S", 60)
    monkeypatch.setattr(sat.internet, "reached", lambda *hosts: room.reached)
    return room


def voice(text: str) -> Iterator[tuple[int, bytes]]:
    """A slow voice of the home, whose sound is as long as its text."""
    time.sleep(0.3)
    yield 16000, tone(len(text) * 10, 1000)


@pytest.fixture
def device(room: Room, tmp_path: Path, request: Any) -> Iterator[sat.Satellite]:
    sat.Satellite.calls.clear()  # Who was called in the last test.
    controller = SimpleNamespace(station=lambda station_id: SimpleNamespace(
        id="kitchen", model="station-mini3"))
    device = sat.Satellite(("localhost", 0), controller,  # type: ignore[arg-type]
                           "kitchen", b"client", room, room.detector, room.named,
                           room.recognized, room.quick, voice, (CHIME[0], bytes(CHIME[1])),
                           tmp_path, "http://hub/webhook",
                           lights=getattr(request, "param", None))
    device.asker = AtOnce()
    device.start()
    yield device
    device.stop()
    device.join()
    assert room.closed


@pytest.fixture
def hub(device: sat.Satellite) -> Iterator[Hub]:
    hub = Hub(device.server_address[1])
    yield hub
    hub.close()


def tone(milliseconds: int, level: int, rate: int = 16000) -> bytes:
    return array("h", [level, -level] * (rate * milliseconds // 2000)).tobytes()


CHIME = 44100, bytearray(tone(300, 3000, 44100))  # What rings.


def spoken(heard: Callable[[bytes], None], *sounds: tuple[int, int]) -> None:
    """These, in the pieces that a room sounds them in: milliseconds and level."""
    for milliseconds, level in sounds:
        for _ in range(milliseconds // 10):
            heard(tone(10, level))


def aloud(heard: Callable[[bytes], None], *sounds: tuple[int, int]) -> None:
    """The same as fast as in a real room, for the small recognizer to listen meanwhile."""
    for milliseconds, level in sounds:
        for _ in range(milliseconds // 10):
            heard(tone(10, level))
            time.sleep(0.01)


def listening(room: Room, hub: Hub) -> tuple[Callable[[bytes], None], Any]:
    hub.send("run-satellite")
    assert room.opened.acquire(timeout=5), "the microphone was not opened"
    return room.sessions[-1]


def test_each_station_introduces_itself_and_answers_pings(hub: Hub) -> None:
    hub.send("describe")
    kind, data, _ = hub.read()
    assert kind == "info" and data["satellite"]["name"] == "kitchen"
    assert data["satellite"]["installed"] is True
    assert set(data["satellite"]) >= {"attribution", "description", "version"}  # All required.
    assert hub.quiet()


def test_microphone_is_open_only_for_a_connected_unmuted_hub(room: Room, hub: Hub) -> None:
    hub.send("describe")
    hub.read()
    time.sleep(0.7)
    assert room.sessions == []  # Asking for the description opens nothing.
    _, stop = listening(room, hub)
    assert not stop.is_set()
    hub.send("pause-satellite")  # Muted in Home Assistant.
    assert stop.wait(5)
    _, stop = listening(room, hub)
    hub.close()
    assert stop.wait(5)


def test_a_mute_undone_at_once_opens_the_microphone_again(room: Room, hub: Hub) -> None:
    # Home Assistant then never notices its own mute: no new `run-satellite`, only more pings.
    _, stop = listening(room, hub)
    hub.send("pause-satellite")
    assert stop.wait(5)
    stranger = Hub(hub.socket.getpeername()[1])
    assert all(stranger.quiet() for _ in range(3))  # Nobody else's pings undo a mute.
    stranger.close()
    assert hub.quiet()  # One ping may already be on its way at a real mute.
    assert not room.opened.acquire(timeout=0.8)
    assert hub.quiet()
    assert room.opened.acquire(timeout=5) and not room.sessions[-1][1].is_set()


def test_a_hub_back_before_the_microphone_has_closed_does_not_wait_for_a_retry(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    cleaned = threading.Event()

    def microphone(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = room.microphone(*args, **kwargs)
        assert cleaned.wait(5)  # The client is still being removed from the station.
        return result

    monkeypatch.setattr(sat.ws, "apply", microphone)
    _, stop = listening(room, hub)
    hub.send("pause-satellite")
    assert stop.wait(5)
    hub.send("run-satellite")
    assert hub.quiet()
    cleaned.set()
    assert room.opened.acquire(timeout=5)


def test_a_muted_hub_may_be_silent_and_its_timer_still_rings(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat._Connection, "timeout", 1.5)
    quick = Hub(hub.socket.getpeername()[1])
    _, stop = listening(room, quick)
    quick.send("pause-satellite")
    time.sleep(2)  # No pings while muted.
    due(device)
    assert quick.quiet()
    for _ in range(50):
        if room.played:
            break
        time.sleep(0.1)
    assert room.played
    device.alarms.hush("over")
    _, stop = listening(room, quick)
    assert stop.wait(5)  # Not muted and silent: gone, so its microphone is closed.
    quick.close()


def test_while_the_hub_begins_anew_she_goes_on_hearing_without_it(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    device.claude = claude = Claude(  # type: ignore[assignment]
        {"почему темно": ["Ночь."]}, {"темно": ["включи свет"]})
    device.recognized = lambda pcm: device.quick(pcm)[0]
    room.sounds = {1000: "вега", 800: "поставь таймер на час", 700: "почему темно", 600: "темно",
                   500: "как меня зовут"}
    listening(room, hub)
    room.reached = False  # At its address nothing answers any more.
    hub.send("pause-satellite")  # It says so when it ends, too.
    hub.close()
    assert room.opened.acquire(timeout=5)  # Closed, and open again at once.
    heard, stop = room.sessions[-1]

    def says(level: int) -> None:
        device.close_detector()
        room.fires.append(1000)
        spoken(heard, (900, 1000))
        aloud(heard, (240, 1000), (900, level), (900, 100))

    says(800)  # Her own work.
    room.speaks(1)
    assert len(device.alarms.due) == 1 and claude.judged == []
    device.alarms.change(set(device.alarms.due), {})
    says(700)  # What others know.
    room.speaks(2)
    assert len(room.played[1][1]) == len("Ночь.") * 320
    says(600)  # And what only the hub can do.
    room.speaks(3)
    assert len(room.played[2][1]) == len(sat.AWAY) * 320
    device.claude = None
    says(500)
    room.speaks(4)
    assert len(room.played[3][1]) == len(sat.AWAY) * 320
    assert device.free.is_set() and device.away and device.carry("включи свет") is False
    device.prompted = "asr"  # She has asked something.
    device.replies = replies = sat.queue.SimpleQueue()
    device.leisure = 1
    aloud(heard, (300, 100), (600, 600), (900, 100))
    assert replies.get(timeout=5)[0] == "темно"
    device.replies, device.prompted = None, ""
    back = Hub(device.server_address[1])
    back.send("run-satellite")
    assert back.quiet() and not device.away
    assert not stop.is_set() and len(room.sessions) == 2  # The microphone has stayed open.
    says(500)
    while (event := back.read())[0] != "audio-stop":
        assert event[0] in {"detection", "run-pipeline", "audio-chunk"}
    back.close()


@pytest.mark.parametrize("said, told", [
    ("который час", "18:05."), ("сколько сейчас времени", "18:05."), ("время", "18:05."),
    ("сколько времени варить яйца", None), ("какое время года", None),
    ("сколько осталось времени", None),
    ("какое сегодня число", "Сегодня четверг, 31 декабря."),
    ("какой сегодня день недели", "Сегодня четверг, 31 декабря."),
    ("какой день был вчера", None)])
def test_the_time_and_the_date_are_known_without_a_hub(
    room: Room, device: sat.Satellite, said: str, told: str | None,
) -> None:
    assert sat._clock(said, datetime(2026, 12, 31, 18, 5)) == told
    if said == "который час":
        words: sat.Future[str] = sat.Future()
        words.set_result("Который час?")
        sat._Nobody(device).heard(words)
        room.speaks(1)
        assert len(room.played[0][1]) == len("18:05.") * 320


def test_without_the_hub_a_mini_1_still_types_what_alice_is_to_do(
    room: Room, device: sat.Satellite,
) -> None:
    device.refers, device.model, device.hub = True, "station-mini", sat._Nobody(device)
    room.written = {"включи свет": "Включаю свет."}
    device.refer("включи свет", sat.AWAY, device.hush, True)
    room.speaks(1)
    assert len(room.played[0][1]) == len("Включаю свет.") * 320
    device.refer("выключи свет", sat.AWAY, device.hush, True)  # That she does without a word.
    room.obeys(("kitchen", "включи свет", ""), ("kitchen", "выключи свет", ""))
    assert len(room.played) == 1


def test_a_hub_that_has_muted_her_or_does_not_come_back_for_her_leaves_her_deaf(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "GOES_S", 0.2)
    _, stop = listening(room, hub)
    hub.send("pause-satellite")  # It stays when it mutes her,
    assert stop.wait(5)
    room.reached = False
    time.sleep(0.4)
    hub.send("pause-satellite")  # says so once more when it ends itself,
    hub.close()  # and then it goes.
    assert soon(lambda: device.hub is None)
    assert not room.opened.acquire(timeout=1.5)
    room.reached = True  # She was taken out of it: it is still there.
    again = Hub(device.server_address[1])
    _, stop = listening(room, again)
    again.close()
    assert stop.wait(5) and not room.opened.acquire(timeout=1.5)
    monkeypatch.setattr(sat, "BACK_S", 1)
    room.reached = False
    again = Hub(device.server_address[1])
    listening(room, again)
    again.close()
    assert room.opened.acquire(timeout=5)  # Now it was away,
    _, stop = room.sessions[-1]
    room.reached = True  # and is there again, but not for her.
    assert stop.wait(5) and device.hub is None


def test_only_the_phrase_after_the_name_goes_to_the_hub(room: Room, hub: Hub) -> None:
    room.fires = [1000]
    heard, _ = listening(room, hub)
    heard(tone(900, 1000))
    assert hub.quiet()  # Nothing leaves before the name.
    heard(tone(100, 1000) + tone(50, 500))
    assert room.asked == []  # The small recognizer may hear it at any moment.
    heard(tone(150, 500))
    assert room.asked == [tone(850, 1000) + tone(200, 500)]  # A second and what is new.
    assert hub.quiet()  # Where the command begins is known a little later.
    heard(tone(700, 500))
    assert len(room.asked) == 1
    assert hub.read()[:2] == ("detection", {"name": "вега"})
    kind, data, _ = hub.read()
    assert kind == "run-pipeline"
    assert (data["start_stage"], data["end_stage"]) == ("asr", "tts")
    kind, data, first = hub.read()
    assert kind == "audio-chunk"
    assert (data["rate"], data["width"], data["channels"]) == (16000, 2, 1)
    # 100 ms before the detection on: the name has ended, a command in one breath is whole.
    assert first == tone(100, 1000) + tone(900, 500)
    heard(tone(100, 300))
    assert hub.read()[2] == tone(100, 300)
    hub.send("voice-stopped", {"timestamp": 1})
    assert hub.quiet()
    heard(tone(200, 500))
    assert hub.quiet()  # The phrase has ended: the room is private again.


def test_the_ring_glows_only_while_a_phrase_is_heard(room: Room, hub: Hub) -> None:
    room.fires, room.sounds = [100], {500: "вега"}
    heard, stop = listening(room, hub)
    room.shows()  # Nothing on the station before its microphone gives sound.
    heard(tone(90, 500))
    room.shows("ready")  # It takes a second to start, so it waits for the name.
    heard(tone(20, 500))
    room.shows("on")  # The moment the name is known, not when the phrase is sent.
    assert hub.quiet()
    heard(tone(1000, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    room.shows()
    hub.send("voice-stopped", {"timestamp": 1})
    room.shows("again")  # Dark, and ready for the next name without a new session.
    hub.send("transcript", {"text": "synthetic"})
    room.shows()
    hub.send("pause-satellite")
    assert stop.wait(5)
    room.shows("dark")


@pytest.mark.parametrize("then", ["an answer", "nothing understood", "a failure of the station",
                                  "her name", "a command", "a question of time"])
def test_the_ring_shows_that_she_thinks_until_she_answers(
    room: Room, device: sat.Satellite, hub: Hub, then: str,
) -> None:
    room.shows("ready", thinking=True)
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    room.shows(thinking=True)  # She still listens.
    hub.send("voice-stopped", {"timestamp": 1})
    room.shows("on", thinking=True)
    room.shows("ready", "on", "again")
    if then == "nothing understood":
        hub.send("error", {"code": "stt-no-text-recognized", "text": "synthetic"})
    elif then == "her name":
        device.detector = room.detector
        room.detectors[-1].at = room.detectors[-1].audio_ms + 100
        said(heard)
        assert device.known or device.asking
    elif then == "a command":
        hub.send("transcript", {"text": "громкость пять"})
        room.obeys(("kitchen", 5))
    elif then == "a question of time":  # Answered by this program itself.
        hub.send("transcript", {"text": "какие будильники стоят"})
        while hub.read()[1] != sat.NOTHING:
            pass
        hub.send("error", {"code": "validation-error", "text": "synthetic"})  # To that.
        room.shows(thinking=True)
        room.speaks(1)
    else:
        room.outcome = "off" if then == "a failure of the station" else "applied"
        reply(hub, tone(400, 8000, 22050))
    room.shows("again", thinking=True)


@pytest.mark.parametrize(("after", "ends"), [
    ("silence", 5200), ("a rustle", 6200), ("noise", 6200), ("a short word", 6200),
    ("speech", None)])
def test_called_but_asked_for_nothing_it_goes_back_to_sleep(
    room: Room, device: sat.Satellite, hub: Hub, after: str, ends: int | None,
) -> None:
    def until(text: str) -> list[Any]:
        hub.send("ping", {"text": text})
        events = []
        while (event := hub.read())[1] != {"text": text}:
            events.append(event[1] if event[0] == "run-pipeline" else event[0])
        return events

    room.fires, room.sounds, asking, events = [1000], {1000: "вега"}, [], []
    heard, _ = listening(room, hub)
    sound = {"silence": 100, "a rustle": 250}.get(after, 500)
    # The name and its echo, 4.6 s of silence, that sound for a moment or without an end.
    for level in [1000] * 115 + [100] * 460 + [sound] * 5 + (
            [sound if after == "noise" else 100] * 300):
        heard(tone(10, level))
        asking.append(device.asking)
        if asking.count(True) == 1 and asking[-1]:  # As a rule the light has seconds to follow.
            room.shows("ready", "on")
        if after == "speech" and len(asking) == 630:  # The hub is slow to notice it.
            hub.send("voice-started", {"timestamp": 1})
            events += until("noticed")
    events += until("end")
    asked = asking[asking.index(True):]
    slept = 10 * (asking.index(True) + asked.index(False) + 1) if False in asked else None
    assert slept == (ends and 1000 + ends)  # Counted from the moment the ring lit.
    assert room.asked == []
    room.shows(*(["again"] if ends else []))
    # Finished, the hub would answer the last sound of the name: that run is cancelled.
    cancelled = {"start_stage": "tts", "end_stage": "tts"}
    last = {"speech": "audio-chunk", "a short word": "audio-stop"}.get(after, cancelled)
    assert events[0] == "detection" and events[-1] == last
    assert events.count("audio-stop") + events.count(cancelled) == (1 if ends else 0)


def said(heard: Callable[[bytes], None], *sounds: tuple[int, int]) -> None:
    """The name, 0.3 s of silence, then these: milliseconds and level."""
    for milliseconds, level in ((1150, 1000), (300, 100), *sounds):
        for _ in range(milliseconds // 10):
            heard(tone(10, level))


def called(room: Room, hub: Hub, *sounds: tuple[int, int]) -> Callable[[bytes], None]:
    """Her name, and then these as fast as in a real room, for the small recognizer to hear."""
    heard, _ = listening(room, hub)
    spoken(heard, (900, 1000))
    aloud(heard, (240, 1000), *sounds)
    return heard


@pytest.mark.parametrize("pause", [0, 700])  # In one breath with the name, or later.
def test_a_short_command_is_carried_out_as_soon_as_it_ends(
    room: Room, device: sat.Satellite, hub: Hub, pause: int,
) -> None:
    # The small recognizer has not understood it.
    room.fires, room.sounds, looks = [1000], {1000: "вега", 800: "павза пожалуйста"}, []

    def recognized(pcm: bytes) -> str:
        looks.append(pcm)
        assert tone(300, 1000) not in pcm  # At most the end of the name.
        return "Га, пауза, пожалуйста." if tone(400, 800) in pcm else ""  # Only the whole word.

    device.recognized = recognized
    called(room, hub, (pause, 100), (800, 800), (500, 100))
    room.obeys(("kitchen", "pause", "http://hub/webhook"))
    assert not device.asking and len(looks) == 1
    hub.send("ping", {"text": "end"})
    events = []
    while (event := hub.read())[0] != "pong":
        events.append(event[1] if event[0] == "run-pipeline" else event[0])
    assert events[-1] == {"start_stage": "tts", "end_stage": "tts"}  # The hub forgets it.
    # It had just noticed the end as well: the command is not carried out twice.
    hub.send("transcript", {"text": "пауза"})
    assert hub.quiet() and room.orders == []


def test_a_command_that_the_hub_hears_at_the_same_moment_is_carried_out_once(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    room.fires, room.sounds, room.words = [1000], {800: "слово"}, "пауза"
    own = device.own

    def meanwhile(words: str) -> Any:
        monkeypatch.setattr(device, "own", own)
        hub.send("transcript", {"text": "пауза"})
        hub.send("ping", {"text": "end"})
        while hub.read()[0] != "pong":
            pass
        return own(words)

    monkeypatch.setattr(device, "own", meanwhile)
    called(room, hub, (800, 800), (500, 100))
    room.obeys(("kitchen", "pause", "http://hub/webhook"))
    time.sleep(0.2)
    assert room.orders == []


def silence_before_its_end(device: sat.Satellite, hub: Hub, level: int) -> int:
    """How many milliseconds of the room the hub got between such a sound and the end."""
    sent = bytearray()
    while (event := hub.read())[0] != "audio-stop":
        sent += event[2]
    assert not device.asking
    return (len(sent) - sent.rindex(tone(10, level)) - 320) // 32


@pytest.mark.parametrize("words, waits", [
    ("поставь громкость", 1200), ("покажи список покупок", 600),
    ("Какая завтра погода", 600), ("включи свет на", 1200)])
def test_a_request_is_over_soon_after_its_last_word(
    room: Room, device: sat.Satellite, hub: Hub, words: str, waits: int,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 800: words}
    device.recognized = lambda pcm: device.quick(pcm)[0] + "."
    called(room, hub, (300, 100), (700, 800), (1500, 100))
    # The small recognizer is asked every 0.1 s, and the hub hears it a moment later.
    assert waits - 64 <= silence_before_its_end(device, hub, 800) <= waits + 250
    room.shows("ready", "on", "again")


@pytest.mark.parametrize("why, words, waits", [
    ("chatting", "там холодно", 1200), ("chatting", "ну потому что", 1800),
    ("dictates", "хорошо", 1200)])  # «Хорошо, ждём» is to be sent as a whole.
def test_whoever_talks_has_time_to_think(
    room: Room, device: sat.Satellite, hub: Hub, why: str, words: str, waits: int,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 800: words}
    setattr(device, why, True)
    device.recognized = lambda pcm: device.quick(pcm)[0]
    called(room, hub, (300, 100), (700, 800), (2100, 100))
    assert waits - 64 <= silence_before_its_end(device, hub, 800) <= waits + 250


def test_only_what_is_to_be_set_waits_for_the_rest() -> None:
    for words in ("поставь новый таймер", "Таймер.", "добавь в список покупок", "измени громкость",
                  "перенеси будильник", "разбуди меня", "выключи свет в", "передай Маше",
                  "напомни Маше", "напомни завтра", "напомни", "сколько будет", "кто",
                  "Сколько будет семью?", "сколько будет двести пятьдесят", "да и", "скажи",
                  "сколько будет сто разделить", "сколько будет двадцать процентов"):
        assert sat.GOES_ON.search(words), words
    for words in ("отмени таймер", "продолжи таймер", "какая громкость", "выключи будильник",
                  "добавь молоко в список покупок", "Прочитай список покупок.",
                  "передай Маше привет", "напомни завтра позвонить маме",
                  "сколько будет семью восемь", "сколько будет два плюс два", "скажи кто",
                  "сколько будет сто евро в динарах", "яркость двадцать процентов",
                  "Да, поставь.", "Если в спальне станет холодно, скажи."):
        assert not sat.GOES_ON.search(words), words


def test_a_request_goes_on_after_a_pause_and_ends_only_where_it_is_quiet(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires = [1000]
    room.sounds = {1000: "вега", 800: "включи свет на", 900: "кухне и в спальне"}
    device.recognized = lambda pcm: device.quick(pcm)[0]
    heard = called(room, hub, (700, 800), (900, 100), (500, 900), (300, 10),
                   (900, 700))  # Something as loud as she was called: a word not understood.
    assert device.asking
    aloud(heard, (500, 10))
    assert 1200 - 64 <= silence_before_its_end(device, hub, 900) <= 1650


def test_a_request_goes_on_while_its_last_words_are_said_more_quietly(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.sounds = [2500], {1000: "вега", 800: "какая завтра погода"}
    device.recognized = lambda pcm: device.quick(pcm)[0] + " в" * (pcm.count(tone(10, 450)) // 20)
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), (900, 1000))
    aloud(heard, (240, 1000), (300, 100), (700, 800), (800, 450))
    assert device.asking  # The small recognizer does not hear that somebody goes on.
    aloud(heard, (500, 100))
    assert 800 <= silence_before_its_end(device, hub, 800) <= 1200 + 250


def test_a_request_ends_in_a_noise_that_is_as_loud_as_a_voice(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.sounds, looks = [1000], {1000: "вега", 800: "какая завтра погода"}, []

    def recognized(pcm: bytes) -> str:
        looks.append(pcm)
        return "Какая завтра погода?"

    device.recognized = recognized
    called(room, hub, (300, 600), (700, 800), (1500, 600))  # A television, or a hood.
    assert silence_before_its_end(device, hub, 800) <= 1000
    assert len(looks) == 2 and len(looks[1]) > len(looks[0])  # There are no words in it.


@pytest.mark.parametrize("left, numbers", [(1.3, 1), (-5, 0)])  # Too late, she only wishes well.
def test_the_last_seconds_are_counted_on_time(
    room: Room, device: sat.Satellite, monkeypatch: Any, left: float, numbers: int,
) -> None:
    said, began, end = list[str](), list[float](), sat.Answer.end

    def synthesized(text: str) -> list[tuple[int, bytes]]:
        said.append(text)
        return [(8000, tone(300, 1000, 8000))]

    def ends(answer: sat.Answer) -> None:
        began.append(time.time())
        end(answer)

    device.synthesized = synthesized
    monkeypatch.setattr(sat.Answer, "end", ends)
    until = time.time() + left
    assert device.reminders.count and device.reminders.count(until)
    assert said == [*countdown.COUNT, countdown.WISH]
    assert room.loud[0][0] == loudness.least("station-mini3", 0)
    ((rate, pcm),) = room.played
    assert (rate, len(pcm)) == (8000, 2 * (8000 * numbers + 2400))
    assert left < 0 or 0 <= began[0] - (until - numbers) < 0.2


def test_a_countdown_begins_with_a_word_and_is_the_same_everywhere(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    said, begins = list[str](), dict[str, float]()

    def count(name: str, until: float, then: str, hush: Any, made: Any) -> bool:
        assert then == countdown.GO and made[0] == 8000 and len(made[1]) == 11
        begins[name] = until
        return True

    def synthesized(text: str) -> list[tuple[int, bytes]]:
        said.append(text)
        return [(8000, tone(300, 1000, 8000))]

    device.synthesized = sat.once(synthesized)
    monkeypatch.setattr(device, "count", partial(count, "here"))
    other = SimpleNamespace(count=partial(count, "there"), hush=threading.Event(),
                            peace=SimpleNamespace(until=0))
    monkeypatch.setitem(device.home, "here", device)
    monkeypatch.setitem(device.home, "there", other)
    asked = time.time()
    for _ in range(2):
        assert device.counted(countdown.NOW, True, device.hush) == ""
    assert begins["here"] == begins["there"] and 11 < begins["here"] - asked < 14
    assert said == [countdown.READY, *countdown.COUNT, countdown.GO]  # All that only once.
    assert soon(lambda: len(room.played) == 2)


def test_a_short_sentence_is_made_only_once(monkeypatch: Any) -> None:
    asked: list[str] = []

    def made(text: str) -> Iterator[tuple[int, bytes]]:
        asked.append(text)
        yield 8000, text.encode()
        if text == "обрыв":
            raise OSError
        yield 8000, b"!!"

    said, long = sat.once(made), "а" * (sat.SHORT + 1)
    monkeypatch.setattr(sat, "SENTENCES", 2)
    for text in ("раз", "раз", long, long, "два", "раз", "три", "раз", "два"):
        assert list(said(text)) == [(8000, text.encode()), (8000, b"!!")]
    assert asked == ["раз", long, long, "два", "три", "два"]  # That one was forgotten.
    for _ in range(2):
        with pytest.raises(OSError):
            list(said("обрыв"))
    next(said("четыре"))  # Somebody silenced her.
    assert asked[-3:] == ["обрыв", "обрыв", "четыре"] and list(said("четыре"))
    assert asked[-1] == "четыре" and len(asked) == 10


def test_the_next_voice_speaks_while_the_first_does_not_answer(capfd: Any) -> None:
    def broken(text: str) -> Iterator[tuple[int, bytes]]:
        if text == "обрыв":
            yield 8000, b"!"
        raise ConnectionRefusedError

    other = [(22050, b"??")]
    said = sat.spoken_by(broken, lambda text: other)
    assert list(said("раз")) == other
    with pytest.raises(OSError):  # Nobody says a sentence twice, nor on with another voice.
        list(said("обрыв"))
    with pytest.raises(OSError):
        list(sat.spoken_by(broken)("раз"))
    assert list(sat.spoken_by(lambda text: other, broken)("раз")) == other
    assert capfd.readouterr().err.count('"no voice", "error": "ConnectionRefusedError"') == 3


def test_the_small_recognizer_writes_while_the_large_one_does_not_answer(capfd: Any) -> None:
    def recognized(pcm: bytes) -> str:
        if pcm == b"later":
            raise TimeoutError
        return "Включи свет."

    said = sat.heard_by(recognized, lambda pcm: (f"{len(pcm)} букв", 0.0))
    assert said(b"now") == "Включи свет." and capfd.readouterr().err == ""
    assert said(b"later") == "5 букв" and "TimeoutError" in capfd.readouterr().err


@pytest.mark.parametrize("words", ["включи свет", ""])
def test_a_recognizer_that_writes_nothing_is_asked_once_more(words: str) -> None:
    asked: list[bytes] = []

    def recognized(pcm: bytes) -> str:
        asked.append(pcm)
        return words * (len(asked) > 1)

    room, phrase = tone(500, 100), tone(700, 900) + tone(300, 100)
    assert sat.written(recognized, room + phrase) == words
    assert asked == [room + phrase, loudness.clear(room + phrase)]
    assert sat.written(recognized, room) == words and len(asked) == 3  # There was only the room.


@pytest.mark.parametrize("heard, said", [
    ("Напиши Саше в Telegram, что дверь открыта.", "Напиши Саше в телеграм, что дверь открыта."),
    ("Что написали в Telegram'е?", "Что написали в телеграме?"),
    ("Скажи, когда printer закончит.", "Скажи, когда принтер закончит."),
    ("Разбуди меня под jazz.", "Разбуди меня под джаз."),
    ("Включи Retro FM.", "Включи Retro FM."),
    # Nor are these words.
    ("Полвосьмова.", "полвосьмого."), ("В палвосьмова.", "В полвосьмого."),
    ("Включи лежат в ящике.", "ключи лежат в ящике."), ("Включи в зале.", "Включи в зале.")])
def test_what_the_recognizer_writes_as_its_maker_does_is_russian_here(
        heard: str, said: str) -> None:
    assert sat.written(lambda pcm: heard, tone(700, 900)) == said


@pytest.mark.parametrize("said, more, lasts, does", [
    ("сделай тише", " везде", 400, "сделай тише везде"), ("сделай тише", "", 0, "тише"),
    ("выключи музыку", " в спальне", 700, "выключи музыку в спальне"),
    ("громче", "", 0, "громче"), ("стоп", "", 0, "стоп")])
def test_a_command_waits_for_what_follows_it_without_a_pause(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, said: str, more: str,
    lasts: int, does: str,
) -> None:
    did: list[str] = []
    room.fires, room.sounds, quick = [2500], {1000: "вега", 800: said}, device.quick

    def noticed(pcm: bytes, hint: str = "") -> tuple[str, float]:
        words, last = quick(pcm, hint)  # It never hears the rest,
        return words, last - 0.4 * (said in words)  # and tells where a word begins.

    def do(hub: Any, said: str) -> bool:
        did.append(said)
        return True

    device.quick = noticed
    device.recognized = lambda pcm: said + more * (tone(lasts - 50, 500) in pcm)
    monkeypatch.setattr(device, "do", do)
    monkeypatch.setattr(device, "own", did.append)
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), (900, 1000))
    aloud(heard, (240, 1000), (300, 100), (500, 800), (lasts, 500), (300, 100))
    late = did.copy()
    aloud(heard, (600, 100))
    assert did in ([said + more], [does]) and (late or more)


@pytest.mark.parametrize("lasts, questions", [(150, 1), (600, 2)])
def test_a_last_word_is_heard_to_its_end(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, lasts: int, questions: int,
) -> None:
    asked, did, quick = list[str](), list[str](), device.quick
    room.fires, room.sounds = [2500], {1000: "вега", 800: "отмени"}

    def recognized(pcm: bytes) -> str:
        asked.append("отмени таймер" if tone(lasts - 50, 500) in pcm else "отмени та")
        return asked[-1]

    def do(hub: Any, said: str) -> bool:
        did.append(said)
        return True

    device.quick = lambda pcm, hint="": (  # It places a word where that begins.
        words := quick(pcm, hint), (words[0], words[1] - 0.3 * ("отмени" in words[0])))[1]
    device.recognized = recognized
    monkeypatch.setattr(device, "do", do)
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), (900, 1000))
    aloud(heard, (240, 1000), (300, 100), (400, 800), (lasts, 500), (900, 100))
    assert did == ["отмени таймер"] and len(asked) == questions


@pytest.mark.parametrize("words, at, did", [
    ("вега ещё", 0.04, ["ещё"]), ("слушай вега", -0.4, []), ("вегас", 0.04, []),
])
def test_the_small_recognizer_notices_a_short_word_only_with_her_name_before_it(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, words: str, at: float,
    did: list[str],
) -> None:
    room.fires, done, asked = [2500], list[str](), list[bytes]()
    device.quick = lambda pcm, hint="": (words, 0.6 + at) if tone(500, 1000) in pcm else ("", 0.0)
    device.recognized = lambda pcm: str(asked.append(pcm) or "ещё")
    monkeypatch.setattr(device, "do", lambda hub, said: bool(done.append(said)) or True)
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), (900, 1000))
    aloud(heard, (240, 1000), (300, 700), (1000, 100))
    assert done == did and bool(asked) == bool(did) and device.asking != bool(did)


@pytest.mark.parametrize("cut, whole, rest", [
    ("какая высота урез", "какая высота эвереста", [(620, 500), (250, 250)]),
    ("включи шум дождя до", "включи шум дождя до одиннадцати", [(150, 100), (250, 250)])])
def test_a_last_word_that_was_cut_is_asked_for_once_more(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, cut: str, whole: str,
    rest: list[tuple[int, int]],
) -> None:
    did, asked = list[str](), list[int]()
    room.fires, room.sounds = [2500], {1000: "вега", 800: cut.rpartition(" ")[0]}

    def recognized(pcm: bytes) -> str:
        asked.append(len(pcm))
        return whole if tone(200, 250) in pcm else cut

    device.recognized = recognized
    monkeypatch.setattr(device, "do", lambda hub, said: bool(did.append(said)) or True)
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), (900, 1000))
    aloud(heard, (240, 1000), (300, 100), (300, 800), *rest, (1600, 100))
    assert did == [whole] and len(asked) == 2


@pytest.mark.parametrize("level, asked", [(150, 0), (800, 2)])  # Once more: see `written`.
def test_the_noise_of_a_room_is_no_request_whatever_the_small_recognizer_makes_of_it(
    room: Room, device: sat.Satellite, hub: Hub, level: int, asked: int,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", level: "давай"}
    heard = called(room, hub, (700, 100), (300, level), (1000, 100))
    # Much quieter than she was called it is not worth a question.
    assert device.asking and room.commands == asked
    spoken(heard, (4500, 100))
    assert not device.asking and room.orders == []


@pytest.mark.parametrize("words", ["включи свет", OSError("synthetic")])
def test_anything_longer_is_left_to_the_hub_that_hears_all_of_it(
    room: Room, device: sat.Satellite, hub: Hub, words: str | Exception,
) -> None:
    room.fires, room.words, room.sounds = [1000], words, {800: "слово"}
    heard = called(room, hub, (400, 800), (450, 100), (400, 800), (450, 100))
    assert device.asking and device.alarms.due == {} and room.orders == []
    assert room.commands == 2  # Once for each pause,
    aloud(heard, (400, 100))
    assert not device.asking
    time.sleep(0.2)
    assert room.commands == 2 + isinstance(words, OSError)  # and once more if that failed.
    hub.send("transcript", {"text": "тише"})
    while hub.read()[1] != {"start_stage": "tts", "end_stage": "tts"}:
        pass
    room.obeys(("kitchen", "quieter"))


def test_the_hub_never_hears_of_what_is_done_here(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires = [1000]
    room.sounds = {1000: "вега", 800: "поставь таймер", 900: "на пять минут"}
    device.recognized = lambda pcm: device.quick(pcm)[0]
    called(room, hub, (400, 800), (400, 900), (900, 100))
    while (event := hub.read())[1] != sat.NOTHING:
        assert event[0] in {"detection", "run-pipeline", "audio-chunk"}  # It would set one, too.
    assert hub.quiet() and not device.text.done()
    room.speaks(1)
    assert device.script == {"поставила", "таймер", "на", "пять", "минут"}
    (key,) = device.alarms.due
    assert key.startswith("timer ")
    hub.send("transcript", {"text": "поставь таймер на пять минут"})  # Nor does a late one count.
    assert hub.quiet() and len(device.alarms.due) == 1


def test_a_word_that_is_only_placed_later_is_not_asked_about_again(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.words, room.sounds = [1000], "Какое слово?", {1000: "вега", 800: "слово"}
    quick = device.quick

    def places(pcm: bytes, hint: str = "") -> tuple[str, float]:
        words, last = quick(pcm, hint)
        return words, last - 0.2 * (not room.commands)

    device.quick = places
    heard = called(room, hub, (300, 100), (400, 800), (450, 100))
    assert device.asking and room.commands == 1
    aloud(heard, (400, 100))
    assert not device.asking and room.commands == 1


class Recorder:
    """The hub's speech-to-text connection for one phrase, as Home Assistant 2026.12 opens it."""

    def __init__(self, scribe: sat.Scribe) -> None:
        self.hub = Hub(scribe.server_address[1])
        self.hub.send("transcribe", {"language": "ru"})
        self.hub.send("audio-start", {"rate": 16000, "width": 2, "channels": 1})

    def hears(self, pcm: bytes) -> None:
        for at in range(0, len(pcm), 320):  # 10 ms each.
            self.hub.send("audio-chunk", {"rate": 16000, "width": 2, "channels": 1},
                          pcm[at:at + 320])

    def writes(self) -> str:
        self.hub.socket.settimeout(5)
        kind, data, _ = self.hub.read()
        assert kind == "transcript"
        self.hub.close()
        return str(data["text"])


@pytest.fixture
def scribe(device: sat.Satellite) -> Iterator[sat.Scribe]:
    scribe = sat.Scribe(("localhost", 0), device.recognized, [device])
    threading.Thread(target=scribe.serve_forever, daemon=True).start()
    yield scribe
    scribe.shutdown()
    scribe.server_close()


@pytest.mark.parametrize("ends", ["here", "in the hub"])
def test_the_hub_gets_the_words_that_are_already_known_when_a_request_is_over(
    room: Room, device: sat.Satellite, hub: Hub, scribe: sat.Scribe, ends: str,
) -> None:
    device.asker = ThreadPoolExecutor(3)

    def recognized(pcm: bytes) -> str:
        time.sleep(0.2)  # Less than what is left of the last pause.
        return room.recognized(pcm)

    device.recognized = recognized
    room.fires = [1000]  # That is how it was written, too.
    room.words = f"{'Га,' if ends == 'here' else 'ga'} когда завтра восход?"
    room.sounds = {1000: "вега", 800: "когда завтра восход"} if ends == "here" else {}
    heard = called(room, hub, (300, 100), (700, 800), (300, 100))
    recorder = Recorder(scribe)
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    if ends == "in the hub":  # The small recognizer has not heard a word.
        recorder.hears(hub.read()[2])
        hub.send("voice-started", {"timestamp": 1})
        hub.send("voice-stopped", {"timestamp": 2})
        recorder.hub.send("audio-stop")
    else:
        aloud(heard, (600, 100))
        assert not device.asking
        while (event := hub.read())[0] != "audio-stop":
            recorder.hears(event[2])
    # Her name's last sound is not a word of it.
    assert recorder.writes() == "когда завтра восход?" and room.commands == 1


def test_what_no_station_has_heard_is_written_down_by_the_homes_recognizer(
    room: Room, device: sat.Satellite, scribe: sat.Scribe,
) -> None:
    hub = Hub(scribe.server_address[1])
    hub.send("describe")
    (service,) = hub.read()[1]["asr"]
    assert service["installed"] and service["models"][0]["languages"] == ["ru"]
    # The hub must not change the sound: a phrase is known by its first tenth of a second.
    assert not (service["prefers_auto_gain_enabled"] or service["prefers_noise_reduction_enabled"])
    hub.close()
    room.words = "Вегетарианские рецепты."
    device.head = bytes(3200)  # Silence is no mark of a phrase.
    recorder = Recorder(scribe)
    recorder.hears(bytes(3200) + tone(500, 700))
    recorder.hub.send("audio-stop")
    assert recorder.writes() == "Вегетарианские рецепты." and room.commands == 1
    room.words = OSError("synthetic")
    recorder = Recorder(scribe)
    recorder.hub.send("audio-stop")
    assert recorder.writes() == ""


def test_a_broken_light_never_costs_a_phrase(room: Room, hub: Hub, capfd: Any) -> None:
    room.lights = [SafetyError("player_busy"), SafetyError("player_busy"), False]
    room.fires = [100]
    heard, _ = listening(room, hub)
    heard(tone(1000, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    # None was ready, and the one prepared for this phrase had ended: replaced at once.
    room.shows("none", "none", "ready", "on", "dark", "ready", "on")
    room.lamp.works = False  # Its session is gone: that one is replaced too.
    hub.send("error", {"text": "synthetic", "code": "synthetic"})
    room.shows("again", "dark", "ready")
    room.detectors[-1].at = room.detectors[-1].audio_ms + 100
    heard(tone(1000, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    room.shows("on")
    assert "player_busy" in capfd.readouterr().err


def test_a_waiting_light_is_renewed_before_the_station_ends_it(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "RENEW_S", 0.3)
    monkeypatch.setattr(sat, "ALIVE_S", 0.05)
    room.lights = [False]
    heard, _ = listening(room, hub)
    heard(tone(100, 500))
    deadline = time.monotonic() + 5
    while len(room.ring) < 5 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert room.ring[:5] == ["ready", "renew", "dark", "ready", "renew"]


def test_at_night_a_dim_light_waits_but_none_goes_out_for_that(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "RENEW_S", 0.4)
    monkeypatch.setattr(sat, "ALIVE_S", 0.05)
    heard, _ = listening(room, hub)
    heard(tone(100, 500))
    room.shows("ready")
    device.asking = True
    device.light.put("on")
    room.shows("on")
    room.cyan = {"#002020"}
    monkeypatch.setattr(sat.Satellite, "asleep", True)
    room.shows("renew")
    device.light.put("off")
    room.shows("again")
    room.shows("dark", "ready")
    room.shows("renew")


def test_a_waiting_light_that_was_lost_is_replaced_before_anybody_calls(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "ALIVE_S", 0.05)
    heard, _ = listening(room, hub)
    heard(tone(100, 500))
    room.shows("ready")
    room.lights = [SafetyError("synthetic")] * 2  # Its station is away for a moment.
    monkeypatch.setattr(voice_player, "RETRY_S", 0.3)
    room.lamp.lost = True
    room.shows("dark", "none", "none")
    room.shows("ready")


def test_a_new_detector_does_not_put_off_the_lights_renewal(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "RENEW_S", 0.4)
    monkeypatch.setattr(sat, "ALIVE_S", 0.05)
    monkeypatch.setattr(sat.wl, "ROTATE_MS", 50)  # Every ten minutes in a real room.
    heard, _ = listening(room, hub)
    for _ in range(20):
        heard(tone(100, 500))
        time.sleep(0.05)
    assert len(room.detectors) > 5 and room.ring[:3] == ["ready", "renew", "renew"]


def test_a_slip_just_before_the_name_does_not_put_the_name_into_the_command(
    room: Room, hub: Hub,
) -> None:
    room.fires = [1000]
    heard, _ = listening(room, hub)
    heard(tone(900, 1000))
    # It proposes 1,000 ms already, but is much surer of what begins at 1,750 ms.
    room.detectors[-1].claims = [(960, 250), (1000, 50), (1090, 200), (1120, 20), (1750, 70),
                                 (1780, 60), (1810, 240), (1840, 240), (1870, 9)]
    heard(tone(850, 1000) + tone(150, 500))
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    assert hub.read()[2] == tone(100, 1000) + tone(150, 500)


def test_a_name_heard_at_once_after_a_slip_does_not_get_into_the_command_either(
    room: Room, hub: Hub,
) -> None:
    room.fires, room.verdicts = [1000], [False] * 4
    heard, _ = listening(room, hub)
    for _ in range(170):
        heard(tone(10, 1000))
    # The name comes just before the slip's own time is over, and the detector is not sure yet.
    room.detectors[-1].at = 1890
    room.detectors[-1].claims = [(1000, 50), (1090, 200), (1120, 20), (1890, 40), (1920, 150),
                                 (1950, 255), (1980, 255), (2010, 9)]
    for level in [1000] * 30 + [500] * 80:
        heard(tone(10, level))
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    assert hub.read()[2] == tone(180, 1000) + tone(790, 500)
    room.shows("ready", "on")


def test_a_name_said_while_the_hub_still_thinks_first_ends_that_run(
    room: Room, hub: Hub,
) -> None:
    # Home Assistant 2026.12 cancels a run only after the next has begun, and then drops the
    # sound of that one: the station would wait for its answer for good.
    asr, nothing = ({"start_stage": "asr", "end_stage": "tts"},
                    {"start_stage": "tts", "end_stage": "tts"})
    room.fires, ring = [100], ["ready"]
    heard, _ = listening(room, hub)
    for expected, ends in (([asr], "transcript"), ([nothing, asr], "error"),
                           ([asr], "audio-stop"), ([asr], "transcript")):
        sound = threading.Thread(target=lambda: [heard(tone(10, 500)) for _ in range(100)])
        sound.start()
        runs = []
        while (event := hub.read())[0] != "audio-chunk":
            if event[0] == "run-pipeline":
                runs.append(event[1])
                if event[1] == nothing:  # An error, but not of the phrase that is said now.
                    time.sleep(0.1)
                    hub.send("error", {"text": "synthetic", "code": "validation-error"})
        sound.join()
        assert runs == expected
        room.shows(*ring, "on")
        ring = ["again"]
        hub.send("voice-stopped", {"timestamp": 1})
        if ends == "audio-stop":
            reply(hub, tone(100, 100, 22050))
            assert hub.read()[0] == "played"
        else:
            hub.send(ends, {"text": "synthetic", "code": "synthetic"})
        assert hub.quiet()
        room.detectors[-1].at = room.detectors[-1].audio_ms + 100


def test_a_word_the_recognizer_does_not_confirm_stays_in_the_room(
    room: Room, hub: Hub, capfd: Any,
) -> None:
    down = [OSError(), BadStatusLine("?")]
    # «Коллега»; a recognizer that is down; a name that only the last, longer look finds.
    room.fires, room.verdicts = [100], [False] * 3 + down + [False] * 3 + [True]
    heard, _ = listening(room, hub)
    # Two quick looks and two long ones, for the last of which there is no sound yet; one that
    # fails is enough.
    for asked in (3, 5):
        for _ in range(50):
            heard(tone(20, 500))
        assert hub.quiet() and len(room.asked) == asked
        room.detectors[-1].at = room.detectors[-1].audio_ms + 100
    room.shows("ready")  # The ring stayed dark.
    for _ in range(50):
        heard(tone(20, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    room.shows("on")
    assert len(room.asked) == 9 and len(room.sessions) == 1  # The microphone stayed open.
    assert [len(pcm) // 32 for pcm in room.asked[5:]] == [1010, 1000, 2200, 1400]
    # The last look is taken again with less of what was said before the name.
    assert room.asked[-2].endswith(room.asked[-1])
    log = capfd.readouterr().err
    assert log.count("not confirmed") == 1 and log.count("recognizer unavailable") == 1
    wake = json.loads(log.splitlines()[-1])  # How long the name went unanswered.
    assert wake["event"] == "wake" and 900 <= wake["after_ms"] < 2000


@pytest.mark.parametrize("verdicts, confirmed", [
    ([False] * 4, False), ([False, True], True), ([OSError()] * 2, False)])
def test_the_ring_lights_for_a_guess_and_goes_dark_again_unless_that_was_right(
    room: Room, device: sat.Satellite, hub: Hub, verdicts: list[Any], confirmed: bool,
    capfd: Any,
) -> None:
    device.asker, answers = ThreadPoolExecutor(3), threading.Event()
    device.named = lambda pcm: bool(answers.wait(10) and room.named(pcm))
    hints = iter([sat.HINT])  # Only once «телега» is taken for the name.
    device.quick = lambda pcm, hint="": room.quick(pcm, hint and next(hints, ""))
    room.fires, room.sounds, room.verdicts = [1000], {500: "телега"}, verdicts
    heard, _ = listening(room, hub)
    spoken(heard, (1000, 500))
    aloud(heard, (300, 500))
    room.shows("ready", "on")
    assert not device.known and device.unlit() > 0  # Only the ring knows of it: no music waits.
    answers.set()
    aloud(heard, (1200, 100))
    room.shows(*([] if confirmed else ["again"]))
    assert device.asking is confirmed
    if confirmed:
        assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
        wake = json.loads(capfd.readouterr().err.splitlines()[-1])
        assert 0 <= wake["light_ms"] < 300 <= wake["after_ms"]
    else:
        assert hub.quiet()


@pytest.mark.parametrize("sounds, lights", [
    ({500: "вега"}, True), ({500: "века"}, True), ({500: "коллега"}, False), ({}, False)])
def test_the_ring_waits_for_no_other_recognizer_if_the_small_one_hears_the_name(
    room: Room, device: sat.Satellite, hub: Hub, sounds: dict[int, str], lights: bool, capfd: Any,
) -> None:
    device.asker, answers = ThreadPoolExecutor(3), threading.Event()
    device.named = lambda pcm: bool(answers.wait(10) and room.named(pcm))
    room.fires, room.sounds, room.verdicts = [1000], sounds, [False] * 9
    heard, _ = listening(room, hub)
    spoken(heard, (1000, 500))
    aloud(heard, (300, 500))
    room.shows("ready", *(["on"] if lights else []))
    aloud(heard, (900, 100))
    assert device.asking is lights
    answers.set()  # What the other one says now does not matter any more.
    aloud(heard, (300, 100))
    assert device.asking is lights
    if lights:
        assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    assert capfd.readouterr().err.count('"event": "wake"') == lights


@pytest.mark.parametrize("times, sure, talks, known", [
    (3, 76, False, False), (4, 0, False, True), (1, 77, False, True), (0, 255, False, False),
    (1, 255, True, False),  # She may have said something like it herself.
])
def test_most_looks_of_the_small_recognizer_or_one_and_a_sure_detector_are_enough_for_her_name(
    device: sat.Satellite, times: int, sure: int, talks: bool, known: bool,
) -> None:
    device.proposed.append(sat.SECOND)
    device.claims.extend((sat.SECOND + at, sure) for at in range(5))
    device.claims.extend([(0, 255)] * 5)  # Of something long before that.
    if talks:
        device.talking.set()
    for _ in range(times):
        device.seen.append((sat.HINT, Future()))
        device.seen[-1][1].set_result(True)
        device.answered()
    assert device.known is known


@pytest.mark.parametrize("proof, sure", [
    ((0, 0, 1), True), ((0, 0.6, 0.5), True), ((0.3, 0, 0.3, 0.3), False)])  # At each look.
def test_a_judge_of_her_name_needs_no_recognizer(
    room: Room, device: sat.Satellite, hub: Hub, proof: tuple[float], sure: bool, capfd: Any,
) -> None:
    looks: list[int] = []  # How many milliseconds it hears each time,
    hints: set[str] = set()  # and what the small recognizer is told to expect.
    device.judge = lambda pcm: looks.append(len(pcm) // 32) or proof[len(looks) - 1]
    device.quick = lambda pcm, hint="": hints.add(hint) or room.quick(pcm, hint)
    room.fires, room.sounds = [1300], {500: "вега"}
    heard, _ = listening(room, hub)
    spoken(heard, (1600, 500))
    room.shows("ready", *(["on"] if sure else []))  # It is no guess that lights the ring.
    spoken(heard, (700, 100))
    assert device.asking is sure and not device.proposed
    assert looks == [1300, 1400, 1600, 1600][:len(proof)]
    assert room.asked == [] and sat.HINT not in hints
    assert ('"wake"' if sure else '"proof": 0.9') in capfd.readouterr().err  # How near it was.
    assert sure or hub.quiet()


@pytest.mark.parametrize("proof, noted", [(0.012, False), (0.013, True)])  # At each of four looks.
def test_only_what_was_a_little_like_her_name_is_noted(
    room: Room, device: sat.Satellite, hub: Hub, proof: float, noted: bool, capfd: Any,
) -> None:
    device.judge, room.fires, room.sounds = lambda pcm: proof, [1300], {500: "вега"}
    heard, _ = listening(room, hub)
    spoken(heard, (2300, 500))
    assert device.refused == 1 and not device.proposed
    assert ('"not confirmed", "count": 1' in capfd.readouterr().err) is noted


@pytest.mark.parametrize("judged", [True, False])
@pytest.mark.parametrize("name, level", [(0, 0), (400, 1000), (400, 10)])  # Softly, too.
def test_in_silence_the_detector_hears_only_the_microphone(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any, name: int, level: int, judged: bool,
) -> None:
    asked: list[int] = []  # How many milliseconds she was called in it.

    def hears(pcm: bytes, hint: str = "") -> tuple[str, float]:
        asked.append(sum(abs(each) == level for each in array("h", pcm)) // 16)
        return "вега" if asked[-1] >= 400 else "", 0.0

    device.quick = hears
    device.judge = (lambda pcm: float(bool(hears(pcm)[0]))) if judged else None
    room.fires, room.verdicts = [1000], [False] * 9  # Then it is deaf for 0.7 s.
    heard, _ = listening(room, hub)
    spoken(heard, (1200, 5), (name, level), (2000, 5))
    log = capfd.readouterr().err
    assert ('"wake"' in log) is bool(name) and "not confirmed" not in log
    assert name or not (asked or room.asked)


@pytest.mark.parametrize("judged", [True, False])
def test_a_call_is_heard_only_once(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, judged: bool,
) -> None:
    monkeypatch.setattr(sat, "ONCE_S", 2)
    monkeypatch.setattr(sat.Satellite, "calls", {"hall": (time.monotonic(), 0)})  # Answers it.
    given: list[int] = []  # How many milliseconds they hear, one after the other.

    def hears(pcm: bytes, hint: str = "") -> tuple[str, float]:
        given.append(len(pcm) // 32)
        return "вега" if len(given) <= 2 - judged else "", 0.0

    device.quick, device.judge = hears, (lambda pcm: bool(hears(pcm)[0])) if judged else None
    room.fires, room.verdicts = [1000], [False] * 4
    heard, _ = listening(room, hub)
    spoken(heard, (1100, 500))
    assert given == ([1000] if judged else [1000, 1000]) and not device.proposed
    device.mww.at = 1700  # A sensitive detector proposes the same name again.
    spoken(heard, (1700, 100))
    # Without a judge the call was known only by a second question, 10 ms later.
    assert given[2 - judged:][:2] == ([700, 800] if judged else [690, 790])
    assert all(len(pcm) // 32 <= at for pcm, at in zip(room.asked, (850, 1000, 1400), strict=False))
    assert hub.quiet()


@pytest.mark.parametrize("proof", [0.0005, 0.002])
def test_what_follows_a_sound_that_is_nothing_like_her_name_is_not_listened_to(
    room: Room, device: sat.Satellite, hub: Hub, proof: float,
) -> None:
    words: list[bytes] = []  # What the small recognizer is asked about.
    device.judge, device.quick = lambda pcm: proof, lambda pcm, hint="": words.append(pcm) or (
        "", 0.0)
    room.fires = [1300]
    heard, _ = listening(room, hub)
    spoken(heard, (1600, 500))
    aloud(heard, (1200, 500))
    assert bool(words) is (4 * proof > sat.HOPELESS) and not device.proposed


def test_a_judge_must_be_sure_of_the_last_sound(monkeypatch: Any) -> None:
    numpy = pytest.importorskip("numpy")
    given: list[Any] = []

    class Session:
        def __init__(self, model: str, options: Any, providers: list[str]) -> None:
            assert (model, providers) == ("name.onnx", ["CPUExecutionProvider"])
            assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"

        def run(self, outputs: None, sounds: dict[str, Any]) -> list[Any]:
            given.append(sounds["sound"])
            sure = {-0.5: 0.978, -0.25: 0.976, 0: 1}[float(given[-1][0, -1])]
            return [numpy.array([sure], "float32")]

    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        InferenceSession=Session, SessionOptions=lambda: SimpleNamespace(
            add_session_config_entry=lambda key, value: None)))
    calls = sat.trained_judge(Path("name.onnx"))
    assert calls(tone(2000, 16384)) > 1 > calls(tone(100, 8192)) > 0.9
    assert calls(tone(100, 0)) > 100
    assert [sound.shape for sound in given] == [(1, sat.JUDGED // 2)] * 3
    assert given[1][0, 0] == 0 and given[1][0, -1600] == 0.25  # Silence before a short one.


@pytest.mark.parametrize("late", [False, True])  # Whether the other one knows it later.
@pytest.mark.parametrize("loud, ago, answers", [
    (-25, 0, False), (-35, 0, True), (-25, 5, True)])  # Nearer, farther, and another call.
def test_of_the_stations_that_hear_one_call_only_the_nearest_answers(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, capfd: Any,
    loud: int, ago: int, answers: bool, late: bool,
) -> None:
    monkeypatch.setattr(sat, "ONCE_S", 2)
    monkeypatch.setattr(sat.Satellite, "calls", {})
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    other = {"hall": (time.monotonic() - ago, loud)}
    if not late:
        device.calls.update(other)
    spoken(heard, (1100, 1000))  # As loud as -30 decibels.
    if late or answers:
        room.shows("ready", "on")
    device.calls.update(other)
    spoken(heard, (20, 100))
    if late or answers:  # Else the ring was lit for no time at all, if ever.
        room.shows(*([] if answers else ["again"]))
    spoken(heard, (1000, 100))
    assert device.asking is answers
    assert answers or hub.quiet()  # Home Assistant hears nothing of it.
    assert capfd.readouterr().err.count("another station answers") == (not answers)


@pytest.mark.parametrize("called, there, named, answers", [
    (True, 4000, 0.0, False), (True, 400, 0.9, True),  # A word of a request is like her name.
    (False, 4000, 0.9, False), (False, 4000, 0.0, True), (False, 400, 0.9, True)])
def test_who_is_called_while_another_station_listens_to_somebody(
    room: Room, device: sat.Satellite, hub: Hub, bedroom: tuple[Any, Room],
    called: bool, there: int, named: float, answers: bool,
) -> None:
    """That one looks for no name then. But if somebody said it there, one of the two is meant."""
    other, _ = bedroom
    other.station_id = "bedroom"
    other.judge, other.called, other.theirs = lambda pcm: named, called, False
    other.recent += tone(5000, there)
    other.fed = len(other.recent)
    room.fires = [1000]
    heard, _ = listening(room, hub)
    with other.ending:
        other.asking = True
    spoken(heard, (1100, 1000), (1000, 100))
    assert device.asking is answers
    assert other.theirs is (not called and there == 400)
    other.asking = False


def test_nobody_is_waited_for_where_no_microphone_is_open(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    _, stop = listening(room, hub)
    hub.send("pause-satellite")  # Muted in Home Assistant.
    assert stop.wait(5)
    began = time.monotonic()
    assert device.ask("") is None and time.monotonic() - began < 5


def test_what_somebody_says_to_another_station_is_no_reply(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    asks = threading.Thread(target=device.ask, args=("",))
    with sounding(heard):
        asks.start()
        while not device.asking:
            time.sleep(0.01)
        device.theirs, room.words = True, "расскажи анекдот"
        aloud(heard, (500, 4000))
        hub.send("voice-stopped", {"timestamp": 2})
        assert device.text.result(timeout=5) == ""
        hub.send("transcript", {"text": ""})
        asks.join()


def test_how_long_somebody_waited_for_the_first_sound_is_noted(
    device: sat.Satellite, capfd: Any,
) -> None:
    device.fed, device.name, device.asking = sat.SECOND * 10, sat.SECOND * 7, True
    device.words = sat.SECOND * 9, device.fed, "погода"  # The last word was a second ago.
    device.enough()
    for _ in range(2):  # The next sound is no answer to that.
        device.told("playing")
    (line,) = [json.loads(line) for line in capfd.readouterr().err.splitlines()
               if '"answers"' in line]
    assert 1000 <= line["after_ms"] < 1500


@pytest.mark.parametrize("proof, loud, ago, answers", [
    (0.2, -35, 0.2, True), (0.2, -25, 0.2, False), (0.02, -35, 0.2, False), (0.2, -35, 1.1, False)])
def test_the_nearest_station_answers_even_if_only_a_farther_one_is_sure(
    device: sat.Satellite, monkeypatch: Any, proof: float, loud: int, ago: float, answers: bool,
) -> None:
    device.recent += tone(2200, 1000)
    device.fed = len(device.recent)
    device.proposed.append(sat.SECOND * 2)
    monkeypatch.setattr(sat, "ONCE_S", 2)
    monkeypatch.setattr(sat.Satellite, "calls", {"hall": (time.monotonic() - ago, loud)})
    device.seen.append(("", Future()))
    device.seen[-1][1].set_result(proof)
    device.answered()
    assert device.known is answers  # In the last case the other one listens already.


@pytest.mark.parametrize("proof, before, ago, other, wakes", [
    (0.2, 0.1, 2.1, None, True), (0.9, 0.3, 5.5, 9.0, True),
    (0.15, 0.3, 2.1, None, False), (0.9, 0.05, 2.1, None, False),  # One was hardly like it.
    (0.9, 0.9, 1.0, None, False), (0.9, 0.9, 7.0, None, False),  # The very same sound, or long ago.
    (0.9, 0.9, 2.1, 2.3, False)])  # Another station has answered the first.
def test_whoever_seems_to_call_twice_is_believed_the_second_time(
    device: sat.Satellite, monkeypatch: Any, proof: float, before: float, ago: float,
    other: float | None, wakes: bool,
) -> None:
    calls = {} if other is None else {"hall": (time.monotonic() - other, -20)}
    monkeypatch.setattr(sat.Satellite, "calls", calls)
    device.recent += tone(2200, 1000)
    device.fed = len(device.recent)

    def called(proof: float) -> bool:
        device.proposed.append(sat.SECOND * 2)
        device.seen.append(("", Future()))
        device.seen[-1][1].set_result(proof)
        device.answered()
        if not device.known:
            device.last, device.naming = True, Future()
            device.naming.set_result(False)
            device.answered()
        return device.known

    assert not called(before)
    device.forget()
    now = time.monotonic
    monkeypatch.setattr(sat.time, "monotonic", lambda: now() + ago)
    calls.update({name: (at + ago, loud) for name, (at, loud) in calls.items()})
    assert called(proof) is wakes


@pytest.mark.parametrize(("text", "ago", "wakes"), [
    ("Меня зовут Вега.", 0.0, False), ("Меня зовут Вега.", 5.0, True),
    ("Полвека назад.", 0.0, True)])
def test_another_station_that_says_her_name_calls_nobody(
    device: sat.Satellite, monkeypatch: Any, text: str, ago: float, wakes: bool,
) -> None:
    device.script = sat._words(text)
    device.fall_silent()  # Just now: the name may have been the last word.
    device.ceased -= ago
    assert device.says_it is not wakes
    other = SimpleNamespace(says_it=device.says_it, shares=lambda when: None, linked=False)
    monkeypatch.setitem(device.home, "hall", other)
    device.script = {"вега"}  # What she says herself is not in her microphone.
    device.recent += tone(2200, 1000)
    device.fed = len(device.recent)
    device.proposed.append(sat.SECOND * 2)
    device.seen.append(("", Future()))
    device.seen[-1][1].set_result(1.0)
    device.answered()
    assert device.known is wakes


@pytest.mark.parametrize("sounds", ["", "an answer", "a ring"])
def test_whoever_calls_a_station_that_sounds_means_that_one(
    device: sat.Satellite, monkeypatch: Any, sounds: str,
) -> None:
    device.recent += tone(2200, 1000)
    device.fed = len(device.recent)
    device.proposed.append(sat.SECOND * 2)
    # Its detector slipped earlier than this one: 0.6 s lie between them.
    monkeypatch.setattr(sat.Satellite, "calls", {"hall": (time.monotonic() - 0.8, -25)})
    if sounds == "an answer":
        device.talking.set()
    elif sounds:
        monkeypatch.setattr(type(device.alarms), "ringing", {"timer"})
    device.seen.append(("", Future()))
    device.seen[-1][1].set_result(True)
    device.answered()
    assert device.known is bool(sounds)


@pytest.mark.parametrize("again", [True, False])  # Whether the detector then heard the name.
def test_how_loud_she_was_called_is_not_taken_from_a_slip_before_the_name(
    device: sat.Satellite, again: bool,
) -> None:
    slip, name = sat.SECOND * (1 if again else 3) // 2, sat.SECOND * 2
    device.recent += tone(1500, 10) + tone(700, 1000)
    device.fed = len(device.recent)
    device.proposed += [slip, name] if again else [slip]
    device.claims.extend(
        [(slip, 25), (sat.SECOND, 0), (name, 200)] if again else [(slip, 25), (name, 30)])
    device.seen.append(("", Future()))
    device.seen[-1][1].set_result(True)
    device.answered()
    at, loud = device.calls["kitchen"]
    assert device.known and device.level == 1000 and round(loud) == -30
    assert time.monotonic() - at == pytest.approx(0.2 if again else 0.7, abs=0.1)


def test_nobody_is_asked_about_a_sound_that_is_gone(room: Room, device: sat.Satellite) -> None:
    room.verdicts = [False]
    device.look(bytes(sat.SECOND), bytes(sat.LEAD), b"")
    assert [len(pcm) for pcm in room.asked] == [sat.SECOND]


def test_the_recognizer_gets_a_recording_and_only_the_whole_name_counts() -> None:
    asked: list[tuple[str, bytes]] = []
    texts = ["Вега.", "эй vega включи свет", "Лас-Вегас", "коллега", "", "вегавключи свет"]

    class Recognizer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            message = email.message_from_bytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            part = message.get_payload(0)
            assert isinstance(part, email.message.Message)
            asked.append((str(part.get_param("name", header="content-disposition")),
                          part.get_payload(decode=True)))  # type: ignore[arg-type]
            reply = json.dumps({"text": texts[len(asked) - 1]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("localhost", 0), Recognizer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://localhost:{server.server_port}/v1/audio/transcriptions"
    try:
        assert [sat.named(url, tone(500, 700)) for _ in texts] == [
            True, True, False, False, False, False]
    finally:
        server.shutdown()
        server.server_close()
    name, audio = asked[0]
    with wave.open(io.BytesIO(audio), "rb") as wav:
        assert (name, wav.getframerate(), wav.getnchannels()) == ("file", 16000, 1)
        assert wav.readframes(wav.getnframes()) == tone(500, 700)


def test_an_unanswered_phrase_stops_streaming_by_itself(room: Room, hub: Hub) -> None:
    room.fires = [100]
    heard, _ = listening(room, hub)
    heard(tone(1000, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    hub.send("voice-started", {"timestamp": 1})
    assert hub.quiet()
    room_audio = threading.Thread(target=lambda: [heard(tone(100, 500)) for _ in range(300)])
    room_audio.start()  # 30 s of it, and never a word from the hub.
    sent = 0
    while (event := hub.read())[0] != "audio-stop":
        sent += len(event[2])
    room_audio.join()
    assert 14 * 32000 <= sent <= 21 * 32000
    assert hub.quiet()


def test_the_detector_is_replaced_between_phrases_and_its_death_ends_the_session(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat.wl, "ROTATE_MS", 500)
    room.fires = [None, 300]
    heard, _ = listening(room, hub)
    heard(tone(600, 100))
    heard(tone(550, 100))  # The second detector's own clock starts here.
    heard(tone(650, 100))  # Not replaced before the recognizer has judged.
    assert len(room.detectors) == 2 and room.detectors[0].closed
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    assert len(hub.read()[2]) == 1000 * 32
    room.detectors[-1].closed = True
    with pytest.raises(SafetyError):  # The stream ends and is opened afresh later.
        heard(tone(100, 100))


def reply(hub: Hub, pcm: bytes, rate: int = 22050) -> None:
    hub.send("audio-start", {"rate": rate, "width": 2, "channels": 1, "timestamp": 0})
    for i in range(0, len(pcm), 2048):
        hub.send("audio-chunk", {"rate": rate, "width": 2, "channels": 1}, pcm[i:i + 2048])
    hub.send("audio-stop", {"timestamp": 1})


def test_an_answer_that_the_hub_cannot_voice_is_said_here(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sat, "SOUNDS_S", 0.2)
    listening(room, hub)
    device.free.clear()
    hub.send("synthesize", {"text": "Девять градусов."})
    room.speaks(1)
    assert len(room.played[0][1]) == len("Девять градусов.") * 320 and device.free.is_set()
    reply(hub, tone(300, 8000, 22050))  # That comes too late.
    hub.send("synthesize", {"text": "Идёт снег."})
    snow = tone(500, 8000, 22050)
    reply(hub, snow)
    room.speaks(2)
    time.sleep(0.3)
    assert len(room.played) == 2 and len(room.played[1][1]) == len(snow)


def test_what_the_voice_of_the_hub_would_read_wrongly_is_said_here(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    army, snow = "ВС РФ отступили.", tone(300, 8000, 22050)
    for said, news in enumerate((army, "Идёт снег."), 1):  # It reads that as «воскресенье РФ».
        hub.send("synthesize", {"text": news})
        reply(hub, snow)
        assert hub.read()[0] == "played"
        room.speaks(said)
    time.sleep(0.2)
    assert [len(pcm) for _, pcm in room.played] == [len(army) * 320, len(snow)]


def test_a_whisper_is_answered_in_a_whisper(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: pytest.MonkeyPatch,
) -> None:
    listening(room, hub)
    low = threading.Event()
    monkeypatch.setattr(whispers, "whispered", lambda pcm: low.is_set())
    answer = tone(300, 26000, 22050)
    for whispered in (False, True):
        (low.set if whispered else low.clear)()
        device.asking = True
        device.enough()
        device.mind.put("on")
        reply(hub, answer)
        assert hub.read()[0] == "played"
        assert (room.played.pop()[1] == answer) is not whispered
    deadline = time.monotonic() + 5  # Whatever is announced later is no answer to that.
    while device.low() and time.monotonic() < deadline:
        time.sleep(0.01)
    reply(hub, answer)
    assert hub.read()[0] == "played"
    assert room.played.pop()[1] == answer


@pytest.mark.parametrize("playing", [False, True])
def test_beside_music_nothing_is_taken_for_a_whisper(
    device: sat.Satellite, monkeypatch: pytest.MonkeyPatch, playing: bool,
) -> None:
    monkeypatch.setattr(whispers, "whispered", lambda pcm: True)
    device.music = SimpleNamespace(playing=playing)  # type: ignore[assignment]
    device.asking = True
    device.enough()
    device.music = None
    assert device.low() is not playing


SIGNS = {"on": (48000, tone(1000, 11000, 48000)), "off": (48000, tone(1000, 12000, 48000))}


def test_an_order_to_the_home_is_confirmed_by_a_sound_and_a_whispered_one_by_nothing(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: pytest.MonkeyPatch, capfd: Any,
) -> None:
    device.refers, device.signs = True, SIGNS
    room.answers = {"выключи обогреватель": "Окей", "включи ночник": "Ночник не отвечает",
                    "включи лампу": " "}
    listening(room, hub)
    low = False
    monkeypatch.setattr(whispers, "whispered", lambda pcm: low)

    def order(words: str, answer: str) -> None:
        device.asking = True
        device.enough()
        device.free.clear()
        device.mind.put("on")
        hub.send("transcript", {"text": words})
        hub.send("synthesize", {"text": answer, "voice": None})
        reply(hub, tone(400, 8000, 22050))
        while hub.read()[0] != "played":
            pass

    order("включи торшер", "Торшер включен")
    order("выключи торшер", "Торшер выключен")
    room.speaks(2)
    order("выключи обогреватель", "Отсутствует объект обогреватель")  # Only Alice knows it.
    room.speaks(3)
    order("включи лампу", "Отсутствует лампа")  # To that Alice only makes a sound.
    room.speaks(4)
    assert room.played == [SIGNS[way] for way in ("on", "off", "off", "on")]  # As loud as they are.
    assert device.free.wait(1)  # What was to be done later need not wait for the next phrase.
    order("включи ночник", "Отсутствует объект ночник")
    room.speaks(5)
    assert len(room.played.pop()[1]) == len("Ночник не отвечает") * 320
    room.mind.clear()
    low = True
    order("включи торшер", "Торшер включен")
    order("выключи обогреватель", "Отсутствует объект обогреватель")
    deadline = time.monotonic() + 5
    while not device.mind.empty() or room.mind[-1:] != ["again"]:  # It thinks no longer.
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert len(room.played) == 4
    order("сколько времени", "Семь")  # That is whispered.
    room.speaks(5)
    low = False
    monkeypatch.setattr(device, "low", lambda: False)
    device.known = True  # Somebody calls her again before the hub has answered.
    order("включи торшер", "Торшер включен")
    assert len(room.played) == 5
    assert "торшер" not in capfd.readouterr().err


def test_the_doorbell_rings_at_its_own_volume_without_a_hub(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    device.signs = {"door": CHIME}
    for level in (7, 1, 10):  # Louder or softer than the station, over whatever sounds there.
        hub.send("doorbell", {"level": level})
        assert hub.read()[0] == "played"
        assert room.played.pop() == CHIME
        assert room.loud.pop() == (loudness.SCALE["station-mini3"][level * 2], True)
    room.outcome = "off"
    for wrong in (5, 0, 11, -1, True, "5"):  # The first is right, but the station does not play.
        other = Hub(device.server_address[1])
        other.send("doorbell", {"level": wrong})
        assert other.stream.read() == b""  # Then the hub has to ring in another way.
        other.close()
    assert not room.played


@pytest.mark.parametrize("device", [Display], indirect=True)
def test_the_doorbell_has_its_own_light_until_the_last_visitor_was_heard(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    lights = device.lights
    assert isinstance(lights, Display)
    device.signs, room.lasts = {"door": CHIME}, 0.3
    lights.did.clear()
    again = Hub(device.server_address[1])
    for bell in hub, again:
        bell.send("doorbell", {"level": 5})
        assert bell.read()[0] == "played"
        time.sleep(sat.DOOR_S / 2)
        assert "door off" not in lights.did
    assert soon(lambda: "door off" in lights.did)
    assert lights.did[0] == "door on"  # Before the sound has begun.
    assert [wish for wish in lights.did if "door" in wish] == ["door on", "door on", "door off"]
    again.close()


@pytest.mark.parametrize("model, golden", [("station-mini", True), ("station-mini3", False)])
def test_the_doorbell_is_golden_on_a_mini_1_and_elsewhere_as_her_voice(
    device: sat.Satellite, room: Room, hub: Hub, model: str, golden: bool,
) -> None:
    device.signs, device.model, room.lasts = {"door": CHIME}, model, 0.5
    hub.send("doorbell", {"level": 5})
    assert hub.read()[0] == "played"
    assert soon(lambda: device.door is None)
    assert ("on" in room.mouth) is not golden and len(room.glows) == 2 * golden
    if golden:
        gold, dark = room.glows
        blue, green, red = gold[:3]
        assert gold == bytes([blue, green, red]) * 6 and blue < green < red == 255 and dark == b""


@pytest.mark.parametrize("ducks", [False, True])
def test_music_pauses_for_the_doorbell_and_a_second_longer(
    device: sat.Satellite, room: Room, hub: Hub, ducks: bool,
) -> None:
    device.signs, room.ducks, room.lasts = {"door": CHIME}, ducks, 0.5

    def rings() -> None:
        hub.send("doorbell", {"level": 5})
        room.makes_way(*["softer"] * ducks, "pauses")

    rings()
    assert hub.read()[0] == "played"
    ended = time.monotonic()
    room.makes_way(*["as before"] * ducks, "goes on")
    assert sat.DOOR_S - 0.1 < time.monotonic() - ended < sat.DOOR_S + 0.6
    rings()
    assert hub.read()[0] == "played"
    again = Hub(device.server_address[1])  # A visitor who does not wait.
    again.send("doorbell", {"level": 5})
    assert again.read()[0] == "played"
    time.sleep(sat.DOOR_S / 2)
    assert not room.music  # Not after a second from the first ring.
    room.makes_way(*["as before"] * ducks, "goes on")
    again.close()


def test_the_answer_plays_on_this_station_and_is_reported_played(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    for level in (32000, 20000, 10000):  # A loud sentence, a usual one and a quiet one.
        reply(hub, tone(1000, level, 22050))
        assert hub.read()[0] == "played"
    assert room.played == [(22050, tone(1000, level, 22050)) for level in (26000, 26000, 13000)]
    device.synthesized = lambda text: [(24000, tone(1000, 10000, 24000))] * 2
    assert device.tell("семь утра")  # What the program says by itself is as loud.
    assert room.played[-1] == (24000, tone(2000, 13000, 24000))
    device.synthesized = lambda text: []
    assert device.tell("…") is False


def test_an_answer_sounds_while_it_is_still_being_made(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    first, louder = tone(300, 5000, 22050), tone(300, 32500, 22050)
    hub.send("audio-start", {"rate": 22050, "width": 2, "channels": 1, "timestamp": 0})
    hub.send("audio-chunk", {}, first)
    room.speaks(1)
    assert hub.quiet()  # Home Assistant hears `played` once, at the end.
    hub.send("audio-chunk", {}, louder)
    hub.send("audio-chunk", {}, first)
    hub.send("audio-stop", {"timestamp": 1})
    assert hub.read()[0] == "played" and hub.quiet()
    # As loud as stock Alice, but never louder than her loudest.
    assert room.played == [(22050, tone(300, 6500, 22050) + tone(300, 26000, 22050)
                            + tone(300, 4000, 22050))]

    def fails(text: str) -> Iterator[tuple[int, bytes]]:
        yield 22050, first
        raise OSError

    device.synthesized = fails
    with pytest.raises(OSError):  # A reminder is said again, then.
        device.tell("семь утра")
    room.speaks(2)


def test_a_failed_answer_is_not_replayed_and_its_player_is_kept_ready(
    room: Room, hub: Hub, monkeypatch: Any, capfd: Any,
) -> None:
    monkeypatch.setattr(sat, "ALIVE_S", 0.05)
    listening(room, hub)
    room.outcome = "unknown"
    reply(hub, tone(1000, 10000, 22050))
    assert hub.read()[0] == "played"  # Home Assistant must not wait for it forever.
    time.sleep(0.5)
    assert len(room.played) == 1 and room.kept > 3
    room.outcome, room.kept = "off", 0
    time.sleep(0.5)
    assert room.kept <= 2  # That is tried again after a while.
    reply(hub, tone(1000, 10000, 22050))
    assert hub.read()[0] == "played" and len(room.played) == 1
    log = capfd.readouterr().err
    assert '"event": "no player"' in log and '"event": "not spoken"' in log


def test_the_ring_shows_her_voice_from_the_first_sound_to_the_last(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    room.shows("ready", speaking=True)  # Without a microphone, too: a muted device still speaks.
    hub.send("run-satellite")
    reply(hub, tone(40000, 8000, 22050))
    room.speaks(1)
    room.shows("on", "again", speaking=True)
    monkeypatch.setattr(sat, "LOST_S", 0.5)
    hub.send("audio-start", {"rate": 22050, "width": 2, "channels": 1})
    hub.send("audio-chunk", {}, tone(700, 8000, 22050))
    room.speaks(2)
    room.shows("on", speaking=True)  # The rest is not made yet,
    room.shows("again", speaking=True)  # and the hub, whose voice has failed, never says so.


@pytest.mark.parametrize("device", [Display], indirect=True)
def test_a_mode_of_the_ring_is_on_until_somebody_ends_it(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    lights, sounds = device.lights, 0
    assert isinstance(lights, Display) and device.modes is not None
    device.signs = SIGNS
    listening(room, hub)
    for words, sound, lit in (
            ("Включи лава-лампу.", "on", True), ("Сделай лава-лампу синей.", "on", True),
            ("Хватит!", "off", False), ("Режим ночник.", "on", True),
            ("Погаси колонку.", "off", False), ("Включи свечу на колонке.", "on", True)):
        assert device.do(device.hub, words)
        sounds += 1
        room.speaks(sounds)
        assert room.played[-1] == SIGNS[sound] and bool(lights.light) is lit, words
    for words, blind in ("Погаси экран.", True), ("Включи часы на экране.", False):
        assert device.do(device.hub, words)
        sounds += 1
        room.speaks(sounds)
        assert lights.blind is blind and lights.light
    # These are a lamp's, or another program's, whatever is on here.
    for words in "Включи ночник", "Выключи ночник", "Включи свечи", "Включи свет в режиме свеча":
        assert device.own(words) is None
    assert device.do(device.hub, "Включи свечу на полчаса")  # One wish, and not two of them.
    room.speaks(sounds + 1)
    assert len(room.played[-1][1]) == len("Включаю на тридцать минут.") * 320
    assert device.modes.ends is not None and device.modes.ends.interval == 1800
    assert room.orders == [] and device.modes.on == "candle"


@pytest.mark.parametrize("device", [Display], indirect=True)
def test_enough_ends_what_sounds_before_it_ends_a_mode(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    assert device.modes is not None
    work = device.own("включи лава-лампу")
    assert work is not None
    work()
    plays = SimpleNamespace(means=lambda order: True, wish=lambda *_: None, plainly=str)
    for music_of_ours, words, does in (
            (plays, "хватит", device.obey), (None, "ну хватит", device.attune),
            (None, "стоп", device.obey)):  # That is for what Alice plays.
        device.music = music_of_ours  # type: ignore[assignment]
        assert device.own(words).func == does, words  # type: ignore[union-attr]
    assert device.do(device.hub, "Поставь таймер на одну секунду")
    assert soon(lambda: device.alarms.ringing)
    assert device.do(device.hub, "Хватит")
    assert soon(lambda: not device.alarms.ringing) and device.modes.on
    device.modes.end()
    device.alarms.hushed = -math.inf
    assert device.own("хватит").func == device.obey  # type: ignore[union-attr]


@pytest.mark.parametrize("device", [Display], indirect=True)
def test_a_mode_that_cannot_be_shown_is_not_confirmed(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    def refuses(ms: int, frames: Any) -> None:
        raise SafetyError("synthetic")

    assert device.modes is not None
    monkeypatch.setattr(device.modes, "shine", refuses)
    work = device.own("включи свечу на колонке")
    assert work is not None
    work()
    room.speaks(1)
    assert len(room.played[-1][1]) == len("Не получилось.") * 320 and not device.modes.on
    monkeypatch.undo()
    work()
    room.speaks(2)  # Without a sound for that she says it.
    assert len(room.played[-1][1]) == len("Включаю.") * 320 and device.modes.on == "candle"


def test_a_mini_1_has_modes_if_its_music_has_a_player_and_no_display(
    device: sat.Satellite, room: Room, tmp_path: Path,
) -> None:
    assert device.modes is None and device.own("погаси экран") is None  # There are no lights.
    state = tmp_path / "other"
    state.mkdir()
    controller = SimpleNamespace(station=lambda station_id: SimpleNamespace(
        id="kitchen", model="station-mini"))
    for library in None, music.Library(None, None):
        other = sat.Satellite(("localhost", 0), controller,  # type: ignore[arg-type]
                              "kitchen", b"client", room, room.detector, room.named,
                              room.recognized, room.quick, voice, (CHIME[0], bytes(CHIME[1])),
                              state, "http://hub/webhook", library=library)
        other.server_close()
        assert (other.modes is None) is (library is None)
    assert other.modes is not None and other.music is not None
    assert (other.modes.leds, other.modes.green) == (6, sat.modes.GREEN)
    assert other.modes.shine == other.music.voice.shine
    assert other.own("погаси экран") is None and other.own("включи лава-лампу") is not None


@pytest.mark.parametrize("device", [Display], indirect=True)
@pytest.mark.parametrize("said, answer, lit", [
    ("Включи режим свеча.", "Отсутствует лампа", True),
    ("Зажги свечу.", "Лампа не отвечает", True), ("Включи свет.", "Лампа не отвечает", False),
    ("Включи свечу.", "Выполнено", False)])
def test_the_ring_is_the_candle_where_no_lamp_is(
    room: Room, device: sat.Satellite, hub: Hub, said: str, answer: str, lit: bool,
) -> None:
    device.signs = SIGNS
    listening(room, hub)
    hub.send("transcript", {"text": said})  # Not known here: it may be for a lamp.
    hub.send("synthesize", {"text": answer, "voice": None})
    reply(hub, tone(400, 8000, 22050))
    assert hub.read()[0] == "played"
    room.speaks(1)
    assert device.modes is not None and bool(device.modes.on) is lit
    assert (room.played[0] == SIGNS["on"]) is (lit or answer == "Выполнено")


@pytest.mark.parametrize("device", [Display], indirect=True)
def test_a_display_has_its_part_in_every_light_and_its_picture_in_some_answers(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    lights = device.lights
    assert isinstance(lights, Display)
    device.refers, room.fires = True, [1000]
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    hub.send("voice-started", {"timestamp": 1})
    hub.send("voice-stopped", {"timestamp": 2})
    hub.send("synthesize", {"text": "Сейчас 4 градуса тепла, пасмурно."})
    for _ in range(2):  # The second one is an announcement: nobody has told its words.
        reply(hub, tone(400, 8000, 22050))
        while hub.read()[0] != "played":
            pass
    assert [wish for wish in lights.did if not wish.endswith("ready")][1:] == [
        "listening on", "listening off", "thinking on", *[
            "speaking on", "thinking off", "speaking off", "thinking off"] * 2]
    hub.send("transcript", {"text": "Ты супер!"})
    room.speaks(3)
    lights.new = "07:00", ""
    hub.send("transcript", {"text": "Разбуди меня в семь"})
    room.speaks(4)
    assert lights.shown == [("4°", "cloudy"), None, ("shy", ""), ("07:00", "")]
    lights.new = None
    hub.send("transcript", {"text": "Расскажи анекдот"})
    room.speaks(5)
    device.tell("Не получилось.")
    assert lights.shown[4:] == [("laugh", ""), ("sad", "")]
    hub.send("transcript", {"text": "выключи музыку через час"})
    room.obeys(("kitchen", "выключи музыку через час", "http://hub/webhook"))
    assert lights.did[-1] == "thinking off"
    assert lights.hers == [sat.ALONE_S, sat.AFTER_S]
    room.answers = {"включи джаз": "Включаю"}  # What plays has a light of its own.
    device.refer("включи джаз", "Нет.", device.hush)
    assert lights.hers[2:] == [sat.ALONE_S, 0.0]
    device.model = "station-mini3-pro"
    device.obey("stop", None)  # She shows that she has understood.
    assert lights.hers[4:] == [sat.ALONE_S, sat.AFTER_S]
    device.blink()  # Quasar's own drawing is noticed there.
    assert lights.did[-1] != "speaking on"
    room.shows()  # Nothing of all this was asked of the other lights.


def test_only_a_station_with_a_display_gets_its_lights_and_all_get_the_judge(
    monkeypatch: Any, tmp_path: Path, capfd: Any,
) -> None:
    monkeypatch.setenv("ALICE_MCP_INVENTORY", "/PRIVATE/inventory.json")
    monkeypatch.setenv("ALICE_MCP_ALLOW_WRITES", "1")
    models = {"kitchen": "station-mini", "study": "station-mini3-pro"}
    monkeypatch.setattr(sat, "Controller", lambda *_, **__: SimpleNamespace(
        station=lambda alias: SimpleNamespace(model=models[alias])))
    monkeypatch.setattr(sat, "read_pinned", lambda path, pin, most: pin.encode())
    monkeypatch.setattr(sat, "_chime", lambda path: CHIME)
    monkeypatch.setattr(sat, "small_recognizer", lambda folder: None)
    monkeypatch.setattr(sat, "trained_judge", lambda model: str)
    monkeypatch.setattr(sat.wl, "Mww", lambda *_: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(sat, "Scribe", lambda *_: SimpleNamespace(serve_forever=lambda: None))
    made, about, where, own = list[Any](), list[dict[str, str]](), list[Any](), list[Any]()
    devices, alone = list[Any](), list[Any]()
    monkeypatch.setattr(sat, "Satellite", lambda *args: (
        made.append(args[-15:-7]) or about.append(args[-7]) or where.append(args[-6:-4])
        or own.append(args[-4:-1]) or alone.append(args[-1]) or devices.append(SimpleNamespace(
            start=lambda: None, stop=lambda: None, join=lambda: None, tidings=print, knows=[],
            phone=None, asleep=False, late=False, station_id=args[2], able=args[2].__eq__))
        or devices[-1]))
    monkeypatch.setattr(sat.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sat.signal, "pause", lambda: (_ for _ in ()).throw(KeyboardInterrupt))
    common = ["--client", "/x", "--player", "/x", "--mww", "/x", "--recognizer", "http://x/",
              "--ear", "/x", "--voice", "localhost=10201", "--state", "/x", "--scribe", "10710",
              "--ring", "/x", "kitchen=10701=Кухня", "study=10702"]
    assert sat.main(common) == 0 and made == [(None, None, None, {}, *[None] * 4)] * 2
    assert sat.main(["--lights", "/x", "--judge", "/x", "--encyclopedia", "/y", "--signs", "/on",
                     "/off", *common]) == 0
    assert made[2] == (None, str, Path("/y"), {"on": CHIME, "off": CHIME}, *[None] * 4)
    assert [room for room, _ in where[:2]] == ["кухня", ""] and where[0][1] is where[1][1]
    assert alone[0] is alone[1] and alone[0].path == Path("/x/scenes.json")  # The whole home's.
    assert made[3][1:] == made[2][1:]
    assert made[3][0].args[1:] == ("study", sat.vl.LIGHTS_SHA256.encode())
    monkeypatch.setattr(sat.importlib.util, "find_spec", lambda name: None)
    sounds = ["--radio", "RU,RS", "--music", "/m", "--music", "/n"]
    for wrong in (sounds, ["--shows", "/s"], ["--radio", "Russia"]):
        with pytest.raises(SystemExit):
            sat.main([*wrong, *common])
    there = {"av"}
    monkeypatch.setattr(sat.importlib.util, "find_spec", lambda name: name in there)
    ran: list[threading.Event] = []
    monkeypatch.setattr(sat.music.Library, "run", lambda library, closing: ran.append(closing))
    assert sat.main([*sounds, *common]) == 0
    library = made[-1][-4]
    assert library is made[-2][-4] and library.stations.countries == ["RU", "RS"]
    assert library.files.folders == [Path("/m"), Path("/n")] and ran[0].is_set()
    assert library.shows is None
    assert sat.main(["--shows", "/s", *common]) == 0
    library = made[-1][-4]
    assert library.shows.folder == Path("/s") and library.stations is library.files is None
    monkeypatch.setattr(sat.claude, "Claude", lambda *given: type("Given", (tuple,), {})(given))
    monkeypatch.setattr(sat.router, "Router", lambda folder: SimpleNamespace(
        folder=folder, meant=lambda said: None))
    asks = ["--claude", "http://x/search", *common]
    for has in ((), ("anthropic",)):  # The library alone is not enough.
        there.update(has)
        with pytest.raises(SystemExit):
            sat.main(asks)
    for wrong in ("23", "9-9", "9-24"):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic")
        with pytest.raises(SystemExit):
            sat.main(["--night", wrong, *asks])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic")
    assert sat.main(["--night", "23-9", "--router", "/r", *asks]) == 0
    key, search, _, told = made[-1][-3]
    assert (key, search) == ("synthetic", "http://x/search") and made[-1][-3] is made[-2][-3]
    assert "ANTHROPIC_API_KEY" not in sat.os.environ and about[-1]["works"] in told
    assert [made[-1][-3].able("study", each) for each in ("study", "kitchen")] == [True, False]
    assert "Клод" not in about[0]["works"] and "Клод" in about[-1]["works"]
    assert made[-1][-2].folder == Path("/r") and made[-1][-1] == (23, 9)
    assert own[0] == own[1] and own[0][0].path == Path("/x/notes.json")
    assert own[0][1:] == (None, None)
    city = tmp_path / "city.json"
    city.write_text('{"places": {"atm": [[10, 20, "", "", ""]]}}')
    for wrong in ("", "20.25,10.5", "somewhere"):  # That is hundreds of kilometres from there.
        monkeypatch.setenv("ALICE_HOME_POSITION", wrong)
        with pytest.raises(SystemExit):
            sat.main(["--places", str(city), *common])
    assert "10.5" not in (told := capfd.readouterr().err) and "ALICE_HOME_POSITION=" in told
    monkeypatch.setenv("ALICE_HOME_POSITION", "10,20")
    assert sat.main(["--places", str(city), *common]) == 0
    assert own[-1][1] is own[-2][1] and own[-1][1].places["atm"][0].way == 0
    assert "ALICE_HOME_POSITION" not in sat.os.environ
    looked = queue.SimpleQueue[Any]()
    monkeypatch.setattr(sat.printer.Printer, "run", lambda prints: looked.put(prints))
    assert not devices[-1].knows
    assert sat.main(["--printer", "http://localhost:7125/", *common]) == 0
    (prints,), (same,) = devices[-2].knows, devices[-1].knows
    assert prints is same is looked.get(timeout=5) and prints.url == "http://localhost:7125"
    assert prints.path == Path("/x/printer.json") and prints.tell is print
    monkeypatch.setattr(sat.progress.Progress, "run", lambda other: looked.put(other))
    assert sat.main(["--progress", "/y/status.json", *common]) == 0
    (other,) = devices[-1].knows
    assert other is looked.get(timeout=5) and other.source == Path("/y/status.json")
    assert other.path == Path("/x/progress.json") and other.tell is print
    assert devices[-1].phone is None
    monkeypatch.setenv("TELEGRAM_BOT_KEY", "1:x")
    monkeypatch.setenv("TELEGRAM_START", "first")
    monkeypatch.setattr(sat.phone.Phone, "run", lambda *args: looked.put(args))
    assert "telegram" not in about[-1] and sat.main(common) == 0 and "telegram" in about[-1]
    letterbox, waits, tell = looked.get(timeout=5)
    assert devices[-1].phone is devices[-2].phone is letterbox and tell is print
    assert letterbox.url == "https://api.telegram.org/bot1:x/" and letterbox.start == "first"
    assert letterbox.path == Path("/x/phone.json") and waits() == ""
    for device in devices[-2:]:
        device.asleep = True
    assert waits() == sat.phone.CALM
    devices[-2].late = True
    assert waits() == sat.phone.NIGHT


def test_an_answer_that_the_station_fails_to_play_leaves_no_light(room: Room, hub: Hub) -> None:
    hub.send("run-satellite")
    room.outcome, room.lasts = "unknown", 0.2
    reply(hub, tone(40000, 8000, 22050))
    assert hub.read()[0] == "played"
    room.shows("ready", "on", "again", speaking=True)


def test_a_reminder_in_the_middle_of_a_phrase_leaves_the_ring_to_listening(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.lasts = [1000], 0.3
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    assert device.asking
    room.shows("ready", "on")
    reply(hub, tone(400, 8000, 22050))
    assert hub.read()[0] == "detection"
    room.speaks(1)
    room.shows("ready", speaking=True)
    room.shows()


@pytest.mark.parametrize("ear", ["station", "button", "recognizer"])
def test_enough_needs_no_name_while_she_speaks(
    room: Room, device: sat.Satellite, hub: Hub, ear: str, capfd: Any,
) -> None:
    room.lasts, room.sounds = 5, {500: "так хватит"}
    heard, _ = listening(room, hub)
    aloud(heard, (300, 500), (200, 10))
    assert room.looks == 0  # Nobody speaks: nothing in the room is listened to.
    if ear != "recognizer":
        room.notes = ["hushed" if ear == "station" else "pressed"]
    hub.send("synthesize", {"text": "Осадков не ожидается", "voice": None})
    reply(hub, tone(40000, 8000, 22050))
    if ear == "recognizer":
        room.speaks(1)
        device.quick = lambda pcm: [][0]
        aloud(heard, (500, 10))
        device.quick = room.quick
        aloud(heard, (300, 10))
        assert room.silenced == []  # Only what is said from now on ends her speech.
        aloud(heard, (200, 500))
    room.falls_silent(1)
    assert hub.read()[0] == "played"
    room.shows("ready", "on", "again", speaking=True)
    log = capfd.readouterr().err
    by = "recognizer" if ear == "recognizer" else "station"
    assert log.count(f'"event": "hushed", "by": "{by}"') == 1
    assert ("small recognizer failed" in log) == (ear == "recognizer")
    # Because of the button stock Alice listens, too: that was not meant for her.
    assert [order[1] for order in room.orders] == ["stop"] * (ear == "button")
    room.lasts = 0.0
    reply(hub, tone(400, 8000, 22050))  # The next answer is spoken.
    room.speaks(2)


def test_the_stations_button_ends_a_ring(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    listening(room, hub)
    room.notes = ["pressed"]
    due(device)
    room.speaks(1)
    ended(device, room)
    assert '"event": "stopped"' in capfd.readouterr().err
    assert [order[1] for order in room.orders] == ["stop"]


def test_her_own_words_do_not_end_her_speech(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.lasts, room.sounds = 5, {500: "пауза", 600: "стоп", 800: "стоп"}
    heard, _ = listening(room, hub)
    hub.send("synthesize", {"text": "150 рублей с паузами", "voice": None})
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    assert device.script == {"сто", "50", "рублей", "с", "паузами"}
    aloud(heard, (400, 10), (400, 500), (50, 600))
    room.sounds[600] = "сто"  # «Сто пятьдесят»: only its beginning sounded like «стоп».
    aloud(heard, (300, 700))
    assert room.silenced == []
    aloud(heard, (400, 800))
    room.falls_silent(1)


def test_the_end_of_her_own_word_does_not_end_her_speech(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    """«Звонок из кабинета» was «стоп из кабинета» where a look began within it."""
    room.lasts, room.sounds = 5, {600: "стоп из кабинета", 700: "стоп"}
    heard, _ = listening(room, hub)
    hub.send("synthesize", {"text": "Звонок из кабинета. Ответить?", "voice": None})
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    aloud(heard, (300, 10), (110, 600))
    room.sounds[600] = "из кабинета"  # The next look begins a little later.
    aloud(heard, (300, 10))
    assert room.silenced == []
    aloud(heard, (200, 700))
    room.falls_silent(1)


def test_a_word_in_the_noise_of_a_microphone_changes_nothing_while_she_speaks(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.lasts, room.sounds = 5, {5: "громче", 700: "громче"}
    heard, _ = listening(room, hub)
    hub.send("synthesize", {"text": "Осадков не ожидается", "voice": None})
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    aloud(heard, (1500, 5))
    assert room.looks and room.orders == []
    aloud(heard, (300, 700))
    room.obeys(("kitchen", "louder"))


@pytest.mark.parametrize("pause", [0, 1000])  # In one breath with the name, or later.
def test_a_stop_word_after_her_name_waits_for_no_other_recognizer(
    room: Room, device: sat.Satellite, hub: Hub, pause: int,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 800: "стоп"}
    room.words = RuntimeError("synthetic")
    heard, _ = listening(room, hub)
    spoken(heard, (900, 1000))
    aloud(heard, (240, 1000), (pause, 10), (100, 800), (50, 10))
    assert room.orders == []  # It may be «стоп таймер».
    aloud(heard, (400, 10))
    room.obeys(("kitchen", "stop", "http://hub/webhook"))
    room.shows("ready", "on", "again")
    if pause:
        assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    while (event := hub.read())[0] == "audio-chunk":
        pass
    assert event[:2] == ("run-pipeline", {"start_stage": "tts", "end_stage": "tts"})
    assert not device.asking and not device.known
    spoken(heard, (1500, 10))  # And nothing begins afterwards.
    assert not device.asking and hub.quiet()


@pytest.mark.parametrize("sounds, order", [
    (((100, 800), (700, 10)), "louder"),  # «Сделай погромче»
    (((3000, 10), (100, 800), (700, 10)), "louder"),  # After a long pause, too.
    (((3000, 10), (300, 900), (100, 800), (2500, 10)), None),  # «Свет сделай погромче»
    (((100, 800), (300, 10), (500, 900)), None),  # «Громче телевизор»
    (((300, 900), (100, 800), (3000, 10)), None)])  # «Свет сделай погромче»: that is long ago.
def test_a_step_of_the_volume_after_her_name_waits_for_no_other_recognizer(
    room: Room, device: sat.Satellite, hub: Hub, sounds: tuple[tuple[int, int], ...],
    order: str | None,
) -> None:
    room.fires = [1000]
    room.sounds = {1000: "вега", 800: "сделай погромче", 900: "телевизор"}
    room.words = RuntimeError("synthetic")

    def dreams(pcm: bytes, hint: str = "") -> tuple[str, float]:
        """It hears words in silence, too."""
        text, last = room.quick(pcm, hint)
        return (text, last) if text.strip("вега ") else ("это", len(pcm) / 32000 - 0.3)

    heard, _ = listening(room, hub)
    spoken(heard, (900, 1000))
    aloud(heard, (140, 1000))  # Any longer the rest of her name may be a word, too.
    device.quick = dreams
    aloud(heard, *sounds)
    room.obeys(*([("kitchen", order)] if order else []))


@pytest.mark.parametrize("text, order", [
    ("громкость пять", (5,)), ("назад", ("previous", "http://hub/webhook")),
    ("громкость двадцать", (3,)),  # «…пять»
    ("включи звук", None),  # It may have been «отключи звук»,
    ("сто", None)])  # and this «сто долларов».
def test_a_command_of_the_station_waits_for_no_other_recognizer(
    room: Room, hub: Hub, text: str, order: tuple[Any, ...] | None,
) -> None:
    room.fires, room.words = [1000], RuntimeError("synthetic")
    room.sounds = {1000: "вега", 800: text, 900: "пять"}
    heard, _ = listening(room, hub)
    spoken(heard, (900, 1000))
    more = ((250, 900),) if text.endswith("двадцать") else ()
    aloud(heard, (240, 1000), (300, 10), (350, 800), *more, (700, 10))
    room.obeys(*([("kitchen", *order)] if order else []))
    assert sat._plain(f"бега {text}") == ("" if order is None else text)


@pytest.mark.parametrize(("heard", "said"), [
    ("г кто такой пушкин", "кто такой пушкин"), ("ego ты меня любишь", "ты меня любишь"),
    ("эго как звучит корова", "как звучит корова"), ("pega новости", "новости"),
    ("города на букву а", "города на букву а"), ("его зовут саша", "его зовут саша")])
def test_the_end_of_her_name_is_no_word_of_a_request(heard: str, said: str) -> None:
    assert sat.ECHOED.sub("", heard) == said


@pytest.mark.parametrize("during", ["her speech", "the name"])
def test_a_stop_word_does_not_wait_for_a_recognizer_that_hangs(
    room: Room, device: sat.Satellite, hub: Hub, during: str,
) -> None:
    device.asker, answers = ThreadPoolExecutor(2), threading.Event()
    device.named = lambda pcm: answers.wait(10)
    room.fires, room.lasts = [1000], 5
    room.sounds = {1000: "бега" if during == "the name" else "много", 800: "стоп"}
    heard, _ = listening(room, hub)
    if during == "her speech":  # Something in it sounded like the name.
        hub.send("synthesize", {"text": "Осадков не ожидается", "voice": None})
        reply(hub, tone(400, 8000, 22050))
        room.speaks(1)
    else:  # She is about to answer something else.
        hub.send("audio-start", {"rate": 22050, "width": 2, "channels": 1})
        hub.send("audio-chunk", {}, tone(10, 8000, 22050))
    spoken(heard, (900, 1000))
    aloud(heard, (240, 1000), (100, 800), (450, 10))
    if during == "her speech":
        room.falls_silent(1)
        assert room.orders == []  # Nobody has called her.
    else:
        room.obeys(("kitchen", "stop", "http://hub/webhook"))
        answers.set()
        time.sleep(0.2)
        spoken(heard, (1500, 10))  # An answer that late changes nothing.
        assert not device.asking and not device.known
        room.shows("ready")
        hub.send("audio-stop", {"timestamp": 1})
        while hub.read()[0] != "played":
            pass
        assert room.played == []
    answers.set()


def test_a_late_refusal_of_the_name_leaves_the_microphone_open(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.asker, answers = ThreadPoolExecutor(2), threading.Event()
    device.named = lambda pcm: not answers.wait(10)
    room.fires = [1000]
    heard, _ = listening(room, hub)
    spoken(heard, (2500, 100))
    answers.set()  # By now it should have been asked twice more.
    for _ in range(3):
        time.sleep(0.2)
        spoken(heard, (100, 100))
    assert device.refused == 1 and not device.proposed and not device.looks


def test_a_fault_of_the_program_itself_is_named_in_the_log(
    room: Room, hub: Hub, capsys: Any,
) -> None:
    heard, _ = listening(room, hub)
    heard(tone(10, 100))
    room.detectors[-1].feed = lambda pcm: [][0]  # type: ignore[method-assign]
    with pytest.raises(IndexError):
        heard(tone(10, 100))
    assert '"event": "fault", "error": "IndexError"' in capsys.readouterr().err


def test_a_phrase_waits_for_an_answer_of_a_slow_recognizer(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.asker = ThreadPoolExecutor(2)
    answers, named = threading.Event(), device.named
    device.named = lambda pcm: answers.wait(10) and named(pcm)
    room.fires, room.words, room.sounds = [1000], "пауза", {800: "слово"}
    heard, _ = listening(room, hub)
    said(heard, (400, 800), (1200, 100))
    assert hub.quiet() and not device.asking
    answers.set()
    time.sleep(0.2)
    heard(tone(10, 100))  # The ring lights with the first sound after the answer,
    room.shows("ready", "on")
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    assert tone(400, 800) in hub.read()[2] + hub.read()[2]  # and all said meanwhile is there.
    aloud(heard, (500, 100))
    room.obeys(("kitchen", "pause", "http://hub/webhook"))


@pytest.mark.parametrize("sounds", [((100, 800), (100, 10), (400, 900)),  # «Стоп таймер»
                                    ((400, 900), (100, 800), (500, 10))])  # «Таймер стоп»
def test_a_stop_word_inside_a_command_does_not_end_it(
    room: Room, device: sat.Satellite, hub: Hub, sounds: tuple[tuple[int, int], ...],
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 900: "таймер", 800: "стоп"}
    heard, _ = listening(room, hub)
    spoken(heard, (900, 1000))
    aloud(heard, (240, 1000), *sounds)
    spoken(heard, (500, 10))
    assert room.orders == [] and device.asking


def test_the_volume_needs_no_name_while_she_speaks_and_moves_one_step_only(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.lasts, room.sounds = 12, {500: "сделай погромче", 600: "станет тише", 700: "громче"}
    heard, _ = listening(room, hub)
    hub.send("synthesize", {"text": "Станет тише", "voice": None})
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    aloud(heard, (400, 10), (200, 500), (1500, 10))
    room.obeys(("kitchen", "louder"))
    room.shows("ready", "on", "again", "on", speaking=True)  # Quasar shows the level meanwhile.
    aloud(heard, (300, 600))  # Her own words, over the loudspeaker.
    aloud(heard, (300, 700))
    device.told("louder")  # The station has heard it by itself, and is louder already.
    time.sleep(0.6)
    assert room.orders == [] and room.silenced == []
    room.falls_silent(0)


def test_a_reminder_is_understood_here_and_spoken_at_its_time(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, capfd: Any,
) -> None:
    monkeypatch.setattr(reminders, "RETRY_S", 0.05)
    hub.send("run-satellite")
    hub.send("transcript", {"text": "Напомни через час выключить духовку"})
    assert hub.read()[1] == {"start_stage": "tts", "end_stage": "tts"}  # The hub forgets it.
    room.speaks(1)
    assert {"хорошо", "напомню", "сегодня"} < device.script or "завтра" in device.script
    (key,) = device.reminders.due
    room.outcome = "off"  # It is tried until the station is there again, also without a hub.
    hub.close()
    device.reminders.change(set(), {key: time.time() - 1})
    deadline = time.monotonic() + 10
    while room.unheard <= reminders.TRIES and time.monotonic() < deadline:
        time.sleep(0.01)
    assert device.reminders.due and len(room.played) == 1
    room.outcome = "unknown"  # It sounds, but nothing confirms its end: not for ever.
    while device.reminders.due and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not device.reminders.due and len(room.played) == 1 + reminders.TRIES
    assert device.script == {"напоминаю", "выключить", "духовку"}
    assert "духовку" not in capfd.readouterr().err


@contextlib.contextmanager
def sounding(heard: Callable[[bytes], None]) -> Iterator[None]:
    """A room that goes on sounding, as fast as a real one."""
    over = threading.Event()

    def feed() -> None:
        while not over.wait(0.01):
            heard(tone(10, 100))

    thread = threading.Thread(target=feed)
    thread.start()
    try:
        yield
    finally:
        over.set()
        thread.join()


def due(device: sat.Satellite) -> None:
    """A timer of this station has run down."""
    now = time.time()
    device.alarms.change(set(), {f"timer {now:.2f} 60 - ": now})


def replies(hub: Hub, text: str) -> None:
    """She listens without her name; the hub writes down what it hears, and nothing else."""
    kind, data, _ = hub.read()
    while kind in {"audio-chunk", "played"}:  # The end of the last phrase, or of its answer.
        kind, data, _ = hub.read()
    assert (kind, data) == ("run-pipeline", {"start_stage": "asr", "end_stage": "asr"})
    assert hub.read()[0] == "audio-chunk"
    hub.send("voice-started", {"timestamp": 1})
    hub.send("voice-stopped", {"timestamp": 2})
    hub.send("transcript", {"text": text})


@pytest.fixture
def bedroom(device: sat.Satellite, room: Room, tmp_path: Path) -> Iterator[tuple[Any, Room]]:
    """Another station, and what it plays; the first one is in the kitchen."""
    there, state = Room(), tmp_path / "bedroom"
    state.mkdir()
    device.room, device.home["кухня"] = "кухня", device
    other = sat.Satellite(("localhost", 0), device.controller, "kitchen", b"client",
                          there, room.detector, room.named, room.recognized,  # type: ignore[arg-type]
                          room.quick, voice, (CHIME[0], bytes(CHIME[1])), state,
                          "http://hub/webhook", room="спальня", home=device.home)
    other.asker = AtOnce()
    other.start()
    yield other, there
    other.stop()
    other.join()


def test_what_she_is_to_remember_she_knows_in_every_room_and_tells_nobody_else(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], tmp_path: Path,
    capfd: Any,
) -> None:
    other, there = bedroom
    device.notes = other.notes = sat.notes.Notes(tmp_path / "notes.json", sat._log)
    device.refers = other.refers = True
    heard, _ = listening(room, hub)

    def forgotten() -> None:
        """By the hub, which need not hear of it."""
        while hub.read()[1] != sat.NOTHING:
            pass

    with sounding(heard):
        hub.send("transcript", {"text": "Запомни, что ключи от гаража в синей коробке."})
        forgotten()
        room.speaks(1)
        assert device.script == {"запомнила"}
        assert other.do(device.hub, "Где ключи от гаража?")
        forgotten()
        there.speaks(1)
        assert other.script == {"ключи", "от", "гаража", "в", "синей", "коробке"}
        assert device.known_here("Где ключи от машины?") is None  # Others may know that.
        hub.send("transcript", {"text": "Забудь всё, что я просил запомнить."})
        forgotten()
        replies(hub, "Да.")
        room.speaks(3)
    assert device.script == {"всё", "забыла"} and device.notes.kept == []
    asked = " ".join(map(str, [*room.music, *there.music, *room.orders]))  # Of Alice.
    assert "ключ" not in f"{asked} {capfd.readouterr().err}"


def test_words_for_another_room_are_said_there_and_confirmed_here(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, there = bedroom
    listening(room, hub)
    other.signs = {sat.signs.ON: CHIME}
    hub.send("transcript", {"text": "Передай в спальню, что чай готов."})
    assert hub.read()[1] == sat.NOTHING  # The hub need not think about it.
    there.speaks(2)
    assert there.played[0] == CHIME and other.script == {
        "сообщение", "с", "кухни", "чай", "готов"}
    assert there.loud[1][0] == loudness.least("station-mini3", 0)
    room.speaks(1)
    assert device.script == {"передала"}
    there.outcome = "off"
    hub.send("error", {"code": "validation-error", "text": "synthetic"})
    device.pass_on(sat.rooms.Message([], "чай готов"), device.hush)
    room.speaks(2)
    assert device.script == {"не", "получилось", "передать", "в", "спальню"}
    monkeypatch.setattr(sat, "BRINGS_S", 0.3)
    there.outcome = "applied"
    other.free.clear()  # Somebody is talking to her there: then it waits, though not for ever.
    began = time.monotonic()
    assert other.bring("Чай готов.", False) == "" and time.monotonic() - began > 0.3


def test_a_question_to_another_room_brings_its_answer_back(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room],
) -> None:
    other, there = bedroom
    hub_there = Hub(other.server_address[1])
    heard, _ = listening(room, hub_there)
    with sounding(heard):
        asks = threading.Thread(target=device.own("спроси в спальне кто будет чай"))
        asks.start()
        replies(hub_there, "я буду")
        room.speaks(1)
        assert device.script == {"из", "спальни", "ответили", "я", "буду"}
        assert other.script == {"с", "кухни", "спрашивают", "кто", "будет", "чай"}
        assert soon(lambda: other.unlit() >= 0), "the light still thinks there"
        asks.join()
    hub_there.close()


@pytest.mark.parametrize("said, answers, says", [
    *(("спроси у маши где пульт", {"спальня": here, "зал": there}, says) for here, there, says in (
        ("на столе", "", "Из спальни ответили: на столе."), ("", "", "Никто не ответил."),
        (None, "у меня", "Из зала ответили: у меня."),
        (None, "", "Не получилось передать в спальню."))),
    ("позови машу обедать", {"спальня": "", "зал": ""}, "Передала.")])
def test_who_may_be_in_any_room_is_asked_or_called_in_all_of_them(
    device: sat.Satellite, monkeypatch: Any, said: str, answers: dict[str, str | None], says: str,
) -> None:
    told, heard = list[str](), list[tuple[str, str, bool]]()
    monkeypatch.setattr(device, "say", lambda text, *_: told.append(text))

    def other(room: str) -> Any:
        return SimpleNamespace(peace=SimpleNamespace(until=0), bring=lambda text, asks: (
            heard.append((room, text, asks)), answers[room])[1])

    device.room = "кухня"
    device.home = {device.room: device} | {room: other(room) for room in answers}
    what = sat.rooms.message(said, device.home)
    assert what is not None
    device.pass_on(what, device.hush)
    asks = said.startswith("спроси")
    assert told == [says] and sorted(heard) == [(room, (
        "Вопрос с кухни для маши: где пульт?" if asks else "С кухни зовут машу обедать."), asks)
        for room in sorted(answers)]


def test_a_cry_for_help_waits_for_nothing(device: sat.Satellite, monkeypatch: Any) -> None:
    told, heard = list[str](), list[str]()
    monkeypatch.setattr(sat.Satellite, "late", True)
    monkeypatch.setattr(device, "say", lambda text, *_: told.append(text))
    monkeypatch.setattr(device, "ask", lambda *_, **__: pytest.fail("she asks back"))
    there: Any = SimpleNamespace(peace=SimpleNamespace(until=time.time() + 60),
                                 bring=lambda text, asks: heard.append(text) or "")
    device.room, device.home = "кухня", {"кухня": device, "спальня": there}
    what = sat.rooms.message("Вега, позови на помощь!", device.home)
    assert what is not None
    device.pass_on(what, device.hush)
    assert heard == ["С кухни зовут на помощь."] and told == ["Передала."]


def test_whoever_has_named_the_hour_need_not_be_there_to_say_it_again(
    device: sat.Satellite, monkeypatch: Any,
) -> None:
    told, heard = list[str](), list[str]()
    monkeypatch.setattr(sat.Satellite, "late", True)
    monkeypatch.setattr(device, "say", lambda text, *_: told.append(text))
    monkeypatch.setattr(device, "calm", lambda hush: True)
    monkeypatch.setattr(device, "ask", lambda *_, **__: pytest.fail("she asks an empty room"))
    there: Any = SimpleNamespace(peace=SimpleNamespace(until=0),
                                 bring=lambda text, asks: heard.append(text) or "")
    device.room, device.home = "кухня", {"кухня": device, "спальня": there}
    device.perform("позови всех спать", True)  # «В одиннадцать вечера позови всех спать».
    assert heard == ["С кухни зовут всех спать."] and told == ["Передала."]


@pytest.mark.parametrize("asks", [True, lambda said: ""])
def test_who_has_not_understood_what_is_brought_hears_it_again(
    device: sat.Satellite, monkeypatch: Any, asks: Any,
) -> None:
    replies, said = ["Что?", "Повтори, пожалуйста.", "Я буду."], list[str]()
    monkeypatch.setattr(device, "ask", lambda text, **_: (replies.pop(0), b""))
    monkeypatch.setattr(device, "tell", lambda text, *_, **__: said.append(text) or True)
    assert device.bring("Кто будет чай?", asks) == "Я буду."
    assert said == ["Кто будет чай?"] * 3 and not replies


@pytest.mark.parametrize("asks, linked", [(True, False), (lambda said: "Ответила.", True)])
def test_nothing_is_asked_after_what_somebody_has_cut_off_or_in_a_call(
    device: sat.Satellite, monkeypatch: Any, asks: Any, linked: bool,
) -> None:
    asked = list[str]()
    monkeypatch.setattr(device, "ask", lambda text, **_: asked.append(text))
    if linked:
        monkeypatch.setattr(sat.Satellite, "linked", True)
    else:
        monkeypatch.setattr(device, "announce", lambda text: device.silence())
    assert device.bring("Кто будет чай?", asks) == "" and not asked


def test_her_own_voice_from_another_room_answers_no_message(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, sent = bedroom[0], list[str]()

    def ask(text: str, **_: Any) -> tuple[str, bytes]:
        device.waits = time.monotonic() - 1  # Then «да» began, which is what sounds like that.
        return "Да.", b""

    monkeypatch.setattr(device, "ask", ask)
    monkeypatch.setattr(device, "announce", lambda text: True)
    monkeypatch.setattr(device, "tell", lambda text: True)
    for heard in (lambda: other.talking.set(), lambda: other.fall_silent()):
        heard()
        assert device.bring("Саша едет домой.", lambda said: sent.append(said) or "Есть.") == ""
        assert sent == []
    other.ceased -= 5
    assert device.bring("Саша едет домой.", lambda said: sent.append(said) or "Есть.") == "Да."
    assert sent == ["Да."]


def test_a_talk_begun_right_after_a_message_holds_nothing_up(
    device: sat.Satellite, monkeypatch: Any,
) -> None:
    over, talks = threading.Event(), threading.Event()
    monkeypatch.setattr(device, "both", lambda *_: (talks.set(), over.wait(10)))

    def ask(text: str, **_: Any) -> tuple[str, bytes]:
        device.hailed = True
        return "давай поговорим", b""

    monkeypatch.setattr(device, "ask", ask)
    began = time.monotonic()
    assert device.bring("Саша едет домой.", lambda said: "") == "давай поговорим"
    assert talks.wait(5) and time.monotonic() - began < 5
    over.set()


def test_who_has_just_asked_for_peace_hears_what_has_come_meanwhile_later(
    device: sat.Satellite, bedroom: tuple[Any, Room],
) -> None:
    other, there = bedroom
    for works, says in (
            (partial(device.pass_on, sat.rooms.Message(["спальня"], "чай готов"), device.hush),
             "Хорошо, передам позже."),
            (partial(device.tidings, "Печать закончена."), "")):
        kept, other.known = len(other.peace.mail), True
        work = threading.Thread(target=works)
        work.start()
        time.sleep(0.3)  # It waits until nobody talks to her there.
        other.peace.wish("не беспокой меня два часа")()
        other.known = False
        work.join(10)
        assert len(other.peace.mail) == kept + 1 and not there.played
        assert says in device.uttered[0]
        other.peace.change({sat.peace.TIMED}, None)


def test_a_word_of_the_cook_right_after_a_message_is_the_recipes(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes, monkeypatch: Any,
) -> None:
    cookbook.goes(None, recipes.Place("борщ", 6, 0, time.time() - 30.5, "kitchen", False))
    replies = [None, ("Дальше.", b"")]
    monkeypatch.setattr(device, "ask", lambda text, **_: replies.pop() if replies else None)
    heard, _ = listening(room, hub)
    with sounding(heard):
        assert device.bring("Саша едет домой.", lambda said: "") == "Дальше."
        assert soon(lambda: cookbook.place(device).step == 1)


def test_a_stop_for_what_rings_is_no_reply(room: Room, device: sat.Satellite, hub: Hub) -> None:
    heard, _ = listening(room, hub)
    got = list[Any]()
    with sounding(heard):
        asks = threading.Thread(target=lambda: got.append(device.ask("Что передать?")))
        asks.start()
        assert soon(lambda: device.asking, 8)
        due(device)
        assert soon(lambda: device.alarms.ringing and CHIME in room.played, 8)
        replies(hub, "Стоп.")
        assert soon(lambda: not device.alarms.ringing, 8)
        replies(hub, "Ужин готов.")
        asks.join(10)
    assert got and got[0][0] == "Ужин готов."


def test_she_is_busy_from_her_question_until_the_reply(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    room.lasts = 0.3
    with sounding(heard):
        asks = threading.Thread(target=device.ask, args=("Что передать?",))
        asks.start()
        assert soon(lambda: device.talking.is_set(), 8)
        while not device.asking:
            assert device.busy
            time.sleep(0.005)
        replies(hub, "Ничего.")
        asks.join(10)
    device.mind.put("off")  # As whoever has asked does it.
    assert soon(lambda: not device.busy)


def family(folder: Path, *stations: Any) -> tuple[sat.letters.Letters, dict[str, list[float]]]:
    """Саша and Маша are known, and messages are kept for them; whose voice everything has now."""
    speaks = {"now": SASHA}
    people = owners.Owners(folder / "owners.json", lambda pcm: speaks["now"], "", stations[0].log)
    people.change(set(), {"Саша": {"": [1, *SASHA]}, "Маша": {"": [1, *MASHA]}})
    left = sat.letters.Letters(folder / "letters.json", people, stations[0].log)
    for each in stations:
        each.people, each.letters, each.clip = people, left, bytes(2)
    return left, speaks


SASHA, MASHA, GUEST = [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]


def test_what_is_left_for_an_owner_waits_until_she_hears_that_voice(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], tmp_path: Path,
    monkeypatch: Any, capfd: Any,
) -> None:
    other, there = bedroom
    monkeypatch.setattr(other, "ask", lambda text, **_: None)
    monkeypatch.setattr(sat, "HANDS_S", 0.1)
    left, speaks = family(tmp_path, device, other)
    hub_there = Hub(other.server_address[1])
    heard, _ = listening(room, hub)
    heard_there, _ = listening(room, hub_there)
    with sounding(heard), sounding(heard_there):
        hub.send("transcript", {"text": "Передай Маше, что ужин готов."})
        there.speaks(1)
        assert other.script == {"маша", "саша", "просит", "передать", "ужин", "готов"}
        room.speaks(2)  # Nobody has answered there.
        assert device.script == {"никто", "не", "ответил", "передам", "маше", "как", "только",
                                 "услышу"}
        hub_there.send("transcript", {"text": "повтори"})  # Somebody else talks to her there.
        there.speaks(2)
        time.sleep(0.5)
        assert len(there.played) == 2 and len(left.kept) == 1
        speaks["now"] = MASHA
        hub_there.send("transcript", {"text": "повтори"})
        there.speaks(4)  # First comes what she was asked for.
        assert other.script == {"маша", "саша", "просит", "передать", "ужин", "готов"}
        until = time.monotonic() + 5
        while left.kept and time.monotonic() < until:
            time.sleep(0.01)
        assert left.kept == []
        hub_there.send("transcript", {"text": "есть для меня сообщения"})
        there.speaks(5)
        assert other.script == {"сообщений", "нет"}
        hub_there.send("transcript", {"text": "передай саше когда он придёт спасибо"})
        there.speaks(6)
        hub_there.send("transcript", {"text": "не передавай саше"})
        there.speaks(7)
        assert other.script == {"хорошо", "не", "передам"} and left.kept == []
        assert len(room.played) == 2  # «Когда придёт» was not said here.
    hub_there.close()
    log = capfd.readouterr().err.casefold()
    assert "voice" in log and not any(word in log for word in ("маш", "саш", "ужин"))


def test_who_answers_in_another_room_ends_a_message(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], tmp_path: Path, monkeypatch: Any,
) -> None:
    other, there = bedroom
    people = owners.Owners(tmp_path / "owners.json", lambda pcm: [1], "", device.log)
    people.change(set(), {"Маша": {"": [1, 1]}})
    left = device.letters = sat.letters.Letters(tmp_path / "letters.json", people, device.log)
    for count, (reply, kept) in enumerate((("иду", 0), ("её нет дома", 1)), 1):
        monkeypatch.setattr(other, "ask", lambda text, reply=reply, **_: (reply, b""))
        work = device.own("передай маше что ужин готов")
        assert work is not None
        work()
        room.speaks(2 * count)  # That she passes it on, too.
        assert device.script >= {"из", "спальни", "ответили"} and len(left.kept) == kept
        assert ("передам" in device.script) is bool(kept)
    monkeypatch.setattr(sat.Satellite, "late", True)  # Who sleeps there is not woken.
    device.post(left, sat.letters.Wish("leave", "Маша", "ужин готов"), device.hush)
    assert len(left.kept) == 2 and len(there.played) == 2


def test_a_message_for_two_is_kept_for_both_if_she_has_no_voice_there(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], tmp_path: Path,
) -> None:
    other, _ = bedroom
    left, _ = family(tmp_path, device, other)

    def fails(text: str) -> Any:
        raise OSError

    other.synthesized = fails
    work = device.own("передай маше и саше что ужин готов")
    assert work is not None
    work()
    room.speaks(2)
    assert device.script >= {"передам", "маше", "и", "саше"}
    assert [sat.letters.told([each], datetime.now()) for each in left.kept] == [
        "Маша, вам просили передать: ужин готов.", "Саша, вам просили передать: ужин готов."]
    work = device.own("отмени сообщение")
    assert work is not None
    work()
    assert left.kept == []


@pytest.mark.parametrize(("said", "who"), [("кого ты знаешь", GUEST), ("кто я", SASHA)])
def test_a_message_is_told_to_nobody_else(
    device: sat.Satellite, room: Room, hub: Hub, tmp_path: Path, monkeypatch: Any, said: str,
    who: list[float],
) -> None:
    monkeypatch.setattr(sat, "HANDS_S", 0.1)
    left, speaks = family(tmp_path, device)
    heard, _ = listening(room, hub)
    with sounding(heard):
        speaks["now"] = MASHA  # She asks something and goes.
        hub.send("transcript", {"text": "сколько будет дважды два"})
        room.speaks(1)
        left.change([], [sat.letters.letter("Маша", "", datetime.now(), "подарок в шкафу")])
        speaks["now"] = who
        hub.send("transcript", {"text": said})
        room.speaks(2)
        time.sleep(0.7)
    assert len(room.played) == 2 and len(left.kept) == 1


def test_an_order_that_ends_a_game_is_of_whoever_gives_it(
    device: sat.Satellite, tmp_path: Path,
) -> None:
    _, speaks = family(tmp_path, device)
    device.listen_to("загадай загадку", device.clip)

    def asks(text: Any, leisure: int = 1) -> tuple[str, bytes]:
        speaks["now"] = MASHA
        return "напомни завтра в девять полить цветы", bytes(2)

    device.ask = asks  # type: ignore[method-assign]
    work = device.own("загадай загадку")
    assert work is not None
    work()
    assert [key.rpartition("\t")[2] for key in device.reminders.due] == ["Маша"]


def test_a_word_in_one_breath_with_her_name_is_nobodys_voice(
    device: sat.Satellite, room: Room, hub: Hub, tmp_path: Path,
) -> None:
    family(tmp_path, device)
    device.listen_to("который час", device.clip)
    assert device.speaker() == "Саша"
    heard, _ = listening(room, hub)
    heard(tone(10, 100))
    device.proposed, device.ended = [device.fed], "стоп"  # Before her name is known for sure.
    heard(tone(10, 100))
    assert device.request == "стоп" and device.speaker() == ""


def test_a_message_that_was_cut_off_waits_for_the_next_time(
    device: sat.Satellite, room: Room, tmp_path: Path,
) -> None:
    left, _ = family(tmp_path, device)
    left.change([], [sat.letters.letter("Маша", "", datetime.now(), "забери торт")])
    room.lasts = 5
    tells = threading.Thread(target=device.deliver, args=(left, left.kept, device.hush))
    tells.start()
    room.speaks(1)
    device.silence()
    tells.join()
    assert len(left.kept) == 1
    room.lasts = 0
    device.deliver(left, left.kept, device.hush)
    assert left.kept == []


def test_what_nobody_has_asked_for_waits_until_her_question_is_answered(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    told = list[Any]()
    with sounding(heard):
        asks = threading.Thread(target=lambda: told.append(device.ask("Кто там?")))
        asks.start()
        room.speaks(1)
        others = [threading.Thread(target=work) for work in (
            partial(device.announce, "Напоминаю: чай."),
            partial(device.bring, "Ужин готов.", False))]
        for each in others:
            each.start()
        time.sleep(0.7)
        assert len(room.played) == 1
        replies(hub, "Я.")
        for each in (asks, *others):
            each.join()
    assert told[0][0] == "Я." and len(room.played) == 3


def test_the_hub_gets_no_words_of_a_reply(
    device: sat.Satellite, room: Room, hub: Hub, scribe: sat.Scribe,
) -> None:
    room.sounds, room.words = {800: "код семь два"}, "Код семь два."
    heard, _ = listening(room, hub)
    told = list[Any]()
    asks = threading.Thread(target=lambda: told.append(device.ask("")))
    asks.start()
    with sounding(heard):
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "asr"}
    recorder = Recorder(scribe)
    aloud(heard, (900, 800), (2500, 100))
    while (event := hub.read())[0] != "audio-stop":
        recorder.hears(event[2])
    written = recorder.writes()
    hub.send("transcript", {"text": written})
    asks.join()
    assert written == sat.ANSWERED and told[0][0] == "Код семь два."


@pytest.mark.parametrize("words, asks, done", [
    ("Вега! Который час?", lambda said: "", ["Который час?"]),
    ("Который час?", lambda said: "", []),
    ("Вега! Который час?", True, ["Который час?"])])  # A question from another room.
def test_a_request_instead_of_an_answer_to_a_message_needs_her_name(
    device: sat.Satellite, room: Room, hub: Hub, scribe: sat.Scribe, monkeypatch: Any,
    words: str, asks: Any, done: list[str],
) -> None:
    room.sounds, room.words = {800: words.lower().replace("!", "")}, words
    heard, _ = listening(room, hub)
    got = list[str]()
    monkeypatch.setattr(device, "both", lambda said, two, hush, unknown: got.append(said))
    brings = threading.Thread(target=device.bring, args=("Буду через час.", asks))
    brings.start()
    with sounding(heard):
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "asr"}
    recorder = Recorder(scribe)
    aloud(heard, (900, 800), (2500, 100))
    while (event := hub.read())[0] != "audio-stop":
        recorder.hears(event[2])
    hub.send("transcript", {"text": recorder.writes()})
    brings.join()
    assert got == done


def test_at_night_words_for_another_room_have_to_be_confirmed(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, there = bedroom
    answers: list[Any] = [("нет", b""), None, ("да передавай", b"")]
    monkeypatch.setattr(sat.Satellite, "late", True)
    monkeypatch.setattr(device, "ask", lambda text, **_: answers.pop(0))
    for said in range(1, 4):
        device.pass_on(sat.rooms.Message(["спальня"], "чай готов"), device.hush)
        room.speaks(said)
        assert len(there.played) == (said == 3) and ("передаю" in device.script) == (said < 3)
    answers += [("ужин готов", b""), ("да", b"")]  # What is missing is asked for, too.
    device.pass_on(sat.rooms.Message(["спальня"], ""), device.hush)
    assert "ужин" in other.script and answers == []


def test_where_nobody_is_to_be_disturbed_a_message_waits(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, there = bedroom
    asked, answers = list[str](), [("да", b""), None, ("нет, потом передай", b"")]
    monkeypatch.setattr(device, "ask", lambda text, **_: (
        asked.append(text), answers.pop(0))[1])
    other.peace.wish("не беспокоить")()
    for said, words in enumerate(("чай готов", "суп готов", "ужин готов"), 1):
        device.pass_on(sat.rooms.Message(["спальня"], words), device.hush)
        room.speaks(said)
        assert "спальне просили не беспокоить" in asked[-1]
        assert len(there.played) == 1 and len(other.peace.mail) == said - 1
    assert device.script == {"хорошо", "передам", "позже"}
    answers.append(None)  # A question is not kept.
    device.pass_on(sat.rooms.Message(["спальня"], "кто будет чай", asks=True), device.hush)
    assert "Всё равно спросить" in asked[-1] and len(other.peace.mail) == 2
    brought = list[str]()
    device.home["зал"] = SimpleNamespace(  # type: ignore[assignment]
        room="зал", peace=SimpleNamespace(until=0), says_it=lambda: False, linked=False,
        bring=lambda text, asks: (brought.append(text), "")[1], shares=lambda when: None)
    device.pass_on(sat.rooms.Message([], "пора ехать"), device.hush)  # To everybody.
    assert len(asked) == 4 and len(brought) == 1 and len(other.peace.mail) == 3
    assert device.script >= {"передала", "спальне", "просили", "не", "беспокоить", "позже"}
    del device.home["зал"]


def test_what_has_waited_comes_when_somebody_may_be_disturbed_again(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, there = bedroom
    monkeypatch.setattr(sat, "HANDS_S", 0.1)
    hub_there = Hub(other.server_address[1])
    heard, _ = listening(room, hub_there)
    with sounding(heard):
        hub_there.send("transcript", {"text": "Не беспокой меня два часа."})
        there.speaks(1)
        assert other.script == {"хорошо", "не", "беспокою", "два", "часа"} and other.asleep
        assert other.peace.keep("Сообщение из кухни: чай готов.")
        hub_there.send("transcript", {"text": "Можно беспокоить."})
        there.speaks(3)
        assert other.script >= {"пока", "вас", "не", "беспокоили", "чай", "готов"}
        assert not other.asleep
        hub_there.send("transcript", {"text": "Не беспокоить."})
        there.speaks(4)
        other.peace.keep("Сообщение из кухни: суп готов.")
        late = time.time() + 86400
        monkeypatch.setattr(other.peace, "now", lambda: late)
        time.sleep(1.2)  # After an open end it waits for somebody.
        assert len(there.played) == 4
        hub_there.send("transcript", {"text": "повтори"})
        there.speaks(6)
        assert other.script >= {"суп", "готов"}
    until = time.monotonic() + 5
    while other.peace.mail and time.monotonic() < until:
        time.sleep(0.01)
    assert not other.peace.mail
    hub_there.close()


def test_what_she_says_by_herself_is_said_in_every_room_or_told_once_later(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any, capfd: Any,
) -> None:
    other, there = bedroom
    device.waits = time.monotonic()  # Somebody has just said what needs no answer.
    assert device.tidings("Печать закончена.") == ["", ""]
    room.speaks(1)
    there.speaks(1)
    assert '"answers"' not in capfd.readouterr().err
    other.peace.wish("тихий час")()
    assert device.tidings("Суп готов.") == [""] and len(there.played) == 1
    assert not device.peace.mail and len(other.peace.mail) == 1
    monkeypatch.setattr(sat.Satellite, "late", True)
    assert device.tidings("Принтер остановился.") is None and len(room.played) == 2
    assert len(device.peace.mail) == 1 and len(other.peace.mail) == 2
    told = list[tuple[Any, ...]]()
    monkeypatch.setattr(device, "tell", lambda *args: told.append(args) or True)
    device.peace.hand_out()  # Whoever is awake hears it no louder than an answer.
    assert told[0][0].endswith("Принтер остановился.") and told[0][2:] == (None,)
    assert not device.peace.mail and len(other.peace.mail) == 1  # And there nobody hears it again.


def test_enough_is_no_reason_to_tell_what_has_waited(
    device: sat.Satellite, monkeypatch: Any,
) -> None:
    told = list[str]()
    monkeypatch.setattr(sat, "HANDS_S", 0.05)
    monkeypatch.setattr(device.peace, "tell", lambda text: told.append(text) or True)
    device.hub = line = SimpleNamespace(send=lambda *_: None)  # type: ignore[assignment]
    device.peace.keep("Сообщение с кухни: чай готов.", missed=True)
    device.do(line, "Хватит")  # type: ignore[arg-type]
    time.sleep(0.5)
    assert not told
    device.do(line, "Сколько времени")  # type: ignore[arg-type]
    assert soon(lambda: told)


def test_what_has_waited_comes_after_the_question_of_the_morning(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    monkeypatch.setattr(device, "through", lambda words, **_: "Тепло." if "погода" in words else "")
    monkeypatch.setattr(device.agenda, "today", lambda: "")
    device.peace.wish("не беспокоить")()
    device.peace.keep("Сообщение с кухни: чай готов.")
    heard, _ = listening(room, hub)
    with sounding(heard):
        day = threading.Thread(target=device.day, args=("morning", device.hush))
        day.start()
        assert soon(lambda: device.asking, 15)
        assert not any("чай" in each for each in said) and "новости" in said[-1]
        replies(hub, "Нет.")
        day.join(10)
        assert soon(lambda: "чай готов" in said[-1], 8)


def test_what_she_says_by_herself_waits_if_she_has_no_voice(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat.Satellite, "bring", lambda *_: None)
    assert device.tidings("Печать закончена.") is None
    assert device.peace.mail == bedroom[0].peace.mail != []


@pytest.fixture
def telegram(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any, tmp_path: Path,
) -> list[str]:
    """What goes out to Саша, who may write to this home of two rooms."""
    sent = list[str]()
    device.phone = bedroom[0].phone = letterbox = sat.phone.Phone(
        "1:x", "", tmp_path / "phone.json", sat._log, device.closing)
    letterbox.chats = {"12345": "Саша"}
    monkeypatch.setattr(letterbox, "send", lambda chat, text: sent.append(text) or True)
    return sent


def test_a_message_from_a_telephone_is_told_in_every_room_and_answered_from_there(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], telegram: list[str],
    monkeypatch: Any, capfd: Any,
) -> None:
    other, there = bedroom
    for station, words in ((device, "Ответь, что ужин в восемь."), (other, "Опять он опаздывает.")):
        monkeypatch.setattr(station, "ask", lambda text, dictates, words=words: (words, b""))
    assert device.phone is not None
    monkeypatch.setattr(device.phone, "_call", lambda method, **more: True)
    device.phone._hears({
        "chat": {"id": 12345, "type": "private"}, "text": "буду\nчерез час \"$(id)\"",
        "date": time.time(), "message_id": 7}, lambda: "", device.tidings)
    room.speaks(2)
    there.speaks(1)
    assert telegram == ["ужин в восемь"]
    assert device.script == {"ответила", "ужин", "в", "восемь"}
    assert {"телеграма", "саши", "буду", "через", "час"} <= other.script
    told = capfd.readouterr().err
    assert '"event": "message"' in told
    assert not any(word in told for word in ("буду", "ужин", "опаздывает", "Саш", "12345"))


def test_what_is_written_to_somebody_is_one_wish_and_nobody_else_hears_of_it(
    device: sat.Satellite, room: Room, hub: Hub, telegram: list[str], tmp_path: Path,
) -> None:
    people = SimpleNamespace(voices={"Саша": {}}, wish=lambda words: None, who=lambda *_: "")
    device.letters = sat.letters.Letters(tmp_path / "letters.json", people, sat._log)  # type: ignore[arg-type]
    told = list[Any]()
    line: Any = SimpleNamespace(send=lambda *more: told.append(more))
    for at, (said, text) in enumerate((
            ("Напиши Саше, что ужин готов и купи хлеб.", "ужин готов и купи хлеб"),
            ("Передай Саше в телеграм, что поезд в 18:05.", "поезд в 18:05")), 1):
        assert device.do(line, said)
        room.speaks(at)
        assert telegram == [text] and "написала" in device.script
        assert device.previous[0] == "" and device.goes_on("а маше") == ""
        telegram.clear()
    assert told == [("run-pipeline", sat.NOTHING)] * 2 and not device.letters.kept
    work = device.known_here("Передай Саше, что ужин готов.")  # That waits at home for Саша.
    assert work is not None and work.func == device.post


def test_an_order_behind_a_message_is_carried_out_here(
    device: sat.Satellite, telegram: list[str], monkeypatch: Any,
) -> None:
    did = list[str]()
    monkeypatch.setattr(device, "through", lambda words, **_: did.append(words) or "Включила")
    line: Any = SimpleNamespace(send=lambda *_: None)
    assert device.do(line, "Напиши Саше, что я задержусь, и включи свет.")
    assert soon(lambda: did) and telegram == ["я задержусь"] and did == ["включи свет."]
    # What else is to be told belongs to the message.
    assert device.do(line, "Скажи Саше в телеграм, что ужин готов и что купить.")
    assert soon(lambda: len(telegram) > 1) and telegram[1] == "ужин готов и что купить"
    assert len(did) == 1


def test_a_message_that_waits_is_heard_once_and_then_answered(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], telegram: list[str],
) -> None:
    other, letterbox = bedroom[0], device.phone
    assert letterbox is not None
    letterbox.chats["23456"] = "Маша"

    def comes(chat: int, text: str) -> None:
        letterbox._hears({"chat": {"id": chat, "type": "private"}, "text": text,
                          "date": time.time(), "message_id": 7}, lambda: "", device.tidings)

    def says(said: str) -> str:
        work = device.known_here(said)
        assert work is not None
        work()
        return device.uttered[0]

    for each in device, other:
        each.peace.wish("не беспокой меня два часа")()
    comes(12345, "приеду в семь")
    comes(23456, "купите билет")
    assert len(device.peace.mail) == len(other.peace.mail) == 2
    assert says("Что там писала Маша?") == "Сообщение из Телеграма от Маши: купите билет."
    assert len(device.peace.mail) == len(other.peace.mail) == 1
    assert says("Ответь, что купим.") == "Написала Маше: купим."
    device.peace.change({sat.peace.TIMED}, None)
    device.peace.hand_out()  # As the clock does it.
    assert "от Саши: приеду в семь." in device.uttered[0] and not other.peace.mail
    assert says("Ответь, что ждём.") == "Написала Саше: ждём."


def test_what_others_know_is_asked_of_them_before_the_hub(device: sat.Satellite) -> None:
    device.knows = [SimpleNamespace(wish=lambda words: (
        (lambda: "Ещё час.") if words == "сколько еще печатать" else None))]
    work = device.known_here("Сколько ещё печатать?")
    assert work is not None and work.args[0]() == "Ещё час."
    assert device.known_here("Сколько ещё ждать?") is None


def test_a_reminder_beside_an_entry_in_the_calendar_is_of_that_entry(
    device: sat.Satellite,
) -> None:
    entry, reminds = device.split("добавь в календарь врач послезавтра в десять и напомни за час")
    assert entry == "добавь в календарь врач послезавтра в десять"
    assert reminds.startswith("напомни ") and reminds.endswith(" в девять утра врач")
    assert device.split("поставь таймер на час и напомни за день") == [
        "поставь таймер на час", "напомни за день"]


def test_two_questions_to_one_who_knows_both_are_one(
    device: sat.Satellite, monkeypatch: Any,
) -> None:
    device.knows = [SimpleNamespace(wish=lambda words: (
        str if words == "что печатает принтер и сколько осталось" else None))]
    did = queue.SimpleQueue[Any]()
    monkeypatch.setattr(device, "guarded", did.put)
    hub = SimpleNamespace(send=lambda *_: None)
    assert device.do(hub, "Что печатает принтер и сколько осталось?")  # type: ignore[arg-type]
    assert did.get(timeout=5).func == device.attune


def test_the_peace_of_another_room_is_asked_for_and_ended_from_here(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, _ = bedroom
    device.hub = SimpleNamespace(send=lambda *_: None)  # type: ignore[assignment]
    for at, (words, calm, script) in enumerate((
            ("Включи тихий час в спальне до полуночи", True, {"до", "двенадцати", "ночи"}),
            ("В спальне можно беспокоить?", True, {"включён"}),  # That only asks.
            ("Выключи режим не беспокоить в спальне", False, {"снова", "на", "связи"}),
            ("Режим не беспокоить везде", True, {"не", "беспокою"})), 1):
        assert device.do(device.hub, words)  # type: ignore[arg-type]
        room.speaks(at)
        assert bool(other.peace.until) == calm and device.script >= script
        assert not device.later.due
    assert device.peace.until
    monkeypatch.setattr(device, "both", lambda *_: None)
    device.greet("morning", "какая погода", device.hush)  # Whoever says that is up.
    assert not device.peace.until and other.peace.until


def test_nothing_begins_everywhere_where_nobody_is_to_be_disturbed(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room],
) -> None:
    other, _ = bedroom
    rings = {device: list[tuple[Any, ...]](), other: list[tuple[Any, ...]]()}
    for each, ring in rings.items():
        each.modes = sat.modes.Modes(lambda *light, ring=ring: ring.append(light), None, 6)
    other.peace.wish("не беспокоить")()
    for words, here, there in (
            ("включи лава-лампу везде", 1, 0), ("включи лава-лампу в спальне", 1, 1),
            ("включи лава-лампу везде", 2, 1), ("погаси колонку везде", 3, 2)):
        work = device.own(words)
        assert work is not None
        work()
        assert [len(ring) for ring in rings.values()] == [here, there], words


def test_another_station_does_there_what_it_is_told_from_here(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room],
) -> None:
    other, there = bedroom
    device.signs = {sat.signs.ON: CHIME}
    for said, here in (("сделай тише в спальне", False), ("сделай громче на кухне", True)):
        work = device.own(said)
        assert work is not None
        work()
        room.obeys(("kitchen", "louder" if here else "quieter"))
    room.speaks(1)  # Whoever tells another station something hears here that it was done.
    work = device.own("поставь будильник в спальне на семь утра")
    assert work is not None and not other.alarms.due  # To look at it does nothing yet.
    work()
    assert len(other.alarms.due) == 1 and not device.alarms.due
    assert device.own("включи свет в спальне") is None  # The hub knows which one that is.


@pytest.mark.parametrize(("said", "asks", "reply", "answer"), [
    ("напомни позвонить маме", "Когда напомнить?", "Завтра восемь утра.",
     "Хорошо, напомню завтра в восемь утра: позвонить маме."),
    ("разбуди меня", "На какое время поставить будильник?", "Все.", "Разбужу завтра в семь утра."),
    ("разбуди меня", "На какое время поставить будильник?", "Всем, нет, в половине восьмого.",
     "Разбужу завтра в семь тридцать утра."),
    ("разбуди меня", "На какое время поставить будильник?", "восемь, ой, девять",
     "Разбужу завтра в девять утра.")])
def test_a_bare_hour_answers_when(device: sat.Satellite, monkeypatch: Any, said: str, asks: str,
                                  reply: str, answer: str) -> None:
    """The recognizer seldom hears «в» at the beginning, and «все» for «в семь»."""
    asked, told = list[str](), list[str]()
    monkeypatch.setattr(device, "ask", lambda text, **_: (asked.append(text) or reply, b""))
    monkeypatch.setattr(device, "say", lambda text, *_, **__: told.append(text))
    late = datetime.now().replace(hour=22, minute=15).timestamp()
    device.reminders.now = device.alarms.now = lambda: late
    work = device.own(said)
    assert work is not None
    work()
    assert asked == [asks] and told == [answer]


@pytest.mark.parametrize("said, replies, answer, left", [
    # Whoever repeats what she asks about answers her, too.
    ("отмени напоминание", "Отмени первое.", "Удалила напоминание: чай.", ["хлеб"]),
    ("отмени напоминание", "удали про хлеб", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "то, что в девять", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "отмени первая", "Удалила напоминание: чай.", ["хлеб"]),
    ("отмени напоминание", "которые на девять", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "девять", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "отмени оба", "Все напоминания удалены.", []),
    ("отмени напоминание", "все", "Все напоминания удалены.", []),
    ("отмени напоминание", "Ой, нет, никакое.", "Хорошо.", ["чай", "хлеб"]),
    ("отмени напоминание", "первое, нет, второе", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "не первое, а второе", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "про чай, ой, про хлеб", "Удалила напоминание: хлеб.", ["чай"]),
    ("отмени напоминание", "отмени", "Хорошо.", ["чай", "хлеб"]),
    ("напомни полить цветы", "Напомни завтра утром.",
     "Хорошо, напомню завтра в девять утра: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни полить цветы", "завтра утром напомни",
     "Хорошо, напомню завтра в девять утра: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни полить цветы", "напомни завтра утром полить цветы",
     "Хорошо, напомню завтра в девять утра: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни через час", "напомни полить цветы",
     "Хорошо, напомню сегодня в семь вечера: полить цветы.", ["полить цветы", "чай", "хлеб"]),
    ("напомни полить цветы", "а, забудь", "Хорошо.", ["чай", "хлеб"]),
    ("напомни полить цветы", "через час, а лучше через четыре",
     "Хорошо, напомню сегодня в десять вечера: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни полить цветы", "в семь, нет, в десять",
     "Хорошо, напомню сегодня в десять вечера: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни через час", "ну про цветы", "Хорошо, напомню сегодня в семь вечера: про цветы.",
     ["про цветы", "чай", "хлеб"]),
    # What was understood at last is done, and she says so.
    ("напомни полить цветы", "не знаю/потом/завтра утром",
     "Хорошо, напомню завтра в девять утра: полить цветы.", ["чай", "хлеб", "полить цветы"]),
    ("напомни полить цветы", "не знаю/потом/когда-нибудь", "Не поняла, всё осталось как было.",
     ["чай", "хлеб"]),
])
def test_what_answers_a_question_of_hers(
    device: sat.Satellite, monkeypatch: Any, said: str, replies: str, answer: str,
    left: list[str],
) -> None:
    told, heard = list[str](), replies.split("/")
    monkeypatch.setattr(device, "ask", lambda text, **_: (heard.pop(0), b""))
    monkeypatch.setattr(device, "say", lambda text, *_, **__: told.append(text))
    now = datetime.now().replace(hour=18, minute=0, second=0, microsecond=0).timestamp()
    device.reminders.now = lambda: now
    for each in ("напомни в восемь вечера чай", "напомни в девять вечера хлеб"):
        device.reminders.said(each)
    work = device.own(said)
    assert work is not None
    work()
    assert told == [answer] and heard == []
    assert [device.reminders.text(key) for key in sorted(
        device.reminders.due, key=device.reminders.due.__getitem__)] == left


def test_a_reminder_for_another_room_sounds_there(
    device: sat.Satellite, bedroom: tuple[Any, Room], tmp_path: Path, monkeypatch: Any,
) -> None:
    """It belongs to who has asked for it here, and not to who was heard there last."""
    other = bedroom[0]
    _, speaks = family(tmp_path, device, other)
    other.listen_to("который час", bytes(2))
    assert other.speaker() == "Саша"
    speaks["now"] = MASHA
    monkeypatch.setattr(device, "ask", lambda text, **_: ("через два часа", b""))
    for said in ("Напомни в спальне через час выключить духовку.",
                 "напомни мне в спальне закрыть окно", "отмени напоминание в спальне про духовку"):
        device.listen_to(said, bytes(2))
        work = device.own(said)
        assert work is not None
        work()
    assert [key.split(" ", 2)[2] for key in other.reminders.due] == ["закрыть окно\tМаша"]
    assert other.speaker() == "Саша" and not device.reminders.due
    # Which window that is, not where to say so.
    assert device.elsewhere("", "напомни через час проверить окно в спальне") is None


def test_a_reminder_for_all_waits_where_somebody_wants_his_peace(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, told = bedroom[0], list[tuple[str, str]]()
    for room, each in device.home.items():
        monkeypatch.setattr(each, "announce", lambda text, room=room: told.append((room, text)))
    work = device.own("напомни всем завтра в семь вечера, что ужин")
    assert work is not None
    work()
    assert [*other.reminders.due] == [*device.reminders.due] and len(device.reminders.due) == 1
    other.peace.wish("не беспокой меня до вечера")()
    for each in device, other:
        each.reminders.tell_all("Напоминаю: ужин.")
    assert told == [("кухня", "Напоминаю: ужин.")]
    assert [key.split(" ", 2)[2] for key in other.peace.mail] == ["Напоминаю: ужин."]


def test_a_mode_of_another_room_is_asked_for_and_ended_from_here(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room],
) -> None:
    other, there = bedroom
    device.signs, ring = SIGNS, list[tuple[Any, ...]]()
    other.modes = sat.modes.Modes(lambda *light: ring.append(light), None, 6)
    for at, (words, sound) in enumerate((
            ("Включи лава-лампу в спальне", "on"), ("Сделай лава-лампу в спальне темнее", "on"),
            ("Погаси колонку в спальне", "off"))):
        work = device.own(words)
        assert work is not None
        work()
        room.speaks(at + 1)  # It is confirmed here.
        assert room.played[-1] == SIGNS[sound] and len(ring) == at + 1
    assert ring[-1] == () and there.played == []
    device.modes = sat.modes.Modes(lambda *light: ring.append(light), None, 6)
    assert device.own("включи гирлянду") is None  # The home may have one.
    work = device.own("включи гирлянду везде")
    assert work is not None
    work()
    assert device.modes.on == other.modes.on == "string"


def known_by(device: sat.Satellite, folder: Path) -> list[bytes]:
    """Lets this satellite know voices, all of them alike; what it measures."""
    measured: list[bytes] = []

    def numbers(pcm: bytes) -> list[float]:
        measured.append(pcm)
        return [1.0, 2.0]

    device.people = owners.Owners(folder / "owners.json", numbers, "synthetic", device.log)
    return measured


def test_a_new_owner_is_met_in_a_conversation_without_her_name(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path, capfd: Any,
) -> None:
    measured = known_by(device, tmp_path)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "давай познакомимся"})
        assert hub.read()[1] == {"start_stage": "tts", "end_stage": "tts"}  # The hub forgets it.
        replies(hub, "меня зовут саша")
        # Not a command now, whoever hears it.
        room.words, room.sounds = "погромче", {100: "погромче"}
        for phrase in owners.PHRASES:
            replies(hub, phrase)
        room.speaks(len(owners.PHRASES) + 2)
        assert device.script >= {"готово", "саша"} and room.orders == []
        assert room.ring[:4] == ["ready", "on", "again", "on"]  # Whenever she listens.
        # Asked with her name now, she measures that, too.
        room.words, room.sounds = "", {}
        room.detectors[-1].at = room.detectors[-1].audio_ms + 100
        while (event := hub.read())[0] != "detection":
            assert event[0] == "audio-chunk"
        time.sleep(0.5)
        hub.send("voice-stopped", {"timestamp": 3})
        hub.send("transcript", {"text": "Кто я?"})
        room.speaks(len(owners.PHRASES) + 3)
    assert device.script == {"узнаю", "вас", "по", "голосу", "вы", "саша"}
    *phrases, wish, name, asked = measured  # Each of them once.
    assert len(phrases) == len(owners.PHRASES) and wish == b""  # No sound: it was only written.
    assert len(asked) >= sat.NAME + sat.SECOND * 2 // 5
    assert max(map(len, [*phrases, name])) < sat.NAME  # Nothing from before she listened.
    log = capfd.readouterr().err
    assert '"event": "met"' in log and "аша" not in log


def test_a_question_that_is_too_short_for_the_hub_is_answered_at_once(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    measured = known_by(device, tmp_path)
    assert device.people is not None and device.people.change(set(), {"Саша": {"": [1, 1, 2]}})
    room.fires, room.words, room.sounds = [1000], "кто я", {800: "кто я"}
    called(room, hub, (300, 100), (400, 800), (500, 100))
    assert [hub.read()[0] for _ in range(2)] == ["detection", "run-pipeline"]
    room.speaks(1)  # Without a word from the hub.
    assert "саша" in device.script and not device.asking
    assert tone(400, 1000) in measured[0] and tone(400, 800) in measured[0]  # With her name.


@pytest.mark.parametrize(("voice", "script"), [
    ([1, 2], {"привет", "саша", "слушаю", "вас"}), ([2, -1], {"привет", "слушаю", "вас"})])
def test_an_owner_is_greeted_by_name_and_nobody_else(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path, voice: list[float],
    script: set[str],
) -> None:
    device.people = owners.Owners(tmp_path / "owners.json", lambda pcm: voice, "", device.log)
    assert device.people.change(set(), {"Саша": {"": [1, 1, 2]}})
    device.clip = bytes(2)
    device.agenda.now = lambda: datetime(2026, 12, 30, 8, 1, 2, 3)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Привет!"})
        hub.send("synthesize", {"text": "Привет, слушаю вас."})
        reply(hub, tone(300, 8000, 22050))
        assert hub.read()[0] == "played"
        room.speaks(1)
        assert device.script == script and len(room.played) == 1  # Not by the hub, too.
        hub.send("transcript", {"text": "доброе утро"})
        passed_on(device, hub, "какое сегодня число", UNKNOWN)
        passed_on(device, hub, "какая сегодня погода", UNKNOWN)
        passed_on(device, hub, "вега календарь утро|202612300000|202612310000|сегодня|||", UNKNOWN)
        room.speaks(2)
        assert ("саша" in device.script) is ("саша" in script)


def test_the_conversation_ends_when_somebody_calls_her(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    known_by(device, tmp_path)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "давай познакомимся"})
        hub.read()
        room.speaks(1)
        room.lasts = 5
        replies(hub, "саша")
        room.speaks(2)
        room.detectors[-1].at = room.detectors[-1].audio_ms + 50  # While she asks the next.
        while (event := hub.read())[0] != "detection":
            assert event[0] == "audio-chunk"
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "tts"}
        hub.send("transcript", {"text": "какая погода"})  # The hub's, and no reply to her.
        time.sleep(1)
        assert device.replies is None and not device.prompted and not device.asking
    assert device.people is not None and device.people.voices == {}


def test_what_the_hub_has_from_here_is_looked_at_once(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    measured = known_by(device, tmp_path)
    assert device.people is not None
    assert device.people.change(set(), {"Саша": {device.model: [1.0, 1.0, 2.0]}})
    listening(room, hub)
    for said in (1, 2):  # The same words may be said again.
        command, device.text, device.clip = Future[str](), Future(), tone(1000, 1000)
        command.set_result("Какая погода?")
        device.settle(device.text, device.hub, b"", command)
        hub.send("transcript", {"text": device.text.result(0)})
        hub.send("synthesize", {"text": "Тепло"})
        reply(hub, tone(100, 100, 22050))
        room.speaks(said)
        assert len(measured) == said


@pytest.mark.parametrize("text, listens", [
    ("На какой день?", True), ("Завтра будет дождь.", False)])
def test_after_a_question_of_hers_she_listens_without_her_name(
    room: Room, device: sat.Satellite, hub: Hub, text: str, listens: bool,
) -> None:
    heard, _ = listening(room, hub)
    room.sounds, room.words = {800: "на завтра"}, "На завтра."
    with sounding(heard):
        hub.send("synthesize", {"text": text, "voice": None})
        reply(hub, tone(100, 100, 22050))
        assert hub.read()[0] == "played"
        time.sleep(1)
        assert device.asking is listens
        room.shows("ready", *(["on"] if listens else []))
    if listens:
        assert hub.read()[:2] == ("run-pipeline", {"start_stage": "asr", "end_stage": "tts"})
        aloud(heard, (600, 800), (900, 100))
        assert 600 - 64 <= silence_before_its_end(device, hub, 800) <= 850
        # Once more and once more, but a television must not talk with her for ever.
        for turn in range(sat.TURNS + 1):
            hub.send("transcript", {"text": "синтетика"})
            hub.send("synthesize", {"text": text, "voice": None})
            reply(hub, tone(100, 100, 22050))
            assert hub.read()[0] == "played"
            time.sleep(0.4)
            heard(tone(10, 100))
            assert device.asking is (turn < sat.TURNS - 1)
            if device.asking:
                hub.send("voice-stopped", {"timestamp": 1})
                while hub.read()[0] != "audio-chunk":
                    pass
    assert hub.quiet() and not device.prompted


def test_a_reply_has_its_first_sound_though_that_was_taken_for_the_name(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.verdicts = [False] * 9
    heard, _ = listening(room, hub)
    spoken(heard, (500, 5))
    device.propose(device.fed)
    device.prompted = "asr"  # She has asked something.
    spoken(heard, (400, 1000), (800, 5))
    assert device.asking and sum(abs(each) == 1000 for each in array("h", device.whole)) == 6400


def test_a_reply_that_the_hub_does_not_notice_is_written_down_all_the_same(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "REPLY", sat.SECOND // 2)
    known_by(device, tmp_path)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "давай познакомимся"})
        hub.read()
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "asr"}
        while (event := hub.read())[0] != "audio-stop":
            assert event[0] == "audio-chunk"
        hub.send("error", {"text": "nothing", "code": "stt-no-text-recognized"})
        room.speaks(2)
        assert device.script == {"не", "расслышала", "как", "вас", "зовут"}


@pytest.mark.parametrize("sounds, written", [
    ([], ""),  # A recognizer has words for the noise of a room, too.
    ([(200, 190), (200, 100)], ""),  # Which is not the same all the time.
    ([(100, 400), (200, 100)], "да"),
    # Of a «нет» that is cut off here only the first sound is left, and that is taken for «да».
    ([(600, 400), (700, 100)], "нет"),
])
def test_only_what_stands_out_of_the_room_is_a_reply_and_all_of_it(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
    sounds: list[tuple[int, int]], written: str,
) -> None:
    monkeypatch.setattr(sat, "REPLY", sat.SECOND)
    heard, _ = listening(room, hub)
    aloud(heard, (900, 100))
    told = list[Any]()
    asks = threading.Thread(target=lambda: told.append(device.ask("")))
    asks.start()
    device.recognized = lambda pcm: "нет" if tone(590, 400) in pcm else "да"
    while not device.asking:
        heard(tone(10, 100))
        time.sleep(0.01)
    aloud(heard, (800, 100), *sounds)
    while device.asking:
        aloud(heard, (100, 100))
    if got := device.text.result(2):
        hub.send("transcript", {"text": got})
    else:
        hub.send("error", {"text": "synthetic", "code": "stt-no-text-recognized"})
    asks.join(5)
    assert (told[0] or [""])[0] == written and got in {"", sat.ANSWERED}


def test_what_is_passed_on_has_been_said_in_this_room(device: sat.Satellite) -> None:
    for level, either, passed in ((1, False, False), (3, True, False), (30, True, True)):
        device.recent = bytearray(tone(3000, 1) + tone(300, level))
        device.fed = len(device.recent)
        for device.dictates, heard in ((False, either), (True, passed)):
            assert device.stands_out(device.fed - sat.SECOND // 4, device.fed) is heard, level


@pytest.mark.parametrize("reply, then", [
    ("на пять минут", {"поставила", "таймер", "на", "пять", "минут"}), ("не надо", {"хорошо"}),
    ("синтетика", {"на", "сколько", "поставить", "таймер"})])
def test_a_reply_to_her_question_ends_the_phrase(
    room: Room, device: sat.Satellite, hub: Hub, reply: str, then: set[str],
) -> None:
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "поставь таймер"})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, reply)
        room.speaks(2)
        assert device.script == then
        assert len(device.alarms.due) == (reply == "на пять минут")


def test_a_game_is_played_to_its_end_without_her_name(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    device.games.decks["riddles"] = [["Без окон, без дверей.", "Его солят.", "огурец"],
                                     ["Висит, молчит.", "К нему нужен ключ.", "замок"]]
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Загадай загадку."})
        assert hub.read()[1] == sat.NOTHING  # The hub forgets it.
        for reply in ("собака", "дай подумать", "это замок", "да", "хватит"):
            replies(hub, reply)
        room.speaks(5)
        time.sleep(0.5)
        assert device.replies is None and not device.asking and room.orders == []
    assert said == ["Висит, молчит.", "Нет. Подсказка: К нему нужен ключ. Висит, молчит.",
                    "Правильно! Загадать ещё?", "Без окон, без дверей.",
                    "Хорошо, закончили. Отгадка: огурец."]
    log = capfd.readouterr().err
    assert "Traceback" not in log and not any(word in log for word in ("замок", "соба", "агад"))


def test_a_player_has_time_and_a_game_ends_when_nobody_answers_twice(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "REPLY", sat.SECOND // 2)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Угадай моё число."})
        assert hub.read()[1] == sat.NOTHING
        for _ in range(2):
            waited = 0
            while (event := hub.read())[0] != "audio-stop":
                waited += len(event[2])
            assert waited >= 2 * sat.REPLY
            hub.send("error", {"text": "nothing", "code": "stt-no-text-recognized"})
        room.speaks(3)
        assert device.script == {"никого", "не", "слышно", "закончим"}


def test_an_order_for_the_home_ends_a_game_and_is_carried_out(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Сыграем в города?"})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, "Включи свет и сделай громче.")
        passed_on(device, hub, "Включи свет", "Включила")
        room.obeys(("kitchen", "louder"))
        room.speaks(2)
        assert device.replies is None and not device.prompted


@pytest.mark.parametrize("words, asked, due", [
    ("Вега! Который час?", ["Который час?"], ""),
    ("Вега! Завтра в шесть вечера.", [], "18:00:00 once позвонить маме")])
def test_who_asks_her_for_something_else_does_not_answer_her_question(
    room: Room, device: sat.Satellite, hub: Hub, scribe: sat.Scribe, monkeypatch: Any,
    words: str, asked: list[str], due: str,
) -> None:
    room.sounds, room.words = {800: words.lower().replace("!", "")}, words
    did = list[str]()
    heard, _ = listening(room, hub)
    monkeypatch.setattr(device, "both", lambda said, two, hush, unknown: did.append(said))
    device.remember("напомни позвонить маме")
    work = device.own("напомни позвонить маме")
    assert work is not None
    talks = threading.Thread(target=device.guarded, args=(work,), daemon=True)
    talks.start()
    with sounding(heard):
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "asr"}
    recorder = Recorder(scribe)
    aloud(heard, (900, 800), (2500, 100))
    while (event := hub.read())[0] != "audio-stop":
        recorder.hears(event[2])
    hub.send("transcript", {"text": recorder.writes()})
    talks.join(5)
    assert not talks.is_alive() and did == asked and device.rather is None
    assert [key.partition("T")[2] for key in device.reminders.due] == [due] * bool(due)


@pytest.mark.parametrize("words, means, unknown", [
    ("Вега! А почему море солёное?", "почему море солёное?", True),
    ("А какая погода будет завтра в Москве?", "какая погода в москве завтра", False)])
def test_a_question_for_her_ends_a_game_and_may_go_on(
    room: Room, device: sat.Satellite, hub: Hub, scribe: sat.Scribe, monkeypatch: Any,
    words: str, means: str, unknown: bool,
) -> None:
    """Only by her name others than the home may be asked. «А в Риме?» goes on from it."""
    room.sounds, room.words = {800: words.lower().replace("!", "")}, words
    asked = list[tuple[str, bool]]()
    heard, _ = listening(room, hub)
    monkeypatch.setattr(device, "both", lambda said, two, hush, unknown=False: asked.append(
        (said, unknown)))
    game = device.games.begun("загадай загадку")
    assert game is not None
    threading.Thread(target=device.play, args=(game, device.hush), daemon=True).start()
    with sounding(heard):
        assert hub.read()[1] == {"start_stage": "asr", "end_stage": "asr"}
    recorder = Recorder(scribe)
    aloud(heard, (900, 800), (2500, 100))
    while (event := hub.read())[0] != "audio-stop":
        recorder.hears(event[2])
    hub.send("transcript", {"text": recorder.writes()})
    assert soon(lambda: bool(asked))
    assert asked == [(means, unknown)] and device.previous[0] == means


def test_another_joke_follows_a_joke(room: Room, device: sat.Satellite, hub: Hub) -> None:
    listening(room, hub)
    hub.send("transcript", {"text": "Ещё один."})
    assert hub.quiet()  # Another what?
    for sounds, phrase in enumerate(("Расскажи анекдот.", "Ещё один.", "Прочитай стих."), 1):
        hub.send("transcript", {"text": phrase})
        assert hub.read()[1] == sat.NOTHING
        room.speaks(sounds)


def test_without_a_speaker_model_the_hub_answers_these_phrases(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    hub.send("transcript", {"text": "давай познакомимся"})
    assert hub.quiet() and room.played == []


def test_her_name_ends_what_she_says_and_what_waits(room: Room, hub: Hub) -> None:
    room.fires, room.lasts, room.sounds = [100], 30, {500: "вега"}
    heard, _ = listening(room, hub)
    reply(hub, tone(25000, 100, 22050))
    reply(hub, tone(100, 100, 22050))
    room.speaks(1)
    assert hub.quiet() and room.silenced == []
    spoken(heard, (200, 500))  # Her name is known, the phrase has not begun.
    assert [hub.read()[0] for _ in range(2)] == ["played"] * 2
    assert room.silenced == [True] and len(room.played) == 1
    heard(tone(800, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    hub.send("transcript", {"text": "synthetic"})
    reply(hub, tone(100, 100, 22050))
    room.speaks(2)
    assert hub.quiet() and room.silenced == [True]  # Its answer is spoken.


def test_an_answer_that_comes_after_her_name_was_said_again_is_not_spoken(
    room: Room, hub: Hub,
) -> None:
    room.fires, room.sounds = [100], {500: "вега"}
    heard, _ = listening(room, hub)
    spoken(heard, (200, 500))
    reply(hub, tone(100, 100, 22050))  # Nothing was asked yet: an announcement.
    assert hub.read()[0] == "played" and len(room.played) == 1
    heard(tone(800, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    hub.send("transcript", {"text": "synthetic"})
    assert hub.quiet()
    room.detectors[-1].at = room.detectors[-1].audio_ms + 100
    spoken(heard, (200, 500))
    reply(hub, tone(100, 100, 22050))  # To the first phrase, just before the second begins.
    assert hub.read()[0] == "played" and len(room.played) == 1
    heard(tone(800, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    hub.send("transcript", {"text": "поставь будильник на семь утра"})
    assert hub.read()[0] == "run-pipeline"
    room.detectors[-1].at = room.detectors[-1].audio_ms + 100
    spoken(heard, (200, 500))  # While the voice still works on the answer.
    time.sleep(1)
    assert len(room.played) == 1


@pytest.mark.parametrize("begins", ["before her name", "after it"])
def test_the_rest_of_an_old_answer_is_not_spoken_into_the_next_question(
    room: Room, device: sat.Satellite, hub: Hub, begins: str,
) -> None:
    def part() -> None:
        hub.send("audio-chunk", {"rate": 22050, "width": 2, "channels": 1},
                 tone(40, 100, 22050))

    def start() -> None:
        hub.send("audio-start", {"rate": 22050, "width": 2, "channels": 1, "timestamp": 0})
        part()
        assert hub.quiet()

    room.fires, room.sounds = [100], {500: "вега"}
    heard, _ = listening(room, hub)
    heard(tone(1000, 500))
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    hub.send("transcript", {"text": "synthetic"})
    assert hub.quiet()
    if begins == "before her name":
        start()
    room.detectors[-1].at = room.detectors[-1].audio_ms + 100
    heard(tone(200, 500))
    if begins == "after it":
        start()
    asks = threading.Thread(target=heard, args=(tone(800, 500),))
    asks.start()
    assert hub.read()[1] == {"start_stage": "tts", "end_stage": "tts"}
    hub.send("error", {})
    asks.join()
    assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
    part()
    hub.send("audio-stop", {"timestamp": 1})
    assert hub.read()[0] == "played" and room.played == []
    assert not device.free.is_set()  # The second question still waits for its own.
    hub.send("transcript", {"text": "synthetic"})
    reply(hub, tone(100, 100, 22050))
    room.speaks(1)


def ended(device: sat.Satellite, room: Room) -> None:
    """Nothing rings any more."""
    deadline = time.monotonic() + 8
    while device.alarms.ringing and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not device.alarms.ringing
    rung = len(room.played)
    time.sleep(0.5)
    assert len(room.played) == rung


def test_a_finished_timer_rings_until_somebody_says_stop(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    due(device)
    for _ in range(50):
        if room.played:
            break
        time.sleep(0.1)
    assert room.played[0] == CHIME
    assert hub.quiet()  # Home Assistant expects no `played` for it.
    heard, _ = room.sessions[-1]
    heard(tone(100, 100))
    room.words = "хватит"  # Said into the room, without the name.
    ended(device, room)


def test_a_stop_word_ends_a_ring_in_the_middle_of_its_sound(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    room.lasts, room.sounds = 30, {500: "хватит", 600: "громче"}
    device.script = {"хватит"}  # The last that she said, long ago.
    heard, _ = listening(room, hub)
    heard(tone(100, 100))
    due(device)
    room.speaks(1)
    aloud(heard, (400, 600))
    assert room.silenced == []
    aloud(heard, (200, 500))
    room.falls_silent(1)
    ended(device, room)


def test_her_name_silences_a_ring_while_somebody_talks(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    room.lasts = 30
    heard, _ = listening(room, hub)
    heard(tone(100, 100))
    due(device)
    for rung, said in ((1, "включи свет"), (2, "стоп")):  # Only a «стоп» ends it.
        room.speaks(rung)
        room.detectors[-1].at = room.detectors[-1].audio_ms + 100
        heard(tone(1000, 500))
        assert [hub.read()[0] for _ in range(3)] == ["detection", "run-pipeline", "audio-chunk"]
        assert hub.quiet()
        room.falls_silent(rung)
        assert len(room.played) == rung
        hub.send("transcript", {"text": said})
        hub.send("error", {})
    assert hub.read()[0] == "run-pipeline"
    ended(device, room)
    assert len(room.played) == 2


def test_a_stop_that_the_hub_understood_ends_a_ring_and_its_thinking(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    room.lasts = 30
    listening(room, hub)
    due(device)
    room.speaks(1)
    hub.send("transcript", {"text": "стоп"})
    assert hub.read()[:2] == ("run-pipeline", {"start_stage": "tts", "end_stage": "tts"})
    room.falls_silent(1)
    ended(device, room)
    hub.send("transcript", {"text": "включи свет"})
    assert hub.quiet()  # Anything else is the hub's to answer.


UNKNOWN = "Обращение не распознано"  # As Home Assistant 2026.12 says it.


def passed_on(device: sat.Satellite, hub: Hub, words: str, answer: str) -> None:
    """The hub is given these words without anybody saying them now, and answers so."""
    kind, data, sound = hub.read()
    while kind != "audio-chunk" or sound[:sat.LEAD] != device.head:
        if data == sat.NOTHING:
            hub.send("error", {"code": "validation-error", "text": "synthetic"})
        kind, data, sound = hub.read()
    assert device.text.result() == words
    while (kind := hub.read()[0]) != "audio-stop":
        assert kind == "played"  # Only now has the hub's last answer come to its end.
    hub.send("transcript", {"text": words})
    hub.send("synthesize", {"text": answer})
    reply(hub, tone(300, 8000, 22050))


@pytest.mark.parametrize("said, two, known, asks", [
    ("запомни код и закажи такси и вызови мастера", 3, 1, "закажи такси и вызови мастера"),
    ("включи свет и закажи такси", 2, 1, "закажи такси"),
    ("закажи такси и вызови мастера", 2, 0, "закажи такси и вызови мастера"),
    ("включи ночник на полчаса", ["включи ночник", "выключи ночник через тридцать минут"], 0,
     "включи ночник на полчаса"),  # She does all of that.
    ("включи свет вызови мастера", ["включи свет", "вызови мастера"], 1, "вызови мастера")])
def test_of_several_requests_only_what_nobody_here_knows_is_asked_elsewhere(
    device: sat.Satellite, monkeypatch: Any, said: str, two: Any, known: int, asks: str,
) -> None:
    done, asked = list[str](), list[str]()
    parts = two if isinstance(two, list) else said.split(" и ")
    monkeypatch.setattr(device, "own", lambda each: partial(
        done.append, each) if each in parts[:known] else None)
    monkeypatch.setattr(device, "through", lambda words, **_: "")
    monkeypatch.setattr(device, "calm", lambda hush: True)
    monkeypatch.setattr(sat.Satellite, "further", True)
    monkeypatch.setattr(device, "refer", lambda request, *_: asked.append(request))
    device.both(said, parts, device.hush, True)
    assert done == parts[:known] and asked == [asks]


@pytest.mark.parametrize("two, passes, told", [
    ("поставь лайк и сделай громче", [], ["лайк", "louder"]),
    # What only Alice can do comes last: it takes longest.
    ("Включи музыку и сделай громкость 2.", [("Включи музыку", "Обращение не распознано")],
     [2, "Включи музыку"]),
    ("включи джаз и закажи такси и расскажи сказку",
     [("включи джаз", "Обращение не распознано"), ("закажи такси", "Обращение не распознано"),
      ("расскажи сказку", "Обращение не распознано")],
     ["включи джаз и закажи такси и расскажи сказку"]),
    ("запусти пылесос и сколько время",
     [("включи пылесос", "Уборка"), ("который час", "Час")], []),
    ("запусти пылесос и сколько будет сто долларов в динарах",
     [("включи пылесос", "Уборка"), ("сколько будет 100 долларов в динарах", "Много")], []),
    # She does all of that, or it is kept here.
    ("включи ночник на полчаса", [("включи ночник", "Отсутствует объект ночник")],
     ["включи ночник на полчаса"]),
    ("включи осушитель на полчаса", [("включи осушитель", "Включила"),
                                     ("знаком ли тебе осушитель", "Да")], [])])
def test_two_requests_in_one_phrase_are_done_one_after_the_other(
    room: Room, device: sat.Satellite, hub: Hub, two: str, passes: list[tuple[str, str]],
    told: list[str | int],
) -> None:
    listening(room, hub)
    device.refers = True
    hub.send("transcript", {"text": two})
    for words, answer in passes:
        passed_on(device, hub, words, answer)
    if not passes:
        assert hub.read()[1] == sat.NOTHING
        hub.send("error", {"code": "validation-error", "text": "synthetic"})
    room.speaks(sum(not sat.UNABLE.match(answer) for _, answer in passes))
    deadline = time.monotonic() + 5
    while len(room.orders) < len(told) and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.3)
    assert [order for _, order, *_ in room.orders] == told
    assert len(device.later.due) == (two == "включи осушитель на полчаса")


def test_the_sound_of_a_quiet_answer_is_over_before_the_next_question(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    told: list[str | None] = []
    asks = threading.Thread(target=lambda: told.extend(
        [device.through(words, quiet=True) for words in ("какое сегодня число", "погода")]))
    asks.start()
    for answer in ("Сегодня среда", "Ясно"):
        while (event := hub.read())[0] != "audio-stop":
            assert event[1] != sat.NOTHING  # The hub would go on with the sound all the same,
        hub.send("transcript", {"text": "synthetic"})
        hub.send("synthesize", {"text": answer})
        time.sleep(0.3)  # which begins only now.
        reply(hub, tone(300, 8000, 22050))
        assert hub.read()[0] == "played"
    asks.join(5)
    assert told == ["Сегодня среда", "Ясно"] and room.played == []


def test_good_morning_tells_what_is_worth_knowing_then_and_offers_the_news(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    assert device.reminders.said("напомни через минуту позвонить маме")
    device.agenda.now = lambda: datetime(2026, 12, 30, 8, 1, 2, 3)
    with sounding(heard):
        hub.send("transcript", {"text": "Доброе утро, Вега."})
        passed_on(device, hub, "какое сегодня число", "Сегодня среда, 30 декабря")
        passed_on(device, hub, "какая сегодня погода", "Сейчас 11 градусов тепла, ясно")
        passed_on(device, hub, "вега календарь утро|202612300000|202612310000|сегодня|||",
                  "Сегодня в десять стоматолог.")
        replies(hub, "Да, давай.")
        assert device.script >= {"среда", "11", "стоматолог", "маме", "новости"}
        passed_on(device, hub, "какие новости", "Всё спокойно")
        room.speaks(2)


def test_the_hub_tells_what_stands_in_the_calendar(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    device.agenda.now = lambda: datetime(2026, 12, 30, 8, 1, 2, 3)
    with sounding(heard):
        hub.send("transcript", {"text": "Вега, что у меня завтра?"})
        passed_on(device, hub, "вега календарь дела|202612310000|202701010000|завтра|||",
                  "Завтра ничего нет.")
        room.speaks(1)


def test_what_is_written_into_the_calendar_is_confirmed_here(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    device.agenda.now = lambda: datetime(2026, 12, 30, 8, 1, 2, 3)
    with sounding(heard):
        hub.send("transcript", {"text": "Добавь в календарь ужин с Машей завтра."})
        while hub.read()[1] != sat.NOTHING:  # It need not think about that.
            pass
        replies(hub, "В семь вечера.")
        passed_on(device, hub, "вега запись в календарь Ужин с машей|202612311900|202612312000||",
                  "Записано Семья.")
        room.speaks(2)
    assert device.script >= set("записала ужин с машей завтра в семь вечера".split())


def test_what_has_been_at_home_is_asked_of_the_hub_since_somebody_left(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    device.past.now = lambda: datetime(2026, 12, 30, 9, 10, 2, 3)
    assert device.hello("leaving")
    device.past.now = lambda: datetime(2026, 12, 30, 18, 1, 2, 3)
    with sounding(heard):
        hub.send("transcript", {"text": "Вега, что было, пока меня не было?"})
        passed_on(device, hub,
                  "вега история всё|202612300910|202612301802|с девяти десяти утра||||",
                  "С девяти десяти утра ничего.")
        room.speaks(1)


def test_what_she_does_by_herself_is_set_here_and_done_as_if_somebody_said_so(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    heard, _ = listening(room, hub)
    at = [datetime(2026, 12, 30, 20, 1, 2, 300000)]
    device.scenes = alone = scenes.Scenes(tmp_path / "scenes.json", device.log,
                                          lambda: at[0].timestamp())
    alone.stations["kitchen"] = device
    with sounding(heard):
        hub.send("transcript", {"text": "Вега, каждое утро в девять включай свет и говори погоду."})
        passed_on(device, hub, "знаком ли тебе свет", "Да.")  # One wish, and not two.
        room.speaks(1)
        assert device.script >= {"каждый", "девять", "включаю", "свет", "говорю", "погоду"}
        assert device.calm(device.hush)
        at[0] = datetime(2026, 12, 31, 9, 0, 0, 400000)
        alone.step()
        passed_on(device, hub, "включи свет", "Включаю.")
        passed_on(device, hub, "какая погода", "Ясно.")
        room.speaks(2)  # The weather, and not that there is light.
        assert device.calm(device.hush) and len(room.played) == 2


@pytest.mark.parametrize("words, told, done", [
    ("включи радио", "Включаю.", True), ("включи радио", "Не нашла такое радио.", False),
    ("включи радио", lambda: "", True), ("включи радио", lambda: "Не получилось.", False)])
def test_what_nobody_asked_for_just_now_is_done_without_a_word(
    room: Room, device: sat.Satellite, monkeypatch: pytest.MonkeyPatch, words: str,
    told: Any, done: bool,
) -> None:
    monkeypatch.setattr(device, "own", lambda said: partial(
        device.attune, lambda: told, device.hush))
    assert device.perform(words, False) is done
    monkeypatch.setattr(device, "own", lambda said: partial(device.refer, said, "", device.hush))
    assert device.perform(words, False) is False  # Never by Alice.
    assert room.played == []


def test_the_next_step_lets_the_hub_read_out_the_last(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    """«Каждое утро говори погоду и курс доллара»: the hub's voice needs its time, and another
    request would end that run."""
    listening(room, hub)
    steps = threading.Thread(target=lambda: [
        device.perform(words, True) for words in ("какая погода", "курс доллара")], daemon=True)
    steps.start()
    while hub.read()[0] != "audio-stop":
        pass
    hub.send("transcript", {"text": "какая погода"})
    hub.send("synthesize", {"text": "Ясно."})
    time.sleep(0.3)
    assert hub.quiet()
    reply(hub, tone(300, 8000, 22050))
    passed_on(device, hub, "курс доллара", "Сто семь.")
    room.speaks(2)
    steps.join(5)
    assert not steps.is_alive() and not device.busy


@pytest.mark.parametrize("said, on, reply", [
    ("я ухожу", "Включён обогреватель в спальне", "Выключи."),
    ("спокойной ночи", "Включена лампочка в кабинете", "нет, пусть горит"),
    ("спокойной ночи", "Всё выключено", None), ("мы ушли", "Всё выключено", None),
    ("спокойной ночи", "Обращение не распознано", None)])
def test_whoever_goes_to_bed_or_out_is_told_what_is_still_on(
    room: Room, device: sat.Satellite, hub: Hub, said: str, on: str, reply: str | None,
) -> None:
    heard, _ = listening(room, hub)
    in_the_morning = datetime.now() + timedelta(hours=8)
    device.alarms.add(in_the_morning, "")
    with sounding(heard):
        hub.send("transcript", {"text": said})
        before = "сном" if said == "спокойной ночи" else "уходом"
        passed_on(device, hub, f"что выключить перед {before}", on)
        if reply is None:
            room.speaks(1)
        else:
            replies(hub, reply)
        heard_of = device.script
        if reply == "Выключи.":
            passed_on(device, hub, "выключи все перед уходом", "Выключено")
            room.speaks(2)
    assert ("разбужу" in heard_of) is (before == "сном")
    # At night nobody needs to hear that everything is off.
    assert any(word.startswith(("включ", "выключен")) for word in heard_of) is (
        before == "уходом" or reply is not None)


@pytest.mark.parametrize("said, asks, greets", [
    ("Спокойной ночи, выключи свет.", "выключи свет", "ночи"),
    ("Спокойной ночи, выключи всё.", "выключи свет везде", "ночи"),  # In this room, too.
    ("Я ухожу, выключи всё.", "выключи все перед уходом", "хорошего")])
def test_what_is_ordered_with_a_greeting_is_done_before_she_greets(
    room: Room, device: sat.Satellite, hub: Hub, said: str, asks: str, greets: str,
) -> None:
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": said})
        passed_on(device, hub, asks, "Не всё выключено")
        room.speaks(2)
    assert greets in device.script


def test_a_question_asked_with_a_greeting_is_answered_behind_it(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    listening(room, hub)
    hub.send("transcript", {"text": "Доброе утро, какая погода?"})
    passed_on(device, hub, "какая погода", "Сейчас 11 градусов тепла")
    room.speaks(2)
    assert len(said) == 1 and said[0].startswith("Добр")  # The other one is the hub's.


def test_a_tale_begins_after_the_good_night(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    device.music = SimpleNamespace(  # type: ignore[assignment]
        items=[], plainly=str, means=lambda order: False, soften=lambda on, by: None,
        forget=lambda: None,
        wish=lambda words, who: (
            lambda: "Включаю сказку.") if words == "расскажи сказку" else None)
    listening(room, hub)
    hub.send("transcript", {"text": "Спокойной ночи, расскажи сказку."})
    room.speaks(2)
    assert said == ["Спокойной ночи.", "Включаю сказку."]


def test_a_request_for_later_is_kept_here_only_if_the_hub_can_carry_it_out(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    listening(room, hub)
    device.refers = True
    hub.send("transcript", {"text": "Выключи свет в спальне через час."})
    passed_on(device, hub, "знаком ли тебе свет в спальне", "Отсутствует объект")
    room.obeys(("kitchen", "Выключи свет в спальне через час.", "http://hub/webhook"))
    device.taken = False  # Another phrase.
    hub.send("transcript", {"text": "выключи осушитель через минуту"})
    passed_on(device, hub, "знаком ли тебе осушитель", "Да")
    room.speaks(1)  # Her own promise, not the hub's «да».
    assert len(room.played[0][1]) == len(
        "Хорошо, выключу осушитель через минуту.") * 320
    device.later.change(set(device.later.due), dict.fromkeys(device.later.due, time.time()))
    passed_on(device, hub, "выключи осушитель", "Выключено")
    deadline = time.monotonic() + 5
    while device.later.due and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not device.later.due and len(room.played) == 1 and room.orders == []
    assert "осушитель" not in capfd.readouterr().err


def test_everything_may_be_switched_off_later(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    told = list[str]()
    device.music = SimpleNamespace(  # type: ignore[assignment]
        means=lambda order: order == "stop", obey=told.append, soften=lambda quiet: None,
        forget=lambda: None, plainly=str, wish=lambda words, who: None, items=[], playing=True,
        until=None, sleeps=lambda words, now: "")
    listening(room, hub)
    device.refers = True
    work = device.own("выключи всё через два часа")
    assert work is not None
    work()
    assert [device.later.promise(key) for key in device.later.due] == ["выключу всё"]
    device.later.change(set(device.later.due), dict.fromkeys(device.later.due, time.time()))
    passed_on(device, hub, "выключи все перед уходом", "Выключено: свет.")
    assert soon(lambda: not device.later.due) and told == ["stop"] and room.orders == []


def test_what_the_hub_does_not_understand_is_asked_of_alice(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    device.refers = True
    asked, log = threading.Semaphore(0), device.log
    device.log = lambda event, **fields: (  # type: ignore[method-assign]
        log(event, **fields), event == "asked alice" and asked.release())[0]
    listening(room, hub)
    for request, answer in [("включи джаз", UNKNOWN),
                            ("включи торшер", "Отсутствует объект торшер"),
                            ("какая температура в духовке", "Не знаю такого места"),
                            ("какие окна открыты", "Открытые окна отсутствуют.")]:
        hub.send("transcript", {"text": request})
        hub.send("synthesize", {"text": answer, "voice": None})
        reply(hub, tone(400, 8000, 22050))
        assert hub.read()[0] == "played"  # The hub waits for that in any case.
    room.obeys(("kitchen", "включи джаз", "http://hub/webhook"),
               ("kitchen", "включи торшер", "http://hub/webhook"),
               ("kitchen", "какая температура в духовке", "http://hub/webhook"))
    room.speaks(1)  # Only the last one is an answer.
    assert all(asked.acquire(timeout=5) for _ in range(3))
    assert "джаз" not in capfd.readouterr().err


def test_a_mini_3_pro_tells_what_its_climate_module_measures(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    here = {"temperature_celsius": 16.51, "humidity_percent": 67.2, "co2_ppm": 700}
    device.controller.probe = lambda *_: (  # type: ignore[method-assign]
        {"data": here | {"age_seconds": age}})
    listening(room, hub)
    shown, device.lights = [], None
    say, device.say = device.say, lambda *a: (  # type: ignore[method-assign]
        shown.append(a[2:]), say(*a))[1]
    age, device.model = 40, "station-mini3-pro"
    hub.send("transcript", {"text": "Какая температура в комнате?"})
    room.speaks(1)
    assert len(room.played[0][1]) == len("Температура 17 градусов") * 320
    assert shown == [(("=17°", ""),)]
    age, device.taken = 4000, False  # The module was taken off: perhaps the hub knows.
    hub.send("transcript", {"text": "Какая температура в комнате?"})
    passed_on(device, hub, "Какая температура в комнате?", "В комнате 20 градусов")
    room.speaks(2)  # The hub's own answer.
    assert len(shown) == 1
    device.model = "station-mini3"  # That one has no such module.
    assert device.own("Какая температура в комнате?") is None


def test_what_the_hub_does_not_know_is_looked_up_here_before_alice_is_asked(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path, capfd: Any,
) -> None:
    device.book = tmp_path / "encyclopedia.db"
    article = builder.entry("Байкал", [], 9, f'<div id="mw-content-text"><p>{LONG}</p></div>')
    assert article and builder.write([article], device.book, 202610) == 1
    listening(room, hub)
    for request, spoken in [("Что такое Байкал?", LONG), ("Кто такой Ктототам?", sat.SORRY)]:
        hub.send("transcript", {"text": request})
        hub.send("synthesize", {"text": UNKNOWN, "voice": None})
        reply(hub, tone(400, 8000, 22050))
        assert hub.read()[0] == "played"
        room.speaks(1 if spoken == LONG else 2)
        assert len(room.played[-1][1]) == len(spoken) * 320
    device.refers, room.answers = True, {"Кто такой Ктототам?": "Не слышала о таком"}
    device.refer("Что такое Байкал?", UNKNOWN, device.hush)
    device.refer("Кто такой Ктототам?", UNKNOWN, device.hush)
    room.speaks(4)
    assert room.music.count("Кто такой Ктототам?") == 1 and "Что такое Байкал?" not in room.music
    device.book.write_bytes(b"no such file" * 99)  # A broken one does not silence Alice.
    device.refer("Кто такой Ктототам?", UNKNOWN, device.hush)
    room.speaks(5)
    assert len(room.played[-1][1]) == len("Не слышала о таком") * 320
    assert "Байкал" not in capfd.readouterr().err


@pytest.mark.parametrize("words, text", [
    ("Да.", ""), ("Да, новости", "новости"), ("Так, ну а какая погода?", "какая погода?"),
    ("Да будет свет", "Да будет свет"), ("Я дома", "Я дома"),
    ("Мега, включи свет", "включи свет"), ("bega какая погода", "какая погода"),
    ("Вегас, даюсь", "сдаюсь"), ("Не могла бы ты включить свет?", "включи свет"),
    # Home Assistant knows an amount of money only in digits.
    ("Сколько будет сто двадцать евро в динарах?", "сколько будет 120 евро в динарах")])
def test_the_rest_of_her_name_is_no_part_of_a_request(
    room: Room, device: sat.Satellite, hub: Hub, words: str, text: str,
) -> None:
    device.refers, room.fires, room.words = True, [1000], words
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    hub.send("voice-started", {"timestamp": 1})
    hub.send("voice-stopped", {"timestamp": 2})
    assert device.text.result(5) == text  # The hub regrets that it has understood nothing.
    assert room.orders == []


def test_what_she_said_last_she_says_again(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    listening(room, hub)
    hub.send("transcript", {"text": "повтори"})  # She has said nothing yet: that is the hub's.
    hub.send("synthesize", {"text": "Облачно, плюс три.", "voice": None})
    reply(hub, tone(400, 8000, 22050))
    while hub.read()[0] != "played":
        pass
    for words in ("Повтори.", "что ты сказала", "Ещё раз."):
        hub.send("transcript", {"text": words})
        while hub.read()[1] != sat.NOTHING:
            pass
        hub.send("error", {"code": "validation-error", "text": "synthetic"})
    room.speaks(4)
    assert said == ["Облачно, плюс три."] * 3
    assert device.known_here("я не расслышал") is not None
    device.uttered = device.uttered[0], -math.inf  # Nobody means that any more.
    assert device.known_here("повтори") is None
    assert "Облачно" not in capfd.readouterr().err


@pytest.mark.parametrize(("words", "asks"), [
    ("какая громкость", True), ("Какая сейчас громкость?", True), ("на какой ты громкости", True),
    ("какой у тебя уровень громкости", True), ("какая громкость будильника", False),
    ("какой звук у кита", False), ("громкость", False), ("громкость пять", False)])
def test_she_knows_how_loud_the_station_is(device: sat.Satellite, words: str, asks: bool) -> None:
    level = sat.loudness.SCALE[device.model][4]
    for mixer, told in ((level, "Громкость 2 из 10"), (0, "Звук выключен"), (None, None)):
        device.voice.level = mixer
        work = device.known_here(words)
        assert (work and work.args[0]) == (told if asks else None)


def test_what_goes_on_from_the_last_phrase_is_heard_as_a_whole_one(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    for words, heard in (("wega какая погода", "какая погода"),
                         ("Какая погода?", "Какая погода?"),
                         ("А завтра?", "какая погода завтра"),
                         ("А в субботу?", "какая погода в субботу")):
        command: sat.Future[str] = sat.Future()
        command.set_result(words)
        device.called = True
        said = device.asks(command)
        assert device.asks(command) == said == heard  # However often it is looked at.
        device.do(device.hub, said)
    device.previous = device.previous[0], -math.inf  # Nobody remembers that now.
    assert device.asks(command) == "в субботу?"


def test_what_is_near_and_what_comes_after_that(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path, capfd: Any,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    city = tmp_path / "city.json"
    city.write_text(json.dumps({"places": {"park": [
        [0, 0.001, "Парк мира", "", ""], [0, 0.002, "Парк роз", "", ""]]}}))
    device.places = sat.places.Places(city, (0.0, 0.0))
    listening(room, hub)
    device.called = True
    for words in ("Где ближайший парк и когда он закрывается?", "А ещё?", "Ещё."):
        command: sat.Future[str] = sat.Future()
        command.set_result(words)
        assert device.do(device.hub, device.asks(command))  # The hub never hears of it.
        room.speaks(len(said) or 1)
    assert said == ["Ближайший парк: Парк мира, примерно сто метров.",
                    "Ещё: Парк роз, примерно двести метров.", "Больше ничего не нашла."]
    assert device.own("Где ближайший парк в Москве?") is None
    assert "арк" not in capfd.readouterr().err


@pytest.mark.parametrize("said, asks", [
    ("Выключи всё.", "выключи все перед уходом"),
    ("Спокойной ночи, выключи всё.", "выключи свет везде")])
def test_everything_that_is_switched_off_is_also_our_own_music(
    room: Room, device: sat.Satellite, hub: Hub, said: str, asks: str,
) -> None:
    done = list[str]()
    owned: Any = SimpleNamespace(
        items=[1], playing=True, closing=threading.Event(), means=lambda order: order == "stop",
        wish=lambda *_: None, plainly=str, obey=lambda order: (done.append(order), "")[1])
    device.music = owned
    listening(room, hub)
    command: sat.Future[str] = sat.Future()
    command.set_result(said)
    device.called = True
    assert device.do(device.hub, device.asks(command))
    passed_on(device, hub, asks, "Выключено")
    assert done == ["stop"]


def test_what_answers_her_question_keeps_its_yes(device: sat.Satellite) -> None:
    said: sat.Future[str] = sat.Future()
    said.set_result("Да, Белград")
    device.called = False
    assert device.asks(said) == "Да, Белград"


def unknown(hub: Hub, request: str, regret: str = UNKNOWN) -> None:
    """The hub does not know what to do about this."""
    hub.send("transcript", {"text": request})
    hub.send("synthesize", {"text": regret, "voice": None})
    reply(hub, tone(400, 8000, 22050))
    while (kind := hub.read()[0]) != "played":
        assert kind == "audio-chunk"


def test_what_alice_answers_is_said_here_while_nobody_hears_her(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    device.refers, weather = True, "Сейчас +1, сегодня от +1 до +6."
    room.answers = {"погода в белграде": weather, "включи джаз": "Включаю", "сколько будет": ""}
    listening(room, hub)
    device.mind.put("on")
    room.makes_way("pauses", "alice falls silent")
    unknown(hub, "погода в белграде")
    room.speaks(1)
    assert [(rate, len(pcm)) for rate, pcm in room.played] == [(16000, len(weather) * 320)]
    room.shows("ready", "on", "again", thinking=True)  # From the request on until she speaks.
    # The music waits until all of that is over.
    room.makes_way("погода в белграде", "alice falls silent", "goes on")
    unknown(hub, "включи джаз")  # That sounds itself, and what was there does not come back.
    room.makes_way("pauses", "alice falls silent", "включи джаз")
    room.shows("on", "again", thinking=True)
    time.sleep(sat.CALM_S + 0.1)
    room.makes_way()
    room.speaks(1)
    assert "+1" not in capfd.readouterr().err


LONG = "Байкал — самое глубокое озеро на Земле, его глубина больше тысячи шестисот метров."


def test_words_that_the_log_hides_are_said_once_alice_has_repeated_them(
    room: Room, device: sat.Satellite,
) -> None:
    device.refers, room.answers = True, {"расскажи про байкал": LONG}
    device.refer("расскажи про байкал", "Нет.", device.hush)
    room.speaks(1)
    assert len(room.played[0][1]) == len(LONG) * 320
    assert [each for each in room.music if each != "goes on"] == [
        "pauses", "alice falls silent", "расскажи про байкал",
        "alice falls silent", "повтори", "alice falls silent"]


def test_a_request_that_the_station_has_refused_is_asked_again(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    device.refers, room.answers = True, {"сколько будет": "Два"}
    room.refuses = 1
    device.refer("сколько будет", "Нет.", device.hush)
    room.speaks(1)
    assert len(room.played[0][1]) == len("Два") * 320
    assert room.music.count("сколько будет") == 2
    room.refuses = 9  # But not for ever, and nobody waits for what has never come.
    monkeypatch.setattr(sat, "ARRIVES_S", 0.2)
    monkeypatch.setattr(answers, "ENDS_S", 0.2)
    room.music.clear()
    began = time.monotonic()
    device.refer("сколько будет", "Нет.", device.hush)
    room.speaks(2)
    assert room.music.count("сколько будет") == 2 and time.monotonic() - began < 5
    assert len(room.played[1][1]) == len(sat.NOBODY) * 320


def test_at_the_end_of_a_game_alices_last_word_is_said_here(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    device.refers, device.model = True, "station-mini3"
    listening(room, hub)
    device.mind.put("on")
    room.makes_way("pauses", "alice falls silent")
    hub.send("transcript", {"text": "пауза"})  # Mostly she has nothing to say to that.
    room.makes_way("пауза")
    room.answers, room.lasts = {"стоп": "Будет скучно — обращайтесь."}, 0.2
    hub.send("transcript", {"text": "хватит"})
    room.speaks(1)
    assert len(room.played[0][1]) == len("Будет скучно — обращайтесь.") * 320
    # Whatever still plays there makes way for this.
    room.makes_way("стоп", "alice falls silent", "pauses", "alice falls silent", "goes on")
    room.answers = {"стоп": ""}  # If it does not get there, nobody waits for that for long.
    monkeypatch.setattr(sat, "ARRIVES_S", 0.2)
    began = time.monotonic()
    device.obey("stop", None)
    assert time.monotonic() - began < 1


@pytest.mark.parametrize("beside", [False, True])
def test_the_music_of_a_mini_1_goes_on_when_alice_ends(
    room: Room, device: sat.Satellite, beside: bool,
) -> None:
    device.refers, device.model = True, "station-mini"
    room.answers, room.plays = {"сколько будет": "Два"}, beside
    device.refer("сколько будет", "Нет.", device.hush)
    assert room.music[3:4] == ["alice falls silent" + " beside music" * beside]


@pytest.mark.parametrize("request_, typed", [
    ("А кто такой Пушкин?", True), ("Вега, где находится Мальта?", True),
    ("Какая погода в Токио?", True), ("расскажи мне коротко про космос", True),
    ("Объясни, почему идёт дождь", True), ("Сколько будет семь на восемь?", False),
    ("Как по-английски яблоко?", False), ("Кто это поёт?", False), ("Где мой телефон?", False),
    ("расскажи сказку", False), ("включи джаз", False), ("вызови такси", False),
])
def test_only_what_has_words_in_the_log_is_typed(request_: str, typed: bool) -> None:
    assert bool(sat.WRITTEN.search(" ".join(sat._spoken(request_)))) is typed


def test_a_question_is_typed_on_a_mini_1_and_the_cloud_asked_only_for_what_that_does_not_tell(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    device.refers, device.model, hub = True, "station-mini", "http://hub/webhook"
    room.written = {"А кто такой Пушкин?": "Поэт."}
    room.answers = {"Как мычит корова?": "Му", "сколько будет два и два": "4", "вызови такси": "Да"}
    said = "А кто такой Пушкин?", "Как мычит корова?", "сколько будет два и два", "вызови такси"
    for request in said:
        device.refer(request, "Нет.", device.hush)
    room.speaks(4)
    assert [len(sound) // 320 for _, sound in room.played] == [len("Поэт."), 2, 1, 2]
    room.obeys(("kitchen", said[0], ""), ("kitchen", said[1], ""),
               *(("kitchen", request, hub) for request in said[1:]))
    # What is written there was not said, so there is nothing to end.
    assert "alice falls silent" not in room.music[room.music.index(said[0]):
                                                  room.music.index(said[1])]
    # An answer that comes too late would be heard if the cloud was asked for another one.
    monkeypatch.setattr(sat, "ALICE_S", 0.3)
    room.written["Кто там?"] = "…"
    device.refer("Кто там?", "Нет.", device.hush)
    room.speaks(5)
    assert len(room.played[4][1]) // 320 == len(sat.NOBODY) and room.orders[-1][2] == ""
    room.types = False  # Then the cloud is asked at once.
    device.refer("Как мычит корова?", "Нет.", device.hush)
    room.speaks(6)
    assert len(room.played[5][1]) // 320 == 2


def test_a_question_of_alices_is_asked_here_and_she_gets_the_reply(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.refers = True
    room.answers = {"погода": "В каком городе?", "нет": "Тогда в другом?", "в белграде": "Дождь."}
    heard, _ = listening(room, hub)
    with sounding(heard):
        unknown(hub, "погода")
        replies(hub, "нет")
        replies(hub, "в белграде")
        room.speaks(3)
        room.obeys(*(("kitchen", said, "http://hub/webhook")
                     for said in ("погода", "нет", "в белграде")))
        device.replying = False  # Another phrase, after her name.
        unknown(hub, "погода")
        replies(hub, "хватит")
        room.speaks(4)  # She is told that, too.
        room.obeys(*(("kitchen", said, "http://hub/webhook") for said in ("погода", "хватит")))
        deadline = time.monotonic() + 5
        while device.referring.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not device.referring.locked()
    device.mind.put("off")
    assert room.mind[-1] == "again"


class Claude:
    """claude.Claude's surface."""

    def __init__(self, answers: dict[str, list[str]],
                 orders: dict[str, list[str]] | None = None) -> None:
        self.answers, self.orders, self.prepared, self.lost = answers, orders or {}, 0, False
        self.begun, self.asked, self.hard = list[str](), list[str](), list[str]()
        self.judged: list[tuple[str, bool]] = []
        self.talks: dict[str, list[str]] = {}

    def prepare(self) -> None:
        self.prepared += 1

    def begin(self, station: str, said: str, hard: bool = False, talks: bool = False) -> None:
        self.begun.append(said)
        self.hard += [said] * hard

    def meant(self, station: str, said: str, hush: Any, hard: bool,
              answers: bool) -> list[str] | None:
        assert station == "kitchen" and hush is not None
        self.judged.append((said, answers))
        self.hard += [said] * hard
        return self.orders.get(said)

    def answer(self, station: str, said: str, hush: Any, talks: bool = False) -> Any:
        assert station == "kitchen" and hush is not None
        self.asked.append(said)
        told = (self.talks if talks else self.answers).get(said)
        return iter(told) if told else "" if told is not None else None


def test_a_conversation_needs_her_name_only_once_and_the_home_helps(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Давай поговорим о космосе.": ["С радостью.", "Куда хотите?"],
                    "На Марс.": ["Там холодно."], "А теперь реклама.": [], "И что?": ["Много."]}
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Давай поговорим о космосе."})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, "На Марс.")
        replies(hub, "А теперь реклама.")
        replies(hub, "Сколько будет дважды два?")
        replies(hub, "И что?")
        replies(hub, "Какая погода завтра?")
        passed_on(device, hub, "Какая погода завтра?", "Снег")
        replies(hub, "Включи свет.")
        passed_on(device, hub, "Включи свет.", "Включила")
        replies(hub, "Ну всё, хватит.")
        room.speaks(7)
        time.sleep(0.5)
        assert device.replies is None and not device.asking and room.orders == []
    assert said == ["С радостью.", "Куда хотите?", "Там холодно.", "4", "Много.",
                    "Хорошо, поговорим ещё."]
    assert claude.asked == [*claude.talks]
    log = capfd.readouterr().err
    assert "Traceback" not in log and not any(word in log for word in ("Марс", "еклам", "холодно"))


def test_a_message_comes_between_two_phrases_of_a_conversation(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Давай поговорим о космосе.": ["Куда хотите?"], "На Марс.": ["Там холодно."]}
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Давай поговорим о космосе."})
        assert hub.read()[1] == sat.NOTHING and soon(lambda: device.asking)
        began = time.monotonic()
        assert device.bring("Саша едет домой.", lambda said: "Ответила.") == ""
        assert time.monotonic() - began < 5  # Nobody has said anything there just then.
        while hub.read()[1] != sat.NOTHING:
            pass
        hub.send("error", {"code": "validation-error", "text": "synthetic"})
        replies(hub, "На Марс.")
        assert soon(lambda: len(said) == 3) and soon(lambda: device.asking)
        device.spoken = True  # Somebody is in the middle of a phrase: that is heard first.
        brought = threading.Thread(target=device.bring, args=("Чай готов.", False))
        brought.start()
        time.sleep(0.6)
        assert len(said) == 3
        device.spoken = False
        brought.join(5)
        assert not brought.is_alive()
    assert said == ["Куда хотите?", "Саша едет домой.", "Там холодно.", "Чай готов."]


@pytest.mark.parametrize("reply, left, told", [
    ("Пока!", "пока", []), ("Ладно, пока, Вега.", "пока", []),
    ("Ну всё, до свидания!", "до свидания", []), ("Кто здесь?", "", ["Не получается ответить."])])
def test_a_conversation_ends_with_a_farewell_or_without_an_answer(
    room: Room, device: sat.Satellite, hub: Hub, reply: str, left: str, told: list[str],
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Поболтай со мной.": ["Давайте."]}
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Поболтай со мной."})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, reply)
        if left:
            passed_on(device, hub, left, "Ладно")
        room.speaks(2)
        time.sleep(0.5)
        assert device.replies is None and not device.prompted and not device.asking
    assert said == ["Давайте.", *told]


def test_a_conversation_goes_on_when_she_is_called_soon_after_it_broke_off(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Поговорим.": ["О чём?"], "О море.": ["Оно солёное."]}
    monkeypatch.setattr(sat, "REPLY", sat.SECOND // 2)
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Поговорим."})
        assert hub.read()[1] == sat.NOTHING
        while hub.read()[0] != "audio-stop":
            pass  # Nobody says anything.
        hub.send("error", {"text": "nothing", "code": "stt-no-text-recognized"})
        time.sleep(0.5)
        assert device.replies is None and not device.chatting
        for said in ("Включи свет.", "Тише.", "Хватит."):
            assert not device.goes_on_talking(said)
        device.replying = False  # Her name was said.
        # What the home knows by itself is no part of it.
        hub.send("transcript", {"text": "Который час?"})
        hub.send("synthesize", {"text": "Три часа"})
        reply(hub, tone(300, 8000, 22050))
        hub.send("transcript", {"text": "О море."})
        hub.send("synthesize", {"text": UNKNOWN})
        hub.send("audio-start", sat.SOUND)
        hub.send("audio-stop")
        replies(hub, "Пока.")
        passed_on(device, hub, "пока", "До встречи")
        room.speaks(4)
        time.sleep(0.3)
    assert claude.asked == ["Поговорим.", "О море."]
    assert not device.goes_on_talking("О море.")  # That one is over.


def test_in_a_conversation_the_home_keeps_what_whoever_talks_asks_for(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Поговорим.": ["О чём?"]}
    _, speaks = family(tmp_path, device)
    heard, _ = listening(room, hub)
    with sounding(heard):
        speaks["now"] = MASHA
        hub.send("transcript", {"text": "Поговорим."})
        assert hub.read()[1] == sat.NOTHING
        room.speaks(1)
        speaks["now"] = SASHA
        replies(hub, "Завтра в девять напомни позвонить врачу.")
        replies(hub, "Таймер на пять минут.")
        replies(hub, "Хватит.")
        room.speaks(4)
    assert [key.rpartition("\t")[2] for key in device.reminders.due] == ["Саша"]
    assert len(device.alarms.due) == 1 and claude.asked == ["Поговорим."]
    for said in ("меня зовут лена", "через час напомни маше про таблетки"):
        device.talked = time.monotonic()
        assert not device.goes_on_talking(said) and not device.chats(said)


def test_a_conversation_is_over_when_she_is_silenced(device: sat.Satellite, room: Room) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"поговорим": ["О чём?"]}
    room.lasts = 5
    talks = threading.Thread(target=device.chat, args=(claude, "поговорим", device.hush))
    talks.start()
    room.speaks(1)
    device.silence()  # «Хватит», over her voice.
    talks.join()
    assert not device.goes_on_talking("о море")
    device.talked = time.monotonic()  # Somebody has called her,
    device.do(SimpleNamespace(send=lambda *_: None), "хватит")  # type: ignore[arg-type]
    assert not device.goes_on_talking("о море")  # for that.


def test_who_calls_while_claude_thinks_is_not_answered_twice(
    device: sat.Satellite, room: Room,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]

    def answer(station: str, said: str, hush: Any, talks: bool) -> Any:
        device.known = True  # Her name.
        device.silence()
        return iter(["Из-за ржавчины."])

    claude.answer = answer  # type: ignore[method-assign]
    device.chat(claude, "почему он красный", device.hush)  # type: ignore[arg-type]
    assert room.played == [] and device.goes_on_talking("а почему он красный")


def test_a_conversation_begins_behind_the_greeting(device: sat.Satellite, room: Room) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"давай поговорим о море": ["Оно солёное."]}
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    device.ask = lambda text, leisure=1: device.tell(text) and None  # type: ignore
    device.greet("night", "давай поговорим о море", device.hush)
    assert said == ["Спокойной ночи.", "Оно солёное."]


def test_in_a_conversation_claude_is_asked_in_the_first_pause(device: sat.Satellite) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    device.router = SimpleNamespace()  # type: ignore[assignment]
    device.chatting = device.replying = True
    for said in ("а почему", "включи свет", "хватит", "сколько будет дважды два", "пока", ""):
        heard: Future[str] = Future()
        heard.set_result(said)
        device.foresee(heard)
    assert claude.begun == ["а почему"]
    device.chatting = device.replying = False  # What begins one, and no reply to her.
    heard = Future()
    heard.set_result("давай поговорим о море")
    device.foresee(heard)
    device.replying = True
    device.foresee(heard)
    assert claude.begun == ["а почему", "давай поговорим о море"]
    # One that broke off goes on, but not with what the encyclopedia knows.
    device.replying, device.talked = False, time.monotonic()
    device.router = SimpleNamespace(meant=lambda said: ("nobody", 0.9))  # type: ignore[assignment]
    device.looked_up = {"столица франции": "Париж"}.get  # type: ignore[method-assign]
    for said in ("столица франции", "какое оно глубокое"):
        heard = Future()
        heard.set_result(said)
        device.foresee(heard)
    assert claude.begun[2:] == ["какое оно глубокое"]


def test_a_conversation_ends_when_only_others_talk(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    claude.talks = {"Поговорим.": ["О чём?"], "Реклама.": []}
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Поговорим."})
        assert hub.read()[1] == sat.NOTHING
        for _ in range(3):
            replies(hub, "Реклама.")
        room.speaks(1)
        time.sleep(0.5)
        assert device.replies is None and not device.prompted and not device.asking
    assert len(claude.asked) == 4


def test_claude_is_asked_before_alice(room: Room, device: sat.Satellite, hub: Hub) -> None:
    device.claude = claude = Claude({  # type: ignore[assignment]
        "почему небо голубое": ["Свет.", "Он синий."], "сколько градусов в водке": ["Сорок."]})
    device.refers, room.answers = True, {"какие пробки": "Их нет."}
    listening(room, hub)
    unknown(hub, "почему небо голубое")
    room.speaks(1)  # As it is written.
    assert len(room.played[-1][1]) == len("Свет.Он синий.") * 320
    assert device.script == {"свет", "он", "синий"} and room.orders == []
    unknown(hub, "какие пробки")
    room.speaks(2)
    room.obeys(("kitchen", "какие пробки", "http://hub/webhook"))
    device.refer("какие у меня будильники", "Их нет.", device.hush)  # Only she may know.
    assert room.orders.pop()[1] == "какие у меня будильники"
    assert claude.asked == ["почему небо голубое", "какие пробки"]
    assert claude.judged == [(said, True) for said in claude.asked]
    # A place that the hub does not know Claude does not know either.
    unknown(hub, "какая погода на копаонике", "Не знаю такого места")
    room.obeys(("kitchen", "какая погода на копаонике", "http://hub/webhook"))
    assert len(claude.asked) == len(claude.judged) == 2
    unknown(hub, "сколько градусов в водке", "Не знаю такого места")  # That is none.
    room.speaks(3)
    assert len(room.played[-1][1]) == len("Сорок.") * 320 and room.orders == []
    device.refers = False
    device.refer("почему", "Не знаю.", device.hush, True)
    room.speaks(4)
    assert len(room.played[-1][1]) == len("Не знаю.") * 320


def test_what_is_said_in_other_words_is_done_by_the_home(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    knows = {"в зале темновато": ("light_on", 0.95), "вызови такси": ("alice", 0.9),
             "почему темно": ("think", 0.9), "темно": ("light_on", 0.5),
             "темно в шкафу": ("light_on", 0.95), "сделай синеньким": ("light_on", 0.5)}
    device.router = SimpleNamespace(  # type: ignore[assignment]
        meant=lambda said: knows.get(said, ("nobody", 0.99)), seen={"в комн": ["light_on"]})
    device.refers, room.answers = True, {"вызови такси": "Едет.", "включи торшер": "Нет такого.",
                                         "сделай синеньким": "Синий так синий."}
    device.claude = claude = Claude({"почему темно": ["Ночь."]}, {  # type: ignore[assignment]
        "темно": ["включи свет", "тише"], "ой да ладно": [], "включи торшер": ["включи торшер"],
        "сделай синеньким": ["сделай синеньким"], "темно в шкафу": ["включи торшер"],
        "приберись на кухне": ["включи пылесос", sat.claude.Said("Только там он не умеет.")]})
    listening(room, hub)

    def says(request: str) -> None:
        device.taken = False  # Another phrase,
        device.free.clear()  # and the hub is at work on it.
        hub.send("transcript", {"text": request})
        hub.send("synthesize", {"text": UNKNOWN})
        reply(hub, tone(300, 8000, 22050))

    says("в зале темновато")
    passed_on(device, hub, "включи свет в зале", "Включён свет")
    room.speaks(1)
    assert not claude.judged and room.orders == []  # Nobody else was asked.
    says("вызови такси")
    room.speaks(2)
    room.obeys(("kitchen", "вызови такси", "http://hub/webhook"))
    assert not claude.judged
    says("темно")
    passed_on(device, hub, "включи свет", "Включён свет")
    room.speaks(3)
    room.obeys(("kitchen", "quieter"))
    says("включи торшер")  # The hub has just said that it knows no such thing.
    room.speaks(4)
    room.obeys(("kitchen", "включи торшер", "http://hub/webhook"))
    says("почему темно")
    room.speaks(5)
    device.mind.put("on")
    says("ой да ладно")
    deadline = time.monotonic() + 5
    while len(claude.judged) < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert claude.judged == [
        (said, True) for said in ("темно", "включи торшер", "почему темно", "ой да ладно")]
    time.sleep(0.2)
    assert len(room.played) == 5 and room.orders == [] and room.mind[-1] != "on"
    assert claude.asked == claude.hard == ["почему темно"]
    says("темно в шкафу")  # The small model has never heard of such a light.
    passed_on(device, hub, "включи торшер", "Включён торшер")
    room.speaks(6)
    says("сделай синеньким")  # Claude is not sure what it was about, and Alice may know it.
    room.speaks(7)
    room.obeys(("kitchen", "сделай синеньким", "http://hub/webhook"))
    says("приберись на кухне")  # What the home cannot do of that she says behind it.
    passed_on(device, hub, "включи пылесос", "Пылесос запущен")
    room.speaks(9)
    assert len(room.played[-1][1]) == len("Только там он не умеет.") * 320
    assert device.previous[0] == "включи пылесос" and room.orders == []
    told = capfd.readouterr().err
    assert '"event": "understood", "sure": 0.95' in told and "темно" not in told


def test_the_home_has_to_know_what_only_it_could_do(
    device: sat.Satellite, bedroom: tuple[sat.Satellite, Any], tmp_path: Path,
) -> None:
    device.scenes = scenes.Scenes(tmp_path / "scenes.json", device.log, time.time)
    for order in ("передай в спальню что чай готов", "включи свет", "какие у меня дела",
                  "расскажи анекдот", "каждый день в семь буди меня", "позвони в спальню",
                  "через час включи радио джаз", "через час выключи свет",
                  "завтра в семь скажи какая погода", "в семь позови всех ужинать"):
        assert device.able(order), order
    for order in ("позвони в гараж", "спроси в гараже кто там", "каждый день в девять вечера",
                  "расскажи про нас", "если что скажи", "через два часа спроси пил ли я таблетки",
                  "завтра в семь передай маше что ужин"):
        assert not device.able(order), order


def test_a_louder_in_between_is_passed_over(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    for asked, then, means in (
            ("какая погода", "а завтра", "какая погода завтра"),
            ("какая погода", "ещё", "громче"),
            ("включи свет", "теперь синий", "включи синий свет")):
        device.previous, device.nudged = (asked, time.monotonic()), ("", -math.inf)
        device.do(hub, "громче")
        assert device.goes_on(then) == means
        device.previous, device.nudged = (asked, time.monotonic() - 3600), ("", -math.inf)
        device.do(hub, "громче")  # Nobody remembers an hour later what was asked before.
        assert device.goes_on(then) == (means if then == "ещё" else "")
    room.obeys(*[("kitchen", "louder")] * 6)


def test_what_is_changed_of_the_music_leaves_it_the_last_request(device: sat.Satellite) -> None:
    done: list[str] = []
    device.obey = lambda order, level: done.append(order)  # type: ignore[method-assign]
    device.previous, device.called = ("включи джаз", time.monotonic()), True
    device.free.set()
    for heard in ("Другую, эту я знаю.", "Сделай погромче, ничего не слышно."):
        words: Future[str] = Future()
        words.set_result(heard)
        request = device.asks(words)
        device.remember(request)
        assert device.own(request) is not None or device.passes_over(request, device.hush)
        assert device.previous[0] == "включи джаз"
    assert done == ["next"] and device.goes_on("на час") == "играй час"


def test_what_plays_is_ended_by_a_bare_order(device: sat.Satellite) -> None:
    device.music = player = SimpleNamespace(  # type: ignore[assignment]
        means=lambda order: True, wish=lambda said, who: None, plainly=str, items=[])
    for said in ("выключи", "Всё, выключай.", "выключи это", "выруби"):
        work = device.own(said)
        assert work is not None and work.func == device.obey and work.args[0] == "stop", said
    player.means = lambda order: False  # Then that is about something else.
    assert device.own("выключи") is None


def test_what_goes_on_may_have_a_remark_behind_it(device: sat.Satellite) -> None:
    first = "поставь таймер на десять минут"
    if set_it := device.own(first):
        set_it()
    device.previous, device.called = (first, time.monotonic()), True
    device.book = Path("no encyclopedia")
    device.free.set()
    for heard, minutes in (("Нет, на пять, этого хватит.", 5), ("Нет, у меня болит голова.", 5),
                           ("Нет, на двадцать, пирог ещё сырой.", 20)):
        words: Future[str] = Future()
        words.set_result(heard)
        request = device.asks(words)
        before, device.previous = device.previous, (request, time.monotonic())
        assert device.passes_over(request, device.hush) == (minutes != 5 or "пять" in heard)
        assert [key.split()[2] for key in device.alarms.due] == [f"{minutes * 60}"]
        device.previous = before


def test_what_is_told_beside_a_request_keeps_nobody_from_doing_it(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.claude = claude = Claude({}, {  # type: ignore[assignment]
        "сделай уютно к нам гости": ["включи свет"]})
    device.refers, room.answers = True, {"включи то не знаю что я забыла": "Не знаю."}
    listening(room, hub)

    def says(request: str) -> None:
        device.taken = False  # Another phrase,
        device.free.clear()  # and the hub is at work on it.
        hub.send("transcript", {"text": request})
        hub.send("synthesize", {"text": UNKNOWN})
        reply(hub, tone(300, 8000, 22050))

    says("включи свет а то темно")  # The hub knows it without that,
    passed_on(device, hub, "включи свет", "Включён свет")
    room.speaks(1)
    assert device.previous[0] == "включи свет"  # From that «а в спальне» goes on,
    says("сделай потише у меня созвон")  # or the station does,
    room.obeys(("kitchen", "quieter"))
    says("слушай мы уходим выключи свет и сделай потише")  # and two requests are still two.
    passed_on(device, hub, "выключи свет", "Выключен свет")
    room.speaks(2)
    room.obeys(("kitchen", "quieter"))
    assert not claude.judged and room.orders == []  # Nobody else has heard of that.
    says("сделай уютно к нам гости")  # Whoever understands more hears all of it.
    passed_on(device, hub, "сделай уютно", UNKNOWN)
    passed_on(device, hub, "включи свет", "Включён свет")
    room.speaks(3)
    assert device.previous[0] == "включи свет"  # and from what that has meant.
    assert [said for said, _ in claude.judged] == ["сделай уютно к нам гости"]


def test_an_answer_is_begun_in_the_pause_that_may_end_the_question(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    device.router = SimpleNamespace(meant=lambda said: {  # type: ignore[assignment]
        "почему темно": ("facts", 0.9), "почему темно и сыро": ("think", 0.9)}.get(
            said, ("light_on", 0.99)))
    room.fires = [1000]
    room.sounds = {1000: "вега", 800: "почему темно", 900: "и сыро"}
    device.recognized = lambda pcm: device.quick(pcm)[0]

    def begun(*phrases: str) -> None:
        deadline = time.monotonic() + 5
        while len(claude.begun) < len(phrases) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert device.asking and claude.begun == list(phrases)

    heard = called(room, hub, (300, 100), (700, 800), (400, 100))
    begun("почему темно")
    aloud(heard, (400, 900), (400, 100))
    begun("почему темно", "почему темно и сыро")
    assert claude.hard == ["почему темно и сыро"]
    room.cyan |= {"#002020"}
    device.night = (0, 23) if datetime.now().hour < 23 else (23, 9)
    aloud(heard, (400, 800), (400, 100))
    assert len(claude.begun) == 2


@pytest.mark.parametrize("hour, night", [(22, False), (23, True), (3, True), (9, False)])
def test_at_night_only_orders_are_worth_a_word(
    room: Room, device: sat.Satellite, monkeypatch: Any, capfd: Any, hour: int, night: bool,
) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 12, 28, hour, 30)

    monkeypatch.setattr(sat, "datetime", Clock)
    room.cyan |= {"#002020"}
    device.night, device.refers = (23, 9), True
    room.answers = {"включи торшер": "Нет такого.", "вызови такси": "Куда едем?"}
    device.claude = claude = Claude(  # type: ignore[assignment]
        {"почему темно": ["Ночь."]}, {"ля ля ля": []})
    device.router = SimpleNamespace(  # type: ignore[assignment]
        meant=lambda said: ("alice" if said == "вызови такси" else "chat", 0.9), seen={})
    device.mind.put("on")
    device.refer("почему темно", UNKNOWN, device.hush, True)
    if not night:
        room.speaks(1)
    time.sleep(0.2)
    assert room.mind[-1] != "on" and len(room.played) == (not night)
    assert claude.asked == [said for said, _ in claude.judged] == ["почему темно"] * (not night)
    device.router = None
    claude.judged.clear()
    device.refer("ля ля ля", UNKNOWN, device.hush, True)  # Judged by Claude at any hour,
    device.refer("мне скучно", UNKNOWN, device.hush, True)  # who need not write an answer then.
    assert claude.judged == [("ля ля ля", not night), ("мне скучно", not night)]
    assert room.orders == [] if night else [
        order for _, order, _ in room.orders] == ["мне скучно"]
    room.orders.clear()
    device.refer("включи торшер", UNKNOWN, device.hush, True)
    device.refer("какие у меня будильники", "Их нет.", device.hush)  # The home knew that kind.
    assert [order for _, order, _ in room.orders] == ["включи торшер", "какие у меня будильники"]
    assert device.further
    told = capfd.readouterr().err
    assert ('"keeps silent", "why": "night"' in told) == night and "темно" not in told


def test_a_connection_to_claude_is_there_as_soon_as_she_is_called(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    assert claude.prepared == 0
    said(heard, (600, 100))
    assert hub.read()[0] == "detection" and claude.prepared == 1 and not claude.asked


def test_what_alice_answers_to_a_command_is_said_here_too(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.refers, device.model = True, "station-mini3"
    room.answers = {"лайк": "Запомнила."}
    listening(room, hub)
    device.mind.put("on")
    room.makes_way("pauses", "alice falls silent")
    hub.send("transcript", {"text": "лайк"})
    # That is about what plays, so it plays, and «стоп» would end that, too.
    room.makes_way("goes on", "лайк")
    assert room.journal is not None
    room.journal.put(log.state("IDLE").encode())
    room.speaks(1)
    assert len(room.played[0][1]) == len("Запомнила.") * 320
    room.makes_way("pauses", "alice falls silent", "goes on")


@pytest.mark.parametrize("model", ["station-mini", "station-mini3"])
def test_whoever_calls_her_meanwhile_need_not_wait_for_alice(
    room: Room, device: sat.Satellite, monkeypatch: Any, model: str,
) -> None:
    room.answers, device.model = {"сколько будет": "" if model == "station-mini" else "…"}, model
    device.refers = True
    asked = threading.Thread(target=device.refer, args=("сколько будет", "Нет.", device.hush))
    asked.start()
    room.obeys(("kitchen", "сколько будет", "http://hub/webhook"))
    device.silence()
    asked.join(0.5)
    # What Yandex's cloud has not brought to a Mini 1 yet cannot be ended there.
    assert asked.is_alive() is (model == "station-mini")
    if room.journal is not None:
        room.journal.put((log.came(*log.SPOKEN) + log.state("SPEAKING", "Два")).encode())
    asked.join(5)
    assert "alice falls silent" + " beside music" * (model == "station-mini3") in room.music
    assert room.played == []
    monkeypatch.setattr(sat, "ALICE_S", 0.2)  # And if she never answers:
    device.refer("сколько будет", "Нет.", device.hush)
    room.speaks(1)
    assert len(room.played[0][1]) == len(sat.NOBODY) * 320
    monkeypatch.setattr(sat.internet, "there", lambda: False)
    device.refer("сколько будет", "Нет.", device.hush)
    room.speaks(2)
    assert len(room.played[1][1]) == len(sat.internet.LOST) * 320


def test_a_pause_that_may_have_been_refused_is_ordered_once_more(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "LINK_S", 0.2)
    device.mind.put("on")
    room.makes_way("pauses", "pauses")
    device.hold(False)
    room.makes_way("goes on")
    device.mind.put("off")
    time.sleep(sat.CALM_S + 0.1)
    device.mind.put("on")
    room.makes_way("pauses")
    device.hold(False)  # That was a short one: the music is not to stop for good.
    time.sleep(0.3)
    room.makes_way("goes on")


@pytest.mark.parametrize("model", ["station-mini", "station-mini3"])
def test_whoever_calls_alice_meanwhile_hears_her_and_nobody_else(
    room: Room, device: sat.Satellite, model: str, capfd: Any,
) -> None:
    room.answers, device.model, device.refers = {"сколько будет": "…"}, model, True
    asked = threading.Thread(target=device.refer, args=("сколько будет", "Нет.", device.hush))
    asked.start()
    room.obeys(("kitchen", "сколько будет", "http://hub/webhook"))
    assert room.journal is not None
    room.journal.put(log.line(log.CALLED).encode())
    asked.join(1)
    assert not asked.is_alive() and room.journal is None  # The station is as loud as before.
    deadline = time.monotonic() + 5
    while room.mind[-1] == "on" and time.monotonic() < deadline:  # The light goes out by itself.
        time.sleep(0.01)
    assert room.mind[-1] != "on" and room.played == []
    assert "alice falls silent" not in "".join(room.music[2:])  # What she is asked now goes on.
    assert '"event": "alice is called"' in capfd.readouterr().err


def test_her_name_ends_what_alice_says_but_not_what_she_is_asked_then(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.refers, room.fires, room.sounds = True, [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    room.makes_way("pauses", "alice falls silent")
    hub.send("voice-stopped", {"timestamp": 1})
    hub.send("transcript", {"text": "выключи музыку через час"})
    room.makes_way("goes on", "выключи музыку через час")
    device.hold(True)  # Meant for the light that has just gone out.
    time.sleep(sat.CALM_S + 0.1)
    room.makes_way()


def test_the_music_ends_by_alices_timer_and_she_may_know_of_other_alarms(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    asked = ("Выключи музыку через час.", "поставь таймер сна на полчаса", "выключись в полночь",
             "какие будильники стоят", "сколько осталось до таймера")
    device.refers = True
    for request in asked:
        hub.send("transcript", {"text": request})
        assert hub.read()[1] == sat.NOTHING
        room.obeys(("kitchen", request, "http://hub/webhook"))
    assert room.played == []
    hub.send("transcript", {"text": "поставь будильник на семь утра"})
    room.speaks(1)
    hub.send("transcript", {"text": "какие будильники стоят"})
    room.speaks(2)
    assert room.orders == []  # This one stands here.


def test_a_request_that_alice_cannot_get_is_answered_with_the_hubs_regret(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any,
) -> None:
    listening(room, hub)
    for refers in (True, False):  # Or if this station may not ask her at all.
        device.refers = refers
        hub.send("transcript", {"text": "дальше некуда"})
        hub.send("synthesize", {"text": UNKNOWN, "voice": None})
        reply(hub, tone(400, 8000, 22050))
        assert hub.read()[0] == "played"
        room.speaks(1 if refers else 2)
    room.obeys(("kitchen", "дальше некуда", "http://hub/webhook"))
    assert capfd.readouterr().err.count("alice not asked") == 1
    assert [rate for rate, _ in room.played] == [16000, 22050]  # In her own voice at first.


@pytest.mark.parametrize("said, level", [
    ("громче на два", 9), ("громче на пять", 10), ("тише на тридцать процентов", 4),
    ("тише на девять", 1)])  # She is still to be heard then.
def test_the_volume_changes_by_several_levels_at_once(
    room: Room, device: sat.Satellite, hub: Hub, said: str, level: int,
) -> None:
    listening(room, hub)
    device.voice.level = sat.loudness.SCALE["station-mini3"][14]  # The seventh.
    hub.send("transcript", {"text": said})
    assert hub.read()[0] == "run-pipeline"
    room.obeys(("kitchen", level))


def test_a_command_to_the_station_is_carried_out_there_and_the_hub_forgets_it(
    room: Room, hub: Hub, capfd: Any,
) -> None:
    listening(room, hub)
    for said, *orders in [
            ("Громче.", ("kitchen", "louder")), ("громкость семь", ("kitchen", 7)),
            ("выключи звук", ("kitchen", 0, "mute")), ("включи звук", ("kitchen", 7, "unmute")),
            ("включи звук", ("kitchen", 3, "unmute")),  # It is on, and louder than that.
            ("пауза", ("kitchen", "pause", "http://hub/webhook")),
            ("дальше", ("kitchen", "next", "http://hub/webhook")),  # This one fails.
            ("тише", ("kitchen", "quieter"))]:
        hub.send("transcript", {"text": said})
        assert hub.read()[:2] == ("run-pipeline", {"start_stage": "tts", "end_stage": "tts"})
        room.obeys(*orders)
    hub.send("transcript", {"text": "включи свет"})
    assert hub.quiet() and room.orders == []  # Anything else is the hub's.
    log = capfd.readouterr().err
    assert '"not told", "order": "next", "error": "synthetic"' in log
    assert '"told", "order": "pause", "outcome": "sent"' in log
    assert '"volume", "outcome": "applied", "before": 7, "now": 6' in log
    assert not any(word in log.casefold() for word in ("громче", "тише", "свет"))


@pytest.mark.parametrize("ducks", [False, True])
@pytest.mark.parametrize("words", ["какая погода", "поставь таймер", "пауза", "лайк", "громче"])
def test_the_music_makes_way_for_her_and_goes_on_unless_it_was_told_to_end(
    room: Room, device: sat.Satellite, hub: Hub, words: str, ducks: bool,
) -> None:
    room.ducks = ducks
    softer, before = ("softer", "as before") if ducks else ("pauses", "goes on")
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    room.makes_way()
    said(heard, (600, 100))
    room.makes_way(softer)
    hub.send("voice-stopped", {"timestamp": 1})
    time.sleep(sat.CALM_S + 0.1)
    room.makes_way()  # She thinks.
    if words == "какая погода":
        room.lasts = 1.0
        reply(hub, tone(400, 8000, 22050))
        room.speaks(1)
        room.makes_way()
        assert hub.read()[0] == "detection"
        while hub.read()[0] != "played":
            pass
        room.makes_way()  # She might have asked something.
        room.makes_way(before)
        return
    hub.send("transcript", {"text": words})
    while hub.read()[1] != sat.NOTHING:
        pass
    hub.send("error", {"code": "validation-error", "text": "synthetic"})  # To that.
    if words == "поставь таймер":
        room.speaks(1)
        aloud(heard, (1000, 100))
        assert device.replying  # She has asked for how long, and listens without her name.
        room.makes_way()
        hub.send("error", {"code": "stt-no-text-recognized", "text": "synthetic"})
        room.makes_way(before)
    elif words == "пауза":
        room.makes_way("pause", *["as before"] * ducks)
    else:
        room.makes_way(before, *["like"] * (words == "лайк"))


def test_radio_and_the_homes_own_music_take_the_place_of_alices(
    room: Room, device: sat.Satellite, hub: Hub, capfd: Any, monkeypatch: Any,
) -> None:
    did: list[str] = []
    wishes = {"включи радио маяк": "Включаю Радио Маяк.", "включи радио через час": "нет",
              "включи джаз на полчаса": "Включаю джаз.", "что играет": OSError("synthetic")}

    def does(name: str) -> Callable[[], str]:
        def work() -> str:
            did.append(name)
            if isinstance(answer := wishes.get(name, ""), OSError):
                raise answer
            return str(answer)
        return work

    ours = SimpleNamespace(
        items=[], soften=lambda on, by: did.append("softer" if on else "as before"),
        plainly=str, wish=lambda said, who: does(said) if said in wishes else None,
        bare=lambda said: does(said) if said == "включи кино" else None,
        means=lambda order: bool(ours.items) and order in {"pause", "next"},
        obey=lambda order: does(order)(), sleeps=lambda said, now: does(said)(),
        forget=lambda: did.append("forgotten"))
    listening(room, hub)
    room.lasts = 0.3  # A sound without a length is not always noticed on a busy machine.
    device.music, device.refers = ours, True  # type: ignore[assignment]
    room.answers = {words: "Включаю" for words in ("включи джаз", "включи радио через час")}

    def says(words: str, *then: str) -> None:
        hub.send("transcript", {"text": words})
        while hub.read()[1] != sat.NOTHING:
            pass
        hub.send("error", {"code": "validation-error", "text": "synthetic"})
        deadline = time.monotonic() + 5
        while (len(did) < len(then) or device.unlit() < sat.CALM_S + 0.2) and (
                time.monotonic() < deadline):
            time.sleep(0.01)
        assert did == list(then)
        did.clear()

    ours.items = ["Маяк"]
    says("включи радио маяк", "включи радио маяк", "softer", "as before")
    assert room.music == ["alice falls silent"]  # What she plays has not gone on.
    assert len(room.played.pop()[1]) == len("Включаю Радио Маяк.") * 320
    room.music.clear()
    says("включи джаз на полчаса", "включи джаз на полчаса", "softer", "as before")  # One wish.
    room.played.clear(), room.music.clear()
    says("пауза", "pause")
    says("выключи радио через час", "выключи радио через час")
    says("что играет", "что играет", "softer", "as before")
    assert len(room.played.pop()[1]) == len("Не получилось.") * 320
    assert room.orders == [] and set(room.music) == {"alice falls silent"}
    device.refer("включи кино", "Нет.", device.hush)  # The hub knows no such thing.
    assert did.pop(0) == "включи кино" and room.orders == []
    device.refer("включи джаз", "Нет.", device.hush)  # And nothing here has that name.
    assert "forgotten" in did and room.orders.pop()[1] == "включи джаз"
    did.clear()
    ours.items = []
    says("включи радио через час", "softer", "forgotten", "as before")
    assert room.orders.pop()[1] == "включи радио через час"
    says("пауза")  # Hers.
    while not room.orders:
        time.sleep(0.01)
    assert room.orders.pop()[1] == "пауза"
    device.end_hers(False)
    assert room.orders == []  # It paused when «Вега» was called.
    device.end_hers(True)
    device.model = "station-mini"
    device.end_hers(False)
    assert room.orders == [("kitchen", "stop", "http://hub/webhook")] * 2
    room.played.clear()
    device.known = True  # Somebody talks to her.
    device.unplayed(sat.music.Item("Радио Маяк", ()))
    device.known = False
    device.unplayed(sat.music.Item("Радио Маяк", ()))
    room.speaks(1)
    assert "Маяк" not in capfd.readouterr().err
    monkeypatch.setattr(sat.internet, "there", lambda: False)
    assert soon(lambda: not device.talking.is_set())
    device.unplayed(sat.music.Item("Радио Маяк", ()))
    room.speaks(2)
    assert [len(pcm) // 320 for _, pcm in room.played] == [
        len("Не получилось включить Радио Маяк."), len(sat.internet.LOST)]


def test_sound_comes_back_after_a_mute_that_this_program_does_not_remember(
    room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    room.level = 0
    hub.send("transcript", {"text": "включи звук"})
    room.obeys(("kitchen", 3, "unmute"))
    assert room.level == 3


def test_a_log_that_cannot_be_written_ends_nothing(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    class Gone(io.StringIO):
        def write(self, text: str) -> int:
            raise BrokenPipeError

    listening(room, hub)
    monkeypatch.setattr(sys, "stderr", Gone())
    for rung in (1, 2):
        device.alarms.change(set(), {"alarm x": time.time()})
        room.speaks(rung)
        device.alarms.hush("over")
        ended(device, room)


@pytest.mark.parametrize("words", ["топ", "остановить", "без звука"])
def test_whatever_means_stop_ends_a_ring_with_her_name_or_without_it(
    device: sat.Satellite, room: Room, hub: Hub, words: str,
) -> None:
    heard, _ = listening(room, hub)
    due(device)
    room.speaks(1)
    hub.send("transcript", {"text": words})
    ended(device, room)
    due(device)
    room.speaks(2)
    room.words = words
    heard(tone(100, 100))
    ended(device, room)
    assert room.orders == []  # Only the ring was meant.


@pytest.mark.parametrize("leaves", ["before the ring", "during it"])
def test_a_ring_can_be_stopped_by_voice_while_the_hub_is_away(
    device: sat.Satellite, room: Room, hub: Hub, leaves: str,
) -> None:
    heard, stop = listening(room, hub)
    if leaves == "before the ring":
        hub.close()
        assert stop.wait(5)
        device.alarms.change(set(), {"alarm x": time.time()})
        assert room.opened.acquire(timeout=5), "nobody listens"
        heard, stop = room.sessions[-1]
    else:
        device.alarms.change(set(), {"alarm x": time.time()})
        room.speaks(1)
        hub.close()
        while device.hub is not None:
            time.sleep(0.01)
    room.words = "хватит"
    heard(tone(1500, 500))  # Even her name wakes nothing now.
    assert not stop.is_set() and not device.asking
    ended(device, room)
    assert stop.wait(5) and len(room.sessions) == (2 if leaves == "before the ring" else 1)


def test_an_alarm_rises_a_timer_is_loud_and_both_have_a_light_of_their_own(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    listening(room, hub)
    scale = loudness.SCALE["station-mini3"]
    room.shows(bell=True)
    device.alarms.change(set(), {"alarm x": time.time() + 1})
    room.shows("ready", bell=True)
    room.speaks(1)
    room.shows("on", bell=True)
    assert room.played == [CHIME] and room.loud == [(scale[2], True)]
    device.alarms.hush("over")
    room.shows("dark", bell=True)
    ended(device, room)
    due(device)
    room.speaks(2)
    assert room.loud[1] == (scale[14], True)
    device.alarms.hush("over")
    ended(device, room)
    assert room.orders == []  # No click, no number.


def test_an_answer_fits_the_room_unless_somebody_has_just_set_the_volume(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    room.fires = [None]
    heard, _ = listening(room, hub)
    scale = loudness.SCALE["station-mini3"]
    spoken(heard, (3000, 1))
    reply(hub, tone(300, 5000, 22050))
    room.speaks(1)
    spoken(heard, (6000, 100))
    reply(hub, tone(300, 5000, 22050))
    room.speaks(2)
    device.turn("louder")
    assert room.by_hand()
    reply(hub, tone(300, 5000, 22050))
    room.speaks(3)
    assert device.tell("семь утра", loud=loudness.least)
    assert room.loud == [(scale[half], False) for half in (6, 10, 6, 14)]


def test_a_step_that_the_station_takes_is_from_what_is_heard(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    room.lasts, room.mine, room.notes = 1, 5, ["quieter"]
    listening(room, hub)
    reply(hub, tone(300, 5000, 22050))
    room.speaks(1)
    time.sleep(0.3)
    assert room.orders == []  # Its own step comes 0.2 s after the word; this one must be last.
    room.obeys(("kitchen", 4))


def test_an_alarm_is_set_answered_here_and_rings_without_the_hub(
    device: sat.Satellite, room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    listening(room, hub)
    hub.send("transcript", {"text": "поставь будильник на семь утра"})
    assert hub.read()[0] == "run-pipeline"
    assert hub.quiet() and room.played == []  # The voice holds nothing up.
    while not room.played:
        time.sleep(0.01)
    assert hub.quiet() and len(room.played) == 1  # The answer; the hub expects no `played`.
    (due,) = device.alarms.due.values()
    hub.close()
    monkeypatch.setattr(device.alarms, "now", lambda: due)
    while len(room.played) < 2:
        time.sleep(0.01)
    device.alarms.hush("test is over")
    ended(device, room)


@pytest.mark.parametrize("said, told", [
    ("Сколько будет семью восемь?", "56"), ("сложи пять и семь", "12"),
    ("Сколько сантиметров в дюйме?", "В дюйме 2,54 сантиметра"), ("А ты Яндекс?", "Я Вега.")])
def test_a_sum_and_what_she_is_are_told_here(
    room: Room, device: sat.Satellite, hub: Hub, said: str, told: str,
) -> None:
    device.about = {"yandex": "Я Вега."}
    listening(room, hub)
    hub.send("transcript", {"text": said})
    assert hub.read()[:2] == ("run-pipeline", sat.NOTHING)
    room.speaks(1)
    assert hub.quiet() and len(room.played[0][1]) == len(told) * 320


def test_the_voice_of_the_home_is_asked_as_the_hub_asks_it() -> None:
    asked: list[bytes] = []
    replies = [(24000, "audio-stop"), (22050, "audio-stop"), (24000, "error")]
    server = socket.create_server(("localhost", 0))

    def serve() -> None:
        for rate, last in replies:
            peer = server.accept()[0]
            with peer, peer.makefile("rwb") as stream:
                asked.append(stream.readline())
                for kind, data, pcm in (("audio-start", {"rate": rate}, b""),
                                        ("audio-chunk", {"rate": rate}, tone(100, 20000, rate)),
                                        (last, {}, b"")):
                    body = json.dumps(data).encode()
                    stream.write(json.dumps({"type": kind, "data_length": len(body),
                                             "payload_length": len(pcm)}).encode()
                                 + b"\n" + body + pcm)

    threading.Thread(target=serve, daemon=True).start()
    address = server.getsockname()[:2]
    for text, rate in (("с 1995 по 2000 год", 24000), ("семь", 22050)):
        assert list(sat.synthesized(address, text)) == [(rate, tone(100, 20000, rate))]
    with pytest.raises(OSError):
        list(sat.synthesized(address, "семь"))
    server.close()
    assert json.loads(asked[0]) == {"type": "synthesize", "data": {
        "text": "с тысяча девятьсот девяносто пятого по 2000 год"}}


def test_a_station_without_a_proven_microphone_is_still_a_speaker(
    room: Room, monkeypatch: Any, tmp_path: Path,
) -> None:
    def refused(controller: Any, station: Any, models: Any) -> None:
        raise SafetyError("not authorized")

    monkeypatch.setattr(sat.iop, "_permitted", refused)
    station = SimpleNamespace(id="hall", model="station-mini3-pro")
    controller = SimpleNamespace(station=lambda station_id: station)
    device = sat.Satellite(("localhost", 0), controller,  # type: ignore[arg-type]
                           "hall", b"client", room, room.detector, room.named,
                           lambda pcm: "", lambda pcm: "", voice, (16000, b""), tmp_path, "")
    device.start()
    hub = Hub(device.server_address[1])
    hub.send("run-satellite")
    reply(hub, tone(100, 100, 22050))
    assert hub.read()[0] == "played" and len(room.played) == 1
    assert room.sessions == []
    hub.close()
    device.stop()
    device.join()


@pytest.mark.parametrize("junk", [
    b"GET / HTTP/1.1\r\n", b"[]\n", b'{"type": 1}\n', b'{"type":"ping","data_length":-1}\n',
    b'{"type":"audio-chunk","payload_length":99999999}\n', b'{"type":"ping","data":7}\n',
    b"x" * 70000])
def test_garbage_closes_only_its_own_connection(
    device: sat.Satellite, hub: Hub, junk: bytes, capfd: Any,
) -> None:
    stranger = Hub(device.server_address[1])
    stranger.socket.sendall(junk)
    try:
        assert stranger.socket.recv(1) == b""
    except ConnectionResetError:
        pass  # Closed with our bytes still unread: the same refusal.
    stranger.close()
    assert hub.quiet()
    assert "Traceback" not in capfd.readouterr().err


def test_a_stranger_cannot_steer_the_satellite_home_assistant_runs(
    device: sat.Satellite, room: Room, hub: Hub,
) -> None:
    _, stop = listening(room, hub)
    stranger = Hub(device.server_address[1])
    stranger.send("pause-satellite")
    reply(stranger, tone(100, 100, 22050))
    assert stranger.quiet() and not stop.is_set() and room.played == []
    stranger.close()
    time.sleep(0.2)
    assert not stop.is_set() and hub.quiet()


def test_microphone_failures_are_waited_out_and_logged_without_repeats(
    room: Room, hub: Hub, monkeypatch: Any, capfd: Any,
) -> None:
    calls: list[float] = []

    def preview(controller: Any, station_id: str, item: Any) -> dict[str, Any]:
        calls.append(time.monotonic())
        raise SafetyError("SSH unavailable or failed; inspect locally")

    monkeypatch.setattr(voice_player, "RETRY_S", 0.2)
    monkeypatch.setattr(sat.ws, "preview", preview)
    hub.send("run-satellite")
    while len(calls) < 4:
        time.sleep(0.05)
    assert all(b - a >= 0.19 for a, b in zip(calls, calls[1:], strict=False))
    assert capfd.readouterr().err.count("SSH unavailable") == 1


def test_a_station_that_was_away_for_a_moment_is_tried_again_soon_and_then_ever_later(
    room: Room, hub: Hub, monkeypatch: Any,
) -> None:
    calls: list[float] = []

    def preview(controller: Any, station_id: str, item: Any) -> dict[str, Any]:
        calls.append(time.monotonic())
        raise SafetyError("synthetic")

    monkeypatch.setattr(voice_player, "SOON_S", 0.1)  # Of the 30 s that it is left alone at last.
    monkeypatch.setattr(sat.ws, "preview", preview)
    hub.send("run-satellite")
    deadline = time.monotonic() + 5
    while len(calls) < 5 and time.monotonic() < deadline:
        time.sleep(0.01)
    waits = [b - a for a, b in zip(calls, calls[1:], strict=False)]
    assert [round(math.log2(wait / 0.1)) for wait in waits] == [0, 1, 2, 3]


def test_the_command_line_names_stations_and_ports(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setenv("ALICE_MCP_INVENTORY", "/PRIVATE/inventory.json")
    for bad in ("kitchen", "kitchen=80", "kitchen=x", "=10701"):
        with pytest.raises(SystemExit):
            sat.main(["--client", "/x", "--player", "/x", "--mww", "/x", "--recognizer",
                      "http://x/", "--ear", "/x", "--voice", "localhost=10201", "--state", "/x",
                      "--ring", "/x", "--scribe", "10710", bad])
    monkeypatch.delenv("ALICE_MCP_INVENTORY")
    with pytest.raises(SystemExit):
        sat.main(["--client", "/x", "--player", "/x", "--mww", "/x", "--recognizer", "http://x/",
                  "--ear", "/x", "--voice", "localhost=10201", "--state", "/x", "--scribe",
                  "10710", "--ring", "/x", "kitchen=10701"])


def test_a_ring_takes_only_a_sound_that_a_station_can_play(tmp_path: Path) -> None:
    path = tmp_path / "timer.wav"
    for channels, rate, good in ((1, 44100, True), (2, 44100, False), (1, 11025, False)):
        with wave.open(str(path), "wb") as file:
            file.setnchannels(channels)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(bytes(400))
        if good:
            assert sat._chime(path) == (rate, bytes(400))
        else:
            with pytest.raises(SafetyError):
                sat._chime(path)
    path.write_bytes(b"ID3 what the station has is an MP3")
    with pytest.raises(SafetyError):
        sat._chime(path)


def test_the_small_recognizer_hears_quiet_speech_as_loud(monkeypatch: Any) -> None:
    made: list[dict[str, Any]] = []
    hints: list[str | None] = []

    class Stream:
        def __init__(self, hotwords: str | None) -> None:
            hints.append(hotwords)

        def accept_waveform(self, rate: int, samples: list[float]) -> None:
            self.result = SimpleNamespace(text=f"{rate} {len(samples)} {max(samples)}",
                                          timestamps=[0.04, 0.12] if any(samples) else [])

    class Library:
        create_stream = Stream
        decode_stream: Callable[..., None] = staticmethod(lambda stream: None)

        @classmethod
        def from_transducer(cls, **options: Any) -> Any:
            made.append(options)
            return cls

    monkeypatch.setattr(sat.importlib, "import_module",
                        lambda name: SimpleNamespace(OfflineRecognizer=Library))
    hears = sat.small_recognizer(Path("model"))
    assert hears(tone(100, 50)) == hears(tone(100, 20000)) == ("16000 1600 0.5", 0.12)
    assert hears(bytes(3200)) == ("16000 1600 0.0", 0.0)
    assert made == [{"encoder": "model/am/encoder.int8.onnx", "decoder": "model/am/decoder.onnx",
                     "joiner": "model/am/joiner.int8.onnx", "tokens": "model/lang/tokens.txt",
                     "num_threads": 1, "sample_rate": 16000, "modeling_unit": "bpe",
                     "decoding_method": "modified_beam_search",
                     "bpe_vocab": "model/lang/unigram_500.vocab"}]
    hears(tone(100, 50), "вега :4")
    assert hints == [None, None, None, "вега :4"]


def test_a_fault_in_what_she_does_herself_leaves_the_phrase_to_the_hub(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    listening(room, hub)
    monkeypatch.setattr(device.alarms, "said", lambda said: {}[said])
    device.taken = False
    device.free.clear()
    hub.send("transcript", {"text": "сколько осталось до будильника"})
    hub.send("synthesize", {"text": "Не знаю."})
    reply(hub, tone(300, 8000, 22050))
    room.speaks(1)


def soon(done: Any, seconds: float = 5) -> bool:
    late = time.monotonic() + seconds
    while not done() and time.monotonic() < late:
        time.sleep(0.01)
    return bool(done())


class Playing:
    """Radio of our own that is on."""

    playing, items = True, [1]

    def __init__(self) -> None:
        self.orders: list[str] = []

    def means(self, order: str) -> bool:
        return order in {"stop", "pause", "next", "previous", "resume"}

    def obey(self, order: str) -> str:
        self.orders.append(order)
        return ""


@pytest.mark.parametrize("words, sounds, orders", [
    ("Дальше.", ((400, 800), (600, 100)), ["next"]),
    ("стоп", ((400, 800), (600, 100)), ["stop"]),
    ("Сделай погромче", ((900, 800), (600, 100)), [("kitchen", "louder")]),
    ("дальше по улице", ((900, 800), (600, 100)), []),
    ("громкость десять", ((900, 800), (600, 100)), []),  # Only what is quickly put right again.
    ("Дальше.", ((2500, 800), (600, 100)), None),  # Somebody talks: that is not even asked about.
    ("Дальше.", ((400, 800), (200, 100)), None)])
def test_a_word_that_stands_alone_needs_no_name_while_her_music_plays(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, words: str,
    sounds: tuple[tuple[int, int], ...], orders: list[Any] | None,
) -> None:
    monkeypatch.setattr(sat, "FIRST_S", 0)
    turned: list[Any] = []
    monkeypatch.setattr(device, "turn", lambda way: turned.append(("kitchen", way)))
    device.music = playing = Playing()  # type: ignore[assignment]
    room.words = words
    heard, _ = listening(room, hub)
    spoken(heard, (1500, 100), *sounds)
    assert soon(lambda: playing.orders + turned, 0.3) is bool(orders)
    assert playing.orders + turned == (orders or []) and room.commands == (orders is not None)


def test_a_word_without_a_name_counts_once(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "FIRST_S", 0)
    device.music = playing = Playing()  # type: ignore[assignment]
    room.fires, room.sounds, room.words = [], {}, "дальше"
    heard, _ = listening(room, hub)
    device.heeds("дальше", "station")  # Quasar has heard it, too, and was faster.
    spoken(heard, (1500, 100), (400, 800), (600, 100))
    time.sleep(0.2)
    assert playing.orders == ["next"]
    device.heeded = -math.inf
    turned: list[str] = []
    monkeypatch.setattr(device, "turn", turned.append)
    device.heeds("громче", "station")  # And has done that already.
    device.heeded = -math.inf
    device.heeds("громче")
    time.sleep(0.2)
    assert not turned
    device.heeded = -math.inf
    device.over = device.fed  # She was called, and that was the order.
    spoken(heard, (1500, 100), (400, 800), (100, 100))
    device.over = device.fed
    spoken(heard, (500, 100))
    device.known = True
    device.heeds("следующая", "station")  # All that is said behind her name tells what is wanted.
    device.known = False
    time.sleep(0.2)
    assert playing.orders == ["next"]
    playing.playing = False
    commands = room.commands
    spoken(heard, (1500, 100), (400, 800), (600, 100))
    assert room.commands == commands


@pytest.fixture
def cookbook(device: sat.Satellite, tmp_path: Path) -> recipes.Recipes:
    """With one recipe that was written before."""
    device.recipes = book = recipes.Recipes(tmp_path / "recipes.json", None, device.log)
    book.kept = [recipes.Recipe("борщ", "Борщ", "", 6, 120, [["соль", "по вкусу"]], [
        ("Налейте воду.", 0, ""), ("Варите.", 2400, "бульон"), ("Посолите.", 0, "")])]
    return book


@pytest.mark.parametrize("said, unknown", [
    ("Чем заменить соль?", True), ("Когда умер Гагарин?", False)])
def test_a_question_in_place_of_an_answer_is_one_of_whoever_cooks(
    device: sat.Satellite, cookbook: recipes.Recipes, monkeypatch: Any, said: str, unknown: bool,
) -> None:
    done = list[tuple[Any, ...]]()
    device.claude = Claude({})  # type: ignore[assignment]
    monkeypatch.setattr(device, "ask", lambda *_, **__: (said, b""))
    monkeypatch.setattr(device, "both", lambda *what: done.append(what))
    game = cookbook.wish("рецепт борща", device)
    assert game is not None
    device.play(game, device.hush)  # Claude is to hear that with the dish, and nothing else.
    assert done == [(said, [said], device.hush, unknown)]


def test_a_recipe_is_read_step_by_step_and_waits_for_other_requests(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes, capfd: Any,
) -> None:
    said, synthesized = list[str](), device.synthesized
    device.synthesized = lambda text: (said.append(text), synthesized(text))[1]
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Рецепт борща."})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, "Начинаем!")
        room.speaks(2)
    while not device.onward:
        spoken(heard, (100, 100))
    room.words = "Готово."  # Without her name.
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    with sounding(heard):
        replies(hub, "Да.")
        room.speaks(4)
        assert [key.split()[-1] for key in device.alarms.due] == ["бульон"]
        device.replying = False  # The next ones are said behind her name.
        hub.send("transcript", {"text": "Какая погода?"})
        reply(hub, tone(300, 8000, 22050))
        room.speaks(5)
        hub.send("transcript", {"text": "Дальше."})
        room.speaks(6)
    assert said[:3] == ["Борщ, на шесть порций. Займёт два часа, понадобится один продукт. "
                        "Назвать или начинаем?", "Налейте воду.", "Варите. Поставить таймер?"]
    assert said[3:] == ["Поставила таймер на бульон на сорок минут.", "Последний шаг. Посолите."]
    assert device.goes_on("Ещё раз.") == ""
    log = capfd.readouterr().err
    assert "Traceback" not in log and not any(
        word in log for word in ("орщ", "рецепт", "Варите", "бульон"))


def test_a_recipe_is_told_however_long_it_takes_to_be_written(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An answer whose rest does not come ends by itself after some seconds."""
    def slow() -> Iterator[str]:
        yield "Сейчас запишу рецепт."
        time.sleep(1.2)
        yield "Борщ. Назвать или начинаем?"

    heard, _ = listening(room, hub)
    monkeypatch.setattr(sat, "LOST_S", 0.3)
    cooking = recipes.Cooking(cookbook, device, lambda _: (slow(), "names"))
    with sounding(heard):
        threading.Thread(target=device.play, args=(cooking, device.hush), daemon=True).start()
        room.speaks(2)
        replies(hub, "Потом.")
        room.speaks(3)


def test_an_order_for_the_home_is_carried_out_and_the_recipe_waits(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes,
) -> None:
    heard, _ = listening(room, hub)
    with sounding(heard):
        hub.send("transcript", {"text": "Как приготовить борщ?"})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, "Включи свет")
        passed_on(device, hub, "Включи свет", "Включила")
        room.speaks(2)
    assert cookbook.place(device).step == -1


def test_whoever_cooks_goes_on_though_a_message_was_told_in_every_room(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes,
) -> None:
    device.home["спальня"] = SimpleNamespace(  # type: ignore[assignment]
        known=False, asking=False, onward=True, says_it=False, past=device.past)
    heard, _ = listening(room, hub)
    cookbook.goes(None, recipes.Place("борщ", 6, 0, time.time() - 30.5, "kitchen", False))
    just_answered(device, "ответь что ужин в восемь")
    room.words = "Дальше."
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    room.speaks(1)
    assert cookbook.place(device).step == 1


def test_the_next_word_while_music_plays_is_the_recipes_only_soon_after_a_step(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes,
) -> None:
    device.music = playing = Playing()  # type: ignore[assignment]
    listening(room, hub)
    cookbook.goes(None, recipes.Place("борщ", 6, 1, time.time() - 20.5, "kitchen", True))
    device.heeds("Дальше.")
    room.speaks(1)
    assert cookbook.place(device).step == 2 and playing.orders == []
    cookbook.goes(None, recipes.Place("борщ", 6, 1, time.time() - 400.5, "kitchen", True))
    device.heeded = -math.inf
    device.heeds("Дальше.")
    assert soon(lambda: playing.orders) and cookbook.place(device).step == 1


def test_who_answers_a_cook_hears_what_is_being_cooked(
    room: Room, device: sat.Satellite, hub: Hub, cookbook: recipes.Recipes,
) -> None:
    asks = "Готовлю борщ: чем заменить соль"
    device.claude = claude = Claude(  # type: ignore[assignment]
        {asks: ["Соевым соусом."], "чем заменить соль": ["Зачем?"]})
    device.refers, cookbook.writer = True, claude  # type: ignore[assignment]
    listening(room, hub)
    unknown(hub, "чем заменить соль")
    room.speaks(1)
    cookbook.goes(None, recipes.Place("борщ", 6, 1, time.time() - 90.5, "kitchen", False))
    unknown(hub, "чем заменить соль")
    room.speaks(1)
    assert claude.asked == ["чем заменить соль", asks] and room.orders == []
    heard: Future[str] = Future()
    heard.set_result("Вега, чем заменить соль?")
    device.router, device.called = SimpleNamespace(), True  # type: ignore[assignment]
    device.foresee(heard)  # In the first pause already.
    assert claude.begun == [asks]


def just_answered(device: sat.Satellite, before: str, seconds: float = 1) -> None:
    """So long ago she has fallen silent, and that is what she was asked."""
    now = time.monotonic()
    device.previous, device.uttered = (before, now - seconds - 5), ("Ответ.", now - seconds - 2)
    device.ceased = now - seconds


PAUSE = (700, 100)  # After what was said without her name.


@pytest.mark.parametrize("before, words, passes", [
    ("какая погода", "А завтра?", [("какая погода завтра", "Тепло")]),
    ("включи свет", "А в спальне?", [("включи свет в спальне", "Включила")]),
    ("включи свет", "Нет, в спальне.", [("выключи свет", "Выключила"),
                                        ("включи свет в спальне", "Включила")]),
    ("добавь молоко в список покупок", "И хлеб.", [("добавь хлеб в список покупок", "Есть")]),
    # A request of its own, if people seldom have such for each other.
    ("включи свет", "А какая завтра погода?", [("какая погода завтра", "Тепло")]),
    ("какая погода", "Выключи свет в зале.", [("выключи свет в зале", "Выключила")])])
def test_what_goes_on_soon_after_her_answer_needs_no_name(
    room: Room, device: sat.Satellite, hub: Hub, before: str, words: str,
    passes: list[tuple[str, str]], capfd: Any,
) -> None:
    heard, _ = listening(room, hub)
    just_answered(device, before)
    room.words = words
    spoken(heard, (1500, 100), (1800, 800), PAUSE)
    for request, answer in passes:
        passed_on(device, hub, request, answer)
    room.speaks(len(passes))
    time.sleep(0.2)
    assert device.previous[0] == " и ".join(each for each, _ in passes)  # Now that goes on.
    assert '"no name needed", "by": "last phrase"' in capfd.readouterr().err


def test_only_part_of_a_wider_article_is_left_to_claude_if_it_can_be_asked(
    device: sat.Satellite, tmp_path: Path,
) -> None:
    device.book = tmp_path / "encyclopedia.db"
    article = builder.entry(
        "Тригонометрические функции", ["Синус"], 9,
        '<div id="mw-content-text"><p>Тригонометрические функции — класс функций.</p></div>')
    assert article and builder.write([article], device.book, 202610) == 1
    told, asked = "Тригонометрические функции — класс функций.", "что такое синус"
    assert device.looked_up(asked) == told
    claude: Any = Claude({})
    device.claude = claude
    assert device.looked_up(asked) is None
    claude.lost = True  # No internet.
    assert device.looked_up(asked) == told


def test_what_goes_on_from_the_encyclopedias_answer_is_looked_up_there(
    room: Room, device: sat.Satellite, hub: Hub, tmp_path: Path,
) -> None:
    device.book = tmp_path / "encyclopedia.db"
    article = builder.entry("Байкал", [], 9, f'<div id="mw-content-text"><p>{LONG}</p></div>')
    assert article and builder.write([article], device.book, 202610) == 1
    heard, _ = listening(room, hub)
    just_answered(device, "что такое байкал")
    room.words = "А подробнее?"
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    passed_on(device, hub, "расскажи подробно про байкал", UNKNOWN)
    room.speaks(1)
    assert len(room.played[0][1]) == len(LONG) * 320


def test_what_goes_on_is_done_here_if_the_hub_need_not_know_it(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    assert device.alarms.said("поставь таймер на пять минут")
    just_answered(device, "поставь таймер на пять минут")
    room.words = "Нет, на десять."
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    room.speaks(1)
    (left,) = device.alarms.due.values()
    assert 590 < left - time.time() < 601 and hub.quiet()


@pytest.mark.parametrize("words, rings", [
    ("Нет, на восемь.", "08:00"), ("Перенеси на полчаса.", "07:30")])
def test_an_alarm_that_was_just_set_is_moved_without_her_name(
    room: Room, device: sat.Satellite, hub: Hub, words: str, rings: str,
) -> None:
    heard, _ = listening(room, hub)
    assert device.alarms.said("разбуди меня в семь утра")
    just_answered(device, "разбуди меня в семь утра")
    room.words = words
    spoken(heard, (1500, 100), (1200, 800), PAUSE)
    room.speaks(1)
    (due,) = device.alarms.due.values()
    assert time.strftime("%H:%M", time.localtime(due)) == rings and hub.quiet()


def test_a_question_about_a_word_or_a_thing_is_no_order(device: sat.Satellite) -> None:
    for said in ("как по-английски будильник", "что такое таймер", "кто придумал будильник",
                 "сколько стоит хороший будильник", "как пишется слово напоминание"):
        assert device.kept(said) is None, said
    for said in "какие у меня будильники", "сколько стоит будильников":
        assert device.kept(said) == alarms.NONE, said


@pytest.mark.parametrize("sounds, ago, passes", [
    ((), 12, True), (((90, 800), (1900, 100)), 12, True),  # Steps are no talk.
    (((900, 800), (1100, 100)), 12, False), (((900, 800), (1100, 100)), 8, True),
    (((6000, 800), (700, 100)), 12, False)])  # A television is.
def test_late_it_needs_no_name_only_as_the_first_that_is_said(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
    sounds: tuple[tuple[int, int], ...], ago: int, passes: bool,
) -> None:
    said: list[str] = []
    monkeypatch.setattr(device, "proceed", lambda means, hush: said.append(means))
    heard, _ = listening(room, hub)
    just_answered(device, "какая погода", 2)
    room.words = "Ну да"
    spoken(heard, (1500, 100), *sounds)
    time.sleep(0.2)
    now = time.monotonic()
    device.previous, device.ceased = ("какая погода", now - ago - 3), now - ago
    room.words = "А завтра?"
    spoken(heard, (900, 700), PAUSE)
    time.sleep(0.3)
    assert said == ["какая погода завтра"] * passes


@pytest.mark.parametrize("before, words, seconds", [
    ("какая погода", "А завтра?", 20),  # That is long ago.
    ("какая погода", "завтра", 1), ("включи свет", "не надо", 1), ("включи свет", "и пошли", 1),
    ("кто такой пушкин", "а мама", 1), ("", "А завтра?", 1),
    ("включи свет", "Что такое счастье?", 1), ("включи свет", "Спасибо!", 1)])
def test_what_may_be_meant_for_somebody_else_needs_her_name(
    room: Room, device: sat.Satellite, hub: Hub, before: str, words: str, seconds: float,
) -> None:
    device.refers = True
    heard, _ = listening(room, hub)
    just_answered(device, before, seconds)
    room.words = words
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    time.sleep(0.2)
    assert hub.quiet() and not room.played and not room.orders
    assert room.commands == (seconds < 20)  # Later nobody even listens.


def test_who_has_more_to_say_is_heard_to_the_end(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    said: list[str] = []
    monkeypatch.setattr(device, "proceed", lambda means, hush: said.append(means))
    heard, _ = listening(room, hub)
    just_answered(device, "какая погода")
    room.words = "А завтра"
    spoken(heard, (1500, 100), (600, 800), (400, 100), (100, 800))  # Somebody goes on.
    time.sleep(0.2)
    assert room.commands == 1 and not said
    room.words = "А завтра мы едем к маме"
    spoken(heard, (700, 800), PAUSE)
    assert soon(lambda: room.commands == 2)
    time.sleep(0.2)
    assert not said
    just_answered(device, "какая погода")
    room.words = "А завтра"
    spoken(heard, (1500, 100), (600, 800), (400, 100), (60, 800))
    time.sleep(0.1)
    spoken(heard, PAUSE)  # That was only a click.
    assert soon(lambda: said == ["какая погода завтра"])


@pytest.mark.parametrize("state", ["known", "asking", "onward", ""])
def test_what_may_be_meant_for_her_in_another_room_is_not_for_this_one(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, state: str,
) -> None:
    said: list[str] = []
    monkeypatch.setattr(device, "proceed", lambda means, hush: said.append(means))
    heard, _ = listening(room, hub)
    other = SimpleNamespace(**dict.fromkeys(("known", "asking", "onward", "says_it"), False))
    if state:
        setattr(other, state, True)
    device.home = {"кухня": device, "спальня": other}  # type: ignore[dict-item]
    just_answered(device, "какая погода")
    room.words = "А завтра"
    spoken(heard, (1500, 100), (600, 800), PAUSE)
    time.sleep(0.2)
    assert said == ["какая погода завтра"] * (not state)


def test_she_does_not_answer_herself(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    said: list[str] = []
    monkeypatch.setattr(device, "proceed", lambda means, hush: said.append(means))
    heard, _ = listening(room, hub)
    just_answered(device, "какая погода")
    room.words = "А завтра"
    device.talking.set()
    spoken(heard, (1500, 100), (600, 800))
    device.fall_silent()  # The microphone has heard her last words, too.
    spoken(heard, (50, 800), PAUSE)
    time.sleep(0.2)
    assert not said and not room.commands
    spoken(heard, (600, 800), PAUSE)
    assert soon(lambda: said == ["какая погода завтра"])


def test_what_goes_on_without_her_name_is_told_nobody_else_and_not_at_night(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    device.refers = True
    heard, _ = listening(room, hub)
    just_answered(device, "курс евро")
    room.words = "А рупии?"
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    passed_on(device, hub, "курс рупии", UNKNOWN)
    assert hub.read()[0] == "played"  # Nobody has heard it.
    time.sleep(0.3)
    assert not room.played and not room.orders and device.unlit() > 0
    just_answered(device, "курс евро")
    room.words = "Включи чайник через час."  # What the hub cannot switch is Alice's, if called.
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    passed_on(device, hub, "знаком ли тебе чайник", UNKNOWN)
    assert hub.read()[0] == "played"
    time.sleep(0.3)
    assert not room.played and not room.orders and device.unlit() > 0
    monkeypatch.setattr(sat.Satellite, "asleep", True)
    just_answered(device, "какая погода")
    room.words = "А завтра?"
    spoken(heard, (1500, 100), (900, 800), PAUSE)
    time.sleep(0.2)
    assert hub.quiet() and not room.played


@pytest.mark.parametrize("words", [
    "выключи музыку в спальне", "выключи радио в комнате", "выключи все в доме",
    "останови музыку в ванной", "выключи звук во время звонка"])
def test_a_place_is_no_time_to_fall_asleep(device: sat.Satellite, words: str) -> None:
    device.music = music.Music(  # type: ignore[assignment]
        SimpleNamespace(), music.Library(None, None), print, print, print, print, device.closing)
    device.music.items = [music.Item("Радио Маяк", ("http://radio.test/",))]
    work = device.sounds(words)
    assert work is None or work() != "Не поняла, когда выключить."


def test_one_hiccup_of_the_recognizer_costs_no_request(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 800: "свет"}
    answers: list[Any] = [OSError("synthetic")]

    def recognized(pcm: bytes) -> str:
        if answers:
            raise answers.pop()
        return "включи свет"

    device.recognized = recognized
    text = device.text
    called(room, hub, (300, 100), (700, 800), (1500, 100))
    assert not device.asking and not answers
    assert device.text.result(3) == "включи свет"
    assert text is not device.text


def test_she_thinks_no_longer_when_the_hub_has_gone(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    hub.send("voice-stopped", {"timestamp": 1})
    assert soon(lambda: "on" in room.mind)
    hub.close()
    assert soon(lambda: device.unlit() >= 0, 5), "the light still thinks"
    assert soon(lambda: "goes on" in room.music), "the music is still paused"


def test_the_music_comes_back_although_the_hub_was_away_for_a_moment(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(sat, "LINK_S", 0.3)
    monkeypatch.setattr(voice_player, "RETRY_S", 1)
    did: list[str] = []

    def order(controller: Any, station_id: str, relay: str, paused: float | None = None) -> None:
        did.append("pauses" if paused is None else "goes on")
        if did.count("goes on") == 1 and paused is not None:
            raise SafetyError("synthetic")

    monkeypatch.setattr(sat.station_commands, "music", order)
    room.lasts = 0.5  # A sound without a length is not always noticed on a busy machine.
    listening(room, hub)
    reply(hub, tone(400, 8000, 22050))
    assert soon(lambda: "goes on" in did)
    assert soon(lambda: did.count("goes on") == 2, 5), did


@pytest.mark.parametrize("lasts, cut", [(4, True), (0.5, False)])
def test_the_doorbell_waits_for_a_few_words_but_not_for_the_end_of_a_tale(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, lasts: float, cut: bool,
) -> None:
    monkeypatch.setattr(sat, "WORDS_S", 1.2)
    device.signs, room.lasts = {"door": CHIME}, lasts
    listening(room, hub)
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    began = time.monotonic()
    hub.send("doorbell", {"level": 5})
    assert soon(lambda: len(room.played) > 1, 10)
    assert time.monotonic() - began < 2.5 and room.silenced[0] is cut


def test_the_doorbell_is_not_lost_when_the_tale_is_stopped(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    device.signs, room.lasts = {"door": CHIME}, 4
    listening(room, hub)
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    bell = Hub(device.server_address[1])
    bell.send("doorbell", {"level": 5})
    time.sleep(0.5)
    device.silence()  # «Стоп».
    assert soon(lambda: any(rate == CHIME[0] for rate, _ in room.played), 6), "nobody rang"
    bell.close()


def test_a_far_alarm_does_not_end_the_connection(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    listening(room, hub)
    at = datetime.now() + timedelta(days=6)
    device.alarms.change(set(), {f"alarm {at.isoformat()} week": at.timestamp()})
    hub.send("transcript", {"text": "сколько осталось до будильника"})
    while hub.read()[1] != sat.NOTHING:
        pass
    room.speaks(1)


def test_an_alarm_rings_when_the_station_is_back(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(alarms, "RING_S", 1.0)
    monkeypatch.setattr(alarms, "PAUSE_S", 0.1)
    room.outcome = "off"
    due(device)
    assert soon(lambda: room.unheard > 3)
    time.sleep(1.5)
    room.outcome = "applied"
    assert soon(lambda: room.played, 3), "it was thrown away unheard"


@pytest.mark.parametrize("ends", ["not a word", "the voice broke"])
def test_a_later_command_does_not_wait_for_the_next_phrase(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any, ends: str,
) -> None:
    monkeypatch.setattr(sat, "THINK_S", 2)
    monkeypatch.setattr(sat, "LOST_S", 0.5)
    device.mind.seconds = 2
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    hub.send("voice-stopped", {"timestamp": 1})
    hub.send("transcript", {"text": "включи свет"})
    if ends != "not a word":
        hub.send("synthesize", {"text": "Свет включен"})
        hub.send("audio-start", {"rate": 22050, "width": 2, "channels": 1, "timestamp": 0})
        hub.send("audio-chunk", {"rate": 22050, "width": 2, "channels": 1}, tone(500, 8000, 22050))
    assert soon(lambda: device.unlit() >= sat.CALM_S, 8)
    asked: list[str] = []
    monkeypatch.setattr(device.later, "tell", lambda words: asked.append(words) or True)
    now = time.time()
    device.later.change(set(), {
        f"{datetime.fromtimestamp(now).isoformat()} once выключи обогреватель": now})
    assert soon(lambda: asked, 3), "the heater stays on"


def test_a_farther_station_leaves_a_quick_word_to_the_nearest(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    room.fires, room.sounds = [1000], {1000: "вега", 800: "громче"}
    room.verdicts = [False] * 9
    heard, _ = listening(room, hub)
    device.judge = lambda pcm: 0.1  # Never sure.
    sat.Satellite.calls["living room"] = time.monotonic() + 0.2, 99.0  # It has heard that better.
    try:
        spoken(heard, (900, 1000))
        aloud(heard, (240, 1000), (600, 800), (800, 100))
        time.sleep(0.5)
        assert room.orders == []
    finally:
        del sat.Satellite.calls["living room"]


def test_after_an_announcement_nobody_is_listened_to(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    heard, _ = listening(room, hub)
    hub.send("synthesize", {"text": "Хорошо, а у вас?"})
    reply(hub, tone(400, 8000, 22050))
    assert soon(lambda: device.prompted == "tts")
    device.prompted = ""  # Somebody has answered, and that was that.
    reply(hub, tone(400, 8000, 22050))  # «Стирка закончилась»: an announcement has no words here.
    room.speaks(2)
    assert not soon(lambda: device.prompted, 2), "the microphone opens by itself"


def test_a_question_without_a_voice_leaves_no_light(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    def away(text: str) -> Iterator[tuple[int, bytes]]:
        seen.append(soon(lambda: "on" in room.mind))
        raise ConnectionRefusedError

    seen: list[bool] = []
    device.synthesized = away
    room.fires, room.sounds = [1000], {1000: "вега"}
    heard, _ = listening(room, hub)
    said(heard, (600, 100))
    hub.send("voice-stopped", {"timestamp": 1})
    hub.send("transcript", {"text": "поставь таймер"})
    assert soon(lambda: seen == [True])
    assert soon(lambda: device.unlit() >= 0, 5), "the light still thinks"


def test_a_timer_does_not_wait_for_the_end_of_a_tale(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    turn, play = threading.Lock(), room.play

    def in_turn(*args: Any, **more: Any) -> Any:  # As voice_player.Voice.play does.
        with turn:
            return play(*args, **more)

    monkeypatch.setattr(room, "play", in_turn)
    monkeypatch.setattr(sat, "WORDS_S", 0.5)
    room.lasts = 8
    listening(room, hub)
    reply(hub, tone(400, 8000, 22050))
    room.speaks(1)
    began = time.monotonic()
    due(device)
    assert soon(lambda: len(room.played) > 1, 10)
    assert time.monotonic() - began < 6


def test_an_answer_during_the_ring_is_heard_to_its_end(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: Any,
) -> None:
    turn, play = threading.Lock(), room.play

    def in_turn(*args: Any, **more: Any) -> Any:
        with turn:
            return play(*args, **more)

    monkeypatch.setattr(room, "play", in_turn)
    monkeypatch.setattr(alarms, "PAUSE_S", 0.2)
    listening(room, hub)
    due(device)
    assert soon(lambda: room.played)
    room.lasts = 2
    reply(hub, tone(400, 8000, 22050))
    while hub.read()[0] != "played":
        pass
    assert soon(lambda: any(rate == 22050 for rate, _ in room.played))
    at = [rate for rate, _ in room.played].index(22050)
    assert soon(lambda: len(room.silenced) > at) and not room.silenced[at]


def test_music_that_was_told_to_end_does_not_come_back_later(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    did: list[str] = []

    def order(controller: Any, alias: str, relay: str, paused: float | None = None) -> None:
        did.append("pauses" if paused is None else "goes on")
        if paused is not None and len(did) < 3:
            raise OSError("synthetic")

    monkeypatch.setattr(voice_player, "RETRY_S", 0.3)
    monkeypatch.setattr(sat, "LINK_S", 60)
    monkeypatch.setattr(sat.station_commands, "music", order)
    here = threading.current_thread()  # Its own thread may still begin: that one is not to hold it.
    monkeypatch.setattr(
        device, "unlit", lambda: -1.0 if threading.current_thread() is here else sat.CALM_S)
    device.hold(True)
    device.hold(False)
    assert did == ["pauses", "goes on"]
    device.hold(True)
    device.hold(False, ends=True)
    time.sleep(0.8)
    assert did == ["pauses", "goes on", "pauses"]


@pytest.mark.parametrize("phrase", [
    "поставь таймер на десять минут выключить суп", "таймер на двадцать минут убрать бельё",
    "заведи таймер на час чтобы выключить духовку",
])
def test_what_a_timer_is_for_cancels_none(device: sat.Satellite, phrase: str) -> None:
    work = device.own(phrase)
    assert work is not None and str(work.args[1]).startswith("Поставила таймер"), work


def test_the_second_of_two_requests_is_asked_of_claude_too(
    room: Room, device: sat.Satellite, hub: Hub,
) -> None:
    why = "расскажи почему небо голубое"
    device.claude = claude = Claude({why: ["Свет."]})  # type: ignore[assignment]
    device.refers, room.answers = True, {why: "Это Алиса."}
    listening(room, hub)
    hub.send("transcript", {"text": f"включи свет и {why}"})
    passed_on(device, hub, "включи свет", "Включён свет")
    passed_on(device, hub, why, UNKNOWN)
    room.speaks(2)
    assert claude.asked == [why] and room.orders == []


@pytest.mark.parametrize("said", [
    "пожалуйста вызови такси", "а позвони маме", "мне плохо позвони маме"])
def test_an_order_for_alice_is_carried_out_at_night_too(
    room: Room, device: sat.Satellite, said: str,
) -> None:
    hour = datetime.now().hour
    room.cyan |= {"#002020"}
    device.night, device.refers = (hour, (hour + 2) % 24), True
    room.answers = {said: "Хорошо."}
    device.claude = Claude({}, {said: [said]})  # type: ignore[assignment]
    device.refer(said, UNKNOWN, device.hush, True)
    assert [each[1] for each in room.orders] == [said]


def test_a_fault_on_the_way_to_an_answer_is_no_silence(
    room: Room, device: sat.Satellite, monkeypatch: Any,
) -> None:
    def broken(*_: Any) -> Any:
        raise KeyError("synthetic")

    device.claude = Claude({})  # type: ignore[assignment]
    monkeypatch.setattr(device.claude, "answer", broken)
    device.refer("кто выиграл гонку", UNKNOWN, device.hush, True)
    room.speaks(1)
    assert device.script == sat._words(sat.SORRY)  # Not «Обращение не распознано».
    device.refer("включи ночник", "Лампа не отвечает", device.hush, True)
    room.speaks(2)
    assert device.script == {"лампа", "не", "отвечает"}  # That says something.


@pytest.mark.parametrize("said, replying, sent", [
    ("почему трава зеленая", False, 1),
    ("почему трава зеленая", True, 0),  # Who answers her may say a name or a reminder.
    ("сколько будет семью восемь", False, 0), ("доброе утро", False, 0),
    ("передай в зал что все готово", False, 0)])
def test_only_what_is_not_known_at_home_is_sent_away_in_advance(
    device: sat.Satellite, said: str, replying: bool, sent: int,
) -> None:
    device.claude = claude = Claude({})  # type: ignore[assignment]
    device.router = SimpleNamespace(meant=lambda _: ("facts", 0.95))  # type: ignore[assignment]
    device.home["зал"] = device
    heard: Future[str] = Future()
    heard.set_result(said)
    device.replying = replying
    device.foresee(heard)
    assert len(claude.begun) == sent


@pytest.fixture
def opened(room: Room, device: sat.Satellite, monkeypatch: Any) -> Iterator[list[Source]]:
    """This station has radio of its own, and what was opened for that."""
    sources = list[Source]()

    def started(*arguments: str) -> Source:
        sources.append(Source(*arguments))
        return sources[-1]

    monkeypatch.setattr(decoder, "started", started)
    monkeypatch.setattr(music, "RESERVE_S", 0.05)
    monkeypatch.setattr(alarms, "PAUSE_S", 0.1)
    tunes(device)
    yield sources
    for each in device, *device.home.values():
        if isinstance(playing := getattr(each, "music", None), music.Music):
            playing.forget()  # Else it opens its next source within a later test.


def tunes(device: sat.Satellite) -> None:
    device.music = music.Music(
        Player(), music.Library(SimpleNamespace(  # type: ignore[arg-type]
            known=KNOWN, last="", chosen=lambda said: None), None), device.end_hers,
        device.unplayed, device.sign, device.log, device.closing)
    device.alarms.finds = device.wakes


def pours(sources: list[Source], times: int, pieces: int = 100, level: int = 9000) -> None:
    """So many sources were opened by now, and the last one gives so much of this sound."""
    piece = tone(100, level, decoder.RATE)
    assert soon(lambda: len(sources) == times), len(sources)
    for _ in range(pieces):
        sources[-1].sound.put(piece)


@contextlib.contextmanager
def broadcast(sources: list[Source]) -> Iterator[None]:
    """The last of them sounds without an end."""
    over, piece = threading.Event(), tone(100, 9000, decoder.RATE)

    def feed() -> None:
        while not over.wait(0.02):
            for source in sources[-1:]:
                source.sound.put(piece)

    thread = threading.Thread(target=feed)
    thread.start()
    try:
        yield
    finally:
        over.set()
        thread.join()


def comes(device: sat.Satellite, plays: str) -> None:
    """An alarm of this station is due, which is to play that."""
    device.alarms.change(set(), {"alarm x": time.time(), f"sound alarm x\t{plays}\t…": math.inf})


def test_an_alarm_with_radio_begins_softly_and_plays_until_somebody_says_stop(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source],
) -> None:
    listening(room, hub)
    room.shows(bell=True)
    device.music.play([music.Item("Радио DFM", ("x",))])  # type: ignore[union-attr]
    pours(opened, 1)
    comes(device, "радио маяк")
    pours(opened, 2)
    assert opened[0].killed and opened[1].arguments[0] == KNOWN[2].sources[0]
    room.speaks(1)
    room.shows("ready", "on", bell=True)
    rate, pcm = room.played[0]
    scale = loudness.SCALE["station-mini3"]
    assert rate == decoder.RATE and room.loud == [(scale[14], True)]
    assert soon(lambda: len(pcm) >= 100 * music.PIECE)
    first, last = (max(array("h", bytes(pcm[at * music.PIECE:][:music.PIECE]))) for at in (0, 99))
    for level, half in ((first, 2), (last, 2.99)):  # Level 1, and ten seconds later nearly 1.5.
        assert 20 * math.log10(9000 / level) == pytest.approx(
            65 - 35.6 - (half - 2) * (41.3 - 35.6) / 2, abs=0.05)
    hub.send("transcript", {"text": "стоп"})
    ended(device, room)
    assert soon(lambda: opened[1].killed) and len(opened) == 2 and len(room.played) == 1
    assert not device.music.items  # type: ignore[union-attr]
    assert not device.rung  # One that comes every day is a new one tomorrow.


@pytest.mark.parametrize("fails", [
    "refused", "hangs", "ends", "stalls", "is silent", "cannot be opened", "is not known"])
def test_an_alarm_whose_radio_fails_rings_at_once(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source], monkeypatch: Any,
    fails: str,
) -> None:
    listening(room, hub)
    if fails == "hangs":
        monkeypatch.setattr(music, "BEGINS_S", 0.4)
    if fails == "cannot be opened":
        monkeypatch.setattr(decoder, "started", lambda *_: (_ for _ in ()).throw(OSError()))
    if fails == "refused":  # At both of its addresses.
        started = decoder.started
        monkeypatch.setattr(decoder, "started", lambda *arguments: started(*arguments).ends())
    comes(device, "радио моцарт" if fails == "is not known" else "радио маяк")
    if fails in {"ends", "stalls"}:
        pours(opened, 1, 12)
    if fails == "ends":
        opened[0].sound.put(b"")
    if fails == "is silent":
        pours(opened, 1, 80, 60)
    assert soon(lambda: CHIME in room.played), room.played
    heard, tried = fails in {"ends", "stalls", "is silent"}, len(opened)
    assert tried == {"refused": 2, "is not known": 0, "cannot be opened": 0}.get(fails, 1), tried
    assert room.played.index(CHIME) == heard
    assert room.loud[heard] == (loudness.SCALE["station-mini3"][2], True)
    assert soon(lambda: room.played.count(CHIME) > 2) and len(opened) == tried  # Not again.
    device.alarms.hush("over")
    ended(device, room)


def test_what_an_alarm_plays_makes_way_for_her_voice_and_goes_on(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source],
) -> None:
    listening(room, hub)
    with broadcast(opened):
        device.known = True  # She is being spoken to: nobody would be understood over music.
        comes(device, "радио маяк")
        room.speaks(1)
        assert room.played[0] == CHIME and not opened
        device.known = False
        room.speaks(2)
        device.silence()  # Somebody has called her.
        room.speaks(3)
        assert device.tell("семь утра")
        room.speaks(5)
        assert [rate for rate, _ in room.played[1:]] == [
            decoder.RATE, decoder.RATE, 16000, decoder.RATE]
        due(device)  # A timer is loud, whatever else sounds.
        room.speaks(6)
        assert room.played[5] == CHIME and len(opened) == 3
        assert room.loud[5] == (loudness.SCALE["station-mini3"][14], True)
        device.alarms.hush("over")
        ended(device, room)


@pytest.mark.parametrize("level, rings", [(3000, True), (6000, False)])
@pytest.mark.parametrize("ear", ["here", "of the station", "of the home"])
def test_a_word_that_the_radio_itself_says_ends_no_alarm(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source], ear: str, level: int,
    rings: bool,
) -> None:
    room.sounds = {1000: "стоп"}  # So a third of the samples sounds to the small recognizer.
    heard, _ = listening(room, hub)
    if ear == "of the station":
        room.notes = ["hushed"]
    comes(device, "радио маяк")
    pours(opened, 1, 25 if ear == "here" else 14, level)
    room.speaks(1)
    if ear == "here":
        time.sleep(1.1)
        aloud(heard, (300, 1000), (300, 1))
    if ear == "of the home":
        spoken(heard, (600, 100))
        time.sleep(0.5)
        room.words = "стоп"
    assert soon(lambda: not device.alarms.ringing, 2) != rings
    device.alarms.hush("over")
    ended(device, room)


def test_after_a_song_the_alarm_plays_the_next_one(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source], monkeypatch: Any,
) -> None:
    songs = [music.Item(name, (f"/m/{name}",), True) for name in ("один", "два")]
    monkeypatch.setattr(device, "chosen", lambda: (songs, 1))
    listening(room, hub)
    comes(device, "музыку")
    for times, name in enumerate(("два", "один", "два"), 1):
        pours(opened, times, 12)
        assert opened[-1].arguments[0] == f"/m/{name}"
        opened[-1].sound.put(b"")
        room.speaks(times)
    assert CHIME not in room.played
    device.alarms.hush("over")
    ended(device, room)


def test_whoever_wants_other_music_while_it_rings_is_awake(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source],
) -> None:
    listening(room, hub)
    comes(device, "радио маяк")
    pours(opened, 1)
    room.speaks(1)
    hub.send("transcript", {"text": "включи радио европа плюс"})
    assert soon(lambda: device.music and device.music.items)
    assert soon(lambda: not device.alarms.ringing)  # Or both would sound.
    device.music.pause()  # type: ignore[union-attr]


@pytest.mark.parametrize("said", [
    "оставь радио", "оставь музыку", "оставь", "пусть играет", "не выключай радио",
    "пусть радио играет дальше", "оставь ее пожалуйста", "поставь радио"])
def test_what_has_woken_somebody_may_go_on_as_loud_as_it_was(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source], said: str,
) -> None:
    listening(room, hub)
    if said != "поставь радио":  # The recognizer writes that, too.
        assert device.known_here(said) is None  # Nothing rings.
    comes(device, "радио маяк")
    pours(opened, 1)
    room.speaks(1)
    for other in ("оставь свет", "не выключай телевизор", "оставь сообщение", "пусть горит свет",
                  "оставь меня в покое", "пусть играет в саду", "оставь на потом"):
        assert device.known_here(other) is None
    hub.send("transcript", {"text": said})
    assert soon(lambda: device.music and device.music.items)
    assert not device.alarms.ringing and room.orders == [("kitchen", 1)]
    pours(opened, 2)
    assert device.music and soon(lambda: device.music and device.music.began is not None)
    assert device.music.item.said == "Радио Маяк" and len(room.played) == 1
    device.music.pause()


def test_what_an_alarm_cannot_play_is_refused_with_what_it_can(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source],
) -> None:
    assert device.wakes("радио маяком", True) == ("радио маяк", "Радио Маяк")
    assert device.wakes("джазом", False) == ("радио jazz", "Радио JAZZ")
    assert device.wakes("моцарта", False) is None
    listening(room, hub)
    hub.send("transcript", {"text": "разбуди меня в семь под Моцарта"})
    room.speaks(1)
    assert device.uttered[0] == "Такого у меня нет. Могу разбудить под радио."
    assert not device.alarms.due and not opened
    hub.send("transcript", {"text": "разбуди меня в семь под радио маяк"})
    room.speaks(2)
    assert device.uttered[0].endswith("в семь утра под Радио Маяк.") and len(device.alarms.due) == 2


def test_all_stations_play_the_same_and_one_answers(
    room: Room, device: sat.Satellite, bedroom: tuple[Any, Room], opened: list[Source],
) -> None:
    def does(said: str) -> None:
        work = device.own(said)
        assert work is not None, said
        work()

    other, there = bedroom
    tunes(other)
    does("включи радио маяк на всех колонках")
    assert device.uttered[0] == "Включаю Радио Маяк везде."
    pours(opened, 1)
    here: Any = device.music
    assert soon(lambda: here.began and other.music.began) and len(opened) == 1
    for times, said, name in ((2, "следующую станцию везде", "DFM"), (3, "назад везде", "Маяк")):
        does(said)
        assert device.uttered[0] == f"Радио {name} везде."
        pours(opened, times)
        assert soon(lambda: here.began and other.music.began)
        assert opened[times - 2].killed and here.item == other.music.item
    # Nobody has called «Вега» in the bedroom: there stock Alice has not paused.
    room.obeys(*[("kitchen", "stop", "http://hub/webhook")] * 3)
    does("сделай потише везде")
    room.obeys(("kitchen", "quieter"), ("kitchen", "quieter"))
    does("выключи радио везде через двадцать минут")
    assert device.uttered[0] == "Хорошо, выключу через двадцать минут."
    assert here.until and other.music.until
    does("выключи музыку везде")
    assert not (here.playing or other.music.playing) and room.orders == []
    assert there.played == [] and other.uttered[0] == ""


@contextlib.contextmanager
def voices(*microphones: Callable[[bytes], None]) -> Iterator[list[deque[int]]]:
    """Rooms that go on sounding, as fast as real ones: each 10 ms as loud as is said there next."""
    says, over = [deque[int]() for _ in microphones], threading.Event()

    def feed() -> None:
        while not over.wait(0.01):
            for heard, levels in zip(microphones, says, strict=True):
                heard(tone(10, levels.popleft() if levels else 100))

    thread = threading.Thread(target=feed)
    thread.start()
    try:
        yield says
    finally:
        over.set()
        thread.join()


@contextlib.contextmanager
def connected(device: sat.Satellite, other: Any, room: Room, hub: Hub,
              ) -> Iterator[tuple[list[deque[int]], Hub, threading.Thread]]:
    """The kitchen has called the bedroom, and somebody has answered there."""
    hub_there = Hub(other.server_address[1])
    with voices(listening(room, hub)[0], listening(room, hub_there)[0]) as says:
        call = threading.Thread(target=device.own("Позвони в спальню"))
        call.start()
        replies(hub_there, "Да, алло!")
        assert soon(lambda: device.linked and other.linked)
        yield says, hub_there, call
        if device.line is not None:
            device.line.over.set()
        call.join(5)
        assert not call.is_alive() and device.line is None and other.line is None
    hub_there.close()


def test_two_rooms_hear_each_other_until_somebody_says_goodbye(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], monkeypatch: Any,
    capfd: Any,
) -> None:
    other, there = bedroom
    monkeypatch.setattr(sat.intercom, "PARTS_S", 0.2)
    with connected(device, other, room, hub) as (says, hub_there, call):
        room.speaks(1)  # «Звоню в спальню.»
        there.speaks(1)  # And the question there.
        assert device.script == {"звоню", "в", "спальню"}
        assert other.script == {"звонок", "с", "кухни", "ответить"}
        assert device.unlit() < 0 and other.unlit() < 0
        time.sleep(0.1)  # Both rooms have the same music here, and it pauses for her voice, too.
        assert room.music.count("pauses") - room.music.count("goes on") >= 2
        room.music.clear()
        says[0].extend([3000] * 80)
        there.speaks(2)
        says[1].extend([3000] * 80)
        room.speaks(2)
        for sound in (there.played[1], room.played[1]):
            assert sound[0] == 16000 and max(array("h", bytes(sound[1]))) > 2.5 * 3000
        assert not (device.known or device.asking or other.known or other.asking)
        room.words = "Ну всё, пока!"
        says[0].extend([100] * 60 + [3000] * 50)
        there.speaks(3)
        call.join(5)
        room.speaks(3)  # It is over: three short tones in both rooms.
        there.speaks(4)
        assert bytes(room.played[2][1]) == bytes(there.played[3][1]) == sat.intercom.OVER
        room.makes_way("goes on", "goes on")
        assert not (device.linked or other.linked)
    heard = capfd.readouterr().err
    assert heard.count('"call"') == 1 and '"bye"' in heard and "спальн" not in heard


def test_how_loud_it_rings_there_is_heard_here(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other, there = bedroom
    other.idle.clear()
    connected = list[float]()
    monkeypatch.setattr(sat.intercom.Line, "connect", lambda line, room, pcm, doors: (
        connected.append(doors)))

    def bring(text: str, asks: bool) -> str:
        room.speaks(1)  # «Звоню в спальню.»
        time.sleep(sat.TAIL_S + 0.3)
        device.recent[:], other.voice.mine = tone(200, 3000), 70
        other.talking.set()
        time.sleep(0.4)
        other.talking.clear()
        device.recent[:] = tone(200, 100)
        time.sleep(0.2)
        return "алло"

    device.recent[:] = tone(200, 100)
    monkeypatch.setattr(other, "bring", bring)
    work = device.own("позвони в спальню")
    assert work is not None
    work()
    loud = sat.loudness.decibels(other.model, 70) - sat.loudness.CALLED[device.model]
    assert 10 * math.log10(connected[0]) == pytest.approx(
        20 * math.log10(3000 / 32768) + 6 + 14.5 - loud, abs=0.5)


def test_a_call_ends_by_her_name_and_not_by_another_one(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room],
) -> None:
    other, _ = bedroom
    with connected(device, other, room, hub) as (_, _, call):
        other.silence()  # As if she had been called there, and told something.
        busy = device.own("Позвони в спальню")
        assert other.linked and busy is not None
        busy()
        assert device.uttered[0] == "Там уже разговаривают." and device.linked
        work = device.known_here("Положи трубку")
        assert work is not None
        work()
        call.join(5)
        assert not call.is_alive()
    work = device.known_here("Положи трубку")
    assert work is not None
    work()
    assert device.script == {"сейчас", "никто", "ни", "с", "кем", "не", "говорит"}


def test_a_stop_in_a_call_ends_what_rings_and_not_the_call(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room],
) -> None:
    with connected(device, bedroom[0], room, hub) as (_, _, call):
        due(device)
        assert soon(lambda: device.alarms.ringing)
        for said in ("Хватит", "Положи трубку"):
            work = device.own(said)
            assert work is not None and device.linked
            work()
            assert soon(lambda: not device.alarms.ringing)
        call.join(5)
        assert not call.is_alive()


def test_while_one_room_rings_the_other_may_give_up(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], capfd: Any,
) -> None:
    other, there = bedroom
    other.idle.clear()
    rings = threading.Event()

    def bring(text: str, asks: bool) -> str:
        hush = other.hush
        rings.set()
        assert hush.wait(5)
        return ""

    other.bring = bring
    call = threading.Thread(target=device.own("позвони в спальню"))
    call.start()
    assert rings.wait(5)
    room.speaks(2)
    assert device.own("позвони в спальню") is not None and other.line is device.line is not None
    assert not device.onward  # What sounds here through the doors is no request.
    device.silence()
    call.join(5)
    assert not call.is_alive() and device.line is None and other.line is None
    room.speaks(2)
    assert '"given up"' in capfd.readouterr().err and there.played == []


@pytest.mark.parametrize(("answers", "says", "how"), [
    (["нет я занята"], "В спальне сейчас не могут говорить.", "refused"),
    ([None], "Не получилось дозвониться в спальню.", "failed"),
    (["", "и тогда он сказал", ""], "Хорошо.", "nobody"),
])
def test_who_calls_hears_why_nobody_answers(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any, capfd: Any,
    answers: list[Any], says: str, how: str,
) -> None:
    other, _ = bedroom
    other.idle.clear()
    asked, rang = list[str](), list[str]()
    monkeypatch.setattr(other, "bring", lambda text, asks: (rang.append(text), answers.pop(0))[1])
    monkeypatch.setattr(device, "ask", lambda text, **_: (
        asked.append(text), ("не надо", b""))[1])
    work = device.own("позвони в спальню")
    assert work is not None
    work()
    assert device.uttered[0] == says and answers == []
    assert set(rang) == {"Звонок с кухни. Ответить?"}
    assert asked == ["В спальне никто не ответил. Передать что-нибудь?"] * (how == "nobody")
    assert f'"{how}"' in capfd.readouterr().err and other.peace.mail == []
    other.idle.set()  # No microphone is open there.
    work = device.own("позвони в спальню")
    assert work is not None
    work()
    assert device.uttered[0] == "Не получилось дозвониться в спальню."


@pytest.mark.parametrize("said, how", [
    ("Ответь", "taken"), ("Нет, потом", "refused"), ("Сколько времени", "refused")])
def test_her_name_over_the_ring_of_a_call_does_not_refuse_it(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any, said: str, how: str,
) -> None:
    other, _ = bedroom
    other.idle.clear()
    line = device.line = other.line = sat.intercom.Line(device, other)
    monkeypatch.setattr(other, "through", lambda *_, **__: "Полдень.")

    def bring(text: str, asks: bool) -> str:
        other.silence()  # «Вега,» as `answered` does it,
        other.known = True

        def then() -> None:
            time.sleep(0.5)
            other.do(SimpleNamespace(send=lambda *_: None), said)
            other.known = False

        threading.Thread(target=then).start()
        return ""

    monkeypatch.setattr(other, "bring", bring)
    assert other.summoned(line, "Звонок с кухни. Ответить?") == how
    device.line = other.line = None


@pytest.mark.parametrize("by_name", [False, True])
def test_who_calls_hears_what_is_answered_but_not_her_name(
    device: sat.Satellite, bedroom: tuple[Any, Room], monkeypatch: Any, by_name: bool,
) -> None:
    """«Вега, возьми трубку»: out of the loudspeaker here it would wake the next room."""
    other, _ = bedroom
    other.idle.clear()
    began = list[int]()

    def summoned(line: sat.intercom.Line, text: str) -> str:
        line.taken = by_name
        return "taken"

    monkeypatch.setattr(other, "summoned", summoned)
    monkeypatch.setattr(other, "memory", lambda start, end: (began.append(start), b"")[1])
    monkeypatch.setattr(sat.intercom.Line, "lasts", lambda self: "bye")
    other.name = sat.SECOND
    work = device.own("позвони в спальню")
    assert work is not None
    work()
    assert began == [sat.SECOND if by_name else sat.SECOND - sat.LEAD]


def test_two_wishes_wait_neither_for_the_end_of_a_call_nor_of_a_ring(
    device: sat.Satellite, room: Room, hub: Hub, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    did = list[str]()

    def through(words: str, **_: Any) -> str:
        did.append(words)
        device.mind.put("off")  # As the hub's answer does it.
        return "Включила"

    monkeypatch.setattr(device, "through", through)
    line: Any = SimpleNamespace(send=lambda *_: None)
    with connected(device, bedroom[0], room, hub):
        assert device.do(line, "Включи свет и закрой шторы")
        assert soon(lambda: len(did) == 2) and device.linked
        device.mind.put("off")
    due(device)
    assert soon(lambda: device.alarms.ringing and room.played.count(CHIME), 8)
    device.both("", ["включи свет", "закрой шторы"], device.hush)
    assert len(did) == 4 and device.alarms.ringing


@pytest.mark.parametrize("replies", [["да передай что ужин готов"], ["да", "ужин готов"]])
def test_what_is_left_for_a_room_waits_for_whoever_speaks_there_first(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
    replies: list[str],
) -> None:
    other, there = bedroom
    other.idle.clear()
    monkeypatch.setattr(other, "bring", lambda text, asks: "")
    monkeypatch.setattr(device, "ask", lambda text, **_: (replies.pop(0), b""))
    work = device.own("позвони в спальню")
    assert work is not None
    work()
    assert device.uttered[0] == "Хорошо, передам, когда там кто-нибудь заговорит."
    time.sleep(1.2)  # The clock does not tell it to an empty room.
    assert other.peace.waits and there.played == [] and replies == []
    monkeypatch.setattr(sat, "HANDS_S", 0.1)
    other.hand_out(other.hush)
    assert other.uttered[0] == "Сообщение с кухни: ужин готов."
    assert soon(lambda: other.peace.mail == [])


@pytest.mark.parametrize("night", [True, False])
def test_who_sleeps_or_wants_peace_is_called_only_if_it_is_sure(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any, night: bool,
) -> None:
    other, _ = bedroom
    other.idle.clear()
    asked, answers, rang = list[str](), [("нет", b""), None, ("да звони", b"")], list[str]()
    monkeypatch.setattr(device, "ask", lambda text, **_: (
        asked.append(text), answers.pop(0))[1])
    monkeypatch.setattr(other, "bring", lambda text, asks: (rang.append(text), None)[1])
    if night:
        monkeypatch.setattr(sat.Satellite, "late", True)
    else:
        other.peace.wish("не беспокоить")()
    for times in range(3):
        work = device.own("позвони в спальню")
        assert work is not None
        work()
        assert len(rang) == (times == 2)
        assert times or device.uttered[0] == "Хорошо, не звоню."
    assert answers == [] and len(set(asked)) == 1 and ("ночь" in asked[0]) is night


def test_of_two_calls_to_one_room_only_the_first_rings_there(
    device: sat.Satellite, room: Room, bedroom: tuple[Any, Room], monkeypatch: Any,
) -> None:
    other = bedroom[0]
    first: Any = object()

    def sure(text: str, **_: Any) -> tuple[str, bytes]:
        other.line = first  # Somebody else calls while she asks here whether that is sure.
        return "Да, позвони.", b""

    monkeypatch.setattr(sat.Satellite, "late", True)
    monkeypatch.setattr(device, "ask", sure)
    device.dial("спальня", "", device.hush)
    room.speaks(1)
    assert device.uttered[0] == "Там уже разговаривают."
    assert device.line is None and other.line is first


def test_her_name_out_of_the_loudspeaker_of_a_call_is_nobody_here(
    device: sat.Satellite, bedroom: tuple[Any, Room],
) -> None:
    other, _ = bedroom
    other.station_id = "bedroom"
    now = time.monotonic()
    device.calls["kitchen"] = now, 0.1
    device.calls["bedroom"] = now + 1.5, 0.9  # The same word, and louder.
    assert not other.farther()  # Somebody else has called there.
    line = sat.intercom.Line(device, other)
    line.connect(other, b"")
    device.line = other.line = line
    assert other.farther() and not device.farther()
    assert other.relayed() is not None
    other.known = True  # She listens there now.
    assert other.relayed() is None
    other.known = False
    device.line = other.line = None


def test_what_plays_goes_with_whoever_goes_to_another_room(
    room: Room, device: sat.Satellite, bedroom: tuple[Any, Room], opened: list[Source],
) -> None:
    def does(said: str, times: int, plays: music.Music | None, silent: music.Music | None) -> None:
        work = device.own(said)
        assert work is not None, said
        work()
        pours(opened, times)
        assert soon(lambda: plays is None or plays.began) and device.uttered[0] == ""
        assert silent is None or not (silent.playing or silent.items)

    other, _ = bedroom
    device.signs = {sat.signs.ON: CHIME}
    tunes(other)
    here: Any = device.music
    for said in ("перенеси музыку в спальню", "продолжи здесь", "включи здесь то же что в спальне",
                 "перенеси музыку сюда", "пусть играет и в спальне"):
        assert device.moves(said) is None  # Nothing of hers plays, so it may be stock Alice's.
    here.play([music.Item("Радио DFM", ("x",))])
    pours(opened, 1)
    does("перенеси музыку в спальню", 2, other.music, here)
    room.obeys(("kitchen", "stop", "http://hub/webhook"))  # Nobody has called there.
    assert other.music.item.said == "Радио DFM"
    does("продолжи здесь", 3, here, other.music)
    here.pause()
    other.music.play([music.Item("Радио Маяк", ("y",))])
    pours(opened, 4)
    assert device.moves("продолжи в спальне") is None  # What was paused there, if anything.
    does("включи здесь то же самое что в спальне", 5, here, None)
    assert here.item == other.music.item and other.music.playing  # In both of them now.
    other.music.forget()
    here.pause()
    does("продолжи здесь", 6, here, other.music)
    room.obeys(("kitchen", "stop", "http://hub/webhook"))  # For what was in both.
    does("включи эту музыку везде", 7, here, None)
    assert soon(lambda: other.music.began) and here.item == other.music.item


def test_stop_everywhere_ends_whatever_sounds(
    room: Room, device: sat.Satellite, bedroom: tuple[Any, Room], opened: list[Source],
) -> None:
    other, there = bedroom
    device.signs = {sat.signs.ON: CHIME}
    comes(other, "")
    there.speaks(1)
    device.music.play([music.Item("Радио DFM", ("x",))])  # type: ignore[union-attr]
    work = device.own("стоп везде")
    assert work is not None
    work()
    assert not other.alarms.ringing and not device.music.playing  # type: ignore[union-attr]
    room.speaks(1)  # That it was done.


@pytest.mark.parametrize("said", [
    "включи свет везде", "выключи все везде", "поставь таймер на пять минут везде", "везде",
    "какая температура во всех комнатах", "закрой шторы во всем доме",
    "включи радио везде через час", "выключи радио", "включи радио на кухне",
    "во всех комнатах чисто", "погаси свет во всей квартире", "включи лампу на всех станциях",
    "пропылесось везде", "включи кондиционер везде", "телевизор везде", "какая погода везде",
    "скажи везде что ужин готов", "я везде искал ключи", "поставь будильник везде на семь",
    "разбуди всех везде", "включи все везде", "у нас везде грязно"])
def test_what_no_station_does_by_itself_is_not_done_by_all(
    device: sat.Satellite, bedroom: tuple[Any, Room], opened: list[Source], said: str,
) -> None:
    tunes(bedroom[0])
    assert device.everywhere(said) is None


@pytest.mark.parametrize("said, reply, says", [
    ("поставь таймер сна", "полчаса", "Хорошо, выключу через тридцать минут."),
    ("поставь таймер сна", "не надо", "Хорошо."),
    ("таймер сна везде", "двадцать", "Хорошо, выключу через двадцать минут.")])
def test_a_sleep_timer_without_a_time_is_asked_about(
    room: Room, device: sat.Satellite, hub: Hub, opened: list[Source], said: str, reply: str,
    says: str,
) -> None:
    heard, _ = listening(room, hub)
    device.music.items = [music.Item("Радио Маяк", ("a",))]  # type: ignore[union-attr]
    with sounding(heard):
        hub.send("transcript", {"text": said})
        assert hub.read()[1] == sat.NOTHING
        replies(hub, reply)
        assert soon(lambda: device.uttered[0] == says), device.uttered[0]
    assert bool(device.music.until) == (says != "Хорошо.")  # type: ignore[union-attr]


@pytest.mark.parametrize("which, reply, seconds, others, wanted", [
    (shows.WHICH_PODCAST, "полка", 0, {}, ["включи подкаст полка"]),
    (shows.WHICH_PODCAST, "не надо", 0, {}, []),
    (shows.WHICH_PODCAST, "полка", 1800, {"others": []},
     ["включи подкаст полка на тридцать минут везде"]),
    (shows.WHICH_BOOK, "вторую", 0, {}, ["включи книгу вторую"]),
    (shows.WHICH_BOOK, "Давай включи книгу Детство.", 0, {}, ["включи книгу детство"])])
def test_a_podcast_or_a_book_without_a_name_is_asked_about(
    room: Room, device: sat.Satellite, hub: Hub, monkeypatch: pytest.MonkeyPatch, which: str,
    reply: str, seconds: int, others: dict[str, Any], wanted: list[str],
) -> None:
    done: list[str] = []
    monkeypatch.setattr(device, "both", lambda said, two, hush: done.extend(two))
    heard, _ = listening(room, hub)
    asks = partial(lambda *_, **__: f"Есть Полка. {which}", None, seconds, **others)
    threading.Thread(target=device.attune, args=(asks, threading.Event()), daemon=True).start()
    with sounding(heard):
        replies(hub, reply)
        assert soon(lambda: done == wanted and (wanted or device.uttered[0] == "Хорошо."))
