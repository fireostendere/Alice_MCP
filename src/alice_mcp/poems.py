"""The poems «Вега» knows by heart: any, a poet's, one about something, or the one of that name
(docs/SMART_HOME.md). All are in the public domain and come from Wikisource (data/poems.json).
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib.resources import files
from typing import TypedDict

from alice_mcp.encyclopedia import stem


class Poem(TypedDict):
    title: str
    by: str
    about: str
    text: str


LINES = 36  # Of a poem that nobody has asked for by its name.
SHORT, LONG = 12, 24
_VERSE = re.compile(r"(?:бас(?:н\w{1,3}|ен)|стих(?:и|а|ов|ами|отворени\w+)?|стиш(?:ок|к\w{1,2}))$")
_READS = re.compile(r"(?:(?:про|по)?чита(?:й|йте|ть)|прочти(?:те)?|расскажи(?:те)?|рассказать"
                    r"|(?:про)?декламируй)$")
# Whatever else is said must be found in the poem: «сочини стих» is not for this module.
_FILL = frozenset("""а ну и вега пожалуйста давай давайте теперь мне нам хочу хотим хочется можешь
    можно скажи сказать послушать дай включи поставь знаешь помнишь ты еще один одно другой другое
    другие следующий следующее новый новое новые какой какое какие нибудь то либо любой любое
    любые красивый красивое красивые хороший хорошее хорошие интересный интересное классический
    известный известное знаменитый самый самое лучший лучшее русский русское свой твой твое любимый
    любимое наизусть вслух с со выражением про о об обо на в для к у из тему автора поэта поэтов
    сергеевича юрьевича ивановича александровича андреевича алексеевича сборника""".split())
_MEANS = {stem(word): stem(theme) for theme, words in {
    "дети": "детский ребенку ребенка сыну дочке дочери малышу малышей внуку внучке детишек",
    "год": "новогодний", "зима": "зимний", "весна": "весенний", "лето": "летний",
    "осень": "осенний", "грусть": "грустный печальный", "любовь": "любовный романтический",
    "родина": "патриотический", "басня": "смешной веселый забавный басню басен",
    "короткий": "короткий маленький небольшой", "длинный": "длинный большой",
}.items() for word in words.split()}
_HEARD = {stem(heard): stem(name) for heard, name in {
    "фита": "фета", "вита": "фета", "ясенина": "есенина"}.items()}  # As the recognizer writes them.
_ABOUT = frozenset(("про", "о", "об", "обо"))
# The only ones that are meant by a single word: «расскажи осень» may mean anything.
_ALONE = frozenset(map(stem, ("бородино", "парус", "незнакомка")))
KNOWS = re.compile(r"(?:а |ну )?(?=.*\b(?:стих|поэтов))(?:как(?:ие|их)|чьи|сколько)(?: \w+){1,2}"
                   r" знаешь(?: \w+)?")
WHICH = ("Я знаю наизусть почти сто стихотворений: Пушкина, Лермонтова, Тютчева, Фета, Есенина, "
         "Блока и других поэтов, а ещё басни Крылова. Скажите, например: «расскажи стих Есенина "
         "про зиму».")


@cache
def every() -> list[tuple[Poem, frozenset[str], list[str]]]:
    """Each poem with what it may be asked for by, and with the stems of its first words."""
    rows: list[Poem] = json.loads(
        files("alice_mcp").joinpath("data/poems.json").read_text(encoding="utf-8"))["poems"]
    return [(poem, frozenset(_stems(
        " ".join(word for word in poem["title"].split() if len(word) > 3)
        + f" {poem['by']} {poem['about']} {_length(poem)}")),
        [stem(word) for word in _words(poem["text"][:120])]) for poem in rows]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def _length(poem: Poem) -> str:
    lines = poem["text"].count("\n") + 1
    return "короткий" if lines <= SHORT else "длинный" if lines >= LONG else ""


def asked(said: str) -> list[Poem]:
    """The poems that are meant; none if that is no wish for one or none is known."""
    words = _words(said)
    verses = [word for word in words if _VERSE.match(word)]
    if not verses and not any(map(_READS.match, words)):
        return []
    rest = [word for word in words
            if word not in _FILL and not _READS.match(word) and word not in verses]
    wanted = {_HEARD.get(each, each) for each in map(stem, rest)}
    about = not _ABOUT.isdisjoint(words)
    if not about:  # «Стихотворение осень» is that very one, a poem about the autumn is any.
        named = [poem for poem, _, _ in every() if wanted and wanted - _stems(poem["by"])
                 == {stem(word) for word in _words(poem["title"]) if word not in _FILL}]
        if named and (verses or len(rest) > 1 or stem(rest[0]) in _ALONE):
            return named
    begins = [stem(word) for word in words]
    for start, word in enumerate(words[:-1]):  # «Мороз и солнце», «вот моя деревня».
        if found := [poem for poem, _, first in every()
                     if first[:len(words) - start] == begins[start:]]:
            return found
        if word not in _FILL and word not in verses and not _READS.match(word):
            break
    if not verses:  # «Почитай Есенина».
        return [] if about or not wanted else [
            poem for poem, _, _ in every() if wanted <= _stems(poem["by"])]
    if len(words) == 2 and words[1] == "стих" and len(rest) == 1 and stem(rest[0]) not in _MEANS:
        return []  # «Ветер стих».
    themes = {_MEANS.get(each, each) for each in wanted}
    if any(word.startswith("бас") for word in verses):
        themes.add(stem("басня"))
    elif not themes and verses[0].startswith("стиш"):
        themes.add(stem("дети"))
    found = [poem for poem, known, _ in every() if themes <= known]
    return [poem for poem in found if poem["text"].count("\n") < LINES] or found


def _stems(text: str) -> set[str]:
    return {*map(stem, _words(text))}


def told(poem: Poem) -> str:
    """Whose it is, its name unless it begins with that, and all of it."""
    title = _words(poem["title"])
    known = " ".join(_words(poem["text"])).startswith(" ".join(title))
    return f"{poem['by']}. {'' if known else poem['title'].rstrip('?!') + '. '}{poem['text']}"
