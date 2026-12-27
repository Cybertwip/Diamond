// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.Closeable;
import java.io.IOException;

interface StreamLink extends Closeable {
    boolean controls();
    boolean audio();
    boolean duplex();
    void sendInput(byte[] report) throws IOException;
    int pull(byte[] packet, byte[] pad) throws IOException;
}
