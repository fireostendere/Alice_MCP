# Home Assistant: what «Вега» answers by herself

Configuration for a Russian-speaking Home Assistant. Time, weather, rain, exchange rates and
news are loaded in advance, so an answer needs no Yandex, no language model and no request at
that moment; only the weather of another place is looked up when it is asked for. Home Assistant
recognizes the phrase and speaks the answer, so it works on every
voice device of the home, a [station](../../docs/SMART_HOME.md#every-station-as-a-home-assistant-device)
among them. No account, no key.

| Say | Where it comes from | File in `packages/` |
|---|---|---|
| «какая погода», «погода завтра вечером», «погода на выходные», «погода на пятницу и субботу», «… на следующую неделю», «… на две недели», «… на Рождество», «какой ветер», «сильный ли ветер завтра вечером» | Gismeteo for seven days, Open-Meteo for the nine after them | `vega_services.yaml` |
| «будет ли завтра дождь», «будет ли снег», «нужен ли зонт», «вероятность дождя» | Gismeteo; the probability from Open-Meteo, because Gismeteo gives none | the same |
| «есть ли сегодня магнитная буря», «что мне надеть завтра утром», «нужны ли перчатки», «теплее ли завтра, чем сегодня», «будет ли гололёд» | the same forecast: its planetary K index, a storm from 5 on, its temperatures, and for ice a light frost after rain or snow | the same |
| weather, rain, temperature and wind «… в Москве», «… в Нью-Йорке», «… на Бали» | the same two, asked by `vega_city.py`: at that moment, and from then on every half hour for two weeks; thirteen mountains around Serbia, such as Копаоник and Тара, only Open-Meteo, for their height | the same |
| «курс доллара», «курсы валют», «сто евро в динарах», «сколько стоит чешская крона», 38 currencies | Bank of Russia, National Bank of Serbia | the same |
| «курс биткоина» | CoinGecko | the same |
| «какой сегодня день», «который час и какое число», «какой сейчас месяц», «когда закат» | Home Assistant itself | the same |
| «сколько времени в Токио», «который час в Самаре» | Home Assistant itself; for places that it does not know by name, Gismeteo's time zone | the same |
| «какая температура в гостиной», «какая влажность дома», «жарко ли в спальне» | the thermometers and hygrometers in Home Assistant's areas | the same |
| «новости» (of the world), «новости технологий», «войны», «политики», «Белграда», «Сербии», «России», «экономики», «науки», «спорта»; «новости коротко» for three instead of five | ten RSS feeds, named in the file | `vega_news.yaml` |
| «добавь в список покупок молоко, хлеб и яйца», «что в списке покупок», «есть ли хлеб в списке покупок», «вычеркни хлеб из списка покупок», «очисти список покупок», «какие у меня списки» | Home Assistant's shopping list | `vega_lists.yaml` |
| «добавь задачу позвонить в банк», «какие у меня дела», «удали … из списка дел» | a local to-do list | the same |
| «что у меня завтра», «когда у меня стоматолог», «добавь в календарь ужин в субботу в семь», only from a [station](../../docs/SMART_HOME.md#the-familys-calendar), whose program understands the day | every calendar of Home Assistant | `vega_agenda.yaml` |
| «что было дома сегодня», «когда звонили в дверь», «сколько сегодня работал обогреватель», only from a [station](../../docs/SMART_HOME.md#what-has-been-at-home), whose program understands the time | Home Assistant's recorder, read by `vega_past.py`: an automation with the id `doorbell`, and the devices that the voice may hear of | `vega_past.yaml` |
| «если в спальне станет холодно, скажи», «скажи, когда пылесос закончит», «на закате включай ночник», only from a [station](../../docs/SMART_HOME.md#what-she-does-by-herself), whose program keeps and does them | the thermometers and hygrometers in Home Assistant's areas, the devices that the voice may hear of, and the sun | `vega_scenes.yaml` |
| «включи красный свет», «свет на тридцать процентов», «сделай свет теплее в спальне», «включи режим свеча», «выключи свет везде», «выключи свет везде, кроме спальни» | the lamps in the area of the station that hears it, or in the one that is named | `vega_light.yaml` |
| «включи кондиционер», «кондиционер на двадцать два градуса», «включи кондиционер на охлаждение», «сделай кондиционер теплее», «тихий режим кондиционера», «выключи обогреватель в спальне» | the air conditioners and heaters in that area, or the only one that answers | `vega_climate.yaml` |
| «включён ли обогреватель», «горит ли свет в спальне», «что сейчас включено», «мы ничего не забыли выключить», «на сколько градусов стоит кондиционер», «в каком он режиме» | how the lamps, switches, air conditioners, dehumidifiers, fans and vacuums are in Home Assistant | `vega_state.yaml` |
| «всё ли работает», «какие устройства не отвечают», «какие батарейки пора менять» | what does not answer, each device once and by its room, and batteries of 15 % and less. An integration that could not start is started again every ten minutes: Home Assistant itself does not do that | `vega_state.yaml` |
| «останови пылесос», «продолжи уборку» | the home's vacuum | `vega_devices.yaml` |
| «включи режим сушки белья», «поставь осушитель в автоматический режим» | a dehumidifier that has such a mode | the same |
| «таймер на час», «сколько осталось» | Home Assistant's timers; a station has its own | none, only sentences |
| «привет», «как тебя зовут», «что ты умеешь», «спасибо», «брось монетку», «число от одного до десяти» | the answers in `vega_talk.jinja` | `vega_talk.yaml` |
| «какой номер скорой», «вызови полицию», «пожар» | the numbers in `vega_talk.jinja`. **They are Serbia's (194, 192, 193): put your own there.** She cannot call anybody, and says so | the same |

The phrases are in `custom_sentences/ru/`, one file for each package, and the wording is in
`custom_templates/`: weather and news in `vega.jinja`, the others in a file of their own. Alarms,
reminders and a station's timers are not here: the stations' program keeps them itself. So does
it with «выключи свет через час», but only if «знаком ли тебе свет» is answered with «Да» here.

## Install

1. For the news, install [Feedparser](https://github.com/custom-components/feedparser), for
   example with HACS. It was read and used here in version 1.5.0.
2. For the lists, add the integrations *Shopping List* and *Local To-do*, the second with a list
   named «Дела»; the entities must be `todo.shopping_list` and `todo.dela`. Both lists are also
   in Home Assistant's app, under *To-do lists*.
3. For the calendar, add *Local calendar*, *Google Calendar*, *CalDAV* or whichever you use, in
   *Settings → Devices & services*. She tells its name, so a Russian one is best: «Семья», «Работа».
4. `configuration.yaml` must load packages:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

5. Copy `packages/`, `custom_sentences/` and `custom_templates/` into the configuration folder.
6. Check the configuration in *Developer tools → YAML* and restart Home Assistant.

To undo it, delete the copied files and restart.

The first time the restart is needed: `vega_services.yaml` and `vega_past.yaml` each bring a
`shell_command`, which runs `packages/vega_city.py` or `packages/vega_past.py` with Home Assistant's
own Python.

## Change it

- **City.** Belgrade is in three places of `vega_services.yaml`: `city=3239` for Gismeteo (the
  comment there shows how to find another number) and, twice, the coordinates for Open-Meteo.
- **Light.** Give the device of each station an area: «включи свет» means the lamps there. The
  modes of a lamp are its effects in Home Assistant; `MODES` in `vega_light.jinja` has the Russian
  words for those with an English name. What Home Assistant has no lamp for, and always after
  «везде», a station's program asks Alice, too. An automation asks the lamps of the room how they are
  as soon as somebody calls the station there: one that is reached through a cloud then hears its
  order some 0.2 s sooner.
- **Air conditioners and heaters.** «Включи кондиционер» lets it go on in the mode in which it was
  last; `sensor.vega_climate` has seen that. Home Assistant's own «turn on» would always heat, so do
  not expose `climate` entities to the voice: these sentences do without. A heater is a switch or a
  `climate` entity whose name begins with «Обогреватель», «Радиатор» or «Конвектор»; in a room without
  one an air conditioner heats. What names no device, as «двадцать два градуса» or «сделай потеплее»,
  means the air conditioner in this very room. Which is off the network is said to be: «Кондиционер не
  отвечает». Told to cool, one that is set to more than 26 degrees, as after heating, gets 23; a
  number that somebody says is taken as it is.
- **What is on.** Without a room all things of that name or kind are told with their rooms:
  «Обогреватель в спальне включён. В кабинете не отвечает». «Что сейчас включено» is about what is
  exposed to the voice, and about air conditioners; not about players. What a switch only sets, as the
  ioniser of a dehumidifier, is off if its device is. She does not call off what does not answer:
  «Всё выключено, но не отвечает обогреватель в кабинете»; only a lamp like that is left out there,
  for it has no power. Asked for its degrees or its mode, an air conditioner that is off tells what
  it would go on with: «Кондиционер в зале выключен, в настройках обогрев, 30 градусов».
- **Rooms.** A sensor counts if its class is temperature or humidity and it, or its device, is in
  an area; areas whose names begin like «Улица», «Двор» or «Балкон» are not rooms.
- **News.** A topic is one `feed_url` in `vega_news.yaml`. A new topic also needs its name in the
  two lists and the title below it, and its words in `custom_sentences/ru/vega_news.yaml`.
- Changed phrases and answers are loaded by the actions `conversation.reload`,
  `intent_script.reload` and `homeassistant.reload_custom_templates`; a new feed needs a restart.

## What to expect

- The last good values stay when a source or the internet is away, also after a restart. They are
  attributes of `sensor.vega_facts` and `sensor.vega_news`, kept out of the history. Headlines
  older than three days are not read out.
- The sources see the home's internet address and the city. Of what was said only the name of
  another place leaves the home: it goes to Gismeteo, and its coordinates to Open-Meteo. The last
  ten places and their weather are kept in `vega_city.json` in the temporary folder of Home
  Assistant, which only its own user can read.
- A place is found by its name in any case. Of several with the same name the biggest city is
  taken; a village only for its weather and with its region: «В Духовке, Курганская область, …».
  For a country it is the capital. A recognizer writes a name that it does not know by its sound:
  «в златеборе» is found as «Златибор», too. Of 255 questions about 85 places, asked by three
  synthetic voices, 248 found the one that was meant, and 163 without that.
- Gismeteo's address is the one its browser extension uses, not a documented interface: it may
  change without notice. Google News, behind politics and Belgrade, is for personal use and
  sometimes refuses a request; the headlines before it stay.
- Weather and probability of rain come from two forecasts and can disagree.
- A recognizer that writes no commas gives «молоко хлеб туалетную бумагу» in one row. It is cut by
  the endings of the words, so «кока кола» becomes two entries.

**Status 2026-12-24, Home Assistant 2026.12.3:** about a hundred phrases given as text are
understood; answers with live data came within 0.07 s, the first news within 0.4 s, and stayed the
same while five sources were marked unavailable. Synthetic recordings of nine questions woke the
stations' program and were answered. Nobody has asked for them aloud on a station yet. What is
told to air conditioners and heaters has only been rendered (2026-12-28): no such device has been
given an order yet. What is on was asked in a real home that day, as text: the answers came within
0.04 s, the first after loading within 0.2 s.
