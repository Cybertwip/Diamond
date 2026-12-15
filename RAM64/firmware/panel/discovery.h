// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include <stdint.h>
extern const uint8_t service_query[41];
unsigned service_port(const uint8_t *packet, unsigned length, const uint8_t source[4]);
