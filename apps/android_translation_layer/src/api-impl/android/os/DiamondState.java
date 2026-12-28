// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import java.io.FileInputStream;
import java.io.IOException;

/** @hide Public status from the read-only dashboard mount. Never use as authorization. */
public final class DiamondState {
	private static final String PATH = "/tmp/diamond-alerts/session";
	private static final int INTERACTIVE = 1, LOCKED = 2, CREDENTIAL = 4, ALERTS = 8;
	private static final DiamondState DESKTOP = new DiamondState(INTERACTIVE | ALERTS);
	private final int flags;

	private DiamondState(int flags) {
		this.flags = flags;
	}

	static DiamondState decode(int version, int value) {
		return version == 1 && value >= 0 && value <= 15 ? new DiamondState(value) : DESKTOP;
	}

	public static DiamondState read() {
		try (FileInputStream in = new FileInputStream(PATH)) {
			return decode(in.read(), in.read());
		} catch (IOException | SecurityException unavailable) {
			return DESKTOP;
		}
	}

	public boolean interactive() { return (flags & INTERACTIVE) != 0; }
	public boolean locked() { return (flags & LOCKED) != 0; }
	public boolean secure() { return (flags & CREDENTIAL) != 0; }
	public boolean alerts() { return (flags & ALERTS) != 0; }
}
