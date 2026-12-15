#include "mt6592_msdc.h"

#include <stdint.h>

#define BIT(n) (1u << (n))

enum {
    MSDC0_BASE = 0x11230000u,
    INFRA_BASE = 0x10000000u,
    PERICFG_BASE = 0x10003000u,
    GPIO_BASE = 0x10005000u,
    APMIXEDSYS_BASE = 0x10209000u,

    MSDC_CFG = 0x000u,
    MSDC_IOCON = 0x004u,
    MSDC_PS = 0x008u,
    MSDC_INT = 0x00cu,
    MSDC_INTEN = 0x010u,
    MSDC_FIFOCS = 0x014u,
    MSDC_TXDATA = 0x018u,
    MSDC_RXDATA = 0x01cu,
    SDC_CFG = 0x030u,
    SDC_CMD = 0x034u,
    SDC_ARG = 0x038u,
    SDC_STS = 0x03cu,
    SDC_RESP0 = 0x040u,
    SDC_RESP1 = 0x044u,
    SDC_RESP2 = 0x048u,
    SDC_RESP3 = 0x04cu,
    SDC_BLK_NUM = 0x050u,
    SDC_ADV_CFG0 = 0x064u,
    EMMC_IOCON = 0x07cu,
    MSDC_PAD_CTL0 = 0x0e0u,
    MSDC_PAD_CTL1 = 0x0e4u,
    MSDC_PAD_CTL2 = 0x0e8u,
    MSDC_PATCH_BIT0 = 0x0b0u,
    MSDC_PATCH_BIT1 = 0x0b4u,
    MSDC_PATCH_BIT2 = 0x0b8u,
    MSDC_PAD_TUNE = 0x0ecu,
    MSDC_PAD_TUNE0 = 0x0f0u,
    MSDC_PAD_TUNE1 = 0x0f4u,
    MSDC_DAT_RDDLY0 = 0x0f8u,
    MSDC_DAT_RDDLY1 = 0x0fcu,
    MSDC_HW_DBG = 0x100u,
    MSDC_VERSION = 0x104u,
    MSDC_DMA_SA = 0x090u,
    MSDC_DMA_CTRL = 0x098u,
    MSDC_DMA_CFG = 0x09cu,
    MSDC_DMA_LEN = 0x0a8u,
    EMMC50_CFG0 = 0x208u,

    CLK_CFG_2 = 0x0060u,
    CLK_CFG_3 = 0x0070u,
    PERI_PDN0_CLR = 0x0010u,
    PERI_PDN0_STA = 0x0018u,
    MSDCPLL_CON0 = 0x0240u,
    MSDCPLL_PWR_CON0 = 0x024cu,
    MSDC0_GPIO_CLK = 0x0c00u,
    MSDC0_GPIO_CMD = 0x0c10u,
    MSDC0_GPIO_DAT = 0x0c20u,
    MSDC0_GPIO_PAD = 0x0c30u,
    MSDC0_GPIO_MODE15 = 0x03f0u,
    MSDC0_GPIO_MODE16 = 0x0400u,

    MSDC_CFG_MODE = BIT(0),
    MSDC_CFG_CKPDN = BIT(1),
    MSDC_CFG_RST = BIT(2),
    MSDC_CFG_PIO = BIT(3),
    MSDC_CFG_CKSTB = BIT(7),
    MSDC_CFG_CLK_SRC_EXT = BIT(25),
    MSDC_CFG_CKDIV_EXT_MASK = 0x000fff00u,
    MSDC_CFG_CKMOD_EXT_MASK = 0x00300000u,
    MSDC_CFG_HS400_CK_MODE_EXT = BIT(22),

    MSDC_PS_DAT0 = BIT(16),

    MSDC_INT_ACMDRDY = BIT(3),
    MSDC_INT_ACMDTMO = BIT(4),
    MSDC_INT_ACMDCRCERR = BIT(5),
    MSDC_INT_CMDRDY = BIT(8),
    MSDC_INT_CMDTMO = BIT(9),
    MSDC_INT_RSPCRCERR = BIT(10),
    MSDC_INT_XFER_COMPL = BIT(12),
    MSDC_INT_DATTMO = BIT(14),
    MSDC_INT_DATCRCERR = BIT(15),
    MSDC_INT_BDCSERR = BIT(17),
    MSDC_INT_GPDCSERR = BIT(18),

    MSDC_FIFOCS_CLR = BIT(31),

    CLK_CFG_2_MSDC30_0_SEL_MASK = 0x07000000u,
    CLK_CFG_2_MSDC30_0_PDN = BIT(31),
    PERI_PDN0_MSDC30_0 = BIT(12),
    PERI_PDN0_MSDC30_1 = BIT(13),
    CLK_CFG_3_MSDC30_1_PDN = BIT(7),
    PLL_PWR_ON = BIT(0),
    PLL_ISO_EN = BIT(1),
    PLL_EN = BIT(0),
    GPIO_MSDC_E2 = BIT(8),
    GPIO_MSDC_E4 = BIT(9),
    GPIO_MSDC_E8 = BIT(10),
    GPIO_MSDC_DRVN_MASK = GPIO_MSDC_E2 | GPIO_MSDC_E4 | GPIO_MSDC_E8,
    GPIO_SR = BIT(12),
    GPIO_SMT = BIT(13),
    GPIO_IES = BIT(14),
    GPIO_R0 = BIT(0),
    GPIO_R1 = BIT(1),
    GPIO_PUPD = BIT(2),

    SDC_CFG_BUSWIDTH_MASK = 3u << 16,

    SDC_STS_SDCBUSY = BIT(0),
    SDC_STS_CMDBUSY = BIT(1),

    SDC_CMD_WR = BIT(13),
    SDC_CMD_STOP = BIT(14),

