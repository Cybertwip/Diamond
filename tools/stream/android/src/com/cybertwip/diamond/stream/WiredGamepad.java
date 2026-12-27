// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbManager;
import android.os.Handler;
import android.os.Looper;
import java.io.IOException;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;

/** Android's input stack has priority. Claim at most one additional unbound wired GIP pad. */
final class WiredGamepad {
    static final String PERMISSION = "com.cybertwip.diamond.stream.GIP_PERMISSION";
    private static final int ID = Integer.MIN_VALUE; // Outside Android InputDevice IDs.
    private final Context context;
    private final UsbManager manager;
    private final AndroidInput input;
    private final Runnable refresh;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Runnable poll = this::scan;
    private final Set<String> requested = new HashSet<>();
    private boolean enabled;
    private String pending;
    private Reader reader;
    String status;

    WiredGamepad(Context context, UsbManager manager, AndroidInput input, Runnable refresh) {
        this.context = context;
        this.manager = manager;
        this.input = input;
        this.refresh = refresh;
    }

    void enable(boolean on) {
        if (enabled == on) return;
        enabled = on;
        if (on) ui.post(poll);
        else {
            ui.removeCallbacks(poll);
            requested.clear();
            pending = status = null;
            release();
        }
    }

    private void release() {
        if (reader == null) return;
        reader.interrupt();
        reader = null;
        input.wiredName = null;
        input.pad.remove(ID);
    }

    void permission(String path) {
        if (pending != null && pending.equals(path)) {
            pending = null;
            scan(); // Re-enumerate and check the actual grant, even for immutable pending intents.
        }
    }

    void scan() {
        if (!enabled) return;
        // Some phones deliver USB attach to a matching activity only.
        ui.removeCallbacks(poll);
        ui.postDelayed(poll, 1000);
        Map<String, UsbDevice> devices = manager.getDeviceList();
        requested.retainAll(devices.keySet());
        if (pending != null && !devices.containsKey(pending)) pending = null;
        if (reader != null) {
            UsbDevice device = reader.link.device;
            if (devices.containsKey(device.getDeviceName()) && !input.owns(device)
                    && manager.hasPermission(device)) return;
            release();
        }
        status = null;
        for (UsbDevice device : devices.values()) {
            GipUsb link = GipUsb.find(device);
            if (link == null || input.owns(device)) continue;
            String path = device.getDeviceName();
            if (!manager.hasPermission(device)) {
                if (pending == null && requested.add(path)) {
                    pending = path;
                    Intent intent = new Intent(PERMISSION).setPackage(context.getPackageName()).setIdentifier(path);
                    try {
                        manager.requestPermission(device, PendingIntent.getBroadcast(context, 0, intent,
                                PendingIntent.FLAG_IMMUTABLE));
                    } catch (SecurityException | IllegalArgumentException disconnected) { pending = null; }
                }
                status = pending != null ? "Allow USB access for the controller"
                        : "USB access denied. Toggle gamepads to retry.";
                continue;
            }
            reader = new Reader(link);
            status = "Connecting " + link.name;
            reader.start();
            break;
        }
        refresh.run();
    }

    private final class Reader extends Thread {
        final GipUsb link;
        Reader(GipUsb link) {
            super("Stream wired GIP");
            this.link = link;
        }

        @Override public void run() {
            try (GipUsb connection = link) {
                connection.open(manager);
                Gip gip = new Gip(connection);
                gip.initialize(link.device.getVendorId());
                // Register just once on the main thread before publishing the first held report.
                CountDownLatch ready = new CountDownLatch(1);
                ui.post(() -> {
                    if (reader == this) {
                        status = input.wiredName = link.name;
                        refresh.run();
                    }
                    ready.countDown();
                });
                ready.await();
                while (true) {
                    synchronized (input.pad) {
                        if (isInterrupted()) break;
                        gip.publish(input.pad, ID);
                    }
                    int kind;
                    do { kind = gip.receive(100); } while (kind == Gip.TIMEOUT || kind == Gip.OTHER);
                    if (kind == Gip.ANNOUNCE) break; // The controller restarted. Reopen and initialize.
                }
            } catch (IOException | RuntimeException unavailable) {
                // Permission changes, a competing system driver and unplugging can all interrupt I/O.
            } catch (InterruptedException stopped) {
                interrupt();
            } finally {
                ui.post(() -> {
                    if (reader != this) return;
                    release();
                    status = "Wired controller unavailable. Retrying…";
                    refresh.run();
                });
            }
        }
    }
}
