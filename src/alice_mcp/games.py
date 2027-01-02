"""What «Вега» plays with whoever has time: cities, riddles, a quiz, a number, true or false, the
multiplication table, and what she tells: jokes, facts, poems, tongue twisters, good wishes
(docs/SMART_HOME.md).

A `Game` hears and says nothing itself: the last reply goes in, what she says to it comes out, and
the satellite does the rest. The riddles, the jokes and the twisters are folklore or our own, the
questions and the wishes our own, and the names of the cities come from Wikidata (data/games.json,
data/cities.json).
"""

from __future__ import annotations

import difflib
import json
import math
import random
import re
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from fractions import Fraction
from functools import cache, partial
from importlib.resources import files
from typing import Any, TypeVar

from alice_mcp import alarms, claude, later, poems, sums
from alice_mcp.encyclopedia import stem

T = TypeVar("T")
# What she says to the last reply and what she asks then, for as long as the game goes on. Only the
# question comes again if nobody answers.
Asked = Generator[tuple[str, str], str, T]
Rules = Asked[str]  # At last what she says in the end.

MOST = 100  # Replies in one game: nobody plays for so long, but a television talks on and on.
TOLD_S = 300  # For so long «ещё один» means one more such joke, or one more poem of the same poet.
AGAIN = "Ещё раз?"
LETTERS = dict(zip("бвгджзйклмнпрстфхцчшщ", (
    "бэ|вэ|гэ|дэ|жэ|зэ|и краткое|ка|эль|эм|эн|пэ|эр|эс|тэ|эф|ха|цэ|че|ша|ща").split("|"),
    strict=True))

ENDS = re.compile(
    r"\b(?:хватит|стоп|прекрати\w*|законч\w+|заканчива\w+|заверш\w+|надоел\w*|устал\w*|достаточно"
    r"|передумал\w*|не (?:хочу|хотим|буду|будем|надо)(?! подсказ)|конец|выход|выйти|отмена)\b"
    r"|\b(?:выключи|останови|закрой|отмени|убери)(?: эту)? игру\b"
    r"|^(?:(?:ну|это|на этом|большое) )*(?:все|спасибо|пока|до свидания)"
    r"(?: (?:все|спасибо|пока|большое|за игру))*$")
# What is plainly meant for the home is no reply.
ORDER = re.compile(
    rf"(?:(?:а|ну|и|вега|пожалуйста|давай|лучше) )*(?:{'|'.join(later.DO)}|{later.SETS}|сделай"
    r"|выруби|приглуши|прибавь|убавь|увеличь|уменьши|напомни|разбуди|засеки|отмени|запиши|позвони"
    r"|(?:по)?громче|(?:по)?тише)\b")
_THINKS = (r"(?:подожди(?:те)?|погоди(?:те)?|сейчас|щас|подумать|подумаю|думаю|знаю|секунд\w*"
           r"|минут\w*|пауза|х+м+|э+м*|м+)")
WAITS = re.compile(
    rf".*\bне (?:(?:надо|хочу) )?подсказ.*|(?:(?:ну|так)(?: |$))+|(?=.*\b{_THINKS}\b)"
    rf"(?:(?:ну|так|я|мне|еще|дай|дайте|надо|скажу|одну|чуть|немного|{_THINKS})(?: |$))+")
REPEATS = re.compile(
    r"(?:(?:а|ну|я|мы|вега|пожалуйста|можешь|скажи) )*(?:повтори(?:те|ть)?|еще раз скажи"
    r"|(?<=скажи )еще раз|не (?:расслышал|услышал|понял)[аи]?|что|чего|а"
    r"|(?:на )?как(?:ой|ая|ую) (?:вопрос|пример|загадка|букв[ау]))"
    r"(?: (?:пожалуйста|еще раз|вопрос|загадку|пример|ты сказала))*")
HELP = re.compile(r"\b(?:подска\w+|помо(?:ги|гите|щь)|намекн\w+|не (?:знаю|знаем|помню)|понятия)\b")
NEXT = re.compile(r"\b(?:друг(?:ую|ой|ое)|следующ\w+|дальше|пропус\w+)\b")
GIVES_IN = re.compile(r"\b(?:сда(?:юсь|емся|ться)|ответ|отгадк[ау])\b")
WHAT = re.compile(r"(?:(?:а|ну|и|так) )*(?:кто|что) (?:же )?это(?: так(?:ой|ое|ая|ие))?")
# A question about the game is none for the home.
OWN = re.compile(r"\b(?:эт[аои]|счет|очк|балл|попыт|букв|вопрос|загад|игр|город|числ)")
YES = re.compile(r"\b(?:да|ага|угу|давай\w*|конечно|можно|еще|хочу|хотим|загад\w+|задав\w+|сыгра\w+"
                 r"|играем|поехали|хорошо|ладно|ок|окей|продолж\w+|следующ\w+|друг\w+)\b")
