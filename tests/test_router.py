"""What the model has understood is told to the home in its own words, or not at all."""

import json
import re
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
    ("light_off", "Гаси всюду", "выключи свет везде"),
    ("light_off", "свет дома не нужен больше", None),  # A «не» again.
    ("light_off", "гаси весь дом", "выключи свет везде"),
    ("light_on", "дома темнотища", "включи свет"),
    ("light_on", "зажги весь дом", "включи свет везде"),
    ("light_off", "погаси все лампы", "выключи свет везде"),
    ("light_on", "вруби красненький", "включи красный свет"),
    ("light_on", "в зале хочу синим светом", "включи синий свет в зале"),
    ("light_on", "теплым посвети", "включи теплый свет"),
    ("light_on", "залей комнату красным", "включи красный свет"),
    ("light_on", "а перекрась-ка лампу в зеленый", "включи зеленый свет"),
    ("light_on", "хочу чтобы было красно", "включи красный свет"),
    ("light_on", "смени цвет на синий", "включи синий свет"),
    ("light_on", "слишком темно тут", "включи свет"),
    ("light_on", "зажги верхний свет", "включи свет"),
    ("light_on", "сделай в детской свет", "включи свет в детской"),
    ("light_on", "вруби клубный свет", None), ("light_on", "свет сделай праздничный", None),
    ("heat_on", "включи батарею", "включи обогреватель"),  # As plain as an order can be.
    # Another colour than these, one that is too much, two of them.
    ("light_on", "свет цвета морской волны", None), ("light_on", "слишком белый свет", None),
    ("light_on", "красным или синим посвети", None), ("light_on", "красным потом синим", None),
    ("light_on", "красным синим посвети", None),
    ("brighter", "поярче процентов на двадцать", None), ("dimmer", "свет на минимум", None),
    ("temp_in", "дома тепло", "какая температура дома"),
    ("temp_in", "в детской не холодно", None),  # A «не» may turn all of it round.
    ("light_on", "темно на кухне и в зале", None), ("light_on", "темно на кухне в зале", None),
    ("what_on", "чего там еще работает", "что сейчас включено"),
    ("what_on", "в зале чего горит", "что сейчас включено в зале"),
    ("light_on", "включи свет в зале через час", None),
    ("timer", "курица подгорит минут через пятнадцать",
     "поставь таймер на пятнадцать минут"),
    ("timer", "засеки время", None),
    ("alarm", "завтра вставать в семь", "поставь будильник завтра в семь утра"),
    ("time", "который там час", "который час"), ("date", "какое вчера было число", None),
    ("rain", "завтра польет", "будет ли дождь завтра"), ("rain", "зонт брать", None),
    ("weather_day", "что там в среду с погодой", "какая погода в среду"),
    ("weather", "как там погодка сегодня", "какая погода"),
    ("weather", "что там за окном", "какая погода"),
    # That is the weather of another place, with or without a word before it.
    ("weather", "какая погода златибор", None), ("weather", "златибор погода", None),
    ("weather_day", "погода златибор завтра", None), ("weather", "погода в златиборе", None),
    ("rate", "почем нынче евро", "курс евро"), ("rate", "евро или доллар", None),
    ("rate", "сколько стоил евро год назад", None),
    ("sleep", "выруби радио через полчаса", "выключи музыку через тридцать минут"),
    ("buy_add", "кончилось молоко", None),  # Nothing here tells what it is that is missing.
    ("pc_off", "компьютер надоел", None),  # That would be a loss if it was wrong.
    ("pc_off", "выключи компьютер", "выключи компьютер"),  # But this can mean nothing else.
    # It may have been heating when it was last on.
    ("cool_on", "что-то жарко стало", "включи кондиционер на охлаждение"),
    ("cool_on", "в спальне душно", "включи кондиционер на охлаждение в спальне"),
    ("cool_on", "вруби кондей", "включи кондиционер"),
    ("cool_on", "жарко в зале и в спальне", None),
    ("cool_off", "выруби кондей в зале", "выключи кондиционер в зале"),
    ("heat_off", "глуши батарею в спальне", "выключи обогреватель в спальне"),
    # Whoever has such a thing knows what more is wanted of it.
    ("cool_on", "кондей на двадцать два градуса", "кондей на двадцать два градуса"),
    ("heat_on", "включи обогреватель на минимум", "включи обогреватель на минимум"),
    ("dry_on", "Включи увлажнитель на сорок пять процентов", "осушитель на сорок пять процентов"),
    ("dry_on", "включи осушитель на два часа", "включи осушитель на два часа"),
    # The hub has refused these words, so there is none at home, and the other one is meant.
    ("dry_on", "запусти увлажнитель", "включи осушитель"),
    ("dry_on", "увлажнитель на сорок процентов", "осушитель на сорок процентов"),
    ("dimmer", "приглуши подсветку", None), ("light_off", "гаси ночник", None),
    ("night_on", "зажги ночник", "включи ночник"),
    ("quieter", "сделай потише", "тише"), ("quieter", "сделай посуше", None),
    ("quieter", "говори помедленнее", None), ("louder", "давай повлажнее", None),
    ("facts", "почему небо голубое", None), ("nobody", "да ладно тебе", None)])
