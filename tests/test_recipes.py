"""The recipes here are invented, and nobody writes them: a generator stands in for Claude."""

import json
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from alice_mcp import alarms, internet, recipes, timers
from alice_mcp.recipes import WRITING, Recipes, asked

BORSCH: dict[str, Any] = {
    "title": "Борщ", "why": "", "portions": 6, "minutes": 120,
    "products": [{"name": name, "amount": amount} for name, amount in (
        ("вода", "2 литра"), ("говядина", "500 граммов"), ("картофель", "4 штуки"),
        ("мука", "1 столовая ложка"), ("сливочное масло", "30 граммов"),
        ("растительное масло", "2 столовые ложки"), ("яйца", "2 штуки"), ("соль", "по вкусу"))],
    "steps": [
        {"text": "Залейте мясо водой и доведите до кипения.", "seconds": 0, "timer": ""},
        {"text": "Варите бульон 40 минут на слабом огне.", "seconds": 2400, "timer": "бульон"},
        {"text": "Положите картофель и посолите", "seconds": 0, "timer": ""}]}
OVERVIEW = ("Борщ, на шесть порций. Займёт два часа, понадобится восемь продуктов. "
            "Назвать или начинаем?")
FIRST = "Залейте мясо водой и доведите до кипения."
SECOND = "Варите бульон 40 минут на слабом огне. Поставить таймер?"
THIRD = "Последний шаг. Положите картофель и посолите."


class Writer:
    """What Claude would write, in two parts."""

    def __init__(self, *writes: dict[str, Any] | Exception) -> None:
        self.writes, self.asked = [*writes], list[str]()
        self.lost = False
        self.head, self.steps = threading.Event(), threading.Event()
        self.head.set()
        self.steps.set()
        self.pool = SimpleNamespace(submit=lambda *work: threading.Thread(
            target=work[0], args=work[1:], daemon=True).start())

    def data(self, system: str, words: str, form: Any) -> Iterator[tuple[dict[str, Any], bool]]:
        self.asked.append(words)
        does = self.writes.pop(0) if self.writes else claude_is_gone()
        yield {}, False
        assert self.head.wait(5)
        if isinstance(does, Exception):
            raise does
        yield {**does, "steps": []}, False
        assert self.steps.wait(5)
        yield does, True


def claude_is_gone() -> Exception:
    return ConnectionError("synthetic")


class Station:
    """Of a satellite only what a recipe asks it for."""

    def __init__(self, name: str = "kitchen") -> None:
        self.station_id, self.hush = name, threading.Event()
        self.late = self.chatting = False
        self.nameless: threading.Thread | None = None
        self.uttered = "", -10000.0
        self.music: Any = SimpleNamespace(playing=False)
        self.asked: list[str] = []
        self.answer: str | None = "Добавила в список покупок: сметана."

    def kept(self, said: str) -> str | None:
        self.asked.append(said)
        return "Поставила."

    def through(self, words: str, *, quiet: bool = False) -> str | None:
        assert quiet
        self.asked.append(words)
        return self.answer


class Kept(alarms.Kept):
    """Where her timers are."""

    def __init__(self, path: Path) -> None:
        super().__init__(path / "timers.json", lambda *a, **k: None, time.time, 3600)


class Clock:
    def __init__(self) -> None:
        self.now = 1_798_815_600.25

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def kitchen() -> Station:
    return Station()


@pytest.fixture
def notes() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def writer() -> Writer:
    return Writer(BORSCH)


@pytest.fixture
def book(tmp_path: Path, writer: Writer, notes: list[dict[str, Any]], clock: Clock) -> Recipes:
    return Recipes(tmp_path / "recipes.json", writer,  # type: ignore[arg-type]
                   lambda event, **fields: notes.append({"event": event, **fields}), clock)


def says(book: Recipes, station: Station, *replies: str) -> list[str]:
    """What she says to the first of these, and then to each reply while she listens. Ends with
    «?» if she would go on listening, with «-» if the last one is a request of its own."""
    cooking, told = book.wish(replies[0], station), []
    if cooking is None:
        return ["-"]
    for reply in replies:
        if (turn := cooking.turn(reply)) is None:
            return [*told, "-"]
        text, listens = turn
        if not isinstance(text, str):  # It may be there at once.
            text = " ".join(each for each in text if each not in {WRITING, recipes.MORE})
        station.uttered = text, time.monotonic()
        told.append(text)
        if not listens:
            return told
    return [*told, "?"]


