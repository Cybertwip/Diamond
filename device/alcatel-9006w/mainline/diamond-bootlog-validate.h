/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef DIAMOND_BOOTLOG_VALIDATE_H
#define DIAMOND_BOOTLOG_VALIDATE_H

#ifdef __KERNEL__
#include <linux/types.h>
#include <linux/string.h>
#else
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#endif

/* These helpers are shared with the host C harness; no device access here. */
static inline u32 diamond_bootlog_le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) |
	       ((u32)p[3] << 24);
}

static inline bool diamond_bootlog_valid_id(const char *id)
{
	unsigned int i;
	bool nonzero = false;

	for (i = 0; i < 32; i++) {
		if (!((id[i] >= '0' && id[i] <= '9') ||
		      (id[i] >= 'a' && id[i] <= 'f')))
			return false;
		nonzero |= id[i] != '0';
	}
	return id[32] == '\0' && nonzero;
}

static inline bool diamond_bootlog_bounds(long long offset, size_t bytes)
{
	return offset >= 0 && bytes <= DIAMOND_BOOTLOG_TAIL_SIZE &&
	       (u64)offset <= DIAMOND_BOOTLOG_TAIL_SIZE - bytes;
}

static inline u64 diamond_bootlog_align(u32 size, u32 page)
{
	return ((u64)size + page - 1) & ~((u64)page - 1);
}

static inline bool diamond_bootlog_header_valid(const u8 *header, size_t size)
{
	u32 kernel, ramdisk, dt, page;
	u64 end;

	if (size < 1632 || memcmp(header, "ANDROID!", 8))
		return false;
	kernel = diamond_bootlog_le32(header + 8);
	ramdisk = diamond_bootlog_le32(header + 16);
	page = diamond_bootlog_le32(header + 36);
	dt = diamond_bootlog_le32(header + 40);
	if (!kernel || !ramdisk || page != DIAMOND_BOOTLOG_BOOT_PAGE_SIZE ||
	    diamond_bootlog_le32(header + 24) ||
	    diamond_bootlog_le32(header + 44) || dt <= 4 ||
	    !diamond_bootlog_le32(header + 12) ||
	    !diamond_bootlog_le32(header + 20) ||
	    !diamond_bootlog_le32(header + 32))
		return false;
	end = page + diamond_bootlog_align(kernel, page) +
	      diamond_bootlog_align(ramdisk, page) +
	      diamond_bootlog_align(dt, page);
	return end <= DIAMOND_BOOTLOG_TAIL_OFFSET;
}

static inline u8 diamond_bootlog_cmd_byte(const u8 *header, size_t first,
					 size_t index)
{
	return index < first ? header[64 + index] : header[608 + index - first];
}

static inline bool diamond_bootlog_header_id(const u8 *header, size_t size,
					    const char *id)
{
	const char prefix[] = "diamond.bootlog_id=";
	size_t first, second, total, i = 0, start, length, j;
	unsigned int found = 0;
	u8 value;
	bool alias;

	if (size < 1632 || !diamond_bootlog_valid_id(id))
		return false;
	first = strnlen((const char *)header + 64, 512);
	second = strnlen((const char *)header + 608, 1024);
	total = first + second;
	/* Generated images are unquoted; refuse an alternate lexical meaning. */
	for (j = 0; j < total; j++)
		if (diamond_bootlog_cmd_byte(header, first, j) == '"')
			return false;
	while (i < total) {
		while (i < total &&
		       ((value = diamond_bootlog_cmd_byte(header, first, i)) == ' ' ||
			value == '\t'))
			i++;
		start = i;
		while (i < total &&
		       (value = diamond_bootlog_cmd_byte(header, first, i)) != ' ' &&
		       value != '\t')
			i++;
		length = i - start;
		if (length == 2 && diamond_bootlog_cmd_byte(header, first, start) == '-' &&
		    diamond_bootlog_cmd_byte(header, first, start + 1) == '-')
			break;
		if (length < sizeof(prefix) - 1)
			continue;
		alias = false;
		for (j = 0; j < sizeof(prefix) - 1; j++) {
			value = diamond_bootlog_cmd_byte(header, first, start + j);
			if (value == '-' && prefix[j] == '_') {
				alias = true;
				continue;
			}
			if (value != prefix[j])
				break;
		}
		if (j != sizeof(prefix) - 1)
			continue;
		/* __setup normalizes - to _; generated headers require canonical form. */
		if (alias || ++found != 1 || length != sizeof(prefix) - 1 + 32)
			return false;
		for (j = 0; j < 32; j++)
			if (diamond_bootlog_cmd_byte(header, first, start + sizeof(prefix) - 1 + j) != id[j])
				return false;
	}
	return found == 1;
}

static inline bool diamond_bootlog_zone_header_valid(const u8 *header)
{
	u32 len = diamond_bootlog_le32(header + 4);
	u32 start = diamond_bootlog_le32(header + 8);
	u32 capacity = DIAMOND_BOOTLOG_TAIL_SIZE - 12;

	if (diamond_bootlog_le32(header) != DIAMOND_BOOTLOG_ZONE_SIGNATURE)
		return false;
	return len <= capacity && start <= len &&
	       (len == capacity || start == len);
}

#endif
