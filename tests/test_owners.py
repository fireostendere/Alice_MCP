"""Acquaintance with the voices of a home; every voice here is a made-up row of numbers."""

from __future__ import annotations

import json
import math
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from alice_mcp import owners

VOICES = {b"sasha": [1.0, 0.1, 0.0, 0.0], b"sasha, later": [0.9, 0.3, 0.1, 0.0],
          b"masha": [0.1, 1.0, 0.0, 0.0], b"both": [1.0, 1.0, 0.0, 0.0],
          b"guest": [0.0, 0.0, 1.0, 0.2], b"noise": [0.0, 0.0, 0.0, 0.0], b"": [0.0] * 4}
REPEATED = [phrase.casefold().replace("?", "").replace(",", "").rstrip(".")
            for phrase in owners.PHRASES]  # As the recognizer writes them.


class Home:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "owners.json"
        self.logged: list[str] = []
        self.asked: list[str] = []
        self.owners = self.started()

    def started(self, kind: str = "model", common: Any = None) -> owners.Owners:
        return owners.Owners(self.path, lambda pcm: VOICES[pcm], kind,
                             lambda event, **fields: self.logged.append(f"{event} {fields}"),
                             common)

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

    def meet(self, *replies: tuple[str, bytes] | None, voice: bytes = b"") -> str:
        return self.talk("давай познакомимся", voice, *replies)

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
    ("узнай мой голос", "who"),
    ("ты меня узнаёшь", "who"), ("узнала меня", "who"), ("кто с тобой говорит", "who"),
    ("кого ты знаешь", "list"), ("кто твой хозяин", "list"),
    ("забудь мой голос", "forget"), ("забудь меня", "forget"),
    ("больше не узнавай меня", "forget"), ("забудь все голоса", "forget all"),
    ("удали все голоса", "forget all"), ("забудь всех", "forget all"),
    ("забудь", None), ("забудь про это", None), ("забудь Сашу", None),  # Nobody is known.
    ("кто я по гороскопу", None), ("познакомь меня с историей Рима", None),
    ("запомни как меня зовут", None), ("меня зовут", None), ("меня зовут в кино и в гости", None),
    ("запомни мой голос за Петрова", None), ("какая погода", None), ("", None)])
def test_only_these_phrases_are_about_acquaintance(
    home: Home, phrase: str, wish: str | None,
) -> None:
    assert home.owners.wish(phrase) == (None if wish is None else (wish, ""))


@pytest.mark.parametrize(("phrase", "wish", "name"), [
    ("Вега, меня зовут Алёна.", "name", "Алёна"), ("меня зовут сан саныч", "name", "Сан Саныч"),
    ("давай познакомимся, меня зовут Саша", "meet", "Саша"),
    ("давай знакомиться я Маша", "meet", "Маша")])
def test_whoever_says_the_name_at_once_is_not_asked_for_it(
    home: Home, phrase: str, wish: str, name: str,
) -> None:
    assert home.owners.wish(phrase) == (wish, name)
    assert home.talk(phrase, b"", *repeats(b"sasha")).startswith(f"Готово, {name},")
    assert home.asked[0].startswith(f"Приятно познакомиться, {name}!")
    assert home.talk(f"меня зовут {name}", b"sasha") == f"Да, {name}, я вас узнаю."


@pytest.mark.parametrize(("said", "name"), [
    ("Саша", "Саша"), ("меня зовут александр", "Александр"), ("я Маша", "Маша"),
    ("зови меня просто Сан Саныч", "Сан Саныч"), ("Оля меня зовут", "Оля"),
    ("да это Алёна очень приятно", "Алёна"), ("Вега, моё имя Пётр.", "Пётр"),
    ("меня зовут мария алло", "Мария"),
    ("", ""), ("меня зовут", ""), ("я не знаю что сказать тебе", ""), ("4 5", "")])
def test_the_name_is_what_is_left_of_the_reply(said: str, name: str) -> None:
    assert owners.named(said) == name


def test_after_a_conversation_the_voice_is_known_by_name(home: Home) -> None:
    assert home.says("кто я", b"sasha").startswith("Я ещё ни с кем не знакома.")
    end = home.meet(("Меня зовут Саша", b"noise"), *repeats(b"sasha"))
    assert end.startswith("Готово, Саша, я запомнила ваш голос. Чем больше вы со мной говорите")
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


def heard(home: Home, name: str) -> float:
    return sum(count for count, *_ in home.owners.voices[name].values())


def test_what_was_said_before_the_phrases_is_learnt_too_if_it_was_that_voice(home: Home) -> None:
    home.meet(("Саша", b"sasha, later"), *repeats(b"sasha"), voice=b"sasha")
    home.meet(("Маша", b"masha"), *repeats(b"masha"), voice=b"sasha")  # «Познакомься с Машей».
    assert (heard(home, "Саша"), heard(home, "Маша")) == (5, 4)


def test_the_sound_of_the_station_is_nobodys_own(home: Home, monkeypatch: Any) -> None:
    station = {b"sasha": [0.9, 0.44, 0.0], b"masha": [0.9, 0.0, 0.44], b"guest": [0.9, -0.3, -0.3],
               b"": [0.0, 0.0, 0.0]}
    monkeypatch.setitem(globals(), "VOICES", station)
    home.meet(("Саша", b""), *repeats(b"sasha"))
    assert home.says("кто я", b"guest").endswith("вы Саша.")  # All of them sound like it.
    for common in ({"mini": [0.9, 0.0, 0.0]}, {"": [0.9, 0.0, 0.0]}):  # Or not measured there.
        home.owners = home.started(common=common)
        sound = home.owners.voices["Саша"].pop("")
        home.owners.voices["Саша"]["mini"] = sound
        assert [home.owners.who(voice, "mini") for voice in (b"sasha", b"guest", b"masha")] == [
            "Саша", "", ""]


