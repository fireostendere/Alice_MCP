"""A stock station's own quick commands: the real shell scripts against a synthetic station."""

import hashlib
import json
import struct
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import station_commands as sc
from alice_mcp.core import SafetyError

# Texts the home's recognizer really wrote for recordings of these commands.
SAID: list[tuple[str, int | None, str]] = [
    ("louder", None, "громче, погромче, сделай громче, делай громче, сделай звук погромче, "
                     "звук погромче, прибавь громкость, увеличи громкость, еще громче, да громче, "
                     "громче вау"),
    ("quieter", None, "тише, потише, сделай потише, сделай звук тише, убавь громкость, еще тише, "
                      "сделай пожалуйста потише, сделай чуть потише, уменьши звук"),
    ("level", 0, "громкость ноль, громкость ноль процентов"),
    ("level", 1, "громкость один, громкость на минимум, на минимум, минимальная громкость"),
    ("level", 3, "громкость три, громкость на три, громкость на 3, "
                 "громкость на тридцать процентов, громкость двадцать пять процентов"),
    ("level", 5, "громкость пять, громкость пятьдесят процентов, громкость 50 процентов, "
                 "громкость пятьдесят, громкость 50"),
    ("level", 7, "громкость семь, поставь громкость 7, сделай громкость на семь, громкость 70%"),
    ("level", 10, "громкость десять, громкость сто процентов, на максимум, громкость на максимум, "
                  "максимальная громкость, поставь громкость на максимум"),
    ("mute", None, "выключи звук, отключи звук, отключить звук, убери звук, без звука"),
    ("unmute", None, "включи звук, верни звук, поверни звук, включи звук обратно"),
    ("pause", None, "пауза, паза, поставь на паузу, на паузу, сделай паузу, приостанови"),
    ("stop", None, "стоп, сто, топ, я стоп, хватит, ну хватит, вау хватит, остановись, "
                   "остановить, замолчи, прекрати, хватит говорить, останови музыку, "
                   "выключи музыку"),
    ("resume", None, "продолжи, продолжай, продолжить, продолжим, продолжи играть, играй, игра, "
                     "играет, играть, поиграй, сними с паузы, с ними с пауза, вега сними с паузы"),
    ("next", None, "следующий, следующая, следующее, следующий трек, следующий трик, дальше, "
                   "ка дальше, включи следующую песню, переключи песню, переключи песни"),
    ("previous", None, "предыдущая, предыдущий трек, предыдущая песня, назад, "
                       "включи предыдущую песню, верни предыдущий трек"),
    ("bluetooth_on", None, "включи bluetooth, запусти блютус, активируй блютуз, bluetooth включи, "
                           "да включи bluetooth"),
    ("bluetooth_off", None, "выключи bluetooth, отключи блютуз, выруби блютус, блютуз выключи"),
    ("like", None, "лайк, like, лай, лайф, поставь лайк"),
    ("dislike", None, "дизлайк, поставь дизлайк"),
]
OTHERS = """
расскажи про громкость звука в кино; стоп кран; следующий автобус когда; громче музыку
сделай свет потише; включи свет; выключи свет; сделай телевизор погромче; звук телевизора тише
включи телевизор; выключи телевизор; выключи звук телевизора; поставь телевизор на паузу
поставь таймер на пять минут; останови таймер; продолжи таймер; который час; сколько времени
громкость; громкости; громкость на; включи громкость; громкость сто один
громкость сто пятьдесят процентов; прибавь громкость на два; яркость пять; максимум; пять; один
не громче; не выключай звук; какая погода; включи музыку; играй джаз; поиграй со мной; игра слов
мне нравится; не нравится; нравится; включи; выключи; выключи все; да; нет; спасибо; вега; ну а
какая громкость; какой уровень громкости
"""

EVENT = struct.Struct("llHHi")  # struct input_event, as long as in this host's own shell.
MIXER = """#!/usr/bin/python3
import pathlib, struct, sys
level, scale, event = {level}, {scale}, struct.Struct("llHHi")
data = pathlib.Path("{keys}").read_bytes()
assert sys.argv[1:] == ["sget", "Master"] and len(data) % (4 * event.size) == 0
for at in range(0, len(data), event.size):
    _, _, kind, code, value = event.unpack_from(data, at)
    if (kind, value) == (1, 1) and not pathlib.Path("{keys}.deaf").exists():
        level = min(20, max(0, level + {{115: 1, 114: -1}}[code]))
print("Simple mixer control 'Master',0\\n  Limits: Playback 0 - 255")
print(f"  Mono: Playback {{scale[level]}} [40%]")
"""
CLIENT = """#!/bin/sh
echo "$*" >> {typed}
[ -e {typed}.deaf ] && exit 0
case "$2" in louder) by=1000;; quieter) by=-1000;; *) exit 0;; esac
( sleep 0.05; level=$(($(cat {level}) + by)); [ $level -le 10000 ] || level=10000
  [ $level -ge 0 ] || level=0
  : > {level}; sleep 0.05; echo $level > {level} ) >/dev/null 2>&1 &  # Empty for a moment.
"""


