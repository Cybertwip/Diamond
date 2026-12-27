// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"bytes"
	"context"
	"fmt"
	"io"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

// The native app owns layout, hit testing, PIN entry and approval. The
// dashboard composites display lists and forwards local input over two
// private pipes. Neither a PIN nor an authentication tag crosses them.
type page int

const (
	hidden page = iota
	status
	create
	repeat
	verify
	confirm
	choose
	managePIN
	browse
	remove
	waiting
	unavailable
)

type panel struct {
	ui                      promptUI
	width, height           int
	pad, swipe              bool
	page                    page
	epoch                   uint64
	session, opened, ready  bool
	action, site, tag, hint string
	digits, first           [12]byte
	used, selected, down    int
	armed                   time.Time
	accounts                []account
	expires                 time.Time
	hintUntil               time.Time
	screenTitle             string
}

func (p *panel) show(next page) {
	p.epoch++
	p.page, p.down, p.hint = next, -1, ""
	if next != remove {
		p.selected, p.accounts = 0, nil
	}
	if next != browse && next != remove && next != managePIN {
		p.expires = time.Time{}
	}
	if next != confirm {
		clear(p.digits[:])
		p.used = 0
	}
	if next != repeat {
		clear(p.first[:])
	}
	if next != verify && next != confirm {
		p.action, p.site, p.tag = "", "", ""
	}
}

func (p *panel) notify(line string) {
	switch line {
	case "SETUP", "SESSION":
		p.ready = false
		p.session = line == "SESSION"
		p.show(create)
	case "READY":
		p.ready = true
		if p.opened {
			p.show(status)
		} else {
			p.show(hidden)
		}
	case "ERROR":
		p.ready = false
		p.show(unavailable)
	default:
		parts := strings.SplitN(line, " ", 4)
		if len(parts) != 4 || parts[0] != "ASK" || len(parts[1]) != 16 {
			p.show(unavailable)
			return
		}
		if parts[2] == "CHOOSE" {
			site, raw, ok := strings.Cut(parts[3], " ")
			names := strings.Split(raw, "\x00")
			if !ok || !validRP(site) || len(names) < 2 || len(names) > maxKeys {
				p.show(unavailable)
				return
			}
			p.show(choose)
			p.tag, p.site = parts[1], site
			for _, name := range names {
				if len(name) == 0 || len(name) > 80 || strings.IndexFunc(name, func(r rune) bool { return !unicode.IsPrint(r) }) >= 0 {
					p.show(unavailable)
					return
				}
				p.accounts = append(p.accounts, account{site, name})
			}
			p.armed = time.Now().Add(300 * time.Millisecond)
			return
		}
		if !((parts[2] == "CREATE" || parts[2] == "SIGN") && validRP(parts[3]) ||
			parts[2] == "HMAC" && parts[3] == "USB") {
			p.show(unavailable)
			return
		}
		p.show(verify)
		p.tag, p.action, p.site = parts[1], parts[2], parts[3]
	}
}

type rect struct{ x, y, w, h int }

func (r rect) contains(x, y int) bool { return x >= r.x && x < r.x+r.w && y >= r.y && y < r.y+r.h }
func (p *panel) button(i int) rect {
	if i == 12 {
		return rect{p.width/2 - 96, p.height - 54, 192, 42}
	}
	if i == 17 {
		return rect{p.width/2 - 135, max(124, p.height/2-68), 270, 40}
	}
	if i == 16 {
		return rect{p.width/2 - 135, max(218, p.height/2+44), 270, 42}
	}
	if i >= 13 && (p.page == choose || p.page == browse || p.page == remove) {
		y := max(198, p.height/2+26)
		w := min(156, (p.width-16)/3)
		slot := map[int]int{14: -1, 13: 0, 15: 1}[i]
		return rect{p.width/2 - w/2 + slot*w + 3, y, w - 6, min(64, p.height-y-62)}
	}
	if i == 13 && p.page == status {
		return rect{p.width/2 - 135, max(170, p.height/2-12), 270, 42}
	}
	if i == 13 {
		return rect{p.width/2 - 135, p.height / 2, 270, 70}
	}
	w, h := min(138, p.width/4), min(78, (p.height-196)/4)
	return rect{(p.width-w*3)/2 + i%3*w + 3, 132 + i/3*h, w - 6, h - 6}
}

