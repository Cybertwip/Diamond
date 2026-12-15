#pragma once
#include <stdint.h>
uint32_t network_random(void);
int network_send(const void *bytes,unsigned length);
unsigned beacon(const char *data,unsigned length);
int ws_begin(const char *address,unsigned port);
int ws_greeted(void);
int ws_receive(const uint8_t *data,unsigned size);
