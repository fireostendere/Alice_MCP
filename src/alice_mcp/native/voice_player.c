/* The satellite's player (docs/SMART_HOME.md): it waits on a station, loaded, and plays what
 * comes over standard input while the rest of it is still being made.
 *
 *     voice_player LOG LIBASOUND [own]
 *
 * Input: a letter, a little-endian 32-bit number and, after 'A', that many bytes.
 *     B rate   an utterance begins: mono S16, which goes out at 48 kHz
 *     A bytes  some of it
 *     V value  this loud until it ends: the mixer's value, and in the upper half the one that it
 *              takes the place of (ANY: whatever it is, and whoever else sounds). One more in
 *              the middle of it is there to stay
 *     E 0      this was the end of it
 *     F 0      silence, now; what still comes of it is dropped
 *     D 1      on a Mini 1 all other programs become softer, until D 0
 *     S secs   nobody is heard, but on a Mini 1 she is, until S 0 or for so long at most
 *     G dB     this player alone is so much softer from now on: it plays music behind a voice
 *     W 1      everything is heard, but what S tells of LOG comes, too, until W 0
 *     L 1      this player alone tells the station's lights how loud the music is, until L 0. A
 *              Mini 1 has no such program: there it lights the ring itself, in the colours of C
 *     C bytes  so many bytes: what its six lamps show at their brightest, blue, green and red of
 *              each, every 40 ms another 18, over and over
 *     M bytes  so many in the lower half: what they show while no music is heard, 18 going over
 *              into the next in as many milliseconds as the upper half says, until M 0. L 0 is
 *              for that, too
 *     K 0      the host is still there
 * Output, one a line: ready, then for every utterance playing and done, cut or failed, and
 * between them what Quasar's own quick words did: hushed, louder, quieter, and pressed for its
 * button, which ends the sound, too, unless W tells of it. Besides, level and the mixer's value at
 * first and whenever somebody else has changed it, and loud and its value when that of V is in
 * force. After S it says silent, and until the end of that everything that Quasar writes into
 * LOG: log, the number of bytes and, on the next line, these.
 *
 * The card is open only while something sounds. The end of the input ends the sound. It must
 * never be killed with the card open: the next sound of the station would not begin (see
 * `awake`). No capture.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/i2c-dev.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <sound/asound.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

enum {
    OUT = 48000,
    /* Samples: 11 s at the highest rate. The host sends 5 s ahead.
     * shortcut: by its own clock, so after a day or more of radio without a pause this may be
     * full, and the host begins anew with a short gap; tell it what waits here if that is heard. */
    RING = 1 << 19,
    TAPS = 32,
    LEAD = (TAPS / 2 - 1) * 2, /* Bytes of silence, so that the first sample is heard whole. */
    PHASES = 320, /* 48000 / 150: what 22050 Hz needs. */
    PART = 480,
    LAMPS = 18,
    ANY = 0xffff
};

#ifndef LIGHTS
#define LIGHTS "\0alice-lights" /* The name of a socket that is no file. */
#endif

/* What Quasar itself plays through on a Mini 1 (`asoundrc` of its library), without its softvol:
 * there every program turns itself down by the station's volume, and this one does so in `share`.
 * The default device there is another one. */
static const char route[] =
    "pcm.alice_playback { type plug slave.pcm { type dmix ipc_key 1024 slave { "
    "pcm { type hw card 0 device 0 } rate 48000 format S16_LE period_time 0 period_size 1024 "
    "buffer_size 8192 } bindings { 0 0 1 1 } } }";

typedef struct _snd_pcm snd_pcm_t;
static struct {
    int (*update)(void);
    int (*top)(void **);
    int (*input)(void **, const char *, long);
    int (*load)(void *, void *);
    int (*open)(snd_pcm_t **, const char *, int, int);
    int (*open_lconf)(snd_pcm_t **, const char *, int, int, void *);
    int (*set_params)(snd_pcm_t *, int, int, unsigned, unsigned, int, unsigned);
    long (*avail)(snd_pcm_t *);
    long (*writei)(snd_pcm_t *, const void *, unsigned long);
    int (*prepare)(snd_pcm_t *);
    int (*drop)(snd_pcm_t *);
    int (*close)(snd_pcm_t *);
} alsa;
static void *own; /* The route above, or the station's default device. */
static snd_pcm_t *pcm;
static long memory, silent; /* What the card holds, and the silence behind the last word. */
static double moved;