NO = re.compile(r"\b(?:нет|неа|потом)\b")
TRUE = re.compile(r"\b(?:правда|верю|да|верно|точно|так и есть)\b")
FALSE = re.compile(
    r"\b(?:(?<!не )лож\w*|не ?(?:правда|верю|верно)|нет|вранье|обман|выдумк[аи]|ерунда)\b")
# What says nothing about which game: «ну давай тогда ещё вместе …».
IDLE = frozenset(
    "а ну и же вега пожалуйста давай давайте мы я ты мне нам с со тобой вместе хочу хотим хочется "
    "можно можешь может будем лучше теперь тогда снова опять еще немного немножко просто".split())
# And nothing about a city or an answer.
VAGUE = IDLE | frozenset("город это пусть будет скажу говорю назову наверное мой по моему в на из "
                         "до за не да или".split())


@cache
def _data(name: str) -> dict[str, Any]:
    """Read when somebody begins to play."""
    data: dict[str, Any] = json.loads(
        files("alice_mcp").joinpath(f"data/{name}.json").read_text(encoding="utf-8"))
    return data


def asks_her(words: str, called: bool) -> bool:
    """Whether that is a question and no reply: by her name any that is not about the game, else
    only what the home alone knows, like the weather."""
    asks = re.sub(r"^(?:(?:а|ну|и) )+", "", words)
    return " " in asks and bool(
        re.match("котор", asks) or claude.ASKS.match(asks) or later.ASKS.match(asks)) and (
            bool(later._asked(asks)) or called and not any(
                each.search(asks) for each in (HELP, NEXT, GIVES_IN, OWN)))


def subject(wish: str) -> str:
    """What the riddle or the joke shall be about that somebody asks for in these words."""
    asked = ABOUT.match(wish)
    return next(filter(None, asked.groups())) if asked else ""


def of(kind: str, theme: str) -> list[Any]:
    """The riddles, the jokes or whatever else there is about that, all if it is about nothing. A
    single fact about something is not enough: somebody else knows more of it."""
    data = _data("games")
    if not theme:
        return list(data[kind])
    if kind == "riddles" and CATCH.match(theme):
        return list(data["tricks"])
    for about in dict.fromkeys((theme, theme.rpartition(" ")[2])):  # «Нашу собаку» is a dog, too.
        way = next((way for key, way in data["about"][kind].items() if re.match(key, about)), None)
        if (way or kind != "facts") and (
                found := [item for item in data[kind] if _about(item, about, way)]):
            return found
    return []


def _about(item: str | list[str], theme: str, way: str | None) -> bool:
    """A joke by all of its words, a riddle by its answer."""
    text = " ".join(alarms._words(item if isinstance(item, str) else " ".join(item[2:])))
    return bool(re.search(rf"\b(?:{way})", text) if way else
                _stems(theme) and _stems(theme) <= _stems(text))


class Game:
    """One game. `last` is what there still is to tell when it ends: the score or an answer."""

    def __init__(self, play: Callable[[Game], Rules], games: Games, wish: str = "") -> None:
        self.play, self.games, self.wish = play, games, wish
        self.last = self.question = ""
        self.silent, self.replies = False, 0
        self.rules = play(self)

    def turn(self, said: str = "", called: bool = False) -> tuple[str, bool] | None:
        """What she says to this reply, or to silence, and whether the game goes on. None if it was
        no reply but an order for the home, a question for it or, if she was `called` by her name,
        for her, or the wish for something else to play."""
        words = " ".join(alarms._words(said))
        if self.question and not words:
            if self.silent:
                return self.over("Никого не слышно, закончим.")
            self.silent = True
            return self.question, True
        if self.question:
            self.silent, self.replies = False, self.replies + 1
            if ENDS.search(words):
                return self.over("Хорошо, закончили.")
            if ORDER.match(words) or wanted(words) not in {None, self.play}:
                return None
            if self.replies >= MOST:
                return self.over("Мы уже долго играем, пора отдохнуть.")
            if WAITS.fullmatch(words):
                return "", True
            if REPEATS.fullmatch(words):
                return self.question, True
            if asks_her(words, called):
                return None
        try:
            remark, self.question = self.rules.send(words) if self.question else next(self.rules)
        except StopIteration as end:
            return str(end.value), False
        return f"{remark} {self.question}".strip(), True

    def over(self, why: str) -> tuple[str, bool]:
        return f"{why} {self.last}".strip(), False


