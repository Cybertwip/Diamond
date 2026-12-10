// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux && arm

package main

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

type physicalBootKey struct {
	fd            int
	event, sysdev string
	key           uint16
	major, minor  uint32
	queue         bootKeyQueue
}
type physicalBootKeys struct{ up, down *physicalBootKey }

func ioctlBootBits(fd int, nr uint32, bits []byte) error {
	if len(bits) == 0 || len(bits) > 1024 {
		return errors.New("invalid ioctl buffer")
	}
	req := uint32(2<<30) | uint32(len(bits))<<16 | uint32('E')<<8 | nr
	_, _, err := syscall.Syscall(syscall.SYS_IOCTL, uintptr(fd), uintptr(req), uintptr(unsafe.Pointer(&bits[0])))
	if err != 0 {
		return err
	}
	return nil
}
func bootBit(bits []byte, bit uint16) bool {
	return int(bit/8) < len(bits) && bits[bit/8]&(1<<uint(bit%8)) != 0
}
func linuxDevice(v uint64) (uint32, uint32) {
	return uint32((v>>8)&0xfff | (v>>32)&0xfffff000), uint32(v&0xff | (v>>12)&0xffffff00)
}
func boundedBootFile(path string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, 4097))
	if len(b) > 4096 {
		return nil, errors.New("oversize key attribute")
	}
	return b, err
}
func bootAttr(path string) (string, error) {
	b, e := boundedBootFile(path)
	return strings.TrimSpace(string(b)), e
}

// A matching display name is insufficient: require a native platform parent,
// its exact OF node/compatible, and the expected driver and physical input path.
func bootPhysicalRole(event string) (uint16, string, error) {
	return physicalInputRole(event, false)
}

func physicalInputRole(event string, power bool) (uint16, string, error) {
	base := filepath.Join("/sys/class/input", event, "device")
	resolved, err := filepath.EvalSymlinks(base)
	if err != nil {
		return 0, "", err
	}
	if !strings.HasPrefix(resolved, "/sys/devices/platform/") || strings.Contains(resolved, "/usb") {
		return 0, "", nil
	}
	name, err := bootAttr(base + "/name")
	if err != nil {
		return 0, "", err
	}
	phys, err := bootAttr(base + "/phys")
	if err != nil {
		return 0, "", err
	}
	bus, err := bootAttr(base + "/id/bustype")
	if err != nil {
		return 0, "", err
	}
	parent, err := filepath.EvalSymlinks(base + "/device")
	if err != nil {
		return 0, "", nil
	}
	node, err := filepath.EvalSymlinks(parent + "/of_node")
	if err != nil {
		return 0, "", nil
	}
	compatible, err := boundedBootFile(parent + "/of_node/compatible")
	if err != nil {
		return 0, "", err
	}
	driver, err := filepath.EvalSymlinks(parent + "/driver")
	if err != nil {
		return 0, "", nil
	}
	if power {
		return nativeChargePowerKeyRole(name, phys, bus, resolved, node, filepath.Base(driver), compatible), resolved, nil
	}
	return nativeBootKeyRole(name, phys, bus, resolved, node, filepath.Base(driver), compatible), resolved, nil
}
func openPhysicalBootKey(event, sysdev string, key uint16) (*physicalBootKey, error) {
	numbers, err := bootAttr("/sys/class/input/" + event + "/dev")
	if err != nil {
		return nil, err
	}
	var major, minor uint32
	if _, err = fmt.Sscanf(numbers, "%d:%d", &major, &minor); err != nil || major != 13 {
		return nil, errors.New("invalid evdev device number")
	}
	fd, err := syscall.Open("/dev/input/"+event, syscall.O_RDONLY|syscall.O_NONBLOCK|syscall.O_CLOEXEC|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return nil, err
	}
	fail := func(e error) (*physicalBootKey, error) { syscall.Close(fd); return nil, e }
	var st syscall.Stat_t
	if err = syscall.Fstat(fd, &st); err != nil {
		return fail(err)
	}
	ma, mi := linuxDevice(uint64(st.Rdev))
	if st.Mode&syscall.S_IFMT != syscall.S_IFCHR || ma != major || mi != minor {
		return fail(errors.New("evdev node differs from sysfs"))
	}
	eventBits := make([]byte, 8)
	keyBits := make([]byte, 96)
	if err = ioctlBootBits(fd, 0x20, eventBits); err != nil {
		return fail(err)
	}
	if err = ioctlBootBits(fd, 0x21, keyBits); err != nil {
		return fail(err)
	}
	if !bootBit(eventBits, 1) || !bootBit(keyBits, key) {
		return fail(errors.New("physical key capability is absent"))
	}
	// EVIOCGKEY atomically snapshots state and flushes this client's queued
	// EV_KEY events. Use it once before the hold starts, then retain every
	// edge in the event stream instead of silently discarding intervening
	// release/repress pairs on every poll.
	state := make([]byte, 96)
	if err = ioctlBootBits(fd, 0x18, state); err != nil {
		return fail(err)
	}
	return &physicalBootKey{fd: fd, event: event, sysdev: sysdev, key: key, major: major, minor: minor,
		queue: bootKeyQueue{pressed: bootBit(state, key)}}, nil
}
func (k *physicalBootKey) sample() (bool, bool, bool, error) {
	current, err := filepath.EvalSymlinks("/sys/class/input/" + k.event + "/device")
	if err != nil || current != k.sysdev {
		return false, false, false, errors.New("physical key device disappeared or changed")
	}
	var st syscall.Stat_t
	if err = syscall.Fstat(k.fd, &st); err != nil {
		return false, false, false, err
	}
	ma, mi := linuxDevice(uint64(st.Rdev))
	if ma != k.major || mi != k.minor {
		return false, false, false, errors.New("physical key descriptor changed")
	}
	interrupted := false
	buffer := make([]byte, 16*64)
	for batch := 0; batch < 32; batch++ {
		n, e := syscall.Read(k.fd, buffer)
		if e == syscall.EAGAIN || e == syscall.EWOULDBLOCK {
			break
		}
		if e == syscall.EINTR {
			interrupted = true
			continue
		}
		if e != nil {
			return false, false, false, e
		}
		if n == 0 {
			return false, false, false, errors.New("physical input closed")
		}
		reset, e := k.queue.consume(buffer[:n], k.key)
		if e != nil {
			return false, false, false, e
		}
		interrupted = interrupted || reset
		if batch == 31 {
			return false, false, false, errors.New("physical input queue did not drain")
		}
	}
	if k.queue.resync && !k.queue.dropping {
		// A dropped queue has no continuous-hold history. Resynchronize only
		// after its SYN_REPORT, and explicitly restart the policy timer.
		bits := make([]byte, 96)
		if err = ioctlBootBits(k.fd, 0x18, bits); err != nil {
			return false, false, false, err
		}
		k.queue.pressed = bootBit(bits, k.key)
		k.queue.resync = false
		interrupted = true
	}
	return k.queue.pressed, interrupted, !k.queue.dropping, nil
}
func (p *physicalBootKeys) sample() (bootKeySample, error) {
	entries, err := os.ReadDir("/sys/class/input")
	if err != nil {
		return bootKeySample{}, err
	}
	roles := map[uint16]string{}
	paths := map[uint16]string{}
	for _, e := range entries {
		name := e.Name()
		if !strings.HasPrefix(name, "event") {
			continue
		}
		if _, err := strconv.ParseUint(strings.TrimPrefix(name, "event"), 10, 32); err != nil {
			continue
		}
		key, path, err := bootPhysicalRole(name)
		if err != nil {
			return bootKeySample{}, err
		}
		if key == 0 {
			continue
		}
		if _, exists := roles[key]; exists {
			return bootKeySample{}, errors.New("ambiguous native volume-key devices")
		}
		roles[key] = name
		paths[key] = path
	}
	for _, item := range []struct {
		key  uint16
		dest **physicalBootKey
	}{{keyVolumeUp, &p.up}, {keyVolumeDown, &p.down}} {
		name, present := roles[item.key]
		if *item.dest != nil {
			if !present || (*item.dest).event != name || (*item.dest).sysdev != paths[item.key] {
				return bootKeySample{}, errors.New("native volume-key identity changed")
			}
		} else if present {
			opened, err := openPhysicalBootKey(name, paths[item.key], item.key)
			if os.IsNotExist(err) {
				continue
			}
			if err != nil {
				return bootKeySample{}, err
			}
			*item.dest = opened
		}
	}
	if p.up == nil || p.down == nil {
		return bootKeySample{}, nil
	}
	up, uReset, uValid, err := p.up.sample()
	if err != nil {
		return bootKeySample{}, err
	}
	down, dReset, dValid, err := p.down.sample()
	if err != nil {
		return bootKeySample{}, err
	}
	return bootKeySample{valid: uValid && dValid, up: up, down: down, interrupted: uReset || dReset}, nil
}
func (p *physicalBootKeys) close() error {
	for _, k := range []*physicalBootKey{p.up, p.down} {
		if k != nil {
			syscall.Close(k.fd)
		}
	}
	return nil
}

