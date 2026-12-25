// SPDX-License-Identifier: MPL-2.0
#pragma once
typedef struct {
    int launch, cpus, mib;
    char lines[8][128];
    unsigned long long samples[61];
} Hyper64Frame;
