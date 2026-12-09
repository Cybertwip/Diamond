//go:build !linux

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//
package main

import "errors"

func startServices() error { return errors.New("device services require Linux on the tablet") }
func stopServices() error  { return errors.New("device services require Linux on the tablet") }