func (p *panel) hit(x, y int) int {
	if p.page == status && p.ui.paused.Load() != nil && p.button(17).contains(x, y) {
		return 17
	}
	if p.page == status && p.ready && p.button(16).contains(x, y) {
		return 16
	}
	if p.page == choose || p.page == browse || p.page == remove {
		for _, i := range []int{13, 14, 15} {
			if (i == 13 || p.page != remove && len(p.accounts) > 1) && p.button(i).contains(x, y) {
				return i
			}
		}
	}
	if (p.page == confirm || p.page == status && !p.session) && p.button(13).contains(x, y) {
		return 13
	}
	if p.page == create || p.page == repeat || p.page == verify || p.page == managePIN {
		for i := range 12 {
			if p.button(i).contains(x, y) {
				return i
			}
		}
	}
	if (!p.swipe || p.page == verify || p.page == confirm || p.page == choose ||
		p.page == managePIN || p.page == browse || p.page == remove) && p.button(12).contains(x, y) {
		return 12
	}
	return -1
}

const numbers = "123456789 0"

func (p *panel) press(i int, now time.Time) []byte {
	if p.expire(now) {
		return nil
	}
	if i == 12 {
		switch p.page {
		case verify, confirm, choose:
			p.ui.pause(p.site, "Request canceled", now)
			msg := []byte("CANCEL " + p.tag)
			p.show(waiting)
			return msg
		case managePIN, browse, remove:
			p.show(status)
		case status, unavailable:
			p.opened = false
			p.show(hidden)
		}
		return nil
	}
	if p.page == status && i == 17 {
		if pause := p.ui.active(now); pause != nil && p.ui.paused.CompareAndSwap(pause, nil) {
			p.show(status)
			p.hint = "Ready for a new request"
			p.hintUntil = now.Add(4 * time.Second)
		}
		return nil
	}
	if p.page == status && p.ready && i == 16 {
		p.show(managePIN)
		p.expires = now.Add(time.Minute)
		return nil
	}
	if p.page == choose || p.page == browse || p.page == remove {
		switch {
		case (i == 14 || i == 15) && p.page != remove && len(p.accounts) > 1:
			step := 1
			if i == 14 {
				step = -1
			}
			p.selected = (p.selected + step + len(p.accounts)) % len(p.accounts)
			p.epoch++
			p.down = -1
			p.armed = now.Add(300 * time.Millisecond)
		case i != 13 || now.Before(p.armed):
			return nil
		case p.page == choose:
			msg := fmt.Appendf(nil, "PICK %s %d", p.tag, p.selected)
			p.show(waiting)
			return msg
		case p.page == browse:
			p.show(remove)
			p.armed = now.Add(time.Second)
		case p.page == remove:
			return []byte("DELETE")
		}
		return nil
	}
	if p.page == status && i == 13 && !p.session {
		if mode, _ := j13Action(); mode != "" {
			if askMode(modePath, mode) != nil {
				p.hint = "Could not request USB mode"
			} else {
				p.hint = "Switching USB mode"
			}
			p.hintUntil = now.Add(4 * time.Second)
		}
		return nil
	}
	if p.page == confirm {
		// A fresh press after the review screen is required, even for
		// HMAC. No held key, prior touch or earlier request can approve it.
		if i != 13 || now.Before(p.armed) {
			return nil
		}
		reply := append([]byte("PIN "+p.tag+" "), p.digits[:p.used]...)
		p.show(waiting)
		return reply
	}
	if p.page != create && p.page != repeat && p.page != verify && p.page != managePIN {
		return nil
	}
	p.hint = ""
	switch {
	case i == 9:
		if p.used > 0 {
			p.used--
			p.digits[p.used] = 0
		}
	case i >= 0 && i < len(numbers) && p.used < len(p.digits):
		p.digits[p.used] = numbers[i]
		p.used++
	case i == 11:
		if p.used < 6 {
			p.hint = "Enter 6 to 12 digits"
			return nil
		}
		switch p.page {
		case create:
			p.first = p.digits
			p.show(repeat)
		case repeat:
			if p.first != p.digits {
				p.show(create)
				p.hint = "PINs did not match. Try again."
				return nil
			}
			reply := append([]byte("SET "), p.digits[:p.used]...)
			p.show(waiting)
			return reply
		case verify:
			p.show(confirm)
			p.armed = now.Add(300 * time.Millisecond)
		case managePIN:
			command := "LIST "
			if p.screenTitle != "" {
				command = "SCREEN "
			}
			reply := append([]byte(command), p.digits[:p.used]...)
			p.show(waiting)
			return reply
		}
	}
	return nil
}