class Games:
    """All that one station plays. Nothing comes again before everything else has."""

    def __init__(self, chance: random.Random | None = None) -> None:
        self.chance = chance or random.Random()
        self.told: tuple[float, Callable[[Game], Rules], str] = -math.inf, joke, ""
        self.decks: dict[str, list[Any]] = {}
        self.recited: set[str] = set()

    def heard(self, words: str) -> None:
        """After any other request «ещё раз» means no joke any more."""
        if words != self.told[2] and not MORE.fullmatch(words):
            self.told = -math.inf, joke, ""

    def begun(self, said: str) -> Game | None:
        """What somebody wants to play with these words, if anything."""
        words = " ".join(alarms._words(said))
        play = wanted(words) or (poem if poems.asked(words) else None)
        if play is None and MORE.fullmatch(words):
            when, last, wish = self.told
            if time.monotonic() - when < TOLD_S:
                play, words = last, wish if len(poems.asked(wish)) != 1 else "стих"
        if play in {joke, fact} and not of("jokes" if play is joke else "facts", subject(words)):
            return None  # Somebody else may make one.
        if play in {joke, fact, poem, twister}:
            self.told = time.monotonic(), play, words
        return None if play is None else Game(play, self, words)

    def deal(self, kind: str, count: int = 1, theme: str = "") -> list[Any]:
        deck = self.decks.setdefault(f"{kind} {theme}".strip(), [])
        if len(deck) < count:
            every = of(kind, theme)
            deck[:0] = self.chance.sample(every, len(every))
        return [deck.pop() for _ in range(count)]


def _heard(remark: str, question: str, read: Callable[[str], T | None],
           unclear: str = "Не поняла.") -> Asked[T | None]:
    """What `read` finds in the reply. She asks once more at most: None is «не знаю», too."""
    for _ in range(2):
        said = yield remark, question
        if (found := read(said)) is not None or any(
                each.search(said) for each in (HELP, NEXT, GIVES_IN)):
            return found
        remark = unclear
    return None


def _agreed(said: str) -> bool | None:
    return False if NO.search(said) else True if YES.search(said) else None


def _number(said: str) -> int | None:
    """The last one: «семью восемь пятьдесят шесть» is 56."""
    found, left = None, said
    while left:
        reader = sums._Reader(left)
        number = reader.whole()
        found, left = (found, left.partition(" ")[2]) if number is None else (
            number, reader.left.strip())
    return found


def _stems(text: str) -> set[str]:
    return {stem(word) for word in alarms._words(text) if word not in VAGUE}


def menu(game: Game) -> Rules:
    """Whoever has been told the games says only a name, or leaves it to her."""
    def picked(said: str) -> Callable[[Game], Rules] | None:
        if re.search(r"\b(?:люб\w+|все равно|неважно|без разницы|сама|выб\w+|не знаю)\b", said):
            return game.games.chance.choice([play for _, play in NAMES])
        return next((play for name, play in NAMES if re.search(name, said)), None)

    play = yield from _heard(
        "Можно сыграть в города, загадки, викторину, угадай число, правду или ложь и таблицу "
        "умножения.", "Во что сыграем?", picked, "Такой игры у меня нет.")
    if play is None:
        return "Хорошо, поиграем в другой раз."
    game.play = play
    return (yield from play(game))


def joke(game: Game) -> Rules:
    """That is all of it."""
    yield from ()
    return str(game.games.deal("jokes", theme=subject(game.wish))[0])


def fact(game: Game) -> Rules:
    yield from ()
    return str(game.games.deal("facts", theme=subject(game.wish))[0])


def twister(game: Game) -> Rules:
    yield from ()
    return str(game.games.deal("twisters")[0])


