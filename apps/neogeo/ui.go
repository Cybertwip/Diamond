package main

import (
	_ "embed"
	"fmt"
	"github.com/fogleman/gg"
	"golang.org/x/image/draw"
	"golang.org/x/image/font"
	"golang.org/x/image/font/gofont/gobold"
	"golang.org/x/image/font/gofont/goregular"
	"golang.org/x/image/font/opentype"
	"image"
	"image/color"
	"math"
	"runtime"
	"strconv"
	"strings"
)

//go:embed art/logo.png
var mark []byte
var logo = decode(mark)
var regular, _ = opentype.Parse(goregular.TTF)
var bold, _ = opentype.Parse(gobold.TTF)
var fonts = map[int]font.Face{}

const (
	ink    = "#f6f7f9"
	muted  = "#aeb8c7"
	yellow = "#ffcf24"
	blue   = "#4ccafa"
	panel  = "#181c22"
	bg     = "#0b0d11"
)

func col(v string) color.RGBA {
	n, _ := strconv.ParseUint(v[1:], 16, 32)
	return color.RGBA{byte(n >> 16), byte(n >> 8), byte(n), 255}
}

type canvas struct {
	*gg.Context
	*appState
	scale float64
}

func (c canvas) box(x, y, w, h, r float64, col string) {
	c.SetHexColor(col)
	c.DrawRoundedRectangle(x, y, w, h, r)
	c.Fill()
}
func (c canvas) face(size float64, strong bool) {
	n := int(math.Round(size))
	if strong {
		n = -n
	}
	f, ok := fonts[n]
	if !ok {
		t := regular
		if strong {
			t = bold
		}
		f, _ = opentype.NewFace(t, &opentype.FaceOptions{DPI: 72, Size: math.Abs(float64(n)), Hinting: font.HintingFull})
		fonts[n] = f
	}
	c.SetFontFace(f)
}
func (c canvas) text(t string, x, y, sz, width float64, col string, strong bool) {
	c.face(sz, strong)
	c.SetHexColor(col)
	if w, _ := c.MeasureString(t); w > width {
		r := []rune(t)
		for len(r) > 0 && w > width {
			r = r[:len(r)-1]
			t = string(r) + "…"
			w, _ = c.MeasureString(t)
		}
	}
	c.DrawString(t, x, y)
}
func (c canvas) area(action string, x, y, w, h float64) {
	c.hits = append(c.hits, hit{image.Rect(int(x), int(y), int(x+w), int(y+h)), action})
	if c.focus == len(c.hits)-1 {
		c.SetHexColor(blue)
		c.SetLineWidth(2)
		c.DrawRoundedRectangle(x+1, y+1, w-2, h-2, 10*c.scale)
		c.Stroke()
	}
}
func (c canvas) glyph(kind string, x, y, s float64, col string) {
	c.Push()
	defer c.Pop()
	c.Translate(x, y)
	c.Scale(s/24, s/24)
	c.SetHexColor(col)
	c.SetLineWidth(max(1.4, s/12))
	line := func(a, b, d, e float64) { c.DrawLine(a, b, d, e); c.Stroke() }
	switch kind {
	case "Store":
		c.DrawRoundedRectangle(3, 7, 18, 15, 2)
		c.Stroke()
		c.DrawArc(12, 8, 5, math.Pi, 2*math.Pi)
		c.Stroke()
	case "Library":
		for _, x := range []float64{3, 9} {
			c.DrawRoundedRectangle(x, 3, 3, 18, 1)
			c.Stroke()
		}
		line(16, 4, 21, 20)
	case "Updates":
		line(12, 2, 12, 16)
		line(6, 10, 12, 16)
		line(18, 10, 12, 16)
		line(4, 21, 20, 21)
	case "refresh":
		c.DrawArc(12, 12, 8, -.8, 4.74)
		c.Stroke()
		line(18, 2, 18, 8)
		line(18, 8, 12, 8)
	case "link":
		c.DrawCircle(12, 7, 4)
		c.Stroke()
		c.DrawArc(12, 22, 8, math.Pi, 2*math.Pi)
		c.Stroke()
	case "prev":
		line(15, 5, 8, 12)
		line(8, 12, 15, 19)
	case "next":
		line(9, 5, 16, 12)
		line(16, 12, 9, 19)
	case "web":
		line(5, 19, 19, 5)
		line(6, 5, 19, 5)
		line(19, 5, 19, 18)
	case "play":
		c.MoveTo(6, 3)
		c.LineTo(21, 12)
		c.LineTo(6, 21)
		c.ClosePath()
		c.Fill()
	}
}
func (c canvas) picture(im image.Image, x, y, w, h float64) {
	if im == nil {
		im = logo
	}
	dst := image.Rect(int(x), int(y), int(x+w), int(y+h))
	draw.ApproxBiLinear.Scale(c.Image().(*image.RGBA), dst, im, im.Bounds(), draw.Over, nil)
}
func (c canvas) button(action, label, icon string, x, y, w, h float64, primary bool) {
	u := c.scale
	fill, col := "#2a3039", ink
	if primary {
		fill = yellow
		col = bg
	}
	c.box(x, y, w, h, 10*u, fill)
	c.face(15*u, true)
	tw, _ := c.MeasureString(label)
	left := x + (w-tw)*.5
	if icon != "" {
		left += 13 * u
		c.glyph(icon, left-27*u, y+h*.5-10*u, 19*u, col)
	}
	c.text(label, left, y+h*.5+5*u, 15*u, w-12*u, col, true)
	c.area(action, x, y, w, h)
}
func (s *appState) label() string {
	return map[string]string{"windows": "Windows", "android": "Android", "virtua-arm32": "Virtua · ARM32", "virtua-arm64": "Virtua · ARM64"}[s.target]
}
func (s *appState) frame(w, h int) *image.RGBA {
	s.Lock()
	defer s.Unlock()
	if w < 128 || h < 100 || !s.dirty && s.width == w && s.height == h {
		return nil
	}
	s.width = w
	s.height = h
	s.dirty = false
	s.hits = nil
	W, H := float64(w), float64(h)
	u := min(W/1000, H/645)
	c := canvas{gg.NewContext(w, h), s, u}
	c.SetHexColor(bg)
	c.Clear()
	pad := 34 * u
	c.picture(logo, pad, 16*u, 42*u, 42*u)
	c.text("NeoGeo", pad+52*u, 46*u, 26*u, 140*u, ink, true)
	for i, label := range []string{"Store", "Library", "Updates"} {
		x := W/2 + float64(i-1)*132*u - 49*u
		col := muted
		if i == s.page {
			col = ink
			c.box(x-4*u, 70*u, 90*u, 3*u, 1*u, yellow)
		}
		c.glyph(label, x, 26*u, 21*u, col)
		c.text(label, x+30*u, 42*u, 15*u, 86*u, col, true)
		c.area(strconv.Itoa(i), x-10*u, 14*u, 120*u, 48*u)
	}
	c.glyph("refresh", W-pad-160*u, 26*u, 21*u, muted)
	c.area("refresh", W-pad-170*u, 14*u, 42*u, 44*u)
	account := "Link account"
	if s.linked {
		account = "Disconnect"
	}
	c.button("link", account, "link", W-pad-122*u, 18*u, 128*u, 37*u, false)
	c.box(0, 73*u, W, 1, 0, "#272c34")
	caption := s.label()
	if runtime.GOOS == "darwin" {
		caption += "    ›"
	}
	c.text(caption, pad, H-14*u, 13*u, W*.29, blue, true)
	if runtime.GOOS == "darwin" {
		c.area("target", pad, H-40*u, 185*u, 38*u)
	}
	msg := s.status
	if s.loading {
		msg = "Checking Cybertwip…"
	}
	if s.preview && msg == "" {
		msg = "Catalog preview"
	}
	if s.busy {
		msg = s.progress
	}
	c.text(msg, W*.29, H-14*u, 13*u, W*.48, yellow, false)
	c.text("cybertwip.com", W-pad-98*u, H-14*u, 13*u, 110*u, muted, false)
	top := 94 * u
	if len(s.list) > 0 {
		c.store(pad, top, W-2*pad, H-top-44*u)
	} else {
		x := W / 2
		cartridge(c.Context, x, H*.36, 150*u, -.48, logo)
		title := []string{"No releases for this device", "Your library is empty", "You're up to date"}[s.page]
		if s.loading {
			title = "Checking the store…"
		}
		c.face(26*u, true)
		tw, _ := c.MeasureString(title)
		c.text(title, x-tw*.5, H*.58, 26*u, W*.9, ink, true)
		label, action := "Browse store", "0"
		if s.page == 0 {
			label, action = "Refresh", "refresh"
		}
		if s.page == 1 && !s.linked {
			label, action = "Link account", "link"
		}
		c.button(action, label, "", x-85*u, H*.65, 170*u, 43*u, true)
	}
	if s.confirm || s.showCode {
		c.dialog(W, H)
	}
	return c.Image().(*image.RGBA)
}
func (c canvas) store(x, y, w, h float64) {
	s := c.appState
	u := c.scale
	bh := h - 216*u
	g := s.list[s.selected]
	backdrop := gg.NewRadialGradient(x+w*.77, y+bh*.5, 0, x+w*.77, y+bh*.5, w*.55)
	backdrop.AddColorStop(0, col("#355062"))
	backdrop.AddColorStop(.55, col("#1a2836"))
	backdrop.AddColorStop(1, col("#171b23"))
	c.SetFillStyle(backdrop)
	c.DrawRoundedRectangle(x, y, w, bh, 18*u)
	c.Fill()
	for j := 0; j < 4; j++ {
		c.SetRGBA(0.57, .82, 1, .1)
		c.SetLineWidth(1)
		c.DrawEllipse(x+w*.77, y+bh*.8, w*(.12+float64(j)*.026), u*(17+float64(j)*5))
		c.Stroke()
	}
	c.SetRGBA(0, 0, 0, .42)
	c.DrawEllipse(x+w*.77, y+bh*.8, w*.112, u*17)
	c.Fill()
	cartridge(c.Context, x+w*.77, y+bh*.48, min(bh*.79, w*.31), -.43+.06*float64(s.selected%4), s.covers[g.Slug])
	left := x + 32*u
	badge := strings.ToUpper(g.Studio)
	if badge == "" {
		badge = "NEOGEO  /  " + strings.ToUpper(s.label())
	}
	c.text(badge, left, y+43*u, 13*u, w*.5, yellow, true)
	sz := 44 * u
	for sz > 21*u {
		c.face(sz, true)
		if tw, _ := c.MeasureString(g.Title); tw <= w*.55 {
			break
		}
		sz -= u
	}
	c.text(g.Title, left, y+96*u, sz, w*.55, ink, true)
	c.face(16*u, false)
	for j, line := range c.WordWrap(g.Blurb, w*.5) {
		if j >= 3 || float64(133+j*23)*u > bh-80*u {
			break
		}
		c.text(line, left, y+float64(133+j*23)*u, 16*u, w*.51, muted, false)
	}
	label, action := s.primary(g)
	icon := "Updates"
	switch action {
	case "web", "play", "link":
		icon = action
	}
	c.button(action, label, icon, left, y+bh-74*u, 206*u, 46*u, true)
	detail := strings.ToUpper(g.Format)
	if g.Version != "" {
		detail += "   ·   " + g.Version
	}
	if g.Size > 0 {
		detail += fmt.Sprintf("   ·   %.1f MB", float64(g.Size)/(1<<20))
	}
	if s.preview {
		detail = "Preview only"
	}
	c.text(detail, left+226*u, y+bh-46*u, 13*u, w*.29, muted, false)
	c.area("next", x+w*.58, y, w*.42, bh)
	base := y + bh + 37*u
	heading := []string{"Explore", "Your games", "Available updates"}[s.page]
	c.text(heading, x, base, 21*u, w*.45, ink, true)
	c.text(fmt.Sprintf("%02d  /  %02d", s.selected+1, len(s.list)), x+w-156*u, base-2*u, 13*u, 76*u, muted, true)
	for i, dir := range []string{"prev", "next"} {
		xx := x + w - float64(69-i*38)*u
		c.glyph(dir, xx, base-20*u, 21*u, ink)
		c.area(dir, xx-8*u, base-28*u, 36*u, 36*u)
	}
	n := max(4, int(w/(153*u)))
	n = min(n, 7, max(4, len(s.list)))
	if s.selected < s.offset {
		s.offset = s.selected
	}
	if s.selected >= s.offset+n {
		s.offset = s.selected - n + 1
	}
	gap := 14 * u
	cw := (w - gap*float64(n-1)) / float64(n)
	for i := s.offset; i < min(len(s.list), s.offset+n); i++ {
		d := s.list[i]
		xx := x + float64(i-s.offset)*(cw+gap)
		yy := base + 18*u
		fill := panel
		if s.selected == i {
			fill = "#242b35"
		}
		c.box(xx, yy, cw, 151*u, 12*u, fill)
		if s.selected == i {
			c.SetHexColor(yellow)
			c.SetLineWidth(2 * u)
			c.DrawRoundedRectangle(xx, yy, cw, 151*u, 12*u)
			c.Stroke()
		}
		a := s.covers[d.Slug]
		if a == nil {
			a = logo
		}
		iw := min(cw-24*u, 108*u*float64(a.Bounds().Dx())/float64(a.Bounds().Dy()))
		c.picture(a, xx+(cw-iw)/2, yy+9*u, iw, 108*u)
		c.text(d.Title, xx+11*u, yy+138*u, 13*u, cw-22*u, ink, true)
		c.area("item"+strconv.Itoa(i), xx, yy, cw, 151*u)
	}
}
func (c canvas) dialog(w, h float64) {
	c.hits = nil
	c.SetRGBA(0, 0, 0, .76)
	c.DrawRectangle(0, 0, w, h)
	c.Fill()
	u := c.scale
	x, y := w/2-231*u, h/2-133*u
	c.box(x, y, 462*u, 266*u, 17*u, panel)
	x += 27 * u
	y += 39 * u
	title, msg, body, action, label := "Link your account", "Enter this code at cybertwip.com/neogeo", c.code, "openlink", "Open site"
	if body == "" {
		body = "Requesting code…"
	}
	if c.confirm && c.selected < len(c.list) {
		game := c.list[c.selected]
		title = "Confirm installation"
		msg = "The system installer will ask you to approve."
		if isVirtua() {
			msg = "Install the signed package on your SD card."
		}
		body = game.Title + "   ·   " + game.Version
		action = "yes"
		label = "Install"
	}
	c.text(title, x, y, 23*u, 405*u, ink, true)
	c.text(msg, x, y+39*u, 16*u, 406*u, muted, false)
	c.text(body, x, y+105*u, 26*u, 405*u, yellow, true)
	c.button("cancel", "Cancel", "", x, y+148*u, 146*u, 48*u, false)
	if !isVirtua() || c.confirm {
		c.button(action, label, "", x+248*u, y+148*u, 155*u, 48*u, true)
	}
}
func (s *appState) act(a string) {
	s.dirty = true
	s.focus = -1
	if s.busy {
		return
	}
	if s.showCode || s.confirm {
		if a == "openlink" {
			actions <- origin + "/neogeo"
			return
		}
		if a == "yes" && s.confirm && s.selected < len(s.list) {
			s.download(s.list[s.selected])
		}
		if s.showCode && !s.linked {
			s.token = ""
		}
		s.confirm = false
		s.showCode = false
		return
	}
	s.status = ""
	switch a {
	case "0", "1", "2":
		s.page, _ = strconv.Atoi(a)
		s.selected = 0
		s.offset = 0
		s.relist()
	case "link":
		s.link()
	case "refresh":
		s.refresh()
	case "target":
		if runtime.GOOS != "darwin" {
			return
		}
		for i, t := range targets {
			if t == s.target {
				s.target = targets[(i+1)%len(targets)]
				break
			}
		}
		s.loading = false
		s.catalog = previewGames()
		s.preview = true
		s.relist()
		s.refresh()
	case "prev", "next":
		if len(s.list) > 0 {
			step := 1
			if a == "prev" {
				step = -1
			}
			s.selected = (s.selected + len(s.list) + step) % len(s.list)
		}
	case "back":
		actions <- "close"
	default:
		if strings.HasPrefix(a, "item") {
			i, _ := strconv.Atoi(a[4:])
			if i >= 0 && i < len(s.list) {
				s.selected = i
			}
			return
		}
		if s.selected >= len(s.list) {
			return
		}
		g := s.list[s.selected]
		switch a {
		case "play":
			actions <- "play:" + g.Slug
		case "web":
			addr := origin + "/games/" + g.Slug
			if isVirtua() {
				s.status = strings.TrimPrefix(addr, "https://")
			} else {
				actions <- addr
			}
		case "install":
			s.confirm = true
		case "run":
			actions <- s.filename(s.installed[g.Slug])
		}
	}
}
func pointer(x, y int) {
	app.Lock()
	defer app.Unlock()
	for _, b := range app.hits {
		if image.Pt(x, y).In(b.rect) {
			app.act(b.action)
			return
		}
	}
}
func key(k int) {
	app.Lock()
	defer app.Unlock()
	switch k {
	case 1:
		app.act("back")
	case 2, 3:
		if !app.confirm && !app.showCode {
			if k == 2 {
				app.act("prev")
			} else {
				app.act("next")
			}
		}
	case 4, 5, 7:
		if len(app.hits) > 0 {
			delta := 1
			if k == 4 {
				delta = -1
			}
			app.focus = (max(app.focus, -1) + delta + len(app.hits)) % len(app.hits)
			app.dirty = true
		}
	case 6:
		if app.focus >= 0 && app.focus < len(app.hits) {
			app.act(app.hits[app.focus].action)
		} else if app.confirm || app.showCode {
			app.act("cancel")
		} else if app.selected < len(app.list) {
			_, a := app.primary(app.list[app.selected])
			app.act(a)
		}
	}
}
