/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Same MT6592 power-domain sequence as Linux's mt6592_smp_prepare_cpus.
 * Leave the ROM secondary release keys untouched. Linux owns the jump address,
 * coherency at execution time, and secondary CPU stacks. */
#include "mt6592_disp_hw.h"

#define SPM 0x10006000u
#define STATUS (SPM + 0x60cu)
#define STATUS_SHADOW (SPM + 0x610u)
#define SRAMROM 0x10202000u
#define MCUCFG 0x10200000u
#define CCI 0x10390000u
#define BIT(n) (1u << (n))
#define READY (BIT(0) | BIT(2) | BIT(3) | BIT(6))
#define NOT_READY (BIT(1) | BIT(4) | BIT(5))

static int wait_bits(uint32_t reg, uint32_t mask, uint32_t value)
{
    for (unsigned i = 0; i < 10000; ++i) {
        if ((mtk_read32(reg) & mask) == value)
            return 1;
        mtk_delay(100);
    }
    return 0;
}

static int domain_ready(uint32_t reg, uint32_t bit)
{
    return (mtk_read32(STATUS) & bit) && (mtk_read32(STATUS_SHADOW) & bit)
        && (mtk_read32(reg) & (READY | NOT_READY)) == READY;
}

static int rails_on(uint32_t reg, uint32_t bit)
{
    mtk_update32(reg, 0, BIT(2));
    mtk_delay(1000);
    mtk_update32(reg, 0, BIT(3));
    if (!wait_bits(STATUS, bit, bit) || !wait_bits(STATUS_SHADOW, bit, bit))
        return 0;
    mtk_update32(reg, BIT(4), 0);
    return 1;
}

static void isolation_off(uint32_t reg)
{
    mtk_update32(reg, 0, BIT(6));
    mtk_update32(reg, BIT(5), 0);
    mtk_update32(reg, BIT(1), 0);
    mtk_update32(reg, 0, BIT(0));
}

static int snoop_on(uint32_t axi, uint32_t snoop)
{
    mtk_update32(MCUCFG + axi, BIT(4), 0);
    mtk_update32(CCI + snoop, 0, BIT(0) | BIT(1));
    return wait_bits(CCI + 0xc, BIT(0), 0);
}

int mt6592_prepare_mp0(void)
{
    return snoop_on(0x18, 0x5000);
}

static int prepare_mp1_cluster(void)
{
    mtk_write32(SPM, (0xb16u << 16) | 1u);
    const uint32_t cluster = SPM + 0x2b0;
    if (!domain_ready(cluster, BIT(15))) {
        if (!(mtk_read32(STATUS) & BIT(15)) && !(mtk_read32(STATUS_SHADOW) & BIT(15))) {
            mtk_update32(cluster, BIT(0), 0);
            mtk_update32(cluster, 0, BIT(0));
        }
        if (!rails_on(cluster, BIT(15)))
            return 0;
        mtk_update32(SPM + 0x2d4, 0, BIT(0));
        if (!wait_bits(SPM + 0x2d4, BIT(8), BIT(8)))
            return 0;
        isolation_off(cluster);
    }
    return 1;
}

static int prepare_mp1_core(unsigned n)
{
    uint32_t reg = SPM + 0x2a0 + 4 * n;
    uint32_t bit = BIT(19 - n);
    if (domain_ready(reg, bit))
        return 1;
    if (!rails_on(reg, bit))
        return 0;
    uint32_t l1 = SPM + 0x2c0 + 4 * n;
    mtk_update32(l1, BIT(0), 0);
    if (!wait_bits(l1, BIT(8), 0))
        return 0;
    isolation_off(reg);
    return 1;
}

static int join_mp1(void)
{
    if (!domain_ready(SPM + 0x2b4, BIT(20))) {
        if (!rails_on(SPM + 0x2b4, BIT(20)))
            return 0;
        isolation_off(SPM + 0x2b4);
    }
    return snoop_on(0x118, 0x4000);
}

/* RAM64 has already installed its secondary vector and started MP0. */
int mt6592_prepare_mp1_cpu(unsigned n)
{
    if (n >= 4 || (!n && !prepare_mp1_cluster()) || !prepare_mp1_core(n))
        return 0;
    return n || join_mp1();
}

int mt6592_prepare_secondary_rails(void)
{
    /* LK has no secondary entry. Retain its original all-or-nothing sequence. */
    if (mtk_read32(SRAMROM + 0x38) || mtk_read32(SRAMROM + 0x3c))
        return 0;
    if (!mt6592_prepare_mp0() || !prepare_mp1_cluster())
        return 0;
    for (unsigned n = 0; n < 4; ++n)
        if (!prepare_mp1_core(n))
            return 0;
    return join_mp1();
}
