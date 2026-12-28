"""What she says about herself: true, and only to those who ask that."""

from __future__ import annotations

import pytest

from alice_mcp import herself


@pytest.mark.parametrize("topic, phrases", [
    ("works", """на чем ты работаешь; а на чем ты вообще работаешь; из чего ты сделана
        как ты устроена; что у тебя внутри; ты гугл; ты чат гпт; ты это джемини; ты нейросеть
        какая ты модель
        какая у тебя нейросеть; какую нейросеть ты используешь; какие технологии ты используешь
        откуда ты все знаешь; кто отвечает на мои вопросы; ты используешь гугл"""),
    ("made", "кто тебя сделал; кто тебя вообще создал; а кто твой создатель"),
    ("yandex", """ты яндекс; ты что яндекс; ты от яндекса; ты используешь яндекс; тебя сделал яндекс
        ты до сих пор используешь яндекс; ты работаешь через яндекс; ты связана с алисой
        чем ты отличаешься от алисы; ты лучше алисы; почему ты отвечаешь голосом алисы"""),
    ("hears", """ты подслушиваешь нас; ты записываешь разговоры; ты нас записываешь
        куда уходят мои слова; кому ты передаешь наши разговоры; кто нас слышит"""),
    # The hub has a short answer to the first three; the others are about something else.
    ("", """ты алиса; кто ты; как тебя зовут; ты меня слышишь; ты умная; ты можешь позвать алису
        ты можешь вызвать яндекс такси; ты знаешь анекдот про яндекс; ты записываешь покупки
        что такое яндекс; кто создал гугл; как устроен телефон; какая модель айфона самая новая
        какую модель телефона ты посоветуешь; включи яндекс музыку; спроси у алисы; как ты
        куда уходят деньги; на чем работает самолет; откуда ты
        запиши разговор; что внутри земли; ты знаешь анекдот про нейросеть"""),
])
def test_a_question_about_herself_is_known_from_any_other(topic: str, phrases: str) -> None:
    for phrase in phrases.replace("\n", ";").split(";"):
        assert (phrase, herself.asked(phrase.strip())) == (phrase, topic)


def test_she_names_whoever_has_a_part_in_her_answers_and_nobody_else() -> None:
    alone, all_of_them = (herself.facts(*[has] * 3) for has in (False, True))
    for who, topics in {"Гугл": ("made", "works", "hears"), "Клод": ("made", "works"),
                        "Антропик": ("hears",), "Яндекс": ("works", "yandex", "hears")}.items():
        assert all(who in all_of_them[topic] for topic in topics)
    assert "Гуглу, Антропику или Яндексу." in all_of_them["hears"]
    assert not any(who in " ".join(alone.values()) for who in ("Гугл", "Клод", "прошу", "уходят"))
    for said in (*alone.values(), *all_of_them.values()):
        assert "Алис" not in said  # The station would think that somebody calls its own one.
        assert said.endswith(".") and ".." not in said and "  " not in said
    assert all(said in herself.told(alone) for said in alone.values())
