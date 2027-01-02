"""The stock station's own quick commands, asked for from here: what it does without the cloud.

Quasar carries out each of them itself, so its ring, click and saved level stay right.
Mini 3 and Mini 3 Pro get them over Home Assistant's own link to the station
(docs/SMART_HOME.md): the volume as the very orders that Alice gives it, in one jump, and the
rest as words. Without the link presses of their own touch keys set the volume. Mini 1 has
neither: the pinned client (quasar_client) types all of them to its Alice. On every model her
local quick commands get the words before the cloud does. A whole request (`ask`), which she
answers through Yandex's cloud, takes the same way to a Mini 3 or Mini 3 Pro. On a Mini 1 she
would answer what is typed without a word, so there Home Assistant's integration has the cloud ask
her. Nobody else sends anything but the fixed WORDS.
Nothing stays on a station. The caller has checked the firmware: the microphone that heard the
command opens (wake_stream) on no other than the pinned one.
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
import urllib.request
from pathlib import Path
from typing import Any

from alice_mcp import controls
from alice_mcp import device_runtime as rt
from alice_mcp import realtime_voice as rv
from alice_mcp.core import Controller, SafetyError, SSHInput, Station, _ssh
from alice_mcp.quasar_client import CLIENT_SHA256
from alice_mcp.wake_simulate import read_pinned

MINI1 = "station-mini"
# What stock Alice orders for a spoken volume: one jump, one number, one click.
ALICE = {"louder": "sound_louder", "quieter": "sound_quiter", "level": "sound_set_level",
         "mute": "sound_mute", "unmute": "sound_unmute"}
# The mixer's value at every half level from 0 to 10, as Quasar sets it. A press is one half.
KEYED = {
    "station-mini3": (0, *(round(33 + half * 222 / 19) for half in range(20))),
    "station-mini3-pro": tuple(int(half * 12.75 + 0.5) for half in range(21)),
}
# Phrases of the stock command model, besides the volume. The likes need Yandex's cloud.
WORDS = {"pause": "пауза", "stop": "стоп", "resume": "продолжи", "next": "дальше",
         "previous": "назад", "bluetooth_on": "включи блютуз", "bluetooth_off": "выключи блютуз",
         "like": "лайк", "dislike": "дизлайк"}
TYPED_MOST = 160  # Bytes that the pinned client takes,
CLOUD_MOST = 100  # and characters that Yandex's cloud does.
# How people say them, as the home's recognizer (GigaAM-v4) writes that, slips included.
# «Да», «так», «га», «ка», «я» and «вау» are often all it hears of the end of «Вега».
_EMPTY = {"пожалуйста", "вега", "vega", "ну", "а", "да", "так", "га", "ка", "я", "вау"}

_SET = "((поставь|сделай|установи|выставь) )?"
_ON, _OFF = "включи(ть)?", "((вы|от)ключи(ть)?|выруби)"
_SOUND = "(звук|громкост[ьи])"
_NEAR = "((с?делай|поставь|еще|чуть|немного|звук|музыку) )*(по)?"
_PLAY, _TRACK = "((включи|поставь|давай|верни|переключи на) )?", "( (тр[еи]к|песн[яюи]))?"
_BLUETOOTH = "(bluetooth|блюту[зс])"
_WAYS: list[tuple[str, int | None, str]] = [
    ("louder", None, f"{_NEAR}громче( звук)?|(прибавь|увелич(ь|и|ить)) {_SOUND}"),
    ("quieter", None, f"{_NEAR}тише( звук)?|(убавь|уменьши(ть)?) {_SOUND}"),
    ("level", 10, f"{_SET}({_SOUND} (на )?|на )максимум|{_SET}(максимальн|полн)(ая|ую) громкость"),
    # The stock scale is 1-10; 0 is silence, and that is «выключи звук».
    ("level", 1, f"{_SET}({_SOUND} (на )?|на )минимум|{_SET}минимальн(ая|ую) громкость"),
    ("level", 5, f"{_SET}({_SOUND} (на ?)?половин[ауы]|(половин[ау]|средн(яя|юю)) громкост[ьи])"),
    ("mute", None, f"({_OFF}|убери) звук|без звука"),
    ("unmute", None, f"({_ON}|(по)?верни) (обратно )?звук( обратно)?"),
    ("pause", None, "пауз[аы]|паза|((поставь|сделай) )?(музыку )?(на )?паузу"
                    "|приостанови(ть)?( музыку)?"),
    ("stop", None, f"стоп|сто|топ|хватит|замолчи|прекрати|останови(ть|сь)?|({_OFF}|останови) музыку"
                   "|хватит (говорить|разговаривать)|(закончи|стоп) разговор"),
    ("resume", None, "продолж(и|ай|им|ить)( играть| музыку)?|(по)?игра(й|ть|ет)?( дальше)?"
                     "|(сними|с ними) с пауз[ыа]"),
    ("next", None, f"дальше|{_PLAY}(следующ(ий|ая|ую|ее)|друг(ой|ая|ую|ое)){_TRACK}"
                   "|(переключи|пропусти)( (трек|песн[юи]|музыку|дальше|е[её]|это))?"),
    ("previous", None, f"назад|{_PLAY}предыдущ(ий|ая|ую|ее){_TRACK}"),
    ("bluetooth_on", None, f"({_ON}|запусти|активируй) {_BLUETOOTH}|{_BLUETOOTH} включи"),
    ("bluetooth_off", None, f"{_OFF} {_BLUETOOTH}|{_BLUETOOTH} выключи"),
    # Not «мне (не) нравится»: one in seven recordings was written as its opposite.
    ("like", None, "(поставь )?(лай[кф]?|like)"),
    ("dislike", None, "(поставь )?дизлайк"),
]
_LEVEL = re.compile(_SET + r"громкость (на )?(?P<number>.+?)(?P<percent> процент\w*)?")
_STEPS = re.compile(r"(с?делай )?(по)?(?P<way>громче|тише) на (?P<number>.+?)"
                    r"(?P<percent> процент\w*)?")
ERRORS = frozenset({"keys_missing", "level_unreadable", "not_confirmed", "quasar_not_running",
                    "temporary_path_busy", "artifact_changed", "not_sent"})
HEAD = r'''exec 2>/dev/null
LC_ALL=C; export LC_ALL
# Levels here are halves of Alice's.
order=$1; most=$2; scale=$3; asked=$4; size=$5; pin=$6; words=$7
log=/data/quasar/daemons_logs/maind.log
if [ "$order" = hush ]; then  # Only if Alice thinks, speaks or listens now.
 case "$(cat "$log.1" "$log" | grep -ao 'onAliceStateChanged: [A-Z]*' | tail -n 1)" in
  ''|*IDLE) printf '{"outcome":"idle"}\n'; exit 0;;
 esac
 [ "$size" != 0 ] || { printf '{"outcome":"busy"}\n'; exit 0; }
fi
no() {
 printf '{"outcome":"%s","error_code":"%s"%s}\n' "$1" "$2" "${was:+,\"before\":$was}"; exit 0
}
wanted() {
 was=$now
 case "$order" in
  louder) want=$((was + 2));; quieter) want=$((was - 2));; *) want=${order#+};;
 esac
 [ "$want" -le "$most" ] || want=$most
 [ "$want" -ge 0 ] || want=0
 case "$order" in louder|+*) [ "$want" -ge "$was" ] || want=$was;; esac  # Already above.
 left=$((want - was)); way=louder
 [ "$left" -ge 0 ] || { left=$((-left)); way=quieter; }
}
'''
DONE = r'''printf '{"outcome":"applied","before":%s,"now":%s}\n' "$was" "$now"
'''
KEYS = HEAD + r'''at() {
 raw=$(amixer sget Master | sed -n 's/^  [A-Za-z ]*: \(Playback \)*\([0-9]*\) \[.*/\2/p' |
  head -n 1)
 case "$raw" in ''|*[!0-9]*) return 1;; esac
 now=0
 for value in $scale; do [ "$value" -lt "$raw" ] || break; now=$((now + 1)); done
}
if [ "$asked" = 1 ]; then  # Alice does it herself, if the order came through.
 since=$(date -u -d "@$(($(date +%s) - 4))" '+%Y-%m-%d %H:%M:%S')
 for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if { tail -c 65536 "$log.1"; tail -c 65536 "$log"; } | awk -v since="$since" '
   /onVolumeChanged/ && /source: voice/ && match($0, /\[20[-0-9]* [:0-9]*/) &&
    substr($0, RSTART + 1, RLENGTH - 1) >= since { found = 1 }
   END { exit !found }'; then
   at || no unknown level_unreadable
   printf '{"outcome":"applied","now":%s}\n' "$now"; exit 0
  fi
  sleep 0.05
 done
fi
keys=$(grep -lx aw933xx /sys/class/input/event*/device/name | head -n 1)
[ -n "$keys" ] || no blocked keys_missing
keys=${keys%/device/name}; keys=/dev/input/${keys##*/}
[ -e "$keys" ] || no blocked keys_missing
# An input event begins with a time, two longs of this shell's own size, that nobody reads.
case "$(dd if=/proc/$$/exe bs=1 skip=4 count=1 | od -An -tu1 | tr -d ' ')" in
 1) time='\000\000\000\000\000\000\000\000';;
 2) time='\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000';;
 *) no blocked keys_missing;;
esac
end="$time"'\000\000\000\000\000\000\000\000'
at || no blocked level_unreadable
wanted
[ "$way" = louder ] && key=163 || key=162  # KEY_VOLUMEUP and KEY_VOLUMEDOWN, octal.
down="\\001\\000\\$key\\000\\001\\000\\000\\000"; up="\\001\\000\\$key\\000\\000\\000\\000\\000"
while [ "$left" -gt 0 ]; do
 # Down and up in one write: a lost connection cannot leave the key held.
 printf "$time$down$end$time$up$end" >>"$keys"
 left=$((left - 1))
done
tries=0
until at && [ "$now" = "$want" ]; do
 tries=$((tries + 1)); [ "$tries" -le 40 ] || no unknown not_confirmed
done
''' + DONE
TYPED = HEAD + r'''pidof maind >/dev/null || no blocked quasar_not_running
dir=$(mktemp -d /tmp/alice-mcp-quasar.XXXXXX) || no blocked temporary_path_busy
trap 'rm -rf "$dir"' EXIT
head -c "$size" >"$dir/client"
[ "$(sha256sum "$dir/client" | cut -d ' ' -f 1)" = "$pin" ] || no blocked artifact_changed
chmod 500 "$dir/client"
tell() { "$dir/client" "$1" "$2" >/dev/null || no unknown not_sent; }
[ -z "$words" ] || { tell --send-text "$words"; printf '{"outcome":"sent"}\n'; exit 0; }
at() {  # The file is rewritten in place: for a moment it may be empty.
 raw=$(cat /data/quasar/last_vendor_volume)
 case "$raw" in ''|*[!0-9]*) return 1;; esac
 now=$((raw / 500))
}
at || { sleep 0.2; at; } || no blocked level_unreadable
wanted
if [ "$left" -gt 2 ] && [ $((want % 2)) = 0 ]; then  # In one jump, which needs the cloud.
 tell --send-volume-level $((want / 2))
 for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
  if at && [ "$now" = "$want" ]; then left=0; break; fi
  sleep 0.1
 done
fi
while [ "$left" -gt 0 ]; do  # One word is a whole level; the next waits until it is reached.
 from=$now
 tell --send-volume-step "$way"
 tries=0
 until at && [ "$now" != "$from" ]; do
  tries=$((tries + 1)); [ "$tries" -le 50 ] || no unknown not_confirmed
  sleep 0.02
 done
 left=$((left - 2))
done
''' + DONE


def _allowed(controller: Controller, station_id: str, action: str = "quasar.volume") -> Station:
    station = controller.station(station_id)
    controls._check_permission(controller, station, action)
    if not station.preauthorize_all_actions:
        raise SafetyError("Station has no standing authorization; nothing was changed")
    return station


def _hub(relay: str, station_id: str, data: dict[str, Any],
         action: str = "yandex_station.send_command", **only: Any) -> None:
    """One command to the station's own Alice, through the webhook of Home Assistant."""
    body = json.dumps({"station": station_id, "action": action, "data": data, **only}).encode()
    with urllib.request.urlopen(urllib.request.Request(
            relay, body, {"Content-Type": "application/json"}), timeout=5):
        pass


