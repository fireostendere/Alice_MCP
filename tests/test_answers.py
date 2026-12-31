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
PAUSED = "alice_response", "draw_animation_directive", "playback_pause"
CALLED = "[alice_capability.cpp:604] onPhraseSpotted: синтетика"


def line(text: str) -> str:
    return f"[1853:1869] [2026-01-01 00:00:00.000] [sdk] [info] {text}\n"


def came(*names: str, old: bool = False, plays: bool = False, typed: bool = True) -> str:
    """A typed request is answered, as the program of a Mini 1 writes it or that of the others. Or
    one that the station makes by itself."""
    request = (f"(xx1b2c3d4e)alice_request.{'TEXT_INPUT' if typed else '@@synthetic_get_next'},"
               "vins=synthetic")
    does = ";".join(f"(xx{at:08x}){name}{'' if old or '.' in name else '.Glagol'}"
                    for at, name in enumerate(names))
    return line("[directive_sequencer.cpp:661] onHandleDirectiveCompleted " + (
        f"[{request}] {does}" if old else f"{request} [{does}]")
        + " CONTENT_CHANNEL=[(xx5e)audio_play;(xx5d)alice_request.synthetic]" * plays
        + " DIALOG_CHANNEL=[(xx5f)listen.VOICE_INPUT]" * (not old))


def state(name: str, words: str | None = None) -> str:
    return line(f"[alice_state_machine.cpp:414] onAliceStateChanged: {name}" + (
        "" if words is None else f", recognizedPhrase='да', outputSpeech='{words}'"))


def grown(words: str | int, last: bool) -> str:
    """A Mini 1 notes them all. The others note only the size of what is longer than 100 bytes."""
    text = f"Text={words}" if isinstance(words, str) else f"TextSize={words}"
    return line(f"[alice_capability.cpp:2503] Got AliceDeferred Response message: {text}, "
                f"IsLast={int(last)}, Cancel=0, ChangedCards: [synthetic,]")


def linked(*, refused: bool) -> str:
    """What a station notes about Home Assistant's link to it: once its key is too old, the next
    order is refused and the link begins anew."""
    return (line("[glagol_ws_server.cpp:338] Wrong client: Invalid token")
            + line("{WSServer::access::disconnect} Disconnect close local:[4000,Invalid token]")
            ) * refused + line("{WSServer::access::connect} WebSocket Connection localhost:49924 "
                               'v13 "HomeAssistant/2026.1.0 aiohttp/3.0.0 Python/3.14" / 101')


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


def test_long_words_that_grow_are_not_in_the_log_of_every_station() -> None:
    long = heard(came(*STREAMED), state("BUSY"), grown("Байкал — озеро.", False), grown(263, False),
                 state("SPEAKING"))
    assert not long.wait(long.told, 0.2)
    long.journal.put(grown(389, True).encode())
    assert long.wait(long.told, 0.2) and long.hidden and long.text == ""
    short = heard(came(*STREAMED), state("BUSY"), grown("Байкал — озеро.", True))
    assert short.wait(short.told, 0.2) and not short.hidden and short.text


def test_what_is_typed_on_a_mini_1_is_answered_in_writing_only() -> None:
    written = heard(came("alice_response", "response_stream_start", "response_stream_placeholder",
                         old=True), state("BUSY"))
    assert not written.wait(written.told, 0.2)
    written.journal.put((grown("Париж.", False) + grown("Париж. Он стоит на Сене.", True)).encode())
    assert written.wait(written.told, 0.2) and written.text == "Париж. Он стоит на Сене."
    assert written.over(pytest.fail)  # She makes no sound that would have to end.


def test_a_station_without_a_connection_will_not_answer() -> None:
    failed = line("[ws.cpp:92] onConnectionFailure 0xec NetworkError: Timer Expired")
    answer = heard(failed)
    answer.wait(lambda: False, 0.1)
    assert not answer.lost  # That was about something else.
    answer = heard(line("addDirectives (xx1b2c3d4e)alice_request.TEXT_INPUT") + failed)
    assert answer.wait(lambda: answer.lost, 1) and not answer.told()
    answer = heard(line("addDirectives (xx1b2c3d4e)alice_request.TEXT_INPUT") + failed
                   + came(*SPOKEN) + state("SPEAKING", "Два"))
    assert answer.wait(answer.told, 1) and not answer.lost and answer.text == "Два"


