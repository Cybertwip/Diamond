/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <SDL.h>
#include <X11/Xlib.h>
#include <X11/keysym.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct pad {
    SDL_GameController *controller;
    Sint16 axes[4];
    Uint8 buttons[SDL_CONTROLLER_BUTTON_MAX];
};

static void label(Display *d, Window win, GC gc, int x, int y, const char *s)
{
    XDrawString(d, win, gc, x, y, s, (int)strlen(s));
}

static void draw(Display *d, Window win, GC gc, const char *message, const struct pad *pad)
{
    XClearWindow(d,win);
    XSetForeground(d,gc,0x76d7cb);
    XPoint diamond[] = {{54,36},{72,56},{54,76},{36,56}};
    XFillPolygon(d,win,gc,diamond,4,Convex,CoordModeOrigin);
    XSetForeground(d,gc,0xf4f6fb);
    label(d,win,gc,92,50,"Virtua USB debug");
    label(d,win,gc,92,72,message);
    const char *name=pad->controller ? SDL_GameControllerName(pad->controller) : NULL;
    label(d,win,gc,36,126,name ? name : "No gamepad connected");
    if (!pad->controller) return;
    for (unsigned i=0;i<2;i++) {
        int x=102+(int)i*148, y=227;
        XSetForeground(d,gc,0x41526b);
        XDrawArc(d,win,gc,x-43,y-43,86,86,0,360*64);
        XDrawLine(d,win,gc,x-39,y,x+39,y); XDrawLine(d,win,gc,x,y-39,x,y+39);
        XSetForeground(d,gc,i ? 0xac9aff : 0x79e4c9);
        XFillArc(d,win,gc,x-7+pad->axes[i*2]*36/32768,y-7+pad->axes[i*2+1]*36/32768,14,14,0,360*64);
        label(d,win,gc,x-30,y+68,i ? "Right stick" : "Left stick");
    }
    static const struct { SDL_GameControllerButton id; const char *name; } buttons[] = {
        {SDL_CONTROLLER_BUTTON_A,"A"},{SDL_CONTROLLER_BUTTON_B,"B"},{SDL_CONTROLLER_BUTTON_X,"X"},{SDL_CONTROLLER_BUTTON_Y,"Y"},
        {SDL_CONTROLLER_BUTTON_LEFTSHOULDER,"LB"},{SDL_CONTROLLER_BUTTON_RIGHTSHOULDER,"RB"},
        {SDL_CONTROLLER_BUTTON_DPAD_UP,"Up"},{SDL_CONTROLLER_BUTTON_DPAD_DOWN,"Down"},
        {SDL_CONTROLLER_BUTTON_DPAD_LEFT,"Left"},{SDL_CONTROLLER_BUTTON_DPAD_RIGHT,"Right"},
        {SDL_CONTROLLER_BUTTON_BACK,"Select"},{SDL_CONTROLLER_BUTTON_START,"Start"},
        {SDL_CONTROLLER_BUTTON_LEFTSTICK,"L3"},{SDL_CONTROLLER_BUTTON_RIGHTSTICK,"R3"},
    };
    for (unsigned i=0;i<sizeof buttons/sizeof buttons[0];i++) {
        int x=36+(int)(i%7)*83, y=342+(int)(i/7)*42;
        XSetForeground(d,gc,pad->buttons[buttons[i].id] ? 0x79e4c9 : 0x26384c);
        XFillArc(d,win,gc,x,y-14,19,19,0,360*64);
        XSetForeground(d,gc,0xf4f6fb);
        label(d,win,gc,x+26,y,buttons[i].name);
    }
}

