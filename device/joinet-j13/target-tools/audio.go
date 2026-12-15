// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"math"
	"net"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	audioDir        = "/run/diamond-audio"
	audioStatusFile = audioDir + "/status.json"
	audioSocket     = audioDir + "/control"
	audioFIFO       = audioDir + "/pcm"
	audioRate       = 44100
	audioFrames     = 512
	audioMaxGain    = 84 // Dashboard scale, not an ATC260x register value.
	audioPeriod     = audioFrames * time.Second / audioRate
)

// The Q88 sndrv.ko uses part of the OSS ABI plus an Actions output selector.
// Each accepts a pointer to one 32-bit integer. Its SETFRAGMENT exponent
// counts stereo frames (not bytes). sndrv_write consumes S16_LE pairs.
const (
	actOutput   = 0xffff0000
	actRate     = 0xc0045002
	actChannels = 0xc0045006
	actFragment = 0xc004500a
)

type audioDevice interface {
	io.WriteCloser
	set(uintptr, int32) error
}

func configureAudio(dev audioDevice) error {
	for _, setting := range []struct {
		op    uintptr
		value int32
	}{
		{actOutput, 0}, // Analog I²S. The other BSP modes are digital.
		{actRate, audioRate},
		{actChannels, 2},
		{actFragment, 4<<16 | 9},
	} {
		if err := dev.set(setting.op, setting.value); err != nil {
			return fmt.Errorf("actsnd ioctl %#x: %w", setting.op, err)
		}
	}
	return nil
}

func audioRoute(root fs.FS) string {
	switch attribute(root, "sys/class/switch/h2w/state") {
	case "0":
		return "speaker"
	case "1", "2":
		return "headphones"
	default:
		return "automatic"
	}
}

type audioStatus struct {
	Available bool   `json:"available"`
	Playing   bool   `json:"playing"`
	Route     string `json:"route"`
	Gain      int    `json:"gain"`
	Problem   string `json:"error,omitempty"`
}

func audioReport(root fs.FS) audioStatus {
	var s audioStatus
	if err := json.Unmarshal([]byte(attribute(root, audioStatusFile[1:])), &s); err != nil {
		return audioStatus{Route: audioRoute(root), Problem: "audio service unavailable"}
	}
	return s
}

type audioBlock [audioFrames * 4]byte

// Only the service owns the codec. No raw mixer, recording or DMA device
// enters an app namespace. The driver chooses its board-calibrated gain
// and samples the jack when starting DMA. Close on changes to re-run that
// sequence, including the driver's own speaker amplifier sequencing.
type audioPlayer struct {
	audioStatus
	device audioDevice
	open   func() (audioDevice, error)
	last   time.Time
	retry  time.Time
}

func (p *audioPlayer) close() {
	if p.device != nil {
		p.device.Close()
		p.device = nil
	}
	p.Playing = false
}

func (p *audioPlayer) route(route string) {
	if route != p.Route {
		p.close()
		p.Route = route
	}
}

func (p *audioPlayer) fail(err error) error {
	p.close()
	p.Available, p.Problem = false, err.Error()
	p.retry = time.Now().Add(time.Second)
	return err
}

func (p *audioPlayer) prepare() error {
	if p.device != nil {
		return nil
	}
	if time.Now().Before(p.retry) {
		return errors.New(p.Problem)
	}
	d, err := p.open()
	if err != nil {
		return p.fail(err)
	}
	p.device = d
	if err := configureAudio(d); err != nil {
		return p.fail(err)
	}
	p.Available, p.Problem = true, ""
	p.last = time.Now()
	return nil
}

func (p *audioPlayer) play(b *audioBlock) error {
	if err := p.prepare(); err != nil {
		return err
	}
	// Preserve the BSP's speaker and earpiece limits. Digital attenuation
	// gives absolute volume control and true silence even at gain zero.
	scale := int32(p.Gain * p.Gain)
	for i := 0; i < len(b); i += 2 {
		s := int32(int16(binary.LittleEndian.Uint16(b[i:])))
		binary.LittleEndian.PutUint16(b[i:], uint16(s*scale/(audioMaxGain*audioMaxGain)))
	}
	n, err := p.device.Write(b[:])
	if err == nil && n != len(b) {
		err = io.ErrShortWrite
	}
	if err != nil {
		return p.fail(fmt.Errorf("actsnd playback: %w", err))
	}
	p.last, p.Playing = time.Now(), true
	return nil
}

func (p *audioPlayer) test() error {
	if p.Gain == 0 {
		return errors.New("turn up the volume to test audio")
	}
	if p.Playing {
		return errors.New("audio is already playing")
	}
	// Short, low-level, windowed chime on an explicit Settings tap only.
	const periods = 16
	for k := 0; k < periods; k++ {
		var b audioBlock
		for j := 0; j < audioFrames; j++ {
			i := float64(k*audioFrames + j)
			envelope := math.Sin(math.Pi * i / (periods*audioFrames - 1))
			v := int16(5000 * envelope * envelope * math.Sin(2*math.Pi*660*i/audioRate))
			binary.LittleEndian.PutUint16(b[4*j:], uint16(v))
			binary.LittleEndian.PutUint16(b[4*j+2:], uint16(v))
		}
		if err := p.play(&b); err != nil {
			return err
		}
	}
	return nil
}

func gainValue(s string) (int, error) {
	n, err := strconv.Atoi(s)
	if err != nil || n < 0 || n > audioMaxGain || strconv.Itoa(n) != s {
		return 0, errors.New("expected an absolute volume from 0 to 84")
	}
	return n, nil
}

func audioRequest(args []string, out io.Writer) error {
	cmd := "test"
	if args[0] == "volume-set" {
		if _, err := gainValue(args[1]); err != nil {
			return err
		}
		cmd = args[1]
	}
	c, err := net.DialTimeout("unixpacket", audioSocket, 300*time.Millisecond)
	if err != nil {
		return errors.New("J13 audio service unavailable")
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	if _, err := io.WriteString(c, cmd); err != nil {
		return err
	}
	var b [256]byte
	n, err := c.Read(b[:])
	if err != nil {
		return err
	}
	reply := string(b[:n])
	if !strings.HasPrefix(reply, "ok ") {
		return errors.New(reply)
	}
	_, err = fmt.Fprintln(out, reply[3:])
	return err
}

func (p *audioPlayer) status(previous *audioStatus) error {
	if p.audioStatus == *previous {
		return nil
	}
	data, err := json.Marshal(p.audioStatus)
	if err != nil {
		return err
	}
	if err := publishRadio(audioStatusFile, string(data)+"\n"); err != nil {
		return err
	}
	if p.Problem != previous.Problem && p.Problem != "" {
		fmt.Fprintln(os.Stderr, p.Problem)
	}
	*previous = p.audioStatus
	return nil
}

func (p *audioPlayer) command(c net.Conn, previous *audioStatus) {
	defer c.Close()
	c.SetDeadline(time.Now().Add(time.Second))
	var b [16]byte
	n, err := c.Read(b[:])
	if err != nil {
		return
	}
	cmd := string(b[:n])
	message := "Volume set"
	if cmd == "test" {
		err = p.test()
		message = "Audio test sent (" + p.Route + ")"
	} else if gain, parseErr := gainValue(cmd); parseErr != nil {
		err = parseErr
	} else if !p.Available {
		err = errors.New(p.Problem)
	} else {
		p.Gain = gain
	}
	if publishErr := p.status(previous); publishErr != nil {
		err = publishErr
	}
	if err != nil {
		io.WriteString(c, err.Error())
	} else {
		io.WriteString(c, "ok "+message)
	}
}
