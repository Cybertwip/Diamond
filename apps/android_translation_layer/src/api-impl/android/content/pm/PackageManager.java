/*
 * Copyright (C) 2006 The Android Open Source Project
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

import android.annotation.NonNull;
import android.annotation.SystemApi;
import android.annotation.SdkConstant;
import android.annotation.SdkConstant.SdkConstantType;
import android.app.AppOpsManager;
import android.atl.ATLLoadedApp;
import android.atl.ATLLoadedAppManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.IntentSender;
import android.content.pm.PackageParser.Service;
import android.content.pm.PackageParser.ServiceIntentInfo;
import android.content.res.Resources;
import android.content.res.XmlResourceParser;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.os.Environment;
import android.os.UserHandle;
import android.util.AndroidException;
import android.util.DisplayMetrics;
import android.util.Slog;
import java.io.File;
import java.util.*;

class IPackageInstallObserver {}
class VerificationParams {}
class ContainerEncryptionParams {}
class IPackageDeleteObserver {}
class IPackageDataObserver {}
abstract class IPackageStatsObserver {
	public abstract void onGetStatsCompleted(PackageStats stats, boolean succeeded) throws android.os.RemoteException;
}
class VerifierDeviceIdentity {}
class IPackageMoveObserver {}

/**
 * Class for retrieving various kinds of information related to the application
 * packages that are currently installed on the device.
 *
 * You can find this class through {@link Context#getPackageManager}.
 */
public class PackageManager {

	/* AOSP PackageManager.Property (android-16.0.0_r4) */
	public static final class Property implements android.os.Parcelable {
		private static final int TYPE_BOOLEAN = 1;
		private static final int TYPE_FLOAT = 2;
		private static final int TYPE_INTEGER = 3;
		private static final int TYPE_RESOURCE = 4;
		private static final int TYPE_STRING = 5;
		private final String mName;
		private final int mType;
		private final String mClassName;
		private final String mPackageName;
		private boolean mBooleanValue;
		private float mFloatValue;
		private int mIntegerValue;
		private String mStringValue;

		public Property(String name, int type, String packageName, String className) {
			if (type < TYPE_BOOLEAN || type > TYPE_STRING) {
				throw new IllegalArgumentException("Invalid type");
			}
			this.mName = Objects.requireNonNull(name);
			this.mType = type;
			this.mPackageName = Objects.requireNonNull(packageName);
			this.mClassName = className;
		}

		public Property(String name, boolean value, String packageName, String className) {
			this(name, TYPE_BOOLEAN, packageName, className);
			mBooleanValue = value;
		}

		public Property(String name, float value, String packageName, String className) {
			this(name, TYPE_FLOAT, packageName, className);
			mFloatValue = value;
		}

		public Property(String name, int value, boolean isResource, String packageName, String className) {
			this(name, isResource ? TYPE_RESOURCE : TYPE_INTEGER, packageName, className);
			mIntegerValue = value;
		}

		public Property(String name, String value, String packageName, String className) {
			this(name, TYPE_STRING, packageName, className);
			mStringValue = value;
		}

		public int getType() {
			return mType;
		}

		public String getName() {
			return mName;
		}

		public String getPackageName() {
			return mPackageName;
		}

		public String getClassName() {
			return mClassName;
		}

		public boolean getBoolean() {
			return mBooleanValue;
		}

		public boolean isBoolean() {
			return mType == TYPE_BOOLEAN;
		}

		public float getFloat() {
			return mFloatValue;
		}

		public boolean isFloat() {
			return mType == TYPE_FLOAT;
		}

		public int getInteger() {
			return mType == TYPE_INTEGER ? mIntegerValue : 0;
		}

		public boolean isInteger() {
			return mType == TYPE_INTEGER;
		}

		public int getResourceId() {
			return mType == TYPE_RESOURCE ? mIntegerValue : 0;
		}

		public boolean isResourceId() {
			return mType == TYPE_RESOURCE;
		}

		public String getString() {
			return mStringValue;
		}

		public boolean isString() {
			return mType == TYPE_STRING;
		}

		public android.os.Bundle toBundle(android.os.Bundle outBundle) {
			final android.os.Bundle b = outBundle == null || outBundle == android.os.Bundle.EMPTY ? new android.os.Bundle() : outBundle;
			if (mType == TYPE_BOOLEAN) {
				b.putBoolean(mName, mBooleanValue);
			} else if (mType == TYPE_FLOAT) {
				b.putFloat(mName, mFloatValue);
			} else if (mType == TYPE_INTEGER) {
				b.putInt(mName, mIntegerValue);
			} else if (mType == TYPE_RESOURCE) {
				b.putInt(mName, mIntegerValue);
			} else if (mType == TYPE_STRING) {
				b.putString(mName, mStringValue);
			}
			return b;
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(android.os.Parcel dest, int flags) {
			dest.writeString(mName);
			dest.writeInt(mType);
			dest.writeString(mPackageName);
			dest.writeString(mClassName);
			if (mType == TYPE_BOOLEAN) {
				dest.writeBoolean(mBooleanValue);
			} else if (mType == TYPE_FLOAT) {
				dest.writeFloat(mFloatValue);
			} else if (mType == TYPE_INTEGER) {
				dest.writeInt(mIntegerValue);
			} else if (mType == TYPE_RESOURCE) {
				dest.writeInt(mIntegerValue);
			} else if (mType == TYPE_STRING) {
				dest.writeString(mStringValue);
			}
		}

		public static final android.os.Parcelable.Creator<Property> CREATOR = new android.os.Parcelable.Creator<Property>() {
			@Override
			public Property createFromParcel(android.os.Parcel source) {
				final String name = source.readString();
				final int type = source.readInt();
				final String packageName = source.readString();
				final String className = source.readString();
				if (type == TYPE_BOOLEAN) {
					return new Property(name, source.readBoolean(), packageName, className);
				} else if (type == TYPE_FLOAT) {
					return new Property(name, source.readFloat(), packageName, className);
				} else if (type == TYPE_INTEGER) {
					return new Property(name, source.readInt(), false, packageName, className);
				} else if (type == TYPE_RESOURCE) {
					return new Property(name, source.readInt(), true, packageName, className);
				} else if (type == TYPE_STRING) {
					return new Property(name, source.readString(), packageName, className);
				}
				return null;
			}

			@Override
			public Property[] newArray(int size) {
				return new Property[size];
			}
		};

		@Override
		public boolean equals(Object obj) {
			if (!(obj instanceof Property)) {
				return false;
			}
			final Property property = (Property)obj;
			return mType == property.mType &&
			    Objects.equals(mName, property.mName) &&
			    Objects.equals(mClassName, property.mClassName) &&
			    Objects.equals(mPackageName, property.mPackageName) &&
			    (mType == TYPE_BOOLEAN ? mBooleanValue == property.mBooleanValue :
			     mType == TYPE_FLOAT ? Float.compare(mFloatValue, property.mFloatValue) == 0 :
			     mType == TYPE_INTEGER ? mIntegerValue == property.mIntegerValue :
			     mType == TYPE_RESOURCE ? mIntegerValue == property.mIntegerValue :
			     mStringValue.equals(property.mStringValue));
		}

		@Override
		public int hashCode() {
			int result = Objects.hash(mName, mType, mClassName, mPackageName);
			if (mType == TYPE_BOOLEAN) {
				result = 31 * result + (mBooleanValue ? 1 : 0);
			} else if (mType == TYPE_FLOAT) {
				result = 31 * result + Float.floatToIntBits(mFloatValue);
			} else if (mType == TYPE_INTEGER) {
				result = 31 * result + mIntegerValue;
			} else if (mType == TYPE_RESOURCE) {
				result = 31 * result + mIntegerValue;
			} else if (mType == TYPE_STRING) {
				result = 31 * result + mStringValue.hashCode();
			}
			return result;
		}
	}

	/* AOSP ApplicationPackageManager.getProperty(String, String) -> PackageManagerService.getPropertyAsUser(): the
	 * <property> of the package's <application> with that name, else NameNotFoundException */
	public Property getProperty(String propertyName, String packageName) throws NameNotFoundException {
		Objects.requireNonNull(packageName);
		Objects.requireNonNull(propertyName);
		PackageParser.Package pkg = parsedPackage(packageName);
		Property property = pkg != null ? pkg.mProperties.get(propertyName) : null;
		if (property == null)
			throw new NameNotFoundException();
		return property;
	}


	private final static String TAG = "PackageManager";

	/**
	 * This exception is thrown when a given package, application, or component
	 * name cannot be found.
	 */
	public static class NameNotFoundException extends AndroidException {
		public NameNotFoundException() {
		}

		public NameNotFoundException(String name) {
			super(name);
		}
	}

	/**
	 * {@link PackageInfo} flag: return information about
	 * activities in the package in {@link PackageInfo#activities}.
	 */
	public static final int GET_ACTIVITIES = 0x00000001;

	/**
	 * {@link PackageInfo} flag: return information about
	 * intent receivers in the package in
	 * {@link PackageInfo#receivers}.
	 */
	public static final int GET_RECEIVERS = 0x00000002;

	/**
	 * {@link PackageInfo} flag: return information about
	 * services in the package in {@link PackageInfo#services}.
	 */
	public static final int GET_SERVICES = 0x00000004;

	/**
	 * {@link PackageInfo} flag: return information about
	 * content providers in the package in
	 * {@link PackageInfo#providers}.
	 */
	public static final int GET_PROVIDERS = 0x00000008;

	/**
	 * {@link PackageInfo} flag: return information about
	 * instrumentation in the package in
	 * {@link PackageInfo#instrumentation}.
	 */
	public static final int GET_INSTRUMENTATION = 0x00000010;

	/**
	 * {@link PackageInfo} flag: return information about the
	 * intent filters supported by the activity.
	 */
	public static final int GET_INTENT_FILTERS = 0x00000020;

	/**
	 * {@link PackageInfo} flag: return information about the
	 * signatures included in the package.
	 */
	public static final int GET_SIGNATURES = 0x00000040;

	/**
	 * {@link ResolveInfo} flag: return the IntentFilter that
	 * was matched for a particular ResolveInfo in
	 * {@link ResolveInfo#filter}.
	 */
	public static final int GET_RESOLVED_FILTER = 0x00000040;

	/**
	 * {@link ComponentInfo} flag: return the {@link ComponentInfo#metaData}
	 * data {@link android.os.Bundle}s that are associated with a component.
	 * This applies for any API returning a ComponentInfo subclass.
	 */
	public static final int GET_META_DATA = 0x00000080;
	/* AOSP PackageManager.INSTALL_REASON_* */
	public static final int INSTALL_REASON_UNKNOWN = 0;
	public static final int INSTALL_REASON_POLICY = 1;
	public static final int INSTALL_REASON_DEVICE_RESTORE = 2;
	public static final int INSTALL_REASON_DEVICE_SETUP = 3;
	public static final int INSTALL_REASON_USER = 4;

	public static final int INSTALL_SCENARIO_DEFAULT = 0;
	public static final int INSTALL_SCENARIO_FAST = 1;
	public static final int INSTALL_SCENARIO_BULK = 2;
	public static final int INSTALL_SCENARIO_BULK_SECONDARY = 3;

	/**
	 * {@link PackageInfo} flag: return the
	 * {@link PackageInfo#gids group ids} that are associated with an
	 * application.
	 * This applies for any API returning a PackageInfo class, either
	 * directly or nested inside of another.
	 */
	public static final int GET_GIDS = 0x00000100;

	/**
	 * {@link PackageInfo} flag: include disabled components in the returned info.
	 */
	public static final int GET_DISABLED_COMPONENTS = 0x00000200;

	/**
	 * {@link ApplicationInfo} flag: return the
	 * {@link ApplicationInfo#sharedLibraryFiles paths to the shared libraries}
	 * that are associated with an application.
	 * This applies for any API returning an ApplicationInfo class, either
	 * directly or nested inside of another.
	 */
	public static final int GET_SHARED_LIBRARY_FILES = 0x00000400;

	/**
	 * {@link ProviderInfo} flag: return the
	 * {@link ProviderInfo#uriPermissionPatterns URI permission patterns}
	 * that are associated with a content provider.
	 * This applies for any API returning a ProviderInfo class, either
	 * directly or nested inside of another.
	 */
	public static final int GET_URI_PERMISSION_PATTERNS = 0x00000800;
	/**
	 * {@link PackageInfo} flag: return information about
	 * permissions in the package in
	 * {@link PackageInfo#permissions}.
	 */
	public static final int GET_PERMISSIONS = 0x00001000;

	/**
	 * Flag parameter to retrieve some information about all applications (even
	 * uninstalled ones) which have data directories. This state could have
	 * resulted if applications have been deleted with flag
	 * {@code DONT_DELETE_DATA} with a possibility of being replaced or
	 * reinstalled in future.
	 * <p>
	 * Note: this flag may cause less information about currently installed
	 * applications to be returned.
	 */
	public static final int GET_UNINSTALLED_PACKAGES = 0x00002000;

	/**
	 * {@link PackageInfo} flag: return information about
	 * hardware preferences in
	 * {@link PackageInfo#configPreferences PackageInfo.configPreferences} and
	 * requested features in {@link PackageInfo#reqFeatures
	 * PackageInfo.reqFeatures}.
	 */
	public static final int GET_CONFIGURATIONS = 0x00004000;

	/**
	 * {@link PackageInfo} flag: include disabled components which are in
	 * that state only because of {@link #COMPONENT_ENABLED_STATE_DISABLED_UNTIL_USED}
	 * in the returned info.  Note that if you set this flag, applications
	 * that are in this disabled state will be reported as enabled.
	 */
	public static final int GET_DISABLED_UNTIL_USED_COMPONENTS = 0x00008000;

	/**
	 * Resolution and querying flag: if set, only filters that support the
	 * {@link android.content.Intent#CATEGORY_DEFAULT} will be considered for
	 * matching.  This is a synonym for including the CATEGORY_DEFAULT in your
	 * supplied Intent.
	 */
	public static final int MATCH_DEFAULT_ONLY = 0x00010000;

	/**
	 * {@link PackageInfo} flag: return the signing certificates associated with
	 * this package.  Each entry is a signing certificate that the package
	 * has proven it is authorized to use, usually a past signing certificate from
	 * which it has rotated.
	 */
	public static final int GET_SIGNING_CERTIFICATES = 0x08000000;

	/**
	 * Permission check result: this is returned by {@link #checkPermission}
	 * if the permission has been granted to the given package.
	 */
	public static final int PERMISSION_GRANTED = 0;

	/**
	 * Permission check result: this is returned by {@link #checkPermission}
	 * if the permission has not been granted to the given package.
	 */
	public static final int PERMISSION_DENIED = -1;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if all signatures on the two packages match.
	 */
	public static final int SIGNATURE_MATCH = 0;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if neither of the two packages is signed.
	 */
	public static final int SIGNATURE_NEITHER_SIGNED = 1;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if the first package is not signed but the second is.
	 */
	public static final int SIGNATURE_FIRST_NOT_SIGNED = -1;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if the second package is not signed but the first is.
	 */
	public static final int SIGNATURE_SECOND_NOT_SIGNED = -2;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if not all signatures on both packages match.
	 */
	public static final int SIGNATURE_NO_MATCH = -3;

	/**
	 * Signature check result: this is returned by {@link #checkSignatures}
	 * if either of the packages are not valid.
	 */
	public static final int SIGNATURE_UNKNOWN_PACKAGE = -4;

	/**
	 * Flag for {@link #setApplicationEnabledSetting(String, int, int)}
	 * and {@link #setComponentEnabledSetting(ComponentName, int, int)}: This
	 * component or application is in its default enabled state (as specified
	 * in its manifest).
	 */
	public static final int COMPONENT_ENABLED_STATE_DEFAULT = 0;

	/**
	 * Flag for {@link #setApplicationEnabledSetting(String, int, int)}
	 * and {@link #setComponentEnabledSetting(ComponentName, int, int)}: This
	 * component or application has been explictily enabled, regardless of
	 * what it has specified in its manifest.
	 */
	public static final int COMPONENT_ENABLED_STATE_ENABLED = 1;

	/**
	 * Flag for {@link #setApplicationEnabledSetting(String, int, int)}
	 * and {@link #setComponentEnabledSetting(ComponentName, int, int)}: This
	 * component or application has been explicitly disabled, regardless of
	 * what it has specified in its manifest.
	 */
	public static final int COMPONENT_ENABLED_STATE_DISABLED = 2;

	/**
	 * Flag for {@link #setApplicationEnabledSetting(String, int, int)} only: The
	 * user has explicitly disabled the application, regardless of what it has
	 * specified in its manifest.  Because this is due to the user's request,
	 * they may re-enable it if desired through the appropriate system UI.  This
	 * option currently <strong>cannot</strong> be used with
	 * {@link #setComponentEnabledSetting(ComponentName, int, int)}.
	 */
	public static final int COMPONENT_ENABLED_STATE_DISABLED_USER = 3;

	/**
	 * Flag for {@link #setApplicationEnabledSetting(String, int, int)} only: This
	 * application should be considered, until the point where the user actually
	 * wants to use it.  This means that it will not normally show up to the user
	 * (such as in the launcher), but various parts of the user interface can
	 * use {@link #GET_DISABLED_UNTIL_USED_COMPONENTS} to still see it and allow
	 * the user to select it (as for example an IME, device admin, etc).  Such code,
	 * once the user has selected the app, should at that point also make it enabled.
	 * This option currently <strong>can not</strong> be used with
	 * {@link #setComponentEnabledSetting(ComponentName, int, int)}.
	 */
	public static final int COMPONENT_ENABLED_STATE_DISABLED_UNTIL_USED = 4;

	/**
	 * Flag parameter for {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} to
	 * indicate that this package should be installed as forward locked, i.e. only the app itself
	 * should have access to its code and non-resource assets.
	 * @hide
	 */
	public static final int INSTALL_FORWARD_LOCK = 0x00000001;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that you want to replace an already
	 * installed package, if one exists.
	 * @hide
	 */
	public static final int INSTALL_REPLACE_EXISTING = 0x00000002;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that you want to
	 * allow test packages (those that have set android:testOnly in their
	 * manifest) to be installed.
	 * @hide
	 */
	public static final int INSTALL_ALLOW_TEST = 0x00000004;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that this
	 * package has to be installed on the sdcard.
	 * @hide
	 */
	public static final int INSTALL_EXTERNAL = 0x00000008;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that this package
	 * has to be installed on the sdcard.
	 * @hide
	 */
	public static final int INSTALL_INTERNAL = 0x00000010;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that this install
	 * was initiated via ADB.
	 *
	 * @hide
	 */
	public static final int INSTALL_FROM_ADB = 0x00000020;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that this install
	 * should immediately be visible to all users.
	 *
	 * @hide
	 */
	public static final int INSTALL_ALL_USERS = 0x00000040;

	/**
	 * Flag parameter for {@link #installPackage} to indicate that it is okay
	 * to install an update to an app where the newly installed app has a lower
	 * version code than the currently installed app.
	 *
	 * @hide
	 */
	public static final int INSTALL_ALLOW_DOWNGRADE = 0x00000080;

	/** @hide */
	public static final int INSTALL_GRANT_ALL_REQUESTED_PERMISSIONS = 0x00000100;
	/** @hide */
	public static final int INSTALL_DONT_KILL_APP = 0x00001000;
	/** @hide */
	public static final int INSTALL_ALL_WHITELIST_RESTRICTED_PERMISSIONS = 0x00400000;

