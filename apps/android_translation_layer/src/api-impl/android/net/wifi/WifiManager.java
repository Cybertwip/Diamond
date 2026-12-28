package android.net.wifi;

import android.net.DhcpInfo;
import android.net.wifi.hotspot2.PasspointConfiguration;
import android.os.Handler;
import android.os.HandlerExecutor;
import android.os.Looper;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.WorkSource;
import com.android.server.wifi.NetworkManagerWifi;
import com.android.server.wifi.WifiServiceImpl;
import java.net.InetAddress;
import java.util.Collections;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.Executor;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import java.util.function.IntConsumer;

public class WifiManager {

	/* AOSP WifiManager(Context, IWifiManager): the service runs in the app's process (WifiServiceImpl) */
	private final android.content.Context mContext;
	private final com.android.server.wifi.WifiServiceImpl mService;

	/** @hide */
	public WifiManager(android.content.Context context) {
		mContext = context;
		mService = com.android.server.wifi.WifiServiceImpl.get();
		mService.start();
	}

	public static final int WIFI_STATE_DISABLED = 1;
	public static final int WIFI_STATE_DISABLING = 0;
	public static final int WIFI_STATE_ENABLED = 3;
	public static final int WIFI_STATE_ENABLING = 2;
	public static final int WIFI_STATE_UNKNOWN = 4;

	public static final String UNKNOWN_SSID = "<unknown ssid>";

	/* AOSP @hide */
	public static final android.net.MacAddress ALL_ZEROS_MAC_ADDRESS = android.net.MacAddress.fromString("00:00:00:00:00:00");

	/* constants of WifiManager in modules_Wifi/framework/api/current.txt (values as there) */
	public static final String ACTION_PICK_WIFI_NETWORK = "android.net.wifi.PICK_WIFI_NETWORK";
	public static final int ACTION_REMOVE_SUGGESTION_DISCONNECT = 2;
	public static final int ACTION_REMOVE_SUGGESTION_LINGER = 1;
	public static final String ACTION_REQUEST_SCAN_ALWAYS_AVAILABLE = "android.net.wifi.action.REQUEST_SCAN_ALWAYS_AVAILABLE";
	public static final String ACTION_WIFI_NETWORK_SUGGESTION_POST_CONNECTION = "android.net.wifi.action.WIFI_NETWORK_SUGGESTION_POST_CONNECTION";
	public static final String ACTION_WIFI_SCAN_AVAILABILITY_CHANGED = "android.net.wifi.action.WIFI_SCAN_AVAILABILITY_CHANGED";
	public static final String CHANNEL_DATA_KEY_FREQUENCY_MHZ = "CHANNEL_DATA_KEY_FREQUENCY_MHZ";
	public static final String CHANNEL_DATA_KEY_NUM_AP = "CHANNEL_DATA_KEY_NUM_AP";
	public static final int ERROR_AUTHENTICATING = 1;
	public static final String EXTRA_BSSID = "bssid";
	public static final String EXTRA_NETWORK_INFO = "networkInfo";
	public static final String EXTRA_NETWORK_SUGGESTION = "android.net.wifi.extra.NETWORK_SUGGESTION";
	public static final String EXTRA_NEW_RSSI = "newRssi";
	public static final String EXTRA_NEW_STATE = "newState";
	public static final String EXTRA_PREVIOUS_WIFI_STATE = "previous_wifi_state";
	public static final String EXTRA_RESULTS_UPDATED = "resultsUpdated";
	public static final String EXTRA_SCAN_AVAILABLE = "android.net.wifi.extra.SCAN_AVAILABLE";
	public static final String EXTRA_SUPPLICANT_CONNECTED = "connected";
	public static final String EXTRA_SUPPLICANT_ERROR = "supplicantError";
	public static final String EXTRA_WIFI_INFO = "wifiInfo";
	public static final String EXTRA_WIFI_STATE = "wifi_state";
	public static final int FLAG_SEND_DHCP_HOSTNAME_RESTRICTION_OPEN = 1;
	public static final int FLAG_SEND_DHCP_HOSTNAME_RESTRICTION_SECURE = 2;
	public static final String NETWORK_IDS_CHANGED_ACTION = "android.net.wifi.NETWORK_IDS_CHANGED";
	public static final String NETWORK_STATE_CHANGED_ACTION = "android.net.wifi.STATE_CHANGE";
	public static final int ROAMING_MODE_AGGRESSIVE = 2;
	public static final int ROAMING_MODE_NONE = 0;
	public static final int ROAMING_MODE_NORMAL = 1;
	public static final String RSSI_CHANGED_ACTION = "android.net.wifi.RSSI_CHANGED";
	public static final String SCAN_RESULTS_AVAILABLE_ACTION = "android.net.wifi.SCAN_RESULTS";
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_ASSOCIATION = 1;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_AUTHENTICATION = 2;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_IP_PROVISIONING = 3;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_NOT_FOUND = 4;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_NO_RESPONSE = 5;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_UNKNOWN = 0;
	public static final int STATUS_LOCAL_ONLY_CONNECTION_FAILURE_USER_REJECT = 6;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_ADD_DUPLICATE = 3;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_ADD_EXCEEDS_MAX_PER_APP = 4;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_ADD_INVALID = 7;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_ADD_NOT_ALLOWED = 6;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_APP_DISALLOWED = 2;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_INTERNAL = 1;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_REMOVE_INVALID = 5;
	public static final int STATUS_NETWORK_SUGGESTIONS_ERROR_RESTRICTED_BY_ADMIN = 8;
	public static final int STATUS_NETWORK_SUGGESTIONS_SUCCESS = 0;
	public static final int STATUS_SUGGESTION_APPROVAL_APPROVED_BY_CARRIER_PRIVILEGE = 4;
	public static final int STATUS_SUGGESTION_APPROVAL_APPROVED_BY_USER = 2;
	public static final int STATUS_SUGGESTION_APPROVAL_PENDING = 1;
	public static final int STATUS_SUGGESTION_APPROVAL_REJECTED_BY_USER = 3;
	public static final int STATUS_SUGGESTION_APPROVAL_UNKNOWN = 0;
	public static final int STATUS_SUGGESTION_CONNECTION_FAILURE_ASSOCIATION = 1;
	public static final int STATUS_SUGGESTION_CONNECTION_FAILURE_AUTHENTICATION = 2;
	public static final int STATUS_SUGGESTION_CONNECTION_FAILURE_IP_PROVISIONING = 3;
	public static final int STATUS_SUGGESTION_CONNECTION_FAILURE_UNKNOWN = 0;
	public static final String SUPPLICANT_CONNECTION_CHANGE_ACTION = "android.net.wifi.supplicant.CONNECTION_CHANGE";
	public static final String SUPPLICANT_STATE_CHANGED_ACTION = "android.net.wifi.supplicant.STATE_CHANGE";
	public static final int WIFI_INTERFACE_TYPE_AP = 1;
	public static final int WIFI_INTERFACE_TYPE_AWARE = 2;
	public static final int WIFI_INTERFACE_TYPE_DIRECT = 3;
	public static final int WIFI_INTERFACE_TYPE_STA = 0;
	public static final int WIFI_MODE_FULL = 1;
	public static final int WIFI_MODE_FULL_HIGH_PERF = 3;
	public static final int WIFI_MODE_FULL_LOW_LATENCY = 4;
	public static final int WIFI_MODE_SCAN_ONLY = 2;
	public static final int WIFI_MULTI_INTERNET_MODE_DBS_AP = 1;
	public static final int WIFI_MULTI_INTERNET_MODE_DISABLED = 0;
	public static final int WIFI_MULTI_INTERNET_MODE_MULTI_AP = 2;
	public static final String WIFI_STATE_CHANGED_ACTION = "android.net.wifi.WIFI_STATE_CHANGED";
	public static final int WPS_AUTH_FAILURE = 6;
	public static final int WPS_OVERLAP_ERROR = 3;
	public static final int WPS_TIMED_OUT = 7;
	public static final int WPS_TKIP_ONLY_PROHIBITED = 5;
	public static final int WPS_WEP_PROHIBITED = 4;