def poem(game: Game) -> Rules:
    """One that was not heard yet, if there is any."""
    yield from ()
    found, heard = poems.asked(game.wish), game.games.recited
    if not (fresh := [each for each in found if each["text"] not in heard]):
        fresh = found
        heard.difference_update(each["text"] for each in found)
    chosen = game.games.chance.choice(fresh)
    heard.add(chosen["text"])
    return poems.told(chosen)


def verses(game: Game) -> Rules:
    yield from ()
    return poems.WHICH


def greeting(game: Game) -> Rules:
    """«Поздравляю Машу с днём рождения! …», with the names as they were said."""
    yield from ()
    asked, now = GREET.fullmatch(game.wish), time.localtime()
    assert asked is not None
    wishes, occasion = _data("games")["wishes"], asked["occasion"] or ""
    if occasion == "наступающим" or not occasion and (
            (now.tm_mon, now.tm_mday) > (12, 24) or now.tm_yday < 14):
        occasion = f"{occasion} новым годом".strip()
    whom = " ".join(YOURS.get(word, word if word in KIN else word.capitalize())
                    for word in (asked["whom"] or "вас").split())
    wish = game.games.chance.choice(next(
        (wishes[key] for key in wishes if key in occasion), wishes[""]))
    return f"Поздравляю {whom}{occasion and f' с {occasion}'}! {wish}".replace(" днем ", " днём ")


def choice(game: Game) -> Rules:
    """By chance."""
    yield from ()
    asked = CHOICE.fullmatch(game.wish)
    assert asked is not None
    first = [asked["one"]] if ONE_THING.match(asked["one"]) else asked["one"].split()
    chosen = game.games.chance.choice([*first, *asked["others"].split(" или ")])
    return f"{chosen[:1].upper()}{chosen[1:]}."


def _key(name: str) -> str:
    """However it is parted: «ростов на дону»."""
    return "".join(alarms._words(name))


def _last(key: str) -> str:
    """The letter for the next city. Nothing begins with «ь», «ъ» or «ы», and hardly anything with
    «й»."""
    return key.rstrip("ьъый")[-1]


def _named(words: Sequence[str], names: Mapping[str, str]) -> list[str]:
    """The cities among these words. «Нью-Йорк» is not «Йорк»."""
    for size in range(len(words), 0, -1):
        for at in range(len(words) - size + 1):
            if (key := "".join(words[at:at + size])) in names:
                return [*_named(words[:at], names), key, *_named(words[at + size:], names)]
    return []


def cities(game: Game) -> Rules:
    """She names only what everybody knows, and gives in once there is none of that left."""
    data = _data("cities")
    names = {_key(name): name for part in ("known", "also", "others") for name in data[part]}
    hers = {_key(name): size for name, size in data["known"].items()}
    same = {_key(name): _key(city) for name, city in data["also"].items()}
    used: set[str] = set()

    def another(letter: str) -> str:
        """A big city sooner than a small one."""
        free = [key for key in hers if key.startswith(letter) and key not in used]
        return game.games.chance.choices(free, [hers[key] for key in free])[0] if free else ""

    mine, told, count, helped = another(""), "Начну я: ", 0, 0
    while mine:
        used.add(mine)
        letter, theirs, refused = _last(mine), "", 0
        remark = f"{told}{names[mine]}."
        while not theirs:
            said = yield remark, f"Вам на букву {LETTERS.get(letter, letter)}."
            words, slip = said.split(), []
            if not (found := _named(words, names)):
                heard = "".join(word for word in words if word not in VAGUE)
                # «Астрахан». Too short a word is like some name in any case.
                slip = found = difflib.get_close_matches(heard, [
                    key for key in hers if key[0] == letter and len(heard) > 4], 1, 0.85)
            city = next((key for key in found if key[0] == letter), found[0] if found else "")
            if GIVES_IN.search(said):
                return f"Значит, победила я! {game.last}".strip()
            if city and city[0] == letter and same.get(city, city) not in used:
                theirs, count, helped = city, count + 1, 0
                told = f"Засчитала: {names[city]}. А я скажу: " if slip else ""
                game.last = f"Вы назвали {sums.amount(Fraction(count), 'город|города|городов')}."
            elif refused == 2 or HELP.search(said) or NEXT.search(said):
                theirs, helped = another(letter), helped + 1
                if not theirs or helped > 3:
                    return " ".join(("Давайте на этом закончим." if theirs else
                                     "Я на эту букву тоже ничего не знаю. Ничья!", game.last))
                told = f"Например, {names[theirs]}. А я скажу: "
            else:
                refused += 1
                remark = ("Такого города я не знаю." if not city else
                          f"Город {names[city]} уже был." if city[0] == letter else
                          f"{names[city]} начинается на {LETTERS.get(city[0], city[0])}.")
        used.add(same.get(theirs, theirs))
        letter = _last(theirs)
        mine = another(letter)
    return (f"{told.removesuffix('А я скажу: ')}Сдаюсь, на букву {LETTERS.get(letter, letter)} "
            f"я больше ничего не знаю. Вы победили! {game.last}").strip()


