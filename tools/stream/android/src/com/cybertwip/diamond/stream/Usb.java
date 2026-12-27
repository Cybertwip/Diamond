// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.GeneralSecurityException;
import java.util.function.Consumer;

/** Only claim the Debug CDC-ACM interfaces. Leave mass storage to Android. */
final class Usb {
    private UsbInterface control, data;
    private UsbEndpoint rx, tx;
    private UsbDeviceConnection connection;

    static boolean matches(UsbDevice device) {
        return device.getVendorId() == 0x1d6b && device.getProductId() == 0x0106
                && ("Diamond-Debug".equals(device.getProductName()) || "Diamond_Debug".equals(device.getProductName()));
    }

    StreamLink connect(UsbManager manager, UsbDevice device, Identity host, Consumer<String> prompt)
            throws IOException, GeneralSecurityException, InterruptedException {
        if (!matches(device) || !manager.hasPermission(device)) throw new IOException("USB permission is required.");
        for (int i = 0; i < device.getInterfaceCount(); i++) {
            UsbInterface part = device.getInterface(i);
            if (part.getInterfaceClass() == UsbConstants.USB_CLASS_COMM && part.getInterfaceSubclass() == 2)
                control = part;
            if (part.getInterfaceClass() == UsbConstants.USB_CLASS_CDC_DATA) data = part;
        }
        if (control == null || data == null) throw new IOException("Enable USB Debug in J36 PC Mode.");
        for (int i = 0; i < data.getEndpointCount(); i++) {
            UsbEndpoint ep = data.getEndpoint(i);
            if (ep.getType() != UsbConstants.USB_ENDPOINT_XFER_BULK) continue;
            if (ep.getDirection() == UsbConstants.USB_DIR_IN) rx = ep;
            else tx = ep;
        }
        if (rx == null || tx == null) throw new IOException("USB Debug endpoints are missing.");
        connection = manager.openDevice(device);
        if (connection == null) throw new IOException("Could not open the USB handheld.");
        try {
            if (!connection.claimInterface(control, true) || !connection.claimInterface(data, true))
                throw new IOException("USB Debug is busy.");
            // SET_LINE_CODING for 115200 8N1, then SET_CONTROL_LINE_STATE for DTR and RTS.
            byte[] line = {0, (byte) 0xc2, 1, 0, 0, 0, 8};
            if (connection.controlTransfer(0x21, 0x20, 0, control.getId(), line, line.length, 2000) != line.length
                    || connection.controlTransfer(0x21, 0x22, 3, control.getId(), null, 0, 2000) < 0)
                throw new IOException("Could not configure USB Debug.");
            MixDebug link = new MixDebug(new Reader(), new Writer());
            link.pair(host, prompt);
            return link;
        } catch (IOException | GeneralSecurityException | InterruptedException | RuntimeException e) {
            connection.close();
            throw e;
        }
    }

    private final class Reader extends InputStream {
        // Reading a single header byte directly would discard the rest of the USB packet.
        private final byte[] first = new byte[rx.getMaxPacketSize()];
        private int pos, limit;

        private int transfer(byte[] dst, int offset, int size) throws IOException {
            long start = System.nanoTime();
            do {
                if (Thread.currentThread().isInterrupted()) throw new IOException("Stopped");
                int n = connection.bulkTransfer(rx, dst, offset, Math.min(size, 16384), 250);
                if (n > 0) return n;
            } while (System.nanoTime() - start < 3000000000L);
            throw new IOException("USB timed out. Check the cable and USB Debug mode.");
        }

        @Override public int read() throws IOException {
            if (pos == limit) {
                limit = transfer(first, 0, first.length);
                pos = 0;
            }
            return first[pos++] & 255;
        }

        @Override public int read(byte[] dst, int offset, int length) throws IOException {
            if (length == 0) return 0;
            if (pos == limit) return transfer(dst, offset, length);
            int n = Math.min(limit - pos, length);
            System.arraycopy(first, pos, dst, offset, n);
            pos += n;
            return n;
        }

        @Override public void close() {
            connection.controlTransfer(0x21, 0x22, 0, control.getId(), null, 0, 250);
            connection.close();
        }
    }

    private final class Writer extends OutputStream {
        @Override public void write(int value) throws IOException { write(new byte[]{(byte) value}); }

        @Override public void write(byte[] bytes, int offset, int count) throws IOException {
            while (count > 0) {
                int n = connection.bulkTransfer(tx, bytes, offset, count, 1500);
                if (n <= 0) throw new IOException("USB Debug write failed.");
                offset += n;
                count -= n;
            }
        }
    }
}
