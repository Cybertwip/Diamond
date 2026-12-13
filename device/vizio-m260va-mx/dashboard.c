/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Standalone ARMv5TE TV dashboard. No OS, filesystem or floating point. */
#include "inputs.h"

enum { WHITE = 0xf3f6fa, MUTED = 0xa2afbe, MINT = 0x64ebbc };
enum page { HOME, TIMER, DISPLAY, DEVICE, INPUTS, SLEEP };
static uint32_t frames[2][HEIGHT][WIDTH] __attribute__((aligned(64)));
static uint32_t (*canvas)[WIDTH];
extern const unsigned char font[][27][18];
static const uint32_t bars[] = {
    0xffffff, 0xffff00, 0x00ffff, 0x00ff00, 0xff00ff, 0xff0000, 0x0000ff, 0x000000
};

static uint32_t blend(uint32_t bg, uint32_t fg, unsigned a) {
    const unsigned rb = 0xff00ff, g = 0x00ff00;
    return ((((fg & rb) * a + (bg & rb) * (256 - a)) >> 8) & rb)
         | ((((fg & g) * a + (bg & g) * (256 - a)) >> 8) & g);
}

static void rect(int x, int y, int w, int h, unsigned color) {
    for (int j = y; j < y+h; ++j)
        for (int i = x; i < x+w; ++i) canvas[j][i] = color;
}

static void disc(int x, int y, int r, unsigned color) {
    for (int j = -r; j <= r; ++j)
        for (int i = -r; i <= r; ++i)
            if (i*i + j*j <= r*r) canvas[y+j][x+i] = color;
}

static void rounded(int x, int y, int w, int h, int r, unsigned color) {
    rect(x+r, y, w-2*r, h, color);
    rect(x, y+r, w, h-2*r, color);
    for (int i = 0; i < 2; ++i) {
        int cx = i ? x+w-r-1 : x+r;
        disc(cx, y+r, r, color);
        disc(cx, y+h-r-1, r, color);
    }
}

static void text(int x, int y, const char *s, int size, unsigned color) {
    for (; *s; ++s, x += size*6) {
        unsigned index = (unsigned char)*s - 32;
        if (index >= 95 || !index) continue;
        for (int j = 0; j < size*9; ++j) {
            for (int i = 0; i < size*6; ++i) {
                unsigned alpha = font[index][j*3/size][i*3/size];
                uint32_t *p = &canvas[y+j][x+i];
                *p = blend(*p, color, alpha + (alpha == 255));
            }
        }
    }
}

static void label(int cx, int y, const char *s, int size, unsigned color) {
    int n = 0;
    while (s[n]) ++n;
    text(cx - n*size*3, y, s, size, color);
}

/* Keep the same palette, type and cut diamond as the native home page. */
const uint32_t *dashboard_boot_screen(void) {
    canvas = frames[0];
    for (int y = 0; y < HEIGHT; ++y)
        rect(0, y, WIDTH, 1, blend(0x171c23, 0x040609, y*256/HEIGHT));
    for (int y = -52; y <= 52; ++y) {
        int w = y < 0 ? 53+y : 53-y;
        rect(WIDTH/2-w, 223+y, w, 1, y < 0 ? 0xb5ffe4 : 0x43c79e);
        rect(WIDTH/2, 223+y, w, 1, y < 0 ? MINT : 0x239979);
    }
    label(WIDTH/2, 308, "DIAMOND", 5, WHITE);
    label(WIDTH/2, 385, "Starting Linux", 2, MUTED);
    return &canvas[0][0];
}

static void digits(char *out, unsigned n) {
    out[0] = '0' + (n/10)%10;
    out[1] = '0' + n%10;
}

static void time_text(char *out, unsigned seconds) {
    digits(out, seconds/3600);
    digits(out+3, seconds/60%60);
    digits(out+6, seconds%60);
    out[2] = out[5] = ':';
    out[8] = 0;
}

static void background(unsigned now) {
    char clock[9];
    time_text(clock, now % 86400);
    for (int y = 0; y < HEIGHT; ++y)
        rect(0, y, WIDTH, 1, blend(0x171c23, 0x040609, y*256/HEIGHT));
    for (int i = -14; i < 15; ++i) {
        int w = i < 0 ? 15+i : 15-i;
        rect(64-w, 48+i, 2*w, 1, i < 0 ? 0xa5ffde : MINT);
    }
    text(96, 39, "DIAMOND", 2, WHITE);
    text(206, 39, "TV", 2, MINT);
    text(814, 39, clock, 2, WHITE);
#ifdef TV_MT5387
    text(927, 39, "UP", 2, MUTED);
#else
    text(927, 39, "UTC", 2, MUTED);
#endif
    rect(48, 82, WIDTH-96, 1, 0x313740);
}

