// SPDX-License-Identifier: GPL-3.0-only
package android.os.vibrator;

import android.os.VibratorInfo;
import android.util.Range;
import android.util.SparseArray;

/** Frequency response of a vibrator with independent frequency control. */
public final class VibratorFrequencyProfile {
	private final VibratorInfo.FrequencyProfile profile;
	private final SparseArray<Float> samples;

	/** @hide */
	public VibratorFrequencyProfile(VibratorInfo.FrequencyProfile profile) {
		if (profile.isEmpty())
			throw new IllegalArgumentException("frequencyProfile");
		this.profile = profile;
		float[] frequencies = profile.getFrequenciesHz();
		samples = new SparseArray<>(frequencies.length);
		int last = -1;
		for (float value : frequencies) {
			int hz = (int)value;
			if (hz != last) {
				samples.append(hz, profile.getOutputAccelerationGs(hz));
				last = hz;
			}
		}
	}

	public SparseArray<Float> getFrequenciesOutputAcceleration() { return samples; }
	public float getMaxOutputAccelerationGs() { return profile.getMaxOutputAccelerationGs(); }
	public Range<Float> getFrequencyRange(float minOutputAccelerationGs) {
		return profile.getFrequencyRangeHz(minOutputAccelerationGs);
	}
	public float getOutputAccelerationGs(float frequencyHz) { return profile.getOutputAccelerationGs(frequencyHz); }
	public float getMinFrequencyHz() { return profile.getMinFrequencyHz(); }
	public float getMaxFrequencyHz() { return profile.getMaxFrequencyHz(); }
}