def test_the_sound_of_each_model_is_known_for_one_speaker_model() -> None:
    kind = json.loads(owners.COMMON.read_text())["model"]
    rows = owners.common(kind)
    assert set(rows) == {"", "station-mini", "station-mini3", "station-mini3-pro"}
    assert all(len(row) == 192 and 0.4 < math.hypot(*row) < 0.8 for row in rows.values())
    assert owners.common(f"not {kind}") == {}


def test_she_learns_on_from_phrases_that_are_surely_an_owners(
    home: Home, monkeypatch: Any,
) -> None:
    home.meet(("Саша", b""), *repeats(b"sasha"))
    home.meet(("Маша", b""), *repeats(b"masha"))
    assert home.owners.who(b"sasha, later", "pro") == "Саша" and heard(home, "Саша") == 3  # Short.
    monkeypatch.setattr(owners, "LONG_S", 0)
    monkeypatch.setitem(VOICES, b"nearly", [1.0, 0.85, 0.0, 0.0])
    for voice, name in ((b"nearly", "Саша"), (b"both", ""), (b"guest", "")):
        assert home.owners.who(voice, "pro") == name
        assert (heard(home, "Саша"), heard(home, "Маша")) == (3, 3)  # It may be somebody else.
    for _ in range(owners.MOST + 5):
        assert home.owners.who(b"sasha, later", "pro") == "Саша"
    learnt = home.started().voices
    assert learnt["Саша"][""][0] == 3 and learnt["Саша"]["pro"][0] == pytest.approx(owners.MOST)
    assert learnt["Маша"] == {"": learnt["Маша"][""]}
    home.owners.change({"Саша"})  # While such a phrase was measured.
    assert not home.owners.change(set(), more=("Саша", "pro", [1.0, *VOICES[b"sasha"]]))
    assert set(home.started().voices) == {"Маша"}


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


@pytest.mark.parametrize(("name", "whom"), [
    ("Маша", "Маше"), ("Катя", "Кате"), ("Мария", "Марии"), ("Илья", "Илье"), ("Иван", "Ивану"),
    ("Андрей", "Андрею"), ("Игорь", "Игорю"), ("Павел", "Павлу"), ("Алёна", "Алёне"),
    ("Нико", "Нико"), ("Анна Ивановна", "Анне Ивановне"), ("Отец", "Отцу"), ("Мать", "Матери"),
    ("Дочь", "Дочери"), ("Адель", "Адели"), ("Николь", "Николь")])
def test_an_owner_is_addressed_in_the_dative(home: Home, name: str, whom: str) -> None:
    assert owners.to(name) == whom
    home.owners.change(set(), {name: {"": [1, *VOICES[b"sasha"]]}})
    words = whom.lower().replace("ё", "е").split()
    assert home.owners.addressed([*words, "в", "семь"]) == (name, ["в", "семь"])


def test_two_owners_are_addressed_together(home: Home) -> None:
    home.owners.voices = {"Маша": {}, "Иван": {}}
    for said, whom in (("маше и ивану про врача", ("Маша и Иван", "про врача")),
                       ("маше и про врача", ("Маша", "и про врача"))):
        name, rest = home.owners.addressed(said.split())
        assert (name, " ".join(rest)) == whom


def test_words_like_a_name_mean_nobody(home: Home) -> None:
    home.owners.change(set(), {name: {"": [1, *VOICES[b"sasha"]]} for name in ("Маша", "Света")})
    for words in ("машину помыть", "свет выключить", "мама", ""):
        assert home.owners.addressed(words.split()) == ("", words.split())
    assert home.owners.wish("забудь машину") is None
    for said in ("забудь Машу", "удали голос Маши", "Вега, забудь голос Маши"):
        assert home.owners.wish(said) == ("forget them", "Маша")


@pytest.mark.parametrize(("reply", "left"), [
    ("Да, забудь", []), ("нет", ["Маша", "Саша"]), ("", ["Маша", "Саша"]),
    (None, ["Маша", "Саша"])])
def test_all_voices_are_forgotten_only_after_a_question(
    home: Home, reply: str | None, left: list[str],
) -> None:
    home.owners.change(set(), {name: {"": [1, *VOICES[b"sasha"]]} for name in ("Саша", "Маша")})
    said = home.talk("забудь все голоса", b"guest", None if reply is None else (reply, b"guest"))
    assert home.asked == ["Точно забыть все голоса: Маша, Саша?"]
    assert sorted(home.owners.voices) == left and bool(said) is (reply is not None)


def test_only_what_is_on_disk_is_called_known(home: Home) -> None:
    home.owners.path = home.path.parent / "gone" / "owners.json"
    assert home.meet(("Саша", b""), *repeats(b"sasha")).startswith("Не получилось сохранить")
    assert home.owners.voices == {}


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"model": "model"}', '{"model": "other"}',
                                     '{"model": "model", "voices": 1}'])
def test_a_broken_file_does_not_stop_the_program(home: Home, content: str) -> None:
    home.path.write_text(content)
    assert home.started().voices == {} and home.logged == ["unreadable {'file': 'owners.json'}"]


def test_what_was_kept_before_she_learnt_on_is_still_known(home: Home) -> None:
    home.path.write_text(json.dumps({"model": "model", "voices": {"Саша": VOICES[b"sasha"]}}))
    home.owners = home.started()
    assert home.says("кто я", b"sasha, later") == "Узнаю вас по голосу: вы Саша."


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