class House:
    """One synthetic station, reached by the very commands that a real one would get."""

    def __init__(self, path: Path, model: str) -> None:
        self.path = path
        self.controls: dict[str, Any] = {"firmware_sha256": "f" * 64, "max_volume": 100}
        self.station = SimpleNamespace(id="kitchen", model=model, controls=self.controls,
                                       preauthorize_all_actions=True)
        self.controller: Any = SimpleNamespace(
            writes=True, station=lambda _: self.station, runner=self.runner)

    def tool(self, name: str, text: str) -> Path:
        tool = self.path / name
        tool.write_text(text)
        tool.chmod(0o755)
        return tool

    def runner(self, station: Any, command: Any) -> str:
        return subprocess.run(["sh", "-c", command.command], input=command.data,
                              capture_output=True, check=True, timeout=20,
                              env={"PATH": f"{self.path}:/usr/bin:/bin"}).stdout.decode()

    def volume(self, order: str | float) -> dict[str, Any]:
        return sc.volume(self.controller, "kitchen", order)


@pytest.fixture(autouse=True)
def no_transport(monkeypatch: Any) -> None:
    monkeypatch.setattr(sc, "_ssh", lambda station: station)


def keys(path: Path, model: str, monkeypatch: Any) -> House:
    """A station with touch keys, at level 4."""
    for number, name in enumerate(["gpio-keys", "aw933xx"]):
        (path / f"sys/event{number}/device").mkdir(parents=True)
        (path / f"sys/event{number}/device/name").write_text(name + "\n")
    (path / "dev").mkdir()
    (path / "dev/event1").touch()
    monkeypatch.setattr(sc, "KEYS", sc.KEYS.replace("/sys/class/input", f"{path}/sys")
                        .replace("/dev/input", f"{path}/dev"))
    house = House(path, model)
    house.tool("amixer", MIXER.format(level=8, scale=sc.KEYED[model], keys=path / "dev/event1"))
    return house


@pytest.fixture
def typed(tmp_path: Path, monkeypatch: Any) -> House:
    """A Mini 1 at level 4: no keys, but it obeys what the pinned client types."""
    (tmp_path / "level").write_text("4000\n")
    monkeypatch.setattr(sc, "TYPED", sc.TYPED.replace("/data/quasar/last_vendor_volume",
                                                      f"{tmp_path}/level"))
    house = House(tmp_path, sc.MINI1)
    house.tool("pidof", "#!/bin/sh\necho 1\n")
    client = house.tool("client", CLIENT.format(typed=tmp_path / "typed",
                                                level=tmp_path / "level"))
    monkeypatch.setattr(sc, "CLIENT_SHA256", hashlib.sha256(client.read_bytes()).hexdigest())
    house.controls["quasar_client"] = str(client)
    return house


@pytest.fixture(params=sorted(sc.KEYED))
def keyed(request: Any, tmp_path: Path, monkeypatch: Any) -> House:
    return keys(tmp_path, request.param, monkeypatch)


@pytest.fixture(params=[sc.MINI1, *sorted(sc.KEYED)])
def house(request: Any, tmp_path: Path, monkeypatch: Any) -> House:
    if request.param == sc.MINI1:
        made: House = request.getfixturevalue("typed")
        return made
    return keys(tmp_path, request.param, monkeypatch)


def test_a_command_and_its_mishearings() -> None:
    for name, level, texts in SAID:
        for text in texts.split(", "):
            assert sc.understood(text) == (name, level), text
    assert sc.understood("Вега, громче!") == sc.understood("Ну громче, пожалуйста…") == (
        "louder", None)
    assert sc.understood("А ЕЩЁ тише?") == ("quieter", None)
    # Whatever is understood can be carried out.
    assert {name for name, _, _ in SAID} == {
        "louder", "quieter", "level", "mute", "unmute", *sc.WORDS}


def test_everything_else_stays_with_home_assistant() -> None:
    for text in ["", "?!", *OTHERS.replace("\n", "; ").split("; ")]:
        assert sc.understood(text) is None, text


def done(before: float, now: float) -> dict[str, Any]:
    return {"outcome": "applied", "before": before, "now": now}


def test_a_step_and_a_level_as_alice_counts_them(house: House) -> None:
    assert house.volume("louder") == done(4, 5)
    assert house.volume("quieter") == done(5, 4)
    assert house.volume(7) == done(4, 7)
    assert house.volume(7) == done(7, 7)
    assert house.volume(10) == done(7, 10)
    assert house.volume("louder") == done(10, 10)
    assert house.volume(0) == done(10, 0)
    assert house.volume("quieter") == done(0, 0)


def test_an_alarm_is_no_quieter_than_it_needs_and_gives_the_level_back(house: House) -> None:
    assert sc.volume(house.controller, "kitchen", 7, least=True) == done(4, 7)
    assert sc.volume(house.controller, "kitchen", 5, least=True) == done(7, 7)
    assert house.volume(4) == done(7, 4)


