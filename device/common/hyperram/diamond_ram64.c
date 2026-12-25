// SPDX-License-Identifier: GPL-2.0-or-later
// Diamond RAM64 for Linux. A sparse, page-addressed swap disk, independent of
// zram. Immutable objects can be shared until the last slot or reader drops.
#include <linux/bio.h>
#include <linux/blkdev.h>
#include <linux/hashtable.h>
#include <linux/highmem.h>
#include <linux/miscdevice.h>
#include <linux/uaccess.h>
#include <linux/module.h>
#include <linux/refcount.h>
#include <linux/slab.h>
#include <linux/swap.h>
#include <linux/xarray.h>
#include <linux/zsmalloc.h>
#include "ram64_codec.h"

#define RAM64_NAME "diamond-ram64"
#define RAM64_FACTOR 16ULL
#define RAM64_GFP (GFP_NOIO | __GFP_NORETRY | __GFP_NOWARN)

struct ram64_object {
	struct hlist_node link;
	refcount_t refs;
	unsigned long handle;
	u32 hash;
	u32 bytes;
};

static struct gendisk *disk;
static struct zs_pool *pool;
static unsigned long physical_pages;
static u64 logical_pages;
static DEFINE_XARRAY(slots);
static DEFINE_HASHTABLE(objects, 14);
static DEFINE_SPINLOCK(objects_lock);
static atomic_long_t unique, mapped, refused;

// Same single-writer model as the firmware. Reserve the codec workspace at
// build time so a swap-out never needs to allocate scratch under pressure.
static DEFINE_MUTEX(writer);
static u16 history[RAM64_HISTORY];
static u32 encoded[PAGE_SIZE / sizeof(u32)];

static u32 fingerprint(const u32 *page)
{
	u32 hash = 2166136261U;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(encoded); i++)
		hash = (hash ^ page[i]) * 16777619U;
	return hash ^ (hash >> 16);
}

static void release_object(struct ram64_object *obj)
{
	if (!obj || !refcount_dec_and_lock(&obj->refs, &objects_lock))
		return;
	hash_del(&obj->link);
	atomic_long_dec(&unique);
	spin_unlock(&objects_lock);
	zs_free(pool, obj->handle);
	kfree(obj);
}

// The encoding is deterministic. Compare the entire encoded or raw payload
// before sharing. A fingerprint collision alone can never alias two pages.
static struct ram64_object *retain_object(u32 hash, size_t bytes)
{
	struct ram64_object *obj;
	void *data;

	spin_lock(&objects_lock);
	hash_for_each_possible(objects, obj, link, hash) {
		bool equal;

		if (obj->hash != hash || obj->bytes != bytes)
			continue;
		data = zs_map_object(pool, obj->handle, ZS_MM_RO);
		equal = !memcmp(data, encoded, bytes);
		zs_unmap_object(pool, obj->handle);
		if (equal) {
			refcount_inc(&obj->refs);
			spin_unlock(&objects_lock);
			return obj;
		}
	}
	spin_unlock(&objects_lock);

	obj = kmalloc(sizeof(*obj), RAM64_GFP);
	if (!obj)
		return NULL;
	obj->handle = zs_malloc(pool, bytes, RAM64_GFP | __GFP_HIGHMEM | __GFP_MOVABLE);
	if (!obj->handle || IS_ERR_VALUE(obj->handle)) {
		kfree(obj);
		return NULL;
	}
	// Keep the existing Diamond physical backing limit, even for raw pages.
	// Charge actual allocated pages, including fragmentation, before commit.
	if (zs_get_total_pages(pool) > physical_pages / 4) {
		zs_free(pool, obj->handle);
		kfree(obj);
		return NULL;
	}
	data = zs_map_object(pool, obj->handle, ZS_MM_WO);
	memcpy(data, encoded, bytes);
	zs_unmap_object(pool, obj->handle);
	obj->hash = hash;
	obj->bytes = bytes;
	refcount_set(&obj->refs, 1);
	spin_lock(&objects_lock);
	hash_add(objects, &obj->link, hash);
	atomic_long_inc(&unique);
	spin_unlock(&objects_lock);
	return obj;
}

// Charge cache references individually, even if they deduplicate with swap.
// Cover sparse xarray paths as well as payloads to bound metadata overhead.
static u64 cache_bytes;
static u64 cache_charge(size_t bytes)
{
	return bytes + sizeof(struct ram64_object) + sizeof(struct xa_node) *
		DIV_ROUND_UP(BITS_PER_LONG, XA_CHUNK_SHIFT);
}

