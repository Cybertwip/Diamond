package android.hardware.usb;

import android.app.PendingIntent;
import android.content.Intent;
import android.os.ParcelFileDescriptor;
import java.util.HashMap;
import java.util.Objects;

/* No USB service is published by ATL. In particular a UsbDevice received via
 * Parcel is a description supplied by the caller, never a grant of access. */
public class UsbManager {
	public static final String EXTRA_DEVICE = "device";
	public static final String EXTRA_ACCESSORY = "accessory";
	public static final String EXTRA_PERMISSION_GRANTED = "permission";
	public static final String ACTION_USB_DEVICE_ATTACHED = "android.hardware.usb.action.USB_DEVICE_ATTACHED";
	public static final String ACTION_USB_DEVICE_DETACHED = "android.hardware.usb.action.USB_DEVICE_DETACHED";
	public static final String ACTION_USB_ACCESSORY_ATTACHED = "android.hardware.usb.action.USB_ACCESSORY_ATTACHED";
	public static final String ACTION_USB_ACCESSORY_DETACHED = "android.hardware.usb.action.USB_ACCESSORY_DETACHED";

	public HashMap<String, UsbDevice> getDeviceList() {
		return new HashMap<>();
	}

	public UsbAccessory[] getAccessoryList() {
		return null;
	}

	public boolean hasPermission(UsbDevice device) {
		return false;
	}

	public boolean hasPermission(UsbAccessory accessory) {
		return false;
	}

	public UsbDeviceConnection openDevice(UsbDevice device) {
		return null;
	}

	public ParcelFileDescriptor openAccessory(UsbAccessory accessory) {
		return null;
	}

	public void requestPermission(UsbDevice device, PendingIntent pi) {
		deliverDenial(pi, new Intent().putExtra(EXTRA_DEVICE, Objects.requireNonNull(device)));
	}

	public void requestPermission(UsbAccessory accessory, PendingIntent pi) {
		deliverDenial(pi, new Intent().putExtra(EXTRA_ACCESSORY, Objects.requireNonNull(accessory)));
	}

	// Complete the permission request even though there is no host to present a dialog.
	private static void deliverDenial(PendingIntent pi, Intent result) {
		try {
			pi.send(null, 0, result.putExtra(EXTRA_PERMISSION_GRANTED, false));
		} catch (PendingIntent.CanceledException ignored) {
			// The requesting application withdrew its callback.
		}
	}
}
