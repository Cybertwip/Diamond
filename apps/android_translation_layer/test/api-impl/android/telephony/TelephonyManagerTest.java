// SPDX-License-Identifier: GPL-3.0-only
package android.telephony;

import android.Manifest;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Parcel;
import android.os.PersistableBundle;
import android.os.ResultReceiver;
import android.service.carrier.CarrierIdentifier;
import android.service.carrier.CarrierService;
import com.android.internal.telephony.ModemManagerPhone;
import com.android.internal.telephony.SmsController;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import junit.framework.TestCase;

/** Exercise the actual modem property decoder without connecting to the system bus. */
public class TelephonyManagerTest extends TestCase {
	private Field phone, connected;
	private Object originalPhone;
	private boolean originalConnected;
	private boolean allowCoarse;
	private boolean allowVoice;
	private boolean allowFine;
	private boolean allowPrivileged;
	private boolean allowNumber;
	private boolean allowIdentifier;
	private boolean allowProfiles;
	private SubscriptionManager subscriptions;
	private TelephonyManager manager;

	@Override protected void setUp() throws Exception {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		ContextWrapper context = new ContextWrapper(null) {
			@Override public ApplicationInfo getApplicationInfo() {
				ApplicationInfo info = new ApplicationInfo();
				info.targetSdkVersion = 36;
				return info;
			}

			@Override public int checkSelfPermission(String permission) {
				return (allowCoarse && Manifest.permission.ACCESS_COARSE_LOCATION.equals(permission))
				    || (allowFine && Manifest.permission.ACCESS_FINE_LOCATION.equals(permission))
				    || (allowVoice && Manifest.permission.READ_PHONE_STATE.equals(permission))
				    || (allowPrivileged && Manifest.permission.READ_PRIVILEGED_PHONE_STATE.equals(permission))
				    || (allowNumber && Manifest.permission.READ_PHONE_NUMBERS.equals(permission))
				    || (allowIdentifier && "android.permission.USE_ICC_AUTH_WITH_DEVICE_IDENTIFIER".equals(permission))
				    || (allowProfiles && "android.permission.INTERACT_ACROSS_PROFILES".equals(permission))
				    ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
			}
		};
		manager = new TelephonyManager(context);
		subscriptions = new SubscriptionManager(context);
		phone = ModemManagerPhone.class.getDeclaredField("sPhone");
		connected = ModemManagerPhone.class.getDeclaredField("sConnected");
		phone.setAccessible(true);
		connected.setAccessible(true);
		originalPhone = phone.get(null);
		originalConnected = connected.getBoolean(null);
		connected.setBoolean(null, true);
		phone.set(null, null);
	}

	@Override protected void tearDown() throws Exception {
		phone.set(null, originalPhone);
		connected.setBoolean(null, originalConnected);
	}

	private void modem(int registration, int technologies) throws Exception {
		modem(registration, technologies, -1, (int[]) null);
	}

	private void modem(int registration, int technologies, int quality, int... calls) throws Exception {
		Map<String, Map<String, String>> props = new HashMap<>();
		Map<String, Map<String, Map<String, String>>> objects = new HashMap<>();
		if (calls != null) {
			List<String> paths = new ArrayList<>();
			for (int i = 0; i < calls.length; i++) {
				String path = "/org/freedesktop/ModemManager1/Call/" + i;
				paths.add(path);
				objects.put(path, Collections.singletonMap("org.freedesktop.ModemManager1.Call",
				    Collections.singletonMap("State", Integer.toString(calls[i]))));
			}
			props.put(ModemManagerPhone.IFACE_VOICE, Collections.singletonMap("Calls", String.join("\n", paths)));
		}
		Map<String, String> radio = new HashMap<>();
		radio.put("State", "11"); // connected
		radio.put("AccessTechnologies", Integer.toString(technologies));
		radio.put("CurrentCapabilities", "72"); // LTE and NR
		radio.put("Revision", "Test rev. 1");
		radio.put("OwnNumbers", "+15550100\n+15550101");
		radio.put("SignalQuality", Integer.toString(quality));
		props.put(ModemManagerPhone.IFACE_MODEM, radio);
		Map<String, String> network = new HashMap<>();
		network.put("RegistrationState", Integer.toString(registration));
		network.put("OperatorName", "Test");
		network.put("OperatorCode", "00101");
		network.put("Imei", "000000001234567");
		props.put(ModemManagerPhone.IFACE_3GPP, network);
		Map<String, String> sim = new HashMap<>();
		sim.put("OperatorIdentifier", "00101");
		sim.put("SimIdentifier", "1234567890");
		Constructor<ModemManagerPhone> constructor = ModemManagerPhone.class
		    .getDeclaredConstructor(String.class, Map.class, Map.class, Map.class);
		constructor.setAccessible(true);
		phone.set(null, constructor.newInstance("/modem/0", props, sim, objects));
	}

