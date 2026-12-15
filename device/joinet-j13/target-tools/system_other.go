// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build !linux || !arm

package main

import (
	"errors"
	"io"
	"io/fs"
)

var errUnsupported = errors.New("requires Linux on ARM32")

func setClock(int64) error             { return errUnsupported }
func powerAction(string) error         { return errUnsupported }
func watchTouch(fs.FS, axes) error     { return errUnsupported }
func mountApps(fs.FS, io.Writer) error { return errUnsupported }
func mountVault(fs.FS) error           { return errUnsupported }
func watchUSB() error                  { return errUnsupported }
