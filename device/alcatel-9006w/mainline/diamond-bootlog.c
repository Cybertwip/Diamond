// SPDX-License-Identifier: GPL-2.0-only
/*
 * Alcatel 9006W diagnostic console persistence, using upstream pstore/zone.
 * The generated profile is derived from the validated original GPT capture.
 * Only the reserved BOOT tail is writable. No path/address module parameters,
 * direct MMIO, panic eMMC I/O, partition changes, or automatic reset are used.
 */
#define pr_fmt(fmt) "diamond_bootlog: " fmt

#include <linux/blkdev.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/file.h>
#include <linux/fs.h>
#include <linux/init.h>
#include <linux/interrupt.h>
#include <linux/major.h>
#include <linux/module.h>
#include <linux/mount.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/panic.h>
#include <linux/preempt.h>
#include <linux/pstore_zone.h>
#include <linux/slab.h>
#include <linux/workqueue.h>

#include "diamond-bootlog-profile.h"
#include "diamond-bootlog-validate.h"

#define DIAMOND_BOOTLOG_ATTEMPTS 120

static char boot_id[33];
static unsigned int boot_id_seen;
static bool boot_id_enabled;
static bool ignore_old_header;
static unsigned int attach_attempts;
static struct file *boot_file;
static struct vfsmount *pstore_mount;
static DEFINE_MUTEX(boot_io_lock);

static int __init diamond_bootlog_id_setup(char *value)
{
	boot_id_seen++;
	boot_id_enabled = boot_id_seen == 1 && value &&
			  diamond_bootlog_valid_id(value);
	if (boot_id_enabled)
		memcpy(boot_id, value, sizeof(boot_id));
	return 1;
}
__setup("diamond.bootlog_id=", diamond_bootlog_id_setup);

static bool diamond_bootlog_can_io(void)
{
	return !in_interrupt() && !irqs_disabled() && !in_atomic() &&
	       !oops_in_progress && !panic_in_progress() &&
	       system_state <= SYSTEM_RUNNING;
}

static ssize_t diamond_bootlog_read(char *buf, size_t bytes, loff_t offset)
{
	loff_t pos;
	ssize_t ret;

	if (!diamond_bootlog_bounds(offset, bytes))
		return -ERANGE;
	if (!diamond_bootlog_can_io() || !mutex_trylock(&boot_io_lock))
		return -EBUSY;
	if (!boot_file) {
		ret = -ENODEV;
		goto out;
	}
	pos = DIAMOND_BOOTLOG_TAIL_OFFSET + offset;
	ret = kernel_read(boot_file, buf, bytes, &pos);
	/* Do not let a corrupt old cursor prevent this boot's console recovery. */
	if (ret == bytes && ignore_old_header && offset == 0 && bytes >= 12) {
		memset(buf, 0, 12);
		ignore_old_header = false;
	}
out:
	mutex_unlock(&boot_io_lock);
	return ret;
}

static ssize_t diamond_bootlog_write(const char *buf, size_t bytes, loff_t offset)
{
	loff_t pos;
	ssize_t ret;

	if (!diamond_bootlog_bounds(offset, bytes))
		return -ERANGE;
	/* -EBUSY requests pstore/zone's ordinary-context deferred flush. */
	if (!diamond_bootlog_can_io() || !mutex_trylock(&boot_io_lock))
		return -EBUSY;
	if (!boot_file || !boot_id_enabled) {
		ret = -ENODEV;
		goto out;
	}
	pos = DIAMOND_BOOTLOG_TAIL_OFFSET + offset;
	ret = kernel_write(boot_file, buf, bytes, &pos);
out:
	mutex_unlock(&boot_io_lock);
	return ret;
}

static struct pstore_zone_info boot_zone = {
	.owner = THIS_MODULE,
	.name = "diamond_bootlog",
	.total_size = DIAMOND_BOOTLOG_TAIL_SIZE,
	.console_size = DIAMOND_BOOTLOG_TAIL_SIZE,
	/* kmsg, pmsg, ftrace, erase and panic_write deliberately remain zero. */
	.read = diamond_bootlog_read,
	.write = diamond_bootlog_write,
};

struct diamond_bootlog_match {
	dev_t dev;
	unsigned int count;
};

static int diamond_bootlog_find(struct device *dev, void *data)
{
	struct diamond_bootlog_match *match = data;
	struct block_device *bdev = dev_to_bdev(dev);

	if (bdev->bd_meta_info &&
	    !strcasecmp(bdev->bd_meta_info->uuid, DIAMOND_BOOTLOG_PARTUUID)) {
		match->dev = dev->devt;
		match->count++;
	}
	return match->count > 1 ? -ENOTUNIQ : 0;
}

static bool diamond_bootlog_is_emmc(struct block_device *bdev)
{
	struct device *dev;
	struct resource resource;

	/*
	 * Partitions beyond disk->minors use BLOCK_EXT_MAJOR, even on MMC.
	 * Identify the parent disk: this board's BOOT is partition 23 while
	 * CONFIG_MMC_BLOCK_MINORS is 8. The partition UUID and geometry are
	 * checked separately below; the extended major is not a media type.
	 */
	if (MAJOR(disk_devt(bdev->bd_disk)) != MMC_BLOCK_MAJOR)
		return false;
	/* The captured board wires eMMC to SDCC1; never select the SD slot. */
	for (dev = disk_to_dev(bdev->bd_disk); dev; dev = dev->parent)
		if (dev->of_node &&
		    of_device_is_compatible(dev->of_node, "qcom,msm8916-sdhci") &&
		    of_property_read_bool(dev->of_node, "non-removable") &&
		    !of_address_to_resource(dev->of_node, 0, &resource) &&
		    resource.start == 0x07824900)
			return true;
	return false;
}