static union { int16_t at[RING]; unsigned char bytes[RING * 2]; } ring; /* Little-endian, too. */
static uint64_t in, out; /* Bytes that came and samples that went: music may last for days. */
static float filter[PHASES][TAPS];
static unsigned rate, up, down, phase;
static bool speaks, ends, flows, heard;
static size_t enough; /* Samples that must wait before the sound begins. */
static float aim = 1, gain = 1; /* As G says, and on the way there. */
static bool shines; /* As L says: voice_lights.c listens, if it runs there. */
static uint64_t shone; /* Samples whose light has been told. */
static int lamp;
static unsigned char colours[1000 * LAMPS]; /* As C says. */
static size_t coloured; /* Bytes of them. */
static unsigned char mode[1500 * LAMPS]; /* As M says. */
static size_t moded;
static unsigned pace;
static bool stays, fresh; /* It is what the ring shows; it has just come. */
static uint32_t left; /* So many bytes are still to come, */
static unsigned char *place; /* of a light to this place, NULL for sound. */
static int bus = -1; /* The ring's chip. */
static bool lit; /* By this program. */
static double foreign; /* Until then the ring is Quasar's. */
static long shown, first; /* The volume at the last look, and when this utterance began. */

static int mixer = -1;
static struct snd_ctl_elem_value volume; /* By its name. */
static unsigned channels;
static long told = -1, wish = -1, instead, mine = -1, before; /* What V has set, and what was. */
static double held; /* Until then nobody else changes it. */
static bool others; /* Something sounded already. */
static long turned = -1, low; /* The volume before the others were turned down, and since. */
static bool softer; /* As D says. */
static double alone; /* As S says: until then, 0 for not. */
static bool watched; /* The kernel tells of every change of the volume. */

static const char *journal;
static int ear = -1, tap = -1; /* For the quick words, and for all of it. */
static char line[4096];
static size_t length;

static volatile sig_atomic_t over;
static void end(int number) { over = number; }

static void say(const char *text) { dprintf(STDOUT_FILENO, "%s\n", text); }

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

static bool load(const char *library, bool mini1) {
    void *lib = dlopen(library, RTLD_NOW | RTLD_LOCAL), *config = NULL, *text = NULL;
    if (!lib) return false;
#define LOAD(target, name) \
    do { \
        *(void **)(&alsa.target) = dlsym(lib, name); \
        if (!alsa.target) return false; \
    } while (0)
    LOAD(update, "snd_config_update");
    LOAD(top, "snd_config_top");
    LOAD(input, "snd_input_buffer_open");
    LOAD(load, "snd_config_load");
    LOAD(open, "snd_pcm_open");
    LOAD(open_lconf, "snd_pcm_open_lconf");
    LOAD(set_params, "snd_pcm_set_params");
    LOAD(avail, "snd_pcm_avail_update");
    LOAD(writei, "snd_pcm_writei");
    LOAD(prepare, "snd_pcm_prepare");
    LOAD(drop, "snd_pcm_drop");
    LOAD(close, "snd_pcm_close");
    if (alsa.update() < 0) return false; /* Read now, not when she begins to speak. */
    if (!mini1) return true;
    if (alsa.top(&config) < 0 || alsa.input(&text, route, (long)strlen(route)) < 0 ||
        alsa.load(config, text) < 0) return false;
    own = config;
    return true;
}

/* The station's volume. Set here, it changes without a click or a number. Quasar keeps its own
 * idea of it and does not mind; its «smart volume» is such a change, too. */