def _run(controller: Controller, station: Station, order: str, asked: bool = False,
         words: str = "") -> dict[str, Any]:
    client, scale = b"", KEYED.get(station.model, ())
    if station.model == MINI1:
        if "quasar_client" not in station.controls:
            raise SafetyError("Mini 1 needs the private quasar_client (docs/CONTROLS.md)")
        client = read_pinned(Path(station.controls["quasar_client"]), CLIENT_SHA256, 64 * 1024)
    args = (order, station.controls.get("max_volume", 30) // 5, " ".join(map(str, scale)),
            int(asked), len(client), CLIENT_SHA256, words)
    raw = controller.runner(_ssh(station), SSHInput(
        "sh -c " + shlex.quote(TYPED if client else KEYS) + " sh "
        + " ".join(shlex.quote(str(arg)) for arg in args), client))
    try:
        result = rt._json(raw.encode())
        # The level before is known even of a change that was not confirmed.
        levels = {key: result.pop(key) / 2 for key in ("before", "now")
                  if rt._integer(result.get(key), 0, 20)}
        if rt._keys(result, {"outcome", "error_code"}) and result["error_code"] in ERRORS:
            return {"outcome": "blocked" if result["outcome"] == "blocked" else "unknown",
                    "error_code": result["error_code"], **levels}
        if result == {"outcome": "applied"} and "now" in levels or result in (
                {"outcome": "sent"}, {"outcome": "idle"}, {"outcome": "busy"}):
            return {**result, **levels}
        raise ValueError
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise SafetyError("Station's answer invalid; inspect locally") from None


