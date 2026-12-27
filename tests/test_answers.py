"""What stock Alice answers, read in synthetic lines of a station's log."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

import pytest

from alice_mcp import answers

SPOKEN = "alice_response", "draw_animation_directive", "tts_play_placeholder", "listen.VOICE_INPUT"
STREAMED = ("alice_response", "response_stream_start", "tts_play_placeholder",
            "response_stream_placeholder", "listen.VOICE_INPUT")
MUSIC = "alice_response", "tts_play_placeholder", "audio_play"
STOPPED = "divui_hide_view", "tts_play_placeholder", "player_pause", "clear_queue"


def line(text: str) -> str:
    return f"[1853:1869] [2026-01-01 00:00:00.000] [sdk] [info] {text}\n"


def came(*names: str, old: bool = False) -> str:
    """A typed request is answered, as the program of a Mini 1 writes it or that of the others."""
    request = "(xx1b2c3d4e)alice_request.TEXT_INPUT,vins=synthetic"
    does = ";".join(f"(xx{at:08x}){name}{'' if old or '.' in name else '.Glagol'}"
                    for at, name in enumerate(names))
    return line("[directive_sequencer.cpp:661] onHandleDirectiveCompleted " + (
        f"[{request}] {does}" if old else
        f"{request} [{does}] DIALOG_CHANNEL=[(xx5f)listen.VOICE_INPUT]"))


def state(name: str, words: str | None = None) -> str:
    return line(f"[alice_state_machine.cpp:414] onAliceStateChanged: {name}" + (
        "" if words is None else f", recognizedPhrase='да', outputSpeech='{words}'"))


def grown(words: str, last: bool) -> str:
    return line(f"[alice_capability.cpp:2503] Got AliceDeferred Response message: Text={words}, "
                f"IsLast={int(last)}, Cancel=0, ChangedCards: [synthetic,]")


@pytest.fixture(autouse=True)
def soon(monkeypatch: Any) -> None:
    monkeypatch.setattr(answers, "SETTLED_S", 0.1)
    monkeypatch.setattr(answers, "NOTHING_S", 0.3)


def heard(*texts: str, size: int = 1 << 20) -> answers.Answer:
    journal = queue.SimpleQueue[bytes]()
    log = "".join(texts).encode()
    for at in range(0, len(log), size):
        journal.put(log[at:at + size])
    return answers.Answer(journal)


@pytest.mark.parametrize("old", [False, True])
@pytest.mark.parametrize("size", [1 << 20, 7])  # However the station cuts it.
def test_the_words_of_an_answer_are_known_before_she_has_said_them(old: bool, size: int) -> None:
    before = state("LISTENING") + state("BUSY", "Не это") + state("IDLE")
    whole = heard(before, came(*SPOKEN, old=old), state("BUSY"),
                  state("SPEAKING", "В Белгр+аде *+1*, it's\nс<speaker audio='x'>ыро."), size=size)
    assert whole.wait(whole.told, 0.2) and whole.text == "В Белграде +1, it's сыро."
    assert not whole.plays and whole.names[-1] == "listen"
    grows = heard(before, came(*STREAMED, old=old), state("BUSY"), grown("Сейчас +1", False),
                  grown("Сейчас +1, днём", False), state("SPEAKING"), size=size)
    assert not grows.wait(grows.told, 0.2) and grows.text == "Сейчас +1, днём"
    grows.journal.put(grown("Сейчас +1, днём +6.", True).encode())
    assert grows.wait(grows.told, 0.2) and grows.text == "Сейчас +1, днём +6."


def test_what_is_done_without_a_word_is_known_too() -> None:
    done = heard(came("alice_response", "sound_set_level"))
    assert done.wait(done.told, 0.1) and done.text == "" and not done.plays
    assert done.over(pytest.fail)  # There is nothing to end.
    here = heard(line("[local_stack.cpp:313] Response directives=[on_off, tts_play_placeholder]; "
                      "outputSpeech=Включаю"), came("on_off", "tts_play_placeholder"))
    assert here.wait(here.told, 0.1) and here.text == "Включаю"
    # She was to say something, but the log does not tell what.
    lost = heard(came(*SPOKEN), state("BUSY"), state("IDLE"))
    assert not lost.wait(lost.told, 0.1) and lost.wait(lost.told, 1) and lost.text == ""
    late = heard(state("BUSY"), state("IDLE"))
    assert not late.wait(late.told, 0.5) and late.names == []


def test_music_begins_when_she_has_said_her_words() -> None:
    song = heard(came(*MUSIC), state("SPEAKING", "Включаю"))
    assert song.wait(song.told, 0.1) and song.plays
    threading.Timer(0.3, song.journal.put, [state("IDLE").encode()]).start()
    began = time.monotonic()
    assert song.over(pytest.fail) and time.monotonic() - began >= 0.3


def test_she_is_over_once_the_order_to_end_was_carried_out(monkeypatch: Any) -> None:
    answer = heard(came(*SPOKEN), state("SPEAKING", "Да"))
    assert answer.wait(answer.told, 0.1)
    # She has said all of it before that order arrives, and listens in between.
    late = state("IDLE") + state("LISTENING"), came(*STOPPED) + state("IDLE")

    def end() -> None:
        for after, text in zip((0.0, 0.3), late, strict=True):
            threading.Timer(after, answer.journal.put, [text.encode()]).start()

    began = time.monotonic()
    assert answer.over(end) and time.monotonic() - began >= 0.4
    monkeypatch.setattr(answers, "ENDS_S", 0.2)
    monkeypatch.setattr(answers, "SAYS_S", 0.2)
    deaf = heard(came(*SPOKEN), state("SPEAKING", "Да"))
    assert deaf.wait(deaf.told, 0.1) and not deaf.over(lambda: None)
    deaf.journal.put(state("LISTENING").encode())  # Or she has ended by herself.
    assert deaf.over(lambda: None)
    # That she has said something before does not count.
    spared = heard(state("SPEAKING", "Нет"), state("IDLE"), came(*SPOKEN), state("BUSY"))
    assert spared.wait(lambda: bool(spared.names), 0.1) and not spared.over(None)
    spared.journal.put((state("SPEAKING", "Да") + state("LISTENING")).encode())
    assert spared.over(None)