def riddles(game: Game) -> Rules:
    """A hint after the first mistake, the answer after the third."""
    remark, solved, about = "", 0, subject(game.wish)
    if about and not of("riddles", about):
        remark, about = "Про это я загадок не знаю, но вот другая.", ""
    while True:
        text, hint, *answers = game.games.deal("riddles", theme=about)[0]
        game.last = answer = f"Отгадка: {answers[0]}."
        for tries in range(3):
            said = yield remark, text
            helps = HELP.search(said)
            if _stems(said) & _stems(" ".join(answers)):
                remark, solved = "Правильно!", solved + 1
                break
            if (GIVES_IN.search(said) or NEXT.search(said) or WHAT.fullmatch(said)
                    or helps and tries):
                remark = answer
                break
            if not tries:
                remark = f"{'' if helps else 'Нет. '}Подсказка: {hint}"
            else:
                remark = "Нет, подумайте ещё." if tries == 1 else f"Нет. {answer}"
        game.last = f"Отгадано загадок: {solved}." if solved else ""
        if not NEXT.search(said):
            if not (yield from _heard(remark, "Загадать ещё?", _agreed)):
                return f"Хорошо. {game.last}".strip()
            remark = ""


def _rounds(game: Game, draw: Callable[[], Iterable[Any]],
            ask: Callable[[Game, str, Any], Asked[tuple[bool, str]]]) -> Rules:
    """Some questions in a row and the score, as often as somebody wants."""
    remark, more = "", True
    while more:
        right = done = 0
        for item in draw():
            good, remark = yield from ask(game, remark, item)
            right, done = right + good, done + 1
            game.last = f"Верных ответов: {right} из {done}."
        score, game.last = f"{remark} {game.last}{' Блестяще!' if right == done else ''}", ""
        more, remark = bool((yield from _heard(score, AGAIN, _agreed))), ""
    return "Хорошо."


def quiz(game: Game) -> Rules:
    return (yield from _rounds(game, partial(game.games.deal, "quiz", 5), _question))


def _question(game: Game, remark: str, item: list[str]) -> Asked[tuple[bool, str]]:
    text, *offered = item
    right = offered[0]
    game.games.chance.shuffle(offered)
    said = yield from _heard(remark, f"{text}: {offered[0]}, {offered[1]} или {offered[2]}?",
                             partial(_chosen, offered))
    return said == right, "Верно!" if said == right else (
        f"{'Нет. ' if said else ''}Ответ: {right}.")


def _chosen(offered: Sequence[str], said: str) -> str | None:
    """By its name, or as «второе» or «номер два»."""
    number, words = _number(said), _stems(said)
    named = [each for each in offered
             if (int(each) == number if each.isdecimal() else words & _stems(each))]
    if named:
        return named[0] if len(named) == 1 else None
    nth = re.search(r"\b(?:(перв)|(втор)|(трет|последн))", said)
    place = nth.lastindex if nth else None if offered[0].isdecimal() else number
    return offered[place - 1] if place and place <= len(offered) else None


def truths(game: Game) -> Rules:
    return (yield from _rounds(game, partial(game.games.deal, "truths", 5), _statement))


def _statement(game: Game, remark: str, item: tuple[str, bool, str]) -> Asked[tuple[bool, str]]:
    claim, true, why = item
    said = yield from _heard(remark, f"{claim} Правда или ложь?", _believed)
    begins = "Верно, это" if said == true else "Это" if said is None else "Нет, это"
    return said == true, f"{begins} {'правда' if true else 'ложь'}. {why}"


def _believed(said: str) -> bool | None:
    return False if FALSE.search(said) else True if TRUE.search(said) else None