def volume(controller: Controller, station_id: str, order: str | float, relay: str = "", *,
           least: bool = False, word: str = "") -> dict[str, Any]:
    """`louder`, `quieter` or a level of 0-10 as stock Alice counts them; with `least` a station
    that is louder already stays so. `word` is her own order that does the same: `mute` or
    `unmute`. The answer has the levels now and, unless Alice did it herself, before."""
    station = _allowed(controller, station_id)
    if order in ("louder", "quieter"):
        word, level = str(order), str(order)
    else:
        if type(order) not in (int, float) or not 0 <= (half := float(order) * 2) <= 20 or half % 1:
            raise SafetyError("Not a volume")
        level = "+" * least + str(int(half))
        word = word or "level" * (not least and not half % 2)
    if station.model not in {MINI1, *KEYED}:
        raise SafetyError("The volume of this model is not known")
    asked = False
    if relay and word and station.model in KEYED and station.controls.get("max_volume", 30) == 100:
        with contextlib.suppress(OSError):  # Home Assistant is away: the keys are here.
            _hub(relay, station_id, {"external": {"name": ALICE[word], **(
                {"payload": {"new_level": int(order)}} if word == "level" else {})}})
            asked = True
    return _run(controller, station, level, asked)


def say(controller: Controller, station_id: str, order: str, relay: str = "") -> dict[str, Any]:
    """One of the WORDS to the station's own Alice; `relay` is the webhook that passes it on to
    a Mini 3 or Mini 3 Pro. Only the sending is known: there is no state here to read back."""
    if order not in WORDS:
        raise SafetyError("Not a quick command")
    return _tell(controller, _allowed(controller, station_id), WORDS[order], relay)