	private static void expectDenied(Runnable action) {
		try {
			action.run();
			fail("Missing permission check");
		} catch (SecurityException expected) {}
	}

	private static Runnable registered(Object observer) throws Exception {
		Field listeners = TelephonyManager.class.getDeclaredField("sPhoneStateListeners");
		listeners.setAccessible(true);
		return (Runnable) ((Map<?, ?>) listeners.get(null)).get(observer);
	}

	public void testCarrierServiceBindingAndNetworkPrivileges() throws Exception {
		modem(1, 1 << 14);
		CarrierService service = new CarrierService() {
			@Override public PersistableBundle onLoadConfig(CarrierIdentifier id) {
				fail("Missing subscription");
				return null;
			}
			@Override public PersistableBundle onLoadConfig(int subId, CarrierIdentifier id) {
				if (id == null) throw new IllegalStateException();
				PersistableBundle response = new PersistableBundle();
				response.putString("mcc", id.getMcc());
				response.putInt("sub", subId);
				return response;
			}
		};
		// A detached service has no registry.
		service.notifyCarrierNetworkChange(false);
		service.notifyCarrierNetworkChange(ModemManagerPhone.SUB_ID, false);
		service.atl_attach_base_context(new ContextWrapper(null) {
			@Override public Object getSystemService(String name) {
				assertEquals(Context.TELEPHONY_REGISTRY_SERVICE, name);
				return new TelephonyRegistryManager(this);
			}
		});
		expectDenied(() -> service.notifyCarrierNetworkChange(true));
		expectDenied(() -> service.notifyCarrierNetworkChange(ModemManagerPhone.SUB_ID, true));
		IBinder binder = service.onBind(new Intent(CarrierService.CARRIER_SERVICE_INTERFACE));
		assertSame(binder, service.onBind(new Intent()));
		assertEquals("android.service.carrier.ICarrierService", binder.getInterfaceDescriptor());
		class Result extends ResultReceiver {
			int status = -1;
			Bundle response;
			Result() { super(null); }
			@Override protected void onReceiveResult(int code, Bundle data) {
				status = code;
				response = data;
			}
		}
		for (boolean error : new boolean[] {false, true}) {
			Result result = new Result();
			Parcel request = Parcel.obtain();
			try {
				request.writeInterfaceToken(binder.getInterfaceDescriptor());
				request.writeInt(ModemManagerPhone.SLOT_INDEX);
				request.writeTypedObject(error ? null :
						new CarrierIdentifier("001", "01", null, null, null, null), 0);
				request.writeTypedObject(result, 0);
				assertTrue(binder.transact(IBinder.FIRST_CALL_TRANSACTION, request, null, IBinder.FLAG_ONEWAY));
				assertEquals(error ? 1 : 0, result.status);
				if (error) {
					assertNull(result.response);
				} else {
					PersistableBundle config = result.response.getParcelable("config_bundle");
					assertEquals("001", config.getString("mcc"));
					assertEquals(ModemManagerPhone.SUB_ID, config.getInt("sub"));
				}
			} finally {
				request.recycle();
			}
		}
	}

