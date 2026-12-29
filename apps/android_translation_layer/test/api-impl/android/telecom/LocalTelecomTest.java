// SPDX-License-Identifier: GPL-3.0-only
package android.telecom;

import android.content.ComponentName;
import android.content.ContextWrapper;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Parcel;
import android.telephony.TelephonyManager;
import android.view.Surface;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class LocalTelecomTest extends TestCase {
	private static final String APP = "test.localphone";
	private static final ComponentName SERVICE = new ComponentName(APP, APP + ".Voice");
	private PhoneAccountHandle handle;
	private Host host;
	private TelecomManager manager;

	static final class Voice extends Connection {
		int answers, holds, digits, requests;
		RttTextStream rtt;
		String message;
		@Override public void onAnswer(int video) { answers++; setVideoState(video); setActive(); }
		@Override public void onHold() { holds++; setOnHold(); }
		@Override public void onUnhold() { setActive(); }
		@Override public void onPlayDtmfTone(char digit) { digits = digit; }
		@Override public void onCallEvent(String event, Bundle extras) { message = extras.getString(event); }
		@Override public void onReject(String text) { message = text; onDisconnect(); }
		@Override public void onDisconnect() { setDisconnected(new DisconnectCause(DisconnectCause.LOCAL)); destroy(); }
		@Override public void onShowIncomingCallUi() { requests++; }
		@Override public void onStartRtt(RttTextStream stream) { rtt = stream; sendRttInitiationSuccess(); }
		@Override public void onStopRtt() { sendRttSessionRemotelyTerminated(); }
	}

	static final class Provider extends ConnectionService {
		Voice voice;
		int refused;
		ConnectionRequest received;
		@Override public Connection onCreateIncomingConnection(PhoneAccountHandle h, ConnectionRequest r) {
			received = r;
			voice = new Voice();
			voice.setAddress(r.getAddress(), 1);
			voice.setRinging();
			return voice;
		}
		@Override public void onCreateIncomingConnectionFailed(PhoneAccountHandle h, ConnectionRequest r) { refused++; }
		@Override public Connection onCreateOutgoingConnection(PhoneAccountHandle h, ConnectionRequest r) {
			received = r;
			voice = new Voice();
			voice.setDialing();
			return voice;
		}
	}

	static final class Host extends ContextWrapper {
		boolean grant = true, include = true;
		boolean defer;
		final java.util.ArrayDeque<Runnable> pending = new java.util.ArrayDeque<>();
		int unbound;
		final Provider voice = new Provider();
		final InCallService screen = new InCallService() {};
		final PackageManager packages = new PackageManager() {
			@Override public ServiceInfo getServiceInfo(ComponentName name, int flags) throws NameNotFoundException {
				if (!SERVICE.equals(name)) throw new NameNotFoundException();
				ServiceInfo info = new ServiceInfo();
				info.permission = "android.permission.BIND_TELECOM_CONNECTION_SERVICE";
				info.packageName = APP;
				info.name = SERVICE.getClassName();
				return info;
			}
			@Override public List<ResolveInfo> queryIntentServices(Intent intent, int flags) {
				ResolveInfo result = new ResolveInfo();
				ServiceInfo info = result.serviceInfo = new ServiceInfo();
				info.permission = "android.permission.BIND_INCALL_SERVICE";
				info.packageName = APP;
				info.name = APP + ".Screen";
				info.metaData = new Bundle();
				info.metaData.putBoolean(TelecomManager.METADATA_INCLUDE_SELF_MANAGED_CALLS, include);
				return Collections.singletonList(result);
			}
		};
		Host() { super(null); }
		@Override public String getPackageName() { return APP; }
		@Override public ApplicationInfo getApplicationInfo() { return new ApplicationInfo(); }
		@Override public PackageManager getPackageManager() { return packages; }
		@Override public int checkSelfPermission(String p) {
			return grant && p.equals("android.permission.MANAGE_OWN_CALLS")
					? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
		}
		@Override public boolean bindService(Intent intent, ServiceConnection connection, int flags) {
			ComponentName target = intent.getComponent();
			Runnable deliver = () -> connection.onServiceConnected(target, SERVICE.equals(target) ? voice.onBind(intent) : screen.onBind(intent));
			if (defer) pending.add(deliver);
			else deliver.run();
			return true;
		}
		@Override public void unbindService(ServiceConnection c) { unbound++; }
	}

	private static PhoneAccount account(PhoneAccountHandle handle) {
		return new PhoneAccount.Builder(handle, "Example").setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED).build();
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		host = new Host();
		handle = new PhoneAccountHandle(SERVICE, "primary");
		manager = new TelecomManager(new LocalTelecom(host));
	}

	public void testAccountOwnershipGrantAndSnapshots() {
		PhoneAccountHandle foreign = new PhoneAccountHandle(new ComponentName("other", "other.Service"), "id");
		try { manager.registerPhoneAccount(account(foreign)); fail(); } catch (SecurityException expected) {}
		host.grant = false;
		try { manager.registerPhoneAccount(account(handle)); fail(); } catch (SecurityException expected) {}
		host.grant = true;
		manager.registerPhoneAccount(account(handle));
		assertTrue(manager.isOutgoingCallPermitted(handle));
		assertTrue(manager.isIncomingCallPermitted(handle));
		assertEquals(Collections.singletonList(handle), manager.getOwnSelfManagedPhoneAccounts());
		assertTrue(manager.getCallCapablePhoneAccounts().isEmpty());
		assertNull(manager.getDefaultOutgoingPhoneAccount("tel"));
		manager.getPhoneAccount(handle).setIsEnabled(false);
		assertTrue(manager.getPhoneAccount(handle).isEnabled());
		host.grant = false;
		assertFalse(manager.isOutgoingCallPermitted(handle));
		try { manager.addNewIncomingCall(handle, null); fail(); } catch (SecurityException expected) {}
		manager.unregisterPhoneAccount(handle);
		assertNull(manager.getPhoneAccount(handle));
	}

	public void testProviderControlsCallStateAndCleanup() {
		manager.registerPhoneAccount(account(handle));
		Bundle request = new Bundle();
		Uri contact = Uri.parse("sip:sample@example.org");
		request.putParcelable(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS, contact);
		manager.addNewIncomingCall(handle, request);
		Call call = host.screen.getCalls().get(0);
		assertEquals(contact, call.getDetails().getHandle());
		assertEquals(TelephonyManager.CALL_STATE_RINGING, manager.getCallState());
		assertEquals(Call.Details.DIRECTION_INCOMING, call.getDetails().getCallDirection());
		assertEquals(1, host.voice.voice.requests);
		assertFalse(manager.isIncomingCallPermitted(handle));
		manager.addNewIncomingCall(handle, null);
		assertEquals(1, host.voice.refused);
		call.answer(VideoProfile.STATE_BIDIRECTIONAL);
		assertEquals(1, host.voice.voice.answers);
		call.phoneAccountSelected(new PhoneAccountHandle(SERVICE, "other"), true);
		assertEquals(handle, call.getDetails().getAccountHandle());
		assertNull(manager.getDefaultOutgoingPhoneAccount("sip"));
		assertEquals(Call.STATE_ACTIVE, call.getDetails().getState());
		assertEquals(VideoProfile.STATE_BIDIRECTIONAL, call.getDetails().getVideoState());
		call.hold();
		assertEquals(Call.STATE_HOLDING, call.getDetails().getState());
		call.unhold();
		call.playDtmfTone('#');
		assertEquals('#', host.voice.voice.digits);
		Bundle data = new Bundle();
		data.putString("message", "ping");
		call.sendCallEvent("message", data);
		assertEquals("ping", host.voice.voice.message);
		assertFalse(manager.endCall());
		call.disconnect();
		assertEquals(Call.STATE_DISCONNECTED, call.getDetails().getState());
		assertTrue(host.voice.getAllConnections().isEmpty());
		assertTrue(host.screen.getCalls().isEmpty());
		assertEquals(2, host.unbound);
		call.hold();
		assertEquals(1, host.voice.voice.holds);
		assertFalse(manager.endCall());
	}

	public void testDelayedProviderAndScreenConnections() {
		host.defer = true;
		manager.registerPhoneAccount(account(handle));
		manager.addNewIncomingCall(handle, null);
		assertNull(host.voice.voice);
		host.pending.remove().run();
		assertNotNull(host.voice.voice);
		assertTrue(host.screen.getCalls().isEmpty());
		host.pending.remove().run();
		assertTrue(host.pending.isEmpty());
		assertEquals(1, host.screen.getCalls().size());
		Call call = host.screen.getCalls().get(0);
		assertEquals(Call.STATE_RINGING, call.getState());
		call.disconnect();
		assertTrue(host.screen.getCalls().isEmpty());
	}

	public void testOutgoingCallRequiresNoCarrierAndScreenMustOptIn() {
		host.include = false;
		manager.registerPhoneAccount(account(handle));
		Bundle extras = new Bundle();
		extras.putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, handle);
		Uri address = Uri.parse("sip:sample@example.org");
		manager.placeCall(address, extras);
		assertEquals(address, host.voice.received.getAddress());
		assertEquals(Connection.STATE_DIALING, host.voice.voice.getState());
		assertTrue(host.screen.getCalls().isEmpty());
		assertFalse(manager.endCall());
		host.voice.voice.onDisconnect();
		assertEquals(1, host.unbound);
	}

	private Call answer() {
		manager.registerPhoneAccount(account(handle));
		manager.addNewIncomingCall(handle, null);
		Call call = host.screen.getCalls().get(0);
		call.answer(VideoProfile.STATE_AUDIO_ONLY);
		return call;
	}

	public void testConferenceRelationshipsAndSplit() {
		Call call = answer();
		Conference group = new Conference(handle) {
			@Override public void onSeparate(Connection c) { removeConnection(c); }
		};
		assertTrue(group.addConnection(host.voice.voice));
		host.voice.addConference(group);
		Call parent = host.screen.getCalls().get(1);
		assertSame(parent, call.getParent());
		assertEquals(Collections.singletonList(call), parent.getChildren());
		call.splitFromConference();
		assertNull(call.getParent());
		assertTrue(parent.getChildren().isEmpty());
		group.destroy();
		call.disconnect();
		assertTrue(host.screen.getCalls().isEmpty());
	}

	public void testLegacyConferenceListenersReceiveOnlyConnections() {
		Conference group = new Conference(handle) {};
		Conference other = new Conference(handle) {};
		Connection eligible = new Voice();
		List<Connection> received = new java.util.ArrayList<>();
		group.addListener(new Conference.Listener() {
			@Override public void onConferenceableConnectionsChanged(Conference conference, List<Connection> options) {
				received.clear();
				received.addAll(options);
			}
		});
		group.setConferenceables(java.util.Arrays.asList(eligible, other));
		group.onMerge(other);
		assertTrue(group.getConnections().isEmpty());
		assertTrue(other.getConnections().isEmpty());
		assertEquals(Collections.singletonList(eligible), received);
		eligible.destroy();
		assertTrue(received.isEmpty());
		assertEquals(Collections.singletonList(other), group.getConferenceables());
	}

	public void testTwoWayRttAndTermination() throws Exception {
		Call call = answer();
		try {
			call.sendRttRequest();
			assertTrue(call.isRttActive());
			Call.RttCall rtt = call.getRttCall();
			rtt.write("one");
			assertEquals("one", host.voice.voice.rtt.readImmediately());
			host.voice.voice.rtt.write("two");
			assertEquals("two", rtt.readImmediately());
			rtt.setRttMode(Call.RttCall.RTT_MODE_HCO);
			assertEquals(Call.RttCall.RTT_MODE_HCO, rtt.getRttAudioMode());
			call.stopRtt();
			assertFalse(call.isRttActive());
			assertNull(call.getRttCall());
		} finally {
			call.disconnect();
		}
	}

	public void testVideoProviderRelaysCommandsAndEvents() throws Exception {
		Call call = answer();
		HandlerThread thread = new HandlerThread("local-video");
		thread.start();
		try {
			CountDownLatch delivered = new CountDownLatch(2);
			Connection.VideoProvider provider = new Connection.VideoProvider(thread.getLooper()) {
				@Override public void onSetCamera(String camera) {}
				@Override public void onSetPreviewSurface(Surface surface) {}
				@Override public void onSetDisplaySurface(Surface surface) {}
				@Override public void onSetDeviceOrientation(int rotation) {}
				@Override public void onSetZoom(float zoom) {}
				@Override public void onSendSessionModifyRequest(VideoProfile from, VideoProfile to) {}
				@Override public void onSendSessionModifyResponse(VideoProfile profile) {}
				@Override public void onSetPauseImage(Uri uri) {}
				@Override public void onRequestConnectionDataUsage() { setCallDataUsage(1234L); }
				@Override public void onRequestCameraCapabilities() {
					changeCameraCapabilities(new VideoProfile.CameraCapabilities(640, 480, true, 3f));
				}
			};
			host.voice.voice.setVideoProvider(provider);
			InCallService.VideoCall video = call.getVideoCall();
			video.registerCallback(new InCallService.VideoCall.Callback() {
				@Override public void onCallDataUsageChanged(long bytes) {
					if (bytes == 1234L) delivered.countDown();
				}
				@Override public void onCameraCapabilitiesChanged(VideoProfile.CameraCapabilities caps) {
					Parcel parcel = Parcel.obtain();
					try {
						caps.writeToParcel(parcel, 0);
						parcel.setDataPosition(0);
						VideoProfile.CameraCapabilities copy = VideoProfile.CameraCapabilities.CREATOR.createFromParcel(parcel);
						if (copy.getWidth() == 640 && copy.getHeight() == 480 && copy.isZoomSupported()
								&& copy.getMaxZoom() == 3f) delivered.countDown();
					} finally {
						parcel.recycle();
					}
				}
				@Override public void onSessionModifyRequestReceived(VideoProfile p) {}
				@Override public void onSessionModifyResponseReceived(int s, VideoProfile req, VideoProfile res) {}
				@Override public void onCallSessionEvent(int event) {}
				@Override public void onPeerDimensionsChanged(int width, int height) {}
				@Override public void onVideoQualityChanged(int quality) {}
			}, new Handler(thread.getLooper()));
			video.requestCameraCapabilities();
			video.requestCallDataUsage();
			assertTrue(delivered.await(10, TimeUnit.SECONDS));
			host.voice.voice.setVideoProvider(null);
			assertNull(call.getVideoCall());
			assertTrue(provider.clients.isEmpty());
		} finally {
			call.disconnect();
			thread.quitSafely();
			thread.join(10000);
		}
	}
}
