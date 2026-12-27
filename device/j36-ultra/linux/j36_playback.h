/* SPDX-License-Identifier: GPL-2.0-only */
/* Read-only playback monitor for the paired Stream services. No microphone,
 * ALSA capture device, file-backed recording or dependency on a reader. */
#ifndef J36_PLAYBACK_H
#define J36_PLAYBACK_H
#include <linux/fs.h>
#include <linux/miscdevice.h>
#include <linux/slab.h>
#include <linux/uaccess.h>

#define J36_MONITOR_BYTES 32768
static DEFINE_SPINLOCK(j36_monitor_lock);
static atomic_t j36_listeners = ATOMIC_INIT(0);
static u8 j36_playback[J36_MONITOR_BYTES];
static u64 j36_written, j36_rate_start;
static unsigned int j36_rate;

struct j36_reader {
	struct mutex lock;
	u64 next;
	__le32 rate;
	u8 pcm[J36_MONITOR_BYTES];
};

/* Called under the PCM stream lock as ALSA consumes the playback ring, before
 * the returned frames can be reused by an mmap or writei producer. */
static void j36_monitor_audio(const u8 *ring, unsigned int size, unsigned int start,
			      unsigned int end, unsigned int rate)
{
	unsigned int bytes, part, dst;
	unsigned long flags;

	if (likely(!atomic_read(&j36_listeners)) || start == end || !ring ||
	    start >= size || end >= size || ((start | end | size) & 3))
		return;
	bytes = end > start ? end - start : size - start + end;
	if (bytes > J36_MONITOR_BYTES) {
		start = (start + bytes - J36_MONITOR_BYTES) % size;
		bytes = J36_MONITOR_BYTES;
	}
	spin_lock_irqsave(&j36_monitor_lock, flags);
	if (rate != j36_rate) {
		j36_rate = rate;
		j36_rate_start = j36_written;
	}
	while (bytes) {
		dst = j36_written & (J36_MONITOR_BYTES - 1);
		part = min3(bytes, size - start, (unsigned int)J36_MONITOR_BYTES - dst);
		memcpy(j36_playback + dst, ring + start, part);
		bytes -= part;
		j36_written += part;
		start += part;
		if (start == size)
			start = 0;
	}
	spin_unlock_irqrestore(&j36_monitor_lock, flags);
}

static int j36_monitor_open(struct inode *inode, struct file *file)
{
	struct j36_reader *r;
	unsigned long flags;

	if (file->f_mode & FMODE_WRITE)
		return -EPERM;
	r = kvzalloc(sizeof(*r), GFP_KERNEL);
	if (!r)
		return -ENOMEM;
	mutex_init(&r->lock);
	file->private_data = r;
	spin_lock_irqsave(&j36_monitor_lock, flags);
	r->next = j36_written;
	atomic_inc(&j36_listeners);
	spin_unlock_irqrestore(&j36_monitor_lock, flags);
	return nonseekable_open(inode, file);
}

static int j36_monitor_release(struct inode *inode, struct file *file)
{
	atomic_dec(&j36_listeners);
	kvfree(file->private_data);
	return 0;
}

static ssize_t j36_monitor_read(struct file *file, char __user *out, size_t size, loff_t *pos)
{
	struct j36_reader *r = file->private_data;
	unsigned long flags;
	unsigned int start, bytes, first;
	ssize_t result = -EAGAIN;

	if (size < 8)
		return -EINVAL;
	mutex_lock(&r->lock);
	spin_lock_irqsave(&j36_monitor_lock, flags);
	r->next = max(r->next, j36_rate_start);
	bytes = min_t(u64, j36_written - r->next, J36_MONITOR_BYTES);
	r->next = j36_written - bytes;
	bytes = min_t(size_t, size - 4, bytes) & ~3u;
	start = r->next & (J36_MONITOR_BYTES - 1);
	first = min(bytes, (unsigned int)J36_MONITOR_BYTES - start);
	r->rate = cpu_to_le32(j36_rate);
	memcpy(r->pcm, j36_playback + start, first);
	memcpy(r->pcm + first, j36_playback, bytes - first);
	spin_unlock_irqrestore(&j36_monitor_lock, flags);
	if (bytes) {
		if (copy_to_user(out, &r->rate, 4) || copy_to_user(out + 4, r->pcm, bytes))
			result = -EFAULT;
		else {
			r->next += bytes;
			result = bytes + 4;
		}
	}
	mutex_unlock(&r->lock);
	return result;
}

static const struct file_operations j36_monitor_ops = {
	.owner = THIS_MODULE,
	.open = j36_monitor_open,
	.read = j36_monitor_read,
	.release = j36_monitor_release,
};

static struct miscdevice j36_monitor = {
	.minor = MISC_DYNAMIC_MINOR,
	.name = "diamond-playback",
	.mode = 0400,
	.fops = &j36_monitor_ops,
};

static void j36_monitor_remove(void *data)
{
	misc_deregister(data);
}
#endif
