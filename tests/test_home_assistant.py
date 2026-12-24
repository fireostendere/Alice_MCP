"""Home Assistant's files refer to each other by name; a slip there is silence, not an error."""

import re
from pathlib import Path

HOME = Path(__file__).parents[1] / "integrations/home-assistant"


def names(folder: str, pattern: str) -> set[str]:
    return {name for path in (HOME / folder).iterdir()
            for name in re.findall(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)}


def test_every_understood_question_has_an_answer() -> None:
    asked = names("custom_sentences/ru", r"^  (Vega\w+):$")
    assert asked and asked == names("packages", r"^  (Vega\w+):$")
    used = names("packages", r"from 'vega\.jinja' import (\w+)")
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