func (p *panel) expire(now time.Time) bool {
	if p.expires.IsZero() || now.Before(p.expires) {
		return false
	}
	p.show(status)
	p.hint = "Passkeys locked"
	p.hintUntil = now.Add(4 * time.Second)
	return true
}

func (p *panel) input(line string, now time.Time) []byte {
	if line == "NAV swipe" && !p.pad {
		p.swipe = true
		p.down = -1
		return nil
	}
	if line == "OPEN" {
		p.opened = true
		if p.page == hidden {
			p.show(status)
		}
		return nil
	}
	args := strings.Fields(line)
	if len(args) == 3 && args[0] == "SIZE" {
		w, ew := strconv.Atoi(args[1])
		h, eh := strconv.Atoi(args[2])
		if ew == nil && eh == nil && w >= 320 && h >= 320 && w <= 8192 && h <= 8192 {
			p.width, p.height, p.down = w, h, -1
			p.epoch++
		}
		return nil
	}
	if len(args) < 2 || p.page == hidden || p.page == waiting {
		return nil
	}
	id, err := strconv.ParseUint(args[1], 10, 64)
	if err != nil || id != p.epoch {
		return nil
	}
	if p.swipe && len(args) == 2 && args[0] == "BACK" {
		p.down = -1
		return p.press(12, now)
	}
	if len(args) < 3 {
		return nil
	}
	x, err := strconv.Atoi(args[2])
	if err != nil {
		return nil
	}
	if p.pad && len(args) == 3 && args[0] == "KEY" {
		if p.page == status && x == 103 && p.ui.active(now) != nil {
			return p.press(17, now)
		}
		if p.page == choose || p.page == browse || p.page == remove {
			switch x {
			case 103, 105:
				return p.press(14, now)
			case 108, 106:
				return p.press(15, now)
			case 28, 0x130:
				return p.press(13, now)
			case 1, 0x131:
				return p.press(12, now)
			}
			return nil
		}
		switch x {
		case 103:
			p.selected = (p.selected + 9) % 12
		case 108:
			p.selected = (p.selected + 3) % 12
		case 105:
			p.selected = (p.selected + 11) % 12
		case 106:
			p.selected = (p.selected + 1) % 12
		case 1, 0x131:
			if p.page == create || p.page == repeat {
				return p.press(9, now)
			}
			return p.press(12, now)
		case 28, 0x130:
			if p.page == confirm {
				return p.press(13, now)
			}
			if p.page == status {
				return p.press(16, now)
			}
			if p.page == unavailable {
				return p.press(12, now)
			}
			return p.press(p.selected, now)
		}
	} else if !p.pad && len(args) == 4 {
		y, err := strconv.Atoi(args[3])
		if err != nil {
			return nil
		}
		hit := p.hit(x, y)
		switch args[0] {
		case "DOWN":
			p.down = hit
			if hit == 13 && (p.page == confirm || p.page == choose || p.page == browse || p.page == remove) && now.Before(p.armed) {
				p.down = -1
			}
		case "UP":
			down := p.down
			p.down = -1
			if hit >= 0 && down == hit {
				return p.press(hit, now)
			}
		}
	}
	return nil
}

