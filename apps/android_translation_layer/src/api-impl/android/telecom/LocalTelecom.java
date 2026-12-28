// SPDX-License-Identifier: GPL-3.0-only
package android.telecom;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Process;
import android.telephony.TelephonyManager;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/** Process-local provider for app-owned VoIP accounts. No access to carrier or other apps' calls. */
final class LocalTelecom {
	private static final Map<String, LocalTelecom> services = new ConcurrentHashMap<>();
	private static final String MANAGE_CALLS = "android.permission.MANAGE_OWN_CALLS";
	private static final String BIND_CONNECTION = "android.permission.BIND_TELECOM_CONNECTION_SERVICE";
	private static final String BIND_IN_CALL = "android.permission.BIND_INCALL_SERVICE";

	static LocalTelecom get(Context context) {
		return services.computeIfAbsent(context.getPackageName(), key -> new LocalTelecom(context));
	}

	final Context context;
	private final Map<PhoneAccountHandle, PhoneAccount> accounts = new LinkedHashMap<>();
	private final Map<ComponentName, Provider> providers = new LinkedHashMap<>();
	private final Map<Conferenceable, Call> calls = new LinkedHashMap<>();
	private Screen screen;
	private ConnectionService focusOwner, waitingForFocus;

	LocalTelecom(Context context) {
		this.context = context;
	}

	private boolean owned(PhoneAccountHandle handle) {
		return handle != null && handle.getComponentName() != null
				&& context.getPackageName().equals(handle.getComponentName().getPackageName())
				&& Process.myUserHandle().equals(handle.getUserHandle());
	}

	private boolean hasPermission() {
		return context.checkSelfPermission(MANAGE_CALLS) == PackageManager.PERMISSION_GRANTED;
	}

	private boolean usable(ServiceInfo info, String permission) {
		return info != null && info.enabled && context.getPackageName().equals(info.packageName)
				&& permission.equals(info.permission)
				&& (info.applicationInfo == null || info.applicationInfo.enabled)
				&& (info.processName == null || info.processName.equals(context.getApplicationInfo().processName));
	}

	private boolean available(PhoneAccountHandle handle) {
		if (!owned(handle)) return false;
		try {
			ServiceInfo info = context.getPackageManager().getServiceInfo(handle.getComponentName(), 0);
			return usable(info, BIND_CONNECTION);
		} catch (PackageManager.NameNotFoundException e) {
			return false;
		}
	}

	private static PhoneAccount copy(PhoneAccount account) {
		Bundle extras = account.getExtras();
		return account.toBuilder().setExtras(extras == null ? null : new Bundle(extras)).build();
	}

	synchronized void register(PhoneAccount account) {
		PhoneAccountHandle handle = account.getAccountHandle();
		if (!owned(handle)) throw new SecurityException("Phone account must belong to the calling package and user");
		int restricted = PhoneAccount.CAPABILITY_SIM_SUBSCRIPTION | PhoneAccount.CAPABILITY_MULTI_USER
				| PhoneAccount.CAPABILITY_PLACE_EMERGENCY_CALLS | PhoneAccount.CAPABILITY_EMERGENCY_CALLS_ONLY;
		if ((account.getCapabilities() & restricted) != 0) throw new SecurityException("Privileged phone account");
		if (account.isSelfManaged()) {
			if (!hasPermission()) throw new SecurityException(MANAGE_CALLS);
			if ((account.getCapabilities() & (PhoneAccount.CAPABILITY_CALL_PROVIDER
					| PhoneAccount.CAPABILITY_CONNECTION_MANAGER)) != 0)
				throw new SecurityException("Self-managed account cannot manage system calls");
		}
		if (!available(handle)) throw new SecurityException(BIND_CONNECTION);
		// No user-selectable system dialer in ATL. Managed accounts must remain disabled.
		PhoneAccount saved = copy(account);
		saved.setIsEnabled(account.isSelfManaged());
		accounts.put(handle, saved);
	}

	synchronized void unregister(PhoneAccountHandle handle) {
		if (!owned(handle)) throw new SecurityException("Cannot remove another package's phone account");
		accounts.remove(handle);
	}

	synchronized PhoneAccount account(PhoneAccountHandle handle) {
		PhoneAccount account = accounts.get(handle);
		return account == null ? null : copy(account);
	}

	synchronized List<PhoneAccountHandle> handles(boolean selfManaged, String scheme) {
		List<PhoneAccountHandle> result = new ArrayList<>();
		for (PhoneAccount account : accounts.values()) {
			if (account.isSelfManaged() == selfManaged && account.isEnabled()
					&& (selfManaged || account.hasCapabilities(PhoneAccount.CAPABILITY_CALL_PROVIDER))
					&& (scheme == null || account.supportsUriScheme(scheme)))
				result.add(account.getAccountHandle());
		}
		return result;
	}

