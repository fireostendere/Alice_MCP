"""Home Assistant's files refer to each other by name; a slip there is silence, not an error."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jinja2 import Environment, FileSystemLoader

HOME = Path(__file__).parents[1] / "integrations/home-assistant"


def names(folder: str, pattern: str) -> set[str]:
    return {name for path in (HOME / folder).iterdir()
            for name in re.findall(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)}


def test_every_understood_question_has_an_answer() -> None:
    asked = names("custom_sentences/ru", r"^  (Vega\w+):$")
    assert asked and asked == names("packages", r"^  (Vega\w+):$")
    used = {name for some in names("packages", r"from 'vega\w*\.jinja' import ([\w, ]+?) ?%")
            for name in some.split(", ")}
    assert used and used <= names("custom_templates", r"macro (\w+)\(")


def test_every_topic_of_the_news_is_loaded_kept_and_named() -> None:
    news = (HOME / "packages/vega_news.yaml").read_text(encoding="utf-8")
    topics = set(re.findall(r"^    name: Vega feed (\w+)$", news, re.MULTILINE))
    assert topics and topics == set(re.findall(r"^          - sensor\.vega_feed_(\w+)$", news,
                                               re.MULTILINE))
    kept = re.search(r"for topic in \[(.+?)\]", news)
    assert kept and topics == set(re.findall(r"'(\w+)'", kept[1]))
    assert topics == set(re.findall(r"'(\w+)': 'Новости", news))
    said = (HOME / "custom_sentences/ru/vega_news.yaml").read_text(encoding="utf-8")
    assert topics == set(re.findall(r'(?:out|topic): "(\w+)"', said))


@pytest.fixture(scope="module")
def vega() -> Any:
    """custom_templates/vega_lists.jinja with stand-ins for what Home Assistant adds to Jinja."""
    env = Environment(loader=FileSystemLoader(HOME / "custom_templates"))
    env.filters |= {"to_json": lambda value: json.dumps(value, ensure_ascii=False),
                    "from_json": json.loads}
    env.tests["search"] = lambda value, pattern, ignorecase=False: bool(
        re.search(pattern, value, re.IGNORECASE if ignorecase else 0))
    return env.get_template("vega_lists.jinja").module


@pytest.mark.parametrize(("said", "named"), [
    ("молоко", ["Молоко"]), ("молоко хлеб и яйца", ["Молоко", "Хлеб", "Яйца"]),
    ("молоко хлеб сыр туалетную бумагу и корм для кота",
     ["Молоко", "Хлеб", "Сыр", "Туалетную бумагу", "Корм для кота"]),
    ("два литра кефира зубную пасту и батарейки",
     ["Два литра кефира", "Зубную пасту", "Батарейки"]),
    ("хлеб бородинский", ["Хлеб бородинский"]), ("10 яиц и пачку масла", ["10 яиц", "Пачку масла"]),
    ("средство для мытья посуды сыр", ["Средство для мытья посуды", "Сыр"]),
    ("мороженое бутылку красного вина", ["Мороженое", "Бутылку красного вина"]),
    ("таблетки от головной боли", ["Таблетки от головной боли"])])
def test_purchases_said_in_a_row_are_entries_of_their_own(
    vega: Any, said: str, named: list[str],
) -> None:
    assert json.loads(vega.items(said, "todo.shopping_list")) == named
    assert json.loads(vega.items(said, "todo.dela")) == [said[:1].upper() + said[1:]]


def test_entries_are_found_by_their_text_or_a_part_of_it(vega: Any) -> None:
    entries = [{"uid": uid, "summary": text} for uid, text in enumerate(
        ["Хлеб бородинский", "Два литра кефира", "Хлеб"])]
    assert json.loads(vega.chosen('["хлеб", "Кефир", "Сыр"]', entries)) == {
        "uids": [2, 1], "names": ["Хлеб", "Два литра кефира"], "missing": ["Сыр"]}