	/* AOSP WifiManager.WifiLock: the reference counting of acquire()/release(); there is no Wi-Fi power saving
	 * on the desktop for the lock to hold off */
	public class WifiLock {
		private int mRefCount;
		private boolean mRefCounted = true;
		private boolean mHeld;
		private WorkSource mWorkSource;

		public void setReferenceCounted(boolean refCounted) {
			mRefCounted = refCounted;
		}

		public void acquire() {
			synchronized (this) {
				if (mRefCounted ? (++mRefCount == 1) : (!mHeld))
					mHeld = true;
			}
		}

		public void release() {
			synchronized (this) {
				if (mRefCounted ? (--mRefCount == 0) : (mHeld))
					mHeld = false;
				if (mRefCount < 0)
					throw new RuntimeException("WifiLock under-locked");
			}
		}

		public boolean isHeld() {
			synchronized (this) {
				return mHeld;
			}
		}

		public synchronized void setWorkSource(WorkSource ws) {
			mWorkSource = ws == null || ws.isEmpty() ? null : ws.withoutNames();
		}
	}

	/* AOSP WifiManager.MulticastLock: the same reference counting as WifiLock; ATL does not filter multicast */
	public class MulticastLock {
		private int mRefCount;
		private boolean mRefCounted = true;
		private boolean mHeld;

		public void setReferenceCounted(boolean refCounted) {
			mRefCounted = refCounted;
		}

		public void acquire() {
			synchronized (this) {
				if (mRefCounted ? (++mRefCount == 1) : (!mHeld))
					mHeld = true;
			}
		}

		public void release() {
			synchronized (this) {
				if (mRefCounted ? (--mRefCount == 0) : (mHeld))
					mHeld = false;
				if (mRefCount < 0)
					throw new RuntimeException("MulticastLock under-locked");
			}
		}

		public boolean isHeld() {
			synchronized (this) {
				return mHeld;
			}
		}
	}

	/* AOSP WifiManager.AddNetworkResult */
	public static final class AddNetworkResult implements Parcelable {
		public static final int STATUS_SUCCESS = 0;
		public static final int STATUS_FAILURE_UNKNOWN = 1;
		public static final int STATUS_NO_PERMISSION = 2;
		public static final int STATUS_ADD_PASSPOINT_FAILURE = 3;
		public static final int STATUS_ADD_WIFI_CONFIG_FAILURE = 4;
		public static final int STATUS_INVALID_CONFIGURATION = 5;
		public static final int STATUS_NO_PERMISSION_MODIFY_CONFIG = 6;
		public static final int STATUS_NO_PERMISSION_MODIFY_PROXY_SETTING = 7;
		public static final int STATUS_NO_PERMISSION_MODIFY_MAC_RANDOMIZATION = 8;
		public static final int STATUS_FAILURE_UPDATE_NETWORK_KEYS = 9;
		public static final int STATUS_INVALID_CONFIGURATION_ENTERPRISE = 10;

		public final int statusCode;
		public final int networkId;

		public AddNetworkResult(int statusCode, int networkId) {
			this.statusCode = statusCode;
			this.networkId = networkId;
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(statusCode);
			dest.writeInt(networkId);
		}

		public static final Creator<AddNetworkResult> CREATOR = new Creator<AddNetworkResult>() {
			public AddNetworkResult createFromParcel(Parcel in) {
				return new AddNetworkResult(in.readInt(), in.readInt());
			}

			public AddNetworkResult[] newArray(int size) {
				return new AddNetworkResult[size];
			}
		};
	}

	/* AOSP WifiManager.InterfaceCreationImpact */
	public static class InterfaceCreationImpact {
		private final int mInterfaceType;
		private final Set<String> mPackages;

