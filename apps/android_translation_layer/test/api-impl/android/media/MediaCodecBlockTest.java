// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import android.media.MediaCodec.BufferInfo;
import android.media.MediaCodec.LinearBlock;
import android.media.MediaCodec.OutputFrame;
import android.media.MediaCodec.QueueRequest;
import android.os.Handler;
import android.os.HandlerThread;
import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import junit.framework.TestCase;

public class MediaCodecBlockTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	public void testLinearBlockLifetime() {
		String[] names = {"mp3"};
		try { LinearBlock.obtain(-1, names); fail(); } catch (IllegalArgumentException expected) {}
		LinearBlock block = LinearBlock.obtain(4096, names);
		assertTrue(block.isMappable());
		assertTrue(block.map().isDirect());
		assertEquals(4096, block.map().capacity());
		block.map().putInt(8, 123);
		assertEquals(123, block.map().getInt(8));
		block.recycle();
		try { block.map(); fail(); } catch (IllegalStateException expected) {}
		try { block.recycle(); fail(); } catch (IllegalStateException expected) {}
		try { block.isMappable(); fail(); } catch (IllegalStateException expected) {}
	}

	// Two silent MPEG-1 layer III frames. The nonzero offset tests packet slicing.
	private static ArrayDeque<BufferInfo> silentFrames(ByteBuffer data) {
		ArrayDeque<BufferInfo> units = new ArrayDeque<>();
		for (int i = 0; i < 2; ++i) {
			int offset = 7 + i * 417;
			data.position(offset);
			data.put((byte)0xff).put((byte)0xfb).put((byte)0x90).put((byte)0x64);
			BufferInfo unit = new BufferInfo();
			unit.set(offset, 417, 30000 + i * 26122, i == 1 ? MediaCodec.BUFFER_FLAG_END_OF_STREAM : 0);
			units.add(unit);
		}
		return units;
	}

	public void testMultiFrameByteBuffer() throws Exception {
		MediaCodec codec = MediaCodec.createByCodecName("mp3");
		try {
			codec.configure(MediaFormat.createAudioFormat("audio/mpeg", 44100, 2), null, null, 0);
			codec.start();
			int slot = codec.dequeueInputBuffer(1000000);
			assertTrue(slot >= 0);
			try { codec.getQueueRequest(slot); fail(); } catch (IllegalStateException expected) {}
			ByteBuffer source = codec.getInputBuffer(slot);
			ArrayDeque<BufferInfo> units = silentFrames(source);
			try {
				codec.queueInputBuffer(slot, 0, 8, 0, MediaCodec.BUFFER_FLAG_DECODE_ONLY | MediaCodec.BUFFER_FLAG_END_OF_STREAM);
				fail();
			} catch (MediaCodec.InvalidBufferFlagsException expected) {}
			try { codec.queueInputBuffer(slot, 42, Integer.MAX_VALUE, 0, 0); fail(); }
			catch (IllegalArgumentException expected) {}
			codec.queueInputBuffers(slot, units);
			units.clear();
			BufferInfo out = new BufferInfo();
			assertEquals(MediaCodec.INFO_OUTPUT_FORMAT_CHANGED, codec.dequeueOutputBuffer(out, 1000000));
			for (int i = 0; i < 3; i++) {
				int index = codec.dequeueOutputBuffer(out, 2000000);
				assertTrue(index >= 0);
				if (i == 2) {
					assertEquals(MediaCodec.BUFFER_FLAG_END_OF_STREAM, out.flags);
				} else {
					assertEquals(30000 + i * 26122, out.presentationTimeUs);
					assertTrue(out.size > 0);
				}
				codec.releaseOutputBuffer(index, false);
			}
			assertEquals(MediaCodec.INFO_TRY_AGAIN_LATER, codec.dequeueInputBuffer(0));
			codec.flush();
			assertTrue(codec.dequeueInputBuffer(1000000) >= 0);
		} finally {
			codec.release();
		}
	}

	public void testAsyncBlockDecode() throws Exception {
		MediaCodec codec = MediaCodec.createByCodecName("mp3");
		HandlerThread handlerThread = new HandlerThread("codec-block");
		handlerThread.start();
		CountDownLatch done = new CountDownLatch(1);
		AtomicReference<Throwable> failure = new AtomicReference<>();
		List<OutputFrame> outputs = new ArrayList<>();
		LinearBlock input = LinearBlock.obtain(1024, new String[]{"mp3"});
		try {
			codec.setCallback(new MediaCodec.Callback() {
				private void failed(Throwable problem) {
					failure.compareAndSet(null, problem);
					done.countDown();
				}

				@Override public void onInputBufferAvailable(MediaCodec c, int index) {
					try {
						QueueRequest old = c.getQueueRequest(index);
						try { old.queue(); fail(); } catch (IllegalStateException expected) {}
						QueueRequest request = c.getQueueRequest(index);
						try { old.setFlags(0); fail(); } catch (IllegalStateException expected) {}
						try { c.getInputBuffer(index); fail(); } catch (MediaCodec.IncompatibleWithBlockModelException expected) {}
						request.setMultiFrameLinearBlock(input, silentFrames(input.map()));
						try { request.setLinearBlock(input, 0, 1); fail(); } catch (IllegalStateException expected) {}
						request.setIntegerParameter("i", 1).setStringParameter("s", "v")
						    .setByteBufferParameter("bytes", ByteBuffer.wrap(new byte[]{1}))
						    .setFloatParameter("f", 3f).setLongParameter("l", 12L).queue();
						try { request.queue(); fail(); } catch (IllegalStateException expected) {}
					} catch (Throwable t) { failed(t); }
				}

				@Override public void onOutputBufferAvailable(MediaCodec c, int index, BufferInfo info) {
					try {
						OutputFrame frame = c.getOutputFrame(index);
						assertSame(frame, c.getOutputFrame(index));
						assertEquals(info.flags, frame.getFlags());
						assertEquals(info.presentationTimeUs, frame.getPresentationTimeUs());
						assertEquals(info.size, frame.getBufferInfos().getFirst().size);
						if (info.size > 0) {
							assertEquals(info.size, frame.getLinearBlock().map().remaining());
							assertTrue(frame.getLinearBlock().map().isReadOnly());
							try { frame.getHardwareBuffer(); fail(); } catch (IllegalStateException expected) {}
						}
						outputs.add(frame);
						c.releaseOutputBuffer(index, false);
						if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0)
							done.countDown();
					} catch (Throwable t) { failed(t); }
				}

				@Override public void onError(MediaCodec c, MediaCodec.CodecException error) { failed(error); }
				@Override public void onOutputFormatChanged(MediaCodec c, MediaFormat format) {}
			}, new Handler(handlerThread.getLooper()));
			codec.configure(MediaFormat.createAudioFormat("audio/mpeg", 44100, 2), null, null, MediaCodec.CONFIGURE_FLAG_USE_BLOCK_MODEL);
			try { codec.dequeueInputBuffer(0); fail(); } catch (MediaCodec.IncompatibleWithBlockModelException expected) {}
			codec.start();
			assertTrue("Timed out decoding block", done.await(6, TimeUnit.SECONDS));
			if (failure.get() != null)
				throw new AssertionError(failure.get());
			assertEquals(3, outputs.size());
			assertEquals(30000L, outputs.get(0).getPresentationTimeUs());
			assertEquals(56122L, outputs.get(1).getPresentationTimeUs());
			assertNull(outputs.get(2).getLinearBlock());
			assertEquals(44100, outputs.get(0).getFormat().getInteger(MediaFormat.KEY_SAMPLE_RATE));
		} finally {
			codec.release();
			handlerThread.quit();
			handlerThread.join(3000);
			input.recycle();
		}
	}
}
