"""Acquaintance with the voices of a home; every voice here is a made-up row of numbers."""

from __future__ import annotations

import json
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import owners

VOICES = {b"sasha": [1.0, 0.1, 0.0, 0.0], b"sasha, later": [0.9, 0.3, 0.1, 0.0],
          b"masha": [0.1, 1.0, 0.0, 0.0], b"both": [1.0, 1.0, 0.0, 0.0],
          b"guest": [0.0, 0.0, 1.0, 0.2], b"noise": [0.0, 0.0, 0.0, 0.0]}
REPEATED = [phrase.casefold().replace("?", "").replace(",", "").rstrip(".")
            for phrase in owners.PHRASES]  # As the recognizer writes them.


class Home:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "owners.json"
        self.logged: list[str] = []
        self.asked: list[str] = []
        self.owners = self.started()

    def started(self, kind: str = "model") -> owners.Owners:
        return owners.Owners(self.path, lambda pcm: VOICES[pcm], kind,
                             lambda event, **fields: self.logged.append(f"{event} {fields}"))

    def talk(self, phrase: str, voice: bytes, *replies: tuple[str, bytes] | None) -> str:
        """What she says at last to this phrase, with these replies in turn."""
        wish, waiting = self.owners.wish(phrase), list(replies)
        assert wish is not None

        def ask(text: str) -> tuple[str, bytes] | None:
            self.asked.append(text)
            return waiting.pop(0)

        self.asked.clear()
        said = self.owners.answer(*wish, voice, ask)
        assert waiting == []
        assert "вега" not in "".join([said, *self.asked]).casefold()  # A station would hear it.
        return said

    def meet(self, *replies: tuple[str, bytes] | None) -> str:
        return self.talk("давай познакомимся", b"", *replies)

    def says(self, phrase: str, voice: bytes) -> str:
        """The same without a question of hers, or with a reply in the same voice."""
        try:
            return self.talk(phrase, voice)
        except IndexError:
            assert self.asked == [owners.LONGER]
            return self.talk(phrase, voice, ("что-нибудь подлиннее", voice))


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path)


def repeats(voice: bytes) -> list[tuple[str, bytes]]:
    return [(phrase, voice) for phrase in REPEATED]


@pytest.mark.parametrize(("phrase", "wish"), [
    ("Вега, давай познакомимся.", "meet"), ("давайте знакомиться", "meet"),
    ("познакомься со мной", "meet"), ("я хочу с тобой познакомиться", "meet"),
    ("запомни мой голос", "meet"), ("создай нового хозяина", "meet"),
    ("Кто я?", "who"), ("вега ты знаешь кто я", "who"), ("как меня зовут", "who"),
    ("ты меня узнаёшь", "who"), ("узнала меня", "who"), ("кто с тобой говорит", "who"),
    ("кого ты знаешь", "list"), ("кто твой хозяин", "list"),
    ("забудь мой голос", "forget"), ("забудь меня", "forget"),
    ("забудь", None), ("забудь про это", None), ("забудь Сашу", None),  # Nobody is known.
    ("кто я по гороскопу", None), ("познакомь меня с историей Рима", None),
    ("запомни мой голос за Петрова", None), ("какая погода", None), ("", None)])
def test_only_these_phrases_are_about_acquaintance(
    home: Home, phrase: str, wish: str | None,
) -> None:
    assert home.owners.wish(phrase) == (None if wish is None else (wish, ""))


@pytest.mark.parametrize(("said", "name"), [
    ("Саша", "Саша"), ("меня зовут александр", "Александр"), ("я Маша", "Маша"),
    ("зови меня просто Сан Саныч", "Сан Саныч"), ("Оля меня зовут", "Оля"),
    ("да это Алёна очень приятно", "Алёна"), ("Вега, моё имя Пётр.", "Пётр"),
    ("", ""), ("меня зовут", ""), ("я не знаю что сказать тебе", ""), ("4 5", "")])
def test_the_name_is_what_is_left_of_the_reply(said: str, name: str) -> None:
    assert owners.named(said) == name


