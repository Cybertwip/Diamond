// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel.h"
#include "labels.h"
#if BOARD==2
#include "../pixi_rgb.h"
#include "wcnss.h"
static struct wcnss_status qualcomm;
static enum nv_status nv;
static enum wcnss_step handoff;
#define PIXI_SMEM ((volatile uint32_t *)0x86300000u)
static void check_radio(void) {
    if (handoff>=WC_OPENING && handoff<=WC_CBC) return;
    // SMEM is the one MiB APPS shared region of the 9006W. Never read
    // the surrounding secure firmware or modem carveouts.
    qualcomm=wcnss_probe(PIXI_SMEM);
    nv=pixi_nv_probe();
    // MSM8916 APCS IPC register at offset 8. Only WCNSS_CTRL can ring
    // this mailbox, after validating both the endpoint and its FIFO.
    handoff=wcnss_begin(PIXI_SMEM,(volatile uint32_t *)0x0b011008u,nv,now_ms);
}
#endif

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
enum page { CLOSED, MAIN, LANG, CONFIRM, NETWORKS, KEYBOARD, INTERFACE, NOTICES };
static enum page view;
static unsigned cursor, dirty, reboot, toast, notice_until, restore;
static enum text notice;
static enum text recent[6];
static unsigned messages;
#if BOARD==2
static unsigned single;
static enum page drawn;
static unsigned drawn_cursor,drawn_top,drawn_single,drawn_notice;
#endif
struct controls *host;
uint32_t now_ms;
static const enum text items[]={T_RESUME,T_WIFI,T_LANG,T_INTERFACE,T_NOTICES,T_RESTART,T_SHUTDOWN};
static const enum text links[]={T_AUTO,T_BRIDGE,T_WIFI};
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
        pixi_span(host->fb+start*3,width,color);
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
static const struct glyph *next_glyph(const unsigned char **p) {
    unsigned c=*(*p)++;
    if (c>=192) {
        unsigned more=c>=240?3:c>=224?2:1;
        c&=63u>>more;
        while (more-- && (**p&192)==128) c=(c<<6)|(*(*p)++&63);
    }
    return lookup(c);
}
static int text_width(const char *s) {
    const unsigned char *p=(const unsigned char *)s;
    int width=0;
    while (*p) width+=next_glyph(&p)->code>=0x2e80 ? 32 : 16;
    return width;
}
static void draw_text(int x,int y,const char *s,unsigned color,int limit,int small) {
    const unsigned char *p=(const unsigned char *)s;
    while (*p) {
        const struct glyph *g=next_glyph(&p);
        // Diamond normalizes every glyph to a 16x16 bitmap. Narrow
        // characters already contain doubled columns. Use all 16.
        int scale=g->code>=0x2e80 ? 2 : 1;
        int width=(16*scale)>>small;
        if (x+width>limit) break;
        for (int row=0;row<16;row++) {
#if BOARD==2
            // Adjacent ink pixels can share aligned BGR writes. Preserve the
            // original downsampling rule when two columns map to one pixel.
            unsigned bits=g->rows[row];
            for (int col=0;col<16;) {
                if (!(bits&(0x8000u>>col))) { ++col; continue; }
                int first=(col*scale)>>small;
                do { ++col; } while (col<16 && (bits&(0x8000u>>col)));
                int end=(((col-1)*scale)>>small)+(small ? 1 : scale);
                rect(x+first,y+((row*2)>>small),end-first,2>>small,color);
            }
#else
            for (int col=0;col<16;col++) {
                if (g->rows[row]&(0x8000u>>col))
                    rect(x+((col*scale)>>small),y+((row*2)>>small),small ? 1 : scale,2>>small,color);
            }
#endif
        }
        x+=width;
    }
}
static void text(int x,int y,const char *s,unsigned color,int limit) {
    draw_text(x,y,s,color,limit,0);
}
static void go(enum page page,unsigned selected) {
    view=page; cursor=selected; dirty=1;
    if (page==CLOSED) { restore=1; notice_until=0; }
}
static void remember(enum text t) {
    if (messages && recent[0]==t) return;
    if (messages<COUNT(recent)) messages++;
    for (unsigned i=messages-1;i;i--) recent[i]=recent[i-1];
    recent[0]=t;
    if (view==NOTICES) dirty=1;
}
static void notify(enum text t) {
    remember(t);
    if (notice_until && notice==T_FAILED && t!=T_SAVED) return;
    notice=t; notice_until=now_ms+3000; dirty=1;
}
static void save(void) {
    notify(settings_save() ? T_FAILED : T_SAVED);
}
static void row(unsigned i,unsigned top,const char *label,const char *badge) {
    int step=view==MAIN ? 44 : 51;
    int y=91+(i-top)*step;
    int active=view!=NOTICES && i==cursor;
    if (active) { rect(44,y,W-88,step-3,FOCUS); rect(44,y,4,step-3,MINT); }
    text(63,y+4,label,active ? WHITE : DIMMED,badge ? W-157 : W-56);
    if (badge) text(W-150,y+4,badge,MINT,W-48);
}
static void cycle(int step,unsigned count) {
    cursor=(cursor+count+step)%count;
    dirty=1;
}
#if BOARD==1
int navigation_active(void) { return view!=CLOSED; }
static char password[64];
static unsigned selected;
enum { LINK_GRACE_MS=3000 };
static int boot_grace, skip_wifi;
static unsigned usb_hold, manual_wifi;
static uint32_t last_usb;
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
/* Port of Diamond's j36-ultra/rust/src/keyboard.rs. keyrows is
 * generated from that file. Centers are in half-key units. */
