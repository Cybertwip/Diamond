// SPDX-License-Identifier: GPL-3.0-only
package android.os.vibrator;

import android.os.Parcel;
import android.os.VibratorInfo.FrequencyProfile;
import android.util.Range;
import junit.framework.TestCase;

public class VibratorFrequencyProfileTest extends TestCase {
	private FrequencyProfile profile() {
		return new FrequencyProfile(100, new float[] {150, 50, 100, 100}, new float[] {0, 0, 4, 8});
	}

	public void testSortingDuplicatesInterpolationAndLimits() {
		VibratorFrequencyProfile p = new VibratorFrequencyProfile(profile());
		assertEquals(3, p.getFrequenciesOutputAcceleration().size());
		assertEquals(4f, p.getFrequenciesOutputAcceleration().get(100), 0f);
		assertEquals(4f, p.getMaxOutputAccelerationGs(), 0f);
		assertEquals(50f, p.getMinFrequencyHz(), 0f);
		assertEquals(150f, p.getMaxFrequencyHz(), 0f);
		assertEquals(2f, p.getOutputAccelerationGs(75), 0f);
		assertEquals(1f, p.getOutputAccelerationGs(137.5f), 0f);
		assertEquals(0f, p.getOutputAccelerationGs(151), 0f);
		assertEquals(new Range<Float>(75f, 125f), p.getFrequencyRange(2f));
		assertEquals(new Range<Float>(50f, 150f), p.getFrequencyRange(0f));
		assertEquals(new Range<Float>(100f, 100f), p.getFrequencyRange(4f));
		assertNull(p.getFrequencyRange(5f));
	}

	public void testEmptyAndMalformedSamples() {
		FrequencyProfile invalid = new FrequencyProfile(30, new float[] {1}, new float[] {});
		assertTrue(invalid.isEmpty());
		assertNull(invalid.getFrequencyRangeHz(1));
		assertTrue(Float.isNaN(invalid.getOutputAccelerationGs(1)));
		assertTrue(Float.isNaN(invalid.getMaxOutputAccelerationGs()));
		try { new VibratorFrequencyProfile(invalid); fail(); } catch (IllegalArgumentException expected) {}
	}

	public void testCalibrationParcelRoundTripAndCopy() {
		FrequencyProfile p = profile();
		p.getFrequenciesHz()[0] = 0;
		assertEquals(50f, p.getMinFrequencyHz(), 0f);
		Parcel parcel = Parcel.obtain();
		try {
			p.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			FrequencyProfile copy = FrequencyProfile.CREATOR.createFromParcel(parcel);
			assertEquals(p, copy);
			assertEquals(p.hashCode(), copy.hashCode());
			assertEquals(0, copy.describeContents());
			assertEquals(0, parcel.dataAvail());
		} finally {
			parcel.recycle();
		}
	}
}
