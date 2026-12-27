// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.hardware.usb.UsbRequest;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.concurrent.TimeoutException;

/** One USB Host connection owned by the controller worker, independent of USB Debug. */
final class GipUsb implements Gip.Link, AutoCloseable {
    final UsbDevice device;
    final String name;
    private final UsbInterface port;
    private final UsbEndpoint input, output;
    private final UsbRequest rx = new UsbRequest(), tx = new UsbRequest();
    private final ByteBuffer in, out = ByteBuffer.allocateDirect(64);
    private UsbDeviceConnection connection;
    private boolean claimed, reading, received, writing;

    static GipUsb find(UsbDevice device) {
        int vendor = device.getVendorId();
        String name = Gip.name(vendor, device.getProductId(), device.getProductName());
        if (name == null) return null;
        for (int i = 0; i < device.getInterfaceCount(); ++i) {
            UsbInterface port = device.getInterface(i);
            if (!Gip.matches(vendor, port.getId(), port.getInterfaceClass(), port.getInterfaceSubclass(),
                    port.getInterfaceProtocol())) continue;
            UsbEndpoint rx = null, tx = null;
            for (int j = 0; j < port.getEndpointCount(); ++j) {
                UsbEndpoint ep = port.getEndpoint(j);
                if (ep.getType() != UsbConstants.USB_ENDPOINT_XFER_INT
                        && ep.getType() != UsbConstants.USB_ENDPOINT_XFER_BULK) continue;
                if (ep.getDirection() == UsbConstants.USB_DIR_IN) rx = ep;
                else tx = ep;
            }
            if (rx != null && tx != null) return new GipUsb(device, name, port, rx, tx);
        }
        return null;
    }

    private GipUsb(UsbDevice device, String name, UsbInterface port, UsbEndpoint input, UsbEndpoint output) {
        this.device = device;
        this.name = name;
        this.port = port;
        this.input = input;
        this.output = output;
        in = ByteBuffer.allocateDirect(Math.max(64, input.getMaxPacketSize()));
    }

    void open(UsbManager manager) throws IOException {
        connection = manager.openDevice(device);
        // Leave Android's controllers, HID drivers and headset interfaces alone.
        if (connection == null || !connection.claimInterface(port, false)) throw new IOException("Controller busy");
        claimed = true;
        if ((port.getAlternateSetting() != 0 && !connection.setInterface(port))
                || !rx.initialize(connection, input) || !tx.initialize(connection, output))
            throw new IOException("Could not open controller endpoints");
    }

    @Override public void close() {
        if (connection == null) return;
        if (reading) rx.cancel();
        if (writing) tx.cancel();
        rx.close();
        tx.close();
        if (claimed) connection.releaseInterface(port);
        connection.close();
    }

    private void complete(int timeoutMs) throws IOException, TimeoutException {
        UsbRequest request = connection.requestWait(timeoutMs);
        if (request == rx) {
            reading = false;
            received = true;
        } else if (request == tx) writing = false;
        else throw new IOException("Controller disconnected");
    }

    private void recover(UsbEndpoint ep, int failures) throws IOException, InterruptedException {
        // Android reports a stalled request with zero bytes. CLEAR_FEATURE(ENDPOINT_HALT)
        // only on the affected endpoint. Never reset a device or change configurations.
        if (failures > 8 || connection.controlTransfer(0x02, 1, 0, ep.getAddress(), null, 0, 100) < 0)
            throw new IOException("Controller transfer failed");
        Thread.sleep(8);
    }

    @Override public ByteBuffer read(int timeoutMs) throws IOException, InterruptedException {
        for (int failures = 0; ; ++failures) {
            if (Thread.interrupted()) throw new InterruptedException();
            if (!received) {
                if (!reading) {
                    in.clear();
                    reading = rx.queue(in);
                    if (!reading) throw new IOException("Controller read failed");
                }
                try { complete(timeoutMs); }
                catch (TimeoutException idle) { return null; } // Request remains queued.
            }
            received = false;
            in.flip();
            if (in.hasRemaining()) return in;
            recover(input, failures + 1);
        }
    }

    @Override public void write(byte[] bytes) throws IOException, InterruptedException {
        for (int failures = 0; ; ++failures) {
            if (Thread.interrupted()) throw new InterruptedException();
            out.clear();
            out.put(bytes).flip();
            writing = tx.queue(out);
            if (!writing) throw new IOException("Controller write failed");
            // A read pending from an earlier timeout may complete first. Save it for read().
            try { while (writing) complete(100); }
            catch (TimeoutException timeout) { throw new IOException("Controller write timed out", timeout); }
            if (!out.hasRemaining()) return;
            if (out.position() != 0) throw new IOException("Short controller write");
            recover(output, failures + 1);
        }
    }
}
