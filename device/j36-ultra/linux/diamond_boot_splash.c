// SPDX-License-Identifier: GPL-2.0-or-later
/* Animate the LK's existing scanout during Linux built-in initcalls.
 * No display registers, power domains or secondary CPU state are changed.
 * PID 1 joins the worker before taking framebuffer ownership.
 */
#include <linux/hrtimer.h>
#include <linux/init.h>
#include <linux/input.h>
#include <linux/kobject.h>
#include <linux/mutex.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/io.h>
#include <linux/kthread.h>
#include <linux/ktime.h>
#include <linux/math64.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/sched.h>
#include <linux/reboot.h>
#include "j36_mt6592_pmic.h"
#include <linux/workqueue.h>

#define WIDTH 640
#define HEIGHT 480
#define FRAME_NS DIV_ROUND_CLOSEST(NSEC_PER_SEC, 60)

static void __iomem *scanout;
/* This simple-framebuffer is reserved DRAM mapped WC, with aligned XRGB pixels. */
static inline void splash_fill(unsigned int *dst, unsigned int color, int words)
{
	memset32(dst, color, words);
}
#include "j36_splash_diamond.h"

static struct diamond_history previous_shape;
static unsigned int phase;
static unsigned int lk_logo_ms;
static int __init splash_lk_elapsed(char *value)
{
    unsigned int parsed;
    if (!kstrtouint(value, 10, &parsed)) lk_logo_ms = min(parsed, 5000U);
    return 1;
}
__setup("diamond.lk_ms=", splash_lk_elapsed);
static int __init splash_initial_phase(char *value)
{
	unsigned int parsed;
	if (!kstrtouint(value, 10, &parsed) && parsed < 1024)
		phase = parsed;
	return 1;
}
__setup("diamond.phase=", splash_initial_phase);
static struct task_struct *splash_task;
static DEFINE_MUTEX(splash_lock);
static DEFINE_SPINLOCK(controls_lock);
static int stick[2];
static int zoom = 8500; /* hundredths of a percent */
static u32 tint = 0xf8ffff;
static const u32 face_tints[] = { 0xf8ffff, 0x5fff91, 0xff5a69, 0x55a0ff, 0xffe150 };
static bool handler_registered;
static bool handoff_registered;

/* The loader leaves the built-in keypad and both stick channels clocked.
 * Transfer ownership before the input driver's first register write. */
static bool inherited_input, input_claimed;
static void __iomem *early_adc, *early_keys;
static unsigned splash_adc_read(unsigned reg) { return readl(early_adc+4*reg); }
static void splash_adc_write(unsigned reg, unsigned v) { writel(v,early_adc+4*reg); }
#include "j36_splash_axes.h"

static int __init splash_controls_present(char *s)
{
    inherited_input = !strcmp(s,"1");
    return 1;
}
__setup("diamond.frameirq=",splash_controls_present);

void diamond_splash_release_controls(void);
void diamond_splash_release_controls(void)
{
    unsigned long flags;
    spin_lock_irqsave(&controls_lock,flags);
    if (early_adc && !input_claimed)
        splash_adc_write(3,(1u<<13)|(1u<<14));
    input_claimed=true;
    spin_unlock_irqrestore(&controls_lock,flags);
}

static int __init splash_initial_tint(char *value)
{
	unsigned int face;

	if (!kstrtouint(value, 10, &face) && face < ARRAY_SIZE(face_tints))
		tint = face_tints[face];
	return 1;
}
__setup("diamond.splash=", splash_initial_tint);

static int __init splash_initial_zoom(char *value)
{
    unsigned int percent;
    if (!kstrtouint(value, 10, &percent) && percent >= 45 && percent <= 100)
        zoom = percent * 100;
    return 1;
}
__setup("diamond.zoom=", splash_initial_zoom);
/* Follow evdev once the board input driver takes over the keypad and ADC. */
static void splash_input_event(struct input_handle *handle, unsigned int type,
                               unsigned int code, int value)
{
    unsigned long flags;

    spin_lock_irqsave(&controls_lock, flags);
    if (type == EV_ABS) {
        if (code == ABS_Y || code == ABS_RY)
            stick[code == ABS_RY] = clamp(value, -4096, 4096);
    } else if (type == EV_KEY && value == 1) {
        switch (code) {
        case BTN_SOUTH: WRITE_ONCE(tint, face_tints[1]); break;
        case BTN_EAST:  WRITE_ONCE(tint, face_tints[2]); break;
        case BTN_NORTH: WRITE_ONCE(tint, face_tints[3]); break;
        case BTN_WEST:  WRITE_ONCE(tint, face_tints[4]); break;
        }
    }
    spin_unlock_irqrestore(&controls_lock, flags);
}

