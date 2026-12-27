// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package com.cybertwip.diamond.stream;

import java.io.Closeable;
import java.io.IOException;

interface StreamLink extends Closeable {
    int pull(byte[] packet) throws IOException;
}