static void find_volume(void) {
    static const char *const names[] = {"Master Playback Volume", "Master"};
    mixer = open("/dev/snd/controlC0", O_RDWR | O_CLOEXEC);
    for (size_t i = 0; i < 2; i++) {
        struct snd_ctl_elem_info about = {0};
        about.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
        strcpy((char *)about.id.name, names[i]);
        if (ioctl(mixer, SNDRV_CTL_IOCTL_ELEM_INFO, &about) ||
            about.type != SNDRV_CTL_ELEM_TYPE_INTEGER || about.count > 8) continue;
        volume.id = about.id;
        channels = about.count;
        return;
    }
}

static long level(void) {
    if (!channels || ioctl(mixer, SNDRV_CTL_IOCTL_ELEM_READ, &volume)) return -1;
    if (volume.value.integer.value[0] != low) turned = -1; /* Somebody has set it since. */
    return turned < 0 ? volume.value.integer.value[0] : turned;
}

static void set(long value) {
    for (unsigned i = 0; i < channels; i++) volume.value.integer.value[i] = value;
    ioctl(mixer, SNDRV_CTL_IOCTL_ELEM_WRITE, &volume);
}

/* How loud all the others may be now: 20 dB softer, or not at all. Hers is only her own share. On
 * a Mini 3 the volume is that of the card, and she would be softer, too. */
static void settle(void) {
    const long value = level();
    if (value < 0) return;
    low = alone > 0 ? 0 : softer && own && value > 11 ? value - 11 : value;
    if (low != value && low > 9) low -= low % 3; /* No level is 12, 15 or 18: is it still ours? */
    if (volume.value.integer.value[0] != low) set(low);
    turned = low == value ? -1 : value;
}

/* What Quasar has written since the last time. When its log begins anew, the end of the old one
 * comes first. */
static ssize_t news(int *file, char *part, size_t size) {
    struct stat here, there;
    for (bool last = false;;) {
        const ssize_t got = read(*file, part, size);
        if (got > 0) return got;
        if (last) {
            close(*file);
            *file = open(journal, O_RDONLY | O_CLOEXEC);
            last = false;
        } else if (!stat(journal, &there) && !fstat(*file, &here) && here.st_ino != there.st_ino)
            last = true;
        else return got;
    }
}

static void tell(void) {
    static char part[4000]; /* A pipe that can be written to has room for 4096 bytes. */
    struct pollfd room = {STDOUT_FILENO, POLLOUT, 0};
    for (ssize_t got; poll(&room, 1, 0) > 0 && (got = news(&tap, part, sizeof part)) > 0;) {
        dprintf(STDOUT_FILENO, "log %zd\n", got);
        for (ssize_t at = 0, put; at < got; at += put)
            if ((put = write(STDOUT_FILENO, part + at, (size_t)(got - at))) <= 0) return;
    }
}

static void follow(int *file, bool on) {
    if (*file >= 0) close(*file);
    *file = on ? open(journal, O_RDONLY | O_CLOEXEC) : -1;
    if (*file >= 0) lseek(*file, 0, SEEK_END);
}

static void silence(unsigned seconds) {
    int on = seconds > 0;
    alone = on ? now() + seconds : 0;
    follow(&tap, on);
    watched = !ioctl(mixer, SNDRV_CTL_IOCTL_SUBSCRIBE_EVENTS, &on) && on;
    settle();
    if (on && level() >= 0 && !volume.value.integer.value[0]) say("silent");
}

static void paint(const unsigned char *colour, int light);

/* A driver that never answers ends this program. Volume and light must not stay as they are. */
static void stuck(int number) {
    if (turned >= 0) set(turned);
    else if (!own && mine >= 0 && level() == mine) set(before);
    if (lit) paint(colours, 0);
    _exit(number);
}

/* As softvol has it: 32 steps up to full, 60 dB. Level 3 if nobody knows the volume. */
static float share(void) {
    long value = !own ? 32 : mine >= 0 ? mine : level();
    return value ? powf(10, (float)((value < 0 ? 17 : value) - 32) * .09375f) : 0;
}

static void look(void) {
    long value = level();
    if (mine >= 0 || value < 0 || value == told) return;
    told = value;
    dprintf(STDOUT_FILENO, "level %ld\n", value);
}

