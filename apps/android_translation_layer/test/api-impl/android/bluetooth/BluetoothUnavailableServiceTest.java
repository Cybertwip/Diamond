// SPDX-License-Identifier: GPL-3.0-only
package android.bluetooth;

import android.atl.ATLLoadedApp;
import android.bluetooth.le.TransportBlockFilter;
import android.content.Context;
import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Looper;
import android.os.Parcel;
import com.android.bluetooth.bluez.Bluez;
import com.android.bluetooth.gatt.GattService;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import junit.framework.TestCase;

public class BluetoothUnavailableServiceTest extends TestCase {
	private static class LocalProfile extends Binder implements IInterface, BluetoothProfile {
		final BluetoothDevice device = new BluetoothDevice("01:23:45:67:89:AB");

		public IBinder asBinder() { return this; }
		public BluetoothAdapter getAdapter() { return null; }
		public List<BluetoothDevice> getConnectedDevices() { return Collections.singletonList(device); }
		public List<BluetoothDevice> getDevicesMatchingConnectionStates(int[] states) {
			return states[0] == STATE_CONNECTED ? getConnectedDevices() : Collections.emptyList();
		}
		public int getConnectionState(BluetoothDevice peer) {
			return peer.equals(device) ? STATE_CONNECTED : STATE_DISCONNECTED;
		}
		public void onServiceConnected(IBinder service) { fail(); }
		public void onServiceDisconnected() { fail(); }
	}

	public void testLocalProfileBindingAndDetach() {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		Context app = ATLLoadedApp.getPrimaryApplication().getApplication();
		BluetoothAdapter adapter = new BluetoothAdapter();
		assertFalse(adapter.isOffloadedFilteringSupported());
		assertFalse(adapter.isOffloadedScanBatchingSupported());
		assertFalse(adapter.isLePeriodicAdvertisingSupported());
		BluetoothCsipSetCoordinator csip = new BluetoothCsipSetCoordinator(app, adapter);
		BluetoothLeAudio le = new BluetoothLeAudio(app, adapter);
		try {
			for (BluetoothProfile profile : Arrays.asList(csip, le, new BluetoothHidDevice(app, adapter),
			    new BluetoothHearingAid(app, adapter))) {
				LocalProfile service = new LocalProfile();
				service.attachInterface(service, "unrelated");
				profile.onServiceConnected(service);
				assertTrue(profile.getConnectedDevices().isEmpty());
				service.attachInterface(service, "android.bluetooth.I" + profile.getClass().getSimpleName());
				profile.onServiceConnected(service);
				assertEquals(BluetoothProfile.STATE_CONNECTED, profile.getConnectionState(service.device));
				assertEquals(service.getConnectedDevices(), profile.getConnectedDevices());
				assertEquals(service.getConnectedDevices(),
				    profile.getDevicesMatchingConnectionStates(new int[] {BluetoothProfile.STATE_CONNECTED}));
				profile.onServiceDisconnected();
				assertEquals(BluetoothProfile.STATE_DISCONNECTED, profile.getConnectionState(service.device));
				assertTrue(profile.getConnectedDevices().isEmpty());
			}
		} finally {
			csip.close();
			le.close();
		}
	}

	public void testDisconnectReasonsAndOptions() throws Exception {
		Constructor<Bluez> ctor = Bluez.class.getDeclaredConstructor();
		ctor.setAccessible(true);
		Bluez bus = ctor.newInstance();
		List<String> reasons = new ArrayList<>();
		bus.addObserver(new Bluez.Observer() {
			public void onDeviceDisconnected(String path, String reason) { reasons.add(reason); }
			public void onInterfaceAdded(String path, String iface, Map<String, Object> properties) {}
			public void onInterfaceRemoved(String path, String iface, Map<String, Object> properties) {}
			public void onPropertiesChanged(String path, String iface, Map<String, Object> values, String[] invalidated) {}
			public void onReset(boolean present) {}
		});
		for (String reason : Arrays.asList("Local", "Remote", "Timeout", "Unknown"))
			bus.onSignal("/dev", Bluez.DEVICE, "Disconnected", new Object[] {"org.bluez.Reason." + reason, ""});
		assertEquals(4, reasons.size());
		Method status = GattService.class.getDeclaredMethod("disconnectStatus", String.class);
		status.setAccessible(true);
		int[] expected = {0x16, 0x13, 0x08, 0x85};
		for (int i = 0; i < expected.length; i++)
			assertEquals(expected[i], ((Integer) status.invoke(null, reasons.get(i))).intValue());

		Object[] value = Bluez.variant("s", "le");
		assertSame(value, Bluez.dict("Transport", value)[1]);
		try { Bluez.dict("Transport", value, "duplicate"); fail(); } catch (IllegalArgumentException expectedFailure) {}
		try { Bluez.dict("x", value, "x", value); fail(); } catch (IllegalArgumentException expectedFailure) {}
		try { Bluez.dict("x", true); fail(); } catch (IllegalArgumentException expectedFailure) {}
	}

	public void testNoNegotiatedPacketSizesAndParcelable() throws Exception {
		try (BluetoothSocket socket = new BluetoothSocket(null, BluetoothSocket.TYPE_RFCOMM, false, false, 1, null)) {
			assertEquals(0, socket.getMaxTransmitPacketSize());
			assertEquals(0, socket.getMaxReceivePacketSize());
		}
		// Android 36 TransportBlockFilter.CREATOR returns a zero-length array for all sizes.
		assertEquals(0, TransportBlockFilter.CREATOR.newArray(3).length);
		EncryptionStatus.InnerParcel status = new EncryptionStatus(16, BluetoothDevice.ENCRYPTION_ALGORITHM_AES).getParcel();
		assertEquals(0, status.describeContents());
		Parcel parcel = Parcel.obtain();
		try {
			status.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			EncryptionStatus copy = EncryptionStatus.InnerParcel.CREATOR.createFromParcel(parcel).toEncryptionStatus();
			assertEquals(16, copy.getKeySize());
			assertEquals(BluetoothDevice.ENCRYPTION_ALGORITHM_AES, copy.getAlgorithm());
		} finally {
			parcel.recycle();
		}
	}
}
