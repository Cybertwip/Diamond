// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func appFixture(t *testing.T) *fixture {
	t.Helper()
	f := newFixture(t, "j36-ultra", "arm")
	f.componentDir = filepath.Join(t.TempDir(), ".diamond-ctw")
	return f
}

func (f *fixture) factory(text string) {
	f.t.Helper()
	etc := filepath.Join(filepath.Dir(f.componentDir), "etc")
	if err := os.MkdirAll(etc, 0700); err != nil {
		f.t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(etc, "diamond-component-content"), []byte(text), 0600); err != nil {
		f.t.Fatal(err)
	}
}

func (f *fixture) contentID(item component) string {
	raw := f.files[item.path(componentIndex)]
	return fmt.Sprintf("%x", sha256.Sum256(raw[24:len(raw)-ed25519.SignatureSize]))
}

func (f *fixture) sidecar(slug string, version uint64, id string) {
	f.t.Helper()
	path := filepath.Join(f.componentDir, slug+".content")
	if err := os.WriteFile(path, []byte(fmt.Sprintf("%d %s\n", version, id)), 0600); err != nil {
		f.t.Fatal(err)
	}
}

func TestInventoryTracksFactoryAndOverrides(t *testing.T) {
	f := appFixture(t)
	old, newID := strings.Repeat("1", 64), strings.Repeat("2", 64)
	f.factory(fmt.Sprintf("books %s\ncamera %s\nmusic %s\nvirtua %s\n", old, old, old, old))
	f.recordVersion("base", 10)
	f.recordVersion("camera", 11) // verifier predating content tracking
	f.recordVersion("music", 12)
	f.sidecar("music", 11, old) // incomplete sidecar transaction
	f.recordVersion("virtua", 13)
	f.sidecar("virtua", 13, newID)
	s, err := f.installedComponents(13)
	if err != nil {
		t.Fatal(err)
	}
	if len(s.Components) != len(runtimes)+len(dependencies) ||
		s.Components["books"] != (installedComponent{10, old}) ||
		s.Components["camera"] != (installedComponent{11, ""}) ||
		s.Components["music"] != (installedComponent{12, ""}) ||
		s.Components["virtua"] != (installedComponent{13, newID}) {
		t.Fatalf("incorrect installed inventory: %+v", s)
	}
	encoded, err := json.Marshal(s)
	if err != nil || !strings.Contains(string(encoded), `"board":"j36-ultra","arch":"arm","base":"10","high":"13"`) ||
		!strings.Contains(string(encoded), `"virtua":{"version":"13","content":"`+newID+`"}`) {
		t.Fatalf("unexpected wire inventory %s: %v", encoded, err)
	}
	f.sidecar("virtua", 13, strings.Repeat("g", 64))
	if _, err := f.installedComponents(13); err == nil {
		t.Fatal("ignored malformed content marker")
	}
}

func TestInventoryRejectsUntrustedFactory(t *testing.T) {
	id := strings.Repeat("a", 64)
	for _, bad := range []string{"../music " + id + "\n", "music " + strings.ToUpper(id) + "\n", "books " + id + "\nbooks " + id + "\n", "phone " + id} {
		f := appFixture(t)
		f.factory(bad)
		if _, err := f.installedComponents(10); err == nil {
			t.Fatalf("accepted factory inventory %q", bad)
		}
	}
}

func TestLegacyBundleMigration(t *testing.T) {
	ctx := context.Background()
	f := appFixture(t)
	f.recordVersion("base", 2)
	f.recordVersion("usr-lib", 7)
	f.recordVersion("wine", 9)
	f.recordVersion("diamond-services", 10)
	f.recordVersion("box64", 6)
	f.recordVersion("android-runtime", 8)
	s, err := f.installedComponents(10)
	if err != nil || s.Components[systemRuntime].Version != 10 ||
		s.Components[windowsRuntime].Version != 10 || s.Components[launcherRuntime].Version != 8 ||
		s.Components["usr-lib"].Version != 7 {
		t.Fatalf("lost legacy floors: %+v, %v", s, err)
	}
	// A legacy sibling can still advance independently before migration.
	lib := f.signComponent("usr-lib", 8, make([]byte, 20))
	got, err := f.latest(ctx, installed{10, 1})
	if err != nil || !slices.Equal(got.Components, []component{lib}) {
		t.Fatalf("unexpected legacy offer %+v, %v", got, err)
	}
	// Require the signed app and needed runtime. Never let an older
	// replacement bundle roll back the newer individual files.
	f.o = offer{}
	windows := f.signComponent("windows", 9, make([]byte, 20))
	f.signComponent(systemRuntime, 9, make([]byte, 20))
	f.signComponent(windowsRuntime, 9, make([]byte, 20))
	launch := f.signComponent(launcherRuntime, 9, make([]byte, 20))
	got, err = f.latest(ctx, installed{10, 1})
	if err != nil || !slices.Equal(got.Components, []component{windows, launch}) {
		t.Fatalf("unexpected migration offer %+v, %v", got, err)
	}
	f.recordVersion(systemRuntime, 11)
	f.recordVersion(windowsRuntime, 13)
	f.recordVersion(launcherRuntime, 12)
	f.recordVersion("android-runtime", 14)
	f.sidecar("android-runtime", 14, strings.Repeat("a", 64))
	s, err = f.installedComponents(14)
	if err != nil || s.Components[launcherRuntime].Version != 12 {
		t.Fatalf("new Android app incorrectly raised launcher floor: %+v, %v", s, err)
	}
	f.o = offer{}
	for _, slug := range []string{"usr-bin", "box86", "wine", "diamond-services"} {
		f.signComponent(slug, 11, make([]byte, 20))
	}
	if got, err := f.latest(ctx, installed{14, 1}); err != nil || len(got.Components) != 0 {
		t.Fatalf("legacy package passed newer bundle floor %+v, %v", got, err)
	}
}

