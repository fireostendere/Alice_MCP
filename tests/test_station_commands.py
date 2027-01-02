"""A stock station's own quick commands: the real shell scripts against a synthetic station."""

import hashlib
import json
import struct
import subprocess
import threading
import time
from collections.abc import Iterator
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
    ("louder", 2, "громче на два, погромче на 2, сделай громче на двадцать процентов, "
                  "громче на пятнадцать"),
    ("quieter", 3, "тише на три, сделай потише на 30%"),
    ("louder", None, "громче на один, громче на десять процентов"),
    ("level", 0, "громкость ноль, громкость ноль процентов"),
    ("level", 1, "громкость один, громкость на минимум, на минимум, минимальная громкость"),
    ("level", 3, "громкость три, громкость на три, громкость на 3, "
                 "громкость на тридцать процентов, громкость двадцать пять процентов"),
    ("level", 5, "громкость пять, громкость пятьдесят процентов, громкость 50 процентов, "
                 "громкость пятьдесят, громкость 50, громкость на половину, "
                 "сделай громкость наполовину, половина громкости, средняя громкость"),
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
                   "ка дальше, включи следующую песню, переключи песню, переключи песни, другую, "
                   "переключи, пропусти, "
                   "давай другую, другой трек, включи другую песню"),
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
громче на кухне; тише на полтона; громче на двести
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
to='$(cat {level}) '
case "$*" in *louder) to="$to + 1000";; *quieter) to="$to - 1000";;
 --send-volume-level*) [ ! -e {typed}.offline ] || exit 0; to="$2 * 1000";; *) exit 0;; esac
( sleep 0.05; eval "level=\\$(($to))"; [ $level -le 10000 ] || level=10000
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

    def volume(self, order: str | float, relay: str = "", **how: Any) -> dict[str, Any]:
        return sc.volume(self.controller, "kitchen", order, relay, **how)

    def stands(self, half: int) -> None:
        """The mixer at this half level, whatever was pressed."""
        self.tool("amixer", MIXER.format(level=half, scale=sc.KEYED[self.station.model],
                                         keys=self.path / "dev/event1"))

    def notes(self, source: str, ago: float = 0) -> None:
        """Quasar's own log of a change of volume."""
        with (self.path / "maind.log").open("a") as log:
            log.write(time.strftime("[1:2] [%Y-%m-%d %H:%M:%S.034]", time.gmtime(time.time() - ago))
                      + " [volume] [info] [volume_capability.cpp:506] onVolumeChanged: "
                      f"platformVolume: 6, source: {source}, stream: MEDIA, isMuted: 0\n")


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
                        .replace("/dev/input", f"{path}/dev")
                        .replace("/data/quasar/daemons_logs", str(path)))
    house = House(path, model)
    house.stands(8)
    return house


@pytest.fixture
def typed(tmp_path: Path, monkeypatch: Any) -> House:
    """A Mini 1 at level 4: no keys, but it obeys what the pinned client types."""
    (tmp_path / "level").write_text("4000\n")
    monkeypatch.setattr(sc, "TYPED", sc.TYPED.replace("/data/quasar/last_vendor_volume",
                                                      f"{tmp_path}/level")
                        .replace("/data/quasar/daemons_logs", str(tmp_path)))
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


