// SPDX-License-Identifier: GPL-3.0-only
package android.util;

import android.content.res.Resources;
import java.io.StringReader;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;
import junit.framework.TestCase;
import org.xmlpull.v1.XmlPullParser;

public class RuntimeDiagnosticsTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testReadOnlyProperty() {
		Property<String, Integer> length = new Property<String, Integer>(Integer.class, "length") {
			@Override public Integer get(String value) { return value.length(); }
		};
		assertEquals(Integer.valueOf(2), length.get("hi"));
		try {
			length.set("hi", 1);
			fail();
		} catch (UnsupportedOperationException expected) {
			assertEquals("Property length is read-only", expected.getMessage());
		}
	}

	public void testTagDefinitionsAndXmlAttributes() throws Exception {
		EventLog.Tags tags = new EventLog.Tags();
		tags.read(new StringReader("# comment\n42 item (value|1)\ninvalid\n  23 alarm\n"));
		assertEquals(Integer.valueOf(42), tags.codes.get("item"));
		assertEquals("alarm", tags.names.get(23));
		assertNull(EventLog.getTagName(-42));
		assertEquals(-1, EventLog.getTagCode("never_defined_in_atl"));
		DecompiledXmlResourceParser parser = new DecompiledXmlResourceParser();
		parser.setFeature(XmlPullParser.FEATURE_PROCESS_NAMESPACES, true);
		parser.setInput(new StringReader("<view xmlns:android='http://schemas.android.com/apk/res/android' android:id='42' plain='11'/>"));
		assertEquals(XmlPullParser.START_TAG, parser.nextTag());
		assertEquals(2, parser.getAttributeCount());
		assertEquals("42", parser.getAttributeValue(0));
		assertEquals(Resources.getSystem().getIdentifier("id", "attr", "android"), parser.getAttributeNameResource(0));
		assertEquals(0, parser.getAttributeNameResource(1));
		assertEquals(11, parser.getAttributeIntValue(1, 0));
		assertTrue(parser.getPositionDescription().length() > 0);
		parser.close();
	}

	public void testStatsPayloadAndTransport() {
		StatsEvent event = StatsLog.breadcrumb(12, 3);
		try {
			assertEquals(47, event.getAtomId());
			assertTrue(event.getNumBytes() > 0);
		} finally {
			event.release();
		}
		assertTrue(Arrays.equals(new byte[]{8, 0, 8, 127, 8, (byte) 128, 1},
		    StatsLog.experiments(new long[]{0, 127, 128})));
		ByteBuffer buffer = ByteBuffer.wrap(StatsLog.packet(new byte[]{5, 2, 7}, 2, 0x1234, 1234L))
		    .order(ByteOrder.LITTLE_ENDIAN);
		assertEquals(5, buffer.get());
		assertEquals(0x1234, buffer.getShort());
		assertEquals(1, buffer.getInt());
		assertEquals(234000000, buffer.getInt());
		assertEquals(1937006964, buffer.getInt());
		assertEquals(5, buffer.get());
		assertEquals(2, buffer.get());
		assertEquals(0, buffer.remaining());
		try {
			StatsLog.writeRaw(new byte[1], 2);
			fail();
		} catch (IllegalArgumentException expected) {}
		if (!new java.io.File("/dev/socket/statsdw").canWrite()) {
			assertFalse(StatsLog.logStart(12));
			assertFalse(StatsLog.logStop(12));
			assertFalse(StatsLog.logEvent(12));
		}
		try {
			StatsLog.logBinaryPushStateChanged("test", 1, 0, 0, new long[0]);
			fail();
		} catch (SecurityException expected) {}
	}
}
