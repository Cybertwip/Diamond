// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build !linux

package main

import "io/fs"

func watchAudio(fs.FS) error { return errUnsupported }
