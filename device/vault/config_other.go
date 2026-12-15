//go:build !linux

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import "context"

func ensureConfigFS() error                                { return storage }
func featureQueue(ctx context.Context) <-chan featureEvent { return nil }