	/**
	 * Flag parameter for
	 * {@link #setComponentEnabledSetting(android.content.ComponentName, int, int)} to indicate
	 * that you don't want to kill the app containing the component.  Be careful when you set this
	 * since changing component states can make the containing application's behavior unpredictable.
	 */
	public static final int DONT_KILL_APP = 0x00000001;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} on success.
	 * @hide
	 */
	public static final int INSTALL_SUCCEEDED = 1;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if the package is
	 * already installed.
	 * @hide
	 */
	public static final int INSTALL_FAILED_ALREADY_EXISTS = -1;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if the package archive
	 * file is invalid.
	 * @hide
	 */
	public static final int INSTALL_FAILED_INVALID_APK = -2;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if the URI passed in
	 * is invalid.
	 * @hide
	 */
	public static final int INSTALL_FAILED_INVALID_URI = -3;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if the package manager
	 * service found that the device didn't have enough storage space to install the app.
	 * @hide
	 */
	public static final int INSTALL_FAILED_INSUFFICIENT_STORAGE = -4;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if a
	 * package is already installed with the same name.
	 * @hide
	 */
	public static final int INSTALL_FAILED_DUPLICATE_PACKAGE = -5;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the requested shared user does not exist.
	 * @hide
	 */
	public static final int INSTALL_FAILED_NO_SHARED_USER = -6;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * a previously installed package of the same name has a different signature
	 * than the new package (and the old package's data was not removed).
	 * @hide
	 */
	public static final int INSTALL_FAILED_UPDATE_INCOMPATIBLE = -7;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package is requested a shared user which is already installed on the
	 * device and does not have matching signature.
	 * @hide
	 */
	public static final int INSTALL_FAILED_SHARED_USER_INCOMPATIBLE = -8;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package uses a shared library that is not available.
	 * @hide
	 */
	public static final int INSTALL_FAILED_MISSING_SHARED_LIBRARY = -9;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package uses a shared library that is not available.
	 * @hide
	 */
	public static final int INSTALL_FAILED_REPLACE_COULDNT_DELETE = -10;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package failed while optimizing and validating its dex files,
	 * either because there was not enough storage or the validation failed.
	 * @hide
	 */
	public static final int INSTALL_FAILED_DEXOPT = -11;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package failed because the current SDK version is older than
	 * that required by the package.
	 * @hide
	 */
	public static final int INSTALL_FAILED_OLDER_SDK = -12;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package failed because it contains a content provider with the
	 * same authority as a provider already installed in the system.
	 * @hide
	 */
	public static final int INSTALL_FAILED_CONFLICTING_PROVIDER = -13;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package failed because the current SDK version is newer than
	 * that required by the package.
	 * @hide
	 */
	public static final int INSTALL_FAILED_NEWER_SDK = -14;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package failed because it has specified that it is a test-only
	 * package and the caller has not supplied the {@link #INSTALL_ALLOW_TEST}
	 * flag.
	 * @hide
	 */
	public static final int INSTALL_FAILED_TEST_ONLY = -15;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the package being installed contains native code, but none that is
	 * compatible with the the device's CPU_ABI.
	 * @hide
	 */
	public static final int INSTALL_FAILED_CPU_ABI_INCOMPATIBLE = -16;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package uses a feature that is not available.
	 * @hide
	 */
	public static final int INSTALL_FAILED_MISSING_FEATURE = -17;

	// ------ Errors related to sdcard
	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * a secure container mount point couldn't be accessed on external media.
	 * @hide
	 */
	public static final int INSTALL_FAILED_CONTAINER_ERROR = -18;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package couldn't be installed in the specified install
	 * location.
	 * @hide
	 */
	public static final int INSTALL_FAILED_INVALID_INSTALL_LOCATION = -19;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package couldn't be installed in the specified install
	 * location because the media is not available.
	 * @hide
	 */
	public static final int INSTALL_FAILED_MEDIA_UNAVAILABLE = -20;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package couldn't be installed because the verification timed out.
	 * @hide
	 */
	public static final int INSTALL_FAILED_VERIFICATION_TIMEOUT = -21;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package couldn't be installed because the verification did not succeed.
	 * @hide
	 */
	public static final int INSTALL_FAILED_VERIFICATION_FAILURE = -22;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the package changed from what the calling program expected.
	 * @hide
	 */
	public static final int INSTALL_FAILED_PACKAGE_CHANGED = -23;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package is assigned a different UID than it previously held.
	 * @hide
	 */
	public static final int INSTALL_FAILED_UID_CHANGED = -24;

	/**
	 * Installation return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)} if
	 * the new package has an older version code than the currently installed package.
	 * @hide
	 */
	public static final int INSTALL_FAILED_VERSION_DOWNGRADE = -25;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser was given a path that is not a file, or does not end with the expected
	 * '.apk' extension.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_NOT_APK = -100;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser was unable to retrieve the AndroidManifest.xml file.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_BAD_MANIFEST = -101;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser encountered an unexpected exception.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_UNEXPECTED_EXCEPTION = -102;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser did not find any certificates in the .apk.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_NO_CERTIFICATES = -103;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser found inconsistent certificates on the files in the .apk.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_INCONSISTENT_CERTIFICATES = -104;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser encountered a CertificateEncodingException in one of the
	 * files in the .apk.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_CERTIFICATE_ENCODING = -105;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser encountered a bad or missing package name in the manifest.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_BAD_PACKAGE_NAME = -106;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser encountered a bad shared user id name in the manifest.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_BAD_SHARED_USER_ID = -107;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser encountered some structural problem in the manifest.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_MANIFEST_MALFORMED = -108;

	/**
	 * Installation parse return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the parser did not find any actionable tags (instrumentation or application)
	 * in the manifest.
	 * @hide
	 */
	public static final int INSTALL_PARSE_FAILED_MANIFEST_EMPTY = -109;

	/**
	 * Installation failed return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the system failed to install the package because of system issues.
	 * @hide
	 */
	public static final int INSTALL_FAILED_INTERNAL_ERROR = -110;

	/**
	 * Installation failed return code: this is passed to the {@link IPackageInstallObserver} by
	 * {@link #installPackage(android.net.Uri, IPackageInstallObserver, int)}
	 * if the system failed to install the package because the user is restricted from installing
	 * apps.
	 * @hide
	 */
	public static final int INSTALL_FAILED_USER_RESTRICTED = -111;

	/**
	 * Flag parameter for {@link #deletePackage} to indicate that you don't want to delete the
	 * package's data directory.
	 *
	 * @hide
	 */
	public static final int DELETE_KEEP_DATA = 0x00000001;

	/**
	 * Flag parameter for {@link #deletePackage} to indicate that you want the
	 * package deleted for all users.
	 *
	 * @hide
	 */
	public static final int DELETE_ALL_USERS = 0x00000002;

	/**
	 * Flag parameter for {@link #deletePackage} to indicate that, if you are calling
	 * uninstall on a system that has been updated, then don't do the normal process
	 * of uninstalling the update and rolling back to the older system version (which
	 * needs to happen for all users); instead, just mark the app as uninstalled for
	 * the current user.
	 *
	 * @hide
	 */
	public static final int DELETE_SYSTEM_APP = 0x00000004;

	/**
	 * Return code for when package deletion succeeds. This is passed to the
	 * {@link IPackageDeleteObserver} by {@link #deletePackage()} if the system
	 * succeeded in deleting the package.
	 *
	 * @hide
	 */
	public static final int DELETE_SUCCEEDED = 1;

	/**
	 * Deletion failed return code: this is passed to the
	 * {@link IPackageDeleteObserver} by {@link #deletePackage()} if the system
	 * failed to delete the package for an unspecified reason.
	 *
	 * @hide
	 */
	public static final int DELETE_FAILED_INTERNAL_ERROR = -1;

	/**
	 * Deletion failed return code: this is passed to the
	 * {@link IPackageDeleteObserver} by {@link #deletePackage()} if the system
	 * failed to delete the package because it is the active DevicePolicy
	 * manager.
	 *
	 * @hide
	 */
	public static final int DELETE_FAILED_DEVICE_POLICY_MANAGER = -2;

	/**
	 * Deletion failed return code: this is passed to the
	 * {@link IPackageDeleteObserver} by {@link #deletePackage()} if the system
	 * failed to delete the package since the user is restricted.
	 *
	 * @hide
	 */
	public static final int DELETE_FAILED_USER_RESTRICTED = -3;

	/**
	 * Return code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)} when the
	 * package has been successfully moved by the system.
	 *
	 * @hide
	 */
	public static final int MOVE_SUCCEEDED = 1;
	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * when the package hasn't been successfully moved by the system
	 * because of insufficient memory on specified media.
	 * @hide
	 */
	public static final int MOVE_FAILED_INSUFFICIENT_STORAGE = -1;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * if the specified package doesn't exist.
	 * @hide
	 */
	public static final int MOVE_FAILED_DOESNT_EXIST = -2;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * if the specified package cannot be moved since its a system package.
	 * @hide
	 */
	public static final int MOVE_FAILED_SYSTEM_PACKAGE = -3;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * if the specified package cannot be moved since its forward locked.
	 * @hide
	 */
	public static final int MOVE_FAILED_FORWARD_LOCKED = -4;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * if the specified package cannot be moved to the specified location.
	 * @hide
	 */
	public static final int MOVE_FAILED_INVALID_LOCATION = -5;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)}
	 * if the specified package cannot be moved to the specified location.
	 * @hide
	 */
	public static final int MOVE_FAILED_INTERNAL_ERROR = -6;

	/**
	 * Error code that is passed to the {@link IPackageMoveObserver} by
	 * {@link #movePackage(android.net.Uri, IPackageMoveObserver)} if the
	 * specified package already has an operation pending in the
	 * {@link PackageHandler} queue.
	 *
	 * @hide
	 */
	public static final int MOVE_FAILED_OPERATION_PENDING = -7;

	/**
	 * Flag parameter for {@link #movePackage} to indicate that
	 * the package should be moved to internal storage if its
	 * been installed on external media.
	 * @hide
	 */
	public static final int MOVE_INTERNAL = 0x00000001;

	/**
	 * Flag parameter for {@link #movePackage} to indicate that
	 * the package should be moved to external media.
	 * @hide
	 */
	public static final int MOVE_EXTERNAL_MEDIA = 0x00000002;

	/**
	 * Usable by the required verifier as the {@code verificationCode} argument
	 * for {@link PackageManager#verifyPendingInstall} to indicate that it will
	 * allow the installation to proceed without any of the optional verifiers
	 * needing to vote.
	 *
	 * @hide
	 */
	public static final int VERIFICATION_ALLOW_WITHOUT_SUFFICIENT = 2;

	/**
	 * Used as the {@code verificationCode} argument for
	 * {@link PackageManager#verifyPendingInstall} to indicate that the calling
	 * package verifier allows the installation to proceed.
	 */
	public static final int VERIFICATION_ALLOW = 1;

	/**
	 * Used as the {@code verificationCode} argument for
	 * {@link PackageManager#verifyPendingInstall} to indicate the calling
	 * package verifier does not vote to allow the installation to proceed.
	 */
	public static final int VERIFICATION_REJECT = -1;

