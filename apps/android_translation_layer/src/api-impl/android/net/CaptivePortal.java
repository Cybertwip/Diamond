package android.net;

import android.os.IBinder;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.RemoteException;

/**
 * AOSP modules_Connectivity framework/src/android/net/CaptivePortal.java: a handle on the captive portal
 * check of the connectivity service. The parcelable carries the service's
 * Binder endpoint even when delivered to a different activity.
 */
public class CaptivePortal implements Parcelable {
	private final IBinder mBinder;

	public CaptivePortal(IBinder binder) {
		mBinder = binder;
	}

	public int describeContents() {
		return 0;
	}

	public void writeToParcel(Parcel out, int flags) {
		out.writeStrongBinder(mBinder);
	}

	public static final Parcelable.Creator<CaptivePortal> CREATOR = new Parcelable.Creator<CaptivePortal>() {
		public CaptivePortal createFromParcel(Parcel in) {
			return new CaptivePortal(in.readStrongBinder());
		}

		public CaptivePortal[] newArray(int size) {
			return new CaptivePortal[size];
		}
	};

	/** @hide */
	public static final int APP_RETURN_DISMISSED = 0;
	/** @hide */
	public static final int APP_RETURN_UNWANTED = 1;

	// ICaptivePortal.appResponse(int) is the first AIDL transaction.
	private void appResponse(int response) {
		if (mBinder == null) return;
		Parcel data = Parcel.obtain();
		Parcel reply = Parcel.obtain();
		try {
			data.writeInterfaceToken("android.net.ICaptivePortal");
			data.writeInt(response);
			if (mBinder.transact(IBinder.FIRST_CALL_TRANSACTION, data, reply, 0) && reply.dataAvail() > 0)
				reply.readException();
		} catch (RemoteException ignored) {
			// The network and its captive portal check may already be gone.
		} finally {
			reply.recycle();
			data.recycle();
		}
	}

	public void reportCaptivePortalDismissed() { appResponse(APP_RETURN_DISMISSED); }

	public void ignoreNetwork() { appResponse(APP_RETURN_UNWANTED); }
}