// Only printable text can enter a single native panel command.
func usbFailure(reason string) string {
	if len(reason) == 0 || len(reason) > 80 || strings.IndexFunc(reason, func(r rune) bool { return r < 32 || r > 126 }) >= 0 {
		return "USB driver unavailable"
	}
	return reason
}

func usbStatus() string {
	if joinet() {
		if state(modePath+"vault-available") != "enabled" {
			return "USB security key needs the J13 HID driver"
		}
		if state(modePath+"switching") != "" {
			return "Switching USB mode"
		}
		switch state(modePath + "mode-state") {
		case "vault":
			if j13Epoch(j13Root) != 0 {
				return "Security key connected over USB"
			}
			return "Waiting for a USB host"
		case "standard", "charge", "pc", "debug", "hid", "error":
			if err := state(modePath + "mode-error"); err != "" {
				return usbFailure(err)
			}
			return "USB security key is off"
		default:
			return "USB service unavailable"
		}
	} else if udc := state(gadget + "/UDC"); udc != "" {
		if state("/sys/class/udc/"+udc+"/state") == "configured" {
			return "Security key connected over USB"
		}
		return "Waiting for a USB host"
	}
	return "Select Standard USB mode to enable Vault"
}

func (p *panel) frame() string {
	if p.page == hidden {
		return "H\n"
	}
	var b strings.Builder
	fmt.Fprintf(&b, "F %d\n", p.epoch)
	text := func(x, y, size int, color, caption string) {
		fmt.Fprintf(&b, "T %d %d %d %s %s\n", x, y, size, color, caption)
	}
	center := func(y, size int, color, caption string) { text(p.width/2, y, size, color, caption) }
	button := func(i int, label string, accent bool) {
		r := p.button(i)
		color := "203634"
		if accent {
			color = "08765e"
		}
		if p.page == remove && i == 13 {
			color = "a4383c"
		}
		if p.down == i {
			color = "108e73"
		}
		fmt.Fprintf(&b, "R %d %d %d %d 10 %s\n", r.x, r.y, r.w, r.h, color)
		text(r.x+r.w/2, r.y+r.h/2-7, 2, "effbf8", label)
	}
	now := time.Now()
	pause := p.ui.active(now)
	title := "Vault"
	switch p.page {
	case status:
		if pause != nil {
			title = fmt.Sprintf("Site paused (%ds)", (pause.until.Sub(now)+time.Second-1)/time.Second)
		}
	case create:
		title = "Create your Vault PIN"
	case repeat:
		title = "Confirm your Vault PIN"
	case managePIN:
		title = "Manage passkeys"
		if p.screenTitle != "" {
			title = p.screenTitle
		}
	case choose:
		title = "Choose account"
	case browse:
		title = "Saved passkeys"
	case remove:
		title = "Delete this passkey?"
	case verify, confirm:
		switch p.action {
		case "CREATE":
			title = "Create passkey"
		case "SIGN":
			title = "Sign in with passkey"
		case "HMAC":
			title = "USB HMAC challenge"
		}
	case unavailable:
		title = "Vault unavailable"
	case waiting:
		title = "Please wait"
	}
	center(18, 2, "6aebbc", title)
	showSite := func(site string) {
		// Display every byte of the validated ASCII site, including long IDs.
		n := max(1, (p.width-32)/6)
		for i := 0; i < len(site); i += n {
			center(46+i/n*11, 1, "effbf8", site[i:min(i+n, len(site))])
		}
	}
	switch p.page {
	case status, unavailable:
		line := usbStatus()
		if p.session {
			line = "Session only. Persistent storage unavailable."
		}
		if p.page == unavailable {
			line = "Check the private storage mount"
		}
		scale := 2
		if len(line)*12 > p.width-24 {
			scale = 1
		}
		if p.page == status && pause != nil {
			showSite(pause.site)
			reason := pause.reason
			if p.hint != "" {
				reason = p.hint
			}
			center(p.button(17).y-15, 1, "ffbe86", reason)
			label := "Resume"
			if p.pad {
				label = "Up to resume"
			}
			button(17, label, false)
		} else {
			center(p.height/2-70, scale, "effbf8", line)
			center(p.height/2-46, 1, "90b8af", "Each request needs a PIN and approval.")
			if p.hint != "" {
				center(p.height/2-29, 1, "ffbe86", p.hint)
			}
		}
		if _, caption := j13Action(); caption != "" && !p.session && p.page == status {
			button(13, caption, true)
		}
		if p.page == status && p.ready {
			button(16, "Manage passkeys", p.pad)
		}
		if !p.swipe {
			button(12, "Back", false)
		}
	case choose, browse, remove:
		entry := p.accounts[p.selected]
		showSite(entry.site)
		y := p.button(13).y
		center(y-85, 1, "90b8af", fmt.Sprintf("%d of %d   Newest first", p.selected+1, len(p.accounts)))
		size := 2
		if len(entry.label)*12 > p.width-32 {
			size = 1
		}
		n := (p.width - 32) / (6 * size)
		for label, line := entry.label, 0; len(label) > 0; line++ {
			end := min(n, len(label))
			for end < len(label) && !utf8.RuneStart(label[end]) {
				end--
			}
			center(y-64+line*19, size, "effbf8", label[:end])
			label = label[end:]
		}
		if p.page == remove {
			center(y-21, 1, "ffbe86", "Deletes only on this device. Cannot be undone.")
			button(13, "Delete", false)
		} else {
			if len(p.accounts) > 1 {
				button(14, "Prev", false)
				button(15, "Next", false)
			}
			if p.page == browse {
				center(y-21, 1, "90b8af", fmt.Sprintf("%d of %d slots used", len(p.accounts), maxKeys))
				button(13, "Review", true)
			} else {
				button(13, "Use", true)
			}
		}
		button(12, "Cancel", false)
	case create, repeat, verify, confirm, managePIN:
		if p.site != "" {
			showSite(p.site)
		} else if p.screenTitle != "" {
			center(56, 1, "add1c8", "Enter your Diamond Vault PIN.")
		} else if p.page == managePIN {
			center(56, 1, "add1c8", "Unlock to review saved passkeys.")
		} else if p.session {
			center(56, 1, "ffbe86", "Session only. USB passkeys need persistent storage.")
		} else {
			center(56, 1, "add1c8", "Choose 6 to 12 digits. Keep your PIN private.")
		}
		if p.page == confirm {
			center(p.height/2-36, 1, "add1c8", "Approve this request only if you initiated it.")
			if p.pad {
				button(13, "Press A to approve", true)
			} else {
				button(13, "Touch to approve", true)
			}
		} else {
			prompt := strings.Repeat("* ", p.used)
			if p.used == 0 {
				prompt = "Enter PIN"
			}
			center(92, 2, "effbf8", prompt)
			if p.hint != "" {
				center(116, 1, "ffbe86", p.hint)
			}
			for i, key := range []string{"1", "2", "3", "4", "5", "6", "7", "8", "9", "DEL", "0", "OK"} {
				button(i, key, p.pad && p.selected == i)
			}
		}
		if p.page == verify || p.page == confirm || p.page == managePIN {
			button(12, "Cancel", false)
		}
	}
	b.WriteString("E\n")
	return b.String()
}

