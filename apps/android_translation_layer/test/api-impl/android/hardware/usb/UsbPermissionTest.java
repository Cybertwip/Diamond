package android.hardware.usb;

import android.app.PendingIntent;
import android.atl.ATLLoadedApp;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.os.Parcel;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import junit.framework.TestCase;

public class UsbPermissionTest extends TestCase {
	private UsbDevice device() {
		Parcel p = Parcel.obtain();
		try {
			p.writeString("absent");
			for (int i = 0; i < 5; i++)
				p.writeInt(i);
			for (int i = 0; i < 4; i++)
				p.writeString("description");
			p.writeParcelableArray(new UsbConfiguration[0], 0);
			p.setDataPosition(0);
			return UsbDevice.CREATOR.createFromParcel(p);
		} finally {
			p.recycle();
		}
	}

	public void testDeniedRequests() throws Exception {
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
		Context app = ATLLoadedApp.getPrimaryApplication().getApplication();
		UsbManager manager = new UsbManager();
		UsbDevice device = device();
		UsbAccessory accessory = new UsbAccessory("maker", "model", null, null, null, null);
		assertTrue(manager.getDeviceList().isEmpty());
		assertNull(manager.getAccessoryList());
		assertFalse(manager.hasPermission(device));
		assertFalse(manager.hasPermission(accessory));
		assertNull(manager.openDevice(device));
		assertNull(manager.openAccessory(accessory));

		ArrayList<Intent> receipts = new ArrayList<>();
		String action = "test.usb.PERMISSION";
		PendingIntent token = PendingIntent.getBroadcast(app, 12, new Intent(action), PendingIntent.FLAG_MUTABLE);
		BroadcastReceiver receiver = new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent result) {
				receipts.add(result);
			}
		};
		Handler handler = new Handler(Looper.getMainLooper());
		Runnable timeout = () -> fail("USB result missing");
		app.registerReceiver(receiver, new IntentFilter(action));
		try {
			manager.requestPermission(device, token);
			manager.requestPermission(accessory, token);
			handler.postDelayed(timeout, 5000);
			Method next = MessageQueue.class.getDeclaredMethod("next");
			next.setAccessible(true);
			while (receipts.size() < 2) {
				Message msg = (Message) next.invoke(Looper.myQueue());
				msg.getTarget().dispatchMessage(msg);
			}
			for (Intent receipt : receipts)
				assertFalse(receipt.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, true));
			assertEquals(device, receipts.get(0).getParcelableExtra(UsbManager.EXTRA_DEVICE));
			assertFalse(receipts.get(0).hasExtra(UsbManager.EXTRA_ACCESSORY));
			assertEquals(accessory, receipts.get(1).getParcelableExtra(UsbManager.EXTRA_ACCESSORY));
			assertFalse(receipts.get(1).hasExtra(UsbManager.EXTRA_DEVICE));
		} finally {
			handler.removeCallbacks(timeout);
			token.cancel();
			app.unregisterReceiver(receiver);
		}
		manager.requestPermission(device, token);
	}

	public void testClosedConnection() throws Exception {
		UsbDeviceConnection connection = new UsbDeviceConnection(device());
		UsbInterface intf = new UsbInterface(1, 0, null, 0, 0, 0);
		UsbEndpoint endpoint = new UsbEndpoint(1, 2, 64, 0);
		connection.close();
		connection.close();
		assertFalse(connection.isOpen());
		assertEquals(-1, connection.getFileDescriptor());
		assertNull(connection.getRawDescriptors());
		assertNull(connection.getSerial());
		assertFalse(connection.claimInterface(intf, true));
		assertFalse(connection.releaseInterface(intf));
		assertFalse(connection.setInterface(intf));
		assertFalse(connection.setConfiguration(new UsbConfiguration(1, null, 0, 0)));
		assertNull(connection.requestWait());
		assertNull(connection.requestWait(0));
		try {
			connection.bulkTransfer(endpoint, new byte[4], Integer.MAX_VALUE, 2, 0);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			connection.claimInterface(null, false);
			fail();
		} catch (NullPointerException expected) {}

		UsbRequest request = new UsbRequest();
		try {
			request.queue(null);
			fail();
		} catch (IllegalStateException expected) {}
		assertFalse(request.initialize(connection, endpoint));
		assertFalse(request.queue(ByteBuffer.allocate(2)));
		assertFalse(request.queue(ByteBuffer.allocate(2), 2));
		assertFalse(request.cancel());
		request.close();
		request.close();
		assertSame(endpoint, request.getEndpoint());
	}
}