	public void testCarrierNetworkChangesRespectSubscriptionAndRemoval() throws Exception {
		modem(1, 1 << 14);
		List<Boolean> events = new ArrayList<>();
		class Observer extends TelephonyCallback implements TelephonyCallback.CarrierNetworkListener {
			@Override public void onCarrierNetworkChange(boolean active) { events.add(active); }
		}
		Observer observer = new Observer();
		int subId = ModemManagerPhone.SUB_ID;
		manager.createForSubscriptionId(subId).registerTelephonyCallback(Runnable::run, observer);
		try {
			TelephonyManager.notifyCarrierNetworkChange(subId + 1, true);
			TelephonyManager.notifyCarrierNetworkChange(subId, true);
			TelephonyManager.notifyCarrierNetworkChange(subId, true);
			assertEquals(Arrays.asList(false, true), events);
		} finally {
			manager.unregisterTelephonyCallback(observer);
			TelephonyManager.notifyCarrierNetworkChange(subId, false);
		}
		assertEquals(Arrays.asList(false, true), events);
	}

	public void testCallStatePermissionPrecedenceAndScope() throws Exception {
		assertEquals(TelephonyManager.CALL_STATE_IDLE, manager.getCallState());
		modem(1, 1 << 14, 75, 4, 6);
		expectDenied(manager::getCallState);
		expectDenied(manager::getCallStateForSubscription);
		allowVoice = true;
		assertEquals(TelephonyManager.CALL_STATE_RINGING, manager.getCallState());
		assertEquals(TelephonyManager.CALL_STATE_IDLE,
		    manager.createForSubscriptionId(ModemManagerPhone.SUB_ID + 1).getCallStateForSubscription());
		modem(1, 1 << 14, 75, 3, 4);
		assertEquals(TelephonyManager.CALL_STATE_RINGING, manager.getCallStateForSubscription());
		for (int state : new int[] {1, 2, 4, 5}) {
			modem(1, 1 << 14, 75, state);
			assertEquals(TelephonyManager.CALL_STATE_OFFHOOK, manager.getCallState());
		}
		modem(1, 1 << 14, 75, 7, 0);
		assertEquals(TelephonyManager.CALL_STATE_IDLE, manager.getCallState());
	}

	public void testSignalQualityCarriesNoInventedPowerMeasurements() throws Exception {
		assertNull(manager.getSignalStrength());
		modem(1, 1 << 14, 51);
		SignalStrength lte = manager.getSignalStrength();
		assertEquals(3, lte.getLevel());
		assertEquals(CellInfo.UNAVAILABLE, lte.getCellSignalStrengths(CellSignalStrengthLte.class).get(0).getRsrp());
		assertNull(manager.createForSubscriptionId(ModemManagerPhone.SUB_ID + 1).getSignalStrength());
		Parcel parcel = Parcel.obtain();
		try {
			lte.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			assertEquals(lte, SignalStrength.CREATOR.createFromParcel(parcel));
		} finally {
			parcel.recycle();
		}
		assertEquals(3, CellConfigLte.CREATOR.newArray(3).length);
		for (int type : new int[] {TelephonyManager.NETWORK_TYPE_NR, TelephonyManager.NETWORK_TYPE_UMTS,
		    TelephonyManager.NETWORK_TYPE_EDGE}) {
			assertEquals(4, SignalStrength.fromModem(type, 100).getLevel());
			assertEquals(1, SignalStrength.fromModem(type, 25).getLevel());
			assertEquals(0, SignalStrength.fromModem(type, 0).getLevel());
			assertNull(SignalStrength.fromModem(type, -1));
			assertNull(SignalStrength.fromModem(type, 101));
		}
	}

	private static class RadioObserver extends TelephonyCallback implements
	        TelephonyCallback.CallStateListener, TelephonyCallback.SignalStrengthsListener {
		final List<Integer> calls = new ArrayList<>();
		final List<Integer> levels = new ArrayList<>();

		@Override public void onCallStateChanged(int state) { calls.add(state); }
		@Override public void onSignalStrengthsChanged(SignalStrength signal) { levels.add(signal.getLevel()); }
	}

