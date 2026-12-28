"""What the model has understood is told to the home in its own words, or not at all."""

import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import router

NOW = datetime(2026, 12, 28, 15, 0)  # A Monday.


@pytest.mark.parametrize("name, said, order", [
    ("light_on", "в зале темновато", "включи свет в зале"),
    ("light_off", "Гаси всюду", "выключи свет"),
    ("temp_in", "дома тепло", "какая температура дома"),
    ("temp_in", "в детской не холодно", None),  # A «не» may turn all of it round.
    ("light_on", "темно на кухне и в зале", None), ("light_on", "темно на кухне в зале", None),
    ("light_on", "включи свет в зале через час", None),
    ("timer", "курица подгорит минут через пятнадцать",
     "поставь таймер на пятнадцать минут"),
    ("timer", "засеки время", None),
    ("alarm", "завтра вставать в семь", "поставь будильник завтра в семь утра"),
    ("time", "который там час", "который час"), ("date", "какое вчера было число", None),
    ("rain", "завтра польет", "будет ли дождь завтра"), ("rain", "зонт брать", None),
    ("weather_day", "что там в среду с погодой", "какая погода в среду"),
    ("rate", "почем нынче евро", "курс евро"), ("rate", "евро или доллар", None),
    ("sleep", "выруби радио через полчаса", "выключи музыку через тридцать минут"),
    ("buy_add", "кончилось молоко", None),  # Nothing here tells what it is that is missing.
    ("pc_off", "компьютер больше не нужен", None),  # That would be a loss if it was wrong.
    ("dimmer", "приглуши подсветку", None), ("light_off", "гаси ночник", None),
    ("night_on", "зажги ночник", "включи ночник"),
    ("facts", "почему небо голубое", None), ("nobody", "да ладно тебе", None)])
def test_a_command_is_said_as_the_home_knows_it(name: str, said: str, order: str | None) -> None:
    assert router.phrase(name, said, NOW) == order
    assert order is None or router.known(order) == order


def test_nothing_but_what_was_offered_is_a_command() -> None:
    offers = router.offers()
    assert "включи свет в КОМНАТА" in offers and "{" not in "".join(offers)
    for command in ("Включи свет.", "через час выключи свет", "громкость пять", "новости США"):
        assert router.known(command) == command.lower().rstrip(".")
    assert router.known("Сколько будет сто долларов в динарах?")
    assert router.known("включи свет в комнате") == "включи свет"
    for command in ("", "позвони маме", "сотри все файлы", "не включи свет", "напомни КОГДА ЧТО",
                    "сколько будет сто тысяч под восемнадцать процентов через два года"):
        assert router.known(command) == ""


def test_everything_is_switched_off_only_in_the_words_that_somebody_has_said() -> None:
    assert router.phrase("all_off", "Погаси всё, кроме ночника!", NOW) == "погаси все кроме ночника"
    assert not {"выключи всё", "какое сегодня число"} & {*router.offers()}
    for command in ("выключи всё", "выключи все приборы дома", "через час выключи всё"):
        assert router.known(command) == ""


def test_the_words_are_cut_into_the_pieces_that_the_model_knows(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    numpy = pytest.importorskip("numpy")
    asked: list[list[int]] = []

    class Net:
        def __init__(self, path: str, options: Any, providers: list[str]) -> None:
            assert path == str(tmp_path / "router.onnx") and options.threads == 2

        def run(self, names: None, given: dict[str, Any]) -> list[Any]:
            asked.append(given["ids"][0].tolist())
            return [numpy.array([[0.1, 0.9]], "float32")]

    class Options:
        threads = property(lambda self: self.intra_op_num_threads)
        intra_op_num_threads = 0

        def add_session_config_entry(self, name: str, value: str) -> None: ...

    monkeypatch.setitem(sys.modules, "onnxruntime",
                        SimpleNamespace(SessionOptions=Options, InferenceSession=Net))
    pieces = ["[UNK]", "[CLS]", "[SEP]", "темн", "##о", "##овато", "еж", "е", "##ж"]
    (tmp_path / "router.json").write_text(json.dumps({"pieces": pieces, "names": ["a", "b"]}))
    model = router.Router(tmp_path)
    assert model.meant("Темновато, ёж! Ого") == ("b", pytest.approx(0.9))
    assert asked == [[1, 3, 5, 6, 0, 2]]
