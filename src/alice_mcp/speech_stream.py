"""speech.say for stations without the resident agent.

The host synthesizes (private `local_tts`), then streams one canonical WAV over pinned
SSH into the firmware's own GStreamer player: the `audio.play` pipeline with a pipe
instead of a file. Mini 1's firmware has no such player; there the resident agent's
reviewed player (`native/pcm_player.c`), already on the station, takes the same stream.
Nothing is installed or written on the station, the text never leaves the host, and
Quasar keeps running. Needs only stock shell tools, no Python.
"""

from __future__ import annotations

import hashlib
import shlex
import threading
from collections.abc import Callable
from typing import Any

from alice_mcp import device_runtime as rt
from alice_mcp import local_tts
from alice_mcp.core import Controller, SafetyError, SSHStream, Station, _ssh
from alice_mcp.pcm_pilot import PLAYER_SHA256

ERRORS = frozenset({"not_owner", "runtime_tools_missing", "firmware_mismatch",
                    "quasar_not_running", "preview_state_changed", "player_missing"})
PLAYER = "/data/opt/alice-mcp-agent/pcm-player"
# The highest sample of a hub's voice, where it is not the 8191 of the resident's player: then
# it is as loud as stock Alice's own phrases, -19 LUFS, at the same level of the station.
LOUDEST = {"station-mini3": 26000, "station-mini3-pro": 26000}
# shortcut: the 26 s watchdog and run_ssh's fixed 30 s leave little room around a 20 s
# utterance; give this path its own SSH timeout if long phrases end as `unknown`.
SCRIPT = r'''OWNER_UID=0
Q=/system/vendor/quasar
LOG=/data/quasar/daemons_logs/maind.log
SHM=/proc/sysvipc/shm
P=''' + PLAYER + r'''
exec 2>/dev/null
LC_ALL=C; export LC_ALL
mode=$1; firmware=$2; binding=$3; expected=$4; size=$5
no() { printf '{"outcome":"blocked","error_code":"%s"}\n' "$1"; exit 0; }
[ "$(id -u)" = "$OWNER_UID" ] || no not_owner
for c in awk grep head kill pidof sha256sum sleep; do
    command -v "$c" >/dev/null 2>&1 || no runtime_tools_missing
done
[ -f "$Q/maind" ] && [ ! -L "$Q/maind" ] || no firmware_mismatch
actual=$(sha256sum "$Q/maind" | awk '{ print $1 }')
[ "$actual" = "$firmware" ] || no firmware_mismatch
pidof maind >/dev/null || no quasar_not_running
boot=$(sha256sum /proc/sys/kernel/random/boot_id | awk '{ print $1 }')
state=$(printf '%s\n' "$actual" "$boot" "$binding" | sha256sum | awk '{ print $1 }')
own=$(sha256sum "$P" | awk '{ print $1 }')
if [ "$mode" = inspect ]; then
    [ "$own" = ''' + PLAYER_SHA256 + r''' ] || grep -qF -e --gst-launch "$Q/maind" ||
        no player_missing
    printf '{"outcome":"ready","state_sha256":"%s"}\n' "$state"
    exit 0
fi
[ "$mode" = apply ] && [ "$expected" = "$state" ] || no preview_state_changed
cd "$Q" || no firmware_mismatch
exec 3<&0
# The player reads a pipe that ends with the audio. The SSH stream stays open behind it, and
# its own end silences the player: the host wants that, or is gone.
: | {
    # A background job's own stdin is /dev/null: hand it the pipe explicitly.
    exec 4>/proc/self/fd/0 5<&0 </dev/null
    if [ "$own" = ''' + PLAYER_SHA256 + r''' ]; then
        # shortcut: at 24 kHz this player fails on a real Mini 1; Home Assistant sends 22.05 kHz.
        ALSA_PLUGIN_DIR=/nonexistent "$P" --play <&5 3<&- 4>&- 5<&- >/dev/null &
    else
        # queue2 holds all the audio: else the stream's end waits behind what is not played yet.
        LD_LIBRARY_PATH=$Q:$Q/libs ./maind --gst-launch "fdsrc fd=0 ! \
queue2 max-size-bytes=2000000 max-size-buffers=0 max-size-time=0 ! decodebin ! audioconvert ! \
audioresample ! alsasink device=default" <&5 3<&- 4>&- 5<&- >/dev/null &
    fi
    player=$!
    echo "note playing"
    # Quasar hears its own quick words over this sound, too, and logs them. The volume it sets
    # itself, but its «хватит» ends no sound except its own.
    (
        exec 6<"$LOG" || exit
        cat <&6
        while kill -0 "$player"; do
            while read -r line <&6; do
                case $line in
                *spotted*стоп* | *spotted*хватит* | *spotted*пауза*) word=hushed ;;
                *spotted*громче*) word=louder ;;
                *spotted*тише*) word=quieter ;;
                *) continue ;;
                esac
                echo "note $word" >&7
                [ "$word" != hushed ] || kill -9 "$player"
            done
            sleep 0.1 7>&-
        done
    ) 3<&- 4>&- 5<&- 7>&1 >/dev/null &
    ear=$!
    ( head -c "$size" <&3 >&4; exec 4>&-; read -r _ <&3; kill -9 "$player" ) 5<&- >/dev/null &
    feeder=$!
    exec 4>&- 5<&-
    ( sleep 26; kill -9 "$player" ) 3<&- >/dev/null &
    guard=$!
    wait "$player"; code=$?
    kill "$guard" "$feeder" "$ear"
    # Both Mini 3 mix the sound of all programs in one place (dmix, ipc_key 1024). Its last user,
    # when killed, leaves it behind, and the next sound, stock Alice's too, never begins.
    left=$(awk '($1 == 1024 || $1 == 1025) && $7 == 0 { print "-m", $2 }' "$SHM")
    [ -z "$left" ] || ipcrm $left
    running=false; if pidof maind >/dev/null; then running=true; fi
    printf '{"outcome":"played","player_exit":%s,"quasar_running":%s}\n' "$code" "$running"
}
'''