def test_after_a_conversation_the_voice_is_known_by_name(home: Home) -> None:
    assert home.says("кто я", b"sasha").startswith("Я ещё ни с кем не знакома.")
    end = home.meet(("Меня зовут Саша", b"noise"), *repeats(b"sasha"))
    assert end == "Готово, Саша, я запомнила ваш голос. Можете спросить меня, кто вы."
    assert home.asked[0] == "Давайте познакомимся. Как вас зовут?"
    assert "Саша" in home.asked[1] and home.asked[1].endswith(owners.PHRASES[0])
    assert home.asked[2:] == list(owners.PHRASES[1:])
    home.meet(("маша", b"noise"), *repeats(b"masha"))
    home.owners = home.started()  # A restart forgets nobody.
    assert home.says("кто я", b"sasha, later") == "Узнаю вас по голосу: вы Саша."
    assert home.says("как меня зовут", b"masha") == "Узнаю вас по голосу: вы Маша."
    for voice in (b"guest", b"both", b"noise"):  # A stranger; like two of them; hardly a sound.
        assert home.says("кто я", voice).startswith("Не узнаю ваш голос.")
    assert home.says("кого ты знаешь", b"guest") == "Я знаю: Маша, Саша."
    assert not any(name in line for line in home.logged for name in ("Саша", "Маша"))
    # A phrase that is too short to tell is followed by a longer one.
    assert home.talk("кто я", b"noise", ("какая завтра погода", b"masha")).endswith("вы Маша.")
    assert home.talk("кто я", b"noise", None) == ""


@pytest.mark.parametrize("correction", [
    [("нет", b""), ("Саша", b"")], [("нет, меня зовут Саша", b"")],
    [("неправильно", b""), ("", b""), ("саша", b"")]])
def test_a_name_that_she_misheard_is_corrected(
    home: Home, correction: list[tuple[str, bytes]],
) -> None:
    end = home.meet(("Паша", b""), (REPEATED[0], b"masha"), *correction, *repeats(b"sasha"))
    assert end.startswith("Готово, Саша,") and set(home.owners.voices) == {"Саша"}
    assert home.asked[-len(REPEATED)].endswith(owners.PHRASES[0])  # From the beginning again.
    assert home.says("кто я", b"sasha") == "Узнаю вас по голосу: вы Саша."


def test_what_was_not_heard_well_is_asked_again(home: Home) -> None:
    first, *others = repeats(b"sasha")
    home.meet(("зовут", b""), ("Саша", b""), ("зонт", b""), first,
              ("что", b""), others[0], (others[1][0], b"guest"), *others[1:])
    assert set(home.owners.voices) == {"Саша"}
    assert home.asked[1] == home.asked[3] == ""  # The end of her own words: she only listens on.
    assert home.asked[5] == f"Не расслышала. Повторите: {owners.PHRASES[1]}"
    assert home.asked[7] == f"Голос звучит иначе. Повторите ещё раз: {owners.PHRASES[2]}"
    assert home.says("кто я", b"guest").startswith("Не узнаю")


@pytest.mark.parametrize(("replies", "end"), [
    ([("", b"")] * 4, "Пока не получается."), ([("Саша", b""), *[("", b"")] * 4], "Пока не"),
    ([("не надо", b"")], "Хорошо, познакомимся в другой раз."),
    ([("Саша", b""), ("хватит", b"")], "Хорошо, познакомимся"), ([None], ""),
    ([("Саша", b""), (REPEATED[0], b"sasha"), None], "")])
def test_nobody_is_met_halfway(home: Home, replies: list[Any], end: str) -> None:
    said = home.meet(*replies)
    assert said.startswith(end) and bool(said) == bool(end)
    assert home.owners.voices == {} and not home.path.exists()


