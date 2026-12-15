#pragma once
#include <stdint.h>
#include <stdlib.h>
#define LWIP_PLATFORM_DIAG(x) do {} while(0)
#define LWIP_PLATFORM_ASSERT(x) do { __builtin_trap(); } while(0)
uint32_t network_random(void);
#define LWIP_RAND() network_random()