	/**
	 * Can be used as the {@code millisecondsToDelay} argument for
	 * {@link PackageManager#extendVerificationTimeout}. This is the
	 * maximum time {@code PackageManager} waits for the verification
	 * agent to return (in milliseconds).
	 */
	public static final long MAXIMUM_VERIFICATION_TIMEOUT = 60 * 60 * 1000;

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and {@link #hasSystemFeature}: The device's
	 * audio pipeline is low-latency, more suitable for audio applications sensitive to delays or
	 * lag in sound input or output.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_AUDIO_LOW_LATENCY = "android.hardware.audio.low_latency";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes at least one form of audio
	 * output, as defined in the Android Compatibility Definition Document (CDD)
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_AUDIO_OUTPUT = "android.hardware.audio.output";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device is capable of communicating with
	 * other devices via Bluetooth.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_BLUETOOTH = "android.hardware.bluetooth";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device is capable of communicating with
	 * other devices via Bluetooth Low Energy radio.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_BLUETOOTH_LE = "android.hardware.bluetooth_le";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a camera facing away
	 * from the screen.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA = "android.hardware.camera";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's camera supports auto-focus.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA_AUTOFOCUS = "android.hardware.camera.autofocus";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has at least one camera pointing in
	 * some direction.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA_ANY = "android.hardware.camera.any";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's camera supports flash.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA_FLASH = "android.hardware.camera.flash";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device can support having an external camera connected to it.
	 * The external camera may not always be connected or available to applications to use.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA_EXTERNAL = "android.hardware.camera.external";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a front facing camera.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CAMERA_FRONT = "android.hardware.camera.front";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device is capable of communicating with
	 * consumer IR devices.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_CONSUMER_IR = "android.hardware.consumerir";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports one or more methods of
	 * reporting current location.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_LOCATION = "android.hardware.location";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a Global Positioning System
	 * receiver and can report precise location.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_LOCATION_GPS = "android.hardware.location.gps";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device can report location with coarse
	 * accuracy using a network-based geolocation system.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_LOCATION_NETWORK = "android.hardware.location.network";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device can record audio via a
	 * microphone.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_MICROPHONE = "android.hardware.microphone";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device can communicate using Near-Field
	 * Communications (NFC).
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_NFC = "android.hardware.nfc";

	public static final String FEATURE_FINGERPRINT = "android.hardware.fingerprint";

	public static final String FEATURE_FACE = "android.hardware.biometrics.face";

	public static final String FEATURE_IRIS = "android.hardware.biometrics.iris";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports host-
	 * based NFC card emulation.
	 *
	 * TODO remove when depending apps have moved to new constant.
	 * @hide
	 * @deprecated
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_NFC_HCE = "android.hardware.nfc.hce";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports host-
	 * based NFC card emulation.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_NFC_HOST_CARD_EMULATION = "android.hardware.nfc.hce";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes an accelerometer.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_ACCELEROMETER = "android.hardware.sensor.accelerometer";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a barometer (air
	 * pressure sensor.)
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_BAROMETER = "android.hardware.sensor.barometer";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a magnetometer (compass).
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_COMPASS = "android.hardware.sensor.compass";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a gyroscope.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_GYROSCOPE = "android.hardware.sensor.gyroscope";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a light sensor.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_LIGHT = "android.hardware.sensor.light";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a proximity sensor.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_PROXIMITY = "android.hardware.sensor.proximity";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a hardware step counter.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_STEP_COUNTER = "android.hardware.sensor.stepcounter";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device includes a hardware step detector.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SENSOR_STEP_DETECTOR = "android.hardware.sensor.stepdetector";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a telephony radio with data
	 * communication support.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY = "android.hardware.telephony";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a CDMA telephony stack.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_CDMA = "android.hardware.telephony.cdma";

	/** AOSP: the device supports circuit-switched calls (TelephonyManager/Telecom) */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_CALLING = "android.hardware.telephony.calling";

	/** AOSP: the device supports cellular data */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_DATA = "android.hardware.telephony.data";

	/** AOSP: the device supports SMS/MMS */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_MESSAGING = "android.hardware.telephony.messaging";

	/** AOSP: the device supports subscriptions (SubscriptionManager) */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_SUBSCRIPTION = "android.hardware.telephony.subscription";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device has a GSM telephony stack.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEPHONY_GSM = "android.hardware.telephony.gsm";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports connecting to USB devices
	 * as the USB host.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_USB_HOST = "android.hardware.usb.host";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports connecting to USB accessories.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_USB_ACCESSORY = "android.hardware.usb.accessory";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The SIP API is enabled on the device.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SIP = "android.software.sip";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports SIP-based VOIP.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SIP_VOIP = "android.software.sip.voip";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's display has a touch screen.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TOUCHSCREEN = "android.hardware.touchscreen";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's touch screen supports
	 * multitouch sufficient for basic two-finger gesture detection.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TOUCHSCREEN_MULTITOUCH = "android.hardware.touchscreen.multitouch";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's touch screen is capable of
	 * tracking two or more fingers fully independently.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TOUCHSCREEN_MULTITOUCH_DISTINCT = "android.hardware.touchscreen.multitouch.distinct";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device's touch screen is capable of
	 * tracking a full hand of fingers fully independently -- that is, 5 or
	 * more simultaneous independent pointers.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TOUCHSCREEN_MULTITOUCH_JAZZHAND = "android.hardware.touchscreen.multitouch.jazzhand";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device does not have a touch screen, but
	 * does support touch emulation for basic events. For instance, the
	 * device might use a mouse or remote control to drive a cursor, and
	 * emulate basic touch pointer events like down, up, drag, etc. All
	 * devices that support android.hardware.touchscreen or a sub-feature are
	 * presumed to also support faketouch.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_FAKETOUCH = "android.hardware.faketouch";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device does not have a touch screen, but
	 * does support touch emulation for basic events that supports distinct
	 * tracking of two or more fingers.  This is an extension of
	 * {@link #FEATURE_FAKETOUCH} for input devices with this capability.  Note
	 * that unlike a distinct multitouch screen as defined by
	 * {@link #FEATURE_TOUCHSCREEN_MULTITOUCH_DISTINCT}, these kinds of input
	 * devices will not actually provide full two-finger gestures since the
	 * input is being transformed to cursor movement on the screen.  That is,
	 * single finger gestures will move a cursor; two-finger swipes will
	 * result in single-finger touch events; other two-finger gestures will
	 * result in the corresponding two-finger touch event.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_FAKETOUCH_MULTITOUCH_DISTINCT = "android.hardware.faketouch.multitouch.distinct";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device does not have a touch screen, but
	 * does support touch emulation for basic events that supports tracking
	 * a hand of fingers (5 or more fingers) fully independently.
	 * This is an extension of
	 * {@link #FEATURE_FAKETOUCH} for input devices with this capability.  Note
	 * that unlike a multitouch screen as defined by
	 * {@link #FEATURE_TOUCHSCREEN_MULTITOUCH_JAZZHAND}, not all two finger
	 * gestures can be detected due to the limitations described for
	 * {@link #FEATURE_FAKETOUCH_MULTITOUCH_DISTINCT}.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_FAKETOUCH_MULTITOUCH_JAZZHAND = "android.hardware.faketouch.multitouch.jazzhand";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports portrait orientation
	 * screens.  For backwards compatibility, you can assume that if neither
	 * this nor {@link #FEATURE_SCREEN_LANDSCAPE} is set then the device supports
	 * both portrait and landscape.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SCREEN_PORTRAIT = "android.hardware.screen.portrait";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports landscape orientation
	 * screens.  For backwards compatibility, you can assume that if neither
	 * this nor {@link #FEATURE_SCREEN_PORTRAIT} is set then the device supports
	 * both portrait and landscape.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_SCREEN_LANDSCAPE = "android.hardware.screen.landscape";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports live wallpapers.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_LIVE_WALLPAPER = "android.software.live_wallpaper";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports app widgets.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_APP_WIDGETS = "android.software.app_widgets";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports a home screen that is replaceable
	 * by third party applications.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_HOME_SCREEN = "android.software.home_screen";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports adding new input methods implemented
	 * with the {@link android.inputmethodservice.InputMethodService} API.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_INPUT_METHODS = "android.software.input_methods";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports device policy enforcement via device admins.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_DEVICE_ADMIN = "android.software.device_admin";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports WiFi (802.11) networking.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_WIFI = "android.hardware.wifi";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports Wi-Fi Direct networking.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_WIFI_DIRECT = "android.hardware.wifi.direct";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: This is a device dedicated to showing UI
	 * on a television.  Television here is defined to be a typical living
	 * room television experience: displayed on a big screen, where the user
	 * is sitting far away from it, and the dominant form of input will be
	 * something like a DPAD, not through touch or mouse.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_TELEVISION = "android.hardware.type.television";

	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_LEANBACK = "android.software.leanback";

	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_AUTOMOTIVE = "android.hardware.type.automotive";

	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_WATCH = "android.hardware.type.watch";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports picture-in-picture multi-window mode.
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_PICTURE_IN_PICTURE = "android.software.picture_in_picture";

	/**
	 * Feature for {@link #getSystemAvailableFeatures} and
	 * {@link #hasSystemFeature}: The device supports expanded picture-in-picture multi-window mode.
	 *
	 * @see android.app.PictureInPictureParams.Builder#setExpandedAspectRatio
	 */
	@SdkConstant(SdkConstantType.FEATURE)
	public static final String FEATURE_EXPANDED_PICTURE_IN_PICTURE = "android.software.expanded_picture_in_picture";

	/**
	 * Action to external storage service to clean out removed apps.
	 * @hide
	 */
	public static final String ACTION_CLEAN_EXTERNAL_STORAGE = "android.content.pm.CLEAN_EXTERNAL_STORAGE";

	/**
	 * Extra field name for the URI to a verification file. Passed to a package
	 * verifier.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_URI = "android.content.pm.extra.VERIFICATION_URI";

	/**
	 * Extra field name for the ID of a package pending verification. Passed to
	 * a package verifier and is used to call back to
	 * {@link PackageManager#verifyPendingInstall(int, int)}
	 */
	public static final String EXTRA_VERIFICATION_ID = "android.content.pm.extra.VERIFICATION_ID";

	/**
	 * Extra field name for the package identifier which is trying to install
	 * the package.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_INSTALLER_PACKAGE = "android.content.pm.extra.VERIFICATION_INSTALLER_PACKAGE";

	/**
	 * Extra field name for the requested install flags for a package pending
	 * verification. Passed to a package verifier.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_INSTALL_FLAGS = "android.content.pm.extra.VERIFICATION_INSTALL_FLAGS";

	/**
	 * Extra field name for the uid of who is requesting to install
	 * the package.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_INSTALLER_UID = "android.content.pm.extra.VERIFICATION_INSTALLER_UID";

	/**
	 * Extra field name for the package name of a package pending verification.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_PACKAGE_NAME = "android.content.pm.extra.VERIFICATION_PACKAGE_NAME";
	/**
	 * Extra field name for the result of a verification, either
	 * {@link #VERIFICATION_ALLOW}, or {@link #VERIFICATION_REJECT}.
	 * Passed to package verifiers after a package is verified.
	 */
	public static final String EXTRA_VERIFICATION_RESULT = "android.content.pm.extra.VERIFICATION_RESULT";

	/**
	 * Extra field name for the version code of a package pending verification.
	 *
	 * @hide
	 */
	public static final String EXTRA_VERIFICATION_VERSION_CODE = "android.content.pm.extra.VERIFICATION_VERSION_CODE";

	/**
	 * The action used to request that the user approve a permission request
	 * from the application.
	 *
	 * @hide
	 */
	public static final String ACTION_REQUEST_PERMISSION = "android.content.pm.action.REQUEST_PERMISSION";

	/**
	 * Extra field name for the list of permissions, which the user must approve.
	 *
	 * @hide
	 */
	public static final String EXTRA_REQUEST_PERMISSION_PERMISSION_LIST = "android.content.pm.extra.PERMISSION_LIST";

	// Every Context creates a manager. Look up a visible manifest only
	// when asked, without instantiating the other application.
	PackageParser.Package parsedPackage(String name) {
		return ATLLoadedAppManager.getPackageFromPackageName(name);
	}

	List<String> visiblePackageNames() {
		return ATLLoadedAppManager.getInstalledPackageNames();
	}

	/**
	 * Retrieve overall information about an application package that is
	 * installed on the system.
	 * <p>
	 * Throws {@link NameNotFoundException} if a package with the given name can
	 * not be found on the system.
	 *
	 * @param packageName The full name (i.e. com.google.apps.contacts) of the
	 *            desired package.
	 * @param flags Additional option flags. Use any combination of
	 *            {@link #GET_ACTIVITIES}, {@link #GET_GIDS},
	 *            {@link #GET_CONFIGURATIONS}, {@link #GET_INSTRUMENTATION},
	 *            {@link #GET_PERMISSIONS}, {@link #GET_PROVIDERS},
	 *            {@link #GET_RECEIVERS}, {@link #GET_SERVICES},
	 *            {@link #GET_SIGNATURES}, {@link #GET_UNINSTALLED_PACKAGES} to
	 *            modify the data returned.
	 * @return Returns a PackageInfo object containing information about the
	 *         package. If flag GET_UNINSTALLED_PACKAGES is set and if the
	 *         package is not found in the list of installed applications, the
	 *         package information is retrieved from the list of uninstalled
	 *         applications (which includes installed applications as well as
	 *         applications with data directory i.e. applications which had been
	 *         deleted with {@code DONT_DELETE_DATA} flag set).
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 * @see #GET_UNINSTALLED_PACKAGES
	 */
	public PackageInfo getPackageInfo(String packageName, int flags) throws NameNotFoundException {
		PackageParser.Package pkg = parsedPackage(Objects.requireNonNull(packageName));
		if (pkg == null) throw new NameNotFoundException(packageName);
		HashSet<String> granted = null;
		if ((flags & GET_PERMISSIONS) != 0) {
			granted = new HashSet<>();
			for (String permission : pkg.requestedPermissions) {
				if (checkPermission(permission, packageName) == PERMISSION_GRANTED)
					granted.add(permission);
			}
		}
		PackageInfo info = PackageParser.generatePackageInfo(pkg, new int[0], flags, 0, 0, granted, new PackageUserState());
		if (info == null) throw new NameNotFoundException(packageName);
		info.applicationInfo = snapshot(new ApplicationInfo(info.applicationInfo), flags);
		info.applicationInfo.packageName = packageName;
		if (packageName.equals("atl") || packageName.equals("android")) {
			info.packageName = packageName;
			if ((flags & GET_SIGNATURES) != 0)
				info.signatures = android.atl.ATLSigHelper.getPlatformSignatures();
			if ((flags & GET_SIGNING_CERTIFICATES) != 0)
				info.signingInfo = new SigningInfo(android.atl.ATLSigHelper.getPlatformSignatures());
		}
		return info;
	}

	/**
	 * Map from the current package names in use on the device to whatever
	 * the current canonical name of that package is.
	 * @param names Array of current names to be mapped.
	 * @return Returns an array of the same size as the original, containing
	 * the canonical name for each package.
	 */
	public String[] currentToCanonicalPackageNames(String[] names) {
		// ATL installs APKs under their manifest name and has no package rename table.
		return names.clone();
	}

	/**
	 * Map from a packages canonical name to the current name in use on the device.
	 * @param names Array of new names to be mapped.
	 * @return Returns an array of the same size as the original, containing
	 * the current name for each package.
	 */
	public String[] canonicalToCurrentPackageNames(String[] names) {
		return names.clone();
	}

	/**
	 * Return a "good" intent to launch a front-door activity in a package,
	 * for use for example to implement an "open" button when browsing through
	 * packages.  The current implementation will look first for a main
	 * activity in the category {@link Intent#CATEGORY_INFO}, next for a
	 * main activity in the category {@link Intent#CATEGORY_LAUNCHER}, or return
	 * null if neither are found.
	 *
	 * <p>Throws {@link NameNotFoundException} if a package with the given
	 * name cannot be found on the system.
	 *
	 * @param packageName The name of the package to inspect.
	 *
	 * @return Returns either a fully-qualified Intent that can be used to
	 * launch the main activity in the package, or null if the package does
	 * not contain such an activity.
	 */
	/* AOSP ApplicationPackageManager.getLeanbackLaunchIntentForPackage / getLaunchIntentForPackageAndCategory */
	public Intent getLeanbackLaunchIntentForPackage(String packageName) {
		// Try to find a main launcher activity for the given categories.
		Intent intentToResolve = new Intent(Intent.ACTION_MAIN);
		intentToResolve.addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER);
		intentToResolve.setPackage(packageName);
		List<ResolveInfo> ris = queryIntentActivities(intentToResolve, 0);

		if (ris == null || ris.size() <= 0) {
			return null;
		}
		Intent intent = new Intent(intentToResolve);
		intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
		intent.setClassName(ris.get(0).activityInfo.packageName, ris.get(0).activityInfo.name);
		return intent;
	}

	public Property getProperty(String propertyName, ComponentName component) throws NameNotFoundException {
		Objects.requireNonNull(component);
		Objects.requireNonNull(propertyName);
		PackageParser.Package pkg = parsedPackage(component.getPackageName());
		Property property = pkg == null ? null : pkg.componentProperty(propertyName, component.getClassName());
		if (property == null) throw new NameNotFoundException(propertyName);
		return property;
	}

	/* AOSP ApplicationPackageManager.getPackageInfo(VersionedPackage, int) -> getPackageInfoVersioned(): the package's
	 * info if its version code is the requested one (VERSION_CODE_HIGHEST: any), else NameNotFoundException */
	public PackageInfo getPackageInfo(VersionedPackage versionedPackage, int flags) throws NameNotFoundException {
		PackageInfo info = getPackageInfo(versionedPackage.getPackageName(), flags);
		long wanted = versionedPackage.getLongVersionCode();
		if (wanted != VERSION_CODE_HIGHEST && info.getLongVersionCode() != wanted)
			throw new NameNotFoundException(versionedPackage.getPackageName() + " version " + wanted);
		return info;
	}

	public PackageInfo getPackageInfo(VersionedPackage versionedPackage, PackageInfoFlags flags) throws NameNotFoundException {
		return getPackageInfo(versionedPackage, (int)flags.getValue());
	}

	/* AOSP PackageManager.getArchivedPackage: archived package info of an installed package, else null.
	 * PackageManagerService builds it from the installed package: signing info and its launcher activities. */
	public ArchivedPackageInfo getArchivedPackage(String packageName) {
		Objects.requireNonNull(packageName);
		PackageInfo info;
		try {
			info = getPackageInfo(packageName, GET_SIGNING_CERTIFICATES);
		} catch (NameNotFoundException e) {
			return null;
		}
		java.util.List<ArchivedActivityInfo> activities = new java.util.ArrayList<>();
		Intent launch = getLaunchIntentForPackage(packageName);
		if (launch != null && launch.getComponent() != null) {
			CharSequence label = info.applicationInfo != null ? info.applicationInfo.loadLabel(this) : packageName;
			activities.add(new ArchivedActivityInfo(label, launch.getComponent()));
		}
		return new ArchivedPackageInfo(packageName, info.signingInfo, activities);
	}

	/* AOSP ApplicationPackageManager.getLaunchIntentSenderForPackage: PackageManagerService resolves the launcher
	 * activity and returns an IntentSender (activity PendingIntent) for it; no launcher activity -> IllegalArgumentException */
	public IntentSender getLaunchIntentSenderForPackage(String packageName) {
		Intent launch = getLaunchIntentForPackage(packageName);
		if (launch == null)
			throw new IllegalArgumentException("No launcher activity found for " + packageName);
		launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
		return android.app.PendingIntent.getActivity(null, 0, launch, android.app.PendingIntent.FLAG_IMMUTABLE).getIntentSender();
	}

	/* PermissionManagerService treats MODE_IGNORED for the unused-app op as an
	 * exemption. Leave missing or inaccessible packages at the default. */
	public boolean isAutoRevokeWhitelisted(String packageName) {
		PackageParser.Package pkg = parsedPackage(Objects.requireNonNull(packageName));
		return pkg != null && new AppOpsManager().checkOpNoThrow(
		    AppOpsManager.OPSTR_AUTO_REVOKE_PERMISSIONS_IF_UNUSED, pkg.applicationInfo.uid,
		    packageName, null) == AppOpsManager.MODE_IGNORED;
	}

	public boolean isAutoRevokeWhitelisted() {
		return isAutoRevokeWhitelisted(ATLLoadedApp.getPrimaryApplication().pkg.packageName);
	}

	public Intent getLaunchIntentForPackage(String packageName) {
		PackageParser.Package pkg = ATLLoadedApp.getPrimaryApplication().pkg;
		if (!pkg.packageName.equals(packageName)) {
			pkg = ATLLoadedAppManager.getPackageFromPackageName(packageName);
		}
		if (pkg == null) {
			return null;
		}
		for (PackageParser.Activity activity : pkg.activities) {
			for (PackageParser.IntentInfo intent : activity.intents) {
				Slog.i(TAG, intent.toString());
				if (intent.hasCategory("android.intent.category.LAUNCHER")) {
					return new Intent("android.intent.action.MAIN", null).setComponent(new ComponentName(packageName, activity.className));
				}
			}
		}
		return null;
	}

	/**
	 * Return an array of all of the secondary group-ids that have been
	 * assigned to a package.
	 *
	 * <p>Throws {@link NameNotFoundException} if a package with the given
	 * name cannot be found on the system.
	 *
	 * @param packageName The full name (i.e. com.google.apps.contacts) of the
	 *                    desired package.
	 *
	 * @return Returns an int array of the assigned gids, or null if there
	 * are none.
	 */
	public int[] getPackageGids(String packageName)
	    throws NameNotFoundException {
		return getPackageGids(packageName, 0);
	}

	public int getPackageUid(String packageName, int flags) throws NameNotFoundException {
		return getApplicationInfo(packageName, flags).uid;
	}

	/**
	 * Retrieve all of the information we know about a particular permission.
	 *
	 * <p>Throws {@link NameNotFoundException} if a permission with the given
	 * name cannot be found on the system.
	 *
	 * @param name The fully qualified name (i.e. com.google.permission.LOGIN)
	 *             of the permission you are interested in.
	 * @param flags Additional option flags.  Use {@link #GET_META_DATA} to
	 * retrieve any meta-data associated with the permission.
	 *
	 * @return Returns a {@link PermissionInfo} containing information about the
	 *         permission.
	 */
	public PermissionInfo getPermissionInfo(String name, int flags)
	    throws NameNotFoundException {
		// Resolve common declarations before looking up any optional APKs.
		PermissionInfo info = declaredPermission(callingPackage(), name, flags);
		if (info != null) return info;
		info = declaredPermission(parsedPackage("android"), name, flags);
		if (info != null) return info;
		for (String packageName : ATLLoadedApp.play_services) {
			info = declaredPermission(parsedPackage(packageName), name, flags);
			if (info != null) return info;
		}
		throw new NameNotFoundException(name);
	}

	private static PermissionInfo declaredPermission(PackageParser.Package pkg, String name, int flags) {
		if (pkg != null) {
			synchronized (dynamicPermissions) {
				Map<String, PermissionInfo> registered = dynamicPermissions.get(pkg);
				PermissionInfo permission = registered == null ? null : registered.get(name);
				if (permission != null) return snapshot(new PermissionInfo(permission), flags);
			}
			for (PackageParser.Permission permission : pkg.permissions) {
				if (!permission.tree && name.equals(permission.info.name))
					return snapshot(new PermissionInfo(PackageParser.generatePermissionInfo(permission, flags)), flags);
			}
		}
		return null;
	}

	private static <T extends PackageItemInfo> T snapshot(T copy, int flags) {
		copy.metaData = (flags & GET_META_DATA) != 0 && copy.metaData != null
				? new android.os.Bundle(copy.metaData) : null;
		return copy;
	}

	private Set<String> permissionSources() {
		Set<String> names = new LinkedHashSet<>();
		names.add("android");
		names.addAll(visiblePackageNames());
		return names;
	}

	/**
	 * Query for all of the permissions associated with a particular group.
	 *
	 * <p>Throws {@link NameNotFoundException} if the given group does not
	 * exist.
	 *
	 * @param group The fully qualified name (i.e. com.google.permission.LOGIN)
	 *             of the permission group you are interested in.  Use null to
	 *             find all of the permissions not associated with a group.
	 * @param flags Additional option flags.  Use {@link #GET_META_DATA} to
	 * retrieve any meta-data associated with the permissions.
	 *
	 * @return Returns a list of {@link PermissionInfo} containing information
	 * about all of the permissions in the given group.
	 */
	public List<PermissionInfo> queryPermissionsByGroup(String group,
	                                                    int flags) throws NameNotFoundException {
		boolean found = group == null;
		Map<String, PermissionInfo> result = new LinkedHashMap<>();
		for (String name : permissionSources()) {
			PackageParser.Package pkg = parsedPackage(name);
			if (pkg == null) continue;
			for (PackageParser.PermissionGroup declaration : pkg.permissionGroups)
				if (Objects.equals(group, declaration.info.name)) found = true;
			synchronized (dynamicPermissions) {
				Map<String, PermissionInfo> registered = dynamicPermissions.get(pkg);
				if (registered != null) {
					for (PermissionInfo info : registered.values())
						if (Objects.equals(group, info.group))
							result.put(info.name, snapshot(new PermissionInfo(info), flags));
				}
			}
			for (PackageParser.Permission permission : pkg.permissions) {
				if (!permission.tree && Objects.equals(group, permission.info.group) && !result.containsKey(permission.info.name)) {
					PermissionInfo info = PackageParser.generatePermissionInfo(permission, flags);
					result.put(info.name, snapshot(new PermissionInfo(info), flags));
				}
			}
		}
		if (!found) throw new NameNotFoundException(group);
		return new ArrayList<>(result.values());
	}

	/**
	 * Retrieve all of the information we know about a particular group of
	 * permissions.
	 *
	 * <p>Throws {@link NameNotFoundException} if a permission group with the given
	 * name cannot be found on the system.
	 *
	 * @param name The fully qualified name (i.e. com.google.permission_group.APPS)
	 *             of the permission you are interested in.
	 * @param flags Additional option flags.  Use {@link #GET_META_DATA} to
	 * retrieve any meta-data associated with the permission group.
	 *
	 * @return Returns a {@link PermissionGroupInfo} containing information
	 * about the permission.
	 */
	public PermissionGroupInfo getPermissionGroupInfo(String name,
	                                                  int flags) throws NameNotFoundException {
		for (String source : permissionSources()) {
			PackageParser.Package pkg = parsedPackage(source);
			if (pkg == null) continue;
			for (PackageParser.PermissionGroup group : pkg.permissionGroups) {
				if (name.equals(group.info.name)) return groupInfo(group, flags);
			}
		}
		throw new NameNotFoundException(name);
	}

	private static PermissionGroupInfo groupInfo(PackageParser.PermissionGroup group, int flags) {
		PermissionGroupInfo info = PackageParser.generatePermissionGroupInfo(group, flags);
		return snapshot(new PermissionGroupInfo(info), flags);
	}

	/**
	 * Retrieve all of the known permission groups in the system.
	 *
	 * @param flags Additional option flags.  Use {@link #GET_META_DATA} to
	 * retrieve any meta-data associated with the permission group.
	 *
	 * @return Returns a list of {@link PermissionGroupInfo} containing
	 * information about all of the known permission groups.
	 */
	public List<PermissionGroupInfo> getAllPermissionGroups(int flags) {
		Map<String, PermissionGroupInfo> groups = new LinkedHashMap<>();
		for (String name : permissionSources()) {
			PackageParser.Package pkg = parsedPackage(name);
			if (pkg == null) continue;
			for (PackageParser.PermissionGroup group : pkg.permissionGroups)
				groups.putIfAbsent(group.info.name, groupInfo(group, flags));
		}
		return new ArrayList<>(groups.values());
	}

	/**
	 * Retrieve all of the information we know about a particular
	 * package/application.
	 *
	 * <p>Throws {@link NameNotFoundException} if an application with the given
	 * package name cannot be found on the system.
	 *
	 * @param packageName The full name (i.e. com.google.apps.contacts) of an
	 *                    application.
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * {@link #GET_UNINSTALLED_PACKAGES} to modify the data returned.
	 *
	 * @return  {@link ApplicationInfo} Returns ApplicationInfo object containing
	 *         information about the package.
	 *         If flag GET_UNINSTALLED_PACKAGES is set and  if the package is not
	 *         found in the list of installed applications,
	 *         the application information is retrieved from the
	 *         list of uninstalled applications(which includes
	 *         installed applications as well as applications
	 *         with data directory ie applications which had been
	 *         deleted with {@code DONT_DELETE_DATA} flag set).
	 *
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 * @see #GET_UNINSTALLED_PACKAGES
	 */
	public ApplicationInfo getApplicationInfo(String packageName,
	                                          int flags) throws NameNotFoundException {
		PackageParser.Package pkg = parsedPackage(Objects.requireNonNull(packageName));
		if (pkg == null) throw new NameNotFoundException(packageName);
		ApplicationInfo info = PackageParser.generateApplicationInfo(pkg, flags, new PackageUserState());
		if (info == null) throw new NameNotFoundException(packageName);
		ApplicationInfo copy = snapshot(new ApplicationInfo(info), flags);
		copy.packageName = packageName;
		return copy;
	}

	/**
	 * Retrieve all of the information we know about a particular activity
	 * class.
	 *
	 * <p>Throws {@link NameNotFoundException} if an activity with the given
	 * class name cannot be found on the system.
	 *
	 * @param component The full component name (i.e.
	 * com.google.apps.contacts/com.google.apps.contacts.ContactsList) of an Activity
	 * class.
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * to modify the data (in ApplicationInfo) returned.
	 *
	 * @return {@link ActivityInfo} containing information about the activity.
	 *
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 */
	public ActivityInfo getActivityInfo(ComponentName component,
	                                    int flags) throws NameNotFoundException {
		ActivityInfo[] items = getPackageInfo(component.getPackageName(), flags | GET_ACTIVITIES | GET_DISABLED_COMPONENTS).activities;
		return componentCopy(new ActivityInfo(findItem(items, component, flags)), flags);
	}

	// Include manifest-disabled components in the initial search, because
	// the user may have explicitly enabled them after installation.
	private static <T extends PackageItemInfo> T findItem(T[] items, ComponentName component, int flags)
			throws NameNotFoundException {
		if (items != null) {
			for (T item : items) {
				if (item == null || !component.getClassName().equals(item.name)
						|| !component.getPackageName().equals(item.packageName)) continue;
				if (!(item instanceof ComponentInfo) || atlIsComponentEnabled((ComponentInfo)item, flags))
					return item;
			}
		}
		throw new NameNotFoundException(component.flattenToString());
	}

	private static <T extends ComponentInfo> T componentCopy(T copy, int flags) {
		if (copy.applicationInfo != null)
			copy.applicationInfo = snapshot(new ApplicationInfo(copy.applicationInfo), flags);
		return snapshot(copy, flags);
	}

	/**
	 * Retrieve all of the information we know about a particular receiver
	 * class.
	 *
	 * <p>Throws {@link NameNotFoundException} if a receiver with the given
	 * class name cannot be found on the system.
	 *
	 * @param component The full component name (i.e.
	 * com.google.apps.calendar/com.google.apps.calendar.CalendarAlarm) of a Receiver
	 * class.
	 * @param flags Additional option flags.  Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * to modify the data returned.
	 *
	 * @return {@link ActivityInfo} containing information about the receiver.
	 *
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 */
	public ActivityInfo getReceiverInfo(ComponentName component,
	                                    int flags) throws NameNotFoundException {
		ActivityInfo[] items = getPackageInfo(component.getPackageName(), flags | GET_RECEIVERS | GET_DISABLED_COMPONENTS).receivers;
		return componentCopy(new ActivityInfo(findItem(items, component, flags)), flags);
	}

	/**
	 * Retrieve all of the information we know about a particular service
	 * class.
	 *
	 * <p>Throws {@link NameNotFoundException} if a service with the given
	 * class name cannot be found on the system.
	 *
	 * @param component The full component name (i.e.
	 * com.google.apps.media/com.google.apps.media.BackgroundPlayback) of a Service
	 * class.
	 * @param flags Additional option flags.  Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * to modify the data returned.
	 *
	 * @return ServiceInfo containing information about the service.
	 *
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 */
	public ServiceInfo getServiceInfo(ComponentName component,
	                                  int flags) throws NameNotFoundException {
		ServiceInfo[] items = getPackageInfo(component.getPackageName(), flags | GET_SERVICES | GET_DISABLED_COMPONENTS).services;
		return componentCopy(new ServiceInfo(findItem(items, component, flags)), flags);
	}

	/**
	 * Retrieve all of the information we know about a particular content
	 * provider class.
	 *
	 * <p>Throws {@link NameNotFoundException} if a provider with the given
	 * class name cannot be found on the system.
	 *
	 * @param component The full component name (i.e.
	 * com.google.providers.media/com.google.providers.media.MediaProvider) of a
	 * ContentProvider class.
	 * @param flags Additional option flags.  Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * to modify the data returned.
	 *
	 * @return ProviderInfo containing information about the service.
	 * @throws Exception
	 *
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 */
	public ProviderInfo getProviderInfo(ComponentName component,
	                                    int flags) throws NameNotFoundException {
		ProviderInfo[] items = getPackageInfo(component.getPackageName(), flags | GET_PROVIDERS | GET_DISABLED_COMPONENTS).providers;
		return componentCopy(new ProviderInfo(findItem(items, component, flags)), flags);
	}

	/**
	 * Return a List of all packages that are installed
	 * on the device.
	 *
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_ACTIVITIES},
	 * {@link #GET_GIDS},
	 * {@link #GET_CONFIGURATIONS},
	 * {@link #GET_INSTRUMENTATION},
	 * {@link #GET_PERMISSIONS},
	 * {@link #GET_PROVIDERS},
	 * {@link #GET_RECEIVERS},
	 * {@link #GET_SERVICES},
	 * {@link #GET_SIGNATURES},
	 * {@link #GET_UNINSTALLED_PACKAGES} to modify the data returned.
	 *
	 * @return A List of PackageInfo objects, one for each package that is
	 *         installed on the device.  In the unlikely case of there being no
	 *         installed packages, an empty list is returned.
	 *         If flag GET_UNINSTALLED_PACKAGES is set, a list of all
	 *         applications including those deleted with {@code DONT_DELETE_DATA}
	 *         (partially installed apps with data directory) will be returned.
	 *
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 * @see #GET_UNINSTALLED_PACKAGES
	 */
	/* AOSP ApplicationPackageManager: the mainline modules of the system; ATL has none */
	public List<ModuleInfo> getInstalledModules(int flags) {
		return new java.util.ArrayList<ModuleInfo>();
	}

	public ModuleInfo getModuleInfo(String packageName, int flags) throws NameNotFoundException {
		throw new NameNotFoundException("No module info for package: " + packageName);
	}

	public List<PackageInfo> getInstalledPackages(int flags) {
		List<PackageInfo> ret = new ArrayList<PackageInfo>();
		for (String packageName : visiblePackageNames()) {
			try {
				ret.add(getPackageInfo(packageName, flags));
			} catch (NameNotFoundException e) {
				Slog.w(TAG, "getInstalledPackages: cannot parse " + packageName);
			}
		}
		return ret;
	}

	/**
	 * Return a List of all installed packages that are currently
	 * holding any of the given permissions.
	 *
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_ACTIVITIES},
	 * {@link #GET_GIDS},
	 * {@link #GET_CONFIGURATIONS},
	 * {@link #GET_INSTRUMENTATION},
	 * {@link #GET_PERMISSIONS},
	 * {@link #GET_PROVIDERS},
	 * {@link #GET_RECEIVERS},
	 * {@link #GET_SERVICES},
	 * {@link #GET_SIGNATURES},
	 * {@link #GET_UNINSTALLED_PACKAGES} to modify the data returned.
	 *
	 * @return Returns a List of PackageInfo objects, one for each installed
	 * application that is holding any of the permissions that were provided.
	 *
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 * @see #GET_UNINSTALLED_PACKAGES
	 */
	public List<PackageInfo> getPackagesHoldingPermissions(
	    String[] permissions, int flags) {
		Objects.requireNonNull(permissions);
		ArrayList<PackageInfo> result = new ArrayList<>();
		if (permissions.length == 0) return result;
		for (String name : visiblePackageNames()) {
			PackageParser.Package pkg = parsedPackage(name);
			if (pkg == null) continue;
			ArrayList<String> matches = new ArrayList<>();
			for (String permission : permissions) {
				if (!matches.contains(permission) && pkg.requestedPermissions.contains(permission)
						&& checkPermission(permission, name) == PERMISSION_GRANTED)
					matches.add(permission);
			}
			if (matches.isEmpty()) continue;
			try {
				PackageInfo info = getPackageInfo(name, flags);
				// Without GET_PERMISSIONS Android reports just the matching names.
				if ((flags & GET_PERMISSIONS) == 0)
					info.requestedPermissions = matches.toArray(new String[0]);
				result.add(info);
			} catch (NameNotFoundException ignored) {
				// Removed between enumeration and reading package info.
			}
		}
		return result;
	}

	/**
	 * Return a List of all packages that are installed on the device, for a specific user.
	 * Requesting a list of installed packages for another user
	 * will require the permission INTERACT_ACROSS_USERS_FULL.
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_ACTIVITIES},
	 * {@link #GET_GIDS},
	 * {@link #GET_CONFIGURATIONS},
	 * {@link #GET_INSTRUMENTATION},
	 * {@link #GET_PERMISSIONS},
	 * {@link #GET_PROVIDERS},
	 * {@link #GET_RECEIVERS},
	 * {@link #GET_SERVICES},
	 * {@link #GET_SIGNATURES},
	 * {@link #GET_UNINSTALLED_PACKAGES} to modify the data returned.
	 * @param userId The user for whom the installed packages are to be listed
	 *
	 * @return A List of PackageInfo objects, one for each package that is
	 *         installed on the device.  In the unlikely case of there being no
	 *         installed packages, an empty list is returned.
	 *         If flag GET_UNINSTALLED_PACKAGES is set, a list of all
	 *         applications including those deleted with {@code DONT_DELETE_DATA}
	 *         (partially installed apps with data directory) will be returned.
	 *
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 * @see #GET_UNINSTALLED_PACKAGES
	 *
	 * @hide
	 */
	public List<PackageInfo> getInstalledPackages(int flags, int userId) {
		return getInstalledPackages(flags);
	}

	/**
	 * Check whether a particular package has been granted a particular
	 * permission.
	 *
	 * @param permName The name of the permission you are checking for,
	 * @param pkgName The name of the package you are checking against.
	 *
	 * @return If the package has the permission, PERMISSION_GRANTED is
	 * returned.  If it does not have the permission, PERMISSION_DENIED
	 * is returned.
	 *
	 * @see #PERMISSION_GRANTED
	 * @see #PERMISSION_DENIED
	 */
	/* AOSP takes it from the permission controller: its label of the background location option (in ATL, framework-res has it) */
	public CharSequence getBackgroundPermissionOptionLabel() {
		return Resources.getSystem().getText(com.android.internal.R.string.app_permission_button_allow_always);
	}

	/* AOSP PermissionManagerServiceImpl.shouldShowRequestPermissionRationale(): false for a granted or unknown
	 * permission, else whether the user set its state (FLAG_PERMISSION_USER_SET). ATL has no grant dialog the user
	 * could have answered; the one user decision is switching a permission off (ATL_DENIED_PERMISSIONS), which
	 * the permission controller's settings also record as USER_SET. A permission denied because the device lacks
	 * it (no camera, no location portal) is fixed by the system, so no rationale either. @hide */
	public boolean shouldShowRequestPermissionRationale(String permName) {
		if (checkPermission(permName, android.atl.ATLLoadedApp.getPrimaryApplication().pkg.packageName) == PERMISSION_GRANTED)
			return false;
		if (!deniedByUser(permName))
			return false;
		try {
			getPermissionInfo(permName, 0);
		} catch (NameNotFoundException e) {
			return false;
		}
		return true;
	}

	private static java.util.Set<String> deniedByUser;

	/* a permission the user switched off for this app (the launcher passes them in ATL_DENIED_PERMISSIONS, comma
	 * separated): like a permission revoked in Android's settings, ATL answers «denied» and the API refuses */
	public static synchronized boolean deniedByUser(String permName) {
		if (deniedByUser == null) {
			deniedByUser = new java.util.HashSet<>();
			String list = System.getenv("ATL_DENIED_PERMISSIONS");
			if (list != null)
				for (String p : list.split(","))
					if (!p.trim().isEmpty())
						deniedByUser.add(p.trim());
		}
		return permName != null && deniedByUser.contains(permName);
	}

	public int checkPermission(String permName, String pkgName) {
		if (deniedByUser(permName))
			return PERMISSION_DENIED;
		if (permName != null && permName.endsWith(".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"))
			return PERMISSION_GRANTED;

		switch (permName) {
			// TODO: we shouldn't just automatically grant these once we have bubblewrap set up
			// for now, the app can access anything it wants, so no point telling it otherwise
			case "android.permission.WRITE_EXTERNAL_STORAGE":
			case "android.permission.READ_EXTERNAL_STORAGE":
			// Android 13 split these off READ_EXTERNAL_STORAGE (platform.xml split-permission, targetSdk 33):
			// the same access, so the same answer
			case "android.permission.READ_MEDIA_AUDIO":
			case "android.permission.READ_MEDIA_IMAGES":
			case "android.permission.READ_MEDIA_VIDEO":
			case "com.google.android.c2dm.permission.SEND":
				return PERMISSION_GRANTED;
			case "android.permission.ACCESS_NETWORK_STATE":
				return PERMISSION_GRANTED;
			// ATL serves these APIs without asking the user, so denying them only misleads the app
			case "android.permission.GET_ACCOUNTS":
			case "android.permission.READ_PHONE_STATE":
			case "android.permission.POST_NOTIFICATIONS":
				return PERMISSION_GRANTED;
			// runtime permissions: AOSP grants only what the manifest requests; ATL has no dialog of its own, the
			// desktop asks (location portal in a Flatpak, GeoClue's agent outside). After a «no» there, or without
			// a location service, the app has no location permission.
			case "android.permission.ACCESS_FINE_LOCATION":
			case "android.permission.ACCESS_COARSE_LOCATION":
			// the desktop gives the position whether the window is shown or not
			case "android.permission.ACCESS_BACKGROUND_LOCATION":
				if (requestedPermissions(pkgName).contains(permName)
				    && android.location.LocationManager.available())
					return PERMISSION_GRANTED;
				else
					return PERMISSION_DENIED;
			/* runtime permissions of Android 12 (group NEARBY_DEVICES): granted when the manifest requests them, or,
			 * for apps targeting below S, the BLUETOOTH or BLUETOOTH_ADMIN permission they split from (platform.xml
			 * split-permission targetSdk 31); ATL has no dialog, BlueZ and the desktop decide what an app reaches */
			case "android.permission.BLUETOOTH_SCAN":
			case "android.permission.BLUETOOTH_CONNECT":
			case "android.permission.BLUETOOTH_ADVERTISE": {
				PackageParser.Package pkg = parsedPackage(pkgName);
				if (pkg == null) return PERMISSION_DENIED;
				if (pkg.requestedPermissions.contains(permName))
					return PERMISSION_GRANTED;
				if (pkg.applicationInfo.targetSdkVersion < 31
				    && (pkg.requestedPermissions.contains("android.permission.BLUETOOTH")
				        || pkg.requestedPermissions.contains("android.permission.BLUETOOTH_ADMIN")))
					return PERMISSION_GRANTED;
				return PERMISSION_DENIED;
			}
			/* SMS (runtime permissions in AOSP): granted to the app that requests them when the modem can send SMS, like
			 * the location permissions when the desktop has a location service */
			case "android.permission.SEND_SMS":
			case "android.permission.RECEIVE_SMS":
			case "android.permission.READ_SMS":
			case "android.permission.RECEIVE_MMS":
			case "android.permission.RECEIVE_WAP_PUSH":
				return requestedPermissions(pkgName).contains(permName) && hasSystemFeature(FEATURE_TELEPHONY_MESSAGING)
				    ? PERMISSION_GRANTED : PERMISSION_DENIED;
			case "android.permission.READ_PHONE_NUMBERS":
				return requestedPermissions(pkgName).contains(permName) && hasSystemFeature(FEATURE_TELEPHONY)
				    ? PERMISSION_GRANTED : PERMISSION_DENIED;
			/* calls go to the desktop's dialer (tel: link), which asks the user itself */
			case "android.permission.CALL_PHONE":
				return requestedPermissions(pkgName).contains(permName) ? PERMISSION_GRANTED : PERMISSION_DENIED;
			// the camera of PipeWire; in a Flatpak the camera portal asks the user
			case "android.permission.CAMERA":
				if (android.hardware.camera2.impl.ExternalCameraDevice.available())
					return PERMISSION_GRANTED;
				else
					return PERMISSION_DENIED;
			case "android.permission.RECORD_AUDIO":
				if (android.media.AudioRecord.microphoneAvailable())
					return PERMISSION_GRANTED;
				else
					return PERMISSION_DENIED;
			default:
				return isNormalPermissionRequested(permName, pkgName) ? PERMISSION_GRANTED : PERMISSION_DENIED;
		}
	}

	private List<String> requestedPermissions(String pkgName) {
		if (pkgName == null || "android".equals(pkgName) || "atl".equals(pkgName))
			return ATLLoadedApp.getPrimaryApplication().pkg.requestedPermissions;
		PackageParser.Package pkg = parsedPackage(pkgName);
		return pkg == null ? Collections.emptyList() : pkg.requestedPermissions;
	}

	/* AOSP: the system grants a permission of protection level normal at install time to the app that requests it
	 * in its manifest; any other name is denied. The level comes from the manifest that declares the permission
	 * (the app's own, framework-res' or Play Services'). */
	private boolean isNormalPermissionRequested(String permName, String pkgName) {
		if (!requestedPermissions(pkgName).contains(permName))
			return false;
		try {
			return getPermissionInfo(permName, 0).getProtection() == PermissionInfo.PROTECTION_NORMAL;
		} catch (NameNotFoundException e) {
			return false;
		}
	}

	// The owner is the loaded package, never a package name supplied in PermissionInfo.
	// All managers for the same loaded package see the same dynamic declarations.
	private static final Map<PackageParser.Package, Map<String, PermissionInfo>> dynamicPermissions =
	    new WeakHashMap<>();

	PackageParser.Package callingPackage() {
		return ATLLoadedApp.getPrimaryApplication().pkg;
	}

	private static int permissionFootprint(PermissionInfo info) {
		return info.name.length() + (info.nonLocalizedLabel == null ? 0 : info.nonLocalizedLabel.length());
	}

	private PackageParser.Package permissionTreeOwner(String name) {
		Objects.requireNonNull(name);
		PackageParser.Package owner = callingPackage();
		boolean owned = false;
		for (PackageParser.Permission declaration : owner.permissions) {
			if (declaration.tree && name.startsWith(declaration.info.name + ".")) owned = true;
			if (name.equals(declaration.info.name))
				throw new SecurityException("Cannot change a manifest permission " + name);
		}
		if (!owned) throw new SecurityException("No permission tree for " + name);
		// ATL loads separate APKs under one Linux UID. A matching UID is insufficient.
		for (String source : permissionSources()) {
			PackageParser.Package pkg = parsedPackage(source);
			if (pkg == null || pkg == owner) continue;
			for (PackageParser.Permission other : pkg.permissions)
				if (name.equals(other.info.name) || (other.tree && name.startsWith(other.info.name + ".")))
					throw new SecurityException("Permission owned by " + source);
		}
		return owner;
	}

	private boolean callerHas(String permission) {
		return checkPermission(permission, callingPackage().packageName) == PERMISSION_GRANTED;
	}

	private void requirePackagePermission(String permission) {
		if (!callerHas(permission))
			throw new SecurityException("Requires " + permission);
	}

	// ATL runs an ordinary application. Its installer is a separate host process,
	// and there is no system-server binder to execute privileged package operations.
	private UnsupportedOperationException unavailablePackageOperation(String permission) {
		requirePackagePermission(permission);
		return new UnsupportedOperationException("Package service unavailable for " + permission);
	}

	/**
	 * Add a new dynamic permission to the system.  For this to work, your
	 * package must have defined a permission tree through the
	 * {@link android.R.styleable#AndroidManifestPermissionTree
	 * &lt;permission-tree&gt;} tag in its manifest.  A package can only add
	 * permissions to trees that were defined by either its own package or
	 * another with the same user id; a permission is in a tree if it
	 * matches the name of the permission tree + ".": for example,
	 * "com.foo.bar" is a member of the permission tree "com.foo".
	 *
	 * <p>It is good to make your permission tree name descriptive, because you
	 * are taking possession of that entire set of permission names.  Thus, it
	 * must be under a domain you control, with a suffix that will not match
	 * any normal permissions that may be declared in any applications that
	 * are part of that domain.
	 *
	 * <p>New permissions must be added before
	 * any .apks are installed that use those permissions.  Permissions you
	 * add through this method are remembered across reboots of the device.
	 * If the given permission already exists, the info you supply here
	 * will be used to update it.
	 *
	 * @param info Description of the permission to be added.
	 *
	 * @return Returns true if a new permission was created, false if an
	 * existing one was updated.
	 *
	 * @throws SecurityException if you are not allowed to add the
	 * given permission name.
	 *
	 * @see #removePermission(String)
	 */
	public boolean addPermission(PermissionInfo info) {
		Objects.requireNonNull(info);
		if (info.labelRes == 0 && info.nonLocalizedLabel == null)
			throw new SecurityException("Label must be specified in permission");
		PackageParser.Package owner = permissionTreeOwner(info.name);
		PermissionInfo copy = snapshot(new PermissionInfo(info), GET_META_DATA);
		copy.packageName = owner.packageName;
		copy.protectionLevel = PermissionInfo.fixProtectionLevel(info.protectionLevel);
		synchronized (dynamicPermissions) {
			Map<String, PermissionInfo> registered = dynamicPermissions.computeIfAbsent(owner, key -> new LinkedHashMap<>());
			int footprint = permissionFootprint(copy);
			for (PermissionInfo previous : registered.values())
				if (!previous.name.equals(copy.name)) footprint += permissionFootprint(previous);
			if (footprint > 32768) throw new SecurityException("Permission tree size cap exceeded");
			return registered.put(copy.name, copy) == null;
		}
	}

	/**
	 * Like {@link #addPermission(PermissionInfo)} but asynchronously
	 * persists the package manager state after returning from the call,
	 * allowing it to return quicker and batch a series of adds at the
	 * expense of no guarantee the added permission will be retained if
	 * the device is rebooted before it is written.
	 */
	public boolean addPermissionAsync(PermissionInfo info) {
		// The in-memory registry changes synchronously in both variants.
		return addPermission(info);
	}

	/**
	 * Removes a permission that was previously added with
	 * {@link #addPermission(PermissionInfo)}.  The same ownership rules apply
	 * -- you are only allowed to remove permissions that you are allowed
	 * to add.
	 *
	 * @param name The name of the permission to remove.
	 *
	 * @throws SecurityException if you are not allowed to remove the
	 * given permission name.
	 *
	 * @see #addPermission(PermissionInfo)
	 */
	public void removePermission(String name) {
		PackageParser.Package owner = permissionTreeOwner(name);
		synchronized (dynamicPermissions) {
			Map<String, PermissionInfo> registered = dynamicPermissions.get(owner);
			if (registered != null) registered.remove(name);
		}
	}

	/**
	 * Returns an {@link Intent} suitable for passing to {@code startActivityForResult}
	 * which prompts the user to grant {@code permissions} to this application.
	 * @hide
	 *
	 * @throws NullPointerException if {@code permissions} is {@code null}.
	 * @throws IllegalArgumentException if {@code permissions} contains {@code null}.
	 */
	public Intent buildPermissionRequestIntent(String... permissions) {
		if (permissions == null) {
			throw new NullPointerException("permissions cannot be null");
		}
		for (String permission : permissions) {
			if (permission == null) {
				throw new IllegalArgumentException("permissions cannot contain null");
			}
		}

		Intent i = new Intent(ACTION_REQUEST_PERMISSION);
		// FIXME
		//        i.putExtra(EXTRA_REQUEST_PERMISSION_PERMISSION_LIST, permissions);
		//        i.setPackage("com.android.packageinstaller");
		return i;
	}

	/**
	 * Grant a permission to an application which the application does not
	 * already have.  The permission must have been requested by the application,
	 * but as an optional permission.  If the application is not allowed to
	 * hold the permission, a SecurityException is thrown.
	 * @hide
	 *
	 * @param packageName The name of the package that the permission will be
	 * granted to.
	 * @param permissionName The name of the permission.
	 */
	public void grantPermission(String packageName, String permissionName) {
		throw unavailablePackageOperation("android.permission.GRANT_RUNTIME_PERMISSIONS");
	}

	/**
	 * Revoke a permission that was previously granted by {@link #grantPermission}.
	 * @hide
	 *
	 * @param packageName The name of the package that the permission will be
	 * granted to.
	 * @param permissionName The name of the permission.
	 */
	public void revokePermission(String packageName, String permissionName) {
		throw unavailablePackageOperation("android.permission.REVOKE_RUNTIME_PERMISSIONS");
	}

	/**
	 * Compare the signatures of two packages to determine if the same
	 * signature appears in both of them.  If they do contain the same
	 * signature, then they are allowed special privileges when working
	 * with each other: they can share the same user-id, run instrumentation
	 * against each other, etc.
	 *
	 * @param pkg1 First package name whose signature will be compared.
	 * @param pkg2 Second package name whose signature will be compared.
	 *
	 * @return Returns an integer indicating whether all signatures on the
	 * two packages match. The value is >= 0 ({@link #SIGNATURE_MATCH}) if
	 * all signatures match or < 0 if there is not a match ({@link
	 * #SIGNATURE_NO_MATCH} or {@link #SIGNATURE_UNKNOWN_PACKAGE}).
	 *
	 * @see #checkSignatures(int, int)
	 * @see #SIGNATURE_MATCH
	 * @see #SIGNATURE_NO_MATCH
	 * @see #SIGNATURE_UNKNOWN_PACKAGE
	 */
	public int checkSignatures(String pkg1, String pkg2) {
		if (pkg1 == null || pkg2 == null) return SIGNATURE_UNKNOWN_PACKAGE;
		PackageParser.Package first = parsedPackage(pkg1);
		if (first == null) return SIGNATURE_UNKNOWN_PACKAGE;
		PackageParser.Package second = pkg1.equals(pkg2) ? first : parsedPackage(pkg2);
		if (second == null) return SIGNATURE_UNKNOWN_PACKAGE;
		// The platform aliases refer to one framework package, whose certificate
		// is supplied separately by getPackageInfo.
		boolean platform1 = "android".equals(pkg1) || "atl".equals(pkg1);
		boolean platform2 = "android".equals(pkg2) || "atl".equals(pkg2);
		boolean signed1 = platform1 || (first.mSignatures != null && first.mSignatures.length != 0);
		boolean signed2 = platform2 || (second.mSignatures != null && second.mSignatures.length != 0);
		if (!signed1 && !signed2) {
			// Missing metadata can also mean an unreadable signature block. Never
			// associate distinct installed packages on that basis.
			return first == second ? SIGNATURE_NEITHER_SIGNED : SIGNATURE_NO_MATCH;
		}
		if (!signed1) return SIGNATURE_FIRST_NOT_SIGNED;
		if (!signed2) return SIGNATURE_SECOND_NOT_SIGNED;
		if (platform1 || platform2)
			return platform1 && platform2 && first == second ? SIGNATURE_MATCH : SIGNATURE_NO_MATCH;
		return first == second || first.verifiedSignersMatch(second) ? SIGNATURE_MATCH : SIGNATURE_NO_MATCH;
	}

	/**
	 * Like {@link #checkSignatures(String, String)}, but takes UIDs of
	 * the two packages to be checked.  This can be useful, for example,
	 * when doing the check in an IPC, where the UID is the only identity
	 * available.  It is functionally identical to determining the package
	 * associated with the UIDs and checking their signatures.
	 *
	 * @param uid1 First UID whose signature will be compared.
	 * @param uid2 Second UID whose signature will be compared.
	 *
	 * @return Returns an integer indicating whether all signatures on the
	 * two packages match. The value is >= 0 ({@link #SIGNATURE_MATCH}) if
	 * all signatures match or < 0 if there is not a match ({@link
	 * #SIGNATURE_NO_MATCH} or {@link #SIGNATURE_UNKNOWN_PACKAGE}).
	 *
	 * @see #checkSignatures(String, String)
	 * @see #SIGNATURE_MATCH
	 * @see #SIGNATURE_NO_MATCH
	 * @see #SIGNATURE_UNKNOWN_PACKAGE
	 */
	public int checkSignatures(int uid1, int uid2) {
		String[] first = getPackagesForUid(uid1);
		String[] second = uid1 == uid2 ? first : getPackagesForUid(uid2);
		if (first == null || first.length == 0 || second == null || second.length == 0)
			return SIGNATURE_UNKNOWN_PACKAGE;
		// ATL may run unrelated packages under one Linux uid. A single
		// member must not vouch for the whole uid.
		for (int i = 1; i < first.length; i++)
			if (checkSignatures(first[0], first[i]) != SIGNATURE_MATCH) return SIGNATURE_NO_MATCH;
		if (second != first) {
			for (int i = 1; i < second.length; i++)
				if (checkSignatures(second[0], second[i]) != SIGNATURE_MATCH) return SIGNATURE_NO_MATCH;
		}
		return checkSignatures(first[0], second[0]);
	}

	/**
	 * Retrieve the names of all packages that are associated with a particular
	 * user id.  In most cases, this will be a single package name, the package
	 * that has been assigned that user id.  Where there are multiple packages
	 * sharing the same user id through the "sharedUserId" mechanism, all
	 * packages with that id will be returned.
	 *
	 * @param uid The user id for which you would like to retrieve the
	 * associated packages.
	 *
	 * @return Returns an array of one or more packages assigned to the user
	 * id, or null if there are no known packages with the given id.
	 */
	public String[] getPackagesForUid(int uid) {
		// ATL runs the app and Play Services in one process under one uid (Binder.getCallingUid());
		// like packages sharing a uid on AOSP, all of them belong to it
		PackageParser.Package primary = ATLLoadedApp.getPrimaryApplication().pkg;
		if (uid != primary.applicationInfo.uid)
			return null;
		ArrayList<String> packages = new ArrayList<>();
		packages.add(primary.packageName);
		for (String packageName : ATLLoadedApp.play_services) {
			if (!packageName.equals(primary.packageName) && ATLLoadedAppManager.getPackageFromPackageName(packageName) != null)
				packages.add(packageName);
		}
		return packages.toArray(new String[0]);
	}

	/**
	 * Retrieve the official name associated with a user id.  This name is
	 * guaranteed to never change, though it is possibly for the underlying
	 * user id to be changed.  That is, if you are storing information about
	 * user ids in persistent storage, you should use the string returned
	 * by this function instead of the raw user-id.
	 *
	 * @param uid The user id for which you would like to retrieve a name.
	 * @return Returns a unique name for the given user id, or null if the
	 * user id is not currently assigned.
	 */
	public String getNameForUid(int uid) {
		// as PackageManagerService: "<sharedUserId>:<uid>" for a uid shared by packages, the package name for
		// a uid of one package, null for a uid not assigned
		PackageParser.Package primary = ATLLoadedApp.getPrimaryApplication().pkg;
		if (uid != primary.applicationInfo.uid)
			return null;
		if (primary.mSharedUserId != null)
			return primary.mSharedUserId + ":" + uid;
		return primary.packageName;
	}

	/**
	 * Return the user id associated with a shared user name. Multiple
	 * applications can specify a shared user name in their manifest and thus
	 * end up using a common uid. This might be used for new applications
	 * that use an existing shared user name and need to know the uid of the
	 * shared user.
	 *
	 * @param sharedUserName The shared user name whose uid is to be retrieved.
	 * @return Returns the uid associated with the shared user, or  NameNotFoundException
	 * if the shared user name is not being used by any installed packages
	 * @hide
	 */
	public int getUidForSharedUser(String sharedUserName)
	    throws NameNotFoundException {
		PackageParser.Package primary = ATLLoadedApp.getPrimaryApplication().pkg;
		if (sharedUserName != null && sharedUserName.equals(primary.mSharedUserId))
			return primary.applicationInfo.uid;
		throw new NameNotFoundException("No shared userid for user:" + sharedUserName);
	}

	/**
	 * Return a List of all application packages that are installed on the
	 * device. If flag GET_UNINSTALLED_PACKAGES has been set, a list of all
	 * applications including those deleted with {@code DONT_DELETE_DATA} (partially
	 * installed apps with data directory) will be returned.
	 *
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_META_DATA}, {@link #GET_SHARED_LIBRARY_FILES},
	 * {@link #GET_UNINSTALLED_PACKAGES} to modify the data returned.
	 *
	 * @return Returns a List of ApplicationInfo objects, one for each application that
	 *         is installed on the device.  In the unlikely case of there being
	 *         no installed applications, an empty list is returned.
	 *         If flag GET_UNINSTALLED_PACKAGES is set, a list of all
	 *         applications including those deleted with {@code DONT_DELETE_DATA}
	 *         (partially installed apps with data directory) will be returned.
	 *
	 * @see #GET_META_DATA
	 * @see #GET_SHARED_LIBRARY_FILES
	 * @see #GET_UNINSTALLED_PACKAGES
	 */
	public List<ApplicationInfo> getInstalledApplications(int flags) {
		List<ApplicationInfo> ret = new ArrayList<ApplicationInfo>();
		for (String packageName : visiblePackageNames()) {
			try {
				ret.add(getApplicationInfo(packageName, flags));
			} catch (NameNotFoundException e) {
				Slog.w(TAG, "getInstalledApplications: cannot parse " + packageName);
			}
		}
		return ret;
	}

	/**
	 * Gets whether this application is an instant app.
	 *
	 * @return Whether caller is an instant app.
	 */
	public boolean isInstantApp() {
		return ATLLoadedApp.getPrimaryApplication().pkg.applicationInfo.isInstantApp();
	}

	/* AOSP PackageManager.isDeviceUpgrading() */
	public boolean isDeviceUpgrading() {
		return false;
	}

	/**
	 * Gets whether the given package is an instant app.
	 *
	 * @param packageName The package to check
	 * @return Whether the given package is an instant app.
	 */
	public boolean isInstantApp(@NonNull String packageName) {
		PackageParser.Package pkg = parsedPackage(Objects.requireNonNull(packageName));
		return pkg != null && pkg.applicationInfo.isInstantApp();
	}

	/**
	 * Get a list of shared libraries that are available on the
	 * system.
	 *
	 * @return An array of shared library names that are
	 * available on the system, or null if none are installed.
	 *
	 */
	public String[] getSystemSharedLibraryNames() {
		Set<String> names = new LinkedHashSet<>();
		for (SharedLibraryInfo library : getSharedLibraries(0)) {
			if (library.getName() != null) names.add(library.getName());
		}
		return names.isEmpty() ? null : names.toArray(new String[0]);
	}

	/**
	 * Get a list of features that are available on the
	 * system.
	 *
	 * @return An array of FeatureInfo classes describing the features
	 * that are available on the system, or null if there are none(!!).
	 */
	public FeatureInfo[] getSystemAvailableFeatures() {
		/* the features hasSystemFeature() reports (AOSP: SystemConfig); app stores send them to Google Play, which
		 * offers no app to a device without them (android.hardware.touchscreen is implied by most apps) */
		String[] names = {FEATURE_TOUCHSCREEN, "android.hardware.touchscreen.multitouch.distinct", FEATURE_FAKETOUCH, FEATURE_SCREEN_PORTRAIT,
		                  FEATURE_SCREEN_LANDSCAPE, FEATURE_AUDIO_OUTPUT, FEATURE_MICROPHONE, FEATURE_LOCATION,
		                  FEATURE_LOCATION_NETWORK, FEATURE_WIFI, FEATURE_AUTOMOTIVE,
		                  FEATURE_LEANBACK, FEATURE_TELEVISION, FEATURE_WATCH, FEATURE_PICTURE_IN_PICTURE,
		                  FEATURE_BLUETOOTH, FEATURE_BLUETOOTH_LE,
		                  FEATURE_TELEPHONY, FEATURE_TELEPHONY_RADIO_ACCESS, FEATURE_TELEPHONY_SUBSCRIPTION, FEATURE_TELEPHONY_GSM,
		                  FEATURE_TELEPHONY_CDMA, FEATURE_TELEPHONY_DATA, FEATURE_TELEPHONY_MESSAGING, FEATURE_TELEPHONY_CALLING};
		List<FeatureInfo> features = new ArrayList<>();
		for (String name : names) {
			if (hasSystemFeature(name)) {
				FeatureInfo info = new FeatureInfo();
				info.name = name;
				features.add(info);
			}
		}
		return features.toArray(new FeatureInfo[0]);
	}

	/**
	 * Check whether the given feature name is one of the available
	 * features as returned by {@link #getSystemAvailableFeatures()}.
	 *
	 * @return Returns true if the devices supports the feature, else
	 * false.
	 */
	public boolean hasSystemFeature(String name) {
		switch (name) {
			case FEATURE_TOUCHSCREEN:
			// a touch screen with distinct tracking also lists the basic and the jazzhand level on an AOSP device
			case FEATURE_TOUCHSCREEN_MULTITOUCH:
			case FEATURE_TOUCHSCREEN_MULTITOUCH_DISTINCT:
			case FEATURE_TOUCHSCREEN_MULTITOUCH_JAZZHAND:
			/* AOSP lists it on every device with a touchscreen; Google Play implies it for apps that do not
			 * require android.hardware.touchscreen */
			case FEATURE_FAKETOUCH:
			/* the window takes either orientation (AOSP: every device that can rotate or is square lists both);
			 * Google Play implies android.hardware.screen.portrait from screenOrientation="portrait" */
			case FEATURE_SCREEN_PORTRAIT:
			case FEATURE_SCREEN_LANDSCAPE:
			/* AudioTrack and AudioRecord (PulseAudio); Google Play implies android.hardware.microphone from
			 * RECORD_AUDIO */
			case FEATURE_AUDIO_OUTPUT:
			case FEATURE_MICROPHONE:
				return true;
			/* LocationManager (the desktop's position as network provider, no GNSS hardware); Google Play implies
			 * android.hardware.location from ACCESS_COARSE_LOCATION */
			case FEATURE_LOCATION:
			case FEATURE_LOCATION_NETWORK:
				return true;
			/* WifiManager over the desktop's NetworkManager. Without a Wi-Fi device (or without NetworkManager, in a
			 * Flatpak without --system-talk-name=org.freedesktop.NetworkManager) ATL is a device whose Wi-Fi is
			 * switched off, not one without Wi-Fi: apps written for phones take Wi-Fi for granted */
			case FEATURE_WIFI:
				return true;
			/* telephony: ModemManager's modem (ModemManagerPhone), none without one like a device without a radio;
			 * the sub-features after what the modem offers (Messaging, Voice, 3GPP/CDMA capabilities) */
			case FEATURE_TELEPHONY:
			case FEATURE_TELEPHONY_RADIO_ACCESS:
			case FEATURE_TELEPHONY_SUBSCRIPTION:
				return com.android.internal.telephony.ModemManagerPhone.get() != null;
			case FEATURE_TELEPHONY_GSM:
				return com.android.internal.telephony.ModemManagerPhone.get() != null && com.android.internal.telephony.ModemManagerPhone.get().isGsm();
			case FEATURE_TELEPHONY_CDMA:
				return com.android.internal.telephony.ModemManagerPhone.get() != null && com.android.internal.telephony.ModemManagerPhone.get().isCdma();
			case FEATURE_TELEPHONY_DATA:
				return com.android.internal.telephony.ModemManagerPhone.get() != null && com.android.internal.telephony.ModemManagerPhone.get().isDataCapable();
			case FEATURE_TELEPHONY_MESSAGING:
				return com.android.internal.telephony.ModemManagerPhone.get() != null && com.android.internal.telephony.ModemManagerPhone.get().hasMessaging();
			case FEATURE_TELEPHONY_CALLING:
				return com.android.internal.telephony.ModemManagerPhone.get() != null && com.android.internal.telephony.ModemManagerPhone.get().hasVoice();
			case FEATURE_AUTOMOTIVE:
				return System.getenv("ATL_IS_AUTOMOTIVE") != null;
			case FEATURE_LEANBACK:
			case FEATURE_TELEVISION:
				return System.getenv("ATL_IS_TELEVISION") != null;
			case FEATURE_WATCH:
				return System.getenv("ATL_IS_WATCH") != null;
			/* the activity's own window on the desktop, see Activity.enterPictureInPictureMode() */
			case FEATURE_PICTURE_IN_PICTURE:
				return true;
			/* the desktop's Bluetooth adapter through BlueZ (com.android.bluetooth.btservice.AdapterService);
			 * BlueZ adapters do BR/EDR and LE */
			case FEATURE_BLUETOOTH:
			case FEATURE_BLUETOOTH_LE:
				return com.android.bluetooth.btservice.AdapterService.isAvailable();
			/* the neard NFC adapter (com.android.server.nfc.NeardAdapter) */
			case FEATURE_NFC:
				return com.android.server.nfc.NeardAdapter.isPresent();
			/* the fprintd fingerprint sensor (com.android.server.biometrics.FprintdSensor) */
			case FEATURE_FINGERPRINT:
				return com.android.server.biometrics.FprintdSensor.isPresent();
			/* a PipeWire camera is an external camera (AOSP external camera HAL: LENS_FACING_EXTERNAL); AOSP
			 * devices with one declare android.hardware.camera.external, and camera.any for any camera */
			case FEATURE_CAMERA_ANY:
			case FEATURE_CAMERA_EXTERNAL:
				return android.hardware.camera2.impl.ExternalCameraDevice.available();
			/* WebView is WebKitGTK (apps such as Jellyfin refuse to start without the feature) */
			case "android.software.webview":
				return true;
			default:
				// AOSP: a feature the device does not declare is not available
				return false;
		}
	}

	/**
	 * Determine the best action to perform for a given Intent.  This is how
	 * {@link Intent#resolveActivity} finds an activity if a class has not
	 * been explicitly specified.
	 *
	 * <p><em>Note:</em> if using an implicit Intent (without an explicit ComponentName
	 * specified), be sure to consider whether to set the {@link #MATCH_DEFAULT_ONLY}
	 * only flag.  You need to do so to resolve the activity in the same way
	 * that {@link android.content.Context#startActivity(Intent)} and
	 * {@link android.content.Intent#resolveActivity(PackageManager)
	 * Intent.resolveActivity(PackageManager)} do.</p>
	 *
	 * @param intent An intent containing all of the desired specification
	 *               (action, data, type, category, and/or component).
	 * @param flags Additional option flags.  The most important is
	 * {@link #MATCH_DEFAULT_ONLY}, to limit the resolution to only
	 * those activities that support the {@link android.content.Intent#CATEGORY_DEFAULT}.
	 *
	 * @return Returns a ResolveInfo containing the final activity intent that
	 *         was determined to be the best action.  Returns null if no
	 *         matching activity was found. If multiple matching activities are
	 *         found and there is no default set, returns a ResolveInfo
	 *         containing something else, such as the activity resolver.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public ResolveInfo resolveActivity(Intent intent, int flags) {
		List<ResolveInfo> matches = queryIntentActivities(intent, flags);
		return matches.isEmpty() ? null : matches.get(0);
	}

	private static boolean currentUser(int userId) {
		return userId == UserHandle.USER_CURRENT || userId == UserHandle.USER_CURRENT_OR_SELF
		    || userId == UserHandle.myUserId();
	}

	/**
	 * Determine the best action to perform for a given Intent for a given user. This
	 * is how {@link Intent#resolveActivity} finds an activity if a class has not
	 * been explicitly specified.
	 *
	 * <p><em>Note:</em> if using an implicit Intent (without an explicit ComponentName
	 * specified), be sure to consider whether to set the {@link #MATCH_DEFAULT_ONLY}
	 * only flag.  You need to do so to resolve the activity in the same way
	 * that {@link android.content.Context#startActivity(Intent)} and
	 * {@link android.content.Intent#resolveActivity(PackageManager)
	 * Intent.resolveActivity(PackageManager)} do.</p>
	 *
	 * @param intent An intent containing all of the desired specification
	 *               (action, data, type, category, and/or component).
	 * @param flags Additional option flags.  The most important is
	 * {@link #MATCH_DEFAULT_ONLY}, to limit the resolution to only
	 * those activities that support the {@link android.content.Intent#CATEGORY_DEFAULT}.
	 * @param userId The user id.
	 *
	 * @return Returns a ResolveInfo containing the final activity intent that
	 *         was determined to be the best action.  Returns null if no
	 *         matching activity was found. If multiple matching activities are
	 *         found and there is no default set, returns a ResolveInfo
	 *         containing something else, such as the activity resolver.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 *
	 * @hide
	 */
	public ResolveInfo resolveActivityAsUser(Intent intent, int flags, int userId) {
		return currentUser(userId) ? resolveActivity(intent, flags) : null;
	}

	/**
	 * Retrieve all activities that can be performed for the given intent.
	 *
	 * @param intent The desired intent as per resolveActivity().
	 * @param flags Additional option flags.  The most important is
	 * {@link #MATCH_DEFAULT_ONLY}, to limit the resolution to only
	 * those activities that support the {@link android.content.Intent#CATEGORY_DEFAULT}.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         Activity. These are ordered from best to worst match -- that
	 *         is, the first item in the list is what is returned by
	 *         {@link #resolveActivity}.  If there are no matching activities, an empty
	 *         list is returned.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public List<ResolveInfo> queryIntentActivities(Intent intent,
	                                               int flags) {
		ArrayList<ResolveInfo> matches = new ArrayList<>();
		if (intent.getComponent() != null) {
			try {
				ResolveInfo result = new ResolveInfo();
				result.activityInfo = getActivityInfo(intent.getComponent(), flags);
				matches.add(result);
			} catch (NameNotFoundException ignored) {
				// Explicit intents must never fall through to the implicit resolver.
			}
			return matches;
		}
		if (intent.getPackage() == null && Intent.ACTION_VIEW.equals(intent.getAction()) && intent.getData() != null
		    && ("http".equals(intent.getData().getScheme()) || "https".equals(intent.getData().getScheme()))) {
			ResolveInfo ri = new ResolveInfo();
			ri.activityInfo.exported = true;
			ri.activityInfo.name = "atl.browser";
			ri.activityInfo.packageName = "atl";
			/* as every ActivityInfo of AOSP's PackageManager, it has its ApplicationInfo */
			ri.activityInfo.applicationInfo = new ApplicationInfo();
			ri.activityInfo.applicationInfo.packageName = "atl";
			ri.filter.addAction("android.intent.action.VIEW");
			ri.filter.addCategory("android.intent.category.BROWSABLE");
			ri.filter.addDataScheme("http");
			ri.filter.addDataScheme("https");
			return new ArrayList<ResolveInfo>(Arrays.asList(ri));
		}
		PackageParser.Package pkg = intent.getPackage() != null ? parsedPackage(intent.getPackage())
		    : ATLLoadedApp.getPrimaryApplication().pkg;
		if (pkg == null) return matches;
		for (PackageParser.Activity activity : pkg.activities) {
			if (!atlIsComponentEnabled(activity.info, flags)) continue;
			ResolveInfo best = null;
			for (PackageParser.IntentInfo filter : activity.intents) {
				boolean isDefault = filter.hasCategory(Intent.CATEGORY_DEFAULT);
				if (!isDefault && (flags & MATCH_DEFAULT_ONLY) != 0) continue;
				int match = filter.match(intent.getAction(), intent.getType(), intent.getScheme(),
				    intent.getData(), intent.getCategories(), TAG);
				if (match < 0 || (best != null && (best.priority > filter.getPriority()
				    || (best.priority == filter.getPriority() && best.match >= match)))) continue;
				best = new ResolveInfo();
				best.activityInfo = componentCopy(new ActivityInfo(activity.info), flags);
				best.match = match;
				best.priority = filter.getPriority();
				best.isDefault = isDefault;
				best.filter = (flags & GET_RESOLVED_FILTER) != 0 ? new IntentFilter(filter) : null;
			}
			if (best != null) matches.add(best);
		}
		matches.sort((a, b) -> a.priority != b.priority ? Integer.compare(b.priority, a.priority)
		    : Integer.compare(b.match, a.match));
		return matches;
	}

	/**
	 * Retrieve all activities that can be performed for the given intent, for a specific user.
	 *
	 * @param intent The desired intent as per resolveActivity().
	 * @param flags Additional option flags.  The most important is
	 * {@link #MATCH_DEFAULT_ONLY}, to limit the resolution to only
	 * those activities that support the {@link android.content.Intent#CATEGORY_DEFAULT}.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         Activity. These are ordered from best to worst match -- that
	 *         is, the first item in the list is what is returned by
	 *         {@link #resolveActivity}.  If there are no matching activities, an empty
	 *         list is returned.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 * @hide
	 */
	public List<ResolveInfo> queryIntentActivitiesAsUser(Intent intent,
	                                                     int flags, int userId) {
		return currentUser(userId) ? queryIntentActivities(intent, flags) : new ArrayList<>();
	}

	/**
	 * Retrieve a set of activities that should be presented to the user as
	 * similar options.  This is like {@link #queryIntentActivities}, except it
	 * also allows you to supply a list of more explicit Intents that you would
	 * like to resolve to particular options, and takes care of returning the
	 * final ResolveInfo list in a reasonable order, with no duplicates, based
	 * on those inputs.
	 *
	 * @param caller The class name of the activity that is making the
	 *               request.  This activity will never appear in the output
	 *               list.  Can be null.
	 * @param specifics An array of Intents that should be resolved to the
	 *                  first specific results.  Can be null.
	 * @param intent The desired intent as per resolveActivity().
	 * @param flags Additional option flags.  The most important is
	 * {@link #MATCH_DEFAULT_ONLY}, to limit the resolution to only
	 * those activities that support the {@link android.content.Intent#CATEGORY_DEFAULT}.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         Activity. These are ordered first by all of the intents resolved
	 *         in <var>specifics</var> and then any additional activities that
	 *         can handle <var>intent</var> but did not get included by one of
	 *         the <var>specifics</var> intents.  If there are no matching
	 *         activities, an empty list is returned.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public List<ResolveInfo> queryIntentActivityOptions(
	    ComponentName caller, Intent[] specifics, Intent intent, int flags) {
		/* AOSP ComputerEngine.queryIntentActivitiesInternal() for the options: the activities of the specific intents come
		 * first, each in the order of its own query, then those of the intent; one activity is listed once, and the
		 * caller's own never */
		List<ResolveInfo> result = new ArrayList<>();
		java.util.HashSet<String> seen = new java.util.HashSet<>();
		if (caller != null)
			seen.add(caller.getPackageName() + "/" + caller.getClassName());
		List<Intent> queries = new ArrayList<>();
		if (specifics != null) {
			for (Intent specific : specifics) {
				if (specific != null)
					queries.add(specific);
			}
		}
		queries.add(intent);
		for (Intent query : queries) {
			for (ResolveInfo info : queryIntentActivities(query, flags)) {
				if (info.activityInfo == null || seen.add(info.activityInfo.packageName + "/" + info.activityInfo.name))
					result.add(info);
			}
		}
		return result;
	}

	public List<ResolveInfo> queryIntentActivityOptions(ComponentName caller, List<Intent> specifics, Intent intent, ResolveInfoFlags flags) {
		return queryIntentActivityOptions(caller, specifics != null ? specifics.toArray(new Intent[0]) : null, intent, (int)flags.getValue());
	}

	/**
	 * Retrieve all receivers that can handle a broadcast of the given intent.
	 *
	 * @param intent The desired intent as per resolveActivity().
	 * @param flags Additional option flags.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         Receiver. These are ordered from first to last in priority.  If
	 *         there are no matching receivers, an empty list is returned.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public List<ResolveInfo> queryBroadcastReceivers(Intent intent,
	                                                 int flags) {
		if ("org.unifiedpush.android.distributor.REGISTER".equals(intent.getAction())) {
			ResolveInfo ri = new ResolveInfo();
			ri.activityInfo.exported = true;
			/* a modifiable ArrayList as AOSP's ParceledListSlice.getList(), like queryIntentActivities() */
			return new ArrayList<ResolveInfo>(Arrays.asList(ri));
		}
		/* like queryIntentServices(): the receivers of the component's, the intent's or every visible package */
		List<ResolveInfo> list = new ArrayList<ResolveInfo>();
		String packageName = intent.getComponent() != null ? intent.getComponent().getPackageName() : intent.getPackage();
		List<String> packageNames = packageName != null ? Collections.singletonList(packageName)
		                                                : ATLLoadedAppManager.getInstalledPackageNames();
		for (String name : packageNames) {
			PackageParser.Package pkg = ATLLoadedAppManager.getPackageFromPackageName(name);
			if (pkg == null)
				continue;
			for (PackageParser.Activity r : pkg.receivers) {
				boolean match = r.getComponentName().equals(intent.getComponent());
				for (PackageParser.ActivityIntentInfo intentinfo : r.intents) {
					if (match)
						break;
					match = intent.getComponent() == null && intentinfo.matchAction(intent.getAction());
				}
				if (match) {
					ResolveInfo ri = new ResolveInfo();
					ri.activityInfo = r.info;
					list.add(ri);
				}
			}
		}
		return list;
	}

	/**
	 * Retrieve all receivers that can handle a broadcast of the given intent, for a specific
	 * user.
	 *
	 * @param intent The desired intent as per resolveActivity().
	 * @param flags Additional option flags.
	 * @param userId The userId of the user being queried.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         Receiver. These are ordered from first to last in priority.  If
	 *         there are no matching receivers, an empty list is returned.
	 *
	 * @see #MATCH_DEFAULT_ONLY
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 * @hide
	 */
	public List<ResolveInfo> queryBroadcastReceivers(Intent intent,
	                                                 int flags, int userId) {
		return queryBroadcastReceivers(intent, flags);
	}

	/**
	 * Determine the best service to handle for a given Intent.
	 *
	 * @param intent An intent containing all of the desired specification
	 *               (action, data, type, category, and/or component).
	 * @param flags Additional option flags.
	 *
	 * @return Returns a ResolveInfo containing the final service intent that
	 *         was determined to be the best action.  Returns null if no
	 *         matching service was found.
	 *
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public ResolveInfo resolveService(Intent intent, int flags) {
		List<ResolveInfo> list = queryIntentServices(intent, flags);
		return list.isEmpty() ? null : list.get(0);
	}

	/**
	 * Retrieve all services that can match the given intent.
	 *
	 * @param intent The desired intent as per resolveService().
	 * @param flags Additional option flags.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         ServiceInfo. These are ordered from best to worst match -- that
	 *         is, the first item in the list is what is returned by
	 *         resolveService().  If there are no matching services, an empty
	 *         list is returned.
	 *
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public List<ResolveInfo> queryIntentServices(Intent intent,
	                                             int flags) {
		List<ResolveInfo> list = new ArrayList<ResolveInfo>(1);
		/* like AOSP: the component's or the intent's package, otherwise all packages the app sees */
		String packageName = intent.getComponent() != null ? intent.getComponent().getPackageName() : intent.getPackage();
		List<String> packageNames = packageName != null ? Collections.singletonList(packageName)
		                                                : ATLLoadedAppManager.getInstalledPackageNames();
		for (String name : packageNames) {
			PackageParser.Package pkg = ATLLoadedAppManager.getPackageFromPackageName(name);
			if (pkg == null)
				continue;
			for (Service s : pkg.services) {
				boolean match = s.getComponentName().equals(intent.getComponent());
				for (ServiceIntentInfo intentinfo : s.intents) {
					if (match)
						break;
					match = intent.getComponent() == null && intentinfo.matchAction(intent.getAction());
				}
				if (match) {
					ResolveInfo ri = new ResolveInfo();
					ri.serviceInfo = s.info;
					list.add(ri);
				}
			}
		}
		return list;
	}

	/**
	 * Retrieve all services that can match the given intent for a given user.
	 *
	 * @param intent The desired intent as per resolveService().
	 * @param flags Additional option flags.
	 * @param userId The user id.
	 *
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         ServiceInfo. These are ordered from best to worst match -- that
	 *         is, the first item in the list is what is returned by
	 *         resolveService().  If there are no matching services, an empty
	 *         list is returned.
	 *
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 *
	 * @hide
	 */
	public List<ResolveInfo> queryIntentServicesAsUser(Intent intent,
	                                                   int flags, int userId) {
		return queryIntentServices(intent, flags);
	}

	/**
	 * {@hide}
	 */
	public List<ResolveInfo> queryIntentContentProvidersAsUser(
	    Intent intent, int flags, int userId) {
		/* AOSP: ParceledListSlice.getList(), unparceled into an ArrayList. The system's documents provider that ATL
		 * has (DownloadProvider's, ATLRawDocumentsProvider) declares DocumentsContract.PROVIDER_INTERFACE; the intent
		 * filters of an app's providers are not parsed here */
		ArrayList<ResolveInfo> list = new ArrayList<ResolveInfo>();
		if (android.provider.DocumentsContract.PROVIDER_INTERFACE.equals(intent.getAction())
		    && (intent.getPackage() == null || "com.android.providers.downloads".equals(intent.getPackage()))) {
			ResolveInfo ri = new ResolveInfo();
			ri.providerInfo = android.atl.ATLRawDocumentsProvider.providerInfo();
			list.add(ri);
		}
		return list;
	}

	/**
	 * Retrieve all providers that can match the given intent.
	 *
	 * @param intent An intent containing all of the desired specification
	 *            (action, data, type, category, and/or component).
	 * @param flags Additional option flags.
	 * @return A List&lt;ResolveInfo&gt; containing one entry for each matching
	 *         ProviderInfo. These are ordered from best to worst match. If
	 *         there are no matching providers, an empty list is returned.
	 * @see #GET_INTENT_FILTERS
	 * @see #GET_RESOLVED_FILTER
	 */
	public List<ResolveInfo> queryIntentContentProviders(Intent intent, int flags) {
		return queryIntentContentProvidersAsUser(intent, flags, UserHandle.myUserId());
	}

	/**
	 * Find a single content provider by its base path name.
	 *
	 * @param name The name of the provider to find.
	 * @param flags Additional option flags.  Currently should always be 0.
	 *
	 * @return ContentProviderInfo Information about the provider, if found,
	 *         else null.
	 * @throws Exception
	 */
	public ProviderInfo resolveContentProvider(String authority, int flags) {
		for (PackageParser.Provider p : ATLLoadedApp.getPrimaryApplication().pkg.providers) {
			if (p.info.authority != null && Arrays.asList(p.info.authority.split(";")).contains(authority))
				return p.info;
		}

		PackageParser.Provider provider = ATLLoadedAppManager.findForeignProvider(authority);
		if (provider != null) {
			return provider.info;
		}

		Slog.w(TAG, "Provider not found: " + authority);
		return null;
	}

	/**
	 * Retrieve content provider information.
	 *
	 * <p><em>Note: unlike most other methods, an empty result set is indicated
	 * by a null return instead of an empty list.</em>
	 *
	 * @param processName If non-null, limits the returned providers to only
	 *                    those that are hosted by the given process.  If null,
	 *                    all content providers are returned.
	 * @param uid If <var>processName</var> is non-null, this is the required
	 *        uid owning the requested content providers.
	 * @param flags Additional option flags.  Currently should always be 0.
	 *
	 * @return A List&lt;ContentProviderInfo&gt; containing one entry for each
	 *         content provider either patching <var>processName</var> or, if
	 *         <var>processName</var> is null, all known content providers.
	 *         <em>If there are no matching providers, null is returned.</em>
	 */
	public List<ProviderInfo> queryContentProviders(
	    String processName, int uid, int flags) {
		/* AOSP ApplicationPackageManager.queryContentProviders() never returns null since API 33 (empty list instead);
		 * like ComputerEngine.queryContentProviders(): the providers of the known packages, with a process name
		 * only those running in that process under that uid, as a modifiable ArrayList (ParceledListSlice.getList()) */
		List<ProviderInfo> list = new ArrayList<ProviderInfo>();
		for (String name : ATLLoadedAppManager.getInstalledPackageNames()) {
			PackageParser.Package pkg = ATLLoadedAppManager.getPackageFromPackageName(name);
			if (pkg == null)
				continue;
			for (PackageParser.Provider p : pkg.providers) {
				if (processName != null && (!processName.equals(p.info.processName)
				                            || p.info.applicationInfo == null || p.info.applicationInfo.uid != uid))
					continue;
				if (!atlIsComponentEnabled(p.info, flags))
					continue;
				list.add(p.info);
			}
		}
		return list;
	}

	/**
	 * Retrieve all of the information we know about a particular
	 * instrumentation class.
	 *
	 * <p>Throws {@link NameNotFoundException} if instrumentation with the
	 * given class name cannot be found on the system.
	 *
	 * @param className The full name (i.e.
	 *                  com.google.apps.contacts.InstrumentList) of an
	 *                  Instrumentation class.
	 * @param flags Additional option flags.  Currently should always be 0.
	 *
	 * @return InstrumentationInfo containing information about the
	 *         instrumentation.
	 */
	public InstrumentationInfo getInstrumentationInfo(
	    ComponentName className, int flags) throws NameNotFoundException {
		InstrumentationInfo[] items = getPackageInfo(className.getPackageName(), flags | GET_INSTRUMENTATION).instrumentation;
		return snapshot(new InstrumentationInfo(findItem(items, className, flags)), flags);
	}

	/**
	 * Retrieve information about available instrumentation code.  May be used
	 * to retrieve either all instrumentation code, or only the code targeting
	 * a particular package.
	 *
	 * @param targetPackage If null, all instrumentation is returned; only the
	 *                      instrumentation targeting this package name is
	 *                      returned.
	 * @param flags Additional option flags.  Currently should always be 0.
	 *
	 * @return A List&lt;InstrumentationInfo&gt; containing one entry for each
	 *         matching available Instrumentation.  Returns an empty list if
	 *         there is no instrumentation available for the given package.
	 */
	public List<InstrumentationInfo> queryInstrumentation(
	    String targetPackage, int flags) {
		List<InstrumentationInfo> result = new ArrayList<>();
		for (PackageInfo pkg : getInstalledPackages(flags | GET_INSTRUMENTATION)) {
			if (pkg.instrumentation == null) continue;
			for (InstrumentationInfo info : pkg.instrumentation) {
				if (targetPackage == null || targetPackage.equals(info.targetPackage))
					result.add(snapshot(new InstrumentationInfo(info), flags));
			}
		}
		return result;
	}

	/**
	 * Retrieve an image from a package.  This is a low-level API used by
	 * the various package manager info structures (such as
	 * {@link ComponentInfo} to implement retrieval of their associated
	 * icon.
	 *
	 * @param packageName The name of the package that this icon is coming from.
	 * Cannot be null.
	 * @param resid The resource identifier of the desired image.  Cannot be 0.
	 * @param appInfo Overall information about <var>packageName</var>.  This
	 * may be null, in which case the application information will be retrieved
	 * for you if needed; if you already have this information around, it can
	 * be much more efficient to supply it here.
	 *
	 * @return Returns a Drawable holding the requested image.  Returns null if
	 * an image could not be found for any reason.
	 */
	public Drawable getDrawable(String packageName, int resid, ApplicationInfo appInfo) {
		if (resid == 0)
			return null;
		ATLLoadedApp app = ATLLoadedAppManager.getAppFromPackageName(packageName);
		if (app == null)
			return null;
		try {
			return app.default_resources.getDrawable(resid, app.getDefaultTheme());
		} catch (Resources.NotFoundException e) {
			// One package's missing split or undecodable adaptive icon must not
			// abort the caller's package listing or installation callback.
			android.util.Log.w(TAG, "Cannot load drawable 0x" + Integer.toHexString(resid) + " from " + packageName, e);
			return null;
		}
	}

	/**
	 * Retrieve the icon associated with an activity.  Given the full name of
	 * an activity, retrieves the information about it and calls
	 * {@link ComponentInfo#loadIcon ComponentInfo.loadIcon()} to return its icon.
	 * If the activity cannot be found, NameNotFoundException is thrown.
	 *
	 * @param activityName Name of the activity whose icon is to be retrieved.
	 *
	 * @return Returns the image of the icon, or the default activity icon if
	 * it could not be found.  Does not return null.
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * activity could not be loaded.
	 *
	 * @see #getActivityIcon(Intent)
	 */
	public Drawable getActivityIcon(ComponentName activityName) throws NameNotFoundException {
		return getActivityInfo(activityName, 0).loadIcon(this); // AOSP ApplicationPackageManager.getActivityIcon()
	}

	/**
	 * Retrieve the icon associated with an Intent.  If intent.getClassName() is
	 * set, this simply returns the result of
	 * getActivityIcon(intent.getClassName()).  Otherwise it resolves the intent's
	 * component and returns the icon associated with the resolved component.
	 * If intent.getClassName() cannot be found or the Intent cannot be resolved
	 * to a component, NameNotFoundException is thrown.
	 *
	 * @param intent The intent for which you would like to retrieve an icon.
	 *
	 * @return Returns the image of the icon, or the default activity icon if
	 * it could not be found.  Does not return null.
	 * @throws NameNotFoundException Thrown if the resources for application
	 * matching the given intent could not be loaded.
	 *
	 * @see #getActivityIcon(ComponentName)
	 */
	public Drawable getActivityIcon(Intent intent) throws NameNotFoundException {
		// AOSP ApplicationPackageManager.getActivityIcon(Intent)
		if (intent.getComponent() != null) {
			return getActivityIcon(intent.getComponent());
		}
		ResolveInfo info = resolveActivity(intent, MATCH_DEFAULT_ONLY);
		if (info != null) {
			return info.activityInfo.loadIcon(this);
		}
		throw new NameNotFoundException(intent.toUri(0));
	}

	/**
	 * Return the generic icon for an activity that is used when no specific
	 * icon is defined.
	 *
	 * @return Drawable Image of the icon.
	 */
	public Drawable getDefaultActivityIcon() {
		// AOSP ApplicationPackageManager.getDefaultActivityIcon(): sym_def_app_icon of the framework resources
		return android.content.res.Resources.getSystem().getDrawable(com.android.internal.R.drawable.sym_def_app_icon);
	}

	/**
	 * Retrieve the icon associated with an application.  If it has not defined
	 * an icon, the default app icon is returned.  Does not return null.
	 *
	 * @param info Information about application being queried.
	 *
	 * @return Returns the image of the icon, or the default application icon
	 * if it could not be found.
	 *
	 * @see #getApplicationIcon(String)
	 */
	public Drawable getApplicationIcon(ApplicationInfo info) {
		return info.loadIcon(this);
	}

	/**
	 * Retrieve the icon associated with an application.  Given the name of the
	 * application's package, retrieves the information about it and calls
	 * getApplicationIcon() to return its icon. If the application cannot be
	 * found, NameNotFoundException is thrown.
	 *
	 * @param packageName Name of the package whose application icon is to be
	 *                    retrieved.
	 *
	 * @return Returns the image of the icon, or the default application icon
	 * if it could not be found.  Does not return null.
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * application could not be loaded.
	 *
	 * @see #getApplicationIcon(ApplicationInfo)
	 */
	public Drawable getApplicationIcon(String packageName) throws NameNotFoundException {
		return getApplicationIcon(getApplicationInfo(packageName, 0));
	}

	/**
	 * Retrieve the logo associated with an activity.  Given the full name of
	 * an activity, retrieves the information about it and calls
	 * {@link ComponentInfo#loadLogo ComponentInfo.loadLogo()} to return its logo.
	 * If the activity cannot be found, NameNotFoundException is thrown.
	 *
	 * @param activityName Name of the activity whose logo is to be retrieved.
	 *
	 * @return Returns the image of the logo or null if the activity has no
	 * logo specified.
	 *
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * activity could not be loaded.
	 *
	 * @see #getActivityLogo(Intent)
	 */
	public Drawable getActivityLogo(ComponentName activityName) throws NameNotFoundException {
		return getActivityInfo(activityName, 0).loadLogo(this);
	}

	/**
	 * Retrieve the logo associated with an Intent.  If intent.getClassName() is
	 * set, this simply returns the result of
	 * getActivityLogo(intent.getClassName()).  Otherwise it resolves the intent's
	 * component and returns the logo associated with the resolved component.
	 * If intent.getClassName() cannot be found or the Intent cannot be resolved
	 * to a component, NameNotFoundException is thrown.
	 *
	 * @param intent The intent for which you would like to retrieve a logo.
	 *
	 * @return Returns the image of the logo, or null if the activity has no
	 * logo specified.
	 *
	 * @throws NameNotFoundException Thrown if the resources for application
	 * matching the given intent could not be loaded.
	 *
	 * @see #getActivityLogo(ComponentName)
	 */
	public Drawable getActivityLogo(Intent intent) throws NameNotFoundException {
		if (intent.getComponent() != null) return getActivityLogo(intent.getComponent());
		ResolveInfo info = resolveActivity(intent, MATCH_DEFAULT_ONLY);
		if (info != null && info.activityInfo != null) return info.activityInfo.loadLogo(this);
		throw new NameNotFoundException(intent.toUri(0));
	}

	/**
	 * Retrieve the logo associated with an application.  If it has not specified
	 * a logo, this method returns null.
	 *
	 * @param info Information about application being queried.
	 *
	 * @return Returns the image of the logo, or null if no logo is specified
	 * by the application.
	 *
	 * @see #getApplicationLogo(String)
	 */
	public Drawable getApplicationLogo(ApplicationInfo info) {
		return info.loadLogo(this);
	}

	/**
	 * Retrieve the logo associated with an application.  Given the name of the
	 * application's package, retrieves the information about it and calls
	 * getApplicationLogo() to return its logo. If the application cannot be
	 * found, NameNotFoundException is thrown.
	 *
	 * @param packageName Name of the package whose application logo is to be
	 *                    retrieved.
	 *
	 * @return Returns the image of the logo, or null if no application logo
	 * has been specified.
	 *
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * application could not be loaded.
	 *
	 * @see #getApplicationLogo(ApplicationInfo)
	 */
	public Drawable getApplicationLogo(String packageName) throws NameNotFoundException {
		return getApplicationLogo(getApplicationInfo(packageName, 0));
	}

	/**
	 * Retrieve text from a package.  This is a low-level API used by
	 * the various package manager info structures (such as
	 * {@link ComponentInfo} to implement retrieval of their associated
	 * labels and other text.
	 *
	 * @param packageName The name of the package that this text is coming from.
	 * Cannot be null.
	 * @param resid The resource identifier of the desired text.  Cannot be 0.
	 * @param appInfo Overall information about <var>packageName</var>.  This
	 * may be null, in which case the application information will be retrieved
	 * for you if needed; if you already have this information around, it can
	 * be much more efficient to supply it here.
	 *
	 * @return Returns a CharSequence holding the requested text.  Returns null
	 * if the text could not be found for any reason.
	 */
	public CharSequence getText(String packageName, int resid, ApplicationInfo appInfo) {
		ATLLoadedApp app = ATLLoadedAppManager.getAppFromPackageName(packageName);
		if (app == null)
			return null;
		return app.default_resources.getText(resid);
	}

	/**
	 * Retrieve an XML file from a package.  This is a low-level API used to
	 * retrieve XML meta data.
	 *
	 * @param packageName The name of the package that this xml is coming from.
	 * Cannot be null.
	 * @param resid The resource identifier of the desired xml.  Cannot be 0.
	 * @param appInfo Overall information about <var>packageName</var>.  This
	 * may be null, in which case the application information will be retrieved
	 * for you if needed; if you already have this information around, it can
	 * be much more efficient to supply it here.
	 *
	 * @return Returns an XmlPullParser allowing you to parse out the XML
	 * data.  Returns null if the xml resource could not be found for any
	 * reason.
	 */
	public XmlResourceParser getXml(String packageName, int resid, ApplicationInfo appInfo) throws Exception {
		ATLLoadedApp app = ATLLoadedAppManager.getAppFromPackageName(packageName);
		if (app == null)
			return null;
		return app.default_resources.getXml(resid);
	}

	/**
	 * Return the label to use for this application.
	 *
	 * @return Returns the label associated with this application, or null if
	 * it could not be found for any reason.
	 * @param info The application to get the label of.
	 */
	public CharSequence getApplicationLabel(ApplicationInfo info) {
		return info.loadLabel(this);
	}

	/**
	 * Retrieve the resources associated with an activity.  Given the full
	 * name of an activity, retrieves the information about it and calls
	 * getResources() to return its application's resources.  If the activity
	 * cannot be found, NameNotFoundException is thrown.
	 *
	 * @param activityName Name of the activity whose resources are to be
	 *                     retrieved.
	 *
	 * @return Returns the application's Resources.
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * application could not be loaded.
	 *
	 * @see #getResourcesForApplication(ApplicationInfo)
	 */
	public Resources getResourcesForActivity(ComponentName activityName) throws NameNotFoundException {
		return getResourcesForApplication(getActivityInfo(activityName, 0).applicationInfo);
	}

	/**
	 * Retrieve the resources for an application.  Throws NameNotFoundException
	 * if the package is no longer installed.
	 *
	 * @param app Information about the desired application.
	 *
	 * @return Returns the application's Resources.
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * application could not be loaded (most likely because it was uninstalled).
	 */
	public Resources getResourcesForApplication(ApplicationInfo info) throws NameNotFoundException {
		return this.getResourcesForApplication(info.packageName);
	}

	/**
	 * Retrieve the resources associated with an application.  Given the full
	 * package name of an application, retrieves the information about it and
	 * calls getResources() to return its application's resources.  If the
	 * appPackageName cannot be found, NameNotFoundException is thrown.
	 *
	 * @param appPackageName Package name of the application whose resources
	 *                       are to be retrieved.
	 *
	 * @return Returns the application's Resources.
	 * @throws NameNotFoundException Thrown if the resources for the given
	 * application could not be loaded.
	 *
	 * @see #getResourcesForApplication(ApplicationInfo)
	 */
	/* AOSP getResourcesForApplication(ApplicationInfo, Configuration): the app's resources with the override
	 * configuration (null: the app's own) */
	public Resources getResourcesForApplication(ApplicationInfo app, android.content.res.Configuration configuration) throws NameNotFoundException {
		Resources res = getResourcesForApplication(app);
		if (configuration == null)
			return res;
		return new Resources(res.getAssets(), res.getDisplayMetrics(), new android.content.res.Configuration(configuration));
	}

	/* AOSP getPackageGids(String, int) -> getPackageGids(String, PackageInfoFlags.of(flags)) */
	public int[] getPackageGids(String packageName, int flags) throws NameNotFoundException {
		int[] gids = getPackageInfo(packageName, flags | GET_GIDS).gids;
		return gids == null ? new int[0] : gids.clone();
	}

	public Resources getResourcesForApplication(String appPackageName) throws NameNotFoundException {
		ATLLoadedApp app = ATLLoadedAppManager.getAppFromPackageName(appPackageName);
		if (app == null)
			throw new NameNotFoundException();
		return app.default_resources;
	}

	/**
	 * @hide
	 */
	public Resources getResourcesForApplicationAsUser(String appPackageName, int userId) throws NameNotFoundException {
		return this.getResourcesForApplication(appPackageName);
	}

	/**
	 * Retrieve overall information about an application package defined
	 * in a package archive file
	 *
	 * @param archiveFilePath The path to the archive file
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_ACTIVITIES},
	 * {@link #GET_GIDS},
	 * {@link #GET_CONFIGURATIONS},
	 * {@link #GET_INSTRUMENTATION},
	 * {@link #GET_PERMISSIONS},
	 * {@link #GET_PROVIDERS},
	 * {@link #GET_RECEIVERS},
	 * {@link #GET_SERVICES},
	 * {@link #GET_SIGNATURES}, to modify the data returned.
	 *
	 * @return Returns the information about the package. Returns
	 * null if the package could not be successfully parsed.
	 *
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 *
	 */
	public PackageInfo getPackageArchiveInfo(String archiveFilePath, int flags) {
		PackageParser packageParser = new PackageParser(archiveFilePath);
		DisplayMetrics metrics = new DisplayMetrics();
		metrics.setToDefaults();
		final File sourceFile = new File(archiveFilePath);
		PackageParser.Package pkg = packageParser.parsePackage(
		    sourceFile, archiveFilePath, metrics, 0);
		if (pkg == null) {
			return null;
		}
		if ((flags & (GET_SIGNATURES | GET_SIGNING_CERTIFICATES)) != 0) {
			packageParser.collectCertificates(pkg, 0);
		}
		PackageUserState state = new PackageUserState();
		return PackageParser.generatePackageInfo(pkg, null, flags, 0, 0, null, state);
	}

	/**
	 * @hide
	 *
	 * Install a package. Since this may take a little while, the result will
	 * be posted back to the given observer.  An installation will fail if the calling context
	 * lacks the {@link android.Manifest.permission#INSTALL_PACKAGES} permission, if the
	 * package named in the package file's manifest is already installed, or if there's no space
	 * available on the device.
	 *
	 * @param packageURI The location of the package file to install.  This can be a 'file:' or a
	 * 'content:' URI.
	 * @param observer An observer callback to get notified when the package installation is
	 * complete. {@link IPackageInstallObserver#packageInstalled(String, int)} will be
	 * called when that happens.  observer may be null to indicate that no callback is desired.
	 * @param flags - possible values: {@link #INSTALL_FORWARD_LOCK},
	 * {@link #INSTALL_REPLACE_EXISTING}, {@link #INSTALL_ALLOW_TEST}.
	 * @param installerPackageName Optional package name of the application that is performing the
	 * installation. This identifies which market the package came from.
	 */
	public void installPackage(
	    Uri packageURI, IPackageInstallObserver observer, int flags,
	    String installerPackageName) {
		installPackageWithVerificationAndEncryption(packageURI, observer, flags, installerPackageName, null, null);
	}

	/**
	 * Similar to
	 * {@link #installPackage(Uri, IPackageInstallObserver, int, String)} but
	 * with an extra verification file provided.
	 *
	 * @param packageURI The location of the package file to install. This can
	 *            be a 'file:' or a 'content:' URI.
	 * @param observer An observer callback to get notified when the package
	 *            installation is complete.
	 *            {@link IPackageInstallObserver#packageInstalled(String, int)}
	 *            will be called when that happens. observer may be null to
	 *            indicate that no callback is desired.
	 * @param flags - possible values: {@link #INSTALL_FORWARD_LOCK},
	 *            {@link #INSTALL_REPLACE_EXISTING}, {@link #INSTALL_ALLOW_TEST}
	 *            .
	 * @param installerPackageName Optional package name of the application that
	 *            is performing the installation. This identifies which market
	 *            the package came from.
	 * @param verificationURI The location of the supplementary verification
	 *            file. This can be a 'file:' or a 'content:' URI. May be
	 *            {@code null}.
	 * @param manifestDigest an object that holds the digest of the package
	 *            which can be used to verify ownership. May be {@code null}.
	 * @param encryptionParams if the package to be installed is encrypted,
	 *            these parameters describing the encryption and authentication
	 *            used. May be {@code null}.
	 * @hide
	 */
	public void installPackageWithVerification(Uri packageURI,
	                                           IPackageInstallObserver observer, int flags, String installerPackageName,
	                                           Uri verificationURI, ManifestDigest manifestDigest,
	                                           ContainerEncryptionParams encryptionParams) {
		// This legacy entry point cannot submit a verification to the host installer.
		throw unavailablePackageOperation("android.permission.INSTALL_PACKAGES");
	}

	/**
	 * Similar to
	 * {@link #installPackage(Uri, IPackageInstallObserver, int, String)} but
	 * with an extra verification information provided.
	 *
	 * @param packageURI The location of the package file to install. This can
	 *            be a 'file:' or a 'content:' URI.
	 * @param observer An observer callback to get notified when the package
	 *            installation is complete.
	 *            {@link IPackageInstallObserver#packageInstalled(String, int)}
	 *            will be called when that happens. observer may be null to
	 *            indicate that no callback is desired.
	 * @param flags - possible values: {@link #INSTALL_FORWARD_LOCK},
	 *            {@link #INSTALL_REPLACE_EXISTING}, {@link #INSTALL_ALLOW_TEST}
	 *            .
	 * @param installerPackageName Optional package name of the application that
	 *            is performing the installation. This identifies which market
	 *            the package came from.
	 * @param verificationParams an object that holds signal information to
	 *            assist verification. May be {@code null}.
	 * @param encryptionParams if the package to be installed is encrypted,
	 *            these parameters describing the encryption and authentication
	 *            used. May be {@code null}.
	 *
	 * @hide
	 */
	public void installPackageWithVerificationAndEncryption(Uri packageURI,
	                                                        IPackageInstallObserver observer, int flags, String installerPackageName,
	                                                        VerificationParams verificationParams,
	                                                        ContainerEncryptionParams encryptionParams) {
		throw unavailablePackageOperation("android.permission.INSTALL_PACKAGES");
	}

	/**
	 * If there is already an application with the given package name installed
	 * on the system for other users, also install it for the calling user.
	 * @hide
	 */
	public int installExistingPackage(String packageName) throws NameNotFoundException {
		if (!callerHas("com.android.permission.INSTALL_EXISTING_PACKAGES"))
			requirePackagePermission("android.permission.INSTALL_PACKAGES");
		if (parsedPackage(packageName) == null) throw new NameNotFoundException(packageName);
		// There is no second user or disabled system package to install for this user.
		throw new UnsupportedOperationException("No system package installer");
	}

	/**
	 * Allows a package listening to the
	 * {@link Intent#ACTION_PACKAGE_NEEDS_VERIFICATION package verification
	 * broadcast} to respond to the package manager. The response must include
	 * the {@code verificationCode} which is one of
	 * {@link PackageManager#VERIFICATION_ALLOW} or
	 * {@link PackageManager#VERIFICATION_REJECT}.
	 *
	 * @param id pending package identifier as passed via the
	 *            {@link PackageManager#EXTRA_VERIFICATION_ID} Intent extra.
	 * @param verificationCode either {@link PackageManager#VERIFICATION_ALLOW}
	 *            or {@link PackageManager#VERIFICATION_REJECT}.
	 * @throws SecurityException if the caller does not have the
	 *            PACKAGE_VERIFICATION_AGENT permission.
	 */
	public void verifyPendingInstall(int id, int verificationCode) {
		requirePackagePermission("android.permission.PACKAGE_VERIFICATION_AGENT");
		// The host installer has no pending Android verification tokens.
	}

	/**
	 * Allows a package listening to the
	 * {@link Intent#ACTION_PACKAGE_NEEDS_VERIFICATION package verification
	 * broadcast} to extend the default timeout for a response and declare what
	 * action to perform after the timeout occurs. The response must include
	 * the {@code verificationCodeAtTimeout} which is one of
	 * {@link PackageManager#VERIFICATION_ALLOW} or
	 * {@link PackageManager#VERIFICATION_REJECT}.
	 *
	 * This method may only be called once per package id. Additional calls
	 * will have no effect.
	 *
	 * @param id pending package identifier as passed via the
	 *            {@link PackageManager#EXTRA_VERIFICATION_ID} Intent extra.
	 * @param verificationCodeAtTimeout either
	 *            {@link PackageManager#VERIFICATION_ALLOW} or
	 *            {@link PackageManager#VERIFICATION_REJECT}. If
	 *            {@code verificationCodeAtTimeout} is neither
	 *            {@link PackageManager#VERIFICATION_ALLOW} or
	 *            {@link PackageManager#VERIFICATION_REJECT}, then
	 *            {@code verificationCodeAtTimeout} will default to
	 *            {@link PackageManager#VERIFICATION_REJECT}.
	 * @param millisecondsToDelay the amount of time requested for the timeout.
	 *            Must be positive and less than
	 *            {@link PackageManager#MAXIMUM_VERIFICATION_TIMEOUT}. If
	 *            {@code millisecondsToDelay} is out of bounds,
	 *            {@code millisecondsToDelay} will be set to the closest in
	 *            bounds value; namely, 0 or
	 *            {@link PackageManager#MAXIMUM_VERIFICATION_TIMEOUT}.
	 * @throws SecurityException if the caller does not have the
	 *            PACKAGE_VERIFICATION_AGENT permission.
	 */
	public void extendVerificationTimeout(int id, int verificationCodeAtTimeout, long millisecondsToDelay) {
		requirePackagePermission("android.permission.PACKAGE_VERIFICATION_AGENT");
		// An unknown verification token cannot be extended.
	}

	/**
	 * Change the installer associated with a given package.  There are limitations
	 * on how the installer package can be changed; in particular:
	 * <ul>
	 * <li> A SecurityException will be thrown if <var>installerPackageName</var>
	 * is not signed with the same certificate as the calling application.
	 * <li> A SecurityException will be thrown if <var>targetPackage</var> already
	 * has an installer package, and that installer package is not signed with
	 * the same certificate as the calling application.
	 * </ul>
	 *
	 * @param targetPackage The installed package whose installer will be changed.
	 * @param installerPackageName The package name of the new installer.  May be
	 * null to clear the association.
	 */
	public void setInstallerPackageName(String targetPackage, String installerPackageName) {
		if (parsedPackage(Objects.requireNonNull(targetPackage)) == null)
			throw new IllegalArgumentException("Unknown target package: " + targetPackage);
		if (installerPackageName != null && parsedPackage(installerPackageName) == null)
			throw new IllegalArgumentException("Unknown installer package: " + installerPackageName);
		String caller = callingPackage().packageName;
		if (installerPackageName != null && checkSignatures(caller, installerPackageName) != SIGNATURE_MATCH)
			throw new SecurityException("Caller does not match the new installer");
		String current = ATLLoadedAppManager.recordedInstaller(targetPackage);
		if (current != null && parsedPackage(current) != null) {
			if (checkSignatures(caller, current) != SIGNATURE_MATCH)
				throw new SecurityException("Caller does not match the current installer");
		} else {
			requirePackagePermission("android.permission.INSTALL_PACKAGES");
		}
		if (!Objects.equals(current, installerPackageName))
			throw new UnsupportedOperationException("Installer metadata is owned by the host installer");
	}

	/**
	 * Attempts to delete a package.  Since this may take a little while, the result will
	 * be posted back to the given observer.  A deletion will fail if the calling context
	 * lacks the {@link android.Manifest.permission#DELETE_PACKAGES} permission, if the
	 * named package cannot be found, or if the named package is a "system package".
	 * (TODO: include pointer to documentation on "system packages")
	 *
	 * @param packageName The name of the package to delete
	 * @param observer An observer callback to get notified when the package deletion is
	 * complete. {@link android.content.pm.IPackageDeleteObserver#packageDeleted(boolean)} will be
	 * called when that happens.  observer may be null to indicate that no callback is desired.
	 * @param flags - possible values: {@link #DELETE_KEEP_DATA},
	 * {@link #DELETE_ALL_USERS}.
	 *
	 * @hide
	 */
	public void deletePackage(String packageName, IPackageDeleteObserver observer, int flags) {
		throw unavailablePackageOperation("android.permission.DELETE_PACKAGES");
	}

	/**
	 * Retrieve the package name of the application that installed a package. This identifies
	 * which market the package came from.
	 *
	 * @param packageName The name of the package to query
	 */
	public String getInstallerPackageName(String packageName) {
		if (parsedPackage(Objects.requireNonNull(packageName)) == null)
			throw new IllegalArgumentException("Unknown package: " + packageName);
		return ATLLoadedAppManager.recordedInstaller(packageName);
	}

	/**
	 * Retrieves information about how a package was installed or updated.
	 *
	 * @param packageName The name of the package to query
	 */
	public InstallSourceInfo getInstallSourceInfo(String packageName) throws NameNotFoundException {
		if (parsedPackage(Objects.requireNonNull(packageName)) == null)
			throw new NameNotFoundException(packageName);
		// Only the recorded installer can identify a market for a launch request.
		String installer = ATLLoadedAppManager.recordedInstaller(packageName);
		return new InstallSourceInfo(installer, null, null, installer);
	}

	/**
	 * Attempts to clear the user data directory of an application.
	 * Since this may take a little while, the result will
	 * be posted back to the given observer.  A deletion will fail if the
	 * named package cannot be found, or if the named package is a "system package".
	 *
	 * @param packageName The name of the package
	 * @param observer An observer callback to get notified when the operation is finished
	 * {@link android.content.pm.IPackageDataObserver#onRemoveCompleted(String, boolean)}
	 * will be called when that happens.  observer may be null to indicate that
	 * no callback is desired.
	 *
	 * @hide
	 */
	public void clearApplicationUserData(String packageName, IPackageDataObserver observer) {
		throw unavailablePackageOperation("android.permission.CLEAR_APP_USER_DATA");
	}

	/**
	 * Attempts to delete the cache files associated with an application.
	 * Since this may take a little while, the result will
	 * be posted back to the given observer.  A deletion will fail if the calling context
	 * lacks the {@link android.Manifest.permission#DELETE_CACHE_FILES} permission, if the
	 * named package cannot be found, or if the named package is a "system package".
	 *
	 * @param packageName The name of the package to delete
	 * @param observer An observer callback to get notified when the cache file deletion
	 * is complete.
	 * {@link android.content.pm.IPackageDataObserver#onRemoveCompleted(String, boolean)}
	 * will be called when that happens.  observer may be null to indicate that
	 * no callback is desired.
	 *
	 * @hide
	 */
	public void deleteApplicationCacheFiles(String packageName, IPackageDataObserver observer) {
		if (!callerHas("android.permission.INTERNAL_DELETE_CACHE_FILES")
		    && callerHas("android.permission.DELETE_CACHE_FILES"))
			return; // Compatibility permission has no effect on Android 16.
		throw unavailablePackageOperation("android.permission.INTERNAL_DELETE_CACHE_FILES");
	}

	/**
	 * Free storage by deleting LRU sorted list of cache files across
	 * all applications. If the currently available free storage
	 * on the device is greater than or equal to the requested
	 * free storage, no cache files are cleared. If the currently
	 * available storage on the device is less than the requested
	 * free storage, some or all of the cache files across
	 * all applications are deleted (based on last accessed time)
	 * to increase the free storage space on the device to
	 * the requested value. There is no guarantee that clearing all
	 * the cache files from all applications will clear up
	 * enough storage to achieve the desired value.
	 * @param freeStorageSize The number of bytes of storage to be
	 * freed by the system. Say if freeStorageSize is XX,
	 * and the current free storage is YY,
	 * if XX is less than YY, just return. if not free XX-YY number
	 * of bytes if possible.
	 * @param observer call back used to notify when
	 * the operation is completed
	 *
	 * @hide
	 */
	public void freeStorageAndNotify(long freeStorageSize, IPackageDataObserver observer) {
		throw unavailablePackageOperation("android.permission.CLEAR_APP_CACHE");
	}

	/**
	 * Free storage by deleting LRU sorted list of cache files across
	 * all applications. If the currently available free storage
	 * on the device is greater than or equal to the requested
	 * free storage, no cache files are cleared. If the currently
	 * available storage on the device is less than the requested
	 * free storage, some or all of the cache files across
	 * all applications are deleted (based on last accessed time)
	 * to increase the free storage space on the device to
	 * the requested value. There is no guarantee that clearing all
	 * the cache files from all applications will clear up
	 * enough storage to achieve the desired value.
	 * @param freeStorageSize The number of bytes of storage to be
	 * freed by the system. Say if freeStorageSize is XX,
	 * and the current free storage is YY,
	 * if XX is less than YY, just return. if not free XX-YY number
	 * of bytes if possible.
	 * @param pi IntentSender call back used to
	 * notify when the operation is completed.May be null
	 * to indicate that no call back is desired.
	 *
	 * @hide
	 */
	public void freeStorage(long freeStorageSize, IntentSender pi) {
		throw unavailablePackageOperation("android.permission.CLEAR_APP_CACHE");
	}

	/**
	 * Retrieve the size information for a package.
	 * Since this may take a little while, the result will
	 * be posted back to the given observer.  The calling context
	 * should have the {@link android.Manifest.permission#GET_PACKAGE_SIZE} permission.
	 *
	 * @param packageName The name of the package whose size information is to be retrieved
	 * @param userHandle The user whose size information should be retrieved.
	 * @param observer An observer callback to get notified when the operation
	 * is complete.
	 * {@link android.content.pm.IPackageStatsObserver#onGetStatsCompleted(PackageStats, boolean)}
	 * The observer's callback is invoked with a PackageStats object(containing the
	 * code, data and cache sizes of the package) and a boolean value representing
	 * the status of the operation. observer may be null to indicate that
	 * no callback is desired.
	 *
	 * @hide
	 */
	public void getPackageSizeInfo(String packageName, int userHandle, IPackageStatsObserver observer) {
		if (callingPackage().applicationInfo.targetSdkVersion >= 26)
			throw new UnsupportedOperationException("Use StorageStatsManager");
		if (observer != null) {
			try {
				observer.onGetStatsCompleted(null, false);
			} catch (android.os.RemoteException ignored) {}
		}
	}

	/**
	 * Like {@link #getPackageSizeInfo(String, int, IPackageStatsObserver)}, but
	 * returns the size for the calling user.
	 *
	 * @hide
	 */
	public void getPackageSizeInfo(String packageName, IPackageStatsObserver observer) {
		getPackageSizeInfo(packageName, UserHandle.myUserId(), observer);
	}

	/**
	 * @deprecated This function no longer does anything; it was an old
	 * approach to managing preferred activities, which has been superseded
	 * by (and conflicts with) the modern activity-based preferences.
	 */
	@Deprecated
	public void addPackageToPreferred(String packageName) {
		return;
	}

	/**
	 * @deprecated This function no longer does anything; it was an old
	 * approach to managing preferred activities, which has been superseded
	 * by (and conflicts with) the modern activity-based preferences.
	 */
	@Deprecated
	public void removePackageFromPreferred(String packageName) {
		return;
	}

	/**
	 * Retrieve the list of all currently configured preferred packages.  The
	 * first package on the list is the most preferred, the last is the
	 * least preferred.
	 *
	 * @param flags Additional option flags. Use any combination of
	 * {@link #GET_ACTIVITIES},
	 * {@link #GET_GIDS},
	 * {@link #GET_CONFIGURATIONS},
	 * {@link #GET_INSTRUMENTATION},
	 * {@link #GET_PERMISSIONS},
	 * {@link #GET_PROVIDERS},
	 * {@link #GET_RECEIVERS},
	 * {@link #GET_SERVICES},
	 * {@link #GET_SIGNATURES}, to modify the data returned.
	 *
	 * @return Returns a list of PackageInfo objects describing each
	 * preferred application, in order of preference.
	 *
	 * @see #GET_ACTIVITIES
	 * @see #GET_GIDS
	 * @see #GET_CONFIGURATIONS
	 * @see #GET_INSTRUMENTATION
	 * @see #GET_PERMISSIONS
	 * @see #GET_PROVIDERS
	 * @see #GET_RECEIVERS
	 * @see #GET_SERVICES
	 * @see #GET_SIGNATURES
	 */
	public List<PackageInfo> getPreferredPackages(int flags) {
		// AOSP retired package-level preferences and returns an empty list.
		return Collections.emptyList();
	}

	private boolean canChangePreferences() {
		if (callerHas("android.permission.SET_PREFERRED_APPLICATIONS")) return true;
		if (callingPackage().applicationInfo.targetSdkVersion < 8) return false;
		throw new SecurityException("Requires android.permission.SET_PREFERRED_APPLICATIONS");
	}

	/**
	 * @deprecated This is a protected API that should not have been available
	 * to third party applications.  It is the platform's responsibility for
	 * assigning preferred activities and this cannot be directly modified.
	 *
	 * Add a new preferred activity mapping to the system.  This will be used
	 * to automatically select the given activity component when
	 * {@link Context#startActivity(Intent) Context.startActivity()} finds
	 * multiple matching activities and also matches the given filter.
	 *
	 * @param filter The set of intents under which this activity will be
	 * made preferred.
	 * @param match The IntentFilter match category that this preference
	 * applies to.
	 * @param set The set of activities that the user was picking from when
	 * this preference was made.
	 * @param activity The component name of the activity that is to be
	 * preferred.
	 */
	@Deprecated
	public void addPreferredActivity(IntentFilter filter, int match, ComponentName[] set, ComponentName activity) {
		addPreferredActivity(filter, match, set, activity, UserHandle.myUserId());
	}

	/**
	 * Same as {@link #addPreferredActivity(IntentFilter, int,
		ComponentName[], ComponentName)}, but with a specific userId to apply the preference
		to.
	 * @hide
	 */
	public void addPreferredActivity(IntentFilter filter, int match,
	                                 ComponentName[] set, ComponentName activity, int userId) {
		if (!currentUser(userId)) requirePackagePermission("android.permission.INTERACT_ACROSS_USERS_FULL");
		if (!canChangePreferences() || filter.countActions() == 0) return;
		throw new UnsupportedOperationException("No system preferred activity resolver");
	}

	/**
	 * @deprecated This is a protected API that should not have been available
	 * to third party applications.  It is the platform's responsibility for
	 * assigning preferred activities and this cannot be directly modified.
	 *
	 * Replaces an existing preferred activity mapping to the system, and if that were not present
	 * adds a new preferred activity.  This will be used
	 * to automatically select the given activity component when
	 * {@link Context#startActivity(Intent) Context.startActivity()} finds
	 * multiple matching activities and also matches the given filter.
	 *
	 * @param filter The set of intents under which this activity will be
	 * made preferred.
	 * @param match The IntentFilter match category that this preference
	 * applies to.
	 * @param set The set of activities that the user was picking from when
	 * this preference was made.
	 * @param activity The component name of the activity that is to be
	 * preferred.
	 * @hide
	 */
	@Deprecated
	public void replacePreferredActivity(IntentFilter filter, int match, ComponentName[] set, ComponentName activity) {
		if (filter.countActions() != 1 || filter.countDataAuthorities() > 0 || filter.countDataPaths() > 0
		    || filter.countDataSchemes() > 1 || filter.countDataTypes() > 0)
			throw new IllegalArgumentException("Expected one action and at most one scheme");
		if (!canChangePreferences()) return;
		throw new UnsupportedOperationException("No system preferred activity resolver");
	}

	/**
	 * Remove all preferred activity mappings, previously added with
	 * {@link #addPreferredActivity}, from the
	 * system whose activities are implemented in the given package name.
	 * An application can only clear its own package(s).
	 *
	 * @param packageName The name of the package whose preferred activity
	 * mappings are to be removed.
	 */
	public void clearPackagePreferredActivities(String packageName) {
		if (!callingPackage().packageName.equals(packageName)) canChangePreferences();
		// No preferred activities are registered by the desktop resolver.
	}

	/**
	 * Retrieve all preferred activities, previously added with
	 * {@link #addPreferredActivity}, that are
	 * currently registered with the system.
	 *
	 * @param outFilters A list in which to place the filters of all of the
	 * preferred activities, or null for none.
	 * @param outActivities A list in which to place the component names of
	 * all of the preferred activities, or null for none.
	 * @param packageName An option package in which you would like to limit
	 * the list.  If null, all activities will be returned; if non-null, only
	 * those activities in the given package are returned.
	 *
	 * @return Returns the total number of registered preferred activities
	 * (the number of distinct IntentFilter records, not the number of unique
	 * activity components) that were found.
	 */
	public int getPreferredActivities(List<IntentFilter> outFilters, List<ComponentName> outActivities, String packageName) {
		// The binder interface returns empty out lists when there are no preferences.
		if (outFilters != null) outFilters.clear();
		if (outActivities != null) outActivities.clear();
		return 0;
	}

	/**
	 * Ask for the set of available 'home' activities and the current explicit
	 * default, if any.
	 * @hide
	 */
	public ComponentName getHomeActivities(List<ResolveInfo> outActivities) {
		Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
		List<ResolveInfo> matches = queryIntentActivities(home, MATCH_DEFAULT_ONLY);
		if (outActivities != null) {
			outActivities.clear();
			outActivities.addAll(matches);
		}
		List<IntentFilter> filters = new ArrayList<>();
		List<ComponentName> activities = new ArrayList<>();
		getPreferredActivities(filters, activities, null);
		for (int i = 0; i < filters.size(); i++) {
			if (filters.get(i).match(null, home, false, TAG) < 0) continue;
			ComponentName preferred = activities.get(i);
			for (ResolveInfo match : matches) {
				ActivityInfo info = match.activityInfo;
				if (info != null && preferred.getPackageName().equals(info.packageName)
				    && preferred.getClassName().equals(info.name)) return preferred;
			}
		}
		return null;
	}

	/**
	 * Set the enabled setting for a package component (activity, receiver, service, provider).
	 * This setting will override any enabled state which may have been set by the component in its
	 * manifest.
	 *
	 * @param componentName The component to enable
	 * @param newState The new enabled state for the component.  The legal values for this state
	 *                 are:
	 *                   {@link #COMPONENT_ENABLED_STATE_ENABLED},
	 *                   {@link #COMPONENT_ENABLED_STATE_DISABLED}
	 *                   and
	 *                   {@link #COMPONENT_ENABLED_STATE_DEFAULT}
	 *                 The last one removes the setting, thereby restoring the component's state to
	 *                 whatever was set in it's manifest (or enabled, by default).
	 * @param flags Optional behavior flags: {@link #DONT_KILL_APP} or 0.
	 */
	public void setComponentEnabledSetting(ComponentName componentName, int newState, int flags) {
		setEnabledState(componentName.flattenToString(), newState);
	}

	/**
	 * AOSP PackageManager.ComponentEnabledSetting (the codegen parts as written out): a component or package
	 * with the new enabled state and flags.
	 */
	public static final class ComponentEnabledSetting implements android.os.Parcelable {
		private final String mPackageName;
		private final ComponentName mComponentName;
		private final int mEnabledState;
		private final int mEnabledFlags;

		public ComponentEnabledSetting(ComponentName componentName, int newState, int flags) {
			mPackageName = null;
			mComponentName = java.util.Objects.requireNonNull(componentName);
			mEnabledState = newState;
			mEnabledFlags = flags;
		}

		public ComponentEnabledSetting(String packageName, int newState, int flags) {
			mPackageName = java.util.Objects.requireNonNull(packageName);
			mComponentName = null;
			mEnabledState = newState;
			mEnabledFlags = flags;
		}

		public String getPackageName() {
			if (isComponent())
				return mComponentName.getPackageName();
			return mPackageName;
		}

		public String getClassName() {
			if (isComponent())
				return mComponentName.getClassName();
			return null;
		}

		public boolean isComponent() {
			return mComponentName != null;
		}

		public ComponentName getComponentName() {
			return mComponentName;
		}

		public int getEnabledState() {
			return mEnabledState;
		}

		public int getEnabledFlags() {
			return mEnabledFlags;
		}

		@Override
		public void writeToParcel(android.os.Parcel dest, int flags) {
			byte flg = 0;
			if (mPackageName != null)
				flg |= 0x1;
			if (mComponentName != null)
				flg |= 0x2;
			dest.writeByte(flg);
			if (mPackageName != null)
				dest.writeString(mPackageName);
			if (mComponentName != null)
				dest.writeTypedObject(mComponentName, flags);
			dest.writeInt(mEnabledState);
			dest.writeInt(mEnabledFlags);
		}

		@Override
		public int describeContents() {
			return 0;
		}

		ComponentEnabledSetting(android.os.Parcel in) {
			byte flg = in.readByte();
			mPackageName = (flg & 0x1) == 0 ? null : in.readString();
			mComponentName = (flg & 0x2) == 0 ? null : in.readTypedObject(ComponentName.CREATOR);
			mEnabledState = in.readInt();
			mEnabledFlags = in.readInt();
		}

		public static final android.os.Parcelable.Creator<ComponentEnabledSetting> CREATOR =
		    new android.os.Parcelable.Creator<ComponentEnabledSetting>() {
			    @Override
			    public ComponentEnabledSetting[] newArray(int size) {
				    return new ComponentEnabledSetting[size];
			    }

			    @Override
			    public ComponentEnabledSetting createFromParcel(android.os.Parcel in) {
				    return new ComponentEnabledSetting(in);
			    }
		    };
	}

	/**
	 * AOSP setComponentEnabledSettings(): applies the list; an IllegalArgumentException is thrown if the same
	 * component is in the list twice (the service's atomic apply has nothing to roll back here, the states are
	 * only recorded).
	 */
	public void setComponentEnabledSettings(List<ComponentEnabledSetting> settings) {
		java.util.HashSet<String> seen = new java.util.HashSet<>();
		for (ComponentEnabledSetting setting : settings) {
			if (!seen.add(setting.isComponent() ? setting.getComponentName().flattenToString() : "package:" + setting.getPackageName()))
				throw new IllegalArgumentException("Duplicated component name in the list");
		}
		for (ComponentEnabledSetting setting : settings) {
			if (setting.isComponent())
				setComponentEnabledSetting(setting.getComponentName(), setting.getEnabledState(), setting.getEnabledFlags());
			else
				setApplicationEnabledSetting(setting.getPackageName(), setting.getEnabledState(), setting.getEnabledFlags());
		}
	}

	/**
	 * AOSP hasSystemFeature(String, int): the feature is available and its version is at least the one asked for.
	 * ATL's features carry no version (FeatureInfo.version is 0).
	 */
	public boolean hasSystemFeature(String name, int version) {
		return hasSystemFeature(name) && 0 >= version;
	}

	/**
	 * Return the the enabled setting for a package component (activity,
	 * receiver, service, provider).  This returns the last value set by
	 * {@link #setComponentEnabledSetting(ComponentName, int, int)}; in most
	 * cases this value will be {@link #COMPONENT_ENABLED_STATE_DEFAULT} since
	 * the value originally specified in the manifest has not been modified.
	 *
	 * @param componentName The component to retrieve.
	 * @return Returns the current enabled state for the component.  May
	 * be one of {@link #COMPONENT_ENABLED_STATE_ENABLED},
	 * {@link #COMPONENT_ENABLED_STATE_DISABLED}, or
	 * {@link #COMPONENT_ENABLED_STATE_DEFAULT}.  The last one means the
	 * component's enabled state is based on the original information in
	 * the manifest as found in {@link ComponentInfo}.
	 */
	public int getComponentEnabledSetting(ComponentName componentName) {
		return getEnabledState(componentName.flattenToString());
	}

	/**
	 * Set the enabled setting for an application
	 * This setting will override any enabled state which may have been set by the application in
	 * its manifest.  It also overrides the enabled state set in the manifest for any of the
	 * application's components.  It does not override any enabled state set by
	 * {@link #setComponentEnabledSetting} for any of the application's components.
	 *
	 * @param packageName The package name of the application to enable
	 * @param newState The new enabled state for the component.  The legal values for this state
	 *                 are:
	 *                   {@link #COMPONENT_ENABLED_STATE_ENABLED},
	 *                   {@link #COMPONENT_ENABLED_STATE_DISABLED}
	 *                   and
	 *                   {@link #COMPONENT_ENABLED_STATE_DEFAULT}
	 *                 The last one removes the setting, thereby restoring the applications's state to
	 *                 whatever was set in its manifest (or enabled, by default).
	 * @param flags Optional behavior flags: {@link #DONT_KILL_APP} or 0.
	 */
	public void setApplicationEnabledSetting(String packageName, int newState, int flags) {
		setEnabledState("package:" + packageName, newState);
	}

	/**
	 * Return the the enabled setting for an application.  This returns
	 * the last value set by
	 * {@link #setApplicationEnabledSetting(String, int, int)}; in most
	 * cases this value will be {@link #COMPONENT_ENABLED_STATE_DEFAULT} since
	 * the value originally specified in the manifest has not been modified.
	 *
	 * @param packageName The component to retrieve.
	 * @return Returns the current enabled state for the component.  May
	 * be one of {@link #COMPONENT_ENABLED_STATE_ENABLED},
	 * {@link #COMPONENT_ENABLED_STATE_DISABLED}, or
	 * {@link #COMPONENT_ENABLED_STATE_DEFAULT}.  The last one means the
	 * application's enabled state is based on the original information in
	 * the manifest as found in {@link ComponentInfo}.
	 * @throws IllegalArgumentException if the named package does not exist.
	 */
	public int getApplicationEnabledSetting(String packageName) {
		try {
			getPackageInfo(packageName, 0);
		} catch (NameNotFoundException e) {
			throw new IllegalArgumentException("Unknown package: " + packageName);
		}
		return getEnabledState("package:" + packageName);
	}

	/* AOSP's package manager keeps the enabled state an app gives its components (package-restrictions.xml, in
	 * /data/system), also across restarts; ATL keeps it in a file beside the app's data directory, which the app
	 * does not see (0.8.7 put it into the app's storage, where Material Files listed it). It does not change which
	 * component an intent resolves to. */
	private static java.util.Properties enabledStates;

	private static java.io.File enabledStatesFile() {
		/* next to the app's data directory (ATLLoadedAppManager.getDataDir()), not in it: ATL's data directory is
		 * also the app's shared storage (Environment.getExternalStorageDirectory()), which file managers list */
		String pkg = android.atl.ATLLoadedApp.getPrimaryApplication().pkg.packageName;
		return new java.io.File(android.atl.ATLPaths.app_data_dir_base, pkg + ".enabled_states");
	}

	/* where 0.8.7 kept it: moved on first use */
	private static java.io.File oldEnabledStatesFile() {
		return new java.io.File(android.os.Environment.getExternalStorageDirectory(), "atl-enabled-states");
	}

	private static synchronized java.util.Properties enabledStates() {
		if (enabledStates == null) {
			enabledStates = new java.util.Properties();
			java.io.File file = enabledStatesFile(), old = oldEnabledStatesFile();
			if (!file.exists() && old.isFile() && !old.renameTo(file))
				file = old;
			try (java.io.FileInputStream in = new java.io.FileInputStream(file)) {
				enabledStates.load(in);
			} catch (java.io.IOException e) {
				// nothing set yet
			}
		}
		return enabledStates;
	}

	private static synchronized void setEnabledState(String key, int newState) {
		if (newState < COMPONENT_ENABLED_STATE_DEFAULT || newState > COMPONENT_ENABLED_STATE_DISABLED_UNTIL_USED)
			throw new IllegalArgumentException("Invalid new component state: " + newState);
		java.util.Properties states = enabledStates();
		if (newState == COMPONENT_ENABLED_STATE_DEFAULT)
			states.remove(key);
		else
			states.setProperty(key, String.valueOf(newState));
		try (java.io.FileOutputStream out = new java.io.FileOutputStream(enabledStatesFile())) {
			states.store(out, null);
		} catch (java.io.IOException e) {
			android.util.Log.w("PackageManager", "cannot keep the enabled states: " + e);
		}
	}

	private static synchronized int getEnabledState(String key) {
		return Integer.parseInt(enabledStates().getProperty(key, String.valueOf(COMPONENT_ENABLED_STATE_DEFAULT)));
	}

	/**
	 * AOSP PackageUserStateUtils.isEnabled(state, componentInfo, flags): the state set for the package, then the one
	 * set for the component, else the manifest (android:enabled of the application and of the component).
	 * @hide
	 */
	public static boolean atlIsComponentEnabled(ComponentInfo info, int flags) {
		if ((flags & GET_DISABLED_COMPONENTS) != 0)
			return true;
		switch (getEnabledState("package:" + info.packageName)) {
			case COMPONENT_ENABLED_STATE_DISABLED:
			case COMPONENT_ENABLED_STATE_DISABLED_USER:
				return false;
			case COMPONENT_ENABLED_STATE_DISABLED_UNTIL_USED:
				if ((flags & GET_DISABLED_UNTIL_USED_COMPONENTS) == 0)
					return false;
				// fallthrough
			case COMPONENT_ENABLED_STATE_DEFAULT:
				if (info.applicationInfo != null && !info.applicationInfo.enabled)
					return false;
				// fallthrough
			case COMPONENT_ENABLED_STATE_ENABLED:
				break;
		}
		switch (getEnabledState(new ComponentName(info.packageName, info.name).flattenToString())) {
			case COMPONENT_ENABLED_STATE_ENABLED:
				return true;
			case COMPONENT_ENABLED_STATE_DISABLED:
				return false;
		}
		return info.enabled;
	}

	/**
	 * Puts the package in a blocked state, which is almost like an uninstalled state,
	 * making the package unavailable, but it doesn't remove the data or the actual
	 * package file.
	 * @hide
	 */
	public boolean setApplicationBlockedSettingAsUser(String packageName, boolean blocked, UserHandle userHandle) {
		throw unavailablePackageOperation("android.permission.MANAGE_USERS");
	}

	/**
	 * Returns the blocked state of a package.
	 * @see #setApplicationBlockedSettingAsUser(String, boolean, UserHandle)
	 * @hide
	 */
	public boolean getApplicationBlockedSettingAsUser(String packageName, UserHandle userHandle) {
		if (!currentUser(userHandle.getIdentifier())) return false;
		PackageParser.Package pkg = parsedPackage(Objects.requireNonNull(packageName));
		return pkg != null && (pkg.applicationInfo.privateFlags & ApplicationInfo.PRIVATE_FLAG_HIDDEN) != 0;
	}

	/* AOSP ApplicationPackageManager.isPackageSuspended(String): PackageManagerService answers false for an installed
	 * package nobody suspended (ATL has no suspend API); an unknown package is a NameNotFoundException */
	public boolean isPackageSuspended(String packageName) throws NameNotFoundException {
		return (getApplicationInfo(packageName, 0).flags & ApplicationInfo.FLAG_SUSPENDED) != 0;
	}

	/* AOSP ApplicationPackageManager.isPackageSuspended(): the calling package, never suspended here */
	public boolean isPackageSuspended() {
		return (ATLLoadedApp.getPrimaryApplication().pkg.applicationInfo.flags & ApplicationInfo.FLAG_SUSPENDED) != 0;
	}

	/* AOSP ApplicationPackageManager.getUserBadgedIcon(): hasUserBadge() is false for the only (owner) user, so the
	 * icon comes back as it is; getUserBadgedLabel() = UserManager.getBadgedLabelForUser(): no managed profile, no label change */
	public Drawable getUserBadgedIcon(Drawable icon, UserHandle user) {
		Objects.requireNonNull(user);
		return icon;
	}

	public CharSequence getUserBadgedLabel(CharSequence label, UserHandle user) {
		Objects.requireNonNull(user);
		return label;
	}

	/* AOSP ApplicationPackageManager.isPermissionRevokedByPolicy(): no device policy, no permission revoked by it */
	public boolean isPermissionRevokedByPolicy(String permName, String pkgName) {
		return false;
	}

	/* AOSP PackageManager.isDefaultApplicationIcon(): the icon is the AdaptiveIconDrawable made from sym_def_app_icon */
	public boolean isDefaultApplicationIcon(Drawable drawable) {
		int resId = drawable instanceof android.graphics.drawable.AdaptiveIconDrawable
		    ? ((android.graphics.drawable.AdaptiveIconDrawable)drawable).getSourceDrawableResId() : Resources.ID_NULL;
		return resId == com.android.internal.R.drawable.sym_def_app_icon;
	}

	/**
	 * Return whether the device has been booted into safe mode.
	 */
	public boolean isSafeMode() {
		return false;
	}

	/**
	 * Attempts to move package resources from internal to external media or vice versa.
	 * Since this may take a little while, the result will
	 * be posted back to the given observer.   This call may fail if the calling context
	 * lacks the {@link android.Manifest.permission#MOVE_PACKAGE} permission, if the
	 * named package cannot be found, or if the named package is a "system package".
	 *
	 * @param packageName The name of the package to delete
	 * @param observer An observer callback to get notified when the package move is
	 * complete. {@link android.content.pm.IPackageMoveObserver#packageMoved(boolean)} will be
	 * called when that happens.  observer may be null to indicate that no callback is desired.
	 * @param flags To indicate install location {@link #MOVE_INTERNAL} or
	 * {@link #MOVE_EXTERNAL_MEDIA}
	 *
	 * @hide
	 */
	public void movePackage(String packageName, IPackageMoveObserver observer, int flags) {
		throw unavailablePackageOperation("android.permission.MOVE_PACKAGE");
	};

	/**
	 * Returns the device identity that verifiers can use to associate their scheme to a particular
	 * device. This should not be used by anything other than a package verifier.
	 *
	 * @return identity that uniquely identifies current device
	 * @hide
	 */
	public VerifierDeviceIdentity getVerifierDeviceIdentity() {
		throw unavailablePackageOperation("android.permission.PACKAGE_VERIFICATION_AGENT");
	}

	/**
	 * Returns the data directory for a particular user and package, given the uid of the package.
	 * @param uid uid of the package, including the userId and appId
	 * @param packageName name of the package
	 * @return the user-specific data directory for the package
	 * @hide
	 */
	public static String getDataDirForUser(int userId, String packageName) {
		// TODO: This should be shared with Installer's knowledge of user directory
		return Environment.getDataDirectory().toString() + "/user/" + userId + "/" + packageName;
	}

	public PackageInstaller getPackageInstaller() {
		return new PackageInstaller();
	}

	/* AOSP: true when the app holds REQUEST_INSTALL_PACKAGES and the user allowed it to install. ATL installs
	 * through PackageInstaller (which asks the user at each commit), so a requesting app may */
	/* AOSP PackageManager.getSharedLibraries(): the shared library packages; ATL has none */
	public List<SharedLibraryInfo> getSharedLibraries(int flags) {
		return new ArrayList<SharedLibraryInfo>();
	}

	public List<SharedLibraryInfo> getSharedLibraries(PackageInfoFlags flags) {
		return getSharedLibraries((int)flags.getValue());
	}

	public boolean canRequestPackageInstalls() {
		String[] requested = ATLLoadedApp.getPrimaryApplication().pkg.requestedPermissions.toArray(new String[0]);
		return java.util.Arrays.asList(requested).contains("android.permission.REQUEST_INSTALL_PACKAGES");
	}

	/* API 33: the flags as a long, wrapped per kind */
	public static final class PackageInfoFlags {
		private final long value;
		private PackageInfoFlags(long value) { this.value = value; }
		public static PackageInfoFlags of(long value) { return new PackageInfoFlags(value); }
		public long getValue() { return value; }
	}

	public static final class ApplicationInfoFlags {
		private final long value;
		private ApplicationInfoFlags(long value) { this.value = value; }
		public static ApplicationInfoFlags of(long value) { return new ApplicationInfoFlags(value); }
		public long getValue() { return value; }
	}

	public static final class ResolveInfoFlags {
		private final long value;
		private ResolveInfoFlags(long value) { this.value = value; }
		public static ResolveInfoFlags of(long value) { return new ResolveInfoFlags(value); }
		public long getValue() { return value; }
	}

	public PackageInfo getPackageInfo(String packageName, PackageInfoFlags flags) throws NameNotFoundException {
		return getPackageInfo(packageName, (int)flags.getValue());
	}

	public ApplicationInfo getApplicationInfo(String packageName, ApplicationInfoFlags flags) throws NameNotFoundException {
		return getApplicationInfo(packageName, (int)flags.getValue());
	}

	public List<PackageInfo> getInstalledPackages(PackageInfoFlags flags) {
		return getInstalledPackages((int)flags.getValue());
	}

	public List<ApplicationInfo> getInstalledApplications(ApplicationInfoFlags flags) {
		return getInstalledApplications((int)flags.getValue());
	}

	public ResolveInfo resolveActivity(Intent intent, ResolveInfoFlags flags) {
		return resolveActivity(intent, (int)flags.getValue());
	}

	public List<ResolveInfo> queryIntentActivities(Intent intent, ResolveInfoFlags flags) {
		return queryIntentActivities(intent, (int)flags.getValue());
	}

	public ResolveInfo resolveService(Intent intent, ResolveInfoFlags flags) {
		return resolveService(intent, (int)flags.getValue());
	}

	public List<ResolveInfo> queryIntentServices(Intent intent, ResolveInfoFlags flags) {
		return queryIntentServices(intent, (int)flags.getValue());
	}

	public List<ResolveInfo> queryIntentContentProviders(Intent intent, ResolveInfoFlags flags) {
		return queryIntentContentProviders(intent, (int)flags.getValue());
	}

	public static final class ComponentInfoFlags {
		private final long value;
		private ComponentInfoFlags(long value) { this.value = value; }
		public static ComponentInfoFlags of(long value) { return new ComponentInfoFlags(value); }
		public long getValue() { return value; }
	}

	/* AOSP 13 (API 33): the overloads that take the flags wrapped (PackageInfoFlags, ComponentInfoFlags,
	 * ResolveInfoFlags); they hand the flags on to the overloads with an int */
	public PackageInfo getPackageArchiveInfo(String archiveFilePath, PackageInfoFlags flags) {
		return getPackageArchiveInfo(archiveFilePath, (int)flags.getValue());
	}

	public ActivityInfo getActivityInfo(ComponentName component, ComponentInfoFlags flags) throws NameNotFoundException {
		return getActivityInfo(component, (int)flags.getValue());
	}

	public ActivityInfo getReceiverInfo(ComponentName component, ComponentInfoFlags flags) throws NameNotFoundException {
		return getReceiverInfo(component, (int)flags.getValue());
	}

	public ServiceInfo getServiceInfo(ComponentName component, ComponentInfoFlags flags) throws NameNotFoundException {
		return getServiceInfo(component, (int)flags.getValue());
	}

	public ProviderInfo getProviderInfo(ComponentName component, ComponentInfoFlags flags) throws NameNotFoundException {
		return getProviderInfo(component, (int)flags.getValue());
	}

	public ProviderInfo resolveContentProvider(String authority, ComponentInfoFlags flags) {
		return resolveContentProvider(authority, (int)flags.getValue());
	}

	public List<ProviderInfo> queryContentProviders(String processName, int uid, ComponentInfoFlags flags) {
		return queryContentProviders(processName, uid, (int)flags.getValue());
	}

	public List<ResolveInfo> queryBroadcastReceivers(Intent intent, ResolveInfoFlags flags) {
		return queryBroadcastReceivers(intent, (int)flags.getValue());
	}

	public List<PackageInfo> getPackagesHoldingPermissions(String[] permissions, PackageInfoFlags flags) {
		return getPackagesHoldingPermissions(permissions, (int)flags.getValue());
	}

	public int[] getPackageGids(String packageName, PackageInfoFlags flags) throws NameNotFoundException {
		return getPackageGids(packageName, (int)flags.getValue());
	}

	public int getPackageUid(String packageName, PackageInfoFlags flags) throws NameNotFoundException {
		return getPackageUid(packageName, (int)flags.getValue());
	}

	/** The certificate input is an encoded X.509 certificate (as from {@link Signature#toByteArray}). */
	public static final int CERT_INPUT_RAW_X509 = 0;
	/** The certificate input is the SHA-256 hash of the encoded X.509 certificate. */
	public static final int CERT_INPUT_SHA256 = 1;

	public boolean hasSigningCertificate(String packageName, byte[] certificate, int type) {
		try {
			SigningInfo signingInfo = getPackageInfo(packageName, GET_SIGNING_CERTIFICATES).signingInfo;
			return signingInfo != null && hasSigningCertificate(signingInfo.getApkContentsSigners(), certificate, type);
		} catch (NameNotFoundException e) {
			return false;
		}
	}

	public boolean hasSigningCertificate(int uid, byte[] certificate, int type) {
		String[] packageNames = getPackagesForUid(uid);
		if (packageNames == null) {
			return false;
		}
		for (String packageName : packageNames) {
			if (hasSigningCertificate(packageName, certificate, type)) {
				return true;
			}
		}
		return false;
	}

	/* Like AOSP's SigningDetails.hasCertificate: a match only for a package signed by exactly the one
	 * certificate; rotation is not supported for multiple signers, so a multi-signer package never matches. */
	private static boolean hasSigningCertificate(Signature[] signers, byte[] certificate, int type) {
		if (signers == null || signers.length != 1) {
			return false;
		}
		byte[] signature = signers[0].toByteArray();
		if (type == CERT_INPUT_SHA256) {
			try {
				signature = java.security.MessageDigest.getInstance("SHA-256").digest(signature);
			} catch (java.security.NoSuchAlgorithmException e) {
				return false;
			}
		}
		return java.util.Arrays.equals(signature, certificate);
	}

	/* AOSP PackageManager.VERSION_CODE_HIGHEST, FEATURE_TELEPHONY_RADIO_ACCESS */
	public static final int VERSION_CODE_HIGHEST = -1;
	public static final String FEATURE_TELEPHONY_RADIO_ACCESS = "android.hardware.telephony.radio.access";

    /**
     * Feature for {@link #getSystemAvailableFeatures} and {@link #hasSystemFeature}: The device
     * supports embedded subscriptions on eUICCs.
     *
     * This feature should only be defined if {@link #FEATURE_TELEPHONY_SUBSCRIPTION}
     * has been defined.
     */
    @SdkConstant(SdkConstantType.FEATURE)
    public static final String FEATURE_TELEPHONY_EUICC = "android.hardware.telephony.euicc";

    /**
     * Feature for {@link #getSystemAvailableFeatures} and {@link #hasSystemFeature}: The device
     * supports attaching to IMS implementations using the ImsService API in telephony.
     *
     * <p>This feature should only be defined if {@link #FEATURE_TELEPHONY_DATA} has been defined.
     */
    @SdkConstant(SdkConstantType.FEATURE)
    public static final String FEATURE_TELEPHONY_IMS = "android.hardware.telephony.ims";

    /**
     * Feature for {@link #getSystemAvailableFeatures} and {@link #hasSystemFeature}: The device
     * supports a single IMS registration as defined by carrier networks in the IMS service
     * implementation using the {@link ImsService} API, {@link GbaService} API, and IRadio 1.6 HAL.
     * <p>
     * When set, the device must fully support the following APIs for an application to implement
     * IMS single registration:
     * <ul>
     * <li> Updating RCS provisioning status using the {@link ProvisioningManager} API to supply an
     * RCC.14 defined XML and notify IMS applications of Auto Configuration Server (ACS) or
     * proprietary server provisioning updates.</li>
     * <li>Opening a delegate in the device IMS service to forward SIP traffic to the carrier's
     * network using the {@link SipDelegateManager} API</li>
     * <li>Listening to EPS dedicated bearer establishment via the
     * {@link ConnectivityManager#registerQosCallback}
     * API to indicate to the application when to start/stop media traffic.</li>
     * <li>Implementing Generic Bootstrapping Architecture (GBA) and providing the associated
     * authentication keys to applications
     * requesting this information via the {@link TelephonyManager#bootstrapAuthenticationRequest}
     * API</li>
     * <li>Implementing RCS User Capability Exchange using the {@link RcsUceAdapter} API</li>
     * </ul>
     * <p>
     * This feature should only be defined if {@link #FEATURE_TELEPHONY_IMS} is also defined.
     * @hide
     */
    @SystemApi
    @SdkConstant(SdkConstantType.FEATURE)
    public static final String FEATURE_TELEPHONY_IMS_SINGLE_REGISTRATION =
            "android.hardware.telephony.ims.singlereg";

    /**
     * Feature for {@link #getSystemAvailableFeatures} and {@link #hasSystemFeature}:
     * The device supports Telephony APIs for Satellite communication.
     *
     * <p>This feature should only be defined if {@link #FEATURE_TELEPHONY_MESSAGING}
     * has been defined.
     *
     * @hide
     */
    @SdkConstant(SdkConstantType.FEATURE)
    public static final String FEATURE_TELEPHONY_SATELLITE = "android.hardware.telephony.satellite";

    /**
     * Querying flag: if set and if the platform is doing any filtering of the
     * results, then the filtering will not happen. This is a synonym for saying
     * that all results should be returned.
     * <p>
     * <em>This flag should be used with extreme care.</em>
     */
    public static final int MATCH_ALL = 0x00020000;

    /**
     * Querying flag: include only components from applications that are marked
     * with {@link ApplicationInfo#FLAG_SYSTEM}.
     */
    public static final int MATCH_SYSTEM_ONLY = 0x00100000;
}
