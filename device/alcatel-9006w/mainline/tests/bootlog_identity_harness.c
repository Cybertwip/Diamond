/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Host fixtures for the production diamond_bootlog_is_emmc/identity functions.
 * test_bootlog.py includes their exact driver source; there is no duplicate
 * implementation of the predicates. No files or device nodes are opened.
 */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#define MMC_BLOCK_MAJOR 179U
#define BLOCK_EXT_MAJOR 259U
#define MAJOR(dev) ((unsigned int)((dev) >> 20))
#define MKDEV(major, minor) (((uint64_t)(major) << 20) | (minor))
#define S_ISBLK(mode) ((mode) == 0060000)
#define DIAMOND_BOOTLOG_PARTNO 23U
#define DIAMOND_BOOTLOG_START_SECTOR 400480ULL
#define DIAMOND_BOOTLOG_PART_SECTORS 65536ULL
#define DIAMOND_BOOTLOG_DISK_SECTORS 15269888ULL
#define DIAMOND_BOOTLOG_PARTUUID "1308a249-5e36-fbcf-c049-a3f6581318bd"

struct device_node {
	const char *compatible;
	bool non_removable;
	uint64_t resource_start;
	int resource_error;
};
struct device {
	struct device *parent;
	struct device_node *of_node;
};
struct resource { uint64_t start; };
struct gendisk {
	unsigned int major, first_minor;
	struct device dev;
};
struct partition_meta_info { const char *volname, *uuid; };
struct block_device {
	uint64_t bd_dev;
	struct gendisk *bd_disk;
	struct partition_meta_info *bd_meta_info;
	struct block_device *whole;
	unsigned int partno, logical_block_size;
	uint64_t start_sector, nr_sectors;
	bool read_only;
};
struct inode { unsigned int i_mode; };
struct file { struct inode inode; struct block_device *bdev; };

static inline uint64_t disk_devt(struct gendisk *disk)
{ return MKDEV(disk->major, disk->first_minor); }
static struct device *disk_to_dev(struct gendisk *disk) { return &disk->dev; }
static bool of_device_is_compatible(struct device_node *node, const char *name)
{ return !strcmp(node->compatible, name); }
static bool of_property_read_bool(struct device_node *node, const char *name)
{ assert(!strcmp(name, "non-removable")); return node->non_removable; }
static int of_address_to_resource(struct device_node *node, int index,
				 struct resource *resource)
{
	assert(index == 0);
	resource->start = node->resource_start;
	return node->resource_error;
}
static struct block_device *file_bdev(struct file *file) { return file->bdev; }
static struct inode *file_inode(struct file *file) { return &file->inode; }
static bool bdev_is_partition(struct block_device *bdev) { return bdev->partno != 0; }
static bool bdev_read_only(struct block_device *bdev) { return bdev->read_only; }
static unsigned int bdev_logical_block_size(struct block_device *bdev)
{ return bdev->logical_block_size; }
static unsigned int bdev_partno(struct block_device *bdev) { return bdev->partno; }
static uint64_t get_start_sect(struct block_device *bdev) { return bdev->start_sector; }
static uint64_t bdev_nr_sectors(struct block_device *bdev) { return bdev->nr_sectors; }
static struct block_device *bdev_whole(struct block_device *bdev) { return bdev->whole; }

#include "bootlog-identity-production.h"

int main(void)
{
	struct device_node node = {
		.compatible = "qcom,msm8916-sdhci", .non_removable = true,
		.resource_start = 0x07824900,
	};
	struct device controller = { .of_node = &node };
	struct device card = { .parent = &controller };
	struct gendisk disk = { .major = MMC_BLOCK_MAJOR, .dev.parent = &card };
	struct partition_meta_info meta = {
		.volname = "boot", .uuid = DIAMOND_BOOTLOG_PARTUUID,
	};
	struct block_device whole = { .bd_disk = &disk, .nr_sectors = DIAMOND_BOOTLOG_DISK_SECTORS };
	struct block_device part = {
		.bd_dev = MKDEV(BLOCK_EXT_MAJOR, 17), .bd_disk = &disk,
		.bd_meta_info = &meta, .whole = &whole,
		.partno = DIAMOND_BOOTLOG_PARTNO, .logical_block_size = 512,
		.start_sector = DIAMOND_BOOTLOG_START_SECTOR,
		.nr_sectors = DIAMOND_BOOTLOG_PART_SECTORS,
	};
	struct file file = { .inode.i_mode = 0060000, .bdev = &part };

	/* Real r17 configuration uses MMC minors=8, so BOOT #23 is major 259. */
	assert(diamond_bootlog_identity(&file));
	part.bd_dev = MKDEV(MMC_BLOCK_MAJOR, 23);
	assert(diamond_bootlog_identity(&file));
	part.bd_dev = MKDEV(BLOCK_EXT_MAJOR, 17);

	disk.major = 8; /* A non-MMC parent must not inherit child classification. */
	assert(!diamond_bootlog_identity(&file));
	part.bd_dev = MKDEV(MMC_BLOCK_MAJOR, 23);
	assert(!diamond_bootlog_identity(&file));
	part.bd_dev = MKDEV(BLOCK_EXT_MAJOR, 17);
	disk.major = MMC_BLOCK_MAJOR;
	node.resource_start = 0x07864900; /* SDCC2/removable slot. */
	assert(!diamond_bootlog_identity(&file));
	node.resource_start = 0x07824900;
	node.non_removable = false;
	assert(!diamond_bootlog_identity(&file));
	node.non_removable = true;
	node.compatible = "other,sdhci";
	assert(!diamond_bootlog_identity(&file));
	node.compatible = "qcom,msm8916-sdhci";
	node.resource_error = -1;
	assert(!diamond_bootlog_identity(&file));
	node.resource_error = 0;
	file.inode.i_mode = 0100000;
	assert(!diamond_bootlog_identity(&file));
	file.inode.i_mode = 0060000;
	part.partno = 0;
	assert(!diamond_bootlog_identity(&file));
	part.partno = DIAMOND_BOOTLOG_PARTNO + 1;
	assert(!diamond_bootlog_identity(&file));
	part.partno = DIAMOND_BOOTLOG_PARTNO;
	part.read_only = true;
	assert(!diamond_bootlog_identity(&file));
	part.read_only = false;
	part.logical_block_size = 4096;
	assert(!diamond_bootlog_identity(&file));
	part.logical_block_size = 512;
	part.start_sector++;
	assert(!diamond_bootlog_identity(&file));
	part.start_sector--;
	part.nr_sectors++;
	assert(!diamond_bootlog_identity(&file));
	part.nr_sectors--;
	whole.nr_sectors++;
	assert(!diamond_bootlog_identity(&file));
	whole.nr_sectors--;
	meta.uuid = "00000000-0000-0000-0000-000000000000";
	assert(!diamond_bootlog_identity(&file));
	meta.uuid = DIAMOND_BOOTLOG_PARTUUID;
	meta.volname = "recovery";
	assert(!diamond_bootlog_identity(&file));
	meta.volname = "boot";
	part.bd_meta_info = NULL;
	assert(!diamond_bootlog_identity(&file));
	part.bd_meta_info = &meta;
	assert(diamond_bootlog_identity(&file));
	puts("extended and legacy MMC BOOT accepted; 17 identity mismatches rejected");
	return 0;
}
