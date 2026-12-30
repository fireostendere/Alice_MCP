/* The satellite's lights (docs/SMART_HOME.md): it waits on a Mini 3 or a Mini 3 Pro, loaded, and
 * draws on the ring, the button and the display, beside Quasar, whose time it puts back.
 *
 *     voice_lights CLOCK RING BYTES [BUTTON BYTES]
 *
 * CLOCK is how the names of the display's LEDs begin; RING and BUTTON are framebuffers.
 *
 * Input: a letter, a little-endian 32-bit number and, after A, V and T, that many bytes.
 *     A bytes  an animation: its number, where it belongs (0 ring, 1 button, 2 display), which
 *              frame follows the last one (two bytes; one that does not exist: it is over) and the
 *              frames, each its milliseconds (two bytes) and its levels
 *     S number these are drawn: ring, button and display in the three lower bytes, 0 for nothing.
 *              1 on the ring is the light of her voice, whose only frame is as bright as V says.
 *              9 on the ring or the button is what Alice draws there meanwhile, but her purple
 *              is cyan
 *              30 is never asked for. While music plays, which its player (voice_player.c) tells
 *              by itself, and nothing else is drawn there, the ring shows it as bright as the
 *              music is loud, and the display its frames as the steps of four bars, one a digit
 *              32 neither: a lava lamp, a candle or a night light, which the ring shows while it
 *              would be dark. Each of its frames goes over into the next, and all of it into what
 *              was there before. Without a frame it goes out
 *              The upper byte tells when: 0 now, 1 in a moment unless another S comes
 *     P number the display shows this one first, whatever else is drawn. If it goes on for ever,
 *              it is over with what the ring shows
 *     V bytes  the levels of her voice, one for 20 ms; none: another answer begins
 *     T bytes  a timer: the milliseconds that are left and all of them (four bytes each). While
 *              nothing else is drawn the display counts down, and in the last ten minutes the
 *              ring shows its animation 2 as far as the time has gone
 *     D 1      the dot beside the time, until D 0
 *     N 1      the display is dark, but for what is drawn there, until N 0
 *     H ms     for so long nothing that Quasar draws is seen, but a new volume.
 *              shortcut: of that the display may miss the first number, if it is written before
 *              the ring shows it; tell them apart there, too, if somebody misses it
 *     K 0      the host is still there
 * Output: ready.
 *
 * A new volume is shown by Quasar itself, for which everything else makes way. What Alice draws on
 * the ring is drawn over at once while anything else is; on the display it stays there until she
 * puts the time back.
 *
 * The end of the input, or a host that is silent for too long, ends the program and its drawings.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/fb.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

enum {
    RING, BUTTON, CLOCK, ONCE, OUTS,
    LEDS = 32, DOT = 28, COLON = 29, /* Of the display: 4 x A-G, the dot, both of the colon, - */
    WIDE = 48, /* Bytes of the longest frame. */
    SLOTS = 33,
    VOICE = 1, PASSED = 2, ALICE = 9, MUSIC = 30, MODE = 32, /* Animations with a meaning. */
    DIMMEST = 15, /* Of the light of a voice. */
    /* Milliseconds. */
    SILENT = 15000, /* The host says something every 2 s. */
    PAUSE = 100, OVER = 150, /* Of what Quasar writes to the display. */
    LOOK = 200, REPAIR = 500, AGAIN = 10, /* While nothing of hers is to be seen. */
    SETTLE = 40, VOLUME = 2250, /* At the latest; before that, once the time is there again. */
    LULL = 45, /* Alice draws every 20 or 40 ms, or no more. */
    EARLY = 10, /* Microseconds: what she has drawn since is not on the LEDs yet. */
    TWICE = 3, /* Else the driver is sending it, and that may end after what is sent here. */
    HERS = 10000, /* Longer than any part of her drawings stands still. */
    GAP = 540, FADE = 80, /* After a scene the display is dark, then the time comes back. */
    HOUR = 3600000, /* From 59:59 on the display counts down; the dot stands for a longer timer. */
    LAST = 600000, /* So much of a timer is on the ring, too. */
    TICK = 20, GONE = 200, /* The player tells how loud it is every 40 ms. */
    GROWS = 1200, /* So softly a mode comes and goes, */
    CALM = 300 /* and not before Quasar has drawn nothing for so long. */
};
#define NEVER INT64_MAX
#ifndef LIGHTS
#define LIGHTS "\0alice-lights" /* As in voice_player.c. */
#endif

