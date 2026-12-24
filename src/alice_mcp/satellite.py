"""Every station as a voice satellite of its own in Home Assistant (docs/SMART_HOME.md).

    python -m alice_mcp.satellite --client IO_CLIENT --mww MWW --recognizer URL \\
        --ear FOLDER --voice HOST=PORT --state FOLDER [--owners MODEL] ALIAS=PORT [...]

One Wyoming TCP server per station: Home Assistant connects to it and shows a device with a
microphone and a speaker, while stock Alice keeps answering to her own name. «Вега» is
recognized on this host, by a small detector and then by the home's own recognizer, and only
the phrase after it goes to Home Assistant, whose spoken answer plays on the same station.
While it hears that phrase, the station shows stock Alice's listening effect in cyan, and her
speaking effect while it speaks; then «хватит», «тише» and «громче» need no name, and a small
recognizer in this process hears them by their end.
The microphone is open only while Home Assistant is connected and the device is not muted
there; without Home Assistant only a timer or alarm opens it, to hear «стоп» while it rings.
Audio stays in RAM; no words are ever logged.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import math
import os
import queue
import re
import signal
import socket
import socketserver
import sys
import threading
import time
import urllib.request
import uuid
from array import array
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from functools import partial
from io import BufferedIOBase
from pathlib import Path
from typing import Any

from alice_mcp import io_channel_pilot as iop
from alice_mcp import local_tts, owners, realtime_voice, speech_stream, station_commands
from alice_mcp import voice_indicator as vi
from alice_mcp import wake_listen as wl
from alice_mcp import wake_stream as ws
from alice_mcp.alarms import Alarms
from alice_mcp.core import Controller, SafetyError
from alice_mcp.reminders import Reminders
from alice_mcp.wake_simulate import read_pinned

WORD, MODEL = "вега", "vega"
SPELLED = {"вега", "vega"}  # GigaAM-v4 writes it either way.
SECOND = wl.RATE * 2  # Bytes of microphone audio.
# A short name: a detector that never misses it is often wrong. This one is set to propose
# too much, and the recognizer hears the same moment before anybody wakes.
SENSE = ("--threshold", "0.08", "--cooldown-ms", "700")
# So that the ring answers at once, it is asked about the last second this long after the
# proposal; a name it does not hear by then is asked about once more with what follows it.
LOOKS = 0, SECOND * 3 // 20, SECOND * 3 // 10
BEFORE, AFTER = SECOND * 3 // 2, SECOND * 7 // 10
AGAIN = SECOND * 4 // 5  # Without this first part it is asked again: one cut may be misheard.
WAIT = AFTER + SECOND // 5  # Until the detector is as sure as it gets of a name that late.
ASK_S = 3.0  # The microphone's backlog holds far more than a recognizer that hangs this long.
# From this much before the detection on, a command said in the same breath is whole and the
# name is gone.
LEAD = SECOND // 10
CHUNK = 2048  # 64 ms of audio a message, as other satellites send.
PHRASE_S = 20  # Home Assistant ends a phrase within 15 s; one it never ends stops here.
# Called, but asked for nothing, it goes back to sleep 3 s after the ring lit. If something
# sounds in the room, the hub first has the time it takes to notice speech.
QUIET, NOISY = SECOND * 3, SECOND * 4
REPLY = SECOND * 5  # The same for a question of her own,
TAIL_S = 0.3  # which is answered once the last of her own voice is gone.
NAME = SECOND * 3 // 5  # The name itself, which belongs to the voice that says it.
KEPT = SECOND * 6  # Of the last sound: the name is still there when that has passed.
PAUSE = SECOND * 3 // 10  # After it a command like «громче» is over; the hub waits longer.
NOTHING = {"start_stage": "tts", "end_stage": "tts"}  # A run without input only cancels.
RING_LEVEL = 7  # Where stock Alice's alarms end, however quiet the station is.
HEARD_LEVEL = 3  # «Включи звук» after a mute that this program knows nothing of.
# What needs no name while she speaks or rings.
QUICK = {"стоп": "stop", "хватит": "stop", "замолчи": "stop", "пауза": "stop", "тише": "quieter",
         "потише": "quieter", "громче": "louder", "погромче": "louder"}
# It cannot wait for the home's recognizer, which other work may slow down. A small one in this
# process is asked about the last sound over and over, and mostly knows a word before its end.
EAR, EAR_S = SECOND * 6 // 5, 0.08
NAMED_EAR = SECOND * 12 // 5  # After her name it is asked about all that was said since.
SHORTEST = SECOND * 3 // 10  # It is not asked about less.
# The first part of one of her own words may sound like one of these: «сто п…», «хватка». Then
# only a word that is still there this much later counts.
DOUBT = SECOND // 5
# After her name such a word is all that she is told if nothing follows it for so long, as in
# «стоп таймер». The end of the name may stay before it; until the home's recognizer has
# confirmed the name, it must be there as the small one writes it: «вега стоп», «бегастоп».
ALL = {"stop": SECOND * 3 // 10, "louder": SECOND // 2, "quieter": SECOND // 2}
_QUICK = rf"(?:(?:сделай|поставь|ещ[её]|чуть|немного) ?)*({'|'.join(QUICK)})"
ALONE = re.compile(rf"(?:\w{{1,4}} ?)?{_QUICK}")
CALLED = re.compile(rf"\w*[еэ][гк][ао] ?{_QUICK}")
STEP_S = 2.0  # A step that Quasar has just taken by itself is not taken again,
FIRST_S = 0.5  # and it has this long to be the first.
ANSWER_S = 120  # The rest of a longer answer is not kept.
SPEAK_S = 150  # The light of such an answer, with the gaps between its parts.
LOST_S = 5.0  # The next sentence of an answer is late by then, or will never come.
PATIENCE_S = 1.0  # An answer that is not whole by then begins with its first sentences.
BREATH_S, SILENT = 0.4, 330  # A pause between two sentences; the voice's commas last 0.2 s.
PEAK = 20000  # The loudest sample of a usual sentence.
GLOW = "#00ffff"  # Stock Alice is purple.
RENEW_S = 200.0  # A light that waits for a phrase is ended by its station after 240 s.
ALIVE_S = 2.0  # How often it is checked that it still waits: a connection may break at any time.
RETRY_S = 30.0  # Before a station whose microphone or light failed is tried again.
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


def parts(samples: array[int], rate: int) -> Iterator[array[int]]:
    """At most 19 s each (the station player's bound is 20), cut at the quietest 0.1 s."""
    step = rate // 10
    while len(samples) > 19 * rate:
        cut = min(range(9 * rate, 19 * rate, step),
                  key=lambda at: max(map(abs, samples[at:at + step])))
        yield samples[:cut]
        samples = samples[cut:]
    yield samples


class Answer:
    """Speech that may still be arriving. The home's voice can be slower than speech: what is
    whole is spoken while the next sentences come."""

    def __init__(self, rate: int, hush: threading.Event) -> None:
        self.rate, self.hush = rate, hush
        self.pcm, self.room = bytearray(), rate * 2 * ANSWER_S
        self.calm = 0  # Bytes of silence at its end.
        self.pause = 0, 0  # Where the last whole sentence ends and the next one begins.
        self.until = time.monotonic() + PATIENCE_S  # Then there is nothing left to say.

    def add(self, payload: bytes) -> bytes:
        """The sentences that are to be spoken now, if any."""
        if len(payload) > self.room:
            return b""
        self.room -= len(payload)
        if max(map(abs, array("h", payload[:len(payload) & ~1])), default=0) < SILENT:
            self.calm += len(payload)
        else:
            if self.calm >= self.rate * 2 * BREATH_S:
                self.pause = (len(self.pcm) - self.calm) & ~1, len(self.pcm) & ~1
            self.calm = 0
        self.pcm += payload
        end, after = self.pause
        if not end or time.monotonic() < self.until:
            return b""
        sentences = bytes(self.pcm[:end])
        del self.pcm[:after]
        self.pause = 0, 0
        self.until = time.monotonic() + end / self.rate / 2
        return sentences


def recognized(url: str, pcm: bytes) -> str:
    """What the home's recognizer hears in this moment. It is neither kept nor logged."""
    mark = uuid.uuid4().hex
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"'
            "\r\n\r\n").encode() + local_tts._wav(wl.RATE, pcm) + f"\r\n--{mark}--\r\n".encode()
    request = urllib.request.Request(
        url, body, {"Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=ASK_S) as reply:
        return str(json.loads(reply.read(FRAME))["text"])


def named(url: str, pcm: bytes) -> bool:
    """Whether it hears the whole name."""
    return not SPELLED.isdisjoint(re.findall(r"\w+", recognized(url, pcm).casefold()))


def small_recognizer(folder: Path) -> Callable[[bytes], str]:
    """A Russian Zipformer for sherpa-onnx, as Hugging Face has it: less exact than the home's
    recognizer, but it needs no more than 50 ms of one core for a second of sound."""
    net = importlib.import_module("sherpa_onnx").OfflineRecognizer.from_transducer(
        **{part: str(folder / "am" / f"{part}{kind}.onnx") for part, kind in (
            ("encoder", ".int8"), ("decoder", ""), ("joiner", ".int8"))},
        tokens=str(folder / "lang" / "tokens.txt"), num_threads=1, sample_rate=wl.RATE)

    def hears(pcm: bytes) -> str:
        samples = array("h", pcm)
        full = 2 * max(map(abs, samples), default=0) or 1  # It does not hear quiet speech.
        stream = net.create_stream()
        stream.accept_waveform(wl.RATE, [sample / full for sample in samples])
        net.decode_stream(stream)
        return str(stream.result.text)

    return hears


def synthesized(address: tuple[str, int], text: str) -> tuple[int, bytes]:
    """This text in the voice of the home, a Wyoming service like the hub's: rate and PCM."""
    with (socket.create_connection(address, timeout=ASK_S) as link,
          link.makefile("rwb") as stream):
        stream.write(json.dumps({"type": "synthesize", "data": {"text": text}}).encode() + b"\n")
        stream.flush()
        rate, pcm = 0, bytearray()
        while (event := read_event(stream)) is not None and event[0] != "error":
            if event[0] == "audio-start":
                rate = event[1]["rate"]
            pcm += event[2]
            if event[0] == "audio-stop":
                if rate == 24000:  # The Mini 1's player fails at it, the rate of the home's voice.
                    return 48000, realtime_voice.doubled(array("h", pcm)).tobytes()
                return rate, bytes(pcm)
    raise OSError


class _Connection(socketserver.StreamRequestHandler):
    timeout = 30  # Home Assistant pings every few seconds; a silent peer is gone.
    server: Satellite

    def setup(self) -> None:
        super().setup()
        self.lock = threading.Lock()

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


class Satellite(socketserver.ThreadingTCPServer):
    """One station: its microphone and its player behind one port."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], controller: Controller, station_id: str,
                 client: bytes, detector: Callable[[], Any], named: Callable[[bytes], bool],
                 recognized: Callable[[bytes], str], quick: Callable[[bytes], str],
                 synthesized: Callable[[str], tuple[int, bytes]], state: Path,
                 relay: str, people: owners.Owners | None = None) -> None:
        super().__init__(address, _Connection)
        self.controller, self.station_id = controller, station_id
        self.client, self.detector, self.named = client, detector, named
        self.recognized, self.quick, self.synthesized = recognized, quick, synthesized
        self.relay = relay  # The hub's webhook for the words of station_commands.say.
        self.turning = threading.Lock()
        self.muted: float | None = None  # The level before «выключи звук».
        self.hub: _Connection | None = None  # The one connection that runs this satellite.
        self.idle = threading.Event()  # No hub, or muted there: the microphone stays closed.
        self.idle.set()
        self.pings = 0  # Since the hub muted this satellite.
        self.free = threading.Event()  # The hub has no phrase that it has not answered yet.
        self.closing = threading.Event()
        self.logged = ""
        # The microphone thread's own state, except that the hub's replies end `asking` and
        # tell that somebody has `spoken`.
        self.mww: Any = None
        self.fed = 0  # Bytes given to this detector: the clock its times count from.
        self.recent = bytearray()
        self.proposed: list[int] = []  # Where the detector heard the name, on that clock.
        self.looks: list[int] = []  # When the recognizer is asked about it.
        # What it is asked, one thing at a time. The microphone waits for no answer: a word that
        # ends everything may come meanwhile,
        self.ended = ""  # and then this is the word.
        self.asker: Executor = ThreadPoolExecutor(2)
        self.naming: Future[bool] | None = None  # Whether that was the name,
        self.last = False  # for the last time,
        self.command: Future[str] | None = None  # and what was said after it.
        self.known = False  # It has heard the name; the phrase begins in a moment.
        self.claims: deque[tuple[int, int]] = deque(maxlen=200)  # 6 s of how sure it was.
        self.refused = 0
        self.asking = self.spoken = False
        self.ending = threading.Lock()
        self.taken = False  # This phrase was a command, carried out before the hub heard its end.
        # Something was said since the last look for a command. None: no more looks at this phrase.
        self.fresh: bool | None = None
        self.phrase, self.left_bytes = bytearray(), 0
        self.lit = self.name = self.patience = 0  # On that clock; how long nothing may follow.
        self.people = people  # The voices that she knows, the same for all stations.
        self.clip = b""  # How the last phrase sounded.
        # Where the reply to a question of her own goes, and that it may begin now.
        self.replies: queue.SimpleQueue[tuple[str, bytes]] | None = None
        self.prompted = False
        # Her name sets it, and another takes its place: all that began before falls silent.
        self.hush = threading.Event()
        self.answer = Answer(0, self.hush)
        # The first is told whether it was spoken, None if some of it may have been. The last:
        # her next sentences are being made.
        self.speech: queue.SimpleQueue[tuple[
            Callable[[bool | None], object] | None, int, bytes, threading.Event, bool]
        ] = queue.SimpleQueue()
        self.talking = threading.Event()  # From the first sound of an answer to its last.
        self.script: set[str] = set()  # The words that she says herself.
        self.stepped = -STEP_S  # When Quasar last changed the volume by itself.
        # What the two effects of the ring shall do, see `glow`.
        self.light: queue.SimpleQueue[str] = queue.SimpleQueue()
        self.mouth: queue.SimpleQueue[str] = queue.SimpleQueue()
        self.alarms = Alarms(state / f"{station_id}.json", self.ring, self.raised,
                             self.overheard, lambda: self.known or self.asking, self.log,
                             self.closing)
        self.reminders = Reminders(state / f"{station_id}.reminders.json", self.tell,
                                   lambda: self.known or self.asking, self.log, self.closing)
        self.lamps = [threading.Thread(target=self.glow, args=args, daemon=True) for args in (
            (self.light, "alice_listening", PHRASE_S, lambda: self.known or self.asking),
            (self.mouth, "alice_speaking", SPEAK_S,
             lambda: self.talking.is_set() and not (self.known or self.asking)))]
        self.listener = threading.Thread(target=self.listen, daemon=True)

    def start(self) -> None:
        for target in (self.serve_forever, self.speak, self.overhear, self.alarms.run,
                       self.reminders.run):
            threading.Thread(target=target, daemon=True).start()
        for thread in (*self.lamps, self.listener):
            thread.start()
        self.mouth.put("ready")  # She may speak while the microphone is closed.

    def stop(self) -> None:
        self.closing.set()
        self.idle.set()
        self.light.put("stop")
        self.mouth.put("stop")
        self.shutdown()

    def join(self) -> None:
        self.listener.join(45)  # The microphone client is removed from the station first.
        self.asker.shutdown(wait=False)
        for lamp in self.lamps:
            lamp.join(25)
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
        elif peer is not self.hub:
            pass  # Only the connection that runs the satellite may use its station.
        elif kind == "pause-satellite":
            self.enough()
            self.pings = 0
            self.idle.set()
            peer.connection.settimeout(None)  # No pings until unmuted, but timers still ring.
            self.log("muted")
        elif kind == "voice-started":
            self.spoken = True
        elif kind in {"voice-stopped", "transcript", "error"}:
            self.enough()  # The phrase is over, or nobody wants it.
            if kind == "error":
                self.free.set()
            if (replies := self.replies) is not None:
                if kind != "voice-stopped":
                    self.free.set()  # The hub only had to write it down.
                    replies.put((str(data["text"]) if kind == "transcript" else "", self.clip))
            elif kind == "transcript" and not self.taken and self.patience != REPLY:
                self.do(peer, str(data["text"]))
        elif kind == "synthesize":
            self.script = _words(str(data["text"]))
        elif kind == "audio-start":
            if (data["width"], data["channels"]) != (2, 1) or not 16000 <= data["rate"] <= 48000:
                raise ValueError
            self.answer = Answer(data["rate"], self.hush)
            if self.known and not self.free.is_set():  # Her name was said since that question.
                self.answer.hush = threading.Event()
                self.answer.hush.set()
        elif kind == "audio-chunk":
            if sentences := self.answer.add(payload):
                self.speech.put((None, self.answer.rate, sentences, self.answer.hush, True))
        elif kind == "audio-stop":
            answer = self.answer
            if self.known or not answer.hush.is_set():
                self.free.set()  # Else the next question has begun, and waits for its own.
            self.speech.put((lambda spoken: peer.send("played"), answer.rate, bytes(answer.pcm),
                             answer.hush, False))
        elif kind in {"timer-started", "timer-updated", "timer-cancelled", "timer-finished"}:
            self.alarms.timer(kind, data)

    def run(self, hub: _Connection) -> None:
        self.hub = hub
        self.free.set()
        hub.connection.settimeout(hub.timeout)
        self.idle.clear()
        self.log("connected")

    def left(self, peer: _Connection) -> None:
        if peer is self.hub:
            self.hub = None
            self.enough()
            if not self.alarms.ringing:  # «Стоп» ends a ring without a hub, too.
                self.idle.set()
            self.log("disconnected")

    def enough(self, *, take: bool = False) -> bool:
        """What is heard from now on no longer goes to the hub, and the ring shows it. False if
        the phrase was over already: then its words are the hub's, else `take` keeps them."""
        with self.ending:
            ended, self.asking = self.asking, False
            self.taken |= ended and take
        if ended:
            before = LEAD if self.patience == REPLY else NAME
            self.clip = bytes(self.recent[-(self.fed - self.name + before):])
            self.light.put("off")
        return ended

    def glow(self, wishes: queue.SimpleQueue[str], effect: str, seconds: int,
             wanted: Callable[[], bool]) -> None:
        """One effect of the ring, in a thread of its own. Its player takes seconds to start, so
        the next one already waits on the station; the voice never waits for it."""
        hold: vi.Hold | None = None
        wish, lit, late = "away", False, 0.0
        while wish != "stop":
            try:
                wish = wishes.get(timeout=ALIVE_S)
            except queue.Empty:
                if wish == "away" or time.monotonic() < late and (hold is None or hold.alive()):
                    continue
                wish = "renew"
            if wish == ("on" if lit else "off"):  # It is already.
                wish = "ready"
            here = wish not in {"away", "stop"}
            for _ in range(2):  # One that ended while it waited is replaced at once.
                try:
                    lit = lit and wish in {"ready", "renew"}
                    if hold is not None and (not here or not hold.alive()
                                             or wish == "off" and not hold.again()
                                             or wish == "renew" and not hold.renew()):
                        self.dark(hold)
                        hold, lit = None, False
                    if hold is None and here:
                        hold = vi.ready(self.controller, self.station_id, GLOW, seconds, effect)
                    if hold is not None and wish == "on" and wanted():
                        if not hold.start():
                            raise SafetyError("Light player did not start")
                        lit = True
                    break
                except Exception as error:
                    self.log("no light", error=_reason(error))
                    if hold is not None:
                        self.dark(hold)
                    hold, lit = None, False
            late = time.monotonic() + (RETRY_S if hold is None else RENEW_S)

    def dark(self, hold: vi.Hold) -> None:
        if hold.release()["outcome"] != "applied":  # The next one first ends what is left of it.
            self.log("no light", error="its end was not confirmed")

    def speak(self) -> None:
        """Answers and announcements in turn; a failed one is never played again."""
        while True:
            try:
                done, rate, pcm, hush, more = self.speech.get(
                    timeout=LOST_S if self.talking.is_set() else None)
            except queue.Empty:
                self.fall_silent()
                continue
            spoken: bool | None = False
            try:
                samples = array("h", pcm[:len(pcm) & ~1])
                for part in parts(self.voiced(samples), rate) if samples else ():
                    if hush.is_set():
                        break
                    result = speech_stream.play(self.controller, self.station_id,
                                                local_tts._wav(rate, part.tobytes()), hush,
                                                self.told)
                    self.log("spoke", **result)
                    if result["outcome"] != "applied":
                        more, spoken = False, None if self.talking.is_set() else spoken
                        break
                    spoken = True
            except Exception as error:
                more = False
                self.log("not spoken", error=_reason(error))
            if not more or hush.is_set():
                self.fall_silent()
            if done is not None:
                done(spoken)

    def voiced(self, samples: array[int]) -> array[int]:
        """As loud as stock Alice, if this station's player takes that: the same for every
        sentence, because the rest of an answer may be louder than its beginning."""
        peak = max(PEAK, max(samples), -min(samples))
        most = speech_stream.loudest(self.controller.station(self.station_id))
        return array("h", (sample * most // peak for sample in samples))

    def fall_silent(self) -> None:
        self.talking.clear()
        self.mouth.put("off")

    def told(self, note: str) -> None:
        """What the station notes while she speaks. Its own ear hears quick words over her voice
        and changes the volume by itself, but «хватит» would end only its own sound."""
        if note == "playing":
            self.talking.set()
            self.mouth.put("on")
        elif note == "hushed":
            self.log("hushed", by="station")
            self.silence()
        else:
            self.stepped = time.monotonic()
            self.blink()

    def blink(self) -> None:
        """For a moment the ring is Quasar's, which shows the new volume there."""
        self.mouth.put("off")
        self.mouth.put("on")

    def silence(self) -> None:
        """All that she says or is about to say ends; what she is asked from now on does not."""
        with self.ending:
            self.hush.set()
            self.hush = threading.Event()

    def overhear(self) -> None:
        """While she speaks or rings, «хватит», «тише» and «громче» need no name, as with stock
        Alice, and after her name «стоп» is obeyed as soon as it is over. The station hears them
        for itself (`told`), but not always; this is the small recognizer beside it."""
        # On the detector's clock, which may begin again: from where on she listens, and the last
        # looks that heard more than her name and such a word, and that heard no such word.
        since = other = 0
        none: float = 0
        while not self.closing.wait(EAR_S):
            now, name = self.fed, self.name
            ringing, awake = self.alarms.ringing, self.known or self.asking
            called = bool(self.proposed) or self.asking and self.patience != REPLY
            free = (ringing or self.talking.is_set()) and not awake
            if not free or now < since:
                since = now  # What was said before she began is not meant for this.
            first = name - (LEAD if awake else NAME) if called else since
            start = max(now - (NAMED_EAR if called else EAR), first)
            if now - start < SHORTEST:  # So it is, too, while no word would mean anything.
                other, none = now, max(none, now) if free else now
                continue
            try:
                words = re.findall(r"\w+", self.quick(bytes(self.recent[start - now:])).lower())
            except Exception as error:
                self.log("small recognizer failed", error=type(error).__name__)
                continue
            only = (ALONE if awake else CALLED).fullmatch(" ".join(words)) if called else None
            way = QUICK[only[1]] if only is not None else ""
            # Of «сделай свет потише» only the end is left after a while.
            if only is None or way != "stop" and start > first:
                other = now
            elif now - other >= ALL[way]:
                self.ended = only[1]
            own = set() if ringing else self.script
            word = next((word for word in words if word in QUICK
                         and not any(mine.startswith(word) for mine in own)
                         and (QUICK[word] == "stop" or not (ringing or called))), "")
            if not (free and word):
                none = now
            elif now - none >= (DOUBT if any(_alike(word, mine) for mine in own) else 0):
                since, none = now, math.inf  # The rest of this word is not the next one.
                if QUICK[word] == "stop":
                    self.log("hushed", by="recognizer")
                    if ringing:
                        self.alarms.hush("stopped")
                    self.silence()
                else:
                    threading.Thread(target=self.step, args=(QUICK[word],), daemon=True).start()

    def step(self, way: str) -> None:
        """The volume, unless Quasar has heard the word, too, and was the first."""
        self.closing.wait(FIRST_S)
        if time.monotonic() - self.stepped > STEP_S:
            self.blink()
            self.turn(way)

    def own(self, said: str) -> Callable[[], None] | None:
        """What this program does about a phrase by itself, without the hub or the internet."""
        if ((answer := self.reminders.said(said)) is not None
                or (answer := self.alarms.said(_ends(said))) is not None):
            return partial(self.say, answer, self.hush)
        if self.people is not None and (wish := self.people.wish(said)) is not None:
            return partial(self.acquaint, self.people, *wish, self.clip, self.hush)
        order = station_commands.understood(said)
        return None if order is None else partial(self.obey, *order)

    def do(self, hub: _Connection, said: str) -> None:
        if (work := self.own(said)) is not None:
            hub.send("run-pipeline", NOTHING)  # The hub need not think about it.
            # In a thread: what the hub says to that must be read before the next phrase.
            threading.Thread(target=work, daemon=True).start()

    def at_once(self, hub: _Connection) -> None:
        """A short command is carried out as soon as it ends, and the hub does not notice one as
        short as «кто я». Anything else is the hub's, which waits for the end of «поставь
        будильник на семь… тридцать»."""
        if self.fresh is None:
            return
        if self.loud(PAUSE, 5):
            self.fresh = True
        elif (self.fresh and self.command is None
                and (length := self.fed - self.name + LEAD) <= 5 * SECOND):
            self.fresh = False
            self.command = self.asker.submit(self.recognized, bytes(self.recent[-length:]))
        if self.command is not None and self.command.done():
            command, self.command = self.command, None
            if self.fresh:  # It went on meanwhile: the next pause is its end.
                return
            try:
                said = command.result()
            except Exception:
                self.fresh = None  # The hub hears it, too.
                return
            if ((station_commands.understood(said) is not None
                 or self.people is not None and self.people.wish(said) is not None)
                    and self.enough(take=True)):
                self.do(hub, said)

    def obey(self, order: str, level: int | None) -> None:
        """A command to the station, which carries it out as if it had heard it itself."""
        if order in station_commands.WORDS:
            try:
                self.log("told", order=order, **station_commands.say(
                    self.controller, self.station_id, order, self.relay))
            except Exception as error:
                self.log("not told", order=order, error=_reason(error))
        elif order == "mute":
            self.muted = self.turn(0, word=order) or self.muted
        else:
            if order == "unmute":
                self.turn(self.muted or HEARD_LEVEL, least=True, word=order)
            else:
                self.turn(order if level is None else level)
            self.muted = None

    def turn(self, level: str | float, *, least: bool = False, word: str = "") -> float | None:
        """Changes the station's volume. The level before, None if that is not known."""
        try:
            with self.turning:
                result = station_commands.volume(self.controller, self.station_id, level,
                                                 self.relay, least=least, word=word)
            self.log("volume", **result)
            return result.get("before")
        except Exception as error:
            self.log("volume not changed", error=_reason(error))
            return None

    @contextlib.contextmanager
    def raised(self) -> Iterator[None]:
        """While it rings, a quiet station is as loud as an alarm must be, and its microphone
        hears «стоп» without a hub, too. One that the hub has muted stays closed."""
        # shortcut: a program that dies in the middle of a ring leaves the station at this level.
        before = self.turn(RING_LEVEL, least=True)
        if self.hub is None and not self.closing.is_set():
            self.idle.clear()
        try:
            yield
        finally:
            if self.hub is None:
                self.idle.set()
            if before is not None and before < RING_LEVEL:
                for _ in range(5):
                    if self.turn(before) is not None or self.closing.wait(1):
                        break

    def say(self, text: str, hush: threading.Event) -> None:
        """An answer of this program's own."""
        try:
            if text:
                sound = self.synthesized(text)
                self.script = _words(text)
                self.speech.put((None, *sound, hush, False))
        except (OSError, ValueError, KeyError):
            self.log("no voice")

    def tell(self, text: str, hush: threading.Event | None = None) -> bool | None:
        """In turn with everything else that is said here. Whether it was spoken, None if some
        of it may have been."""
        rate, pcm = self.synthesized(text)
        self.script = _words(text)
        told: queue.SimpleQueue[bool | None] = queue.SimpleQueue()
        self.speech.put((told.put, rate, pcm, hush or self.hush, False))
        return told.get()

    def acquaint(self, people: owners.Owners, wish: str, name: str, pcm: bytes,
                 hush: threading.Event) -> None:
        """Whose voice this is, or a conversation that teaches her a new one."""
        try:
            self.say(people.answer(wish, name, pcm, self.ask), hush)
        except Exception as error:
            self.log("not acquainted", error=type(error).__name__)

    def ask(self, text: str) -> tuple[str, bytes] | None:
        """Says this and listens, without her name: the words of the reply and their sound. None
        if somebody called or silenced her meanwhile."""
        hush = self.hush
        if text and not self.tell(text, hush):
            return None
        self.closing.wait(TAIL_S)
        if hush.is_set():
            return None
        self.replies = replies = queue.SimpleQueue[tuple[str, bytes]]()
        self.prompted, late = True, time.monotonic() + PHRASE_S + 10
        try:
            while not (hush.is_set() or self.closing.is_set() or time.monotonic() > late):
                with contextlib.suppress(queue.Empty):
                    return replies.get(timeout=0.2)
            return None
        finally:
            self.replies, self.prompted = None, False

    def ring(self, pcm: bytes) -> None:
        def told(note: str) -> None:
            if note == "hushed":
                self.alarms.hush("stopped")
                self.silence()

        self.log("rang", **speech_stream.play(self.controller, self.station_id,
                                              local_tts._wav(wl.RATE, pcm), self.hush, told))

    def overheard(self) -> str:
        """What was said in the last seconds: nothing while the microphone is closed."""
        pcm = bytes(self.recent[-4 * SECOND:])
        return _ends(self.recognized(pcm)) if pcm else ""

    def listen(self) -> None:
        """The microphone while a hub wants it. Every opening is a fresh, inspected plan."""
        try:
            iop._permitted(self.controller, self.controller.station(self.station_id),
                           iop.STREAM_MODELS)
        except SafetyError as error:
            self.log("speaker only", error=str(error))
            return
        item = ws.Stream(self.client)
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
            if ended != "stopped":  # Closed for the hub, which may already want it again.
                self.closing.wait(RETRY_S)

    def close_detector(self) -> None:
        if self.mww is not None:
            self.mww.close()
        self.mww, self.fed = None, 0
        self.forget()
        self.claims.clear()

    def forget(self) -> None:
        """Whether that was her name matters no more."""
        self.known, self.naming, self.last = False, None, False
        self.proposed.clear()
        self.looks.clear()

    def end_phrase(self) -> None:
        hub = self.hub
        if self.asking and hub is not None:
            hub.send("audio-stop")
        self.enough()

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

    def look(self, *cuts: bytes) -> None:
        """Whether the name is in one of these cuts of the last seconds."""
        self.naming = self.asker.submit(lambda: any(map(self.named, cuts)))
        self.answered()

    def answered(self) -> None:
        """If it is, the ring lights now: the sound that follows is kept, whenever the phrase
        begins."""
        if self.naming is None or not self.naming.done():
            return
        naming, self.naming = self.naming, None
        try:
            self.known = naming.result()
        except Exception:  # Whatever it answers, the microphone stays open.
            self.log("recognizer unavailable")
            self.looks.clear()  # The next name should not wait behind these.
            return
        if self.known:
            self.silence()
            self.light.put("on")
            self.lit = self.fed
            self.looks.clear()
            self.log("wake", after_ms=(self.fed - self.proposed[-1]) * 1000 // SECOND)
        elif self.last:
            self.refused += 1
            self.log("not confirmed", count=self.refused)

    def loud(self, length: int, part: int) -> bool:
        """Whether something in this last part of the sound was over that part of the name."""
        since = self.fed - self.name
        name = sorted(peaks(self.recent[-(since + SECOND * 9 // 20):-since]))[-6:] or [0]
        return sum(peak * part > name[0] for peak in peaks(self.recent[-length:])) > 2

    def begin(self, hub: _Connection, at: int, last: str = "tts") -> None:
        """What sounds from there on is a phrase for the hub, whose last work on it this is."""
        self.name = at
        self.phrase = self.recent[-(self.fed - at + LEAD):]
        self.left_bytes, self.spoken = PHRASE_S * SECOND, False
        if not self.free.is_set():
            # Home Assistant 2026.12 cancels a run that still thinks only after the next has
            # begun, and then drops the sound of that one. So the next is one that has no input:
            # it only cancels, and is over with the error that it answers.
            hub.send("run-pipeline", NOTHING)
            self.free.wait(1)
        self.free.clear()
        named = last == "tts"  # In a reply to her there is no command to be carried out at once.
        self.patience, self.command = QUIET if named else REPLY, None
        # In the same breath with the name it may be over already.
        self.fresh = self.loud(max(2, self.fed - at - SECOND // 5), 5) if named else None
        self.asking, self.taken = True, False
        self.forget()
        if named:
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
        for event in self.mww.poll():
            if event[:2] == ("p", MODEL):
                self.claims.append((event[2] * SECOND // 1000, event[3]))
            elif event[:2] == ("wake", MODEL) and not (self.known or self.asking):
                self.proposed.append(event[2] * SECOND // 1000)
                self.looks += [self.proposed[-1] + after for after in LOOKS]
                self.name = self.proposed[0]
        hub = self.hub
        if hub is None:  # A ring may listen now, but not for her name.
            self.forget()
            return
        self.answered()
        if self.asking:
            self.phrase += pcm
        elif (self.naming is None and self.looks and self.fed >= self.looks[0]
                and self.fed - self.proposed[0] < WAIT):
            due = [at for at in self.looks if at <= self.fed]
            del self.looks[:len(due)]
            self.look(bytes(self.recent[-(self.fed - due[-1] + SECOND):]))
        ended, self.ended = self.ended, ""
        if ended and (self.proposed or self.asking and self.patience != REPLY):
            self.silence()
            if not self.enough(take=True):
                self.light.put("off")
            self.forget()
            self.do(hub, ended)
        if (self.naming is None and self.proposed
                and self.fed - self.proposed[-1 if self.known else 0] >= WAIT):
            since, end = self.fed - self.proposed[0], self.proposed[-1] + WAIT
            if not (self.known or self.last):
                self.last = True
                cut = bytes(self.recent[-(since + BEFORE):-(since - AFTER)])
                self.look(cut, cut[AGAIN:])
            if self.naming is None:
                self.last = False
                at = self.proposed.pop(0)
                if not self.proposed:
                    self.looks.clear()  # A slow recognizer was not asked all of them.
                if self.known:
                    self.begin(hub, self.surest(at, end))
        elif self.prompted and not (self.asking or self.known or self.proposed):
            self.prompted, self.lit = False, self.fed
            self.begin(hub, self.fed, "asr")
            self.light.put("on")
        if self.asking and len(self.phrase) >= CHUNK:
            # Sent as it is: quiet speech is recognized, and the hub has a gain of its own.
            for at in range(0, len(self.phrase), SECOND):
                hub.send("audio-chunk", {"rate": wl.RATE, "width": 2, "channels": 1},
                         bytes(self.phrase[at:at + SECOND]))
            self.left_bytes -= len(self.phrase)
            self.phrase.clear()
            if self.left_bytes <= 0:
                self.end_phrase()
        if self.asking:
            self.at_once(hub)
        if self.asking and not self.spoken and self.fed - self.lit >= self.patience:
            after = self.fed - self.name - SECOND // 5  # The name's own echo does not count.
            if self.patience == REPLY:
                self.end_phrase()  # The hub writes down what it did not notice, too.
            elif self.patience == QUIET and self.loud(after, 5):
                self.patience = NOISY
            elif (self.patience == NOISY and self.loud(after, 3)
                    and not self.loud(SECOND * 7 // 10, 5)):
                self.end_phrase()  # A word too short for the hub to notice, like «стоп».
            else:
                # Finished, the hub would answer the last sound of the name.
                hub.send("run-pipeline", NOTHING)
                self.enough()
                self.log("nothing said")


def _words(text: str) -> set[str]:
    """What she says; 150 begins with «сто»."""
    return set(re.findall(r"\w+", re.sub(r"1(?=\d\d\b)", " сто ", text.casefold())))


def _alike(word: str, other: str) -> bool:
    return word[:3] == other[:3] or word[-3:] == other[-3:]


def _ends(said: str) -> str:
    """Whatever means «стоп», like «без звука», said to something that rings."""
    order = station_commands.understood(said)
    return "стоп" if order is not None and order[0] in {"stop", "mute"} else said


def _reason(error: Exception) -> str:
    """Fixed texts only: never a private path or a transport error."""
    return str(error) if isinstance(error, SafetyError) else "failed; inspect locally"


def _pair(text: str) -> tuple[str, int]:
    alias, _, port = text.partition("=")
    if not alias or not 1024 <= int(port) <= 65535:
        raise ValueError
    return alias, int(port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stations as Home Assistant voice satellites")
    parser.add_argument("stations", nargs="+", type=_pair, metavar="ALIAS=PORT",
                        help="Private station alias and the port Home Assistant connects to")
    parser.add_argument("--listen", default="localhost",
                        help="Address to listen on. Wyoming has no password: whoever reaches a "
                             "port can use its microphone, so keep Home Assistant on this host")
    parser.add_argument("--client", required=True, type=Path,
                        help="Pinned ARM IO-channel client")
    parser.add_argument("--mww", required=True, type=Path, help="Pinned x86 mww-detect build")
    parser.add_argument("--recognizer", required=True, metavar="URL",
                        help="The home's own /v1/audio/transcriptions: it confirms the name")
    parser.add_argument("--ear", required=True, type=Path, metavar="FOLDER",
                        help="A small Russian recognizer for sherpa-onnx: it hears «стоп» and the "
                             "like at once (docs/SMART_HOME.md)")
    parser.add_argument("--voice", required=True, type=_pair, metavar="HOST=PORT",
                        help="The home's own Wyoming speech synthesis: it answers for alarms")
    parser.add_argument("--state", required=True, type=Path,
                        help="Private folder where timers and alarms outlive a restart")
    parser.add_argument("--owners", type=Path, metavar="MODEL",
                        help="A speaker model for sherpa-onnx: with it she gets to know the "
                             "voices of the home (docs/SMART_HOME.md)")
    parser.epilog = ("ALICE_HUB_COMMANDS is Home Assistant's webhook that passes the volume, "
                     "«пауза» and the like on to a Mini 3 or Mini 3 Pro (docs/SMART_HOME.md)")
    args = parser.parse_args(argv)
    inventory = os.environ.get("ALICE_MCP_INVENTORY")
    if not inventory or os.environ.get("ALICE_MCP_ALLOW_WRITES") != "1":
        parser.error("Set ALICE_MCP_INVENTORY privately and ALICE_MCP_ALLOW_WRITES=1")
    controller = Controller(Path(inventory), writes=True)
    try:
        client = read_pinned(args.client, iop.HELPER_SHA256, 64 * 1024)
        wl.Mww(args.mww, MODEL).close()  # The pinned build is there and starts.
        for alias, _ in args.stations:
            controller.station(alias)
    except (SafetyError, OSError) as error:
        parser.error(_reason(error))
    try:
        quick = small_recognizer(args.ear)
        people = None if args.owners is None else owners.Owners(
            args.state / "owners.json", *owners.model(args.owners),
            lambda event, **fields: print(json.dumps({"event": event, **fields}),
                                          file=sys.stderr, flush=True))
    except Exception:
        parser.error("A speech model cannot be used; both need alice-mcp[voices]")
    devices = [Satellite((args.listen, port), controller, alias, client,
                         lambda: wl.Mww(args.mww, MODEL, options=SENSE),
                         partial(named, args.recognizer), partial(recognized, args.recognizer),
                         quick, partial(synthesized, args.voice), args.state,
                         os.environ.get("ALICE_HUB_COMMANDS", ""), people)
               for alias, port in args.stations]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    for device in devices:
        device.start()
    try:
        while True:
            signal.pause()
    except KeyboardInterrupt:
        return 0
    finally:
        for device in devices:
            device.stop()
        for device in devices:
            device.join()


if __name__ == "__main__":
    raise SystemExit(main())
