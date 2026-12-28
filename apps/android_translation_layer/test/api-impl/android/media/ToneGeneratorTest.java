// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import junit.framework.TestCase;
import static android.media.ToneGenerator.*;

public class ToneGeneratorTest extends TestCase {
	private static double magnitude(short[] samples, int frequency) {
		double real = 0, imaginary = 0;
		for (int i = 0; i < samples.length; i++) {
			double phase = i * 2 * Math.PI * frequency / 16000;
			real += samples[i] * Math.cos(phase);
			imaginary += samples[i] * Math.sin(phase);
		}
		return Math.hypot(real, imaginary) * 2 / samples.length;
	}

	public void testDtmf() {
		short[] pcm = render(TONE_DTMF_5, 100).samples;
		assertEquals(1600, pcm.length);
		assertTrue(magnitude(pcm, 770) > 12000);
		assertTrue(magnitude(pcm, 1336) > 12000);
		assertTrue(magnitude(pcm, 697) < 1000);
		assertTrue(magnitude(pcm, 1477) < 1000);
	}

	public void testFiniteAndRepeatingCadences() {
		assertEquals(35 * 16, render(TONE_PROP_BEEP, 500).samples.length);
		assertEquals(20 * 16, render(TONE_PROP_BEEP, 20).samples.length);
		Buffer busy = render(TONE_SUP_BUSY, 2250);
		assertEquals(1, busy.loops);
		assertEquals(16000, busy.loopEnd);
		assertEquals(1250 * 16, busy.samples.length);
		assertTrue(busy.samples[20] != 0);
		for (int i = 8000; i < 16000; i++)
			assertEquals(0, busy.samples[i]);
		assertEquals(busy.samples[20], busy.samples[16020]);
		Buffer longTone = render(TONE_DTMF_D, Integer.MAX_VALUE);
		assertTrue(longTone.samples.length < 32000);
		assertEquals(16L * Integer.MAX_VALUE, (long)longTone.loopEnd * longTone.loops + longTone.samples.length);
		assertEquals(-1, render(TONE_CDMA_HIGH_PBX_L, -1).loops);
		assertEquals(2, render(TONE_SUP_CONFIRM, -1).loops);
	}

	public void testSignalRange() {
		for (int i = TONE_DTMF_0; i <= TONE_CDMA_SIGNAL_OFF; i++)
			assertNotNull(render(i, -1));
		assertEquals(0, render(TONE_CDMA_SIGNAL_OFF, -1).samples.length);
		assertNull(render(TONE_UNKNOWN, -1));
		assertNull(render(TONE_CDMA_SIGNAL_OFF + 1, 0));
		assertNull(render(TONE_DTMF_0, -2));
	}

	public void testSessionAndPlayback() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		ToneGenerator tone = new ToneGenerator(AudioManager.STREAM_MUSIC, 50);
		try {
			int id = tone.getAudioSessionId();
			assertTrue(id > 0);
			assertTrue(tone.startTone(TONE_DTMF_P));
			assertFalse(tone.startTone(TONE_UNKNOWN));
			assertTrue(tone.startTone(TONE_PROP_ACK, 250));
			assertEquals(id, tone.getAudioSessionId());
			tone.stopTone();
			assertTrue(tone.startTone(TONE_PROP_BEEP));
			assertTrue(tone.startTone(TONE_CDMA_SIGNAL_OFF));
		} finally { tone.release(); }
		assertEquals(0, tone.getAudioSessionId());
		assertFalse(tone.startTone(TONE_DTMF_S));
		tone.release();
	}
}