static void ram64_trim(struct xarray *map, unsigned long index, atomic_long_t *counter)
{
	struct ram64_object *obj = xa_erase(map, index);

	if (obj) {
		if (counter)
			cache_bytes -= cache_charge(obj->bytes);
		atomic_long_dec(counter ?: &mapped);
		release_object(obj);
	}
}

static int ram64_store(struct xarray *map, unsigned long index, struct page *page,
		       atomic_long_t *counter)
{
	struct ram64_object *obj, *old;
	const u32 *src;
	size_t bytes;
	u64 charge = 0;
	u32 hash;
	int error = 0;

	mutex_lock(&writer);
	src = kmap_local_page(page);
	if (!memchr_inv(src, 0, PAGE_SIZE)) {
		kunmap_local(src);
		ram64_trim(map, index, counter);
		goto done;
	}
	hash = fingerprint(src);
	bytes = ram64_encode(src, PAGE_SIZE, encoded, history);
	if (bytes == PAGE_SIZE)
		memcpy(encoded, src, bytes);
	kunmap_local(src);

	if (counter) {
		old = xa_load(map, index);
		charge = cache_bytes + cache_charge(bytes) - (old ? cache_charge(old->bytes) : 0);
		if (charge > (u64)(physical_pages / 16) << PAGE_SHIFT) {
			error = -ENOSPC;
			goto done;
		}
	}
	obj = retain_object(hash, bytes);
	if (!obj) {
		error = -ENOMEM;
		goto done;
	}
	// Publish only a complete replacement. A failed allocation leaves the
	// previous mapping, and all other references to it, intact.
	old = xa_store(map, index, obj, RAM64_GFP);
	if (xa_is_err(old)) {
		error = xa_err(old);
		release_object(obj);
	} else if (old) {
		release_object(old);
	} else {
		atomic_long_inc(counter ?: &mapped);
	}
	if (!error && counter)
		cache_bytes = charge;
done:
	if (error)
		atomic_long_inc(&refused);
	mutex_unlock(&writer);
	return error;
}

static int ram64_load(struct xarray *map, unsigned long index, struct page *page)
{
	struct ram64_object *obj;
	const void *data;
	u32 *dst;
	int error = 0;

	xa_lock(map);
	obj = xa_load(map, index);
	if (obj)
		refcount_inc(&obj->refs);
	xa_unlock(map);
	if (!obj) {
		clear_highpage(page);
	} else {
		dst = kmap_local_page(page);
		data = zs_map_object(pool, obj->handle, ZS_MM_RO);
		if (obj->bytes == PAGE_SIZE)
			memcpy(dst, data, PAGE_SIZE);
		else
			error = ram64_decode(data, obj->bytes, dst, PAGE_SIZE);
		zs_unmap_object(pool, obj->handle);
		if (!error && fingerprint(dst) != obj->hash)
			error = -EIO;
		kunmap_local(dst);
		release_object(obj);
	}
	flush_dcache_page(page);
	return error;
}

static void ram64_submit(struct bio *bio)
{
	struct bvec_iter iter;
	struct bio_vec bv;
	sector_t sector = bio->bi_iter.bi_sector;
	unsigned long index = sector >> PAGE_SECTORS_SHIFT;
	unsigned int count = bio->bi_iter.bi_size >> PAGE_SHIFT;

	if ((sector & (PAGE_SECTORS - 1)) || (bio->bi_iter.bi_size & ~PAGE_MASK) ||
	    index >= logical_pages || count > logical_pages - index)
		goto fail;
	switch (bio_op(bio)) {
	case REQ_OP_DISCARD:
	case REQ_OP_WRITE_ZEROES:
		while (count--)
			ram64_trim(&slots, index++, NULL);
		break;
	case REQ_OP_READ:
	case REQ_OP_WRITE:
		bio_for_each_segment(bv, bio, iter) {
			if (bv.bv_offset || bv.bv_len != PAGE_SIZE)
				goto fail;
			if (bio_op(bio) == REQ_OP_READ ?
			    ram64_load(&slots, index, bv.bv_page) :
			    ram64_store(&slots, index, bv.bv_page, NULL))
				goto fail;
			index++;
		}
		break;
	default:
		goto fail;
	}
	bio_endio(bio);
	return;
fail:
	bio_io_error(bio);
}

static void ram64_free_slot(struct block_device *bdev, unsigned long index)
{
	ram64_trim(&slots, index, NULL);
}