def test_a_command_is_said_as_the_home_knows_it(name: str, said: str, order: str | None) -> None:
    assert router.phrase(name, said, NOW) == order
    assert order is None or name in router.DEVICES or router.known(order) == order


def test_a_device_in_some_room_is_left_to_who_knows_where_it_is() -> None:
    seen = {"увлажн": ["dry_on", "dry_off"], "конде": ["cool_on"], "в комн": ["dry_on"]}
    for name, said, order in (
            ("cool_on", "включи-ка кондей в спальне", "включи кондиционер в спальне"),
            ("dry_off", "увлажнитель в зале выключи", "осушитель в зале выключи"),
            ("dry_on", "а запусти увлажнитель в комнате", "включи осушитель"),
            ("dry_on", "увлажнитель через час", None)):  # Somebody has to put that in order.
        assert router.phrase(name, said, NOW, seen) == order


def test_a_place_or_a_thing_that_nobody_names_with_a_command_is_not_lost() -> None:
    seen = {"в комн": ["light_on"], "на улиц": ["temp_out"], "комп": ["pc_on"],
            "в скол": ["alarm_ask"], "пылесос": ["vacuum_on"], "холодильник": ["cool_off"],
            "свет": ["light_on", "light_off"]}
    for name, said, order in (
            ("light_on", "темно в комнате", "включи свет"), ("light_on", "темно в шкафу", None),
            ("light_on", "перекрась в синий", "включи синий свет"),
            ("light_on", "темно на улице", None), ("light_on", "темно на кухне",
                                                   "включи свет на кухне"),
            ("sleep", "погаси комп через час", None),
            ("sleep", "хватит через час", "выключи музыку через час"),
            ("brighter", "сделай экран ярче", None), ("brighter", "свет ярче", None),
            ("brighter", "ярче", "сделай свет ярче"),
            ("pc_on", "комп в игровой режим", "комп в игровой режим"),
            ("timer", "засеки на семь минут", "поставь таймер на семь минут"),
            # What somebody complains of must not get worse.
            ("quieter", "слишком тихо", None), ("louder", "громкая музыка", None),
            ("dimmer", "слишком тускло", None), ("brighter", "ярко", None),
            ("cool_on", "прохладно", None), ("light_off", "папа выключил свет", None),
            ("pc_on", "компьютер включился", None), ("dehumidify", "зачем нужен осушитель", None),
            # Of these it is sure, and wrong: nobody asks for that.
            ("vacuum_on", "я убрался", None), ("vacuum_on", "пылесос грязный", None),
            ("cool_off", "закрой холодильник", None), ("timer", "подожди пять минут", None),
            ("timer", "перемотай на пять минут вперед", None),
            ("time", "сколько можно", None), ("news", "что случилось", None),
            ("date", "какой сегодня лунный день", None),
            ("alarm_ask", "во сколько поезд", None), ("timer_left", "сколько ждать", None),
            ("alarm_ask", "во сколько подъем", "какие у меня будильники"),
            ("cool_on", "я вспотела", "включи кондиционер на охлаждение"),
            ("vacuum_on", "дома грязно", "включи пылесос"),
            ("quieter", "сделай тихо", "тише"), ("quieter", "слишком громко", "тише"),
            ("cool_on", "сделай прохладно", "включи кондиционер на охлаждение")):
        assert router.phrase(name, said, NOW, seen) == order