	public void testModernListenersDeduplicateAndDropStaleDeliveries() throws Exception {
		modem(1, 1 << 14, 75, 1);
		List<Runnable> queue = new ArrayList<>();
		RadioObserver observer = new RadioObserver();
		expectDenied(() -> manager.registerTelephonyCallback(queue::add, observer));
		assertNull(registered(observer));
		allowVoice = true;
		try {
			manager.registerTelephonyCallback(queue::add, observer);
			assertEquals(2, queue.size());
			queue.remove(0).run();
			queue.remove(0).run();
			assertEquals(Collections.singletonList(TelephonyManager.CALL_STATE_OFFHOOK), observer.calls);
			assertEquals(Collections.singletonList(3), observer.levels);
			modem(1, 1 << 14, 52, 4);
			registered(observer).run();
			assertTrue(queue.isEmpty());
			modem(1, 1 << 14, 24, 4, 6);
			registered(observer).run();
			assertEquals(2, queue.size());
		} finally {
			manager.unregisterTelephonyCallback(observer);
		}
		for (Runnable later : queue)
			later.run();
		assertEquals(1, observer.calls.size());
		assertEquals(1, observer.levels.size());
	}

	public void testLegacyListenersObserveCallAndSignalChanges() throws Exception {
		modem(1, 1 << 14, 75, 3);
		allowVoice = true;
		List<Integer> calls = new ArrayList<>();
		List<Integer> levels = new ArrayList<>();
		PhoneStateListener observer = new PhoneStateListener(Runnable::run) {
			@Override public void onCallStateChanged(int state, String number) {
				assertEquals("", number);
				calls.add(state);
			}

			@Override public void onSignalStrengthsChanged(SignalStrength signal) {
				levels.add(signal.getLevel());
			}
		};
		try {
			manager.listen(observer, PhoneStateListener.LISTEN_CALL_STATE | PhoneStateListener.LISTEN_SIGNAL_STRENGTHS);
			modem(1, 1 << 14, 84, 4);
			registered(observer).run();
			phone.set(null, null);
			registered(observer).run();
		} finally {
			manager.listen(observer, PhoneStateListener.LISTEN_NONE);
		}
		assertEquals(Arrays.asList(TelephonyManager.CALL_STATE_RINGING, TelephonyManager.CALL_STATE_OFFHOOK,
		    TelephonyManager.CALL_STATE_IDLE), calls);
		assertEquals(Arrays.asList(3, 4, 0), levels);
	}

	public void testPermissionsForRadioAndIdentifierAccess() throws Exception {
		modem(1, 1 << 14);
		expectDenied(manager::getDeviceSoftwareVersion);
		expectDenied(manager::getSupportedRadioAccessFamily);
		allowVoice = true;
		expectDenied(manager::getImei);
		assertEquals("00000000", manager.getTypeAllocationCode());
		assertNull(manager.getTypeAllocationCode(1));
		assertEquals("Test rev. 1", manager.getDeviceSoftwareVersion());
		allowPrivileged = true;
		assertEquals("000000001234567", manager.getImei());
		assertEquals(TelephonyManager.NETWORK_TYPE_BITMASK_LTE | TelephonyManager.NETWORK_TYPE_BITMASK_NR,
		    manager.getSupportedRadioAccessFamily());
	}