static void icon(int x, int y, enum page app, unsigned bg) {
    if (app == TIMER) {
        rounded(x-11, y-61, 22, 12, 4, MINT);
        disc(x,y,47,MINT);
        disc(x,y,40,bg);
        rect(x-3,y-30,6,33,WHITE);
        rect(x,y-3,23,6,WHITE);
        disc(x,y,5,WHITE);
    } else if (app == DISPLAY) {
        rounded(x-64,y-44,128,84,8,WHITE);
        for (int i = 0; i < 8; ++i) rect(x-56+i*14,y-36,14,68,bars[i]);
        rounded(x-26,y+47,52,6,2,WHITE);
    } else if (app == INPUTS) {
        rounded(x-39,y-48,94,96,14,0xffc176);
        rounded(x-31,y-40,78,80,8,bg);
        rect(x-48,y-30,28,60,bg);
        rect(x-60,y-4,78,8,WHITE);
        for (int i = -22; i <= 22; ++i)
            rect(x+15-(i < 0 ? -i : i), y+i, 10, 1, WHITE);
    } else {
        for (int i = -24; i <= 24; i += 16) {
            rect(x+i-3,y-53,6,107,0x8ebeff);
            rect(x-53,y+i-3,107,6,0x8ebeff);
        }
        rounded(x-40,y-40,80,80,9,0x8ebeff);
        rounded(x-34,y-34,68,68,6,bg);
        label(x,y-13,"ARM",3,WHITE);
    }
}

static void home(enum page selected, unsigned now) {
    static const char *const names[] = {"", "Stopwatch", "Display", "System", "Inputs"};
    background(now);
    text(54,111,"NATIVE APPS",2,MUTED);
    for (enum page app = TIMER; app <= INPUTS; ++app) {
        int x = 164 + ((int)app - TIMER)*232;
        int active = app == selected;
        unsigned bg = active ? 0x122d2b : 0x191f28;
        rounded(x-107,168,214,248,22,active ? MINT : 0x303842);
        rounded(x-104,171,208,242,20,bg);
        icon(x,266,app,bg);
        label(x,351,names[app],3,active ? WHITE : MUTED);
    }
#ifdef TV_MT5387
    label(WIDTH/2,495,"Volume or arrows   Move       Menu or OK   Open",2,MUTED);
#else
    label(WIDTH/2,495,"Arrows   Move       Enter   Open",2,MUTED);
#endif
}

static const char *port_power(enum tv_presence status) {
    if (status == TV_PRESENT) return "5V present";
    if (status == TV_ABSENT) return "No 5V";
    return "Unknown";
}

static void input_status(unsigned now, enum tv_source selected, const char *status) {
    struct tv_inputs info;
    board_inputs(&info);
    background(now);
    text(58,112,"Inputs",4,WHITE);
#ifdef TV_MT5387
    text(463,125,"PORT STATUS",2,MUTED);
#else
    text(463,125,"SIMULATED PORTS",2,MUTED);
#endif
    for (int source = TV_RF; source <= TV_PHOTO; ++source) {
        int y = 172 + (source-TV_RF)*46;
        int focus = (enum tv_source)source == selected;
        if (focus) rounded(56,y,346,40,10,0x154138);
        text(74,y+11,tv_source_name(source),2,focus ? MINT : WHITE);
        if ((enum tv_source)source == info.active) disc(375,y+20,5,MINT);
    }
    const char *rows[][2] = {
        {"HDMI 1", port_power(info.hdmi1)}, {"HDMI 2", port_power(info.hdmi2)},
        {"HDMI switch", tv_source_name(info.hdmi_mux)},
        {"Tuner", info.tuner == TV_TCL_DA58CT ? "TCL DA58CT" :
                  info.tuner == TV_LG_TDVWH810F ? "LG TDVWH810F" : "Unknown"},
        {"Tuner PLL", info.tuner_lock == TV_PRESENT ? "Locked" :
                      info.tuner_lock == TV_ABSENT ? "Unlocked" : "Unknown"},
        {"Active input", tv_source_name(info.active)}
    };
    for (int i = 0; i < 6; ++i) {
        text(463,183+i*49,rows[i][0],2,MUTED);
        text(737,183+i*49,rows[i][1],2,WHITE);
        rect(463,214+i*49,494,1,0x303842);
    }
    text(58,512,status,2,MINT);
}