enum keyboard_page { LETTERS, NUMBERS, SYMBOLS };
static struct {
    unsigned row, col, page, shifted, caps, reveal;
} kb;
static const unsigned columns[]={10,9,9,3};
static int units(unsigned r,unsigned c) {
    if (r==3) return c==0 ? 4 : c==1 ? 11 : 5;
    return r==2 && (c==0 || c==8) ? 3 : 2;
}
static int center(unsigned r,unsigned c) {
    int pos=r==1 ? 2 : 0;
    for (unsigned i=0;i<c;i++) pos+=2*units(r,i);
    return pos+units(r,c);
}
static void vertical(int delta) {
    int x=center(kb.row,kb.col);
    kb.row=(kb.row+4+delta)%4;
    int nearest=100;
    for (unsigned i=0;i<columns[kb.row];i++) {
        int d=__builtin_abs(center(kb.row,i)-x);
        if (d<nearest) { nearest=d; kb.col=i; }
    }
}
static char character(unsigned r,unsigned c) {
    char value=keyrows[kb.page][r][r==2 ? c-1 : c];
    return kb.page==LETTERS && kb.shifted ? value-32 : value;
}
static void cap(int x,int y,int width,unsigned color) {
    static const unsigned char corner[]={6,4,3,2,1,1};
    for (int i=0;i<41;i++) {
        int edge=i<6 ? corner[i] : i>34 ? corner[40-i] : 0;
        int light=(40-i)*26/40;
        rect(x+edge,y+i,width-edge*2,1,color+0x010101u*light);
    }
}
static void keyboard(void) {
    rect(0,0,W,H,0x111728);
    text(24,28,tr(T_PASS),WHITE,W-24);
    text(24,75,networks[selected].ssid,0xaebdd6,W-24);
    rect(20,120,W-40,44,0x29354b);
    unsigned len=strlen(password), shown=len>36 ? 36 : len;
    char mask[37];
    memset(mask,'*',shown); mask[shown]=0;
    text(30,126,kb.reveal ? password+len-shown : mask,WHITE,W-26);
    text(24,186,notice_until ? tr(notice) : "SELECT SHIFT   Y SHOW/HIDE   START OK",MINT,W-16);
    rect(8,244,W-16,202,0x17263d);
    for (unsigned r=0;r<4;r++) {
        for (unsigned c=0;c<columns[r];c++) {
            int w=units(r,c)*30-5,x=center(r,c)*15+20-(w+5)/2,y=250+r*48;
            int shift=r==2 && !c, del=r==2 && c==8, done=r==3 && c==2;
            unsigned color=kb.row==r && kb.col==c ? 0x257ee2 :
                done && len>=8 ? 0x128666 : shift || del || (r==3 && c!=1) ? 0x30394d : 0x424b60;
            cap(x,y,w,color);
            if (shift && kb.page==LETTERS) {
                int cx=x+w/2, cy=y+18;
                for (int i=0;i<10;i++) rect(cx-i,cy-9+i,2*i+1,1,WHITE);
                rect(cx-4,cy,9,9,WHITE);
                if (kb.caps) rect(cx-9,cy+11,19,3,WHITE);
                if (kb.shifted) rect(x+8,y+16,5,5,MINT);
                continue;
            }
            char letter[2]={0};
            const char *label;
            if (r==3) label=!c ? (kb.page==LETTERS ? "123" : "ABC") : c==1 ? tr(T_SPACE) : tr(T_DONE);
            else if (del) label=tr(T_DELETE);
            else if (shift) label=kb.page==NUMBERS ? "#+=" : "123";
            else { letter[0]=character(r,c); label=letter; }
            int wide=text_width(label);
            int small=wide>w-6;
            int width=small ? wide/2 : wide;
            draw_text(x+(w-width)/2,y+(41-(small ? 16 : 32))/2,label,WHITE,x+w,small);
        }
    }
    const char *help=tr(T_TYPE);
    draw_text(20,446,help,0xbcc8df,W-20,text_width(help)>W-40);
}
static void keypress(enum key key) {
    unsigned len=strlen(password),r=kb.row,c=kb.col;
    if (key==BACK) {
        erase();
        go(NETWORKS,selected+2);
    } else if (key==LEFT || key==RIGHT) kb.col=(c+columns[r]+(key==LEFT ? -1 : 1))%columns[r];
    else if (key==UP || key==DOWN) vertical(key==UP ? -1 : 1);
    else if (key==DEL || (key==ACCEPT && r==2 && c==8)) {
        if (len) password[len-1]=0;
    } else if (key==REVEAL) kb.reveal=!kb.reveal;
    else if (key==START || (key==ACCEPT && r==3 && c==2)) {
        if (len<8) { notify(T_AUTH); return; }
        manual_join(password); erase(); go(NETWORKS,0);
    } else if (key==SELECT_LINK || (key==ACCEPT && r==2 && !c)) {
        if (kb.page==LETTERS) { kb.shifted=!kb.shifted; kb.caps=0; }
        else kb.page=kb.page==NUMBERS ? SYMBOLS : NUMBERS;
    } else if (key==ACCEPT && r==3 && !c) {
        kb.page=kb.page==LETTERS ? NUMBERS : LETTERS;
        kb.shifted=kb.caps;
    } else if (key==ACCEPT && len<sizeof password-1) {
        password[len]=r==3 ? ' ' : character(r,c);
        if (r!=3) kb.shifted=kb.caps;
    }
    dirty=1;
}
static enum text network_status(void) {
    switch (wifi) {
    case BUSY: return T_SCANNING;
    case JOINING: return T_JOINING;
    case ONLINE: return network_ready() ? T_JOINED : network_dhcp_delayed() ? T_DHCP_RETRY : T_DHCP;
    case FAILED:
        switch (wifi_problem) {
        case SCAN_FAILED: return T_SCAN_FAILED;
        case AUTH_FAILED: return T_AUTH;
        case LEASE_FAILED: return T_DHCP_RETRY;
        case LINK_LOST: return T_WIFI_OFF;
        default: return T_ERROR;
        }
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
    if (view==NOTICES) return messages;
    if (view==CONFIRM) return 2;
#if BOARD==1
    if (view==NETWORKS) return 2+network_count+(wifi==ONLINE);
#else
    if (view==NETWORKS) return 2;
#endif
    return 1;
}
static void draw_title(enum text title) {
    rect(24,16,W-48,448,BG);
    rect(24,16,W-48,4,MINT);
    text(57,39,tr(title),MINT,W-50);
}
static void paint(void) {
    dirty=0;
    unsigned rows=view==MAIN ? COUNT(items) : 6;
    unsigned top=cursor>=rows ? cursor+1-rows : 0;
    enum text title=view==MAIN ? T_POWER : view==LANG ? T_PICK : view==INTERFACE ? T_INTERFACE : view==NOTICES ? T_NOTICES :
                    view==CONFIRM ? (reboot ? T_RESTART : T_SHUTDOWN) : T_UNAVAILABLE;
    // The idle hints and keyboard extend past the popup. Clear those
    // margins too, including the last scanline, when replacing the view.
#if BOARD==1
    if (view==KEYBOARD) { keyboard(); return; }
    rect(0,0,W,H,0x0b1918);
    if (view==NETWORKS) title=network_status();
    draw_title(title);
#else
    // A non-scrolling cursor move touches only the old and new highlight.
    // All page changes and external invalidations redraw the full popup.
    unsigned old=drawn_cursor;
    int moved=drawn==view && drawn_top==top && old!=cursor &&
              drawn_single==single && !drawn_notice && !notice_until;
    if (drawn==CLOSED) rect(0,600,W,54,host->cores ? 0x071513 : 0x04100f);
    drawn=view; drawn_cursor=cursor; drawn_top=top;
    drawn_single=single; drawn_notice=notice_until;
    if (moved) {
        int step=view==MAIN ? 44 : 51;
        rect(44,91+(old-top)*step,W-88,step-3,BG);
    } else draw_title(title);
#endif
    for (unsigned i=top;i<count() && i<top+rows;i++) {
#if BOARD==2
        if (moved && i!=old && i!=cursor) continue;
#endif
        if (view==MAIN) row(i,top,tr(items[i]),i==3 ? tr(prefs.transport==LINK_USB ? T_USB : links[prefs.transport]) :
                            i==1 || i==2 || i==4 ? ">" : NULL);
        if (view==NOTICES) row(i,top,tr(recent[i]),NULL);
        if (view==INTERFACE) row(i,top,tr(links[i]),prefs.transport==i ? "*" : NULL);
        if (view==LANG) row(i,top,languages[i],prefs.language==i ? "*" : NULL);
        if (view==CONFIRM) row(i,top,tr(i ? title : T_CANCEL),NULL);
#if BOARD==1
        if (view==NETWORKS) {
            if (i<2) row(i,top,tr(i ? T_OFF : T_SCAN),NULL);
            else if (wifi==ONLINE) {
                unsigned attempt=network_dhcp_attempt();
                char retry[]={'D','H','C','P',' ',(char)('0'+attempt%10),0};
                row(i,top,prefs.wifi.ssid,network_ready() ? "*" : attempt>1 ? retry : "DHCP");
            }
            else row(i,top,networks[i-2].ssid,networks[i-2].encrypted ? "PSK" : NULL);
        }
#else
        if (view==NETWORKS) row(i,0,tr(i ? T_RETRY : T_BACK),NULL);
#endif
    }
#if BOARD==1
    const char *hint=tr(T_SELECT);
#else
    if (moved) {
#ifndef PANEL_TEST
        asm volatile("dsb sy" ::: "memory");
#endif
        return;
    }
    if (view==NETWORKS) {
        static const char *channel[]={"-","OFF","OPEN","ERR"};
        static const char *calibration[]={"I/O","FORMAT","-","FOUND"};
        static const char *steps[]={"-","BUSY","OPEN","FW?","NV TX","ACK?","CBC?",
                                    "NV OK","NO NV","NV ERR","ERROR","TIME","DOWN"};
        if (handoff==WC_IDLE) row(2,0,"SMEM",qualcomm.smem ? "V11" : "-");
        else row(2,0,"PRONTO",steps[handoff]);
        row(3,0,"WCNSS_CTRL",channel[qualcomm.ctrl]);
        row(4,0,"WLAN_CTRL",channel[qualcomm.wlan]);
        row(5,0,"OEM NV",calibration[nv]);
    }
    const char *hint=single ? "VOL+ NEXT   HOLD VOL+ OK" : "VOL +/-     POWER   OK";
#endif
    rect(50,408,W-100,1,FOCUS);
    const char *help=notice_until ? tr(notice) : hint;
    draw_text(55,419,help,notice_until ? MINT : DIMMED,W-44,text_width(help)>W-99);
#ifndef PANEL_TEST
    asm volatile("dsb sy" ::: "memory");
#endif
}
static void open_wifi(void) {
    go(NETWORKS,0);
#if BOARD==1
    if (wifi==OFFLINE || wifi==FAILED) manual_scan();
#else
    check_radio();
#endif
}
static void press(enum key k) {
    if (view==CLOSED) {
        if (k==POWER || k==MENU || k==START || k==ACCEPT || (BOARD==2 && (k==UP || k==DOWN))) go(MAIN,0);
        else if (k==SELECT_LINK) go(INTERFACE,prefs.transport);
        else if (k==DEL) open_wifi();
        else if (k==REVEAL) go(NOTICES,0);
        if (view!=CLOSED) notice_until=0;
        return;
    }
    notice_until=0;
    dirty=1;
    if (k==POWER) k=BOARD==2 ? ACCEPT : BACK;
    if (k==MENU) k=BACK;
#if BOARD==1
    if (view==KEYBOARD) { keypress(k); return; }
    if (k==START) k=ACCEPT;
#endif
    if (k==BACK) { go(view==MAIN ? CLOSED : MAIN,0); return; }
    if (view==NOTICES) { if (k==ACCEPT) go(MAIN,4); return; }
    if (k==SELECT_LINK) { go(INTERFACE,prefs.transport); return; }
    if (k==DOWN || k==UP) { cycle(k==DOWN ? 1 : -1,count()); return; }
    if (k!=ACCEPT) return;
    if (view==MAIN) {
        if (!cursor) go(CLOSED,0);
        else if (cursor==2) go(LANG,prefs.language);
        else if (cursor==3) go(INTERFACE,prefs.transport);
        else if (cursor==4) go(NOTICES,0);
        else if (cursor>=5) { reboot=cursor==5; go(CONFIRM,0); }
        else open_wifi();
    } else if (view==INTERFACE) {
#if BOARD==1
        if (cursor==LINK_WIFI && !prefs.wifi.ssid[0]) {
            // A deliberate wireless-only choice must survive provisioning.
            // The profile and its transport are saved together on success.
            prefs.transport=LINK_WIFI;
            go(NETWORKS,0); manual_scan(); return;
        }
        radio_request=NO_REQUEST;
        skip_wifi=0;
        manual_wifi=0;
        if (cursor==LINK_USB || wifi==FAILED || wifi==UNAVAILABLE) wifi_off();
#else
        if (cursor==LINK_WIFI) { open_wifi(); return; }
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
        } else if (wifi==BUSY || wifi==JOINING || wifi==WAIT_POWER) return;
        else if (!cursor) manual_scan();
        else if (wifi==ONLINE) go(MAIN,1);
        else {
            selected=cursor-2;
            if (networks[selected].encrypted) { erase(); memset(&kb,0,sizeof kb); go(KEYBOARD,0); }
            else { manual_join(NULL); cursor=0; }
        }
#else
        if (cursor) check_radio();
        else go(MAIN,1);
#endif
    }
}
#if BOARD==1
static unsigned link_policy(unsigned configured) {
    // A configured OTG port has a data host. Avoid bringing up the radio
    // on the same supply in Auto, including during a brief USB bus reset.
    if (configured) {
        usb_hold=1;
        last_usb=now_ms;
    } else if (usb_hold && now_ms-last_usb>=LINK_GRACE_MS) {
        usb_hold=0;
    }
    int browsing=view==NETWORKS || view==KEYBOARD;
    if (radio_request==USER_SCAN && !browsing) {
        wifi_off();
        radio_request=NO_REQUEST;
    }
    if (radio_request==USER_JOIN && wifi!=BUSY && wifi!=JOINING && wifi!=WAIT_POWER) {
        if (wifi==ONLINE) { skip_wifi=0; manual_wifi=1; }
        radio_request=NO_REQUEST;
    }
    int manual=browsing || radio_request==USER_JOIN;
    // Respect an explicit wireless choice or a manual join for this boot.
    int prefer=!skip_wifi && prefs.wifi.ssid[0] &&
        (prefs.transport==LINK_WIFI || (prefs.transport==LINK_AUTO && (!usb_hold || manual_wifi)));
    if (!prefer && !manual && wifi!=OFFLINE && !host->power_blocked) wifi_off();
    if (prefer && !manual && !boot_grace && wifi==OFFLINE) wifi_scan(1);
    // Release the USB worker after a failed scan or join in Auto. Opening
    // the Wi-Fi page must not strand it until the user closes the menu.
    int setup=manual && wifi!=FAILED && wifi!=UNAVAILABLE;
    return setup || (prefer && (prefs.transport==LINK_WIFI || (!configured && !boot_grace)))
        ? PREFER_WIFI : 0;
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
        remember(T_READY);
        dirty=1;
        settings_load();
#if BOARD==1
        boot_grace=1;
        skip_wifi=previous_usb=0;
        usb_hold=manual_wifi=0;
        radio_request=NO_REQUEST;
#endif
        return 0;
    }
    now_ms=ticks_ms();
    if (io->redraw) {
        io->redraw=0;
        dirty=1;
#if BOARD==2
        drawn=CLOSED;
#endif
        if (notice_until) notice_until=now_ms+3000;
    }
    unsigned flags=0;
