/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DIAMOND_BOOTLOG_TAIL_SIZE 2097152ULL
#define DIAMOND_BOOTLOG_TAIL_OFFSET 31457280ULL
#define DIAMOND_BOOTLOG_BOOT_PAGE_SIZE 2048ULL
#define DIAMOND_BOOTLOG_ZONE_SIGNATURE 0x43474246U
#include "diamond-bootlog-validate.h"

static void put32(u8 *p, u32 value)
{
	p[0] = value;
	p[1] = value >> 8;
	p[2] = value >> 16;
	p[3] = value >> 24;
}

static void header_fixture(u8 *header)
{
	memset(header, 0, 1632);
	memcpy(header, "ANDROID!", 8);
	put32(header + 8, 5 * 1024 * 1024);
	put32(header + 12, 0x80008000);
	put32(header + 16, 1024 * 1024);
	put32(header + 20, 0x81000000);
	put32(header + 32, 0x80000100);
	put32(header + 36, 2048);
	put32(header + 40, 65536);
}

int main(void)
{
	const char id[] = "1234567890abcdef1234567890abcdef";
	u8 header[1632], zone[12];
	char command[1537];
	u32 capacity = DIAMOND_BOOTLOG_TAIL_SIZE - 12;
	unsigned int i;

	assert(diamond_bootlog_valid_id(id));
	assert(!diamond_bootlog_valid_id(""));
	assert(!diamond_bootlog_valid_id("00000000000000000000000000000000"));
	assert(!diamond_bootlog_valid_id("1234567890abcdef1234567890abcde"));
	assert(!diamond_bootlog_valid_id("1234567890abcdef1234567890abcdef0"));
	assert(!diamond_bootlog_valid_id("1234567890abcdef1234567890abcdeF"));
	assert(diamond_bootlog_bounds(0, DIAMOND_BOOTLOG_TAIL_SIZE));
	assert(diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE - 1, 1));
	assert(diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE, 0));
	assert(!diamond_bootlog_bounds(-1, 1));
	assert(!diamond_bootlog_bounds(0, DIAMOND_BOOTLOG_TAIL_SIZE + 1));
	assert(!diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE, 1));
	assert(!diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE + 1, 0));
	assert(!diamond_bootlog_bounds(LLONG_MAX, SIZE_MAX));
	assert(!diamond_bootlog_bounds(0, SIZE_MAX));
	for (i = 0; i < 512; i++) {
		assert(diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE - i, i));
		assert(!diamond_bootlog_bounds(DIAMOND_BOOTLOG_TAIL_SIZE - i, i + 1));
	}

	header_fixture(header);
	assert(diamond_bootlog_header_valid(header, sizeof(header)));
	assert(!diamond_bootlog_header_valid(header, sizeof(header) - 1));
	header[0] = 'X';
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));
	header_fixture(header);
	put32(header + 8, UINT32_MAX);
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));
	header_fixture(header);
	put32(header + 24, 1);
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));
	header_fixture(header);
	put32(header + 44, 1);
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));
	header_fixture(header);
	put32(header + 36, 4096);
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));
	header_fixture(header);
	put32(header + 8, DIAMOND_BOOTLOG_TAIL_OFFSET - 2048 - 1024 * 1024 - 65536);
	assert(diamond_bootlog_header_valid(header, sizeof(header)));
	put32(header + 8, DIAMOND_BOOTLOG_TAIL_OFFSET - 2048 - 1024 * 1024 - 65536 + 1);
	assert(!diamond_bootlog_header_valid(header, sizeof(header)));

	header_fixture(header);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	snprintf((char *)header + 64, 512, "console=tty0 diamond.bootlog_id=%s", id);
	assert(diamond_bootlog_header_id(header, sizeof(header), id));
	assert(!diamond_bootlog_header_id(header, sizeof(header), "2234567890abcdef1234567890abcdef"));
	snprintf((char *)header + 608, 1024, " diamond.bootlog_id=%s", id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	header_fixture(header);
	snprintf((char *)header + 64, 512, "diamond.bootlog_id=%s0", id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	header_fixture(header);
	snprintf((char *)header + 64, 512, "-- diamond.bootlog_id=%s", id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	snprintf((char *)header + 64, 512, "diamond.bootlog_id=%s -- diamond.bootlog_id=invalid", id);
	assert(diamond_bootlog_header_id(header, sizeof(header), id));
	snprintf((char *)header + 64, 512, "diamond.bootlog_id=\"%s\"", id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	snprintf((char *)header + 64, 512, "diamond.bootlog-id=%s", id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	snprintf((char *)header + 64, 512, "diamond.bootlog_id=%s diamond.bootlog-id=%s", id, id);
	assert(!diamond_bootlog_header_id(header, sizeof(header), id));
	/* The legacy header joins both fields without inventing a separator. */
	memset(command, ' ', sizeof(command));
	snprintf(command + 500, sizeof(command) - 500, "diamond.bootlog_id=%s", id);
	header_fixture(header);
	memcpy(header + 64, command, 512);
	strcpy((char *)header + 608, command + 512);
	assert(diamond_bootlog_header_id(header, sizeof(header), id));

	put32(zone, DIAMOND_BOOTLOG_ZONE_SIGNATURE);
	put32(zone + 4, 0); put32(zone + 8, 0);
	assert(diamond_bootlog_zone_header_valid(zone));
	put32(zone + 4, 1024); put32(zone + 8, 1024);
	assert(diamond_bootlog_zone_header_valid(zone));
	put32(zone + 8, 1023);
	assert(!diamond_bootlog_zone_header_valid(zone));
	put32(zone + 8, 1025);
	assert(!diamond_bootlog_zone_header_valid(zone));
	put32(zone + 4, capacity); put32(zone + 8, 0);
	assert(diamond_bootlog_zone_header_valid(zone));
	put32(zone + 8, capacity);
	assert(diamond_bootlog_zone_header_valid(zone));
	put32(zone + 8, capacity + 1);
	assert(!diamond_bootlog_zone_header_valid(zone));
	put32(zone + 4, UINT32_MAX); put32(zone + 8, 0);
	assert(!diamond_bootlog_zone_header_valid(zone));
	put32(zone, 0); put32(zone + 4, 0);
	assert(!diamond_bootlog_zone_header_valid(zone));
	puts("bootlog validation: ID/header/ring gates and 1024 tail boundaries passed");
	return 0;
}
