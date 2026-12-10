// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) 2016, Bjorn Andersson <bjorn@kryo.se>
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Copyright (c) 2026, Cybertwip contributors.

// Package qdl implements the core Qualcomm Download Sahara/Firehose flashing
// workflow in Go. It is a protocol port of github.com/qualcomm/qdl at commit
// 0dfd7f490581d9b9a1e794dd53c9e8dc55b4a731. See LICENSE.qdl for the upstream
// BSD-3-Clause license and the source-root README.md for normal usage.
//
// A valid, device-specific OEM programmer is required; this package does not
// generate programmers or bypass signature checks. LoadPlan performs complete
// local XML and image preflight before any programmer is uploaded. It never
// invents partition offsets from an Android device tree.
package qdl
