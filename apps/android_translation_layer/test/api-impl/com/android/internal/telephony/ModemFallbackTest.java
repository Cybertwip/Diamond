// SPDX-License-Identifier: GPL-3.0-only
package com.android.internal.telephony;

import android.content.Context;
import android.content.ContextWrapper;
import android.os.Looper;
import android.telephony.SmsManager;
import android.util.Xml;
import com.android.internal.telephony.flags.Flags;
import com.android.providers.telephony.TelephonyProviderContext;
import java.io.StringReader;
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
		assertTrue(Flags.nationalCountryCodeFormattingForLocalCalls());
		assertTrue(Flags.removeCountryCodeFromLocalSingaporeCalls());
		assertTrue(Flags.starlinkDataBugfix());
		assertFalse(Flags.workProfileApiSplit());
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
		Context original = new TelephonyProviderContext(base);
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