    MSDC_FIFO_SIZE = 128u,
    MSDC_SRC_CLK_HZ = 200000000u,
    EMMC_RCA = 1u,
    EMMC_BLOCK_SIZE = 512u,
    /* Largest run of blocks pushed in one open-ended CMD25 burst. 64 blocks =
     * 64 KiB, which matches the feed payload's MAX_FEED_CHUNK, so a typical feed
     * chunk becomes a single CMD25 + CMD12 instead of 128 CMD24 + CMD13 pairs. */
    MSDC_MAX_BURST_BLOCKS = 128u,
    EMMC_EXT_CSD_SEC_COUNT = 212u,
    EMMC_EXT_CSD_PARTITION_CONFIG = 179u,
    EMMC_EXT_CSD_PARTITION_ACCESS_MASK = 0x07u,
    EMMC_EXT_CSD_BOOT_PARTITION_ENABLE_MASK = 0x38u,
    EMMC_EXT_CSD_BOOT_ACK = BIT(6),
    EMMC_SWITCH_ACCESS_WRITE_BYTE = 3u,
    EMMC_PARTITION_ACCESS_USER = 0u,
    EMMC_PARTITION_ACCESS_BOOT1 = 1u,
    EMMC_PARTITION_ACCESS_BOOT2 = 2u,

    MSDC_DIAG_STAGE_HW_INIT = 1u,
    MSDC_DIAG_STAGE_SET_CLOCK = 2u,
    MSDC_DIAG_STAGE_CMD_READY = 3u,
    MSDC_DIAG_STAGE_CMD = 4u,
    MSDC_DIAG_STAGE_DATA = 5u,
    MSDC_DIAG_STAGE_OCR = 6u,
    MSDC_DIAG_STAGE_READY = 7u,
    MSDC_DIAG_STAGE_WRITE = 8u,
    MSDC_DIAG_STAGE_READ = 9u,
    MSDC_DIAG_STAGE_SWITCH = 10u,
};

static const uint32_t k_cmd_ints = MSDC_INT_CMDRDY | MSDC_INT_RSPCRCERR | MSDC_INT_CMDTMO |
    MSDC_INT_ACMDRDY | MSDC_INT_ACMDCRCERR | MSDC_INT_ACMDTMO;
static const uint32_t k_data_ints =
    MSDC_INT_XFER_COMPL | MSDC_INT_DATTMO | MSDC_INT_DATCRCERR | MSDC_INT_BDCSERR | MSDC_INT_GPDCSERR;

static uint32_t g_last_resp;
static uint32_t g_ocr;
static uint32_t g_high_capacity;
static int g_initialized;
static int g_last_write;
static int g_fast_bus;
static int g_legacy_only;
#if MVII_MT6592_WARM_LK
static int g_dma_disabled;
static int g_single_block;
extern void lk_storage_progress(void);
volatile unsigned lk_splash_pio_active;
#endif
static uint32_t g_active_part = 0xffffffffu;
static uint8_t g_ext_csd[EMMC_BLOCK_SIZE];
static mt6592_msdc_diag_t g_diag;

static volatile uint32_t* reg32(uint32_t offset) {
    return (volatile uint32_t*)(uintptr_t)(MSDC0_BASE + offset);
}

static volatile uint8_t* reg8(uint32_t offset) {
    return (volatile uint8_t*)(uintptr_t)(MSDC0_BASE + offset);
}

static volatile uint32_t* abs_reg32(uint32_t addr) {
    return (volatile uint32_t*)(uintptr_t)addr;
}

static uint32_t read32(uint32_t offset) {
    return *reg32(offset);
}

static void write32(uint32_t offset, uint32_t value) {
    *reg32(offset) = value;
}

static uint32_t read32_abs(uint32_t addr) {
    return *abs_reg32(addr);
}

static void write32_abs(uint32_t addr, uint32_t value) {
    *abs_reg32(addr) = value;
}

#ifdef MVII_MT6592_LIVE_USER
extern void mt6592_pmic_charger_service(void);
static inline void service_storage_wait(uint32_t countdown) {
    if (!(countdown & 0x7fffu)) mt6592_pmic_charger_service();
}
static void storage_progress(void) {
    mt6592_pmic_charger_service();
}
#else
static inline void service_storage_wait(uint32_t countdown) { (void)countdown; }
static void storage_progress(void) {
    write32_abs(0x10007000u, 0x22000064u);
    write32_abs(0x10000500u, 0x22000000u);
}
#endif

static uint32_t bit_shift(uint32_t mask) {
    uint32_t shift = 0;
    while (shift < 32u && ((mask >> shift) & 1u) == 0) {
        ++shift;
    }
    return shift;
}

static void field_write_abs(uint32_t addr, uint32_t mask, uint32_t value) {
    uint32_t shift = bit_shift(mask);
    uint32_t reg = read32_abs(addr);
    reg &= ~mask;
    reg |= (value << shift) & mask;
    write32_abs(addr, reg);
}

static void set_bits_abs(uint32_t addr, uint32_t bits) {
    write32_abs(addr, read32_abs(addr) | bits);
}

static void clear_bits_abs(uint32_t addr, uint32_t bits) {
    write32_abs(addr, read32_abs(addr) & ~bits);
}

static void set_bits(uint32_t offset, uint32_t bits) {
    write32(offset, read32(offset) | bits);
}

static void clear_bits(uint32_t offset, uint32_t bits) {
    write32(offset, read32(offset) & ~bits);
}

static void delay_cycles(uint32_t cycles) {
    for (volatile uint32_t i = 0; i < cycles; ++i) {
    }
}

static int wait_clear(uint32_t offset, uint32_t mask, uint32_t loops) {
    while (loops--) {
        if ((read32(offset) & mask) == 0) return MT6592_MSDC_OK;
        service_storage_wait(loops);
    }
    return MT6592_MSDC_ERR_TIMEOUT;
}

static int wait_set(uint32_t offset, uint32_t mask, uint32_t loops) {
    while (loops--) {
        if ((read32(offset) & mask) != 0) return MT6592_MSDC_OK;
        service_storage_wait(loops);
    }
    return MT6592_MSDC_ERR_TIMEOUT;
}

static void msdc_fifo_clear(void) {
    set_bits(MSDC_FIFOCS, MSDC_FIFOCS_CLR);
    (void)wait_clear(MSDC_FIFOCS, MSDC_FIFOCS_CLR, 1000000u);
}

static void msdc_reset(void) {
    set_bits(MSDC_CFG, MSDC_CFG_RST);
    (void)wait_clear(MSDC_CFG, MSDC_CFG_RST, 1000000u);
    msdc_fifo_clear();
    write32(MSDC_INT, read32(MSDC_INT));
}

static uint32_t fifo_rx_count(void) {
    return read32(MSDC_FIFOCS) & 0xffu;
}