	synchronized boolean permitted(PhoneAccountHandle handle, boolean incoming) {
		PhoneAccount account = accounts.get(handle);
		if (account == null || !account.isEnabled() || !account.isSelfManaged()
				|| !hasPermission() || !available(handle)) return false;
		int count = 0;
		for (Call call : calls.values()) {
			if (!handle.equals(call.getDetails().getAccountHandle())) continue;
			if (incoming && call.getState() == Call.STATE_RINGING) return false;
			if (call.getState() != Call.STATE_DISCONNECTED) count++;
		}
		return count < 10;
	}

	synchronized void request(PhoneAccountHandle handle, Uri address, Bundle extras, boolean incoming) {
		if (!owned(handle) || !hasPermission()) throw new SecurityException(MANAGE_CALLS);
		PhoneAccount account = accounts.get(handle);
		if (account == null || !account.isSelfManaged() || !available(handle))
			throw new SecurityException("Unregistered or unavailable phone account");
		int video = extras.getInt(incoming ? TelecomManager.EXTRA_INCOMING_VIDEO_STATE
				: TelecomManager.EXTRA_START_CALL_WITH_VIDEO_STATE, VideoProfile.STATE_AUDIO_ONLY);
		Bundle nested = extras.getBundle(incoming ? TelecomManager.EXTRA_INCOMING_CALL_EXTRAS
				: TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS);
		ConnectionRequest request = new ConnectionRequest.Builder().setAccountHandle(handle)
				.setAddress(address).setExtras(new Bundle(nested == null ? extras : nested))
				.setVideoState(video).setTelecomCallId(UUID.randomUUID().toString())
				.setShouldShowIncomingCallUi(incoming).build();
		ComponentName name = handle.getComponentName();
		Provider provider = providers.get(name);
		if (provider == null) {
			provider = new Provider(name);
			providers.put(name, provider);
			// A local binding can deliver onServiceConnected before bindService returns.
			provider.submit(request, incoming);
			try {
				if (!context.bindService(new Intent(ConnectionService.SERVICE_INTERFACE).setComponent(name),
						provider, Context.BIND_AUTO_CREATE)) throw new IllegalStateException("Cannot bind ConnectionService");
			} catch (RuntimeException err) {
				providers.remove(name);
				throw err;
			}
			return;
		}
		provider.submit(request, incoming);
	}

	synchronized int callState() {
		int state = TelephonyManager.CALL_STATE_IDLE;
		for (Call call : calls.values()) {
			if (call.getState() == Call.STATE_RINGING) return TelephonyManager.CALL_STATE_RINGING;
			if (call.getState() != Call.STATE_DISCONNECTED) state = TelephonyManager.CALL_STATE_OFFHOOK;
		}
		return state;
	}

	boolean endCall() {
		Call target = null;
		synchronized (this) {
			for (Call call : calls.values()) {
				if (call.getState() == Call.STATE_DISCONNECTED) continue;
				if (target == null || call.getState() == Call.STATE_RINGING) target = call;
			}
		}
		if (target == null || !hasPermission()) return false;
		if (target.getState() == Call.STATE_RINGING) target.reject(false, null);
		else target.disconnect();
		return true;
	}

	synchronized Call find(Conferenceable connection) {
		return calls.get(connection);
	}

	synchronized void added(ConnectionService service, Conferenceable endpoint) {
		if (calls.containsKey(endpoint)) return;
		Call call = new Call(this, service, endpoint);
		calls.put(endpoint, call);
		refreshRelations();
		if (screen == null) {
			Intent intent = new Intent(InCallService.SERVICE_INTERFACE).setPackage(context.getPackageName());
			for (ResolveInfo ri : context.getPackageManager().queryIntentServices(intent, PackageManager.GET_META_DATA)) {
				ServiceInfo si = ri.serviceInfo;
				if (!usable(si, BIND_IN_CALL) || si.metaData == null
						|| !si.metaData.getBoolean(TelecomManager.METADATA_INCLUDE_SELF_MANAGED_CALLS)) continue;
				screen = new Screen();
				intent.setComponent(new ComponentName(si.packageName, si.name));
				if (!context.bindService(intent, screen, Context.BIND_AUTO_CREATE)) screen = null;
				break;
			}
		} else if (screen.service != null) {
			screen.service.add(call);
		}
	}

	synchronized void refreshRelations() {
		for (Call call : calls.values()) call.refreshRelations();
	}

	synchronized void removed(Conferenceable endpoint) {
		Call call = calls.remove(endpoint);
		if (call == null) return;
		call.detach(() -> {
			Looper main = Looper.getMainLooper();
			if (main != null && main != Looper.myLooper()) new Handler(main).post(() -> dismiss(call));
			else dismiss(call);
		});
		refreshRelations();
		for (Provider p : new ArrayList<>(providers.values())) p.releaseIfIdle();
	}

