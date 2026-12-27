"""Mini 1 voice indicator: fake led_util, fake SSH, fake resident and inventory; no device."""

import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import pytest
from test_capture_busybox import (  # noqa: F401  (fixtures)
    pulse_device,
    replay_device,
    request,
    run_device,
    shell_device,
)

from alice_mcp import controls, native_transport, wake_stream
from alice_mcp import device_runtime as rt
from alice_mcp import io_channel_pilot as iop
from alice_mcp import voice_indicator as vi
from alice_mcp.core import Controller, SafetyError, Station

CAPTURE = "a" * 32
FIRMWARE = hashlib.sha256(b"synthetic").hexdigest()
# Shaped like the stock alice_listening.led: header words, then 6 zones + milliseconds.
LISTENING = ("gammacorrection\nloop\n"
             "6b0fff 6b0fff 6b0fff 6b0fff 6b0fff 6b0fff 40\n"
             "35087f 35087f 35087f 35087f 35087f 35087f 40\n"
             "000000 000000 000000 000000 000000 000000 80\n")
SPEAKING = "loop\n330fff 6b0fff 330fff 330fff 6b0fff 330fff 20\n" + "140665 " * 6 + "60\n"
THINKING = "loop\n610ee8 000000 040109 5d0ddd 6b0fff 6b0fff 20\n" + "040109 " * 6 + "30\n"
TIMER = "loop\ngammacorrection\n\ngradient 0 000000 1 00ff45 180\n\nsmooth 10\n"


@pytest.fixture(autouse=True)
def no_resident_network(monkeypatch: Any) -> None:
    def unavailable(*args: Any, **kwargs: Any) -> Any:
        raise SafetyError("Synthetic resident unavailable")

    monkeypatch.setattr(native_transport, "call", unavailable)


def native_station(root: Path, *actions: str, **voice: Any) -> Station:
    key, hosts = root / "station-key", root / "known-hosts"
    key.write_text("synthetic key\n")
    key.chmod(0o600)
    hosts.write_text("synthetic host key\n")
    policy: dict[str, Any] = {"firmware_sha256": FIRMWARE, "allowed_actions": list(actions)}
    if voice:
        policy["voice"] = {k: str(root / k) for k in ("client", "mww", "libvosk", "vosk_zip")}
        policy["voice"].update(voice)
    return Station("mini1", "station-mini", "h", 22, "root", key, hosts, True, "", "c" * 64,
                   "t" * 64, rt.validate_policy(policy, "station-mini"),
                   preauthorize_all_actions=True, native_mcp={"url": "https://h/mcp"})


def ssh_only(station: Station) -> Station:
    return Station(**{**station.__dict__, "native_mcp": {}})


# Recoloured copy of Alice's listening pulse.

def test_recolour_keeps_frames_timing_and_intensity() -> None:
    red = vi.recolor(LISTENING, "red").splitlines()
    assert red[:2] == ["gammacorrection", "loop"]
    assert red[2] == " ".join(["ff0000"] * 6 + ["40"])
    assert red[3] == " ".join(["7f0000"] * 6 + ["40"])  # max(35,08,7f) = 127/255.
    assert red[4] == " ".join(["000000"] * 6 + ["80"])
    assert vi.recolor(LISTENING, "#00ff80").splitlines()[3].startswith("007f40 ")
    assert vi.recolor(LISTENING, "purple") == LISTENING  # The stock file, unchanged.
    for bad in [LISTENING + "rm -rf /\n", LISTENING.replace(" 40\n", "\n", 1),
                LISTENING.replace("6b0fff", "6b0fffff", 1), "loop\n", "",
                LISTENING.replace("loop", "ALICE_LED_PATTERN"), LISTENING * 2000]:
        with pytest.raises(ValueError):
            vi.recolor(bad, "red")
    with pytest.raises(ValueError):
        vi.recolor(LISTENING, "#12345")


def test_a_light_beside_alices_is_written_all_the_time() -> None:
    plain = vi.recolor("loop\n" + "6b0fff " * 6 + "20\n" + "000000 " * 6 + "12\n", "#00ffff")
    assert vi.often(plain).splitlines() == [
        "loop", *("00ffff " * 6 + "5", "00fffe " + "00ffff " * 5 + "5") * 2,
        "000000 " * 6 + "5", "000001 " + "000000 " * 5 + "5", "000000 " * 6 + "2"]
    assert vi.recolor(vi.often(plain), "purple")  # It is a pattern like any other.


def test_recolour_takes_the_sixteen_zone_ring_too() -> None:
    ring = "0a022e " + "000000 " * 14 + "070222 20\n"
    assert vi.recolor(ring, "#00ffff") == "002e2e " + "000000 " * 14 + "002222 20\n"
    for zones in (5, 7, 15, 17):
        with pytest.raises(ValueError):
            vi.recolor("0a022e " * zones + "20\n", "#00ffff")


def test_an_effect_that_fades_is_taken_only_as_it_is() -> None:
    assert vi.recolor(TIMER, "purple") == TIMER
    for text, color in ((TIMER, "#00ffff"), (TIMER.replace("00ff45", "$(reboot)"), "purple"),
                        (TIMER + "smooth 0 ; reboot\n", "purple"), (TIMER + "# note\n", "purple")):
        with pytest.raises(ValueError):
            vi.recolor(text, color)


def test_indicator_policy_defaults_off_and_is_bounded(tmp_path: Path) -> None:
    def policy(**indicator: Any) -> dict[str, Any]:
        voice = {k: str(tmp_path / k) for k in ("client", "mww", "libvosk", "vosk_zip")}
        return {"firmware_sha256": "a" * 64, "voice": {**voice, "indicator": indicator}}

    result = rt.validate_policy(policy(), "station-mini")["voice"]["indicator"]
    assert result == {"backend": "off", "max_seconds": 90, "color": "red"}
    sound = {"path": "/PRIVATE/stock/vins_error.wav", "sha256": "b" * 64}
    full = {"backend": "ssh_led", "max_seconds": 60, "color": "#FF8000", "error_sound": sound}
    assert rt.validate_policy(policy(**full), "station-mini")["voice"]["indicator"] == full
    legacy = dict(full, palette_index=4, capture_id=CAPTURE)  # Earlier fields: unused.
    assert rt.validate_policy(policy(**legacy), "station-mini")["voice"]["indicator"] == legacy
    for bad in [{"backend": "led"}, {"max_seconds": 91}, {"max_seconds": True},
                {"color": "crimson"}, {"color": "#12345g"}, {"error_sound": {"path": "x"}},
                {"error_sound": {"path": "relative.wav", "sha256": "b" * 64}},
                {"palette_index": 7}, {"capture_id": "x"}, {"colour": "red"}]:
        with pytest.raises(ValueError):
            rt.validate_policy(policy(**bad), "station-mini")