/* As loud as V says, unless somebody has changed the volume since, or something else sounds.
 * One in the middle comes when somebody said «тише»: Quasar takes that step, too, but from the
 * station's own volume, and that may be louder than this. */
static void loud(void) {
    long value = level();
    if (own) {
        if (mine < 0) dprintf(STDOUT_FILENO, "loud %ld\n", wish);
        mine = wish;
    } else if (mine >= 0) {
        set(before = mine = wish);
        held = now() + 1;
    } else if (value >= 0 && (instead == ANY || (value == instead && !others))) {
        before = value;
        set(mine = wish);
        dprintf(STDOUT_FILENO, "loud %ld\n", mine);
    }
    wish = -1;
}

/* The ring of a Mini 1. Nobody can read what it shows: Quasar has drawn there, too, after a new
 * volume, and this program lets it for 2 s.
 * shortcut: music and a mode hide the red light of switched off microphones. Give way to that, too,
 * once it is known which input of the station tells of them. */
static void paint(const unsigned char *colour, int light) {
    unsigned char frame[1 + LAMPS] = {1};
    for (int i = 0; i < LAMPS; i++) frame[1 + i] = (unsigned char)(colour[i] * light / 255);
    lit = write(bus, frame, sizeof frame) == sizeof frame &&
          write(bus, "\x25\xaa", 2) == 2 && light;
}

/* One utterance has one end. */
static void finish(const char *word) {
    if (pcm) {
        alsa.drop(pcm);
        alsa.close(pcm);
        pcm = NULL;
    }
    if (!own && mine >= 0 && level() == mine) set(before);
    mine = wish = -1;
    follow(&ear, false);
    if (lit && !stays) paint(colours, 0);
    speaks = ends = flows = heard = false;
    say(word);
}

static void fail(const char *stage, long code) {
    char text[64];
    snprintf(text, sizeof text, "failed %s %ld", stage, code);
    finish(text);
}

/* A windowed sinc for every place that an output sample takes between two of the input. */
static bool begin(uint32_t wanted) {
    unsigned a = OUT, b = wanted;
    while (b) {
        unsigned rest = a % b;
        a = b;
        b = rest;
    }
    if (wanted < 16000 || wanted > OUT || OUT / a > PHASES) return false;
    if (wanted != rate) {
        rate = wanted;
        up = OUT / a;
        down = wanted / a;
        for (unsigned p = 0; p < up; p++) {
            double sum = 0, values[TAPS];
            for (int k = 0; k < TAPS; k++) {
                double x = k - (TAPS / 2 - 1) - (double)p / up, turn = 3.14159265358979 * x;
                values[k] = fabs(x) < 1e-9 ? 1 : sin(.95 * turn) / (.95 * turn);
                values[k] *= .5 + .5 * cos(turn / (TAPS / 2));
                sum += values[k];
            }
            for (int k = 0; k < TAPS; k++) filter[p][k] = (float)(values[k] / sum);
        }
    }
    in = LEAD;
    memset(ring.bytes, 0, LEAD);
    out = shone = 0;
    phase = 0;
    enough = rate / 5;
    speaks = true;
    shown = first = level();
    instead = 0;
    return true;
}

/* Whether Quasar shows a new volume there. */
static bool theirs(void) {
    const long value = level();
    if (value != shown) foreign = now() + 2;
    shown = value;
    return now() < foreign;
}

/* The mode comes out of the dark and goes back into it. */
static void stay(void) {
    static unsigned char from[LAMPS], here[LAMPS];
    static double since, last;
    const size_t count = moded / LAMPS;
    const double t = now(), at = count ? t * 1000 / pace : 0;
    const size_t step = (size_t)at;
    const float part = (float)(at - (double)step);
    if (left && place == mode) return;
    if (heard || !shines || !(count || lit) || theirs()) {
        stays = false;
        return;
    }
    if (t < last + .04) return;
    last = t;
    if (!stays || fresh) {
        for (int i = 0; i < LAMPS; i++) from[i] = stays ? here[i] : 0;
        since = t;
        stays = true;
        fresh = false;
    }
    float grown = (float)(t - since) / 1.2f;
    grown = grown < 1 ? grown * grown * (3 - 2 * grown) : 1;
    for (size_t i = 0; i < LAMPS; i++) {
        const float old = count ? mode[step % count * LAMPS + i] : 0;
        const float next = count ? mode[(step + 1) % count * LAMPS + i] : 0;
        here[i] = (unsigned char)lrintf(from[i] + (old + (next - old) * part - from[i]) * grown);
    }
    paint(here, count || grown < 1 ? 255 : 0);
}