def drill(game: Game) -> Rules:
    """All of the table, or the line that was asked for: «таблица умножения на семь»."""
    by = _number(game.wish) or 0
    pairs = [(by, other) for other in range(1, 11)] if 1 < by < 11 else [
        (one, other) for one in range(2, 10) for other in range(2, 10)]
    return (yield from _rounds(game, lambda: game.games.chance.sample(pairs, 10), _example))


def _example(game: Game, remark: str, pair: tuple[int, int]) -> Asked[tuple[bool, str]]:
    one, other = pair

    def read(said: str) -> int | None:
        """«Семью восемь…» is not the answer yet."""
        found = _number(said)
        return None if found == other and " " in said else found

    said = yield from _heard(remark, f"{one} умножить на {other}?", read)
    if said == one * other:
        return True, "Верно!"
    return False, f"{'' if said is None else 'Нет, '}{one} на {other} будет {one * other}."


def number(game: Game) -> Rules:
    """«Угадай число» may mean either."""
    if (yield from _heard("", "Кто загадывает: вы или я?", _she)):
        return (yield from hers(game))
    yield "", "Загадайте число от 1 до 100 и скажите «готово»."
    return (yield from yours(game))


def _she(said: str) -> bool | None:
    """Whether she is to think of it: «ты», «загадывай», «я угадываю»."""
    who = re.search(r"\b(?:(я|буду)|ты|вы)\b", said)
    does = re.search(r"\b(?:(за)|у|от)гад", said)
    if who is None and does is None:
        return None
    return (who is None or who[1] is None) == (does is None or does[1] is not None)


def hers(game: Game) -> Rules:
    """The player guesses her number."""
    more: bool | None = True
    while more:
        own, tries = game.games.chance.randint(1, 100), 1
        game.last = f"Я загадала {own}."
        guess = yield from _heard("", "Я загадала число от 1 до 100. Угадывайте!", _number)
        while guess is not None and guess != own:
            tries, way = tries + 1, "больше" if guess < own else "меньше"
            guess = yield from _heard("Нет.", f"Моё число {way}, чем {guess}.", _number)
        told = game.last if guess is None else f"Угадали! Это {own}. Попыток: {tries}."
        game.last = ""
        more = yield from _heard(told, AGAIN, _agreed)
    return "Хорошо."


def yours(game: Game) -> Rules:
    """She guesses, always the middle of what is left."""
    more: bool | None = True
    while more:
        low, high, tries, way = 1, 100, 0, 1
        remark = "Отвечайте «больше», «меньше» или «да»."
        while way and low <= high:
            guess, tries = (low + high) // 2, tries + 1
            found = yield from _heard(remark, f"Это {guess}?", _way, "Больше или меньше?")
            if found is None:
                return "Тогда я сдаюсь!"
            way, remark = found, ""
            low, high = (guess + 1, high) if way > 0 else (low, guess - 1)
        more = yield from _heard("Так не бывает, где-то мы ошиблись." if way else
                                 f"Угадала! Попыток: {tries}.", AGAIN, _agreed)
    return "Хорошо."


def _way(said: str) -> int | None:
    """1 if the number is greater, -1 if it is less, 0 if this is it."""
    greater, less = "больше" in said, "меньше" in said
    if greater or less:
        return None if greater and less else 1 if greater else -1
    right = re.search(r"\b(?:да|ага|угу|угадал\w*|верно|правильно|точно|оно)\b", said)
    return 0 if right and not re.search(r"\bне", said) else None


# What a game is called once all of them have been told.
NAMES: tuple[tuple[str, Callable[[Game], Rules]], ...] = (
    (r"\b(?:числ|угад)", number), (r"\bгород", cities), (r"\bзагад", riddles),
    (r"\bвикторин", quiz), (r"\b(?:правд|лож|верю)", truths),
    (r"\b(?:таблиц|умнож|пример)", drill))
_PLAY = r"(?:(?:по)?игра|сыгра)(?:ем|ть|й|йте)(?: мной| нами)?"
_START = r"(?:включи|запусти|начни|начнем|открой)"
_SOME = r"(?:во? (?:что|как(?:ую|ие)) (?:нибудь|то)(?: игр[уы])?|в (?:другую )?игр[уы])"


def _game(name: str) -> str:
    """How people ask for a game of that name: «сыграем в …», «включи игру …», «в … поиграем»."""
    return (rf"(?:{_PLAY} (?:в )?(?:игру )?(?:в )?|(?:{_START} )?игр[ау] (?:в )?|в )(?:{name})"
            rf"(?: {_PLAY})?")


