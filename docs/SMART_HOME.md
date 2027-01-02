# Stations as smart-home terminals

**Status: source-tested, not live-accepted.** The HTTP transport answered real
requests from this PC; no Home Assistant instance, no smart-home tool call, no
spoken smart-home answer, no webhook delivery and no `alice.ask` has been exercised. Home Assistant facts below come from
its documentation ([MCP client](https://www.home-assistant.io/integrations/mcp/),
[MCP server](https://www.home-assistant.io/integrations/mcp_server/)) as read on
2026-11-13.

A terminal works in two directions, and both go through MCP:

| Direction | Path | What it gives |
|---|---|---|
| Home → room | Home Assistant's MCP **client** calls this server over HTTP | Assist or an automation speaks, plays a registered sound, shows an LED effect, changes volume on any configured station |
| Room → home | The voice answer agent calls Home Assistant's MCP **server** | «Компьютер, включи свет / какая погода / включи музыку» runs Home Assistant's Assist tools; the answer is spoken on the station that heard it |
| Both | Each station is a voice satellite of its own ([below](#every-station-as-a-home-assistant-device)) | «Вега, …» goes to Home Assistant's own Assist pipeline; answers, announcements and timers sound on that station. Volume, playback words and alarms [work without the internet](#what-vega-does-without-the-internet) |
| Room → home | The wake listener POSTs its events to a Home Assistant webhook | Automations triggered by the stock offline phrases, a finished exchange or the listener state |

## Home → room: the HTTP transport

Home Assistant cannot spawn a stdio process, so the same 24 tools are also served
over Streamable HTTP. Start a long-running process (it replaces the stdio one, see
below):

```sh
# The private file exports the HTTP secret variable named below.
. /PRIVATE/alice-http.env
ALICE_MCP_INVENTORY=/PRIVATE/inventory.json ALICE_MCP_ALLOW_WRITES=1 \
ALICE_MCP_HTTP=localhost:8765 .venv/bin/alice-mcp
```

The variable is `ALICE_MCP_HTTP_TOKEN`, 32–128 URL-safe characters; generate it with
`python -c "import secrets; print(secrets.token_urlsafe(32))"`.
The endpoint is `http://HOST:8765/<token>/mcp`. Home Assistant's MCP client has no
field for a static token (only OAuth), so the URL is the credential: any other path
answers 404. Without both variables, or with a short secret, a privileged port or a
malformed address, the process refuses to start.

- **Home Assistant Assist:** add the *Model Context Protocol* integration with that
  URL, then allow its tools for the conversation agent (cogwheel → AI tools). It
  refreshes the tool list every 30 minutes.
- **Automations** cannot call MCP tools through that integration. The endpoint is
  stateless and answers one JSON POST per call, so a `rest_command` works:

  ```yaml
  rest_command:
    station_say:
      url: !secret alice_mcp_url   # http://HOST:8765/<token>/mcp
      method: POST
      headers:
        Accept: "application/json, text/event-stream"
      content_type: "application/json"
      payload: >-
        {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_station_action",
        "arguments":{"station_id":"{{ station }}","action":"speech.say",
        "parameters":{"text":{{ text | tojson }}}}}}
  ```

Limits that follow from the design:

- No approval form can reach an HTTP caller: only stations with standing
  preauthorization act, everything else returns `blocked` at once (the preview is
  consumed). Previews, live policy/trust/state checks and no-uncertain-retry are
  unchanged.
- The link is plain HTTP. Bind `localhost` when Home Assistant runs on the same host;
  bind a LAN address only on a network you trust, or put a TLS reverse proxy in
  front. Off loopback the SDK's Host-header allowlist is disabled, the secret path is
  the only guard. Anyone holding the URL has every tool of this server. Keep it in
  Home Assistant's `secrets.yaml`, never in this repository.
- Under WSL2 a LAN client reaches the port only with mirrored networking or a
  Windows port proxy; that host setup is the owner's.
- **One process.** Jobs and the wake listener live in the serving process, and only
  one process per PC may own the listener. Point OpenCode at the same URL instead of
  starting a second stdio copy; otherwise whichever starts first owns the voice.

### Every station at once

`run_station_action` with `station_id` `"all"` runs the action on every configured
station concurrently, each with its own preview and single attempt, and returns
`stations: {id: result}`. `outcome` is the common outcome or `mixed`; a station that
is offline or has no adapter for the action is `blocked` in its own entry. Never
repeat the whole set because one entry is `unknown`. An inventory alias named `all`
keeps meaning that station.

### Music and stock Alice (Mini 1)

`alice.ask` with `{"text": "включи музыку"}` hands one short phrase to stock Alice as
if the owner typed it, so Home Assistant can start music, radio or one of Alice's own
scenarios on the Mini 1. Only the send is confirmed. It needs the current
`quasar_client` build ([CONTROLS.md](CONTROLS.md#quasar-client-build)) and is not
live-accepted. Room speech cannot request it: by voice, say «Алиса, …» to the stock
assistant, which this project keeps enabled.

## Every station as a Home Assistant device

**Status 2026-12-24: runs beside the owner's Home Assistant 2026.12.3, where a Mini 1, a
Mini 3 and a Mini 3 Pro are three devices; the name has woken all three in their rooms, and all
three have answered.** An earlier Home Assistant 2026.10.4 with synthetic stations recognized
three spoken phrases word for word, the answer, an announcement and a finished timer reached the
right station, and of two stations hearing one phrase only one answered.

`satellite.py` gives every station one [Wyoming](https://github.com/OHF-Voice/wyoming)
port. It runs beside the MCP server, on the host where Home Assistant runs:

```sh
# The private file exports ALICE_HUB_COMMANDS, the webhook described below.
. /PRIVATE/hub.env
ALICE_MCP_INVENTORY=/PRIVATE/inventory.json ALICE_MCP_ALLOW_WRITES=1 \
  python -m alice_mcp.satellite --client /PRIVATE/io-channel-levels-armhf \
  --player /PRIVATE/voice-player-armhf --lights /PRIVATE/voice-lights-armhf \
  --mww /PRIVATE/mww-detect-vega \
  --recognizer http://localhost:10306/v1/audio/transcriptions \
  --judge /PRIVATE/vega.onnx \
  --ear /PRIVATE/vosk-model-small-ru --voice localhost=10200 --scribe 10710 \
  --ring /PRIVATE/timer.wav --signs /PRIVATE/turn-on.wav /PRIVATE/turn-off.wav \
  --state /PRIVATE/satellite kitchen=10701=кухня bedroom=10702=спальня
```

After the port stands the station's room, in Russian: with it people can speak
[from one room to another](#from-one-room-to-another).

`--ask-alice` and `--claude` are choices of their own ([below](#what-nobody-at-home-can-answer)),
and so are `--radio`, `--music` and `--audius` ([below](#radio-and-the-homes-own-music)), `--shows`
([below](#sounds-tales-books-and-podcasts)) and `--places` ([below](#what-is-near)).

`--client` is the microphone's helper ([IO_CHANNEL.md](IO_CHANNEL.md)) and `--player` the
loudspeaker's, built with Zig 0.15.1 and pinned as `PLAYER_SHA256` in `voice_player.py`:

```sh
zig cc -target arm-linux-gnueabihf.2.23 -std=c11 -O2 -Wall -Wextra -Werror -Wconversion \
  -Wshadow -Wstrict-prototypes -s src/alice_mcp/native/voice_player.c -ldl -lm \
  -o /PRIVATE/voice-player-armhf
```

`--lights` is for a Mini 3 and a Mini 3 Pro, which show with it
[all that stock Alice shows](#what-a-mini-3-and-a-mini-3-pro-show). It is built in the same way
from `voice_lights.c`, without `-ldl -lm`, and pinned as `LIGHTS_SHA256` in `voice_lights.py`. The
animations of the display are packed so that only Python 3.14 can read them; an older one leaves
the time there.

`--ring` is what an alarm or a timer sounds like: stock Alice's own, the same file on all three
models. It is an MP3 there, whatever its name says, and must be a mono S16 WAV here:

```sh
ssh -p 2222 root@STATION cat /system/vendor/quasar/sounds/common/timer.wav |
  ffmpeg -i - -ac 1 -c:a pcm_s16le /PRIVATE/timer.wav
```

`--signs` is what she says instead of «торшер включен» or «окей»: the two sounds with which stock
Alice confirms an order to the home, for on and for off. On a Mini 3 Pro they lie beside the one
above, on the other two in `/data/quasar/data/sounds/common`. Without them she says it in words.

```sh
for way in on off; do
  ssh -p 2222 root@STATION cat /system/vendor/quasar/sounds/common/alice-iot-sounds-turn-$way.opus |
    ffmpeg -i - -ac 1 -c:a pcm_s16le /PRIVATE/turn-$way.wav
done
```

`--doorbell` is one more such WAV file. Home Assistant rings it at a level from 1 to 10 of its own,
muted or not; the station shows no other volume and has its own back afterwards. Music pauses from
the beginning until a second after the end, and for as long the ring strikes in gold, now on one
side and now on the other. On a Mini 1 it is as bright as the bell is loud. If she is speaking, the
bell waits for two seconds at most: a few words end first, a tale is cut, and so it is for a timer
or an alarm that comes due. The command ends with the sound, or with the code 1 if there was none:

```yaml
shell_command:
  doorbell: >-
    bash -c 'exec 3<>/dev/tcp/localhost/{{ port }} &&
    echo "{\"type\":\"doorbell\",\"data\":{\"level\":{{ level }}}}" >&3 && read -t 30 -u 3 played'
```

`--voice` is the home's Wyoming speech synthesis, which answers for alarms and reminders; the last
80 short sentences are kept in memory and begin 0.2 s sooner, so restart this after a new voice.
Further services may follow the first one: each speaks only while those before it do not answer.
What such a voice easily reads wrongly is written in words for it
([`aloud.py`](../src/alice_mcp/aloud.py)): years without the word «год» («с 1995 по 2000», «умер
11 сентября 2001»), days («сегодня четверг, 31 декабря», «полнолуние будет 3 января»), halves («2,5
часа», «1,5–2 минуты»), Roman numerals in their case («решение XX съезда», «II мировая война»), «ВС
РФ» and «СБ ООН», which it takes for Sunday and Saturday, «8 км/с», «150 л. с.», «на 0,3 п. п.».
An answer of Home Assistant with one of these is spoken from here instead of by its own pipeline,
unless it is a question. It was tried with GigaEdge: it said the sentences into memory, and
GigaAM-v4 wrote down what it had heard.
`--state` is a private folder where they and timers outlive a restart. `--ear` is a small
recognizer in this process, because neither the ring nor «стоп» can wait for `--recognizer`:
[vosk-model-small-ru](https://huggingface.co/alphacep/vosk-model-small-ru) (Apache-2.0, 27 MB in
five files) in [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). The SHA-256 of its encoder is
`75653125bf3621d86a2b140ffd84a1c3b7610fc8cd49f2b6d70cf5786be0d085`.

```sh
python -m pip install -e '.[voices]'
from=https://huggingface.co/alphacep/vosk-model-small-ru/resolve/4d68c4017bcfa44e2a79581f7933339e916a35da
for file in am/encoder.int8.onnx am/decoder.onnx am/joiner.int8.onnx lang/tokens.txt \
    lang/unigram_500.vocab; do
  curl -fL --create-dirs -o "/PRIVATE/vosk-model-small-ru/$file" "$from/$file"
done
```

`--judge` may be left out. It is a larger model that was trained for her name alone, with the
encoder of GigaAM-v4 inside
([how it is made](MICRO_WAKE_WORD.md#the-judge-2026-12-26)). The process then needs 0.6 GB of
memory instead of 0.1 GB.

In Home Assistant add *Wyoming Protocol* once per port (host `localhost`), then give each
device its area: «включи свет» means the area of the station that heard it. Every device
has its own microphone switch, Assist pipeline choice and microphone gain.

The port of `--scribe` is a speech-to-text service: add it in the same way, choose it as
*Speech-to-text* of the pipeline and set *Finished speaking detection* of each device to *Relaxed*.
The satellite itself finds the end of a phrase and has its words by then, so Home Assistant gets
them without asking for them again. What another device sends there, like a phone, goes to
`--recognizer`.

- Stock Alice and her name are untouched. «Вега» is recognized on this host, and only the
  phrase after it goes to Home Assistant. The microphone is open only while Home Assistant is
  connected and the device is not muted there, and without Home Assistant while an alarm or
  timer rings, or as the next item says.
- **She goes on while something else fails.**
  - *Home Assistant* begins anew, or has crashed: once nothing answers at the address of
    `ALICE_HUB_COMMANDS` the microphone opens again, about 3 s later, unless the device was muted.
    All that this program does itself goes on, she knows the time and the date, and other questions
    go to the encyclopedia, Claude and Alice. Only a Mini 1 can still ask Alice, orders included:
    there they are typed. What is left is answered with «Умный дом сейчас не отвечает.», and
    delayed orders wait. When Home Assistant is back it takes over as if nothing had been; if
    it is there for two minutes and has not asked for this station, the microphone closes.
  - *The recognizer* does not answer: the small one of `--ear` writes down the phrase. Of 49 clear
    requests it wrote 42 word for word.
  - *The voice* does not answer: the next service of `--voice` speaks. Home Assistant does not say
    that its own voice has failed: if its answer has no sound after 1.5 s, it is said here.
  - *The internet* is away: what needs it is answered with «Нет связи с интернетом.» as soon as
    Claude cannot be reached, and Alice is not asked then. A radio station that cannot be opened is
    given up after 4 s.
- **Two steps hear the name.** A short word cannot be both rarely missed and rarely
  mistaken by a tiny detector ([MICRO_WAKE_WORD.md](MICRO_WAKE_WORD.md#вега)), so the
  detector only proposes, in other people's talk 150 to 560 times an hour. Then `--judge` hears
  the last 1.6 s, at once and 0.1, 0.3 and 0.5 s later, and once its answers add up to a yes the
  ring lights. It was never wrong in 52 h of other people's speech as it was recorded, in 1.8 h of
  music and household sounds and in 0.6 h of her own voice, and 13 times in 30 h of speech that
  came through an invented room, as from a television, where the way without it was wrong 27
  times. Nothing is lost meanwhile: the command is sent from the end of the name on, and of 480
  synthetic phrases with and without a pause after the name, in noise, too, 464 were written down
  word for word. The log has the moment (`wake`, `after_ms`, in milliseconds since the proposal),
  and of a proposal that was refused how near it came to a yes (`not confirmed`, `proof`, 1 being
  enough; less than 0.05 is only counted).
- **Whoever calls twice is believed sooner.** If something that was likely her name, with a `proof`
  of 0.1 at least, was refused and no other station has answered it, 0.2 is enough from 1.6 s to
  6 s later. In 83 h of the speech above, recorded and through a room, that was wrong not once.
  Of the synthetic names in a room that are refused, nearly all have so much.
- **In silence nobody is asked.** The detector also proposes the noise of a microphone that hears
  nothing, 12 and 26 times a minute in two silent rooms, and is then deaf for 0.7 s. Such a
  proposal waits: what begins to sound within that time is looked at as if it had been proposed
  itself, and if nothing does, there is not even a line in the log. A sound is 0.1 s that is 5 dB
  over the quietest moments of the last 6 s (`RISE` in `loudness.py`), or as loud as no microphone
  is by itself. Names whose loudest 0.1 s was 5 dB over that noise were not lost by this, 42
  synthetic ones for each of two microphones; at 2 dB most were.
- **Without `--judge`** `--ear`, told to expect the name, is asked about the last second, at once
  and every 0.1 s after that: its first yes lights the ring. But such a hint makes it take
  «телега» for the name, too, so something else must confirm it before anything is sent: a
  detector that is fifteen times as sure as it must be to propose, but not while she speaks
  herself; `--ear` without the hint; its yes to four of the seven questions with the hint; or
  `--recognizer`, any OpenAI-compatible `/v1/audio/transcriptions`, which is asked after 0.15 s,
  0.3 s and 0.9 s, the last time about the 2.2 s and the 1.4 s around that moment. If none does,
  the ring goes dark again and the music has not stopped (`light_ms` in the log is when it was
  lit). So 270 synthetic phrases woke her in 99 % close by and in 79 % with noise 5 dB below the
  voice, the judge in 97 % and 90 %; words like «телега» and «полвека» did in 12–18 % and 0–3 %.
  While `--recognizer` is down, the other three decide, and the log says so.
- **Called from another room she is missed more often.** On 2026-12-26 two stations said 47
  phrases each with the name aloud, by many synthetic voices, and the microphones of the other two,
  in two other rooms, were recorded: 17 dB softer than their owner at a usual distance, and
  without the lows. This program, on the home's own mini PC, took 71 of the 94 calls at one
  station at least; with the first detector and no judge it was 45. The same question asked of
  stock Alice and of «Вега» by 15 voices each, twice, had been answered by at least one station 22
  and 16 times of 30, before all this. How often a real voice is missed has not been measured.
- **Of several stations that hear one call only the nearest answers, as stock Alice's do.** Each
  notes how loud it was called (`loud` in the log), and one that was called softer than another
  within the same second goes dark as soon as both know the name. One that heard it louder and is
  a tenth as sure as it has to be takes the call over from one that is quite sure, for the nearest
  station is often in doubt. Home Assistant hears nothing of all this, for a phrase begins only
  0.9 s after the detector's proposal. Without this the first to propose answered, by some 20 ms,
  wherever it stood. How much softer each model hears
  the same voice (`CALLED` in `loudness.py`) comes from recordings of stations that spoke to each
  other; it is good to some 5 dB, which is enough between rooms but may choose either of two
  stations in one room. One that speaks or rings itself counts as 20 dB louder: it hears a voice
  worse meanwhile, and it is most likely the one to be silenced. None of the recorded calls of the
  last point was answered by two stations; if one were, Home Assistant refuses a second name
  within 2 s.
- **One that listens to somebody takes part in that**, though it looks for no name meanwhile. A word
  of the request like «Ольге» was her name for the station in the next room, which now leaves it to
  the one that hears the request louder. While somebody replies to her without her name or talks to
  her, that may go on for long, so there the judge looks at the same moment: only if it finds the
  name do the two agree which is nearer, and what the farther one hears after it is no reply.
- **Called but asked for nothing, it goes back to sleep after 5.2 s, as stock Alice does.** If
  nothing since the name was a fifth as loud as the name and nobody has noticed speech, the run
  is cancelled and the ring goes dark: no answer, one `nothing said` in the log. If something did
  sound, there is one more second to notice speech; a word too short for it is then sent as it is.
  «Да» or «га» alone, which a recognizer may write for the end of the name, is no request, and
  before one «да», «так», «ну» and «а» are left out: «да новость» asks for the news.
- **A phrase is over 0.6 s after its last word**, as `--ear` hears it, or 1.2 s after one that
  must go on, like «поставь таймер на». While something half as loud as the name still sounds, the
  recognizer is asked once more, and the phrase is over if it has the same words as before: music,
  a vacuum cleaner or a television do not keep her listening. It is 1.2 s, too, while there is
  something a third as loud and more than the sound of the room: many people say the last words
  more quietly, and `--ear` may miss them. In every pause of 0.25 s
  `--recognizer` writes down what was said so far, so the words are mostly known by then. It is
  asked when a word is over, and once more if that went on: `--ear` may notice only its beginning,
  and «отмени таймер» had become «отмени да». Of 104 phrases recorded beside a Mini 1 five more are
  now word for word what was said, 89, and none takes longer. Of 313
  recordings of requests by nine synthetic voices, half of them with noise 10 dB below the voice, 3
  were cut too early, two of those at half a second of silence inside, and in 5 only Home
  Assistant's own detector found the end. In a rehearsal with the real Home Assistant and recognizer
  on a busy six-core mini PC seven requests were over 0.74–0.94 s after their last sound.
  If something still sounded when the recognizer was asked, or if its words end like an unfinished
  phrase, it is asked again before the phrase is over, for 0.2–0.35 s: «включи шум дождя до
  одиннадцати» had lost its last word.
- **One short word behind the name is a request, too**, without a pause between them: «Вега, ещё»,
  «Вега, время». `--ear` gets the name with it, for alone it knows fewer such words: 98 % instead of
  90 % of them in one look. As it looks again and again, 119 of 120 such requests in ten synthetic
  voices and measured rooms are noticed now instead of 117. Behind 261 names that nothing followed
  it heard nothing.
- **A command to the station itself is carried out in the first pause**: half of those with nothing
  behind them 0.34 s after their last sound. It waits while something more is said, as in «сделай
  тише везде» or «выключи музыку через час». Without that 6 of 11 such phrases, recorded beside a
  Mini 1, had lost their end. «Стоп», «хватит» and «пауза» wait for nothing.
- **A recognizer that writes nothing is asked once more**, with the same sound, but louder and with
  silence around it. For one clear phrase in thirteen GigaAM-v4 has no words at all, depending on
  where the sound begins and ends: of 900 cuts of 100 phrases that was so with 69, and with 16 after
  the second question. For 341 sounds without speech that made up words 16 times, «да» mostly.
- **Her answer begins while the rest of it is still being made.** A small player (1 MB) waits in
  the memory of each station, and the sound goes to it as it comes: with digital silence the first
  of it was in the card 0.02–0.07 s after the satellite had it, on all three. In a rehearsal with
  the real Home Assistant, recognizer and voice seven answers began 0.46–1.17 s after the last
  word of the question. A voice that is slower than speech makes gaps: give it no more threads
  than the host has free cores. On a busy six-core one, 8 s of speech took 10 s with four threads
  and 1.3 s with two.
- **After a question of her own she listens again without the name**, for the same 5.2 s, at most
  ten times in a row. If nothing was louder than the sound of the room no recognizer is asked, for
  that might make words of it.
- **The name may be said again while Home Assistant still thinks about the last phrase.**
  Home Assistant 2026.12.3 loses the sound of a run that begins during another, so the
  satellite first ends the old one with a run that has no input. Home Assistant then notes
  one `validation-error`; without this the station waited for an answer for good.
- **Microphone: Mini 1, Mini 3 and Mini 3 Pro**; any other station is only a speaker. The
  newer two are quieter: silence is −91 and −96 dBFS there, −76 on the Mini 1, and the same
  talk came at −51 dBFS from the Mini 1, −78 from the Mini 3 and hardly at all from the
  Mini 3 Pro (their distances were not measured). With recordings, the name woke 20 times
  of 20 down to −60 dBFS, 19 at −70 and 17 at −78, and Home Assistant found the end of
  every phrase, so no gain is added.
- **While it hears a phrase, the station shows stock Alice's listening effect in cyan**
  instead of purple, from the name to the end of the phrase; there is no sound. What follows here
  about its light, speaking and thinking was measured without `--lights`, as a Mini 1 has it
  always: then a Mini 3 Pro lights only its ring. The player for the next phrase already waits on
  the station, on both Mini 3 models frozen in a dark frame, so the light came 13–29 ms after
  the request there; on Mini 1 the player confirmed after 11–26 ms. One session serves one
  phrase after another: told to end the light, the station was dark after 0.41–0.46 s
  (Mini 3) and 0.22–0.25 s (Mini 3 Pro), and the next light could come at once again after
  1.25–1.5 s on all three; a name said sooner is heard but lights late. The light takes
  `led.show` and the standing permission. One that fails is logged and never holds up the
  voice; one whose connection to its station broke while it waited is replaced within 2 s.
- **While she speaks, it shows stock Alice's speaking effect in cyan**, from the first sound to
  the last. This light waits on the station beside the other one: with digital silence it came
  22–33 ms after the player began on both Mini 3 models (on Mini 1 the player confirmed after
  11–13 ms), and her name took the ring at once.
- **In between it shows stock Alice's thinking effect in cyan**, from the end of the phrase to the
  first sound of the answer. On all three stations it took the ring from the light of listening
  0.06–0.21 s after the order, and that of speaking took it over; the third waiting player costs
  about 3 MB of memory. A command that needs no answer, like «громче», shows none.
- One reader gets a station's audio: do not run the `voice` listener on the same station.
- **«Вега» interrupts her own speech.** The confirmed name ends the answer or announcement
  that plays, drops those that wait, and holds a ring back while somebody talks. With digital
  silence the player had closed the card 10–39 ms after the order on all three stations. A Mini 1
  takes her voice out of what its microphone hears, so there the name is heard as in silence.
- **While she speaks or rings, «стоп», «хватит», «замолчи» and «пауза» need no name**, and while
  she speaks «тише» and «громче» need none either, as with stock Alice. Two listen: Quasar's own
  quick words, which the player reads from Quasar's log, and `--ear`, which is asked
  eight times a second about the last 1.2 s of sound. Quasar changes the volume by itself, and
  then it is not changed again; its «хватит» would end only its own sound, so the player ends
  hers. If she speaks at a level of her own, that one moves at once, and the station is told it
  0.5 s later: on the Mini 3 Pro its own step came 0.18 s after the word, and a level told before
  that was one step off in the end. Quasar was seen to hear such words over her voice on the
  Mini 1 and the Mini 3 Pro, on the Mini 3 not yet.
- **She falls silent when the word ends.** In a rehearsal on a six-core mini PC that other work
  kept fully busy, one look of `--ear` took 44–54 ms, 90 % of them at most 75 ms. Of 60 «стоп»
  and «хватит» of real people, from recordings of Golos and SOVA, this program heard 59, half of
  them 0.1 s and 0.3 s before their end; with noise 10 dB below the voice 55; over her own voice
  in a room 43, 35 and 15, when it was 10, 5 and 0 dB below; over the sound of an alarm, which
  pauses four times in nine seconds, 59, 60, 60 and 59, when that was 10, 5, 0 and −5 dB below.
  The home's recognizer, which listened for them before, took 1.2–1.8 s. The words of her own
  answer do not count, and one that begins or ends like them, as «хватит» does like «хватка», must
  be heard for 0.2 s. So must one before her own words: with its beginning cut off «Звонок из
  кабинета» had been «стоп из кабинета», which refused the call. None counts that is no louder than
  the noise of the microphone. So of 34 minutes of her voice, full of such words, one answer ended
  itself («сто подарков»), and 13 minutes of the alarm never did; in 44 minutes of other people's
  speech it heard 14 such words, and 12 of them had been said. A Mini 1's microphone still hears
  nothing of her voice, but the ring of a timer, at −48 dBFS. Beside such a ring «хватит» ended it
  each time it was said aloud, and «стоп» 3 of 8 times at the first try.
- **While something rings the home's recognizer listens, too**, about once a second to the last two.
  Said aloud in ten synthetic voices and three degrees of loudness while a Mini 1 rang, «хватит» was
  heard 30 times of 30 by the small one, but «стоп» only 18 times; the two together heard 58 of the
  60 words, and none where nobody had spoken in three minutes. With all of it running «хватит» ended
  the ring each time, and one «стоп» was enough only 3 times of 8: say «хватит».
- **She is as loud as stock Alice at the same level**: a voice whose usual sentence peaks at
  20,000 of 32,767 is sent at 26,000, then −19 LUFS like the phrases of Alice that lie on the
  station. That was compared in files, not by ear. On a Mini 1 the volume is not a part of the
  card: every program turns itself down, and so does the player, by the same rule. The station's
  own sound library made a sound at level 3 28 dB softer than full. `speech.say` does not, so
  there every sound of it is as loud as Alice at level 10, and there is none while Quasar has the
  card, for minutes after Alice spoke.
- **She answers louder in a loud room and softer in a quiet one, as stock Alice does** with her
  «адаптивная громкость». `loudness.py` has the rules from the stations' own settings, and they
  give what the logs of a Mini 3 and a Mini 3 Pro show for Alice: a Mini 1 at level 10 in a quiet
  room answers at 7, a Mini 3 at level 3 with a loud television at 5. The noise is what the
  microphone hears in the quietest moments of the last 6 s. Only the mixer changes, from her first
  sound to her last, without a click or a number, and what somebody else has set meanwhile stays;
  on a Mini 1 only her own voice does.
  For five minutes after somebody set the volume she keeps to it. «Тише» and «громче» while she
  speaks count from what is heard, and that is then the station's level. Seen with digital silence
  on all three: the mixer had the wanted value while she sounded and the old one after that. Its
  limit between «quiet» and «loud» on the Mini 3 Pro is taken from the Mini 3, for its settings do
  not name one.
- **Music makes way for her**, from her name until 0.6 s after her answer or a ring. On a Mini 1
  everything else becomes 20 dB softer. On a Mini 3 and a Mini 3 Pro the volume is that of the
  amplifier, so she would be softer, too: there Home Assistant pauses what plays, through the
  webhook below, and lets it go on only if it has paused for her. After «пауза» or «стоп» it stays
  paused, and when Alice has been asked for other music it does not come back. Seen on a Mini 3
  whose volume was held at 0 meanwhile: the music paused 9–13 ms after the order and began again 0.6
  s after the other one; neither did anything when nothing had played. On a Mini 1 the volume was
  back at once when the program had ended or its connection was cut. How far stock Alice turns her
  own music down was not measured, and nobody has listened to this yet.
- **Never kill a program that plays on a station.** All programs share one channel there (dmix),
  so she can speak while something else sounds, and what a killed one leaves behind mutes the next
  sound, stock Alice's too: seen on a real Mini 3 Pro for half an hour, and repeated with digital
  silence on both Mini 3 models. This player always closes the card itself, and starts a channel
  that somebody else has left like that.
- In Home Assistant it is a voice device and no media player: Wyoming has no music playback.
  [Radio and music](#radio-and-the-homes-own-music) are only asked for by voice.
- Wyoming has no password. Whoever reaches a port can listen to that microphone after the
  name is said and play sound, so the default address is `localhost`.

### What «Вега» does without the internet

A stock station changes its volume, controls playback and rings its alarms offline. After
«Вега» the satellite does the same by itself and cancels Home Assistant's run before that has
heard the words. Only a whole phrase counts: «сделай телевизор погромче» and everything else stays
Home Assistant's.

| Say | Mini 1 | Mini 3 and Mini 3 Pro |
|---|---|---|
| «громче», «тише» (while she speaks without the name), «громче на два», «тише на 30 %», «громкость пять», «громкость 50 %», «на максимум», «выключи звук», «включи звук» | typed to Quasar by the private [`quasar_client`](CONTROLS.md#quasar-client-build) | Alice's own orders for the volume through the webhook below; without Home Assistant presses of the touch keys, half a level each |
| «какая громкость», «на какой ты громкости» | the satellite says the station's level, of ten | the same |
| «пауза», «стоп», «продолжи», «дальше», «назад», «включи блютуз», «выключи блютуз», «лайк», «дизлайк» | typed to Quasar | the webhook below |
| «поставь таймер на пиццу на десять минут», «поставь таймеры на пять и на десять минут», «два таймера на пять минут», «таймер до восьми вечера», «засеки три минуты», «поставь таймер на час и предупреди за пять минут до конца» (that is two of them), «сколько осталось», «когда будет готова пицца», «какие таймеры установлены», «поставь первый таймер на паузу», «продолжи таймер», «добавь к таймеру пять минут», «выключи второй таймер», «отмени пиццу» | the satellite's own | the same |
| «поставь будильник на семь утра», «разбуди меня по будням в восемь», «… каждый день в семь, а по выходным в девять», «… до пятницы в семь», «три будильника с семи каждые десять минут», «у меня самолёт в девять, разбуди за три часа», «… на 25 октября 19:00», «… через двадцать минут», «сколько осталось до будильника», «громкость будильника на пять», «перенеси будильник с семи на восемь», «… по будням на полчаса раньше», «… на воскресенье», «отмени будильники на семь и на восемь», «отмени вечерний будильник», «разбуди меня завтра как обычно» (as the last one was), «не буди меня до понедельника», «отмени все будильники, кроме первого»; while it rings «ещё пять минуточек», «дай поспать», «переведи будильник на десять» | the satellite's own | the same |
| «напомни завтра в девять утра позвонить маме», «напоминай каждый понедельник вечером вынести мусор», «напоминай каждые два часа пить воду», «напоминай неделю в девять утра пить антибиотик», «надо купить хлеб, напомни вечером», «напомни за час до поезда в девять», «у меня врач в пять, напомни за полчаса», «больше не напоминай про воду», «не напоминай завтра про таблетки», «какие у меня напоминания», «перенеси напоминание про маму на пятницу», «… на час позже», «удали напоминание позвонить маме», «перенеси звонок в банк на три», «отмени напоминание на завтра»; when she has just reminded «отложи на десять минут», «напомни ещё раз через час» | the satellite's own | the same |
| «выключи свет через пятнадцать минут», «выключи всё через два часа» (this program's own music, too), «включи ночник на полчаса», «включи свет до одиннадцати», «включи ночник до утра», «открой шторы завтра в восемь утра», «какие отложенные команды», «отмени отложенную команду» | the satellite waits, Home Assistant switches | the same |
| «включи лава-лампу», «сделай свечу темнее», «режим ночник», «выключи лава-лампу» | the satellite's own light [on the ring](#lava-lamp-candle-and-night-light), if it has a player for music | the same with `--lights`, and there «погаси экран», «включи экран» |
| several of all these in one phrase: «запусти пылесос и включи музыку», «выключи свет и телевизор», «погода, новости и курс доллара», «который час, какая погода и какие новости», «поставь таймер на пять минут и скажи погоду и новости», «разбуди меня в семь и включи свет» or «… и включи радио» (that is at seven, too) | one after the other | the same |
| «повтори», «что ты сказала», «я не расслышала» | the satellite says its last answer again, for ten minutes | the same |
| «сколько будет семью восемь», «двадцать процентов от трёх тысяч», «корень из ста сорока четырёх»; «сколько сантиметров в пяти дюймах», «сто градусов по Фаренгейту это сколько по Цельсию»; «сколько дней до Нового года», «сколько осталось до восьми», «какой день недели будет 8 марта» | the satellite reckons | the same |
| «когда крещение», «когда начинается масленица», «сколько дней до троицы» and some 30 more feasts; «год какого животного наступает», «этот год високосный», «во сколько бой курантов» (at Moscow's midnight, by the clock here) | the satellite knows, with the eastern years until 2037 | the same |
| «какая сейчас луна», «луна растёт или убывает», «какая луна на Новый год», «когда полнолуние», «сколько дней до новолуния» | the satellite reckons, to six minutes (compared with [NASA's table](https://eclipse.gsfc.nasa.gov/phase/phase2001gmt.html) of the 1,237 phases from 2001 to 2025) | the same |
| «запомни, что ключи от гаража в синей коробке», «где ключи от гаража», «забудь про ключи» | the satellite's own [notes](#what-she-is-to-remember) | the same |
| «где ближайшая аптека», «какая аптека сейчас работает», «какие кафе рядом» | the satellite's own, from a [file about the city](#what-is-near) | the same |
| «какая температура в комнате», «какая здесь влажность», «сколько углекислого газа», «душно ли в комнате» | Home Assistant's thermometers | on a Mini 3 Pro its [climate module](#climate-module-and-ring-on-the-mini-3-pro), read in the station's own log; without one as on a Mini 1 |

- **The volume changes as with stock Alice: one jump, one number, one click**, because Quasar gets
  the same order that Alice gives it. Seen on one unit of each model, asked from this program and
  not by voice: the level changed 5–10 ms after the order on both Mini 3 models, and the order
  left Home Assistant 3–31 ms after it was asked. On the Mini 1 «громче» and «тише» need no
  internet, and a jump of more than one level took 0.5 s through Alice's cloud, as when she is
  asked herself; without the cloud it goes there level by level.
- A level is 0–10 and never above the station's `max_volume`, which is 30 (level 3) if the private
  inventory does not say otherwise. Alice does not know that ceiling, so a Mini 3 with one below
  100 gets presses of its keys instead of her orders.
- **A command of the station is carried out when `--ear` has heard nothing else for 0.45 s**, like
  «громкость пять» or «дальше»; it does not wait for `--recognizer`, which takes up to 3 s on a
  busy host. Of 405 recordings of 27 such commands by fifteen synthetic voices close by, 325 were
  carried out that way, half of them within 0.38 s of their end, and with noise 10 dB below the
  voice 198; one was taken for another («играй дальше» for «дальше»). Of 570 recordings of 19
  other requests, like «громкость телевизора пять», 2 were taken for one. `--ear` mixes up
  «включи» and «выключи», so commands with these, and those that it has not understood, wait for
  `--recognizer`, which is asked 0.25 s after the last word: 0.5 s after the last sound in a
  rehearsal. Anything else waits for the end of the phrase.
- **If `--recognizer` runs on the ONNX Runtime beside other programs, forbid its threads to spin**
  while they wait (session option `session.intra_op.allow_spinning` = `0`). On a six-core mini PC a
  phrase of 1.2–2.3 s then took 0.16 s instead of 0.21 s, and the slowest tenth 0.22 s instead of
  0.37 s, with the same words.
- **An order reaches a station over a connection that stays open** for 15 minutes after the last
  one: 0.04–0.08 s instead of the 0.3 s that a new one takes, on all three. Her name opens it.
- **«Вега, стоп», «хватит», «замолчи» and «пауза» do not wait for `--recognizer`**, not even to
  confirm the name: they are carried out when `--ear` has heard nothing but the name and such a
  word for 0.3 s. Of 180 recordings by fifteen synthetic voices, half of them close by and half
  with noise 10 dB below the voice, 147 were obeyed that way, half of them within 0.05–0.3 s of
  their end; the others wait as before. Of 360 recordings of twelve other commands, among them
  «стоп таймер» and «таймер на сто пятьдесят секунд», 15 were taken for one: eight «хватит ли на
  сегодня молока», five «пауза пять минут» and two others.
- **So are «громче», «потише» and «сделай погромче», after 0.5 s without another word**, however
  long the pause after the name was: of 180 such recordings 159, half of them within 0.4 s of
  their end. None of 150 others, like «тише телевизор» and «сделай свет потише», was taken for one.
- **An alarm rings as stock Alice's does**: her sound, her green light, from level 1 up by half a
  level every ten seconds to 7 after two minutes, whatever level is set. A timer rings at level 7,
  or at the station's own if that is higher. Neither changes that level, so nothing has to be put
  back. The light and the ear for «стоп» are ready 15 s before; the ring begins at once. It ends
  after ten minutes. «Стоп» or «хватит» ends it in the middle of its sound, without the name and
  while Home Assistant is away too; on a device that is muted in Home Assistant nobody hears that.
  What came due while the program was down still rings if it is less than an hour late. An alarm
  comes once, every day or on chosen days of the week. «Дай поспать» is ten more minutes. Not heard
  by a person yet.
- **She asks for what is missing**, «На сколько поставить таймер?», «Какой из них?», «Когда
  напомнить?», and the reply ends the phrase; no reply or «не надо» changes nothing. «Восемь» is
  enough for an hour, and the reply may repeat the verb, «отмени первое», «напомни завтра утром».
  With her name a whole request is none: «Вега, который час?» is answered in place of it, and what
  she has asked about stays undone. What is told before the request counts: of «мне надо завтра в
  десять позвонить в банк, напомни» the hour is known, of «у меня завтра в десять врач, напомни»
  she asks when, and «за час», «в девять» or «вечером» is before the doctor.
- An alarm may play [radio, music or a sound](#radio-and-the-homes-own-music) instead of its ring.
  Without `--radio`, `--music` and `--shows` that is the station's own Alice's, and so is, unless
  this program's own music plays, the timer that ends it, «выключи музыку через час»: with
  [`--ask-alice`](#what-nobody-at-home-can-answer) she gets these words, and the question about
  timers, alarms or reminders if none stands here.
- **What is to be switched later waits here like a reminder**, and goes to Home Assistant at that
  time as if it had been said then, but nothing is spoken. First Home Assistant is asked whether it
  has such a thing ([`vega_devices.yaml`](../integrations/home-assistant/custom_sentences/ru/vega_devices.yaml));
  if not, the station's own Alice gets the whole phrase, as anything else with «через … минут» that
  is no timer: Home Assistant says yes to any words before «через десять минут» and forgets those
  that it does not understand. As with her, music and the like cannot wait. If Home Assistant is
  away at that time, it is asked again for an hour.
- **An order to the home that is carried out is confirmed by a sound** (`--signs`), whether Home
  Assistant did it or stock Alice was asked, who often confirms it without a word herself: hers,
  instead of «есть», «выполнено» and «окей». Whatever tells more is said, above all why something
  was not done. An order that was whispered is carried out without any sound.
- **A whisper is answered in a whisper**, some 8 dB softer, as by stock Alice. She whispers if no
  pitch is found even in the loud moments of a phrase: so with 120 of 120 whispers in a quiet
  room, made from synthetic voices, and with 2 of 9842 recordings of ordinary speech. Beside a
  humming fan she mostly answers aloud, and while her own music plays always: in it 5 of 96 phrases
  were taken for a whisper though they were none. The recognizer read her whisper without a mistake;
  no person has heard it yet. Reminders, rings and announcements are never whispered.
- **Two or more requests in one phrase** are cut at «и», «потом» or «затем» if each part begins like
  a request, or if one verb is for two things or places. Short questions need no verb, «погода и
  новости», and a plain order no «и» before the next one, «выключи свет выключи музыку». «Включи
  свет на кухне и выключи его через час» is two, too, as are «сделай свет ярче, а музыку потише» and
  «включи на кухне радио, а в зале джаз»; «выключи свет, музыку и чайник» are three. Each has its
  own time: «выключи свет и в семь утра включи радио» puts the light out at once. What belongs
  together stays so: «напиши Саше, что я занята и ужин готов», «найди список и удали его». The parts
  are done in turn, but what only Alice can do comes last, for that takes longest; if that is all,
  she gets the phrase as it was said. Two were rehearsed with the real Home Assistant, recognizer
  and voice; none of this was said by a person.
- «Включи ночник до утра» is two requests, too: now, and the other way round at that time. «До
  утра» is nine o'clock, «до обеда» one, «до вечера» seven, «до ночи» eleven.
- **A reminder is spoken on the station where it was asked for**, one «в спальне» there, and what
  everybody is to hear, «напомни всем в семь, что ужин» or «напомни везде …», on all of them, where
  it is moved and deleted together, too. In a room that is [not to be
  disturbed](#not-to-be-disturbed) that one waits. The words about the time may stand anywhere:
  «через полчаса», «в пятницу в десять», «тридцать первого декабря», «каждый месяц пятого числа».
  Without a part of the day it is the next such hour, on another day one between seven in the
  morning and six in the evening, and only a day means nine o'clock; going to bed and supper are in
  the evening, «в девять, что пора спать». «За час до …» needs the hour of that event, «за день до
  …» only its day, and who has to be somewhere by then may say so: «мне завтра к восьми, разбуди за
  час». The answer says which time was understood. Who corrects themselves in the middle means the
  last one, «в семь, нет, в восемь». A station that is off at that moment is tried again until it
  has spoken, so a reminder comes late rather than never; one that sounds without a confirmed end is
  repeated twice. It is spoken at level 7 or at the station's own if that is higher, as stock
  Alice's settings have it. In a rehearsal with the real recognizer and voice one was set, listed
  and spoken in its minute, and on a Mini 1 some were heard aloud. «Каждый час», «раз в два часа»
  and all that comes more often than every three hours rests from 23 to 9, and she says so; «каждые
  шесть часов» comes at night, too. It may have hours and days: «каждый час по будням с девяти до
  шести», «в рабочее время». «Каждую вторую пятницу» and «каждые две недели по пятницам» begin on
  the next one. «Напоминай в девять» without a day is every day.
- **What comes again, a reminder or an alarm, may begin later and come to an end:** «каждый день в
  девять пить таблетки со следующей недели», «… до десятого января», «неделю», «пять дней подряд».
  The last day counts, and she says it: «каждый день до десятого января включительно». It may leave
  days out, «кроме воскресенья», «но не по выходным», or have another hour on them, «каждый день в
  семь, а по выходным в девять». «Не буди меня до понедельника», «не напоминай про таблетки на
  выходных» and «перенеси завтрашний будильник на девять» are for these days only; it goes on behind
  them. «Не буди меня до десяти» cancels the alarms before that hour. «Раз в полгода» begins after
  that time and not tomorrow. Several times or days in a row are as many reminders: «в девять утра и
  в девять вечера», «через час и через два», «утром и вечером», «в субботу и воскресенье»; the same
  holds for alarms, «по будням в семь, а по выходным в десять». A day behind them is that of each,
  «в семь и в восемь по будням». So are two things with a time each: «завтра в девять позвонить маме
  и в десять папе». Only «три раза в день» makes her ask when.
- **An alarm or a reminder that is moved keeps what was not said**: «на воскресенье» its hour, «на
  восемь» and «на вечер» its day, and that hour of the two that is nearer to the old one. «На час
  раньше» and «на полчаса» go from its own time. «В конце месяца» is its last day, «в начале недели»
  a Monday, and she says the date. Days, an end and «на час позже» are for all that was set by one
  phrase, «напоминай в девять утра и в девять вечера …» – «только неделю». A day of one that comes
  again, «перенеси завтрашний будильник на девять» or «субботний», changes only that day. If several
  may be meant she lists them and asks which one.
- **«Начни обратный отсчёт до Нового года»**, there or «во всех комнатах», is kept like a reminder:
  she counts the last ten seconds of the year by the clock of the computer, one number in each, and
  at midnight she wishes well in the light of the doorbell. Without «до Нового года» she counts at
  once: «Внимание!» gives her the time to make the numbers. «Отмени обратный отсчёт» takes it back.
  A station that cannot be reached at midnight catches up within a minute and is silent later on.
  Heard: the count for now, on three stations within 0.07 s of each other; no midnight yet.
- Likes need Yandex's cloud, as on a stock station. So does the webhook's way after Home
  Assistant restarts, until its Yandex integration has fetched the station's token once.
- Rehearsed on 2026-12-23 with recordings, the real Home Assistant, recognizer, detector and
  voice, but stubs instead of the stations: a level, a step, mute and unmute, an alarm set,
  asked for and cancelled, and a 20-second timer that rang and ended on «хватит» without the
  name. Not tried: any of these words by a person in the room, during music or Bluetooth
  playback, or with the internet cut off.

Both newer stations take the volume and the playback words through the
[Yandex Station](https://github.com/AlexxIT/YandexStation) integration of Home Assistant, over
the home network. `ALICE_HUB_COMMANDS` is the address of this automation's webhook,
`http://localhost:8123/api/webhook/<id>`. Keep that id private, for whoever knows it can give
these stations any command.

```yaml
automation:
  - mode: parallel
    triggers:
      - trigger: webhook
        webhook_id: !secret alice_commands
        allowed_methods: [POST]
        local_only: true
    variables:
      player: "{{ {'bedroom': 'media_player.example'}[trigger.json.station] }}"  # Every station.
    conditions:
      - >-
        {{ trigger.json.action in ['yandex_station.send_command', 'media_player.play_media',
                                   'media_player.media_pause', 'media_player.media_play'] }}
      # Music pauses only if it plays, and goes on only if it has paused for her.
      - >-
        {{ trigger.json.state is not defined or is_state(player, trigger.json.state)
           and now().timestamp() - states[player].last_changed.timestamp()
               < trigger.json.within | default(1e9) }}
    actions:
      - action: "{{ trigger.json.action }}"
        target:
          entity_id: "{{ player }}"
        data: "{{ trigger.json.data }}"
```

Other voice devices have Home Assistant's timers. Its built-in Russian sentences miss «таймер на
час» and «сколько осталось»; they are in
[`vega_timers.yaml`](../integrations/home-assistant/custom_sentences/ru/vega_timers.yaml).

### What a Mini 3 and a Mini 3 Pro show

With `--lights` «Вега» shows there what stock Alice shows, at the same moments and for as long. What
that is was recorded on one station of each model on 2026-12-25 and 2026-12-26 from the interfaces of
the lights themselves, while Alice was asked with the volume at zero. The program that repeats it
has run on both in the same way, and what it drew there came within 0.07 s of what she draws.

| She | Ring | Button of a Mini 3 Pro | Display of a Mini 3 | Display of a Mini 3 Pro |
|---|---|---|---|---|
| listens | `alice_listening` | the same | `alice_listening` | the time |
| has heard nothing | dark; a Mini 3 Pro first `alice_listening_out`, 0.4 s | the same | dark for 0.54 s, then the time | the time |
| thinks | `alice_thinking`; a Mini 3 Pro is dark before that | the same at once | dark for 1 s, then `alice_thinking` | the time |
| speaks | `alice_speaking`; a Mini 3 Pro as bright as her voice is loud | `alice_speaking` | `alice_speaking` | the time |
| rings | `timer`, green | dark | `ringing` | `ringing` |
| rings for somebody at the door | gold, by turns on one side and on the other: a light of this program | the same | the time | the time |

- After her answer the display of a Mini 3 is dark for 0.54 s, too, before the time comes back; a
  countdown is there at once. So it is on both when a countdown is cancelled or paused.
- These are the station's own files, read there when the satellite starts and kept only in memory:
  purple becomes cyan and as bright as it was, everything else keeps its colour. The display is as
  bright as Quasar has made the time for the light in the room.
- **Weather:** the temperature comes in from the right and leaves to the left, of a whole day the
  highest one. A Mini 3 Pro shows the sky on its ring while she speaks, if Quasar has shown that sky
  once: clear, cloudy and rain are files of Yandex's server that it keeps. There the temperature
  goes with the end of her answer. The weather of a whole week is only told.
- **The air in the room**, on a Mini 3 Pro: the temperature or the humidity that its own module
  measures comes and goes in the same way, only faster, and is gone after 3.1 s.
- **Timers and alarms:** the time of a new alarm, or how long a new timer of an hour or more is, comes
  and goes in the same way, and the dot beside the time blinks twice and stays as long as one of them
  stands. In its last hour a timer counts down on the display to 00:00. In the last ten minutes the
  ring of a Mini 3 Pro shows in green how much of the whole timer is left. A paused one shows
  nothing.
- **Eyes:** «ты супер», «молодец», «я тебя люблю» and the like make her shy; to «покажи глазки» and
  «подмигни» she winks, glances around or looks happy, as it comes. She says a few words to that
  herself; elsewhere such phrases go to Home Assistant and Alice.
- **Faces with a mouth**, which stock Alice does not have: «улыбнись», «посмейся», «погрусти» (with
  a tear), «разозлись», «удивись», «покажи сонную мордочку», «сделай весёлое лицо», «покажи, как ты
  злишься», or just any of them for «покажи мордочку». They come by themselves with her own words,
  too: she laughs with a joke, smiles at «С Новым годом!» and at a right answer in a game, falls
  asleep with «Спокойной ночи», is sad about «Не получилось …», and wakes up with «Доброе утро»:
  these eyes are the ones that the station itself shows when it starts.
- A new volume is shown by Quasar, for which all this makes way until the time is there again: 1.9 s
  on a Mini 3 Pro, 2.2 s on a Mini 3. It has one colour on the whole ring, never blue, and stands
  still; a picture of the sun or the light of music does not, and nothing makes way for that.
- **[Radio, streamed songs and the home's own music](#radio-and-the-homes-own-music)** have the
  lights of hers. On both each digit of the display is a bar, from the lowest tones on the left to
  the highest, as high as they are loud; with stock Alice only a Mini 3 has them, and a Mini 3 Pro
  keeps the time. There three soft lights wander on the ring as well, as bright as the music is
  loud, orange and red by turns: only purple becomes cyan. Pause, going on, the next song and the
  last one have her signs, 0.4 to 2.2 s long. What stock Alice shows of a press of the button,
  though she has nothing to play, is hidden for 4 s. The player itself tells the program that draws
  how loud the music is that sounds at this moment, on the station, 25 times a second.
- What Alice draws on the ring or the button while «Вега» shows something, as when she answers
  [there unheard](#what-nobody-at-home-can-answer), is drawn over before the LEDs have it: of a
  whole answer 1–7 ms of her light were left on both stations, once 23 ms. While she is asked and
  for 2 s after that her own drawings are cyan, too, like the pulse of a Mini 3 Pro after «стоп».
  On the display they stay until she puts the time back, a countdown of «Вега» or not.
- A Mini 1 has no such memory, and Alice's light and that of «Вега» take turns there. So the one of
  «Вега» is written every 5 ms and not every 20: Alice's was seen for 15 % of the 0.7–1.2 s that she
  draws, instead of 60–90 %. That costs 4 % of one processor.
- **The LEDs of the ring and the button get what is in their framebuffer with `FBIOPAN_DISPLAY`.**
  To write to the file or to read it sends what was there *before*, so a light that is put out in
  that way stays on until somebody draws again. Quasar has that memory mapped, and nothing tells
  when it draws there.
- One small program in the station's memory draws all this, beside Quasar and not through `led_util`.
  It ends with its connection or 15 s after the host's last word, and then leaves the lights dark and
  the time on the display. It needs `led.show`, `display.show` and the standing permission.
- Not measured: how long the ring of a Mini 3 Pro stays dark before she thinks, which needs a
  voice, and what it does with a weather file that ends before she does (here it begins again).

### Lava lamp, candle and night light

Stock Alice has such [light modes](https://alice.yandex.ru/support/ru/station/skills/light-modes) on
a Mini 3 Pro, but not on a Mini 3 or a Mini 1. «Вега» draws her own on the rings of all three: with
`--lights` on a Mini 3 and a Mini 3 Pro, and on a Mini 1 with the player that
[`--radio`, `--music`, `--audius`](#radio-and-the-homes-own-music) or `--shows` bring.

| Say | What happens |
|---|---|
| «включи лава-лампу» | clouds of close colours flow through each other, and all of them wander from coral and gold to teal and blue and back |
| «включи свечу», «зажги свечу», «режим свеча» | the lamps in that room, if they can look like a candle; if there are none, or none answers, a warm flame on the ring that leans, wavers and flutters. «… на колонке» is always the ring |
| «режим ночник», «включи ночник на колонке» | an even, dim, cool white |
| «включи гирлянду», «включи новогоднюю подсветку» | red, gold, green and blue lamps that glow up and fade, if nothing at home has that name |
| «сделай свечу ярче», «лава-лампу потемнее», «сделай ночник на колонке синим», «включи красную лава-лампу» | it goes on in that way; if it was off it begins so |
| «включи лава-лампу на полчаса», «выключи лава-лампу через час» | it ends by itself |
| «выключи лава-лампу», «выключи режим свеча», «погаси колонку», «хватит» | it goes out softly |
| «погаси экран», «выключи часы», and «включи экран», «покажи часы» | a Mini 3 and a Mini 3 Pro do not show the time, or do again |

With «в спальне» all of this is for the station there.

- **Only what names a mode or the station is meant.** «Включи ночник» and «включи свечи» stay Home
  Assistant's, whatever is on here, for a lamp may be called so.
- **A mode is the background.** Everything that is described [above](#what-a-mini-3-and-a-mini-3-pro-show)
  is drawn over it as before: what she does, timers, the light of music, a new volume and all that
  Alice draws. Then it comes back softly, within 1.5 s.
  «Хватит» ends what rings, a game or her own music first, and only then a mode; «стоп» is for what
  Alice plays. Nothing begins by itself, at night or after a restart of the satellite.
- **The colours** are those that the home's lamps know. They are mixed in
  [OKLCH](https://bottosson.github.io/posts/oklab/), so nothing between two of them is grey, and none
  is purple, which is Alice's, unless somebody asks for that. There are eight steps of brightness,
  each a fifth more to the eye; the lava lamp and the candle have only the upper five, for to move
  softly takes enough levels. No lamp is ever quite dark: beside a dim light a change between 0 and
  1 would be seen.
- **It is drawn once**, when somebody asks for it and each time a bit differently: ten minutes of a
  lava lamp, two of a candle, which begin again without a seam. The station's own program goes from
  each frame to the next, 25 times a second and on a Mini 1 20 times. That took 0.4 to 0.7 % of one
  core of a Mini 3 and a Mini 3 Pro.
- **A dark display** still shows what is drawn there: the temperature, a new volume, what rings.
  Quasar writes every new minute, which is seen for some milliseconds. Stock Alice has a «выключи
  часы» of her own, of which this program knows nothing.
- **It never outlives the satellite.** When the connection ends the ring goes dark and the time is
  back; if the network fails silently, 15 s after the host's last word and on a Mini 1 after up to
  120 s. With a new connection the mode is there again.
- On a Mini 1 nobody can read what the ring shows. After a new volume the mode waits for 2 s; if
  Quasar draws there without a reason that this program knows, that is drawn over within 0.05 s. So a
  mode hides the red light of switched off microphones for as long as it is on.
- Not there: «выключи всё» does not end a mode.
- All of this was on the rings of the three models and on the display as it was drawn, for 0.7 % of
  one core on a Mini 1, too. The string of lights was asked for aloud: in one colour, off, and on all
  three at once. How the colours look there nobody has seen yet.

### Radio and the home's own music

`--radio RU,RS`, `--audius` for streamed songs and `--music /PRIVATE/music` play without Yandex and
without an account. They need `python -m pip install -e '.[music]'`: [PyAV](https://github.com/PyAV-Org/PyAV) brings the
libraries of ffmpeg.

| Say | What happens |
|---|---|
| «включи радио», «включи радио Маяк», «поставь Ретро ФМ» | the last station, at first «Европа плюс», or the one of that name |
| «включи музыку», «включи джаз», «поставь что-нибудь спокойное», «музыку для тренировки», «… для гостей», «… под ужин» | with `--audius` streamed songs of that kind, or of the usual ones, in any order. What it does not have, as «классику» or «детскую музыку», is played from the home's files or by the most heard station of that kind |
| «включи джазовое радио», «русский рок», «новогодние песни» | the most heard station of that kind; «дальше» leads to the next of them |
| «другое радио», «следующая станция», «какие радиостанции ты знаешь» | she says the new one's name, or some of the most heard |
| «включи мою музыку», «включи группу Кино», «включи песню Группа крови», «включи альбом …» | the home's own files: all of them, somebody's, a song and then others of the same people, an album from its beginning. Of all of them, or of a kind, every kind and artist comes in turn, however many pieces one has. Without files a name is Alice's |
| «пауза», «стоп», «продолжи», «дальше», «назад», «сначала», «что сейчас играет» | meant for what was played last, be it this or Alice's |
| «выключи», «выключи джаз», «останови Маяк», «выключи джаз через час» | that ends, if it is what plays here now |
| «перемотай на пять минут вперёд», «назад на минуту», «отмотай немного» | in a file, a tale or a podcast; without a length it is half a minute |
| «выключи радио через час», «включи радио на полчаса», «включи джаз до одиннадцати», «поставь таймер сна», «играй ещё полчаса», «выключись в одиннадцать», «продли таймер сна на десять минут», «когда ты выключишься», «отмени таймер сна» | it ends by itself, softer and softer over the last minute |
| «включи радио везде», «музыку везде», «включи джаз на всех колонках», «дальше везде» | all stations play the same at the same moment |
| «разбуди меня в семь под радио Маяк», «поставь будильник на семь тридцать по будням с джазом», «… с шумом моря», «… под музыку» | that alarm plays this instead of its ring |
| «поставь на будильник радио Маяк», «какая музыка на будильнике», «верни обычный будильник» | the alarms that stand, or if none does the next ones; right after one was set «под радио Маяк» is for that one only |
| «оставь радио», «пусть играет», while an alarm plays it | it goes on after the alarm, as loud as it was |

- **The stations are those of [radio-browser.info](https://www.radio-browser.info)**, a list that
  anybody may use and add to: up to 1000 of each country, the most heard first, fetched once a
  week. Names are looked up here, by their sound, for the recognizer writes «монте карло», «d fm»
  or «radio energy». Nobody but the station itself learns that somebody listens. One that is not
  in the list is Alice's as before.
- **The streamed songs are those of [Audius](https://audius.co)**, a catalogue that is open to
  everybody, mostly in English and from musicians who are not on the radio. For each of 25 kinds
  (`KINDS` in `audius.py`) the most heard are fetched once a week, 26 MB for about 4,000 songs, and
  kept here: so she begins at once, and Audius learns which songs are played, but not what was said.
  Its charts are full of what programs upload, so only musicians whom others follow are taken, and
  no recording of an hour. A song is fetched whole, which takes about a second, and the next one
  while it plays, so there is no pause between them and «дальше» need not wait. One that does not
  open is passed over. If nothing opens, or the internet is not there at all, the files or a station
  go on with the same kind of music, and Audius is left alone for ten minutes. Bands and songs that
  somebody names are not looked for there: well-known names lead to covers.
- **Music of a kind** is else played from the home's files if their tags name that genre, in Russian
  or in English, or by the station that is called so or tagged with it: «спокойную» is ambient,
  lounge and chillout. The words for some fifty kinds, moods and
  occasions are in `KINDS` in `radio.py`; of two, as in «русский рок», a station needs both. What is
  more than that stays Alice's, so that no word is lost: «мою волну», a playlist, a band, a song.
  A word that may mean a lamp, as in «включи детскую», needs a word about music. «Нужна музыка» and
  «сделай музыку повеселее» are such wishes, too; «сделай музыку тише» is about the volume.
- **Files are found by their tags**, or by their own name and that of the folder, in whatever
  letters and case: «включи Металлику». New ones are noticed when somebody asks for music and once
  an hour. They are only read. «Включи Кино» without a word about music is asked here only after
  Home Assistant has not understood it. While there is no file, music is Alice's as before.
- **A stream or file is opened by a process of its own** that has no secrets, runs as `nobody` if
  the satellite is root, gets at most 256 MB and may speak no more than HTTP. On the mini PC it
  needs 44 MB and 1 % of a core. It makes everything equally loud, about −17 LUFS on one
  loudspeaker: stations differ by 15 dB.
- **It sounds beside stock Alice, who knows nothing of it.** A second player reads in the log of
  her program when she is called, thinks or speaks, and is 20 dB softer then, as it is for «Вега».
  What she begins to play takes its place. The button of a Mini 3 or a Mini 3 Pro pauses it and
  lets it go on; the station's own program takes that press for hers, too, so she is told «стоп»
  at once.
- **What breaks off begins anew**, at another address of that station if the list has one: at
  once, then after 1, 3 and 10 seconds. After that it ends without a word, for it may be night. If
  nothing was heard within ten seconds she says that it did not work.
- **A station that keeps silent is passed over** if nobody has named it, as after «дальше» or
  «включи джаз»: of the 1,068 of Russia and Serbia 66 gave no sound when each was asked once.
- **On a Mini 1 its light is on the ring**, whose six lamps show what a Mini 3 Pro shows with
  sixteen ([above](#what-a-mini-3-and-a-mini-3-pro-show)): soft lights that wander, orange and red by
  turns, as bright as the music is loud. The player draws them itself, a frame every 40 ms, and not
  while «Вега» or Alice listens, thinks or speaks, nor for 2 s after a new volume. Read back
  from what the ring's driver was sent, but nobody has looked at it yet. It may hide the red light
  of switched off microphones while music plays.
- Seen on one unit of each model whose volume was held at 0: it began
  0.5–2.4 s after the words were understood, paused within 0.2 s and went on within 0.3 s; the
  player took 5–7 % of one of the station's four cores. Three presses of the button of a Mini 3 and
  a Mini 3 Pro paused it, let it go on and paused it, and Alice began nothing of hers. On a Mini 3
  her music took its place, and «включи радио» put this back.
- **An alarm that plays something is as loud as one that rings**: from level 1 up to 7 in two
  minutes. «Стоп», «дай поспать», the button and a palm mean the same, and after «стоп» nothing
  plays any more. It makes way for her voice and for a timer and goes on after them, and one song
  follows the other. A tale or a podcast wakes nobody, and what is not there is refused with what
  is: «Такого у меня нет. Могу разбудить под радио, вашу музыку или шум моря.»
- **It is never silent**: if nothing has come after five seconds, or if it breaks off later or is
  silent itself for five seconds, the usual ring goes on at once from the level that was reached,
  until the alarm ends.
- **A «стоп» that the radio itself says ends no alarm**: before such a word counts without the name,
  `--ear` listens to what has just been played. A person is not heard as well over a voice or music
  as between two rings; «Вега, стоп» makes it silent first.
- **What an alarm plays is kept beside it** in the station's small file. A version of this program
  from before that reads it, too, and rings as usual.
- **On all stations at once one decoder feeds all of them.** Each tells when it begins to sound, and
  within its first second goes to where the others are. Their clocks may run apart by 0.1 s an hour,
  so each begins anew every twenty to forty minutes, in a quiet moment and not together with another
  one: that is a gap of less than half a second. Two decoders of the same station were up to 0.9 s
  apart on a computer. A station that is off is left out, and one that was told «дальше» or
  something else goes its own way. Expected are some 0.03 s between two rooms, but no station has
  measured it.
- **«Громче», «тише», «дальше», «назад», «пауза», «стоп» and «хватит» need no name while it
  plays.** Quasar notices some of them itself and changes the volume; `--ear` finds a short sound
  with silence before and after it, and the home's recognizer writes it down. Whatever is more than
  such a word is left alone. Said by synthetic voices beside a Mini 1 that played the radio, 13 of
  14 were obeyed, and none of seven sentences that hold one of these words. After a pause «продолжи»
  needs the name again.
- A Mini 1 hears nothing of what it plays itself, so the name is heard over it as in silence.
- Not there: likes, swipes on the station.
- Tried aloud: a station in three rooms at once and «дальше везде», the sleep timer
  with its question, and beside a Mini 1 an alarm with the radio, «оставь радио», «дай поспать» and
  «хватит» over it; when its decoder was killed the usual ring followed 2.5 s later. Nobody has
  listened to two rooms at once.

### Sounds, tales, books and podcasts

`--shows /PRIVATE/shows` plays these without Yandex and without an account. It needs
`alice-mcp[music]`, too, and 4.5 GB in that folder.

| Say | What happens |
|---|---|
| «включи звуки природы», «включи шум дождя», «звуки грозы», «пение птиц», and so the sea, a forest, a brook, the wind, a campfire, a fan | a recording that begins again at its end, until somebody ends it; «дальше» leads to the other sounds |
| «включи белый шум», «розовый шум», «коричневый шум» | the same, but ffmpeg makes it |
| «включи колыбельную», «что-нибудь для сна» | lullabies without words, or Satie and Chopin, in any order and over and over |
| «расскажи сказку», «другую сказку» | one of twelve gentle ones, and not the last one again |
| «включи сказку Дюймовочка», «расскажи сказку про Бабу-ягу», «включи Дюймовочку» | that one. If there is none of it, all is as before: Claude or Alice may know one |
| «включи книгу Дубровский», «почитай Евгения Онегина», «включи рассказ Бежин луг», «почитай метель Пушкина» | that book, or that story in it |
| «почитай Пушкина», «включи аудиокнигу», «другую книгу», «какие книги у тебя есть» | she names some and asks which one |
| «следующая глава», «глава пять», «какая это глава» | in a book |
| «кто это читает», «кто написал эту сказку» | while a tale or a book is read |
| «продолжи книгу», «читай дальше», «продолжи сказку», «продолжи Дубровского», «продолжи подкаст» | from where it was left, also tomorrow and in another room, and ten seconds before that; «включи книгу Дубровский с начала» does not |
| «включи подкаст Радио-Т», «последний выпуск подкаста …», «какие подкасты ты знаешь» | the newest episode, after its date and title, or some names |
| «включи подкаст», «включи любой подкаст» | she names three and asks which one, or takes any of the list |
| «следующий выпуск», «предыдущий выпуск» | the one that came out after or before this one |
| «пауза», «продолжи», «дальше», «сначала», «что сейчас играет», «выключи сказку», «включи шум моря на полчаса», «через час выключи» | as with the radio |

- **What there is stands in `shows.json`**, one line for each file: who has made or read it, and on
  which terms. All of it is in the public domain or under CC BY, which asks for these names.
  «Расскажи сказку» chooses among those marked `gentle`; some of Afanasyev's are grim and have to
  be asked for by name.
- **It is fetched once**, in the background and one file after the other, and then played from the
  folder, for the archives take 2–8 s to begin. What is not there yet is played from them. A file
  counts when all of it has come. If the satellite is root, `nobody` must be able to read that
  folder.
- **A tale or an episode begins when she has finished speaking.** After a tale there is silence, for
  somebody may be asleep, and after an episode comes the next newer one, after a chapter the next.
- **The books are 23 of LibriVox's in Russian**: Pushkin, Turgenev, Leskov,
  Dostoevsky and Teffi among them, read by volunteers. How far the last 50 books, tales and podcasts
  were heard is written every half a minute and at every pause into `shows.json` of the `--state`
  folder, for all stations together, and for each [owner](#whose-voice-it-is) whom she hears.
- **Nobody hears at every chapter who reads it for whom.** Each file of LibriVox begins with 7 to 37
  seconds about the project and the reader. `shows.json` says for each of them where the chapter or
  the tale itself begins.
- **A podcast that is not in the list is looked up in Apple's directory**, which learns the name
  that somebody said. One that is not there either is the one of the list that sounds most like it,
  «волка» is «Полка», or if none does Alice's as before. Of a feed only the titles, dates and
  addresses of the last 100 episodes are used, and of its first 8 MB. Addresses inside the home are
  refused, but not if the server of an episode sends the player on to one.
- Tried aloud on a Mini 1: rain, a tale, episodes, winding, and the question which podcast.

### Good morning, good night and leaving

| Say | What she says |
|---|---|
| «доброе утро», «я проснулась», «утренняя сводка» | the date, the weather of the day, what stands in the [calendar](#the-familys-calendar) and what she is to remind of today, then «Рассказать новости?» |
| «спокойной ночи», «я ложусь спать» | when the alarm rings, if it does within fourteen hours; the light that is still on in other rooms, then «Выключить?» |
| «я ухожу», «мы пошли гулять» | which lights and whatever heats or cools are still on, then «Выключить?» |

- «Да», «только свет» or whatever else somebody wants instead is a reply; «нет» or none ends it, and
  nothing is switched without one.
- Said together with a request, each is only a greeting: «спокойной ночи, выключи свет», «я ухожу,
  запусти пылесос» are done before she says «Спокойной ночи.», and «доброе утро, какая погода» is
  answered behind «Доброе утро!». «Выключи всё» ends her own music as well. Behind «спокойной ночи»
  it means the light in all rooms, else also whatever heats or cools.
- What is on Home Assistant tells and switches
  ([`vega_state.yaml`](../integrations/home-assistant/custom_sentences/ru/vega_state.yaml)), and only
  what is exposed to the voice.
- Tried aloud on one station: the first sound came 0.9–1.3 s after the last word.

### From one room to another

| Say | What happens |
|---|---|
| «передай в спальню, что чай готов», «передай в спальню и в зал, что …», «скажи всем, что я ушёл», «передай детям, чтобы шли ужинать» | a sound there, then «Сообщение с кухни: чай готов.» or «С кухни просят, чтобы шли ужинать.»; here «Передала.», once it was said |
| «отправь сообщение в спальню» | she asks «Что передать?» |
| «спроси в спальне, кто будет чай», «спроси у Маши, где пульт» | she asks there, or everywhere «Вопрос с кухни для Маши: …», listens without her name, and says here «Из спальни ответили: …» or «В спальне никто не ответил.» |
| «позови всех ужинать», «позови Машу и Сашу», «позови на помощь» | «С кухни зовут всех ужинать.» in every other room; a call for help also where nobody [wants to be disturbed](#not-to-be-disturbed) |
| «включи джаз в спальне», «выключи музыку на кухне», «сделай тише в спальне», «поставь будильник в спальне на семь», «напомни в спальне через час выключить духовку» | the station there does it |
| «сделай потише везде», «выключи музыку на всех колонках», «стоп везде» | all stations do it, and one answers. [Music](#radio-and-the-homes-own-music) is the same on all of them |
| «перенеси музыку в спальню», «продолжи в спальне»; there «продолжи здесь», «забери музыку из зала» | what plays goes on in the other room from the same place, and here no more |
| «включи в спальне то же самое», «включи здесь то, что играет в зале», «пусть музыка играет и в спальне», «включи эту музыку везде» | it goes on in both rooms, or in all, at the same moment |

- The words that stock Alice knows for it are understood, too. Whom «передай жене» means nobody
  knows: it is said on all the other stations. Somebody [whom she has met](#whose-voice-it-is) has
  a name: «передай Маше, что ужин готов».
- While somebody talks to her there it waits, at most 20 s. A message is never softer than an
  answer after silence. A station that is off is named: «Не получилось передать в спальню.»
- What is answered to one goes back only if it was said in that room. Her own voice from the next
  one was written down as «да» and sent.
- In the hours of `--night` she asks first whether to pass it on, for whoever sleeps there would be
  frightened by a mistake.
- Radio, songs, tales, books and podcasts of hers can go to another room, and the sleep timer goes
  with them. With «перенеси» and «продолжи здесь» it need not play: what was paused goes on as well.
  «Продолжи в спальне» means what was paused there, unless something plays here. What stock Alice
  plays is left to her.
- Messages are not logged, and kept only where nobody [wants to be
  disturbed](#not-to-be-disturbed). A lamp «в спальне» or «везде» stays Home Assistant's, and what
  is said about a room without a station, too.
- Tried aloud: messages from one room to two others, and a book and streamed music from one room to
  the next and back. A file goes on there 0.3 s after the phrase, a stream after a second.

### A call between two rooms

| Say | What happens |
|---|---|
| «позвони в спальню», «набери кабинет», «соедини меня со спальней» | «Звоню в спальню.» and the tone of a telephone; there «Звонок из кабинета. Ответить?», or the name of [whom she knows](#whose-voice-it-is) |
| there «да», «алло», «ответь»; or «нет», «я занята», «потом» | both rooms hear each other; or here «В спальне сейчас не могут говорить.» |
| «ну всё, пока», «до свидания», «пока, мам»; by her name also «положи трубку», «закончи звонок», «хватит» | it is over, with three short tones in both rooms |
| «позвони в спальню и скажи, что ужин готов» | that is a message, and nobody has to answer |

- **Nobody is heard who has not agreed to it.** She asks there three times at most; a long sentence
  of the television is no answer. Then she offers to pass something on, and tells it to whoever
  talks to her there first. At night, and where nobody [wants to be
  disturbed](#not-to-be-disturbed), she first asks here whether it is sure.
- Both rings are lit as long as the other room can hear this one. What is said never leaves the
  home and is not kept. The home's recognizer looks for «пока» in what has lasted less than four
  seconds, and the journal only tells how the call ended.
- Each station plays what is said at the other one as loud as her own voice, be it said near or
  far, and no silence in between. It sounds there 0.4 to 0.5 s later. Both may speak at once, but a
  microphone hears the loudspeaker beside it as well, and only what is louder than that is passed on
  (measured for each model, `ECHO` in `intercom.py`). Whoever wants to interrupt a loud Mini 3 has
  to come near.
- A loud station is heard through the doors, too, and a sentence could go round between two rooms
  for ever. So while it rings there, she listens here how much of it comes through, and makes
  nobody louder than that allows. Should it go round all the same, because somebody has opened a
  door, she notices it within a few seconds: that room is not heard until it is silent, and softer
  from then on.
- Music pauses in both rooms. «Вега, …» works in the middle of a call, and the other room hears no
  more of that than the begin of her name. Over the ring «Вега, ответь» takes the call, which is not
  heard there at all, and anything else is carried out instead. Timers, alarms, reminders and the
  doorbell sound as ever, and «хватит» is for what rings. A message is told, but nobody is asked for
  an answer.
- It ends by itself after 90 s without a word, after an hour, and if the microphone of one of them
  is switched off.
- Stock Alice's calls go over Yandex's servers and have to be allowed in her app. Hers to other
  people stay hers: «позвони маме» is nothing for this.
- Tried between three stations in three rooms, one of them at full volume. The microphones,
  loudspeakers and doors were real, and the voices synthetic: they were added to what the
  microphones heard. No people have talked to each other in this way yet.

### Messages from and to Telegram

Somebody on their way writes «буду через час» to a bot of the home, and she says in every room:
«Сообщение из Телеграма от Саши: буду через час.» What is answered there goes back.

| Say | What happens |
|---|---|
| in the seconds after a message, without her name: «ответь, что ужин в восемь», «скажи ему, что ждём», «передай, чтобы купил хлеб», or only «хорошо», «да», «нет», «спасибо», «ждём» and the like | it is sent to whoever has written, and she says so: «Ответила: ужин в восемь.» |
| «Вега, ответь, что купим», «ответь Саше: да» | the same later. Without a name it goes to whose message was last heard at home, for twelve hours; else she asks «Кому?» |
| «напиши Саше, что мы вышли», «можешь написать Маше, что …», «отправь Маше в телеграм, что …», «напиши Саше» | «Написала Саше: мы вышли.»; without any words she asks for them |
| «напиши Саше и Маше, что …», «напиши всем, что …», «напиши в семейный чат, что …»; or «и Маше» within a minute after a message | to all of them; who did not get it is named |
| «напиши Саше, что я задержусь, и поставь чайник» | the message, and the order is carried out here |
| «спроси у Саши в Телеграме, когда он будет», «отпишись Маше, что доехали» | that is sent, a question with its question mark |
| «что там писали», «что он написал», «есть ли сообщения в телеграме», «повтори сообщение от Саши» | the last message again, or those that still wait, which are not told a second time then |
| «кому ты можешь написать» | the names |
| «пришли мне на телефон список покупок», «отправь Саше список дел» | the list as a message; «мне» is known by voice if several people may write |

To set it up:

1. Make a bot with [@BotFather](https://t.me/botfather), `/newbot`. Its key belongs into the private
   file with the other variables, as `TELEGRAM_BOT_KEY`, and beside it a random word as
   `TELEGRAM_START`. Without a key there is none of this.
2. Write `/start` and that word to the bot. It asks what you are called at home; write that in
   Russian, for she has to say it and to understand it in any case: «Саша», «тётя Оля».
3. Whoever did this first lets others in with `/invite`: the bot answers with a link for one person
   that works for a day. `/remove Маша` takes that back, `/name` changes one's own name.

- **Only who was invited can write or gets anything.** To everybody else, and in groups, the bot is
  silent. It takes one program to ask a bot for what is new, so it must be used for nothing else.
- This program asks Telegram itself. Nothing at home has to be open to the internet, and nothing
  passes Home Assistant, whose history would keep the words.
- **What is said at home is not sent by accident.** Without her name only the forms in the first row
  count, and nothing behind a name other than the sender's. To anything else, like «опять он
  опаздывает», «скажи папе, чтобы шёл есть», «спасибо, что помыл посуду» or «ответь на звонок», she
  says nothing. Yet a «хорошо» that was meant for somebody in the room does go out, and she says so.
  Whoever calls her then asks for something else: «Вега, который час?»
- A 👍 under a message tells that it was said at home. At night and while nobody [wants to be
  disturbed](#not-to-be-disturbed) it waits, and its sender is told: «Сейчас ночь, скажу утром.» or
  «Просили не беспокоить, скажу позже.» When she tells it then, she does not listen for an answer:
  that needs her name. An answer that two rooms hear goes out once. If this program is not running,
  Telegram keeps the message for a day.
- «Передай Саше, что …» remains a message [at home](#from-one-room-to-another) and is never sent on.
  For Telegram the phrase has to say so: «передай Саше в телеграм, что …».
- Only text, and the words under a picture; of a long one the first 600 letters. A message is no
  order: «Вега, выключи свет» is told as «выключи свет». A link is read as «ссылка», emoji are left
  out. What is edited afterwards is not told again.
- **Who gets what.** Whatever goes to or from the bot passes through Telegram's servers, and a bot's
  chat is not encrypted end to end: Telegram can read it. At home the [voice](#every-station-as-a-home-assistant-device)
  gets the words: if that is a service on the internet, it does, too. Neither Claude nor Alice does,
  and the journal holds no name and no word. Only the last message is kept, in memory; one that
  waits lies in the private file of its station until it has been told.
- Of 130 phrases with her name that were written down before the patterns, 129 were understood at
  first, and of 92 things said at home after a message 90 were sent or not as they should be. None
  of 98 that only sound alike was taken, nor any of the 9,274 in `scripts/router.txt`. Tried with an
  imitated Telegram that refused, hung and was gone, and with one that got its messages said by a
  Mini 1, a Mini 3 and a Mini 3 Pro at once, where synthetic voices were mixed into the microphones:
  eight messages, and six things to send, one of them with a misheard word. They went out within a
  second and a half of the last word. Not tried with Telegram itself yet.

### Not to be disturbed

Stock Alice has this only in her app, for the same hours of every day.

| Say | What happens |
|---|---|
| «не беспокой меня два часа», «помолчи час», «режим «не беспокоить» до шести», «… до пятницы», «у меня созвон, не отвлекай меня час» | «Хорошо, не беспокою два часа.» |
| «тихий час», «тихий час в спальне до четырёх», «не беспокоить везде» | for two hours unless one says how long; in another room, or in all of them |
| «не беспокоить», «не беспокой меня до утра», «… пока я сплю» | until somebody ends it, at the latest at nine in the morning |
| «не беспокоить сегодня с пяти до семи», «… завтра с десяти до двенадцати», «не беспокоить по будням с девяти до шести», «… каждую ночь с одиннадцати до восьми» | then, or in those hours of every day, until «отмени режим «не беспокоить» каждый день»; a time of peace that begins now leaves the one for tomorrow standing |
| «ещё час», «нет, до семи», «и в спальне» | the last one is changed |
| «до скольки не беспокоить», «в спальне можно беспокоить?» | «Режим «не беспокоить» включён до шести вечера.» |
| «можно беспокоить», «выключи режим «не беспокоить»», «я освободилась», «я проснулась, можно беспокоить» | «Хорошо, снова на связи.», and then whatever has waited. «Доброе утро» ends it, too |

- Until then that station is [as at night](#in-other-words): its light is dim, it
  takes nothing without her name, and what is neither an order nor a question is met with silence.
  Whoever asks her something is answered as ever.
- **A message from another room waits.** If nobody else would hear it, she asks the sender first:
  «В спальне просили не беспокоить. Всё равно передать?» Without a yes it is kept there, in a
  private file, and told as soon as the time is over. If that was not named, or is at night, it is
  told behind her answer to whoever speaks to her there first. Who cuts it off hears it once more,
  behind the next answer. What was kept in several rooms is told in one. A question for that room is
  not kept.
- What is wanted «везде», such as music or a countdown, leaves that room out; «стоп везде» and
  «тише везде» do not. What is wanted «в спальне» is done there.
- **Alarms, timers, reminders and the doorbell sound as ever**: somebody has set them on purpose.
  The same holds for what Home Assistant announces.

### What she is to remember

| Say | What happens |
|---|---|
| «запомни, что ключи от гаража в синей коробке», «запомни код от двери сорок пять», «запиши, что соседка вернула дрель» | «Запомнила.» |
| «где ключи от гаража», «куда я положил паспорт», «напомни, где ключи» | «Ключи от гаража в синей коробке.» or «Вы просили запомнить: я положил паспорт в сейф.» |
| «что ты помнишь про гараж», «что я просил запомнить», «какие у меня заметки» | the notes that have these words, or all of them, the last one first |
| «какой код от двери», «напомни пароль от вайфая», «телефон сантехника» | the note that has all of these words |
| «забудь про ключи», «удали заметку про ключи» | «Забыла: ключи от гаража в синей коробке.» If there are several, or if the note is rather about something else, she tells them and asks first |
| «забудь всё, что я просил запомнить» | «Точно забыть всё, что вы просили запомнить?», and only then |

- **The notes belong to the home**, not to a station, and outlive a restart: they are in
  `notes.json` of the `--state` folder. Only the user of this program can read it, like whatever
  else is saved there from now on. There is room for 100.
- **No word of them leaves the home**: neither Claude nor Alice ever gets the note, the question or
  the answer, and nothing of it is logged. But she tells them to whoever asks, so a password is
  better kept elsewhere.
- **«Где …» is answered from here only if a note tells where that very thing is.** With the note
  above «где гараж» and «где ключи от машины» are still questions for others. Of two notes about
  the place of the same thing the newer one counts. Instead of «завтра» she keeps the date.
- Without «что» only a plain statement is a note: one that says «лежит», «положил» or the like, or
  a code, a password, a number or an address with a number in it. «Запомни этот день» is none,
  «запомни мой голос» teaches her [a voice](#whose-voice-it-is), and «напомни …» is a reminder.
- With twenty notes made up for this she took 7 of the 9,334 phrases in `scripts/router.txt`, all
  of which ask where one of those things is.
- Tried aloud on one station.

### The family's calendar

| Say | What she says |
|---|---|
| «что у меня завтра», «какие планы на выходные», «что в календаре двадцать первого», «свободна ли я в пятницу вечером», «что у меня было вчера» | «Завтра три дела: в половине одиннадцатого стоматолог, …»; over several days by days, at most six things and then «и ещё четыре»; «В субботу ничего нет.» |
| «когда у меня стоматолог», «во сколько встреча с Петром», «где завтра тренировка» | «Стоматолог: завтра в половине одиннадцатого.», and the place if that was asked for |
| «когда следующая встреча», «что у меня дальше» | the next thing with an hour |
| «у кого на этой неделе день рождения», «когда у Маши день рождения», «что у Маши в субботу» | what has these words in its name, its place or the name of its calendar |
| «добавь в календарь ужин с родителями в субботу в семь», «поставь встречу с Петром завтра с трёх до пяти», «запланируй отпуск с первого по десятое февраля», «запиши в семейный календарь …» | «Записала: ужин с родителями, в субботу, …, в семь вечера.» What is missing she asks for: «На какое время?» |
| «а послезавтра?», «а в воскресенье?», «а у Маши?» | the same of then, or of Maša |

- **It is whatever calendar Home Assistant has**: its own (*Local calendar*), Google's, CalDAV and
  others; nothing is set up here. Without one she says how to add it, and offers to remind of a new
  entry instead. All of them are looked up, the
  same thing in two is told once, and one that does not answer is named.
- «… и напомни за час», in the same phrase or right after it, makes a reminder of her own an hour
  before that entry begins.
- The days and hours are understood in the station's program (`moments.py`, like those of alarms),
  and [`vega_agenda.yaml`](../integrations/home-assistant/packages/vega_agenda.yaml) of Home
  Assistant gets them as digits. What she reminds of on those days is told behind it.
- An entry lasts an hour unless one says how long. A birthday, a holiday or a journey without an
  hour takes the whole day, and «ужин в семь» is in the evening. If several calendars can be written
  to she asks which one.
- **She cannot change, delete or repeat an entry**: Home Assistant has no action for that. She says
  so in one sentence, also to «перенеси на восемь» or «удали её» right after it.
- «Доброе утро» has what is still to come today, and not a word about an empty day.
- **Who gets to know it**: what stands in a calendar and what is asked about it stays between the
  station's program and Home Assistant, which passes a new entry to that calendar's own service, for
  example Google. Claude and Alice get neither, not even if she has not understood: whatever names the
  calendar or somebody's plans is then answered with what one can say. Nothing of it is logged.
  She tells it to whoever asks.
- «Какие у меня дела» is still the [to-do list](../integrations/home-assistant/README.md), «напомни …»
  a reminder, and «какой завтра праздник» a question for the encyclopedia.
- Of 140 phrases made up before the program and 45 after it 184 are understood, and of the 9,274 in
  `scripts/router.txt` she takes 30, nearly all of which ask about plans.
- Tried in a throw-away Home Assistant and with imitated stations: whole days, several days,
  repeated things, a day with a hundred of them, midnight, the change of the clocks, a calendar that
  can only be read and one that fails. The answers came within half a second. Aloud only while there
  was no calendar yet: then she says so, and offers to remind one instead. Not tried with Google's.

### What has been at home

| Say | What she says |
|---|---|
| «что было, пока меня не было», «что было дома сегодня», «… ночью», «… вчера вечером», «… за последние два часа» | «С девяти десяти утра в дверь звонили в три. Обогреватель в спальне включился в одиннадцать и ещё включён. …»: first the door, then at most four devices, the latest first, and «И ещё два прибора.» If there was nothing: «Сегодня ничего: в дверь не звонили, ничего не включалось.» |
| «звонил ли кто-нибудь в дверь», «когда звонили в дверь», «сколько раз сегодня звонили», «кто приходил» | «Сегодня в дверь звонили два раза: в десять сорок и в три.» Who that was she does not know, and says so |
| «что включали сегодня», «что работало ночью», «что выключали на кухне» | the same about devices alone |
| «когда включили свет в спальне», «давно горит свет на кухне», «включали ли сегодня обогреватель» | «Свет в спальне включился сегодня в семь утра, выключился в девять утра.» |
| «сколько сегодня работал обогреватель», «сколько раз включали чайник» | «Сегодня обогреватель в спальне работал два часа сорок минут и ещё включён.» |
| «а вчера?», «а ночью?», «а на кухне?», «а кондиционер?» | the same of then, of there or of that |

- **Only the door and devices, never people.** Who was at home, when somebody came or went, and what
  anybody asked or said is not told, not even to whoever asks for it: «Кто был дома и что говорил, я
  не рассказываю: …». It does tell when the light in a room was on. Whoever does not want a device to
  be told of hides it from the voice in Home Assistant; only air conditioners are always among them.
- **Nothing is written down for this.** Home Assistant's recorder keeps the last ten days anyway;
  [`vega_past.py`](../integrations/home-assistant/packages/vega_past.py) reads from it, and only of
  the things that are asked about. Neither Claude nor Alice gets the question or the answer, and
  nothing of it is logged.
- «Пока меня не было» is since somebody has last said [«я ухожу»](#good-morning-good-night-and-leaving)
  on any of the stations. That time is only in the memory of this program, so after a restart, or if
  nobody has said it, it is since nine in the morning or for twelve hours. Since when is always told.
- The doorbell is every automation with the id `doorbell`, each time that it has run, and every
  `event` entity of the class `doorbell`. Two rings within a minute are one.
- A device is a lamp, a switch, an air conditioner, a humidifier, a fan or a vacuum; the lamps of a
  room are one. What a switch only sets, a station's own switches, helpers and scripts are none.
- **Not to answer is not to be switched off**: what comes through a cloud is often away and back. Of
  what has gone for good she says «перестал отвечать», only a lamp like that is off.
- Of 228 phrases made up for this, 177 before the program and 51 after it, 168 and 48 were
  understood at first, and 225 are now.
- Tried in a throw-away Home Assistant with invented devices and with imitated stations: the answers
  came within 0.1 s, the first after loading within 0.6 s. Aloud, at a real home, she answered 0.9 to
  1.3 s after the question; the whole of a day took 15 s to tell. Not tried with another database than
  SQLite, where she says «Не получилось заглянуть в историю приборов».

### What she does by herself

| Say | What she says |
|---|---|
| «по будням в семь включай свет и говори погоду», «каждый вечер в десять выключай свет в зале», «каждый день в семь включай радио, а по выходным в девять», «включай радио в семь всю неделю», «каждый день в девять говори погоду, новости и курс евро», «каждый час говори время» | «Хорошо, по будням в семь утра включаю свет и говорю погоду.» |
| «через час включи радио», «завтра в семь скажи погоду», «в десять вечера сделай потише», «через десять минут позови всех ужинать» | once: «Хорошо, сегодня в девять двадцать вечера включу радио.» |
| «на закате включай ночник», «за полчаса до заката закрывай шторы», «когда рассветет, выключи свет», «включай свет на закате и выключай в одиннадцать» | «Хорошо, каждый день на закате включаю ночник. Сегодня это в четыре тридцать дня.» |
| «если в спальне станет холодно, скажи», «скажи, когда в зале станет теплее двадцати пяти», «если влажность в ванной поднимется выше шестидесяти, включи вытяжку», «если на улице будет ниже нуля, скажи» | «Хорошо, скажу каждый раз, когда в спальне станет ниже девятнадцати градусов. Сейчас в спальне двадцать один градус.» |
| «скажи, когда пылесос закончит», «если включится обогреватель, скажи», «когда выключат телевизор, выключи свет в зале» | «Хорошо, скажу один раз, когда пылесос закончит уборку.» |
| «какие у меня сценарии», «что ты делаешь в семь утра», «что ты делаешь по утрам», «что ты делаешь в пятницу» | all of them, or those |
| «удали сценарий про свет», «удали последний сценарий», «больше не включай радио по утрам», «отмени все сценарии» | «Хорошо, удалила сценарий: …»; if several fit she asks which one, and before all of them «Точно удалить все сценарии?» |
| «больше не говори погоду», where the light comes on with it | «Хорошо, больше не буду. Осталось: по будням в семь утра включаю свет.» |
| «завтра не включай свет утром», «сегодня не надо», «завтра без сценариев», «в субботу не включай радио», «на следующей неделе без радио» | «Хорошо, завтра пропущу.», or «Хорошо, завтра не включу свет, остальное сделаю.», and the day after it is done again |
| «измени сценарий про радио на девять», «перенеси последний сценарий на выходные» | «Хорошо, каждый день в девять утра включаю радио.» |
| right after it «отмени», «нет, в восемь», «нет, в спальне», «только по будням», «и говори погоду» | that one is deleted, changed or has one thing more |

- **One to four things in a row**, each as if somebody said it at that station then: what Home
  Assistant switches, the light of the ring, the volume, radio and music, the weather, the news, the
  time, a rate, the calendar, or a sentence: «говори, что пора спать». Nothing is said about what was
  switched, only about what did not work. What was said is never given to Claude or to Alice; what
  the home does not have is refused when it is set.
- **Once at a time** is here only what is to be heard or how loud it is: what is only switched later,
  «через час выключи свет», [waits like a reminder](#what-вега-does-without-the-internet). «В семь
  скажи погоду» tells that of the moment, «скажи погоду в семь» asks for the weather at seven. A song,
  «включи семь сорок», is not taken for a time.
- **«Если» is every time, «когда» is once**, and she says which it is. «Говори», «включай» are every
  time, too, and without a day that is every day: «включай свет в семь». An hour without «утра» or
  «вечера» is the next one that fits, as for reminders, but «говори, что пора спать» and «выключай
  свет в десять» are for the evening; she says it, so listen to that. «Говори погоду на завтра» tells
  each time that of the next day.
- **«Холодно» and the like are numbers**: inside below 19 °C, «прохладно» below 20, «тепло» above 23,
  «жарко» above 27; outside below 0, below 10, above 15 and above 28; «сыро» above 60 %, «сухо» below
  30 %. The room of the station is meant if none is named. What is told once is not told again
  before it was a degree, or 3 %, back on the other side, and not within three hours. A thing that
  is switched is told each time it changes. Where it is that warm or damp already when this is set,
  what is to be switched is switched at once.
- She knows of temperature, humidity and of what is on or off. Another condition, «если придёт
  курьер, …», she refuses and says so.
- **News of a condition is told in every room** and waits where it is night or
  [nobody is to be disturbed](#not-to-be-disturbed). What was ordered for a time sounds only at that
  station, and if somebody has named the hour also in the night hours (`--night`), as an alarm does.
  What comes every so many minutes or with the sun only switches then, and neither speaks nor plays;
  she says so when it is set, and refuses what would be nothing else. In a calm room nothing of this
  speaks or plays.
- **What heats is confirmed**: a heater, kettle, iron, stove or the like, a socket, and an air
  conditioner unless it is told to cool, dry or blow, are switched on by themselves only after «Включу
  обогреватель без присмотра. Точно?» and a yes. Switching off needs none. **Locks, doors and gates she
  never opens by herself.**
- It survives a restart of the program; what was missed by more than five minutes, or by half an
  hour if it was ordered for once, is left out. They are the whole home's, in `scenes.json` of the
  `--state` folder, which only the user of this program can read. There are at most fifty.
- **Who gets to know it**: the conditions go to Home Assistant, all in one question a minute and only
  while there are any ([`vega_scenes.yaml`](../integrations/home-assistant/packages/vega_scenes.yaml)).
  It answers with a letter for each, so that its voice makes that sound only once. If a thermometer is
  away, or Home Assistant, nothing happens until it is back. Outside that is a thermometer in the area
  «Улица», or the forecast. Only how many things did not work is logged.
- «Каждый вечер в десять выключи свет» stands here now, too, and not [among the
  reminders](#what-вега-does-without-the-internet); what had been set there before goes on there.
  Alarms, timers and reminders stay what they are.
- Of 313 phrases made up for this, 150 before the program and 163 after it, 133 and 136 were
  understood at first and 312 are now: «в шесть сорок» is in the evening for her. Of 166 that only
  sound like it none is taken, and of the 9,213 in `scripts/router.txt` one, which is an order with a
  condition and is refused.
- Tried in a throw-away Home Assistant with invented thermometers, lamps, heaters and a vacuum, and
  with imitated stations: thirty conditions were answered within 0.02 s. Said aloud to a Mini 1, 12 of
  13 phrases were understood at first, and one that was set for 19:08 told the time and the weather
  at 19:08. Not tried over a whole day, nor has one waited for the sun or a thermometer yet.

### What is near

| Say | What she says |
|---|---|
| «где ближайшая аптека» | «Ближайшая аптека: Бену, примерно четыреста метров, улица Войводе Степе. Открыта, закроется в девять вечера.» If it is closed, when it opens, and the nearest one that is open |
| «какая аптека сейчас работает», «есть ли рядом круглосуточная аптека» | the nearest of these |
| «до скольки работает ближайший супермаркет», «во сколько откроется почта» | the same as to the first |
| «какие кафе рядом» | the three nearest |
| «а ещё?», up to a minute and a half later | the next one, or the next three |

She knows chemists, supermarkets, food shops, cash machines, cafés, restaurants, bakeries, post
offices, polyclinics, hospitals, filling stations, hairdressers, vets, pet shops, florists, hardware
shops, parks, playgrounds, and the stops of buses and trams.

- **`--places FILE`** is made of [OpenStreetMap](https://www.openstreetmap.org) by a script, and
  `ALICE_HOME_POSITION=LATITUDE,LONGITUDE` tells how far everything is from the home. That belongs
  into the private file with the other variables: the options of a program can be read by everybody
  on its computer.

  ```sh
  python scripts/places.py Београд /PRIVATE/belgrade.json
  ```

- **Nobody learns where the home is.** The script asks a public
  [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) server once for the whole city.
  Never ask such a server for the surroundings of a home: that would tell where it is. Later nobody
  is asked anything, and neither the position nor a question is logged.
- **The data are © OpenStreetMap contributors**, under the
  [Open Database License](https://www.openstreetmap.org/copyright) 1.0. So is the file, which begins
  with these words and is not in this repository: whoever passes it on has to leave them there.
- The distance is a straight line, rounded, so the way is longer. The street is that of the address
  or, after «рядом», the nearest one within 60 m. Serbian names are said in Russian letters, those
  in Latin letters by rules that are sometimes wrong: «T Cuts» is «Т Кутс».
- **Whether it is open** is told from the common forms of
  [`opening_hours`](https://wiki.openstreetmap.org/wiki/Key:opening_hours): days, several spans,
  «24/7», «off», public holidays. Whatever else is in there, like seasons, makes it «Часы работы не
  указаны.» On a public holiday of Serbia the usual hours are not told either, unless the entry
  says something about holidays or the place never closes.
- **Two shops of one chain**: if the nearest is closed, and another one that is open is less than a
  kilometre farther, she names only that.
- Only a whole phrase counts. «Ближайшая станция метро», «ближайшая аптека в Москве», a chain by
  its name, «ночью» and «завтра» stay with the others. Of the phrases in `scripts/router.txt` none
  is taken.
- She knows what somebody has entered on the map, as it was on the day when the file was made; make
  it anew every few months and restart. Belgrade on 2026-12-30: one request, 21 s, 840 kB and 9,151
  places. There are opening hours for 391 of 546 chemists, 671 of 1,012 food shops, 590 of 1,028
  cafés and 147 of 149 post offices.
- Tried aloud on one station: she answers within a second. How well the voice says these names
  nobody has judged yet.

### The 3D printer

| Say | What she says |
|---|---|
| «сколько осталось печатать», «когда допечатает принтер», «долго ещё печатать» | «Ещё примерно час двадцать минут, закончит около шести вечера.» |
| «сколько процентов напечатано» | «Готово 43 процента.» |
| «как там принтер», «что с печатью», «почему принтер остановился» | that it prints, pauses or has stopped, and why, with the two above |
| «что печатает принтер» | the name of the file, if it reads like words, and how much of it is ready |
| «скажи, когда принтер закончит», «предупреди, если печать остановится» | «Хорошо, скажу. Ещё примерно …», and then she does, as after every print |
| «печать закончилась?», «допечатал ли принтер» | «Пока нет. Ещё примерно …» or «Печать закончилась в пять тридцать вечера.» |
| «какая температура стола», «сопло нагрелось?», «принтер остыл?» | «Стол 41 градус, греется до 60.» |
| «останови печать», «поставь печать на паузу» | «Печатью я не управляю.» |

- **`--printer URL`** is [Moonraker](https://moonraker.readthedocs.io), the server beside
  [Klipper](https://www.klipper3d.org) on the printer, such as `http://printer.local:7125`. Its name
  is better than a number: the router may give it another address one day. If nobody answers for the
  name within half a second, it is off. If Moonraker asks for a login, she says «Принтер не пускает
  меня к себе.», and the address of her computer belongs into its `trusted_clients`.
- **It is only asked**, by this program itself and nobody else: for the state of the print and the
  temperatures, for the slicer's estimate, which is in the file, for its power if Klipper is not
  ready, and, when a print pauses, for the sensors of the filament. Nothing she can be told starts,
  stops or changes a print. «Включи принтер» is about its socket and remains Home Assistant's.
- **How long it takes** is the slicer's estimate for what is left of the file. If the file has none,
  it is told by how fast it went so far, and not before 3 % are ready. Times are rounded.
- **By herself she says «Печать закончена.»** in every room, once. At night, and where nobody [wants
  to be disturbed](#not-to-be-disturbed), it waits. The same for «Печать остановилась: закончился
  пластик.», an error, an emergency stop, or a Klipper that is gone in the middle; a pause without a
  reason that she knows is told after two minutes. What somebody has cancelled is not told.
- She looks every 15 s while it prints, and else every minute. So a printer may switch itself off a
  few minutes after the end. What she has told is in `printer.json` of the `--state` folder, and
  nothing is told twice after a restart. If this program was not there at the end, and the printer is
  off by then, she says so when asked: «Конца печати я не видела.»
- A printer that does not answer is «выключен» for her, whatever the reason. So is one without power
  whose computer runs on: Moonraker knows that if the socket is its [power
  device](https://moonraker.readthedocs.io/en/latest/configuration/#power). A print that began and
  ended while this program was not running is not told.
- The name of a file is never logged. Claude and Alice get neither the questions nor the answers.
- Of 182 phrases about it that were written down before the patterns, 176 were understood at first
  and 180 now; of the 9,274 in `scripts/router.txt` only «посмотри принтер работает» is taken. Tried
  with an imitated Moonraker that printed, paused, failed, hung and was gone. Said by four synthetic
  voices, 317 of 322 questions mean what was meant; «печатать» was heard as «почитать» by all four
  before that was put right. A real printer was asked on two stations while it did nothing and while
  it had no power. Nobody has watched a real print with her yet.

### How far something long is

Something that runs for hours on another computer can write into a file how it is getting on:

| Say | What she says |
|---|---|
| «как там обучение», «что с обучением», «когда закончится обучение», «обучение уже закончилось?» | what is written there about it |
| «что делают агенты», «чем заняты агенты», «статус агентов» | the same: everything in the file has its own name |
| «доложи обстановку», «какой статус» | all of it |

- **`--progress FILE`** is that file, in UTF-8. Whoever writes it writes another one beside it and
  renames that, so that nobody reads half of it:

  ```json
  {"at": "2027-01-01T14:50:00+01:00",
   "subjects": [
    {"name": "обучение", "also": ["тренировка модели"],
     "text": "Готово семьдесят процентов, закончится около девяти вечера.", "done": false},
    {"name": "агенты", "text": "Работают двое: один проверяет плату, другой разбирает архив."}]}
  ```

  `name` and `also` are the words by which one asks, in any case. `text` is what she says, one to
  three sentences for the ear, and at most 400 letters. If `at` is more than an hour ago, she says
  from when it is: «В два пятьдесят дня было так. …»
- **By herself she says a `text` with `"done": true`**, in every room and once. At night, and where
  nobody [wants to be disturbed](#not-to-be-disturbed), it waits.
- It is only read: nobody can be told to do anything this way. Neither the questions nor the texts
  are logged, and Claude and Alice get nothing of them.
- Of 60 questions that were written down before the patterns, 52 were understood at first and all
  but one now; of 40 others about training, agents or how something is, one was taken, now none.

### Games, riddles, jokes and poems

| Say | What happens |
|---|---|
| «давай поиграем», «во что можно поиграть» | she names her games and asks which one |
| «сыграем в города» | she names a city and the letter for the next one, and says why she refuses yours |
| «загадай загадку», «новогоднюю загадку», «загадку про животных», «загадки про космос» | a riddle, a hint after the first mistake or «не знаю», then the answer; «давай другую» leads to the next about the same |
| «загадай загадку с подвохом», «на логику», «посложнее», «загадки для взрослых» | one of 37 with a catch |
| «викторина», «правда или ложь» | five questions and the score; of three choices one is named, or its place, like «второе» |
| «проверь меня на умножение», «таблица умножения на семь» | ten examples and the score |
| «загадай число, а я угадаю», «я загадал число», «угадай число» | she tells whether hers is greater or less, or guesses yours; after the last she asks who is to think of one |
| «расскажи анекдот», «новогодний анекдот», «анекдот про Вовочку», «пошути про погоду», and up to five minutes later «ещё один» | a joke, and another one about the same |
| «расскажи что-нибудь интересное», «удиви меня», «интересный факт про космос», and then «ещё» | one of 62 facts |
| «расскажи стих», «прочитай стихи Есенина», «стих про зиму», «новогодний стих», «стишок для детей», «короткий стих», «басню про обезьяну» | one of 97 poems |
| «прочитай Бородино», «стихотворение Парус», «прочитай мороз и солнце» | that very one, by its name or its first words |
| «какие стихи ты знаешь» | whose she knows |
| «скажи скороговорку» | a tongue twister |
| «поздравь Машу с днём рождения», «поздравь нас с наступающим» | a good wish |
| «выбери пицца или суши», «кто сегодня моет посуду Маша или Петя» | one of them, by chance |

- **Replies need no name.** There are 10 s to begin one, twice as long as after her other
  questions, and as much again after «дай подумать» or «не подсказывай». «Повтори» repeats the
  question, after «не знаю» she helps, and with «сдаюсь» one gives in.
- **A game ends** with «хватит», «стоп», «я больше не хочу», «закончим» or «спасибо», when nobody
  has answered twice in a row, when all she hears for a while is no reply, like a television, and
  after 100 replies in any case. Her name ends it, too.
- **An order for the home ends it without a word and is carried out**, like «включи свет», «поставь
  таймер» or «громче», and so is the wish for another game. So does a question that the home alone
  can answer, «какая погода завтра», and with her name any other that is not about the game.
- **Cities**: she accepts some 11,500 names: towns of more than 50,000 people, all those of Russia,
  and smaller ones that many know. The 646 that she names herself were picked by hand; one of these
  counts even if the recognizer has written it a little wrong, and she says which she took it for.
  «Ь», «ъ», «ы» and «й» at the end of a name do not count.
- The names are from [Wikidata](https://www.wikidata.org) (CC0), in `data/cities.json`. The 212
  riddles are folk riddles or were written in their manner, and so are the 106 jokes; the 87
  questions, 47 statements and 62 facts were written for this. All of them are in
  `data/games.json`, and there, too, which answers belong to «про животных» and some forty other
  subjects. A subject that is not there is looked for among the answers and the words of the jokes;
  a fact about it is left to Claude. None comes again before all the others have, unless the
  program was started anew.
- **The poems** are by 19 Russian poets from Krylov to Mayakovsky, all in the public domain, with the
  texts of [Wikisource](https://ru.wikisource.org), in `data/poems.json`. None comes again before
  all the others that were meant. Each has the themes that it can be asked for by; more than 36
  lines are read only to somebody who names that poem or if there is no shorter one. A line that ends
  without a mark gets a comma for the voice, and the lines stay lines: a voice service may read a
  text of several lines more slowly. One that is not among them is left to Claude or Alice.
- A riddle about something that she has none of is another one, and she says so. Such a joke Claude
  makes up, if it is there, or else Alice is asked, and so she is for other games.
- The words of players are not logged. Tried aloud on one station: a riddle, a joke, the quiz,
  cities and the multiplication table, with replies that need no name.

### A recipe, step by step

With `--claude` she leads through a dish while somebody's hands are full (`recipes.py`).

| Say | What happens |
|---|---|
| «рецепт борща», «как приготовить плов», «научи меня варить рис», «давай готовить блины на четверых», «хочу испечь шарлотку» | «Борщ, на шесть порций. Займёт два часа, понадобится двенадцать продуктов. Назвать или начинаем?» |
| «рецепт», «хочу что-нибудь приготовить» | «Какого блюда?», or on with the open recipe |
| «что приготовить из курицы и риса», «у меня есть творог и яйца, что приготовить» | one dish, and why that one; what it takes that was not named is said, too |
| «дальше», «готово», «порезала», «следующий шаг», «что потом» | the next step, one or two sentences |
| «назад», «повтори», «сначала», «на каком мы шаге», «сколько осталось шагов» | as it says |
| «какие продукты», «сколько там муки», «сколько класть соли» | from the recipe itself, at once |
| «нужен ли лук», «сколько варить», «на каком огне», «на сколько порций», «сколько всего времени» | from the recipe, or «В рецепте это не указано.» |
| «шаг три», «прочитай все шаги», «что мы готовим», «подожди» | as it says |
| «чем заменить сметану», «можно ли без лука», «почему не густеет» | Claude's answer for this dish |
| «а на двоих», «другой рецепт борща» | the dish is written anew |
| «да» to «Варите бульон 40 минут. Поставить таймер?» | one of her own timers, named «на бульон» |
| «добавь продукты в список покупок», «чего нет, добавь: сметану и укроп» | Home Assistant's shopping list, all but the water |
| «стоп, рецепт», «хватит готовить», «приготовили» | the recipe is closed |
| «продолжи рецепт» | the step where it was, hours later, after a restart and at any station |

- **Claude writes a recipe once**, as data and not as a text (a
  [JSON schema](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)): the
  products with their amounts, the steps with the seconds that one has to wait. She says «Сейчас
  запишу рецепт.» at once and goes on as soon as the products are there, while the steps are still
  being written. It is the large model, `claude-opus-5-6`: amounts, times and what makes ill matter
  more here than the price, which was 2.5 to 4.5 US cents for each of four real ones, and is paid
  once. What does not hold together is thrown away and written once more.
- **The newest fifty are kept** in the private `recipes.json` of the `--state` folder, with the place
  in the open one of each room: two may cook two dishes. A room without one goes on with the last of
  the others. Such a recipe is the same the next time, at once and without the internet.
  Without it she says for a new one which she knows: «Без интернета я знаю только рецепты, которые
  уже рассказывала: борщ и плов.» For another number of people a dish is written anew.
- **Other requests in between are answered as ever**, and the recipe stays where it was. «Дальше»,
  «готово», «назад» and the like, which are said of other things, too, belong to the recipe only
  at the station that has said the last step, for three hours, and while music or a book of her own
  plays only if it did so at that step already, and for five minutes. What the station's own Alice
  plays this program cannot see: then «Вега, дальше» is the recipe's. A bare «стоп» or «хватит» is
  never the recipe's. Without her name all this counts for twenty seconds after she has spoken,
  whatever else sounds there.
- **Safe to cook.** Claude is told to name temperatures and times in the step where they matter: for
  poultry, pork, mince, raw eggs, wild mushrooms, dry beans and preserves. This program does not
  rely on that for the meat: if there is poultry, pork or mince and no step says how one sees that
  it is done, she adds «Внутри мясо должно прогреться до 75 градусов …». What is no food or is
  dangerous is refused in a sentence. It is a model's recipe all the same.
- **Who gets what.** Only the words of the dish, of what there is to cook of and the number of people
  go to Anthropic, which keeps them for 30 days, as it does with [all that Opus is
  asked](#what-nobody-at-home-can-answer), and a cook's question that the recipe does not answer, with
  the name of the dish before it: «Готовлю борщ: чем заменить сметану». Nothing else that is said
  while somebody cooks goes there. In the night hours of `--night`, and without her name, nothing new is written. The log
  holds counts, seconds and tokens, no words.

Of 157 phrases that were written down before the patterns 153 were understood at first, and now 155;
of 108 more that were written later without looking at them 65, and now 100. None of 115 that only
sound alike is taken, nor of 37 others while a recipe is open, nor any of some 14,000 phrases of other
lists but for real recipes. Four recipes were written by Claude itself: borscht, chicken with rice,
curd fritters and salted mushrooms, which came for the refrigerator, because jars of them are not
safe. What she says first was there after 2 to 4 s, for the mushrooms after 9, and all of it after 6
to 16. Nobody has cooked one of them yet.

### In other words

This program and Home Assistant know fixed sentences, and «в зале темновато» is none of them.

- **What people say around an order is taken off** before anybody else gets the phrase: «не могла бы
  ты включить свет», «мне нужно выключить свет», «хочу послушать джаз», «включишь свет?» and «хочу,
  чтобы ты разбудила меня в семь» are orders, «мне нужно сделать уроки» is none, and «напомни, какая
  завтра погода» is a question. «Поставь детям сказку» is «поставь сказку». A greeting or
  thanks beside an order is left out, too: «привет, какая погода», «я дома, включи свет»,
  «спасибо, а который час». But «хорошо, что ты есть» stays what it is.
- **One request has many wordings** (`wordings.py`): «расскажи, что там с погодой сейчас» is «какая
  сейчас погода», «здесь темно» «включи свет», «почем сейчас евро» «курс евро», «мне надо завтра
  встать в семь» «разбуди меня завтра в семь», «ты слишком громко говоришь» «тише»,
  «купи молоко» «добавь молоко в список покупок», «закончился хлеб» and «надо купить хлеб, запиши»
  the same for it, «мне надо помыть окна, запиши» is for the list «Дела», «что купить» «что в списке
  покупок», «спой песню» «включи музыку», «оставь ночник» «включи ночник», «хочу
  тишины» «хватит», «сделай темно» «выключи свет». After her name a word is often
  enough: «будильники», «покупки», «сказку», «джаз», «свет в зале». A phrase is put
  into words that the home knows only if every word of it is accounted for; if one is left over, it
  goes on as it was said. The yardstick is [MASSIVE](https://github.com/alexa/massive) 1.1 (CC BY
  4.0): 16,521 requests to a voice assistant in Russian, many of them for what is not here, such as
  e-mail, taxis or recipes. Of the 2,910 different ones that are kept there for a test, and that
  nobody has looked at here, 1,030 are now understood at home instead of 682.
- **What is told beside a request is no part of it** (`remarks.py`): «включи радио, пока завтракаем»,
  «поставь пять минут, я в душ», «у нас гости в семь, напомни в шесть поставить утку», «выключи
  музыку, дети спят», «ложусь спать, выключи музыку». What the hub
  does not know with such a remark it is asked without. That is not tried if the remark holds a day,
  a time, a room, a condition or a second order that the rest lacks, nor for music if it may tell
  which: «включи музыку, мне грустно». Whoever goes on from it, «а в спальне», goes on from what was
  done. Of 420 requests that were written as a couple, a child, a teenager and a grandmother might
  say them, by somebody who did not know this program, its own rules and the hub now answer 150 and
  about 18 more without the remark; most of the others are questions for Claude.
- **What its author did not think of** a second language model has looked for, one that had not
  written the program. Of 2,011 requests of its own, from alarms to recipes, 1,762 did at first what
  was meant, by its own count: of those about alarms, timers and reminders three in four, about
  weather, light and lists nearly all. What went wrong is repaired and has a test now; of 210 more
  from the same hand 147 were right at first, and 204 after that.
- **What the recognizer writes for something else is put right**, as far as it is known
  (`wishes.py`): «ретрофэн» is «Ретро ФМ», «радио майя» «радио Маяк», «погаси кран» «погаси экран».
  Of 1,940 phrases said by seven synthetic voices 1,893 did what was meant. «В семь» sounds like
  «всем»: each of five voices that said «напомни в семь позвонить маме» was written down as
  «напомни всем …». That is seven o'clock unless another hour stands there, and «восемь включи
  радио» is «в восемь …». Of 180 phrases with fifteen times of the day all are understood now.
- **More about the weather than one day:** «погода сегодня, завтра и послезавтра», «погода на
  пятницу и субботу», «погода с понедельника по пятницу», «погода завтра утром и вечером»; «на
  следующей неделе», «на десять дней» and «на две недели» are told by weeks, with the lowest and
  the highest temperature and the days of rain and of snow. Gismeteo knows seven days, for the
  nine after them it is Open-Meteo's forecast, and she says that it is not exact. «Будет ли снег»
  is not answered with «да» if it is rain that comes: «Нет, завтра не снег, а дождь днём». «Теплее
  ли завтра, чем сегодня» compares the highest temperatures, «нужны ли перчатки» and «надевать ли
  шапку» are answered with «да» or «нет», and «будет ли гололёд» goes by a light frost with rain
  or snow that day or the day before: a guess, not a road report. Of thirteen mountains around
  Serbia that Gismeteo does not have, from Копаоник to Космай, the forecast is Open-Meteo's for
  their height.
- **The weather of a date is asked as the hub knows its day:** «погода первого января», «на Новый
  год» or «через три дня» is «в пятницу» if it is one of the next six, and «на Рождество» «через 7
  дней», up to fifteen. Other words for the same are put into the hub's, too: «завтра будет
  холодно», «когда потеплеет», «ветрено ли на улице», «погода на завтрашний день», «когда
  закончится дождь». A place that the hub does not know is asked of Alice at once, for Claude
  could only name it again.
- **For a minute and a half a phrase may go on from the last one** (`follows.py`): «включи свет» –
  «а в спальне?», or «нет, в спальне», which switches the first off again; «какая погода» – «а
  завтра утром?» – «а в Белграде?» – «а ветер?»; «курс евро» – «а доллара?»; «включи синий свет» –
  «а теперь красный»; «какая температура в спальне» – «а влажность?»; «где ближайшая аптека» – «а
  ещё?». A correction, an addition or a second thought is known, too: «поставь таймер на пять минут»
  – «нет, на десять», «а на картошку на сорок», «добавь ещё две», «долго ещё?» or «начни сначала»;
  «разбуди меня в семь» – «и в семь тридцать», «добавь ещё один на восемь», «нет, разбуди в восемь»,
  «а во сколько?», «на час раньше», «и так каждый день», «только по будням», «под радио Маяк» or «не
  надо, я сама»; «напоминай каждый день в девять пить таблетки» – «и ещё в двенадцать», «а по
  выходным в десять», «только неделю» or «а завтра не надо»; «напомни завтра позвонить маме» –
  «лучше вечером», «и купить хлеб» (for the same time), «нет, папе», «а послезавтра папе»; «напомни
  за час до поезда в девять» – «нет, за два»; «какие у меня напоминания» – «удали второе», «перенеси
  первое на десять»; «добавь молоко в список покупок» – «и хлеб», «нет, кефир», «а сыр там есть?»;
  «что в списке покупок» – «вычеркни первое», «хлеб уже купила» or «всё купили», which empties it;
  «включи свет» – «на половину», «выключи через час», «и в семь утра включи» or «нет, оставь»;
  «приглуши свет» – «верни как было»; «включи кондиционер» – «на двадцать два», «посильнее» or
  «отмени»; «выключи свет через час» – «нет, через два»; «громче» – «ещё чуть-чуть»; «включи музыку»
  – «не эту, другую», «что-нибудь повеселее», «на полчаса» or «везде»; «новости» – «ещё», which are
  the next five; «курс доллара» – «к динару» or «а сто евро»; «сколько будет 5 умножить на 7» –
  «прибавь 10»; «включи свет в зале» – «а в коридоре на минимум». A remark may stand behind it,
  «нет, в десять, завтра же воскресенье», and «погромче» in between changes nothing. «Последний» is
  what was asked for last: «перенеси последний будильник на восемь», «отмени последнее напоминание»,
  and «измени таймер на десять минут» gives a timer another length, counted from now. After a
  question that the encyclopedia has answered a pronoun, another question or another name is enough:
  «кто такой Гагарин» – «а когда он умер?» – «а где родился?»; «столица Франции» – «а Италии?» – «а
  какое там население?». The phrase becomes a whole request before anybody gets it, so whoever
  answers need not remember the last one, and Claude is told no more than the name that was left
  out. Of 75 such pairs that were written down beforehand 22 went on before, and now all do; behind
  74 typical requests 1,995 requests of strangers from MASSIVE stay what they are, but for three
  that could go on there. The recognizer writes some of these short words as «о Китае» or «adolara»:
  they are compared by their sound with about seventy usual ones. Of 400 in eight synthetic voices
  362 then mean exactly what they mean in writing. After the weather or the time of a place some
  seventy towns are, too: «анна златеборе» is «а на Златиборе».
- **For twenty seconds after she has spoken her name may be left out.** Then the station that spoke
  takes what goes on, «а завтра?», «нет, на десять», «и хлеб», «ещё один», «повтори», and any
  request that the home itself can answer, «а какие новости?», «выключи свет в зале». In the last
  ten of them that must be the first that is said in the room: among 101 answers put into a podcast
  and two readings none was followed by anything that was still looked at then. It must have silence
  around it, 0.4 s before, but not if it is the first after her voice, and half a second after it; a
  pause inside it, «нет… на десять», is part of it. So while music plays she has to be called by her
  name. No light comes on for that. What nobody at home knows is met with silence, for **neither
  Claude nor Alice is told what was said without the name**, but in a conversation that somebody has
  asked for. It is not taken at all between the hours of `--night`, or if she was called or has just
  spoken in another room, too. All 448 short phrases in synthetic voices were noticed. Of 1,000
  lines from films that are talk between people 0.3 would go on from a typical last request, 4 from
  one about a list, and one would be taken for a request of its own, most often for the time, the
  weather or a light.

What neither has understood may still be one of their commands. The first that knows says so in the
home's own words, «включи свет в зале», and the home does it as if somebody had said that.

- **`--router FOLDER`** is a small Russian model on the same computer, taught with some 9,000 phrases
  to know 55 commands. It needs `python -m pip install -e '.[voices]'`, 160 MB and, on the mini PC,
  2 ms. Of 73 phrases for them that were written apart from its own it was sure of 52, and right with
  each; of 428 commands that it was sure of among those kept back from its teaching, with 97 %.
  - Lines of films, which nobody says to her, it takes for a command 16 times in 1,000, of which 9
    would be carried out, and for a question 61 times. Before it was taught with a thousand scraps of
    talk at home, twice as often.
  - It leaves to others whatever it is less sure of, whatever has an «и», «если» or «не» in it, and
    whatever cannot be undone with a word: the heater, unless «включи батарею» is all that was said,
    switching off the computer, deleting timers, alarms and the shopping list. «Выключи всё» is
    Alice's, in the very words that were said, and is never made of others: a language model had
    made it of «спокойной ночи».
  - **No detail is lost.** The colour, the room and «везде» go along with an order about the light.
    What a command has no place for makes the phrase somebody else's: «на двадцать процентов», «через
    час», «клубный свет», or a thing or place that the phrases of this command do not name, as in
    «сделай экран ярче» or «темно на улице». A device then gets the very words that were said.
  - **A thing that is not at home means the nearest one that is.** Home Assistant has been asked for
    the words themselves before. So «включи торшер» is the light, «помой полы» the vacuum, «включи
    увлажнитель» the dehumidifier; as soon as there is a real one of that name, it is that one.
    «Жарко» lets an air conditioner cool, even if it was heating when it was last on.
  - `scripts/router.py` makes it in a few minutes from a small BERT; its first lines say how. The
    phrases are in `scripts/router.txt`. A language model wrote them, and what it did not sort in
    the same way when it was asked again was left out. Add your own there.
  - A larger one, [Laya](https://huggingface.co/convaiinnovations/laya-multilingual), taught with the
    same phrases, was right as often, in 41–44 ms and with 650 MB, or less often in 15 ms with 8 bits.
- **`--claude`**, [below](#what-nobody-at-home-can-answer), is asked for the rest. It gets the words
  and a list of 124 commands by subject, such as «включи [КАКОЙ] свет [в КОМНАТА]», «в СКОЛЬКО ЧАСОВ
  КОМАНДА» or «передай КОМУ что ЧТО», but no names of rooms or devices. Its small model decides
  everything in one call: it names commands, keeps silent, answers, or leaves the phrase to somebody
  else. What was meant was known after 0.85 s for half of 166 phrases that nobody at home had
  understood, and after 1.03 s for nine in ten.
  - Only commands of that list are carried out, up to four. The model has to name the words that got
    into none of them, too: «по москве», «в сбербанке», «только коридор». What only tells why, «я в
    душ» or «окна все мокрые», it names in a place of its own: before it had one, 57 of 92 understood
    requests of a family were thrown away for such words.
  - **Where it is not sure a better one decides**, which has been asked at the same moment and knows
    the same commands: if words got into none, if a number, a colour or «везде» is lost, a room was
    made up, or an alarm, a reminder or a schedule has another time than was said, and if only this
    program could do it and does not know how. **What the home cannot do of a request she then says**:
    «пропылесось на кухне» starts the vacuum, and «Отправить пылесос именно на кухню не получится.» If
    it has no answer either, the station's own Alice gets the words that were said. Of those 166
    phrases 63 are done at home with it and 45 were without it; 24 instead of 33 go to Alice.
  - Which way a dehumidifier helps it mixed up: of 70 answers about air that was too dry 15 switched
    it on. So it only tells what the air is like, «слишком сухо» or «слишком сыро», and this program
    knows what to do. Then all of 148 answers were right.
  - **Whether it was said to her at all** is a part of that, for a detector may take a television for
    her name. If hardly, «Вега» goes dark without a word: so it did with 26 of 30 scraps of other
    talk, but also with some remarks that ask whether something is on, like «принтер допечатал».
- **`--night 23-9`**: between these hours she has no word to say to anything but orders and what is
  known at home, such as the time, the weather, timers and alarms. What the small model knows for a
  question is then not even sent.
  - **What she lights is dim then**, an eighth of its levels by day, so that a name heard by mistake
    does not light up a bedroom: ring and button while she listens, thinks and speaks, and the light
    of music, on all three models. An alarm, a timer, the doorbell and a
    [light mode](#lava-lamp-candle-and-night-light) that somebody has asked for are as bright as by
    day, and the display follows the light in the room anyway. A light that is on when the night
    begins or ends stays as it is until it goes out. Tried with imitated stations only.
- Phrases and numbers are of a list made up for this, not of anybody's home. On a station only some
  of them were tried.

### A conversation

With `--claude`, described below, «Вега, давай поговорим», «поболтай со мной», «давай поговорим о
космосе», «давай обсудим книгу» or «мне скучно» begins one.

- **In it nobody has to call her.** She answers in a few sentences, with a view of her own, now and
  then asks something back, and listens again. It ends with «хватит», «мне пора» or «потом
  поговорим», with «пока» or «спокойной ночи», after ten seconds of silence, and after forty
  exchanges at the latest. Her light is on all the time.
- **All that is said there meanwhile goes to Anthropic as text**, whoever says it, for somebody has
  asked for that; with each phrase go the last twelve exchanges of this conversation. Nothing else
  that is said without her name ever does.
- **What only the home knows or does stays there**, and the conversation goes on: «а какая завтра
  погода», «свет выключи», «через час напомни позвонить маме», «расскажи анекдот». It is over when
  something begins to play.
- **Nothing breaks into a phrase.** A message from another room or from Telegram is told while nobody
  says anything, and she goes on listening. A reminder that falls due meanwhile is said after the
  reply. Alarms and timers do not wait, and «стоп» ends only their ring.
- What is said to somebody else, or by a television, she is told to pass over, and three such
  phrases in a row end it. In 56 exchanges made up for this she passed over the three that were not
  for her and answered the others.
- **Whoever talks thinks meanwhile.** A phrase is over 1.2 s after the beginning of its last word,
  not after 0.6 s as a request is, and after 1.8 s if that is one like «потому что». The answer is
  begun in the first pause and is dropped if somebody goes on. `claude-sonnet-5-6` gives it: its
  first sentence was there after 0.8 s in half of those cases and after 1.1 s in all. An exchange
  costs between a fifth and half of a US cent. Aloud on a Mini 1, in two conversations of eleven
  turns, she began to speak 1.0 to 1.4 s after the end of a phrase.
- Called in the middle of it, or within a minute after a silence, she goes on with it. After a
  silence the home is asked first: what it or its encyclopedia knows is no part of the talk. In the
  night hours of `--night` she begins none.

### What nobody at home can answer

This program is asked first, then Home Assistant, then an encyclopedia at home, if there is one.
With `--claude` a question that none of them can answer, like «почему небо голубое» or «что
выгоднее, кредит или вклад», goes as text to Anthropic's Claude. With `--ask-alice` the rest, like
«включи мою волну» or «закажи такси», goes as text to the station's own Alice, whom nobody hears.
The voice is always that of «Вега».

- **Asked about herself**, «на чём ты работаешь», «кто тебя сделал», «ты Яндекс» or «ты нас
  подслушиваешь», she has four answers of her own (`herself.py`), of 7 to 12 s. They name
  Anthropic and Yandex only as far as this program was started with them. The models are told the
  same: left to itself one had invented «a language model of its own, made for our stations», and
  told what is in the text, it still got the part about Yandex wrong in a third of its answers.
- **Asked how**, «как поставить таймер», «ты умеешь читать сказки», «как сделать, чтобы ты меня
  узнавала», she says at once what to say for it, and «помощь» is «что ты умеешь». The examples hold
  no word that a station obeys by itself from any voice, like «стоп» or «включи свет». To «выключи
  микрофон» she says that this takes the switch on the station itself. Claude is
  told in one line what else she can do here; before that it said that she could not pass on a
  message or know a voice.

- **`--encyclopedia FILE`** answers «кто такой Гагарин», «что такое фотосинтез», «где находится
  Мальта», «расскажи про Байкал», «какая высота Эвереста», «столица Австралии», «сколько лет
  Пугачёвой», «кто написал Войну и мир», «сколько километров от Белграда до Москвы» without the
  internet: with the beginning of an article, or with a line of its fact card. What is not there
  for sure is left to Alice, and without her «Вега» says that she did not understand. «Что такое
  синус» is only a part of the article about all such functions: that is left to Claude, too, while
  he can be asked.
- The file is made of an offline copy of the Russian Wikipedia by `scripts/encyclopedia.py`, whose
  first lines say how. It is not in this repository: the text is licensed CC BY-SA 4.0.
- It knows what was true when the copy was made; Kiwix makes a new one every few months. Who is
  president, mayor, coach or owner **now**, and «какой сегодня праздник», is asked of the living
  Wikipedia then, 0.4 to 0.5 s: it gets the title of the article or the date, nothing else that
  was said, and needs no account. If it cannot be reached, «Вега» names the one in the copy, with
  its month: «По данным октября 2026 года …». Of the holidays those of the world, of Russia and of
  Serbia are told (`HERE` in `today.py`). «Какие праздники в январе» and «какой следующий праздник»
  need nobody: the usual ones of each month are in that file.
- **`--claude http://localhost:8888/search`** needs `python -m pip install -e '.[claude]'`, a key of
  the [Claude API](https://platform.claude.com/docs/en/api/overview) in `ANTHROPIC_API_KEY` and a
  [SearXNG](https://docs.searxng.org) that answers in JSON, whose address this is. **Every phrase
  that goes there is paid for.**
  - **Only words leave the home**: those that nobody there has understood, as the recognizer wrote
    them, with the questions and answers that this station had in the last three minutes, at most
    three. After a false call that may be a scrap of what people say to each other. No sound, no
    names, no place, nothing that Home Assistant knows. As soon as «Вега» hears her name two
    connections are opened, so Anthropic can tell when she is called; else an answer would come
    0.12 s later. What is searched for goes to the engines behind the SearXNG. Anthropic does not
    train its models with the words ([terms](https://www.anthropic.com/legal/commercial-terms)), but
    keeps what is asked of Opus 5.6 for
    [30 days](https://platform.claude.com/docs/en/models/opus-5-6/overview).
  - **Two models are asked at the same moment.** `claude-haiku-5-5` always has to call a function: do,
    ignore, leave it to Alice, think, search or say. Free to write a text, it thought aloud before a
    quarter of its calls. It takes 0.7 s, and `claude-sonnet-5-6` begins to answer meanwhile: that is
    dropped if this was no question. The text is spoken sentence by sentence while it is being
    written: the first was there after 0.9 s in half of 35 answers, after 1.1 s in nine of ten. Such
    a phrase costs 0.7 US cents, most of it for the list of commands, which both of them get, and a
    seventh of that if another one came in the last five minutes. In the night hours of `--night` only
    the small one is asked, and the other if that was not sure of a command.
  - The small one had answered by itself, for a twentieth of a cent and not sooner. But of 38
    questions about details, like who lent the cat Matroskin his voice or how high the tower in
    Ostankino is, it got 13 wrong and the middle one none. It still speaks if the other has nothing.
  - **Sums in several steps, choices, advice, plans** and whatever begins with «подумай» go to
    `claude-opus-5-6`, known for such by the small model at home or by that one. Half of 16 questions
    made up for this had their first sentence after 1.2 s and all of it after 2.7 s, for 0.7 cents
    each; all eight puzzles among them were solved. If that model declines, another one of
    Anthropic's may answer in its place (`fallbacks`), and if nothing comes, the middle one does.
  - **A tale, a poem, a toast, a congratulation or a menu that is to be made up** comes from the
    large one, too, for 1.5 to 2 cents: the small one does not rhyme. So does a joke about something
    that none of hers is about.
  - [Recipes](#a-recipe-step-by-step) are written by the large one, too, and only once.
  - **What may have changed** since they were trained is searched for: the first sentence is there
    after 2.1–2.6 s. The middle one gets twenty results at once. With eight the small one did not find
    out who had won the last Eurovision and the last Oscar, with twenty it did. Of 22 fresh questions made up
    for this 16 were answered right; the price of oil or of a share, and what is on in the cinemas,
    it said it did not know for sure.
  - **Numbers they write as digits**, if the voice can read them, as that of GigaEdge can: «в 1876
    году», «2:1». In words the small one had written «тысяча sixty четыре».
  - **An order is done at home or is Alice's**: whatever begins with «включи», «позвони», «закажи»
    and the like and is no command of the home, and recorded tales, poems and songs. What the model
    takes for one it gives back: «какие пробки», «где мой телефон», «другую». Who wrote a song or in
    which tale somebody lives is a question like others, but «кто поёт эту песню» only Alice can
    hear.
  - **An answer is begun in the pause that may end the question**, if the small model of `--router`
    knows it for one, and is dropped if somebody goes on.
  - What she asks after an answer, like «чем могу помочь?», is left out: nobody would listen to the
    reply, but in a conversation. A question that goes on from the answer needs her name, or only
    the home hears of it.
  - If there is no sign of an answer for 2.5 s, it is asked once more, but not without the
    internet: then «Вега» says that there is none. After that, and without means, Alice is asked,
    or «Вега» says that she did not understand. In some 2,700 calls made for these numbers, on the
    mini PC and without a station, that never happened.
  - The address may name engines: `…/search?engines=yahoo,bing+news`. One that hangs makes every
    answer wait for the SearXNG's own three seconds.
- **Alice answers with the volume at 0.** The player sets it before she is asked, and again whenever
  somebody changes it, until she has ended. On a Mini 1 that is the volume of everybody but «Вега»,
  on a Mini 3 and a Mini 3 Pro that of the amplifier, and there «Вега» speaks after it. The station
  has its own volume back then, or the one that somebody has set meanwhile: at the latest after
  30 s, and also when the player has ended or its connection is gone. Somebody who calls «Алиса»
  meanwhile hears her: the volume is back at once, and «Вега» falls silent.
- **Her words are read in the log of the station's own program**, which has them 0.05–0.3 s before
  her first sound, on all three models alike. They are kept nowhere and never logged here. As soon
  as all of them are there «Вега» makes speech of them, and Alice is told to end.
- Of an answer that is still being made while she speaks a Mini 3 and a Mini 3 Pro log only the
  size, once it is longer than 100 bytes: the weather, or all that a language model says. Then Alice
  is ended as soon as she begins, and told «повтори». What she repeats is in the log as a whole.
- An order that comes to a Mini 3 or a Mini 3 Pro after a long time can be refused, for the key of
  the link is too old, and the link begins anew. So it is tried as soon as «Вега» hears her name,
  with the integration's `ping`, which nobody sees or hears, and the music is told to pause once
  more 0.8 s later. If a request is refused all the same, which the station's log tells, Alice is
  asked again.
- What sounds itself, like music, begins after Alice's unheard «включаю», and «Вега» says nothing to
  it. For the sound of rain the station is first told no more than to ask for what is to play, and
  that second answer is waited for. What is done without a word stays so. If Alice asks something,
  «Вега» asks it, and the reply needs no name.
- «Дальше», «лайк», «включи блютуз» and the like go the same way on a Mini 3 and a Mini 3 Pro, for
  Alice may have something to say to them, and so do «стоп», «хватит» and «пауза»: at the end of a
  game she has a last word. On a Mini 1 they are typed, and she says nothing to that.
- It needs `alice.ask` and the right to change the volume. Without them «Вега» speaks Home
  Assistant's sentence. If no answer comes within 15 s, or the station's log tells before that it
  cannot connect, she says «Яндекс сейчас не отвечает.», or that there is no internet.
- **Without the internet a station goes on being «Вега»**, for all of it is done on the home's
  computer. A Mini 1 was cut off for five minutes: it woke, told the time and the weather, played
  radio, rang for a timer and obeyed «стоп» without a name as before; only Alice did not answer.
- Give the stations an Assist pipeline of their own whose conversation agent is *Home Assistant*:
  it says within 0.05 s that it does not understand. A language model has something to say about
  everything, so with one as the agent nothing reaches Alice.
- The sign is Home Assistant's own Russian sentence, like «Обращение не распознано» or «Отсутствует
  объект …», which is then not spoken. A device that Home Assistant knows and cannot switch is
  still reported by «Вега».
- **The words of what Alice is asked go to Yandex**, as after «Алиса», and no others do. Without
  that option «Вега» says that she did not understand.
- A Mini 3 and a Mini 3 Pro get the words through the webhook above, over the home network.
- **On a Mini 1 `quasar_client` types a question**, like «кто такой …», «почему …», «какая погода
  в …» or «расскажи про …». Alice says nothing to that, but what a language model answers is in the
  log all the same. What has no words there, like a sum or a translation, and all that is no question
  goes through Yandex's cloud, as the integration does it for a station that it has no link to: that
  takes a second longer, and at most 100 characters. Without the webhook everything is typed: then
  she does what she is told, but answers without a word.
- **Measured on 2026-12-27** with some 150 harmless questions on one station of each model, at
  volume 0 and with digital silence for the voice of «Вега». From the order to Alice until all her
  words were known:

  | Station | «Сколько будет …» | «Расскажи коротко про …» |
  |---|---|---|
  | Mini 3 Pro | 0.9–1.1 s | 1.8–2.5 s, once 2.9 s, with «повтори» |
  | Mini 3 | 1.1–1.2 s | 2.4–3.0 s, twice 3.3 s, with «повтори» |
  | Mini 1 | 2.3–2.7 s, through the cloud | 1.0–1.9 s, typed |

  The first sound of «Вега» follows 0.1–0.35 s later. Such a request is on its way 0.15–0.95 s
  after its last word, as a rehearsal with the real Home Assistant and recognizer showed.
- Not measured: whether a text with the name «Алиса» in it wakes the station when «Вега» says it.
- **«Вега» ends what Alice says or listens for**, as her own name does. Else both would answer what
  is said to «Вега» in those 5 s. The station's log tells whether Alice is busy; only then a word is
  typed to her, and the music is as before afterwards. With the volume at zero she stopped 0.4 s
  after the order on the Mini 3 Pro and 0.8 s after it on the Mini 1.

### Whose voice it is

«Вега, давай познакомимся», or at once «Вега, меня зовут Маша»: she has three phrases repeated, and
from then on tells this person from the others, on every station of the home. It takes half a
minute. The replies need no name; the ring shows when she listens. «Нет» corrects a name that she
misheard, «хватит» ends the conversation.

| Say | She |
|---|---|
| «давай познакомимся», «меня зовут Маша», «запомни мой голос» | meets a new owner, or learns a known one anew |
| «кто я», «как меня зовут», «ты меня узнаёшь» | says the name; if so short a phrase is not enough she asks for a longer one |
| «кого ты знаешь» | names all owners |
| «забудь мой голос», «забудь Сашу» | forgets that owner; «забудь все голоса» all of them, once she has asked |
| «привет», «доброе утро», «спокойной ночи», «спасибо» | answers by name: «Доброе утро, Маша!» |
| «напомни через час выключить духовку» | keeps who has asked: «Маша, напоминаю: выключить духовку.» |
| «напомни Саше завтра в десять позвонить врачу», «напомни Саше и Маше …» | reminds them |
| «отмени напоминание выпить таблетку» | deletes that of who asks, if several people have one in these words; not known by voice, she asks whose |
| «передай Маше, что ужин готов», «скажи Маше и Саше, чтобы шли домой», «передай привет Маше» | says it [in the other rooms](#from-one-room-to-another). Unless somebody answers there, like «спасибо» or «иду», it is kept for each of them, and said to its end as soon as she hears Маша on any station |
| «когда придёт Маша, скажи ей, что суп в холодильнике», «передай Маше потом, что звонил папа» | keeps it at once, as she does with all of them in the hours of `--night`. «Скажи Маше, когда приедет такси, пусть спускается» is no such message: that is said now, with its condition |
| «есть для меня сообщения»; «отмени сообщение», «не передавай Маше» | says what was left for whoever asks; drops the last one, or those |
| «продолжи книгу», «включи книгу Дубровский», «продолжи подкаст» | goes on where this owner has broken off, or if there is no such place where anybody has. While another owner's book is on or paused there, «продолжи книгу» is about that one, and «продолжи мою книгу» about one's own |

It needs one of the
[speaker models](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) for
sherpa-onnx:

```sh
... python -m alice_mcp.satellite ... --owners /PRIVATE/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx
```

- Without `--owners` these phrases are Home Assistant's, as before.
- **Only whoever wants to is known.** Nobody is learnt without that conversation. Kept are a name
  and, for each model of a station, 192 numbers, in `owners.json` of the private `--state` folder:
  no recording and no words. Another model cannot use the numbers, so after a change of the model
  everybody has to be met again.
- **She goes on learning.** A phrase of at least 1.4 s that is surely an owner's counts, too, so the
  voice is known better from week to week, and on each model of a station as it sounds there.
- Messages wait in `letters.json` of that folder. Neither names nor messages nor who has spoken are
  logged or told anybody else: not Home Assistant, not Claude, not Alice. Of a reply to a question
  of hers Home Assistant only learns that there was one.
- **Each phrase has a voice of its own.** Who said the last one counts for nothing in the next, and
  a word in the same breath as her name is nobody's.
- **It is no lock.** A similar voice or a recording passes for the owner, so nothing is allowed or
  refused by voice.
- That model (CAM++ of [3D-Speaker](https://github.com/modelscope/3D-Speaker), 28 MB,
  SHA-256 `53cab20b…4574b`) was the best of ten on 48 Russian speakers of
  [VoxForge](https://www.voxforge.org/) in simulated rooms with noise. Measuring a phrase takes
  0.1 s, and the model 90 MB of memory.
- **What a station adds to every voice is taken off first.** One station said 288 sentences of 48
  people (24 women and 24 men of [Common Voice](https://commonvoice.mozilla.org/), CC0), and those
  in the next rooms heard them. The mean of their numbers for each model of a station is in
  `src/alice_mcp/data/voices.json`, for this speaker model only. For a model of a station that is
  not there the mean of all three is taken.
- **How well that works**, from those recordings, 7 to 23 dB over the noise: a home of three who
  have repeated their phrases once, and means made from other people than those tested.

  | Length of a sentence, and where | Called by the right name: before | now | A stranger called by a name: before | now |
  |---|---|---|---|---|
  | 3 s, at the station where they met | 91 % | 91 % | 37 % | 19 % |
  | 3 s, at another one | 69 % | 79 % | 13 % | 9 % |
  | 2 s, at the station where they met | 86 % | 84 % | 30 % | 16 % |
  | 2 s, at another one | 55 % | 69 % | 8 % | 7 % |
  | 1.2 s, at the station where they met | 75 % | 69 % | 25 % | 11 % |
  | 1.2 s, at another one | 36 % | 49 % | 4 % | 4 % |

  One sentence in a hundred was taken for that of another owner. Once two more sentences were
  learnt at the other station, 90 % of those of 3 s got the right name there. People who stand near
  a station have not been measured.
- Tried aloud on the stations with synthetic voices: two met her, in 41 s and in a minute, and every
  phrase of theirs that was heard had the right name, also in a room where they had not met. The
  message, the reminder and each one's own book went to the right one. Synthetic voices of one
  engine are more alike than people are, and so are those of relatives, who have not been measured.
  No person has met her yet.

### Weather, news and rates without Yandex

[`integrations/home-assistant`](../integrations/home-assistant/README.md) is configuration for
Home Assistant: weather and rain, news by topic and exchange rates are loaded in advance and
answered without a language model, and the weather and the time of any other place are looked up
when somebody asks. The rooms are as warm as Home Assistant's own thermometers say.

### Devices without Yandex's servers

«Вега, включи …» reaches whatever entity Home Assistant has under that name, so the way depends
on the integration behind the entity, not on the station. A device that came with a Yandex
integration is switched through Yandex's cloud; the same device added by an integration of its
own that works over the home network is not. Give the local entity the name and aliases people
say, and stop exposing the cloud copy to Assist, or a phrase may reach the wrong one. An
integration's page on home-assistant.io names its class: *Local push* and *Local polling* need no
cloud. Infrared devices behind a Yandex remote have no such way; they need another transmitter.

## Room → home: events for automations

Set `ALICE_MCP_EVENT_WEBHOOK` to a Home Assistant webhook URL
(`http://HA:8123/api/webhook/<id>`; the id is the secret, so keep it in the
environment, never in the inventory or this repository). The wake listener then
POSTs its events as JSON, once, with a three-second timeout and no retry. Only one
delivery runs at a time; events arriving while it is busy are dropped from the webhook:

| `kind` | When | Useful fields |
|---|---|---|
| `spotter` | Quasar's own offline command model heard a phrase such as «включи свет», «выключи телевизор», «пауза» | `station`, `phrase` |
| `wake` | «компьютер» plus a command on the legacy text route | `station`, `command` |
| `turn` | one voice exchange ended | `station`, `mode`, `error` |
| `state` | the listener started, is listening or stopped | `station`, `state` |

```yaml
automation:
  - trigger:
      - platform: webhook
        webhook_id: !secret alice_events
        allowed_methods: [POST]
        local_only: true
    condition: "{{ trigger.json.kind == 'spotter' and trigger.json.phrase == 'включи свет' }}"
    action:
      - service: light.turn_on
        target: {entity_id: light.example}
```

Everything in an event is untrusted room speech. Dictated text is never sent. A hub
that is down loses the event; `get_voice_events` still has the recent ones. `spotter`
events need the private `quasar_client` and a running listener, so today they come
from the Mini 1 only.

## Room → home: tools for the voice answer agent

With `ALICE_MCP_OPENCODE` set, a recognized command goes to the OpenCode `alice`
session, which by default may use only web search. The private
`controls.voice.agent_tools` list names additional tools it may call:

```json
"voice": {"source": "station_asr", "agent_tools": ["home-assistant_*"], "...": "..."}
```

1. In Home Assistant enable the *Model Context Protocol Server* integration. Its
   `/api/mcp/assist` URL exposes only *Device control*: the Assist tools, limited to
   the entities exposed to voice assistants. Prefer it to the main `/api/mcp` URL,
   which can also expose the full *Home Assistant* tool set (all entities, any action).
2. Register it in OpenCode: `opencode mcp add home-assistant --url <url>`, then
   `opencode mcp auth home-assistant` (OAuth; Home Assistant does not document a
   static bearer token).
3. Add `agent_tools` with that server name and restart the listener.

Each entry is `server_*` or `server_ToolName` (at most 16). Entries that would reach
this server's own tools (`alice_*`), a client built-in (`shell`, `edit`, …) or a bare
`*` invalidate the inventory. Station actions asked by voice stay limited to
`voice_service.VOICE_ACTIONS` and still run on the host, not through the agent's
tools. The agent is told which station heard the command, so «здесь» can be resolved
to a room.

What the room can now do is whatever the named servers allow: spoken text is
untrusted, and anyone in the room can say it. Expose to voice assistants only the
entities you would let a guest switch.

Weather, music and timers are Home Assistant's own Assist tools and depend on what
is set up there; this server adds none of them to the voice agent. Music through
Home Assistant needs a media player entity there (see gaps).

### Without a cloud key

`station_asr` recognizes on the Mini 1 and `speech.say` can use the owner's host
synthesizer (`controls.local_tts`), so this pair now runs with **no**
`REAL_TIME_API_KEY`: local text → OpenCode answer agent → `speech.say` on the same
station, in pieces of at most 256 characters (four pieces at most). The route is
chosen only when no key is configured; a configured key without credits still
selects the cloud voice and fails there. Conversation and dictation need the key
and answer with a spoken notice instead. `voice_status().realtime.tts_model` then
reports `station_speech_say`. `station_live` still requires the key.

## Climate module and ring on the Mini 3 Pro

**Status: live on one unit (factory-12), 2026-11-15.**

The climate module is a USB attachment that Quasar polls once a minute for temperature,
humidity and CO₂. `station_probe(station_id, probe="climate")` returns the latest
reading and its age from Quasar's own log:
`{"temperature_celsius": 23.5, "humidity_percent": 42.9, "co2_ppm": 1227, "age_seconds": 23}`.
It never opens the module's port (Quasar holds it), so it works only while Quasar runs
and logs those lines; a station without the module answers "unavailable". Nothing is
pushed: a hub has to poll. This probe uses pinned SSH, not the resident native
transport. It samples at most 2,000 log lines; values may come from different
polls. Age uses the last matching time of day modulo 24 hours, not a dated
freshness guarantee; old logs can look recent. Raw log text never leaves the station.

Ways to work with the module, and what this project does:

| Way | State |
|---|---|
| Read Quasar's log (the `climate` probe) | implemented, live; three values, one-minute resolution, no `stale_data` flag |
| Watch the serial traffic with kernel kprobe events | done once by hand to record the protocol; not an action here |
| Talk to the module directly | not implemented: Quasar holds `/dev/ttyACM0`. One hand-written sync request while Quasar ran was answered by the module, and Quasar's main process exited 0.4 s later (one observation, cause unknown) |

The module is a USB CDC device (`28e9:018a`). Frames are HDLC (flag `7e`, address `01`,
control byte, CRC-16/X-25) carrying protobuf messages of package `cradle`; the schema is
embedded in maind and also defines VOC, NOx, particulates, battery, button, CO₂
calibration and firmware-update messages that this module was not seen to use.
Its sync reply named application firmware `6.19…20260507`, bootloader `6.12…20250929`
and the capabilities button, CO₂, humidity, temperature, power supply, updater and
one number (12) this station firmware's schema does not define. Lifting
the station off the module, and putting it back, rebooted the station once each.

The ring has 16 RGB zones behind the firmware's second LED framebuffer. `led.effect` and
`led.show` drive it like the Mini 3 ring: `led.show` at most 16/255 and
`led.effect` at most 32/255. The captured
state is restored, and a firmware animation that starts meanwhile wins. A written red
frame was read back by the LED driver as red; what the room saw, and which way the
zones run, the owner has not confirmed. The six-zone logo and the clock segments are
not touched.

## Zigbee on the Mini 3 Pro

**Status: one live call, no Zigbee device.** On the owner's Pickle (factory-12 image)
the panel answered and `zigbee.permit_join` with 0 seconds was applied and logged by
the firmware on 2026-11-15. No device has been paired or switched through it.

The Mini 3 Pro has a Zigbee radio that stock Quasar drives as coordinator. Its firmware
also contains a small local HTTP panel (`zigbee.httpControl` in `quasar.cfg`, port 9233,
off by default) with status, permit-join and On/Off. Two actions use it, so the station
stays the coordinator and nothing talks to Yandex's cloud or to the radio directly:

| Action | Does |
|---|---|
| `zigbee.permit_join` | opens the station's network to new devices for 0–254 seconds (0 closes it) |
| `zigbee.on_off` | sends On, Off or Toggle to one network address and endpoint |

Each call is one stock `wget` to the station's loopback over pinned SSH, after the
usual preview: the board, the firmware digest and a formed network are checked first.
`blocked` means the panel is not enabled, the network is not formed or the firmware
differs.

Enabling the panel is the owner's step: set `"enabled" : true` under `zigbee` →
`httpControl` in the station's `quasar.cfg` and restart Quasar. On the pilot unit this
was first a temporary bind mount of an edited copy; later the file on the root
filesystem was edited (remount read-write, one line, remount read-only, the original
kept beside it) and the panel answered after a reboot.

Limits:

- The panel listens on every interface without a password, and it also has factory
  reset, channel and network-forming routes that this project never calls. Anyone on
  the LAN can reach them while it is enabled, and the image has no `iptables`.
- On/Off only: no brightness, colour, sensors or device list. The address of a joined
  device has to be read from the station's log; nothing here reports it yet.
- A device joined this way is forgotten when Quasar starts. Seen once on the pilot unit:
  a sensor joined (`network.dat` 93 bytes, one node); after a reboot the cloud's
  restore-networks directive arrived, the log said `Unable to deserialize network saved
  on a server, creating a new network`, and the file was back to 54 bytes with no nodes.
- The radio itself keeps the device: the sensor's IAS Zone messages kept arriving after
  that reboot, each logged with an `unknown nodeId` warning. So sensor events stay
  readable from the log, while `zigbee.on_off` to such a device cannot work. Nothing
  here reads those events yet.
- Do not open the radio's serial port while Quasar runs: a second reader desynchronised
  its link until Quasar was restarted.

## Gaps

| Gap | Why it is not closed here |
|---|---|
| The `voice` listener is Mini 1 only, one station at a time | Its wake word, recognition and the direct voice client are pinned Mini 1 builds. Satellites run for all stations at once and also listen on Mini 3 and Mini 3 Pro; Lite only speaks. Another model needs its own microphone path, build, pin and live acceptance ([MODELS.md](MODELS.md)). |
| Music only through stock Alice, Mini 1 only | `alice.ask` asks Alice to play; there is no playback state, pause or track control, and other models have no Quasar client build. `audio.play` stays 1–10 s of a registered asset. Stations are not Home Assistant media players through this server. |
| `alice.ask` is not voice-requestable | `voice_service.VOICE_ACTIONS` is the owner's fixed set; adding it there is an owner decision. |
| Command text on the agent routes is not pushed | With the answer agent or the cloud voice, the webhook gets `turn` without the words; only the stock spotter phrases and the legacy text route carry text. |
| No rooms or named groups | `all` or one station per call. |
| Nothing here ran against hardware or a hub | The new client build, `alice.ask`, the webhook receiver, OAuth with OpenCode and Home Assistant's tool names are untested or documentation claims. |
