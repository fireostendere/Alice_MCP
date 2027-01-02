"""Every station as a voice satellite of its own in Home Assistant (docs/SMART_HOME.md).

    python -m alice_mcp.satellite --client IO_CLIENT --player VOICE_PLAYER --mww MWW \\
        --recognizer URL --ear FOLDER --voice HOST=PORT --ring WAV --scribe PORT \\
        --state FOLDER [--owners MODEL] ALIAS=PORT [...]

One Wyoming TCP server per station: Home Assistant connects to it and shows a device with a
microphone and a speaker, while stock Alice keeps answering to her own name. «Вега» is
recognized on this host, by a small detector and then by a small recognizer in this process
or by the home's own, and only the phrase after it goes to Home Assistant, whose spoken answer
plays on the same station. One more server is its speech-to-text service: the words of such a
phrase are known there as soon as it is over.
While it hears a phrase, the station shows stock Alice's listening effect in cyan, and her
speaking effect while it speaks; then «хватит», «тише» and «громче» need no name.
The microphone is open only while Home Assistant is connected and the device is not muted
there; without Home Assistant only a timer or alarm opens it, to hear «стоп» while it rings.
Audio stays in RAM; no words are ever logged.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import importlib
import importlib.util
import json
import math
import os
import queue
import re
import signal
import socket
import socketserver
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import wave
from array import array
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Executor, Future, InvalidStateError, ThreadPoolExecutor
from datetime import datetime
from functools import partial
from io import BufferedIOBase
from pathlib import Path
from typing import Any, ClassVar, Protocol
from urllib.parse import urlsplit

from alice_mcp import (
    agenda,
    air,
    alarms,
    aloud,
    answers,
    audius,
    claude,
    countdown,
    decoder,
    encyclopedia,
    follows,
    games,
    herself,
    intercom,
    internet,
    later,
    letters,
    local_tts,
    loudness,
    modes,
    moments,
    moon,
    music,
    notes,
    owners,
    past,
    peace,
    phone,
    places,
    printer,
    progress,
    radio,
    recipes,
    remarks,
    reminders,
    rooms,
    router,
    routines,
    scenes,
    signs,
    songs,
    station_commands,
    sums,
    timers,
    voice_player,
    whispers,
    wishes,
)
from alice_mcp import io_channel_pilot as iop
from alice_mcp import voice_indicator as vi
from alice_mcp import voice_lights as vl
from alice_mcp import wake_listen as wl
from alice_mcp import wake_stream as ws
from alice_mcp.core import Controller, SafetyError, run_ssh
from alice_mcp.shows import WHICH_BOOK, WHICH_PODCAST, Shows
from alice_mcp.wake_simulate import read_pinned

WORD, MODEL = "вега", "vega"
SPELLED = {"вега", "vega"}  # GigaAM-v4 writes it either way.
SECOND = wl.RATE * 2  # Bytes of microphone audio.
# A short name: a detector that never misses it is often wrong. This one is set to propose
# too much, and a recognizer hears the same moment before anybody wakes.
SENSE = ("--threshold", "0.02", "--cooldown-ms", "700")
# So that the ring answers at once, the small one in this process is asked about the last second
# over and over. Told to expect the name it misses few, but may take «телега» for it: that lights
# the ring, which goes dark again if nothing else confirms it. After that it is asked without the
# hint, too; what it writes then may differ in a sound. Or most of the looks with the hint hear it.
# Or one does, and the detector is this sure on the average of five steps; to propose it, 5 of
# its 255 are enough.
GLIMPSES, SURE = range(0, SECOND * 7 // 10, SECOND // 10), 77
HINT, ALIKE = f"{WORD} :4", re.compile(r"[бвгм]?[еэ][гк]а|vega")
# So the home's own is asked, too, if that has not heard it so long after the proposal; a name it
# does not hear by then is asked about once more with what follows it.
LOOKS = SECOND * 3 // 20, SECOND * 3 // 10
BEFORE, AFTER = SECOND * 3 // 2, SECOND * 7 // 10
AGAIN = SECOND * 4 // 5  # Without this first part it is asked again: one cut may be misheard.
WAIT = AFTER + SECOND // 5  # Until the detector is as sure as it gets of a name that late.
# Or a model that was trained for this name alone is the judge. So long after the proposal it hears
# so much of the last sound, and needs no recognizer beside it. The odds of its answers add up: one
# alone must be so sure, two may each be a little less.
JUDGES, JUDGED = (0, SECOND // 10, SECOND * 3 // 10, SECOND // 2), SECOND * 8 // 5
CERTAIN = 0.977
LIKELY = 0.1  # So much is enough where another station is sure of the call that is louder here.
# And so much if a call as likely as that one was refused up to so long ago: whoever is not heard
# calls again. In 83 hours of talk nobody was taken for a caller by that.
TWICE, TWICE_S = 0.2, 6.0
HOPELESS = 0.003  # What is no call mostly has less. What follows it is not listened to.
SLIGHT = 0.05  # So has nearly all of it: 35,000 lines in 19 hours would say nothing.
ASK_S = 3.0  # The microphone's backlog holds far more than a recognizer that hangs this long.
# From this much before the detection on, a command said in the same breath is whole and the
# name is gone.
LEAD = SECOND // 10
# Two stations have heard one call if they have heard it so close together: a detector may slip half
# a second before the name.
ONCE_S = 1.0
OWN_DB = 20  # One that speaks or rings hears less of it, and is most likely the one that is meant.
CHUNK = 2048  # 64 ms of audio a message, as other satellites send.
PHRASE_S = 20  # Home Assistant ends a phrase within 15 s; one it never ends stops here.
# Called, but asked for nothing, it goes back to sleep as stock Alice does, 5.2 s after the ring
# lit. If something sounds in the room just then, there is time to notice that it is speech.
QUIET, NOISY = SECOND * 26 // 5, SECOND * 31 // 5
LAST = SECOND * 7 // 10  # Whoever has sounded in that time may not have finished.
REPLY = QUIET  # The same for a question of her own,
TAIL_S = 0.3  # which is answered once the last of her own voice is gone.
ANSWERED = "(ответ)"  # All that the hub gets of the words of a reply to this program.
# So often in a row she listens after a question without her name: a television may answer, too.
TURNS = 10
NAME = SECOND * 3 // 5  # The name itself, which belongs to the voice that says it.
KEPT = SECOND * 6  # Of the last sound: the name is still there when that has passed.
# Where a phrase ends is known by its last word, as the small recognizer hears it: the home's own
# is asked for its words after PAUSE, and after OVER nothing more is expected, unless it ends
# with one of these: «поставь таймер на…», and «отмени таймер» does not. Of 241 requests with ten
# decibels of noise or none one ended too early so, and of 72 with half a second of silence inside
# two. «Да, поставь» and «если станет холодно, скажи» say it all.
PAUSE, OVER, OPEN = SECOND // 4, SECOND * 3 // 5, SECOND * 6 // 5
GOES_ON = re.compile(
    r"^(?!\W*(?:да|ага|угу|конечно|хорошо)\W+(?:включи|выключи|поставь|сделай|запомни|добавь)\W*$"
    r"|\W*(?:если|когда|как только)\b.+\bскажи\W*$)"
    r".*\b(?:на|во?|со?|и|или|ко?|по|от|до|для|об?|про|через|что|чтобы|как|а|как(?:ая|ой|ое|ие)|сколько"
    r"|включи|выключи|поставь|сделай|установи|запомни|мне|меня|скажи|расскажи|добавь"
    r"|разбуди|прочитай|почитай|выбери|купи|поздравь|(?:передай|напомни)(?: \w+)?"
    rf"|сколько будет(?: \w+|(?: (?:{moments.COUNT}|двести|триста|четыреста|\w+сот|тысяч\w*))+"
    r"| .+ (?:плюс|минус|умножить|разделить|процент\w*)| \w+ процент\w*)?)\W*$"
    r"|^\W*(?:кто|где|куда|когда|почему|зачем|чей|чья|чьи)\W*$"
    r"|^\W*(?:(?:поставь|заведи|включи|запусти|установи|сделай|создай|добавь|запиши"
    r"|внеси|измени|перенеси|передвинь|сдвинь|переведи|мне|нужен|новый|еще|ещё|один|на|в|список)"
    r"\W+)*(?:будильник|таймер|список|покупок|громкость)\W*$", re.IGNORECASE)
ECHO = SECOND * 3 // 20  # So long after her name its last sound may still be taken for a word,
# like one of these.
ECHOED = re.compile(r"^\W*(?:[вбм]?е?[гк]а|эго|[vbmpw]?e?ga|ego|[gг])\b\W*", re.IGNORECASE)
# Before a request these are the rest of it, too, or only a breath: «да новость», «ну а погода».
LEADS = re.compile(r"^\W*(?:(?:да(?! будет)|так|вау|ну|а|теперь|тогда)\b\W*)+", re.IGNORECASE)
NOTHING = {"start_stage": "tts", "end_stage": "tts"}  # A run without input only cancels.
# A hub that ends goes at once. If it is there again for so many seconds and has not asked for this
# station, it does not want it: after a start it took 18 s.
GOES_S, BACK_S = 2.0, 120
SOUND = {"rate": wl.RATE, "width": 2, "channels": 1}
QUESTIONS = 3  # She asks about one phrase no more often.
# What she said last she says again, if that was not too long ago.
# Commands that only this program knows, by their beginning. Alarms, reminders and what is to be
# switched later are not looked at without being set.
HERE = re.compile(r"(?!.*\b(?:буди|будильник|напом))(?:кажд|если |по |на (?:закат|рассвет)"
                  r"|(?:через|во?|сегодня|завтра|послезавтра) (?!.*\b(?:(?:в|вы|от)ключи|останови"
                  r"|запусти|открой|закрой|погаси|потуши|зажги|установи|поставь|верни))"
                  r"|скажи когда |передай |спроси |позови |позвони |не беспокой |можно беспокоить"
                  r"|рецепт |запомни |что было дома|что у меня в календаре|добавь в календарь"
                  r"|кто звонил|как там печать|где рядом |давай поиграем|расскажи |загадай )")
ENCORE = re.compile(
    r"(?:(?:а|ну|я|тебя|вега|пожалуйста|скажи) )*(?:повтори(?:те)?"
    r"|(?:(?:прочитай|прочти|зачитай|перечитай) )?еще раз(?:ок)?"
    r"|не (?:расслыша|услыша|поня)(?:л[аи]?)?|(?:что|как) ты (?:сейчас |там )?(?:сказала|говорила))"
    r"(?: (?:пожалуйста|еще раз|ответ|последнее|тебя|что (?:ты )?(?:сказала|говорила)))*")
TOLD_S = 600.0
SHORT, SENTENCES = 60, 80  # So many of at most so many letters are kept: some 10 MB.
HOW_LOUD = re.compile(
    r"(?:(?:скажи|а|ну) )*(?:на )?(?:как(?:ая|ой|ую)|сколько)(?: (?:сейчас|у тебя|ты|стоит"
    r"|уровень|сейчас у тебя))* (?:громкост[ьи]|звук)(?: (?:сейчас|у тебя|стоит|говоришь"
    r"|колонки|звука|ты))*|(?:насколько|как) (?:(?:ты|сейчас) )*громко (?:(?:ты|сейчас) )*говоришь")
NO_LAMP = "Отсутствует лампа", "Лампа не отвечает"  # Then the ring can be the candle.
SAID_S = 1.5  # So long after her own voice its last word may still be on its way to a model.
FOLLOWS_S = 90.0  # So long «а завтра?» goes on from the last phrase,
ONWARD_S = 20.0  # and so long after her answer it needs no name for that, like one more of a kind.
LONE_S = 10.0  # But after so long only the first that is said: what a television says goes on.
MORE = re.compile(r"(?:(?:а|ну|и|давай|расскажи) )*"
                  r"(?:еще(?: (?:один|одну|одно|раз|разок))?|друг(?:ой|ую|ое))")
ENOUGH = {"хватит", "ну хватит", "хватит пожалуйста"}  # That ends a mode of the ring, too.
# While her music plays it is that which somebody wants to end.
SWITCHES_OFF = re.compile(r"(?:(?:а|ну|все|теперь|пожалуйста) )*(?:выключ(?:и|ай|ись|айся)"
                          r"|выруби(?:сь)?|останови)(?: (?:это|его|ее|их|уже|все это|пожалуйста))*")
# The timer that ends the music is that of the station's own Alice.
SLEEPS = re.compile(
    r"\bтаймер\w* (?:для )?сна\b|\bвыключись (?:через|в|во|после|когда)\b|^через .* выключись$"
    r"|^через (?:\w+ ){0,3}(?:минут\w?|час\w*|полчаса) выключи$"
    r"|\b(?:выключи|останови|отключи|выруби|заглуши) (?:музык\w+|радио|песн\w+|сказк\w+|звук"
    r"|колонку|станцию|книгу|аудиокнигу|подкаст|воспроизведение|колыбельн\w+|пение птиц"
    r"|звуки(?: \w+)?|(?:\w+ )?шум(?: \w+)?|треск костра) (?:через|после|когда"
    rf"|во? (?:{moments.COUNT}|час|пол(?:ночь|день|ови\w+|\w*ого)?))\b")  # Not «в спальне».
# What an alarm plays is to go on after it.
KEEPS = re.compile(
    r"(?:(?:а|да|нет|пожалуйста) )*(?:(?:[оп]о?ставь|не (?:надо )?выключа(?:й|ть))(?: (?:эту|это))?"
    r"(?: (?:музыку|радио|песню|станцию|ее|его|так))?|пусть (?:(?:музыка|радио|песня|она|оно) )?"
    r"(?:по)?играет(?: (?:дальше|еще))?)(?: пожалуйста)?")
STILL_S, STILL = 5, 200  # So long nothing louder than this: it is silent, whatever it says.
# Whatever else is to wait would be forgotten: Home Assistant says yes to any words before that.
WAITS = re.compile(r"\bчерез (?:\w+ ){0,3}(?:секунд|минут|час|полчаса)")
# How Home Assistant says that it knows no such request or no such thing: Alice may.
UNABLE = re.compile(r"Обращение не распознано|Нет (?:зоны|этажа|объект)|Отсутству[ею]т |Доступ к "
                    r"|Дублирование названий|Запросу соответствует|Функция не поддерживается"
                    r"|Не знаю")
# Questions that a language model has words for, as most have. Typed on a Mini 1 itself they are
# answered in its log alone, a second sooner than Yandex's cloud has her say it. Not so what she
# knows without one, and nothing that must not be done twice: then the cloud is asked for it.
WRITTEN = re.compile(
    r"^(?!.*\b(?:сколько будет|по \w+ски|перев\w+|умеешь|день недели|пробк\w+|температур\w+"
    r"|влажност\w+|игра\w+|пое[тш]\w*|песн\w+|телефон\w*)\b)"
    r"(?:(?:а|ну|и|вега|скажи|подскажи) )*(?:кто|что|где|куда"
    r"|откуда|когда|почему|зачем|чем|чей|чья|как|как(?:ой|ая|ое|ие|ую)|сколько"
    r"|(?:расскажи|объясни)(?: мне)?(?: \w+)? (?:про|об?|обо|что|как|почему|зачем))\b")
ALICE_S, ALONE_S = 15.0, 30  # She has answered by then; nobody hears her for so long at most.
NOBODY, AWAY = "Яндекс сейчас не отвечает.", "Умный дом сейчас не отвечает."
TECHNICAL = re.compile("Обращение не распознано|Функция не поддерживается")
SORRY = "С этим я не помогу."  # What she says for those if nobody knows better.
TIME = re.compile(r"(?:скажи |подскажи )?(?:который (?:сейчас |уже |там )?час"
                  r"|(?:точное )?время|сколько (?:сейчас |уже |там )?времени)(?: сейчас)?")
DATE = re.compile(r"(?:скажи |подскажи )?как(?:ое|ой|ая) (?:сегодня |сейчас )?"
                  r"(?:число|день(?: недели)?|дата)(?: сегодня| сейчас)?")
ARRIVES_S = 3.0  # Home Assistant's link to the station takes 0.1 s, or 0.5 s if it begins anew:
LINK_S = 0.8  # Home Assistant knows by then what plays there.
AFTER_S = 2.0  # Her light after «стоп» begins 0.1-0.5 s later and goes on for 1.1 s.
REPEAT, REPEATS_S = "повтори", 5.0
HEARD_LEVEL = 3  # «Включи звук» after a mute that this program knows nothing of.
# What needs no name while she speaks or rings.
QUICK = {"стоп": "stop", "хватит": "stop", "замолчи": "stop", "пауза": "stop", "тише": "quieter",
         "потише": "quieter", "громче": "louder", "погромче": "louder"}
# It cannot wait for the home's recognizer, which other work may slow down. A small one in this
# process is asked about the last sound over and over, and mostly knows a word before its end.
EAR, EAR_S = SECOND * 6 // 5, 0.08
NAMED_EAR = SECOND * 12 // 5  # After her name it is asked about all that was said since,
BLANK = SECOND * 7 // 10  # though not about a longer silence before that.
SHORTEST = SECOND * 3 // 10  # It is not asked about less.
# The first part of one of her own words may sound like one of these, «сто п…», «хватка», and the
# last one, where a look begins: «Звонок из кабинета» was «стоп из кабинета». Then only a word that
# is still there this much later counts.
DOUBT = SECOND // 5
# After her name such a word is all that she is told if nothing follows it for so long, as in
# «стоп таймер». The end of the name may stay before it; until the home's recognizer has
# confirmed the name, it must be there as the small one writes it: «вега стоп», «бегастоп».
ALL = {"stop": SECOND * 3 // 10, "louder": SECOND // 2, "quieter": SECOND // 2,
       "": SECOND * 9 // 20}  # Any other command of the station.
_QUICK = rf"(?:(?:сделай|поставь|ещ[её]|чуть|немного) ?)*({'|'.join(QUICK)})"
ALONE = re.compile(rf"(?:\w{{1,4}} ?)?{_QUICK}")
CALLED = re.compile(rf"\w*[еэ][гк][ао] ?{_QUICK}")
# While her own music plays these need no name if they stand alone, as with stock Alice's.
UNCALLED = {"stop", "pause", "next", "previous", "louder", "quieter"}
STEP_S = 2.0  # A step that Quasar has just taken by itself is not taken again,
FIRST_S = 0.5  # and it has this long for it.
ANSWER_S = 120  # The rest of a longer answer is not kept.
SPEAK_S = 150  # The light of such an answer, with the gaps that a slow voice makes.
THINK_S = 60  # And that of one still in the making, which a hub may never give.
CHIME_S = 150  # Longer than a ring; if that goes on, the light begins anew with the next one.
LOST_S = 5.0  # The rest of an answer is late by then, or will never come.
SOUNDS_S = 1.5  # The sound of the hub's answer begins within 0.4 s.
KNOWN_S = 10.0  # And a request that the hub has said nothing about has got lost.
CALM_S = 0.6  # The music goes on so long after the ring went dark: a question may follow.
DOOR_S = 1.0  # And so long after the doorbell.
WORDS_S = 2.0  # So long what rings waits for the end of what she says.
BRINGS_S = 20.0  # So long somebody else's words wait until nobody talks to a station.
HANDS_S = 1.0  # And so long after an answer comes what was left for whoever has asked.
EXCHANGES = 40  # A conversation is no longer than this: what answers may be the television.
TALKS_S = 60.0  # So long after a silence, or her name in the middle of it, one may go on with it.
RELAYS_S = 3.0  # Her name said in one room sounds in the other so much later at most.
# Whoever talks thinks meanwhile: these are not the end of what they want to say.
HESITATES = re.compile(
    r"\b(?:ну|но|а|и|что|чтобы|потому|поэтому|если|когда|как|или|вот|это|типа|короче|значит"
    r"|просто|я|мы|он|она|они|котор\w+|в|на|с|у|к|о|про|из|от|до|для|по|не|мой|моя|мои|мне|меня)"
    r"\W*$", re.IGNORECASE)
PEAK = 20000  # The loudest sample of a usual sentence.
GLOW = "#00ffff", "#002020"  # Stock Alice is purple. At night an eighth, as in voice_lights.NIGHT.
RENEW_S = 200.0  # A light that waits for a phrase is ended by its station after 240 s.
# How often it is checked that it still waits, and the player, too: a connection may break at any
ALIVE_S = 2.0  # time.
FRAME = 64 * 1024  # The port has no password: bound whatever a peer announces.
Event = tuple[str, dict[str, Any], bytes]


def read_event(stream: BufferedIOBase) -> Event | None:
    """One Wyoming message: a JSON line, then its data and payload. None: the peer left."""
    line = stream.readline(FRAME)
    if not line:
        return None
    head = json.loads(line)
    if type(head) is not dict or type(head.get("type")) is not str:
        raise ValueError
    extra = [b"", b""]
    for i, key in enumerate(("data_length", "payload_length")):
        size = head.get(key) or 0
        if type(size) is not int or not 0 <= size <= FRAME:
            raise ValueError
        extra[i] = stream.read(size)
        if len(extra[i]) != size:
            raise ValueError
    return (head["type"], {**(head.get("data") or {}), **json.loads(extra[0] or b"{}")},
            extra[1])


def peaks(pcm: bytes | bytearray) -> list[int]:
    """The loudest moment of every 16 ms."""
    samples = array("h", bytes(pcm))
    return [max(map(abs, samples[at:at + 256])) for at in range(0, len(samples), 256)]


def _called(pcm: bytes) -> int:
    """How loud the call in this sound is: one click is none."""
    return (sorted(peaks(pcm))[-6:] or [0])[0]


class Answer:
    """What she says, which may still be in the making: it is spoken as it comes."""

    def __init__(self, rate: int, hush: threading.Event,
                 loud: Callable[[str, int], int] | None = None,
                 picture: vl.Picture | None = None, *, sign: bool = False,
                 ring: bool = False) -> None:
        self.rate, self.hush, self.room = rate, hush, rate * 2 * ANSWER_S
        self.sign = sign  # A sound instead of words, as loud as it is.
        self.loud = loud  # How loud the station shall be meanwhile, if not as for any answer.
        self.ring = ring  # That loud even while something else sounds there.
        self.picture = picture  # What its display shows meanwhile.
        self.pieces: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        # Whether it was spoken, None if some of it may have been.
        self.over: Future[bool | None] = Future()

    def add(self, pcm: bytes) -> None:
        if len(pcm) % 2:
            raise ValueError
        if 0 < len(pcm) <= self.room:
            self.room -= len(pcm)
            self.pieces.put(pcm)

    def end(self) -> None:
        self.pieces.put(b"")

    def __iter__(self) -> Iterator[bytes]:
        """As loud as stock Alice, as far as it is known yet: the rest may be louder."""
        peak = voice_player.LOUDEST if self.sign else PEAK
        late = time.monotonic() + LOST_S
        while not self.hush.is_set() and time.monotonic() < late:
            try:
                pcm = self.pieces.get(timeout=0.1)
            except queue.Empty:
                continue
            if not pcm:
                return
            samples = array("h", pcm)
            peak = max(peak, max(samples), -min(samples))
            yield array("h", (each * voice_player.LOUDEST // peak for each in samples)).tobytes()
            late = time.monotonic() + LOST_S


class Knows(Protocol):
    """Something else at home that can be asked about, or told."""

    def wish(self, words: str) -> Callable[[], str] | None:
        """What answers these, None if they are about something else."""


class Wishes(queue.SimpleQueue[str]):
    """What one effect of the ring shall do, and until when it is lit at most. A `guess` lights
    it as well, but nothing else makes way for that. Where the display has its part in it, all
    wishes are those of `lights`."""

    def __init__(self, effect: str, seconds: int, stirred: threading.Event,
                 lights: vl.Lights | None) -> None:
        super().__init__()
        self.effect, self.seconds, self.stirred, self.lights = effect, seconds, stirred, lights
        self.until = 0.0

    def put(self, item: str, block: bool = True, timeout: float | None = None) -> None:
        now = time.monotonic()
        self.until = now + self.seconds if item == "on" else min(self.until, now)
        if self.lights is None:
            super().put(item)
        else:
            self.lights.wish(self.effect, item, self.seconds)
        self.stirred.set()


def recognized(url: str, pcm: bytes) -> str:
    """What the home's recognizer hears in this moment. It is neither kept nor logged."""
    mark = uuid.uuid4().hex
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"'
            "\r\n\r\n").encode() + local_tts._wav(wl.RATE, pcm) + f"\r\n--{mark}--\r\n".encode()
    request = urllib.request.Request(
        url, body, {"Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=ASK_S) as reply:
        return str(json.loads(reply.read(FRAME))["text"])


# GigaAM-v4 writes these as their makers do, with a Russian ending behind: «в Telegram'е».
_RUSSIAN = {"telegram": "телеграм", "whatsapp": "вотсап", "printer": "принтер", "printr": "принтер",
            "jazz": "джаз"}
_LATIN = re.compile(rf"\b({'|'.join(_RUSSIAN)})(?:['’ ](?=(?:а|у|ы|е|ом|ов)\b))?", re.IGNORECASE)
# Nor are these words.
_NO_WORDS = [(re.compile(heard, re.IGNORECASE), means) for heard, means in (
    (r"\bп[оа]лв?осьмова\b", "полвосьмого"),
    (r"\bвключи (?=(?:лежат|висят|остались|находятся)\b)", "ключи "))]


def written(recognized: Callable[[bytes], str], pcm: bytes) -> str:
    """The words of a phrase. For one in thirteen GigaAM-v4 writes nothing at all, however clear it
    is: that depends on where the sound begins and ends. So then it is asked once more."""
    said = recognized(pcm)
    if not said and loudness.loudest(pcm) > loudness.hum(pcm):
        said = recognized(loudness.clear(pcm))
    said = _LATIN.sub(lambda word: _RUSSIAN[word[1].lower()], said)
    for heard, means in _NO_WORDS:
        said = heard.sub(means, said)
    return said


def heard_by(recognized: Callable[[bytes], str], quick: Callable[..., tuple[str, float]],
             ) -> Callable[[bytes], str]:
    """What the home's recognizer writes, or if that does not answer the small one here: of 49 clear
    requests it wrote 42 as they were said."""
    def said(pcm: bytes) -> str:
        try:
            return recognized(pcm)
        except Exception as error:
            _log("no recognizer", error=type(error).__name__)
            return quick(pcm)[0]

    return said


def named(url: str, pcm: bytes) -> bool:
    """Whether it hears the whole name."""
    return _calls(recognized(url, pcm))


def small_recognizer(folder: Path) -> Callable[..., tuple[str, float]]:
    """A Russian Zipformer for sherpa-onnx, as Hugging Face has it: less exact than the home's
    recognizer, but it needs no more than 50 ms of one core for a second of sound. It tells what
    it hears and at which second of that the last of it began. A hint is a word to expect, with
    how much that counts."""
    net = importlib.import_module("sherpa_onnx").OfflineRecognizer.from_transducer(
        **{part: str(folder / "am" / f"{part}{kind}.onnx") for part, kind in (
            ("encoder", ".int8"), ("decoder", ""), ("joiner", ".int8"))},
        tokens=str(folder / "lang" / "tokens.txt"), num_threads=1, sample_rate=wl.RATE,
        decoding_method="modified_beam_search", modeling_unit="bpe",
        bpe_vocab=str(folder / "lang" / "unigram_500.vocab"))

    def hears(pcm: bytes, hint: str = "") -> tuple[str, float]:
        samples = array("h", pcm)
        full = 2 * max(map(abs, samples), default=0) or 1  # It does not hear quiet speech.
        stream = net.create_stream(hotwords=hint or None)
        stream.accept_waveform(wl.RATE, [sample / full for sample in samples])
        net.decode_stream(stream)
        return str(stream.result.text), max(stream.result.timestamps, default=0.0)

    return hears


def trained_judge(model: Path) -> Callable[[bytes], float]:
    """What a sound adds to the proof that somebody calls her at its end, 1 being enough, says this
    model for the ONNX Runtime: samples from -1 to 1 in, how sure it is out
    (docs/MICRO_WAKE_WORD.md)."""
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # Else it reports its use to its maker by itself.
    runtime, numpy = map(importlib.import_module, ("onnxruntime", "numpy"))
    options = runtime.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    net = runtime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])

    def calls(pcm: bytes) -> float:
        samples = numpy.frombuffer(pcm[-JUDGED:].rjust(JUDGED, b"\0"), "<i2").astype("float32")
        sure = min(float(net.run(None, {"sound": samples[None] / 32768})[0][0]), 0.9999)
        return sure / (1 - sure) * (1 - CERTAIN) / CERTAIN

    return calls


