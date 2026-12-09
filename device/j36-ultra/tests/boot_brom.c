/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Production BOOT_MISC transaction against an in-memory register fixture.
 * This executable never maps hardware, opens a device or issues a reset. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "j36_brom.h"
#include "j36_boot_intent.h"

struct write { unsigned int offset, value; };
struct fixture {
    unsigned int regs[J36_BOOT_MISC_SIZE / 4];
    struct write writes[16];
    unsigned int count, barriers;
    int drop_request, drop_reset, observed_bit22, corrupt_request, bad_rollback;
};

static unsigned int read_reg(void *context, unsigned int offset)
{
    struct fixture *f = context;
    assert(offset < J36_BOOT_MISC_SIZE && offset % 4 == 0);
    return f->regs[offset / 4];
}
static void write_reg(void *context, unsigned int offset, unsigned int value)
{
    struct fixture *f = context;
    assert(offset == J36_USBDL || offset == J36_MISC_LOCK || offset == J36_RESET_CTL);
    assert(f->count < sizeof(f->writes) / sizeof(f->writes[0]));
    f->writes[f->count++] = (struct write){offset, value};
    if (offset == J36_RESET_CTL) {
        assert(f->regs[J36_MISC_LOCK / 4] == J36_MISC_LOCK_KEY);
        if (f->drop_reset) return;
    }
    if (offset == J36_USBDL && value == J36_BROM_REQUEST) {
        if (f->drop_request) return;
        if (f->observed_bit22) value &= ~0x00400000u;
        if (f->corrupt_request) value ^= 4u;
    } else if (offset == J36_USBDL && f->bad_rollback) {
        return;
    }
    f->regs[offset / 4] = value;
}
static void barrier(void *context) { ((struct fixture *)context)->barriers++; }

static int arm(struct fixture *f)
{
    const struct j36_brom_io io = {f, read_reg, write_reg, barrier};
    return j36_brom_arm(&io);
}

static struct fixture initial(void)
{
    struct fixture f;
    memset(&f, 0, sizeof f);
    f.regs[J36_RESET_CTL / 4] = 0xabc00020u;
    return f;
}

int main(void)
{
    unsigned int cases = 0;
    struct fixture f = initial();
    assert(arm(&f) == 0);
    assert(f.count == 4 && f.barriers == 1);
    assert(f.writes[0].offset == J36_MISC_LOCK && f.writes[0].value == J36_MISC_LOCK_KEY);
    assert(f.writes[1].offset == J36_RESET_CTL && f.writes[1].value == 0xabc00021u);
    assert(f.writes[2].offset == J36_MISC_LOCK && f.writes[2].value == 0);
    assert(f.writes[3].offset == J36_USBDL && f.writes[3].value == J36_BROM_REQUEST);
    assert(f.regs[J36_MISC_LOCK / 4] == 0);
    cases++;

    f = initial(); f.observed_bit22 = 1;
    assert(arm(&f) == 0 && f.regs[J36_USBDL / 4] == 0x440cfffd);
    cases++;

    for (unsigned int bit = 0; bit < 32; ++bit) {
        unsigned int changed = J36_BROM_REQUEST ^ (1u << bit);
        assert(j36_brom_latched(changed, 1) == (bit == 22));
        cases++;
    }
    assert(!j36_brom_latched(J36_BROM_REQUEST, 0)); cases++;
    assert(!j36_brom_latched(J36_BROM_REQUEST, 0xabcdef00)); cases++;

    f = initial(); f.drop_request = 1;
    assert(arm(&f) == -1 && f.count == 8 && f.barriers == 2);
    assert(f.regs[J36_USBDL / 4] == 0 && f.regs[J36_RESET_CTL / 4] == 0xabc00020u);
    assert(f.regs[J36_MISC_LOCK / 4] == 0); cases++;

    f = initial(); f.drop_reset = 1;
    assert(arm(&f) == -1);
    assert(f.regs[J36_USBDL / 4] == 0 && f.regs[J36_RESET_CTL / 4] == 0xabc00020u);
    cases++;

    f = initial(); f.corrupt_request = 1; f.regs[J36_USBDL / 4] = 0x12345600u;
    assert(arm(&f) == -1);
    assert(f.regs[J36_USBDL / 4] == 0x12345600u && f.regs[J36_RESET_CTL / 4] == 0xabc00020u);
    cases++;

    f = initial(); f.corrupt_request = 1; f.bad_rollback = 1;
    assert(arm(&f) == -2 && f.regs[J36_RESET_CTL / 4] == 0xabc00020u);
    cases++;

    f = initial(); f.regs[J36_RESET_CTL / 4] = ~0u;
    assert(arm(&f) == -1 && f.count == 0); cases++;
    f = initial(); f.regs[J36_USBDL / 4] = ~0u;
    assert(arm(&f) == -1 && f.count == 0); cases++;

    /* Existing normal reboot and charge-park tags remain distinct. */
    assert(j36_restart_pending(j36_mark_restart(0xa5a50037u)));
    assert(j36_park_pending(j36_mark_charge_park(0xa5a50037u)));
    assert(j36_clear_restart(j36_mark_restart(0xa5a50037u)) == 0xa5a50037u);
    assert(j36_clear_restart(j36_mark_charge_park(0xa5a50037u)) == 0xa5a50037u);
    assert(j36_clear_restart(0xa5a5f037u) == 0xa5a5f037u); cases++;

    printf("%u BOOT_MISC/boot-intent boundary cases passed; no hardware accessed\n", cases);
    return 0;
}