static void glow(int wanted) {
    static int light;
    static size_t at;
    at = (at + LAMPS) % coloured;
    if (!lit || stays) light = 0;
    stays = false;
    if (theirs()) {
        light = 0; /* It stays as it is: Quasar may have drawn already. */
        return;
    }
    light += wanted > light + 32 ? 32 : wanted < light - 16 ? -16 : wanted - light;
    if (light || lit) paint(colours + at, light);
}

/* What is heard now, every 40 ms: how loud four bands of it are and, for a ring, all of it. Fitted
 * so that music of -17 LUFS moves the lights as stock Alice's own does. */
static void shine(void) {
    static const float edge[] = {150, 600, 2500}; /* Hz */
    static const float least[] = {-32, -30, -28, -26, -22}, span[] = {15, 10, 8, 27, 14}; /* dB */
    static float deep[3], sum[5];
    static unsigned count;
    const struct sockaddr_un lights = {AF_UNIX, LIGHTS};
    float part[3];
    for (int k = 0; k < 3; k++) part[k] = 1 - expf(-6.2832f * edge[k] / (float)rate);
    for (; shone + rate / 10 < out; shone++) { /* The card holds a tenth of a second. */
        const float all = (float)ring.at[shone % RING] / 32768;
        float below = 0;
        for (int k = 0; k < 4; k++) {
            const float upto = k == 3 ? all : (deep[k] += (all - deep[k]) * part[k]);
            sum[k] += (upto - below) * (upto - below);
            below = upto;
        }
        sum[4] += all * all;
        if (++count < rate / 25) continue;
        unsigned char levels[5];
        for (int k = 0; k < 5; k++) {
            const float level = (10 * log10f(sum[k] / (float)count + 1e-9f) - least[k]) / span[k];
            levels[k] = (unsigned char)(255 * (level < 0 ? 0 : level > 1 ? 1 : level));
            sum[k] = 0;
        }
        count = 0;
        if (own) {
            if (coloured) glow(levels[4]);
        } else sendto(lamp, levels, sizeof levels, MSG_DONTWAIT, (const struct sockaddr *)&lights,
               sizeof lights);
    }
}

static bool add(const unsigned char *data, size_t size) {
    if (in / 2 - out + size / 2 + 1 >= RING) return false;
    while (size--) ring.bytes[in++ % sizeof ring.bytes] = data ? *data++ : 0;
    return true;
}

