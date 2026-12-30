"""What the station's own Alice answers, read in the log of the station's own program.

On all three models that notes, 0.05-0.3 s before the first sound, the words of an answer, whole
or growing while they are still being made; before them all that it was told to do for this
request, and after them what Alice does. Of words that grow a Mini 3 and a Mini 3 Pro note no
more than their size once they are longer than 100 bytes; what she says at once is there as a
whole, and that is how she repeats an answer. So «Вега» says these words herself, and nobody
hears Alice (docs/SMART_HOME.md). They stay in RAM and are never logged.
"""

from __future__ import annotations

import itertools
import queue
import re
import time
from collections.abc import Callable

# A request that was typed is answered, or one that the station has made by itself: the names of
# all that it does now, in their order. Else what Alice does since.
EVENTS = re.compile(rb"Completed \[?\(\w+\)alice_request\.(?:(?P<typed>TEXT_INPUT)|@@)\S* \[?"
                    rb"(?P<does>\S*)(?P<beside>[^\n]*)\n|onAliceStateChanged: (?P<state>[A-Z]+)")
# Only this: the station asks by itself for what is to play, and that is the answer. A Mini 1 has
# the second name.
FORWARD = ["start_text_input_directive"], ["alice_request"]
GROWS = re.compile(rb"Got AliceDeferred Response message: Text(=(?P<text>.*?)|Size=\d+), "
                   rb"IsLast=(?P<last>[01]), ", re.DOTALL)
SPEAKS = re.compile(rb"onAliceStateChanged: SPEAKING[^\n]*?outputSpeech='(.*?)'\n", re.DOTALL)
# What the station has answered without the cloud stands before all this, mostly without a word.
LOCAL = re.compile(rb"Response directives=\[[^\]\n]*\]; outputSpeech=([^\n]*)\n")
# The key of Home Assistant's link to the station was too old. What came with it is not done, and
# the link begins anew by itself.
REFUSED = re.compile(rb"Wrong client: Invalid token.*WebSocket Connection [^\n]*HomeAssistant",
                     re.DOTALL)
# The station cannot reach Yandex, and gives a request up only after 15 s. Now and then, about once
# an hour, one of its connections breaks while all is well.
FAILED = b"onConnectionFailure "
WORDS, STREAM = "tts_play_placeholder", "response_stream_start"
AFTER_WORDS = {"response_stream_placeholder", "listen"}  # Nothing that has to be waited for.
# She is idle for a moment between two requests, too, and before her words.
SETTLED_S, NOTHING_S = 0.15, 1.0
ENDS_S, SAYS_S = 3.0, 12.0  # She has fallen silent by then, or has said all of it.
BEGINS_S = 1.0  # Mostly it takes 0.2 s from the text to the sound.
# Marks for her own voice and for the eye.
UNSPOKEN = re.compile(r"<[^<>]*>|\+(?=[аеёиоуыэюя])|[*_#`~|]", re.IGNORECASE)


def _names(event: re.Match[bytes]) -> list[str]:
    return re.findall(r"\)([a-z_]+)", event["does"].decode())


class Called(Exception):
    """Somebody has called Alice by her own name since, and is to hear her."""


class Answer:
    """The one to the first typed request in this log."""

    def __init__(self, journal: queue.SimpleQueue[bytes]) -> None:
        self.journal, self.log = journal, b""
        self.names: list[str] = []
        self.text, self.whole = "", False  # Whether nothing more is to come,
        self.hidden = self.music = False  # the log has only its size, something plays meanwhile.
        self.events: list[re.Match[bytes]] = []
        self.since = time.monotonic()  # When the last of them came.

    def wait(self, done: Callable[[], bool], seconds: float) -> bool:
        """Until this is so. False if it was not in time."""
        late = time.monotonic() + seconds
        while not done():
            if time.monotonic() > late:
                return False
            try:
                self.log += self.journal.get(timeout=0.05)
            except queue.Empty:
                continue
            if b"onPhraseSpotted" in self.log:
                raise Called
            self._read()
        return True

    def _read(self) -> None:
        events = list(EVENTS.finditer(self.log))
        if len(events) > len(self.events):
            self.events, self.since = events, time.monotonic()
        done = iter([event for event in events if event["state"] is None])
        came = next((event for event in done if event["typed"]), None)
        while came is not None and [name for name in _names(came) if name != "alice_response"
                                    ] in FORWARD:
            came = next((event for event in done if not event["typed"]), None)
        if self.whole or came is None:
            return
        self.names = _names(came)
        self.music = b"CONTENT_CHANNEL=[" in came["beside"]
        words, self.whole = b"", self.plays or not {WORDS, STREAM} & set(self.names)
        if (said := LOCAL.search(self.log, 0, came.end())) or STREAM not in self.names and (
                said := SPEAKS.search(self.log, came.end())):
            words, self.whole = said[1], True
        for grown in () if self.whole else GROWS.finditer(self.log, came.end()):
            words, self.hidden = grown["text"] or b"", grown["text"] is None
            self.whole = grown["last"] == b"1"
        self.text = " ".join(UNSPOKEN.sub("", words.decode("utf-8", "replace")).split())

    @property
    def arrived(self) -> bool:
        return b"alice_request.TEXT_INPUT" in self.log

    @property
    def refused(self) -> bool:
        """It has never come to Alice, and may be asked again."""
        return not self.arrived and REFUSED.search(self.log) is not None

    @property
    def lost(self) -> bool:
        """It has not come to Yandex, and most likely never will."""
        return not self.names and FAILED in self.log.partition(b"alice_request.TEXT_INPUT")[2]

    @property
    def plays(self) -> bool:
        """The answer is what sounds now, like music, and not her words."""
        return any("play" in name for name in self.names if name != WORDS)

    def told(self) -> bool:
        """Whether all of it is known."""
        return self.whole or self._nothing()

    def over(self, end: Callable[[], object] | None) -> bool:
        """Until she is silent. `end` makes her so, unless there is none or something is still to
        be done after her words. False if that is not known."""
        after = self.names[self.names.index(WORDS) + 1:] if WORDS in self.names else self.names
        if end is None or self.whole and (self.plays or set(after) - AFTER_WORDS):
            return WORDS not in self.names or self.wait(self._said, SAYS_S)
        if self.whole and WORDS in self.names:
            # While she is silent «стоп» goes to Yandex, and «повтори» would repeat that.
            self.wait(lambda: b"SPEAKING" in self._states(), BEGINS_S)
        place = len(self.log)
        end()
        return (self.wait(lambda: self._ended(place), ENDS_S)
                or bool(self.names) and self.wait(self._said, SAYS_S))

    def _nothing(self) -> bool:
        """She was asked and has fallen idle since, for so long already."""
        return (bool(self.names) and self._states()[-1:] == [b"IDLE"]
                and time.monotonic() - self.since > NOTHING_S)

    def _ended(self, place: int) -> bool:
        """The order that came later than this place was carried out, and she is idle since then or
        was so before."""
        states = [event["state"] for event in self.events if event["state"]]
        return (any(event["typed"] and event.start() >= place for event in self.events)
                and states[-1:] in ([], [b"IDLE"])
                # What only has to be repeated was being said: she has nothing else to begin.
                and (self.hidden or time.monotonic() - self.since > SETTLED_S))

    def _said(self) -> bool:
        states = self._states()
        return self._nothing() or b"SPEAKING" in states and states[-1] in {b"IDLE", b"LISTENING"}

    def _states(self) -> list[bytes]:
        """What she has done since she was asked."""
        since = itertools.dropwhile(lambda event: not event["typed"], self.events)
        return [event["state"] for event in since if event["state"]]
