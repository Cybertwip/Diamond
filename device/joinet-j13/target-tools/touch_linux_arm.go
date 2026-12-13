// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"encoding/binary"
	"errors"
	"io"
	"io/fs"
	"os"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

const (
	touchAddr   = 0x40
	i2cSlave    = 0x0703
	i2cRDWR     = 0x0707
	uiDevCreate = 0x5501
	uiSetEvBit  = 0x40045564
	uiSetKeyBit = 0x40045565
	uiSetAbsBit = 0x40045567
)

func control(f *os.File, request, arg uintptr) error {
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), request, arg)
	if errno != 0 {
		return errno
	}
	return nil
}

// A combined read sends just the register pointer, then reads the report.
// Never force ownership of a bound client or write reset/firmware registers.
func readRegister(bus *os.File, reg byte, dst []byte) error {
	type message struct {
		addr, flags, length uint16
		buf                 *byte
	}
	messages := [2]message{{touchAddr, 0, 1, &reg}, {touchAddr, 1, uint16(len(dst)), &dst[0]}}
	request := struct {
		messages *message
		count    uint32
	}{&messages[0], 2}
	n, _, errno := syscall.Syscall(syscall.SYS_IOCTL, bus.Fd(), i2cRDWR, uintptr(unsafe.Pointer(&request)))
	runtime.KeepAlive(messages)
	if errno != 0 {
		return errno
	}
	if n != 2 {
		return io.ErrUnexpectedEOF
	}
	return nil
}

func createTouch(dev *os.File, a axes) error {
	for _, setting := range [][2]uintptr{
		{uiSetEvBit, evKey}, {uiSetKeyBit, btnTouch}, {uiSetEvBit, evAbs},
		{uiSetAbsBit, mtX}, {uiSetAbsBit, mtY},
	} {
		if err := control(dev, setting[0], setting[1]); err != nil {
			return err
		}
	}
	// Legacy ARM uinput_user_dev layout, before UI_DEV_SETUP.
	var info struct {
		Name                          [80]byte
		Bus, Vendor, Product, Version uint16
		FFEffects                     uint32
		Max, Min, Fuzz, Flat          [64]int32
	}
	copy(info.Name[:], "Joinet J13 GSLX680")
	info.Bus = 0x18 // BUS_I2C
	info.Min[mtX], info.Max[mtX] = int32(a.minX), int32(a.maxX)
	info.Min[mtY], info.Max[mtY] = int32(a.minY), int32(a.maxY)
	if err := binary.Write(dev, binary.LittleEndian, info); err != nil {
		return err
	}
	return control(dev, uiDevCreate, 0)
}

func watchTouch(root fs.FS, a axes) error {
	if err := checkTouchBus(root); err != nil {
		return err
	}
	bus, err := os.OpenFile("/dev/i2c-1", os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer bus.Close()
	if err := control(bus, i2cSlave, touchAddr); err != nil {
		return err
	}
	var status [4]byte
	if err := readRegister(bus, 0xb0, status[:]); err != nil {
		return err
	}
	if binary.LittleEndian.Uint32(status[:]) != 0x5a5a5a5a {
		return errors.New("GSLX680 panel firmware is not running")
	}
	dev, err := os.OpenFile("/dev/uinput", os.O_WRONLY, 0)
	if err != nil {
		return err
	}
	defer dev.Close() // Closing uinput tears down the input device on any error.
	if err := createTouch(dev, a); err != nil {
		return err
	}
	timer := time.NewTicker(time.Second / 60)
	defer timer.Stop()
	idle, active := false, false
	var data [reportBytes]byte
	for range timer.C {
		if err := control(bus, i2cSlave, touchAddr); err != nil {
			return err
		}
		if err := readRegister(bus, 0x80, data[:]); err != nil {
			return err
		}
		points, err := contacts(data[:], a)
		if err != nil {
			return err
		}
		if !idle {
			// A finger held during startup must lift before activating a control.
			idle = len(points) == 0
			continue
		}
		if len(points) == 0 && !active {
			continue
		}
		if err := writeContacts(dev, points); err != nil {
			return err
		}
		active = len(points) != 0
	}
	return nil
}