def written(book: Recipes) -> None:
    """Nothing is being written any more."""
    while book.drafts:
        time.sleep(0.001)


@pytest.mark.parametrize("said, dish", [
    ("рецепт борща", "борщ"), ("как приготовить плов", "плов"), ("научи меня варить рис", "рис"),
    ("хочу испечь шарлотку", "шарлотк"), ("давай готовить блины", "блин"),
    ("расскажи пожалуйста рецепт куриного супа", "куриного супа"), ("борща рецепт", None),
    ("как мне сделать рассольник", "рассольник"), ("найти рецепт солянки", "солянки"),
    ("как сделать тесто для пиццы", "тесто для пиццы"), ("как сварить яйца всмятку", "яйца"),
    ("помоги сделать салат оливье", "салат оливье"), ("что нужно для борща", "борщ"),
    ("приготовь со мной сырники", "сырник"), ("как засолить огурцы", "огурцы"),
    # Nobody eats that, or it is somebody else's.
    ("рецепт счастья", None), ("рецепт от врача", None), ("как сварить сталь", None),
    ("как приготовить доклад", None), ("как сделать уборку", None), ("хочу сделать ремонт", None),
    ("приготовь мне кофе", None), ("приготовь ванную", None), ("как сделать звук громче", None),
    ("рецепт", None), ("как готовить", None), ("что приготовить на ужин", None),
    ("рецепт больше не нужен", None), ("хочу есть", None), ("как сварить мыло", None),
    ("давай сделаем перерыв", None), ("напомни мне приготовить борщ", None),
    ("напомни рецепт оливье завтра", None), ("я готовлю обед на сегодня", None),
    ("хочу приготовить ужин на десятерых сколько продуктов нужно", None),
    ("как печь работает", None), ("я хочу борщ", None),
    ("сколько калорий в борще", None), ("кто придумал борщ", None), ("включи песню борщ", None)])
def test_what_somebody_wants_to_cook(said: str, dish: str | None) -> None:
    told = asked(said)
    assert (told is not None and not told.of and told.words.startswith(dish) if dish
            else told is None), told


@pytest.mark.parametrize("said, of", [
    ("что приготовить из курицы и риса", "курицы и риса"),
    ("что можно приготовить на ужин из картошки", "картошки"),
    ("у меня есть творог и яйца что приготовить", "творог и яйца"),
    ("что приготовить если есть кабачок и сыр", "кабачок и сыр"),
    ("придумай что приготовить из тыквы", "тыквы"), ("что сделать из творога", "творога"),
    ("хочу испечь что нибудь из яблок", "яблок"), ("что сделать из картона", None),
    ("что у меня есть", None), ("из чего делают стекло", None)])
def test_what_there_is_to_cook_of(said: str, of: str | None) -> None:
    told = asked(said)
    assert told is None if of is None else told == (of, True, 0)


@pytest.mark.parametrize("said, portions", [
    ("давай готовить блины на четверых", 4), ("рецепт борща на десять порций", 10),
    ("рецепт борща для двоих", 2), ("рецепт борща на 8 человек", 8),
    ("как сварить на троих человек борща", 3), ("рецепт борща", 0)])
def test_for_how_many(said: str, portions: int) -> None:
    dish = asked(said)
    assert dish and dish.portions == portions and "порци" not in dish.words


def test_a_recipe_is_led_through_step_by_step(
    book: Recipes, kitchen: Station, writer: Writer, notes: list[dict[str, Any]],
) -> None:
    writer.head.clear()
    cooking = book.wish("рецепт борща пожалуйста на шесть порций", kitchen)
    assert cooking and writer.asked == []  # To look at it does nothing yet.
    text, listens = cooking.turn("") or ("", False)
    assert not isinstance(text, str) and next(text) == WRITING and listens
    writer.steps.clear()
    writer.head.set()
    assert next(text) == OVERVIEW and next(text, "") == ""  # The steps are still to come.
    text, listens = cooking.turn("назови") or ("", False)
    assert listens and str(text).startswith("Вода: 2 литра. Говядина: 500 граммов. Картофель")
    assert str(text).endswith("Соль: по вкусу. Начинаем?")
    text, listens = cooking.turn("да") or ("", False)
    assert not isinstance(text, str) and next(text) == "Секунду, дописываю." and listens
    writer.steps.set()
    assert [*text] == [FIRST] and cooking.turn("") == ("", False)
    assert says(book, kitchen, "готово", "дальше") == [SECOND, THIRD]
    assert says(book, kitchen, "назад", "что потом") == [SECOND, THIRD]
    assert says(book, kitchen, "дальше") == [recipes.OVER]
    assert book.recipe(kitchen) is None and says(book, kitchen, "дальше") == ["-"]
    assert writer.asked == ["Блюдо: борща. Порций: 6."]
    assert [(note["event"], note["steps"]) for note in notes] == [("recipe", 3)]
    assert "орщ" not in str(notes)


