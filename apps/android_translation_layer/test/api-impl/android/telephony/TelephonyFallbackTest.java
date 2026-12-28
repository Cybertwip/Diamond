// SPDX-License-Identifier: GPL-3.0-only
package android.telephony;

import android.content.ContextWrapper;
import android.content.pm.PackageManager;
import android.os.Looper;
import android.os.Parcel;
import android.telephony.euicc.EuiccManager;
import junit.framework.TestCase;

/** Client-side contracts that do not require a radio, subscription, or SIM. */
public class TelephonyFallbackTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testCdmaIdentifiersAndRedaction() {
		ServiceState original = new ServiceState();
		original.setCdmaSystemAndNetworkId(525, 120);
		original.setCdmaRoamingIndicator(2);
		original.setCdmaDefaultRoamingIndicator(3);
		original.setCdmaEriIconMode(1);
		original.setCdmaEriIconIndex(8);
		ServiceState copy = original.createLocationInfoSanitizedCopy(false);
		assertEquals(original, copy);
		assertEquals(original.hashCode(), copy.hashCode());
		ServiceState redacted = copy.createLocationInfoSanitizedCopy(true);
		assertEquals(ServiceState.UNKNOWN_ID, redacted.getCdmaSystemId());
		assertEquals(ServiceState.UNKNOWN_ID, redacted.getCdmaNetworkId());
		assertFalse(original.equals(redacted));
		assertEquals(525, copy.getCdmaSystemId());
		assertEquals(120, copy.getCdmaNetworkId());
		Parcel parcel = Parcel.obtain();
		try {
			original.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			ServiceState restored = ServiceState.CREATOR.createFromParcel(parcel);
			assertEquals(0, parcel.dataAvail());
			assertEquals(original, restored);
			assertEquals(2, restored.getCdmaRoamingIndicator());
			assertEquals(3, restored.getCdmaDefaultRoamingIndicator());
			assertEquals(1, restored.getCdmaEriIconMode());
			assertEquals(8, restored.getCdmaEriIconIndex());
			restored.setStateOutOfService();
			assertEquals(ServiceState.UNKNOWN_ID, restored.getCdmaNetworkId());
			assertEquals(ServiceState.UNKNOWN_ID, restored.getCdmaSystemId());
		} finally {
			parcel.recycle();
		}
	}

	public void testRetiredCdmaApis() {
		TelephonyManager tm = TelephonyManager.getDefault();
		assertFalse(new CellSignalStrengthCdma(-80, -100, -82, -95, 3).isValid());
		assertNull(tm.getMeid());
		assertNull(tm.getMeid(0));
		assertNull(tm.getManufacturerCode());
		assertNull(tm.getManufacturerCode(0));
	}

	public void testNoSubscriptionRegistry() {
		SubscriptionManager subscriptions = new SubscriptionManager();
		assertTrue(subscriptions.getAccessibleSubscriptionInfoList().isEmpty());
		SubscriptionManager.OnOpportunisticSubscriptionsChangedListener listener =
				new SubscriptionManager.OnOpportunisticSubscriptionsChangedListener() {
			@Override public void onOpportunisticSubscriptionsChanged() {
				fail("Unexpected subscription event");
			}
		};
		subscriptions.addOnOpportunisticSubscriptionsChangedListener(Runnable::run, listener);
		subscriptions.removeOnOpportunisticSubscriptionsChangedListener(listener);
		EuiccManager euicc = new EuiccManager(new ContextWrapper(null) {
			@Override public PackageManager getPackageManager() { return null; }
		});
		assertFalse(euicc.isEnabled());
		assertFalse(euicc.createForCardId(3).isEnabled());
	}

	public void testWithoutCarrierServices() {
		TelephonyManager tm = TelephonyManager.getDefault();
		assertEquals(TelephonyManager.DATA_ACTIVITY_NONE, tm.getDataActivity());
		assertEquals(TelephonyManager.MULTISIM_NOT_SUPPORTED_BY_HARDWARE, tm.isMultiSimSupported());
		assertEquals(TelephonyManager.UNINITIALIZED_CARD_ID, tm.getCardIdForDefaultEuicc());
		assertEquals(TelephonyManager.UNKNOWN_CARRIER_ID, tm.getCarrierIdFromSimMccMnc());
		assertEquals(TelephonyManager.UNKNOWN_CARRIER_ID, tm.getSimCarrierId());
		assertEquals(TelephonyManager.UNKNOWN_CARRIER_ID, tm.getSimSpecificCarrierId());
		assertNull(tm.getSimCarrierIdName());
		assertNull(tm.getSimSpecificCarrierIdName());
		assertNull(tm.getNai());
		assertNull(tm.getMmsUserAgent());
		assertNull(tm.getMmsUAProfUrl());
		assertFalse(tm.canChangeDtmfToneLength());
		assertFalse(tm.hasCarrierPrivileges());
		assertFalse(tm.isConcurrentVoiceAndDataSupported());
		assertFalse(tm.isHearingAidCompatibilitySupported());
		assertFalse(tm.isRttSupported());
		assertFalse(tm.isTtyModeSupported());
		assertFalse(tm.isWorldPhone());
		CellLocation.requestLocationUpdate();
	}

	public void testMessagingDefaults() {
		assertSame(SmsManager.getDefault(), SmsManager.getDefault());
		assertEquals(0, new ParsedPhoneNumber("5550100", 0, true).describeContents());
		TelephonyManager tm = TelephonyManager.getDefault();
		assertNull(tm.getVoicemailRingtoneUri(null));
		assertFalse(tm.isVoicemailVibrationEnabled(null));
		tm.setVisualVoicemailSmsFilterSettings(new VisualVoicemailSmsFilterSettings.Builder().build());
		tm.setVisualVoicemailSmsFilterSettings(null);
		tm.sendVisualVoicemailSms(null, 0, null, null);
	}
}
