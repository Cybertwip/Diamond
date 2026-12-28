// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.util.Range;
import java.util.Arrays;
import java.util.Map;
import java.util.TreeMap;

/** @hide Calibration data shared by the vibrator APIs. */
public final class VibratorInfo {
	private VibratorInfo() {}

	/** @hide Android 16's frequency and acceleration samples, in ascending frequency order. */
	public static final class FrequencyProfile implements Parcelable {
		private final float resonance;
		private final float[] frequencies, accelerations;
		private final float peak;

		public FrequencyProfile(float resonantFrequencyHz, float[] frequenciesHz, float[] outputAccelerationsGs) {
			resonance = resonantFrequencyHz;
			if (!(resonance > 0) || frequenciesHz == null || outputAccelerationsGs == null
					|| frequenciesHz.length == 0 || frequenciesHz.length != outputAccelerationsGs.length) {
				frequencies = accelerations = null;
				peak = Float.NaN;
				return;
			}
			// The HAL may report duplicates. Android keeps the first sample at each frequency.
			TreeMap<Float, Float> samples = new TreeMap<>();
			for (int i = 0; i < frequenciesHz.length; i++)
				samples.putIfAbsent(frequenciesHz[i], outputAccelerationsGs[i]);
			frequencies = new float[samples.size()];
			accelerations = new float[samples.size()];
			float max = 0;
			int i = 0;
			for (Map.Entry<Float, Float> sample : samples.entrySet()) {
				frequencies[i] = sample.getKey();
				accelerations[i] = sample.getValue();
				max = Math.max(max, accelerations[i++]);
			}
			peak = max;
		}

		public boolean isEmpty() { return frequencies == null; }
		public float[] getFrequenciesHz() { return isEmpty() ? null : frequencies.clone(); }
		public float[] getOutputAccelerationsGs() { return isEmpty() ? null : accelerations.clone(); }
		public float getMinFrequencyHz() { return isEmpty() ? Float.NaN : frequencies[0]; }
		public float getMaxFrequencyHz() { return isEmpty() ? Float.NaN : frequencies[frequencies.length - 1]; }
		public float getMaxOutputAccelerationGs() { return peak; }

		private static float interpolate(float[] x, float[] y, int hi, float value) {
			int lo = hi - 1;
			float ratio = (value - x[lo]) / (x[hi] - x[lo]);
			return y[lo] + ratio * (y[hi] - y[lo]);
		}

		public float getOutputAccelerationGs(float frequencyHz) {
			if (isEmpty() || Float.isNaN(frequencyHz))
				return Float.NaN;
			if (frequencyHz < getMinFrequencyHz() || frequencyHz > getMaxFrequencyHz())
				return 0;
			int index = Arrays.binarySearch(frequencies, frequencyHz);
			return index >= 0 ? accelerations[index] : interpolate(frequencies, accelerations, ~index, frequencyHz);
		}

		// Find the first continuous band reaching the requested acceleration.
		public Range<Float> getFrequencyRangeHz(float minimumGs) {
			if (isEmpty() || minimumGs > peak || Float.isNaN(minimumGs))
				return null;
			if (minimumGs <= 0)
				return new Range<>(getMinFrequencyHz(), getMaxFrequencyHz());
			int start = 0;
			while (start < accelerations.length && !(accelerations[start] >= minimumGs))
				start++;
			if (start == accelerations.length)
				return null;
			float low = start == 0 ? frequencies[0] : interpolate(accelerations, frequencies, start, minimumGs);
			if (accelerations[start] == minimumGs)
				return new Range<>(low, low);
			for (int i = start + 1; i < accelerations.length; i++)
				if (accelerations[i] <= minimumGs)
					return new Range<>(low, interpolate(accelerations, frequencies, i, minimumGs));
			return new Range<>(low, getMaxFrequencyHz());
		}

		public FrequencyProfile(Parcel source) {
			this(source.readFloat(), source.createFloatArray(), source.createFloatArray());
		}

		@Override public int describeContents() { return 0; }

		@Override public void writeToParcel(Parcel dest, int flags) {
			dest.writeFloat(resonance);
			dest.writeFloatArray(frequencies);
			dest.writeFloatArray(accelerations);
		}

		public static final Creator<FrequencyProfile> CREATOR = new Creator<FrequencyProfile>() {
			@Override public FrequencyProfile createFromParcel(Parcel source) { return new FrequencyProfile(source); }
			@Override public FrequencyProfile[] newArray(int size) { return new FrequencyProfile[size]; }
		};

		@Override public boolean equals(Object other) {
			if (!(other instanceof FrequencyProfile))
				return false;
			FrequencyProfile profile = (FrequencyProfile) other;
			return Float.compare(resonance, profile.resonance) == 0
					&& Arrays.equals(frequencies, profile.frequencies)
					&& Arrays.equals(accelerations, profile.accelerations);
		}

		@Override public int hashCode() {
			return java.util.Objects.hash(resonance, Arrays.hashCode(frequencies), Arrays.hashCode(accelerations));
		}
	}
}