_ready: dict[str, str] = {}  # Station id: the state `play` inspected; every play rechecks it.


def _launch(*args: str, audio: bytes = b"", stop: threading.Event | None = None,
            told: Callable[[str], None] | None = None) -> SSHStream:
    return SSHStream("sh -c " + shlex.quote(SCRIPT) + " sh "
                     + " ".join(shlex.quote(a) for a in (*args, str(len(audio)))),
                     audio, stop, told)


def command(request: dict[str, Any], audio: bytes = b"") -> SSHStream:
    """Only validated internal requests from the existing approval orchestrator."""
    mode, expected = request["mode"], request.get("expected_sha256", "")
    policy = rt.validate_policy(request["policy"], request["model"])
    params = rt.validate_parameters("speech.say", request["params"], policy, request["model"])
    if (mode not in {"inspect", "apply"} or request["action"] != "speech.say"
        or request["schema"] != rt.SCHEMA or "local_tts" not in policy
        or not rt.allows(policy, "speech.say")
        or not rt._match(rt.HEX64, policy.get("firmware_sha256"))
        or (mode == "apply") != bool(audio)
        or (mode == "apply") != rt._match(rt.HEX64, expected)):
        raise SafetyError("Invalid speech stream request")
    # The preview is bound to the policy and the text; the text itself stays on the host.
    binding = hashlib.sha256(rt._encode(policy) + params["text"].encode()).hexdigest()
    return _launch(mode, policy["firmware_sha256"], binding, expected, audio=audio)


def _result(raw: str) -> dict[str, Any]:
    """Flags only; anything else from the station is never success."""
    try:
        if len(raw) > 1024:
            raise ValueError
        result = rt._json(raw.encode("utf-8"))
        if (rt._keys(result, {"outcome", "error_code"}) and result["outcome"] == "blocked"
                and result["error_code"] in ERRORS):
            return {"outcome": "blocked", "error_code": result["error_code"]}
        if (rt._keys(result, {"outcome", "state_sha256"}) and result["outcome"] == "ready"
                and rt._match(rt.HEX64, result["state_sha256"])):
            return dict(result)
        if (not rt._keys(result, {"outcome", "player_exit", "quasar_running"})
            or result["outcome"] != "played" or type(result["player_exit"]) is not int
            or type(result["quasar_running"]) is not bool):
            raise ValueError
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise SafetyError("Speech stream result invalid; inspect locally") from None
    done = result["player_exit"] == 0
    return {"outcome": "applied" if done else "unknown", "playback_completed": done,
            "quasar_running": result["quasar_running"], "tts_backend": "host_stream"}


def invoke(controller: Controller, station: Station, request: dict[str, Any]) -> dict[str, Any]:
    if request["mode"] == "inspect":
        result = _result(controller.runner(station, command(request)))
        if result["outcome"] != "ready":
            raise SafetyError("Speech preview blocked: " + result.get("error_code", "state"))
        return result
    try:
        audio = local_tts.speak(request["params"]["text"], station.controls["local_tts"])
        local_tts.wav_parameters(audio)
    except local_tts.SpeechCommandError as error:
        return {"outcome": "blocked", "error": f"{error}; nothing was sent to the station"}
    except Exception:
        return {"outcome": "blocked",
                "error": "Local synthesis unavailable; nothing was sent to the station"}
    result = _result(controller.runner(station, command(request, audio)))
    if result["outcome"] == "ready":
        raise SafetyError("Station did not acknowledge playback")
    return result


def loudest(station: Station) -> int:
    return LOUDEST.get(station.model, 8191)


def play(controller: Controller, station_id: str, audio: bytes,
         stop: threading.Event | None = None,
         told: Callable[[str], None] | None = None) -> dict[str, Any]:
    """One canonical WAV that a smart-home hub synthesized (satellite.py), same fixed player.
    `stop` silences it at once. `told` hears «playing» when it begins, and what Quasar's own
    quick words did meanwhile: «hushed» when one of them ended it, «louder» and «quieter» when
    Quasar changes the volume."""
    from alice_mcp import controls

    station = controller.station(station_id)
    local_tts.wav_parameters(audio, loudest(station))
    controls._check_permission(controller, station, "speech.say")
    if not station.preauthorize_all_actions:
        raise SafetyError("Station has no standing authorization; nothing was played")
    ssh, firmware = _ssh(station), station.controls["firmware_sha256"]
    binding = hashlib.sha256(rt._encode(station.controls)).hexdigest()
    with controller.execution_lock(station.id):
        result: dict[str, Any] = {}
        for _ in range(2):
            if station.id not in _ready:
                result = _result(controller.runner(ssh, _launch("inspect", firmware, binding, "")))
                if result["outcome"] != "ready":
                    return result
                _ready[station.id] = result["state_sha256"]
            try:
                result = _result(controller.runner(ssh, _launch(
                    "apply", firmware, binding, _ready[station.id], audio=audio, stop=stop,
                    told=told)))
            except SafetyError:
                return {"outcome": "unknown"}  # It may have sounded: never sent again.
            if result.get("error_code") != "preview_state_changed":
                break
            del _ready[station.id]  # Rebooted since the inspection: nothing was played.
        if stop is not None and stop.is_set() and result["outcome"] == "unknown":
            result["outcome"] = "applied"  # The station has seen this player end, as asked.
        return result