		public InterfaceCreationImpact(int interfaceType, Set<String> packages) {
			mInterfaceType = interfaceType;
			mPackages = packages;
		}

		public int getInterfaceType() {
			return mInterfaceType;
		}

		public Set<String> getPackages() {
			return mPackages;
		}

		@Override
		public int hashCode() {
			return Objects.hash(mInterfaceType, mPackages);
		}

		@Override
		public boolean equals(Object that) {
			if (this == that)
				return true;
			if (!(that instanceof InterfaceCreationImpact))
				return false;
			InterfaceCreationImpact other = (InterfaceCreationImpact) that;
			return this.mInterfaceType == other.mInterfaceType && Objects.equals(this.mPackages, other.mPackages);
		}
	}

	/* AOSP WifiManager.LocalOnlyConnectionFailureListener */
	public static interface LocalOnlyConnectionFailureListener {
		void onConnectionFailed(WifiNetworkSpecifier specifier, int failureReason);
	}

	/* AOSP WifiManager.SuggestionConnectionStatusListener */
	public static interface SuggestionConnectionStatusListener {
		void onConnectionStatus(WifiNetworkSuggestion wifiNetworkSuggestion, int failureReason);
	}

	/* AOSP WifiManager.SuggestionUserApprovalStatusListener */
	public static interface SuggestionUserApprovalStatusListener {
		void onUserApprovalStatusChange(int status);
	}

	/* AOSP WifiManager.WifiStateChangedListener */
	public static interface WifiStateChangedListener {
		void onWifiStateChanged();
	}

	/* AOSP WifiManager.ScanResultsCallback (the binder proxy of AOSP is left out: WifiServiceImpl runs in the app's
	 * process and calls onScanResultsAvailable() on the callback's executor) */
	public abstract static class ScanResultsCallback {
		public ScanResultsCallback() {}

		public abstract void onScanResultsAvailable();
	}

	/* AOSP WifiManager.SubsystemRestartTrackingCallback (binder proxy left out: the subsystem never restarts) */
	public abstract static class SubsystemRestartTrackingCallback {
		public SubsystemRestartTrackingCallback() {}

		public abstract void onSubsystemRestarting();

		public abstract void onSubsystemRestarted();
	}

	/* AOSP WifiManager.WpsCallback */
	@Deprecated
	public abstract static class WpsCallback {
		@Deprecated
		public WpsCallback() {}

		@Deprecated
		public abstract void onStarted(String pin);

		@Deprecated
		public abstract void onSucceeded();

		@Deprecated
		public abstract void onFailed(int reason);
	}

	/* AOSP WifiManager.LocalOnlyHotspotCallback; REQUEST_REGISTERED is the hidden constant of AOSP */
	public static class LocalOnlyHotspotCallback {
		public static final int REQUEST_REGISTERED = 0;
		public static final int ERROR_NO_CHANNEL = 1;
		public static final int ERROR_GENERIC = 2;
		public static final int ERROR_INCOMPATIBLE_MODE = 3;
		public static final int ERROR_TETHERING_DISALLOWED = 4;

		public LocalOnlyHotspotCallback() {}

		public void onStarted(LocalOnlyHotspotReservation reservation) {}

		public void onStopped() {}

		public void onFailed(int reason) {}
	}

	/* AOSP WifiManager.LocalOnlyHotspotReservation: close() ends the request (stopLocalOnlyHotspot(), nothing to
	 * stop here) */
	public class LocalOnlyHotspotReservation implements AutoCloseable {
		private final SoftApConfiguration mSoftApConfig;
		private final WifiConfiguration mWifiConfig;
		private boolean mClosed = false;

		public LocalOnlyHotspotReservation(SoftApConfiguration config) {
			mSoftApConfig = config;
			mWifiConfig = config.toWifiConfiguration();
		}

		@Deprecated
		public WifiConfiguration getWifiConfiguration() {
			return mWifiConfig;
		}

		public SoftApConfiguration getSoftApConfiguration() {
			return mSoftApConfig;
		}

		@Override
		public void close() {
			mClosed = true;
		}
	}

	public MulticastLock createMulticastLock(String tag) {
		return new MulticastLock();
	}

	public WifiLock createWifiLock(int lockType, String tag) {
		return new WifiLock();
	}

	public WifiLock createWifiLock(String tag) {
		return new WifiLock();
	}

	@Deprecated
	public WifiInfo getConnectionInfo() {
		return mService.getConnectionInfo(mContext);
	}