static const struct block_device_operations ram64_ops = {
	.owner = THIS_MODULE,
	.submit_bio = ram64_submit,
	.swap_slot_free_notify = ram64_free_slot,
};

static ssize_t physical_bytes_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%llu\n", (u64)physical_pages << PAGE_SHIFT);
}
static DEVICE_ATTR_RO(physical_bytes);

static ssize_t hyperram_bytes_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%llu\n", logical_pages << PAGE_SHIFT);
}
static DEVICE_ATTR_RO(hyperram_bytes);

static ssize_t ram64_stats_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "mapped=%ld unique=%ld stored_bytes=%llu refused=%ld\n",
			  atomic_long_read(&mapped), atomic_long_read(&unique),
			  (u64)zs_get_total_pages(pool) << PAGE_SHIFT, atomic_long_read(&refused));
}
static DEVICE_ATTR_RO(ram64_stats);

// CPU64 and VRAM64 hold private, CPU-addressable pages. GPU owners must
// synchronize and stage a resource before writing it here. Never access a
// device address, coherent DMA mapping or hardware cache tag from this driver.
struct hyper64_cache {
	struct xarray pages;
	atomic_long_t *counter;
};

static atomic_long_t cpu_pages, vram_pages;
static struct miscdevice cpu64;

static int cache_open(struct inode *inode, struct file *file)
{
	const struct miscdevice *dev = file->private_data;
	struct hyper64_cache *cache = kzalloc(sizeof(*cache), GFP_KERNEL);

	if (!cache)
		return -ENOMEM;
	xa_init(&cache->pages);
	cache->counter = dev == &cpu64 ? &cpu_pages : &vram_pages;
	file->private_data = cache;
	return 0;
}

static loff_t cache_seek(struct file *file, loff_t offset, int whence)
{
	return fixed_size_llseek(file, offset, whence, logical_pages << PAGE_SHIFT);
}

static bool cache_valid(loff_t pos, size_t bytes)
{
	return pos >= 0 && IS_ALIGNED(pos, PAGE_SIZE) && bytes == PAGE_SIZE &&
	       (pos >> PAGE_SHIFT) < logical_pages;
}

static ssize_t cache_read(struct file *file, char __user *dst, size_t bytes, loff_t *pos)
{
	struct hyper64_cache *cache = file->private_data;
	struct page *page;
	int error;

	if (!cache_valid(*pos, bytes))
		return -EINVAL;
	page = alloc_page(GFP_KERNEL);
	if (!page)
		return -ENOMEM;
	error = ram64_load(&cache->pages, *pos >> PAGE_SHIFT, page);
	if (!error && copy_to_user(dst, page_address(page), PAGE_SIZE))
		error = -EFAULT;
	__free_page(page);
	if (error)
		return error;
	*pos += PAGE_SIZE;
	return PAGE_SIZE;
}

static ssize_t cache_write(struct file *file, const char __user *src, size_t bytes, loff_t *pos)
{
	struct hyper64_cache *cache = file->private_data;
	struct page *page;
	int error;

	if (!cache_valid(*pos, bytes))
		return -EINVAL;
	page = alloc_page(GFP_KERNEL);
	if (!page)
		return -ENOMEM;
	// A user page fault may itself swap. Copy before taking the codec lock.
	if (copy_from_user(page_address(page), src, PAGE_SIZE))
		error = -EFAULT;
	else
		error = ram64_store(&cache->pages, *pos >> PAGE_SHIFT, page, cache->counter);
	__free_page(page);
	if (error)
		return error;
	*pos += PAGE_SIZE;
	return PAGE_SIZE;
}

static int cache_release(struct inode *inode, struct file *file)
{
	struct hyper64_cache *cache = file->private_data;
	unsigned long index;
	struct ram64_object *obj;

	xa_for_each(&cache->pages, index, obj) {
		mutex_lock(&writer);
		ram64_trim(&cache->pages, index, cache->counter);
		mutex_unlock(&writer);
		cond_resched();
	}
	xa_destroy(&cache->pages);
	kfree(cache);
	return 0;
}

static const struct file_operations cache_ops = {
	.owner = THIS_MODULE,
	.open = cache_open,
	.llseek = cache_seek,
	.read = cache_read,
	.write = cache_write,
	.release = cache_release,
};

static struct miscdevice cpu64 = {
	.minor = MISC_DYNAMIC_MINOR, .name = "hyper64-cpu", .fops = &cache_ops, .mode = 0600,
};
static struct miscdevice vram64 = {
	.minor = MISC_DYNAMIC_MINOR, .name = "hyper64-vram", .fops = &cache_ops, .mode = 0600,
};