def test_what_somebody_else_has_understood_has_the_same_details() -> None:
    for said, orders, lost in (
            ("сделай красным", ["включи красный свет"], False),
            ("сделай красненьким", ["включи свет"], True),
            ("свет какой то холодный", ["сделай свет теплее"], False),
            ("свет на сорок процентов", ["яркость света сорок процентов"], False),
            ("свет на сорок процентов", ["включи свет"], True),
            ("погаси везде", ["выключи свет везде"], False),
            ("погаси везде", ["выключи свет"], True), ("темно", ["включи свет"], False),
            ("свет на максимум", ["яркость света сто процентов везде"], True),  # Only here.
            ("погаси все лампы дома", ["выключи свет везде"], False),
            ("свет в режиме для игр", ["включи свет"], True),
            ("свет в режиме для игр", ["включи режим игра"], False),
            ("увлажнитель на сорок", ["включи осушитель"], True),
            ("мне холодно и темно", ["включи свет", "включи обогреватель"], False),
            ("тут тридцать градусов дышать нечем", ["включи кондиционер"], False),
            ("тепло ли в красной комнате", ["какая температура дома"], False),
            ("выключи настольную лампу", ["выключи свет в спальне"], True),  # Whose sleep is that?
            ("теплее в спальне или в зале",
             ["какая температура в зале", "какая температура в спальне"], False),
            ("согрей зал", ["включи обогреватель в зале"], False),
            ("подними меня в половине восьмого", ["поставь будильник на семь тридцать"], False),
            ("подними меня в семь вечера", ["поставь будильник на семь"], True),
            ("подними меня пораньше", ["поставь будильник на шесть"], True),  # Who has said six?
            ("скажи через час про пирог", ["напомни через один час про пирог"], False),
            # Of two times it may be the one or the other, but neither a third nor half of one.
            ("в семь придут гости напомни в шесть достать утку",
             ["напомни в шесть достать утку"], False),
            ("разбуди меня в шесть у меня самолет в девять", ["поставь будильник на шесть"], False),
            ("завтра встреча в десять напомни в девять взять паспорт",
             ["напомни завтра в девять взять паспорт"], False),
            ("завтра встреча в десять напомни в девять взять паспорт",
             ["напомни завтра в восемь взять паспорт"], True),
            ("разбуди меня в шесть вечера у меня самолет в девять",
             ["поставь будильник на шесть утра"], True),
            ("завтра к семи утра включи джаз", ["завтра в семь включи джаз"], False),
            ("завтра к семи утра включи джаз", ["завтра в восемь включи джаз"], True),
            ("каждый день в семь включай свет", ["в семь включи свет"], True),
            ("включи музыку", ["через час включи музыку"], True),
            ("напомни завтра в девять купить хлеб", ["напомни купить хлеб"], True),
            ("если в спальне холодно включи обогреватель",
             ["если в спальне холодно включи обогреватель"], False),
            ("скажи мне про зонт когда уйду", ["напомни про зонт когда уйду"], False),
            ("пропылесось только коридор", ["включи пылесос"], True),
            ("создать список", ["очисти список покупок"], True),
            ("выброси все из списка покупок", ["очисти список покупок"], True),  # Sooner asked.
            ("удали весь список покупок", ["очисти список покупок"], False),
            ("не включай свет", ["включи свет"], True),
            ("не выключай свет а сделай тусклее", ["сделай свет темнее"], False)):
        assert router.garbles(said, orders) is lost
    # If she says what is lost, it is not lost in silence. But nobody may make something up.
    for said, orders, lost in (
            ("включи пылесос на кухне", ["включи пылесос"], False),
            ("включи везде синий свет", ["включи свет"], False),
            ("включи пылесос на кухне", ["включи пылесос в спальне"], True),
            ("включи свет", ["включи свет везде"], True),
            ("создать список", ["очисти список покупок"], True),
            ("не включай свет", ["включи свет"], True),
            ("напомни в девять про чай тихо", ["напомни в десять про чай"], True)):
        assert router.garbles(said, orders, told=True) is lost