def test_one_voice_has_one_name_and_a_second_meeting_replaces_the_first(home: Home) -> None:
    home.meet(("Паша", b""), *repeats(b"sasha"))
    home.meet(("Маша", b""), *repeats(b"masha"))
    end = home.meet(("Саша", b""), *repeats(b"sasha, later"))
    assert "Раньше я знала этот голос под именем Паша, его больше нет." in end
    assert set(home.owners.voices) == {"Саша", "Маша"}
    assert "Раньше" not in home.meet(("Саша", b""), *repeats(b"guest"))
    assert home.asked[1].startswith("Саша у меня уже есть, выучу этот голос заново. Если вы др")
    assert home.says("кто я", b"guest").endswith("вы Саша.")


def test_a_voice_is_forgotten_by_itself_or_by_name(home: Home) -> None:
    home.meet(("Саша", b""), *repeats(b"sasha"))
    home.meet(("Алёна", b""), *repeats(b"masha"))
    assert "забудь Сашу" in home.says("забудь мой голос", b"guest")
    assert home.says("забудь мой голос", b"sasha") == "Хорошо, больше не знаю этот голос: Саша."
    assert set(home.started().voices) == {"Алёна"}
    assert home.owners.wish("забудь Сашу") is None and home.owners.wish("забудь обо всём") is None
    assert home.says("забудь Алену", b"guest") == "Хорошо, больше не знаю этот голос: Алёна."
    assert home.started().voices == {}


def test_only_what_is_on_disk_is_called_known(home: Home) -> None:
    home.owners.path = home.path.parent / "gone" / "owners.json"
    assert home.meet(("Саша", b""), *repeats(b"sasha")).startswith("Не получилось сохранить")
    assert home.owners.voices == {}


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"model": "model"}', '{"model": "other"}',
                                     '{"model": "model", "voices": 1}'])
def test_a_broken_file_does_not_stop_the_program(home: Home, content: str) -> None:
    home.path.write_text(content)
    assert home.started().voices == {} and home.logged == ["unreadable {'file': 'owners.json'}"]


def test_numbers_of_another_model_are_not_compared(home: Home) -> None:
    home.meet(("Саша", b""), *repeats(b"sasha"))
    assert set(json.loads(home.path.read_text())["voices"]) == {"Саша"}
    assert home.started("another").voices == {}
    assert home.logged[-1] == "owners of another model {'count': 1}"


def test_the_silence_around_a_phrase_is_left_out() -> None:
    def tone(milliseconds: int, level: int) -> bytes:
        return array("h", [level, -level] * (milliseconds * 8)).tobytes()

    part = owners.spoken_part(tone(800, 100) + tone(600, 3000) + tone(200, 50) + tone(300, 900)
                              + tone(1500, 100) + b"\0")
    assert 1100 <= len(part) / 16 <= 1330
    assert len(owners.spoken_part(tone(500, 0))) == 8000 and len(owners.spoken_part(b"")) == 0


def test_the_model_measures_only_what_was_spoken(tmp_path: Path, monkeypatch: Any) -> None:
    class Stream:
        def accept_waveform(self, rate: int, samples: list[float]) -> None:
            self.heard = rate, len(samples), max(samples)

        def input_finished(self) -> None:
            pass

    class Library:
        dim = 3
        SpeakerEmbeddingExtractorConfig = dict
        create_stream = Stream
        is_ready: Callable[..., bool] = staticmethod(lambda stream: stream.heard[1] > 4000)
        compute: Callable[..., Any] = staticmethod(lambda stream: iter(stream.heard))

        @classmethod
        def SpeakerEmbeddingExtractor(cls, config: dict[str, Any]) -> Any:  # noqa: N802
            assert config == {"model": str(tmp_path / "m.onnx"), "num_threads": 1}
            return cls

    monkeypatch.setattr(owners.importlib, "import_module", lambda name: Library)
    (tmp_path / "m.onnx").write_bytes(b"synthetic")
    numbers, kind = owners.model(tmp_path / "m.onnx")
    assert numbers(array("h", [16384] * 8000).tobytes()) == [16000, 8000, 0.5]
    assert numbers(b"\1\0" * 100) == [0.0] * 3 and len(kind) == 64