def ask(controller: Controller, station_id: str, request: str, relay: str = "") -> dict[str, Any]:
    """This request to the station's own Alice, who answers it there as if she had heard it.
    Without the `relay` a Mini 1 only does what it is told."""
    words = " ".join(re.sub(r'[\x00-\x1f\x7f"\\]', " ", request).split())
    station = _allowed(controller, station_id, "alice.ask")
    if station.model != MINI1 or not relay:
        return _tell(controller, station, words, relay)
    if len(words) > CLOUD_MOST:
        raise SafetyError("Too long a request for this station")
    _hub(relay, station_id, {"media_content_type": "command", "media_content_id": words},
         "media_player.play_media")
    return {"outcome": "sent"}


def interrupt(controller: Controller, station_id: str, relay: str, *, sure: bool = False,
              music: bool = True) -> bool:
    """What the station's own Alice says ends, and what she listens for after it, as at her own
    name. Whether there was any of that, unless the caller is `sure` of it. On a Mini 1 `music`
    that plays meanwhile goes on."""
    station = _allowed(controller, station_id)
    # «Стоп» would end that, too. But if she has just asked something, this is a reply to it.
    words = "ничего" if station.model == MINI1 and music else WORDS["stop"]
    if not sure:
        result = _run(controller, station, "hush", words=words if station.model == MINI1 else "")
        if result["outcome"] != "busy":
            return bool(result["outcome"] == "sent")
    _tell(controller, station, words, relay)
    return True


