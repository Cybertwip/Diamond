// SPDX-License-Identifier: GPL-2.0-only
/* MT5387 primary bus interrupt manager and 32-bit countdown timers. */
#include <linux/bitops.h>
#include <linux/clockchips.h>
#include <linux/clocksource.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/irq.h>
#include <linux/irqchip.h>
#include <linux/irqdomain.h>
#include <linux/of_address.h>
#include <linux/of_irq.h>
#include <linux/sched_clock.h>
#include <asm/exception.h>

#define IRQ_STATUS	0x30
#define IRQ_ENABLE	0x34
#define IRQ_CLEAR	0x38

/* Registers relative to the timer sub-block at BIM + 0x60. */
#define T0_LIMIT	0x00
#define T0_COUNT	0x04
#define T2_COUNT	0x14
#define T2_LIMIT	0x10
#define TIMER_CTRL	0x18
#define T0_ENABLE	BIT(0)
#define T0_RELOAD	BIT(1)
#define T2_ENABLE	BIT(16)
#define T2_RELOAD	BIT(17)

static void __iomem *bim;
static struct irq_domain *domain;
static DEFINE_RAW_SPINLOCK(bim_lock);

static void mt5387_mask_irq(struct irq_data *d)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&bim_lock, flags);
	writel(readl(bim + IRQ_ENABLE) & ~BIT(d->hwirq), bim + IRQ_ENABLE);
	raw_spin_unlock_irqrestore(&bim_lock, flags);
}

static void mt5387_mask_ack_irq(struct irq_data *d)
{
	mt5387_mask_irq(d);
	writel(BIT(d->hwirq), bim + IRQ_CLEAR);
}

static void mt5387_unmask_irq(struct irq_data *d)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&bim_lock, flags);
	writel(readl(bim + IRQ_ENABLE) | BIT(d->hwirq), bim + IRQ_ENABLE);
	raw_spin_unlock_irqrestore(&bim_lock, flags);
}

static struct irq_chip mt5387_chip = {
	.name = "mt5387-bim",
	.irq_mask = mt5387_mask_irq,
	.irq_mask_ack = mt5387_mask_ack_irq,
	.irq_unmask = mt5387_unmask_irq,
};

static int mt5387_map(struct irq_domain *d, unsigned int irq, irq_hw_number_t hw)
{
	irq_set_chip_and_handler(irq, &mt5387_chip, handle_level_irq);
	return 0;
}

static const struct irq_domain_ops mt5387_ops = {
	.map = mt5387_map,
	.xlate = irq_domain_xlate_onecell,
};

static void __exception_irq_entry mt5387_handle_irq(struct pt_regs *regs)
{
	u32 pending = readl_relaxed(bim + IRQ_STATUS) & readl_relaxed(bim + IRQ_ENABLE);

	while (pending) {
		unsigned int hwirq = __ffs(pending);

		generic_handle_domain_irq(domain, hwirq);
		pending &= ~BIT(hwirq);
	}
}

static int __init mt5387_irq_init(struct device_node *node, struct device_node *parent)
{
	if (parent || bim)
		return -EINVAL;
	bim = of_iomap(node, 0);
	if (!bim)
		return -ENOMEM;
	writel(0, bim + IRQ_ENABLE);
	domain = irq_domain_add_linear(node, 32, &mt5387_ops, NULL);
	if (!domain) {
		iounmap(bim);
		bim = NULL;
		return -ENOMEM;
	}
	return set_handle_irq(mt5387_handle_irq);
}
IRQCHIP_DECLARE(mt5387_bim, "mediatek,mt5387-bim", mt5387_irq_init);

static void __iomem *timer;
static u32 reload;

static u64 notrace mt5387_sched_read(void)
{
	return ~readl_relaxed(timer + T2_COUNT);
}

static int mt5387_stop(struct clock_event_device *dev)
{
	u32 ctrl = readl(timer + TIMER_CTRL);

	writel(ctrl & ~(T0_ENABLE | T0_RELOAD), timer + TIMER_CTRL);
	writel(BIT(3), bim + IRQ_CLEAR);
	return 0;
}

static void mt5387_start_timer(u32 cycles, u32 mode)
{
	u32 ctrl = readl(timer + TIMER_CTRL) & ~(T0_ENABLE | T0_RELOAD);

	writel(ctrl, timer + TIMER_CTRL);
	writel(BIT(3), bim + IRQ_CLEAR);
	writel(cycles, timer + T0_LIMIT);
	writel(cycles, timer + T0_COUNT);
	writel(ctrl | mode, timer + TIMER_CTRL);
}

static int mt5387_next_event(unsigned long cycles, struct clock_event_device *dev)
{
	mt5387_start_timer(cycles, T0_ENABLE);
	return 0;
}

static int mt5387_periodic(struct clock_event_device *dev)
{
	mt5387_start_timer(reload, T0_ENABLE | T0_RELOAD);
	return 0;
}

static struct clock_event_device mt5387_event = {
	.name = "mt5387-timer0",
	.rating = 250,
	.features = CLOCK_EVT_FEAT_ONESHOT | CLOCK_EVT_FEAT_PERIODIC,
	.set_state_shutdown = mt5387_stop,
	.set_state_oneshot = mt5387_stop,
	.set_state_periodic = mt5387_periodic,
	.set_next_event = mt5387_next_event,
};

static irqreturn_t mt5387_tick(int irq, void *arg)
{
	struct clock_event_device *dev = arg;

	dev->event_handler(dev);
	return IRQ_HANDLED;
}

static int __init mt5387_timer_init(struct device_node *node)
{
	u32 rate, ctrl;
	int irq, ret;

	if (!bim || of_property_read_u32(node, "clock-frequency", &rate) ||
	    (rate != 27000000 && rate != 54000000))
		return -EINVAL;
	irq = of_irq_get(node, 0);
	if (irq <= 0)
		return irq ?: -EINVAL;
	timer = of_iomap(node, 0);
	if (!timer)
		return -ENOMEM;

	/* Leave timer 1 alone. Timer 2 supplies a free-running clocksource. */
	mt5387_stop(&mt5387_event);
	ctrl = readl(timer + TIMER_CTRL) & ~(T2_ENABLE | T2_RELOAD);
	writel(ctrl, timer + TIMER_CTRL);
	writel(U32_MAX, timer + T2_LIMIT);
	writel(U32_MAX, timer + T2_COUNT);
	writel(ctrl | T2_ENABLE | T2_RELOAD, timer + TIMER_CTRL);
	ret = request_irq(irq, mt5387_tick, IRQF_TIMER, mt5387_event.name, &mt5387_event);
	if (ret)
		goto stop;
	ret = clocksource_mmio_init(timer + T2_COUNT, "mt5387-timer2", rate,
				    250, 32, clocksource_mmio_readl_down);
	if (ret) {
		free_irq(irq, &mt5387_event);
		goto stop;
	}
	sched_clock_register(mt5387_sched_read, 32, rate);
	mt5387_event.cpumask = cpumask_of(0);
	mt5387_event.irq = irq;
	reload = DIV_ROUND_CLOSEST(rate, HZ);
	clockevents_config_and_register(&mt5387_event, rate, 64, U32_MAX);
	return 0;
stop:
	writel(ctrl, timer + TIMER_CTRL);
	iounmap(timer);
	return ret;
}
TIMER_OF_DECLARE(mt5387_timer, "mediatek,mt5387-timer", mt5387_timer_init);