	/* Both backends expose an address. Diamond also supplies the interface prefix
	 * and the route installed for wlan0 without disclosing another interface's lease. */
	@Deprecated
	public DhcpInfo getDhcpInfo() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return NetworkManagerWifi.getDhcpInfo();
	}

	public int getWifiState() {
		return mService.getWifiEnabledState(mContext);
	}

	public boolean isWifiEnabled() {
		return getWifiState() == WIFI_STATE_ENABLED;
	}

	@Deprecated
	public boolean setWifiEnabled(boolean enabled) {
		return mService.setWifiEnabled(mContext, enabled);
	}

	/* AOSP startScan() -> startScan(null) */
	@Deprecated
	public boolean startScan() {
		return startScan(null);
	}

	/* @SystemApi; the work source only attributes the scan for battery statistics */
	@Deprecated
	public boolean startScan(WorkSource workSource) {
		return mService.startScan(mContext);
	}

	public List<ScanResult> getScanResults() {
		List<ScanResult> results = mService.getScanResults(mContext);
		if (results == null)
			return Collections.emptyList();
		return results;
	}

	public boolean is5GHzBandSupported() {
		return mService.isBandSupported(com.android.server.wifi.NetworkManagerWifi.NM_WIFI_DEVICE_CAP_FREQ_5GHZ);
	}

	public boolean is6GHzBandSupported() {
		return mService.isBandSupported(com.android.server.wifi.NetworkManagerWifi.NM_WIFI_DEVICE_CAP_FREQ_6GHZ);
	}

	public boolean isScanThrottleEnabled() {
		return mService.isScanThrottleEnabled();
	}

	/* hidden constants of AOSP WifiManager.java */
	public static final int NETWORK_SUGGESTIONS_MAX_PER_APP_LOW_RAM = 256;
	public static final int NETWORK_SUGGESTIONS_MAX_PER_APP_HIGH_RAM = 1024;

	private static final int MAX_RSSI = -55;

	private static final int MIN_RSSI = -100;

	/* AOSP WifiManager.calculateSignalLevel(int, int): MIN_RSSI is the private WifiManager.MIN_RSSI = -100 there
	 * (not WifiInfo.MIN_RSSI) */
	@Deprecated
	public static int calculateSignalLevel(int rssi, int numLevels) {
		if (rssi <= MIN_RSSI) {
			return 0;
		} else if (rssi >= MAX_RSSI) {
			return numLevels - 1;
		} else {
			float inputRange = (MAX_RSSI - MIN_RSSI);
			float outputRange = (numLevels - 1);
			return (int) ((float) (rssi - MIN_RSSI) * outputRange / inputRange);
		}
	}

	/* AOSP WifiManager.calculateSignalLevel(int) -> WifiServiceImpl -> RssiUtil.calculateSignalLevel(): level =
	 * number of config_wifiRssiLevelThresholds above the rssi. The thresholds -88, -77, -66, -55 are the AOSP
	 * default of that overlay (the resource file is not in the source tree here: from memory, not verified) */
	private static final int[] RSSI_LEVEL_THRESHOLDS = { -88, -77, -66, -55 };

	public int calculateSignalLevel(int rssi) {
		for (int level = 0; level < RSSI_LEVEL_THRESHOLDS.length; level++) {
			if (rssi < RSSI_LEVEL_THRESHOLDS[level]) {
				return level;
			}
		}
		return RSSI_LEVEL_THRESHOLDS.length;
	}

	/* AOSP WifiManager.getMaxSignalLevel(): calculateSignalLevel(Integer.MAX_VALUE) */
	public int getMaxSignalLevel() {
		return calculateSignalLevel(Integer.MAX_VALUE);
	}

	/* AOSP WifiManager.compareSignalLevel(int, int) */
	public static int compareSignalLevel(int rssiA, int rssiB) {
		return rssiA - rssiB;
	}

	/* no Wi-Fi network control from inside the sandbox: the request is not carried out */
	@Deprecated
	public boolean enableNetwork(int netId, boolean attemptConnect) {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	@Deprecated
	public boolean disconnect() {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	@Deprecated
	public boolean reconnect() {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	/* AOSP WifiServiceImpl.addOrUpdateNetwork(): -1 for apps targeting Android 10 or later without privileges
	 * (and, in WifiManager.addNetwork(), for a null config) */
	@Deprecated
	public int addNetwork(WifiConfiguration config) {
		if (config == null)
			return -1;
		config.networkId = WifiConfiguration.INVALID_NETWORK_ID;
		WifiServiceImpl.enforceChangePermission(mContext);
		return -1;
	}

	/* AOSP WifiServiceImpl.removeNetwork(): false for apps targeting Android 10 or later without privileges */
	@Deprecated
	public boolean removeNetwork(int netId) {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	/* AOSP WifiManager.saveConfiguration(): always false */
	@Deprecated
	public boolean saveConfiguration() {
		return false;
	}

	/* AOSP: needs FEATURE_WIFI_DIRECT, which a device without Wi-Fi hardware does not declare */
	public boolean isP2pSupported() {
		return mContext.getPackageManager().hasSystemFeature(android.content.pm.PackageManager.FEATURE_WIFI_DIRECT);
	}

	/* Only report driver-advertised capabilities or capabilities established by
	 * the current link. Seeing another AP use a mode says nothing about our radio. */

	public boolean is24GHzBandSupported() {
		return mService.isBandSupported(com.android.server.wifi.NetworkManagerWifi.NM_WIFI_DEVICE_CAP_FREQ_2GHZ);
	}

	public boolean is60GHzBandSupported() {
		return ScanResult.is60GHz(NetworkManagerWifi.getActiveFrequency());
	}

	public boolean isAggressiveRoamingModeSupported() {
		return false;
	}

	public boolean isBridgedApConcurrencySupported() {
		return false;
	}

	public boolean isD2dSupportedWhenInfraStaDisabled() {
		return false;
	}

	public boolean isDecoratedIdentitySupported() {
		return false;
	}

	@Deprecated
	public boolean isDeviceToApRttSupported() {
		// The public RTT feature is the replacement for this deprecated capability query.
		return mContext.getPackageManager().hasSystemFeature("android.hardware.wifi.rtt");
	}

	public boolean isDualBandSimultaneousSupported() {
		return false;
	}

	public boolean isEasyConnectDppAkmSupported() {
		return activeSecurityType() == WifiInfo.SECURITY_TYPE_DPP;
	}

	public boolean isEasyConnectEnrolleeResponderModeSupported() {
		return false;
	}

	public boolean isEasyConnectSupported() {
		return false;
	}

	public boolean isEnhancedOpenSupported() {
		return activeSecurityType() == WifiInfo.SECURITY_TYPE_OWE;
	}

	public boolean isEnhancedPowerReportingSupported() {
		return false;
	}

	public boolean isMakeBeforeBreakWifiSwitchingSupported() {
		return false;
	}

	public boolean isPasspointTermsAndConditionsSupported() {
		return false;
	}

	public boolean isPreferredNetworkOffloadSupported() {
		return false;
	}

	public boolean isStaApConcurrencySupported() {
		return false;
	}

	public boolean isStaBridgedApConcurrencySupported() {
		return false;
	}

	public boolean isStaConcurrencyForLocalOnlyConnectionsSupported() {
		return false;
	}

	public boolean isStaConcurrencyForMultiInternetSupported() {
		return false;
	}

	public boolean isTdlsSupported() {
		return false;
	}

	public boolean isTidToLinkMappingNegotiationSupported() {
		return false;
	}

	public boolean isTlsMinimumVersionSupported() {
		return false;
	}

	public boolean isTlsV13Supported() {
		return false;
	}

	public boolean isTrustOnFirstUseSupported() {
		return false;
	}

	public boolean isWapiSupported() {
		int security = activeSecurityType();
		return security == WifiInfo.SECURITY_TYPE_WAPI_PSK || security == WifiInfo.SECURITY_TYPE_WAPI_CERT;
	}

	public boolean isWepSupported() {
		int caps = NetworkManagerWifi.getDevice()[NetworkManagerWifi.DEVICE_CAPABILITIES];
		return (caps & (NetworkManagerWifi.NM_WIFI_DEVICE_CAP_CIPHER_WEP40
				| NetworkManagerWifi.NM_WIFI_DEVICE_CAP_CIPHER_WEP104)) != 0;
	}

	public boolean isWifiDisplayR2Supported() {
		return false;
	}

	public boolean isWifiStandardSupported(int standard) {
		if (standard == ScanResult.WIFI_STANDARD_UNKNOWN)
			return false;
		return NetworkManagerWifi.getActiveStandard() == standard;
	}

	public boolean isWpa3SaeH2eSupported() {
		return false;
	}

	/* AOSP WifiManager.isWpa3SaePublicKeySupported(): returns false on every device */
	public boolean isWpa3SaePublicKeySupported() {
		return false;
	}

	public boolean isWpa3SaeSupported() {
		return activeSecurityType() == WifiInfo.SECURITY_TYPE_SAE;
	}

	public boolean isWpa3SuiteBSupported() {
		return activeSecurityType() == WifiInfo.SECURITY_TYPE_EAP_WPA3_ENTERPRISE_192_BIT;
	}

	private static int activeSecurityType() {
		return NetworkManagerWifi.getActiveSecurityType();
	}

	public boolean isWpaPersonalSupported() {
		int caps = NetworkManagerWifi.getDevice()[NetworkManagerWifi.DEVICE_CAPABILITIES];
		return (caps & NetworkManagerWifi.NM_WIFI_DEVICE_CAP_WPA) != 0;
	}

	/* AOSP WifiServiceImpl: settings of the Wi-Fi service. No scan-only mode: NetworkManager does not scan with the
	 * radio off; the others are features ATL's Wi-Fi does not have */
	@Deprecated
	public boolean isScanAlwaysAvailable() {
		return false;
	}

	public boolean isAutoWakeupEnabled() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return false;
	}

	public boolean isWifiPasspointEnabled() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return false;
	}

	/* AOSP WifiCarrierInfoManager.isCarrierNetworkOffloadEnabled(): no carrier subscription, no offload */
	public boolean isCarrierNetworkOffloadEnabled(int subscriptionId, boolean merged) {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return false;
	}

	/* AOSP WifiServiceImpl.getStaConcurrencyForMultiInternetMode(): multi-internet is a STA feature */
	public int getStaConcurrencyForMultiInternetMode() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return WIFI_MULTI_INTERNET_MODE_DISABLED;
	}

	/* AOSP WifiManager.pingSupplicant(): isWifiEnabled() */
	@Deprecated
	public boolean pingSupplicant() {
		return isWifiEnabled();
	}

	/* AOSP WifiServiceImpl.reassociate() / disableNetwork(): false for apps targeting Android 10 or later without
	 * privileges (as removeNetwork() above) */
	@Deprecated
	public boolean reassociate() {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	@Deprecated
	public boolean disableNetwork(int netId) {
		WifiServiceImpl.enforceChangePermission(mContext);
		return false;
	}

	/* AOSP WifiManager.updateNetwork(): -1 for null or networkId < 0, otherwise addOrUpdateNetwork(), which is -1
	 * for apps targeting Android 10 or later without privileges (see addNetwork()) */
	@Deprecated
	public int updateNetwork(WifiConfiguration config) {
		if (config == null || config.networkId < 0)
			return -1;
		WifiServiceImpl.enforceChangePermission(mContext);
		return -1;
	}

	/* AOSP WifiManager.addNetworkPrivileged(): null is an IllegalArgumentException; WifiServiceImpl
	 * .addOrUpdateNetworkPrivileged() throws SecurityException unless the caller is DO, PO, system or privileged */
	public AddNetworkResult addNetworkPrivileged(WifiConfiguration config) {
		if (config == null)
			throw new IllegalArgumentException("config cannot be null");
		throw new SecurityException("Caller is not a device owner, profile owner, system app, or privileged app");
	}

	/* AOSP WifiServiceImpl.getConfiguredNetworks(): empty list for apps targeting Android 10 or later without
	 * privileges */
	@Deprecated
	public List<WifiConfiguration> getConfiguredNetworks() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return Collections.emptyList();
	}

	/* AOSP WifiServiceImpl.getConfiguredNetworks(callerNetworksOnly = true): only DO, PO, carrier or privileged apps */
	public List<WifiConfiguration> getCallerConfiguredNetworks() {
		throw new SecurityException("Not a DO, PO, carrier or privileged app");
	}

	/* AOSP WifiServiceImpl.removeNonCallerConfiguredNetworks(): only for the DO/PO of an organization owned device */
	public boolean removeNonCallerConfiguredNetworks() {
		throw new SecurityException("Caller is not device owner or profile owner of an organization owned device");
	}

	/* Network suggestions: AOSP WifiServiceImpl.addNetworkSuggestions()/removeNetworkSuggestions() answer
	 * STATUS_NETWORK_SUGGESTIONS_ERROR_APP_DISALLOWED when the app may not change Wi-Fi state; without any Wi-Fi
	 * the request is not carried out in the same way. (AOSP has no "service not there" case here: not unambiguous.) */
	public int addNetworkSuggestions(List<WifiNetworkSuggestion> networkSuggestions) {
		Objects.requireNonNull(networkSuggestions);
		WifiServiceImpl.enforceChangePermission(mContext);
		return STATUS_NETWORK_SUGGESTIONS_ERROR_APP_DISALLOWED;
	}

	public int removeNetworkSuggestions(List<WifiNetworkSuggestion> networkSuggestions) {
		return removeNetworkSuggestions(networkSuggestions, ACTION_REMOVE_SUGGESTION_DISCONNECT);
	}

	public int removeNetworkSuggestions(List<WifiNetworkSuggestion> networkSuggestions, int action) {
		Objects.requireNonNull(networkSuggestions);
		WifiServiceImpl.enforceChangePermission(mContext);
		if (action != ACTION_REMOVE_SUGGESTION_DISCONNECT && action != ACTION_REMOVE_SUGGESTION_LINGER)
			throw new IllegalArgumentException("Invalid network suggestion removal action " + action);
		return STATUS_NETWORK_SUGGESTIONS_ERROR_APP_DISALLOWED;
	}

	/* AOSP WifiNetworkSuggestionsManager.get(): the suggestions of the calling app, none were added */
	public List<WifiNetworkSuggestion> getNetworkSuggestions() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return Collections.emptyList();
	}

	public int getMaxNumberOfNetworkSuggestionsPerApp() {
		android.app.ActivityManager activity = mContext.getSystemService(android.app.ActivityManager.class);
		return getMaxNumberOfNetworkSuggestionsPerApp(activity != null && activity.isLowRamDevice());
	}

	/* AOSP WifiManager.getMaxNumberOfNetworkSuggestionsPerApp(boolean) */
	public static int getMaxNumberOfNetworkSuggestionsPerApp(boolean isLowRamDevice) {
		return isLowRamDevice ? NETWORK_SUGGESTIONS_MAX_PER_APP_LOW_RAM : NETWORK_SUGGESTIONS_MAX_PER_APP_HIGH_RAM;
	}

	/* AOSP WifiServiceImpl.getMaxNumberOfChannelsPerRequest(): overlay config_wifiNetworkSpecifierMaxPreferredChannels,
	 * AOSP default 5 (the resource file is not in the source tree here: from memory, not verified) */
	public int getMaxNumberOfChannelsPerNetworkSpecifierRequest() {
		return 5;
	}

	/* Passpoint. AOSP WifiManager.addOrUpdatePasspointConfiguration()/removePasspointConfiguration() throw
	 * IllegalArgumentException when the service returns false (not allowed for apps targeting Android 11 or later
	 * without privileges; no such profile to remove); WifiServiceImpl.getPasspointConfigurations() is the list of
	 * the profiles the app may see (none); flushPasspointAnqpCache() needs DO/PO or NETWORK_SETTINGS and the like */
	public void addOrUpdatePasspointConfiguration(PasspointConfiguration config) {
		throw new IllegalArgumentException();
	}

	@Deprecated
	public void removePasspointConfiguration(String fqdn) {
		throw new IllegalArgumentException();
	}

	@Deprecated
	public List<PasspointConfiguration> getPasspointConfigurations() {
		WifiServiceImpl.enforceAccessPermission(mContext);
		return Collections.emptyList();
	}

	public void flushPasspointAnqpCache() {
		throw new SecurityException("Caller is not a device or profile owner and holds none of NETWORK_SETTINGS, "
				+ "NETWORK_MANAGED_PROVISIONING, NETWORK_CARRIER_PROVISIONING");
	}

	/* WPS: AOSP WifiManager.startWps()/cancelWps() report ActionListener.FAILURE_INTERNAL_ERROR (= 0), WPS is gone */
	@Deprecated
	public void startWps(WpsInfo config, WpsCallback listener) {
		if (listener != null)
			listener.onFailed(0);
	}

	@Deprecated
	public void cancelWps(WpsCallback listener) {
		if (listener != null)
			listener.onFailed(0);
	}

	/* Listener registration. AOSP checks the arguments (exception types as there) and hands the listener to the Wi-Fi
	 * service, which never reports anything without Wi-Fi: nothing to remember here, nothing to call */
	public void addLocalOnlyConnectionFailureListener(Executor executor, LocalOnlyConnectionFailureListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Listener cannot be null");
		if (executor == null)
			throw new IllegalArgumentException("Executor cannot be null");
	}

	public void removeLocalOnlyConnectionFailureListener(LocalOnlyConnectionFailureListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Listener cannot be null");
	}

	public void addSuggestionConnectionStatusListener(Executor executor, SuggestionConnectionStatusListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Listener cannot be null");
		if (executor == null)
			throw new IllegalArgumentException("Executor cannot be null");
	}

	public void removeSuggestionConnectionStatusListener(SuggestionConnectionStatusListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Listener cannot be null");
	}

	/* AOSP throws NullPointerException here, not IllegalArgumentException */
	public void addSuggestionUserApprovalStatusListener(Executor executor,
			SuggestionUserApprovalStatusListener listener) {
		if (listener == null)
			throw new NullPointerException("Listener cannot be null");
		if (executor == null)
			throw new NullPointerException("Executor cannot be null");
	}

	public void removeSuggestionUserApprovalStatusListener(SuggestionUserApprovalStatusListener listener) {
		if (listener == null)
			throw new IllegalArgumentException("Listener cannot be null");
	}

	public void addWifiStateChangedListener(Executor executor, WifiStateChangedListener listener) {
		Objects.requireNonNull(executor);
		Objects.requireNonNull(listener);
		mService.addWifiStateChangedListener(mContext, executor, listener);
	}

	public void removeWifiStateChangedListener(WifiStateChangedListener listener) {
		Objects.requireNonNull(listener);
		mService.removeWifiStateChangedListener(mContext, listener);
	}

	public void registerScanResultsCallback(Executor executor, ScanResultsCallback callback) {
		if (executor == null)
			throw new IllegalArgumentException("executor cannot be null");
		if (callback == null)
			throw new IllegalArgumentException("callback cannot be null");
		mService.registerScanResultsCallback(mContext, executor, callback);
	}

	public void unregisterScanResultsCallback(ScanResultsCallback callback) {
		if (callback == null)
			throw new IllegalArgumentException("callback cannot be null");
		mService.unregisterScanResultsCallback(mContext, callback);
	}

	public void registerSubsystemRestartTrackingCallback(Executor executor, SubsystemRestartTrackingCallback callback) {
		if (executor == null)
			throw new IllegalArgumentException("executor must not be null");
		if (callback == null)
			throw new IllegalArgumentException("callback must not be null");
	}

	public void unregisterSubsystemRestartTrackingCallback(SubsystemRestartTrackingCallback callback) {
		if (callback == null)
			throw new IllegalArgumentException("callback must not be null");
	}

	/* TDLS. AOSP WifiServiceImpl.enableTdls*(): IllegalArgumentException (NullPointerException in the callback
	 * variants) for a missing address, otherwise the request goes to the primary STA, which does not exist: the
	 * callback variants report false, the others do nothing. WifiManager.setTdlsEnabled(InetAddress, boolean)
	 * dereferences the address itself (NullPointerException) */
	public void setTdlsEnabled(InetAddress remoteIPAddress, boolean enable) {
		remoteIPAddress.getHostAddress();
	}

	public void setTdlsEnabled(InetAddress remoteIPAddress, boolean enable, Executor executor,
			Consumer<Boolean> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		Objects.requireNonNull(remoteIPAddress, "remote IP address cannot be null");
		executor.execute(() -> resultsCallback.accept(false));
	}

	public void setTdlsEnabledWithMacAddress(String remoteMacAddress, boolean enable) {
		if (remoteMacAddress == null)
			throw new IllegalArgumentException("remoteMacAddress cannot be null");
	}

	public void setTdlsEnabledWithMacAddress(String remoteMacAddress, boolean enable, Executor executor,
			Consumer<Boolean> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		Objects.requireNonNull(remoteMacAddress, "remote Mac address cannot be null");
		executor.execute(() -> resultsCallback.accept(false));
	}

	/* AOSP ClientModeImpl.isTdlsOperationCurrentlyAvailable(): needs the TDLS feature and a connection */
	public void isTdlsOperationCurrentlyAvailable(Executor executor, Consumer<Boolean> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		executor.execute(() -> resultsCallback.accept(false));
	}

	/* AOSP WifiVendorHal.getMaxSupportedConcurrentTdlsSessions(): -1 "if error or not available" */
	public void getMaxSupportedConcurrentTdlsSessions(Executor executor, Consumer<Integer> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		executor.execute(() -> resultsCallback.accept(-1));
	}

	/* AOSP ClientModeImpl.getNumberOfEnabledTdlsSessions(): the number of enabled peers */
	public void getNumberOfEnabledTdlsSessions(Executor executor, Consumer<Integer> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		executor.execute(() -> resultsCallback.accept(0));
	}

	/* AOSP WifiServiceImpl.allowAutojoinGlobal()/queryAutojoinGlobal(): SecurityException unless NETWORK_SETTINGS,
	 * MANAGE_WIFI_NETWORK_SELECTION or device admin */
	public void allowAutojoinGlobal(boolean allowAutojoin) {
		throw new SecurityException("Uid is not allowed to set wifi global autojoin");
	}

	public void queryAutojoinGlobal(Executor executor, Consumer<Boolean> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		throw new SecurityException("Uid is not allowed to get wifi global autojoin");
	}

	/* AOSP WifiServiceImpl.disallowCurrentSuggestedNetwork(): returns when Wi-Fi is not enabled */
	public void disallowCurrentSuggestedNetwork(BlockingOption blockingOption) {
		Objects.requireNonNull(blockingOption, "blockingOption cannot be null");
	}

	/* AOSP WifiManager.validateSoftApConfiguration() asks WifiApConfigStore.validateApWifiConfiguration(), which
	 * checks the config against the soft-AP capability of the chip; without a chip no config is usable. (Not
	 * unambiguous in AOSP: there is no "service not there" case.) */
	public boolean validateSoftApConfiguration(SoftApConfiguration config) {
		if (config == null)
			throw new IllegalArgumentException("WifiManager: config can not be null");
		return false;
	}

	/* Android's channel queries accept only whole bands including DFS when
	 * 5 GHz is requested. Neither backend provides the regulatory table.
	 * An observed frequency cannot establish permission to transmit. */
	private void checkChannelQuery(int band) {
		WifiServiceImpl.enforceNearbyPermission(mContext);
		switch (band) {
		case WifiScanner.WIFI_BAND_UNSPECIFIED:
		case WifiScanner.WIFI_BAND_24_GHZ:
		case WifiScanner.WIFI_BAND_5_GHZ_WITH_DFS:
		case WifiScanner.WIFI_BAND_BOTH_WITH_DFS:
		case WifiScanner.WIFI_BAND_6_GHZ:
		case WifiScanner.WIFI_BAND_24_5_WITH_DFS_6_GHZ:
		case WifiScanner.WIFI_BAND_60_GHZ:
		case WifiScanner.WIFI_BAND_24_5_WITH_DFS_6_60_GHZ:
			return;
		default:
			throw new IllegalArgumentException("band=" + band);
		}
	}

	public List<WifiAvailableChannel> getAllowedChannels(int band, int mode) {
		checkChannelQuery(band);
		throw new UnsupportedOperationException();
	}

	public List<WifiAvailableChannel> getUsableChannels(int band, int mode) {
		checkChannelQuery(band);
		throw new UnsupportedOperationException();
	}

	public void getChannelData(Executor executor, Consumer<List<android.os.Bundle>> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		WifiServiceImpl.enforceNearbyPermission(mContext);
		List<android.os.Bundle> channelData = channelData(NetworkManagerWifi.getScanResults());
		executor.execute(() -> resultsCallback.accept(channelData));
	}

	static List<android.os.Bundle> channelData(List<ScanResult> results) {
		java.util.Map<Integer, Integer> counts = new java.util.TreeMap<>();
		for (ScanResult result : results)
			if (result.frequency > 0)
				counts.merge(result.frequency, 1, Integer::sum);
		List<android.os.Bundle> channels = new java.util.ArrayList<>(counts.size());
		counts.forEach((frequency, count) -> {
			android.os.Bundle channel = new android.os.Bundle();
			channel.putInt(CHANNEL_DATA_KEY_FREQUENCY_MHZ, frequency);
			channel.putInt(CHANNEL_DATA_KEY_NUM_AP, count);
			channels.add(channel);
		});
		return channels;
	}

	/* Roaming mode per SSID. AOSP WifiManager checks the mode range and null arguments (IllegalArgumentException,
	 * NullPointerException); WifiServiceImpl then throws UnsupportedOperationException for the aggressive mode when
	 * isAggressiveRoamingModeSupported() is false, and SecurityException unless the caller is the DO/PO of an
	 * organization owned device or holds NETWORK_SETTINGS / MANAGE_WIFI_NETWORK_SELECTION */
	public void setPerSsidRoamingMode(WifiSsid ssid, int roamingMode) {
		if (roamingMode < ROAMING_MODE_NONE || roamingMode > ROAMING_MODE_AGGRESSIVE)
			throw new IllegalArgumentException("invalid roaming mode: " + roamingMode);
		Objects.requireNonNull(ssid, "ssid cannot be null");
		if (roamingMode == ROAMING_MODE_AGGRESSIVE && !isAggressiveRoamingModeSupported())
			throw new UnsupportedOperationException("Aggressive roaming mode not supported");
		throw new SecurityException("Uid is not allowed to add roaming policies");
	}

	public void removePerSsidRoamingMode(WifiSsid ssid) {
		Objects.requireNonNull(ssid, "ssid cannot be null");
		throw new SecurityException("Uid is not allowed to remove roaming policies");
	}

	public void getPerSsidRoamingModes(Executor executor, Consumer<java.util.Map<String, Integer>> resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		throw new SecurityException("Uid is not allowed to get roaming policies");
	}

	/* DHCP hostname restriction. AOSP WifiServiceImpl: IllegalArgumentException for unknown flags, then
	 * SecurityException unless the caller is Settings/SetupWizard or the device owner */
	public void setSendDhcpHostnameRestriction(int restriction) {
		if ((restriction & ~FLAG_SEND_DHCP_HOSTNAME_RESTRICTION_OPEN & ~FLAG_SEND_DHCP_HOSTNAME_RESTRICTION_SECURE) != 0)
			throw new IllegalArgumentException("Unknown dhcp hostname restriction flags: " + restriction);
		throw new SecurityException("Uid is not allowed to query the global dhcp hostname restriction");
	}

	public void querySendDhcpHostnameRestriction(Executor executor, IntConsumer resultsCallback) {
		Objects.requireNonNull(executor, "executor cannot be null");
		Objects.requireNonNull(resultsCallback, "resultsCallback cannot be null");
		throw new SecurityException("Uid is not allowed to query the global dhcp hostname restriction");
	}

	/* AOSP WifiServiceImpl.reportCreateInterfaceImpact(): IllegalArgumentException for an invalid interface type,
	 * SecurityException for callers without MANAGE_WIFI_INTERFACES */
	public void reportCreateInterfaceImpact(int interfaceType, boolean requireNewInterface, Executor executor,
			BiConsumer<Boolean, Set<InterfaceCreationImpact>> resultCallback) {
		Objects.requireNonNull(executor, "Non-null executor required");
		Objects.requireNonNull(resultCallback, "Non-null resultCallback required");
		if (interfaceType != WIFI_INTERFACE_TYPE_STA && interfaceType != WIFI_INTERFACE_TYPE_AP
				&& interfaceType != WIFI_INTERFACE_TYPE_AWARE && interfaceType != WIFI_INTERFACE_TYPE_DIRECT)
			throw new IllegalArgumentException("Invalid interfaceType");
		throw new SecurityException("Missing MANAGE_WIFI_INTERFACES permission");
	}

	/* Local-only hotspot. AOSP WifiManager.startLocalOnlyHotspotInternal() runs the callback on the given executor
	 * (the main executor without one) and, when WifiServiceImpl.startLocalOnlyHotspot() does not register the
	 * request, calls onFailed(returnCode); the "not carried out" code of that method is ERROR_GENERIC. There is no
	 * soft AP to start here. (Not unambiguous in AOSP: there is no "service not there" case.) */
	public void startLocalOnlyHotspot(LocalOnlyHotspotCallback callback, Handler handler) {
		startLocalOnlyHotspotInternal(handler == null ? null : new HandlerExecutor(handler), callback);
	}

	public void startLocalOnlyHotspotWithConfiguration(SoftApConfiguration config, Executor executor,
			LocalOnlyHotspotCallback callback) {
		Objects.requireNonNull(config);
		Objects.requireNonNull(executor);
		Objects.requireNonNull(callback);
		startLocalOnlyHotspotInternal(executor, callback);
	}

	private void startLocalOnlyHotspotInternal(Executor executor, LocalOnlyHotspotCallback callback) {
		if (executor == null)
			executor = new HandlerExecutor(new Handler(Looper.getMainLooper()));
		if (callback == null)
			return;
		executor.execute(() -> callback.onFailed(LocalOnlyHotspotCallback.ERROR_GENERIC));
	}
}