@pytest.fixture
def hub() -> Iterator[Any]:
    """Home Assistant's webhook: what it was asked for, and what the station does `then`."""
    asked: list[dict[str, Any]] = []
    made = SimpleNamespace(asked=asked, then=lambda: None)

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            assert self.path == "/api/webhook/secret"
            assert self.headers["Content-Type"] == "application/json"
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            made.then()
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: Any) -> None:
            pass

    server = HTTPServer(("localhost", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    made.url = f"http://localhost:{server.server_port}/api/webhook/secret"
    yield made
    server.shutdown()
    server.server_close()


def for_alice(**data: Any) -> dict[str, Any]:
    return {"station": "kitchen", "action": "yandex_station.send_command", "data": data}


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


def test_a_request_reaches_alice_in_the_words_it_was_said_in(house: House, hub: Any) -> None:
    # A number or a plus at its beginning is no volume.
    for said, sent in [("92 евро — сколько в рублях?", "92 евро — сколько в рублях?"),
                       ("+7 что за код", "+7 что за код"), ("громче", "громче"),
                       (' включи "Чайф"\\\n', "включи Чайф")]:
        assert sc.ask(house.controller, "kitchen", said, hub.url) == {"outcome": "sent"}
        if house.station.model == sc.MINI1:
            assert hub.asked[-1] == {
                "station": "kitchen", "action": "media_player.play_media",
                "data": {"media_content_type": "command", "media_content_id": sent}}
        else:
            assert hub.asked[-1] == for_alice(command="sendText", text=sent)
    long = "расскажи сказку " * 7
    if house.station.model == sc.MINI1:  # Half a request may be another one.
        with pytest.raises(SafetyError):
            sc.ask(house.controller, "kitchen", long, hub.url)
        assert len(hub.asked) == 4
        # Without Home Assistant she hears it all the same, but answers without a word.
        assert sc.ask(house.controller, "kitchen", "привет") == {"outcome": "sent"}
        assert (house.path / "typed").read_text().splitlines()[-1] == "--send-text привет"
    else:
        sc.ask(house.controller, "kitchen", long, hub.url)
        with pytest.raises(SafetyError):
            sc.ask(house.controller, "kitchen", "привет")
    house.controls["allowed_actions"] = ["quasar.volume"]
    with pytest.raises(SafetyError):
        sc.ask(house.controller, "kitchen", "привет", hub.url)


def test_the_other_models_get_them_through_home_assistant(keyed: House, hub: Any) -> None:
    assert sc.say(keyed.controller, "kitchen", "next", hub.url) == {"outcome": "sent"}
    assert hub.asked == [for_alice(command="sendText", text="дальше")]
    with pytest.raises(SafetyError):
        sc.say(keyed.controller, "kitchen", "закажи такси", hub.url)


def test_alice_falls_silent_only_if_she_is_busy(house: House, hub: Any) -> None:
    typed, log = house.path / "typed", house.path / "maind.log"
    now = "[1:2] [sdk] [info] [alice_state_machine.cpp:414] onAliceStateChanged: {}, \xff\n"
    for state, busy in (("", False), ("LISTENING", True), ("SPEAKING", True), ("IDLE", False),
                        ("BUSY", True)):
        if state:
            with log.open("a", encoding="latin-1") as notes:
                notes.write(now.format(state))
        assert sc.interrupt(house.controller, "kitchen", hub.url) is busy, state
    log.rename(house.path / "maind.log.1")  # Rotated while she thinks.
    assert sc.interrupt(house.controller, "kitchen", hub.url)
    (house.path / "maind.log.1").unlink()  # Whoever knows that she is busy need not look.
    assert sc.interrupt(house.controller, "kitchen", hub.url, sure=True)
    # «Стоп» would end the music of a Mini 1, too, but «ничего» may answer a question of hers.
    assert sc.interrupt(house.controller, "kitchen", hub.url, sure=True, music=False)
    if house.station.model == sc.MINI1:
        assert typed.read_text().splitlines() == [
            *["--send-text ничего"] * 5, "--send-text стоп"] and not hub.asked
    else:
        assert hub.asked == [for_alice(command="sendText", text="стоп")] * 6


def test_music_goes_on_only_if_it_has_paused_for_her(keyed: House, hub: Any) -> None:
    sc.music(keyed.controller, "kitchen", "")  # Without the link it plays on.
    sc.music(keyed.controller, "kitchen", hub.url)
    sc.music(keyed.controller, "kitchen", hub.url, 7.26)
    assert hub.asked == [
        {"station": "kitchen", "action": "media_player.media_pause", "data": {},
         "state": "playing"},
        for_alice(command="ping"),  # Now it shows whether the key of the link is too old.
        {"station": "kitchen", "action": "media_player.media_play", "data": {},
         "state": "paused", "within": 7.3}]
    keyed.controls["allowed_actions"] = ["alice.ask"]
    with pytest.raises(SafetyError):
        sc.music(keyed.controller, "kitchen", hub.url)


def test_alice_changes_the_volume_herself_in_one_jump(keyed: House, hub: Any) -> None:
    for order, word, name, payload in (
            ("louder", "", "sound_louder", {}), ("quieter", "", "sound_quiter", {}),
            (7, "", "sound_set_level", {"payload": {"new_level": 7}}),
            (0, "mute", "sound_mute", {}), (4.5, "unmute", "sound_unmute", {})):

        def obeys() -> None:
            keyed.stands(12)
            keyed.notes("voice")

        hub.then = obeys
        assert keyed.volume(order, hub.url, word=word, least=word == "unmute") == {
            "outcome": "applied", "now": 6}
        assert hub.asked == [for_alice(external={"name": name, **payload})]
        hub.asked.clear()
        (keyed.path / "maind.log").unlink()
    assert (keyed.path / "dev/event1").read_bytes() == b""  # No key was pressed.


def test_a_volume_that_home_assistant_cannot_pass_on_is_set_by_keys(
        keyed: House, hub: Any) -> None:
    # What was changed a minute ago, or by the keys themselves, is no answer to this.
    keyed.notes("voice", ago=60)
    keyed.notes("physical_buttons")
    assert keyed.volume(6, hub.url) == done(4, 6) and len(hub.asked) == 1
    assert keyed.volume("louder", "http://localhost:9/off") == done(6, 7)  # Nobody is there.


def test_only_alices_own_levels_go_that_way(keyed: House, hub: Any) -> None:
    assert keyed.volume(3.5, hub.url) == done(4, 3.5)
    assert keyed.volume(7, hub.url, least=True) == done(3.5, 7)  # A ring: she has no such order.
    keyed.controls["max_volume"] = 80  # She does not know the private ceiling.
    assert keyed.volume("louder", hub.url) == done(7, 8)
    assert hub.asked == []


def test_the_mini_1_jumps_and_without_the_internet_goes_by_steps(typed: House) -> None:
    orders = typed.path / "typed"
    assert typed.volume(7) == done(4, 7)
    assert typed.volume(6) == done(7, 6)  # One step is a word that needs no internet.
    assert orders.read_text().splitlines() == ["--send-volume-level 7",
                                               "--send-volume-step quieter"]
    orders.unlink()
    (typed.path / "typed.offline").touch()
    assert typed.volume(4) == done(6, 4)
    assert orders.read_text().splitlines() == ["--send-volume-level 4",
                                               *["--send-volume-step quieter"] * 2]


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
