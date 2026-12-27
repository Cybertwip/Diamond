// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.hardware.input.InputManager;
import android.hardware.usb.UsbDevice;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import static android.view.KeyEvent.*;
import static android.view.MotionEvent.*;

/** Android routes supported wired GIP and USB/Bluetooth HID controllers through InputDevice. */
final class AndroidInput implements InputManager.InputDeviceListener {
    final Pad pad = new Pad();
    private final InputManager manager;
    private final Runnable refresh;
    boolean gamepad = true, keyboard = true;
    String padName, wiredName, keyboardName;
    private boolean focused;

    AndroidInput(InputManager manager, Runnable refresh) {
        this.manager = manager;
        this.refresh = refresh;
    }

    void start() {
        manager.registerInputDeviceListener(this, null);
        scan();
    }

    void stop() {
        focus(false);
        manager.unregisterInputDeviceListener(this);
    }

    static boolean isPad(InputDevice device) {
        return device != null && !device.isVirtual()
                && (device.supportsSource(InputDevice.SOURCE_GAMEPAD)
                || device.supportsSource(InputDevice.SOURCE_JOYSTICK));
    }

    static boolean isKeyboard(InputDevice device) {
        return device != null && !device.isVirtual() && device.isExternal()
                && device.supportsSource(InputDevice.SOURCE_KEYBOARD)
                && device.getKeyboardType() == InputDevice.KEYBOARD_TYPE_ALPHABETIC;
    }

    boolean owns(UsbDevice usb) {
        for (int id : manager.getInputDeviceIds()) {
            InputDevice device = manager.getInputDevice(id);
            if (isPad(device) && device.getVendorId() == usb.getVendorId()
                    && device.getProductId() == usb.getProductId()) return true;
        }
        return false;
    }

    private void scan() {
        padName = keyboardName = null;
        for (int id : manager.getInputDeviceIds()) {
            InputDevice device = manager.getInputDevice(id);
            if (isPad(device)) padName = device.getName();
            if (isKeyboard(device)) keyboardName = device.getName();
        }
        focus(focused);
        refresh.run();
    }

    @Override public void onInputDeviceAdded(int id) { scan(); }
    @Override public void onInputDeviceRemoved(int id) { pad.remove(id); scan(); }
    @Override public void onInputDeviceChanged(int id) { pad.remove(id); scan(); }

    void focus(boolean active) {
        focused = active;
        pad.enable(active && ((gamepad && (padName != null || wiredName != null))
                || (keyboard && keyboardName != null)));
    }

    static int controller(int key) {
        switch (key) {
            case KEYCODE_DPAD_UP: return Pad.UP;
            case KEYCODE_DPAD_DOWN: return Pad.DOWN;
            case KEYCODE_DPAD_LEFT: return Pad.LEFT;
            case KEYCODE_DPAD_RIGHT: return Pad.RIGHT;
            case KEYCODE_BUTTON_A: return Pad.A;
            case KEYCODE_BUTTON_B: return Pad.B;
            case KEYCODE_BUTTON_X: return Pad.X;
            case KEYCODE_BUTTON_Y: return Pad.Y;
            case KEYCODE_BUTTON_L1: return Pad.L;
            case KEYCODE_BUTTON_R1: return Pad.R;
            case KEYCODE_BUTTON_L2: return Pad.L2;
            case KEYCODE_BUTTON_R2: return Pad.R2;
            case KEYCODE_BUTTON_SELECT: return Pad.SELECT;
            case KEYCODE_BUTTON_START: return Pad.START;
            case KEYCODE_BUTTON_MODE: case KEYCODE_MENU: return Pad.MENU;
            case KEYCODE_BUTTON_THUMBL: return Pad.L3;
            case KEYCODE_BUTTON_THUMBR: return Pad.R3;
            default: return 0;
        }
    }

