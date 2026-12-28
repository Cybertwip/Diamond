package android.telecom;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.role.RoleManager;
import android.content.Context;
import android.net.Uri;
import android.os.Bundle;
import android.os.OutcomeReceiver;
import android.service.notification.StatusBarNotification;
import java.util.Objects;
import java.util.concurrent.Executor;

/** App-scoped self-managed accounts backed by the app's own ConnectionService. */
public class TelecomManager {
	public static final String EXTRA_PHONE_ACCOUNT_HANDLE = "android.telecom.extra.PHONE_ACCOUNT_HANDLE";
	public static final String EXTRA_START_CALL_WITH_VIDEO_STATE = "android.telecom.extra.START_CALL_WITH_VIDEO_STATE";
	public static final String EXTRA_INCOMING_VIDEO_STATE = "android.telecom.extra.INCOMING_VIDEO_STATE";
	public static final String EXTRA_INCOMING_CALL_EXTRAS = "android.telecom.extra.INCOMING_CALL_EXTRAS";
	public static final String EXTRA_OUTGOING_CALL_EXTRAS = "android.telecom.extra.OUTGOING_CALL_EXTRAS";
	public static final String METADATA_INCLUDE_SELF_MANAGED_CALLS = "android.telecom.INCLUDE_SELF_MANAGED_CALLS";

	private final LocalTelecom local;

	public TelecomManager() {
		local = LocalTelecom.get(android.app.ActivityThread.currentApplication());
	}

	TelecomManager(LocalTelecom local) {
		this.local = local;
	}

	public String getDefaultDialerPackage() {
		RoleManager roles = local.context.getSystemService(RoleManager.class);
		return roles != null && roles.isRoleHeld(RoleManager.ROLE_DIALER) ? local.context.getPackageName() : null;
	}

	public void registerPhoneAccount(PhoneAccount account) {
		local.register(Objects.requireNonNull(account));
	}

	public void unregisterPhoneAccount(PhoneAccountHandle handle) {
		local.unregister(Objects.requireNonNull(handle));
	}

	public void addNewIncomingCall(PhoneAccountHandle handle, Bundle extras) {
		Bundle request = extras == null ? new Bundle() : new Bundle(extras);
		local.request(handle, request.getParcelable(EXTRA_INCOMING_CALL_ADDRESS), request, true);
	}

	/* AOSP placeCall() -> TelecomServiceImpl.placeCall(): CALL_PHONE (or CALL_PRIVILEGED), else SecurityException; then
	 * Telecom places the call. ATL hands the number to the desktop's dialer (tel: link, OpenURI portal), as an
	 * ACTION_CALL intent (Context.startActivity()) */
	public void placeCall(android.net.Uri address, android.os.Bundle extras) {
		Context context = local.context;
		if (address != null && extras != null) {
			PhoneAccountHandle handle = extras.getParcelable(EXTRA_PHONE_ACCOUNT_HANDLE);
			PhoneAccount account = local.account(handle);
			if (account != null && account.isSelfManaged()) {
				local.request(handle, address, extras, false);
				return;
			}
		}
		if (context.checkSelfPermission(android.Manifest.permission.CALL_PHONE) != android.content.pm.PackageManager.PERMISSION_GRANTED
		    && context.checkSelfPermission("android.permission.CALL_PRIVILEGED") != android.content.pm.PackageManager.PERMISSION_GRANTED)
			throw new SecurityException("Package " + context.getPackageName() + " is not allowed to place phone calls");
		if (address == null) {
			android.util.Log.w("TelecomManager", "Cannot place call to empty address.");
			return;
		}
		android.app.Activity.nativeOpenURI(android.app.ContextImpl.desktopUri(address));
	}

	/* public extras keys of android.telecom.TelecomManager (values as in the SDK documentation) */
	public static final String EXTRA_INCOMING_CALL_ADDRESS = "android.telecom.extra.INCOMING_CALL_ADDRESS";
	public static final String EXTRA_UNKNOWN_CALL_HANDLE = "android.telecom.extra.UNKNOWN_CALL_HANDLE";

	// The modem reports call state without granting this process control of the call.
	public int getCallState() {
		int state = local.callState();
		return state == android.telephony.TelephonyManager.CALL_STATE_IDLE
				? android.telephony.TelephonyManager.getDefault().getCallState() : state;
	}

	public boolean isInCall() {
		return getCallState() != android.telephony.TelephonyManager.CALL_STATE_IDLE;
	}

	public boolean endCall() {
		// Android reserves the legacy endCall operation on self-managed calls for the system.
		if (local.context.checkSelfPermission("android.permission.ANSWER_PHONE_CALLS")
				!= android.content.pm.PackageManager.PERMISSION_GRANTED
				|| local.context.checkSelfPermission("android.permission.MODIFY_PHONE_STATE")
				!= android.content.pm.PackageManager.PERMISSION_GRANTED) return false;
		return local.endCall();
	}

	public PhoneAccount getPhoneAccount(PhoneAccountHandle account) {
		return local.account(account);
	}

	public java.util.List<PhoneAccountHandle> getCallCapablePhoneAccounts() {
		return local.handles(false, null);
	}

	public java.util.List<PhoneAccountHandle> getOwnSelfManagedPhoneAccounts() {
		return local.handles(true, null);
	}

	public PhoneAccountHandle getDefaultOutgoingPhoneAccount(String uriScheme) {
		java.util.List<PhoneAccountHandle> choices = local.handles(false, uriScheme);
		return choices.size() == 1 ? choices.get(0) : null;
	}

	public void cancelMissedCallsNotification() {
		if (!local.context.getPackageName().equals(getDefaultDialerPackage())
				&& local.context.checkSelfPermission("android.permission.MODIFY_PHONE_STATE")
				!= android.content.pm.PackageManager.PERMISSION_GRANTED) return;
		NotificationManager manager = local.context.getSystemService(NotificationManager.class);
		if (manager == null) return;
		for (StatusBarNotification sbn : manager.getActiveNotifications()) {
			if (local.context.getPackageName().equals(sbn.getPackageName())
					&& Notification.CATEGORY_MISSED_CALL.equals(sbn.getNotification().category))
				manager.cancel(sbn.getTag(), sbn.getId());
		}
	}

	public boolean isIncomingCallPermitted(PhoneAccountHandle phoneAccountHandle) {
		return local.permitted(phoneAccountHandle, true);
	}

	public boolean isOutgoingCallPermitted(PhoneAccountHandle phoneAccountHandle) {
		return local.permitted(phoneAccountHandle, false);
	}

	/* AOSP: null checks, then IllegalStateException when getTelecomService() is null */
	public void addCall(CallAttributes callAttributes, Executor executor, OutcomeReceiver<CallControl, CallException> pendingControl, CallControlCallback handshakes, CallEventCallback events) {
		Objects.requireNonNull(callAttributes);
		Objects.requireNonNull(executor);
		Objects.requireNonNull(pendingControl);
		Objects.requireNonNull(handshakes);
		Objects.requireNonNull(events);
		throw new IllegalStateException("Telecom service is not present");
	}

	/* AOSP TelecomManager.PRESENTATION_UNKNOWN */
	public static final int PRESENTATION_UNKNOWN = 3;
}
