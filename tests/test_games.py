"""Games without a station: only what is said."""

from __future__ import annotations

import random
import re
import time

import pytest

from alice_mcp import games

TINY = {
    "cities": {"known": {"Самара": 1154, "Анапа": 85, "Норильск": 176, "Киров": 476,
                         "Владимир": 342},
               "also": {}, "others": {"Астрахань": 466, "Нальчик": 246, "Ростов-на-Дону": 1143}},
    "games": {"riddles": [["Не лает, а в дом не пускает.", "К нему нужен ключ.", "замок"],
                          ["Без окон, без дверей.", "Его солят.", "огурец", "огурчик"]],
              "quiz": [["Сколько ног у паука", "8", "6", "10"]] * 3
              + [["Где стоит Колизей", "в Риме", "в Афинах", "в Париже"]] * 3,
              "truths": [["Дельфин — это рыба.", False, "Это зверь."]] * 3
              + [["Солнце — это звезда.", True, "Самая близкая."]] * 3,
              "jokes": ["Раз.", "Два.", "Три."], "about": {"riddles": {}, "jokes": {}}}}


@pytest.fixture
def tiny(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(games, "_data", TINY.__getitem__)


def begin(said: str, seed: int = 1) -> games.Game:
    game = games.Games(random.Random(seed)).begun(said)
    assert game is not None, said
    return game


def say(game: games.Game, said: str = "") -> str:
    """What she says to that, and the game goes on."""
    told = game.turn(said)
    assert told is not None and told[1], (said, told)
    return told[0]


def last(game: games.Game, said: str = "") -> str:
    """The same, and it is over."""
    told = game.turn(said)
    assert told is not None and not told[1], (said, told)
    return told[0]


@pytest.mark.parametrize(("play", "phrases"), [
    (games.menu, ["давай поиграем", "поиграем", "давай во что нибудь поиграем", "хочу играть",
                  "а давай сыграем в игру", "поиграй со мной", "поиграй со мной немного",
                  "во что можно поиграть", "во что ты умеешь играть", "во что поиграть есть",
                  "какие игры ты знаешь", "какие у тебя есть игры", "давай сыграем во что-нибудь",
                  "давай другую игру", "давай поиграем в другую игру"]),
    (games.cities, ["сыграем в города", "давай в города", "давай сыграем в города",
                    "давай поиграем в город",
                    "давай в города сыграем", "поиграй со мной в города", "включи игру в города",
                    "запусти игру города", "хочу поиграть в города", "игра в города",
                    "давай поиграем в игру города"]),
    (games.number, ["угадай число", "сыграем в угадай число", "давай поиграем в угадай число",
                    "поиграем в числа", "давай угадывать числа"]),
    (games.yours, ["я загадал число", "я загадала число а ты угадай", "угадай моё число",
                   "угадай число которое я загадал", "отгадай какое число я загадал",
                   "давай я загадаю число а ты отгадаешь"]),
    (games.hers, ["загадай число а я угадаю", "загадай число я буду угадывать",
                  "загадай число от одного до ста я попробую отгадать",
                  "давай ты загадаешь число а я угадаю"]),
    (games.riddles, ["загадай загадку", "загадай мне загадку пожалуйста", "загадай загадки",
                     "загадай ещё одну загадку", "поиграем в загадки", "запусти игру загадки",
                     "хочу загадку", "загадай детскую загадку", "загадки", "давай загадки",
                     "загадку мне загадай", "знаешь загадки"]),
    (games.quiz, ["викторина", "давай сыграем викторину", "сыграем в викторину",
                  "запусти викторину", "включи викторину", "проведи викторину",
                  "запусти викторину знаний"]),
    (games.truths, ["правда или ложь", "сыграем в правду или ложь", "давай в правда или ложь",
                    "верю не верю", "поиграем в верю не верю"]),
    (games.drill, ["таблица умножения", "проверь меня на умножение", "проверь таблицу умножения",
                   "проверь меня по таблице умножения", "поспрашивай меня таблицу умножения",
                   "давай учить таблицу умножения", "давай повторим таблицу умножения",
                   "таблица умножения на семь", "примеры на умножение",
                   "проверь как я знаю таблицу умножения", "проверь сына на умножение"]),
    (games.joke, ["расскажи анекдот", "расскажи шутку", "анекдот", "пошути", "давай анекдот",
                  "расскажи ещё один анекдот", "расскажи какой-нибудь смешной анекдот",
                  "рассмеши меня", "расскажи что-нибудь смешное", "ещё одну шутку",
                  "знаешь анекдоты", "анекдот расскажи"]),
    (games.fact, ["расскажи что-нибудь интересное", "расскажи мне что-нибудь", "удиви меня",
                  "расскажи интересный факт", "расскажи какой-нибудь удивительный факт", "факт",
                  "а ещё что-нибудь интересное", "расскажи детям что-нибудь интересное",
                  "расскажи что-нибудь интересное про космос"])])
def test_what_somebody_wants_to_play(play: object, phrases: list[str]) -> None:
    for said in phrases:
        game = games.Games().begun(said)
        assert game is not None and game.play is play, said


@pytest.mark.parametrize("said", [
    "сыграй музыку", "поиграй джаз", "играй", "поиграй", "включи игру престолов", "включи игру",
    "включи режим игра", "города россии население", "самые большие города мира", "города",
    "загадай число", "загадай число от одного до ста", "загадай желание", "отгадай загадку",
    "придумай загадку", "викторина про космос", "что такое викторина",
    "расскажи таблицу умножения", "что такое таблица умножения", "сколько будет семью восемь",
    "расскажи анекдот про тёщу", "расскажи что такое шутка", "правда или ложь что земля плоская",
    "расскажи анекдот про русского немца и поляка", "пошути над папой",
    "что нибудь", "расскажи что-нибудь интересное про дельфинов", "это факт", "какие факты",
    "не хочу играть", "поиграем в прятки", "сыграй в футбол", "ещё", "ещё один", "включи свет",
    "кто играет в хоккей", "во что играет сын", "хватит", "да", ""])
def test_what_is_no_wish_for_a_game(said: str) -> None:
    assert games.Games().begun(said) is None


def test_another_joke_is_wanted_only_after_a_joke(
        tiny: None, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 1000.0
    monkeypatch.setattr(games.time, "monotonic", lambda: clock)
    mine, told = games.Games(random.Random(1)), []
    for said in ("расскажи анекдот", "ещё один", "а ещё", "давай ещё одну", "ещё"):
        game = mine.begun(said)
        assert game is not None, said
        told.append(last(game))
        clock += 100
    # None comes again before all the others.
    assert sorted(told[:3]) == ["Два.", "Раз.", "Три."] and told[3] in told[:3]
    clock += games.TOLD_S
    assert mine.begun("ещё один") is None
    assert mine.begun("расскажи анекдот") is not None
    mine.heard("расскажи анекдот")  # And so that is remembered after it, without her name.
    assert mine.begun("ещё раз") is not None
    mine.heard("какая погода")
    assert mine.begun("ещё раз") is None


@pytest.mark.parametrize(("said", "about"), [
    ("расскажи анекдот про медведя", "медвед"),
    ("расскажи новогодний анекдот", "Мороз|[Ёё]лк|[Нн]ов|декабря|января|неговик"),
    ("расскажи мне анекдот про Вовочку", "Вовочк"), ("шутку про кота расскажи", "[Кк]от|[Кк]ошк"),
    ("расскажи смешной анекдот о программистах", "рограммист|омпьютер")])
def test_a_joke_about_something_and_another_one(said: str, about: str) -> None:
    mine, told = games.Games(random.Random(1)), []
    for again in (said, "ещё один", "давай ещё"):
        assert (game := mine.begun(again)) is not None
        told.append(last(game))
    assert len({*told}) == min(3, len(games.of("jokes", games.subject(said))))
    assert all(re.search(about, each) for each in told), told


def test_there_are_a_few_facts_about_whatever_has_any() -> None:
    told = {theme: games.of("facts", theme) for theme in (
        "космос", "животных", "птиц", "человека", "землю", "технику", "историю")}
    assert {theme: len(facts) for theme, facts in told.items() if len(facts) < 5} == {}
    assert len({fact for facts in told.values() for fact in facts}) > 40


def test_riddles_about_something() -> None:
    def asked(said: str) -> list[str]:
        assert (game := games.Games().begun(said)) is not None, said
        return [answer for _, _, answer, *_ in games.of("riddles", games.subject(game.wish))]

    assert {"лиса", "жираф"} < {*asked("загадай загадку про животных")}
    assert {"Снегурочка", "ёлка"} < {*asked("новогодние загадки")}
    assert asked("загадай мне загадку про ёжика") == ["ёж"]
    assert asked("загадай детям загадку про нашу собаку") == ["собака"]
    assert "снег" in asked("загадай детскую загадку про зиму") != asked("загадай загадку")
    assert len(asked("загадай загадку")) == len(asked("загадай загадку для ребёнка пяти лет")) > 99
    hard = asked("загадай загадку с подвохом")
    assert "почтовая марка" in hard and hard == asked("давай загадку на логику") == asked(
        "загадай нам хитрую загадку") == asked("загадки для взрослых") == asked(
        "загадай загадку посложнее") == asked("загадай самую сложную загадку")
    assert asked("загадай сложную загадку про зиму") == asked("загадай загадку про зиму")
    about, game = asked("загадка про космос"), begin("загадай загадку про космос")
    say(game)
    for _ in range(3):  # The next ones are about the same.
        assert game.last.removeprefix("Отгадка: ")[:-1] in about
        say(game, "сдаюсь")
        say(game, "давай")
    strange = say(begin("загадай загадку про бетономешалку"))
    assert strange.startswith("Про это я загадок не знаю, но вот другая. ")


def test_a_game_is_chosen_by_name_or_by_her(tiny: None) -> None:
    game = begin("давай поиграем")
    assert say(game).endswith("Во что сыграем?")
    assert say(game, "в шашки") == "Такой игры у меня нет. Во что сыграем?"
    assert say(game, "ну тогда загадку хочу загадку").startswith(("Не лает", "Без окон"))
    for said, begins in (("города наверное", "Начну я: "), ("ту викторину", "Сколько|Где"),
                         ("в число", "Кто загадывает"), ("в правду", "Дельфин|Солнце"),
                         ("таблицу", r"\d умножить на \d"), ("любую", ""), ("выбери сама", ""),
                         ("ой не знаю", "")):
        say(game := begin("во что можно поиграть"))
        assert re.match(begins, say(game, said)), said
        assert game.play is not games.menu
    say(game := begin("во что можно поиграть"))
    assert game.turn("сыграем в города") is None  # That is a wish of its own.
    say(game, "никакую")
    assert last(game, "просто так") == "Хорошо, поиграем в другой раз."


def cities_from(name: str) -> games.Game:
    """A game that she begins with this one."""
    for seed in range(200):
        if name in say(game := begin("сыграем в города", seed)):
            return game
    raise AssertionError(name)


@pytest.mark.parametrize(("name", "letter"), [
    ("Самара", "а"), ("Казань", "н"), ("Грозный", "н"), ("Набережные Челны", "н"), ("Орёл", "л"),
    ("Сочи", "и"), ("Ростов-на-Дону", "у"), ("Ханой", "о")])
def test_the_letter_that_the_next_city_begins_with(name: str, letter: str) -> None:
    assert games._last(games._key(name)) == letter


def test_cities_until_she_knows_no_more(tiny: None) -> None:
    game = begin("сыграем в города")
    assert re.fullmatch(r"Начну я: \w+\. Вам на букву (а|вэ|ка|эр)\.", say(game))
    game = cities_from("Самара")
    assert say(game, "астрахань") == "Норильск. Вам на букву ка."
    assert say(game, "Киров.") == "Владимир. Вам на букву эр."
    assert last(game, "ростов на дону") == (
        "Сдаюсь, на букву у я больше ничего не знаю. Вы победили! Вы назвали 3 города.")


@pytest.mark.parametrize("said", [
    "город астрахань", "ну астрахань", "пусть будет астрахань", "тогда я скажу астрахань",
    "астрахань наверное", "а давай астрахань", "по-моему город астрахань"])
def test_a_city_among_other_words(tiny: None, said: str) -> None:
    assert say(cities_from("Самара"), said) == "Норильск. Вам на букву ка."


def test_a_slip_of_the_recognizer_is_forgiven_and_told(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(games, "_data", {"cities": {
        "known": {"Самара": 10**9, "Архангельск": 1, "Казань": 1}, "also": {},
        "others": {"Альметьевск": 1}}}.__getitem__)
    assert say(cities_from("Самара"), "город архангельс") == (
        "Засчитала: Архангельск. А я скажу: Казань. Вам на букву эн.")
    # Of what few people know nothing is guessed: some word is like one of ten thousand names.
    assert say(cities_from("Самара"), "альметьевс").startswith("Такого города я не знаю.")


def test_an_ordinary_word_is_no_city(monkeypatch: pytest.MonkeyPatch) -> None:
    chance = random.Random()
    monkeypatch.setattr(chance, "choices", lambda names, sizes: names)  # The first of them.
    game = games.Games(chance).begun("сыграем в города")
    assert game is not None and say(game) == "Начну я: Абакан. Вам на букву эн."
    for said in ("нос", "надо"):  # Not Нойс, nor Нардо.
        assert say(game, said) == "Такого города я не знаю. Вам на букву эн."


def test_why_a_city_is_refused(tiny: None) -> None:
    game = cities_from("Анапа")
    assert say(game, "апельсин") == "Такого города я не знаю. Вам на букву а."
    assert say(game, "нальчик") == "Нальчик начинается на эн. Вам на букву а."
    assert say(game, "астрахань") == "Норильск. Вам на букву ка."
    game = cities_from("Анапа")
    assert say(game, "анапа") == "Город Анапа уже был. Вам на букву а."


@pytest.mark.parametrize("said", [
    "не знаю", "подскажи", "я не знаю города на эту букву", "пропускаю", "давай другую букву"])
def test_she_helps_out_with_a_city(tiny: None, said: str) -> None:
    game = cities_from("Самара")
    say(game, "астрахань")
    assert say(game, said) == "Например, Киров. А я скажу: Владимир. Вам на букву эр."
    # She has none herself.
    assert last(game, said) == "Я на эту букву тоже ничего не знаю. Ничья! Вы назвали 1 город."


def test_after_three_refused_cities_she_helps_out_too(tiny: None) -> None:
    game = cities_from("Самара")
    say(game, "астрахань")
    assert say(game, "кефир") == say(game, "кастрюля") == (
        "Такого города я не знаю. Вам на букву ка.")
    assert say(game, "каша") == "Например, Киров. А я скажу: Владимир. Вам на букву эр."


def test_a_player_may_give_in(tiny: None) -> None:
    game = cities_from("Самара")
    say(game, "астрахань")
    assert last(game, "всё сдаюсь") == "Значит, победила я! Вы назвали 1 город."


def test_two_names_of_a_city_are_one_city(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(games, "_data", {"cities": {
        "known": {"Майкоп": 10**9, "Реймс": 1}, "also": {"Питер": "Санкт-Петербург"},
        "others": {"Санкт-Петербург": 5653}}}.__getitem__)
    game = cities_from("Майкоп")
    assert say(game, "питер") == "Реймс. Вам на букву эс."
    assert say(game, "санкт петербург") == "Город Санкт-Петербург уже был. Вам на букву эс."


def test_a_longer_name_is_not_the_shorter_one_in_it() -> None:
    names = {"йорк": "Йорк", "ньюйорк": "Нью-Йорк", "омск": "Омск", "по": "По"}
    assert games._named(["ну", "нью", "йорк"], names) == ["ньюйорк"]
    assert games._named(["йорк", "или", "омск"], names) == ["йорк", "омск"]


@pytest.mark.parametrize("number", [1, 37, 50, 99, 100])
def test_she_guesses_a_number(number: int) -> None:
    game = begin("я загадал число")
    assert say(game) == "Отвечайте «больше», «меньше» или «да». Это 50?"
    for tries in range(1, 8):
        guess = int(re.findall(r"\d+", game.question)[0])
        if guess == number:
            assert say(game, "да угадала") == f"Угадала! Попыток: {tries}. Ещё раз?"
            assert last(game, "нет") == "Хорошо."
            return
        say(game, "нет моё больше" if guess < number else "меньше")
    raise AssertionError(number)


def test_a_number_that_cannot_be_is_noticed() -> None:
    game = begin("угадай моё число")
    say(game)
    assert say(game, "нет") == "Больше или меньше? Это 50?"
    for said in ("больше", "меньше", "меньше", "меньше", "меньше"):
        say(game, said)
    assert say(game, "меньше") == "Так не бывает, где-то мы ошиблись. Ещё раз?"
    assert say(game, "давай") == "Отвечайте «больше», «меньше» или «да». Это 50?"


def test_somebody_guesses_her_number() -> None:
    game = begin("загадай число а я угадаю")
    assert say(game) == "Я загадала число от 1 до 100. Угадывайте!"
    number = int(re.findall(r"\d+", game.last)[0])
    if number > 1:
        assert say(game, "может быть один") == "Нет. Моё число больше, чем 1."
        assert say(game) == "Моё число больше, чем 1."
    if number < 100:
        assert say(game, "сто") == "Нет. Моё число меньше, чем 100."
    assert say(game, f"это {number}").startswith(f"Угадали! Это {number}. Попыток: ")
    say(game, "ещё раз")
    number = int(re.findall(r"\d+", game.last)[0])
    assert say(game, "сдаюсь") == f"Я загадала {number}. Ещё раз?"
    assert last(game, "не надо") == "Хорошо, закончили."


@pytest.mark.parametrize(("said", "hers"), [
    ("ты", True), ("вы", True), ("давай ты", True), ("ты загадывай", True), ("загадывай ты", True),
    ("загадай ты", True), ("я буду угадывать", True), ("я угадываю", True),
    ("ты загадаешь а я отгадаю", True), ("я", False), ("я загадаю", False), ("давай я", False),
    ("ты угадывай", False), ("я загадываю а ты угадываешь", False), ("загадаю я", False)])
def test_who_thinks_of_a_number(said: str, hers: bool) -> None:
    game = begin("угадай число")
    assert say(game) == "Кто загадывает: вы или я?"
    if hers:
        assert say(game, said) == "Я загадала число от 1 до 100. Угадывайте!"
    else:
        assert say(game, said) == "Загадайте число от 1 до 100 и скажите «готово»."
        assert say(game, "готово").endswith("Это 50?")


@pytest.mark.parametrize(("said", "number"), [
    ("сорок два", 42), ("42", 42), ("ну сорок два наверное", 42), ("не сорок а пятьдесят", 50),
    ("семью восемь пятьдесят шесть", 56), ("сто", 100), ("бабушка", None), ("", None)])
def test_the_number_in_a_reply(said: str, number: int | None) -> None:
    assert games._number(said) == number


ANSWERS = {riddle[0]: riddle for riddle in TINY["games"]["riddles"]}


def test_a_riddle_with_a_hint_and_another_one(tiny: None) -> None:
    game = begin("загадай загадку")
    text = say(game)
    _, hint, answer, *_ = ANSWERS[text]
    assert say(game, "собака") == f"Нет. Подсказка: {hint} {text}"
    assert say(game, "кошка") == f"Нет, подумайте ещё. {text}"
    assert say(game, f"наверное это {answer}") == "Правильно! Загадать ещё?"
    other = say(game, "да загадай")
    assert other in ANSWERS and other != text
    assert say(game, ANSWERS[other][-1]) == "Правильно! Загадать ещё?"
    assert last(game, "нет") == "Хорошо. Отгадано загадок: 2."


def test_a_riddle_that_nobody_guesses(tiny: None) -> None:
    game = begin("загадай загадку")
    text = say(game)
    _, hint, answer, *_ = ANSWERS[text]
    assert say(game, "не знаю") == f"Подсказка: {hint} {text}"
    assert say(game, "подскажи") == f"Отгадка: {answer}. Загадать ещё?"
    text = say(game, "ещё одну")
    _, hint, answer, *_ = ANSWERS[text]
    assert say(game, "сдаюсь") == f"Отгадка: {answer}. Загадать ещё?"
    text = say(game, "да")
    _, hint, answer, *_ = ANSWERS[text]
    say(game, "утюг")
    say(game, "чайник")
    assert say(game, "самовар") == f"Нет. Отгадка: {answer}. Загадать ещё?"
    answer = ANSWERS[text := say(game, "давай")][2]
    told = say(game, "давай другую")
    assert told.startswith(f"Отгадка: {answer}. ") and told.endswith(tuple(ANSWERS))
    answer = ANSWERS[told.partition(". ")[2]][2]
    assert last(game, "хватит") == f"Хорошо, закончили. Отгадка: {answer}."


RIGHT = {"Сколько ног у паука": "8", "Где стоит Колизей": "в Риме"}


def choices(told: str) -> tuple[list[str], str]:
    """What she offers, and which of it is right."""
    found = re.search(r"(Сколько ног у паука|Где стоит Колизей): (.+), (.+) или (.+)\?$", told)
    assert found is not None, told
    return [found[2], found[3], found[4]], RIGHT[found[1]]


def test_a_quiz_answered_by_place() -> None:
    game = games.Game(games.quiz, games.Games(random.Random(2)))
    for round_ in range(2):
        told = say(game, "да" if round_ else "")
        for _ in range(5):
            question = game.question
            assert told.endswith(question)
            text, _, rest = question.rpartition(": ")
            offered = re.split(", | или ", rest.rstrip("?"))
            right = next(item[1] for item in games._data("games")["quiz"] if item[0] == text)
            told = say(game, ("первое", "второй вариант", "третье")[offered.index(right)])
            assert told.startswith("Верно!")
        assert told == "Верно! Верных ответов: 5 из 5. Блестяще! Ещё раз?"
    assert last(game, "нет спасибо") == "Хорошо."


def test_a_quiz_answered_by_name(tiny: None) -> None:
    game, right = begin("викторина"), 0
    told = say(game)
    for done, wish in enumerate(("right", "wrong", "unknown", "unclear", "right"), 1):
        offered, answer = choices(told)
        if wish == "unclear":
            assert say(game, "бабушка") == f"Не поняла. {game.question}"
        said = {"8": "их восемь", "в Риме": "рим"}[answer] if wish in {"right", "unclear"} else (
            {"8": "шесть", "в Риме": "в афинах"}[answer] if wish == "wrong" else "не знаю")
        told = say(game, said)
        begins = {"wrong": f"Нет. Ответ: {answer}. ", "unknown": f"Ответ: {answer}. "}
        assert told.startswith(begins.get(wish, "Верно! "))
        right += wish in {"right", "unclear"}
        assert game.last == (f"Верных ответов: {right} из {done}." if done < 5 else "")
    assert told == "Верно! Верных ответов: 3 из 5. Ещё раз?"


@pytest.mark.parametrize(("said", "chosen"), [
    ("в риме", "в Риме"), ("рим", "в Риме"), ("конечно в париже", "в Париже"), ("первое", "в Риме"),
    ("второе", "в Афинах"), ("третий вариант", "в Париже"), ("последнее", "в Париже"),
    ("номер два", "в Афинах"), ("один", "в Риме"), ("в риме или в париже", None),
    ("в мадриде", None), ("четыре", None)])
def test_which_of_three_was_meant(said: str, chosen: str | None) -> None:
    assert games._chosen(["в Риме", "в Афинах", "в Париже"], said) == chosen


def test_a_number_among_the_choices_is_no_place() -> None:
    assert games._chosen(["3", "1", "2"], "два") == "2"
    assert games._chosen(["3", "1", "2"], "второе") == "1"
    assert games._chosen(["33", "30", "12"], "тридцать три богатыря") == "33"


@pytest.mark.parametrize(("said", "believes"), [
    ("правда", True), ("верю", True), ("это правда", True), ("да", True), ("ложь", False),
    ("неправда", False), ("не правда", False), ("не верю", False), ("нет", False),
    ("неверно", False), ("это враньё", False), ("да нет наверное", False),
    ("это точно не ложь", True)])
def test_true_or_false(tiny: None, said: str, believes: bool) -> None:
    game = begin("правда или ложь")
    told = say(game)
    assert told.endswith(". Правда или ложь?")
    true = told.startswith("Солнце")
    assert say(game, said).startswith(
        ("Верно, это " if believes == true else "Нет, это ")
        + ("правда. Самая близкая. " if true else "ложь. Это зверь. "))


def test_ten_examples_of_the_table() -> None:
    game = begin("проверь меня на умножение")
    told, asked = say(game), set()
    for _ in range(10):
        a, b = map(int, re.findall(r"\d+", game.question))
        assert game.question == f"{a} умножить на {b}?" and 2 <= min(a, b) <= max(a, b) <= 9
        asked.add((a, b))
        told = say(game, str(a * b))
        assert told.startswith("Верно! ")
    assert len(asked) == 10 and told == "Верно! Верных ответов: 10 из 10. Блестяще! Ещё раз?"


def test_an_example_that_is_said_aloud_is_not_the_answer_yet() -> None:
    for said, spelled in (("семью", "семь"), ("семь на", "7 умножить на")):
        game = begin("таблица умножения на семь")
        say(game)
        other = int(re.findall(r"\d+", game.question)[1])
        assert say(game, f"{said} {other}") == f"Не поняла. {game.question}"
        assert say(game, f"{spelled} {other} {7 * other}").startswith("Верно!")


def test_one_line_of_the_table_and_what_was_wrong() -> None:
    game = begin("таблица умножения на семь")
    say(game)
    seen = []
    for at in range(10):
        a, b = map(int, re.findall(r"\d+", game.question))
        seen.append(b)
        assert a == 7
        if at == 0:
            assert say(game, "бабушка") == f"Не поняла. {a} умножить на {b}?"
        told = say(game, "не знаю" if at == 1 else str(a * b + 1))
        assert told.startswith(f"{'' if at == 1 else 'Нет, '}{a} на {b} будет {a * b}. ")
    assert sorted(seen) == [*range(1, 11)]
    assert told.endswith("Верных ответов: 0 из 10. Ещё раз?")


GAMES = ["давай поиграем", "сыграем в города", "угадай число", "я загадал число",
         "загадай число а я угадаю", "загадай загадку", "викторина", "правда или ложь",
         "проверь меня на умножение"]


@pytest.mark.parametrize("said", [
    "хватит", "стоп", "я больше не хочу", "закончим", "давай закончим", "всё", "надоело",
    "я устал", "конец игры", "спасибо хватит", "выход", "не хочу больше играть", "выключи игру",
    "спасибо", "прекрати", "заканчиваем", "я больше не буду играть", "отмена", "пока", "ну всё",
    "на этом всё", "спасибо за игру", "вега хватит", "не надо"])
def test_a_game_ends_when_somebody_has_had_enough(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert last(game, said).startswith("Хорошо, закончили."), wish


@pytest.mark.parametrize("wish", GAMES)
def test_a_game_ends_when_nobody_answers_twice(wish: str) -> None:
    game = begin(wish)
    assert say(game).endswith(game.question)
    assert say(game) == game.question
    say(game, "ну сейчас")  # Somebody is there.
    assert say(game) == game.question
    assert last(game).startswith("Никого не слышно, закончим.")


@pytest.mark.parametrize("wish", GAMES)
def test_no_talk_in_the_room_keeps_a_game_going(wish: str) -> None:
    game = begin(wish)
    say(game)
    for at in range(40):
        told = game.turn(("и тогда он приехал к ней", "а она уже ушла", "какая красивая музыка")[
            at % 3])
        assert told is not None
        if not told[1]:
            break
    assert not told[1]


def test_a_game_does_not_go_on_for_ever() -> None:
    game = begin("загадай число а я угадаю")
    say(game)
    for _ in range(games.MOST - 1):
        say(game, "сто один")
    assert last(game, "сто один").startswith("Мы уже долго играем, пора отдохнуть. Я загадала ")


@pytest.mark.parametrize("said", [
    "включи свет", "выключи свет на кухне", "вега включи свет", "пожалуйста включи свет",
    "поставь таймер на пять минут", "напомни мне позвонить маме", "сделай погромче", "громче",
    "расскажи анекдот", "отмени таймер", "давай лучше включи музыку"])
def test_an_order_for_the_home_is_no_reply(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert game.turn(said) is None, wish


@pytest.mark.parametrize("said", [
    "какая погода завтра в москве", "а который час", "сколько времени", "какие новости",
    "курс доллара", "какой сегодня день"])
def test_what_only_the_home_knows_is_no_reply(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert game.turn(said) is None, wish


@pytest.mark.parametrize("said", [
    "почему небо голубое", "кто такой пушкин", "сколько лет москве", "что в списке покупок"])
def test_by_her_name_she_is_asked_something_else(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert game.turn(said, True) is None, wish
        say(game := begin(wish))  # Two of those who play talk about that.
        assert game.turn(said) is not None, wish


@pytest.mark.parametrize("said", [
    "это слон", "какой у меня счёт", "сколько было попыток", "какая буква", "что ты сказала",
    "скажи ответ", "какие ещё загадки", "не знаю", "сдаюсь", "другую", "что это"])
def test_by_her_name_she_is_answered_too(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert game.turn(said, True) is not None, wish


@pytest.mark.parametrize("said", ["что это", "и кто это такой", "ну что же это такое"])
def test_who_asks_what_it_is_gives_in(said: str) -> None:
    say(game := begin("загадай загадку"))
    assert say(game, said).startswith("Отгадка: ")


def test_the_wish_for_another_game_is_no_reply() -> None:
    say(game := begin("загадай загадку"))
    assert game.turn("давай лучше в города") is None
    say(game := begin("сыграем в города"))
    assert game.turn("загадай загадку") is None
    assert game.turn("давай другую игру") is None


@pytest.mark.parametrize("said", [
    "дай подумать", "сейчас", "подожди", "ну", "секундочку", "одну минуту", "я думаю", "хм",
    "сейчас подумаю", "подожди дай подумать", "погоди я ещё думаю", "не подсказывай я сам",
    "не надо подсказывать", "только не подсказывай", "пауза", "я знаю", "знаю сейчас скажу",
    "так", "ну так"])
def test_a_player_may_think(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        question = game.question
        assert game.turn(said) == ("", True), wish
        assert say(game) == question


@pytest.mark.parametrize("said", [
    "повтори", "повтори пожалуйста", "повтори вопрос", "что", "не расслышала", "я не поняла",
    "скажи ещё раз", "что ты сказала", "какая загадка", "а"])
def test_she_says_it_once_more(said: str) -> None:
    for wish in GAMES:
        say(game := begin(wish))
        assert say(game, said) == game.question, wish


def test_a_tongue_twister() -> None:
    mine = games.Games(random.Random(1))
    for said in ("скажи скороговорку", "ещё одну", "а давай сложную скороговорку"):
        game = mine.begun(said)
        assert game is not None and game.play is games.twister, said
        assert last(game) in games._data("games")["twisters"]


@pytest.mark.parametrize(("said", "date", "begins"), [
    ("поздравь Машу с днём рождения", (7, 3), "Поздравляю Машу с днём рождения! "),
    ("поздравь мою жену с Новым годом", (12, 31), "Поздравляю вашу жену с новым годом! "),
    ("поздравь нас с наступающим", (12, 30), "Поздравляю вас с наступающим новым годом! "),
    ("поздравь меня", (1, 5), "Поздравляю вас с новым годом! "),
    ("поздравь меня", (7, 3), "Поздравляю вас! "),
    ("поздравь всех", (12, 25), "Поздравляю всех с новым годом! "),
    ("поздравь Олю и Петю с Рождеством", (1, 7), "Поздравляю Олю и Петю с рождеством! "),
    ("поздравь маму с восьмым марта", (3, 8), "Поздравляю маму с восьмым марта! ")])
def test_good_wishes(monkeypatch: pytest.MonkeyPatch, said: str, date: tuple[int, int],
                     begins: str) -> None:
    monkeypatch.setattr(games.time, "localtime", lambda: time.strptime(
        f"2027 {date[0]} {date[1]}", "%Y %m %d"))
    text = last(begin(said))
    assert text.startswith(begins) and len(text) > len(begins) + 20


@pytest.mark.parametrize(("said", "among"), [
    ("выбери пицца или суши", "Пицца|Суши"), ("выбери за меня чай или кофе", "Чай|Кофе"),
    ("выбери пицца суши или бургер", "Пицца|Суши|Бургер"),
    ("выбери белое вино или красное", "Белое вино|Красное"),
    ("реши за нас в кино или в театр", "В кино|В театр"),
    ("кто сегодня моет посуду Маша или Петя", "Маша|Петя"),
    ("кто пойдёт гулять с собакой Маша Петя или Коля", "Маша|Петя|Коля"),
    ("кому выносить мусор маше или пете", "Маше|Пете")])
def test_she_chooses_by_chance(said: str, among: str) -> None:
    wanted = {name.lower() for name in among.split("|")}
    assert {last(begin(said, seed)).rstrip(".").lower() for seed in range(60)} == wanted


@pytest.mark.parametrize("said", [
    "кто сильнее лев или тигр", "кто сегодня играет спартак или цска", "что лучше чай или кофе",
    "выбери радио", "выбери что приготовить на ужин", "поздравь Сашу по телефону",
    "поздравь машу от меня", "скажи маше или пете что ужин готов"])
def test_what_is_not_left_to_chance_or_said_here(said: str) -> None:
    assert games.Games().begun(said) is None


# What the station listens for while she speaks, and what stock Alice and she herself answer to.
UNSAID = re.compile(
    r"\b(?:стоп|хватит|замолчи|пауза|тише|потише|громче|погромче|алиса|вега)\b", re.I)


def test_what_is_in_the_box() -> None:
    data = games._data("games")
    assert len(data["riddles"]) >= 60 and len(data["quiz"]) >= 60 and len(data["jokes"]) >= 40
    for kind, themes in data["about"].items():
        for theme, way in themes.items():  # Each of these words finds something.
            for name in theme.replace("$", "").replace(r"\w+", "ый").split("|"):
                assert len(found := games.of(kind, name)) > 1, (kind, name)
            told = " ".join(plain(" ".join(item[2:] if kind == "riddles" else [item])) + "\n"
                            for item in found)
            for name in way.split("|"):
                assert re.search(rf"(?m)\b(?:{name})", told), (kind, theme, name)
    for kind, items in data.items():
        if kind == "about":
            continue
        items = sum(items.values(), []) if isinstance(items, dict) else items
        first = [item if isinstance(item, str) else item[0] for item in items]
        assert len(set(first)) == len(first), kind
        for item in items:
            text = item if isinstance(item, str) else " ".join(map(str, item))
            assert not UNSAID.search(text) and not re.search(r"[A-Za-z]", text.replace(
                "True", "").replace("False", "")), text
            assert len(text) < 300, text


def plain(text: str) -> str:
    """As the recognizer writes it."""
    return " ".join(games.alarms._words(text))


def test_every_riddle_can_be_guessed() -> None:
    for text, hint, *answers in games.of("riddles", "") + games.of("riddles", "подвохом"):
        assert text[-1] in ".?!" and hint[-1] == "." and answers
        assert not games._stems(hint) & games._stems(" ".join(answers)), text
        for answer in answers:
            game = games.Game(games.riddles, mine := games.Games())
            mine.decks["riddles"] = [[text, hint, *answers]]
            say(game)
            assert say(game, f"это {plain(answer)}") == "Правильно! Загадать ещё?", answer


def test_every_question_can_be_answered() -> None:
    for text, *offered in games._data("games")["quiz"]:
        assert text[-1] not in ".?!:" and len(offered) == 3
        for item in offered:
            said = plain(item)
            assert games._chosen(offered, said) == item, (text, item)
            game = games.Game(games.quiz, mine := games.Games())
            mine.decks["quiz"] = [[text, *offered]] * 5
            say(game)
            assert say(game, said).startswith("Верно!" if item == offered[0] else "Нет."), item


def test_every_statement_is_explained() -> None:
    truths = games._data("games")["truths"]
    assert all(claim[-1] == why[-1] == "." and type(true) is bool for claim, true, why in truths)
    assert 0.3 < sum(true for _, true, _ in truths) / len(truths) < 0.7


def test_the_cities_she_knows() -> None:
    data = games._data("cities")
    names = [name for part in ("known", "also", "others") for name in data[part]]
    keys = [games._key(name) for name in names]
    assert len(set(keys)) == len(keys) and len(data["known"]) > 400 and len(names) > 8000
    for name, key in zip(names, keys, strict=True):
        assert re.fullmatch("[А-ЯЁа-яё -]+", name) and not UNSAID.search(name)
        # Any of these can be said, and is not taken for something else.
        said = plain(name)
        assert not any(each.search(said) for each in (
            games.ENDS, games.HELP, games.NEXT, games.GIVES_IN)), name
        assert not (games.ORDER.match(said) or games.asks_her(said, False)
                    or games.WAITS.fullmatch(said)
                    or games.REPEATS.fullmatch(said) or games.wanted(said)), name
        assert games._last(key) in games.LETTERS or games._last(key) in "аеёиоуэюя", name
    assert all(city in data["known"] or city in data["others"] for city in data["also"].values())
    assert all(size > 0 for part in ("known", "others") for size in data[part].values())
    for name in ("Москва", "Ростов-на-Дону", "Нью-Йорк", "Вена", "Йошкар-Ола", "Ярославль"):
        assert name in data["known"] or name in data["others"]


def test_a_long_game_of_cities_with_all_she_knows() -> None:
    """Whoever knows every city wins, and no city comes twice."""
    names = {games._key(name): name for part in ("known", "others")
             for name in games._data("cities")[part]}
    game, used = begin("сыграем в города", 5), set()
    told = say(game)
    while True:
        hers = re.search(r"([А-ЯЁ][^.:]+)\. Вам на букву", told)
        assert hers is not None, told
        assert hers[1] not in used
        letter = games._last(games._key(hers[1]))
        mine = next(name for key, name in names.items() if key[0] == letter
                    and name not in used and name != hers[1] and key[-1] in "йюящэц")
        used |= {hers[1], mine}
        turn = game.turn(plain(mine))
        assert turn is not None
        told = turn[0]
        if not turn[1]:
            break
    assert told.startswith("Сдаюсь") and len(used) > 6
