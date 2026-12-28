// SPDX-License-Identifier: GPL-3.0-only
package android.net.rtp;

import java.net.InetAddress;
import junit.framework.TestCase;

public class RtpFallbackTest extends TestCase {
	public void testBaseStreamCanBeReconfigured() throws Exception {
		InetAddress loopback = InetAddress.getByAddress(new byte[] {127, 0, 0, 1});
		RtpStream stream = new RtpStream(loopback);
		try {
			assertFalse(stream.isBusy());
			stream.associate(loopback, 5004);
			assertFalse(stream.isBusy());
			stream.setMode(RtpStream.MODE_RECEIVE_ONLY);
			assertEquals(RtpStream.MODE_RECEIVE_ONLY, stream.getMode());
		} finally {
			stream.release();
		}
	}
}
