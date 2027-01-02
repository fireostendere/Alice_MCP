"""The 3D printer: what is asked about it, what she says to that, and what she tells by herself."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from alice_mcp import printer, wishes

NOW = datetime(2026, 12, 23, 16, 41, 20, 700000)
PHRASES = {
"left": """
    сколько осталось печатать, сколько еще печатать, сколько еще осталось печатать, сколько
    осталось до конца печати, сколько там осталось печатать, сколько осталось принтеру, сколько
    еще печатать принтеру, сколько будет еще печатать принтер, когда закончится печать, когда
    закончит принтер, когда допечатает принтер, когда допечатает, когда принтер допечатает, во
    сколько закончится печать, во сколько закончит печатать принтер, через сколько закончится
    печать, через сколько допечатает, долго еще печатать, долго еще будет печатать, долго еще
    принтеру печатать, долго ли еще принтер будет печатать, а долго там еще печатать, сколько
    времени осталось печатать, сколько времени осталось до конца печати, сколько минут осталось
    печатать, сколько часов еще печатать, когда будет готова печать, когда будет готова деталь
    на принтере, когда деталь допечатается, когда допечатается деталь, когда допечатается
    модель, сколько печататься еще будет, скоро допечатает, скоро ли закончится печать, скоро
    принтер закончит, принтер скоро закончит, печать скоро закончится, вега слушай а сколько там
    еще печатать осталось, подскажи сколько осталось печатать принтеру, скажи пожалуйста когда
    закончится печать, до скольки будет печатать принтер, сколько ему еще печатать, сколько
    осталось на принтере, что там с печатью сколько осталось, сколько осталось три д принтеру,
    сколько осталось три d принтеру, успеют ли допечатать до вечера,
    сколько осталось печатать три дэ принтеру, когда закончит печатать 3d принтер, к какому
    времени допечатает принтер, успеет ли допечатать до вечера, на сколько еще печати, время до
    конца печати, сколько еще ждать печать, сколько еще ждать принтер, когда он уже допечатает,
    сколько еще этот принтер будет печатать, сколько там еще будет печататься деталь, через
    сколько будет готова деталь на принтере, через сколько минут закончится печать, сколько еще
    времени печатать, сколько еще часов будет печатать принтер, а когда печать то закончится,
    когда примерно закончится печать, печать надолго, надолго там еще печать, много осталось
    печатать, много там еще печатать, осталось печатать сколько, печатать долго еще, сколько до
    конца печати, сколько минут до конца печати, сколько времени до окончания печати, сколько
    принтеру осталось, сколько принтеру еще работать, когда принтер освободится, когда можно
    будет забрать деталь с принтера, успеет принтер до ночи, когда напечатается, когда все
    напечатается""",
"share": """
    сколько процентов напечатано, сколько процентов напечатал принтер, на сколько процентов
    напечатано, на сколько процентов готова печать, какой процент печати, сколько процентов
    печати готово, сколько уже напечатано, сколько уже напечатал принтер, какой прогресс печати,
    прогресс печати, много уже напечатал, много напечатано, половину уже напечатал, сколько
    процентов на принтере, на каком проценте печать, на каком проценте принтер, сколько
    процентов готово на принтере, насколько готова печать, насколько готова деталь, сколько
    готово на принтере, сколько процентов уже допечатал, напечатано сколько процентов, половина
    уже напечаталась""",
"how": """
    как там принтер, как там печать, как дела у принтера, как дела с печатью, как печать, как
    принтер, как продвигается печать, как идет печать, ну что там принтер, что там с принтером,
    что там с печатью, что с принтером, что с печатью, что делает принтер, чем занят принтер,
    принтер работает, принтер печатает, принтер еще печатает, печатает ли принтер, работает ли
    принтер, а принтер печатает сейчас, идет ли печать, печать идет, печать еще идет, все ли
    нормально с печатью, с печатью все в порядке, с принтером все хорошо, принтер не завис,
    принтер живой, статус принтера, статус печати, состояние принтера, проверь принтер, посмотри
    как там принтер, глянь что там с печатью, доложи о печати, почему принтер не печатает,
    почему принтер остановился, почему остановилась печать, что у нас с принтером, что там на
    принтере, как поживает принтер, как успехи у принтера, как там дела с деталью на принтере,
    печатается, печатается еще, что случилось с принтером, что с принтером случилось, принтер
    стоит или работает, принтер не печатает, расскажи про печать, печать на паузе, печать не
    остановилась, не сломалась ли печать, у принтера все хорошо, принтер что делает""",
"what": """
    что печатает принтер, что сейчас печатает принтер, что там печатает принтер, что печатается,
    что сейчас печатается, что на принтере печатается, что мы печатаем, что печатаем, какой файл
    печатает принтер, какой файл печатается, какую деталь печатает принтер, какая модель сейчас
    печатается, что за деталь печатается, а что там принтер сейчас печатает, что на печати, что
    там на печати, что мы сейчас печатаем на принтере, как называется файл который печатается""",
"done": """
    печать закончилась, печать закончена, печать уже закончилась, закончилась ли печать,
    закончилась печать, допечатал ли принтер, принтер допечатал, допечатал, принтер уже
    допечатал, принтер закончил, принтер закончил печатать, закончил ли принтер печатать,
    допечаталось, допечаталась деталь, деталь готова, напечаталось, напечаталась деталь, печать
    готова, готова ли печать, все напечаталось, принтер еще не закончил, ну что допечатал,
    печать завершена, печать завершилась, печать окончена, закончила ли печать, принтер готов,
    принтер закончил работу, закончил печатать, уже допечатал, все допечаталось, деталь
    допечаталась, печать еще не закончилась, напечатал""",
"heat": """
    какая температура стола, какая температура сопла, какая температура на принтере, какая
    температура принтера, какая температура у стола принтера, температура сопла, температура
    стола, сколько градусов стол, сколько градусов сопло, до скольки нагрелось сопло, сопло
    нагрелось, стол нагрелся, принтер нагрелся, принтер остыл, стол остыл, стол уже остыл,
    остыло ли сопло, горячее ли сопло, какая температура экструдера, сколько градусов на столе
    принтера, нагрелся ли принтер, до какой температуры нагрелся стол, сколько сейчас градусов
    на сопле, какая сейчас температура у сопла, нагрелось ли сопло, на принтере стол уже
    холодный, принтер уже холодный, можно снимать деталь стол остыл, сколько градусов на столе""",
"hands": """
    останови печать, останови принтер, отмени печать, прекрати печать, поставь печать на паузу,
    поставь принтер на паузу, приостанови печать, продолжи печать, возобнови печать, запусти
    печать, начни печать, напечатай еще раз, перестань печатать, хватит печатать, отмени задание
    на принтере, пауза печати, поставь на паузу принтер, сними печать с паузы, выключи печать,
    прерви печать, запусти печать заново, отмени печать на принтере, продолжай печатать,
    останови три д печать""",
}
OTHERS = """
    мне уходить надо сколько осталось печатать, принтер включен, сколько осталось ждать, сколько
    стоит печать, сколько стоит три д печать, когда допечатают книгу, что на принтере лежит, как
    называется принтер, сколько весит принтер, какая у принтера скорость, какой у нас принтер,
    что ты думаешь о печати, что такое печать, почему стол холодный, кто остановил принтер,
    подними температуру стола до семидесяти, поставь температуру сопла двести, почему стоит
    очередь, что у нас готово на ужин, все готово, ужин готов, задание готово, файл готов,
    включен ли принтер, принтер выключен, какая температура пищи, сколько процентов батареи на
    телефоне, половина шестого, много осталось, долго еще, когда закончится, сколько будет
    печатать сто страниц принтер, сколько осталось, сколько осталось до нового года, сколько
    осталось на таймере, когда закончится дождь, включи принтер, выключи принтер, выключи
    принтер через час, включи принтер в кабинете, выключи принтер когда закончится печать, как
    работает принтер, как работает три д принтер, что такое три д печать, что такое принтер,
    сколько стоит принтер, сколько стоит три д принтер, какой принтер лучше, какой принтер
    купить, как почистить сопло принтера, какая температура сопла нужна для петг, при какой
    температуре печатать петг, какая температура стола для абс, какая температура плавления
    пластика, какая температура на улице, какая температура в кабинете, какая температура в
    кабинете у принтера, какая сейчас температура, напомни выключить принтер, напомни через час
    посмотреть принтер, поставь таймер на печать, поставь таймер на принтер на час, сколько
    осталось печатать до конца на таймере для пиццы, добавь в список покупок пластик для
    принтера, запомни что пластик для принтера в шкафу, где пластик для принтера, где печать,
    где моя печать, что печатают в газетах, когда напечатали первую книгу, кто изобрел принтер,
    кто придумал три д принтер, почему принтер печатает полосами, почему принтер плохо печатает,
    как напечатать документ, распечатай документ, напечатай документ на принтере, напечатай
    письмо, сколько страниц печатает принтер, сколько печатает принтер в минуту, печать
    документов рядом, где можно распечатать документы, когда закончится фильм, допиши письмо,
    стол накрыт, накрой на стол, какой высоты стол, деталь от машины, как дела, что там, что
    делаешь, хватит, останови музыку, передай саше что печать закончилась, скажи саше что
    принтер допечатал, включи свет когда закончится печать, разбуди меня когда закончится
    печать, сколько времени печатали библию, скоро новый год, что готово, готово, сколько
    процентов заряда, сколько процентов от двухсот сорок"""


def listed(phrases: str) -> list[str]:
    return [" ".join(phrase.split()) for phrase in phrases.split(",")]


class Moonraker:
    """What a printer with Klipper says, as its documentation has it."""

    def __init__(self) -> None:
        self.code, self.hangs, self.asked = 200, 0.0, list[str]()
        self.metadata: dict[str, Any] = {}
        self.spools: dict[str, Any] = {}
        self.switches: dict[str, str] | None = None  # Most have none that it knows of.
        self.klipper = {"state": "ready", "state_message": "Printer is ready"}
        self.stats = {"filename": "", "total_duration": 0.0, "print_duration": 0.0,
                      "filament_used": 0.0, "state": "standby", "message": "",
                      "info": {"total_layer": None, "current_layer": None}}
        self.share, self.marked = 0.0, None
        self.nozzle, self.bed = (24.31, 0.0), (23.87, 0.0)
        moonraker = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                moonraker.answer(self)

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("localhost", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://localhost:{self.server.server_port}/"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def prints(self, share: float, spent: float = 0, file: str = "полка/Подставка_PLA_2h.gcode",
               state: str = "printing", message: str = "") -> None:
        self.share = share
        self.stats |= {"state": state, "filename": file, "print_duration": spent,
                       "message": message}

    def answer(self, request: BaseHTTPRequestHandler) -> None:
        url = urlsplit(request.path)
        self.asked.append(url.path)
        time.sleep(self.hangs)
        code = self.code
        body: dict[str, Any] = {"error": {"code": code, "message": "Klippy Host not connected"}}
        if url.path == "/machine/device_power/devices":
            code = 404 if self.switches is None else 200
            body = {"result": {"devices": [
                {"device": name, "status": status, "locked_while_printing": True,
                 "type": "homeassistant"} for name, status in (self.switches or {}).items()]}}
        elif code == 200:
            if url.path == "/printer/objects/list":
                body = {"result": {"objects": ["gcode", "webhooks", *self.spools]}}
            elif url.path == "/server/files/metadata":
                file = parse_qs(url.query)["filename"][0]
                code = 200 if file in self.metadata else 404
                body = {"result": {"filename": file, "size": 5, **self.metadata.get(file, {})}}
            else:
                status = {
                    "webhooks": self.klipper, "print_stats": self.stats,
                    "virtual_sdcard": {"progress": self.share, "is_active": False},
                    "display_status": {"progress": self.marked or self.share, "message": None},
                    "extruder": dict(zip(("temperature", "target"), self.nozzle, strict=True)),
                    "heater_bed": dict(zip(("temperature", "target"), self.bed, strict=True)),
                    **self.spools}
                names = parse_qs(url.query, keep_blank_values=True)
                body = {"result": {"eventtime": 578243.57, "status": {
                    name: status[name] for name in names if name in status}}}
        data = json.dumps(body).encode()
        request.send_response(code)
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)


class Home:
    def __init__(self, folder: Path) -> None:
        self.there, self.path = Moonraker(), folder / "printer.json"
        self.at, self.told, self.logged = NOW, list[str](), list[str]()
        self.printer = self.again()

    def again(self) -> printer.Printer:
        self.printer = printer.Printer(
            self.there.url, self.path, self.told.append,
            lambda event, **fields: self.logged.append(f"{event} {fields}"), threading.Event(),
            lambda: self.at)
        return self.printer

    def says(self, words: str) -> str:
        answer = self.printer.wish(words)
        assert answer is not None, words
        return answer()

    def looks(self, **later: float) -> list[str]:
        """What she has told once the printer has been looked at that much later."""
        self.at += timedelta(**later)
        self.told.clear()
        self.printer.note(self.printer.look())
        return [*self.told]


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    home = Home(tmp_path)
    yield home
    home.there.server.shutdown()
    home.there.server.server_close()


@pytest.mark.parametrize("kind", PHRASES)
def test_it_is_asked_about_in_many_ways(kind: str) -> None:
    wrong = {phrase: found for phrase in listed(PHRASES[kind])
             if (found := printer.asked(wishes.plain(phrase))) != kind}
    assert not wrong


@pytest.mark.parametrize(("words", "kind"), [
    ("что печатает принтер и сколько осталось", "how"),
    ("как там принтер и сколько осталось", "how"),
    ("сколько процентов напечатано и когда закончит", "how"),
    ("печать закончилась или еще идет", "how"), ("сколько осталось печатать и какая погода", ""),
    ("останови печать и сколько осталось", ""), ("выключи свет и как там принтер", "")])
def test_two_questions_about_it_have_one_answer(words: str, kind: str) -> None:
    assert printer.asked(words) == kind


@pytest.mark.parametrize(("words", "tells"), [
    ("скажи когда принтер закончит", True), ("сообщи мне когда печать закончится", True),
    ("когда принтер допечатает скажи", True), ("если печать остановится предупреди нас", True),
    ("дай мне знать как только деталь будет готова", True), ("когда принтер закончит", False),
    ("скажи сколько осталось печатать", False), ("скажи когда пылесос закончит", False),
    ("когда принтер закончит выключи свет", False), ("скажи когда печатать книгу", False)])
def test_whoever_wants_to_be_told_when_it_is_ready_hears_that_she_will(
    home: Home, words: str, tells: bool,
) -> None:
    assert printer.awaited(words) == tells
    assert not tells or home.says(words) == "Принтер включён, но ничего не печатает."
    home.there.prints(0.5, 3600)
    assert not tells or home.says(words) == (
        "Хорошо, скажу. Ещё примерно час, закончит около пяти сорока пяти вечера.")


def test_what_only_sounds_like_it_is_left_to_others() -> None:
    assert not {phrase for phrase in listed(OTHERS)
                if printer.asked(phrase) or printer.asked(wishes.plain(phrase))}


@pytest.mark.parametrize(("words", "answer"), [
    ("сколько осталось печатать",
     "Ещё примерно час двадцать минут, закончит около шести вечера."),
    ("сколько процентов напечатано", "Готово 33 процента."),
    ("что печатает принтер", "Печатается «Подставка». Готово 33 процента."),
    ("печать закончилась",
     "Пока нет. Ещё примерно час двадцать минут, закончит около шести вечера."),
    ("как там принтер", "Печатает. Готово 33 процента. Ещё примерно час двадцать минут,"
                        " закончит около шести вечера."),
    ("какая температура сопла", "Сопло 215 градусов."),
    ("стол нагрелся", "Стол 41 градус, греется до 60."),
    ("какая температура принтера", "Сопло 215 градусов. Стол 41 градус, греется до 60."),
    ("останови печать", "Печатью я не управляю.")])
def test_while_it_prints_she_knows_how_far_it_is(home: Home, words: str, answer: str) -> None:
    home.there.prints(0.334, 2400)
    home.there.metadata = {"полка/Подставка_PLA_2h.gcode": {"estimated_time": 7200}}
    home.there.nozzle, home.there.bed = (214.6, 215.0), (41.2, 60.0)
    assert home.says(words) == answer


@pytest.mark.parametrize(("share", "spent", "plan", "left"), [
    (0.0, 0, 0, "Печать только началась, сколько осталось, пока не сказать."),
    (0.02, 300, 0, "Печать только началась, сколько осталось, пока не сказать."),
    (0.25, 1200, 0, "Ещё примерно час, закончит около пяти сорока пяти вечера."),
    (0.0, 0, 3 * 3600, "Ещё примерно три часа, закончит около семи сорока пяти вечера."),
    (0.9, 9999, 3600, "Ещё примерно шесть минут, закончит около четырех сорока пяти дня."),
    (0.999, 9999, 3600, "Осталось меньше минуты."),
    (1.0, 9999, 3600, "Осталось меньше минуты."),
    (0.0, 0, 15 * 3600,
     "Ещё примерно пятнадцать часов, закончит завтра около семи сорока пяти утра."),
    (0.0, 0, 10 * 3600,
     "Ещё примерно десять часов, закончит около двух сорока пяти ночи."),
    (0.0, 0, 40 * 3600,
     "Ещё примерно сорок часов, закончит послезавтра около восьми сорока пяти утра."),
    (0.0, 0, 90 * 3600, "Ещё примерно девяносто часов."),
])
def test_what_is_left_is_said_as_a_person_would(
    home: Home, share: float, spent: float, plan: float, left: str,
) -> None:
    home.there.prints(share, spent)
    home.there.metadata = {home.there.stats["filename"]: {"estimated_time": plan} if plan else {}}
    assert home.says("сколько осталось печатать") == left


def test_the_progress_that_the_slicer_has_written_into_the_file_comes_first(home: Home) -> None:
    home.there.prints(0.5)
    home.there.marked = 0.25
    assert home.says("сколько процентов напечатано") == "Готово 25 процентов."


def test_what_it_does_else_she_says_too(home: Home) -> None:
    there, asks = home.there, "как там принтер"
    assert home.says(asks) == "Принтер включён, но ничего не печатает."
    there.prints(0.5, 3600, state="paused")
    assert home.says(asks) == "Печать на паузе. Готово 50 процентов. Ещё примерно час."
    there.prints(1, 3600, state="complete")
    assert home.says(asks) == "Печать уже закончена."
    there.prints(0.5, 3600, state="cancelled")
    assert home.says(asks) == "Печать отменили."
    there.prints(0.5, 3600, state="error", message="Extruder not heating at expected rate")
    assert home.says(asks) == "Печать остановилась: что-то не так с нагревом."
    there.prints(0.5, 3600)  # So it goes on to say after an emergency stop.
    there.klipper = {"state": "shutdown", "state_message": "Shutdown due to webhooks request"}
    assert home.says(asks) == "Печать остановилась: нажали аварийную остановку."
    there.klipper = {"state": "shutdown", "state_message": "Timer too close"}
    assert home.says(asks) == "Печать остановилась, подробности на экране принтера."
    there.prints(0, state="standby")
    assert home.says(asks) == "Принтер включён, но его программа не готова."
    there.code = 503
    assert home.says(asks) == "Принтер включён, но его программа не готова."
    there.code = 401
    assert home.says(asks) == "Принтер не пускает меня к себе."


def test_a_printer_without_power_is_off_though_its_computer_runs_on(home: Home) -> None:
    there, asks = home.there, ("как там принтер", "какая температура сопла")
    there.klipper = {"state": "startup", "state_message": "Printer is not ready"}
    there.nozzle = there.bed = (0.0, 0.0)
    for switches, off in ((None, False), ({}, False), ({"printer": "on"}, False),
                          ({"printer": "off"}, True), ({"Power": "off"}, True),
                          ({"printer": "off", "lamp": "on"}, True),
                          ({"printer": "on", "lamp": "off"}, False)):
        there.switches = switches
        for there.code in 200, 503:
            assert [home.says(each) for each in asks] == 2 * [
                "Принтер выключен." if off else
                "Принтер включён, но его программа не готова."], switches
    there.code, there.switches = 200, {"printer": "off"}
    there.klipper = {"state": "ready"}  # What prints has power, whatever a switch says.
    there.prints(0.5, 3600)
    assert home.says("сколько процентов напечатано") == "Готово 50 процентов."


def test_a_printer_that_is_off_or_hangs_keeps_nobody_waiting(home: Home) -> None:
    home.there.prints(0.5, 3600)
    home.there.hangs = 3
    began = time.monotonic()
    assert home.says("сколько осталось печатать") == "Принтер выключен."
    assert time.monotonic() - began < 2
    home.there.hangs = 0
    home.there.server.shutdown()
    home.there.server.server_close()
    for words in "сколько осталось печатать", "какая температура сопла", "что печатает принтер":
        assert home.says(words) == "Принтер выключен."


def test_a_printer_that_is_off_has_a_name_that_nobody_answers_for(
    home: Home, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert home.says("как там принтер") == "Принтер включён, но ничего не печатает."
    over = threading.Event()

    def nobody(*_: Any, **__: Any) -> Any:
        over.wait(10)  # So the system looks for it, and then gives up.
        raise OSError

    monkeypatch.setattr(socket, "getaddrinfo", nobody)
    began = time.monotonic()
    assert home.says("как там принтер") == "Принтер выключен."
    assert time.monotonic() - began < 2
    over.set()
    assert home.says("как там принтер") == "Принтер выключен."


@pytest.mark.parametrize("answer", [
    {}, [], {"status": None}, {"status": {"webhooks": None, "print_stats": None}}, None,
    {"status": {"webhooks": {"state": "ready"}, "print_stats": {"print_duration": "x"}}}])
def test_an_answer_that_makes_no_sense_is_no_fault(
    home: Home, monkeypatch: pytest.MonkeyPatch, answer: Any,
) -> None:
    monkeypatch.setattr(home.there, "answer", lambda request: (
        request.send_response(200), request.end_headers(),
        request.wfile.write(json.dumps({"result": answer}).encode())))
    assert home.says("как там принтер").startswith("Принтер ")


def test_she_tells_once_that_a_print_is_ready(home: Home) -> None:
    assert home.looks() == []
    home.there.prints(0.5, 3600)
    assert home.looks(minutes=1) == []
    home.there.prints(1, 7200, state="complete")
    assert home.looks(minutes=59) == ["Печать закончена."]
    assert home.looks(seconds=15) == []
    home.again()
    assert home.looks(minutes=1) == []
    home.there.code = 502
    home.there.server.shutdown()
    home.there.server.server_close()  # Its socket is switched off once it has cooled down.
    assert home.looks(minutes=5) == []
    assert home.says("печать закончилась") == (
        "Принтер выключен. Печать закончилась в пять сорок одну вечера.")
    home.at += timedelta(hours=13)
    assert home.says("печать закончилась") == "Принтер выключен."
    assert "Подставка" not in " ".join(home.logged)


def test_the_end_is_told_if_this_program_was_not_there_then(home: Home) -> None:
    home.there.prints(0.5, 3600)
    home.looks()
    home.again()
    home.there.prints(1, 7200, state="complete")
    assert home.looks(hours=1) == ["Печать закончена."]
    assert home.says("когда закончится печать") == "Печать уже закончена."
    home.path.unlink()
    home.again()
    assert home.looks() == []  # Nobody knows how old this is.


def test_what_she_has_not_seen_she_does_not_claim(home: Home) -> None:
    home.there.prints(0.5, 3600)
    home.looks()
    home.again()
    home.there.server.shutdown()
    home.there.server.server_close()
    assert home.looks(hours=1) == []
    assert home.says("печать закончилась") == "Принтер выключен. Конца печати я не видела."


def test_a_print_that_goes_wrong_is_told_but_not_one_that_somebody_has_cancelled(
    home: Home,
) -> None:
    home.there.prints(0.5, 3600)
    home.looks()
    home.there.prints(0.5, 3600, state="cancelled")
    assert home.looks(seconds=15) == []
    home.there.prints(0.1, 360)
    home.looks(minutes=1)
    home.there.prints(0.1, 360, state="error", message="Lost communication with MCU 'mcu'")
    assert home.looks(seconds=15) == ["Печать остановилась: пропала связь с платой."]
    home.there.prints(0.1, 360)
    home.looks(minutes=1)
    home.there.klipper = {"state": "shutdown", "state_message": "Shutdown due to M112 command"}
    assert home.looks(seconds=15) == ["Печать остановилась: нажали аварийную остановку."]
    home.again()
    assert home.looks(minutes=1) == []


def test_klipper_that_is_gone_in_the_middle_has_stopped_but_one_that_starts_has_not(
    home: Home,
) -> None:
    home.there.prints(0.5, 3600)
    home.looks()
    home.there.code = 503
    assert home.looks(seconds=15) == []
    home.there.code = 200
    assert home.looks(seconds=15) == []
    home.there.code = 503
    assert [home.looks(seconds=15) for _ in range(3)] == [
        [], ["Печать остановилась, подробности на экране принтера."], []]
    home.there.code = 200
    home.looks(seconds=15)
    home.again()
    home.there.code = 503
    assert [home.looks(minutes=1) for _ in range(3)] == [[], [], []]


def test_a_pause_is_told_at_once_without_filament_and_else_if_it_lasts(home: Home) -> None:
    home.there.spools = {"filament_switch_sensor катушка 1": {
        "filament_detected": True, "enabled": True}}
    home.there.prints(0.5, 3600)
    home.looks()
    home.there.prints(0.5, 3600, state="paused")
    assert home.looks(seconds=15) == []
    assert home.looks(seconds=90) == []
    home.again()
    assert home.looks(seconds=40) == ["Печать стоит на паузе."]
    assert home.looks(minutes=9) == []
    home.there.prints(0.6, 3600)
    home.looks(seconds=15)
    home.there.prints(0.6, 3600, state="paused")
    home.there.spools["filament_switch_sensor катушка 1"]["filament_detected"] = False
    assert home.looks(seconds=15) == ["Печать остановилась: закончился пластик."]
    home.again()
    assert home.looks(minutes=3) == []


def test_it_is_asked_seldom_and_nothing_is_ever_ordered(
    home: Home, monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited = list[float]()

    def waits(seconds: float) -> bool:
        waited.append(seconds)
        home.there.prints(0.5, 60, state="printing" if len(waited) < 3 else "complete")
        return len(waited) == 4

    monkeypatch.setattr(home.printer.closing, "wait", waits)
    monkeypatch.setattr(home.printer, "tell", lambda _: 1 / 0)  # That ends nothing.
    home.printer.run()
    assert waited == [60, 15, 15, 60] and "fault {'error': 'ZeroDivisionError'}" in home.logged
    assert {*home.there.asked} == {"/printer/objects/query"}


@pytest.mark.parametrize(("file", "name"), [
    ("Подставка для телефона.gcode", "Подставка для телефона"),
    ("phone_stand_0.2mm_PLA_MK3_1h20m.gcode", "phone stand"), ("PhoneStand.gcode", "Phone Stand"),
    ("крючок в ванную v2.gcode", "крючок в ванную"),
    ("a/b/Корпус-крышка_PETG.gcode", "Корпус крышка"),
    ("3DBenchy.gcode", ""), ("x1c_77.gcode", ""), ("Plate_1.gcode", ""), ("prt_xzq.gcode", ""),
    ("", ""), ("1234.gcode", ""), (".gcode", "")])
def test_only_a_name_that_reads_like_words_is_said(file: str, name: str) -> None:
    assert printer.named(file) == name
