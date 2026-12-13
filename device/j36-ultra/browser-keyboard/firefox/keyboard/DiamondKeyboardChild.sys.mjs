// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
export class DiamondKeyboardChild extends JSWindowActorChild {
    handleEvent(event) {
        const node = event.composedTarget || event.target;
        if (!event.isTrusted || !node || node.disabled || node.readOnly) return;
        if (!(node.isContentEditable || node.localName === "textarea" ||
              (node.localName === "input" && /^(text|url|tel|email|password|search|number)$/.test(node.type)))) return;
        this.sendAsyncMessage("focus", node.type === "password" ? "P" : "T");
    }
}
