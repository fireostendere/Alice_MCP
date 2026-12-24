# Home Assistant: what «Вега» answers by herself

Configuration for a Russian-speaking Home Assistant. Time, weather, rain, exchange rates and
news are loaded in advance, so an answer needs no Yandex, no language model and no request at
that moment. Home Assistant recognizes the phrase and speaks the answer, so it works on every
voice device of the home, a [station](../../docs/SMART_HOME.md#every-station-as-a-home-assistant-device)
among them. No account, no key.

| Say | Where it comes from | File in `packages/` |
|---|---|---|
| «какая погода», «погода завтра вечером», «погода на выходные», «какой ветер» | Gismeteo | `vega_services.yaml` |
| «будет ли завтра дождь», «нужен ли зонт», «вероятность дождя» | Gismeteo; the probability from Open-Meteo, because Gismeteo gives none | the same |
| «курс доллара», «курсы валют» | Bank of Russia, National Bank of Serbia | the same |
| «какой сегодня день», «сколько времени в Токио», «когда закат» | Home Assistant itself | the same |
| «новости» (of the world), «новости технологий», «войны», «политики», «Белграда», «Сербии», «экономики», «науки», «спорта» | nine RSS feeds, named in the file | `vega_news.yaml` |
| «добавь в список покупок молоко, хлеб и яйца», «что в списке покупок», «вычеркни хлеб из списка покупок», «очисти список покупок» | Home Assistant's shopping list | `vega_lists.yaml` |
| «добавь задачу позвонить в банк», «какие у меня дела», «удали … из списка дел» | a local to-do list | the same |
| «останови пылесос», «продолжи уборку» | the home's vacuum | `vega_devices.yaml` |
| «таймер на час», «сколько осталось» | Home Assistant's timers; a station has its own | none, only sentences |

The phrases are in `custom_sentences/ru/`, one file for each package, and the wording is in
`custom_templates/`: weather and news in `vega.jinja`, lists in `vega_lists.jinja`. Alarms,
reminders and a station's timers are not here: the stations' program keeps them itself. So does
it with «выключи свет через час», but only if «знаком ли тебе свет» is answered with «Да» here.

## Install

1. For the news, install [Feedparser](https://github.com/custom-components/feedparser), for
   example with HACS. It was read and used here in version 1.5.0.
2. For the lists, add the integrations *Shopping List* and *Local To-do*, the second with a list
   named «Дела»; the entities must be `todo.shopping_list` and `todo.dela`. Both lists are also
   in Home Assistant's app, under *To-do lists*.
3. `configuration.yaml` must load packages:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

4. Copy `packages/`, `custom_sentences/` and `custom_templates/` into the configuration folder.
5. Check the configuration in *Developer tools → YAML* and restart Home Assistant.

To undo it, delete the copied files and restart.

## Change it

- **City.** Belgrade is in two addresses of `vega_services.yaml`: `city=3239` for Gismeteo (the
  comment there shows how to find another number) and the coordinates for Open-Meteo.
- **News.** A topic is one `feed_url` in `vega_news.yaml`. A new topic also needs its name in the
  two lists and the title below it, and its words in `custom_sentences/ru/vega_news.yaml`.
- Changed phrases and answers are loaded by the actions `conversation.reload`,
  `intent_script.reload` and `homeassistant.reload_custom_templates`; a new feed needs a restart.

## What to expect

- The last good values stay when a source or the internet is away, also after a restart. They are
  attributes of `sensor.vega_facts` and `sensor.vega_news`, kept out of the history. Headlines
  older than three days are not read out.
- The sources see the home's internet address and the city. Nothing that was said leaves the home.
- Gismeteo's address is the one its browser extension uses, not a documented interface: it may
  change without notice. Google News, behind politics and Belgrade, is for personal use and
  sometimes refuses a request; the headlines before it stay.
- Weather and probability of rain come from two forecasts and can disagree.
- A recognizer that writes no commas gives «молоко хлеб туалетную бумагу» in one row. It is cut by
  the endings of the words, so «кока кола» becomes two entries.

**Status 2026-12-24, Home Assistant 2026.12.3:** about a hundred phrases given as text are
understood; answers with live data came within 0.07 s, the first news within 0.4 s, and stayed the
same while five sources were marked unavailable. Synthetic recordings of nine questions woke the
stations' program and were answered. Nobody has asked for them aloud on a station yet.