@pytest.mark.parametrize("said", [
    "рецепт", "дай рецепт", "какой нибудь рецепт", "хочу приготовить что нибудь вкусное",
    "давай готовить", "рецепт нас на двоих"])
def test_which_dish_is_asked_if_none_was_heard(
    book: Recipes, kitchen: Station, writer: Writer, said: str,
) -> None:
    assert says(book, kitchen, said, "борща") == ["Какого блюда?", OVERVIEW, "?"]
    assert writer.asked == ["Блюдо: борща."]
    assert says(book, kitchen, said) == [OVERVIEW, "?"]  # It is open now.
    says(book, kitchen, "стоп рецепт")
    assert says(book, kitchen, said, "не надо") == ["Какого блюда?", "Хорошо."]
    assert says(book, kitchen, said, "включи свет") == ["Какого блюда?", "-"]
    kitchen.late = True  # Nothing new is written in the night.
    assert book.wish(said, kitchen) is None


@pytest.mark.parametrize("reply, then", [
    ("начинаем", FIRST), ("нет сразу начинаем", FIRST), ("дальше", FIRST), ("давай начнем", FIRST),
    ("да", "Вода"), ("назови продукты", "Вода"), ("какие продукты", "Вода"),
    ("сколько там муки", "Мука: 1 столовая ложка."), ("нет", "Хорошо, рецепт подождёт."),
    ("потом", "Хорошо, рецепт подождёт."), ("хватит рецепта", "Хорошо, рецепт закрыт."),
    ("включи свет", "-"), ("нет включи свет", "-"),
    ("нет добавь громкости", "-"), ("какая погода", "-"),
    ("сколько времени", "-")])
def test_what_may_be_said_to_the_beginning(
    book: Recipes, kitchen: Station, reply: str, then: str,
) -> None:
    told = says(book, kitchen, "рецепт борща", reply)
    assert told[0].endswith(OVERVIEW) and told[1].startswith(then)


def opened(book: Recipes, station: Station, step: int = 0) -> None:
    says(book, station, "рецепт борща", "начинаем")
    for _ in range(step):
        says(book, station, "следующий шаг")