type bootKeyLog struct {
	output io.Writer
	kmsg   *os.File
}

func (l bootKeyLog) Write(b []byte) (int, error) {
	n, e := l.output.Write(b)
	if l.kmsg != nil {
		_, _ = l.kmsg.Write(append([]byte("<5>diamond-boot-keys: "), b...))
	}
	return n, e
}
func bootKeys(output io.Writer) error {
	// This watcher belongs to PID1's early boot stage. It must not become a
	// second dashboard hotkey after userdata/services are already active.
	if os.Getppid() != 1 {
		return errors.New("boot-keys is reserved for direct early PID1 startup")
	}
	uptime, err := bootAttr("/proc/uptime")
	if err != nil {
		return err
	}
	fields := strings.Fields(uptime)
	if len(fields) != 2 {
		return errors.New("invalid boot uptime")
	}
	seconds, err := strconv.ParseFloat(fields[0], 64)
	if err != nil || seconds < 0 || seconds > 20 {
		return errors.New("boot-key startup window has already passed")
	}
	files := os.DirFS("/")
	if err = identifyBootKeyBoard(files); err != nil {
		return err
	}
	if _, err = identifyEDLHandler(files); err != nil {
		return err
	}
	marker, err := os.OpenFile("/run/diamond-boot-keys.done", os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return fmt.Errorf("boot-key watcher already ran or marker unavailable: %w", err)
	}
	_, _ = marker.WriteString("r22 early physical volume chord\n")
	marker.Close()
	var kmsg *os.File
	if st, e := os.Lstat("/dev/kmsg"); e == nil && st.Mode()&os.ModeCharDevice != 0 && st.Mode()&os.ModeSymlink == 0 {
		kmsg, _ = os.OpenFile("/dev/kmsg", os.O_WRONLY|syscall.O_NONBLOCK, 0)
	}
	if kmsg != nil {
		defer kmsg.Close()
	}
	log := bootKeyLog{output: output, kmsg: kmsg}
	return watchBootKeyWindow(&physicalBootKeys{}, time.Now, time.Sleep, log, func() error {
		// Read readiness again after the hold/release; never downgrade into a
		// plain reboot if the kernel's supported entry path is unavailable.
		if _, err := identifyEDLHandler(files); err != nil {
			return err
		}
		return quiescedEDL()
	})
}