static uint32_t fifo_tx_count(void) {
    return (read32(MSDC_FIFOCS) >> 16) & 0xffu;
}

static uint32_t min_u32(uint32_t a, uint32_t b) {
    return a < b ? a : b;
}

static void diag_capture(uint32_t stage, int err, uint32_t cmd, uint32_t arg, uint32_t status) {
    g_diag.stage = stage;
    g_diag.cmd = cmd;
    g_diag.arg = arg;
    g_diag.status = status;
    g_diag.resp = g_last_resp;
    g_diag.cfg = read32(MSDC_CFG);
    g_diag.ps = read32(MSDC_PS);
    g_diag.sdc_sts = read32(SDC_STS);
    g_diag.int_reg = read32(MSDC_INT);
    g_diag.clk_cfg2 = read32_abs(INFRA_BASE + CLK_CFG_2);
    g_diag.peri_sta = read32_abs(PERICFG_BASE + PERI_PDN0_STA);
    g_diag.pll_con0 = read32_abs(APMIXEDSYS_BASE + MSDCPLL_CON0);
    g_diag.pll_pwr = read32_abs(APMIXEDSYS_BASE + MSDCPLL_PWR_CON0);
    g_diag.gpio_clk = read32_abs(GPIO_BASE + MSDC0_GPIO_CLK);
    g_diag.gpio_cmd = read32_abs(GPIO_BASE + MSDC0_GPIO_CMD);
    g_diag.gpio_dat = read32_abs(GPIO_BASE + MSDC0_GPIO_DAT);
    g_diag.ocr = g_ocr;
    g_diag.err = err;
}

static void mt6592_msdc_prepare_clocks_and_pads(void) {
    uint32_t clk_cfg2;
    uint32_t gpio_clk = GPIO_BASE + MSDC0_GPIO_CLK;
    uint32_t gpio_cmd = GPIO_BASE + MSDC0_GPIO_CMD;
    uint32_t gpio_dat = GPIO_BASE + MSDC0_GPIO_DAT;
    uint32_t gpio_pad = GPIO_BASE + MSDC0_GPIO_PAD;

    set_bits_abs(APMIXEDSYS_BASE + MSDCPLL_PWR_CON0, PLL_PWR_ON);
    delay_cycles(1000u);
    clear_bits_abs(APMIXEDSYS_BASE + MSDCPLL_PWR_CON0, PLL_ISO_EN);
    set_bits_abs(APMIXEDSYS_BASE + MSDCPLL_CON0, PLL_EN);
    delay_cycles(20000u);

    clk_cfg2 = read32_abs(INFRA_BASE + CLK_CFG_2);
    clk_cfg2 &= ~(CLK_CFG_2_MSDC30_0_SEL_MASK | CLK_CFG_2_MSDC30_0_PDN);
    write32_abs(INFRA_BASE + CLK_CFG_2, clk_cfg2);
    write32_abs(PERICFG_BASE + PERI_PDN0_CLR, PERI_PDN0_MSDC30_0);
#if MVII_MT6592_WARM_LK
    /* MSDC1 is the removable SD slot. Preserve the stock clock selector
     * and pad state; Linux negotiates four-bit SD high-speed timing. */
    clear_bits_abs(INFRA_BASE + CLK_CFG_3, CLK_CFG_3_MSDC30_1_PDN);
    write32_abs(PERICFG_BASE + PERI_PDN0_CLR, PERI_PDN0_MSDC30_1);
#endif
    delay_cycles(1000u);

    write32_abs(GPIO_BASE + MSDC0_GPIO_MODE15, 0x11111100u);
    write32_abs(GPIO_BASE + MSDC0_GPIO_MODE16, 0x11111111u);

    field_write_abs(gpio_clk, GPIO_MSDC_DRVN_MASK, 4u);
    field_write_abs(gpio_cmd, GPIO_MSDC_DRVN_MASK, 2u);
    field_write_abs(gpio_dat, GPIO_MSDC_DRVN_MASK, 2u);
    set_bits_abs(gpio_clk, GPIO_SMT | GPIO_IES);
    set_bits_abs(gpio_cmd, GPIO_SMT | GPIO_IES);
    set_bits_abs(gpio_dat, GPIO_SMT | GPIO_IES);
    field_write_abs(gpio_cmd, GPIO_R0 | GPIO_R1 | GPIO_PUPD, GPIO_R1);
    field_write_abs(gpio_dat, GPIO_R0 | GPIO_R1 | GPIO_PUPD, GPIO_R1);
    field_write_abs(gpio_pad, 0x000003ffu, 0u);
    delay_cycles(1000u);
}

static void msdc_set_bus_width_1(void) {
    uint32_t v = read32(SDC_CFG);
    v &= ~SDC_CFG_BUSWIDTH_MASK;
    write32(SDC_CFG, v);
}

static int msdc_set_clock(uint32_t hz) {
    uint32_t mode = 0;
    uint32_t div = 0;
    uint32_t cfg;

    if (hz == 0) {
        clear_bits(MSDC_CFG, MSDC_CFG_CKPDN);
        return MT6592_MSDC_OK;
    }

    if (hz >= MSDC_SRC_CLK_HZ) {
        mode = 1;
        div = 0;
    } else if (hz >= (MSDC_SRC_CLK_HZ >> 1)) {
        mode = 0;
        div = 0;
    } else {
        uint32_t denom = hz << 2;
        div = (MSDC_SRC_CLK_HZ + denom - 1u) / denom;
        if (div == 0) div = 1;
        if (div > 0xfffu) div = 0xfffu;
    }

    cfg = read32(MSDC_CFG);
    cfg &= ~(MSDC_CFG_CKPDN | MSDC_CFG_CKDIV_EXT_MASK | MSDC_CFG_CKMOD_EXT_MASK | MSDC_CFG_HS400_CK_MODE_EXT);
    cfg |= MSDC_CFG_MODE | MSDC_CFG_PIO | MSDC_CFG_CLK_SRC_EXT | ((mode & 0x3u) << 20) | ((div & 0xfffu) << 8);
    write32(MSDC_CFG, cfg);

    if (wait_set(MSDC_CFG, MSDC_CFG_CKSTB, 1000000u) != MT6592_MSDC_OK) {
        diag_capture(MSDC_DIAG_STAGE_SET_CLOCK, MT6592_MSDC_ERR_TIMEOUT, 0, hz, read32(MSDC_CFG));
        return MT6592_MSDC_ERR_TIMEOUT;
    }
    return MT6592_MSDC_OK;
}

