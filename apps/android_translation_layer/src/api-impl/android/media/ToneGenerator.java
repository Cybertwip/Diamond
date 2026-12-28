// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import java.util.ArrayList;

/** Telephony signal synthesis over the same PCM route as other app audio. */
public class ToneGenerator {
	public static final int TONE_UNKNOWN = -1;
	public static final int TONE_DTMF_0 = 0;
	public static final int TONE_DTMF_1 = 1;
	public static final int TONE_DTMF_2 = 2;
	public static final int TONE_DTMF_3 = 3;
	public static final int TONE_DTMF_4 = 4;
	public static final int TONE_DTMF_5 = 5;
	public static final int TONE_DTMF_6 = 6;
	public static final int TONE_DTMF_7 = 7;
	public static final int TONE_DTMF_8 = 8;
	public static final int TONE_DTMF_9 = 9;
	public static final int TONE_DTMF_S = 10;
	public static final int TONE_DTMF_P = 11;
	public static final int TONE_DTMF_A = 12;
	public static final int TONE_DTMF_B = 13;
	public static final int TONE_DTMF_C = 14;
	public static final int TONE_DTMF_D = 15;
	public static final int TONE_SUP_DIAL = 16;
	public static final int TONE_SUP_BUSY = 17;
	public static final int TONE_SUP_CONGESTION = 18;
	public static final int TONE_SUP_RADIO_ACK = 19;
	public static final int TONE_SUP_RADIO_NOTAVAIL = 20;
	public static final int TONE_SUP_ERROR = 21;
	public static final int TONE_SUP_CALL_WAITING = 22;
	public static final int TONE_SUP_RINGTONE = 23;
	public static final int TONE_PROP_BEEP = 24;
	public static final int TONE_PROP_ACK = 25;
	public static final int TONE_PROP_NACK = 26;
	public static final int TONE_PROP_PROMPT = 27;
	public static final int TONE_PROP_BEEP2 = 28;
	public static final int TONE_SUP_INTERCEPT = 29;
	public static final int TONE_SUP_INTERCEPT_ABBREV = 30;
	public static final int TONE_SUP_CONGESTION_ABBREV = 31;
	public static final int TONE_SUP_CONFIRM = 32;
	public static final int TONE_SUP_PIP = 33;
	public static final int TONE_CDMA_DIAL_TONE_LITE = 34;
	public static final int TONE_CDMA_NETWORK_USA_RINGBACK = 35;
	public static final int TONE_CDMA_INTERCEPT = 36;
	public static final int TONE_CDMA_ABBR_INTERCEPT = 37;
	public static final int TONE_CDMA_REORDER = 38;
	public static final int TONE_CDMA_ABBR_REORDER = 39;
	public static final int TONE_CDMA_NETWORK_BUSY = 40;
	public static final int TONE_CDMA_CONFIRM = 41;
	public static final int TONE_CDMA_ANSWER = 42;
	public static final int TONE_CDMA_NETWORK_CALLWAITING = 43;
	public static final int TONE_CDMA_PIP = 44;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_NORMAL = 45;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_INTERGROUP = 46;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_SP_PRI = 47;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_PAT3 = 48;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_PING_RING = 49;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_PAT5 = 50;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_PAT6 = 51;
	public static final int TONE_CDMA_CALL_SIGNAL_ISDN_PAT7 = 52;
	public static final int TONE_CDMA_HIGH_L = 53;
	public static final int TONE_CDMA_MED_L = 54;
	public static final int TONE_CDMA_LOW_L = 55;
	public static final int TONE_CDMA_HIGH_SS = 56;
	public static final int TONE_CDMA_MED_SS = 57;
	public static final int TONE_CDMA_LOW_SS = 58;
	public static final int TONE_CDMA_HIGH_SSL = 59;
	public static final int TONE_CDMA_MED_SSL = 60;
	public static final int TONE_CDMA_LOW_SSL = 61;
	public static final int TONE_CDMA_HIGH_SS_2 = 62;
	public static final int TONE_CDMA_MED_SS_2 = 63;
	public static final int TONE_CDMA_LOW_SS_2 = 64;
	public static final int TONE_CDMA_HIGH_SLS = 65;
	public static final int TONE_CDMA_MED_SLS = 66;
	public static final int TONE_CDMA_LOW_SLS = 67;
	public static final int TONE_CDMA_HIGH_S_X4 = 68;
	public static final int TONE_CDMA_MED_S_X4 = 69;
	public static final int TONE_CDMA_LOW_S_X4 = 70;
	public static final int TONE_CDMA_HIGH_PBX_L = 71;
	public static final int TONE_CDMA_MED_PBX_L = 72;
	public static final int TONE_CDMA_LOW_PBX_L = 73;
	public static final int TONE_CDMA_HIGH_PBX_SS = 74;
	public static final int TONE_CDMA_MED_PBX_SS = 75;
	public static final int TONE_CDMA_LOW_PBX_SS = 76;
	public static final int TONE_CDMA_HIGH_PBX_SSL = 77;
	public static final int TONE_CDMA_MED_PBX_SSL = 78;
	public static final int TONE_CDMA_LOW_PBX_SSL = 79;
	public static final int TONE_CDMA_HIGH_PBX_SLS = 80;
	public static final int TONE_CDMA_MED_PBX_SLS = 81;
	public static final int TONE_CDMA_LOW_PBX_SLS = 82;
	public static final int TONE_CDMA_HIGH_PBX_S_X4 = 83;
	public static final int TONE_CDMA_MED_PBX_S_X4 = 84;
	public static final int TONE_CDMA_LOW_PBX_S_X4 = 85;
	public static final int TONE_CDMA_ALERT_NETWORK_LITE = 86;
	public static final int TONE_CDMA_ALERT_AUTOREDIAL_LITE = 87;
	public static final int TONE_CDMA_ONE_MIN_BEEP = 88;
	public static final int TONE_CDMA_KEYPAD_VOLUME_KEY_LITE = 89;
	public static final int TONE_CDMA_PRESSHOLDKEY_LITE = 90;
	public static final int TONE_CDMA_ALERT_INCALL_LITE = 91;
	public static final int TONE_CDMA_EMERGENCY_RINGBACK = 92;
	public static final int TONE_CDMA_ALERT_CALL_GUARD = 93;
	public static final int TONE_CDMA_SOFT_ERROR_LITE = 94;
	public static final int TONE_CDMA_CALLDROP_LITE = 95;
	public static final int TONE_CDMA_NETWORK_BUSY_ONE_SHOT = 96;
	public static final int TONE_CDMA_ABBR_ALERT = 97;
	public static final int TONE_CDMA_SIGNAL_OFF = 98;

