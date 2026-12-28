/*
 * Copyright (C) 2007 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.content.pm;

import android.util.Printer;

/**
 * Information you can retrieve about a particular application
 * service. This corresponds to information collected from the
 * AndroidManifest.xml's &lt;service&gt; tags.
 */
public class ServiceInfo extends ComponentInfo implements android.os.Parcelable {
	/**
	 * Optional name of a permission required to be able to access this
	 * Service.  From the "permission" attribute.
	 */
	public String permission;

	/**
	 * Bit in {@link #flags}: If set, the service will automatically be
	 * stopped by the system if the user removes a task that is rooted
	 * in one of the application's activities.  Set from the
	 * {@link android.R.attr#stopWithTask} attribute.
	 */
	public static final int FLAG_STOP_WITH_TASK = 0x0001;

	/**
	 * Bit in {@link #flags}: If set, the service will run in its own
	 * isolated process.  Set from the
	 * {@link android.R.attr#isolatedProcess} attribute.
	 */
	public static final int FLAG_ISOLATED_PROCESS = 0x0002;

	/**
	 * Bit in {@link #flags}: If set, a single instance of the service will
	 * run for all users on the device.  Set from the
	 * {@link android.R.attr#singleUser} attribute.
	 */
	public static final int FLAG_SINGLE_USER = 0x40000000;

	/**
	 * Options that have been set in the service declaration in the
	 * manifest.
	 * These include:
	 * {@link #FLAG_STOP_WITH_TASK}, {@link #FLAG_ISOLATED_PROCESS},
	 * {@link #FLAG_SINGLE_USER}.
	 */
	public int flags;

	public static final int FOREGROUND_SERVICE_TYPE_MANIFEST = -1;
	public static final int FOREGROUND_SERVICE_TYPE_NONE = 0;
	public static final int FOREGROUND_SERVICE_TYPE_DATA_SYNC = 1;
	public static final int FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK = 1 << 1;
	public static final int FOREGROUND_SERVICE_TYPE_PHONE_CALL = 1 << 2;
	public static final int FOREGROUND_SERVICE_TYPE_LOCATION = 1 << 3;
	public static final int FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE = 1 << 4;
	public static final int FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION = 1 << 5;
	public static final int FOREGROUND_SERVICE_TYPE_CAMERA = 1 << 6;
	public static final int FOREGROUND_SERVICE_TYPE_MICROPHONE = 1 << 7;
	public static final int FOREGROUND_SERVICE_TYPE_HEALTH = 1 << 8;
	public static final int FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING = 1 << 9;
	public static final int FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED = 1 << 10;
	public static final int FOREGROUND_SERVICE_TYPE_SHORT_SERVICE = 1 << 11;
	public static final int FOREGROUND_SERVICE_TYPE_FILE_MANAGEMENT = 1 << 12;
	public static final int FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING = 1 << 13;
	public static final int FOREGROUND_SERVICE_TYPE_SPECIAL_USE = 1 << 30;

	int mForegroundServiceType;

	public int getForegroundServiceType() { return mForegroundServiceType; }

	public ServiceInfo() {
	}

	public ServiceInfo(ServiceInfo orig) {
		super(orig);
		permission = orig.permission;
		flags = orig.flags;
		mForegroundServiceType = orig.mForegroundServiceType;
	}

	public void dump(Printer pw, String prefix) {
		super.dumpFront(pw, prefix);
		pw.println(prefix + "permission=" + permission);
		pw.println(prefix + "flags=0x" + Integer.toHexString(flags));
	}

	public String toString() {
		return "ServiceInfo{" + Integer.toHexString(System.identityHashCode(this)) + " " + name + "}";
	}

	/* AOSP ServiceInfo.writeToParcel()/ServiceInfo(Parcel)/CREATOR (Android 16). */
	public int describeContents() {
		return 0;
	}

	@Override
	public void writeToParcel(android.os.Parcel dest, int parcelableFlags) {
		super.writeToParcel(dest, parcelableFlags);
		dest.writeString8(permission);
		dest.writeInt(flags);
		dest.writeInt(mForegroundServiceType);
	}

	private ServiceInfo(android.os.Parcel source) {
		super(source);
		permission = source.readString8();
		flags = source.readInt();
		mForegroundServiceType = source.readInt();
	}

	public static final android.os.Parcelable.Creator<ServiceInfo> CREATOR = new android.os.Parcelable.Creator<ServiceInfo>() {
		public ServiceInfo createFromParcel(android.os.Parcel source) {
			return new ServiceInfo(source);
		}

		public ServiceInfo[] newArray(int size) {
			return new ServiceInfo[size];
		}
	};
}
