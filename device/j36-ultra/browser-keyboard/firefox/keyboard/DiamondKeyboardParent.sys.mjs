// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
export class DiamondKeyboardParent extends JSWindowActorParent {
    receiveMessage({ name, data }) {
        if (name !== "focus" || (data !== "P" && data !== "T")) return;
        return IOUtils.writeUTF8("/tmp/home/keyboard-request", data, { mode: "overwrite" });
    }
}
