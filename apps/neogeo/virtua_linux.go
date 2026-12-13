//go:build !android

package main

import (
	"fmt"
	"github.com/jezek/xgb"
	x "github.com/jezek/xgb/xproto"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

func launch(root, slug string, args []string) error {
	exe, err := executable(root, slug, runtimeArch())
	if err != nil {
		return err
	}
	if err = os.Chdir(filepath.Dir(filepath.Dir(exe))); err != nil {
		return err
	}
	return syscall.Exec(exe, append([]string{slug}, args...), os.Environ())
}
func main() {
	root := "/tmp/diamond-neogeo"
	if len(os.Args) == 2 && os.Args[1] == "--library" {
		writeLibrary(os.Stdout, root, runtimeArch(), signingPublic)
		return
	}
	if st, err := os.Lstat(root); os.Getenv("DIAMOND_NEOGEO_SD") != "1" || err != nil || !st.IsDir() {
		root = ""
	}
	// The built-in launcher remains available when the card is removed.
	if m, _, err := current(root, "neogeo", runtimeArch(), signingPublic); err == nil && newer(m.Version, storeVersion) {
		if err = launch(root, "neogeo", os.Args[1:]); err != nil {
			fmt.Fprintln(os.Stderr, err)
		}
	}
	if len(os.Args) > 1 {
		if len(os.Args) != 3 || os.Args[1] != "--play" || os.Args[2] == "neogeo" || !slugPattern.MatchString(os.Args[2]) {
			os.Exit(2)
		}
		if err := launch(root, os.Args[2], nil); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
	}
	start(root)
	conn, err := xgb.NewConn()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return
	}
	defer conn.Close()
	screen := x.Setup(conn).DefaultScreen(conn)
	w, h := screen.WidthInPixels, screen.HeightInPixels
	win, _ := x.NewWindowId(conn)
	gc, _ := x.NewGcontextId(conn)
	x.CreateWindow(conn, screen.RootDepth, win, screen.Root, 0, 0, w, h, 0, x.WindowClassInputOutput, screen.RootVisual, x.CwEventMask, []uint32{x.EventMaskExposure | x.EventMaskKeyPress | x.EventMaskButtonPress | x.EventMaskStructureNotify})
	x.ChangeProperty(conn, x.PropModeReplace, win, x.AtomWmName, x.AtomString, 8, 6, []byte("NeoGeo"))
	x.CreateGC(conn, gc, x.Drawable(win), 0, nil)
	x.MapWindow(conn, win)
	x.SetInputFocus(conn, x.InputFocusPointerRoot, win, x.TimeCurrentTime)
	for {
		for {
			ev, err := conn.PollForEvent()
			if err != nil {
				return
			}
			if ev == nil {
				break
			}
			switch e := ev.(type) {
			case x.ExposeEvent:
				app.Lock()
				app.dirty = true
				app.Unlock()
			case x.ConfigureNotifyEvent:
				w, h = e.Width, e.Height
			case x.DestroyNotifyEvent:
				return
			case x.ButtonPressEvent:
				if e.Detail == 1 {
					pointer(int(e.EventX), int(e.EventY))
				} else if e.Detail == 3 {
					key(1)
				}
			case x.KeyPressEvent:
				key(map[x.Keycode]int{9: 1, 113: 2, 114: 3, 111: 4, 116: 5, 36: 6, 65: 6, 23: 7}[e.Detail])
			}
		}
		select {
		case a := <-actions:
			if a == "close" {
				return
			}
			if strings.HasPrefix(a, "play:") {
				if err := launch(root, a[5:], nil); err != nil {
					app.Lock()
					app.status = "Game could not start"
					app.dirty = true
					app.Unlock()
				}
			}
		default:
		}
		if im := app.frame(int(w), int(h)); im != nil {
			pixels := im.Pix
			for i := 0; i < len(pixels); i += 4 {
				pixels[i], pixels[i+2] = pixels[i+2], pixels[i]
			}
			stride := 4 * int(w)
			for y := 0; y < int(h); {
				n := min(int(h)-y, 240000/stride)
				x.PutImage(conn, x.ImageFormatZPixmap, x.Drawable(win), gc, w, uint16(n), 0, int16(y), 0, screen.RootDepth, pixels[y*stride:(y+n)*stride])
				y += n
			}
		}
		time.Sleep(30 * time.Millisecond)
	}
}