static bool diamond_bootlog_identity(struct file *file)
{
	struct block_device *bdev = file_bdev(file);

	return S_ISBLK(file_inode(file)->i_mode) && bdev_is_partition(bdev) &&
	       diamond_bootlog_is_emmc(bdev) && !bdev_read_only(bdev) &&
	       bdev_logical_block_size(bdev) == 512 &&
	       bdev_partno(bdev) == DIAMOND_BOOTLOG_PARTNO &&
	       get_start_sect(bdev) == DIAMOND_BOOTLOG_START_SECTOR &&
	       bdev_nr_sectors(bdev) == DIAMOND_BOOTLOG_PART_SECTORS &&
	       bdev_nr_sectors(bdev_whole(bdev)) == DIAMOND_BOOTLOG_DISK_SECTORS &&
	       bdev->bd_meta_info &&
	       !strcmp(bdev->bd_meta_info->volname, "boot") &&
	       !strcasecmp(bdev->bd_meta_info->uuid, DIAMOND_BOOTLOG_PARTUUID);
}

static int diamond_bootlog_attach(void)
{
	struct diamond_bootlog_match match = { };
	struct file_system_type *fs;
	struct file *file;
	u8 *header;
	u8 zone_header[12];
	loff_t pos;
	ssize_t count;
	int ret;

	ret = class_for_each_device(&block_class, NULL, &match,
				    diamond_bootlog_find);
	if (ret)
		return ret;
	if (match.count != 1)
		return -ENODEV;
	file = bdev_file_open_by_dev(match.dev,
		BLK_OPEN_READ | BLK_OPEN_WRITE | BLK_OPEN_EXCL |
		BLK_OPEN_RESTRICT_WRITES, &boot_zone, NULL);
	if (IS_ERR(file))
		return PTR_ERR(file);
	ret = -EINVAL;
	if (!diamond_bootlog_identity(file))
		goto close;
	file->f_flags |= O_DSYNC;
	/* init_sync_kiocb consumes this cache, not f_flags, on Linux 6.12. */
	file->f_iocb_flags = iocb_flags(file);
	header = kmalloc(1632, GFP_KERNEL);
	if (!header) {
		ret = -ENOMEM;
		goto close;
	}
	pos = 0;
	count = kernel_read(file, header, 1632, &pos);
	if (count != 1632 || !diamond_bootlog_header_valid(header, 1632) ||
	    !diamond_bootlog_header_id(header, 1632, boot_id)) {
		kfree(header);
		ret = count < 0 ? count : -EINVAL;
		goto close;
	}
	kfree(header);
	pos = DIAMOND_BOOTLOG_TAIL_OFFSET;
	count = kernel_read(file, zone_header, sizeof(zone_header), &pos);
	if (count != sizeof(zone_header)) {
		ret = count < 0 ? count : -EIO;
		goto close;
	}
	ignore_old_header = !diamond_bootlog_zone_header_valid(zone_header);
	/*
	 * Zone recovery runs when pstore reads its records. Mount privately
	 * before registration, so recovery and persistence do not require PID 1.
	 * The mount and exclusive BOOT handle remain owned for this boot.
	 */
	fs = get_fs_type("pstore");
	if (!fs) {
		ret = -EAGAIN;
		goto close;
	}
	pstore_mount = kern_mount(fs);
	put_filesystem(fs);
	if (IS_ERR(pstore_mount)) {
		ret = PTR_ERR(pstore_mount);
		pstore_mount = NULL;
		goto close;
	}
	boot_file = file;
	ret = register_pstore_zone(&boot_zone);
	if (ret) {
		boot_file = NULL;
		kern_unmount(pstore_mount);
		pstore_mount = NULL;
		goto close;
	}
	pr_info("DIAMOND_BOOTLOG_ACTIVE id=%s\n", boot_id);
	pr_info("BOOT tail console attached; normal-context writes only, no panic guarantee\n");
	return 0;
close:
	fput(file);
	return ret;
}

static void diamond_bootlog_work(struct work_struct *work);
static DECLARE_DELAYED_WORK(bootlog_work, diamond_bootlog_work);

static void diamond_bootlog_work(struct work_struct *work)
{
	int ret;

	attach_attempts++;
	ret = diamond_bootlog_attach();
	if (!ret)
		return;
	if ((ret == -ENODEV || ret == -ENXIO || ret == -EAGAIN) &&
	    attach_attempts < DIAMOND_BOOTLOG_ATTEMPTS) {
		schedule_delayed_work(&bootlog_work, HZ);
		return;
	}
	pr_warn("persistent console unavailable after %u attempts: %d\n",
		attach_attempts, ret);
}

static int __init diamond_bootlog_init(void)
{
	if (!of_machine_is_compatible("alcatel,9006w"))
		return 0;
	if (!boot_id_enabled) {
		pr_info("persistent console disabled: no unique valid bootlog ID\n");
		return 0;
	}
	/* Never wait for eMMC in the initcall thread. */
	schedule_delayed_work(&bootlog_work, 0);
	return 0;
}
fs_initcall_sync(diamond_bootlog_init);

MODULE_DESCRIPTION("Bounded Alcatel 9006W BOOT-tail pstore console");
MODULE_LICENSE("GPL");