	public void testSubscriptionVisibilityAndSeparateIdentifierGrants() throws Exception {
		int subId = ModemManagerPhone.SUB_ID;
		modem(1, 1 << 14);
		assertTrue(subscriptions.getActiveSubscriptionInfoList().isEmpty());
		expectDenied(() -> subscriptions.getActiveSubscriptionInfo(subId));
		expectDenied(() -> subscriptions.getPhoneNumber(subId));
		allowVoice = true;
		SubscriptionInfo redacted = subscriptions.getActiveSubscriptionInfoForSimSlotIndex(0);
		assertEquals("", redacted.getNumber());
		assertEquals("", redacted.getIccId());
		expectDenied(() -> subscriptions.getPhoneNumber(subId));
		allowNumber = true;
		assertEquals("+15550100", subscriptions.getPhoneNumber(subId));
		assertEquals("", subscriptions.getPhoneNumber(subId, SubscriptionManager.PHONE_NUMBER_SOURCE_IMS));
		assertEquals("", subscriptions.getPhoneNumber(subId, SubscriptionManager.PHONE_NUMBER_SOURCE_CARRIER));
		SubscriptionInfo numbered = subscriptions.getActiveSubscriptionInfoList().get(0);
		assertEquals("+15550100", numbered.getNumber());
		assertEquals("", numbered.getIccId());
		allowNumber = false;
		allowIdentifier = true;
		SubscriptionInfo identified = subscriptions.getActiveSubscriptionInfo(subId);
		assertEquals("1234567890", identified.getIccId());
		assertEquals("", identified.getNumber());
		assertEquals("", redacted.getIccId());
	}

	public void testSubscriptionScopeAndListenerRemoval() throws Exception {
		modem(1, 1 << 14);
		allowVoice = true;
		SubscriptionManager all = subscriptions.createForAllUserProfiles();
		assertNotSame(subscriptions, all);
		expectDenied(all::getActiveSubscriptionInfoList);
		allowProfiles = true;
		assertEquals(1, all.getActiveSubscriptionInfoCount());
		android.os.UserHandle other = new android.os.UserHandle(android.os.UserHandle.myUserId() + 1);
		assertFalse(all.isSubscriptionAssociatedWithUser(ModemManagerPhone.SUB_ID, other));
		assertTrue(all.getSubscriptionInfoListAssociatedWithUser(other).isEmpty());
		expectDenied(() -> subscriptions.getSubscriptionPlans(ModemManagerPhone.SUB_ID));
		try {
			subscriptions.getSubscriptionUserHandle(SubscriptionManager.INVALID_SUBSCRIPTION_ID);
			fail("Invalid subscription ID accepted");
		} catch (IllegalArgumentException expected) {}
		List<Runnable> queue = new ArrayList<>();
		SubscriptionManager.OnSubscriptionsChangedListener observer = new SubscriptionManager.OnSubscriptionsChangedListener() {
			@Override public void onSubscriptionsChanged() {
				fail("Removed listener received a stale subscription");
			}
		};
		try {
			subscriptions.addOnSubscriptionsChangedListener(queue::add, observer);
		} finally {
			subscriptions.removeOnSubscriptionsChangedListener(observer);
		}
		queue.remove(0).run();
	}

	public void testCellLocationGatedWithAsynchronousFailure() throws Exception {
		modem(1, 1 << 14);
		List<Runnable> queue = new ArrayList<>();
		List<List<CellInfo>> results = new ArrayList<>();
		TelephonyManager.CellInfoCallback callback = new TelephonyManager.CellInfoCallback() {
			@Override public void onCellInfo(List<CellInfo> cells) {
				results.add(cells);
			}
		};
		expectDenied(() -> manager.requestCellInfoUpdate(queue::add, callback));
		expectDenied(manager::getAllCellInfo);
		expectDenied(manager::getCellLocation);
		allowFine = true;
		manager.requestCellInfoUpdate(queue::add, callback);
		assertTrue(results.isEmpty());
		queue.remove(0).run();
		assertTrue(results.get(0).isEmpty());
		assertNull(manager.getAllCellInfo());
	}