# The station helper with a fake led_util (a maind symlink on the device).

@pytest.fixture
def station(tmp_path: Path, monkeypatch: Any) -> Any:
    if not shutil.which("dash"):
        pytest.skip("Synthetic shell checks need dash")
    root = tmp_path / "dev"
    quasar = root / "system/vendor/quasar"
    (quasar / "ledpatterns").mkdir(parents=True)
    (quasar / "maind").write_bytes(b"synthetic")
    (quasar / "ledpatterns/alice_listening.led").write_text(LISTENING)
    (quasar / "ledpatterns/alice_speaking.led").write_text(SPEAKING)
    (quasar / "ledpatterns/alice_thinking.led").write_text(THINKING)
    (quasar / "ledpatterns/timer.led").write_text(
        TIMER + "# ————\ngradient 0 00ff45 1 000000 90\n")
    log = tmp_path / "led-util.log"
    (quasar / "led_util").write_text(f"""#!{sys.executable}
import os, signal, sys, time
def note(text):
    with open({str(log)!r}, "a") as out:
        out.write(text + "\\n")
def stop(number, frame):
    note(signal.Signals(number).name + " " + os.path.basename(sys.argv[1]))
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
note("start " + os.path.basename(sys.argv[1]) + " " + open(sys.argv[1]).read().splitlines()[-1])
while True:
    time.sleep(0.02)
""")
    (quasar / "led_util").chmod(0o700)
    (root / "tmp").mkdir()
    (root / "mounts").write_text(f"tmpfs {root}/tmp tmpfs rw 0 0\n")
    shims = tmp_path / "shims"
    shims.mkdir()
    # Match BusyBox pidof without spawning cat for every process on a busy CI host.
    (shims / "pidof").write_text(f"""#!{sys.executable}
import os, sys
for pid in os.listdir("/proc"):
    if not pid.isdigit():
        continue
    try:
        with open("/proc/" + pid + "/comm") as comm, open("/proc/" + pid + "/cmdline") as line:
            # Another test may run beside this one, with a synthetic station of its own.
            if comm.read().strip() == sys.argv[1] and {str(root)!r} in line.read():
                print(pid, end=" ")
    except OSError:
        pass
print()
""")
    (shims / "pidof").chmod(0o700)
    env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"}
    script = (vi.SCRIPT.replace("OWNER_UID=0", f"OWNER_UID={os.getuid()}")
              .replace("/system/", f"{root}/system/").replace("/proc/mounts", f"{root}/mounts")
              .replace("/tmp/alice-mcp-live.", f"{root}/tmp/alice-mcp-live.")
              .replace("for t in /tmp /run /dev/shm /var/run", f"for t in {root}/tmp"))
    monkeypatch.setattr(vi, "SCRIPT", script)

    def runner(target: Station, command: Any) -> str:
        assert target.native_mcp == {} and command.command.startswith("sh -s -- ")
        return subprocess.run(command.command.replace("sh -s", "dash -s", 1), shell=True,
                              input=command.data, env=env, capture_output=True, timeout=30,
                              check=True).stdout.decode()

    def spawn(target: Station, command: Any) -> Any:
        assert target.native_mcp == {}
        return subprocess.Popen(command.command.replace("sh -s", "dash -s", 1), shell=True,
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True)

    yield {"root": root, "log": log, "runner": runner, "spawn": spawn, "env": env}
    subprocess.run(["pkill", "-f", str(root)], check=False)


def players(device: dict[str, Any]) -> list[str]:
    out = subprocess.run(["pgrep", "-f", str(device["root"] / "tmp")], capture_output=True,
                         text=True, check=False).stdout
    return out.split()


def lines(device: dict[str, Any]) -> list[str]:
    log: Path = device["log"]
    return log.read_text().splitlines() if log.exists() else []