static void pattern(unsigned mode) {
    if (mode) {
        static const unsigned solid[] = {0,0xff0000,0x00ff00,0x0000ff,WHITE,0};
        rect(0,0,WIDTH,HEIGHT,solid[mode]);
        return;
    }
    rect(0,0,WIDTH,HEIGHT,0x131720);
    for (int edge = 0; edge <= 50; edge += 25) {
        int y = edge*HEIGHT/WIDTH;
        unsigned tone = edge == 0 ? MINT : 0x717984;
        rect(edge,y,WIDTH-2*edge,3,tone);
        rect(edge,HEIGHT-3-y,WIDTH-2*edge,3,tone);
        rect(edge,y,3,HEIGHT-2*y,tone);
        rect(WIDTH-3-edge,y,3,HEIGHT-2*y,tone);
    }
    label(WIDTH/2,66,"DIAMOND    /    16:9 DISPLAY TEST",3,WHITE);
    for (int i = 0; i < 8; ++i) rect(72+i*110,128,110,222,bars[i]);
    for (int i = 0; i < 16; ++i) rect(72+i*55,370,55,80,i*0x111111u);
    disc(WIDTH/2,239,83,0x0d1320);
    disc(WIDTH/2,239,78,WHITE);
    disc(WIDTH/2,239,73,0x0d1320);
    label(WIDTH/2,224,"16:9",4,WHITE);
    label(WIDTH/2,482,"Edge guides    0%    2.5%    5%",2,MUTED);
}

static void system_info(unsigned now, const char *update) {
    background(now);
    text(85,132,"System",4,WHITE);
    static const char *const rows[][2] = {
        {"Target", "Vizio M260VA / M260VA-MX"},
#ifdef TV_MT5387
        {"Machine", "MediaTek MT5387"},
        {"Processor", "ARM926EJ-S  /  ARMv5TEJ"},
        {"Display", "OSD plane 1"},
        {"Remote", "Vizio NEC"}
#else
        {"Machine", "QEMU Versatile/PB"},
        {"Processor", "ARM926EJ-S  /  ARMv5TEJ"},
        {"Virtual RAM", "64 MiB"},
        {"Display", "1024 x 576  /  PL110"}
#endif
    };
    for (int i = 0; i < 5; ++i) {
        text(88,209+50*i,rows[i][0],2,MUTED);
        text(389,209+50*i,rows[i][1],2,WHITE);
        rect(88,239+50*i,848,1,0x252e38);
    }
    text(88,480,update,2,MINT);
    text(88,516,"Arrows   Hardware      Back   Home",2,MUTED);
}

static const char *state(enum tv_presence present) {
    return present == TV_PRESENT ? "Yes" : present == TV_ABSENT ? "No" : "Unknown";
}

static char *decimal(char *dst, unsigned value) {
    if (value >= 10) dst = decimal(dst, value/10);
    *dst++ = '0' + value%10;
    *dst = 0;
    return dst;
}

static void hardware_status(unsigned now) {
    struct tv_inputs info;
    board_inputs(&info);
    char size[24] = "Unknown", ambient[12] = "Unknown";
    if (info.rx.pixels && info.rx.lines) {
        char *end = decimal(size, info.rx.pixels);
        *end++ = 'x';
        decimal(end, info.rx.lines);
    }
    if (info.av.ambient_adc >= 0) decimal(ambient, (unsigned)info.av.ambient_adc);
    background(now);
    text(62,118,"Hardware",4,WHITE);
#ifndef TV_MT5387
    text(732,128,"SIMULATED VALUES",2,MUTED);
#endif
    const char *rows[][2] = {
        {"HDMI switch", tv_source_name(info.hdmi_mux)}, {"Clock", state(info.rx.clock)},
        {"Sync", state(info.rx.sync)}, {"Active counts", size},
        {"Interlaced", state(info.rx.interlaced)}, {"Panel requested", state(info.av.lvds_power)},
        {"Backlight request", state(info.av.backlight)}, {"Headphones", state(info.av.headphones)},
        {"Amplifier gate", state(info.av.amp_gate)}, {"Ambient ADC", ambient}
    };
    for (int i = 0; i < 10; ++i) {
        int x = 64 + 468*(i/5), y = 202 + 55*(i%5);
        text(x, y, rows[i][0], 2, MUTED);
        text(x+250, y, rows[i][1], 2, WHITE);
        rect(x, y+33, 424, 1, 0x303842);
    }
    text(64,512,"Arrows   System      Back   Home",2,MINT);
}