	public void testAbsentModemAndRestrictedSimChannels() throws Exception {
		assertNull(manager.iccOpenLogicalChannel("test"));
		assertFalse(manager.iccCloseLogicalChannel(0));
		assertEquals("", manager.sendEnvelopeWithStatus(""));
		assertNull(manager.getVoiceMailNumber());
		modem(1, 1 << 14);
		expectDenied(() -> manager.iccOpenLogicalChannel("test"));
		expectDenied(() -> manager.iccCloseLogicalChannel(0));
		expectDenied(() -> manager.iccExchangeSimIO(0, 0, 0, 0, 0, ""));
		expectDenied(() -> manager.iccTransmitApduBasicChannel(0, 0, 0, 0, 0, ""));
		expectDenied(() -> manager.iccTransmitApduLogicalChannel(0, 0, 0, 0, 0, 0, ""));
		expectDenied(() -> manager.sendEnvelopeWithStatus(""));
		expectDenied(() -> manager.setNetworkSelectionModeManual("00101", true));
		expectDenied(manager::setNetworkSelectionModeAutomatic);
		expectDenied(manager::getVoiceMailNumber);
		expectDenied(manager::getEquivalentHomePlmns);
		expectDenied(manager::getGroupIdLevel1);
		allowVoice = true;
		assertNull(manager.getVoiceMailNumber());
		assertTrue(manager.getEquivalentHomePlmns().isEmpty());
		assertNull(manager.getGroupIdLevel1());
		expectDenied(manager::getNetworkSelectionMode);
		expectDenied(() -> manager.setOperatorBrandOverride("other"));
		expectDenied(() -> manager.setVoiceMailNumber("other", "123"));
		expectDenied(() -> manager.setLine1NumberForDisplay("other", "123"));
		assertNull(manager.createForSubscriptionId(ModemManagerPhone.SUB_ID + 1).iccOpenLogicalChannel("test"));
	}

	public void testSessionAndRoamingUseTheSelectedModem() throws Exception {
		assertFalse(manager.isDataEnabled());
		assertFalse(manager.isDataConnectionAllowed());
		modem(1, 1 << 14);
		expectDenied(manager::isDataConnectionAllowed);
		expectDenied(manager::isDataEnabled);
		allowVoice = true;
		assertTrue(manager.isDataConnectionAllowed());
		assertTrue(manager.isDataEnabled());
		assertFalse(manager.isDataRoamingEnabled());
		expectDenied(() -> manager.setDataEnabledForReason(TelephonyManager.DATA_ENABLED_REASON_USER, false));
		assertTrue(manager.isDataEnabledForReason(TelephonyManager.DATA_ENABLED_REASON_USER));
		try {
			manager.isDataEnabledForReason(TelephonyManager.DATA_ENABLED_REASON_UNKNOWN);
			fail("Invalid data reason accepted");
		} catch (IllegalArgumentException expected) {}
		modem(5, 1 << 14);
		assertTrue(manager.isDataRoamingEnabled());
		assertFalse(manager.createForSubscriptionId(ModemManagerPhone.SUB_ID + 1).isDataEnabled());
	}

	public void testSmsServiceChecksBeforeUnavailableOperations() {
		SmsController service = new SmsController();
		int id = ModemManagerPhone.SUB_ID;
		expectDenied(() -> service.getAllMessagesFromIccEfForSubscriber(id, "other"));
		expectDenied(() -> service.copyMessageToIccEfForSubscriber(id, "other", 0, null, null));
		expectDenied(() -> service.updateMessageOnIccEfForSubscriber(id, "other", 1, 0, null));
		expectDenied(() -> service.enableCellBroadcastForSubscriber(id, 0, 1));
		expectDenied(() -> service.disableCellBroadcastForSubscriber(id, 0, 1));
		expectDenied(() -> service.resetAllCellBroadcastRanges(id));
		expectDenied(() -> service.getPremiumSmsPermission("org.example.not_the_caller"));
		try {
			service.enableCellBroadcastRangeForSubscriber(id, 2, 1, 1);
			fail("Reversed range accepted");
		} catch (IllegalArgumentException expected) {}
	}