def test_a_request_that_the_station_has_refused_is_known() -> None:
    assert not heard(linked(refused=False)).wait(lambda: False, 0.1)
    old = heard(linked(refused=True))
    assert old.wait(lambda: old.refused, 0.2) and not old.arrived
    # Somebody else's link: this request has come through.
    fine = heard(line("routeDirective (xx1)alice_request.TEXT_INPUT via AliceCapability"),
                 linked(refused=True))
    assert not fine.wait(lambda: fine.refused, 0.2) and fine.arrived
    new = heard(linked(refused=False))
    assert not new.wait(lambda: new.refused, 0.2)


def test_somebody_who_calls_alice_is_to_hear_her() -> None:
    asked = heard(came(*STREAMED), state("BUSY"), line(CALLED), state("LISTENING"))
    with pytest.raises(answers.Called):
        asked.wait(asked.told, 0.2)
    ends = heard(came(*SPOKEN), state("SPEAKING", "Да"))
    assert ends.wait(ends.told, 0.1)
    with pytest.raises(answers.Called):
        ends.over(lambda: ends.journal.put(line(CALLED).encode()))


def test_what_plays_beside_an_answer_is_seen() -> None:
    for old in (False, True):
        for plays in (False, True):
            answer = heard(came(*SPOKEN, old=old, plays=plays), state("SPEAKING", "Да"))
            assert answer.wait(answer.told, 0.1) and answer.music is plays and not answer.plays


def test_she_is_not_told_to_end_before_her_first_word(monkeypatch: pytest.MonkeyPatch) -> None:
    # «Стоп» would go to Yandex then, and «повтори» would repeat that.
    monkeypatch.setattr(answers, "BEGINS_S", 0.5)
    for speaks in (True, False):  # Nor is that waited for without end.
        answer, told = heard(came(*STREAMED), state("BUSY"), grown(263, True)), list[float]()
        assert answer.wait(answer.told, 0.1)
        began = time.monotonic()
        if speaks:
            threading.Timer(0.2, answer.journal.put, [state("SPEAKING").encode()]).start()

        def end(answer: answers.Answer = answer, told: list[float] = told,
                began: float = began) -> None:
            told.append(time.monotonic() - began)
            answer.journal.put((came(*STOPPED) + state("IDLE")).encode())

        assert answer.over(end)
        assert 0.2 <= told[0] < 0.4 if speaks else told[0] >= 0.5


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
    assert song.over(pytest.fail) and time.monotonic() - began >= 0.29


@pytest.mark.parametrize("old", [False, True])
def test_the_station_may_ask_for_the_answer_itself(old: bool) -> None:
    """So it is with sounds and books: first comes only the order to ask for what is to play."""
    before = came(*MUSIC, old=old, typed=False)  # Something else that was playing.
    more = "alice_request.@@synthetic_get_next" if old else "start_text_input_directive"
    forward = "alice_response", more
    sound = heard(before, state("SPEAKING", "Не это"), state("IDLE"), came(*forward, old=old),
                  state("BUSY"))
    assert not sound.wait(sound.told, 0.1) and sound.names == [] and sound.arrived
    # A Mini 1 does not note the words then, which nobody needs: what plays speaks for itself.
    sound.journal.put((came(*forward, old=old, typed=False) + came(
        *MUSIC, more, old=old, typed=False)
        + state("SPEAKING", None if old else "Включаю")).encode())
    assert sound.wait(sound.told, 0.1) and sound.plays
    # What follows is asked for at once.
    threading.Timer(0.3, sound.journal.put, [(state("IDLE") + came(
        "alice_response", "audio_play", old=old, typed=False)).encode()]).start()
    began = time.monotonic()
    assert sound.over(pytest.fail) and time.monotonic() - began >= 0.29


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
    # She may have fallen silent before the order to end comes: then nothing changes any more.
    silent = heard(came(*SPOKEN), state("SPEAKING", "Да"), state("LISTENING"), state("IDLE"))
    assert silent.wait(silent.told, 0.1)
    assert silent.over(lambda: silent.journal.put(came(*STOPPED).encode()))
    lost = heard()  # Or the request never came, but that order did.
    assert lost.over(lambda: lost.journal.put(came(*STOPPED).encode()))
    # Nothing has come of the request, nor of the order: there is nothing to wait for.
    monkeypatch.setattr(answers, "SAYS_S", 60.0)
    assert not heard().over(lambda: None)
    monkeypatch.setattr(answers, "SAYS_S", 0.2)
    # That she has said something before does not count.
    spared = heard(state("SPEAKING", "Нет"), state("IDLE"), came(*SPOKEN), state("BUSY"))
    assert spared.wait(lambda: bool(spared.names), 0.1) and not spared.over(None)
    spared.journal.put((state("SPEAKING", "Да") + state("LISTENING")).encode())
    assert spared.over(None)
