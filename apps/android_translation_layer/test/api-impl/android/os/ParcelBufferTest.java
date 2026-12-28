// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.system.Os;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.FileDescriptor;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class ParcelBufferTest extends TestCase {
	public void testPriorWireFormatAndTruncatedReads() throws Exception {
		ByteArrayOutputStream buffer = new ByteArrayOutputStream();
		DataOutputStream reference = new DataOutputStream(buffer);
		String text = "a\0é\ud83d\ude80";
		Parcel p = Parcel.obtain();
		try {
			reference.writeByte(-83);
			reference.writeInt(0x80002384);
			reference.writeShort(-150);
			reference.writeLong(0x88776655fedcba98L);
			reference.writeFloat(-1.5f);
			reference.writeDouble(Double.NaN);
			reference.writeUTF(text);
			reference.writeShort(-1);
			reference.writeByte(-1);
			p.writeByte((byte)-83);
			p.writeInt(0x80002384);
			p.writeShort((short)-150);
			p.writeLong(0x88776655fedcba98L);
			p.writeFloat(-1.5f);
			p.writeDouble(Double.NaN);
			p.writeString(text);
			p.writeString(null);
			p.writeByte((byte)-1);
			assertTrue(Arrays.equals(buffer.toByteArray(), p.marshall()));
			p.setDataPosition(0);
			assertEquals(-83, p.readByte());
			assertEquals(0x80002384, p.readInt());
			assertEquals(-150, p.readShort());
			assertEquals(0x88776655fedcba98L, p.readLong());
			assertEquals(-1.5f, p.readFloat(), 0);
			assertTrue(Double.isNaN(p.readDouble()));
			assertEquals(text, p.readString());
			assertNull(p.readString());
			assertEquals(0xff000000, p.readInt());
			assertEquals(0, p.dataAvail());
			assertEquals(0L, p.readLong());
		} finally { p.recycle(); }
	}

	public void testSeekResizeAndOverlap() {
		Parcel p = Parcel.obtain();
		try {
			p.writeInt(0x12345678);
			p.setDataPosition(2);
			p.appendFrom(p, 0, 4);
			assertTrue(Arrays.equals(new byte[]{18, 52, 18, 52, 86, 120}, p.marshall()));
			p.setDataSize(2);
			p.setDataPosition(5);
			p.writeByte((byte)9);
			p.setDataSize(8);
			assertTrue(Arrays.equals(new byte[]{18,52,0,0,0,9,0,0}, p.marshall()));
			try { p.appendFrom(p, 8, 1); fail(); } catch (IndexOutOfBoundsException expected) {}
			try { p.setDataPosition(-1); fail(); } catch (IllegalArgumentException expected) {}
			try { p.setDataSize(-1); fail(); } catch (IllegalArgumentException expected) {}
		} finally { p.recycle(); }
	}

	public void testBulkDataAndCallerOwnership() {
		Parcel p = Parcel.obtain();
		byte[] original = new byte[65537];
		for (int i = 0; i < original.length; i++) original[i] = (byte)i;
		try {
			p.writeByteArray(original);
			p.writeBlob(original, 5, 7);
			p.writeByteArray(null);
			ByteBuffer copy = ByteBuffer.allocateDirect(p.dataSize() + 7);
			copy.position(7);
			p.marshall(copy);
			copy.flip();
			copy.position(7);
			p.unmarshall(copy);
			assertEquals(copy.limit(), copy.position());
			assertTrue(Arrays.equals(original, p.createByteArray()));
			assertTrue(Arrays.equals(Arrays.copyOfRange(original, 5, 12), p.readBlob()));
			assertNull(p.createByteArray());
			p.unmarshall(original, 3, 4);
			assertEquals(0, p.dataPosition());
			assertEquals(0x03040506, p.readInt());
			p.setDataPosition(0);
			p.writeInt(0);
			assertEquals(3, original[3]);
		} finally { p.recycle(); }
	}

	public void testTransportBufferIsNeverReusedByAnotherCaller() {
		byte[] received = {1, 2, 3, 4};
		Parcel first = Parcel.obtain();
		first.atl_takeData(received);
		assertEquals(0x01020304, first.readInt());
		first.recycle();
		Parcel second = Parcel.obtain();
		try {
			second.writeInt(0);
			assertTrue(Arrays.equals(new byte[]{1, 2, 3, 4}, received));
		} finally { second.recycle(); }
	}

	public void testRecycledContentsAndGapAreNotReadable() {
		Parcel p = Parcel.obtain();
		p.writeString("private");
		p.writeStrongBinder(new Binder());
		p.recycle();
		Parcel next = Parcel.obtain();
		try {
			assertEquals(0, next.dataAvail());
			assertFalse(next.hasFileDescriptors());
			assertNull(next.atl_getBinders());
			next.setDataPosition(7);
			next.writeInt(1);
			next.setDataPosition(0);
			assertEquals(0L, next.readLong());
		} finally { next.recycle(); }
	}

	public void testDescriptorsCloseExactlyOnce() throws Exception {
		FileDescriptor[] pipe = Os.pipe();
		Parcel p = Parcel.obtain();
		try {
			p.writeInt(0);
			p.setDataPosition(0);
			p.atl_setObjects(null, new ArrayList<>(Arrays.asList(pipe)));
			try (ParcelFileDescriptor taken = p.readFileDescriptor()) {
				p.recycle();
				assertTrue(taken.getFileDescriptor().valid());
				assertFalse(pipe[1].valid());
			}
			assertFalse(pipe[0].valid());
		} finally {
			libcore.io.IoUtils.closeQuietly(pipe[0]);
			libcore.io.IoUtils.closeQuietly(pipe[1]);
		}
		FileDescriptor[] local = Os.pipe();
		Parcel q = Parcel.obtain();
		try {
			q.writeFileDescriptor(local[0]);
			q.atl_writeOwnedFileDescriptor(local[1]);
			q.recycle();
			assertTrue(local[0].valid());
			assertFalse(local[1].valid());
		} finally {
			libcore.io.IoUtils.closeQuietly(local[0]);
			libcore.io.IoUtils.closeQuietly(local[1]);
		}
	}
}