struct animation { unsigned char *frames; unsigned count, again; };
static struct animation known[3][SLOTS];
static struct out {
    struct animation *list;
    unsigned size, number, at;
    int64_t until; /* When its frame is over. */
    int file;
    struct fb_var_screeninfo mode;
    unsigned char *memory; /* Quasar draws there, too, and nothing tells of that. */
    unsigned char shown[WIDE];
    bool ours, unsure; /* What is there was drawn here, unless Quasar has drawn meanwhile. */
    bool waits; /* It has not been sent from here. */
    int64_t drew, watched; /* When Alice last drew over it; the last look, in microseconds. */
    int64_t twice; /* When it has to be sent once more. */
} outs[OUTS];
static uint32_t next; /* What S has announced, */
static int64_t limit = NEVER; /* and when it begins. */
static int64_t hands, soon; /* Quasar shows the volume until then; there is something to do. */
static int64_t hidden; /* As H says. */
static unsigned char voice[1 << 14];
static unsigned said;
static int64_t spoken; /* When this scene began, and so the voice. */
static int64_t due, all; /* The timer. */
static bool dot, passes, counting; /* The ring shows the timer; the display does. */
static int player = -1;
static unsigned char loud[5]; /* The music: four bands and all of it, as it was told last, */
static int bar[5]; /* and as it is shown: it rises quickly and falls slowly. */
static int64_t told = -GONE, tick;
static bool sings;
static bool stays, fresh; /* The ring shows its mode; that has just been learned. */
static bool blank; /* As N says. */
static const unsigned char none[WIDE];

/* The display. Quasar writes all of it, the middle dot last, but only for a new minute, a new
 * second of its own timer or the next step of a drawing, which may stand still for seconds. */
static int leds[LEDS], notes = -1;
static unsigned char lit[LEDS], seen[LEDS]; /* What is there, and what Quasar wrote last. */
static bool sure, ours, off, hers, late, theirs; /* Quasar shows something else than the time. */
static unsigned level = 10;
static int zone = -1, guess = -1; /* Minutes from UTC to the time that it shows. */
static int64_t moved, looked, repaired, back; /* When the last scene ended there. */
static const unsigned char font[10] = {0x3f, 0x06, 0x5b, 0x4f, 0x66,
                                       0x6d, 0x7d, 0x07, 0x7f, 0x6f};

static volatile sig_atomic_t over;
static void end(int number) { over = number; }

