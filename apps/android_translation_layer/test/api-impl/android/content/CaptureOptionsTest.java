// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.os.Parcel;
import android.util.ArraySet;
import java.util.Arrays;
import java.util.Collections;
import junit.framework.TestCase;

public class CaptureOptionsTest extends TestCase {
	public void testLiteAndFullOptionsBoundaries() {
		ArraySet<ComponentName> list = new ArraySet<>();
		list.add(new ComponentName("test.app", "test.app.Details"));
		ContentCaptureOptions.ContentProtectionOptions protection = new ContentCaptureOptions.ContentProtectionOptions(
				true, 75, Collections.singletonList(Arrays.asList("one", "two")), Collections.emptyList(), 3);
		Parcel parcel = Parcel.obtain();
		try {
			new ContentCaptureOptions(1).writeToParcel(parcel, 0);
			new ContentCaptureOptions(2, 18, 19, 20, 21, true, false, protection, list).writeToParcel(parcel, 0);
			parcel.writeInt(42);
			parcel.setDataPosition(0);
			ContentCaptureOptions lite = ContentCaptureOptions.CREATOR.createFromParcel(parcel);
			assertTrue(lite.lite);
			assertEquals(1, lite.loggingLevel);
			ContentCaptureOptions full = ContentCaptureOptions.CREATOR.createFromParcel(parcel);
			assertFalse(full.lite);
			assertEquals(18, full.maxBufferSize);
			assertTrue(full.disableFlushForViewTreeAppearing);
			assertFalse(full.enableReceiver);
			assertEquals(protection.requiredGroups, full.contentProtectionOptions.requiredGroups);
			assertEquals(3, full.contentProtectionOptions.optionalGroupsThreshold);
			assertEquals(list, full.whitelistedComponents);
			assertEquals(42, parcel.readInt());
		} finally {
			parcel.recycle();
		}
	}

	public void testCreatorArraySizes() {
		assertEquals(3, android.service.chooser.ChooserResult.CREATOR.newArray(3).length);
		assertEquals(5, android.app.appfunctions.AppFunctionAttribution.CREATOR.newArray(5).length);
	}
}
