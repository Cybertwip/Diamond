// SPDX-License-Identifier: GPL-3.0-only
package android.telecom;

import android.bluetooth.BluetoothDevice;
import android.os.Parcel;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class CallAudioStateTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	private static BluetoothDevice device(String address) {
		Parcel parcel = Parcel.obtain();
		try {
			parcel.writeString(address);
			parcel.writeInt(BluetoothDevice.ADDRESS_TYPE_PUBLIC);
			parcel.setDataPosition(0);
			return BluetoothDevice.CREATOR.createFromParcel(parcel);
		} finally {
			parcel.recycle();
		}
	}

	private static CallAudioState roundTrip(CallAudioState state) {
		Parcel parcel = Parcel.obtain();
		try {
			state.writeToParcel(parcel, 0);
			parcel.writeInt(42);
			parcel.setDataPosition(0);
			CallAudioState result = CallAudioState.CREATOR.createFromParcel(parcel);
			assertEquals(42, parcel.readInt());
			assertEquals(state, result);
			assertEquals(state.hashCode(), result.hashCode());
			return result;
		} finally {
			parcel.recycle();
		}
	}

	public void testBluetoothRoutesSurviveCopyAndParcel() {
		BluetoothDevice first = device("02:00:00:00:00:01");
		BluetoothDevice second = device("02:00:00:00:00:02");
		int mask = CallAudioState.ROUTE_BLUETOOTH | CallAudioState.ROUTE_SPEAKER;
		List<BluetoothDevice> devices = new ArrayList<>(Arrays.asList(first, second));
		CallAudioState state = new CallAudioState(true, CallAudioState.ROUTE_BLUETOOTH, mask, first, devices);
		Collections.reverse(devices);
		assertEquals(state, new CallAudioState(true, CallAudioState.ROUTE_BLUETOOTH, mask, first, devices));
		assertFalse(state.equals(new CallAudioState(true, CallAudioState.ROUTE_BLUETOOTH, mask, second, devices)));
		devices.clear();
		assertEquals(2, state.getSupportedBluetoothDevices().size());
		CallAudioState copy = roundTrip(new CallAudioState(state));
		assertEquals(first, copy.getActiveBluetoothDevice());
		assertTrue(copy.getSupportedBluetoothDevices().contains(second));
	}

	public void testStreamingRoutePreservesRawMask() {
		CallAudioState state = new CallAudioState(false, CallAudioState.ROUTE_STREAMING, CallAudioState.ROUTE_SPEAKER);
		CallAudioState copy = roundTrip(state);
		assertNull(copy.getActiveBluetoothDevice());
		assertTrue(copy.getSupportedBluetoothDevices().isEmpty());
		assertEquals(CallAudioState.ROUTE_STREAMING, copy.getSupportedRouteMask());
		assertEquals(CallAudioState.ROUTE_SPEAKER, copy.getRawSupportedRouteMask());
	}
}
