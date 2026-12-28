"""Harder questions: Anthropic's Claude thinks before it answers, and «Вега» says it.

Google's quick model (gemini.py) hands over what needs more than knowledge, like a sum in several
steps, a choice or a plan, and so does whoever begins with «подумай». A small one of theirs answers
when Google does not. Only the words of the question leave the home, with the last answers that she
had from outside. For what is new there is the home's own SearXNG.
"""

from __future__ import annotations

import importlib
import threading
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

# Half of 16 questions had their first sentence after 1.2 s and their last after 2.7 s, for less
# than a cent each. Of 8 puzzles none was solved better with more thinking.
HARD: dict[str, Any] = {"model": "claude-opus-5-6",  # What that declines, another may answer.
                        "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
EASY: dict[str, Any] = {"model": "claude-haiku-5-5", "thinking": {"type": "disabled"}}
WAITS_S = 8.0  # For the next sign of it: the slowest first word of 60 came after 3.9 s.
SEARCHES = 4  # At once.
TELL = """Ты «Вега», голосовая помощница в домашней колонке: умная, спокойная, с лёгким юмором,
когда он к месту. Отвечай по-русски, на «вы», как в живом разговоре. Первое предложение — сам вывод,
не длиннее десяти слов; потом почему. Обычно хватает трёх-пяти предложений, до пятисот знаков;
подробнее, если об этом просят. Всё это будет произнесено вслух: только слова и знаки препинания,
никакой разметки, списков, ссылок и смайликов. Числа, даты и единицы пиши словами, иностранные слова
— русскими буквами, как они звучат. Не здоровайся, не повторяй вопрос и ничего не спрашивай в конце.
Если ответ сильно зависит от того, чего ты не знаешь, скажи, из чего исходишь. Нужен поиск — вызови
его сразу, молча. Вопрос записан на слух и может быть с ошибками. {about} Сейчас {now}."""
SEARCH = {"name": "search", "description":
          "Поискать в интернете то, что могло измениться за последние месяцы: цены, новинки, "
          "события, кто занимает должность. Без нужды не вызывай: это занимает секунды. Нужно "
          "несколько запросов — вызови все сразу, второго раза не будет.",
          "input_schema": {"type": "object", "properties": {
              "query": {"type": "string", "description": "Запрос для поисковика"}},
              "required": ["query"], "additionalProperties": False}}


class Claude:
    """One for all stations."""

    def __init__(self, key: str, log: Callable[..., None], url: str | None = None) -> None:
        self.client = importlib.import_module("anthropic").Anthropic(
            api_key=key, base_url=url, timeout=WAITS_S, max_retries=1)
        self.log = log

    def answer(self, turns: list[tuple[str, str]], tell: str,
               found: Callable[[str], list[str]] | None, hush: threading.Event,
               model: dict[str, Any]) -> Iterator[str]:
        """What it says to the last of these turns, piece by piece as it comes."""
        messages = [{"role": role, "content": text} for role, text in turns]
        try:
            wants = yield from self._told(messages, tell, hush, {
                **model, **({"tools": [SEARCH]} if found else {})})
            if found and wants and not hush.is_set():
                with ThreadPoolExecutor(SEARCHES) as pool:
                    results = "\n".join(pool.map(partial(_results, found), wants[:SEARCHES]))
                # Asked anew: after a tool it would keep back its words until all are written.
                messages[-1]["content"] += f"\n\nНайдено в интернете, больше не ищи:\n{results}"
                yield from self._told(messages, tell, hush, model)
        except Exception as error:  # No internet, no means left, too much at once.
            self.log("claude has not answered", model=model["model"], error=type(error).__name__)

    def _told(self, messages: list[dict[str, str]], tell: str, hush: threading.Event,
              model: dict[str, Any]) -> Generator[str, None, list[str]]:
        """Its words, and then what it wants to search for."""
        with self.client.beta.messages.stream(
                max_tokens=4000, system=tell, messages=messages,
                output_config={"effort": "low"}, **model) as stream:
            for piece in stream.text_stream:
                if hush.is_set():
                    return []
                yield piece
            return [str(each.input.get("query", "")) for each in stream.get_final_message().content
                    if each.type == "tool_use"]


def _results(found: Callable[[str], list[str]], query: str) -> str:
    try:
        return "\n".join(found(query)) or "Ничего не нашлось."
    except Exception:
        return "Поиск сейчас не работает."
