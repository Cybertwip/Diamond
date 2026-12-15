// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel.h"
#include "labels.h"

#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
#define BG 0x102421u
#define FOCUS 0x175448u
#define WHITE 0xf4faf7u
#define MINT 0x72ecccu
#define DIMMED 0xa2beb5u
#if BOARD==1
enum { W=640, H=480 };
#else
enum { W=600, H=1024 };
#endif
enum page { CLOSED, MAIN, LANG, CONFIRM, NETWORKS, KEYBOARD, INTERFACE };
static enum page view;
static unsigned cursor, dirty, reboot, toast, notice_until, restore;
static enum text notice;
struct controls *host;
uint32_t now_ms;
static const enum text items[]={T_RESUME,T_WIFI,T_LANG,T_INTERFACE,T_RESTART,T_SHUTDOWN};
static const enum text links[]={T_AUTO,T_USB,T_WIFI};
static const char *tr(enum text t) { return words[t][prefs.language]; }
static void rect(int x, int y, int width, int height, uint32_t color) {
    y+=(H-480)/2;
    if (x<0 || y<0 || x+width>W || y+height>H) return;
    for (int j=0;j<height;j++) {
        unsigned start=(y+j)*W+x;
#if BOARD==1
        volatile uint32_t *dst=(volatile uint32_t *)host->fb+start;
        for (int i=0;i<width;i++) *dst++=color|0xff000000u;
#else
        volatile uint8_t *dst=host->fb+start*3;
        for (int i=0;i<width;i++) {
            *dst++=color; *dst++=color>>8; *dst++=color>>16;
        }
#endif
    }
}
static const struct glyph *lookup(unsigned code) {
    unsigned lo=0, hi=COUNT(glyphs);
    while (lo<hi) {
        unsigned mid=(lo+hi)/2;
        if (glyphs[mid].code==code) return &glyphs[mid];
        if (glyphs[mid].code<code) lo=mid+1;
        else hi=mid;
    }
    return &glyphs['?'-' '];
}
static void text(int x,int y,const char *s,unsigned color,int limit) {
    const unsigned char *p=(const unsigned char *)s;
    while (*p) {
        unsigned c=*p++;
        if (c>=192) {
            unsigned more=c>=240?3:c>=224?2:1;
            c&=63u>>more;
            while (more-- && (*p&192)==128) c=(c<<6)|(*p++&63);
        }
        const struct glyph *g=lookup(c);
        int width=c>=0x2e80 ? 32 : 16;
        if (x+width>limit) break;
        for (int row=0;row<16;row++) {
            for (int col=0;col<16;col++) {
                int dx=col*2-(32-width)/2;
                if (dx>=0 && dx<width && (g->rows[row]&(0x8000u>>col)))
                    rect(x+dx,y+row*2,2,2,color);
            }
        }
        x+=width;
    }
}
static void go(enum page page,unsigned selected) {
    view=page; cursor=selected; dirty=1;
    if (page==CLOSED) { restore=1; notice_until=0; }
}
static void notify(enum text t) {
    if (notice_until && notice==T_FAILED && t!=T_SAVED) return;
    notice=t; notice_until=now_ms+2200; dirty=1;
}
static void save(void) {
    notify(settings_save() ? T_FAILED : T_SAVED);
}
static void row(unsigned i,unsigned top,const char *label,const char *badge) {
    int y=91+(i-top)*51;
    if (i==cursor) { rect(44,y, W-88,47,FOCUS); rect(44,y,4,47,MINT); }
    text(63,y+7,label,i==cursor ? WHITE : DIMMED,badge ? W-145 : W-56);
    if (badge) text(W-135,y+7,badge,MINT,W-56);
}
static void cycle(int step,unsigned count) {
    cursor=(cursor+count+step)%count;
    dirty=1;
}
#if BOARD==1
static const char *const keys[]={
    "qwertyuiopasdfghjkl'zxcvbnm,.-",
    "QWERTYUIOPASDFGHJKL:ZXCVBNM_!?",
    "1234567890@#$%&*()+=|/\\|~<>^;\"",
    "[]{}\x60!?#$_-+=:,.@%&*0123456789"
};
static char password[64];
static unsigned page,selected;
enum { LINK_GRACE_MS=3000 };
static uint32_t without_usb;
static int boot_grace, auto_grace, skip_wifi;
static enum { NO_REQUEST, USER_SCAN, USER_JOIN } radio_request;
static void manual_scan(void) {
    radio_request=USER_SCAN;
    wifi_scan(0);
}
static void manual_join(const char *pass) {
    radio_request=USER_JOIN;
    wifi_connect(selected,pass);
}
static void erase(void) {
    volatile char *p=password;
    for (unsigned i=0;i<sizeof password;i++) p[i]=0;
}
static void keyboard(void) {
    text(55,93,networks[selected].ssid,WHITE,W-60);
    char mask[33]={0};
    unsigned len=strlen(password);
    memset(mask,'*',len>32 ? 32 : len);
    text(55,135,mask,MINT,W-56);
    for (unsigned i=0;i<35;i++) {
        unsigned x=i<30 ? 55+(i%10)*53 : 55+(i-30)*106;
        unsigned y=191+(i/10)*52;
        int w=i<30 ? 49 : 102;
        rect(x,y,w,47,cursor==i ? FOCUS : 0x203a36);
        char letter[]={i<30 ? keys[page][i] : 0,0};
        const char *labels[]={"Aa#",tr(T_SPACE),tr(T_DELETE),tr(T_CANCEL),"OK"};
        text(x+(i<30 ? 17 : 8),y+7,i<30 ? letter : labels[i-30],cursor==i ? MINT : WHITE,x+w);
    }
}
static void keypress(enum key k) {
    unsigned len=strlen(password);
    if (k==BACK || (k==ACCEPT && cursor==33)) { erase(); go(NETWORKS,selected+2); }
    else if (k==DEL || (k==ACCEPT && cursor==32)) { if (len) password[len-1]=0; }
    else if (k==SHIFT || (k==ACCEPT && cursor==30)) page=(page+1)%COUNT(keys);
    else if (k==ACCEPT && cursor==34) {
        if (len<8) { notify(T_AUTH); return; }
        manual_join(password); erase(); go(NETWORKS,0);
    } else if (k==ACCEPT && len<63) password[len]=cursor==31 ? ' ' : keys[page][cursor];
    else if (k==LEFT || k==RIGHT) cycle(k==LEFT ? -1 : 1,35);
    else if (k==DOWN) cursor=cursor<20 ? cursor+10 : cursor<30 ? 30+(cursor-20)/2 : (cursor-30)*2;
    else if (k==UP) cursor=cursor<10 ? 30+cursor/2 : cursor<30 ? cursor-10 : 20+(cursor-30)*2;
    dirty=1;
}
static enum text network_status(void) {
    switch (wifi) {
    case BUSY: return T_SCANNING;
    case JOINING: return T_JOINING;
    case ONLINE: return network_ready() ? T_JOINED : T_JOINING;
    case FAILED: return T_ERROR;
    case SCANNED: return network_count ? T_WIFI : T_EMPTY;
    case UNAVAILABLE: return T_UNAVAILABLE;
    case WAIT_POWER: return T_CHECK_USB;
    default: return T_LOST;
    }
}
#endif
static unsigned count(void) {
    if (view==MAIN) return COUNT(items);
    if (view==LANG) return COUNT(languages);
    if (view==INTERFACE) return COUNT(links);
    if (view==CONFIRM) return 2;
#if BOARD==1
    if (view==NETWORKS) return 2+network_count+(wifi==ONLINE);
#endif
    return 1;
}
static void paint(void) {
    dirty=0;
    rect(24,16,W-48,448,BG);
    rect(24,16,W-48,4,MINT);
    enum text title=view==MAIN ? T_POWER : view==LANG ? T_PICK : view==INTERFACE ? T_INTERFACE :
                    view==CONFIRM ? (reboot ? T_RESTART : T_SHUTDOWN) : T_UNAVAILABLE;
#if BOARD==1
    if (view==NETWORKS) title=network_status();
    if (view==KEYBOARD) title=T_PASS;
#endif
    text(57,39,tr(title),MINT,W-50);
    unsigned top=cursor>=6 ? cursor-5 : 0;
    for (unsigned i=top;i<count() && i<top+6;i++) {
        if (view==MAIN) row(i,top,tr(items[i]),i==3 ? tr(links[prefs.transport]) : i==2 ? ">" : NULL);
        if (view==INTERFACE) row(i,top,tr(links[i]),prefs.transport==i ? "*" : NULL);
        if (view==LANG) row(i,top,languages[i],prefs.language==i ? "*" : NULL);
        if (view==CONFIRM) row(i,top,tr(i ? title : T_CANCEL),NULL);
#if BOARD==1
        if (view==NETWORKS) {
            if (i<2) row(i,top,tr(i ? T_OFF : T_SCAN),NULL);
            else if (wifi==ONLINE) row(i,top,prefs.wifi.ssid,network_ready() ? "*" : "DHCP");
            else row(i,top,networks[i-2].ssid,networks[i-2].encrypted ? "PSK" : NULL);
        }
#else
        if (view==NETWORKS) row(0,0,tr(T_BACK),NULL);
#endif
    }
#if BOARD==1
    if (view==KEYBOARD) keyboard();
    const char *hint=tr(view==KEYBOARD ? T_TYPE : T_SELECT);
#else
    const char *hint="VOL +/-     POWER   OK";
#endif
    rect(50,408,W-100,1,FOCUS);
    text(55,419,notice_until ? tr(notice) : hint,notice_until ? MINT : DIMMED,W-44);
#ifndef PANEL_TEST
    asm volatile("dsb sy" ::: "memory");
#endif
}
static void press(enum key k) {
    if (view==CLOSED) {
        if (k==POWER) go(MAIN,0);
        return;
    }
    notice_until=0;
    dirty=1;
    if (k==POWER) k=BOARD==2 ? ACCEPT : BACK;
#if BOARD==1
    if (view==KEYBOARD) { keypress(k); return; }
#endif
    if (k==BACK) { go(view==MAIN ? CLOSED : MAIN,0); return; }
    if (k==DOWN || k==UP) { cycle(k==DOWN ? 1 : -1,count()); return; }
    if (k!=ACCEPT) return;
    if (view==MAIN) {
        if (!cursor) go(CLOSED,0);
        else if (cursor==2) go(LANG,prefs.language);
        else if (cursor==3) go(INTERFACE,prefs.transport);
        else if (cursor>=4) { reboot=cursor==4; go(CONFIRM,0); }
        else {
            go(NETWORKS,0);
#if BOARD==1
            if (wifi==OFFLINE || wifi==FAILED) manual_scan();
#endif
        }
    } else if (view==INTERFACE) {
#if BOARD==1
        if (cursor==LINK_WIFI && !prefs.wifi.ssid[0]) {
            go(NETWORKS,0); manual_scan(); return;
        }
        radio_request=NO_REQUEST;
        skip_wifi=0;
        if (cursor==LINK_USB || (cursor==LINK_AUTO && host->configured) ||
            wifi==FAILED || wifi==UNAVAILABLE) wifi_off();
#else
        if (cursor==LINK_WIFI) { notify(T_UNAVAILABLE); return; }
#endif
        prefs.transport=cursor; save(); go(MAIN,3);
    } else if (view==CONFIRM) {
        if (cursor) { power_request(reboot); notify(T_RETRY); }
        go(MAIN,0);
    } else if (view==LANG) {
        prefs.language=cursor; save(); go(MAIN,2);
    } else if (view==NETWORKS) {
#if BOARD==1
        if (cursor==1) {
            radio_request=NO_REQUEST;
            wifi_off(); memset(&prefs.wifi,0,sizeof prefs.wifi);
            prefs.transport=LINK_AUTO; save(); go(MAIN,1);
        } else if (wifi==BUSY || wifi==JOINING) return;
        else if (!cursor) manual_scan();
        else if (wifi==ONLINE) go(MAIN,1);
        else {
            selected=cursor-2;
            if (networks[selected].encrypted) { erase(); page=0; go(KEYBOARD,0); }
            else { manual_join(NULL); cursor=0; }
        }
#else
        go(MAIN,1);
#endif
    }
}
#if BOARD==1
static unsigned link_policy(unsigned configured, unsigned prior_usb) {
    // A USB reset is not an unplug. Wait for the host to reconfigure before
    // taking the worker away from CDC, including on a cold AUTO boot.
    if (configured || prior_usb) { auto_grace=1; without_usb=now_ms; }
    else if (now_ms-without_usb>=LINK_GRACE_MS) auto_grace=0;
    int browsing=view==NETWORKS || view==KEYBOARD;
    if (radio_request==USER_SCAN && !browsing) {
        wifi_off();
        radio_request=NO_REQUEST;
    }
    if (radio_request==USER_JOIN && wifi!=BUSY && wifi!=JOINING && wifi!=WAIT_POWER) {
        if (wifi==ONLINE) skip_wifi=0;
        radio_request=NO_REQUEST;
    }
    int manual=browsing || radio_request==USER_JOIN;
    int prefer=!skip_wifi && prefs.wifi.ssid[0] &&
        (prefs.transport==LINK_WIFI || (prefs.transport==LINK_AUTO && !auto_grace));
    if (!prefer && !manual && wifi!=OFFLINE) wifi_off();
    if (prefer && !manual && !boot_grace && wifi==OFFLINE) wifi_scan(1);
    return prefer || manual ? PREFER_WIFI : 0;
}
#endif
#ifndef PANEL_TEST
extern char __bss[], __end[];
__attribute__((section(".panel_entry")))
#endif
unsigned panel(struct controls *io,unsigned init) {
    static uint32_t last,stable,started,previous_usb,previous_cores;
    static enum key raw;
    static int armed;
    if (init) {
#ifndef PANEL_TEST
        memset(__bss,0,(uintptr_t)__end-(uintptr_t)__bss);
#endif
        host=io; hw_init(); started=now_ms=ticks_ms();
        settings_load();
#if BOARD==1
        without_usb=started;
        auto_grace=boot_grace=1;
        skip_wifi=previous_usb=0;
        radio_request=NO_REQUEST;
#endif
        return 0;
    }
    now_ms=ticks_ms();
    unsigned flags=0;
#if BOARD==1
    if (now_ms-started>=LINK_GRACE_MS) boot_grace=0;
#else
    (void)started;
#endif
    if (now_ms-last>=12) {
        last=now_ms;
        enum key key=sample_key();
        if (key!=raw) { raw=key; stable=now_ms; }
        else if (now_ms-stable>=36) {
#if BOARD==1
            // B may already be down at handoff. This one-shot override
            // never changes the saved profile or the preferred interface.
            if (key==BACK && view==CLOSED && boot_grace && prefs.wifi.ssid[0] &&
                !skip_wifi && prefs.transport!=LINK_USB) {
                skip_wifi=1;
                notify(T_SKIP_WIFI);
            }
#endif
            if (!key) armed=1;
            else if (armed) { armed=0; press(key); }
        }
    }
#if BOARD==1
    static unsigned prior_ip;
    static enum status old_wifi;
    static uint32_t power_wait;
    static int power_notice;
    flags|=link_policy(io->configured,previous_usb);
    wifi_poll();
    unsigned ip=wifi==ONLINE && network_ready();
    if (ip) flags|=WIRELESS;
    if (prior_ip!=ip) {
        prior_ip=ip;
        if (ip) notify(T_JOINED);
        dirty=1;
    }
    if (wifi!=old_wifi) {
        old_wifi=wifi;
        if (view==NETWORKS) { cursor=0; dirty=1; }
        if (wifi==FAILED || wifi==UNAVAILABLE) notify(network_status());
        if (wifi==WAIT_POWER) { power_wait=now_ms; power_notice=1; }
    }
    if (wifi==WAIT_POWER && power_notice && now_ms-power_wait>=1000) {
        power_notice=0;
        notify(T_CHECK_USB);
    }
#endif
    if (io->cores!=previous_cores) {
        previous_cores=io->cores;
        dirty=1;
    }
    if (io->configured!=previous_usb) {
        previous_usb=io->configured;
        notify(io->configured ? T_USB_ON : T_USB_OFF);
    }
    if (notice_until && (int32_t)(now_ms-notice_until)>=0) { notice_until=0; dirty=1; }
    if (view!=CLOSED) {
        flags|=SHOWING;
        toast=0;
        if (dirty) paint();
    } else if (notice_until) {
        if (dirty) {
            rect(32,23,W-64,54,FOCUS);
            text(51,34,tr(notice),MINT,W-48);
            toast=1;
            dirty=0;
        }
    } else if (toast) { restore=1; toast=0; }
    if (restore) { flags|=RESTORE; restore=0; }
    return flags;
}
void notify_save_failed(void) { notify(T_FAILED); }