@pytest.mark.parametrize("step, said, told", [
    (1, "назад", FIRST), (0, "назад", f"Это первый шаг. {FIRST}"), (1, "предыдущий шаг", FIRST),
    (1, "повтори", SECOND), (1, "повтори последний шаг", SECOND), (2, "сначала", FIRST),
    (0, "на каком мы шаге", f"Шаг 1 из 3. {FIRST}"), (0, "какой сейчас шаг", "Шаг 1 из 3."),
    (0, "сколько осталось шагов", "Осталось два шага."), (1, "сколько еще шагов", "Остался один"),
    (2, "сколько шагов осталось", "Это последний шаг."),
    (1, "продолжи рецепт", f"Борщ, шаг 2 из 3. {SECOND}"),
    (0, "какие продукты нужны", "Вода: 2 литра."), (0, "сколько соли", "Соль: по вкусу."),
    (0, "сколько там картошки", "Картофель: 4 штуки."), (0, "сколько яиц", "Яйца: 2 штуки."),
    (0, "сколько класть муки", "Мука: 1 столовая ложка."),
    (0, "сколько масла", "Сливочное масло: 30 граммов, растительное масло: 2 столовые ложки."),
    (0, "сколько сливочного масла", "Сливочное масло: 30 граммов."),
    (0, "сколько класть корицы", "Такого продукта в рецепте нет."),
    (0, "стоп рецепт", "Хорошо, рецепт закрыт."), (0, "хватит готовить", "Хорошо, рецепт закрыт."),
    (0, "мы закончили готовить", "Хорошо, рецепт закрыт."),
    (0, "вода закипела", SECOND), (0, "поставила воду на огонь", SECOND),
    (0, "вода закипела что дальше", SECOND), (0, "порезал лук и картошку что дальше", SECOND),
    (0, "лук порезан что дальше", SECOND), (0, "все готово а что теперь", SECOND),
    (0, "положила мясо в кастрюлю что теперь делать", SECOND),
    (1, "готов бульон", THIRD),
    (1, "посолила и помешала", THIRD), (1, "порезала картошку", THIRD),
    (1, "достала мясо", THIRD), (1, "я натерла морковь и добавила", THIRD), (1, "посолила", THIRD),
    (0, "что мы готовим", "Борщ, шаг 1 из 3."), (1, "как называется рецепт", "Борщ, шаг 2 из 3."),
    (0, "какой у нас рецепт", "Борщ, шаг 1 из 3."), (0, "шаг три", THIRD),
    (2, "второй шаг", SECOND),
    (0, "перейди к третьему шагу", THIRD), (0, "последний шаг", THIRD),
    (0, "шаг десять", "В рецепте три шага."),
    (1, "прочитай все шаги",
     f"Шаг 1. {FIRST} Шаг 2. Варите бульон 40 минут на слабом огне. Шаг 3."),
    (1, "подожди немножко", "Хорошо, жду."), (1, "еще не готово", "Хорошо, жду."),
    (1, "не так быстро", "Хорошо, жду."), (0, "сколько варить", "Варите бульон 40 минут"),
    (1, "сколько минут варить", "Варите бульон 40 минут"),
    (2, "на каком огне", "Варите бульон 40 минут на слабом огне."),
    (0, "при какой температуре", "Варите бульон 40 минут на слабом огне."),
    (0, "на сколько градусов ставить духовку", "Варите бульон 40 минут на слабом огне."),
    (0, "на сколько порций", "На шесть порций."), (0, "на сколько человек", "На шесть порций."),
    (0, "сколько это займет", "Всего два часа."), (0, "долго готовить", "Всего два часа."),
    (0, "нужна ли картошка", "Да. Картофель: 4 штуки."),
    (0, "а мука нужна", "Да. Мука: 1 столовая ложка."),
    (0, "а лук нужен", "Нет, в рецепте этого нет."), (0, "сколько сахара", "Такого продукта"),
    (0, "такой рецепт", "Хорошо, рецепт закрыт.")])  # «Закрой», as the recognizer wrote it.
def test_what_may_be_said_while_one_cooks(
    book: Recipes, kitchen: Station, step: int, said: str, told: str,
) -> None:
    opened(book, kitchen, step)
    assert says(book, kitchen, said)[0].startswith(told)


@pytest.mark.parametrize("said", [
    "стоп", "хватит", "пауза", "включи музыку", "какая погода", "сколько грамм в стакане муки",
    "сколько времени", "сколько минут варить яйца", "поставь таймер на пять минут", "громче",
    "сколько стоит мука", "следующая песня", "вернись домой", "добавь молоко в список покупок",
    "что на ужин", "повтори за мной", "где мы живем", "позвони в спальню", "назови столицу франции",
    "сколько будет два плюс два", "сколько осталось до нового года", "какой сегодня день",
    "какие новости", "нет", "да", "спасибо", "готовь машину", "что сделать завтра", "потом",
    "начни уборку", "закончил работу", "убери таймер", "сколько человек в москве",
    "продолжи играть", "первый канал", "что нужно знать о погоде", "нет света добавь яркости",
    "какая температура", "сколько градусов", "нужен ли зонт", "что мы делаем завтра", "третий",
    "есть ли молоко в списке покупок", "хлеб закончился", "шаг вперед", "минутку", "поли цветы",
    "поли", "порезала палец", "помыла машину", "достала",
    "сколько сахара в яблоке", "сколько варить яйца", "поставила чайник и включи музыку",
    "сколько времени займет дорога", "на сколько человек рассчитан стадион"])
def test_what_is_not_about_the_open_recipe(book: Recipes, kitchen: Station, said: str) -> None:
    opened(book, kitchen, 1)
    assert says(book, kitchen, said) == ["-"]


@pytest.mark.parametrize("said", [
    "дальше", "готово", "назад", "повтори", "сначала", "следующий шаг", "какие продукты",
    "сколько муки", "стоп рецепт", "хватит готовить", "добавь продукты в список покупок"])
def test_nothing_is_taken_while_no_recipe_is_open(
    book: Recipes, kitchen: Station, said: str,
) -> None:
    assert says(book, kitchen, said) == ["-"]
    assert says(book, kitchen, "продолжи рецепт") == [recipes.CLOSED]


