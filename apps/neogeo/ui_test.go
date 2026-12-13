package main

import (
	"fmt"
	"image"
	"image/png"
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestStoreScreens(t *testing.T) {
	a := &appState{target: targets[0], preview: true, dirty: true, focus: -1, covers: map[string]image.Image{}}
	if runtime.GOOS == "darwin" {
		a.catalog = previewGames()
		a.covers = app.covers
	}
	if len(a.catalog) == 0 {
		a.catalog = []release{{Title: "NeoGeo", Slug: "neogeo"}}
	}
	a.relist()
	for _, size := range [][2]int{{1140, 740}, {640, 480}, {1024, 600}, {1920, 880}} {
		im := a.frame(size[0], size[1])
		if im == nil || len(a.hits) < 7 {
			t.Fatal("missing store controls")
		}
		for _, hit := range a.hits {
			if !hit.rect.In(im.Bounds()) {
				t.Errorf("outside %v: %v", size, hit)
			}
		}
		if dir := os.Getenv("NEOGEO_TEST_FRAMES"); dir != "" {
			out, err := os.Create(filepath.Join(dir, fmt.Sprintf("store-%d.png", size[0])))
			if err != nil {
				t.Fatal(err)
			}
			err = png.Encode(out, im)
			out.Close()
			if err != nil {
				t.Fatal(err)
			}
		}
		a.act("next")
		a.act("prev")
	}
	a.act("1")
	if a.page != 1 {
		t.Fatal("library")
	}
	a.act("2")
	if a.page != 2 {
		t.Fatal("updates")
	}
}
