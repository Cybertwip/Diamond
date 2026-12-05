// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Xvfb presents a software framebuffer on the handheld.
user_pref("layers.acceleration.disabled", true);
user_pref("webgl.disabled", true);
user_pref("browser.cache.disk.enable", false);
user_pref("browser.cache.memory.capacity", 8192);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.places.smartBookmarksVersion", -1);
user_pref("browser.search.loadFromJars", true);
user_pref("browser.search.jarURIs", "chrome://mixoskeyboard/content/searchplugins/");
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", "/downloads");
// Composite on Xvfb's software surface. Limit content processes on the handheld.
user_pref("gfx.webrender.software", true);
user_pref("layers.acceleration.force-enabled", false);
user_pref("dom.ipc.processCount", 1);
user_pref("dom.ipc.processCount.webIsolated", 1);
user_pref("browser.startup.page", 0);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.download.dir", "/downloads");