	private static final int RATE = 16000;
	private static final int FRAMES_PER_MS = RATE / 1000;
	private final int streamType;
	private final float volume;
	private int sessionId = AudioManager.newAudioSessionId();
	private AudioTrack track;

	public ToneGenerator(int streamType, int volume) {
		this.streamType = streamType;
		this.volume = Math.max(0, Math.min(100, volume)) / 100f;
	}

	public synchronized boolean startTone(int toneType, int durationMs) {
		if (sessionId == 0)
			return false;
		Buffer pcm = render(toneType, durationMs);
		if (pcm == null)
			return false;
		closeTrack();
		if (pcm.samples.length == 0)
			return true;
		AudioTrack next = new AudioTrack(streamType, RATE, AudioFormat.CHANNEL_OUT_MONO,
				AudioFormat.ENCODING_PCM_16BIT, pcm.samples.length * 2, AudioTrack.MODE_STATIC, sessionId);
		try {
			if (next.getState() == AudioTrack.STATE_UNINITIALIZED
					|| next.write(pcm.samples, 0, pcm.samples.length) != pcm.samples.length
					|| (pcm.loops != 0 && next.setLoopPoints(0, pcm.loopEnd, pcm.loops) != AudioTrack.SUCCESS))
				return false;
			next.setVolume(volume);
			next.play();
			track = next;
			return true;
		} finally {
			if (track != next)
				next.release();
		}
	}

	public boolean startTone(int toneType) {
		return startTone(toneType, -1);
	}

	private void closeTrack() {
		if (track != null) {
			track.release();
			track = null;
		}
	}

	public synchronized void stopTone() {
		closeTrack();
	}

	public synchronized void release() {
		closeTrack();
		sessionId = 0;
	}

	@Override
	protected void finalize() {
		closeTrack();
	}

	public final synchronized int getAudioSessionId() {
		return sessionId;
	}

	private static final class Cadence {
		final ArrayList<int[]> parts = new ArrayList<>();
		int periodMs;
		int cycles = 1;

		Cadence add(int... segment) {
			// Duration in ms, followed by simultaneous frequencies in Hz. None means silence.
			parts.add(segment);
			periodMs += segment[0];
			return this;
		}

		Cadence repeat(int count) {
			cycles = count;
			return this;
		}

		Cadence isdn(int pairs, int tailMs) {
			for (int i = 0; i < pairs; i++)
				add(32, 2091).add(64, 2556);
			return add(tailMs, 2091);
		}
	}