static int64_t micro(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

static int64_t now(void) { return micro() / 1000; }

static void by(int64_t when) { if (when < soon) soon = when; }

static unsigned two(const unsigned char *data) { return data[0] | (unsigned)data[1] << 8; }
static uint32_t four(const unsigned char *data) { return two(data) | two(data + 2) << 16; }

static const unsigned char *frame_of(const struct out *o, unsigned number, unsigned at) {
    return o->list[number].frames + (size_t)at * (o->size + 2);
}

static const unsigned char *frame_at(const struct out *o, unsigned at) {
    return frame_of(o, o->number, at);
}

static void show(struct out *o, unsigned number, int64_t t) {
    o->number = number < SLOTS && o->list[number].count ? number : 0;
    o->at = 0;
    if (o->number) o->until = t + two(frame_at(o, 0));
}

/* What it shows now, NULL if that is nothing or over. */
static const unsigned char *frame(struct out *o, int64_t t) {
    const struct animation *a = o->list + o->number;
    while (o->number && t >= o->until) {
        if (++o->at >= a->count) o->at = a->again;
        if (o->at >= a->count) o->number = 0;
        else o->until += two(frame_at(o, o->at));
    }
    if (!o->number) return NULL;
    by(o->until);
    return frame_at(o, o->at) + 2;
}

/* The LEDs get what is in the memory when it is sent. To write or to read the file sends what was
 * there before: a light that is put out so stays on until somebody draws again. While Alice draws,
 * Quasar sends whatever is there; to send it here takes 1 to 2 ms, in which nobody looks. */
static void emit(struct out *o, bool waits) {
    memcpy(o->memory, o->shown, o->size);
    o->ours = true;
    o->unsure = !waits && ioctl(o->file, FBIOPAN_DISPLAY, &o->mode); /* Then once more. */
    o->waits = waits;
}

static void put(struct out *o, const unsigned char *levels, bool waits) {
    const bool there = o->ours && !o->unsure && (waits || !o->waits);
    if (there && !memcmp(o->shown, levels, o->size)) return;
    memmove(o->shown, levels, o->size);
    emit(o, waits);
}

/* Whether nobody else has drawn there since, or nothing is lit. If somebody has: what. */
static bool alone(const struct out *o, unsigned char *there) {
    memcpy(there, o->memory, o->size);
    return !memcmp(there, o->ours ? o->shown : none, o->size);
}

static bool draws(const struct out *o, int64_t t) { return t < o->drew + LULL; }

static void away(int64_t t) {
    hands = t + VOLUME;
    outs[RING].unsure = outs[BUTTON].unsure = true;
}

static void begin(uint32_t scene, int64_t t) {
    for (int i = RING; i <= CLOCK; i++) show(outs + i, scene >> 8 * i & 255, t);
    spoken = t;
    limit = NEVER;
}

/* Whether Quasar has drawn there since: Alice, or the volume, which is never blue, has the same
 * colour everywhere and stands still. Darkness and her light are drawn over, on the button at once
 * only the latter: the volume comes to the ring. */
static void foreign(int i, int64_t t) {
    struct out *o = outs + i, *twin = outs + (i == RING ? BUTTON : RING);
    unsigned char there[WIDE];
    unsigned blue = 0, other = 0;
    bool even = true;
    const int64_t at = micro(), before = o->watched;
    o->watched = at;
    if ((!o->number && t >= hidden) || !o->ours || (o->unsure && t >= hands) || alone(o, there))
        return;
    for (unsigned k = 0; k < o->size; k++) {
        if (k % 3 && there[k] > other) other = there[k];
        if (k % 3 == 0 && there[k] > blue) blue = there[k];
        if (abs(there[k] - there[k % 3]) > there[k] >> 7) even = false;
    }
    if (t < hands) {
        if (i != RING || (even && blue * 3 <= other)) return;
        hands = t; /* That was a frame of a picture. */
    }
    if (i == RING && even && blue * 3 < other) away(t);
    else if (i == RING || blue * 3 > other || o->number == ALICE) {
        for (unsigned k = 0; o->number == ALICE && k < o->size; k++) {
            const unsigned char *led = there + k / 3 * 3;
            const unsigned char top = led[0] > led[2] ? led[0] : led[2];
            if (blue * 3 < other) o->shown[k] = there[k]; /* The sun, or the light of music. */
            else o->shown[k] = k % 3 == 2 ? 0 : top > led[1] ? top : led[1];
        }
        emit(o, at < before + EARLY);
        if (!o->waits) o->twice = now() + TWICE;
        o->drew = t;
        /* Her next frame is far away: now the other one can be sent. But what she has drawn there
         * meanwhile is wanted in cyan: that comes next. */
        if (twin->ours && !draws(twin, t) &&
            (alone(twin, there) ? twin->waits : twin->number != ALICE))
            emit(twin, false);
    }
}

static void dark(struct out *o, int64_t t) {
    unsigned char there[WIDE];
    if (t < hidden || (o->ours && alone(o, there))) put(o, none, false);
    if (t >= hidden && !(o->unsure && o->ours && t >= hands && alone(o, there))) o->ours = false;
}

/* The mode of the ring, or darkness. Quasar's light is not touched, but its darkness alone is. */
static void stay(struct out *o, int64_t t) {
    static unsigned char from[WIDE];
    static int64_t since, calm;
    const struct animation *a = o->list + MODE;
    const unsigned char *one = none, *other = none; /* Between these two it is. */
    unsigned char there[WIDE];
    int each = 1, part = 0;
    if (!a->count && !stays) {
        dark(o, t);
        return;
    }
    by(t + 2 * TICK);
    if (t >= hidden && !alone(o, there)) {
        const bool lights = memcmp(there, none, o->size);
        if (lights) calm = t + CALM;
        if (stays && !lights) o->unsure = true; /* Then it is drawn once more. */
        else o->ours = stays = false;
    }
    if (t < calm) return;
    if (!stays || fresh) {
        memcpy(from, o->ours ? o->shown : none, o->size);
        since = t;
        stays = true;
        fresh = false;
    }
    if (a->count) {
        each = (int)two(frame_of(o, MODE, 0));
        part = (int)(t % each);
        one = frame_of(o, MODE, (unsigned)(t / each % a->count)) + 2;
        other = frame_of(o, MODE, (unsigned)((t / each + 1) % a->count)) + 2;
    }
    const int64_t x = t < since + GROWS ? (t - since) * 256 / GROWS : 256;
    const int grown = (int)(x * x * (768 - 2 * x) >> 16);
    for (unsigned k = 0; k < o->size; k++) {
        const int wanted = (one[k] * (each - part) + other[k] * part + each / 2) / each;
        there[k] = (unsigned char)(from[k] + (wanted - from[k]) * grown / 256);
    }
    put(o, there, false);
    if (!a->count && grown == 256) stays = false;
}

/* The music in steps of TICK, as fast as stock Alice's lights follow hers. */
static void follow(int64_t t) {
    static const int rise[5] = {36, 36, 36, 36, 16}, fall[5] = {14, 14, 14, 14, 8};
    unsigned char levels[sizeof loud];
    while (recv(player, levels, sizeof levels, MSG_DONTWAIT | MSG_TRUNC) == sizeof levels) {
        memcpy(loud, levels, sizeof loud);
        told = t;
    }
    if (!sings) tick = t;
    sings = t < told + GONE;
    for (; tick + TICK <= t; tick += TICK)
        for (int k = 0; k < 5; k++) {
            const int way = (t < told + GONE ? loud[k] : 0) - bar[k];
            bar[k] += way > rise[k] ? rise[k] : way < -fall[k] ? -fall[k] : way;
        }
    for (int k = 0; k < 5; k++) if (bar[k]) sings = true;
    if (sings) by(tick + TICK);
}

/* The ring while nothing is drawn there: how much of the timer is left, the music or a mode. */
static void rest(struct out *o, int64_t t) {
    const struct animation *a = o->list + PASSED, *lights = o->list + MUSIC;
    unsigned char there[WIDE];
    if (!due || !a->count || due - t > LAST) {
        if (sings && lights->count) {
            const unsigned char *drawn = frame_of(o, MUSIC, 0);
            stays = false;
            drawn = frame_of(o, MUSIC, (unsigned)(t / two(drawn) % lights->count)) + 2;
            if (t >= hidden && !alone(o, there)) o->ours = false; /* Until Quasar puts it out. */
            else {
                for (unsigned k = 0; k < o->size; k++)
                    there[k] = (unsigned char)(drawn[k] * bar[4] / 255);
                put(o, there, false);
            }
        } else stay(o, t);
        if (due - t > LAST) by(due - LAST);
        return;
    }
    stays = false;
    if (passes && t < looked + LOOK) {
        by(looked + LOOK);
        return;
    }
    looked = t;
    passes = true;
    by(t + LOOK);
    if (!alone(o, there)) {
        o->ours = false;
        return;
    }
    const int64_t at = all > 0 && due - t < all ? (all - (due - t)) * a->count / all : 0;
    put(o, a->frames + (size_t)at * (o->size + 2) + 2, false);
}

static void forget(void) {
    char text[1024];
    while (read(notes, text, sizeof text) > 0) {}
}

static void light(const unsigned char *levels) {
    for (int i = 0; i < LEDS; i++) {
        char text[8];
        if (sure && lit[i] == levels[i]) continue;
        lit[i] = levels[i];
        int length = snprintf(text, sizeof text, "%d\n", lit[i]);
        if (pwrite(leds[i], text, (size_t)length, 0) < 0) return;
    }
    sure = true;
    forget(); /* That was not Quasar. */
}

static void digits(unsigned char *levels, unsigned left, unsigned right) {
    const unsigned value[4] = {left / 10 % 10, left % 10, right / 10 % 10, right % 10};
    memset(levels, 0, LEDS);
    for (int i = 0; i < DOT; i++)
        if (font[value[i / 7]] >> i % 7 & 1) levels[i] = (unsigned char)level;
    levels[COLON] = levels[COLON + 1] = (unsigned char)level;
}

/* What is there. */
static bool see(void) {
    for (int i = 0; i < LEDS; i++) {
        char text[8] = "";
        if (pread(leds[i], text, sizeof text - 1, 0) < 0) return false;
        lit[i] = (unsigned char)atoi(text);
    }
    return sure = true;
}

/* What Quasar wrote: how bright the time is in this light, and which one it shows. */
static void learn(int64_t t) {
    unsigned top = 0, number[4];
    if (!see()) return;
    memcpy(seen, lit, LEDS);
    for (int i = 0; i < LEDS; i++) if (seen[i] > top) top = seen[i];
    theirs = true;
    ours = false;
    off = !top;
    for (int d = 0; d < 4; d++) {
        unsigned mask = 0;
        for (int i = 0; i < 7; i++) if (seen[d * 7 + i]) mask |= 1u << i;
        for (number[d] = 0; number[d] < 10 && font[number[d]] != mask;) number[d]++;
        if (!mask) number[d] = 11;
    }
    /* The volume when it has grown stands on the right, else on the left. */
    if (!seen[COLON] && !seen[DOT] && ((number[0] == 11 && number[3] < 10) ||
                                       (number[0] < 10 && number[3] == 11))) away(t);
    if (number[0] > 9 || number[1] > 9 || number[2] > 9 || number[3] > 9) return;
    const unsigned hour = number[0] * 10 + number[1], minute = number[2] * 10 + number[3];
    const int from = (int)((hour * 60 + minute + 1440 - (unsigned)(time(NULL) / 60 % 1440)) % 1440);
    if (!seen[COLON] || hour > 23 || minute > 59 || from % 15) return; /* A timer, or the like. */
    theirs = false;
    if (hands > t) hands = t; /* The volume has been there. */
    if (zone < 0 || from == guess) zone = from;
    guess = from;
    level = top;
    hers = seen[DOT];
}

/* The time as Quasar has it. */
static void face(unsigned char *levels, bool mark) {
    const unsigned at = (unsigned)((time(NULL) / 60 + zone) % 1440);
    if (off) memset(levels, 0, LEDS);
    else if (zone < 0) memcpy(levels, seen, LEDS);
    else digits(levels, at / 60, at % 60);
    levels[DOT] = (unsigned char)(mark || hers ? level : 0);
}

/* A drawing of the display. One that ends by itself makes way for the music once it is dark. */
static const unsigned char *drawing(struct out *o, int64_t t, bool bars) {
    const unsigned char *drawn = frame(o, t);
    const struct animation *a = o->list + o->number;
    if (!drawn || !bars || !o->at || a->again < a->count || memcmp(drawn, none, LEDS)) return drawn;
    o->number = 0;
    return NULL;
}

static void display(int64_t t) {
    unsigned char levels[LEDS];
    struct out *once = outs + ONCE;
    const struct animation *steps = outs[CLOCK].list + MUSIC;
    const bool bars = sings && steps->count && !blank && !(due && due - t < HOUR);
    const unsigned char *drawn = drawing(once, t, bars);
    if (once->list[once->number].again < once->list[once->number].count && !outs[RING].number) {
        once->number = 0;
        drawn = NULL;
    }
    const bool scene = !drawn;
    if (scene) drawn = drawing(outs + CLOCK, t, bars);
    if (t < hidden) {
        if (t >= repaired + AGAIN && see()) repaired = t;
        ours = true;
        theirs = late = false;
    } else if (ours && t >= repaired + REPAIR) {
        repaired = t;
        sure = false; /* Quasar may have written in the same moment. */
    }
    if (drawn) {
        for (int i = 0; i < LEDS; i++) levels[i] = (unsigned char)(drawn[i] * level / 255);
        light(levels);
        ours = true;
        theirs = false;
        back = scene ? NEVER : 0; /* After a drawing the time is there at once. */
        return;
    }
    if (back == NEVER && !bars && !blank) back = t;
    if (late) { /* Quasar draws, or did a moment ago. */
        by(moved + OVER);
        if (t < moved + OVER) return;
        late = sure = false;
    }
    if (!sure && !ours) learn(t);
    if (t < hands) return;
    if (theirs && t < moved + HERS) {
        by(moved + HERS);
        return;
    }
    if (bars || blank) {
        if (bars && ours && back == NEVER && tick / TICK % 2) return; /* 40 ms are enough. */
        memset(levels, 0, LEDS);
        for (unsigned at = 0; bars && at < steps->count; at++)
            for (int i = 0; i < DOT; i++) {
                int part = bar[i / 7] * (int)steps->count - 255 * (int)at;
                if (part > 255) part = 255;
                if (part > 0 && frame_of(outs + CLOCK, MUSIC, at)[i + 2])
                    levels[i] = (unsigned char)((part * (int)level + 127) / 255);
            }
        light(levels);
        ours = true;
        counting = false;
        back = NEVER;
        return;
    }
    const int64_t left = due - t;
    const bool counts = due && left < HOUR;
    if (counting && !counts) back = t; /* The time comes back as after a scene. */
    counting = counts;
    if (counts) {
        const unsigned seconds = (unsigned)(left / 1000); /* The last one is 00:00. */
        by(due - (int64_t)seconds * 1000 + 1);
        digits(levels, seconds / 60, seconds % 60);
    } else {
        face(levels, dot || due);
        if (due) by(due - HOUR + 1);
        if (!ours) { /* All but the dot is there. */
            const unsigned char mark = levels[DOT];
            memcpy(levels, lit, LEDS);
            levels[DOT] = mark;
        } else if (t < back + GAP + FADE) {
            const int64_t since = t - back - GAP;
            for (int i = 0; i < LEDS; i++)
                levels[i] = (unsigned char)(since < 0 ? 0 : levels[i] * since / FADE);
            by(since < 0 ? back + GAP : t + 20);
            light(levels);
            return;
        }
    }
    light(levels);
    ours = counts;
}

static void draw(int64_t t) {
    soon = t + SILENT;
    if (t >= due) due = 0;
    if (t >= limit) begin(next, t);
    by(limit);
    follow(t);
    foreign(RING, t);
    foreign(BUTTON, t);
    if (t < hands) {
        stays = false; /* The volume may have taken its place. */
        by(outs[RING].number ? t + 1 : hands);
        return;
    }
    for (int i = RING; i <= BUTTON; i++) {
        struct out *o = outs + i;
        unsigned char levels[WIDE];
        const unsigned char *drawn = frame(o, t);
        if (!o->size) continue;
        if (drawn && i == RING && o->number == VOICE) {
            const int64_t at = (t - spoken) / 20;
            const unsigned bright = at < said ? voice[at] : DIMMEST;
            for (unsigned k = 0; k < o->size; k++)
                levels[k] = (unsigned char)(drawn[k] * bright / 255);
            by(spoken + (at + 1) * 20);
            drawn = levels;
        }
        if (drawn && o->number == ALICE && o->drew >= spoken) drawn = o->shown;
        if (drawn) put(o, drawn, draws(outs + RING, t) || draws(outs + BUTTON, t));
        if (drawn && o->twice && t >= o->twice) {
            o->twice = 0;
            emit(o, false);
        }
        if (drawn && i == RING) passes = stays = false;
        if (!drawn && i == RING) rest(o, t);
        if (!drawn && i != RING) dark(o, t);
        if (drawn || t < hidden) by(t + 1);
    }
    display(t);
}

/* The driver looks into the memory some 40 us after Alice has drawn there. Whoever does nothing but
 * look for that has drawn over it by then, and nobody sees her frame. */
static void lurk(void) {
    for (int64_t t; (t = now()) < soon && t >= hands;) {
        if (!draws(outs + RING, t) && !draws(outs + BUTTON, t)) return;
        foreign(RING, t);
        foreign(BUTTON, t);
    }
}

/* Somebody else has written to the last LED of the display. */
static void other(int64_t t) {
    const int64_t since = t - moved;
    forget();
    if (t < hidden && t >= hands) return; /* That is drawn over in a moment. */
    moved = t;
    sure = false;
    late = since < PAUSE;
    if (!late || ours) learn(t);
}

static bool keep(const unsigned char *data, uint32_t number) {
    if (number < 4 || !data[0] || data[0] >= SLOTS || data[1] > CLOCK) return false;
    const struct out *o = outs + data[1];
    const size_t each = o->size + 2, bytes = number - 4;
    if (!o->size) return true; /* This station has no button. */
    if ((!bytes && data[0] != MODE) || bytes % each) return false;
    for (size_t at = 4; at < number; at += each) if (!two(data + at)) return false;
    struct animation *a = o->list + data[0];
    for (int i = 0; i < OUTS; i++)
        if (outs[i].list == o->list && outs[i].number == data[0]) outs[i].number = 0;
    a->count = 0;
    free(a->frames);
    a->frames = malloc(bytes + 1); /* Of none it may give NULL. */
    if (!a->frames) return false;
    memcpy(a->frames, data + 4, bytes);
    a->count = (unsigned)(bytes / each);
    a->again = two(data + 2);
    if (a == outs[RING].list + MODE) fresh = true;
    return true;
}

static bool obey(unsigned char letter, uint32_t number, const unsigned char *data, int64_t t) {
    if (letter == 'A') return keep(data, number);
    if (letter == 'S') {
        next = number;
        limit = t + (number >> 24) * SETTLE;
    } else if (letter == 'P') show(outs + ONCE, number, t);
    else if (letter == 'V') {
        if (!number) said = 0;
        for (uint32_t i = 0; i < number && said < sizeof voice; i++) voice[said++] = data[i];
    } else if (letter == 'T') {
        if (number != 8) return false;
        all = four(data + 4);
        due = four(data) ? t + four(data) : 0;
        passes = false;
    } else if (letter == 'D') dot = number;
    else if (letter == 'N') blank = number;
    else if (letter == 'H') hidden = t + number;
    else return letter == 'K';
    return true;
}

static bool take(int64_t t) {
    static unsigned char bytes[1 << 17];
    static size_t have;
    size_t at = 0;
    const ssize_t got = read(STDIN_FILENO, bytes + have, sizeof bytes - have);
    if (got <= 0) return false;
    have += (size_t)got;
    while (have - at >= 5) {
        const unsigned char *m = bytes + at;
        const uint32_t number = four(m + 1);
        const size_t more = m[0] == 'A' || m[0] == 'V' || m[0] == 'T' ? number : 0;
        if (more > sizeof bytes - 5) return false;
        if (have - at < 5 + more) break;
        if (!obey(m[0], number, m + 5, t)) return false;
        at += 5 + more;
    }
    memmove(bytes, bytes + at, have -= at);
    return true;
}

static bool find(int argc, char **argv) {
    static const char *const marks[] = {"DEGREE", "DH", "DL", "DM"};
    char path[256];
    for (int i = 0; i < LEDS; i++) {
        char name[8] = {(char)('A' + i % 7), (char)('0' + i / 7)};
        snprintf(path, sizeof path, "%s%s/brightness", argv[1], i < DOT ? name : marks[i - DOT]);
        if ((leds[i] = open(path, O_RDWR | O_CLOEXEC)) < 0) return false;
    }
    notes = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
    if (notes < 0 || inotify_add_watch(notes, path, IN_MODIFY) < 0) return false;
    for (int i = RING; i <= BUTTON && 2 * i + 3 < argc; i++) {
        struct out *o = outs + i;
        const int size = atoi(argv[2 * i + 3]);
        o->file = open(argv[2 * i + 2], O_RDWR | O_CLOEXEC);
        o->memory = mmap(NULL, WIDE, PROT_READ | PROT_WRITE, MAP_SHARED, o->file, 0);
        if (size < 1 || size > WIDE || o->memory == MAP_FAILED ||
            ioctl(o->file, FBIOGET_VSCREENINFO, &o->mode) < 0) return false;
        o->size = (unsigned)size;
    }
    outs[CLOCK].size = outs[ONCE].size = LEDS;
    for (int i = 0; i < OUTS; i++) outs[i].list = known[i < CLOCK ? i : CLOCK];
    return true;
}

int main(int argc, char **argv) {
    struct sigaction action = {.sa_handler = end};
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGHUP, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    signal(SIGPIPE, SIG_IGN);
    if (argc < 4 || argc > 6 || !find(argc, argv)) {
        puts("failed files");
        return 1;
    }
    /* As the thread of Quasar that draws: it would else take the processor away from whoever looks
     * for what it draws. */
    sched_setscheduler(0, SCHED_RR, &(struct sched_param){.sched_priority = 31});
    learn(now());
    puts("ready");
    fflush(stdout);
    int64_t heard = now();
    const struct sockaddr_un name = {AF_UNIX, LIGHTS};
    bool named = false;
    player = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    while (!over) {
        struct pollfd ready[3] = {
            {STDIN_FILENO, POLLIN, 0}, {notes, POLLIN, 0}, {player, POLLIN, 0}};
        /* A program whose host has gone keeps the name for as long as it waits for that. */
        named = named || !bind(player, (const struct sockaddr *)&name, sizeof name);
        draw(now());
        by(heard + SILENT);
        lurk();
        const int64_t wait = soon - now();
        if (poll(ready, 3, wait > 0 ? (int)wait : 0) < 0) continue;
        const int64_t t = now();
        if (ready[1].revents) other(t);
        if (ready[0].revents) {
            if (!take(t)) break;
            heard = t;
        }
        if (t >= heard + SILENT) break;
    }
    /* As it was: dark, with Quasar's own time. */
    close(player);
    player = -1;
    told = -GONE;
    memset(bar, 0, sizeof bar);
    dot = late = counting = stays = blank = false;
    outs[RING].list[MODE].count = 0;
    due = hands = hidden = back = outs[ONCE].number = 0;
    begin(0, now());
    for (int tries = 0; tries < 3; tries++) draw(now());
    return 0;
}
