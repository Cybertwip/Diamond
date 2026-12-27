// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"fmt"
	"io"
	"strconv"
	"strings"
	"time"
)

// The screen keypad uses its own display list on the private panel pipe.
// A site request arriving during unlock cannot receive the local PIN or
// turn a keypad press into an approval. Only the result leaves Vault.
type screenCheck struct {
	id  uint64
	pad *panel
}

func (c *screenCheck) clear() {
	if c.pad != nil {
		clear(c.pad.digits[:])
		c.pad = nil
	}
}

func (c *screenCheck) finish(out io.Writer, result string) error {
	c.clear()
	_, err := fmt.Fprintf(out, "SCREEN %d %s\n", c.id, result)
	return err
}

func (c *screenCheck) command(line string, parent *panel, s store, out io.Writer, now time.Time) error {
	raw, input, ok := strings.Cut(line, " ")
	id, err := strconv.ParseUint(raw, 10, 64)
	if !ok || err != nil || id == 0 {
		return nil
	}
	switch input {
	case "RESUME", "DISABLE":
		if id <= c.id {
			return nil
		}
		c.clear()
		c.id = id
		if s.dir == "" || !parent.ready {
			return c.finish(out, "UNAVAILABLE")
		}
		title := "Unlock Diamond"
		if input == "DISABLE" {
			title = "Disable Passcode Lock"
		}
		c.pad = &panel{pad: parent.pad, width: parent.width, height: parent.height, screenTitle: title}
		c.pad.show(managePIN)
		c.pad.expires = now.Add(time.Minute)
	default:
		if id != c.id || c.pad == nil {
			return nil
		}
		if input == "CANCEL" || c.pad.expire(now) {
			return c.finish(out, "CANCEL")
		}
		msg := c.pad.input(input, now)
		if c.pad.page == status {
			return c.finish(out, "CANCEL")
		}
		if msg != nil {
			defer clear(msg)
			pin, submitted := bytes.CutPrefix(msg, []byte("SCREEN "))
			if !submitted {
				return c.finish(out, "CANCEL")
			}
			u, err := s.unlock(pin)
			if err == nil {
				u.clearSecrets()
				return c.finish(out, "OK")
			}
			if err != denied {
				return c.finish(out, "UNAVAILABLE")
			}
			c.pad.show(managePIN)
			c.pad.expires = now.Add(time.Minute)
			c.pad.hint = "Check PIN and retry later."
		}
	}
	_, err = fmt.Fprintf(out, "SCREEN %d FRAME\n%s", id, c.pad.frame())
	return err
}
