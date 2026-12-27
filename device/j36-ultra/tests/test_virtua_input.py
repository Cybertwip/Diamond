"""Exercise the J36 event translator with evdev and launcher control pipes."""

from pathlib import Path
import subprocess
import tempfile
import unittest


class VirtuaInput(unittest.TestCase):
    def test_navigation_pointer_and_handoff(self):
        source = (Path(__file__).resolve().parents[1] / "tools/app-runner.c").read_text()

        def section(start, stop):
            return source[source.index(start):source.index(stop, source.index(start))]

        # Use the actual event loop and a recording XTest backend. Stand-in
        # event structures keep this runnable on the macOS development host.
        test = r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
typedef int Display;
typedef unsigned long KeySym;
struct input_absinfo { int minimum, maximum, value; };
struct input_event { unsigned type, code; int value; };
struct app_input_proxy { int fd; };
enum { EV_SYN, EV_REL, EV_ABS, EV_KEY, SYN_DROPPED };
enum { REL_X, REL_Y, REL_WHEEL, REL_HWHEEL };
enum { ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y, ABS_CNT };
enum { KEY_1=2, KEY_0=11, KEY_Q=16, KEY_P=25, KEY_A=30, KEY_L=38, KEY_Z=44, KEY_M=50,
       KEY_SPACE, KEY_SLASH, KEY_LEFTSHIFT, KEY_RIGHTSHIFT, KEY_DOT, KEY_LEFTMETA, KEY_RIGHTMETA,
       KEY_BACK, KEY_BACKSPACE, KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_ENTER, KEY_ESC,
       KEY_F12, KEY_MENU, KEY_HOMEPAGE, KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_POWER,
       BTN_MISC=256, BTN_MODE, BTN_DPAD_UP, BTN_DPAD_DOWN, BTN_DPAD_LEFT, BTN_DPAD_RIGHT,
       BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST, BTN_START, BTN_TL, BTN_TR,
       BTN_LEFT, BTN_RIGHT, BTN_MIDDLE, KEY_CNT };
enum { NoSymbol, XK_Up, XK_Down, XK_Left, XK_Right, XK_Return, XK_Escape, XK_Menu,
       XK_space, XK_plus, XK_minus, XK_Shift_L, XK_BackSpace, XK_period, XK_slash,
       XK_0, XK_1, XK_a, XK_b, XK_c, XK_d, XK_e, XK_f, XK_g, XK_h, XK_i, XK_j,
       XK_k, XK_l, XK_m, XK_n, XK_o, XK_p, XK_q, XK_r, XK_s, XK_t, XK_u, XK_v,
       XK_w, XK_x, XK_y, XK_z };
enum { PLAY_PAUSE, BACKWARD, FORWARD, CLOSE, MEDIA_ACTIONS };
static bool dashboard_controls, books, music_controls, media_paused, keyboard_open;
static int media_focus;
static uint64_t controls_until;
static KeySym taps[32];
static int ntaps, motions, buttons, forwarded;
#define True true
#define False false
#define INPUT_WORDS(n) (n)
#define input_bit(bits, code) ((bits)[code])
#define proxy_bit(bits, code, value) ((bits)[code] = (value))
#define proxy_capture(...) ((void)0)
#define player_event(devices,count,index,event,captured) do { if(!(captured)) ++forwarded; } while(0)
#define sync_keyboard(...) ((void)0)
#define diamond_ime_click(...) ((void)0)
#define XTestFakeMotionEvent(display, ...) ((void)(display), ++motions)
#define XTestFakeButtonEvent(display, button, pressed, when) ((void)(button), ++buttons)
#define XTestFakeKeyEvent(display, ...) ((void)(display))
#define XFlush(display) ((void)(display))
#define tap(display, ks) (taps[ntaps++] = (ks))
#define key(display, ks, pressed) ((void)(ks))
#define monotonic_ms() 0
#define EVIOCGKEY(bytes) ABS_CNT
#define EVIOCGABS(code) (code)
static int ioctl(int fd, int code, void *output) {
    assert(fd >= 0);
    if (code == ABS_CNT) ((unsigned long *)output)[BTN_SOUTH] = true;
    else ((struct input_absinfo *)output)->value = code == ABS_X || code == ABS_HAT0X ? 100 : 0;
    return 0;
}
""" + section("struct InputDevice {", "static void close_input(") + section(
            "struct AppPointer {", "static void type_text(") + section(
            "static void capture_held_input(", "static void discard_input(") + r"""