static int update_pad(struct pad *pad, int *search)
{
    int changed=0;
    SDL_Event event;
    while (SDL_PollEvent(&event)) {
        // SDL translates the supervisor's SIGTERM into a quit event.
        if (event.type==SDL_QUIT) return -1;
        if (event.type==SDL_CONTROLLERDEVICEADDED || event.type==SDL_CONTROLLERDEVICEREMOVED) *search=1;
    }
    if (pad->controller && !SDL_GameControllerGetAttached(pad->controller)) {
        SDL_GameControllerClose(pad->controller);
        memset(pad,0,sizeof *pad);
        puts("Gamepad disconnected"); changed=1;
    }
    if (!pad->controller && *search) {
        *search=0;
        for (int i=0;i<SDL_NumJoysticks();i++) {
            if (SDL_IsGameController(i) && (pad->controller=SDL_GameControllerOpen(i))) {
                printf("Gamepad connected: %s\n",SDL_GameControllerName(pad->controller));
                changed=1; break;
            }
        }
    }
    if (!pad->controller) return changed;
    for (int i=0;i<4;i++) {
        Sint16 value=SDL_GameControllerGetAxis(pad->controller,(SDL_GameControllerAxis)i);
        if (abs((int)value-pad->axes[i])>=512 || (!value && pad->axes[i])) {
            pad->axes[i]=value; changed=1;
        }
    }
    for (int i=0;i<SDL_CONTROLLER_BUTTON_MAX;i++) {
        Uint8 pressed=SDL_GameControllerGetButton(pad->controller,(SDL_GameControllerButton)i);
        if (pressed!=pad->buttons[i]) {
            pad->buttons[i]=pressed; changed=1;
            printf("Gamepad %s %s\n",SDL_GameControllerGetStringForButton((SDL_GameControllerButton)i),pressed ? "down" : "up");
        }
    }
    if (changed) fflush(stdout);
    return changed;
}

int main(void)
{
    Display *display=XOpenDisplay(NULL);
    if (!display) { fputs("Cannot open X display\n",stderr); return 1; }
    const char *exchange=getenv("DIAMOND_EXCHANGE");
    if (!exchange) exchange="/tmp/bridge-files";
    char path[4096], message[96]="Hello from Diamond";
    if (snprintf(path,sizeof path,"%s/message.txt",exchange)>=(int)sizeof path) return 1;
    FILE *input=fopen(path,"r");
    if (!input) input=fopen("message.txt","r");
    if (input) {
        if (fgets(message,sizeof message,input)) message[strcspn(message,"\r\n")]=0;
        fclose(input);
    }
    int screen=DefaultScreen(display);
    Window win=XCreateSimpleWindow(display,RootWindow(display,screen),0,0,
        DisplayWidth(display,screen),DisplayHeight(display,screen),0,0,0x101927);
    XStoreName(display,win,"Diamond Bridge Demo");
    XSelectInput(display,win,ExposureMask|KeyPressMask);
    XMapRaised(display,win);
    GC gc=XCreateGC(display,win,0,NULL);
    SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS,"1");
    int input_ready=SDL_Init(SDL_INIT_GAMECONTROLLER|SDL_INIT_EVENTS)==0;
    struct pad pad={0};
    int reported=0, running=1, search=1;
    while (running) {
        int repaint=0;
        while (XPending(display)) {
            XEvent event;
            XNextEvent(display,&event);
            if (event.type==KeyPress) {
                KeySym key=XLookupKeysym(&event.xkey,0);
                if (key==XK_Escape || key==XK_q) running=0;
            }
            if (event.type==Expose && !event.xexpose.count) repaint=1;
        }
        if (reported && input_ready) {
            int changed=update_pad(&pad,&search);
            if (changed<0) break;
            repaint |= changed;
        }
        if (repaint) {
            draw(display,win,gc,message,&pad);
            XSync(display,False);
            if (!reported) {
                snprintf(path,sizeof path,"%s/result.txt",exchange);
                FILE *out=fopen(path,"w");
                if (!out) { perror("result.txt"); return 1; }
                fprintf(out,"Displayed: %s\n",message);
                if (fclose(out)) return 1;
                printf("Displayed: %s\n",message); fflush(stdout);
                fputs("Frame presented\n",stderr);
                reported=1;
            }
        }
        struct pollfd fd={.fd=ConnectionNumber(display),.events=POLLIN};
        if (running) poll(&fd,1,32);
    }
    if (pad.controller) SDL_GameControllerClose(pad.controller);
    if (input_ready) SDL_Quit();
    XFreeGC(display,gc); XDestroyWindow(display,win); XCloseDisplay(display);
    return 0;
}