@pytest.mark.parametrize("seconds, what, asks", [
    (2400, "бульон", "поставь таймер на бульон на сорок минут"),
    (5400, "Тесто", "поставь таймер на тесто на час тридцать минут"),
    (90, "", "поставь таймер на минуту тридцать секунд"), (59, "яйца", None),
    (0, "", None), (90_000, "рассол", None),
    (600, "рис (в кастрюле)", "поставь таймер на десять минут")])
def test_a_step_that_takes_time_offers_a_timer(
    book: Recipes, kitchen: Station, writer: Writer, tmp_path: Path, seconds: int,
    what: str, asks: str | None,
) -> None:
    writer.writes = [{**BORSCH, "steps": [{"text": "Ждите.", "seconds": seconds, "timer": what},
                                          *BORSCH["steps"]]}]
    says(book, kitchen, "рецепт борща", "")
    written(book)
    told = says(book, kitchen, "рецепт борща", "начинаем", "да")
    assert told[1:] == (["Ждите. Поставить таймер?", "Поставила."] if asks else ["Ждите."])
    if asks:
        [said] = kitchen.asked
        assert said == asks and timers.said(Kept(tmp_path), said) == asks.replace(
            "поставь", "Поставила") + "."
        assert says(book, kitchen, "поставь таймер") == ["Поставила."]
        assert kitchen.asked == [said] * 2


def test_no_timer_is_wanted(book: Recipes, kitchen: Station) -> None:
    opened(book, kitchen)
    assert says(book, kitchen, "дальше", "нет") == [SECOND, "Хорошо."]
    assert says(book, kitchen, "повтори", "не надо дальше") == [SECOND, THIRD]
    assert kitchen.asked == []


@pytest.mark.parametrize("said, entries, told", [
    ("добавь продукты в список покупок", "говядина и картофель и мука и сливочное масло и"
     " растительное масло и яйца и соль", "Добавила в список покупок семь продуктов."),
    ("чего нет добавь сметану и муку", "сметану и мука", "Добавила в список покупок: сметана."),
    ("у меня нет сливочного масла и яиц добавь в список покупок", "сливочное масло и яйца", ""),
    ("нет муки добавь", "мука", "")])
def test_what_is_missing_goes_to_the_shopping_list(
    book: Recipes, kitchen: Station, said: str, entries: str, told: str,
) -> None:
    opened(book, kitchen)
    assert says(book, kitchen, said)[0].startswith(told)
    assert kitchen.asked == [f"добавь {entries} в список покупок"]
    kitchen.answer = None
    assert says(book, kitchen, said) == ["Список покупок сейчас недоступен."]


def test_bare_words_are_the_recipes_while_nothing_else_has_sounded_since(
    book: Recipes, kitchen: Station, clock: Clock,
) -> None:
    opened(book, kitchen)
    bedroom = Station("bedroom")
    assert says(book, bedroom, "дальше") == ["-"] and says(book, bedroom, "сколько муки") != ["-"]
    clock.now += 2 * 3600.5
    assert says(book, kitchen, "продолжай") == ["-"]  # That may be a pause, and its end.
    assert says(book, kitchen, "дальше", "") == [SECOND, ""]
    kitchen.music.playing = True  # It was begun after the step.
    assert says(book, kitchen, "дальше") == ["-"] and says(book, kitchen, "назад") == ["-"]
    assert says(book, kitchen, "следующий шаг") == [THIRD]
    assert says(book, kitchen, "назад", "") == [SECOND, ""]  # Now it sounds since before the step,
    clock.now += recipes.RECENT_S + 0.5
    assert says(book, kitchen, "дальше") == ["-"]  # and the step was long ago.
    kitchen.music.playing = False
    clock.now += recipes.OPEN_S
    for said in "дальше", "сколько муки", "следующий шаг":
        assert says(book, kitchen, said) == ["-"]
    assert says(book, bedroom, "продолжи рецепт", "") == [f"Борщ, шаг 2 из 3. {SECOND}", ""]
    assert says(book, kitchen, "дальше") == ["-"] and says(book, bedroom, "дальше") == [THIRD]


@pytest.mark.parametrize("before, said", [
    (["рецепт борща"], "а на двоих"), (["рецепт борща", "начинаем"], "пересчитай на двух человек")])
def test_the_same_dish_for_so_many(
    book: Recipes, kitchen: Station, writer: Writer, before: list[str], said: str,
) -> None:
    writer.writes.append({**BORSCH, "portions": 2, "minutes": 90})
    says(book, kitchen, *before)
    assert says(book, kitchen, said)[0].startswith("Борщ, на две порции. Займёт час тридцать")
    assert writer.asked == ["Блюдо: борща.", "Блюдо: борщ. Порций: 2."]
    assert says(book, kitchen, "а на шестерых")[0] == OVERVIEW  # That was written before.