void dashboard(void) {
    enum page page = HOME, selected = DISPLAY;
    unsigned buffer = 0, mode = 0, last = board_ticks(), elapsed = 0;
    unsigned last_second = 0, fraction = 0;
    static const char *const messages[] = {
        [USB_UNAVAILABLE] = "USB updates unavailable on this board",
        [USB_NONE] = "No DIAMOND.CTW found on USB",
        [USB_INVALID] = "Invalid USB volume or update. No changes made.",
        [USB_OLD] = "This update is already installed or older.",
        [USB_READY] = "Verified update. Press OK again to install, Back to cancel.",
        [USB_CHANGED] = "USB update changed. Check it again.",
        [USB_FAILED] = "Update failed. Current firmware preserved.",
        [USB_RESTART] = "Update staged. Restart to try the new firmware.",
        [USB_RAM_READY] = "OK   Run Linux in RAM without installing. Back   Cancel"
    };
    static struct tv_pending pending;
    const char *status = "OK   Check USB for updates";
    enum tv_source source = TV_HDMI1;
    const char *input_hint = "Arrows   Move      OK   Select      Back   Home";
    const char *input_message = input_hint;
    int running = 0, dirty = 1;
    for (;;) {
        uint32_t now = board_seconds(), ticks = board_ticks();
        if (running) {
            fraction += ticks - last;
            if (fraction >= 1000000) {
                elapsed = (elapsed + fraction/1000000) % 360000;
                fraction %= 1000000;
                if (page == TIMER) dirty = 1;
            }
        }
        last = ticks;
        enum key key = board_key();
        if (key != NONE) {
            dirty = 1;
            if (page == SLEEP || key == BACK || key == POWER_KEY ||
                (key == INPUT_KEY && page != HOME)) {
                pending.version = 0;
                status = "OK   Check USB for updates";
                input_message = input_hint;
                if (page != SLEEP && key == POWER_KEY && board_standby()) page = SLEEP;
                else page = HOME;
            } else if (page == HOME) {
                if (key == INPUT_KEY) { page = INPUTS; selected = INPUTS; }
                if (key == SELECT) { page = selected; mode = 0; }
                if (key == LEFT) selected = selected == TIMER ? INPUTS : selected-1;
                if (key == RIGHT) selected = selected == INPUTS ? TIMER : selected+1;
            } else if (page == INPUTS) {
                input_message = input_hint;
                if (key == LEFT) source = source == TV_RF ? TV_PHOTO : source-1;
                if (key == RIGHT) source = tv_source_next(source);
                if (key == SELECT && board_select(source))
                    input_message = "Source unavailable. Current input preserved.";
            } else if (page == DEVICE) {
                if (key == LEFT || key == RIGHT) {
                    pending.version = 0;
                    mode ^= 1;
                    status = "OK   Check USB for updates";
                } else if (key == SELECT && !mode) {
                    status = messages[board_update(&pending)];
                    board_log(status);
                }
            } else if (page == DISPLAY) {
                mode = (mode + (key == LEFT ? 5 : 1)) % 6;
            } else if (page == TIMER) {
                if (key == SELECT) running = !running;
                else { elapsed = fraction = 0; running = 0; }
            }
        }
        if (dirty || (page != DISPLAY && page != SLEEP && last_second != now)) {
            canvas = frames[buffer ^= 1];
            if (page == HOME) home(selected, now);
            if (page == DISPLAY) pattern(mode);
            if (page == DEVICE) {
                if (mode) hardware_status(now);
                else system_info(now, status);
            }
            if (page == INPUTS) input_status(now, source, input_message);
            if (page == SLEEP) rect(0, 0, WIDTH, HEIGHT, 0);
            if (page == TIMER) {
                char value[9];
                time_text(value,elapsed);
                background(now);
                label(WIDTH/2,140,running ? "RUNNING" : "STOPWATCH",3,MINT);
                label(WIDTH/2,210,value,12,WHITE);
#ifdef TV_MT5387
                label(WIDTH/2,461,"OK   Start or pause      Left   Reset      Back   Home",2,MUTED);
#else
                label(WIDTH/2,461,"Enter   Start or pause      Left   Reset      Esc   Home",2,MUTED);
#endif
            }
            board_display(&canvas[0][0]);
            if (dirty) {
                static const char *const pages[] = {"HOME","STOPWATCH","DISPLAY","SYSTEM","INPUTS","SLEEP"};
                board_log(page == DEVICE && mode ? "HARDWARE" : pages[page]);
            }
            dirty = 0;
            last_second = now;
        }
        board_wait();
    }
}