	private synchronized void dismiss(Call call) {
		if (screen != null && screen.service != null) screen.service.remove(call);
		if (calls.isEmpty() && screen != null && (screen.service == null || screen.service.getCalls().isEmpty())) {
			Screen old = screen;
			screen = null;
			context.unbindService(old);
		}
	}

	private void requestFocus(ConnectionService service) {
		if (focusOwner == service) return;
		if (focusOwner == null) {
			focusOwner = service;
			service.onConnectionServiceFocusGained();
		} else {
			boolean alreadyRequested = waitingForFocus != null;
			waitingForFocus = service;
			if (!alreadyRequested) focusOwner.onConnectionServiceFocusLost();
		}
	}

	synchronized void focusReleased(ConnectionService service) {
		if (focusOwner != service) return;
		focusOwner = null;
		ConnectionService next = waitingForFocus;
		waitingForFocus = null;
		if (next != null) requestFocus(next);
	}

	private void releaseFocus(ConnectionService service) {
		if (waitingForFocus == service) waitingForFocus = null;
		if (focusOwner == service) {
			if (waitingForFocus == null) service.onConnectionServiceFocusLost();
			focusReleased(service);
		}
	}

	private final class Screen implements ServiceConnection {
		InCallService service;
		@Override public void onServiceConnected(ComponentName name, IBinder binder) {
			synchronized (LocalTelecom.this) {
				if (this != screen) return;
				if (!(binder instanceof InCallService.LocalBinder)) {
					onNullBinding(name);
					return;
				}
				service = ((InCallService.LocalBinder) binder).service();
				for (Call call : new ArrayList<>(calls.values())) service.add(call);
			}
		}
		@Override public void onNullBinding(ComponentName name) {
			synchronized (LocalTelecom.this) {
				if (screen == this) {
					screen = null;
					context.unbindService(this);
				}
			}
		}
		@Override public void onServiceDisconnected(ComponentName name) {
			synchronized (LocalTelecom.this) { service = null; }
		}
	}

	private final class Provider implements ServiceConnection {
		final ComponentName name;
		final List<Runnable> pending = new ArrayList<>();
		ConnectionService service;
		int creating;

		Provider(ComponentName name) { this.name = name; }

		void submit(ConnectionRequest request, boolean incoming) {
			if (service == null) {
				pending.add(() -> submit(request, incoming));
				return;
			}
			PhoneAccountHandle handle = request.getAccountHandle();
			creating++;
			try {
				if (!permitted(handle, incoming)) {
					if (incoming) service.onCreateIncomingConnectionFailed(handle, request);
					else service.onCreateOutgoingConnectionFailed(handle, request);
					return;
				}
				Connection c = incoming ? service.onCreateIncomingConnection(handle, request)
						: service.onCreateOutgoingConnection(handle, request);
				if (c == null || c.getState() == Connection.STATE_DISCONNECTED) return;
				c.setCallDirection(incoming ? Call.Details.DIRECTION_INCOMING : Call.Details.DIRECTION_OUTGOING);
				c.setConnectionProperties(c.getConnectionProperties() | Connection.PROPERTY_SELF_MANAGED);
				c.setAudioModeIsVoip(true);
				service.addConnection(handle, request.getTelecomCallId(), c);
				service.onCreateConnectionComplete(c);
				if (incoming && c.getState() == Connection.STATE_RINGING) c.onShowIncomingCallUi();
			} finally {
				creating--;
				releaseIfIdle();
			}
		}

		@Override public void onServiceConnected(ComponentName component, IBinder binder) {
			synchronized (LocalTelecom.this) {
				if (providers.get(name) != this) return;
				if (!(binder instanceof ConnectionService.LocalBinder)) {
					onNullBinding(name);
					return;
				}
				service = ((ConnectionService.LocalBinder) binder).service();
				service.localTelecom = LocalTelecom.this;
				requestFocus(service);
				for (Runnable task : new ArrayList<>(pending)) task.run();
				pending.clear();
				releaseIfIdle();
			}
		}

		void releaseIfIdle() {
			if (service != null && creating == 0 && pending.isEmpty() && service.getAllConnections().isEmpty()
					&& service.getAllConferences().isEmpty() && providers.remove(name, this)) {
				releaseFocus(service);
				service.localTelecom = null;
				context.unbindService(this);
			}
		}

		@Override public void onServiceDisconnected(ComponentName component) {
			synchronized (LocalTelecom.this) {
				if (!providers.remove(name, this)) return;
				if (service != null) {
					releaseFocus(service);
					service.localTelecom = null;
					for (Connection c : new ArrayList<>(service.getAllConnections())) removed(c);
					for (Conference c : new ArrayList<>(service.getAllConferences())) removed(c);
				}
				context.unbindService(this);
			}
		}
		@Override public void onNullBinding(ComponentName component) { onServiceDisconnected(component); }
	}
}
