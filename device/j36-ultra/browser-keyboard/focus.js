/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
(function () {
    var Cc = Components.classes, Ci = Components.interfaces;
    var last = null, lastTime = 0, pending = null;
    function editable(node) {
        if (!node || node.nodeType !== 1 || node.disabled || node.readOnly) return null;
        var tag = node.localName.toLowerCase();
        if (tag === "input") {
            var type = (node.type || "text").toLowerCase();
            return /^(text|password|search|email|url|tel|number)$/.test(type) ? node : null;
        }
        if (tag === "textarea" || tag === "textbox" || node.isContentEditable) return node;
        return null;
    }
    function active() {
        var node = document.commandDispatcher.focusedElement;
        return editable(node) || editable(node && node.inputField);
    }
    function request(event) {
        if (!event.isTrusted) return;
        var node = editable(event.originalTarget) || editable(event.target);
        if (!node) return;
        var now = Date.now();
        if (node === last && now - lastTime < 500) return;
        last = node; lastTime = now;
        if (pending !== null) window.clearTimeout(pending);
        pending = window.setTimeout(function () {
            pending = null;
            var focused = active();
            if (!focused || (focused !== node && focused !== node.inputField &&
                !(node.contains && node.contains(focused)))) return;
            try {
                var file = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
                file.initWithPath("/tmp/home/keyboard-request");
                var stream = Cc["@mozilla.org/network/safe-file-output-stream;1"]
                    .createInstance(Ci.nsIFileOutputStream);
                stream.init(file, 0x02 | 0x08 | 0x20, 384, 0);
                var kind = (focused.type === "password" || node.type === "password") ? "P" : "T";
                stream.write(kind, 1);
                stream.QueryInterface(Ci.nsISafeOutputStream).finish();
            } catch (error) { Components.utils.reportError(error); }
        }, 100);
    }
    window.addEventListener("focus", request, true);
    window.addEventListener("click", request, true);
}());