    static int keyboard(int key) {
        switch (key) {
            case KEYCODE_T: return Pad.UP;
            case KEYCODE_W: return Pad.STICK_UP;
            case KEYCODE_G: return Pad.DOWN;
            case KEYCODE_S: return Pad.STICK_DOWN;
            case KEYCODE_F: return Pad.LEFT;
            case KEYCODE_A: return Pad.STICK_LEFT;
            case KEYCODE_H: return Pad.RIGHT;
            case KEYCODE_D: return Pad.STICK_RIGHT;
            case KEYCODE_J: return Pad.A;
            case KEYCODE_K: return Pad.B;
            case KEYCODE_U: return Pad.X;
            case KEYCODE_I: return Pad.Y;
            case KEYCODE_Q: return Pad.L;
            case KEYCODE_E: return Pad.R;
            case KEYCODE_1: return Pad.L2;
            case KEYCODE_3: return Pad.R2;
            case KEYCODE_Z: return Pad.L3;
            case KEYCODE_X: return Pad.R3;
            case KEYCODE_ENTER: return Pad.START;
            case KEYCODE_DEL: return Pad.SELECT;
            case KEYCODE_TAB: return Pad.MENU;
            case KEYCODE_DPAD_UP: return Pad.RIGHT_STICK_UP;
            case KEYCODE_DPAD_DOWN: return Pad.RIGHT_STICK_DOWN;
            case KEYCODE_DPAD_LEFT: return Pad.RIGHT_STICK_LEFT;
            case KEYCODE_DPAD_RIGHT: return Pad.RIGHT_STICK_RIGHT;
            default: return 0;
        }
    }

    boolean key(KeyEvent event) {
        if (!focused || (event.getAction() != KeyEvent.ACTION_DOWN && event.getAction() != KeyEvent.ACTION_UP))
            return false;
        InputDevice device = event.getDevice();
        int bit = 0;
        if (gamepad && isPad(device)) bit = controller(event.getKeyCode());
        if (bit == 0 && keyboard && isKeyboard(device)) bit = keyboard(event.getKeyCode());
        return pad.button(event.getDeviceId(), bit, event.getAction() == KeyEvent.ACTION_DOWN && !event.isCanceled());
    }

    private static byte axis(MotionEvent event, int axis) {
        InputDevice.MotionRange range = event.getDevice().getMotionRange(axis, event.getSource());
        if (range == null) return 0;
        float scale = Math.max(Math.abs(range.getMin()), Math.abs(range.getMax()));
        if (scale == 0) return 0;
        return Pad.axis(event.getAxisValue(axis) / scale, range.getFlat() / scale);
    }

    boolean motion(MotionEvent event) {
        if (!focused || !gamepad || !event.isFromSource(InputDevice.SOURCE_JOYSTICK)
                || event.getActionMasked() != MotionEvent.ACTION_MOVE || !isPad(event.getDevice())) return false;
        int bits = 0;
        float x = event.getAxisValue(AXIS_HAT_X), y = event.getAxisValue(AXIS_HAT_Y);
        if (x < -.5f) bits |= Pad.LEFT;
        if (x > .5f) bits |= Pad.RIGHT;
        if (y < -.5f) bits |= Pad.UP;
        if (y > .5f) bits |= Pad.DOWN;
        if (Math.max(event.getAxisValue(AXIS_LTRIGGER), event.getAxisValue(AXIS_BRAKE)) > .5f) bits |= Pad.L2;
        if (Math.max(event.getAxisValue(AXIS_RTRIGGER), event.getAxisValue(AXIS_GAS)) > .5f) bits |= Pad.R2;
        boolean standard = event.getDevice().getMotionRange(AXIS_Z, event.getSource()) != null
                && event.getDevice().getMotionRange(AXIS_RZ, event.getSource()) != null;
        return pad.motion(event.getDeviceId(), bits, axis(event, AXIS_X), axis(event, AXIS_Y),
                axis(event, standard ? AXIS_Z : AXIS_RX), axis(event, standard ? AXIS_RZ : AXIS_RY));
    }
}
