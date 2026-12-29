// SPDX-License-Identifier: GPL-3.0-only
package com.android.internal.telephony;

import android.app.ActivityThread;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.MessageQueue;
import android.provider.Telephony;
import android.service.persistentdata.PersistentDataBlockManager;
import android.telephony.SmsManager;
import android.telephony.SubscriptionManager;
import android.util.Xml;
import com.android.i18n.phonenumbers.ShortNumberInfo;
import com.android.i18n.phonenumbers.metadata.DefaultMetadataDependenciesProvider;
import com.android.internal.telephony.flags.Flags;
import com.android.providers.telephony.MmsSmsProvider;
import com.android.providers.telephony.TelephonyProviderContext;
import java.io.StringReader;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.NoSuchElementException;
import junit.framework.TestCase;
import org.xmlpull.v1.XmlPullParser;

public class ModemFallbackTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testMccFallback() {
		assertFalse(MccTable.isNewMccTableEnabled());
		assertEquals("us", MccTable.geoCountryCodeForMccMnc(new MccTable.MccMnc("310", "260")));
		assertEquals("", MccTable.geoCountryCodeForMccMnc(new MccTable.MccMnc("999", "01")));
	}

	public void testReleaseFlags() {
		assertTrue(Flags.redactOtpSmsApi());
		assertTrue(Flags.redactOtpSms());
		assertTrue(Flags.limitRawTableVisibility());
		assertTrue(Flags.nationalCountryCodeFormattingForLocalCalls());
		assertTrue(Flags.removeCountryCodeFromLocalSingaporeCalls());
		assertTrue(Flags.starlinkDataBugfix());
		assertFalse(Flags.workProfileApiSplit());
	}

	public void testNoPersistentDataPartition() {
		assertFalse(new PersistentDataBlockManager().isFactoryResetProtectionActive());
	}

	public void testPhoneMetadataSingletons() {
		DefaultMetadataDependenciesProvider metadata = DefaultMetadataDependenciesProvider.getInstance();
		assertSame(metadata, DefaultMetadataDependenciesProvider.getInstance());
		assertNotNull(metadata.getShortNumberMetadataSource());
		assertEquals("/com/android/i18n/phonenumbers/data/ShortNumberMetadataProto_US",
				metadata.getShortNumberMetadataFileNameProvider().getFor("US"));
		ShortNumberInfo numbers = ShortNumberInfo.getInstance();
		assertNotNull(numbers);
		assertSame(numbers, ShortNumberInfo.getInstance());
	}

	public void testProviderSchemasAndMimeType() {
		List<String> sim = Telephony.SimInfo.getAllColumns();
		assertEquals(81, sim.size());
		assertEquals(sim.size(), new HashSet<>(sim).size());
		assertEquals(Telephony.SimInfo.COLUMN_UNIQUE_KEY_SUBSCRIPTION_ID, sim.get(0));
		assertTrue(sim.contains(Telephony.SimInfo.COLUMN_ICC_ID));
		List<String> datagrams = Telephony.SatelliteDatagrams.getAllColumns();
		assertEquals(Arrays.asList("datagram_id", "datagram"), datagrams);
		for (List<String> schema : Arrays.asList(sim, datagrams)) {
			try { schema.add("unknown"); fail(); } catch (UnsupportedOperationException expected) {}
		}
		assertEquals("vnd.android-dir/mms-sms", new MmsSmsProvider().getType(
				Uri.parse("content://mms-sms/conversations")));
	}

	public void testSingleUseSmsRegistration() {
		Context app = ActivityThread.currentApplication();
		SmsController sms = new SmsController();
		int sub = ModemManagerPhone.SUB_ID;
		Intent delivery = new Intent(Telephony.Sms.Intents.SMS_DELIVER_ACTION);
		SubscriptionManager.putSubscriptionIdExtra(delivery, sub);
		Intent target = new Intent("test.atl.SMS_REQUEST").setPackage(app.getPackageName());
		int flags = PendingIntent.FLAG_MUTABLE | PendingIntent.FLAG_ONE_SHOT;
		PendingIntent callback = PendingIntent.getBroadcast(app, 18, target, flags);
		try {
			try {
				sms.createAppSpecificSmsToken(sub, "other.owner", callback);
				fail("Accepted another package");
			} catch (SecurityException expected) {}
			String first = sms.createAppSpecificSmsToken(sub, null, callback);
			assertTrue(first.matches("[A-Za-z0-9_-]{11}"));
			String second = sms.createAppSpecificSmsToken(sub, app.getPackageName(), callback);
			assertFalse(sms.handleIncomingSms(delivery, first));
			SubscriptionManager.putSubscriptionIdExtra(delivery, sub + 1);
			assertFalse(sms.handleIncomingSms(delivery, second));
			SubscriptionManager.putSubscriptionIdExtra(delivery, sub);
			assertTrue(sms.handleIncomingSms(delivery, "test " + second));
			assertNull(PendingIntent.getBroadcast(app, 18, target, flags | PendingIntent.FLAG_NO_CREATE));
			assertFalse(sms.handleIncomingSms(delivery, second));
		} finally {
			callback.cancel();
		}
	}

	public void testPackageSmsRegistration() throws Exception {
		Context app = ActivityThread.currentApplication();
		SmsController sms = new SmsController();
		int sub = ModemManagerPhone.SUB_ID;
		Intent delivery = new Intent(Telephony.Sms.Intents.SMS_DELIVER_ACTION);
		SubscriptionManager.putSubscriptionIdExtra(delivery, sub);
		delivery.putExtra("format", SmsConstants.FORMAT_3GPP);
		String action = "test.atl.PREFIX_REQUEST";
		Intent target = new Intent(action).setPackage(app.getPackageName());
		PendingIntent callback = PendingIntent.getBroadcast(app, 19, target, PendingIntent.FLAG_MUTABLE);
		List<Intent> results = new ArrayList<>();
		BroadcastReceiver receiver = new BroadcastReceiver() {
			@Override public void onReceive(Context context, Intent intent) {
				results.add(intent);
			}
		};
		Handler handler = new Handler(Looper.getMainLooper());
		Runnable timeout = () -> fail("Missing SMS callback");
		app.registerReceiver(receiver, new IntentFilter(action));
		try {
			String token = sms.createAppSpecificSmsTokenWithPackageInfo(sub, null, "App,Test", callback);
			assertNotNull(token);
			assertEquals(11, token.length());
			assertFalse(sms.handleIncomingSms(delivery, "Other " + token));
			assertTrue(sms.handleIncomingSms(delivery, "Test " + token));
			assertFalse(sms.handleIncomingSms(delivery, "App " + token));

			// An expired request must not consume or expose the incoming message.
			AppSmsManager expired = new AppSmsManager();
			assertEquals(token, expired.register(app, sub, app.getPackageName(), callback, null, true));
			assertFalse(expired.handleIncomingSms(app, delivery, token, Long.MAX_VALUE));
			handler.postDelayed(timeout, 5000);
			Method next = MessageQueue.class.getDeclaredMethod("next");
			next.setAccessible(true);
			while (results.size() < 2) {
				Message message = (Message) next.invoke(Looper.myQueue());
				message.getTarget().dispatchMessage(message);
			}
			assertEquals(SmsManager.RESULT_STATUS_SUCCESS, results.get(0).getIntExtra(SmsManager.EXTRA_STATUS, -1));
			assertEquals("Test " + token, results.get(0).getStringExtra(SmsManager.EXTRA_SMS_MESSAGE));
			assertEquals(sub, results.get(0).getIntExtra(SmsManager.EXTRA_SIM_SUBSCRIPTION_ID, -1));
			assertEquals(SmsConstants.FORMAT_3GPP, results.get(0).getStringExtra("format"));
			assertEquals(SmsManager.RESULT_STATUS_TIMEOUT, results.get(1).getIntExtra(SmsManager.EXTRA_STATUS, -1));
			assertFalse(results.get(1).hasExtra(SmsManager.EXTRA_SMS_MESSAGE));
			assertFalse(results.get(1).hasExtra("format"));
			assertEquals(token, sms.createAppSpecificSmsTokenWithPackageInfo(sub, null, null, callback));
			callback.cancel();
			assertFalse(sms.handleIncomingSms(delivery, token));
		} finally {
			handler.removeCallbacks(timeout);
			app.unregisterReceiver(receiver);
			callback.cancel();
		}
	}

	public void testNoImsOrSubscriptionPicker() {
		SmsController sms = new SmsController();
		assertFalse(sms.isImsSmsSupportedForSubscriber(-1));
		assertEquals(SmsConstants.FORMAT_UNKNOWN, sms.getImsSmsFormatForSubscriber(-1));
		assertFalse(sms.isSmsSimPickActivityNeeded(-1));
		assertFalse(sms.isSMSPromptEnabled());
	}

	public void testWapSizeCacheMiss() {
		SmsController sms = new SmsController();
		try {
			sms.getWapMessageSize(null);
			fail("Missing location");
		} catch (NullPointerException expected) {}
		try {
			sms.getWapMessageSize("");
			fail("Empty location");
		} catch (IllegalArgumentException expected) {}
		try {
			sms.getWapMessageSize("https://example.invalid/mms");
			fail("Absent cache entry");
		} catch (NoSuchElementException expected) {}
	}

	private int category(String number, String country) throws Exception {
		XmlPullParser parser = Xml.newPullParser();
		parser.setInput(new StringReader("<shortcodes><shortcode country='al' pattern='[0-9]{5}'"
				+ " premium='15[0-9]{3}' standard='1519[12]' free='15191'/></shortcodes>"));
		return SmsController.shortCodeCategory(parser, number, country);
	}

	public void testShortCodeBillingPriority() throws Exception {
		assertEquals(SmsManager.SMS_CATEGORY_FREE_SHORT_CODE, category("15191", "al"));
		assertEquals(SmsManager.SMS_CATEGORY_STANDARD_SHORT_CODE, category("15192", "al"));
		assertEquals(SmsManager.SMS_CATEGORY_PREMIUM_SHORT_CODE, category("15193", "al"));
		assertEquals(SmsManager.SMS_CATEGORY_POSSIBLE_PREMIUM_SHORT_CODE, category("45193", "al"));
		assertEquals(SmsManager.SMS_CATEGORY_NOT_SHORT_CODE, category("123", "al"));
		assertEquals(SmsManager.SMS_CATEGORY_POSSIBLE_PREMIUM_SHORT_CODE, category("15191", "xx"));
		assertEquals(SmsManager.SMS_CATEGORY_NOT_SHORT_CODE, category("151910", "xx"));
	}

	public void testProviderStorageContexts() {
		ContextWrapper base = new ContextWrapper(null);
		TelephonyProviderContext original = new TelephonyProviderContext(base);
		Context credential = original.createCredentialProtectedStorageContext();
		Context device = credential.createDeviceProtectedStorageContext();
		assertTrue(original.isDeviceProtectedStorage());
		assertFalse(original.isCredentialProtectedStorage());
		assertTrue(credential.isCredentialProtectedStorage());
		assertFalse(credential.isDeviceProtectedStorage());
		assertTrue(device.isDeviceProtectedStorage());
		assertFalse(device.isCredentialProtectedStorage());
		assertEquals("com.android.providers.telephony", original.getPackageName());
		assertEquals(original.getPackageName(), credential.getPackageName());
		assertEquals(original.getPackageName(), device.getPackageName());
		assertSame(base, ((ContextWrapper) device).getBaseContext());
	}
}