def test_another_recipe_of_it(book: Recipes, kitchen: Station, writer: Writer) -> None:
    says(book, kitchen, "рецепт борща")
    written(book)
    writer.writes.append({**BORSCH, "title": "Борщ с фасолью"})
    assert says(book, kitchen, "другой рецепт борща")[0].startswith("Борщ с фасолью, на шесть")
    assert writer.asked[1] == "Блюдо: борща, только не «Борщ», а другой рецепт."
    assert says(book, kitchen, "другой рецепт")[0] == "Какого блюда?"


def test_she_tells_which_ones_she_has(book: Recipes, kitchen: Station, writer: Writer) -> None:
    assert says(book, kitchen, "какие рецепты ты знаешь")[0] == (
        "Любые. Назовите блюдо или скажите, из чего готовить.")
    assert says(book, kitchen, "какие у тебя есть рецепты", "борщ")[1] == OVERVIEW
    assert says(book, kitchen, "какие рецепты ты знаешь")[0] == (
        "Уже рассказывала: борщ. А могу и любой другой. Что готовим?")
    assert says(book, kitchen, "что мы готовим")[0].startswith("Борщ, на шесть порций.")


@pytest.mark.parametrize("said", [
    "чем заменить сметану", "можно без муки", "а можно ли взять курицу вместо говядины",
    "что взять вместо говядины", "с чем подавать", "сколько можно хранить", "сколько там калорий",
    "как понять что мясо готово", "можно добавить лук", "а если нет картошки", "я пересолила",
    "почему не густеет", "почему у меня тесто липнет к рукам", "почему не поднимается тесто",
    "получилось слишком жидко", "получилось слишком сухо", "слишком сухое тесто",
    "почему пирог не поднялся", "что делать если слишком густое тесто", "вышло очень остро"])
def test_a_question_of_a_cook_names_the_dish(
    book: Recipes, kitchen: Station, clock: Clock, said: str,
) -> None:
    assert book.about(said, kitchen) == ""
    opened(book, kitchen)
    assert book.about(said, kitchen) == f"Готовлю борщ: {said}"
    clock.now += 3600
    assert book.about(said, kitchen) == ""


@pytest.mark.parametrize("said", [
    "чем заменить лампочку", "можно без сахара", "какая погода", "дальше", "можно беспокоить",
    "можно громче", "сколько можно", "а если будет дождь", "можно включить свет",
    "почему так темно", "почему не работает свет", "слишком громко", "слишком жарко",
    "слишком сухо", "почему саша не поднимает трубку"])
def test_what_else_may_be_asked_while_one_cooks(
    book: Recipes, kitchen: Station, said: str,
) -> None:
    opened(book, kitchen)
    assert book.about(said, kitchen) in {"", "Готовлю борщ: можно без сахара"}


def test_what_is_being_cooked_if_nothing_is(book: Recipes, kitchen: Station) -> None:
    for said in ("что мы готовим", "какой у нас рецепт", "как называется рецепт"):
        assert says(book, kitchen, said) == [recipes.CLOSED]
    kitchen.nameless = threading.current_thread()
    assert says(book, kitchen, "что мы готовим") == ["-"]


def test_again_means_what_she_has_said_last(book: Recipes, kitchen: Station) -> None:
    opened(book, kitchen)
    kitchen.uttered = "Сейчас плюс пять.", time.monotonic()
    assert says(book, kitchen, "повтори") == ["-"]
    assert says(book, kitchen, "повтори шаг") == [FIRST]
    kitchen.chatting = True  # A conversation may go on with these, too.
    assert says(book, kitchen, "и что дальше") == ["-"] and says(book, kitchen, "готово") == ["-"]
    assert says(book, kitchen, "следующий шаг", "нет") == [SECOND, "Хорошо."]


def test_a_recipe_is_kept_and_the_open_one_outlives_a_restart(
    book: Recipes, kitchen: Station, clock: Clock, writer: Writer, tmp_path: Path,
) -> None:
    opened(book, kitchen, 1)
    path = tmp_path / "recipes.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    again = Recipes(path, None, lambda *args, **fields: None, clock)
    assert says(again, kitchen, "дальше") == [THIRD]
    for said in "как приготовить борщ", "рецепт борща на шесть порций", "как варить борщ дома":
        assert says(again, kitchen, said, "") == [OVERVIEW, ""]
    assert says(again, kitchen, "рецепт борща на двоих") == ["-"]  # Nobody can write that now.
    assert writer.asked == ["Блюдо: борща."]