func TestGroupedUpdateOnlyStagesChangedContent(t *testing.T) {
	ctx := context.Background()
	f := appFixture(t)
	original := f.signComponent("virtua", 5, make([]byte, 50))
	f.o = offer{}
	f.sign(apps, 8, appData(1024, 32, 8))
	app := f.signComponent("virtua", 8, make([]byte, 50))
	system := f.signComponent(systemRuntime, 8, make([]byte, 20))
	launcher := f.signComponent(launcherRuntime, 8, make([]byte, 32))
	unused := f.signComponent(windowsRuntime, 8, make([]byte, 32))
	f.signComponent("usr-bin", 8, make([]byte, 22))
	f.factory(fmt.Sprintf("%s %s\n%s %s\nvirtua %s\n", launcherRuntime, f.contentID(launcher), systemRuntime, f.contentID(system), f.contentID(original)))
	if err := f.check(ctx, installed{5, 1}); err != nil {
		t.Fatal(err)
	}
	o, err := decodeOffer(f.output.Bytes())
	if err != nil || o.Apps != nil || len(o.Components) > 0 || f.calls[unused.path(componentIndex)] != 0 ||
		f.calls[app.path(componentIndex)] != 1 || f.calls[system.path(componentIndex)] != 1 || f.calls[launcher.path(componentIndex)] != 1 {
		t.Fatalf("repacked or orphan update: %+v, requests %v, error %v", o, f.calls, err)
	}
	// A newer system runtime can repair an otherwise identical app.
	f.recordVersion("base", 5)
	f.recordVersion(systemRuntime, 6)
	f.output.Reset()
	if err := f.check(ctx, installed{6, 1}); err != nil {
		t.Fatal(err)
	}
	o, err = decodeOffer(f.output.Bytes())
	if err != nil || o.Apps != nil || !slices.Equal(o.Components, []component{system}) {
		t.Fatalf("incorrect runtime repair: %+v, %v", o, err)
	}
	f.sidecar(systemRuntime, 6, f.contentID(system))
	if _, err := f.confirm(ctx, installed{6, 1}, f.output.String()); err == nil {
		t.Fatal("confirmed a now-unnecessary runtime update")
	}

	// A forged repackage cannot suppress an update by matching the local ID.
	bad := f.files[app.path(componentIndex)]
	bad[len(bad)-1] ^= 1
	f.o.Components[0].SHA256 = fmt.Sprintf("%x", sha256.Sum256(bad))
	f.files[f.o.Components[0].path(componentIndex)] = bad
	if _, err := f.latest(ctx, installed{6, 1}); err == nil {
		t.Fatal("skipped an unsigned app")
	}
}

func TestGroupedDependencyClosure(t *testing.T) {
	for _, depVersion := range []uint64{0, 4, 5, 6} {
		t.Run(fmt.Sprint(depVersion), func(t *testing.T) {
			f := appFixture(t)
			music := f.signComponent("music", 5, make([]byte, 30))
			virtua := f.signComponent("virtua", 5, make([]byte, 30))
			system := f.signComponent(systemRuntime, 5, make([]byte, 30))
			var launcher component
			if depVersion > 0 {
				launcher = f.signComponent(launcherRuntime, depVersion, make([]byte, 30))
			}
			o, err := f.latest(context.Background(), installed{3, 1})
			if depVersion < 5 {
				if err == nil || len(f.calls) != 1 {
					t.Fatal("accepted incomplete dependency set or started downloading it", o, f.calls)
				}
				return
			}
			if err != nil || !slices.Equal(o.Components, []component{music, virtua, system, launcher}) {
				t.Fatalf("failed to include dependencies exactly once: %+v, %v", o, err)
			}
		})
	}
}

func TestGroupedRefusesChangedFilesAtSameVersion(t *testing.T) {
	for _, slug := range []string{"music", systemRuntime} {
		t.Run(slug, func(t *testing.T) {
			f := appFixture(t)
			f.factory(slug + " " + strings.Repeat("f", 64) + "\n")
			f.signComponent("music", 7, make([]byte, 20))
			f.signComponent(systemRuntime, 7, make([]byte, 33))
			if _, err := f.latest(context.Background(), installed{7, 1}); err == nil {
				t.Fatal("accepted a changed signed component at the installed version")
			}
		})
	}
}