def test_a_half_level_set_by_hand_is_given_back(keyed: House) -> None:
    assert keyed.volume(3.5) == done(4, 3.5)
    assert keyed.volume("louder") == done(3.5, 4.5)


def test_the_private_ceiling_holds(house: House) -> None:
    house.controls["max_volume"] = 50
    assert house.volume(9) == done(4, 5)
    assert house.volume("louder") == done(5, 5)
    # Somebody has turned it above that by hand: «громче» must not make it quieter.
    house.controls["max_volume"] = 30
    assert house.volume("louder") == done(5, 5)
    del house.controls["max_volume"]  # The project's own default.
    assert house.volume(9) == done(5, 3)


def test_a_key_is_never_left_held(keyed: House) -> None:
    keyed.volume("louder")
    events = [EVENT.unpack(chunk)[2:] for chunk in _chunks(
        (keyed.path / "dev/event1").read_bytes())]
    assert events == [(1, 115, 1), (0, 0, 0), (1, 115, 0), (0, 0, 0)] * 2  # A level is two halves.


def _chunks(data: bytes) -> list[bytes]:
    return [data[at:at + EVENT.size] for at in range(0, len(data), EVENT.size)]


def test_a_station_that_does_not_obey_is_not_reported_as_done(house: House) -> None:
    for deaf in ("dev/event1.deaf", "typed.deaf"):
        (house.path / deaf).parent.mkdir(exist_ok=True)
        (house.path / deaf).touch()
    assert house.volume("louder") == {
        "outcome": "unknown", "error_code": "not_confirmed", "before": 4}


def test_without_keys_or_a_level_nothing_is_pressed(keyed: House) -> None:
    keyed.tool("amixer", "#!/bin/sh\nexit 1\n")
    assert keyed.volume(7) == {"outcome": "blocked", "error_code": "level_unreadable"}
    (keyed.path / "sys/event1/device/name").write_text("other\n")
    assert keyed.volume(7) == {"outcome": "blocked", "error_code": "keys_missing"}
    assert (keyed.path / "dev/event1").read_bytes() == b""


def test_the_mini_1_gets_only_fixed_words(typed: House) -> None:
    for order, word in sc.WORDS.items():
        assert sc.say(typed.controller, "kitchen", order) == {"outcome": "sent"}
        assert (typed.path / "typed").read_text().splitlines()[-1] == f"--send-text {word}"
    with pytest.raises(SafetyError):
        sc.say(typed.controller, "kitchen", "закажи такси")
    assert not list(Path("/tmp").glob("alice-mcp-quasar.*"))  # The client leaves the station.


def test_the_other_models_get_them_through_home_assistant(keyed: House) -> None:
    asked: list[tuple[str, dict[str, Any]]] = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((f"{self.path} {self.headers['Content-Type']}", body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("localhost", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    relay = f"http://localhost:{server.server_port}/api/webhook/secret"
    assert sc.say(keyed.controller, "kitchen", "next", relay) == {"outcome": "sent"}
    assert asked == [("/api/webhook/secret application/json",
                      {"station": "kitchen", "order": "next"})]
    server.shutdown()
    server.server_close()
    with pytest.raises(SafetyError):
        sc.say(keyed.controller, "kitchen", "закажи такси", relay)


def test_another_client_is_not_sent(typed: House) -> None:
    (typed.path / "client").write_text("other")
    with pytest.raises(SafetyError):
        typed.volume(3)
    del typed.controls["quasar_client"]
    with pytest.raises(SafetyError, match="quasar_client"):
        typed.volume(3)


def test_only_what_the_owner_allows_and_the_model_has(keyed: House) -> None:
    for order in ("max; reboot", 11, -1, 3.3, True):
        with pytest.raises(SafetyError):
            keyed.volume(order)
    with pytest.raises(SafetyError, match="Home Assistant"):  # No link to it is configured.
        sc.say(keyed.controller, "kitchen", "pause")
    for change in ({"model": "station-lite"}, {"preauthorize_all_actions": False},
                   {"controls": {"allowed_actions": []}}):
        old = {key: getattr(keyed.station, key) for key in change}
        vars(keyed.station).update(change)
        with pytest.raises(SafetyError):
            keyed.volume(3)
        vars(keyed.station).update(old)
    keyed.controller.writes = False
    with pytest.raises(SafetyError):
        keyed.volume(3)


def test_the_scales_are_those_the_stations_showed() -> None:
    # Read on 2026-12-23 on the owner's stations: the mixer after each press of a touch key.
    mini3, pro = sc.KEYED["station-mini3"], sc.KEYED["station-mini3-pro"]
    assert (mini3[7], mini3[8], mini3[11]) == (103, 115, 150)
    assert (pro[6], pro[7], pro[9], pro[10]) == (77, 89, 115, 128)
    for scale in sc.KEYED.values():
        assert len(scale) == 21 and list(scale) == sorted(set(scale))
        assert (scale[0], scale[20]) == (0, 255)