// Management commands are consumed locally, never sent down the USB prompt
// channel. The event loop serializes them with PIN and approval prompts.
func (p *panel) local(m *management, s store, msg []byte) {
	defer clear(msg)
	if pin, ok := bytes.CutPrefix(msg, []byte("LIST ")); ok && p.page == waiting {
		entries, err := m.open(s, pin)
		if err == nil && len(entries) > 0 {
			p.show(browse)
			p.accounts = entries
			p.armed = time.Now().Add(300 * time.Millisecond)
			p.expires = time.Now().Add(time.Minute)
			return
		}
		p.show(status)
		p.hint = "No saved passkeys"
		if err != nil {
			p.hint = "Could not unlock. Check PIN and retry later."
		}
	} else if bytes.Equal(msg, []byte("DELETE")) && p.page == remove {
		selected := p.accounts[p.selected]
		err := m.remove(s, p.selected, selected)
		if pause := p.ui.active(time.Now()); err == nil && pause != nil && pause.site == selected.site {
			p.ui.paused.CompareAndSwap(pause, nil)
		}
		p.show(status)
		p.hint = "Passkey deleted from this device"
		if err != nil {
			p.hint = "Could not verify deletion. Check saved passkeys."
		}
	}
	p.hintUntil = time.Now().Add(5 * time.Second)
}