static int msdc_init_hw(void) {
    mt6592_msdc_prepare_clocks_and_pads();

    write32(EMMC_IOCON, 1u);
    delay_cycles(1000u);
    write32(EMMC_IOCON, 0u);

    set_bits(MSDC_CFG, MSDC_CFG_MODE | MSDC_CFG_PIO);
    msdc_reset();

    clear_bits(MSDC_PS, BIT(0));
    write32(MSDC_INT, read32(MSDC_INT));
    write32(MSDC_INTEN, 0x0001ff7bu);

    write32(MSDC_IOCON, 0u);
    write32(MSDC_DAT_RDDLY0, 0u);
    write32(MSDC_DAT_RDDLY1, 0u);
    write32(MSDC_HW_DBG, 0u);
    write32(MSDC_VERSION, 0u);
    write32(MSDC_PAD_TUNE, 0u);
    write32(MSDC_PAD_TUNE0, 0u);
    write32(MSDC_PAD_TUNE1, 0u);

    write32(MSDC_PATCH_BIT0, 0x403c0006u);
    write32(MSDC_PATCH_BIT1, 0xffe24340u);
    write32(MSDC_PATCH_BIT2, 0x3489180du);
    write32(EMMC50_CFG0, read32(EMMC50_CFG0));

    write32(SDC_CFG, 0x000a0000u);
    write32(SDC_CFG, 0x00080000u);
    msdc_set_bus_width_1();
    write32(SDC_CFG, 0u);
    return msdc_set_clock(260000u);
}

static int msdc_wait_cmd_ready(int check_data) {
    if (wait_clear(SDC_STS, SDC_STS_CMDBUSY, 20000000u) != MT6592_MSDC_OK) {
        diag_capture(MSDC_DIAG_STAGE_CMD_READY, MT6592_MSDC_ERR_TIMEOUT, 0, 0, read32(SDC_STS));
        msdc_reset();
        return MT6592_MSDC_ERR_TIMEOUT;
    }
    if (check_data || g_last_write) {
        if (wait_set(MSDC_PS, MSDC_PS_DAT0, 20000000u) != MT6592_MSDC_OK) {
            diag_capture(MSDC_DIAG_STAGE_CMD_READY, MT6592_MSDC_ERR_TIMEOUT, 0, 0, read32(MSDC_PS));
            msdc_reset();
            return MT6592_MSDC_ERR_TIMEOUT;
        }
    }
    return MT6592_MSDC_OK;
}

static uint32_t build_raw_cmd(uint32_t opcode, uint32_t resp, uint32_t blocks, uint32_t block_size, int write) {
    uint32_t dtype = 0;
    uint32_t raw = (opcode & 0x3fu) | ((resp & 0x7u) << 7);
    if (blocks != 0 || opcode == 16u) {
        dtype = blocks > 1 ? 2u : 1u;
        raw |= (block_size & 0xfffu) << 16;
        if (blocks != 0) {
            raw |= dtype << 11;
            if (write) raw |= SDC_CMD_WR;
        }
    }
    if (opcode == 12u) raw |= SDC_CMD_STOP;
    return raw;
}

static void fifo_write(const uint8_t* ptr, uint32_t size) {
    while ((((uintptr_t)ptr) & 3u) != 0 && size != 0) {
        *reg8(MSDC_TXDATA) = *ptr++;
        --size;
    }
    while (size >= 4u) {
        write32(MSDC_TXDATA, *(const uint32_t*)ptr);
        ptr += 4;
        size -= 4;
    }
    while (size != 0) {
        *reg8(MSDC_TXDATA) = *ptr++;
        --size;
    }
}

static void fifo_read(uint8_t* ptr, uint32_t size) {
    while ((((uintptr_t)ptr) & 3u) != 0 && size != 0) {
        *ptr++ = *reg8(MSDC_RXDATA);
        --size;
    }
    while (size >= 4u) {
        *(uint32_t*)ptr = read32(MSDC_RXDATA);
        ptr += 4;
        size -= 4;
    }
    while (size != 0) {
        *ptr++ = *reg8(MSDC_RXDATA);
        --size;
    }
}

static int pio_write(const uint8_t* ptr, uint32_t size) {
    uint32_t guard = 50000000u;
    while (guard--) {
        uint32_t status = read32(MSDC_INT);
        if ((guard & 0xfffffu) == 0) storage_progress();
        if (status != 0) write32(MSDC_INT, status);
        status &= k_data_ints;

        if (status & (MSDC_INT_DATCRCERR | MSDC_INT_BDCSERR | MSDC_INT_GPDCSERR)) return MT6592_MSDC_ERR_DATA;
        if (status & MSDC_INT_DATTMO) return MT6592_MSDC_ERR_TIMEOUT;
        if (status & MSDC_INT_XFER_COMPL) return size == 0 ? MT6592_MSDC_OK : MT6592_MSDC_ERR_DATA;

        if (size != 0) {
            uint32_t chunk = min_u32(size, MSDC_FIFO_SIZE);
            if ((MSDC_FIFO_SIZE - fifo_tx_count()) >= chunk) {
                fifo_write(ptr, chunk);
                ptr += chunk;
                size -= chunk;
            }
        }
    }
    return MT6592_MSDC_ERR_TIMEOUT;
}

static int pio_read(uint8_t* ptr, uint32_t size) {
    uint32_t completed = 0;
    uint32_t guard = 50000000u;
    while (guard--) {
        uint32_t status = read32(MSDC_INT);
        if ((guard & 0xfffffu) == 0) storage_progress();
        if (status != 0) write32(MSDC_INT, status);
        status &= k_data_ints;

        if (status & (MSDC_INT_DATCRCERR | MSDC_INT_BDCSERR | MSDC_INT_GPDCSERR)) return MT6592_MSDC_ERR_DATA;
        if (status & MSDC_INT_DATTMO) return MT6592_MSDC_ERR_TIMEOUT;

        if (size != 0) {
            uint32_t chunk = min_u32(size, MSDC_FIFO_SIZE);
            if (fifo_rx_count() >= chunk) {
                fifo_read(ptr, chunk);
                ptr += chunk;
                size -= chunk;
            }
        }

        if (status & MSDC_INT_XFER_COMPL) completed = 1;
        if (completed && size == 0) return MT6592_MSDC_OK;
    }
    return MT6592_MSDC_ERR_TIMEOUT;
}