	private static final int[] ROW = {697, 770, 852, 941};
	private static final int[] COLUMN = {1209, 1336, 1477, 1633};
	private static final int[][] CDMA_BANDS = {{3700, 4000}, {2600, 2900}, {1300, 1450}};
	// Alternating 25 ms tone pairs per burst and following pause in ms.
	private static final int[][] CDMA_BURSTS = {
		{40,4000}, {16,400}, {8,200,8,200,16,4000}, {20,1000,20,3000},
		{10,500,20,500,10,3000}, {10,500,10,500,10,500,10,2500}, {20,2000},
		{8,200,8,2000}, {8,200,8,200,16,1000}, {8,200,16,200,8,1000},
		{8,200,8,200,8,200,8,800}
	};

	private static Cadence cadence(int type) {
		Cadence c = new Cadence();
		if (type >= TONE_DTMF_0 && type <= TONE_DTMF_D) {
			int index = "123A456B789C*0#D".indexOf("0123456789*#ABCD".charAt(type));
			return c.add(1000, ROW[index / 4], COLUMN[index % 4]).repeat(-1);
		}
		if (type >= TONE_CDMA_HIGH_L && type <= TONE_CDMA_LOW_PBX_S_X4) {
			int offset = type - TONE_CDMA_HIGH_L;
			int[] band = CDMA_BANDS[offset % 3];
			int[] bursts = CDMA_BURSTS[offset / 3];
			for (int i = 0; i < bursts.length; i += 2) {
				for (int j = 0; j < bursts[i]; j++)
					c.add(25, band[0]).add(25, band[1]);
				c.add(bursts[i + 1]);
			}
			return c.repeat(-1);
		}
		// Use the CEPT supervisory plan in the absence of a carrier plan.
		switch (type) {
			case TONE_SUP_DIAL:
			case TONE_CDMA_DIAL_TONE_LITE: return c.add(1000, 425).repeat(-1);
			case TONE_SUP_BUSY: return c.add(500, 425).add(500).repeat(-1);
			case TONE_SUP_CONGESTION: return c.add(200, 425).add(200).repeat(-1);
			case TONE_SUP_RADIO_ACK: return c.add(200, 425);
			case TONE_SUP_RADIO_NOTAVAIL: return c.add(200, 425).add(200).repeat(3);
			case TONE_SUP_ERROR: return c.add(330, 950, 1400, 1800).add(1000).repeat(-1);
			case TONE_SUP_CALL_WAITING: return c.add(200, 425).add(600).add(200, 425).add(3000).repeat(-1);
			case TONE_SUP_RINGTONE: return c.add(1000, 425).add(4000).repeat(-1);
			case TONE_PROP_BEEP: return c.add(35, 400, 1200);
			case TONE_PROP_ACK: return c.add(100, 1200).add(100).repeat(2);
			case TONE_PROP_NACK: return c.add(400, 300, 400, 500);
			case TONE_PROP_PROMPT: return c.add(200, 400, 1200);
			case TONE_PROP_BEEP2: return c.add(35, 400, 1200).add(200).add(35, 400, 1200);
			case TONE_SUP_INTERCEPT:
			case TONE_CDMA_INTERCEPT: return c.add(250, 440).add(250, 620).repeat(-1);
			case TONE_SUP_INTERCEPT_ABBREV: return c.add(250, 440).add(250, 620).repeat(8);
			case TONE_SUP_CONGESTION_ABBREV:
			case TONE_CDMA_ABBR_REORDER: return c.add(250, 480, 620).add(250).repeat(8);
			case TONE_SUP_CONFIRM:
			case TONE_CDMA_CONFIRM: return c.add(100, 350, 440).add(100).repeat(3);
			case TONE_SUP_PIP:
			case TONE_CDMA_PIP: return c.add(100, 480).add(100).repeat(4);
			case TONE_CDMA_NETWORK_USA_RINGBACK: return c.add(2000, 440, 480).add(4000).repeat(-1);
			case TONE_CDMA_ABBR_INTERCEPT: return c.add(250, 440).add(250, 620);
			case TONE_CDMA_REORDER: return c.add(250, 480, 620).add(250).repeat(-1);
			case TONE_CDMA_NETWORK_BUSY: return c.add(500, 480, 620).add(500).repeat(-1);
			case TONE_CDMA_NETWORK_CALLWAITING: return c.add(300, 440);
			case TONE_CDMA_CALL_SIGNAL_ISDN_NORMAL: return c.isdn(20, 32).add(48, 2556).add(4000).repeat(-1);
			case TONE_CDMA_CALL_SIGNAL_ISDN_INTERGROUP: return c.isdn(8, 32).add(400).isdn(8, 32).add(4000).repeat(-1);
			case TONE_CDMA_CALL_SIGNAL_ISDN_SP_PRI: return c.isdn(4, 16).add(200).repeat(2);
			case TONE_CDMA_CALL_SIGNAL_ISDN_PING_RING: return c.isdn(5, 20);
			case TONE_CDMA_ANSWER:
			case TONE_CDMA_CALL_SIGNAL_ISDN_PAT3:
			case TONE_CDMA_CALL_SIGNAL_ISDN_PAT5:
			case TONE_CDMA_CALL_SIGNAL_ISDN_PAT6:
			case TONE_CDMA_CALL_SIGNAL_ISDN_PAT7:
			case TONE_CDMA_SIGNAL_OFF: return c;
			case TONE_CDMA_ALERT_NETWORK_LITE:
				return c.add(62, 1109).add(62, 784).add(62, 740).add(62, 622).add(62, 1109);
			case TONE_CDMA_ALERT_AUTOREDIAL_LITE:
				for (int i = 0; i < 3; i++)
					c.add(62, 1245).add(62, 659);
				return c.add(62, 1245);
			case TONE_CDMA_ONE_MIN_BEEP:
			case TONE_CDMA_ABBR_ALERT: return c.add(400, 1150, 770);
			case TONE_CDMA_KEYPAD_VOLUME_KEY_LITE: return c.add(120, 941, 1477);
			case TONE_CDMA_PRESSHOLDKEY_LITE: return c.add(375, 587).add(125, 1175);
			case TONE_CDMA_ALERT_INCALL_LITE:
				return c.add(62, 587).add(62, 784).add(62, 831).add(62, 784)
						.add(62, 1109).add(62, 784).add(62, 831).add(62, 784);
			case TONE_CDMA_EMERGENCY_RINGBACK:
				for (int i = 0; i < 3; i++)
					c.add(125, 941).add(10);
				return c.add(4990).repeat(-1);
			case TONE_CDMA_ALERT_CALL_GUARD: return c.add(125, 1319).add(125).repeat(3);
			case TONE_CDMA_SOFT_ERROR_LITE: return c.add(125, 1047).add(125, 370);
			case TONE_CDMA_CALLDROP_LITE: return c.add(125, 1480).add(125, 1397).add(125, 784);
			case TONE_CDMA_NETWORK_BUSY_ONE_SHOT: return c.add(500, 425).add(500);
			default: return null;
		}
	}

