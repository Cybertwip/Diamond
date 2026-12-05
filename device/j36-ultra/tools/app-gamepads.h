/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef MIXOS_APP_GAMEPADS_H
#define MIXOS_APP_GAMEPADS_H

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/input.h>
#include <stdbool.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#define INPUT_WORD_BITS (sizeof(unsigned long) * CHAR_BIT)
#define INPUT_WORDS(count) (((count) + INPUT_WORD_BITS - 1) / INPUT_WORD_BITS)

static bool input_bit(const unsigned long *bits, unsigned code)
{
    return bits[code / INPUT_WORD_BITS] & (1ul << (code % INPUT_WORD_BITS));
}

static bool app_gamepad(int fd)
{
    struct input_id id;
    unsigned long keys[INPUT_WORDS(KEY_CNT)] = {0};
    unsigned long events[INPUT_WORDS(EV_CNT)] = {0};
    unsigned long axes[INPUT_WORDS(ABS_CNT)] = {0};
    if (ioctl(fd, EVIOCGID, &id) < 0) return false;
    bool builtin = id.bustype == BUS_HOST && id.vendor == 0x2454 && id.product == 0x6500;
    if (!builtin && id.bustype != BUS_USB) return false;
    if (ioctl(fd, EVIOCGBIT(0, sizeof events), events) < 0 ||
        !input_bit(events, EV_KEY) || input_bit(events, EV_REL) || input_bit(events, EV_SW) ||
        ioctl(fd, EVIOCGBIT(EV_KEY, sizeof keys), keys) < 0 ||
        ioctl(fd, EVIOCGBIT(EV_ABS, sizeof axes), axes) < 0) return false;

    /* Older USB HID pads number their face buttons from BTN_TRIGGER or BTN_0. */
    if (!input_bit(keys, BTN_GAMEPAD) && !input_bit(keys, BTN_TRIGGER) && !input_bit(keys, BTN_0))
        return false;
    if (!(input_bit(axes, ABS_X) && input_bit(axes, ABS_Y)) &&
        !(input_bit(axes, ABS_HAT0X) && input_bit(axes, ABS_HAT0Y)) &&
        !input_bit(keys, BTN_DPAD_UP)) return false;

    /* An evdev node is indivisible. Keep mixed keyboard, pointer, and system
     * key interfaces private even when they also advertise a gamepad button. */
    for (unsigned code = 0; code < KEY_CNT; ++code) {
        if (!input_bit(keys, code)) continue;
        if (builtin && code == BTN_MODE) return false;
        if ((code >= BTN_0 && code <= BTN_9) ||
            (code >= BTN_JOYSTICK && code <= BTN_THUMBR) ||
            (code >= BTN_DPAD_UP && code <= BTN_DPAD_RIGHT) ||
            (code >= BTN_TRIGGER_HAPPY1 && code <= BTN_TRIGGER_HAPPY40)) continue;
        if (!builtin && code == KEY_RECORD) continue; /* xpad Share button */
        return false;
    }
    return !input_bit(axes, ABS_MT_POSITION_X);
}

/* Keep this private inode open for its whole published lifetime. evdev can
 * reuse a minor on unplug. The open file pins the inode's original cdev. */
static int publish_gamepad(int directory, const char *name, dev_t device)
{
    if (mknodat(directory, name, S_IFCHR | 0400, device) < 0) return -1;
    int fd = openat(directory, name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd >= 0) {
        /* The host device could have disconnected between discovery and open. */
        if (!app_gamepad(fd)) errno = ENODEV;
        else if (fchown(fd, 0, 65534) == 0 && fchmod(fd, 0440) == 0) return fd;
    }
    int error = errno;
    unlinkat(directory, name, 0);
    if (fd >= 0) close(fd);
    errno = error;
    return -1;
}

#endif