def synthesized(address: tuple[str, int], text: str) -> Iterator[tuple[int, bytes]]:
    """This text in the voice of the home, a Wyoming service like the hub's, as it is made: rate
    and PCM."""
    with (socket.create_connection(address, timeout=ASK_S) as link,
          link.makefile("rwb") as stream):
        stream.write(json.dumps({"type": "synthesize",
                                 "data": {"text": aloud.spoken(text)}}).encode() + b"\n")
        stream.flush()
        rate = 0
        while (event := read_event(stream)) is not None and event[0] != "error":
            if event[0] == "audio-start":
                rate = event[1]["rate"]
            if event[2]:
                yield rate, event[2]
            if event[0] == "audio-stop":
                return
    raise OSError


def spoken_by(*voices: Callable[[str], Iterable[tuple[int, bytes]]],
              ) -> Callable[[str], Iterator[tuple[int, bytes]]]:
    """The same, in the first of these voices that answers."""
    def said(text: str) -> Iterator[tuple[int, bytes]]:
        for voice in voices:
            begun = False
            try:
                for piece in voice(text):
                    begun = True
                    yield piece
                return
            except OSError as error:
                _log("no voice", error=type(error).__name__)
                if begun:
                    break
        raise OSError

    return said


def once(made: Callable[[str], Iterable[tuple[int, bytes]]],
         ) -> Callable[[str], Iterator[tuple[int, bytes]]]:
    """The same, but a short sentence is made only the first time: «Таймер отменён.» begins a
    quarter of a second sooner then."""
    kept, lock = OrderedDict[str, list[tuple[int, bytes]]](), threading.Lock()

    def said(text: str) -> Iterator[tuple[int, bytes]]:
        with lock:
            pieces = kept.pop(text, None)
            if pieces is not None:
                kept[text] = pieces  # The last one to be forgotten.
        if pieces is not None:
            yield from pieces
            return
        pieces = []
        for piece in made(text):
            pieces.append(piece)
            yield piece
        with lock:
            if len(text) <= SHORT and pieces:
                kept[text] = pieces
                while len(kept) > SENTENCES:
                    kept.popitem(last=False)

    return said


class _Connection(socketserver.StreamRequestHandler):
    timeout = 30  # Home Assistant pings every few seconds; a silent peer is gone.
    server: Satellite | Scribe

    def setup(self) -> None:
        super().setup()
        self.lock = threading.Lock()
        self.pcm, self.known = bytearray(), False  # What the scribe is to write down here.

    def handle(self) -> None:
        # A broken or foreign peer loses only its own connection.
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            while (event := read_event(self.rfile)) is not None:
                self.server.received(self, *event)

    def finish(self) -> None:
        self.server.left(self)
        super().finish()

    def send(self, kind: str, data: dict[str, Any] | None = None, payload: bytes = b"") -> None:
        head = json.dumps({"type": kind, "data": data or {}, "payload_length": len(payload)})
        with self.lock, contextlib.suppress(OSError, ValueError):
            self.wfile.write(head.encode() + b"\n" + payload)


def _clock(words: str, now: datetime) -> str | None:
    """What anybody asks of a hub first."""
    if TIME.fullmatch(words):
        return f"{now:%H:%M}."
    day = claude.DAYS[now.weekday()]
    return f"Сегодня {day}, {now.day} {moments.MONTHS[now.month - 1]}." if DATE.fullmatch(
        words) else None


class _Nobody:
    """Stands for the hub while that is away. What she does by herself goes on, and what the hub
    would do is asked of whoever else may know it."""

    def __init__(self, device: Satellite) -> None:
        self.device = device

    def send(self, kind: str, data: dict[str, Any] | None = None, payload: bytes = b"") -> None:
        if data is NOTHING:
            self.device.free.set()
        elif kind == "audio-stop":
            self.device.text.add_done_callback(self.heard)

    def heard(self, text: Future[str]) -> None:
        device, said = self.device, text.result()
        device.free.set()
        if device.replying:
            device.replied(said)
        elif told := _clock(" ".join(_spoken(said)), datetime.now()):
            device.say(told, device.hush)
        elif said:
            threading.Thread(target=device.refer, args=(said, AWAY, device.hush, True),
                             daemon=True).start()
        else:
            device.mind.put("off")


Hub = _Connection | _Nobody


