// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.util.HashMap;
import java.util.Map;

/** Input changes wake an independent sender on receivers with duplex support. */
final class Pad {
    static final int UP = 1, DOWN = 2, LEFT = 4, RIGHT = 8;
    static final int A = 16, B = 32, X = 64, Y = 128;
    static final int L = 256, R = 512, L2 = 1024, R2 = 2048;
    static final int SELECT = 4096, START = 8192, MENU = 16384, L3 = 32768, R3 = 65536;
    // Keyboard directions are converted to analog sticks at the snapshot boundary.
    static final int STICK_UP = 1 << 17, STICK_DOWN = 1 << 18, STICK_LEFT = 1 << 19, STICK_RIGHT = 1 << 20;
    static final int RIGHT_STICK_UP = 1 << 21, RIGHT_STICK_DOWN = 1 << 22,
            RIGHT_STICK_LEFT = 1 << 23, RIGHT_STICK_RIGHT = 1 << 24;
    static final int SIZE = 8;
    private static final int BUTTONS = (1 << 17) - 1;

    private static final class Device {
        int keys, motion, pressed;
        final byte[] axes = new byte[4];
    }

    private final Map<Integer, Device> devices = new HashMap<>();
    private boolean enabled;

    synchronized void enable(boolean on) {
        enabled = on;
        if (!on) devices.clear();
        notifyAll();
    }

    synchronized void remove(int id) { devices.remove(id); notifyAll(); }

    synchronized boolean button(int id, int bit, boolean down) {
        if (!enabled || bit == 0) return false;
        Device state = devices.computeIfAbsent(id, ignored -> new Device());
        if (down) {
            state.pressed |= bit & ~state.keys; // Keep taps shorter than one frame.
            state.keys |= bit;
        } else state.keys &= ~bit;
        notifyAll();
        return true;
    }

    synchronized boolean motion(int id, int buttons, byte lx, byte ly, byte rx, byte ry) {
        if (!enabled) return false;
        Device state = devices.computeIfAbsent(id, ignored -> new Device());
        state.pressed |= buttons & ~state.motion;
        state.motion = buttons;
        state.axes[0] = lx;
        state.axes[1] = ly;
        state.axes[2] = rx;
        state.axes[3] = ry;
        notifyAll();
        return true;
    }

    static byte axis(float value, float flat) {
        if (Math.abs(value) <= Math.max(.12f, flat)) return 0;
        return (byte) Math.round(Math.max(-1f, Math.min(1f, value)) * 127f);
    }

    private static byte direction(int keys, int minus, int plus, byte fallback) {
        if ((keys & (minus | plus)) == 0) return fallback;
        return (byte) (((keys & plus) != 0 ? 127 : 0) - ((keys & minus) != 0 ? 127 : 0));
    }

    synchronized boolean snapshot(byte[] report) {
        if (!enabled) return false;
        int bits = 0;
        report[4] = report[5] = report[6] = report[7] = 0;
        for (Device device : devices.values()) {
            bits |= device.keys | device.motion | device.pressed;
            device.pressed = 0;
            for (int i = 0; i < 4; i++) {
                if (Math.abs(device.axes[i]) > Math.abs(report[i + 4])) report[i + 4] = device.axes[i];
            }
        }
        report[4] = direction(bits, STICK_LEFT, STICK_RIGHT, report[4]);
        report[5] = direction(bits, STICK_UP, STICK_DOWN, report[5]);
        report[6] = direction(bits, RIGHT_STICK_LEFT, RIGHT_STICK_RIGHT, report[6]);
        report[7] = direction(bits, RIGHT_STICK_UP, RIGHT_STICK_DOWN, report[7]);
        bits &= BUTTONS;
        for (int i = 0; i < 4; i++) report[i] = (byte) (bits >>> (i * 8));
        return true;
    }
}
