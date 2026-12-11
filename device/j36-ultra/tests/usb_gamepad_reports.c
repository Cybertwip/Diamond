/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Host check: cc -Wall -Wextra -Werror usb_gamepad_reports.c -o /tmp/pad && /tmp/pad */
#include <assert.h>
#include "../tools/gamepad-reports.h"

static void check_hid_descriptor(void)
{
    /* Check the top-level Generic Desktop Game Pad application collection. */
    const uint8_t gamepad[] = {0x05, 1, 0x09, 5, 0xa1, 1};
    assert(memcmp(hid_descriptor, gamepad, sizeof gamepad) == 0);
    unsigned report_size = 0, report_count = 0, input_bits = 0;
    for (size_t i = 0; i < sizeof hid_descriptor;) {
        uint8_t item = hid_descriptor[i++];
        size_t n = item & 3;
        if (n == 3) n = 4;
        assert(i + n <= sizeof hid_descriptor);
        unsigned value = 0;
        for (size_t j = 0; j < n; ++j)
            value |= (unsigned)hid_descriptor[i + j] << (j * 8);
        i += n;
        switch (item & 0xfc) {
            case 0x74: report_size = value; break;
            case 0x94: report_count = value; break;
            case 0x80: input_bits += report_size * report_count; break;
        }
    }
    assert(input_bits == 15 * 8);
}

int main(void)
{
    check_hid_descriptor();
    struct pad_state s = {0};
    uint8_t hid[15], gip[18];
    const uint8_t neutral[] = {0, 0, 8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
    hid_report(&s, hid);
    assert(memcmp(hid, neutral, sizeof hid) == 0);

    /* A, Up+Right, both sticks and asymmetric triggers. */
    s = (struct pad_state){.buttons=(1 << 4) | (1 << 8) | (1 << 11),
        .triggers={1023,0},.axes={INT16_MIN, INT16_MAX, 0x1234, -1}};
    const uint8_t pressed[] = {0x41, 0, 1, 0, 0x80, 0xff, 0x7f, 0x34, 0x12,
        0xff, 0xff, 0xff, 3, 0, 0};
    hid_report(&s, hid);
    assert(memcmp(hid, pressed, sizeof hid) == 0);
    gip_report(&s, 42, gip);
    assert(gip[0] == 0x20 && gip[2] == 42 && gip[3] == 14);
    assert(gip[4] == 0x10 && gip[5] == 0x09 && gip[6] == 0xff && gip[7] == 3);
    s = (struct pad_state){0};
    hid_report(&s, hid);
    assert(memcmp(hid, neutral, sizeof hid) == 0);
    return 0;
}
