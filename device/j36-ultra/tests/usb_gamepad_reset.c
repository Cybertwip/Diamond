/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Host check: cc -Wall -Wextra -Werror -pthread usb_gamepad_reset.c -o /tmp/reset && /tmp/reset */
#define TOUCH_REPORT_PATH "/proc/self/no-touch-input-fixture"
#define main gamepad_service_main
#include "../tools/gamepad-usb.c"
#undef main
#include <assert.h>

struct fixture {
    int ep0, in, power;
};

static void *serve_fixture(void *arg)
{
    struct fixture *f = arg;
    return (void *)(intptr_t)serve(true, f->ep0, f->in, f->power, -1, true);
}

static void event(int fd, uint8_t kind)
{
    struct usb_functionfs_event event = {.type = kind};
    assert(write(fd, &event, sizeof event) == sizeof event);
}

static void packet(int fd, uint8_t command, int seq)
{
    struct pollfd read_end = {fd, POLLIN, 0};
    uint8_t report[18];
    assert(poll(&read_end, 1, 2000) == 1);
    assert(read(fd, report, sizeof report) == sizeof report);
    assert(report[0] == command);
    if (seq >= 0) assert(report[2] == seq);
}

int main(void)
{
    assert(endpoint_reset(ESHUTDOWN) && endpoint_reset(ECONNRESET) && endpoint_reset(EIDRM));
    assert(!endpoint_reset(EIO) && !endpoint_reset(EBADF));
    int control[2], input[2], power[2];
    assert(pipe2(control, O_NONBLOCK | O_CLOEXEC) == 0);
    assert(pipe2(input, O_NONBLOCK | O_CLOEXEC) == 0);
    assert(pipe2(power, O_NONBLOCK | O_CLOEXEC) == 0);
    struct fixture f = {control[0], input[1], power[0]};
    pthread_t worker;
    assert(pthread_create(&worker, NULL, serve_fixture, &f) == 0);

    event(control[1], FUNCTIONFS_ENABLE);
    packet(input[0], 2, 0); /* GIP announce before host enables reports */
    assert(write(power[1], "1", 1) == 1);
    packet(input[0], 0x20, 1);
    event(control[1], FUNCTIONFS_DISABLE);
    event(control[1], FUNCTIONFS_ENABLE);
    packet(input[0], 2, 0); /* Same helper, clean second handshake. */
    assert(write(power[1], "1", 1) == 1);
    packet(input[0], 0x20, 1);
    assert(pthread_cancel(worker) == 0);
    assert(pthread_join(worker, NULL) == 0);
    return 0;
}