static int events[2];
static struct InputDevice pad = {.pad=true, .axes={{-100,100,0},{-100,100,0}}};
static struct AppPointer pointer = {.x=50, .y=50};
static bool selecting = true;
static void queue(unsigned type, unsigned code, int value) {
    struct input_event event = {type,code,value};
    assert(write(events[1], &event, sizeof event) == sizeof event);
}
static void frame(uint64_t now) {
    send_input(NULL,&pad,1,false,selecting ? NULL : &pointer,selecting,false,true,100,100,.02f,now);
}
int main(void) {
    int mode[2];
    assert(pipe(mode) == 0 && pipe(events) == 0);
    assert(fcntl(mode[0], F_SETFL, O_NONBLOCK) == 0);
    assert(fcntl(events[0], F_SETFL, O_NONBLOCK) == 0);
    pad.fd = events[0];
    assert(!launcher_mode(&mode[0], &selecting) && selecting);
    // New Android and Windows launchers opt in before their first frame.
    selecting = false;
    assert(write(mode[1], "S", 1) == 1 && launcher_mode(&mode[0], &selecting) && selecting);
    queue(EV_REL,REL_X,12);
    queue(EV_KEY,BTN_LEFT,1);
    queue(EV_KEY,BTN_DPAD_DOWN,1);
    queue(EV_ABS,ABS_HAT0X,-1);
    queue(EV_KEY,BTN_START,1);
    queue(EV_KEY,BTN_EAST,1);
    queue(EV_KEY,BTN_NORTH,1);
    queue(EV_KEY,BTN_SOUTH,1);
    queue(EV_KEY,BTN_SOUTH,2);
    queue(EV_ABS,ABS_X,10);
    frame(0);
    assert(!buttons && !motions && !pointer.until);
    assert(ntaps == 6 && taps[0] == XK_Down && taps[1] == XK_Left && taps[2] == XK_Return);
    assert(taps[3] == XK_Escape && taps[4] == XK_x && taps[5] == XK_Return);
    queue(EV_ABS,ABS_X,100);
    frame(10);
    queue(EV_ABS,ABS_Y,96);
    frame(369);
    assert(ntaps == 7 && taps[6] == XK_Right);
    frame(370);
    frame(489);
    assert(ntaps == 8 && taps[7] == XK_Right);
    frame(490);
    queue(EV_ABS,ABS_X,0);
    frame(500);
    assert(ntaps == 10 && taps[8] == XK_Right && taps[9] == XK_Down);

    assert(write(mode[1], "P", 1) == 1 && launcher_mode(&mode[0], &selecting) && !selecting);
    capture_held_input(&pad, 1);
    queue(EV_ABS,ABS_X,90);
    queue(EV_KEY,BTN_SOUTH,0);
    queue(EV_ABS,ABS_X,0);
    frame(510);
    assert(!buttons && !motions && !pointer.until);
    queue(EV_ABS,ABS_X,100);
    frame(520);
    assert(motions == 1 && pointer.x == 55 && pointer.until == 4020);
    queue(EV_ABS,ABS_X,0);
    queue(EV_REL,REL_X,100);
    frame(530);
    assert(motions == 2 && pointer.x == 99 && pointer.until == 4030);
    queue(EV_KEY,BTN_SOUTH,1);
    queue(EV_KEY,BTN_SOUTH,0);
    frame(540);
    assert(buttons == 2 && pointer.until == 4040);
    queue(EV_REL,REL_WHEEL,1);
    frame(550);
    assert(buttons == 4 && pointer.until == 4050);
    queue(EV_KEY,BTN_DPAD_LEFT,1);
    queue(EV_REL,REL_Y,0);
    frame(4049);
    frame(4050);
    assert(motions == 2 && pointer.until == 4050);
    assert(!pointer_changed(4049 < pointer.until, true,99,50,99,50));
    assert(pointer_changed(4050 < pointer.until, true,99,50,99,50));
    assert(!pointer_changed(false,false,99,50,99,50));
    assert(pointer_changed(true,false,99,50,99,50));

    assert(write(mode[1], "S", 1) == 1 && launcher_mode(&mode[0], &selecting) && selecting);
    capture_held_input(&pad, 1);
    queue(EV_ABS,ABS_HAT0X,-1);
    queue(EV_ABS,ABS_HAT0X,0);
    frame(4060);
    assert(ntaps == 11);
    queue(EV_ABS,ABS_HAT0X,-1);
    frame(4070);
    assert(ntaps == 12 && taps[11] == XK_Left);
    selecting=false;
    queue(EV_KEY,BTN_EAST,1);
    frame(4071);
    assert(ntaps == 13 && taps[12] == XK_Escape);
    pad.published = true;
    pad.pad=false;
    queue(EV_KEY,BTN_NORTH,1);
    frame(4080);
    assert(ntaps == 13 && forwarded == 1);
    selecting=true;
    assert(write(mode[1], "?S", 2) == 2 && !launcher_mode(&mode[0], &selecting));
    assert(write(mode[1], "PS", 2) == 2 && launcher_mode(&mode[0], &selecting) && selecting);
    assert(write(mode[1], "P", 1) == 1 && launcher_mode(&mode[0], &selecting));
    close(mode[1]);
    assert(launcher_mode(&mode[0], &selecting) && selecting && mode[0] == -1);
    assert(!launcher_mode(&mode[0], &selecting));
    int buttons_fd[2];
    assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, buttons_fd)==0);
    launcher_buttons=buttons_fd[1];
    pad.published=false;
    pad.pad=true;
    queue(EV_KEY,BTN_NORTH,1);
    queue(EV_KEY,BTN_NORTH,2);
    queue(EV_KEY,BTN_NORTH,0);
    frame(4090);
    assert(!launcher_removal_until);
    queue(EV_KEY,BTN_WEST,1);
    queue(EV_KEY,BTN_WEST,2);
    queue(EV_KEY,BTN_WEST,0);
    frame(4091);
    char action;
    assert(recv(buttons_fd[0], &action, 1, MSG_DONTWAIT)==1 && action=='S');
    assert(recv(buttons_fd[0], &action, 1, MSG_DONTWAIT)==1 && action=='Y');
    assert(ntaps==13 && launcher_removal_until>4091);
    assert(recv(buttons_fd[0], &action, 1, MSG_DONTWAIT)<0);
    selecting=false;
    queue(EV_REL,REL_X,10);
    queue(EV_KEY,BTN_NORTH,1);
    queue(EV_KEY,BTN_DPAD_LEFT,1);
    queue(EV_KEY,BTN_NORTH,1);
    frame(4100);
    assert(recv(buttons_fd[0], &action, 1, MSG_DONTWAIT)==1 && action=='P');
    assert(recv(buttons_fd[0], &action, 1, MSG_DONTWAIT)==1 && action=='S');
    assert(ntaps==14 && taps[13]==XK_Left);
    close(buttons_fd[0]);
    close(buttons_fd[1]);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "virtua-input"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", exe], input=test, text=True, check=True)
            subprocess.run([exe], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
