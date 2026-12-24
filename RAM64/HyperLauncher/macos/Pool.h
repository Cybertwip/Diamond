// SPDX-License-Identifier: MPL-2.0
#pragma once
#include "Shared.h"
#include <stddef.h>
#include <stdbool.h>

bool pool_start(void *report, size_t capacity);
void *pool_alloc(size_t bytes, size_t alignment);
void pool_free(void *address);
size_t pool_size(const void *address);
bool pool_owns(const void *address);
bool pool_resize(void *address, size_t bytes);
bool pool_internal(void);
void pool_lock(void);
void pool_unlock(void);