func runPanel(args []string, in io.Reader, out io.Writer) error {
	w, e1 := strconv.Atoi(args[0])
	h, e2 := strconv.Atoi(args[1])
	if e1 != nil || e2 != nil || w < 320 || w > 8192 || h < 320 || h > 8192 || args[2] != "pad" && args[2] != "touch" {
		return storage
	}
	p := panel{width: w, height: h, pad: args[2] == "pad", down: -1}
	base, persistent := dataRoot()
	var s store
	if base != "" {
		if opened, lock, err := openStore(base); err == nil {
			s = opened
			defer lock.Close()
		}
	}
	var manager management
	defer manager.close()
	ctx, cancel := context.WithCancel(context.Background())
	keys := make(chan string)
	go func() {
		defer cancel()
		scanner := bufio.NewScanner(in)
		scanner.Buffer(make([]byte, 64), 64)
		for scanner.Scan() {
			select {
			case keys <- scanner.Text():
			case <-ctx.Done():
				return
			}
		}
	}()
	events := make(chan string)
	replies := make(chan []byte)
	done := make(chan struct{})
	p.ui.notify = func(line string) {
		select {
		case events <- line:
		case <-ctx.Done():
		}
	}
	go func() {
		defer close(done)
		run(ctx, s, persistent, replies, &p.ui)
	}()
	defer func() { cancel(); <-done }()
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	var pending []byte
	defer func() { clear(pending); clear(p.digits[:]); clear(p.first[:]) }()
	var last string
	var screen screenCheck
	defer screen.clear()
	for {
		var respond chan []byte
		if pending != nil {
			respond = replies
		}
		select {
		case <-ctx.Done():
			return nil
		case event := <-events:
			manager.close()
			clear(pending)
			pending = nil
			p.notify(event)
		case input := <-keys:
			if cmd, ok := strings.CutPrefix(input, "SCREEN "); ok {
				if err := screen.command(cmd, &p, s, out, time.Now()); err != nil {
					return err
				}
				continue
			}
			if screen.pad != nil && !strings.HasPrefix(input, "SIZE ") {
				continue
			}
			if msg := p.input(input, time.Now()); msg != nil {
				if bytes.HasPrefix(msg, []byte("LIST ")) || bytes.Equal(msg, []byte("DELETE")) {
					if p.page == waiting {
						if _, err := io.WriteString(out, p.frame()); err != nil {
							clear(msg)
							return err
						}
					}
					p.local(&manager, s, msg)
				} else {
					pending = msg
				}
			}
		case respond <- pending:
			pending = nil
			continue
		case now := <-tick.C:
			if screen.pad != nil && screen.pad.expire(now) {
				if err := screen.finish(out, "CANCEL"); err != nil {
					return err
				}
			}
			p.expire(now)
			if p.page != status {
				continue
			}
			if !now.Before(p.hintUntil) {
				p.hint = ""
			}
		}
		if p.page != browse && p.page != remove {
			manager.close()
		}
		frame := p.frame()
		if last != frame {
			if _, err := io.WriteString(out, frame); err != nil {
				return err
			}
			last = frame
		}
	}
}