#if MVII_MT6592_WARM_LK
/* Stock MT6592 basic DMA uses SA/CTRL/CFG/LEN at 90/98/9c/a8.
 * LK runs with identity addresses and data cache disabled. Render while
 * the controller transfers, never while servicing a PIO FIFO. */
static int dma_read(uint8_t* data, uint32_t size) {
    uint32_t completed = 0;
    int result = MT6592_MSDC_ERR_TIMEOUT;
    write32(MSDC_DMA_SA, (uint32_t)(uintptr_t)data);
    write32(MSDC_DMA_LEN, size);
    write32(MSDC_DMA_CTRL, BIT(10) | (3u << 12));
    __asm__ volatile("dsb sy" ::: "memory");
    set_bits(MSDC_DMA_CTRL, BIT(0));
    for (uint32_t guard = 0; guard < 5000000u; ++guard) {
        uint32_t status = read32(MSDC_INT) & k_data_ints;
        if (status) write32(MSDC_INT, status);
        if (status & (MSDC_INT_DATCRCERR | MSDC_INT_BDCSERR | MSDC_INT_GPDCSERR)) {
            result = MT6592_MSDC_ERR_DATA;
            break;
        }
        if (status & MSDC_INT_DATTMO) break;
        if (status & MSDC_INT_XFER_COMPL) completed = 1;
        if (completed && !(read32(MSDC_DMA_CFG) & BIT(0))) {
            result = MT6592_MSDC_OK;
            break;
        }
        if ((guard & 0x3ffu) == 0) lk_storage_progress();
    }
    if (read32(MSDC_DMA_CFG) & BIT(0)) {
        set_bits(MSDC_DMA_CTRL, BIT(1));
        if (wait_clear(MSDC_DMA_CFG, BIT(0), 1000000u) != MT6592_MSDC_OK)
            result = MT6592_MSDC_ERR_TIMEOUT;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    return result;
}
#endif

static int msdc_transfer(uint32_t opcode, uint32_t arg, uint32_t resp, uint8_t* data, uint32_t blocks, int write, int dma) {
    uint32_t status;
    uint32_t raw;
    uint32_t guard;
    int err;

    err = msdc_wait_cmd_ready(blocks != 0 || resp == 7u);
    if (err != MT6592_MSDC_OK) return err;

    if (fifo_tx_count() != 0 || fifo_rx_count() != 0) {
        msdc_reset();
        msdc_fifo_clear();
    }

    write32(MSDC_INT, read32(MSDC_INT));
    write32(SDC_BLK_NUM, blocks);
#if MVII_MT6592_WARM_LK
    if (dma) clear_bits(MSDC_CFG, MSDC_CFG_PIO);
    else set_bits(MSDC_CFG, MSDC_CFG_PIO);
#else
    (void)dma;
#endif
    raw = build_raw_cmd(opcode, resp, blocks, EMMC_BLOCK_SIZE, write);
    write32(SDC_ARG, arg);
    write32(SDC_CMD, raw);

    status = 0;
    guard = 20000000u;
    while (guard != 0) {
        --guard;
        status = read32(MSDC_INT);
        if (status & k_cmd_ints) break;
        service_storage_wait(guard);
    }
    if (!(status & k_cmd_ints)) status = MSDC_INT_CMDTMO;

    if (resp == 2u) {
        g_last_resp = read32(SDC_RESP3);
    } else if (resp != 0u) {
        g_last_resp = read32(SDC_RESP0);
    } else {
        g_last_resp = 0;
    }

    write32(MSDC_INT, status & k_cmd_ints);

    if ((status & MSDC_INT_CMDRDY) == 0) {
        diag_capture(MSDC_DIAG_STAGE_CMD, (status & MSDC_INT_CMDTMO) ? MT6592_MSDC_ERR_TIMEOUT : MT6592_MSDC_ERR_CMD,
                     opcode, arg, status);
        msdc_reset();
        return (status & MSDC_INT_CMDTMO) ? MT6592_MSDC_ERR_TIMEOUT : MT6592_MSDC_ERR_CMD;
    }
    if ((status & MSDC_INT_RSPCRCERR) != 0 && resp != 3u) {
        diag_capture(MSDC_DIAG_STAGE_CMD, MT6592_MSDC_ERR_CMD, opcode, arg, status);
        msdc_reset();
        return MT6592_MSDC_ERR_CMD;
    }

    if (blocks != 0) {
#if MVII_MT6592_WARM_LK
        if (dma) {
            err = dma_read(data, blocks * EMMC_BLOCK_SIZE);
            set_bits(MSDC_CFG, MSDC_CFG_PIO);
            if (err != MT6592_MSDC_OK) g_dma_disabled = 1;
        } else
#endif
        err = write ? pio_write(data, blocks * EMMC_BLOCK_SIZE) : pio_read(data, blocks * EMMC_BLOCK_SIZE);
        if (err != MT6592_MSDC_OK) {
            diag_capture(MSDC_DIAG_STAGE_DATA, err, opcode, arg, read32(MSDC_INT));
            msdc_reset();
            msdc_fifo_clear();
            return err;
        }
    }

    g_last_write = write;
    return MT6592_MSDC_OK;
}

static int msdc_cmd(uint32_t opcode, uint32_t arg, uint32_t resp, uint8_t* data, uint32_t blocks, int write) {
    int dma = 0;
#if MVII_MT6592_WARM_LK
    dma = opcode == 18u && !write && !g_dma_disabled && blocks < 128u && (((uintptr_t)data & 3u) == 0);
    lk_splash_pio_active = blocks && !dma;
#endif
    int result = msdc_transfer(opcode, arg, resp, data, blocks, write, dma);
#if MVII_MT6592_WARM_LK
    lk_splash_pio_active = 0;
#endif
    return result;
}

static int emmc_cmd(uint32_t opcode, uint32_t arg, uint32_t resp) {
    return msdc_cmd(opcode, arg, resp, 0, 0, 0);
}

static int emmc_wait_ready(void) {
    for (uint32_t i = 0; i < 20000u; ++i) {
        int err = emmc_cmd(13u, EMMC_RCA << 16, 1u);
        uint32_t state;
        if ((i & 0x3fu) == 0) storage_progress();
        if (err != MT6592_MSDC_OK) {
            diag_capture(MSDC_DIAG_STAGE_READY, err, 13u, EMMC_RCA << 16, read32(MSDC_INT));
            return err;
        }
        state = (g_last_resp >> 9) & 0xfu;
        if ((g_last_resp & BIT(8)) != 0 && state != 7u) return MT6592_MSDC_OK;
        delay_cycles(2000u);
    }
    diag_capture(MSDC_DIAG_STAGE_READY, MT6592_MSDC_ERR_TIMEOUT, 13u, EMMC_RCA << 16, read32(MSDC_INT));
    return MT6592_MSDC_ERR_TIMEOUT;
}

static int emmc_part_access(uint32_t part, uint32_t* access) {
    if (part == 0u || part == MT6592_EMMC_USER_PART) {
        *access = EMMC_PARTITION_ACCESS_USER;
        return MT6592_MSDC_OK;
    }
    if (part == MT6592_EMMC_BOOT1_PART) {
        *access = EMMC_PARTITION_ACCESS_BOOT1;
        return MT6592_MSDC_OK;
    }
    if (part == MT6592_EMMC_BOOT2_PART) {
        *access = EMMC_PARTITION_ACCESS_BOOT2;
        return MT6592_MSDC_OK;
    }
    return MT6592_MSDC_ERR_UNSUPPORTED;
}

static int emmc_boot_enable_bits(uint32_t part, uint32_t* bits) {
    if (part == MT6592_EMMC_BOOT1_PART) {
        *bits = EMMC_PARTITION_ACCESS_BOOT1 << 3;
        return MT6592_MSDC_OK;
    }
    if (part == MT6592_EMMC_BOOT2_PART) {
        *bits = EMMC_PARTITION_ACCESS_BOOT2 << 3;
        return MT6592_MSDC_OK;
    }
    if (part == 0u || part == MT6592_EMMC_USER_PART) {
        *bits = 0u;
        return MT6592_MSDC_OK;
    }
    return MT6592_MSDC_ERR_UNSUPPORTED;
}

static int emmc_read_ext_csd(void) {
    int err = msdc_cmd(8u, 0u, 1u, g_ext_csd, 1u, 0);
    if (err != MT6592_MSDC_OK) {
        diag_capture(MSDC_DIAG_STAGE_SWITCH, err, 8u, 0u, read32(MSDC_INT));
        return err;
    }
    return MT6592_MSDC_OK;
}

#ifdef MVII_MT6592_LIVE_USER
// RAM64 is handed an initialized eMMC by MVII LK. Do not use the flash
// payload's cold path here. It resets the card, programs PLLs and pads,
// negotiates the bus again, and writes the SoC watchdog configuration.
// A handoff that cannot be confirmed leaves settings in RAM for this boot.
int mt6592_emmc_lk_sector(uint32_t lba, uint8_t *data, int write) {
    const uint32_t required = MSDC_CFG_MODE | MSDC_CFG_PIO | MSDC_CFG_CKSTB;
    if ((read32_abs(PERICFG_BASE + PERI_PDN0_STA) & PERI_PDN0_MSDC30_0) ||
        (read32_abs(INFRA_BASE + CLK_CFG_2) & CLK_CFG_2_MSDC30_0_PDN) ||
        (read32(MSDC_CFG) & (required | MSDC_CFG_RST)) != required ||
        (read32(MSDC_DMA_CFG) & BIT(0)) || fifo_tx_count() || fifo_rx_count() ||
        (read32(SDC_STS) & (SDC_STS_CMDBUSY | SDC_STS_SDCBUSY)))
        return MT6592_MSDC_ERR_UNSUPPORTED;
    // LK selects RCA 1. Require TRAN, READY_FOR_DATA and no R1 errors.
    if (emmc_cmd(13u, EMMC_RCA << 16, 1u) || (g_last_resp & 0xfdffe008u) ||
        (g_last_resp & 0x1f00u) != 0x0900u || emmc_read_ext_csd() ||
        (g_last_resp & 0xfdffe008u))
        return MT6592_MSDC_ERR_CMD;
    const uint8_t *p = g_ext_csd + EMMC_EXT_CSD_SEC_COUNT;
    uint32_t sectors = p[0] | ((uint32_t)p[1] << 8) |
        ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
    // The J36 uses sector addressing. Never switch hardware partitions or
    // guess an address mode for smaller devices.
    if ((g_ext_csd[EMMC_EXT_CSD_PARTITION_CONFIG] & EMMC_EXT_CSD_PARTITION_ACCESS_MASK) !=
            EMMC_PARTITION_ACCESS_USER || sectors <= 0x400000u || lba >= sectors)
        return MT6592_MSDC_ERR_UNSUPPORTED;
    int err = msdc_cmd(write ? 24u : 17u, lba, 1u, data, 1u, write);
    if (err || (g_last_resp & 0xfdffe008u)) return MT6592_MSDC_ERR_DATA;
    if (write && (emmc_wait_ready() || (g_last_resp & 0xfdffe008u)))
        return MT6592_MSDC_ERR_DATA;
    return MT6592_MSDC_OK;
}
#endif

static int emmc_write_partition_config(uint32_t value) {
    uint32_t arg = (EMMC_SWITCH_ACCESS_WRITE_BYTE << 24) | (EMMC_EXT_CSD_PARTITION_CONFIG << 16) | (value << 8);
    int err = emmc_cmd(6u, arg, 1u);
    if (err != MT6592_MSDC_OK) {
        diag_capture(MSDC_DIAG_STAGE_SWITCH, err, 6u, arg, read32(MSDC_INT));
        return err;
    }
    err = emmc_wait_ready();
    if (err != MT6592_MSDC_OK) {
        diag_capture(MSDC_DIAG_STAGE_SWITCH, err, 6u, arg, read32(MSDC_INT));
        return err;
    }
    g_active_part = value & EMMC_EXT_CSD_PARTITION_ACCESS_MASK;
    return MT6592_MSDC_OK;
}

static int emmc_switch_part(uint32_t part) {
    uint32_t access;
    uint32_t value;
    int err;

    err = emmc_part_access(part, &access);
    if (err != MT6592_MSDC_OK) return err;
    if (g_active_part == access) return MT6592_MSDC_OK;

    err = emmc_read_ext_csd();
    if (err != MT6592_MSDC_OK) return err;

    value = (uint32_t)g_ext_csd[EMMC_EXT_CSD_PARTITION_CONFIG];
    value = (value & ~EMMC_EXT_CSD_PARTITION_ACCESS_MASK) | access;
    return emmc_write_partition_config(value);
}

static int emmc_switch_byte(uint32_t index, uint32_t value) {
    uint32_t arg = (EMMC_SWITCH_ACCESS_WRITE_BYTE << 24) | (index << 16) | (value << 8);
    int err = emmc_cmd(6u, arg, 7u);
    if (err != MT6592_MSDC_OK || (g_last_resp & BIT(7))) return MT6592_MSDC_ERR_CMD;
    err = emmc_wait_ready();
    return err == MT6592_MSDC_OK && !(g_last_resp & BIT(7)) ? MT6592_MSDC_OK : MT6592_MSDC_ERR_CMD;
}

static int emmc_enable_fast_bus(void) {
    int err = emmc_read_ext_csd();
    if (err != MT6592_MSDC_OK) return err;
    uint32_t card_type = g_ext_csd[196];
    uint8_t revision = g_ext_csd[192];
    uint8_t sector_count[4];
    for (unsigned i = 0; i < 4; ++i)
        sector_count[i] = g_ext_csd[EMMC_EXT_CSD_SEC_COUNT + i];
    uint32_t clock = (card_type & BIT(1)) ? 50000000u :
                     (card_type & BIT(0)) ? 26000000u : 13000000u;
    /* 8-bit SDR; DDR/HS200 require board-specific voltage and tuning. */
    err = emmc_switch_byte(183u, 2u);
    if (err != MT6592_MSDC_OK) return err;
    write32(SDC_CFG, (read32(SDC_CFG) & ~SDC_CFG_BUSWIDTH_MASK) | (2u << 16));
    if (card_type & 3u) {
        err = emmc_switch_byte(185u, 1u);
        if (err != MT6592_MSDC_OK) return err;
    }
    err = msdc_set_clock(clock);
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_read_ext_csd();
    if (err != MT6592_MSDC_OK) return err;
    /* BUS_WIDTH is write-only; verify the negotiated bus by reading
     * invariant EXT_CSD fields over it. */
    if (g_ext_csd[192] != revision || g_ext_csd[196] != card_type)
        return MT6592_MSDC_ERR_DATA;
    for (unsigned i = 0; i < 4; ++i)
        if (g_ext_csd[EMMC_EXT_CSD_SEC_COUNT + i] != sector_count[i])
            return MT6592_MSDC_ERR_DATA;
    g_fast_bus = 1;
    return MT6592_MSDC_OK;
}

int mt6592_emmc_user_init(void) {
    int err;
    uint32_t ocr_arg = 0x40018000u;

    if (g_initialized) return MT6592_MSDC_OK;

    g_last_write = 0;
    g_ocr = 0;
    g_active_part = 0xffffffffu;
    err = msdc_init_hw();
    if (err != MT6592_MSDC_OK) return err;

    (void)emmc_cmd(0u, 0u, 0u);
    (void)emmc_cmd(1u, 0u, 3u);
    (void)emmc_cmd(0u, 0u, 0u);
    for (uint32_t i = 0; i < 200u; ++i) {
        err = emmc_cmd(1u, ocr_arg, 3u);
        if (err == MT6592_MSDC_OK && (g_last_resp & BIT(31)) != 0) {
            g_ocr = g_last_resp;
            break;
        }
        delay_cycles(50000u);
    }
    if ((g_ocr & BIT(31)) == 0) {
        diag_capture(MSDC_DIAG_STAGE_OCR, MT6592_MSDC_ERR_TIMEOUT, 1u, ocr_arg, read32(MSDC_INT));
        return MT6592_MSDC_ERR_TIMEOUT;
    }
    g_high_capacity = (g_ocr & BIT(30)) != 0;

    err = emmc_cmd(2u, 0u, 2u);
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_cmd(3u, EMMC_RCA << 16, 1u);
    if (err != MT6592_MSDC_OK) return err;
    (void)emmc_cmd(9u, EMMC_RCA << 16, 2u);
    err = emmc_cmd(7u, EMMC_RCA << 16, 7u);
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_wait_ready();
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_cmd(16u, EMMC_BLOCK_SIZE, 1u);
    if (err != MT6592_MSDC_OK) return err;

    (void)msdc_set_clock(13000000u);
    err = emmc_wait_ready();
    if (err != MT6592_MSDC_OK) return err;

    if (!g_legacy_only && emmc_enable_fast_bus() != MT6592_MSDC_OK) {
        /* CMD0 reinitializes card timing and width before retrying. */
        g_legacy_only = 1;
        g_fast_bus = 0;
        return mt6592_emmc_user_init();
    }
    g_initialized = 1;
    g_active_part = EMMC_PARTITION_ACCESS_USER;
    return MT6592_MSDC_OK;
}

int mt6592_emmc_read_part(uint32_t part, uint64_t byte_offset, uint8_t* data, uint32_t size) {
    int err;
    uint64_t block;

    if ((byte_offset & (uint64_t)(EMMC_BLOCK_SIZE - 1u)) != 0 || (size & (EMMC_BLOCK_SIZE - 1u)) != 0) {
        return MT6592_MSDC_ERR_ALIGN;
    }
    err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_switch_part(part);
    if (err != MT6592_MSDC_OK) return err;

    block = byte_offset >> 9;
    for (uint32_t pos = 0; pos < size;) {
        uint32_t arg;
        uint32_t blocks = 1u;
#if MVII_MT6592_WARM_LK
        int was_legacy_pio = g_legacy_only && g_dma_disabled;
        int had_dma = !g_dma_disabled;
        if (!g_single_block)
            blocks = min_u32((size - pos) / EMMC_BLOCK_SIZE, g_fast_bus && !g_dma_disabled ? 127u : 16u);
#else
        if (g_fast_bus) blocks = min_u32((size - pos) / EMMC_BLOCK_SIZE, MSDC_MAX_BURST_BLOCKS);
#endif
        storage_progress();
        if (g_high_capacity) arg = (uint32_t)(block + (uint64_t)(pos >> 9));
        else arg = (uint32_t)(byte_offset + (uint64_t)pos);
        uint32_t opcode = blocks > 1u ? 18u : 17u;
        err = msdc_cmd(opcode, arg, 1u, data + pos, blocks, 0);
        if (blocks > 1u) {
            int stop = emmc_cmd(12u, 0u, 1u);
            if (err == MT6592_MSDC_OK) err = stop;
        }
#if MVII_MT6592_WARM_LK
        if (err != MT6592_MSDC_OK && (g_fast_bus || blocks > 1u)) {
            /* A failed high-speed or DMA negotiation does not preclude
             * multi-block PIO at legacy speed. Retry the same offset. */
            if (was_legacy_pio) g_single_block = 1;
            g_dma_disabled = 1;
            g_fast_bus = 0;
            /* A DMA-engine error alone does not invalidate the verified bus
             * width/timing. Try high-speed PIO before returning to one bit. */
            if (!had_dma || blocks == 1u) g_legacy_only = 1;
            g_initialized = 0;
            err = mt6592_emmc_user_init();
            if (err == MT6592_MSDC_OK) err = emmc_switch_part(part);
            if (err == MT6592_MSDC_OK) continue;
        }
#else
        if (err != MT6592_MSDC_OK && g_fast_bus) {
            g_fast_bus = 0;
            g_legacy_only = 1;
            g_initialized = 0;
            err = mt6592_emmc_user_init();
            if (err == MT6592_MSDC_OK) err = emmc_switch_part(part);
            if (err == MT6592_MSDC_OK) continue;
        }
#endif
        if (err != MT6592_MSDC_OK) {
            diag_capture(MSDC_DIAG_STAGE_READ, err, opcode, arg, read32(MSDC_INT));
            return err;
        }
        pos += blocks * EMMC_BLOCK_SIZE;
#if MVII_MT6592_WARM_LK
        lk_storage_progress();
#endif
    }
    return MT6592_MSDC_OK;
}

int mt6592_emmc_read_user(uint64_t byte_offset, uint8_t* data, uint32_t size) {
    return mt6592_emmc_read_part(MT6592_EMMC_USER_PART, byte_offset, data, size);
}

int mt6592_emmc_write_part(uint32_t part, uint64_t byte_offset, const uint8_t* data, uint32_t size) {
    int err;
    uint64_t block;

    if ((byte_offset & (uint64_t)(EMMC_BLOCK_SIZE - 1u)) != 0 || (size & (EMMC_BLOCK_SIZE - 1u)) != 0) {
        return MT6592_MSDC_ERR_ALIGN;
    }
    err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_switch_part(part);
    if (err != MT6592_MSDC_OK) return err;

    block = byte_offset >> 9;
    for (uint32_t pos = 0; pos < size;) {
        uint32_t blocks = (size - pos) / EMMC_BLOCK_SIZE;
        uint32_t opcode;
        uint32_t arg;

        if (blocks > MSDC_MAX_BURST_BLOCKS) blocks = MSDC_MAX_BURST_BLOCKS;
        storage_progress();
        if (g_high_capacity) {
            arg = (uint32_t)(block + (uint64_t)(pos >> 9));
        } else {
            arg = (uint32_t)(byte_offset + (uint64_t)pos);
        }

        /* CMD24 for a lone block, otherwise an open-ended CMD25 burst. */
        opcode = blocks > 1u ? 25u : 24u;
        err = msdc_cmd(opcode, arg, 1u, (uint8_t*)(uintptr_t)(data + pos), blocks, 1);
        if (err != MT6592_MSDC_OK) {
            diag_capture(MSDC_DIAG_STAGE_WRITE, err, opcode, arg, read32(MSDC_INT));
            return err;
        }
        if (blocks > 1u) {
            /* Terminate the open-ended multi-block write before polling busy. */
            err = emmc_cmd(12u, 0u, 1u);
            if (err != MT6592_MSDC_OK) {
                diag_capture(MSDC_DIAG_STAGE_WRITE, err, 12u, arg, read32(MSDC_INT));
                return err;
            }
        }
        err = emmc_wait_ready();
        if (err != MT6592_MSDC_OK) return err;
        pos += blocks * EMMC_BLOCK_SIZE;
    }
    return MT6592_MSDC_OK;
}

int mt6592_emmc_write_user(uint64_t byte_offset, const uint8_t* data, uint32_t size) {
    return mt6592_emmc_write_part(MT6592_EMMC_USER_PART, byte_offset, data, size);
}

int mt6592_emmc_enable_boot_part(uint32_t part, uint32_t boot_ack) {
    uint32_t boot_bits;
    uint32_t value;
    int err;

    err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_boot_enable_bits(part, &boot_bits);
    if (err != MT6592_MSDC_OK) return err;
    err = emmc_read_ext_csd();
    if (err != MT6592_MSDC_OK) return err;

    value = (uint32_t)g_ext_csd[EMMC_EXT_CSD_PARTITION_CONFIG];
    value &= ~(EMMC_EXT_CSD_BOOT_PARTITION_ENABLE_MASK | EMMC_EXT_CSD_BOOT_ACK);
    value |= boot_bits;
    if (boot_ack != 0u && boot_bits != 0u) value |= EMMC_EXT_CSD_BOOT_ACK;
    return emmc_write_partition_config(value);
}

uint64_t mt6592_emmc_user_capacity_sectors(void) {
    int err = mt6592_emmc_user_init();
    if (err != MT6592_MSDC_OK) return 0;
    err = emmc_read_ext_csd();
    if (err != MT6592_MSDC_OK) return 0;
    return (uint64_t)g_ext_csd[EMMC_EXT_CSD_SEC_COUNT] |
        ((uint64_t)g_ext_csd[EMMC_EXT_CSD_SEC_COUNT + 1u] << 8) |
        ((uint64_t)g_ext_csd[EMMC_EXT_CSD_SEC_COUNT + 2u] << 16) |
        ((uint64_t)g_ext_csd[EMMC_EXT_CSD_SEC_COUNT + 3u] << 24);
}

uint32_t mt6592_emmc_last_response(void) {
    return g_last_resp;
}

uint32_t mt6592_emmc_ocr(void) {
    return g_ocr;
}

const mt6592_msdc_diag_t* mt6592_msdc_diag(void) {
    return &g_diag;
}