	public void testNoModemAndUnrelatedSubscription() throws Exception {
		assertNull(manager.getServiceState());
		assertNull(manager.getServiceState(TelephonyManager.INCLUDE_LOCATION_DATA_NONE));
		modem(1, 1 << 14);
		assertNotNull(manager.createForSubscriptionId(ModemManagerPhone.SUB_ID).getServiceState());
		TelephonyManager other = manager.createForSubscriptionId(ModemManagerPhone.SUB_ID + 1);
		assertNull(other.getServiceState());
		assertEquals(TelephonyManager.NETWORK_TYPE_UNKNOWN, other.getNetworkType());
		assertEquals(TelephonyManager.NETWORK_TYPE_UNKNOWN, other.getVoiceNetworkType());
		assertEquals(TelephonyManager.DATA_DISCONNECTED, other.getDataState());
	}

	public void testLocationRequestAndPermissionBothLimitOperatorFields() throws Exception {
		modem(1, 1 << 14);
		assertNull(manager.getServiceState().getOperatorNumeric());
		allowCoarse = true;
		ServiceState hidden = manager.getServiceState(TelephonyManager.INCLUDE_LOCATION_DATA_NONE);
		assertNull(hidden.getOperatorAlphaLong());
		assertNull(hidden.getOperatorAlphaShort());
		assertNull(hidden.getOperatorNumeric());
		assertEquals(TelephonyManager.NETWORK_TYPE_LTE, hidden.getDataNetworkType());
		ServiceState coarse = manager.getServiceState(TelephonyManager.INCLUDE_LOCATION_DATA_COARSE);
		assertEquals("Test", coarse.getOperatorAlphaLong());
		assertEquals("00101", coarse.getOperatorNumeric());
		assertEquals(coarse, manager.getServiceState());
	}

	public void testRoamingAndEmergencyRegistration() throws Exception {
		modem(5, 1 << 15);
		ServiceState roaming = manager.getServiceState();
		assertTrue(roaming.getRoaming());
		assertEquals(TelephonyManager.NETWORK_TYPE_NR, roaming.getVoiceNetworkType());
		NetworkRegistrationInfo data = roaming.getNetworkRegistrationInfo(
		    NetworkRegistrationInfo.DOMAIN_PS, AccessNetworkConstants.TRANSPORT_TYPE_WWAN);
		assertTrue(data.isNetworkRegistered());
		assertEquals(NetworkRegistrationInfo.REGISTRATION_STATE_ROAMING, data.getNetworkRegistrationState());
		modem(8, 1 << 14);
		ServiceState emergency = manager.getServiceState();
		assertTrue(emergency.isEmergencyOnly());
		assertEquals(TelephonyManager.NETWORK_TYPE_UNKNOWN, emergency.getVoiceNetworkType());
		assertFalse(emergency.getRoaming());
	}

	private static class Observer extends TelephonyCallback implements TelephonyCallback.ServiceStateListener {
		final List<ServiceState> states = new ArrayList<>();

		@Override public void onServiceStateChanged(ServiceState state) {
			states.add(state);
		}
	}

	public void testCallbackFiltersAndTracksVisibleChanges() throws Exception {
		modem(1, 1 << 14);
		allowCoarse = true;
		Observer observer = new Observer();
		List<Runnable> queue = new ArrayList<>();
		Field listeners = TelephonyManager.class.getDeclaredField("sPhoneStateListeners");
		listeners.setAccessible(true);
		Map<?, ?> registered = (Map<?, ?>) listeners.get(null);
		try {
			manager.registerTelephonyCallback(TelephonyManager.INCLUDE_LOCATION_DATA_NONE, queue::add, observer);
			assertTrue(observer.states.isEmpty());
			queue.remove(0).run();
			ServiceState first = observer.states.get(0);
			assertNull(first.getOperatorNumeric());
			first.setOperatorName("Modified", null, null);
			Runnable update = (Runnable) registered.get(observer);
			update.run();
			assertTrue(queue.isEmpty());
			modem(1, 1 << 15);
			update.run();
			queue.remove(0).run();
			assertEquals(TelephonyManager.NETWORK_TYPE_NR, observer.states.get(1).getDataNetworkType());
		} finally {
			manager.unregisterTelephonyCallback(observer);
		}
		assertFalse(registered.containsKey(observer));
	}
}