# «Поздравь Машу с днём рождения»; what is written, sent or told by telephone is no such thing.
GREET = re.compile(r"(?!.* (?:по|через|от|в|на|письм\w*|сообщени\w*) )поздравь(?:те)?"
                   r"(?: (?P<whom>(?!с |со )(?:(?! со? ).)+))?(?: со? (?P<occasion>.+))?")
YOURS = {"меня": "вас", "нас": "вас", "мою": "вашу", "нашу": "вашу", "моего": "вашего",
         "нашего": "вашего", "моих": "ваших", "наших": "ваших"}
KIN = frozenset("""вас всех и маму папу жену мужа сына дочь дочку дочерей сыновей детей бабушку
    дедушку брата сестру друга друзей подругу родителей гостей коллег соседей тещу тестя свекровь
    семью ребят любимую любимого всю""".split())
# «Выбери пицца или суши», «кто моет посуду Маша или Петя»: whoever asks so wants no reasons.
CHOICE = re.compile(
    r"(?:(?:выбери|реши)(?: за (?:меня|нас))?(?: что нибудь)?(?: одно)?(?: из (?:двух|трех))? "
    r"(?!что|кто|как)|(?:кто|кому) (?:(?:сегодня|завтра|сейчас|будет|должен|идти|пора) )*"
    r"(?:(?:по|вы)?мо(?:ет|ть)|вынос\w+|убира\w+|готови\w+|пойдет|идет|плати\w+|начинает|перв\w+"
    r"|води\w+)(?: (?:посуд\w|мусор|пол\w?|окн[ао]|ужин\w?|обед\w?|завтрак|(?:в|за|на) \w+|гулять"
    r"|(?:с )?собакой|сегодня|завтра|перв\w+))* )(?P<one>\w+(?: \w+)?) или (?P<others>.+)")
# «Белое вино», «в кино», «пойти гулять» are one thing, «кино театр» are two.
ONE_THING = re.compile(
    r"\w+(?:[ыио]й|ая|яя|[оеыи]е|[ую]ю|ть|ти) |(?:в|во|на|к|с|со|по|из|у|не|без|для) ")

# What a riddle or a joke shall be about, and the riddles that are about nothing but have a catch.
_LIKE = (r"(?:(?:новогодн|рождествен|праздничн|зимн|весенн|летн|осенн|школьн|космическ|морск"
         r"|логическ|хитр|сложн|трудн)\w+|по(?:слож|труд)нее)")
_CATCH = r"(?:(?:с )?(подвохом)|на (логику|смекалку|сообразительность)|для (взрослых))"
ABOUT = re.compile(r".*\b(?:про|об?|обо|на тему) (\w+(?: \w+)?)"
                   rf"|(?:.*? )??(?:({_LIKE})|{_CATCH})\b")
CATCH = re.compile("логи|хитр|подвох|смекал|сообразит|взросл|(?:по)?(?:слож|труд)н")
# All of what is said but the IDLE words. «Загадай число» alone wants just any number.
_TELLS = (r"(?:(?:одну|один|друг(?:ую|ой)|нов(?:ую|ый)|следующ(?:ую|ий)|как(?:ую|ой) нибудь|пару"
          r"|несколько|интересную|просту[юе]|легкую|детск(?:ую|ий|ие)|народную|сам(?:ую|ый)|очень"
          r"|смешн(?:ую|ой|ые)|хорош(?:ую|ий)|коротк(?:ую|ий)|свеж(?:ую|ий)|люб(?:ую|ой)"
          rf"|{_LIKE}) )*")
_WHOM = r"(?:дет(?:ям|ей|ишкам)|ребен(?:ку|ка)|малыш(?:у|а|ам|ей)|сын[уа]|доч\w+|вну\w+|всем)"
_THEME = (rf"(?: по\w+(?:ее|че))?(?: (?:(?:про|об?|обо|на тему) \w+(?: \w+)?|на {_LIKE} тему"
          rf"|{_CATCH}))?(?: для {_WHOM}(?: \w+ лет)?)?")
