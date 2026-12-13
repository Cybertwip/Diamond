/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#define CTW_BOARD 3
#define CTW_ARCH 32
#include "update-key.h"
#include "../common/ctw-boot.h"

int main(void) {
    return ctw_scan(NULL,NULL);
}
