"""A whisper is told from a voice, and her voice becomes one."""

import math
from array import array

import pytest

from alice_mcp import whispers


def vowel(rate: int, *formants: int, pitch: int = 120, seconds: float = 1.0) -> bytes:
    """A mouth that says one: what the voice sends through it a hundred times a second."""
    sound = [float(at % (rate // pitch) == 0) for at in range(int(rate * seconds))]
    for formant in formants:
        width, before, last = math.exp(-math.pi * 200 / rate), 0.0, 0.0
        turn = 2 * width * math.cos(2 * math.pi * formant / rate)
        for at, each in enumerate(sound):
            last, before = each + turn * last - width * width * before, last
            sound[at] = last
    loudest = max(map(abs, sound))
    return array("h", (int(each * 20000 / loudest) for each in sound)).tobytes()


def power(pcm: bytes) -> float:
    return math.sqrt(sum(each * each for each in array("h", pcm)) * 2 / len(pcm))


def turns(pcm: bytes) -> int:
    samples = array("h", pcm)
    return sum((one < 0) != (two < 0) for one, two in zip(samples, samples[1:], strict=False))


@pytest.mark.parametrize("pitch", [80, 120, 250, 380])  # From a man to a child.
def test_a_voice_is_no_whisper(pitch: int) -> None:
    assert not whispers.whispered(vowel(16000, 700, 1100, pitch=pitch))


def test_a_whisper_is_one_and_silence_is_none() -> None:
    assert whispers.whispered(b"".join(whispers.softly([vowel(16000, 700, 1100)], 16000)))
    assert not whispers.whispered(b"") and not whispers.whispered(bytes(32000))


@pytest.mark.parametrize("rate", [22050, 24000])  # The hub's, and that of the home's voice.
def test_her_whisper_keeps_the_sounds_apart_and_is_softer(rate: int) -> None:
    low, high = vowel(rate, 700, 1100), vowel(rate, 300, 2300)
    whispered = [b"".join(whispers.softly(
        [said[at:at + 4410] for at in range(0, len(said), 4410)], rate)) for said in (low, high)]
    for said, soft in zip((low, high), whispered, strict=True):
        assert 0 <= len(soft) - len(said) <= rate // 25  # None of it is lost.
        assert power(soft) < power(said) / 1.5
    assert turns(whispered[1]) > turns(whispered[0]) * 1.2