_SAYS = rf"(?:загадай|загадывай|расскажи|скажи|дай|знаешь|послушать)(?: {_WHOM})?"
_STRANGE = r"(?:(?:интересн|удивительн|любопытн|занимательн|необычн|познавательн)\w+)"
_GUESS = r"(?:у|от)гад"
_GUESSES = rf"{_GUESS}(?:а|ыва)\w+ числ[оа]"
_TRUE = r"(?:правд[ау] или (?:лож\w*|не ?правд[ау])|верю (?:или )?не верю)"
WISHES: tuple[tuple[Callable[[Game], Rules], re.Pattern[str]], ...] = tuple(
    (play, re.compile(wish)) for play, wish in (
        (cities, rf"(?:{_game('города')}|{_PLAY} в город)"),  # The last sound gets lost.
        (riddles, rf"(?:{_SAYS} )?{_TELLS}загад(?:к[ауи]|ок){_THEME}(?: {_SAYS})?"
                  rf"|{_game('загадки')}{_THEME}"),
        (quiz, rf"(?:(?:{_START}|проведи|проведем|устрой) )?викторин[ауы](?: знаний)?"
               rf"|{_game('викторин[ауы]')}"),
        (truths, f"{_TRUE}|{_game(_TRUE)}"),
        (hers, rf"загада(?:й|йте|ешь) число .*{_GUESS}.*"),
        (yours, rf"загадал[аи]? число.*|загада(?:ю|ем) число .*{_GUESS}.*"
                rf"|(?:попробуй )?{_GUESS}а\w+ (?:мое число|(?:какое )?число .*загадал[аи]?)"),
        (number, f"{_GUESSES}|{_game(f'{_GUESSES}|числа')}"),
        (drill, rf"(?:(?:проверь|погоняй|(?:по)?спрашивай|спроси|(?:по)?тренируй|повтори(?:м|ть)?"
                rf"|(?:вы|по)?учи(?:м|ть)|(?:по)?реша(?:ем|ть)|задай|задавай|запусти|{_PLAY}) )?"
                r"(?:(?:меня|нас|сына|дочку|дочь|ребенка|детей) )?(?:как (?:знаю|знает|помню) )?"
                r"(?:(?:в|по|на) )?(?:(?:игру|примеры|знание) )?(?:(?:в|на) )?"
                r"(?:таблиц\w{1,2} умножения|умножени[ею])(?: на \w+)?"),
        (joke, rf"(?:{_SAYS} )?{_TELLS}(?:анекдот\w{{0,4}}|шут(?:к[ауи]|ок)){_THEME}(?: {_SAYS})?"
               rf"|пошути{_THEME}|(?:рассмеши|развесели)(?: меня| нас)?"
               rf"|расскажи что (?:нибудь|то) (?:смешное|веселое){_THEME}"),
        (fact, rf"(?:{_SAYS} )?{_TELLS}(?:{_STRANGE} )?факт{_THEME}"
               rf"|(?:{_SAYS} )?что (?:нибудь|то) {_STRANGE}{_THEME}"
               rf"|расскажи(?: {_WHOM})? что (?:нибудь|то)|удиви(?: меня| нас)?"),
        (twister, rf"(?:{_SAYS} )?{_TELLS}скороговор\w+(?: {_SAYS})?|{_game('скороговорки')}"),
        (greeting, GREET.pattern), (choice, CHOICE.pattern), (verses, poems.KNOWS.pattern),
        (menu, rf"(?:{_SOME} )?(?:(?:по)?игра|сыгра)(?:ем|ть)(?: {_SOME})?|(?:{_SOME} )?"
               r"(?:(?:по)?игра|сыгра)(?:й|йте) (?:мной|нами)"
               r"|во что (?:умеешь )?(?:(?:по)?игра|сыгра)(?:ть|ем)(?: есть)?"
               r"|какие (?:у тебя )?(?:есть )?игры(?: (?:у тебя|есть|знаешь|умеешь))*"
               r"|(?:в )?другую игру")))
MORE = re.compile(
    r"(?:(?:а|ну|и|давай|расскажи|прочитай|скажи|пожалуйста) )*"
    r"(?:еще|друг(?:ой|ую|ое)|следующ(?:ий|ую|ее))"
    r"(?: (?:один|одну|раз|разок|парочку|давай|расскажи|пожалуйста))*")


def wanted(words: str) -> Callable[[Game], Rules] | None:
    """What somebody wants to play who says this, and nothing else."""
    said = " ".join(word for word in words.split() if word not in IDLE)
    return next((play for play, wish in WISHES if wish.fullmatch(said)), None)
