// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond contributors.
package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"

	"powerengine/deployment/internal/qdlcli"
)

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	defer cancel()
	if err := qdlcli.Run(ctx, os.Args[1:], os.Stdin, os.Stdout, os.Stderr); err != nil {
		fmt.Fprintf(os.Stderr, "qdl: %v\n", err)
		os.Exit(1)
	}
}