class Satellite(socketserver.ThreadingTCPServer):
    """One station: its microphone and its player behind one port."""

    allow_reuse_address = True
    daemon_threads = True
    # When each station of this program was called last, and how loud.
    calls: ClassVar[dict[str, tuple[float, float]]] = {}
    dials = threading.Lock()  # Shared by them, too.

    def __init__(self, address: tuple[str, int], controller: Controller, station_id: str,
                 client: bytes, voice: voice_player.Voice, detector: Callable[[], Any],
                 named: Callable[[bytes], bool], recognized: Callable[[bytes], str],
                 quick: Callable[..., tuple[str, float]],
                 synthesized: Callable[[str], Iterable[tuple[int, bytes]]],
                 chime: tuple[int, bytes], state: Path, relay: str,
                 people: owners.Owners | None = None, refers: bool = False,
                 lights: Callable[[alarms.Alarms, Callable[[Exception], None],
                                   Callable[[], bool]], vl.Lights] | None = None,
                 judge: Callable[[bytes], float] | None = None, book: Path | None = None,
                 signs: dict[str, tuple[int, bytes]] | None = None,
                 library: music.Library | None = None,
                 claude: claude.Claude | None = None, router: router.Router | None = None,
                 night: tuple[int, int] | None = None,
                 about: dict[str, str] | None = None, room: str = "",
                 home: dict[str, Satellite] | None = None, notes: notes.Notes | None = None,
                 places: places.Places | None = None,
                 letters: letters.Letters | None = None,
                 scenes: scenes.Scenes | None = None) -> None:
        super().__init__(address, _Connection)
        self.controller, self.station_id = controller, station_id
        self.client, self.voice, self.detector, self.named = client, voice, detector, named
        self.recognized, self.quick, self.synthesized = recognized, quick, synthesized
        self.judge = judge  # If there is one, it alone tells whether that was the name.
        self.chime = chime  # The rate and sound of a ring,
        self.signs = signs or {}  # and those that confirm an order, if there are any.
        self.relay = relay  # The hub's webhook for what station_commands says to Alice.
        self.book = book  # The encyclopedia, where what the hub does not know is looked up.
        # Then these are asked which command it may mean, and the latter for an answer, but not at
        # `night`: from the one hour to the other.
        self.router, self.claude, self.night = router, claude, night
        self.about = about or {}  # What she says about herself, see herself.py.
        self.room, self.home = room, {} if home is None else home  # And who is in which room.
        if room:
            self.home[room] = self
        self.notes, self.places = notes, places  # What she is to remember, and what is near.
        self.letters = letters  # What the owners leave for each other.
        self.scenes = scenes  # And what she does by herself, here and elsewhere.
        if scenes is not None:
            scenes.stations[station_id] = self
        # And whether she is asked the rest: this, for which the hub's regret is dropped.
        self.refers, self.request, self.dropped = refers, "", False
        # Whether the hub could do what `through` has asked it for, and whether it answers aloud.
        self.verdict: queue.SimpleQueue[str | None] | None = None
        self.quiet, self.passing = False, threading.Lock()
        self.referring = threading.Lock()
        self.turning = threading.Lock()
        self.muted: float | None = None  # The level before «выключи звук».
        self.hub: Hub | None = None  # The one connection that runs this satellite, or a stand-in.
        self.hubs = threading.Lock()
        self.idle = threading.Event()  # No hub, or muted there: the microphone stays closed.
        self.idle.set()
        self.paused = -math.inf
        self.pings = 0  # Since the hub muted this satellite.
        self.free = threading.Event()  # The hub has no phrase that it has not answered yet.
        self.given = self.answering = 0  # How many it got, and which the last answer is to.
        self.closing = threading.Event()
        self.logged = ""
        # The microphone thread's own state, except that the hub's replies end `asking` and
        # tell that somebody has `spoken`.
        self.mww: Any = None
        self.fed = 0  # Bytes given to this detector: the clock its times count from.
        self.recent = bytearray()
        self.over = -KEPT  # Up to there, on that clock, the last call was heard.
        self.model = controller.station(station_id).model
        self.slip, self.still = -KEPT, 0.0  # The last proposal, and how loud silence was then.
        self.proposed: list[int] = []  # Where the detector heard the name, on that clock.
        self.glimpses: list[int] = []  # When the small recognizer is asked about it,
        self.seen: list[tuple[str, Future[float]]] = []  # what it says to which hint,
        self.looks: list[int] = []  # and when the home's own is asked.
        # That is asked one thing at a time. The microphone waits for no answer: a word that ends
        # everything may come meanwhile,
        self.ended = ""  # and then this is the word.
        self.asker: Executor = ThreadPoolExecutor(4)
        self.naming: Future[bool] | None = None  # Whether that was the name,
        self.last = False  # for the last time,
        self.command: Future[str] | None = None  # and what was said after it,
        self.asked, self.said = 0, False  # up to there; whether that is anything at all;
        self.before: str | None = None  # and what they had been when it was asked again.
        self.halved = False  # Whether something still sounded when it was asked.
        self.guessed = 0  # When the small recognizer has heard it with the hint.
        self.known = False  # The name was heard; the phrase begins in a moment.
        self.claims: deque[tuple[int, int]] = deque(maxlen=200)  # 6 s of how sure it was.
        self.refused = 0
        self.missed: deque[float] = deque(maxlen=5)  # When something was likely her name, no more.
        self.asking = self.spoken = False
        self.theirs = False  # Somebody has called another station into what this one hears.
        self.ending = threading.Lock()
        self.taken = False  # This phrase was a command, carried out before the hub heard its end.
        self.handed = ""  # What the hub writes down from here: that has been looked at.
        # Where the small recognizer heard the last one, up to where it listened, and which.
        self.words = 0, 0, ""
        self.phrase, self.left_bytes = bytearray(), 0
        self.whole = bytearray()  # All of the phrase;
        self.text: Future[str] = Future()  # its words for the hub, whose scribe
        self.head = b""  # knows by its beginning which phrase is meant.
        self.lit = self.name = self.patience = 0  # On that clock; how long nothing may follow.
        self.level = 0  # How loud she was called.
        self.people = people  # The voices that she knows, the same for all stations.
        self.clip = b""  # How the last phrase sounded,
        self.whose: Future[str] = Future()  # and which of those it was.
        self.whose.set_result("")
        # Whether it was whispered: so is the answer.
        self.low: Callable[[], bool] = lambda: False
        # Where the reply to a question of her own goes, if this program has asked it.
        self.replies: queue.SimpleQueue[tuple[str, bytes]] | None = None
        self.reply = ""  # The last one in words: the hub gets `ANSWERED` instead.
        # Whoever asks has it until the reply has come: what nobody has asked for waits for that.
        self.floor = threading.RLock()
        self.replying = self.called = False  # What this phrase is, and whether by her name.
        self.hailed = False  # Whether a reply began with that.
        # Asked of her by name in place of a reply, and done once that question is done with.
        self.rather: tuple[str, bytes] | None = None
        self.leisure = 1  # So many times as long as usual there is to begin a reply.
        self.dictates = False  # Whether it is passed on, and may have pauses in it.
        self.games = games.Games()
        self.prompted = ""  # A phrase may begin now without it: the hub's last work on that.
        self.awaits = False  # A question of hers has no reply yet.
        self.brought = list[str]()  # What other rooms have to tell here just now,
        self.yields = False  # and whether a conversation makes way for that.
        self.fell = 0  # Up to there, on that clock, it might not: she was still speaking.
        self.waits = 0.0  # Since when somebody has been waiting for the first sound of an answer.
        self.question, self.turns = False, 0  # Her answer is one; how many she has asked so.
        self.unvoiced = threading.Timer(0, self.silence)  # Never started: it only can be cancelled.
        self.picture: vl.Picture | None = None  # What the display shows during that answer.
        self.uttered = "", -math.inf  # What she said last, and when,
        self.previous = "", -math.inf  # and what somebody has asked of her last.
        self.nudged = "", -math.inf  # «Погромче» since then: that is no request to go on from.
        # What was said to her now as it was heard, and what it may go on from.
        self.worded = "", (self.previous, self.uttered)
        self.chatting, self.talked = False, -math.inf  # A conversation, and when one broke off.
        # Her name sets it, and another takes its place: all that began before falls silent.
        self.hush = threading.Event()
        self.answer = Answer(0, self.hush)
        self.speech: queue.SimpleQueue[Answer] = queue.SimpleQueue()
        self.talking = threading.Event()  # From the first sound of an answer to its last.
        self.script: set[str] = set()  # The words that she says herself, and when that was over.
        self.ceased = -math.inf
        self.stepped = -STEP_S  # When Quasar last changed the volume by itself.
        self.apart = loudness.Apart()  # Finds words that stand alone; when one was last obeyed,
        self.heeded = -math.inf
        self.part = 0  # where the last one ended, and who obeys without telling anybody else.
        self.nameless: threading.Thread | None = None
        self.holding = threading.RLock()
        self.held: float | None = None  # Since when the music is softer or pauses for her.
        self.owed: float | None = None  # The same of one that the hub could not let go on yet.
        self.line: intercom.Line | None = None  # Another room hears this one, or is called from it.
        self.noise = b""  # The sound of this one when that began.
        self.door: object = None  # Whoever has rung last, until the music may go on,
        self.halted = False  # and whether it pauses for that, and is not only softer.
        self.rung: set[str] = set()  # What the last ring was for.
        # What the alarm that rings plays, what of it is heard now, how long the alarm had rung when
        # that ended last, and when that was. It makes way for whoever wants the voice.
        self.waking: tuple[list[music.Item], int] | None = None
        self.stream: music.Share | None = None
        self.risen, self.streamed = 0.0, -math.inf
        self.wanted: list[None] = []
        self.alarms = alarms.Alarms(state / f"{station_id}.json", self.ring, self.silence,
                             self.attentive, self.overheard, lambda: self.known or self.asking or (
                                 self.hub is not None and self.owes),
                             self.log, self.closing,
                             finds=None if library is None else self.wakes)
        self.reminders = reminders.Reminders(state / f"{station_id}.reminders.json",
                                   self.announce,
                                   lambda: self.known or self.asking, self.log, self.closing,
                                   count=lambda at: self.count(at, countdown.WISH, self.hush,
                                                               loudness.least),
                                   who=self.speaker, addressed=self.addressed,
                                   tell_all=lambda text: self.peace.keep(text) if (
                                       self.undisturbed) else self.announce(text),
                                   others=lambda: [each.reminders for each in self.home.values()
                                                   if each is not self])
        self.peace = peace.Peace(state / f"{station_id}.peace.json", self.hears_out,
                                 lambda: self.busy, lambda: self.late, self.log, self.closing,
                                 home=lambda: [each.peace for each in self.home.values()],
                                 told=self.learns)
        self.agenda = agenda.Agenda(self.through, self.ask, self.reminders)
        self.past = past.Past(self.through, lambda: [each.past for each in self.home.values()])
        self.knows: list[Knows] = [self.agenda, self.past]
        self.recipes: recipes.Recipes | None = None
        self.phone: phone.Phone | None = None
        self.later = later.Later(state / f"{station_id}.later.json", self.carry,
                                 lambda: self.busy or self.away, self.log, self.closing)
        # Radio and the home's own music, if there is any. Its light on a Mini 1 has the orange of
        # that station's own patterns, and is dim at night, too.
        ring = b"" if self.model != station_commands.MINI1 else b"".join(
            colours for _, colours in vl.wandering(6, 0.58)[1])
        rings = ring, ring.translate(vl.NIGHT)
        self.music = None if library is None else music.Music(
            voice_player.Background(controller, station_id, voice.player,
                                    lambda: rings[self.asleep]), library,
            self.end_hers, self.unplayed, self.sign, self.log, self.closing,
            partial(self.heeds, by="station"), self.speaker)
        self.tuner = threading.Thread(target=self.music.run if self.music else str, daemon=True)
        self.lights = lights and lights(
            self.alarms, lambda error: self.log("no light", error=_reason(error)),
            lambda: self.asleep)
        # What the ring shows while nothing else does. On a Mini 1 the music's player lights it.
        self.modes: modes.Modes | None = None
        if self.lights is not None:
            self.modes = modes.Modes(self.lights.shine, self.lights.blank,
                                     vl.MODELS[self.model][1][vl.RING][2])
        elif self.music is not None and ring:
            self.modes = modes.Modes(self.music.voice.shine, None, 6, modes.GREEN)
        # What the effects of the ring shall do, see `glow`: she listens, speaks, thinks, or a
        # timer rings.
        self.stirred = threading.Event()
        self.wishes = self.light, self.mouth, self.mind, self.bell = [
            Wishes(effect, seconds, self.stirred, self.lights) for effect, seconds in (
                (vl.LISTENS, PHRASE_S), (vl.SPEAKS, SPEAK_S), (vl.THINKS, THINK_S),
                (vl.RINGS, CHIME_S))]
        self.lamps = [threading.Thread(target=self.quieten, daemon=True)]
        if self.lights is not None:
            self.lamps.append(threading.Thread(target=self.lights.run, daemon=True))
        else:
            self.lamps += [threading.Thread(target=self.glow, args=args, daemon=True) for args in (
                (self.light,
                 lambda: self.guessed or self.known or self.asking or self.linked),
                (self.mouth,
                 lambda: self.talking.is_set() and not (
                     self.known or self.asking
                     or self.door is not None and self.model == station_commands.MINI1)),
                (self.mind,
                 lambda: not (self.talking.is_set() or self.known or self.asking)),
                (self.bell,
                 lambda: self.alarms.ringing and not (self.talking.is_set() or self.known
                                                      or self.asking)))]
        self.listener = threading.Thread(target=self.listen, daemon=True)

    def start(self) -> None:
        for target in (self.serve_forever, self.speak, self.overhear, self.alarms.run,
                       self.reminders.run, self.later.run, self.peace.run):
            threading.Thread(target=target, daemon=True).start()
        for thread in (*self.lamps, self.listener, self.tuner):
            thread.start()
        self.mouth.put("ready")  # She may speak while the microphone is closed.
        self.mind.put("ready")

    def stop(self) -> None:
        self.closing.set()
        self.idle.set()
        for each in self.wishes:
            each.put("stop")
        self.shutdown()

    def join(self) -> None:
        self.listener.join(45)  # The microphone client is removed from the station first.
        self.asker.shutdown(wait=False)
        for lamp in self.lamps:
            lamp.join(25)
        self.tuner.join(10)
        self.voice.close()
        self.server_close()

    def log(self, event: str, **fields: Any) -> None:
        line = json.dumps({"station": self.station_id, "event": event, **fields},
                          ensure_ascii=False)
        if line != self.logged:
            with contextlib.suppress(OSError):  # A full disk must not end the thread that tells.
                print(line, file=sys.stderr, flush=True)
        self.logged = line

    def received(self, peer: _Connection, kind: str, data: dict[str, Any],
                 payload: bytes) -> None:
        if kind == "describe":
            peer.send("info", {"satellite": {
                "name": self.station_id, "installed": True, "version": None,
                "description": "Yandex Station beside stock Alice",
                "attribution": {"name": "Alice MCP", "url": ""}}})
        elif kind == "ping":
            peer.send("pong", data)
            # A mute undone within 2 s is never followed by `run-satellite`, but pings go on;
            # after a real mute at most one more arrives.
            if peer is self.hub and self.idle.is_set():
                self.pings += 1
                if self.pings > 1:
                    self.run(peer)
        elif kind == "run-satellite":
            self.run(peer)
        elif kind == "doorbell":  # Rings for a muted hub, too, which has no connection.
            self.visitor(peer, data["level"])
        elif peer is not self.hub:
            pass  # Only the connection that runs the satellite may use its station.
        elif kind == "pause-satellite":
            self.enough()
            if not self.free.is_set():
                self.mind.put("off")  # Home Assistant drops its run without a word.
            self.free.set()
            self.pings = 0
            if not self.idle.is_set():  # When it ends, a muted one hears this once more.
                self.paused = time.monotonic()
            self.idle.set()
            peer.connection.settimeout(None)  # No pings until unmuted, but timers still ring.
            self.log("muted")
        elif kind == "voice-started":
            self.spoken = True
        elif kind in {"voice-stopped", "transcript", "error"}:
            # The phrase is over, or nobody wants it.
            if self.enough() and kind == "voice-stopped":
                self.write_down()
            if kind == "error":
                self.free.set()
                self.dropped = False
                if (code := str(data.get("code"))) != "validation-error":  # That answers NOTHING.
                    self.log("hub error", code=re.sub(r"[^a-z_-]", "", code)[:40])
                    self.mind.put("off")
                    if self.verdict is not None:
                        self.verdict.put(None)
            if self.replies is not None:
                if kind != "voice-stopped":
                    self.free.set()  # The hub only had to write it down.
                    self.replied(str(data["text"]) if kind == "transcript" else "")
            elif kind == "transcript" and not (
                    self.taken or self.replying or data["text"] == self.handed):
                try:
                    self.do(peer, str(data["text"]))
                except Exception as error:  # Not worth the connection: the hub answers it.
                    self.log("fault", error=type(error).__name__)
        elif kind == "synthesize":
            answer, self.dropped = str(data["text"]), False
            if self.verdict is None or not self.quiet:  # Else she does not say it.
                self.script, self.picture = _words(answer), vl.face(answer)
            self.question = answer.rstrip(' "»)').endswith("?")
            request, self.request = self.request, ""
            unable = UNABLE.match(answer) is not None
            sign = self.signs.get(signs.sign(request, answer))
            if self.verdict is not None:
                self.dropped = self.quiet or unable and self.further
                self.verdict.put("" if unable else answer)
            elif request and (self.further and unable
                              or answer.startswith(NO_LAMP) and self.shown(request)):
                self.dropped = True
                # A place that is on no map here Claude can only name again: that is Alice's. But
                # vodka and the sun, too, have degrees.
                other = re.search("градус|температур|на марсе|на луне", request.lower()) or not (
                    self.refers and answer.startswith("Не знаю такого места"))
                threading.Thread(target=self.refer, args=(request, answer, self.hush, bool(other)),
                                 daemon=True).start()
            if sign and not self.dropped:
                self.dropped = True
                if not self.known:  # Else somebody has called her again since.
                    self.confirm(sign, self.hush)
            hello = self.people is not None and self.people.voices and owners.GREETING.match(answer)
            if not (self.dropped or self.question) and (hello or aloud.spoken(answer) != answer):
                self.dropped = True  # The hub's voice would read that wrongly, or knows no names.
                if not self.known:
                    threading.Thread(target=lambda *how: self.say(self.hails(answer), *how),
                                     args=(self.hush, self.picture), daemon=True).start()
            if not self.dropped:
                self.uttered = answer, time.monotonic()
                self.unvoiced = threading.Timer(SOUNDS_S, self.instead,
                                                (answer, self.hush, self.given))
                self.unvoiced.daemon = True
                self.unvoiced.start()
        elif kind == "audio-start":
            self.unvoiced.cancel()
            if (data["width"], data["channels"]) != (2, 1) or not 16000 <= data["rate"] <= 48000:
                raise ValueError
            self.answer.end()
            self.answer = Answer(data["rate"], self.hush, picture=self.picture)
            self.picture, self.answering = None, self.given
            # Or her name was said since that question.
            if self.dropped or self.known and not self.free.is_set():
                self.answer.hush = threading.Event()
                self.answer.hush.set()
                self.answer.over.set_result(False)
            else:
                self.speech.put(self.answer)
            self.dropped = False
        elif kind == "audio-chunk":
            self.answer.add(payload)
        elif kind == "audio-stop":
            spoken = self.answer
            question, self.question = self.question, False
            if self.answering == self.given:
                self.free.set()  # Else the next question has begun, and waits for its own.
            spoken.end()
            spoken.over.add_done_callback(partial(self.played, peer, question, spoken.hush))

    def replied(self, text: str) -> None:
        """What was said to a question of hers, which the hub has not got in words."""
        if (replies := self.replies) is not None:
            replies.put((self.reply if text == ANSWERED else text, self.clip))

    def instead(self, answer: str, hush: threading.Event, given: int) -> None:
        """The hub does not tell that its voice has failed: its answer just has no sound."""
        self.log("no voice of the hub")
        self.dropped = True  # Should that come after all.
        if given == self.given:
            self.free.set()
        self.say(answer, hush, self.picture)

    def played(self, hub: _Connection, question: bool, hush: threading.Event,
               over: Future[bool | None]) -> None:
        """The hub's answer has ended. After a question she listens again without her name."""
        hub.send("played")
        if question and over.result() and self.turns < TURNS and not (
                self.closing.wait(TAIL_S) or hush.is_set()):
            self.turns += 1
            self.prompted = "tts"

    def run(self, hub: _Connection) -> None:
        with self.hubs:
            self.hub = hub
        self.free.set()
        hub.connection.settimeout(hub.timeout)
        self.idle.clear()
        self.log("connected")

    def left(self, peer: _Connection) -> None:
        if peer is self.hub:
            self.hub = None
            # When Home Assistant ends it says the same as when it mutes her, but then it goes.
            ended = not self.idle.is_set() or time.monotonic() - self.paused < GOES_S
            self.enough()
            if not self.free.is_set():
                self.mind.put("off")  # Nobody will answer that any more.
            if not self.alarms.soon:  # «Стоп» ends a ring without a hub, too.
                self.idle.set()
            self.log("disconnected")
            if ended:
                threading.Thread(target=self.alone, daemon=True).start()

    def alone(self) -> None:
        """Until the hub is back. If nothing answers at its address any more, she hears without it.
        If it has been there for long enough and does not want her, nobody is to hear anything."""
        address, nobody, back = urlsplit(self.relay), _Nobody(self), 0
        while self.away and back < BACK_S:
            if internet.reached((address.hostname or "", address.port or 80)):
                back += 1
            else:
                back = 0
                with self.hubs:
                    if self.hub is None:
                        self.hub = nobody
                        self.free.set()
                        self.idle.clear()
                        self.log("hears alone")
            if self.closing.wait(1):
                return
        with self.hubs:
            if self.hub is nobody:
                self.hub = None
                self.idle.set()

    @property
    def away(self) -> bool:
        """Whether the hub is, whoever stands for it."""
        return not isinstance(self.hub, _Connection)

    def enough(self, *, take: bool = False) -> bool:
        """What is heard from now on no longer goes to the hub, and the ring shows it. False if
        the phrase was over already: then its words are the hub's, else `take` keeps them."""
        with self.ending:
            ended, self.asking = self.asking, False
            self.taken |= ended and take
        if ended:
            self.waits = time.monotonic() - (self.fed - max(self.words[0], self.name)) / SECOND
            before = NAME if self.called else LEAD
            self.clip = bytes(self.recent[-(self.fed - self.name + before):])
            if self.music is not None and self.music.playing:
                self.low = lambda: False  # In it a voice hardly repeats itself, as in a whisper.
            else:
                self.low = self.asker.submit(whispers.whispered, self.clip).result
            self.light.put("on" if self.linked else "off")
        return ended

    def quieten(self) -> None:
        """While she listens, thinks, speaks or rings, the music of the station's own Alice is
        softer, as it is for that Alice herself, and so is this program's own."""
        while not self.closing.is_set():
            dark = self.unlit()
            if dark < 0 or dark >= CALM_S and self.door is None:
                self.hold(dark < 0)
            if dark >= CALM_S:
                self.low = lambda: False  # An announcement is no answer to it any more.
            self.stirred.wait(None if dark >= CALM_S else CALM_S - dark)
            self.stirred.clear()
        self.hold(False)

    def hold(self, on: bool, *, ends: bool = False) -> None:
        """It becomes softer, or pauses where her voice would be softer, too, or for the doorbell,
        and that Alice falls silent. Then it is as it was before, unless it was told to end."""
        with self.holding:
            held = self.held
            if on == (held is not None) or on and self.unlit() >= 0:  # It is Alice's turn by now.
                return
            self.held, self.owed = (self.owed or time.monotonic()) if on else None, None
            if on:
                self.halted = self.door is not None
            try:
                ducked = self.voice.duck(on)
                if self.music is not None and self.halted:
                    self.music.halt(on)
                elif self.music is not None:
                    self.music.soften(on, by=0 if ducked else music.SOFTER)
                # What is paused of hers stays so if this program's own has taken its place.
                if not (ducked and not self.halted or ends
                        or self.music is not None and self.music.items):
                    if held is not None:
                        self.owed = held
                        self.resume(held)
                    else:
                        station_commands.music(self.controller, self.station_id, self.relay)
                        again = threading.Timer(LINK_S, self.pause, (self.held,))
                        again.daemon = True
                        again.start()
                if on and self.refers and station_commands.interrupt(
                        self.controller, self.station_id, self.relay):
                    self.log("interrupted alice")
            except Exception as error:
                self.log("music not changed", error=_reason(error))

    def resume(self, held: float, tries: int = 9) -> None:
        """What has paused for her goes on, also if the hub is away for some minutes."""
        with self.holding:
            if self.owed != held:  # She is asked something again, or it was told to end.
                return
            try:
                station_commands.music(self.controller, self.station_id, self.relay,
                                       time.monotonic() - held + 0.5)
                self.owed = None
            except Exception as error:
                self.log("music not changed", error=_reason(error))
                if tries:
                    again = threading.Timer(
                        voice_player.RETRY_S, self.resume, (held, tries - 1))
                    again.daemon = True
                    again.start()

    def pause(self, held: float) -> None:
        """Once more, for the first order may have been refused. What has paused stays so."""
        with self.holding, contextlib.suppress(Exception):
            if self.held == held:
                station_commands.music(self.controller, self.station_id, self.relay)

    @property
    def owes(self) -> bool:
        """Whether the hub has not answered yet. It may never do: that is not waited for longer
        than the light lasts."""
        return not self.free.is_set() and self.mind.until > time.monotonic()

    def unlit(self) -> float:
        """For how long no effect of the ring has been on, less than 0 while one is."""
        return time.monotonic() - max(wishes.until for wishes in self.wishes)

    def glow(self, wishes: Wishes, wanted: Callable[[], object]) -> None:
        """One effect of the ring, in a thread of its own. Its player takes seconds to start, so
        the next one already waits on the station; the voice never waits for it."""
        hold: vi.Hold | None = None
        wish, lit, late, tries, was = "away", False, 0.0, voice_player.Tries(), ""
        while wish != "stop":
            try:
                wish = wishes.get(timeout=ALIVE_S)
            except queue.Empty:
                if wish == "away" or time.monotonic() < late and (hold is None or hold.alive()):
                    continue
                wish = "renew"
            wish = "on" if wish == "guess" else wish
            if wish == ("on" if lit else "off"):  # It is already.
                wish = "ready"
            here = wish not in {"away", "stop"}
            color = "purple" if wishes is self.bell else GLOW[self.asleep]
            for _ in range(2):  # One that ended while it waited is replaced at once.
                try:
                    lit = lit and wish in {"ready", "renew"}
                    if hold is not None and (not here or not hold.alive()
                                             or wish == "off" and not hold.again()
                                             or wish == "renew" and (color != was and not lit
                                                                     or not hold.renew())):
                        self.dark(hold)
                        hold, lit = None, False
                    if hold is None and here:
                        hold, was = vi.ready(self.controller, self.station_id, color,
                                             wishes.seconds, wishes.effect), color
                    if hold is not None and wish == "on" and wishes.empty() and wanted():
                        if not hold.start():
                            raise SafetyError("Light player did not start")
                        lit = True
                    wait = RENEW_S
                    break
                except Exception as error:
                    self.log("no light", error=_reason(error))
                    if hold is not None:
                        self.dark(hold)
                    hold, lit, wait = None, False, tries.again()
            late = time.monotonic() + wait

    def dark(self, hold: vi.Hold) -> None:
        if hold.release()["outcome"] != "applied":  # The next one first ends what is left of it.
            self.log("no light", error="its end was not confirmed")

    def speak(self) -> None:
        """Answers and announcements in turn; a failed one is never played again."""
        late, tries = 0.0, voice_player.Tries()
        while True:
            try:
                answer = self.speech.get(timeout=ALIVE_S)
            except queue.Empty:
                if time.monotonic() > late:
                    try:
                        self.voice.keep()
                    except Exception as error:
                        self.log("no player", error=_reason(error))
                        late = time.monotonic() + tries.again()
                continue
            spoken: bool | None = False
            try:
                # Whoever has just set the volume gets that one, whatever the room is like.
                room = b"" if self.voice.by_hand() else bytes(self.recent)
                low = answer.loud is None and self.low()
                if low and answer.sign:  # Whoever whispers an order wants to hear nothing.
                    self.log("done in silence")
                    continue
                pieces = answer if self.lights is None else self.lights.speaks(
                    answer.rate, answer, answer.picture)
                with self.wants():
                    result = self.voice.play(
                        answer.rate, whispers.softly(pieces, answer.rate) if low else pieces,
                        answer.hush, self.told, answer.loud or partial(loudness.answer, room),
                        answer.ring)
                if not self.linked:  # When somebody says something there is nobody's business.
                    self.log("spoke", **result)
                if self.talking.is_set():
                    spoken = True if result["outcome"] == "applied" else None
            except Exception as error:
                self.log("not spoken", error=_reason(error))
            finally:
                self.fall_silent()
                answer.over.set_result(spoken)

    def fall_silent(self) -> None:
        self.ceased = time.monotonic()
        self.talking.clear()
        self.mouth.put("off")
        self.mind.put("off")  # A failed answer never sounded.

    def told(self, note: str) -> None:
        """What the station notes while she speaks. Its own ear hears quick words over her voice
        and changes the volume by itself, but «хватит» would end only its own sound."""
        if note == "playing":
            waited, self.waits = time.monotonic() - self.waits, 0.0
            if waited < PHRASE_S * 2:  # Else nobody has asked for this.
                self.log("answers", after_ms=round(waited * 1000))
            self.talking.set()
            self.mouth.put("on")
            self.mind.put("off")
            if self.alarms.ringing:
                self.bell.put("off")
        elif note in {"hushed", "pressed"}:
            self.log("hushed", by="station")
            self.silence()
            self.pressed(note)
        else:
            self.stepped = time.monotonic()
            self.blink()
            if (level := self.voice.beside(note)) != note:
                # She speaks at another level than the station has. Hers changes at once; the
                # station takes its own step 0.2 s after the word, and is told hers after that.
                order = threading.Timer(FIRST_S, self.turn, (level,))
                order.daemon = True
                order.start()

    def pressed(self, note: str) -> None:
        """If that was the button, stock Alice listens now: she was not meant."""
        if note == "pressed":
            threading.Thread(target=self.end_hers, args=(True,), daemon=True).start()

    def blink(self) -> None:
        """For a moment the ring is Quasar's, which shows the new volume there."""
        if self.lights is None:  # They notice that by themselves.
            self.mouth.put("off")
            self.mouth.put("on")

    def silence(self) -> None:
        """All that she says or is about to say ends; what she is asked from now on does not."""
        with self.ending:
            hush, self.hush = self.hush, threading.Event()
            hush.set()
        self.voice.cut(hush)
        self.mind.put("off")

    def overhear(self) -> None:
        """While she speaks or rings, «хватит», «тише» and «громче» need no name, as with stock
        Alice, and after her name «стоп» is obeyed as soon as it is over. The station hears them
        for itself (`told`), but not always; this is the small recognizer beside it. It also
        tells `attend` where the last word of a phrase is."""
        # On the detector's clock, which may begin again: from where on she listens, and the last
        # looks that heard more than her name and such a word, and that heard no such word.
        since = other = blank = 0
        before = ""  # What she was to do after the last look.
        none: float = 0
        while not self.closing.wait(EAR_S / 4 if self.asking else EAR_S):
            now, name = self.fed, self.name
            ringing, awake = self.alarms.ringing, self.known or self.asking
            called = (self.asking and not self.replying or bool(self.proposed) and (
                self.judge is None or self.proof >= HOPELESS))
            # In a talk between two rooms these are words like any other.
            free = (ringing or self.talking.is_set() and not self.linked) and not awake
            if not free or now < since:
                since = now  # What was said before she began is not meant for this.
            # Most words of one or two syllables it hears only with the name before them.
            lead = NAME if self.called or not self.asking else LEAD
            first = name - lead if called or awake else since
            blank = min(blank, now)
            if awake:
                first = max(first, blank)
            start = max(now - (NAMED_EAR if called or awake else EAR), first)
            if now - start < SHORTEST:  # So it is, too, while no word would mean anything.
                other, none = now, max(none, now) if free else now
                continue
            try:
                text, last = self.quick(bytes(self.recent[start - now:]))
            except Exception as error:
                self.log("small recognizer failed", error=type(error).__name__)
                continue
            words = _spoken(text)
            at = start + int(last * wl.RATE) * 2
            if awake and start == name - NAME and len(words) > 1 and at >= name - LEAD:
                words, at = words[1:], max(at, name + ECHO)  # The first of them is her name.
            heard: object = words
            if awake:
                # It hears words in the noise of a room, too: those do not count.
                heard = words and (self.stands_out if self.replying else self.near)(
                    at - SECOND // 10, at + SECOND // 5)
                if (not heard or at < name + ECHO) and now - BLANK > name + ECHO:
                    blank = now - BLANK  # Nothing was said up to there.
                self.words = (at, now, words[-1]) if heard else (self.words[0], now, self.words[2])
            elif words and loudness.loudest(self.memory(at - SECOND // 10, at + SECOND // 5)) <= (
                    loudness.silence(self.model, self.recent)):
                words = []  # Nor does a «громче» in the noise behind her own last word.
            said = " ".join(words) if called else ""
            only = (ALONE if awake else CALLED).fullmatch(said)
            wish = only[1] if only is not None else _plain(said) if awake else ""
            way = QUICK.get(wish, "")
            # Of «сделай свет потише» only the end is left after a while.
            if not wish or before not in {"", wish} or way != "stop" and (
                    start > first or not heard):
                other = now
            elif now - other >= ALL[way] and (
                    way == "stop"
                    or not self.murmurs(min(at + _lasts(words[-1]), now - PAUSE))):
                self.ended = wish
            before = wish
            own = set() if ringing else self.script
            word = next((word for word in words if word in QUICK
                         and not any(mine.startswith(word) for mine in own)
                         and (QUICK[word] == "stop" or not (ringing or called))), "")
            if not (free and word):
                none = now
            elif now - none >= (DOUBT if any(_alike(word, mine) for mine in own) or (
                    words[0] == word and words[1:] and own.issuperset(words[1:])) else 0):
                since, none = now, math.inf  # The rest of this word is not the next one.
                if ringing and self.says(self.plays(), word):
                    self.log("not hushed", by="alarm")
                elif QUICK[word] == "stop":
                    self.log("hushed", by="recognizer")
                    if ringing:
                        self.alarms.hush("stopped")
                    else:
                        self.silence()
                else:
                    threading.Thread(target=self.step, args=(QUICK[word],), daemon=True).start()

    @property
    def idles(self) -> float:
        """For how many seconds she has done nothing and said nothing."""
        return time.monotonic() - max(self.ceased, self.previous[1], self.nudged[1])

    @property
    def onward(self) -> bool:
        """Whether she has answered just now. At night nobody is heard who does not call her, nor
        in a call to another room."""
        return self.idles < ONWARD_S and not self.asleep and self.line is None

    def aside(self, began: int, ended: int, talk: bool, words: Future[str]) -> None:
        """What was said on its own while her music plays, or soon after her answer, unless her
        name was in that. Or whether that is only more of the talk in the room."""
        if (self.over < began and not (self.known or self.asking) and words.exception() is None
                and not self.heeds(words.result()) and self.onward):
            work = partial(self.unnamed, ended, self.memory(began, ended),
                           ECHOED.sub("", words.result()), talk)
            self.nameless = threading.Thread(target=self.guarded, args=(work,), daemon=True)
            self.nameless.start()

    def unnamed(self, ended: int, pcm: bytes, said: str, talk: bool) -> None:
        """«А завтра?» or «какие новости» without her name is obeyed if that can be done here.
        Nobody else is told. Whoever cooks is waited for among other sounds, too."""
        words, hush = " ".join(_spoken(said)), self.hush
        cooks = self.recipes is not None and self.recipes.wish(words, self)
        if talk and not cooks:
            return
        if cooks or ENCORE.fullmatch(words) or MORE.fullmatch(words):
            work = self.known_here(words)
        else:
            means = self.goes_on(said, follows.alone)
            if not means and (means := follows.whole(said, self.previous[0])):
                means = self.goes_on(said) or means  # «Перенеси на полчаса».
            work = partial(self.proceed, means, hush) if means else None
        late = time.monotonic() + 1
        while work and (self.apart.since or self.fed < ended + SECOND // 5):
            if time.monotonic() > late:
                return  # There is more to come. A click is over by now.
            self.closing.wait(0.02)
        # Nor if she was called or has just answered in another room, too.
        if (work and self.part == ended and self.calm(hush) and not (self.known or self.asking)
                and not any(each.known or not cooks and (each.asking or each.onward)
                            for each in self.home.values() if each is not self)):
            self.log("no name needed", by="last phrase")
            self.listen_to(said, pcm)
            work()

    def proceed(self, means: str, hush: threading.Event) -> None:
        for each in later.parts(means) or [means]:
            if (work := self.own(each)) is not None:
                work()
            elif self.through(each) == "":
                if (told := self.looked_up(each)) is None:
                    return
                self.say(told, hush)
            self.remember(means)
            if not self.calm(hush):
                return

    def heeds(self, said: str, by: str = "recognizer") -> bool:
        """A word without her name while her music plays. Quasar notices some of them itself, and
        changes the volume then; behind her name, too, where «дальше» would count twice."""
        order, level = station_commands.understood(said) or ("", None)
        now = time.monotonic()
        if (order not in UNCALLED or level is not None or now - self.heeded < STEP_S
                or self.music is None or not self.music.playing
                or order in {"next", "previous"} and (self.known or self.asking)):
            return False
        self.heeded = now
        self.log("no name needed", by=by)
        loud = order in {"louder", "quieter"}
        if loud and by == "station":
            self.stepped = now
            return True
        # «Дальше» may be about the dish that is cooked to this music.
        cooks = None if loud or self.recipes is None else self.recipes.wish(
            " ".join(_spoken(said)), self)
        work = (partial(self.step, order) if loud else partial(self.play, cooks, self.hush)
                if cooks else partial(self.obey, order, None))
        threading.Thread(target=self.guarded, args=(work,), daemon=True).start()
        return True

    def step(self, way: str) -> None:
        """The volume, unless Quasar has heard the word, too, and was the first."""
        self.closing.wait(FIRST_S)
        if time.monotonic() - self.stepped > STEP_S:
            self.blink()
            self.turn(way)

    def able(self, order: str) -> bool:
        """Whether this is nothing that only this program would do, or it knows how."""
        return not HERE.match(order) or self.known_here(order) is not None

    def known_here(self, said: str) -> partial[None] | None:
        """The part of `own` that only needs the words: to look at it does nothing yet."""
        words = " ".join(_spoken(said))
        if (line := self.line) is not None and line.rooms[1] is self and not self.linked and (
                takes := intercom.taken(words)) is not None:  # It rings here.
            return partial(self.picks_up, line, takes)
        if self.notes is not None and (wish := self.notes.wish(said)) is not None:
            return partial(self.attune, partial(wish, self.ask), self.hush)  # It is told nobody.
        if self.phone is not None and (wants := self.phone.wish(said, self)) is not None:
            return partial(self.write, wants, self.hush)
        if self.letters is not None and (mail := self.letters.wish(said)) is not None:
            return partial(self.post, self.letters, mail, self.hush)
        if self.scenes is not None and (answer := self.scenes.wish(words, self)) is not None:
            return partial(self.attune, answer, self.hush)
        if (ends := intercom.ENDS.fullmatch(words)) and self.linked and self.line is not None and (
                ends["sure"] or not self.alarms.ringing):  # Else «хватит» is for what rings.
            return partial(self.line.over.set)
        if ends and ends["sure"] and not claude.ENOUGH.fullmatch(words):
            return partial(self.say, intercom.NOBODY, self.hush)
        if (call := intercom.asked(words, self.home, self.room)) is not None:
            return partial(self.dial, *call, self.hush)
        if self.waking and self.alarms.ringing and KEEPS.fullmatch(words):
            return partial(self.stay, *self.waking)
        if (other := self.moves(words) or self.elsewhere(said, words)
                or self.everywhere(words)) is not None:
            return other
        for each in self.knows:
            if (answer := each.wish(words)) is not None:
                return partial(self.attune, answer, self.hush)
        if self.recipes is not None and (cooks := self.recipes.wish(words, self)) is not None:
            return partial(self.play, cooks, self.hush)
        if which := routines.meant(words):
            return partial(self.day, which, self.hush)
        if greets := routines.also(words):
            return partial(self.greet, *greets, self.hush)
        if (game := self.games.begun(said)) is not None:
            return partial(self.play, game, self.hush)
        if self.claude is not None and not self.late and claude.TALKS.fullmatch(words):
            return partial(self.chat, self.claude, said, self.hush)
        if (counts := countdown.asked(words)) is not None:
            return partial(self.attune, partial(self.counted, *counts, self.hush), self.hush)
        if (work := self.sounds(words)) is not None:
            return partial(self.attune, work, self.hush)
        if self.refers and SLEEPS.search(words):
            return partial(self.refer, said, "Не получилось.", self.hush)
        if ENCORE.fullmatch(words) and time.monotonic() - self.uttered[1] < TOLD_S:
            return partial(self.say, self.uttered[0], self.hush)
        if HOW_LOUD.fullmatch(words) and (now := self.voice.level) is not None:
            now = loudness.level(self.model, now)
            return partial(self.say, f"Громкость {now} из 10" if now else "Звук выключен",
                           self.hush)
        if self.places is not None and (asked := places.asked(words)) is not None:
            return partial(self.attune, partial(self.places.answer, asked, datetime.now()),
                           self.hush)
        told = (self.about.get(herself.asked(words)) or moon.answer(words, datetime.now())
                or sums.answer(words, datetime.now()))
        return None if told is None else partial(self.say, told, self.hush)

    def write(self, work: Callable[[], str], hush: threading.Event) -> None:
        """Between the home and a telephone. Nothing of it goes on into the next request, which may
        be one for Claude or Alice."""
        self.previous = "", time.monotonic()
        self.attune(work, hush)

    def own(self, said: str) -> partial[None] | None:
        """What this program does about a phrase by itself, without the hub or the internet."""
        words = " ".join(_spoken(said))
        if (work := self.known_here(said)) is not None:
            return work
        if self.model == loudness.PRO and (kind := air.asked(words)) is not None:
            return partial(self.breathe, said, kind, self.hush)
        if self.refers and (thing := self.later.thing(said)):
            return partial(self.postpone, said, thing, self.hush)
        if (answer := self.kept(said)) is not None:
            if self.refers and answer in {alarms.NONE, timers.NONE, reminders.NONE}:
                return partial(self.refer, said, answer, self.hush)  # But she may have some.
            return partial(self.converse, said, answer, self.hush)
        if self.people is not None and (wish := self.people.wish(said)) is not None:
            return partial(self.acquaint, self.people, *wish, self.clip, self.hush)
        if self.lights is not None and (smile := vl.smile(words)) is not None:
            return partial(self.say, smile[0], self.hush, smile[1])
        if words in ENOUGH and self.modes is not None and self.modes.on and not self.plays_own():
            return partial(self.attune, self.modes.end, self.hush)
        if (order := station_commands.understood(said)) is not None:
            return partial(self.obey, *order)
        if SWITCHES_OFF.fullmatch(words) and self.plays_own():
            return partial(self.obey, "stop", None)
        # The hub must not hear of it, but others may know: «какая погода через час».
        return (partial(self.refer, said, "Не получилось.", self.hush, True)
                if self.refers and WAITS.search(words) else None)

    def day(self, which: str, hush: threading.Event) -> None:
        """«Доброе утро», «спокойной ночи» or «я ухожу»: all that is worth knowing then in one go,
        and one question (routines.py)."""
        def asked(words: str) -> str:
            return "" if hush.is_set() else self.through(words, quiet=True) or ""

        asks = ""

        def parts() -> Iterator[str]:
            nonlocal asks
            # While the hub looks up the rest.
            yield self.hello(which)
            if which == "morning":
                yield asked(routines.DATE)
                yield asked(routines.WEATHER)
                yield "" if hush.is_set() else self.agenda.today()
                yield self.reminders.today()
                asks = routines.MORE
            else:
                yield self.alarms.tonight() if which == "night" else ""
                left = asked(routines.LEFT[which])
                asks = routines.SWITCH if routines.ON.search(left) else ""
                yield left if asks or which == "leaving" else ""
            yield asks

        self.mind.put("on")
        if not self.tell(filter(None, map(routines.sentence, parts())), hush) or not asks:
            self.mind.put("off")
            return
        reply = self.ask("")
        if order := routines.wanted(" ".join(_spoken(reply[0])) if reply else "",
                                    routines.OFF.get(which, routines.NEWS)):
            self.both(order, [order], self.hush)
        else:
            self.mind.put("off")

    def greet(self, which: str, asks: str, hush: threading.Event) -> None:
        """«Спокойной ночи, выключи свет», «доброе утро, какая погода». What she answers or plays
        comes behind her greeting, what is switched before it."""
        hello, two = self.hello(which), list[str]()
        if not asks:
            asks, two = routines.ALL_OFF[which], ["стоп"] * self.plays_own()
        asks = wishes.plain(asks)
        first = (claude.ASKS.match(asks) or claude.TALKS.fullmatch(asks) or self.sounds(asks)
                 or self.games.begun(asks))
        if first and not self.tell(hello, hush):
            return
        self.both(asks, [*two, *(later.parts(asks) or [asks])], hush, True)
        if not first and self.calm(hush):
            self.say(hello, hush)

    def hello(self, which: str) -> str:
        """Who says «доброе утро» here is up, and may be disturbed."""
        if which == "morning" and self.peace.until:
            self.peace.end()
        if which == "leaving":
            self.past.leaves()
        return self.hails(routines.hello(which, datetime.now().hour))

    def plays_own(self) -> bool:
        """Whether «выключи всё» is about our own music, too."""
        return self.music is not None and self.music.means("stop")

    def moves(self, words: str) -> partial[None] | None:
        """«Перенеси музыку в спальню», «продолжи здесь»: what one station plays another goes on
        with. None if nothing of ours plays: stock Alice may know what is meant."""
        if (way := rooms.moved(words, self.home, self.room)) is None:
            return None
        if isinstance(way, str):
            return partial(self.say, way, self.hush) if self.music and self.music.items else None
        target = self.home[way.target].music if way.target in self.home else None
        theirs = [each.music for each in (self, *self.home.values()) if each.music is not None
                  and each.music is not target and way.source in {None, each.room}]
        here = target is self.music
        source = next((each for each in theirs if each.playing and (
            here or way.sure or each is self.music)), None)
        if source is None and here and target is not None and target.items and not way.sure:
            return partial(self.obey, "resume", None)
        if source is None and (here or way.sure):
            source = next((each for each in theirs if each.items), None)
        if source is None or target is None:
            return None
        goes = partial(source.lead, "", [target]) if way.stays else partial(
            target.takes, source, here)
        return partial(self.attune, lambda: goes() or signs.ON, self.hush)

    def elsewhere(self, said: str, words: str) -> partial[None] | None:
        """What is meant for another room: words, or what the station there does by itself."""
        if (what := rooms.message(said, self.home)) is not None:
            return partial(self.pass_on, what, self.hush)
        if (there := rooms.elsewhere(words, self.home)) is None:
            return None
        reminds = (found := rooms.REMINDS.match(words)) and rooms.known(found[1], self.home)
        room, words = there
        other = self.home[room]
        if other is not self and peace.MAY.fullmatch(words):  # That asks, and allows nothing.
            return partial(self.say, other.peace.standing(), self.hush)
        if (work := other.sounds(words, self.speaker)) is not None:
            return partial(self.attune, work, self.hush)
        if (order := station_commands.understood(words)) is not None:
            return partial(self.order, other, words, *order)
        if other is not self and (reminds == room
                                  or re.search(r"\b(?:будильник|таймер|разбуди)", words)):
            return partial(self.arrange, said, words, other, self.hush)
        return None

    def arrange(self, said: str, words: str, other: Satellite, hush: threading.Event) -> None:
        """An alarm, a timer or a reminder in another room. What is none of these the hub may
        know."""
        if (answer := other.kept(words, self)) is not None:
            self.converse(words, answer, hush, other)
        elif self.through(said) == "":
            self.refer(said, "Не получилось.", hush, True)

    def order(self, other: Satellite, words: str, order: str, level: int | None) -> None:
        """What another station is told from here is confirmed here."""
        if other.alarms.ringing:
            other.kept(words)
        else:
            other.obey(order, level)
        if other is not self:
            if sign := self.signs.get(signs.ON):
                self.confirm(sign, self.hush)
            else:
                self.mind.put("off")

    def everywhere(self, words: str) -> partial[None] | None:
        """What all stations are to do at once: play the same, or what each can do by itself."""
        if (left := rooms.everywhere(words)) is None:
            return None
        if (wish := modes.asked(left)) is not None and wish.what == modes.STRING:
            left += " на колонке"  # No lamp of the home is everywhere.
        others = [each for each in self.home.values() if each is not self]
        calls = [each for each in others if not each.peace.until]  # Nothing begins elsewhere.
        if wish is not None and wish.do == signs.ON:
            others = calls
        theirs = [each.music for each in calls if each.music is not None]
        order = station_commands.understood(left)
        if self.music is not None and not WAITS.search(left):
            if self.music.playing and rooms.same(left):
                goes = partial(self.music.lead, "", theirs)
                return partial(self.attune, lambda: goes() or signs.ON, self.hush)
            ways = [work for wish in (left, f"включи {left}")
                    if isinstance(work := self.music.wish(wish), partial)]
            for work in ways:
                if work.func in (self.music.begin, self.music.fetch):
                    return partial(self.attune, partial(work, others=theirs), self.hush)
            step = order[0] if order else ways[0].args[0] if ways else ""
            if step in {"next", "previous"} and self.music.means(step) and (
                    self.music.item.kind not in music.ENDS):  # After the last one there is none.
                return partial(self.attune, partial(self.music.lead, step, theirs), self.hush)
        if order is None and not any(each.sounds(left) for each in (self, *others)):
            return None
        return partial(self.attune, partial(self.together, left, order, [self, *others]), self.hush)

    def together(self, words: str, order: tuple[str, int | None] | None,
                 stations: list[Satellite]) -> str:
        """Each of these does it by itself, and one answer is enough."""
        def does(each: Satellite) -> str:
            if order and order[0] in {"stop", "pause"}:
                each.silence()
            if each.alarms.ringing and each.kept(words) is not None:
                return ""
            if order:
                each.obey(*order)
                return ""
            said = work() if (work := each.sounds(words, self.speaker)) else ""
            return said if isinstance(said, str) else said()

        with ThreadPoolExecutor(len(stations)) as pool:
            said = next(filter(None, [*pool.map(does, stations)]), "")
        if not said and (sign := self.signs.get(signs.ON)):
            self.confirm(sign, self.hush)
        return said

    def pass_on(self, what: rooms.Message | str, hush: threading.Event, sure: bool = False) -> None:
        """Somebody speaks to other rooms from here, or asks something there. Whoever has named the
        hour for it is `sure`, and need not be here any more."""
        if isinstance(what, str):
            self.say(what, hush)
            return
        if not what.words:
            if (reply := self.ask(rooms.WHAT, dictates=True)) is None or not reply[0]:
                self.mind.put("off")
                return
            words, hush = remarks.dictated(reply[0]), self.hush
            if not words:
                self.say(rooms.NIGHT, hush)
                return
            what = what._replace(words=words.removeprefix("чтобы "),
                                 wish=words.startswith("чтобы "))
        there = {room: each for room, each in self.home.items()
                 if (room in what.rooms if what.rooms else each is not self)}
        urgent = what.calls and what.words == rooms.HELP
        calm = [room for room, each in there.items() if each.peace.until and not urgent]
        if not sure and (self.late and not urgent or calm and len(calm) == len(there)):
            # Whoever sleeps there would be frightened by a mistake.
            reply = self.ask(rooms.SURE if self.late else rooms.calm(calm, what.asks))
            hush = self.hush
            if reply is not None and rooms.YES.search(" ".join(_spoken(reply[0]))):
                calm = []
            elif self.late or what.asks:
                self.say("Хорошо, не спрашиваю." if what.asks else rooms.NIGHT, hush)
                return
        self.mind.put("on")
        text = rooms.passed(self.room, what)
        later = {room: there.pop(room).peace.keep(text) for room in calm}
        with ThreadPoolExecutor(len(there) or 1) as pool:
            told = dict(zip(there, pool.map(lambda each: each.bring(text, what.asks),
                                            there.values()), strict=True))
        for room, each in there.items():  # Somebody there has just asked for peace.
            if told[room] is None and each.peace.until and not what.asks:
                later[room] = each.peace.keep(text)
                del told[room]
        self.log("passed on", rooms=len(told), later=len(later),
                 said=sum(each is not None for each in told.values()))
        if answers := [rooms.answered(room, words) for room, words in told.items()
                       if words and what.asks]:
            self.say(" ".join(answers), hush)
        elif not (told or later):
            self.say(rooms.ALONE, hush)
        elif missing := [room for room, words in told.items() if words is None] + [
                room for room, kept in later.items() if not kept]:
            self.say(rooms.failed(missing), hush)
        elif what.asks:
            self.say(rooms.silent(*told), hush)
        else:
            self.say(rooms.done(bool(told), later), hush)

    def post(self, kept: letters.Letters, mail: letters.Wish, hush: threading.Event) -> None:
        """«Передай Маше, что ужин готов»: if nobody answers that in another room, it is kept until
        she hears Маша."""
        whom, words, said = mail.whom, mail.words, ""
        if mail.do == "read":
            if not (whom := self.speaker()):  # That was too short to tell.
                if (reply := self.ask(owners.LONGER)) is None:
                    self.mind.put("off")
                    return
                hush, whom = self.hush, kept.people.who(reply[1], self.model)
            if mine := kept.of(whom):
                self.deliver(kept, mine, hush)
            else:
                self.say(letters.NONE if whom else "Не узнаю ваш голос.", hush)
            return
        if mail.do == "drop":
            gone = kept.of(whom) if whom else kept.last
            done = bool(gone) and kept.change(gone, [])
            self.say("Хорошо, не передам." if done else letters.NONE, hush)
            return
        sender = self.speaker()
        if not words:
            if (reply := self.ask(rooms.WHAT, dictates=True)) is None or not reply[0]:
                self.mind.put("off")
                return
            words, hush = remarks.dictated(reply[0]), self.hush
            if not words:
                self.say(rooms.NIGHT, hush)
                return
        left = [letters.letter(each, sender, datetime.now(), words) for each in (
            whom, *whom.split(" и "))]  # For all of them at once, and for each.
        there = {room: each for room, each in self.home.items()
                 if each is not self and not each.peace.until}
        if there and not (mail.later or self.late):
            self.say("Передаю.", hush)  # To say it there and wait for a reply takes ten seconds.
            with ThreadPoolExecutor(len(there)) as pool:
                told = dict(zip(there, pool.map(lambda each: each.bring(
                    letters.told(left[:1], datetime.now()), True), there.values()), strict=True))
            self.log("passed on", rooms=len(told), said=sum(map(bool, told.values())))
            for room, heard in told.items():
                if heard:
                    said = rooms.answered(room, heard) + " "
                    if letters.HEARD.fullmatch(heard):
                        self.say(said, hush)
                        return
            said = said or "Никто не ответил. "
        self.say(f"{said}Передам {letters.to(whom)}, как только услышу."
                 if kept.change([], left[1:]) else "Не получилось сохранить сообщение.", hush)

    def hand_out(self, hush: threading.Event) -> None:
        """What was left for whoever talks to her, or for this room while nobody there wanted to
        be disturbed, comes a moment after her answer."""
        whom, kept = self.speaker(), self.letters
        if ((self.peace.waits or kept and kept.of(whom)) and not self.low() and self.calm(hush)
                and not hush.wait(HANDS_S) and self.calm(hush) and not self.alarms.ringing):
            if self.peace.waits:
                self.peace.hand_out()
            if kept and (mine := kept.of(whom)) and not hush.is_set():
                self.deliver(kept, mine, hush)

    def deliver(self, kept: letters.Letters, mine: list[str], hush: threading.Event) -> None:
        """They are kept until they have been heard to the end."""
        with self.floor:
            heard = self.tell(letters.told(mine, datetime.now()), hush) is not False
        if heard and not hush.is_set():
            kept.change(mine, [])

    def dial(self, room: str, told: str, hush: threading.Event) -> None:
        """Somebody wants to talk to another room. It rings there until somebody answers; then
        both hear each other until one of them has had enough of it."""
        if told == intercom.WHERE and (reply := self.ask(told)) is not None and reply[0]:
            where = re.sub("^(?:(?:ну|а|давай|позвони|звони) )+", "", " ".join(_spoken(reply[0])))
            room, told = (intercom.asked(f"позвони {where}", self.home, self.room) or
                          intercom.asked(f"позвони в {where}", self.home, self.room) or ("", ""))
            hush = self.hush
        elif told:
            self.say(told if told != intercom.WHERE else "", hush)
            return
        if not room:
            self.say(told, hush)
            return
        other = self.home[room]
        if self.late or other.peace.until:
            reply, hush = self.ask(intercom.sure(room, self.late)), self.hush
            if reply is None or not rooms.YES.search(" ".join(_spoken(reply[0]))):
                self.say("Хорошо, не звоню." if reply is not None else "", hush)
                return
        with self.dials:  # Two may call at the same moment.
            line = None if self.line or other.line else intercom.Line(self, other)
            if line is not None:
                self.line = other.line = line
        if line is None:
            self.say(intercom.TALKING, hush)
            return
        try:
            with ThreadPoolExecutor(1) as pool:
                there = pool.submit(other.summoned, line, intercom.rings(self.room, self.speaker()))
                self.utter(f"Звоню {rooms.into(room)}.", hush)
                heard, again = list[tuple[float, float]](), time.monotonic() + 2
                while not (there.done() or hush.wait(0.1)):
                    if self.echoes():  # Else only what comes through the doors is heard here.
                        continue
                    sounds = other.talking.is_set()
                    heard.append((other.volume() if sounds else 0.0,
                                  loudness.loudest(self.recent[-SECOND // 10:])))
                    if not sounds and time.monotonic() > again:
                        again = time.monotonic() + intercom.WAITS_S
                        self.confirm((intercom.RATE, intercom.WAITS), hush)
                if gone := hush.is_set():  # Somebody has called or silenced her here.
                    line.over.set()
                    other.silence()
                how = there.result()
            if how == "taken" and not gone:
                for each in (self, other):
                    each.link(line)
                # «Вега, возьми трубку» was for her, and here it would call her in the next room.
                line.connect(other, other.memory(other.name - LEAD * (not line.taken), other.fed),
                             intercom.doors(heard, self.model))
                how = line.lasts()
            elif not gone:
                self.silence()
                self.unheard(room, other, how)
            self.log("call", outcome="given up" if gone else how)
        finally:
            line.over.set()
            for each in (self, other):
                each.link(None)

    def summoned(self, line: intercom.Line, text: str) -> str:
        """Somebody calls this room: whether that is «taken» here."""
        for _ in range(intercom.RINGS):
            late = time.monotonic() + BRINGS_S
            while self.busy and time.monotonic() < late and not line.over.wait(0.1):
                pass
            hush = self.hush
            if line.over.is_set() or self.idle.is_set() or (
                    said := self.bring(text, True)) is None:
                return "failed"
            words, quiet = " ".join(_spoken(said)), 0
            if hush.is_set():  # Her name was said over that, and then maybe «ответь».
                while quiet < 3 and not line.over.wait(0.1):
                    quiet = 0 if self.busy else quiet + 1
                return "taken" if line.taken else "refused"
            if intercom.REFUSES.fullmatch(words):
                return "refused"
            if intercom.TAKES.fullmatch(words):
                return "taken"
        return "nobody"

    def picks_up(self, line: intercom.Line, takes: bool) -> None:
        line.taken = takes
        self.mind.put("off")

    def unheard(self, room: str, other: Satellite, how: str) -> None:
        """Nobody has answered there: whoever comes may be told something."""
        if how != "nobody":
            self.say(intercom.BUSY.format(rooms.within(room).capitalize()) if how == "refused"
                     else f"Не получилось дозвониться {rooms.into(room)}.", self.hush)
            return
        reply = self.ask(f"{rooms.silent(room)} {intercom.LEAVES}")
        said = reply[0] if reply is not None else ""
        if remarks.declines(said):
            self.say("Хорошо.", self.hush)
            return
        if said and not (words := intercom.PASSES.sub("", said)):
            reply = self.ask(rooms.WHAT, dictates=True)
            words = reply[0] if reply is not None else ""
        if not (said and words):
            self.mind.put("off")
            return
        message = rooms.passed(self.room, rooms.Message([room], words.rstrip(".!")))
        self.say("Хорошо, передам, когда там кто-нибудь заговорит."
                 if other.peace.keep(message, missed=True) else rooms.failed([room]), self.hush)

    def link(self, line: intercom.Line | None) -> None:
        """Another room hears this one from now on, or no longer. What she does here ends, and
        music pauses meanwhile."""
        was, self.line = self.line, line
        if line is not None:
            self.silence()
            self.noise, self.waits = loudness.still(self.recent), 0.0
            with self.holding:
                self.door = line
                self.light.put("on")
                self.owed, self.held = self.held or self.owed, None  # It was only softer so far.
                self.hold(True)
        elif was is not None and was.ears:
            if self.door is was:  # Else somebody rings at the door just now.
                self.door = None
            self.light.put("off")
            self.confirm((intercom.RATE, intercom.OVER), self.hush)

    @property
    def linked(self) -> bool:
        """Whether another room hears this one just now."""
        return self.line is not None and self.line.open

    def relayed(self) -> Answer | None:
        """What is said in the other room begins to sound here, unless somebody talks to her."""
        if self.known or self.asking or self.alarms.ringing:
            return None
        answer = Answer(intercom.RATE, self.hush, self.fits)
        self.waits = 0.0  # As in `announce`.
        self.speech.put(answer)
        return answer

    def fits(self, model: str, value: int) -> int:
        """As loud as an answer in this room, which is as quiet as when the other one was linked."""
        return loudness.answer(b"" if self.voice.by_hand() else self.noise, model, value)

    def volume(self) -> float:
        """How loud it plays what is said in the other room, in decibels."""
        return loudness.decibels(self.model, self.voice.mine or self.fits(
            self.model, self.voice.level or 0))

    def echoes(self) -> float:
        """How loud its microphone may hear its loudspeaker just now, 0 if that is silent."""
        if not self.talking.is_set() and time.monotonic() - self.ceased > TAIL_S:
            return 0
        return intercom.echo(self.model, self.voice.mine or self.voice.level or 0)

    def relit(self) -> None:
        """The ring shows that somebody else hears this room."""
        if self.light.until - time.monotonic() < 5 and not (self.known or self.asking):
            if self.lights is None:  # On a Mini 1 it would not begin anew.
                self.light.put("off")
            self.light.put("on")

    def caught(self, line: intercom.Line, pcm: bytes) -> None:
        """Whether that was «пока». Nobody writes down what else they say."""
        line.told(" ".join(_spoken(written(self.recognized, pcm))))

    def bring(self, text: str, asks: bool | Callable[[str], str]) -> str | None:
        """This from another room, once nobody talks to her here, and after a sound that makes one
        listen. What is answered if it `asks`, to which she may say something, None if it was not
        said."""
        late, calm = time.monotonic() + BRINGS_S, self.peace.until
        reply, told = None, ""
        self.brought.append(text)
        try:
            while (self.busy and not self.yields and time.monotonic() < late
                   and not self.closing.is_set()):
                self.closing.wait(0.1)
            if self.peace.until and not calm:
                return None  # Somebody has just asked for that.
            with self.floor:
                hush = self.hush
                if sign := self.signs.get(signs.ON):
                    self.confirm(sign, hush)
                for _ in range(QUESTIONS):
                    if self.announce(text) is False:
                        return None
                    # Who has cut it off wants something else, and in a call the other room is
                    # to hear what is said here. A conversation just goes on.
                    if not asks or hush.is_set() or self.linked or self.yields and callable(asks):
                        break
                    reply = self.ask("", dictates=True)
                    if self.waits and any(
                            each.talking.is_set() or each.ceased > self.waits + TAIL_S
                            for each in self.home.values() if each is not self):
                        reply = None  # Her own voice from another room was written down as «да».
                    words = " ".join(_spoken(reply[0])) if reply else ""
                    if not (rooms.UNHEARD.fullmatch(words) or ENCORE.fullmatch(words)):
                        break
                if reply and callable(asks) and (told := asks(reply[0])):
                    self.tell(told)
            if reply and not told:
                self.mind.put("off")
                if callable(asks):
                    self.instead_of(*reply)
        except Exception as error:  # She has no voice there. Who has sent it is to know.
            self.log("fault", error=type(error).__name__)
            return None
        finally:
            self.brought.remove(text)
        if (rather := self.rather) is not None:  # Another station waits for this one's reply.
            self.rather = None
            self.instead_of(*rather)
        return "" if reply is None else reply[0]

    def instead_of(self, said: str, pcm: bytes) -> None:
        """What was said in place of an answer, in a thread of its own: a talk lasts for long.
        «Вега, который час?» is a request, and «дальше» is for whoever cooks."""
        if self.hailed:
            self.listen_to(said, pcm)
            work = partial(self.turn_to, said, self.hush, True)
        else:
            self.part = self.fed
            work = partial(self.unnamed, self.part, pcm, said, True)
        self.nameless = threading.Thread(target=self.guarded, args=(work,), daemon=True)
        self.nameless.start()

    def tidings(self, text: str, asks: bool | Callable[[str], str] = False) -> list[str] | None:
        """What she says by herself, in every room at once, and what is answered there if it
        `asks`. Where it is night or nobody wants to be disturbed it waits for whoever speaks
        there first after that; so it does everywhere, and this is None, if no room has heard it."""
        now, rooms = time.time(), [*self.home.values()] or [self]
        there = [each for each in rooms if not each.asleep]
        with ThreadPoolExecutor(len(there) or 1) as pool:
            told = [*zip(there, pool.map(lambda each: each.bring(text, asks), there), strict=True)]
        heard = [each for each, words in told if words is not None]
        for each in rooms:
            if each not in heard and (each.asleep or not heard):
                each.peace.keep(text, now)
        return [words for _, words in told if words is not None] or None

    def learns(self, text: str, at: datetime) -> None:
        """Somebody has just heard this news of then."""
        if self.phone is not None:
            self.phone.heard(text, at)

    def unsaid(self, begins: tuple[str, ...], said: bool = False) -> list[tuple[str, datetime]]:
        """The news that begin so and still wait in some room, each with its time. Once somebody
        has `said` them to whoever has asked, no room tells them again."""
        rooms = [each.peace for each in self.home.values()] or [self.peace]
        keys = {key for each in rooms for key in each.mail
                if key.startswith(peace.NEWS) and key.split(" ", 2)[2].startswith(begins)}
        for each in rooms if said else ():
            each.forget_news(keys)
        return [(text, datetime.fromisoformat(at))
                for _, at, text in (key.split(" ", 2) for key in sorted(keys))]

    def hears_out(self, text: str) -> bool | None:
        """As `announce`, after that sound. None if somebody has cut it off."""
        with self.floor:
            hush = self.hush
            if sign := self.signs.get(signs.ON):
                self.confirm(sign, hush)
            told = self.tell(text, hush, None if self.late else loudness.least)
            return told if told is False or not hush.is_set() else None

    def announce(self, text: str) -> bool | None:
        """As `tell`, what nobody has asked for just now: not while she waits for a reply."""
        with self.floor:
            self.waits = 0.0  # The journal is not to take it for an answer.
            return self.tell(text, loud=loudness.least)

    @property
    def busy(self) -> bool:
        """Whether somebody talks to her, or she to somebody, or thinks about an answer."""
        return bool(self.known or self.asking or self.talking.is_set() or self.awaits
                    or self.mind.until > time.monotonic())

    def sounds(self, words: str, who: Callable[[], str] | None = None) -> music.Work | None:
        """What these words want of the ring's modes, of radio or the home's own music, or that
        nobody is disturbed here, None if nothing. `who` has said them, if that was in another
        room."""
        if (ends := self.peace.wish(words)) is not None:
            return ends
        if self.modes is not None and (work := self.modes.wish(words)) is not None:
            return work
        if self.music is None:
            return None
        words = self.music.plainly(words)
        if SLEEPS.search(words) or music.sleepy(words, datetime.now()) and self.music.items:
            return partial(self.music.sleeps, words, datetime.now()) if self.music.items else None
        return None if WAITS.search(words) else self.music.wish(words, who)

    def shown(self, said: str) -> music.Work | None:
        """A mode of the ring that these words mean if no lamp has it."""
        return None if self.modes is None else self.modes.wish(
            " ".join(_spoken(said)), lamps=False)

    def attune(self, work: music.Work, hush: threading.Event) -> None:
        """What takes a while, such as radio or the home's own music, and what she says to that."""
        try:
            words = work()
            if not isinstance(words, str):
                if hush.is_set():
                    return  # Somebody has called or silenced her while it was fetched.
                words = words()
            if words == music.HOW_LONG or words.endswith((WHICH_BOOK, WHICH_PODCAST)):
                if (reply := self.ask(words)) is None or not reply[0]:
                    self.mind.put("off")
                    return
                said, hush = " ".join(_spoken(reply[0])), self.hush
                if remarks.declines(said):
                    words = "Хорошо."
                elif words == music.HOW_LONG and isinstance(work, partial):
                    words = str(work.func(f"таймер сна {said}", *work.args[1:]))
                else:
                    said = re.sub(r"^(?:(?:ну|а|давай|включи|поставь|почитай|прочитай|послушаем"
                                  r"|(?:аудио)?книгу|подкаст) )+", "", said)
                    said = f"включи {'книгу' if words.endswith(WHICH_BOOK) else 'подкаст'} {said}"
                    if isinstance(work, partial):  # Whatever else was wanted.
                        said += f" на {moments.length(work.args[1])}" if work.args[1] else ""
                        said += " везде" if "others" in work.keywords else ""
                    self.both(said, [said], hush)
                    return
        except Exception as error:
            self.log("fault", error=type(error).__name__)
            words = "Не получилось."
        if sign := self.signs.get(words):
            self.confirm(sign, hush)
        else:
            self.say({signs.ON: "Включаю.", signs.OFF: "Выключаю."}.get(words, words), hush)

    def end_hers(self, pressed: bool) -> None:
        """What the station's own Alice plays makes way for that, or does not begin because its
        button was `pressed`. Elsewhere than on a Mini 1 it has paused already for «Вега». So does
        what rings here: whoever wants music is awake."""
        if self.alarms.ringing:
            self.alarms.hush("stopped")
        if pressed or self.model == station_commands.MINI1:
            try:
                self.log("told", order="stop", **station_commands.say(
                    self.controller, self.station_id, "stop", self.relay))
            except Exception as error:
                self.log("music not changed", error=_reason(error))

    def sign(self, order: str) -> None:
        """What has become of it, where a station can show that."""
        if self.lights is not None:
            self.lights.sign(order)

    def unplayed(self, item: music.Item) -> None:
        """Nobody has heard anything of it. Said at once, but not into a conversation."""
        if not (self.known or self.asking or self.talking.is_set()):
            self.say(f"Не получилось включить {item.said}." if internet.there()
                     else internet.LOST, self.hush)

    def remember(self, said: str) -> None:
        """What the next phrase may go on from: «погромче» and «другую» change nothing of that."""
        now, asked = time.monotonic(), max(self.previous[1], self.nudged[1])
        if self.previous[0] and now - asked < FOLLOWS_S and station_commands.understood(said):
            self.nudged = said, now
            return
        self.previous = said, now
        self.games.heard(" ".join(_spoken(said)))

    def do(self, hub: Hub, said: str) -> bool:
        """Whether it is done here; else it is the hub's."""
        self.request, two, words = said, self.split(said), " ".join(_spoken(said))
        self.remember(said)
        if claude.ENOUGH.fullmatch(words):
            self.talked = -math.inf  # No conversation goes on after that.
        self.listen_to(said, self.clip)
        if (self.peace.waits or self.letters is not None and self.letters.kept) and not (
                self.asleep or remarks.declines(words) or alarms.STOP.search(words)):
            threading.Thread(target=self.guarded, args=(partial(self.hand_out, self.hush),),
                             daemon=True).start()
        try:
            if two and (self.scenes is not None and self.scenes.wish(words, self)
                        or not (later.AND.search(said) or later.BESIDE.fullmatch(said)) and (
                            self.sounds(words) or self.everywhere(
                    words) or self.elsewhere(said, words))
                        or self.places is not None and places.asked(words)
                        or any(each.wish(words) for each in self.knows)
                        or self.phone is not None and not self.phone.cut(said)
                        and self.phone.wish(said, self)):
                two = []  # «Включи джаз на полчаса», «где аптека и когда она закроется»: one wish.
            elif words == routines.OFF["leaving"] and self.plays_own():  # «Выключи всё».
                two = ["стоп", said]
            work = partial(self.both, said, two, self.hush, True) if two else self.own(said)
        except Exception as error:  # The hub may still know what to do.
            self.log("fault", error=type(error).__name__)
            return False
        if work is None:
            return False
        hub.send("run-pipeline", NOTHING)  # The hub need not think about it.
        # In a thread: what the hub says to that must be read before the next phrase.
        threading.Thread(target=self.guarded, args=(work,), daemon=True).start()
        return True

    def split(self, said: str) -> list[str]:
        """The requests in it, nothing if it is one."""
        written = self.phone.cut(said) if self.phone is not None else []
        two = [written[0], *(later.parts(written[1]) or written[1:])] if written else (
            later.parts(said))
        now = datetime.now()
        return [agenda.ahead(two[at - 1], each, now) or each if at else each
                for at, each in enumerate(two)]

    def listen_to(self, said: str, pcm: bytes) -> None:
        """Whose voice that is, if she knows any. It takes a tenth of a second. An acquaintance
        does that by itself. Until the next phrase it is nobody's if there is no sound of it."""
        whose: Future[str] = Future()
        if (pcm and self.people is not None and self.people.voices
                and not self.people.wish(said)):
            whose = self.asker.submit(self.people.who, pcm, self.model)
        else:
            whose.set_result("")
        self.whose = whose

    def speaker(self) -> str:
        """The owner who has said the last phrase; empty if she is not sure."""
        try:
            name = self.whose.result(1)
            return name if self.people is not None and name in self.people.voices else ""
        except Exception as error:
            self.log("voice not measured", error=type(error).__name__)
            return ""

    def addressed(self, words: list[str]) -> tuple[str, list[str]]:
        """The owner whom these words begin with, and the rest."""
        return self.people.addressed(words) if self.people is not None else ("", words)

    def hails(self, greeting: str) -> str:
        """«Привет, Саша!» for an owner."""
        return owners.greeted(greeting, self.speaker)

    def guarded(self, work: Callable[[], object]) -> None:
        """Whatever fails in it, the light goes out."""
        try:
            work()
            while (rather := self.rather) is not None:
                self.rather = None
                self.listen_to(*rather)
                self.turn_to(rather[0], self.hush, True)
        except Exception as error:
            self.log("fault", error=type(error).__name__)
            self.mind.put("off")

    def both(self, said: str, two: list[str], hush: threading.Event,
             unknown: bool = False) -> None:
        """Two requests in one phrase, one after the other. What only Alice can do comes last: it
        takes longest, and of the others she hears nothing. `unknown` as in `refer`: only the hub
        was asked for them before."""
        hers, several = list[str](), later.AND.search(said) is not None
        for each in two:
            self.mind.put("on")
            work = (partial(self.say, each, hush) if isinstance(each, claude.Said)
                    else self.own(each))
            if (self.through(each) == "" and self.further if work is None
                    else work.func == self.refer):
                hers.append(each)
                if several or each is not two[0]:
                    continue
                break  # «Включи ночник на полчаса»: she does all of that.
            if work is not None:
                work()
            if not self.calm(hush):
                return
        if hers:
            self.refer(" и ".join(hers) if len(hers) < len(two) and (
                several or hers[0] is not two[0]) else said,
                       AWAY if self.away else "Не получилось.", hush, unknown)

    def calm(self, hush: threading.Event) -> bool:
        """Once she has said all that. Not if somebody has called or silenced her before. In a call
        the ring is lit all the time, and a timer may ring for long."""
        hers = self.mouth, self.mind, *([] if self.linked else [self.light])
        while not (hush.is_set() or self.closing.is_set()):
            if time.monotonic() - max(each.until for each in hers) > 0.1:
                return True
            self.closing.wait(0.05)
        return False

    def through(self, words: str, *, quiet: bool = False) -> str | None:
        """These to the hub as if somebody had said them here. What it says to that, "" if it did
        not know what to do, None if nothing came. It says so aloud, unless this is `quiet`."""
        words = _written(words)
        with self.passing:
            hub, hush, late = self.hub, self.hush, time.monotonic() + KNOWN_S
            if not isinstance(hub, _Connection):
                return None if hub is None else ""
            if not self.free.wait(0.1):  # It has just been told to forget the phrase, or not.
                hub.send("run-pipeline", NOTHING)
                self.free.wait(1)
            if self.known or self.asking or self.awaits:
                return None
            self.free.clear()
            self.given += 1
            self.request, self.dropped, self.taken, self.quiet = words, False, True, quiet
            self.verdict = verdict = queue.SimpleQueue[str | None]()
            # Its speech-to-text service knows them by the sound, of which there is no other.
            self.head, self.text = b"\1" + os.urandom(LEAD - 1), Future()
            self.text.set_result(words)
            hub.send("run-pipeline", {"start_stage": "asr", "end_stage": "tts"})
            hub.send("audio-chunk", SOUND, self.head + bytes(CHUNK))
            hub.send("audio-stop")
            try:
                while not hush.is_set() and time.monotonic() < late:
                    with contextlib.suppress(queue.Empty):
                        told = verdict.get(timeout=0.1)
                        if quiet:  # Its sound still comes, and would be taken for the next one's.
                            self.free.wait(LOST_S)
                        return told
                if not (quiet or hush.is_set()):
                    self.mind.put("off")
                return None
            finally:
                self.verdict, self.request = None, ""

    def postpone(self, said: str, thing: str, hush: threading.Event) -> None:
        """What the hub cannot switch is Alice's from the beginning: she does it without a word."""
        if thing != "все" and self.through(f"{later.KNOWS} {thing}", quiet=True) == "":
            self.refer(said, "Не получилось.", hush)
        else:
            self.converse(said, self.later.said(said), hush)

    def breathe(self, said: str, kind: str, hush: threading.Event) -> None:
        """What the station's climate module measures. Without one the hub may know it."""
        try:
            measured = self.controller.probe(self.station_id, "climate")["data"]
            if measured["age_seconds"] > air.STALE_S:
                raise SafetyError("The climate module is silent")
        except SafetyError as error:
            self.log("no climate module", error=_reason(error))
            if self.through(said) == "":
                self.refer(said, "Не получилось.", hush)
            return
        self.say(air.told(kind, measured), hush, {  # Alice shows these two.
            "temperature_celsius": (f"={round(measured['temperature_celsius'])}°", ""),
            "humidity_percent": (f"={round(measured['humidity_percent'])}", "")}.get(kind))

    def carry(self, words: str) -> bool:
        """What has waited until now. While the hub is away it waits on, but not for long."""
        if routines.ALL.fullmatch(words):  # «Выключи всё через час».
            if self.music is not None and self.plays_own():
                self.music.obey("stop")
            words = routines.OFF["leaving"]
        known = [self.through(each, quiet=True) for each in later.parts(words) or [words]]
        if None in known or self.away:
            return False
        if not all(known):
            self.log("no longer known")
            self.say("Не получилось выполнить отложенную команду.", self.hush)
        return True

    def perform(self, words: str, aloud: bool) -> bool:
        """What nobody has asked for just now, and whether that was possible. Only an answer is to
        be heard, not that something was switched."""
        hush, work = self.hush, self.own(words)
        if work is not None and work.func == self.attune and not aloud:
            told = work.args[0]()
            return not (told if isinstance(told, str) else told()).startswith("Не ")
        if aloud:  # Until her voice begins: the next step would end what the hub still reads out.
            self.mind.put("on")
        if work is None:
            done = bool(self.through(words, quiet=not aloud))
        elif done := work.func != self.refer:  # Nobody is there to talk to Alice.
            work(**({"sure": True} if work.func == self.pass_on else {}))
        if not done:
            self.mind.put("off")
        elif aloud:
            self.calm(hush)
        return done

    def kept(self, said: str, heard: Satellite | None = None) -> str | None:
        """The answer to a phrase about reminders, alarms, timers or what is to be done later. It
        is of whoever has said that where it was `heard`."""
        if wishes.ABOUT.fullmatch(" ".join(_spoken(said))):
            return None
        heard, theirs = heard or self, self.whose
        self.whose = whose = heard.whose
        try:
            for those in (self.later, self.reminders):
                if (answer := those.said(said)) is not None:
                    return answer
            return self.alarms.said(_ends(said))
        finally:
            if self.whose is whose:  # Else somebody has just spoken here.
                self.whose = theirs

    def converse(self, said: str, answer: str | None, hush: threading.Event,
                 other: Satellite | None = None) -> None:
        """That answer. A reply to a question of hers ends the phrase that she asks about, which may
        be for the `other` station."""
        for _ in range(QUESTIONS):
            if not (answer or "").endswith("?"):
                break
            if hush.is_set() or not (reply := self.ask(answer or "")) or not reply[0]:
                self.mind.put("off")
                return
            words, hush = remarks.replied(answer or "", reply[0]), self.hush
            if not (again := follows.repeats(said, words)) and remarks.declines(words):
                answer = "Хорошо."
                break
            asks = re.search("Когда|время", answer or "")
            if again and re.search("напом|буди|таймер", words):  # It may say all of it anew.
                answer = (other or self).kept(words, self)
                if answer and not answer.endswith("?"):
                    break
            words = again or words
            more, before = f"{said} {moments.replied(words) if asks else words}", answer
            answer = (other or self).kept(more, self)
            if answer != before or not remarks.UNSURE.fullmatch(" ".join(_spoken(words))):
                said = more
        if (answer or "").endswith("?"):
            answer = "Не поняла, всё осталось как было."
        self.say("Не поняла." if answer is None else answer, hush)

    def play(self, game: games.Game | recipes.Cooking, hush: threading.Event) -> None:
        """A game with whoever is here, or only a joke, or a recipe. An order for the home ends it
        and is carried out."""
        said, pcm = "", b""
        if game.play is None:  # After «дальше» in a recipe «ещё раз» is no other step.
            self.previous = "", time.monotonic()
        while (told := game.turn(said, self.hailed) if isinstance(game, games.Game)
               else game.turn(said)) is not None:
            text, goes_on = told
            if isinstance(game, recipes.Cooking) and not isinstance(text, str):
                # The rest may be written for longer than an answer may pause.
                for part in text:
                    self.tell(part, hush)
                    self.mind.put("on")
                text, goes_on = "", bool(game.asks) and not hush.is_set()
            if not goes_on:
                self.say(text, hush, ("laugh", "") if game.play is games.joke else None)
                return
            if not text:  # Somebody thinks, and she does not.
                self.mind.put("off")
            if hush.is_set() or (reply := self.ask(text, leisure=2)) is None:
                self.mind.put("off")
                return
            (said, pcm), hush = reply, self.hush
        self.listen_to(said, pcm)  # It need not be who has begun it.
        # Said without her name: of that Claude hears what it has promised a cook to know.
        self.turn_to(said, hush, self.hailed or bool(self.cooked(said)))

    def turn_to(self, said: str, hush: threading.Event, unknown: bool) -> None:
        """A request in place of a reply. `unknown` as in `refer`."""
        said = wishes.plain(LEADS.sub("", said))
        self.remember(said)
        self.both(said, self.split(said) or [said], hush, unknown)

    def chat(self, other: claude.Claude, said: str, hush: threading.Event) -> None:
        """A conversation with Claude, without her name, until somebody has had enough of it or
        says nothing more. What only the home knows or does is asked of the home."""
        asks, strange = True, 0  # How often it was somebody else who talked, or the television.
        self.chatting, self.talked = True, -math.inf
        sounded = self.music is not None and self.music.playing
        try:
            for _ in range(EXCHANGES):
                say: str | Iterator[str] = ""
                if asks:
                    self.mind.put("on")
                    told = other.answer(self.station_id, said, hush, talks=True)
                    if told is None or told == internet.LOST:
                        self.say(told or "Не получается ответить.", hush)
                        return
                    say, strange = told, 0 if told else strange + 1
                reply = (self.ask(say, leisure=2) if strange < 3 and not hush.is_set()
                         else None)
                if reply is None or not (words := " ".join(_spoken(reply[0]))):
                    if not hush.is_set():
                        self.mind.put("off")
                    if not hush.is_set() or self.known or self.asking:  # Not after a «хватит».
                        self.talked = time.monotonic()
                    return
                said, hush = reply[0], self.hush
                if claude.ENOUGH.fullmatch(words):
                    self.say("Хорошо, поговорим ещё.", hush)
                    return
                if asks := self.chats(said):
                    continue
                left = claude.LEAVES.fullmatch(words)
                self.listen_to(said, reply[1])  # It need not be who has begun it.
                said = left[1] if left else wishes.plain(LEADS.sub("", said))
                self.chatting = False  # What answers that is no talk.
                self.both(said, self.split(said) or [said], hush)
                if left or not self.calm(hush) or not sounded and (
                        self.music is not None and self.music.playing):
                    return
                self.chatting = True
            self.mind.put("off")
        finally:
            self.chatting = False

    def chats(self, said: str) -> bool:
        """Whether that is for Claude in a conversation, and not for the home."""
        words = " ".join(_spoken(said))
        return claude.goes_on(words) and (bool(claude.TALKS.fullmatch(words)) or (
            self.known_here(said) is None and not self.introduces(said)))

    def introduces(self, said: str) -> bool:
        """«Меня зовут Маша»: that is for nobody else."""
        return self.people is not None and self.people.wish(said) is not None

    def goes_on_talking(self, said: str) -> bool:
        """Whether that goes on with a conversation that has just broken off, if the home does not
        know it."""
        return (self.claude is not None and not self.late
                and time.monotonic() - self.talked < TALKS_S
                and claude.goes_on(" ".join(_spoken(said))) and not self.introduces(said)
                and station_commands.understood(said) is None)

    @property
    def further(self) -> bool:
        """Whether anybody is asked what the hub cannot answer."""
        return self.refers or any(each is not None for each in (
            self.book, self.router, self.claude, self.night))

    @property
    def asleep(self) -> bool:
        """At night, or while nobody wants to be disturbed here, whatever is no order is met with
        silence."""
        return self.late or self.undisturbed

    @property
    def undisturbed(self) -> bool:
        return self.peace.until > 0

    @property
    def late(self) -> bool:
        """Whether it is night."""
        if self.night is None:
            return False
        start, end = self.night
        return (datetime.now().hour - start) % 24 < (end - start) % 24

    def meant(self, request: str, hush: threading.Event) -> list[str] | None:
        """The home's own commands for what somebody wants who says it in other words: these very
        words if it is Alice's, none at all if nobody needs an answer, None if it is no command."""
        words, name, night = " ".join(_spoken(request)), "", self.asleep
        if self.router is not None:
            name, sure = self.router.meant(words)
            if sure < router.SURE:
                name = ""
            order = (words if name == "alice" and not night
                     else router.phrase(name, words, datetime.now(), self.router.seen))
            if order:
                self.log("understood", sure=round(sure, 2))
                return [order]
        orders = None
        if self.claude is not None and not (night and name in router.QUESTIONS):
            orders = self.claude.meant(self.station_id, request, hush, name == "think", not night)
            if orders == [request]:
                return [words]
        if night and orders is None:  # Not a word, unless it is an order for Alice.
            if claude.hers(words):
                return [words]
            self.log("keeps silent", why="night")
            return []
        return orders

    def refer(self, request: str, regret: str, hush: threading.Event,
              unknown: bool = False) -> None:
        """As `_refer`, but whatever fails in there is no silence. Of what was said without her
        name nobody else hears."""
        if threading.current_thread() is self.nameless:
            self.mind.put("off")
            return
        regret = SORRY if TECHNICAL.match(regret) else regret
        try:
            self._refer(request, regret, hush, unknown)
        except Exception as error:
            self.log("fault", error=type(error).__name__)
            if not hush.is_set():
                self.say(regret, hush)

    def _refer(self, request: str, regret: str, hush: threading.Event, unknown: bool) -> None:
        """What the encyclopedia here does not know may be a command in other words, or a question
        for Claude, if the hub did not know it (`unknown`). What is left is asked of the station's
        own Alice, whom nobody hears: the words of either are said here. If they are a question,
        the reply is asked in the same way."""
        if about := self.cooked(request) if unknown else "":
            request = about
        elif work := self.at_home(request):
            self.attune(work, hush)
            return
        known = None if about else self.looked_up(request)
        if unknown and not known and not about and self.passes_over(request, hush):
            return
        if self.claude and unknown and not known and self.goes_on_talking(request):
            self.chat(self.claude, request, hush)
            return
        orders = self.meant(request, hush) if unknown and not known and not about else None
        # Commands, or nothing to do. The hub has just refused these very words, if it is they.
        if orders is not None and orders != [" ".join(_spoken(request))]:
            if not orders:
                self.mind.put("off")
                return
            self.free.wait(1)  # The sound of its regret has to end first: it would mix with
            if not hush.is_set():  # the answer to these.
                self.previous = " и ".join(
                    each for each in orders if not isinstance(each, claude.Said)), time.monotonic()
                self.both(self.previous[0], orders, hush)
            return
        other = self.claude if unknown and orders is None else None
        if known or not (self.refers or other):
            self.log("looked up", known=bool(known))
            self.say(known or regret, hush)
            return
        with self.referring:
            for more in range(TURNS, -1, -1):
                if hush.is_set():
                    return  # Somebody has called or silenced her since.
                self.mind.put("on")
                self.hold(True)  # That silences her, too: not what she is asked now.
                words = queue.SimpleQueue[str]()
                asking = threading.Thread(
                    target=self.consult, args=(request, regret, hush, words), daemon=True)
                told = other.answer(self.station_id, request, hush) if other else None
                if told is None:
                    other = None  # She may ask something, too.
                    if self.refers:
                        asking.start()
                    told = words.get() if self.refers else regret
                text, reply = told if isinstance(told, str) else "", None
                if more and text.endswith("?"):
                    reply = None if hush.is_set() else self.ask(text)
                elif sign := self.signs.get(signs.sign(request, text)):
                    self.confirm(sign, hush)
                elif not hush.is_set():
                    self.say(told, hush)
                if asking.ident is not None:
                    asking.join()
                if reply is None:
                    return
                # Elsewhere than on a Mini 1 Alice is told that, too: it may end a game of hers.
                if not reply[0] or self.model == station_commands.MINI1 and (
                        station_commands.understood(reply[0]) == ("stop", None)):
                    self.mind.put("off")
                    return
                request, hush = reply[0], self.hush

    def cooked(self, said: str) -> str:
        """A question of whoever cooks here, with the dish that it is about."""
        if self.recipes is None or self.claude is None or self.asleep:
            return ""
        return self.recipes.about(" ".join(_spoken(said)), self)

    def at_home(self, request: str) -> music.Work | None:
        """What the hub has no name for: a mode of the ring, or something to be played."""
        return self.shown(request) or (
            self.music.bare(" ".join(_spoken(request))) if self.music is not None else None)

    def passes_over(self, request: str, hush: threading.Event) -> bool:
        """Whether the home knows this without what was only told beside it, and deals with that."""
        asks, (said, after) = wishes.plain(remarks.without(" ".join(_spoken(request)))), self.worded
        if not asks and wishes.plain(LEADS.sub("", said)) == request:  # «Нет, на пять, хватит».
            asks = self.goes_on(said, follows.beside, after)
        if not asks:
            return False
        self.free.wait(1)  # The sound of the hub's regret has to end first.
        if hush.is_set():
            return True
        self.previous = after[0]  # Not these words, which nobody knew.
        self.remember(asks)
        self.mind.put("on")
        if two := later.parts(asks):
            self.both(asks, two, hush, True)
            return True
        work = self.own(asks)
        if work is None:
            if self.hub and self.through(asks) != "":
                return True
            if (plays := self.at_home(asks)) is None:
                return False
            work = partial(self.attune, plays, hush)
        if work.func == self.refer:
            return False  # Whoever knows more than the home shall hear all of it.
        work()
        return True

    def consult(self, request: str, regret: str, hush: threading.Event,
                words: queue.SimpleQueue[str]) -> bool:
        """Alice answers this unheard. Her words are given back as soon as all of them are known,
        and she ends: nobody needs to wait until she has said them. False if she was not asked."""
        text, here = regret, self.model == station_commands.MINI1
        only = here and isinstance(self.hub, _Nobody)  # The relay is the hub's.
        order = station_commands.understood(request)
        ends = order in {("stop", None), ("pause", None)}
        music = not ends and bool(order or SLEEPS.search(" ".join(_spoken(request))))

        def asked(request: str, seconds: float, *, twice: bool = False,
                  typed: bool = False) -> answers.Answer:
            answer, began = answers.Answer(journal), time.monotonic()
            self.log("asked alice", typed=typed, **station_commands.ask(
                self.controller, self.station_id, request, "" if typed else self.relay))
            # What has not reached a Mini 1 yet cannot be ended there.
            if answer.wait(lambda: answer.arrived or answer.refused,
                           seconds if here else ARRIVES_S) and not answer.refused:
                answer.wait(lambda: answer.told() or answer.lost or hush.is_set() and bool(
                    answer.names or not (here or music)), seconds)
            self.log("alice answered" if answer.told() else "no answer from alice",
                     does=answer.names, hidden=answer.hidden, refused=answer.refused,
                     lost=answer.lost,
                     after_s=round(time.monotonic() - began, 1))
            if twice or not answer.refused:
                return answer
            self.closing.wait(0.1)  # The new link is there, and Home Assistant knows it soon.
            return asked(request, seconds, twice=True)

        def end() -> None:
            try:
                station_commands.interrupt(self.controller, self.station_id, self.relay, sure=True,
                                           music=answer.music or not answer.names)
            except Exception as error:
                self.log("alice not interrupted", error=_reason(error))

        try:
            self.dye(ALONE_S)
            with self.wants(), self.voice.alone(ALONE_S) as journal:
                if music:
                    self.mind.until = 0.0  # The light stays, but it must play for that.
                    self.hold(False)
                written = None
                if only or here and WRITTEN.search(" ".join(_spoken(request))):
                    with contextlib.suppress(SafetyError):  # It is too long, or no client is here.
                        written = asked(request, ALICE_S, typed=True)
                # Only what has been answered, but without a word, may be asked once more.
                answer = written if written and (
                    only or not written.names or written.text or written.plays or hush.is_set()
                ) else asked(request, ALICE_S)
                if answer.hidden and not (music or hush.is_set()) and answer.over(end):
                    answer = asked(REPEAT, REPEATS_S)  # That is in the log as a whole.
                    text = answer.text or regret
                elif answer.told():
                    text = "" if answer.plays else answer.text or (
                        signs.DONE if answer.whole and answers.WORDS in answer.names else "")
                else:
                    text = regret and (NOBODY if internet.there() else internet.LOST)
                if not answer.plays:
                    words.put(text)
                # Elsewhere she ends with «стоп», and so would the music. But that is what she was
                # told if she is to end anyway.
                if not answer.over(None if ends and not answer.names
                                   or answer.names and music and not here else end):
                    self.log("alice may be heard")
                if music and text and not hush.is_set():  # It makes way for these words again.
                    self.mind.put("on")
                    self.hold(True)
            plays = answer.plays and not ends
            self.dye(0.0 if plays else AFTER_S)  # What plays has a light of its own.
            if plays:
                self.mind.until = 0.0
                if self.music is not None:
                    self.music.forget()  # Hers has taken its place.
                self.hold(False, ends=True)
        except answers.Called:
            self.log("alice is called")
            self.dye(0.0)
            self.silence()
            text = ""
        except Exception as error:
            self.log("alice not asked", error=_reason(error))
            self.dye(0.0)
            words.put(text)
            return False
        words.put(text)
        return True

    def dye(self, seconds: float) -> None:
        """For so long what Alice draws by herself has the colour of «Вега»."""
        if self.lights is not None:
            self.lights.wish(vl.HERS, "on", seconds)

    def attend(self, hub: Hub) -> None:
        """In every pause the home's recognizer writes down what was said so far. A command as
        short as «пауза» is then carried out at once. Anything else is the hub's when it is over,
        and its words are known by then."""
        last, now, word = self.words
        if (not self.name + ECHO <= last <= now - PAUSE <= self.fed - PAUSE
                or self.command is not None and not self.command.done()):
            return  # Nothing was said yet, or something is.
        said = None
        if self.command is not None:
            with contextlib.suppress(Exception):  # The hub will not know it either, then.
                said = self.asks(self.command)
        still = self.murmurs(self.fed - PAUSE // 2)
        # The small one places the same word a little later at times: that is nothing new.
        if last > self.asked - SECOND // 10 and _spoken(said or "")[-1:] != [word]:
            if not still or now - last >= OVER:  # Else that word is not over yet.
                self.inquire(said)
            return
        order = said and not self.replying and (
            station_commands.understood(said) is not None or self.introduces(said))
        if not (order or still) and now - last < OPEN + PAUSE and self.murmurs(self.asked):
            self.inquire(said)  # The last word went on: «отмени та» was «отмени таймер».
            return
        if said == "":
            return  # It was noise after all.
        self.said = True
        more = self.murmurs(self.fed - PAUSE)
        if said and order:
            if now - last < OPEN + PAUSE and QUICK.get(" ".join(_spoken(said))) != "stop":
                if more and now - last < OPEN:
                    return
                if self.murmurs(max(self.asked, last + _lasts(word))):  # «Сделай тише везде».
                    self.inquire(said)
                    return
            if self.enough(take=True):
                self.do(hub, said)
        elif now - last >= (OPEN + OVER * bool(said and HESITATES.search(said)) if self.chatting
                            else OPEN if more or self.dictates or said and GOES_ON.search(said)
                            else OVER):
            if (said is None or said != self.before) and (  # Of the last word it may have half.
                    self.loud(2, self.fed - PAUSE, self.fed)
                    or said and (self.halved or GOES_ON.search(said))):
                if said is not None:  # Whoever goes on is as loud, and so is a television.
                    self.inquire(said)
                return
            self.asked = self.fed  # Nothing was said since.
            self.end_phrase()

    def inquire(self, before: str | None) -> None:
        """The home's recognizer is to write down all that was said so far."""
        self.asked, self.before = self.fed, before
        self.halved = self.murmurs(self.fed - PAUSE // 2)
        self.command = self.asker.submit(written, self.recognized, bytes(self.whole))
        self.command.add_done_callback(self.foresee)

    def foresee(self, command: Future[str]) -> None:
        """An answer from Claude takes longer than what is left of this pause. If this is a question
        for sure, it is begun now, and in vain if somebody goes on. Not what is known at home, nor
        what replies to her: that may be a name or a reminder, unless they talk."""
        if (None in (self.claude, self.router) or self.asleep and not self.chatting
                or self.replying and not self.chatting or command.exception()):
            return
        assert self.claude and self.router
        if not (said := _written(self.asks(command))):
            return
        work = self.known_here(said)
        if self.chats(said) if self.chatting else work is not None and work.func == self.chat:
            self.claude.begin(self.station_id, said, talks=True)
        elif work is None and not self.chatting:
            if about := self.cooked(said):
                self.claude.begin(self.station_id, about)
                return
            name, sure = self.router.meant(said)
            talks = self.goes_on_talking(said)
            if (talks or sure >= router.SURE and name in router.QUESTIONS) and not (
                    later.parts(said) or self.looked_up(said)):
                self.claude.begin(self.station_id, said, name == "think" and not talks,
                                  talks=talks)

    def looked_up(self, said: str) -> str | None:
        """What the encyclopedia here has to say to that, unless Claude knows more of it."""
        try:
            return encyclopedia.answer(
                self.book, " ".join(_spoken(said)), datetime.now(),
                sure=self.claude is not None and not self.claude.lost) if self.book else None
        except sqlite3.Error as error:
            self.log("fault", error=type(error).__name__)
            return None

    def asks(self, command: Future[str]) -> str:
        """What was said after her name. The rest of that alone, like «да», asks for nothing. What
        answers her question without her name stays as it is."""
        said = ECHOED.sub("", command.result())
        self.hailed = not SPELLED.isdisjoint(_spoken(command.result())[:1])
        if not self.called:
            return "" if self.theirs else said
        self.worded = said, (self.previous, self.uttered)
        said = self.goes_on(said) or wishes.plain(LEADS.sub("", said))
        return "" if station_commands._EMPTY.issuperset(_spoken(said)) else said

    def goes_on(self, said: str, way: Callable[..., str] = follows.known,
                after: tuple[tuple[str, float], tuple[str, float]] | None = None) -> str:
        """What that means after the last phrase, "" if it is a request of its own."""
        (before, asked), (answer, told) = after or (self.previous, self.uttered)
        between, since = self.nudged
        if time.monotonic() - max(asked, since) >= FOLLOWS_S:
            return ""
        return (since > asked and way(between, said, "", self.book)) or way(
            before, said, answer if told > asked else "", self.book)

    def write_down(self) -> None:
        """The words of a phrase that is over: mostly they were asked for in its last pause."""
        self.mind.put("on")
        command, whole = self.command, bytes(self.whole)
        if self.replying and command is None and not self.stands_out(self.name, self.fed):
            with contextlib.suppress(InvalidStateError):
                self.text.set_result("")  # The recognizer has words for the noise of a room, too.
            return
        if (command is None or self.words[0] > self.asked - SECOND // 10
                or self.fed - self.asked > SECOND * 3 // 2):
            command = self.asker.submit(written, self.recognized, whole)
        command.add_done_callback(partial(
            self.settle, self.text, None if self.replying else self.hub, whole))

    def settle(self, text: Future[str], hub: Hub | None, whole: bytes,
               command: Future[str]) -> None:
        """What this program does about a phrase by itself the hub never hears of: it would set a
        timer, too. A recognizer that fails is asked once more, and has heard nothing if it fails
        again; nor is the last sound of her name a word."""
        if command.exception() and whole:
            self.asker.submit(written, self.recognized, whole).add_done_callback(
                partial(self.settle, text, hub, b""))
            return
        said = "" if command.exception() else self.asks(command)
        if said and hub is not None and self.text is text and not text.done():
            self.taken = True
            try:
                if self.do(hub, said):
                    return
            except Exception as error:  # The hub may still know what to do.
                self.log("fault", error=type(error).__name__)
            self.taken, self.handed = False, _written(said)
        if said and hub is None and self.replying:  # It may be a name, or a message for somebody.
            self.reply, said = _written(said), ANSWERED
        with contextlib.suppress(InvalidStateError):
            text.set_result(_written(said))

    def obey(self, order: str, level: int | None) -> None:
        """A command to the station, which carries it out as if it had heard it itself."""
        if self.music is not None and self.music.means(order):
            self.attune(partial(self.music.obey, order), self.hush)
            return
        ends = order in {"pause", "stop"}
        hers = (self.refers and order in station_commands.WORDS
                and self.model != station_commands.MINI1)  # There she says nothing to these.
        if hers and not ends:
            self.refer(station_commands.WORDS[order], "Не получилось.", self.hush)
            return
        self.mind.put("off")  # The ring is Quasar's, which shows the new volume there.
        if hers:
            words, hush = queue.SimpleQueue[str](), self.hush
            with self.holding:
                told = self.consult(station_commands.WORDS[order], "", hush, words)
                if told:
                    self.hold(False, ends=True)
            if told:
                self.say(words.get(), hush)  # At the end of a game she has a last word.
                return
        if order in station_commands.WORDS:
            with self.holding:
                if not ends:
                    self.hold(False)
                try:
                    self.log("told", order=order, **station_commands.say(
                        self.controller, self.station_id, order, self.relay))
                except Exception as error:
                    self.log("not told", order=order, error=_reason(error))
                self.hold(False, ends=ends)
        elif order == "mute":
            self.muted = self.turn(0, word=order) or self.muted
        else:
            if order == "unmute":
                self.turn(self.muted or HEARD_LEVEL, least=True, word=order)
            elif order != "level" and level and (now := self.voice.level) is not None:
                now = loudness.level(self.model, now)
                self.turn(min(now + level, 10) if order == "louder" else
                          max(now - level, min(now, 1)))  # Still to be heard.
            else:
                self.turn(level if order == "level" and level is not None else order)
            self.muted = None

    def turn(self, level: str | float, *, least: bool = False, word: str = "") -> float | None:
        """Changes the station's volume. The level before, None if that is not known."""
        try:
            with self.turning:
                if isinstance(level, str):
                    level = self.voice.beside(level)
                result = station_commands.volume(self.controller, self.station_id, level,
                                                 self.relay, least=least, word=word)
                self.voice.touched()
            self.log("volume", **result)
            return result.get("before")
        except Exception as error:
            self.log("volume not changed", error=_reason(error))
            return None

    @contextlib.contextmanager
    def attentive(self) -> Iterator[None]:
        """When something is about to ring: the light waits, and the microphone hears «стоп»
        without a hub, too. One that the hub has muted stays closed."""
        self.bell.put("ready")
        if self.hub is None and not self.closing.is_set():
            self.idle.clear()
        try:
            yield
        finally:
            self.rung = set()  # One that comes every day is new on the next one.
            self.bell.put("away")
            if self.hub is None:
                self.idle.set()

    def say(self, text: str | Iterator[str], hush: threading.Event,
            picture: vl.Picture | None = None) -> None:
        """An answer of this program's own, or its sentences as they are being written."""
        if self.lights is not None:
            picture = self.lights.news() or picture
        try:
            if text:
                self.utter(text, hush, picture=picture)
                return
        except (OSError, ValueError, KeyError):
            self.log("no voice")
        self.mind.put("off")

    def tell(self, text: str | Iterator[str], hush: threading.Event | None = None,
             loud: Callable[[str, int], int] | None = None) -> bool | None:
        """The same. Whether it was spoken, None if some of it may have been."""
        answer = self.utter(text, hush or self.hush, loud)
        return False if answer is None else answer.over.result()

    def utter(self, text: str | Iterator[str], hush: threading.Event,
              loud: Callable[[str, int], int] | None = None,
              picture: vl.Picture | None = None) -> Answer | None:
        """In turn with everything else that is said here."""
        answer, script, told = None, set[str](), ""
        try:
            for part in (text,) if isinstance(text, str) else text:
                script, told = script | _words(part), f"{told} {part}".strip()
                self.uttered = told, time.monotonic()
                for rate, pcm in self.synthesized(part):
                    if answer is None:
                        answer = Answer(rate, hush, loud, picture or vl.face(part))
                        self.speech.put(answer)
                    self.script = script
                    answer.add(pcm)
                if hush.is_set():
                    break
        finally:
            if answer is not None:
                answer.end()
        return answer

    def acquaint(self, people: owners.Owners, wish: str, name: str, pcm: bytes,
                 hush: threading.Event) -> None:
        """Whose voice this is, or a conversation that teaches her a new one."""
        try:
            self.say(people.answer(wish, name, pcm, self.ask, self.model), hush)
        except Exception as error:
            self.log("not acquainted", error=type(error).__name__)
            self.mind.put("off")

    def confirm(self, sign: tuple[int, bytes], hush: threading.Event) -> None:
        """That an order was carried out."""
        answer = Answer(sign[0], hush, sign=True)
        answer.add(sign[1])
        answer.end()
        self.speech.put(answer)

    def make_way(self) -> None:
        """What rings waits for the end of a few words of hers, but not for that of a tale."""
        late = time.monotonic() + WORDS_S
        while self.talking.is_set() and time.monotonic() < late:
            self.closing.wait(0.05)
        if self.talking.is_set():
            self.silence()

    def visitor(self, peer: _Connection, level: int) -> None:
        """Somebody is at the door. That rings at this level of 1 to 10, whatever the station's own
        volume is, and leaves that alone; music pauses until a second later. If it surely has not
        sounded the connection ends."""
        if type(level) is not int or not 1 <= level <= 10:
            raise ValueError
        rate, pcm = self.signs["door"]
        self.make_way()
        answer = Answer(rate, self.hush, lambda model, _: loudness.SCALE[model][level * 2],
                        sign=True, ring=True)
        answer.add(pcm)
        answer.end()
        self.door = answer
        self.welcome(True)
        self.mouth.put("on")  # The music does not wait for the first sound.
        self.speech.put(answer)
        rang = answer.over.result() is not False
        if rang:
            peer.send("played")
            self.closing.wait(DOOR_S)
        if self.door is answer:  # Else somebody has rung again.
            self.door = None
            self.welcome(False)
            self.stirred.set()
        if not rang:
            raise OSError

    def counted(self, wish: str, everywhere: bool, hush: threading.Event) -> str:
        """«Начни обратный отсчёт»: now, or at the end of the year."""
        stations = [each for each in self.home.values() if (
            each is self or wish != countdown.NOW or not each.peace.until)] if (
                everywhere and self.home) else [self]
        if wish == countdown.NOW:
            ready = time.time() + countdown.READY_S
            self.utter(countdown.READY, hush)
            made = self.numbers(countdown.GO)
            at = max(ready, time.time()) + countdown.SOON_S + len(countdown.COUNT)
            with ThreadPoolExecutor(len(stations)) as pool:
                list(pool.map(lambda each: each.count(
                    at, countdown.GO, hush if each is self else each.hush, made=made), stations))
            return ""
        kept = [each.reminders.counts(wish == countdown.YEAR) for each in stations]
        return (countdown.UNSAVED if not all(kept) else
                countdown.SET if wish == countdown.YEAR else countdown.NONE)

    def numbers(self, then: str) -> tuple[int, list[bytes]]:
        """The rate and the sound of each number and of what is said after them."""
        made = [list(self.synthesized(word)) for word in (*countdown.COUNT, then)]
        return made[0][0][0], [b"".join(pcm for _, pcm in word) for word in made]

    def count(self, until: float, then: str, hush: threading.Event,
              loud: Callable[[str, int], int] | None = None,
              made: tuple[int, list[bytes]] | None = None) -> bool | None:
        """The last ten seconds before that time, a number in each, and these words at it in the
        light of the doorbell. Whether that was spoken, None if some of it may have been."""
        rate, sounds = made or self.numbers(then)
        left = until - time.time()  # What is over already is not said any more.
        over = min(max(math.ceil(len(countdown.COUNT) - left), 0), len(countdown.COUNT))
        if hush.wait(max(left - len(countdown.COUNT) + over, 0)):
            return False
        answer = Answer(rate, hush, loud)
        answer.add(b"".join(each[:rate * 2].ljust(rate * 2, b"\0") for each in sounds[over:-1])
                   + sounds[-1])
        answer.end()
        self.speech.put(answer)
        if not hush.wait(max(until - time.time(), 0)):
            self.welcome(True)
        told = answer.over.result()
        self.welcome(False)
        self.stirred.set()
        return told

    def welcome(self, on: bool) -> None:
        """The light of the doorbell. A Mini 1 shows its sound in the same colour."""
        if self.lights is not None:
            self.lights.wish(vl.DOOR, "on" if on else "off", CHIME_S)
        elif self.model == station_commands.MINI1:
            blue, green, red = vl.GOLD
            self.voice.glow(bytes(round(255 * part) for part in (
                blue, modes.GREEN * green, red)) * 6 if on else b"")

    def ask(self, text: str | Iterator[str], leisure: int = 1, *,
            dictates: bool = False) -> tuple[str, bytes] | None:
        """Says this and listens, without her name: the words of the reply and their sound. None
        if somebody called or silenced her meanwhile, or wants something else of her («Вега,
        который час?»), or no microphone is open here. In a talk or a game (`leisure`) that is for
        whoever has asked."""
        hush = self.hush
        with self.floor:
            self.awaits = True
            try:
                if text and not self.tell(text, hush):
                    return None
                self.closing.wait(TAIL_S)
                if hush.is_set():
                    return None
                self.replies = replies = queue.SimpleQueue[tuple[str, bytes]]()
                self.leisure, self.dictates = leisure, dictates
                self.prompted, late = "asr", time.monotonic() + PHRASE_S + 10
                while not (hush.is_set() or self.closing.is_set() or self.idle.is_set()
                           or time.monotonic() > late):
                    if (self.brought and self.chatting and not self.yields
                            and not (self.spoken or self.said) and replies.empty()):
                        self.make_room()
                        self.replies = replies = queue.SimpleQueue()
                        self.prompted, late = "asr", time.monotonic() + PHRASE_S + 10
                        continue
                    with contextlib.suppress(queue.Empty):
                        reply = replies.get(timeout=0.2)
                        if not (self.alarms.ringing
                                and alarms.STOP.search(" ".join(_spoken(reply[0])))):
                            if self.hailed and leisure == 1 and follows.no_reply(
                                    "" if dictates else self.previous[0], reply[0]):
                                self.rather = reply
                                return None
                            return reply
                        self.alarms.hush("stopped by a phrase")  # It was for what rings.
                        hush, self.prompted = self.hush, "asr"
                return None
            finally:
                self.replies, self.prompted, self.dictates = None, "", False
                self.awaits = False

    def make_room(self) -> None:
        """Nobody says anything in this conversation just now: until what other rooms have brought
        is told she does not listen, and somebody else has the floor."""
        self.replies, self.prompted = None, ""
        if self.enough() and self.hub is not None:
            self.hub.send("run-pipeline", NOTHING)
        self.yields = True
        self.floor.release()
        try:
            while self.brought and not self.closing.wait(0.05):
                pass
        finally:
            self.floor.acquire()
            self.yields = False
        self.closing.wait(TAIL_S)

    def ring(self, seconds: float | None) -> None:
        """Once, or on and on if the alarm plays something. One that has rung for so long gets
        louder and louder, a timer is loud."""
        def told(note: str) -> None:
            if note == "playing":  # Something else sounded before, or the last one was cut.
                self.bell.put("on")
            elif note == "pressed" or note == "hushed" and not self.says(
                    self.plays(), "стоп", "хватит", "пауза"):
                self.alarms.hush("stopped")
                self.pressed(note)

        ringing = self.alarms.ringing
        new, self.rung = ringing - self.rung, ringing
        if new:  # Something has just come due.
            self.make_way()
            self.waking = None
            self.waking = self.chosen()
        self.bell.put("on")  # It takes as long as the sound to begin.
        began = time.monotonic()
        if seconds is not None and self.waking and not self.alarms.busy() and (
                self.wake(*self.waking, seconds, told)):
            return
        rate, pcm = self.chime
        result = self.voice.play(
            rate, [pcm], self.hush, told, ring=True,
            loud=loudness.least if seconds is None else partial(
                loudness.rising, seconds + time.monotonic() - began, self.alarms.loudest))
        self.log("rang", **result)
        if not result.get("playback_completed"):  # Her name was called: the ring is hers now.
            self.bell.put("off")

    def chosen(self) -> tuple[list[music.Item], int] | None:
        """What the alarm plays that has just come due, nothing if that is not there any more."""
        sound = self.alarms.wakes
        if sound is None or self.music is None or not (
                choice := self.music.wakes(sound[0], True)):
            return None
        self.music.forget()  # Nor does the button bring back what somebody fell asleep with.
        return choice[1:]

    def wake(self, items: list[music.Item], at: int, seconds: float,
             told: Callable[[str], None]) -> bool:
        """The alarm plays this, until something else needs the voice. False if it is not, or no
        longer, heard: then the alarm rings, for it must never be silent."""
        hush, began, heard = self.hush, time.monotonic(), list[float]()

        def noted(note: str) -> None:
            if note == "playing":
                heard.append(time.monotonic())
            told(note)

        try:
            if (feed := music.begun(items[at], hush)) is not None:
                self.stream = share = music.Share(feed, hush, lambda: heard[0] if heard else None)
                try:
                    result = self.voice.play(
                        decoder.RATE, self.rising(share, seconds, hush), hush, noted, ring=True,
                        loud=partial(loudness.rising, alarms.RING_S, self.alarms.loudest))
                finally:
                    self.stream, self.streamed = None, time.monotonic()
                    self.risen = seconds + self.streamed - began
                    share.close()
                self.log("rang", music=True, **result)
                if not result.get("playback_completed", True):  # As below.
                    self.bell.put("off")
                    return bool(heard) or hush.is_set()
                if result["outcome"] == "applied" and items[at].whole and not share.broke:
                    self.waking = items, (at + 1) % len(items)
                    return True
        except Exception as error:
            self.log("no music", error=_reason(error))
        if hush.is_set():
            return True
        self.waking = None  # What has failed once is not waited for again.
        return False

    def rising(self, share: music.Share, seconds: float, hush: threading.Event) -> Iterator[bytes]:
        """As loud as an alarm that has rung for so long and rings on. It is cut off if the voice is
        wanted for something else, and ends if it is silent itself."""
        loudest = self.voice.within(partial(
            loudness.rising, alarms.RING_S, self.alarms.loudest))
        began, still = time.monotonic(), 0
        for number, piece in enumerate(share):
            if (self.wanted or not self.speech.empty() or self.closing.is_set()
                    or self.alarms.ringing != self.rung
                    or seconds + time.monotonic() - began > alarms.RING_S):
                self.voice.cut(hush)
                return
            still = 0 if max(map(abs, array("h", piece))) > STILL else still + 1
            if still > STILL_S * 10:
                return
            if not number % 100:
                self.bell.put("on")  # Else the light would think that the ring has ended.
            yield piece if loudest is None else loudness.softer(
                piece, loudness.below(seconds + number / 10, self.model, loudest))

    @contextlib.contextmanager
    def wants(self) -> Iterator[None]:
        """Somebody waits for the voice, or has it: what an alarm plays makes way."""
        self.wanted.append(None)
        try:
            yield
        finally:
            self.wanted.pop()

    def wakes(self, words: str, sure: bool) -> alarms.Sound | str | None:
        """What an alarm can play by these words, as alarms.Alarms asks for it."""
        if self.music is None:
            return None
        if (choice := self.music.wakes(words, sure)) is None:
            some = self.music.library.possible()
            return (f"Такого у меня нет.{f' Могу разбудить под {some}.' * bool(some)}"
                    if sure else None)
        said, items, at = choice
        return (words if items[at].whole or items[at].kind else " ".join(_spoken(items[at].said)),
                " ".join(said.removeprefix("Включаю").strip(" :.").split()))

    def plays(self) -> bytes:
        """The last three seconds of what an alarm plays now."""
        return b"" if (stream := self.stream) is None else stream.lately(3)

    def says(self, pcm: bytes, *words: str) -> bool:
        """Whether what an alarm has just played says one of these, and nobody in the room."""
        try:
            heard = _spoken(self.quick(pcm)[0]) if len(pcm) >= SHORTEST else []
        except Exception as error:  # Then somebody in the room is believed.
            self.log("small recognizer failed", error=type(error).__name__)
            heard = []
        return any(_alike(word, each) for word in words for each in heard)

    def stay(self, items: list[music.Item], at: int) -> None:
        """«Оставь радио»: what has woken somebody goes on like any other music, as loud as it
        was."""
        loud = self.voice.within(partial(loudness.rising, self.risen, self.alarms.loudest))
        self.alarms.hush("kept")
        if self.music is not None:
            if loud is not None:
                self.turn(loudness.level(self.model, loud))
            self.music.begin(("", items, at))

    def overheard(self, seconds: float) -> str:
        """What was said so lately: nothing while the microphone is closed, and nothing that an
        alarm has played then."""
        pcm = b"" if time.monotonic() - self.streamed < seconds + 1 else bytes(
            self.recent[-round(seconds * wl.RATE) * 2:])
        plays = self.plays()  # The recognizer takes its time.
        said = _ends(self.recognized(pcm)) if pcm else ""
        stop = alarms.STOP.search(" ".join(_spoken(said)))
        return "" if stop and self.says(plays, *stop[0].split()) else said

    def listen(self) -> None:
        """The microphone while a hub wants it. Every opening is a fresh, inspected plan."""
        try:
            iop._permitted(self.controller, self.controller.station(self.station_id),
                           iop.STREAM_MODELS)
        except SafetyError as error:
            self.log("speaker only", error=str(error))
            return
        item, tries = ws.Stream(self.client), voice_player.Tries()
        while not self.closing.is_set():
            if self.idle.is_set():
                self.closing.wait(0.5)
                continue
            ended = None
            try:
                plan = ws.preview(self.controller, self.station_id, item)
                self.log("microphone open")
                result = ws.apply(self.controller, plan["plan_id"], plan["expected_sha256"],
                                  item, self.sink, stop=self.idle)
                ended = result.get("reason") or result.get("error_code")
                self.log("microphone closed", reason=ended)
            except Exception as error:
                self.log("microphone unavailable", error=_reason(error))
            self.end_phrase()
            self.light.put("away")
            self.recent.clear()
            self.close_detector()
            self.prompted = ""
            if ended != "stopped":  # Closed for the hub, which may already want it again.
                self.closing.wait(tries.again())

    def close_detector(self) -> None:
        if self.mww is not None:
            self.mww.close()
        self.mww, self.fed, self.fell, self.words = None, 0, 0, (0, 0, "")
        self.over = self.slip = -KEPT
        self.forget()
        self.claims.clear()

    def forget(self) -> None:
        """Whether that was her name matters no more."""
        self.known, self.naming, self.last = False, None, False
        self.proposed.clear()
        self.unasked()
        self.doubt()

    def doubt(self) -> None:
        """If the ring was lit for a guess, that was wrong."""
        if self.guessed:
            self.guessed = 0
            self.light.put("off")

    def unasked(self) -> None:
        """No recognizer is asked about it any more, and what one still says does not count."""
        self.looks.clear()
        self.glimpses.clear()
        self.seen.clear()

    def end_phrase(self) -> None:
        """It is over: the hub is to have its words."""
        hub = self.hub
        if self.enough():
            self.write_down()
            if hub is not None and not self.taken:
                hub.send("audio-stop")

    def surest(self, start: int, end: int) -> int:
        """Where the strongest claim from `start` on began: the detector may slip just before
        the name, and a command that begins with the name is not recognized as one."""
        claims = [claim for claim in self.claims if start <= claim[0] <= end]
        high, weak = max((sure for _, sure in claims), default=0), False
        for at, sure in claims:
            if sure * 4 < high:
                weak = True
            elif weak:
                start, weak = at, False
            if sure == high:
                break
        return start

    def glimpse(self, pcm: bytes, hint: str) -> float:
        """What the judge or the small recognizer adds to the proof that this is the name."""
        try:
            if self.judge:
                return self.judge(pcm)
            said = self.quick(pcm[-SECOND:], hint)[0]
            return _calls(said) if hint else any(map(ALIKE.fullmatch, _spoken(said)))
        except Exception as error:
            self.log("judge failed" if self.judge else "small recognizer failed",
                     error=type(error).__name__)
            return False

    def peek(self, *hints: str) -> None:
        """It is asked about the last sound, with each of these hints."""
        pcm = self.since(self.fed - JUDGED, self.fed)
        self.seen += [(hint, self.asker.submit(self.glimpse, pcm, hint)) for hint in hints]

    def look(self, *cuts: bytes) -> None:
        """Whether the home's recognizer hears it in one of these cuts of the last seconds. If too
        many were waiting, there may be nothing left of the sound."""
        self.naming = self.asker.submit(
            lambda: any(self.named(cut) for cut in cuts if len(cut) > LEAD))
        self.answered()

    @property
    def proof(self) -> float:
        """How much of her name the judge has seen by now, 1 being enough."""
        return sum(look.result() for hint, look in list(self.seen) if not hint and look.done())

    def answered(self) -> None:
        """If one of them does, the ring lights now: the sound that follows is kept, whenever
        the phrase begins."""
        proof = self.proof
        heard = sum(look.result() > 0 for hint, look in self.seen if hint and look.done())
        own = self.talking.is_set()  # She may have said something like it herself.
        if heard and not (self.guessed or proof >= 1):
            self.guessed = self.fed
            if not own:
                self.light.put("guess")
            self.peek("")
        if (proof >= 1 or heard * 2 > len(GLIMPSES) or heard and not own and self.sure()
                or proof >= LIKELY and self.nearer() or proof >= TWICE and self.again()):
            self.known, self.naming, self.last = True, None, False
        elif self.naming is None or not self.naming.done():
            return
        else:
            naming, self.naming = self.naming, None
            try:
                self.known = naming.result()
            except Exception:  # Whatever it answers, the microphone stays open.
                self.log("recognizer unavailable")
                self.looks.clear()  # The next name should not wait behind these.
                return
        if self.known:
            self.over = self.fed
            at, when, loud = self.call()
            for each in self.home.values():
                if each is not self and (there := each.shares(when)) is not None:
                    self.calls[each.station_id] = when, there
                    each.theirs = not each.called and there < loud
            self.calls[self.station_id] = when, loud
            if self.farther():
                return
            lit, self.guessed = self.guessed or self.fed, 0
            self.silence()
            self.light.put("on")
            if self.claude is not None:
                self.claude.prepare()
            self.lit, self.turns = lit, 0
            self.unasked()
            self.log("wake", loud=round(loud), proof=round(proof, 2), **{
                name: (at - self.proposed[-1]) * 1000 // SECOND
                for name, at in (("after_ms", self.fed), ("light_ms", lit))})
        elif self.last:
            self.refused += 1
            if proof >= LIKELY:
                self.missed.append(self.call()[1])
            if self.judge is None or self.guessed or proof >= SLIGHT:
                self.log("not confirmed", count=self.refused, lit=bool(self.guessed),
                         proof=round(proof, 4))

    def sure(self) -> bool:
        """Whether the detector is, too, about what it has proposed."""
        claims = [sure for at, sure in self.claims if at > self.proposed[0] - SECOND // 2]
        return any(sum(claims[at:at + 5]) >= SURE * 5 for at in range(len(claims)))

    def call(self) -> tuple[int, float, float]:
        """Where the name ended if this was it, when that was, and how loud she was called."""
        at = self.surest(self.proposed[0], self.fed)
        self.level = _called(self.memory(at - SECOND * 9 // 20, self.fed))
        loud = loudness.called(self.model, self.level)
        if self.talking.is_set() or self.alarms.ringing:
            loud += OWN_DB
        return at, time.monotonic() - (self.fed - at) / SECOND, loud

    def shares(self, when: float) -> float | None:
        """How loud the call at that moment was here, if this station listens to somebody: then it
        looks for no name itself. Whoever talks to her without it may talk for long, and what
        sounds there need not be the call."""
        at = self.fed - int((time.monotonic() - when) * SECOND) // 2 * 2
        if not self.asking or not self.called and self.judge is not None and all(
                self.judge(self.memory(at + after - JUDGED, at + after)) < LIKELY
                for after in JUDGES):
            return None
        return loudness.called(self.model, _called(self.memory(at - NAME, at + SECOND // 4)))

    def again(self) -> bool:
        """Whether she was likely called a moment before, too, and no station has answered."""
        _, at, _ = self.call()
        return any(JUDGED / SECOND <= at - then < TWICE_S and not any(
            when > then - ONCE_S for when, _ in list(self.calls.values()))
            for then in self.missed)

    def nearer(self) -> bool:
        """Whether another station is sure of a call that is louder here, and has not yet begun to
        listen to what follows it."""
        _, at, loud = self.call()
        return any(abs(then - at) < ONCE_S and louder < loud
                   and time.monotonic() - then < WAIT / SECOND
                   for station, (then, louder) in list(self.calls.items())
                   if station != self.station_id)

    @property
    def says_it(self) -> bool:
        """Whether she says her own name here, or has just done so."""
        return (self.talking.is_set() or time.monotonic() - self.ceased < SAID_S) and any(
            word.startswith("вег") for word in self.script)

    def farther(self) -> bool:
        """Of all stations that hear one call only the nearest answers, as stock Alice's do. And
        one that says «я Вега» in the next room calls nobody."""
        at, loud = self.calls[self.station_id]
        others = [each for each in self.home.values() if each is not self]
        relays = {each.station_id for each in others if each.linked}
        if not any(abs(then - at) < ONCE_S and louder > loud
                   or station in relays and 0 < at - then < RELAYS_S
                   for station, (then, louder) in list(self.calls.items())) and not any(
                each.says_it for each in others):
            return False
        self.forget()
        self.light.put("off")
        self.log("another station answers", loud=round(loud))
        return True

    def memory(self, start: int, end: int) -> bytes:
        """What sounded between these two moments of the detector's clock."""
        past = len(self.recent) - self.fed
        return bytes(self.recent[max(0, start + past):max(0, end + past)])

    def since(self, start: int, end: int) -> bytes:
        """The same without the last call: the detector may propose one name twice, and whoever
        hears it again takes it for another."""
        return self.memory(max(start, self.over), end)

    def loud(self, part: int, start: int, end: int) -> bool:
        """Whether something there was over that part of the name."""
        return self.level > 0 and sum(
            peak * part > self.level for peak in peaks(self.memory(start, end))) > 2

    def near(self, start: int, end: int) -> bool:
        """Whether whoever has called her may have said that."""
        return not self.level or self.loud(5, start, end)

    def murmurs(self, start: int) -> bool:
        """Whether something since then may be words that are said more quietly than her name. The
        small recognizer notices them late, or not at all."""
        return self.loud(3, start, self.fed) and self.stands_out(start, self.fed)

    def stands_out(self, start: int, end: int) -> bool:
        """Whether something there was more than the sound of the room itself. In an empty one that
        has come 1.9 dB over its hum, and replies from the next room 5 dB and more. What is passed
        on is to be said in this one."""
        return loudness.loudest(self.memory(start, end)) > max(
            2 * loudness.hum(self.recent), self.dictates * loudness.faint(self.model))

    def propose(self, at: int) -> None:
        """Her name may have been said there: it is to be looked at."""
        self.slip = -KEPT
        if self.known or self.asking:
            return
        self.proposed.append(at)
        self.glimpses += [at + after for after in (JUDGES if self.judge else GLIMPSES)]
        if not self.judge:
            self.looks += [at + after for after in LOOKS]
        self.name = self.proposed[0]

    def begin(self, hub: Hub, at: int, last: str = "tts", *, called: bool = True) -> None:
        """What sounds from there on is a phrase for the hub, whose last work on it this is."""
        self.name, self.called, self.prompted = at, called, ""
        self.phrase = self.recent[-(self.fed - at + LEAD):]
        self.whole, self.text = bytearray(self.phrase), Future()
        self.head = bytes(self.phrase[:LEAD])
        self.left_bytes, self.spoken = PHRASE_S * SECOND, False
        if not self.free.is_set():
            # Home Assistant 2026.12 cancels a run that still thinks only after the next has
            # begun, and then drops the sound of that one. So the next is one that has no input:
            # it only cancels, and is over with the error that it answers.
            hub.send("run-pipeline", NOTHING)
            self.free.wait(1)
        self.free.clear()
        self.given += 1
        self.replying = last == "asr"  # Then there is no command to be carried out at once.
        self.patience = self.leisure * REPLY if self.replying else QUIET
        self.command, self.asked, self.said, self.before = None, 0, False, None
        self.asking, self.taken, self.theirs = True, False, False
        self.request, self.dropped = "", False
        self.forget()
        if called:
            hub.send("detection", {"name": WORD})
        hub.send("run-pipeline", {"start_stage": "asr", "end_stage": last})

    def sink(self, pcm: bytes) -> None:
        """The microphone closes on any fault and says only that there was one."""
        try:
            self.heard(pcm)
        except Exception as error:
            self.log("fault", error=type(error).__name__)
            raise

    def heard(self, pcm: bytes) -> None:
        """A few milliseconds of the room: only what follows the name goes to the hub, or what
        replies to her."""
        if self.mww is None or (self.mww.audio_ms >= wl.ROTATE_MS
                                and not self.asking and not self.proposed):
            if self.mww is None:  # Any other wish here would put off the light's renewal.
                self.light.put("ready")
            self.close_detector()
            self.mww = self.detector()
        if not self.mww.alive():
            raise SafetyError("Wake detector exited")
        self.mww.feed(pcm)
        self.fed += len(pcm)
        self.recent += pcm
        del self.recent[:-KEPT]
        if (line := self.line) is not None and (said := line.heard(self, pcm)):
            self.asker.submit(self.caught, line, said)
        onward = self.onward
        if (self.known or self.asking or self.talking.is_set() or self.alarms.ringing
                or self.linked or not (
                onward or self.music is not None and self.music.playing)):
            self.apart.power.clear()
        else:
            if not self.apart.power:
                self.apart = loudness.Apart(self.since(self.fed - SECOND, self.fed - len(pcm)))
            if since := self.apart.heard(pcm, onward):
                self.part = self.fed
                talk = self.apart.others and self.idles - since / SECOND > LONE_S
                self.asker.submit(
                    written, self.recognized, bytes(self.recent[-since - SECOND // 5:])
                ).add_done_callback(partial(self.aside, self.fed - since, self.fed, talk))
        for event in self.mww.poll():
            if event[:2] == ("p", MODEL):
                self.claims.append((event[2] * SECOND // 1000, event[3]))
            elif event[:2] == ("wake", MODEL):
                self.slip = event[2] * SECOND // 1000
                self.still = loudness.silence(self.model, self.recent)
                if loudness.loudest(self.recent[-SECOND:]) > self.still:
                    self.propose(self.slip)
        # In silence the detector proposes the noise of the microphone, and then nothing for 0.7 s:
        # what begins to sound meanwhile may be the name.
        if (self.fed - self.slip < AFTER
                and loudness.loudest(self.recent[-SECOND // 10:]) > self.still):
            self.propose(self.fed)
        hub = self.hub
        if hub is None:  # A ring may listen now, but not for her name.
            self.forget()
            return
        if self.glimpses and self.fed >= self.glimpses[0]:
            self.glimpses = [at for at in self.glimpses if at > self.fed]
            self.peek(*([""] if self.judge else [HINT, ""] if self.guessed else [HINT]))
        self.answered()
        if self.known:
            self.farther()  # One that is nearer may know it a little later.
        if self.asking:
            self.phrase += pcm
            self.whole += pcm
        elif (self.naming is None and self.looks and self.fed >= self.looks[0]
                and self.fed - self.proposed[0] < WAIT):
            due = [at for at in self.looks if at <= self.fed]
            del self.looks[:len(due)]
            self.look(self.since(due[-1] - SECOND, self.fed))
        ended, self.ended = self.ended, ""
        if ended and self.proposed and not self.known:
            self.calls[self.station_id] = self.call()[1:]
            ended = "" if self.farther() else ended  # Else both rooms fall silent.
        if ended and (self.proposed or self.asking and not self.replying):
            self.silence()
            if not self.enough(take=True):
                self.light.put("off")
                self.clip = b""  # It came with her name, before the phrase.
            self.forget()
            self.do(hub, ended)
        if (self.naming is None and self.proposed
                and self.fed - self.proposed[-1 if self.known else 0] >= WAIT):
            first, end = self.proposed[0], self.proposed[-1] + WAIT
            if not (self.known or self.last):
                self.last = True
                cut = self.since(first - BEFORE, first + AFTER)
                self.look(*(() if self.judge else (cut, cut[AGAIN:])))
            if self.naming is None:
                self.last = False
                at = self.proposed.pop(0)
                if not self.proposed:
                    self.unasked()  # A slow recognizer was not asked all of them.
                    self.doubt()
                if self.known:
                    self.begin(hub, self.surest(at, end))
        elif not self.prompted:
            self.fell = self.fed
        elif not (self.asking or self.known or self.proposed):
            self.lit = self.fed  # Its beginning may have been taken for her name.
            self.begin(hub, max(self.fell, self.fed - KEPT + LEAD), self.prompted, called=False)
            self.light.put("on")
        if self.asking and len(self.phrase) >= CHUNK:
            # Sent as it is: quiet speech is recognized, and the hub has a gain of its own.
            for at in range(0, len(self.phrase), SECOND):
                hub.send("audio-chunk", SOUND, bytes(self.phrase[at:at + SECOND]))
            self.left_bytes -= len(self.phrase)
            self.phrase.clear()
            if self.left_bytes <= 0:
                self.end_phrase()
        if self.asking:
            self.attend(hub)
        if (self.asking and not (self.spoken or self.said)
                and (self.command is None or self.command.done())
                and self.fed - self.lit >= self.patience):
            after = self.name + SECOND // 5  # The name's own echo does not count.
            if (self.replying and self.fed - self.lit < (self.leisure + 1) * REPLY
                    and self.stands_out(self.fed - LAST, self.fed)):
                self.patience += LAST  # Cut off here, «нет» would be written down as «да».
            elif self.replying:
                self.end_phrase()  # The hub writes down what it did not notice, too.
            elif self.patience == QUIET and self.loud(5, after, self.fed):
                self.patience = NOISY
            elif (self.patience == NOISY and self.loud(3, after, self.fed)
                    and not self.loud(5, self.fed - LAST, self.fed)):
                self.end_phrase()  # A word that neither recognizer noticed.
            else:
                # Finished, the hub would answer the last sound of the name.
                hub.send("run-pipeline", NOTHING)
                self.enough()
                self.log("nothing said")


class Scribe(socketserver.ThreadingTCPServer):
    """The hub's speech-to-text service. What it hears from one of these stations is written down
    here before it has asked; the rest, like a phone's, goes to the home's recognizer."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], recognized: Callable[[bytes], str],
                 satellites: list[Satellite]) -> None:
        super().__init__(address, _Connection)
        self.recognized, self.satellites = recognized, satellites

    def received(self, peer: _Connection, kind: str, data: dict[str, Any],
                 payload: bytes) -> None:
        if kind == "describe":
            about = {"name": "vega", "installed": True, "version": None,
                     "description": "Phrases of the stations, and the home's own recognizer",
                     "attribution": {"name": "Alice MCP", "url": ""}}
            peer.send("info", {"asr": [{
                **about, "models": [{**about, "languages": ["ru"]}],
                "prefers_auto_gain_enabled": False, "prefers_noise_reduction_enabled": False}]})
        elif kind == "audio-chunk":
            unknown = len(peer.pcm) < LEAD
            peer.pcm += payload
            if len(peer.pcm) > 3 * PHRASE_S * SECOND:
                raise ValueError
            head = bytes(peer.pcm[:LEAD])
            if unknown and len(head) == LEAD and any(head):
                for device in self.satellites:
                    if device.head == head:
                        peer.known, device.head = True, b""
                        device.text.add_done_callback(
                            lambda text: peer.send("transcript", {"text": text.result()}))
        elif kind == "audio-stop" and not peer.known:
            said = ""
            with contextlib.suppress(Exception):
                said = written(self.recognized, bytes(peer.pcm))
            peer.send("transcript", {"text": said})

    def left(self, peer: _Connection) -> None:
        pass


def _calls(text: str) -> bool:
    return not SPELLED.isdisjoint(_spoken(text))


def _plain(text: str) -> str:
    """The command of the station in what the small recognizer wrote after her name, without the
    rest of that. It takes «включи» for «отключи», and «сто» may go on: the home's own decides."""
    for said in (ECHOED.sub("", text), re.sub(r"^\w{1,4} ", "", text)):
        order = station_commands.understood(said)
        if order is not None and order[0] != "stop" and "ключ" not in said:
            return said
    return ""


def _spoken(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def _lasts(word: str) -> int:
    """How long it takes to say that word, slowly."""
    return SECOND * (15 + 7 * len(word)) // 100


def _written(said: str) -> str:
    """As the hub gets it: it knows amounts of money only in digits."""
    return sums.money(" ".join(_spoken(said))) or said


def _words(text: str) -> set[str]:
    """What she says; 150 begins with «сто»."""
    return set(re.findall(r"\w+", re.sub(r"1(?=\d\d\b)", " сто ", text.casefold())))


def _alike(word: str, other: str) -> bool:
    return word[:3] == other[:3] or word[-3:] == other[-3:]


def _ends(said: str) -> str:
    """Whatever means «стоп», like «без звука», said to something that rings."""
    order = station_commands.understood(said)
    return "стоп" if order is not None and order[0] in {"stop", "mute"} else said


def _log(event: str, **fields: Any) -> None:
    """What is the same for all stations."""
    print(json.dumps({"event": event, **fields}), file=sys.stderr, flush=True)


def _reason(error: Exception) -> str:
    """Fixed texts only: never a private path or a transport error."""
    return str(error) if isinstance(error, SafetyError) else "failed; inspect locally"


def _chime(path: Path) -> tuple[int, bytes]:
    try:
        with wave.open(str(path)) as file:
            rate, pcm = file.getframerate(), file.readframes(10**6)
            if (file.getnchannels(), file.getsampwidth()) == (1, 2) and voice_player.playable(rate):
                return rate, pcm
    except (wave.Error, EOFError):
        pass
    raise SafetyError("The sounds must be WAV files, mono S16")


def _pair(text: str) -> tuple[str, int]:
    alias, _, port = text.partition("=")
    if not alias or not 1024 <= int(port) <= 65535:
        raise ValueError
    return alias, int(port)


def _station(text: str) -> tuple[str, int, str]:
    alias, _, rest = text.partition("=")
    port, _, room = rest.partition("=")
    return (*_pair(f"{alias}={port}"), room.lower())


def _hours(text: str) -> tuple[int, int]:
    start, end = map(int, text.split("-"))
    if start == end or not {start, end} <= {*range(24)}:
        raise ValueError
    return start, end


def _countries(text: str) -> list[str]:
    if not re.fullmatch(r"[A-Z]{2}(,[A-Z]{2})*", text):
        raise ValueError
    return text.split(",")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stations as Home Assistant voice satellites")
    parser.add_argument("stations", nargs="+", type=_station, metavar="ALIAS=PORT[=ROOM]",
                        help="Private station alias and the port Home Assistant connects to; with "
                             "the room, such as кухня, she passes messages on to it")
    parser.add_argument("--listen", default="localhost",
                        help="Address to listen on. Wyoming has no password: whoever reaches a "
                             "port can use its microphone, so keep Home Assistant on this host")
    parser.add_argument("--client", required=True, type=Path,
                        help="Pinned ARM IO-channel client")
    parser.add_argument("--player", required=True, type=Path,
                        help="Pinned ARM build of native/voice_player.c")
    parser.add_argument("--lights", type=Path,
                        help="Pinned ARM build of native/voice_lights.c: with it the ring, the "
                             "button and the display of a Mini 3 and a Mini 3 Pro show all that "
                             "stock Alice shows there")
    parser.add_argument("--mww", required=True, type=Path, help="Pinned x86 mww-detect build")
    parser.add_argument("--recognizer", required=True, metavar="URL",
                        help="The home's own /v1/audio/transcriptions: it confirms the name")
    parser.add_argument("--ear", required=True, type=Path, metavar="FOLDER",
                        help="A small Russian recognizer for sherpa-onnx: it hears «стоп» and the "
                             "like at once (docs/SMART_HOME.md)")
    parser.add_argument("--judge", type=Path, metavar="MODEL",
                        help="A larger model for the ONNX Runtime that was trained for the name "
                             "alone: with it no recognizer is asked about the name "
                             "(docs/MICRO_WAKE_WORD.md)")
    parser.add_argument("--voice", required=True, nargs="+", type=_pair, metavar="HOST=PORT",
                        help="The home's own Wyoming speech synthesis: it answers for alarms. "
                             "Each further one speaks only while those before it do not answer")
    parser.add_argument("--ring", required=True, type=Path, metavar="WAV",
                        help="What a timer or an alarm sounds like, mono S16: the station's own "
                             "sound (docs/SMART_HOME.md)")
    parser.add_argument("--signs", nargs=2, type=Path, metavar=("ON", "OFF"),
                        help="Two more such files, instead of «включаю» and «выключаю»: with them "
                             "an order to the home is confirmed by a sound, and a whispered one by "
                             "nothing")
    parser.add_argument("--doorbell", type=Path, metavar="WAV",
                        help="One more such file, for the door: Home Assistant asks for it at a "
                             "volume of its own (docs/SMART_HOME.md)")
    parser.add_argument("--scribe", required=True, type=int, metavar="PORT",
                        help="Port of a Wyoming speech-to-text service for Home Assistant's "
                             "pipeline: it knows what the stations hear before it is asked")
    parser.add_argument("--state", required=True, type=Path,
                        help="Private folder where timers and alarms outlive a restart")
    parser.add_argument("--owners", type=Path, metavar="MODEL",
                        help="A speaker model for sherpa-onnx: with it she gets to know the "
                             "voices of the home (docs/SMART_HOME.md)")
    parser.add_argument("--encyclopedia", type=Path, metavar="FILE",
                        help="Made by scripts/encyclopedia.py: what Home Assistant does not know "
                             "is looked up there, without the internet")
    parser.add_argument("--places", type=Path, metavar="FILE",
                        help="Made by scripts/places.py: the chemists, shops, cafés and the like "
                             "of a city; needs ALICE_HOME_POSITION")
    parser.add_argument("--printer", metavar="URL",
                        help="Moonraker of a 3D printer with Klipper, such as "
                             "http://localhost:7125: how far it is and when it is ready. It is "
                             "only asked, never told to do anything")
    parser.add_argument("--progress", type=Path, metavar="FILE",
                        help="Where other programs write how they are getting on with something "
                             "long (docs/SMART_HOME.md): what one can ask about then, and what "
                             "she says when it is done")
    parser.add_argument("--radio", type=_countries, metavar="COUNTRY[,COUNTRY]",
                        help="Internet radio without Yandex: the stations that radio-browser.info "
                             "knows in these countries, such as RU,RS; needs alice-mcp[music]")
    parser.add_argument("--music", type=Path, action="append", metavar="FOLDER",
                        help="The home's own music, asked for by its tags; may be given more than "
                             "once; needs alice-mcp[music]")
    parser.add_argument("--audius", action="store_true",
                        help="Songs of the usual kinds as a stream, without an account: those of "
                             "Audius, which learns what is played; needs alice-mcp[music]")
    parser.add_argument("--shows", type=Path, metavar="FOLDER",
                        help="Sounds of nature, lullabies, recorded tales and podcasts without "
                             "Yandex: all but the last are fetched into this folder once, 1.7 GB "
                             "(docs/SMART_HOME.md); needs alice-mcp[music]")
    parser.add_argument("--router", type=Path, metavar="FOLDER",
                        help="Made by scripts/router.py: a small model that knows the commands of "
                             "the home in other words, too, without the internet; needs "
                             "alice-mcp[voices]")
    parser.add_argument("--claude", metavar="URL",
                        help="What nobody at home understands is asked of Anthropic's Claude, "
                             "which is paid for by use: the words of such a request go there. "
                             "Fresh facts it gets from the SearXNG at this address, such as "
                             "http://localhost:8888/search or, with engines of your choice, "
                             "…/search?engines=yahoo,bing+news; needs ANTHROPIC_API_KEY and "
                             "alice-mcp[claude]")
    parser.add_argument("--night", type=_hours, metavar="FROM-TO",
                        help="The hours, such as 23-9, when whatever is neither an order nor "
                             "known at home is met with silence, and the lights are dim")
    parser.add_argument("--ask-alice", action="store_true",
                        help="What nobody at home understands is asked of the station's own Alice: "
                             "the words of such a request go to Yandex")
    parser.epilog = ("ALICE_HUB_COMMANDS is Home Assistant's webhook that passes the volume, "
                     "«пауза» and the like on to a Mini 3 or Mini 3 Pro (docs/SMART_HOME.md). "
                     "TELEGRAM_BOT_KEY is that of a bot for messages to and from the home, and "
                     "TELEGRAM_START the word that lets the first person write to it. "
                     "ALICE_HOME_POSITION=LATITUDE,LONGITUDE is where the home is, for --places")
    args = parser.parse_args(argv)
    inventory = os.environ.get("ALICE_MCP_INVENTORY")
    if not inventory or os.environ.get("ALICE_MCP_ALLOW_WRITES") != "1":
        parser.error("Set ALICE_MCP_INVENTORY privately and ALICE_MCP_ALLOW_WRITES=1")
    plays = args.radio or args.music or args.shows or args.audius
    if plays and importlib.util.find_spec("av") is None:
        parser.error("Radio, music and shows need alice-mcp[music]")
    key = os.environ.pop("ANTHROPIC_API_KEY", "")  # No process that this one starts needs it.
    if args.claude and not (key and importlib.util.find_spec("anthropic")):
        parser.error("Claude needs ANTHROPIC_API_KEY and alice-mcp[claude]")
    position = os.environ.pop("ALICE_HOME_POSITION", "")
    try:
        nearby = args.places and places.Places(args.places, places.position(position))
    except (OSError, ValueError, KeyError, TypeError):
        parser.error("--places needs a file of scripts/places.py and, in that city, "
                     "ALICE_HOME_POSITION=LATITUDE,LONGITUDE")
    shared = tempfile.TemporaryDirectory()
    controller = Controller(Path(inventory), writes=True,
                            runner=partial(run_ssh, shared=shared.name))
    try:
        client = read_pinned(args.client, iop.HELPER_SHA256, 64 * 1024)
        player = read_pinned(args.player, voice_player.PLAYER_SHA256, 64 * 1024)
        lights = args.lights and read_pinned(args.lights, vl.LIGHTS_SHA256, 64 * 1024)
        chime = _chime(args.ring)
        confirm = dict(zip((signs.ON, signs.OFF), map(_chime, args.signs or ()), strict=False))
        if args.doorbell:
            confirm["door"] = _chime(args.doorbell)
        wl.Mww(args.mww, MODEL).close()  # The pinned build is there and starts.
        shows = {alias: partial(vl.Lights, controller, alias, lights) for alias, *_ in args.stations
                 if controller.station(alias).model in vl.MODELS and lights}
    except (SafetyError, OSError) as error:
        parser.error(_reason(error))
    libc = ctypes.CDLL(None)
    with contextlib.suppress(AttributeError):  # glibc has a heap for almost each of 77 threads.
        libc.mallopt(-8, 4)  # M_ARENA_MAX
    try:
        quick = small_recognizer(args.ear)
        judge = args.judge and trained_judge(args.judge)
        if judge:
            judge(b"")
        people = None if args.owners is None else owners.Owners(
            args.state / "owners.json", *(heard := owners.model(args.owners)), _log,
            owners.common(heard[1]))
        knows = args.router and router.Router(args.router)
        if knows:
            knows.meant("свет")
    except Exception:
        parser.error("A speech model cannot be used; all need alice-mcp[voices]")
    with contextlib.suppress(AttributeError):  # Loading took 100 MB more than is needed now.
        libc.malloc_trim(0)
    library = None if not plays else music.Library(
        args.radio and radio.Radio(args.state / "radio.json", args.radio, _log),
        args.music and songs.Songs(args.state / "songs.json", args.music, _log),
        args.shows and Shows(args.shows, _log, args.state / "shows.json"),
        audius.Audius(args.state / "audius.json", _log) if args.audius else None)
    kept = notes.Notes(args.state / "notes.json", _log)
    mail = letters.Letters(args.state / "letters.json", people, _log) if people else None
    alone = scenes.Scenes(args.state / "scenes.json", _log)
    telegram = os.environ.get("TELEGRAM_BOT_KEY", "")
    about, ways = herself.facts(bool(args.claude), args.ask_alice), herself.ways(
        bool(args.claude), plays, bool(args.shows), len(args.stations) > 1, people is not None,
        prints=bool(args.printer), writes=bool(telegram))
    thinker = claude.Claude(key, args.claude, _log, herself.told(about, ways)
                            ) if args.claude else None
    home: dict[str, Satellite] = {}
    voice = spoken_by(once(partial(synthesized, args.voice[0])),
                      *(partial(synthesized, each) for each in args.voice[1:]))
    hears = heard_by(partial(recognized, args.recognizer), quick)
    devices = [Satellite((args.listen, port), controller, alias, client,
                         voice_player.Voice(controller, alias, player),
                         lambda: wl.Mww(args.mww, MODEL, options=SENSE),
                         partial(named, args.recognizer), hears, quick, voice, chime, args.state,
                         os.environ.get("ALICE_HUB_COMMANDS", ""), people, args.ask_alice,
                         shows.get(alias), judge, args.encyclopedia, confirm, library, thinker,
                         knows, args.night, about | ways, room, home, kept, nearby, mail, alone)
               for alias, port, room in args.stations]
    scribe = Scribe((args.listen, args.scribe), hears, devices)
    threading.Thread(target=scribe.serve_forever, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    closing = threading.Event()
    if library is not None:
        library.run(closing)
    for device in devices:
        device.start()
    tell, others = devices[0].tidings, list[printer.Printer | progress.Progress]()
    if args.printer:
        others.append(printer.Printer(
            args.printer, args.state / "printer.json", tell, _log, closing))
    if args.progress:
        others.append(progress.Progress(
            args.progress, args.state / "progress.json", tell, _log, closing))
    for other in others:
        for device in devices:
            device.knows.append(other)
        threading.Thread(target=other.run, daemon=True).start()
    if thinker:
        stations = {each.station_id: each for each in devices}
        thinker.able = lambda station, order: stations[station].able(order)
    cookbook = recipes.Recipes(args.state / "recipes.json", thinker, _log)
    for device in devices:
        device.recipes = cookbook
    threading.Thread(target=alone.run, args=(closing,), daemon=True).start()
    if telegram:
        letterbox = phone.Phone(telegram, os.environ.get("TELEGRAM_START", ""),
                                args.state / "phone.json", _log, closing)
        for device in devices:
            device.phone = letterbox
        threading.Thread(target=letterbox.run, args=(lambda: "" if any(
            not each.asleep for each in devices) else phone.NIGHT if devices[0].late
            else phone.CALM, tell), daemon=True).start()
    try:
        while True:
            signal.pause()
    except KeyboardInterrupt:
        return 0
    finally:
        closing.set()
        for device in devices:
            device.stop()
        for device in devices:
            device.join()


if __name__ == "__main__":
    raise SystemExit(main())