static int splash_input_connect(struct input_handler *handler,
                                struct input_dev *dev,
                                const struct input_device_id *id)
{
    struct input_handle *handle;
    unsigned long flags;
    int ret;

    if (!dev->phys || strcmp(dev->phys, "j36/input0"))
        return -ENODEV;
    handle = kzalloc(sizeof(*handle), GFP_KERNEL);
    if (!handle)
        return -ENOMEM;
    handle->dev = dev;
    handle->handler = handler;
    handle->name = "diamond-splash";
    ret = input_register_handle(handle);
    if (ret)
        goto free;
    ret = input_open_device(handle);
    if (!ret) {
        spin_lock_irqsave(&dev->event_lock, flags);
        spin_lock(&controls_lock);
        if (test_bit(ABS_Y, dev->absbit))
            stick[0] = clamp(input_abs_get_val(dev, ABS_Y), -4096, 4096);
        if (test_bit(ABS_RY, dev->absbit))
            stick[1] = clamp(input_abs_get_val(dev, ABS_RY), -4096, 4096);
        spin_unlock(&controls_lock);
        spin_unlock_irqrestore(&dev->event_lock, flags);
        return 0;
    }
    input_unregister_handle(handle);
free:
    kfree(handle);
    return ret;
}

static void splash_input_disconnect(struct input_handle *handle)
{
    unsigned long flags;

    input_close_device(handle);
    input_unregister_handle(handle);
    spin_lock_irqsave(&controls_lock, flags);
    stick[0] = stick[1] = 0;
    spin_unlock_irqrestore(&controls_lock, flags);
    kfree(handle);
}

static const struct input_device_id splash_input_ids[] = {
    { .flags = INPUT_DEVICE_ID_MATCH_BUS | INPUT_DEVICE_ID_MATCH_VENDOR |
               INPUT_DEVICE_ID_MATCH_PRODUCT,
      .bustype = BUS_HOST, .vendor = 0x2454, .product = 0x6500 },
    { }
};

static struct input_handler splash_input_handler = {
    .event = splash_input_event,
    .connect = splash_input_connect,
    .disconnect = splash_input_disconnect,
    .name = "diamond-splash",
    .id_table = splash_input_ids,
};

static bool poll_power;
static bool key_released;
static unsigned long last_release;
static void splash_poll_power(struct work_struct *work);
static DECLARE_DELAYED_WORK(power_work, splash_poll_power);

static void splash_poll_power(struct work_struct *work)
{
	u32 status;

	if (j36_pmic_pwrap_read(0x0142, &status)) {
		key_released = false;
	} else if (status & BIT(1)) {
		key_released = true;
		last_release = jiffies;
	} else if (key_released && time_after_eq(jiffies, last_release + 3 * HZ)) {
		orderly_poweroff(true);
		return;
	}
	if (READ_ONCE(poll_power))
		schedule_delayed_work(&power_work, msecs_to_jiffies(50));
}

static void stop_splash(void)
{
	mutex_lock(&splash_lock);
	WRITE_ONCE(poll_power, false);
	cancel_delayed_work_sync(&power_work);
	if (handler_registered) {
		input_unregister_handler(&splash_input_handler);
		handler_registered = false;
	}
	if (splash_task) {
		kthread_stop(splash_task);
		diamond_splash_release_controls();
		if (early_adc) iounmap(early_adc);
		if (early_keys) iounmap(early_keys);
		iounmap(scanout);
		splash_task = NULL;
	}
	mutex_unlock(&splash_lock);
}

static ssize_t handoff_store(struct kobject *kobj, struct kobj_attribute *attr,
			     const char *buf, size_t count)
{
	if (!sysfs_streq(buf, "1"))
		return -EINVAL;
	stop_splash();
	return count;
}

static ssize_t style_show(struct kobject *kobj, struct kobj_attribute *attr,
			  char *buf)
{
	return sysfs_emit(buf, "%d %06x\n", (READ_ONCE(zoom) + 50) / 100,
			  READ_ONCE(tint));
}

static ssize_t phase_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", READ_ONCE(phase));
}

static struct kobj_attribute phase_attr = __ATTR_RO(phase);
static struct kobj_attribute handoff_attr = __ATTR_WO(handoff);
static struct kobj_attribute style_attr = __ATTR_RO(style);

static struct attribute *splash_attrs[] = {
	&handoff_attr.attr,
	&style_attr.attr,
	&phase_attr.attr,
	NULL,
};