def _tell(controller: Controller, station: Station, words: str, relay: str) -> dict[str, Any]:
    if station.model == MINI1:
        if len(words.encode()) > TYPED_MOST:
            raise SafetyError("Too long a request for this station")
        return _run(controller, station, "", words=words)
    if not relay:
        raise SafetyError("Home Assistant's link to this station is not configured")
    _hub(relay, station.id, {"command": "sendText", "text": words})
    return {"outcome": "sent"}


def music(controller: Controller, station_id: str, relay: str,
          paused: float | None = None) -> None:
    """What plays on a Mini 3 or Mini 3 Pro pauses, or goes on if it has paused in the last so
    many seconds: Home Assistant knows that, and does nothing otherwise."""
    _allowed(controller, station_id)
    if not relay:
        return
    if paused is None:
        _hub(relay, station_id, {}, "media_player.media_pause", state="playing")
        # The first order after a long time is refused, and the link begins anew then: better now
        # than when Alice is asked something.
        _hub(relay, station_id, {"command": "ping"})
    else:
        _hub(relay, station_id, {}, "media_player.media_play", state="paused",
             within=round(paused, 1))


def understood(text: str) -> tuple[str, int | None] | None:
    """The command that this phrase is, for `level` with its number: 0-10, for `louder` and
    `quieter` by how many of these if not by one. None if it is more or other than a command:
    lights, television, timers and time stay with Home Assistant."""
    words = re.findall(r"\w+", text.casefold().replace("ё", "е").replace("%", " процентов"))
    said = " ".join(word for word in words if word not in _EMPTY)
    for name, level, ways in _WAYS:
        if re.fullmatch(ways, said):
            return name, level
    match = _STEPS.fullmatch(said) or _LEVEL.fullmatch(said)
    number = rv._number(match["number"].split()) if match else None
    if match is None or number is None or number > 100:
        return None
    # Above 10 it can only be a percentage: «громкость пятьдесят» is the middle.
    level = (number + 5) // 10 if match["percent"] or number > 10 else number
    if match.re is _LEVEL:
        return "level", level
    return "louder" if match["way"] == "громче" else "quieter", level if level > 1 else None
