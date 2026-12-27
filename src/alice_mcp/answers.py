"""What the station's own Alice answers, read in the log of the station's own program.

On all three models that notes, 0.05-0.3 s before the first sound, the words of an answer, whole
or growing while they are still being made; before them all that it was told to do for this
request, and after them what Alice does. So «Вега» says these words herself, and nobody hears
Alice (docs/SMART_HOME.md). They stay in RAM and are never logged.
"""

from __future__ import annotations

import queue
import re
import time
from collections.abc import Callable

# A typed request is answered: the names of all that the station does now, in their order. Else
# what Alice does since.
EVENTS = re.compile(rb"Completed \[?\(\w+\)alice_request\.TEXT_INPUT\S* \[?(\S*)[^\n]*\n"
                    rb"|onAliceStateChanged: ([A-Z]+)")
GROWS = re.compile(rb"Got AliceDeferred Response message: Text=(.*?), IsLast=([01]), ", re.DOTALL)
SPEAKS = re.compile(rb"onAliceStateChanged: SPEAKING[^\n]*?outputSpeech='(.*?)'\n", re.DOTALL)
# What the station has answered without the cloud stands before all this, mostly without a word.
LOCAL = re.compile(rb"Response directives=\[[^\]\n]*\]; outputSpeech=([^\n]*)\n")
WORDS, STREAM = "tts_play_placeholder", "response_stream_start"
AFTER_WORDS = {"response_stream_placeholder", "listen"}  # Nothing that has to be waited for.
# She is idle for a moment between two requests, too, and before her words.
SETTLED_S, NOTHING_S = 0.15, 1.0
ENDS_S, SAYS_S = 5.0, 12.0  # She has fallen silent by then, or has said all of it.
# Marks for her own voice and for the eye.
UNSPOKEN = re.compile(r"<[^<>]*>|\+(?=[аеёиоуыэюя])|[*_#`~|]", re.IGNORECASE)


class Answer:
    """The one to the first typed request in this log."""

    def __init__(self, journal: queue.SimpleQueue[bytes]) -> None:
        self.journal, self.log = journal, b""
        self.names: list[str] = []
        self.text, self.whole = "", False  # Whether nothing more is to come.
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
                self._read()
            except queue.Empty:
                pass
        return True

    def _read(self) -> None:
        events = list(EVENTS.finditer(self.log))
        if len(events) > len(self.events):
            self.events, self.since = events, time.monotonic()
        came = next((event for event in events if event[2] is None), None)
        if self.whole or came is None:
            return
        self.names = re.findall(r"\)([a-z_]+)", came[1].decode())
        words, self.whole = b"", WORDS not in self.names
        if (said := LOCAL.search(self.log, 0, came.end())) or STREAM not in self.names and (
                said := SPEAKS.search(self.log, came.end())):
            words, self.whole = said[1], True
        for grown, last in [] if self.whole else GROWS.findall(self.log, came.end()):
            words, self.whole = grown, last == b"1"
        self.text = " ".join(UNSPOKEN.sub("", words.decode("utf-8", "replace")).split())

    def idle(self, seconds: float, place: int = 0) -> bool:
        """For so long she has done nothing, after a request that came later than this place."""
        return (time.monotonic() - self.since > seconds
                and any(event[2] is None and event.start() >= place for event in self.events)
                and self.events[-1][2] == b"IDLE")

    @property
    def plays(self) -> bool:
        """The answer is what sounds now, like music, and not her words."""
        return any("play" in name for name in self.names if name != WORDS)

    def told(self) -> bool:
        """Whether all of it is known."""
        return self.whole or self.idle(NOTHING_S)

    def over(self, end: Callable[[], object] | None) -> bool:
        """Until she is silent. `end` makes her so, unless there is none or something is still to
        be done after her words. False if that is not known."""
        after = self.names[self.names.index(WORDS) + 1:] if WORDS in self.names else self.names
        if end is None or self.whole and (self.plays or set(after) - AFTER_WORDS):
            return WORDS not in self.names or self.wait(self._said, SAYS_S)
        place = len(self.log)
        end()
        return (self.wait(lambda: self.idle(SETTLED_S, place), ENDS_S)
                or self.wait(self._said, SAYS_S))

    def _said(self) -> bool:
        states = [event[2] for event in self.events]
        states = states[states.index(None):] if None in states else []  # Since she was asked.
        return self.idle(NOTHING_S) or b"SPEAKING" in states and states[-1] in {
            b"IDLE", b"LISTENING"}