#if BOARD==1
    io->uptime_ms=now_ms-started;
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
#if BOARD==2
            // Volume Up is independent of the PMIC observer. On boards
            // without a working observer a short press moves, a hold selects.
            static int pending;
            if (key==SINGLE) {
                if (armed) { single=1; pending=1; armed=0; }
                if (pending && now_ms-stable>=800) { pending=0; press(ACCEPT); }
            } else {
                if (pending && !key) press(DOWN);
                pending=0;
                if (key) single=0;
#endif
#if BOARD==1
            static unsigned repeat;
            if (!key) { armed=1; repeat=0; }
            else if (armed) {
                armed=0;
                repeat=(key>=UP && key<=RIGHT) ? 430 : view==KEYBOARD ? 600 : 0;
                press(key);
            } else if (repeat && now_ms-stable>=repeat) {
                if (key>=UP && key<=RIGHT) {
                    repeat=135; stable=now_ms; press(key);
                } else {
                    if (view==KEYBOARD && kb.page==LETTERS &&
                        (key==SELECT_LINK || (key==ACCEPT && kb.row==2 && kb.col==0))) {
                        kb.shifted=kb.caps=dirty=1;
                    }
                    repeat=0;
                }
            }
#else
            if (!key) armed=1;
            else if (armed) { armed=0; press(key); }
#endif
#if BOARD==2
            }
