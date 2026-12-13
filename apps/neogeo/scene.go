package main

import (
	"github.com/fogleman/gg"
	"image"
	"image/color"
	"math"
	"sort"
)

// The cartridge is a stack of beveled extrusions. The label shares the front
// face's perspective transform, including depth, when the selection turns.
type point struct{ x, y, z float64 }
type face struct {
	v     [4]point
	tint  color.RGBA
	depth float64
}

func shade(c color.RGBA, l float64) color.RGBA {
	f := func(v byte) byte { return byte(min(255., max(0., float64(v)*l))) }
	return color.RGBA{f(c.R), f(c.G), f(c.B), 255}
}
func cartridge(dc *gg.Context, cx, cy, h, yaw float64, img image.Image) {
	sy, co := math.Sincos(yaw)
	st, ct := math.Sincos(-.145)
	project := func(x, y, z float64) point {
		u, v := x*co+z*sy, z*co-x*sy
		w, d := y*ct-v*st, y*st+v*ct
		f := 1 / (1 - d*.26)
		return point{cx + (u+.065*w)*h*f, cy + (w-.065*u)*h*f, d}
	}
	var faces []face
	box := func(x, y, z, w, b, depth, bevel float64, c color.RGBA) {
		var vs [2][8]point
		outline := [8][2]float64{{bevel, 0}, {w - bevel, 0}, {w, bevel}, {w, b - bevel}, {w - bevel, b}, {bevel, b}, {0, b - bevel}, {0, bevel}}
		for i, p := range outline {
			for layer := 0; layer < 2; layer++ {
				vs[layer][i] = project(x+p[0], y+p[1], z+float64(layer)*depth)
			}
		}
		for i := range outline {
			j := (i + 1) % 8
			a, b, d, e := vs[0][i], vs[0][j], vs[1][j], vs[1][i]
			faces = append(faces, face{[4]point{a, b, d, e}, shade(c, []float64{1.6, 1.45, 1.2, .8, .28, .58, .78, 1.34}[i]), a.z + b.z + d.z + e.z})
		}
		sort.Slice(faces, func(i, j int) bool { return faces[i].depth < faces[j].depth })
		for _, q := range faces {
			for _, v := range q.v {
				dc.LineTo(v.x, v.y)
			}
			dc.ClosePath()
			dc.SetColor(q.tint)
			dc.Fill()
		}
		faces = faces[:0]
		for _, v := range vs[1] {
			dc.LineTo(v.x, v.y)
		}
		dc.ClosePath()
		dc.SetColor(c)
		dc.Fill()
	}
	box(-.36, -.49, -.1, .72, .98, .16, .052, color.RGBA{76, 85, 94, 255})
	box(-.36, -.49, .06, .72, .98, .02, .05, color.RGBA{22, 27, 35, 255})
	box(-.32, -.435, .08, .64, .82, .016, .024, color.RGBA{52, 59, 64, 255})
	box(-.29, .412, .08, .58, .046, .008, .012, color.RGBA{5, 10, 18, 255})
	for k := 0; k < 21; k++ {
		box(-.266+.0255*float64(k), .42, .09, .016, .03, .005, .002, color.RGBA{234, 183, 64, 255})
	}
	for i := 0; i < 5; i++ {
		box(-.15+.061*float64(i), -.478, .08, .042, .019, .004, .003, color.RGBA{79, 89, 97, 255})
	}
	if img == nil {
		img = logo
	}
	src := img.Bounds()
	dst := dc.Image().(*image.RGBA)
	// Scan each horizontal texture line in projected space.
	for y := int(cy - h*.54); y <= int(cy+h*.46); y++ {
		for x := int(cx - h*.43); x <= int(cx+h*.43); x++ {
			dx, dy := (float64(x)-cx)/h, (float64(y)-cy)/h
			u, v := (dx-.065*dy)/1.004225, (dy+.065*dx)/1.004225
			z := (.098 - u*sy + v*st*co) / (ct*co - .26*(u*sy-v*st*co))
			f := 1 - .26*z
			a, b := (u*f*co-(z*ct-v*f*st)*sy+.303)/.606, (v*f*ct+z*st+.418)/.785
			if a < 0 || b < 0 || a >= 1 || b >= 1 {
				continue
			}
			px := img.At(src.Min.X+int(a*float64(src.Dx())), src.Min.Y+int(b*float64(src.Dy())))
			red, green, blue, alpha := px.RGBA()
			if alpha < 1000 {
				continue
			}
			sheen := float64(max(0., 1-math.Abs(a+b*.42-.63+yaw)*4)) * 13
			dst.SetRGBA(x, y, color.RGBA{byte(min(255., float64(red>>8)+sheen)), byte(min(255., float64(green>>8)+sheen)), byte(min(255., float64(blue>>8)+sheen)), 255})
		}
	}
}