static bool take(const unsigned char *data, size_t size) {
    static unsigned char head[5];
    static size_t have;
    static size_t *filled; /* How much of a light is there. */
    while (size) {
        if (left) {
            size_t part = left < size ? left : size;
            if (place) {
                memcpy(place + *filled, data, part);
                *filled += part;
            } else if (speaks && !ends && !add(data, part)) return false;
            left -= (uint32_t)part;
            data += part;
            size -= part;
            continue;
        }
        head[have++] = *data++;
        size--;
        if (have < sizeof head) continue;
        have = 0;
        uint32_t number = (uint32_t)head[1] | (uint32_t)head[2] << 8 | (uint32_t)head[3] << 16 |
                          (uint32_t)head[4] << 24;
        if (head[0] == 'A' && number <= 1u << 20 && number % 2 == 0) {
            left = number;
            place = NULL;
        } else if (head[0] == 'C' && number <= sizeof colours && number % LAMPS == 0) {
            left = number;
            place = colours;
            *(filled = &coloured) = 0;
        } else if (head[0] == 'M' && (number & ANY) <= sizeof mode && (number & ANY) % LAMPS == 0 &&
                   !(number >> 16) == !(number & ANY)) {
            left = number & ANY;
            pace = number >> 16;
            place = mode;
            *(filled = &moded) = 0;
            fresh = true;
            shown = level();
        } else if (head[0] == 'E') {
            if (speaks && in == LEAD) finish("done"); /* She had nothing to say. */
            if (speaks && !ends && !add(NULL, TAPS * 2)) return false;
            ends = speaks;
        } else if (head[0] == 'V') {
            wish = speaks ? (long)(number & ANY) : -1;
            instead = (long)(number >> 16);
            if (flows) loud();
        } else if (head[0] == 'D') {
            softer = number;
            settle();
        } else if (head[0] == 'S') silence(number);
        else if (head[0] == 'G') aim = powf(10, -(float)number / 20);
        else if (head[0] == 'W') follow(&tap, number);
        else if (head[0] == 'L') {
            shines = number;
            shone = out;
            if (lit && !shines) paint(colours, 0);
        }
        else if (head[0] == 'B' || head[0] == 'F' || head[0] == 'K') {
            if (speaks && head[0] != 'K') finish("cut");
            look();
            if (head[0] == 'B' && !begin(number)) return false;
        } else return false;
    }
    return true;
}

static bool sounds(void) {
    char text[6] = "";
    int file = open("/proc/asound/card0/pcm0p/sub0/status", O_RDONLY | O_CLOEXEC);
    if (file < 0) return false;
    bool some = read(file, text, 5) == 5 && strcmp(text, "close");
    close(file);
    return some;
}

static long open_card(void) {
    others = sounds();
    /* Public enums: playback=0, nonblock=1, S16_LE=2, RW_INTERLEAVED=3. */
    int code = own ? alsa.open_lconf(&pcm, "alice_playback", 0, 1, own)
                   : alsa.open(&pcm, "default", 0, 1);
    if (code < 0) pcm = NULL;
    else code = alsa.set_params(pcm, 2, 3, 2, OUT, 1, 100000);
    if (code < 0) return code;
    silent = 0;
    return memory = alsa.avail(pcm);
}

/* The programs of a station share one stream (dmix). One that was killed leaves it to the next
 * opened, but not started, and then none of them is heard, stock Alice neither. Harmless to a
 * stream that runs. Tried on both Mini 3 models: their library never looks. */
static void awake(void) {
    int card = open("/dev/snd/pcmC0D0p", O_RDWR | O_APPEND | O_NONBLOCK | O_CLOEXEC);
    if (card < 0) return;
    ioctl(card, SNDRV_PCM_IOCTL_START);
    close(card);
}

static void play(void) {
    long code, count;
    if (!flows) {
        if (!ends && in / 2 - out < enough) return;
        if (!pcm && (code = open_card()) < 0) {
            fail("card", code);
            return;
        }
        flows = true;
        moved = now();
        if (wish >= 0) loud();
    }
    const float full = share();
    if (!heard) gain = aim * full;
    for (; (code = alsa.avail(pcm)) > 0; moved = now()) {
        int16_t part[PART * 2] = {0};
        for (count = 0; count < PART && count < code && in / 2 - out >= TAPS; count++) {
            float sum = up > 1 ? 0 : ring.at[(out + TAPS / 2 - 1) % RING]; /* As the card has it. */
            for (size_t k = 0; up > 1 && k < TAPS; k++)
                sum += filter[phase][k] * ring.at[(out + k) % RING];
            sum *= gain += (aim * full - gain) / (OUT / 20);
            sum = sum > 32767 ? 32767 : sum < -32767 ? -32767 : sum;
            part[count * 2] = part[count * 2 + 1] = (int16_t)lrintf(sum);
            for (phase += down; phase >= up; phase -= up) out++;
        }
        if (ends) { /* It pushes the last word out, and fills a card that begins only when full. */
            silent -= count;
            count = code < PART ? code : PART;
            silent += count;
        }
        if (!count) return;
        if ((code = alsa.writei(pcm, part, (unsigned long)count)) == -EPIPE) break;
        if (code != count) {
            fail("write", code);
            return;
        }
        if (silent >= memory) {
            finish("done");
            return;
        }
        if (!heard) {
            heard = true;
            say("playing");
            follow(&ear, true);
            length = 0;
        }
        if (count < PART) { /* A slow card has room for one more by now, and so for ever. */
            moved = now();
            return;
        }
    }
    if (code == -EPIPE) { /* Its next words are late. Better one long gap than many. */
        if (lit) paint(colours, 0);
        if ((code = alsa.prepare(pcm)) < 0) fail("prepare", code);
        flows = false;
        enough = rate;
    } else if (code < 0) fail("state", code);
    else if (now() - moved > .3) {
        awake();
        moved = now();
    }
}