static ssize_t hyper64_stats_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u64 bytes;

	mutex_lock(&writer);
	bytes = cache_bytes;
	mutex_unlock(&writer);
	return sysfs_emit(buf, "cpu64_pages=%ld vram64_pages=%ld charged_bytes=%llu limit_bytes=%llu\n",
			  atomic_long_read(&cpu_pages), atomic_long_read(&vram_pages),
			  bytes, (u64)(physical_pages / 16) << PAGE_SHIFT);
}
static DEVICE_ATTR_RO(hyper64_stats);

static struct attribute *ram64_attrs[] = {
	&dev_attr_hyper64_stats.attr,
	&dev_attr_physical_bytes.attr,
	&dev_attr_hyperram_bytes.attr,
	&dev_attr_ram64_stats.attr,
	NULL,
};
ATTRIBUTE_GROUPS(ram64);

// Only this newly created volatile disk gets a swap header. Userspace never
// has to format a path or trust a device name to do so.
static int __init ram64_format(void)
{
	struct page *page = alloc_page(GFP_KERNEL | __GFP_ZERO);
	union swap_header *hdr;
	int error;

	if (!page)
		return -ENOMEM;
	hdr = page_address(page);
	hdr->info.version = 1;
	hdr->info.last_page = logical_pages - 1;
	memcpy(hdr->magic.magic, "SWAPSPACE2", 10);
	error = ram64_store(&slots, 0, page, NULL);
	__free_page(page);
	return error;
}

static void ram64_destroy(void)
{
	unsigned long index;
	struct ram64_object *obj;

	xa_for_each(&slots, index, obj)
		ram64_trim(&slots, index, NULL);
	xa_destroy(&slots);
	zs_destroy_pool(pool);
}

static bool caches_online;

static int __init ram64_init(void)
{
	struct queue_limits limits = {
		.logical_block_size = PAGE_SIZE,
		.physical_block_size = PAGE_SIZE,
		.io_min = PAGE_SIZE,
		.features = BLK_FEAT_SYNCHRONOUS | BLK_FEAT_STABLE_WRITES,
		.discard_granularity = PAGE_SIZE,
		.max_hw_discard_sectors = 1024 * PAGE_SECTORS,
		.max_write_zeroes_sectors = 1024 * PAGE_SECTORS,
	};
	int error;

	BUILD_BUG_ON(PAGE_SIZE / sizeof(u32) > RAM64_MAX_WORDS);
	physical_pages = totalram_pages();
	logical_pages = RAM64_FACTOR * physical_pages;
	if (logical_pages < 2 || logical_pages - 1 > U32_MAX)
		return -EOVERFLOW;
	pool = zs_create_pool(RAM64_NAME);
	if (IS_ERR_OR_NULL(pool))
		return pool ? PTR_ERR(pool) : -ENOMEM;
	error = ram64_format();
	if (error)
		goto destroy;

	disk = blk_alloc_disk(&limits, NUMA_NO_NODE);
	if (IS_ERR(disk)) {
		error = PTR_ERR(disk);
		goto destroy;
	}
	disk->flags |= GENHD_FL_NO_PART;
	disk->fops = &ram64_ops;
	strscpy(disk->disk_name, RAM64_NAME, DISK_NAME_LEN);
	set_capacity(disk, logical_pages << PAGE_SECTORS_SHIFT);
	error = device_add_disk(NULL, disk, ram64_groups);
	if (error)
		goto put;
	// Never lose swap if a cache endpoint cannot be registered.
	error = misc_register(&cpu64);
	if (!error) {
		error = misc_register(&vram64);
		if (error)
			misc_deregister(&cpu64);
	}
	if (error)
		pr_warn("Hyper64: CPU64/VRAM64 unavailable (%d)\n", error);
	else
		caches_online = true;
	return 0;
put:
	put_disk(disk);
destroy:
	ram64_destroy();
	return error;
}

static void __exit ram64_exit(void)
{
	if (caches_online) {
		misc_deregister(&vram64);
		misc_deregister(&cpu64);
	}
	del_gendisk(disk);
	put_disk(disk);
	ram64_destroy();
}
// zsmalloc and the block layer must be initialized before formatting slot 0.
late_initcall(ram64_init);
module_exit(ram64_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Diamond Hyper64 compressed RAM64 swap and CPU64/VRAM64 caches");