def wait(predicate: Any, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_helper_reads_plays_until_released_then_darkens_and_cleans(station: Any) -> None:
    ssh = ssh_only(native_station(station["root"], "led.show"))
    assert vi.read_pattern(station["runner"], ssh) == LISTENING
    pattern = vi.recolor(LISTENING, "red")
    command = vi.play_command(ssh, pattern, 90)
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started()
    wait(lambda: lines(station))
    time.sleep(0.3)
    assert hold.alive() and lines(station) == ["start indicator.led " + "000000 " * 6 + "80"]
    played = station["root"] / "tmp/alice-mcp-indicator/indicator.led"
    assert played.read_text() == pattern
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert lines(station) == ["start indicator.led " + "000000 " * 6 + "80",
                              "SIGTERM indicator.led",
                              "start off.led " + "000000 " * 6 + "100", "SIGTERM off.led"]
    assert not (station["root"] / "tmp/alice-mcp-indicator").exists() and not players(station)


@pytest.mark.parametrize("model,directory,zones", [
    ("station-mini3", "oknix", 6), ("station-mini3-pro", "ring", 16)])
def test_each_model_has_its_own_stock_effect_and_goes_dark_in_every_zone(  # Played at once.
        station: Any, model: str, directory: str, zones: int) -> None:
    stock = "loop\n" + "2f0ffe " * zones + "20\n"
    patterns = station["root"] / "system/vendor/quasar/ledpatterns"
    (patterns / directory).mkdir()
    (patterns / directory / "alice_listening.led").write_text(stock)
    ssh = Station(**{**ssh_only(native_station(station["root"], "led.show")).__dict__,
                     "model": model})
    assert vi.read_pattern(station["runner"], ssh) == stock  # Not the file Mini 1 keeps.
    command = vi._command(ssh, "play_verified", 20, vi.recolor(stock, "#00ffff"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started()
    wait(lambda: lines(station))
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert lines(station)[0] == "start indicator.led " + "00fefe " * zones + "20"
    assert "start off.led " + "000000 " * zones + "100" in lines(station)


def test_a_ready_light_starts_at_once_and_only_with_permission(
        station: Any, tmp_path: Path, monkeypatch: Any) -> None:
    allowed = native_station(station["root"], "led.show")
    controller = Controller(None, writes=True, runner=station["runner"])
    monkeypatch.setattr(controller, "station", lambda _: allowed)
    monkeypatch.setattr(vi, "_spawn", station["spawn"])
    hold = vi.ready(controller, "mini1", "#00ffff", 20)
    assert not lines(station) and players(station)  # Its player runs and shows nothing yet.
    assert hold.start()
    wait(lambda: lines(station))
    assert (station["root"] / "tmp/alice-mcp-indicator/indicator.led").read_text() == vi.often(
        vi.recolor(LISTENING, "#00ffff"))
    assert hold.release() == {"outcome": "applied", "left_running": False}
    (station["root"] / "system/vendor/quasar/maind").write_bytes(b"another firmware")
    with pytest.raises(SafetyError, match="firmware_mismatch"):
        vi.ready(controller, "mini1", "#00ffff", 20)
    for denied in (native_station(station["root"], "speech.say"),
                   Station(**{**allowed.__dict__, "preauthorize_all_actions": False}),
                   Station(**{**allowed.__dict__, "model": "station-lite"})):
        monkeypatch.setattr(controller, "station", lambda _, denied=denied: denied)
        monkeypatch.setattr(vi, "_spawn", lambda *_: pytest.fail("no SSH"))
        controller.runner = lambda *_: pytest.fail("no SSH")
        with pytest.raises(SafetyError):
            vi.ready(controller, "mini1", "#00ffff", 20)


@pytest.mark.parametrize("fate", ["used", "unused", "dead", "used twice"])
@pytest.mark.parametrize(("model", "directory", "zones"), [
    ("station-mini3", "oknix", 6), ("station-mini3-pro", "ring", 16)])
def test_a_framebuffer_ring_waits_frozen_in_the_dark(
        station: Any, model: str, directory: str, zones: int, fate: str) -> None:
    quasar = station["root"] / "system/vendor/quasar"
    (quasar / "ledpatterns" / directory).mkdir()
    (quasar / "ledpatterns" / directory / "alice_listening.led").write_text(
        "2f0ffe " * zones + "20\nloop\n" + "2f0ffe " * zones + "20\n")
    (station["root"] / "dev").mkdir()
    # That firmware's player opens no pipe, takes a while to start and notes what it shows.
    player = quasar / "led_util"
    player.write_text(player.read_text().split("note(\"start \"")[0] + f"""
os.path.isfile(sys.argv[1]) or sys.exit(255)
time.sleep(0.2)
ring = open({str(station["root"])!r} + "/dev/fb0", "w")
for words in map(str.split, open(sys.argv[1]).read().splitlines()):
    if len(words) > 1:
        note(("dark" if set(words[:-1]) == {{"000000"}} else "light") + f" {{len(words) - 1}}")
        time.sleep(int(words[-1]) / 1000)
time.sleep(60)
""")
    ssh = Station(**{**ssh_only(native_station(station["root"], "led.show")).__dict__,
                     "model": model})
    pattern = vi.recolor(vi.read_pattern(station["runner"], ssh), "#00ffff")
    command = vi._command(ssh, "prepare_verified", 20, pattern)
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started(prepared=True) and hold.renew()
    time.sleep(1.5)  # Longer than the dark second it starts with.
    dark, light = f"dark {zones}", f"light {zones}"
    assert lines(station) == [dark]
    if fate == "dead":
        subprocess.run(["pkill", "-KILL", "-f", f"{station['root']}.*wait.led"], check=True)
    times = {"unused": 0, "used twice": 2}.get(fate, 1)
    for used in range(times):
        if used:  # In the same session, and without a dark frame of its own.
            assert hold.again()
            assert lines(station)[-1] == dark
            time.sleep(1.5)
        assert hold.start()
        wait(lambda: lines(station)[-1] == light)
        time.sleep(0.2)
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert [line for line in lines(station) if line in {dark, light}] == (
        [dark, *[light, light, dark] * times])
    assert not (station["root"] / "tmp/alice-mcp-indicator").exists() and not players(station)


def test_the_effects_wait_side_by_side_and_each_puts_out_the_one_before(
        station: Any, monkeypatch: Any) -> None:
    allowed = native_station(station["root"], "led.show")
    controller = Controller(None, writes=True, runner=station["runner"])
    monkeypatch.setattr(controller, "station", lambda _: allowed)
    monkeypatch.setattr(vi, "_spawn", station["spawn"])
    speaking, thinking, listening = (vi.ready(controller, "mini1", "#00ffff", 20, effect) for effect
                                     in ("alice_speaking", "alice_thinking", "alice_listening"))
    timer = vi.ready(controller, "mini1", "purple", 20, "timer")
    folders = {name: station["root"] / f"tmp/alice-mcp-{name}"
               for name in ("speaking", "thinking", "indicator", "timer")}
    assert (folders["timer"] / "indicator.led").read_text() == (
        TIMER + "gradient 0 00ff45 1 000000 90\n")
    assert (folders["speaking"] / "indicator.led").read_text() == vi.often(
        vi.recolor(SPEAKING, "#00ffff"))
    drawn: list[str] = []  # The last frame of each effect that was shown, in turn.

    def shows(frame: str, *, ends: str = "") -> None:
        def seen() -> list[str]:
            return [" ".join(line.split()[-2:]) for line in lines(station)
                    if line.startswith("start")]

        drawn.append(frame)
        wait(lambda: len(seen()) >= len(drawn))
        assert seen() == drawn
        if ends:  # The one before it is gone at once.
            assert not subprocess.run(["pgrep", "-f", str(folders[ends])],
                                      capture_output=True).stdout

    for _ in range(2):
        assert listening.start()  # Somebody says her name,
        shows("000000 5")
        assert listening.process.stdin is not None
        listening.process.stdin.write(b"again\n")  # and the phrase is over. Even if that is
        listening.process.stdin.flush()
        assert thinking.start()  # told first, there is no dark frame between the two.
        shows("000909 5")
        assert listening.wait_started(prepared=True)
        assert speaking.start()
        shows("006565 5", ends="thinking")
        assert thinking.again()
        assert listening.start()  # Her name again while she speaks.
        shows("000000 5", ends="speaking")
        assert speaking.again()
        assert timer.start() and listening.again()  # A ring goes on after that phrase,
        shows("000000 90")
        assert listening.start()  # until somebody calls her once more.
        shows("000000 5", ends="timer")
        assert timer.again() and listening.again()
        shows("000000 100")  # Dark, now that nothing else is shown.
    for hold in (speaking, thinking, listening, timer):
        assert hold.release() == {"outcome": "applied", "left_running": False}
    assert not players(station) and not list((station["root"] / "tmp").iterdir())


@pytest.mark.parametrize("times", [0, 1, 2])
def test_prepared_player_waits_for_activation_and_cleans_on_disconnect(
        station: Any, times: int) -> None:
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi._command(ssh, "prepare_verified", 90, vi.recolor(LISTENING, "red"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started(prepared=True)
    assert not lines(station)  # The stock parser is waiting for the FIFO, not displaying red.
    dark = "start off.led " + "000000 " * 6 + "100"
    for used in range(times):
        if used:
            assert hold.again()  # The same session: dark, and the next one waits.
            assert lines(station).count(dark) == used
        assert hold.start()
        wait(lambda: [line.split()[1] for line in lines(station)].count("wait.led")
             > lines(station).count("SIGTERM wait.led") * 2)
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert lines(station).count(dark) == times
    assert sum(line.startswith("start ") for line in lines(station)) == 2 * times
    assert not (station["root"] / "tmp/alice-mcp-indicator").exists() and not players(station)


def test_a_child_that_ends_while_the_light_waits_is_no_order(
        station: Any, monkeypatch: Any) -> None:
    """That ends `read` in the shell of a Mini 1, too, which then still has the order of before."""
    ended = station["root"] / "ended"
    monkeypatch.setattr(vi, "SCRIPT", f"""
read() {{
    if [ "$2" = activation ] && [ -e {ended} ]; then rm {ended}; return 1; fi
    command read "$@"
}}""" + vi.SCRIPT)
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi._command(ssh, "prepare_verified", 90, vi.recolor(LISTENING, "red"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)

    def lit() -> int:
        return sum(line.startswith("start wait.led") for line in lines(station))

    assert hold.wait_started(prepared=True) and hold.start()
    wait(lambda: lit() == 1)
    ended.touch()
    assert hold.again()
    wait(lambda: not ended.exists())
    time.sleep(0.5)
    assert lit() == 1 and hold.alive()
    assert hold.start()
    wait(lambda: lit() == 2)
    assert hold.release() == {"outcome": "applied", "left_running": False}


@pytest.mark.parametrize("changed", [False, True])
def test_full_check_preparation_rechecks_firmware_before_first_frame(
        station: Any, changed: bool) -> None:
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi._command(ssh, "prepare", 90, vi.recolor(LISTENING, "red"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    try:
        assert hold.wait_started(prepared=True)
        assert not lines(station)
        if changed:
            (station["root"] / "system/vendor/quasar/maind").write_bytes(b"changed firmware")
        assert hold.start() is not changed
        result = hold.release()
        assert result == ({"outcome": "blocked", "error_code": "firmware_mismatch"}
                          if changed else {"outcome": "applied", "left_running": False})
        assert any(line.startswith("start ") for line in lines(station)) is not changed
        assert not players(station)
    finally:
        if hold.alive():
            hold.release()


@pytest.mark.parametrize(("changed", "pinned"), [(False, True), (True, True), (False, False)])
def test_pinned_stat_client_avoids_rehash_only_for_identical_nanosecond_metadata(
        station: Any, changed: bool, pinned: bool) -> None:
    root = station["root"]
    firmware = root / "system/vendor/quasar/maind"
    parent = root / "tmp/alice-mcp-live.synthetic"
    parent.mkdir(mode=0o700)
    client = parent / "client"
    client.write_text(f"""#!{sys.executable}
import os
s = os.stat({str(firmware)!r}, follow_symlinks=False)
print(s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
""")
    client.chmod(0o500)
    pin = hashlib.sha256(client.read_bytes()).hexdigest() if pinned else "0" * 64
    hashes = root / "hash-count"
    real_sha = shutil.which("sha256sum")
    shim = Path(station["env"]["PATH"].split(os.pathsep)[0]) / "sha256sum"
    shim.write_text(f"#!/bin/sh\n[ \"$1\" != '{firmware}' ] || echo x >> '{hashes}'\n"
                    f"exec '{real_sha}' \"$@\"\n")
    shim.chmod(0o700)
    ssh = ssh_only(native_station(root, "led.show"))
    command = vi._command(ssh, "prepare", 90, vi.recolor(LISTENING, "red"), state_pin=pin)
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    try:
        assert hold.wait_started(prepared=True) and not lines(station)
        if changed:
            stamp = firmware.stat()
            firmware.write_bytes(b"different")  # Same size and mtime: ctime must still invalidate.
            os.utime(firmware, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert hold.start() is not changed
        result = hold.release()
        assert result["outcome"] == ("blocked" if changed else "applied")
        assert len(hashes.read_text().splitlines()) == (1 if pinned and not changed else 2)
    finally:
        if hold.alive():
            hold.release()


@pytest.mark.parametrize("term_delay", [0, 1])
def test_background_player_ignoring_sigint_does_not_delay_darkening(
        station: Any, term_delay: int) -> None:
    player = station["root"] / "system/vendor/quasar/led_util"
    player.write_text(player.read_text().replace(
        "signal.signal(signal.SIGINT, stop)", "signal.signal(signal.SIGINT, signal.SIG_IGN)")
        .replace("    sys.exit(0)", f"    time.sleep({term_delay})\n    sys.exit(0)"))
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi.play_command(ssh, vi.recolor(LISTENING, "red"), 90)
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started()
    wait(lambda: lines(station))
    before = time.monotonic()
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert time.monotonic() - before < 2.5
    assert not players(station)


def test_prepared_indicator_also_prepares_dark_frame_before_releasing_red(station: Any) -> None:
    player = station["root"] / "system/vendor/quasar/led_util"
    player.write_text(player.read_text().replace(
        'note("start "', 'time.sleep(1.3)\nnote("start "'))
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi._command(ssh, "prepare_verified", 90, vi.recolor(LISTENING, "red"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started(prepared=True)
    time.sleep(1.5)
    assert hold.start()
    wait(lambda: any(line.startswith("start wait.led ") for line in lines(station)))
    time.sleep(1.5)  # The three-second command window lets the off-player initialize too.
    assert hold.release() == {"outcome": "applied", "left_running": False}
    assert "start off.led " + "000000 " * 6 + "100" in lines(station)
    assert not players(station)


def test_prepared_player_renewal_keeps_it_alive_past_original_deadline(
        station: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(vi, "SCRIPT", vi.SCRIPT.replace("sleep 240", "sleep 2"))
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi._command(ssh, "prepare_verified", 90, vi.recolor(LISTENING, "red"))
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    assert hold.wait_started(prepared=True)
    time.sleep(1.2)
    assert hold.renew()
    time.sleep(1.2)
    assert hold.alive() and not lines(station)
    assert hold.start()
    assert hold.release() == {"outcome": "applied", "left_running": False}


def test_on_device_deadline_and_dropped_session_never_leave_a_player(station: Any) -> None:
    ssh = ssh_only(native_station(station["root"], "led.show"))
    command = vi.play_command(ssh, vi.recolor(LISTENING, "red"), 1)
    hold = vi.Hold(station["spawn"](ssh, command), command.data)
    started = time.monotonic()
    wait(lambda: not hold.alive())  # stdin still open: the 1 s deadline ends it.
    assert time.monotonic() - started < 6
    assert hold.release()["outcome"] == "applied" and not players(station)
    stale = station["root"] / "tmp/alice-mcp-indicator"  # A helper killed outright.
    stale.mkdir(mode=0o700)
    (stale / "indicator.led").write_text(LISTENING)
    subprocess.Popen([str(station["root"] / "system/vendor/quasar/led_util"),
                      str(stale / "indicator.led")], env=station["env"], start_new_session=True)
    wait(lambda: players(station))
    assert vi.cleanup(station["runner"], ssh) == {"outcome": "cleanup", "left_running": False}
    assert not players(station) and lines(station)[-1] == "SIGTERM off.led"


def test_a_foreign_player_blocks_without_writing(station: Any) -> None:
    ssh = ssh_only(native_station(station["root"], "led.show"))
    other = station["root"] / "other.led"
    other.write_text("000000 " * 6 + "100\n")
    foreign = subprocess.Popen([str(station["root"] / "system/vendor/quasar/led_util"),
                                str(other)], env=station["env"])
    try:
        wait(lambda: lines(station))
        command = vi.play_command(ssh, vi.recolor(LISTENING, "red"), 90)
        hold = vi.Hold(station["spawn"](ssh, command), command.data)
        assert not hold.wait_started()
        result = hold.release()
        assert result == {"outcome": "blocked", "error_code": "player_busy"}
        assert lines(station) == ["start other.led " + "000000 " * 6 + "100"]
    finally:
        foreign.kill()
        foreign.wait()


def test_quasar_identity_ignores_players_and_the_sender_of_statistics(tmp_path: Path) -> None:
    """BusyBox `pidof maind` also lists led_util, a maind symlink, an answer being played and
    Quasar's own statistics, which crash without it: none may end the microphone's session as a
    restarted Quasar."""
    if not shutil.which("dash"):
        pytest.skip("Synthetic shell checks need dash")
    for pid, name in (("123", "maind"), ("321", "maind"), ("456", "led_util"), ("789", "maind")):
        stat = tmp_path / "proc" / pid / "stat"
        stat.parent.mkdir(parents=True)
        stat.write_text(" ".join([pid, f"({name})", "S", *map(str, range(1, 19)), "777\n"]))
    (tmp_path / "proc/123/cmdline").write_bytes(b"/system/vendor/quasar/maind\0--platformd\0")
    (tmp_path / "proc/321/cmdline").write_bytes(b"/system/vendor/quasar/maind\0--telemetry\0")
    (tmp_path / "proc/789/cmdline").write_bytes(b"./maind\0--gst-launch\0fdsrc fd=0\0")
    shims = tmp_path / "shims"
    shims.mkdir()
    for source in (wake_stream.SCRIPT, iop.GUARDS):
        start = source.index("identity() {")
        function = source[start:source.index("\n}\n", start) + 3].replace(
            "/proc/", f"{tmp_path}/proc/")
        digests = []
        for pids in ("123", "123 321 456 789", "321 456 789"):
            (shims / "pidof").write_text(f"#!/bin/sh\necho {pids}\n")
            (shims / "pidof").chmod(0o700)
            digests.append(subprocess.run(
                ["dash", "-c", function + "identity"], capture_output=True, text=True,
                env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"}, check=True).stdout)
        assert digests[0] == digests[1] != digests[2] and len(digests[0].strip()) == 64


# The indicator: lit while the «Голос» session is busy, then dark; error phrase on failure.

def agent(path: Path, status: str, last_event_id: int, age_s: float = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"session_status": status, "last_event_id": last_event_id,
                                "ts": int((time.time() - age_s) * 1000)}))


def canonical(samples: list[int], rate: int = 22050, extra: bytes = b"") -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    data = buffer.getvalue()
    if extra:  # A converter's LIST chunk before the samples.
        chunk = b"LIST" + struct.pack("<I", len(extra)) + extra
        data = (data[:4] + struct.pack("<I", len(data) - 8 + len(chunk)) + data[8:36] + chunk
                + data[36:])
    return data


LOUD = [20000, -20000, 100] * 100


def indicator(station: Any, monkeypatch: Any, tmp_path: Path, **config: Any) -> Any:
    sound = tmp_path / "vins_error.wav"
    sound.write_bytes(canonical(LOUD, extra=b"INFOISFT\x04\x00\x00\x00x\x00\x00\x00"))
    voice = {"backend": "ssh_led", "max_seconds": 90,
             "error_sound": {"path": str(sound),
                             "sha256": hashlib.sha256(sound.read_bytes()).hexdigest()}}
    voice.update(config)
    mini = native_station(station["root"], "led.show", "speech.say", indicator=voice)
    controller = Controller(None, writes=True, runner=station["runner"])
    monkeypatch.setattr(controller, "station", lambda _: mini)
    played: list[Any] = []

    def play(target: Any, station_arg: Station, audio: bytes) -> dict[str, Any]:
        played.append((lines(station)[-1] if lines(station) else None, audio))
        return {"outcome": "applied"}

    state = tmp_path / "agent.json"
    item = vi.Indicator(controller, "mini1", spawn=station["spawn"], state_path=state,
                        play=play)
    item.pickup_s = 3.0
    return item, state, played


def test_lit_while_busy_then_dark_when_the_agent_answers(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, state, played = indicator(station, monkeypatch, tmp_path)
    assert item.status()["state"] == "idle"
    agent(state, "idle", 1)
    item.wake(5)
    wait(lambda: item.status()["state"] == "lit")
    agent(state, "busy", 5)
    time.sleep(3.5)  # Past the pickup window: busy keeps it lit.
    item.wake(6)  # A new command while lit extends; never a second player.
    agent(state, "busy", 6)
    assert item.status()["state"] == "lit" and len(players(station)) == 2
    agent(state, "idle", 6)
    wait(lambda: item.status()["state"] == "idle")
    assert [x.split()[0] for x in lines(station)] == ["start", "SIGTERM", "start", "SIGTERM"]
    assert not players(station) and not played
    item.close()
    assert item.status()["clean"] is True


def test_managed_wake_stays_lit_without_agent_until_playback_completes(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, state, played = indicator(station, monkeypatch, tmp_path)
    item.pickup_s = 0.1
    item.wake(42, managed=True)
    wait(lambda: item.status()["state"] == "lit")
    agent(state, "idle", 42)
    time.sleep(0.3)
    assert item.status()["state"] == "lit"
    item.complete(41)  # An earlier turn cannot turn this one off.
    assert item._verdict() == "busy"
    item.complete(42)
    wait(lambda: item.status()["state"] == "idle")
    assert not played
    item.close()


def test_wake_refreshes_the_limit_before_the_cloud_deadline_is_bound(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    config = item._config()
    monkeypatch.setattr(item, "_config", lambda: {**config, "max_seconds": 5})
    item.wake(43, managed=True)
    assert item.max_s == 5
    item.complete(43)
    item.close()


@pytest.mark.parametrize("changed", ["none", "state", "expired", "ssh"])
def test_prepared_indicator_rechecks_native_state_before_skipping_slow_hash(
        station: Any, monkeypatch: Any, tmp_path: Path, changed: str) -> None:
    stamp = ["a" * 64]
    monkeypatch.setattr(native_transport, "_state", lambda *args: stamp[0])
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        wait(lambda: item.status().get("prepared") is True)
        assert not lines(station)  # Preparation must never light the ring.
        if changed == "state":
            stamp[0] = "b" * 64
        elif changed == "expired":
            now = item.controller.clock() + 301
            monkeypatch.setattr(item.controller, "clock", lambda: now)
        elif changed == "ssh":
            item.controller.station("mini1").known_hosts_file.write_text("rotated synthetic key\n")
        commands: list[Any] = []
        spawn = item.spawn

        def record(target: Station, command: Any) -> Any:
            commands.append(command)
            return spawn(target, command)

        item.spawn = record
        item.wake(44, managed=True)
        wait(lambda: item.state == "lit" and any(
            line.startswith("start ") for line in lines(station)))
        assert len(commands) == (1 if changed == "ssh" else 0)
        assert all(" prepare_verified " in command.command for command in commands)
        assert item.prepared is None  # A warm preview is consumed once.
        item.complete(44)
    finally:
        item.close()


def test_managed_completion_wakes_indicator_without_waiting_for_poll(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vi, "POLL_S", 10)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        item.wake(46, managed=True)
        wait(lambda: item.state == "lit")
        item.complete(46)
        wait(lambda: item.state == "idle", seconds=3)
    finally:
        item.close()


def test_fresh_state_rebinds_preview_without_restarting_unchanged_prepared_player(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    stamp = ["a" * 64]
    monkeypatch.setattr(native_transport, "_state", lambda *args: stamp[0])
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        wait(lambda: item.prepared is not None)
        warmed = item.warm
        stamp[0] = "b" * 64
        item._prepare()
        assert item.warm is warmed and item.prepared is not None
        assert item.controller.take_plan(*item.prepared).remote_sha256 == stamp[0]
        assert not lines(station)
    finally:
        item.close()


def test_native_to_ssh_fallback_rechecks_firmware_changed_after_idle_preparation(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vi.Indicator, "_loop", lambda self: None)
    native_available = [True]

    def state(*args: Any) -> str:
        if not native_available[0]:
            raise SafetyError("Native preview state unavailable; no action dispatched")
        return "a" * 64

    monkeypatch.setattr(native_transport, "_state", state)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    active = None
    try:
        item._prepare()
        native_hold = item.warm
        assert native_hold is not None and item.prepared is not None
        native_available[0] = False
        item._prepare()  # Firmware still matches while the SSH preview is prepared.
        ssh_hold = item.warm
        assert ssh_hold is not None and item.prepared is not None
        (station["root"] / "system/vendor/quasar/maind").write_bytes(b"changed firmware")
        item.wake(48, managed=True)
        active = item._start()
        assert active is None and item.reason == "firmware_mismatch"
        assert ssh_hold is not native_hold
        assert not any(line.startswith("start ") for line in lines(station))
        assert not players(station)
    finally:
        if active is not None:
            item._finish(active)
        item.close()


def test_uncertain_preparation_never_falls_through_to_another_player(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        item.pattern = LISTENING
        monkeypatch.setattr(item, "_prepare", lambda: setattr(item, "latched", True))
        monkeypatch.setattr(item, "_verdict", lambda: "busy")
        monkeypatch.setattr(item, "spawn", lambda *args: pytest.fail("uncertain write retried"))
        assert item._start() is None and item.latched
    finally:
        item.close()


def test_deferred_indicator_does_not_touch_station_before_source_is_ready(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    mini = native_station(station["root"], "led.show", indicator={"backend": "ssh_led"})
    controller = Controller(None, writes=True, runner=station["runner"])
    monkeypatch.setattr(controller, "station", lambda _: mini)
    states: list[bool] = []
    monkeypatch.setattr(native_transport, "_state", lambda *args: states.append(True) or "a" * 64)
    item = vi.Indicator(controller, "mini1", spawn=station["spawn"],
                        state_path=tmp_path / "state", defer_preparation=True)
    try:
        item._prepare()
        assert not states and item.warm is None
        item.listen_ready()
        wait(lambda: item.prepared is not None)
        assert states and not lines(station)
    finally:
        item.close()


def test_unavailable_resident_still_prepares_the_explicit_ssh_indicator(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    def unavailable(*args: Any) -> str:
        raise SafetyError("Native preview state unavailable; no action dispatched")

    monkeypatch.setattr(native_transport, "_state", unavailable)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        wait(lambda: item.prepared is not None, seconds=3)
        assert item.warm is not None and not lines(station)
        monkeypatch.setattr(item, "spawn", lambda *args: pytest.fail("cold launch on wake"))
        item.wake(47, managed=True)
        wait(lambda: item.state == "lit")
        assert item.prepared is None
        item.complete(47)
    finally:
        item.close()


def test_prepared_indicator_does_not_cache_write_permission(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(native_transport, "_state", lambda *args: "a" * 64)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        wait(lambda: item.status().get("prepared") is True)
        item.controller.writes = False
        item.wake(45, managed=True)
        wait(lambda: item.status()["state"] == "unavailable")
        assert not lines(station)
        item.complete(45)
    finally:
        item.close()


@pytest.mark.parametrize("changed", ["none", "state", "ssh", "station", "revoked"])
def test_rearming_reuses_pattern_only_for_the_same_verified_station_state(
        station: Any, monkeypatch: Any, tmp_path: Path, changed: str) -> None:
    stamp = ["a" * 64]
    monkeypatch.setattr(native_transport, "_state", lambda *args: stamp[0])
    reads: list[Station] = []

    def read(runner: Any, target: Station, *, verified: bool = False) -> str:
        assert verified
        reads.append(target)
        return LISTENING

    monkeypatch.setattr(vi, "read_pattern", read)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        wait(lambda: item.prepared is not None)
        first = item.prepared
        assert first is not None and len(reads) == 1
        item.controller.take_plan(*first)
        item.prepared = None
        if changed == "state":
            stamp[0] = "b" * 64
        elif changed == "ssh":
            item.controller.station("mini1").known_hosts_file.write_text("rotated synthetic\n")
        elif changed == "station":
            old = item.controller.station("mini1")
            new = Station(**{**old.__dict__, "port": 2223})
            monkeypatch.setattr(item.controller, "station", lambda _: new)
        elif changed == "revoked":
            item.controller.writes = False
        item._prepare()
        assert len(reads) == (1 if changed in {"none", "revoked"} else 2)
        if changed == "revoked":
            assert item.prepared is None
        else:
            assert item.prepared is not None and item.prepared != first
            item.controller.take_plan(*item.prepared)
            with pytest.raises(SafetyError):
                item.controller.take_plan(*item.prepared)
        assert not any(line.startswith("start ") for line in lines(station))
    finally:
        item.close()


def test_invalid_warmup_pattern_does_not_kill_indicator_worker(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(native_transport, "_state", lambda *args: "a" * 64)

    def invalid(*args: Any, **kwargs: Any) -> str:
        raise ValueError("unknown pattern line")

    monkeypatch.setattr(vi, "read_pattern", invalid)
    item, _, _ = indicator(station, monkeypatch, tmp_path)
    try:
        item.wake(46, managed=True)
        wait(lambda: item.status()["state"] == "unavailable")
        assert item.thread.is_alive() and not lines(station)
        assert item.status()["reason"] == "pattern_format_unknown"
        item.complete(46)
    finally:
        item.close()


@pytest.mark.parametrize("failure", ["error", "timeout"])
def test_error_or_timeout_darkens_first_then_plays_the_stock_phrase_once(
        station: Any, monkeypatch: Any, tmp_path: Path, failure: str) -> None:
    item, state, played = indicator(station, monkeypatch, tmp_path, max_seconds=4)
    item.wake(7)
    agent(state, "busy", 7)
    wait(lambda: item.status()["state"] == "lit")
    if failure == "error":
        agent(state, "error", 7)
    wait(lambda: played, 12)
    time.sleep(0.5)
    assert len(played) == 1 and played[0][0] == "SIGTERM off.led"  # Dark before speaking.
    audio = played[0][1]
    assert audio[:4] == b"RIFF" and audio[36:40] == b"data" and len(audio) == 44 + 600
    assert max(abs(s) for (s,) in struct.iter_unpack("<h", audio[44:])) <= 8191
    assert item.status()["error_sound"] == "applied"
    item.close()
    assert not players(station)


def test_error_sound_is_skipped_on_a_hash_mismatch(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, state, played = indicator(station, monkeypatch, tmp_path)
    (tmp_path / "vins_error.wav").write_bytes(canonical([1, 2, 3]))
    item.wake(8)
    agent(state, "error", 8)
    wait(lambda: item.status()["error_sound"] is not None)
    assert not played and item.status()["error_sound"] == "skipped_sound_unavailable"
    item.close()


def test_off_backend_does_nothing_and_unknown_is_never_retried(
        station: Any, monkeypatch: Any, tmp_path: Path) -> None:
    item, state, played = indicator(station, monkeypatch, tmp_path, backend="off")
    item.wake(1)
    agent(state, "error", 1)
    time.sleep(0.5)
    assert item.status()["state"] == "off" and not lines(station) and not played
    item.close()
    item, state, _ = indicator(station, monkeypatch, tmp_path)
    release = vi.Hold.release

    def lost_receipt(self: Any, timeout: float = 20) -> dict[str, Any]:
        release(self, timeout)  # Owned transport closes, but its result is unavailable.
        return {"outcome": "unknown"}

    monkeypatch.setattr(vi.Hold, "release", lost_receipt)
    item.wake(2)
    agent(state, "busy", 2)
    wait(lambda: item.status()["state"] == "lit" and lines(station))
    agent(state, "idle", 2)
    wait(lambda: item.status()["state"] == "unavailable")
    assert item.status()["reason"] == "unknown_inspect_locally_do_not_retry"
    starts = len([x for x in lines(station) if x.startswith("start")])
    item.wake(3)
    agent(state, "busy", 3)
    time.sleep(1)
    assert len([x for x in lines(station) if x.startswith("start")]) == starts  # Latched.
    item.close()  # The stop still cleans up and verifies no player remains.
    assert not players(station) and item.status()["clean"] is True


def test_play_pcm_sends_the_pinned_canonical_wav_through_the_resident(
        tmp_path: Path, monkeypatch: Any) -> None:
    mini = native_station(tmp_path, "speech.say")
    mini = Station(**{**mini.__dict__, "controls": {**mini.controls, "local_tts": {
        "model_file": "/PRIVATE/voice.onnx", "model_sha256": "a" * 64,
        "config_sha256": "b" * 64}}})
    controller = Controller(None, writes=True)
    monkeypatch.setattr(controller, "station", lambda _: mini)
    monkeypatch.setattr(native_transport, "_state", lambda *args: "s" * 64)
    sent: list[Any] = []
    raw = canonical(LOUD, extra=b"INFOISFT\x04\x00\x00\x00x\x00\x00\x00")
    audio = vi.stock_wav(raw)
    assert audio[:4] == b"RIFF" and audio[36:40] == b"data" and len(audio) == 44 + 600
    assert max(abs(s) for (s,) in struct.iter_unpack("<h", audio[44:])) == 8191

    def call(station: Station, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        sent.append((tool, arguments))
        return {"outcome": "applied", "playback_started": True, "playback_completed": True,
                "cleanup_verified": True, "frames_written": 300, "input_frames": 300,
                "sample_rate": 22050, "stage": "complete", "alsa_return_code": 0,
                "hardware_parameters_verified": True, "playback_elapsed_ms": 14,
                "quasar_running": True, "do_not_retry": True, "evidence_class": "analytical",
                "physical_effects_verified": False, "tts_backend": "local_pcm"}

    monkeypatch.setattr(native_transport, "call", call)
    assert native_transport.play_pcm(controller, mini, audio)["outcome"] == "applied"
    (tool, arguments), = sent
    assert tool == "run_station_action" and arguments["action"] == "speech.say"
    assert arguments["expected_state_sha256"] == "s" * 64
    assert arguments["parameters"]["sha256"] == hashlib.sha256(audio).hexdigest()

    def broken(*args: Any) -> Any:
        raise OSError("SENSITIVE_SENTINEL")

    monkeypatch.setattr(native_transport, "call", broken)
    result = native_transport.play_pcm(controller, mini, audio)
    assert result["outcome"] == "unknown" and "SENSITIVE" not in str(result)
    with pytest.raises(SafetyError):  # Only where the resident expects host PCM.
        native_transport.play_pcm(controller, native_station(tmp_path, "speech.say"), audio)


def test_cancelling_pcm_verifies_resident_cleanup_without_resending_playback(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    mini = native_station(tmp_path, "speech.say")
    mini = Station(**{**mini.__dict__, "controls": {**mini.controls, "local_tts": {
        "model_file": "/PRIVATE/voice.onnx", "model_sha256": "a" * 64,
        "config_sha256": "b" * 64}}})
    c = Controller(None, writes=True)
    monkeypatch.setattr(c, "station", lambda _: mini)
    cancel = threading.Event()
    states = []

    def state(*args: Any, **kwargs: Any) -> str:
        states.append(kwargs)
        return "a" * 64

    monkeypatch.setattr(native_transport, "_state", state)
    calls = []

    def call(*args: Any, **kwargs: Any) -> Any:
        calls.append(args[1])
        assert kwargs["cancel"] is cancel
        cancel.set()
        raise SafetyError("cancelled synthetic transport")

    monkeypatch.setattr(native_transport, "call", call)
    audio = vi.stock_wav(canonical(LOUD))
    assert native_transport.play_pcm(c, mini, audio, cancel=cancel) == {
        "outcome": "cancelled", "cleanup_verified": True, "do_not_retry": True}
    assert calls == ["run_station_action"] and states == [{"cancellable": True}] * 2
    native_transport.play_pcm(c, mini, audio, cancel=cancel)
    assert calls == ["run_station_action"]  # Cancellation before dispatch makes no write.


# Capture over explicit SSH (still used by other Mini 1 LED actions) and its pruning.

def complete(records: list[str]) -> str:
    return ("outcome=complete\ncapture_id=" + CAPTURE + "\ncapture_ready=0\n"
            "remaining_seconds=0\ncleanup_verified=1\ntruncated=0\n"
            + "".join(f"record={r}\n" for r in records))


@pytest.mark.parametrize("records,usable", [
    (["01" + "0c0804" * 6, "25aa", "01" + "00" * 18, "25aa"], True),
    (["01" + "00" * 18, "25aa", "01" + "00" * 18, "25aa"], False),  # Alice never lit.
    (["01" + "0c0804" * 6, "25aa"], False),  # No idle frame at the end.
    (["01" + "0c0804" * 5 + "000000", "25aa", "01" + "00" * 18, "25aa"], False),
    ([], False),
])
def test_capture_start_and_status_over_ssh_report_usable_evidence(
        tmp_path: Path, monkeypatch: Any, records: list[str], usable: bool) -> None:
    mini = native_station(tmp_path, "led.capture")
    commands: list[str] = []

    def runner(target: Station, command: Any) -> str:
        assert target.native_mcp == {}
        commands.append(command.command.split()[3])
        if command.command.split()[3] == "inspect":
            return "outcome=ready\nstate_sha256=" + "c" * 64 + "\n"
        if command.command.split()[3] == "apply":
            nonce = command.command.split()[4]
            return (f"outcome=capturing\ncapture_id={nonce}\ncapture_ready=1\n"
                    "remaining_seconds=29\ncleanup_verified=0\ntruncated=0\n")
        return complete(records)

    controller = Controller(None, writes=True, runner=runner)
    monkeypatch.setattr(controller, "station", lambda _: mini)
    with pytest.raises(SafetyError, match="native"):  # No silent fallback without the flag.
        controls.preview(controller, "mini1", "led.capture", {"duration_seconds": 30})
    with pytest.raises(SafetyError, match="Explicit SSH"):
        controls.preview(controller, "mini1", "audio.volume", {"percent": 5}, ssh=True)
    started = vi.capture_start(controller, "mini1", 30)
    assert started["outcome"] == "capturing" and started["capture_ready"] is True
    status = vi.capture_status(controller, "mini1", CAPTURE)
    assert status["outcome"] == "complete" and status["usable"] is usable
    assert status["records"] == len(records)
    assert commands == ["inspect", "inspect", "apply", "capture_status"]


def results(root: Path, phases: list[str]) -> list[str]:
    """Capture result directories, oldest first, with the given phases."""
    captures = root / "data/opt/alice-mcp/led-captures"
    captures.mkdir(parents=True, exist_ok=True)
    for path in (captures, captures.parent):
        path.chmod(0o700)
    names = []
    for i, phase in enumerate(phases, 1):
        name = f"{i:032x}"
        directory = captures / name
        directory.mkdir(mode=0o700)
        (directory / "cleaning").mkdir()
        (directory / "phase").write_text(phase + "\n")
        (directory / "cleanup").write_text(("1" if phase == "complete" else "0") + "\n")
        os.utime(directory, (1_000_000 + i, 1_000_000 + i))
        names.append(name)
    return names


def test_new_capture_prunes_old_completed_results(shell_device: Any) -> None:  # noqa: F811
    root, _, _ = shell_device
    names = results(root, ["unknown"] + ["complete"] * 15)
    captures = root / "data/opt/alice-mcp/led-captures"
    req = request()
    preview = run_device(shell_device, req)  # 16 results, but old ones can go: not blocked.
    assert preview["outcome"] == "ready" and len(list(captures.iterdir())) == 16
    started = run_device(shell_device, dict(req, mode="apply",
                                           expected_sha256=preview["state_sha256"]))
    assert started["outcome"] == "capturing"
    kept = {names[0], *names[-7:], req["nonce"]}  # Needs inspection; the newest 7.
    assert {p.name for p in captures.iterdir()} == kept
    time.sleep(5.2)  # Let the detached worker finish inside the temporary tree.


def test_capture_still_blocks_when_results_need_inspection(shell_device: Any) -> None:  # noqa: F811
    root, _, _ = shell_device
    results(root, ["unknown"] * 16)
    assert run_device(shell_device, request())["outcome"] == "blocked"


# Private configuration: voice.indicator inside the voice block.

def inventory(tmp_path: Path, **indicator: Any) -> Path:
    voice: dict[str, Any] = {k: f"/private/{k}" for k in ("client", "mww", "libvosk",
                                                          "vosk_zip")}
    if indicator:
        voice["indicator"] = indicator
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps({"stations": [
        {"id": "other", "model": "station-lite", "host": "h", "port": 22},
        {"id": "mini1", "model": "station-mini", "native_mcp": {"url": "u"},
         "controls": {"firmware_sha256": "a" * 64, "voice": voice}}]}, indent=1))
    path.chmod(0o600)
    return path


def test_configure_saves_indicator_with_private_backup(tmp_path: Path) -> None:
    path = inventory(tmp_path, palette_index=4)
    original = path.read_bytes()
    saved = vi.configure(path, "mini1", backend="ssh_led", palette_index=None)
    assert saved["indicator"] == {"backend": "ssh_led"}  # None removes a field.
    backup = tmp_path / saved["backup"]
    assert backup.read_bytes() == original and backup.stat().st_mode & 0o777 == 0o600
    data = json.loads(path.read_text())
    assert data["stations"][0] == json.loads(original)["stations"][0]
    assert data["stations"][1]["controls"]["voice"]["indicator"] == saved["indicator"]
    assert path.stat().st_mode & 0o777 == 0o600
    sound = {"path": "/PRIVATE/vins_error.wav", "sha256": "b" * 64}
    vi.configure(path, "mini1", error_sound=sound)
    indicator = json.loads(path.read_text())["stations"][1]["controls"]["voice"]["indicator"]
    assert indicator == {"backend": "ssh_led", "error_sound": sound}
    before = path.read_bytes()
    for station_id, fields in [("mini1", {"color": "crimson"}), ("mini1", {"colour": 1}),
                               ("ghost", {"backend": "off"}), ("other", {"backend": "off"})]:
        with pytest.raises(SafetyError):
            vi.configure(path, station_id, **fields)
    assert path.read_bytes() == before