/* Quasar hears its own quick words over this sound, too, and logs them. The volume it sets by
 * itself, but its «хватит» ends no sound except its own. */
static void quick(const char *text) {
    const char *word = strstr(text, "spotted");
    if (tap < 0 && strstr(text, "Button click: activate")) {
        say("pressed");
        finish("cut");
    } else if (!word) return;
    else if (strstr(word, "стоп") || strstr(word, "хватит") || strstr(word, "пауза")) {
        say("hushed");
        finish("cut");
    } else if (strstr(word, "громче")) say("louder");
    else if (strstr(word, "тише")) say("quieter");
}

static void attend(void) {
    ssize_t got;
    while (ear >= 0 && (got = news(&ear, line + length, sizeof line - 1 - length)) > 0) {
        char *from = line, *end;
        length += (size_t)got;
        line[length] = '\0';
        while (ear >= 0 && (end = strchr(from, '\n'))) {
            *end = '\0';
            quick(from);
            from = end + 1;
        }
        length = strlen(from);
        memmove(line, from, length + 1);
        if (length == sizeof line - 1) { /* Longer than anything that matters here. */
            quick(line);
            length = 0;
        }
    }
}

int main(int argc, char **argv) {
    static unsigned char buffer[8192];
    if (argc < 3 || !load(argv[2], argc > 3)) {
        say("failed library 0");
        return 1;
    }
    journal = argv[1];
    signal(SIGALRM, stuck);
    signal(SIGTERM, end);
    signal(SIGPIPE, SIG_IGN); /* Then its input ends, too. */
    find_volume();
    look();
    lamp = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (own) {
        bus = open("/dev/i2c-0", O_RDWR | O_CLOEXEC);
        if (ioctl(bus, I2C_SLAVE, 0x3c)) {
            close(bus);
            bus = -1; /* It stays dark, then. */
        }
    }
    say("ready");
    int wrong = 0;
    for (double seen = now(); !over;) {
        struct pollfd input[2] = {{STDIN_FILENO, POLLIN, 0}, {mixer, POLLIN, 0}};
        char events[1024];
        alarm(30);
        poll(input, watched ? 2 : 1,
             speaks || alone > 0 ? 10 : tap >= 0 || moded || stays ? 50 : 10000);
        if (alone > 0) {
            if (input[1].revents && read(mixer, events, sizeof events) < 0) watched = false;
            settle(); /* Whoever sets it now gets that later. */
        }
        if (tap >= 0) tell();
        if (alone > 0 && now() > alone) silence(0);
        if (input[0].revents) {
            ssize_t got = read(STDIN_FILENO, buffer, sizeof buffer);
            if (got <= 0) break; /* The host is gone, */
            seen = now();
            if (!take(buffer, (size_t)got)) {
                fail("input", 0);
                wrong = 2;
                break;
            }
        } else if (now() - seen > 120) break; /* or its connection. */
        if (speaks) play();
        if (speaks && shines) shine();
        if (speaks) attend();
        stay();
        const long value = level();
        if (speaks && own && instead == ANY && value >= 0 && value < first - 5) {
            say("hushed"); /* A palm comes down on a Mini 1: so stock Alice's alarms end, too. */
            finish("cut");
        }
        if (mine >= 0 && now() < held && level() != mine) set(mine);
    }
    if (speaks) finish("cut");
    if (lit) paint(colours, 0);
    softer = false;
    silence(0);
    return wrong;
}