	static final class Buffer {
		final short[] samples;
		final int loopEnd, loops;

		Buffer(int durationMs, int periodMs, int loops) {
			this.loops = loops;
			loopEnd = periodMs * FRAMES_PER_MS;
			samples = new short[durationMs * FRAMES_PER_MS];
		}
	}

	private static final short[] SINE = new short[1024];
	static {
		for (int i = 0; i < SINE.length; i++)
			SINE[i] = (short)(26000 * Math.sin(i * 2 * Math.PI / SINE.length));
	}

	static Buffer render(int type, int durationMs) {
		Cadence c = cadence(type);
		if (c == null || durationMs < -1)
			return null;
		if (c.periodMs == 0 || durationMs == 0)
			return new Buffer(0, 0, 0);
		if (c.cycles > 0) {
			int limit = c.periodMs * c.cycles;
			durationMs = durationMs < 0 ? limit : Math.min(limit, durationMs);
		}
		// One period plus the fractional tail is sufficient even for multi-hour requests.
		int loops = durationMs < 0 ? -1 : Math.max(0, durationMs / c.periodMs - 1);
		int stored = durationMs < 0 ? c.periodMs : durationMs - loops * c.periodMs;
		Buffer buffer = new Buffer(stored, c.periodMs, loops);
		short[] pcm = buffer.samples;
		int begin = 0;
		while (begin < pcm.length) {
			for (int[] part : c.parts) {
				int end = Math.min(pcm.length, begin + part[0] * FRAMES_PER_MS);
				for (int f = 1; f < part.length; f++) {
					// Unsigned 32-bit phase wraps once per waveform cycle.
					int step = (int)((1L << 32) * part[f] / RATE);
					int phase = 0;
					for (int i = begin; i < end; i++, phase += step)
						pcm[i] += SINE[phase >>> 22] / (part.length - 1);
				}
				begin = end;
				if (begin == pcm.length)
					break;
			}
		}
		return buffer;
	}
}
