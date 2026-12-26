// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"fmt"
	"slices"
)

// Keep the catalog on the verifier side as well. A feed may publish many
// app channels at once. Each only needs the runtimes that it actually uses.
const (
	systemRuntime   = "system-runtime"
	launcherRuntime = "launcher-runtime"
	windowsRuntime  = "windows-runtime"
)

var runtimes = []string{systemRuntime, launcherRuntime, windowsRuntime}
var dependencies = map[string][]string{
	"openxcloud":      {systemRuntime},
	"virtua":          {systemRuntime, launcherRuntime},
	"windows":         {systemRuntime, launcherRuntime, windowsRuntime},
	"android-runtime": {systemRuntime, launcherRuntime},
	"aurora-store":    {systemRuntime},
	"music":           {systemRuntime},
	"video":           {systemRuntime},
	"neogeo":          {systemRuntime},
	"camera":          {systemRuntime},
	"books":           {systemRuntime},
	"phone":           {systemRuntime},
	"alice":           {systemRuntime},
	"wi-fi":           {systemRuntime},
}

// Pre-bundle firmware tracked these directories and binaries individually.
// A replacement must be newer than every affected marker. The former Android
// package included the Python launcher shared with Virtua and Windows.
func legacyRuntimes(slug string) []string {
	switch slug {
	case "box86", "box64", "android-runtime":
		return []string{launcherRuntime}
	case "wine", "i386-linux-gnu-libraries", "x86-64-linux-gnu-libraries":
		return []string{windowsRuntime}
	case "diamond-services":
		return []string{systemRuntime, windowsRuntime}
	case "7-zip", "aarch64-linux-gnu-libraries", "arm-linux-gnueabihf-libraries",
		"diamond-app-supervisor", "diamond-input", "diamond-updater",
		"ffplay", "licenses", "python", "runtime-settings", "usr-bin", "usr-lib", "usr-libexec",
		"usr-sbin", "usr-share", "var-lib":
		return []string{systemRuntime}
	}
	return nil
}

func (s *componentInventory) floor(slug string, grouped bool) installedComponent {
	part, ok := s.Components[slug]
	if !ok {
		part.Version = s.Base
	}
	// Existing feeds can still name old components. Never let one undo
	// a newer bundle that owns its files.
	if !grouped {
		for _, group := range legacyRuntimes(slug) {
			if v := s.bundleVersions[group]; v > part.Version {
				part = installedComponent{Version: v}
			}
		}
	}
	return part
}

func (c *client) selectComponents(ctx context.Context, o *offer, high uint64) error {
	if c.componentDir == "" || len(o.Components) == 0 {
		o.Components = nil
		return nil
	}
	state, err := c.installedComponents(high)
	if err != nil {
		return err
	}
	grouped := c.local != nil
	versions := make(map[string]uint64)
	for _, item := range o.Components {
		versions[item.Slug], err = decimal(item.Version)
		if err != nil {
			return err
		}
		grouped = grouped || slices.Contains(runtimes, item.Slug)
	}

	// Older servers only offer separate components. For a bundled offer,
	// validate the complete closure before fetching any payload. A matching
	// app can still need a runtime repair, e.g. after a partial installation.
	wanted := make(map[string]bool)
	for _, item := range o.Components {
		version := versions[item.Slug]
		part := state.floor(item.Slug, grouped)
		if version < part.Version {
			continue
		}
		if grouped {
			deps, public := dependencies[item.Slug]
			if !public {
				continue
			}
			for _, slug := range deps {
				depVersion := versions[slug]
				installed := state.Components[slug]
				if depVersion < version && installed.Version < version {
					return fmt.Errorf("%s is missing its matching %s update", item.Slug, slug)
				}
				if depVersion > installed.Version || depVersion == installed.Version && installed.Content != "" {
					wanted[slug] = true
					wanted[item.Slug] = true // authenticate the requesting app too
				}
			}
		}
		if version > part.Version || grouped && part.Content != "" {
			wanted[item.Slug] = true
		}
	}

	selected := o.Components[:0]
	for _, item := range o.Components {
		if !wanted[item.Slug] {
			continue
		}
		m, err := c.readComponent(ctx, item)
		if err != nil {
			return err
		}
		part := state.floor(item.Slug, grouped)
		content := m.componentContent()
		if m.version == part.Version && part.Content != "" && part.Content != content {
			return fmt.Errorf("%s changed without a version increase", item.Slug)
		}
		if m.version <= part.Version || content == part.Content {
			continue
		}
		selected = append(selected, item)
	}
	o.Components = selected
	if grouped || len(selected) > 0 {
		// Repackaging an unchanged app must never trigger a whole-image
		// replacement, even when all components were skipped.
		o.Apps = nil
	}
	return nil
}
