// SPDX-License-Identifier: GPL-3.0-only
package android.nfc;

import android.content.ComponentName;
import android.nfc.cardemulation.CardEmulation;
import android.nfc.tech.Ndef;
import android.nfc.tech.TagTechnology;
import android.os.Bundle;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.util.Collections;
import java.util.Map;
import java.util.concurrent.Executor;
import junit.framework.TestCase;

public class NfcFallbackTest extends TestCase {
	public void testUnavailableControllerFeatures() {
		NfcAdapter adapter = new NfcAdapter();
		try { adapter.getWlcListenerDeviceInfo(); fail(); } catch (UnsupportedOperationException expected) {}
		try { adapter.isWlcEnabled(); fail(); } catch (UnsupportedOperationException expected) {}
		try { CardEmulation.getInstance(null); fail(); } catch (NullPointerException expected) {}
		try { CardEmulation.getInstance(adapter); fail(); } catch (UnsupportedOperationException expected) {}
	}

	public void testMockTagCannotBeLocked() throws Exception {
		Bundle extras = new Bundle();
		extras.putInt(Ndef.EXTRA_NDEF_CARDSTATE, Ndef.NDEF_MODE_READ_WRITE);
		extras.putInt(Ndef.EXTRA_NDEF_TYPE, Ndef.TYPE_2);
		Tag tag = Tag.createMockTag(new byte[] {1}, new int[] {TagTechnology.NDEF}, new Bundle[] {extras}, 0);
		Ndef ndef = Ndef.get(tag);
		assertTrue(ndef.isWritable());
		assertFalse(ndef.canMakeReadOnly());
		try { ndef.makeReadOnly(); fail(); } catch (IllegalStateException expected) {}
		assertTrue(ndef.isWritable());
	}

	private static CardEmulation disconnectedClient() throws Exception {
		// getInstance refuses hosts without HCE. Inspect the disconnected
		// client separately without attaching a controller or a payment service.
		Constructor<CardEmulation> constructor = CardEmulation.class.getDeclaredConstructor();
		constructor.setAccessible(true);
		return constructor.newInstance();
	}

	public void testDisconnectedCardEventRegistrations() throws Exception {
		CardEmulation cards = disconnectedClient();
		Field field = CardEmulation.class.getDeclaredField("mNfcEventCallbacks");
		field.setAccessible(true);
		Map<?, ?> clients = (Map<?, ?>) field.get(cards);
		CardEmulation.NfcEventCallback one = new CardEmulation.NfcEventCallback() {};
		CardEmulation.NfcEventCallback two = new CardEmulation.NfcEventCallback() {};
		Executor first = event -> fail("No attached NFC controller");
		Executor second = event -> fail("No attached NFC controller");
		cards.registerNfcEventCallback(first, one);
		cards.registerNfcEventCallback(first, two);
		cards.registerNfcEventCallback(second, one);
		one.onOffHostAidSelected("A000000001", "eSE1");
		assertEquals(2, clients.size());
		assertSame(second, clients.get(one));
		assertSame(first, clients.get(two));
		cards.unregisterNfcEventCallback(two);
		cards.unregisterNfcEventCallback(two);
		assertEquals(1, clients.size());
		cards.unregisterNfcEventCallback(one);
		assertTrue(clients.isEmpty());
	}

	public void testCardServiceFallbacks() throws Exception {
		CardEmulation cards = disconnectedClient();
		ComponentName service = new ComponentName("test.ndef", "test.ndef.Card");
		String category = CardEmulation.CATEGORY_PAYMENT;
		String aid = "A000000001";
		assertFalse(cards.isDefaultServiceForCategory(service, category));
		assertFalse(cards.isDefaultServiceForAid(service, aid));
		assertFalse(cards.setShouldDefaultToObserveModeForService(service, true));
		for (boolean enable : new boolean[] {true, false}) {
			cards.setRequireDeviceScreenOnForService(service, enable);
			cards.setRequireDeviceUnlockForService(service, enable);
			assertFalse(cards.isDeviceScreenOnRequiredForService(service));
			assertFalse(cards.isDeviceUnlockRequiredForService(service));
		}
		assertFalse(cards.supportsAidPrefixRegistration());
		assertFalse(cards.isEuiccSupported());
		assertEquals(-1, cards.getDefaultNfcSubscriptionId());
		assertFalse(cards.setOffHostForService(service, "SIM"));
		assertFalse(cards.unsetOffHostForService(service));
		assertNull(cards.getAidsForPreferredPaymentService());
		assertNull(cards.getRouteDestinationForPreferredPaymentService());
		assertNull(cards.getDescriptionForPreferredPaymentService());
		assertFalse(cards.registerAidsForService(service, category, Collections.singletonList(aid)));
		assertNull(cards.getAidsForService(service, category));
		assertFalse(cards.removeAidsForService(service, category));
		try { cards.registerAidsForService(service, category, Collections.singletonList("123")); fail(); }
		catch (IllegalArgumentException expected) {}
	}
}