def test_nothing_but_what_was_offered_is_a_command() -> None:
    offers = {*re.split(r"; |: |\n", router.offers())}
    assert {"включи [КАКОЙ] свет [в КОМНАТА]", "включи свет на ЧИСЛО процентов [в КОМНАТА]",
            "включи кондиционер на охлаждение [в КОМНАТА]", "- Люди"} < offers
    assert "{" not in "".join(offers)
    for command in ("Включи свет.", "через час выключи свет", "громкость пять", "новости спорта",
                    "завтра в семь включи радио джаз", "в субботу в десять включи пылесос",
                    "если в спальне станет холодно включи обогреватель в спальне",
                    "если на улице станет холодно скажи", "по будням в семь включи свет",
                    "каждый день на закате включи свет в зале", "на закате включи свет",
                    "установи кондиционер на двадцать три градуса в спальне",
                    "осушитель на сорок три процента"):
        assert router.known(command) == command.lower().rstrip(".")
    assert router.known("Сколько будет сто долларов в динарах?")
    for room in ("в комнате", "в", "в везде"):  # A blank that a model has filled with nothing.
        assert router.known("включи свет " + room) == "включи свет"
    # The room in whatever form it was written, but the text of a reminder as it is.
    for command, heard in (("включи обогреватель в зал", "включи обогреватель в зале"),
                           ("какая температура в кухня", "какая температура на кухне"),
                           ("включен ли свет в кабинет", "включен ли свет в кабинете"),
                           ("включена лампочка", "включен ли лампочка"),
                           ("что сейчас включено в спальня", "что сейчас включено в спальне"),
                           ("какие у меня дела на завтра", "какие у меня дела"),
                           ("включи красный свет в кабинете", "включи красный свет в кабинете"),
                           # What is asked at a time is not asked about that time.
                           ("через час какая погода", "через час скажи какая погода"),
                           ("каждое утро в семь новости", "каждое утро в семь скажи новости"),
                           ("каждое утро в семь скажи какая погода на улице",
                            "каждое утро в семь скажи какая погода"),
                           ("в семь расскажи какая погода", "в семь скажи какая погода"),
                           ("напомни завтра купить шторы в детскую",
                            "напомни завтра купить шторы в детскую")):
        assert router.known(command) == heard
    for command in ("", "позвони маме", "сотри все файлы", "не включи свет", "напомни КОГДА ЧТО",
                    "позвони в КОМНАТУ", "не беспокой меня до КОГДА", "включи КАКУЮ музыку",
                    "через сколько полночь", "через час позвони маме", "новости США",
                    "в десять позвони маме", "каждый день в семь закажи такси", "в семь",
                    "если что скажи", "включи пылесос на кухне", "давай поиграем в упражнение",
                    "каждый день в двенадцать включи пылесос в гостиной",
                    "сколько будет сто тысяч под восемнадцать процентов через два года"):
        assert router.known(command) == ""


def test_every_command_on_offer_is_one() -> None:
    means = {"room": "в спальне", "at": "в спальне", "but": "спальни", "source": "из спальни",
             "where": "зал", "city": "токио", "length": "десять минут", "moment": "завтра в семь",
             "day": "завтра", "hour": "девять", "coin": "евро", "money": "сто евро в динарах",
             "what": "чайник", "number": "пять", "topic": "спорта", "command": "включи свет",
             "colour": "синий", "mode": "игра", "kind": "спокойную", "sound": "дождя",
             "dish": "борща", "whom": "маше", "who": "всех", "happens": "в спальне холодно",
             "game": "викторину"}
    for form in sum(router.OFFERS.values(), []):
        command = " ".join(form.format(**means).split())
        assert router.known(command).replace("градус ", "градуса ") == command, form
    bare = {"включи свет", "включи музыку", "выключи музыку", "перенеси музыку в кухню"}
    assert all(router.known(command) for command in bare)


def test_everything_is_switched_off_only_in_the_words_that_somebody_has_said() -> None:
    assert router.phrase("all_off", "Погаси всё, кроме ночника!", NOW) == "погаси все кроме ночника"
    assert not re.search("выключи вс[её]|какое сегодня число", router.offers())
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
    (tmp_path / "router.json").write_text(json.dumps(
        {"pieces": pieces, "names": ["a", "b"], "seen": {"комп": ["b"]}}))
    model = router.Router(tmp_path)
    assert model.seen == {"комп": ["b"]}
    assert model.meant("Темновато, ёж! Ого") == ("b", pytest.approx(0.9))
    assert asked == [[1, 3, 5, 6, 0, 2]]