#endif
        }
    }
#if BOARD==1
    static unsigned prior_ip,prior_join;
    static enum status old_wifi;
    static uint32_t power_wait;
    static int power_notice;
    flags|=link_policy(io->configured);
    wifi_poll();
    unsigned ip=wifi==ONLINE && network_ready();
    static unsigned prior_dhcp;
    unsigned attempt=wifi==ONLINE && !ip ? network_dhcp_attempt() : 0;
    if (attempt!=prior_dhcp) {
        prior_dhcp=attempt;
        if (attempt>1) notify(T_DHCP_RETRY);
        if (view==NETWORKS) dirty=1;
    }
    if (ip) flags|=WIRELESS;
    unsigned joined=ip && network_joined();
    if (joined) flags|=PREFER_WIFI;
    if (prior_join && !joined) {
        if (io->adaptive) io->adaptive(io->worker,NULL,NULL,NULL);
        notify(T_LAN_OFF);
    }
    if (prior_ip!=ip) {
        prior_ip=ip;
        notify(ip ? T_WIFI_ON : T_WIFI_OFF);
    }
    if (joined && !prior_join) notify(T_LAN_ON);
    prior_join=joined;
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
#else
    enum wcnss_step step=wcnss_poll(now_ms);
    if (step!=handoff) {
        handoff=step;
        qualcomm=wcnss_probe(PIXI_SMEM);
        if (view==NETWORKS) { drawn=CLOSED; dirty=1; }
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
    } else {
#if BOARD==2
        drawn=CLOSED;
        if (toast && !notice_until) {
            // The idle strip is still latched below the notice.
            toast=dirty=0;
            return flags|ERASE_NOTICE|RESTORE;
        }
#else
        if (toast && !notice_until) { restore=1; toast=0; }
#endif
        if (dirty && !restore) {
            // A latched shortcut strip. Never repaint on an idle poll.
#if BOARD==1
            rect(0,428,W,52,BG);
            text(32,438,"MENU   X WI-FI   SELECT LINK   Y LOG",MINT,W-16);
#else
            rect(0,600,W,54,BG);
            text(116,611,"POWER / VOL+     MENU",MINT,W-24);
#endif
            if (notice_until) {
                rect(32,23,W-64,54,FOCUS);
                text(51,34,tr(notice),MINT,W-48);
                toast=1;
            }
            dirty=0;
        }
    }
    if (restore) { flags|=RESTORE; restore=0; dirty=1; }
    return flags;
}
void notify_save_failed(void) { notify(T_FAILED); }
