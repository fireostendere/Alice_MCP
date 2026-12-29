"""The air around a station with a climate module: «какая температура в комнате», «душно ли здесь».

Only the room that the station stands in: another one, and the weather, are the hub's.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from fractions import Fraction

from alice_mcp import sums

STALE_S = 600  # The module is read once a minute; without it only old lines are left in the log.
STUFFY = 1000  # Parts of carbon dioxide in a million, from where a room is to be aired.
_HERE = r"(?:в (?:этой |нашей |моей )?комнате|в помещении|здесь|тут)"
_ASKS = (r"(?:(?:а|ну|скажи|подскажи|узнай|мне|какая|какой|какое|какова|каков|сколько|сейчас"
         r"|уровень|концентрация|содержание) )*")
_GAS = r"(?:углекислого газа|углекислоты|co ?2|со ?2|ц[еэ] о два)"
_AIRED = r"(?:душно|свежо|(?:не )?(?:нужно|пора|надо)(?: ли)? проветрить)"
_NOW = r"(?: сейчас)?"
KINDS = {kind: re.compile(pattern) for kind, pattern in {
    "temperature_celsius": rf"{_ASKS}(?:{_HERE} )?(?:сейчас )?(?:температура|градусов)(?: воздуха)?"
                           rf"{_NOW}(?: {_HERE})?{_NOW}",
    "humidity_percent": rf"{_ASKS}(?:{_HERE} )?(?:сейчас )?влажность(?: воздуха)?"
                        rf"{_NOW}(?: {_HERE})?{_NOW}",
    "co2_ppm": rf"{_ASKS}(?:{_HERE} )?{_GAS}{_NOW}(?: в воздухе)?(?: {_HERE})?{_NOW}",
    "": rf"{_ASKS}(?:{_HERE} )?(?:воздух|климат|качество воздуха)(?: {_HERE}){_NOW}"
        rf"|(?:{_HERE} )?(?:сейчас )?{_AIRED}(?: ли)?{_NOW}(?: {_HERE}| комнату)?{_NOW}",
}.items()}


def asked(said: str) -> str | None:
    """What of the air here a phrase without punctuation asks for, "" for all of it."""
    said = said.replace("ё", "е")
    return next((kind for kind, pattern in KINDS.items() if pattern.fullmatch(said) and (
        kind not in {"temperature_celsius", "humidity_percent"}
        or re.search(rf"\b{_HERE}\b", said))), None)  # Else that is about the weather.


def told(kind: str, air: Mapping[str, float]) -> str:
    whole = {key: Fraction(round(value)) for key, value in air.items()}
    warm = sums.amount(whole["temperature_celsius"], "градус|градуса|градусов")
    damp = sums.amount(whole["humidity_percent"], "процент|процента|процентов")
    gas = sums.amount(whole["co2_ppm"], "часть|части|частей") + " на миллион"
    advice = "пора проветрить" if whole["co2_ppm"] >= STUFFY else "воздух свежий"
    return {"temperature_celsius": f"Температура {warm}", "humidity_percent": f"Влажность {damp}",
            "co2_ppm": f"Углекислого газа {gas}, {advice}"}.get(
        kind, f"{advice[0].upper()}{advice[1:]}: углекислого газа {gas}. Температура {warm},"
              f" влажность {damp}")