static const struct attribute_group splash_group = {
	.name = "diamond_splash",
	.attrs = splash_attrs,
};

static int __init diamond_splash_input_start(void)
{
	int ret;

	if (!splash_task)
		return 0;
	ret = input_register_handler(&splash_input_handler);
	handler_registered = !ret;
	if (ret)
		pr_warn("Diamond: splash input registration failed: %d\n", ret);
	ret = sysfs_create_group(kernel_kobj, &splash_group);
	handoff_registered = !ret;
	if (ret)
		pr_warn("Diamond: splash handoff registration failed: %d\n", ret);
	return 0;
}
subsys_initcall_sync(diamond_splash_input_start);

static int splash_loop(void *unused)
{
	u64 start = ktime_get_ns();
	u64 previous = start;
	ktime_t deadline = start;
	u32 initial_phase = phase;
	int fraction = 0;

	set_user_nice(current, -5);
	while (!kthread_should_stop()) {
		u64 before = ktime_get_ns();
		u64 after;
		u32 remainder;
		unsigned long flags;
		int axis;
		u32 frame_tint;
		u32 dt = min_t(u64, div_u64(before - previous, 1000), 100000);

		previous = before;
		spin_lock_irqsave(&controls_lock, flags);
		axis = abs(stick[0]) >= abs(stick[1]) ? stick[0] : stick[1];
        if (!input_claimed && early_keys && early_adc) {
            unsigned pressed = ~readw(early_keys+4);
            unsigned face = pressed & BIT(12) ? 1 : pressed & BIT(11) ? 2 :
                            pressed & BIT(9) ? 3 : pressed & BIT(10) ? 4 : 0;
            if (face) tint=face_tints[face];
            axis=splash_axis_sample((u32)div_u64(before,1000),25);
        }
		frame_tint = tint;
		spin_unlock_irqrestore(&controls_lock, flags);
		WRITE_ONCE(zoom, diamond_zoom(zoom, axis, dt, &fraction));
		div_u64_rem(div_u64(before - start, 1000), 3141593, &remainder);
		WRITE_ONCE(phase, (initial_phase + remainder * 1024U / 3141593U) & 1023);
		if (lk_logo_ms + div_u64(before, NSEC_PER_MSEC) >= 5000)
			diamond_draw(&previous_shape, (__force unsigned int *)scanout, phase, zoom, frame_tint, 6);
		wmb();
		deadline += FRAME_NS;
		after = ktime_get_ns();
		if (deadline <= after)
			deadline += (div_u64(after - deadline, FRAME_NS) + 1) * FRAME_NS;
		set_current_state(TASK_INTERRUPTIBLE);
		if (kthread_should_stop()) {
			__set_current_state(TASK_RUNNING);
			break;
		}
		schedule_hrtimeout(&deadline, HRTIMER_MODE_ABS);
	}
	return 0;
}

static int __init diamond_splash_start(void)
{
	struct device_node *node;
	struct resource res;
	u32 width, height, stride;
	const char *format;
	int err;

	if (!of_machine_is_compatible("j36,j36-ultra"))
		return 0;
	node = of_find_compatible_node(NULL, NULL, "simple-framebuffer");
	if (!node)
		return 0;
	err = of_address_to_resource(node, 0, &res) ||
		of_property_read_u32(node, "width", &width) ||
		of_property_read_u32(node, "height", &height) ||
		of_property_read_u32(node, "stride", &stride) ||
		of_property_read_string(node, "format", &format);
	of_node_put(node);
	if (err || width != WIDTH || height != HEIGHT || stride != WIDTH * 4 ||
	    strcmp(format, "x8r8g8b8") || resource_size(&res) < WIDTH * HEIGHT * 4)
		return 0;
	scanout = ioremap_wc(res.start, WIDTH * HEIGHT * 4);
	if (!scanout)
		return 0;
    if (inherited_input) {
        early_adc=ioremap(0x11001000,128);
        early_keys=ioremap(0x10011000,64);
        if (early_adc && !input_claimed) splash_axes_start((u32)div_u64(ktime_get_ns(),1000));
    }
	splash_task = kthread_run(splash_loop, NULL, "diamond-splash");
	if (!IS_ERR(splash_task)) {
		WRITE_ONCE(poll_power, true);
		schedule_delayed_work(&power_work, 0);
		return 0;
	}
	splash_task = NULL;
	iounmap(scanout);
	scanout = NULL;
	return 0;
}
early_initcall(diamond_splash_start);

static int __init diamond_splash_stop(void)
{
	if (!handoff_registered)
		stop_splash();
	return 0;
}
late_initcall_sync(diamond_splash_stop);
