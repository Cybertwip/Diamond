/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Some YouTube responses contain the public results but leave the page empty
 * on UXP. Present those results using ordinary links and the official player. */
(function () {
    "use strict";
    const site = "https://www.youtube.com";
    const videoId = /^[a-zA-Z0-9_-]{11}$/;
    const shown = new WeakMap();

    function pageData(doc, name) {
        const prefix = new RegExp("^\\s*var\\s+" + name + "\\s*=\\s*");
        for (const script of doc.scripts) {
            const value = script.textContent;
            if (!value || value.length > 8 * 1024 * 1024) continue;
            const match = prefix.exec(value);
            if (!match) continue;
            try { return JSON.parse(value.slice(match[0].length).trim().replace(/;$/, "")); }
            catch (_) { return null; }
        }
        return null;
    }

    function label(value) {
        if (!value) return "";
        if (typeof value.simpleText === "string") return value.simpleText;
        if (typeof value.content === "string") return value.content;
        return Array.isArray(value.runs) ? value.runs.map(run => run.text || "").join("") : "";
    }

    function results(data) {
        const pending = [data], items = [], seen = new Set();
        for (let steps = 0; pending.length && steps < 40000 && items.length < 24; steps++) {
            const node = pending.pop();
            if (!node || typeof node !== "object") continue;
            const card = node.videoRenderer || node.compactVideoRenderer || node.videoWithContextRenderer;
            const lockup = node.lockupViewModel;
            let id, title;
            if (card) { id = card.videoId; title = label(card.title || card.headline); }
            else if (lockup && lockup.contentType === "LOCKUP_CONTENT_TYPE_VIDEO") {
                id = lockup.contentId;
                const meta = lockup.metadata && lockup.metadata.lockupMetadataViewModel;
                title = meta && label(meta.title);
            }
            if (typeof id === "string" && videoId.test(id) && title) {
                if (!seen.has(id)) { seen.add(id); items.push({id, title}); }
                continue;
            }
            const keys = Object.keys(node);
            for (let k = keys.length - 1; k >= 0; k--) {
                const child = node[keys[k]];
                if (child && typeof child === "object") pending.push(child);
            }
        }
        return items;
    }

    function nativeContent(doc) {
        // A skeleton thumbnail or an empty custom element can occupy the screen.
        const current = shown.get(doc);
        const video = Array.from(doc.querySelectorAll("video")).find(v => !current || !current.panel.contains(v));
        if (video && video.readyState >= 2 && video.videoWidth > 0) return true;
        const node = doc.querySelector("ytd-video-renderer a#video-title, ytd-rich-grid-media a#video-title-link, " +
            "yt-lockup-view-model h3 a, ytm-video-with-context-renderer h3 a, " +
            "ytd-guide-signin-promo-renderer, yt-playability-error-supported-renderers");
        return node && node.textContent.trim() && node.getBoundingClientRect().height > 0;
    }

    function render(doc) {
        if (!doc || !doc.body ||
            doc !== gBrowser.selectedBrowser.contentDocument) return;
        const uri = new URL(doc.documentURI);
        if (uri.protocol !== "https:" || !["youtube.com","www.youtube.com","m.youtube.com"].includes(uri.host) ||
            !["/","/results","/watch"].includes(uri.pathname)) return;
        const prior = shown.get(doc);
        if (nativeContent(doc)) {
            if (prior) { prior.panel.remove(); shown.delete(doc); }
            return;
        }
        if (prior && prior.url === uri.href) return;
        if (prior) prior.panel.remove();
        // Leave consent, sign-in and other meaningful text on the native page.
        if ((doc.body.innerText || "").trim().length > 80) return;
        const data = pageData(doc, "ytInitialData");
        const player = uri.pathname === "/watch" && pageData(doc, "ytInitialPlayerResponse");
        if (!data && !player) return;
        if (uri.pathname === "/watch" && (doc.readyState === "loading" || doc.querySelector("video[src]"))) return;
        const panel = doc.createElement("main");
        panel.id = "mixos-youtube";
        panel.style.cssText = "position:fixed;inset:0;top:0;left:0;width:100%;height:100%;box-sizing:border-box;" +
            "z-index:2147483647;overflow:auto;padding:14px;background:#fff;color:#181818;font:16px sans-serif";
        function add(parent, tag, text) {
            const el = doc.createElement(tag);
            if (text) el.textContent = text;
            parent.appendChild(el);
            return el;
        }
        const form = add(panel, "form");
        form.action = site + "/results";
        form.method = "get";
        const field = add(form, "input");
        field.type = "search"; field.name = "search_query";
        field.placeholder = "Search YouTube"; field.setAttribute("aria-label", field.placeholder);
        field.value = uri.searchParams.get("search_query") || "";
        add(form, "button", "Search").type = "submit";

        const id = uri.searchParams.get("v");
        if (uri.pathname === "/watch" && id && videoId.test(id)) {
            const status = player && player.playabilityStatus;
            const title = player && player.videoDetails && player.videoDetails.title;
            if (title) add(panel, "h2", title);
            if (status && status.status !== "OK" && status.reason) {
                add(panel, "p", status.reason);
            } else {
                const video = doc.createElement("video");
                const formats = status && status.status === "OK" && player.streamingData && player.streamingData.formats;
                const playable = Array.isArray(formats) && formats.filter(f => {
                    if (typeof f.url !== "string" || !f.audioQuality || !f.height || f.height>480 ||
                        !video.canPlayType(f.mimeType || "")) return false;
                    try {
                        const u = new URL(f.url);
                        return u.protocol === "https:" && !u.username && !u.password && !u.port &&
                               u.hostname.endsWith(".googlevideo.com");
                    } catch (_) { return false; }
                }).sort((a,b) => b.height-a.height)[0];
                if (playable) {
                    video.controls = true;
                    video.src = playable.url;
                    video.style.cssText = "width:100%;max-height:280px";
                    panel.appendChild(video);
                } else {
                // The embed is on YouTube and applies its own playback policies.
                const frame = add(panel, "iframe");
                frame.src = site + "/embed/" + id + "?playsinline=1";
                frame.title = title || "YouTube player";
                frame.setAttribute("allowfullscreen", "");
                frame.style.cssText = "display:block;width:100%;max-width:640px;height:280px;border:0";
                }
            }
        }
        const items = results(data);
        if (items.length) {
            const list = add(panel, "ul");
            for (const item of items) {
                const li = add(list, "li");
                li.style.margin = "10px 0";
                add(li, "a", item.title).href = site + "/watch?v=" + item.id;
            }
        } else if (uri.pathname === "/results") add(panel, "p", "No videos found on this page.");
        doc.body.appendChild(panel);
        shown.set(doc, {url:uri.href, panel});
    }

    function schedule() {
        if (typeof gBrowser === "undefined" || !gBrowser.selectedBrowser) return;
        const doc = gBrowser.selectedBrowser.contentDocument;
        if (!doc || !/^https:\/\/(?:www\.|m\.)?youtube\.com\//.test(doc.documentURI)) return;
        window.setTimeout(() => render(doc), 1500);
    }
    window.addEventListener("DOMContentLoaded", schedule, true);
    window.addEventListener("pageshow", schedule, true);
    window.addEventListener("yt-navigate-finish", schedule, true);
    window.addEventListener("DOMWindowCreated", function (event) {
        const doc = event.originalTarget;
        if (!doc || !/^https:\/\/(?:www\.|m\.)?youtube\.com\/(?:$|results\?)/.test(doc.documentURI)) return;
        for (const ms of [1500,4000,8000,16000]) window.setTimeout(() => render(doc), ms);
    }, true);
}());