def test_each_room_has_a_recipe_of_its_own_and_hears_of_the_others(
    book: Recipes, kitchen: Station, clock: Clock, writer: Writer, tmp_path: Path,
) -> None:
    opened(book, kitchen, 0)
    other = Station("bedroom")
    assert says(book, other, "дальше") == ["-"]  # Somebody cooks there, but not here.
    writer.writes = [{**BORSCH, "title": "Блины"}]
    assert says(book, other, "рецепт блинов", "")[0].startswith("Блины, на шесть")
    assert says(book, kitchen, "дальше") == [SECOND, "?"]
    assert says(book, other, "начинаем") == [FIRST]
    assert says(book, other, "закрой рецепт") == ["Хорошо, рецепт закрыт."]
    assert says(book, other, "продолжи рецепт")[0].startswith("Борщ, шаг 2 из 3.")
    clock.now += 10
    again = Recipes(tmp_path / "recipes.json", None, lambda *args, **fields: None, clock)
    assert says(again, other, "дальше") == [THIRD]
    assert says(again, other, "дальше") == [recipes.OVER]  # It is eaten in both rooms.
    assert again.recipe(kitchen) is None


def test_the_newest_ones_are_kept(
    book: Recipes, kitchen: Station, writer: Writer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(recipes, "MOST", 2)
    writer.writes = [{**BORSCH, "title": title} for title in ("Плов", "Рагу", "Гуляш")]
    for dish in "плова", "рагу", "гуляша":
        says(book, kitchen, f"рецепт {dish}", "начинаем")
    assert [each.title for each in book.kept] == ["Рагу", "Гуляш"]


@pytest.mark.parametrize("text", ["{", "[]", '{"recipes": [{"key": 1}], "open": null}'])
def test_a_file_that_cannot_be_read_is_put_aside(
    tmp_path: Path, clock: Clock, notes: list[dict[str, Any]], text: str,
) -> None:
    (tmp_path / "recipes.json").write_text(text)
    book = Recipes(tmp_path / "recipes.json", None, lambda event, **_: notes.append(
        {"event": event}), clock)
    assert book.kept == [] and notes == [{"event": "unreadable"}]
    assert (tmp_path / "recipes.unreadable").read_text() == text


def test_what_cannot_be_written(
    book: Recipes, kitchen: Station, writer: Writer, notes: list[dict[str, Any]],
) -> None:
    writer.writes = [ValueError("борщ"), BORSCH]  # One more try.
    assert says(book, kitchen, "рецепт борща", "нет")[0] == OVERVIEW
    writer.writes = [ValueError("no sense")] * 2
    assert says(book, kitchen, "рецепт плова", "") == [recipes.FAILED, ""]
    written(book)
    assert "орщ" not in str(notes)


def test_without_the_internet_she_names_what_she_knows(
    book: Recipes, kitchen: Station, writer: Writer,
) -> None:
    writer.writes, writer.lost = [claude_is_gone()], True
    assert says(book, kitchen, "рецепт плова", "") == [
        f"{internet.LOST} Нового рецепта сейчас не записать.", ""]
    writer.writes, writer.lost = [BORSCH, {**BORSCH, "title": "Плов"}], False
    opened(book, kitchen)
    says(book, kitchen, "рецепт плова", "нет")
    written(book)
    writer.writes, writer.lost = [claude_is_gone()], True
    assert says(book, kitchen, "рецепт рагу", "") == [
        "Без интернета я знаю только рецепты, которые уже рассказывала: плов и борщ.",
        ""]


def test_nobody_waits_for_ever_and_the_recipe_is_there_later(
    book: Recipes, kitchen: Station, writer: Writer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(recipes, "HEAD_S", 0.05)
    writer.head.clear()
    assert says(book, kitchen, "рецепт борща", "") == [recipes.LATE, ""]
    kitchen.hush.set()
    assert says(book, kitchen, "рецепт борща", "") == ["", ""]  # Somebody has silenced her.
    kitchen.hush.clear()
    monkeypatch.undo()
    writer.head.set()
    written(book)
    assert says(book, kitchen, "рецепт борща", "") == [OVERVIEW, ""]
    assert len(writer.asked) == 1


def test_a_new_recipe_needs_her_name_and_somebody_awake(
    book: Recipes, kitchen: Station, writer: Writer,
) -> None:
    kitchen.late = True
    assert says(book, kitchen, "рецепт борща") == ["-"]
    kitchen.late, kitchen.nameless = False, threading.current_thread()
    assert says(book, kitchen, "рецепт борща") == ["-"] and writer.asked == []
    kitchen.nameless = None
    opened(book, kitchen)
    kitchen.late, kitchen.nameless = True, threading.current_thread()
    assert says(book, kitchen, "рецепт борща", "") == [OVERVIEW, ""]  # It is at home.
    assert says(book, kitchen, "подожди") == ["-"]  # Anybody may be meant.
    kitchen.late, kitchen.nameless = False, None
    assert says(book, kitchen, "подожди") == ["Хорошо, жду."]


@pytest.mark.parametrize("meat, steps, at", [
    ("куриное филе", ["Жарьте лук до прозрачности.", "Тушите курицу 30 минут.", "Подайте."], 1),
    ("свинина", ["Варите 2 часа.", "Остудите."], 0), ("фарш", ["Слепите.", "Жарьте."], 1),
    ("курица", ["Запекайте, пока внутри не станет 75 градусов."], None),
    ("курица", ["Варите, пока сок не станет прозрачным."], None),
    ("говядина", ["Варите 2 часа."], None), ("куриный бульон", ["Варите рис."], None),
    ("куриные яйца", ["Варите."], None)])
def test_such_meat_is_never_left_without_how_hot_it_has_to_be(
    book: Recipes, kitchen: Station, writer: Writer, meat: str, steps: list[str], at: int | None,
) -> None:
    writer.writes = [{**BORSCH, "products": [{"name": meat, "amount": "500 граммов"}], "steps": [
        {"text": text, "seconds": 1800 * ("3" in text), "timer": ""} for text in steps]}]
    opened(book, kitchen)
    told = [text for text, *_ in book.kept[0].steps]
    assert told == [text + f" {recipes.HEATED}" * (number == at)
                    for number, text in enumerate(steps)]


def test_a_dish_of_what_there_is_says_what_else_it_takes(
    book: Recipes, kitchen: Station, writer: Writer,
) -> None:
    products = ("куриное филе", "рис", "соль", "чёрный перец", "растительное масло", "морковь",
                "болгарский перец")
    writer.writes = [{**BORSCH, "title": "Плов", "why": "Из курицы и риса выйдет плов",
                      "products": [{"name": name, "amount": "1 штука"} for name in products]}]
    told = says(book, kitchen, "что приготовить из курицы и риса", "нет")[0]
    assert told == ("Из курицы и риса выйдет плов. Плов, на шесть порций. Займёт два "
                    "часа, понадобится семь продуктов. Кроме названного нужно: морковь, болгарский "
                    "перец. "
                    "Назвать или начинаем?")
    written(book)
    assert writer.asked == ["Придумай блюдо из того, что есть: курицы и риса."]
    assert says(book, kitchen, "рецепт плова", "нет")[0].startswith("Плов, на шесть")


def test_what_nobody_should_eat_is_refused_and_not_kept(
    book: Recipes, kitchen: Station, writer: Writer,
) -> None:
    writer.writes = [{**BORSCH, "title": "", "why": "Мухоморы ядовиты", "products": [],
                      "steps": []}]
    assert says(book, kitchen, "как пожарить мухоморы", "спасибо") == [
        "Мухоморы ядовиты.", "Хорошо."]
    assert book.kept == [] and book.recipe(kitchen) is None


@pytest.mark.parametrize("wrong", [
    {"portions": 0}, {"minutes": 0}, {"title": ""}, {"steps": []}, {"products": []},
    {"steps": [{"text": "", "seconds": 0, "timer": ""}]}, {"title": "Борщ" * 30},
    {"products": [{"name": "соль", "amount": ""}]}])
def test_what_makes_no_sense_is_no_recipe(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        recipes._read("борщ", {**BORSCH, **wrong}, True)


def test_the_form_is_one_that_anthropic_takes() -> None:
    """Every object names all of its fields and no others, and there are no limits in it."""
    def check(form: dict[str, Any]) -> None:
        assert set(form) <= {"type", "properties", "required", "additionalProperties", "items"}
        if form["type"] == "object":
            assert form["required"] == [*form["properties"]] and (
                form["additionalProperties"] is False)
            for each in form["properties"].values():
                check(each)
        elif form["type"] == "array":
            check(form["items"])

    check(recipes.FORM)
    assert [*recipes.FORM["properties"]] == [*json.loads(json.dumps(BORSCH))]
