package android.app;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.Intent;
import android.content.IntentSender;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Parcelable;
import java.lang.ref.WeakReference;
import java.util.WeakHashMap;

public class PendingIntent implements Parcelable {
	public static final int FLAG_ONE_SHOT = 1 << 30;
	public static final int FLAG_NO_CREATE = 1 << 29;
	public static final int FLAG_CANCEL_CURRENT = 1 << 28;
	public static final int FLAG_UPDATE_CURRENT = 1 << 27;
	public static final int FLAG_IMMUTABLE = 1 << 26;
	public static final int FLAG_MUTABLE = 1 << 25;
	public static final int FLAG_ALLOW_UNSAFE_IMPLICIT_INTENT = 1 << 24;

	private static final int ACTIVITY = 0, SERVICE = 1, BROADCAST = 2, ACTIVITY_RESULT = 3, FOREGROUND_SERVICE = 4;

	/* API 31 */
	public boolean isActivity() {
		return key.type == ACTIVITY;
	}

	public boolean isBroadcast() {
		return key.type == BROADCAST;
	}

	public boolean isForegroundService() {
		return key.type == FOREGROUND_SERVICE;
	}

	public boolean isService() {
		return key.type == SERVICE;
	}

	private PendingIntent(Key key) {
		this.key = key;
	}

	/* Extras do not participate in Intent.filterEquals(). For activity results
	 * the host identifies the same recipient across configuration changes. */
	private static final class Key {
		final int type;
		final int requestCode;
		final Intent requestIntent;
		final int flags;
		final Activity.ResultHost resultHost;

		Key(int type, int requestCode, Intent requestIntent, int flags, Activity.ResultHost resultHost) {
			this.type = type;
			this.requestCode = requestCode;
			this.requestIntent = requestIntent;
			this.flags = flags;
			this.resultHost = resultHost;
		}

		@Override
		public boolean equals(Object otherObj) {
			if (!(otherObj instanceof Key))
				return false;
			Key other = (Key)otherObj;
			if (type != other.type || requestCode != other.requestCode || flags != other.flags || resultHost != other.resultHost)
				return false;
			if (requestIntent != other.requestIntent) {
				if (requestIntent != null) {
					if (!requestIntent.filterEquals(other.requestIntent))
						return false;
				} else if (other.requestIntent != null) {
					return false;
				}
			}
			return true;
		}

		@Override
		public int hashCode() {
			int hash = 7;
			hash = (hash * 31) + flags;
			hash = (hash * 31) + requestCode;
			if (requestIntent != null)
				hash = (hash * 31) + requestIntent.filterHashCode();
			hash = (hash * 31) + type;
			hash = (hash * 31) + System.identityHashCode(resultHost);
			return hash;
		}
	}

	/* The token keeps its key alive. The index itself must not retain an
	 * activity, an installer payload or an expired token. */
	private static final WeakHashMap<Key, WeakReference<PendingIntent>> sRecords = new WeakHashMap<>();

	private final Key key;
	private boolean canceled;

	/* AOSP PendingIntentController.getIntentSender(): an existing PendingIntent is returned
	 * (FLAG_UPDATE_CURRENT replaces its extras with the new intent's), FLAG_CANCEL_CURRENT cancels
	 * it and makes a new one, FLAG_NO_CREATE returns null instead of making one */
	private static PendingIntent getIntentSender(int type, int requestCode, Intent intent, int flags) {
		return getIntentSender(type, requestCode, intent, flags, null);
	}

	private static PendingIntent getIntentSender(int type, int requestCode, Intent intent, int flags, Activity.ResultHost host) {
		final boolean noCreate = (flags & FLAG_NO_CREATE) != 0;
		final boolean cancelCurrent = (flags & FLAG_CANCEL_CURRENT) != 0;
		final boolean updateCurrent = (flags & FLAG_UPDATE_CURRENT) != 0;
		flags &= ~(FLAG_NO_CREATE | FLAG_CANCEL_CURRENT | FLAG_UPDATE_CURRENT);
		Key key = new Key(type, requestCode, intent == null ? null : new Intent(intent), flags, host);
		synchronized (sRecords) {
			WeakReference<PendingIntent> ref = sRecords.get(key);
			PendingIntent rec = ref != null ? ref.get() : null;
			if (rec != null) {
				if (!cancelCurrent) {
					if (updateCurrent && rec.key.requestIntent != null) {
						Bundle extras = intent != null ? intent.getExtras() : null;
						rec.key.requestIntent.replaceExtras(extras != null ? new Bundle(extras) : null);
					}
					return rec;
				}
				rec.cancelLocked();
			} else if (ref != null) {
				sRecords.remove(key);
			}
			if (noCreate)
				return rec;
			rec = new PendingIntent(key);
			sRecords.put(key, new WeakReference<>(rec));
			return rec;
		}
	}

	public static PendingIntent getBroadcast(Context context, int requestCode, Intent intent, int flags) {
		return getIntentSender(BROADCAST, requestCode, intent, flags);
	}

	/** @hide AOSP ActivityManagerService.isIntentSenderTargetedToPackage(): no intent may name both a package
	 * and a component */
	public boolean isTargetedToPackage() {
		Intent intent = key.requestIntent;
		return intent != null && !(intent.getPackage() != null && intent.getComponent() != null);
	}

	/* AOSP: getCachedInfo().isImmutable(), the record's FLAG_IMMUTABLE */
	public boolean isImmutable() {
		return (key.flags & FLAG_IMMUTABLE) != 0;
	}

	/** @hide AOSP asks the system server for it, ATL holds it */
	public Intent getIntent() {
		synchronized (sRecords) {
			return key.requestIntent != null ? new Intent(key.requestIntent) : null;
		}
	}

	public IntentSender getIntentSender() {
		return new IntentSender(this);
	}

	/* AOSP PendingIntent.send(Context, int, Intent): the system fills the extras of the given intent into the
	 * stored one (Intent.fillIn() always merges extras) */
	public void send(Context context, int code, Intent intent) throws CanceledException {
		send(context, code, intent, null, null, null, null);
	}

	/* AOSP OnFinished: called by the system once the send is done (FinishedDispatcher, on the handler if given) */
	public interface OnFinished {
		void onSendFinished(PendingIntent pendingIntent, Intent intent, int resultCode, String resultData, Bundle resultExtras);
	}

	public void send(int code, OnFinished onFinished, android.os.Handler handler) throws CanceledException {
		send(null, code, null, onFinished, handler, null, null);
	}

	public void send(Context context, int code, Intent intent, OnFinished onFinished, android.os.Handler handler) throws CanceledException {
		send(context, code, intent, onFinished, handler, null, null);
	}

	public void send(Context context, int code, Intent intent, OnFinished onFinished, android.os.Handler handler, String requiredPermission) throws CanceledException {
		send(context, code, intent, onFinished, handler, requiredPermission, null);
	}

	/* AOSP: the system's PendingIntentRecord.sendInner() fills the intent in and starts it; afterwards it calls the
	 * finished receiver: for an activity or service with result code 0, for a broadcast (sent ordered with the
	 * code as initial result) with the final result, here the initial code as ATL's broadcasts are not ordered.
	 * ATL grants every permission, so requiredPermission does not filter. */
	public void send(Context context, int code, Intent intent, final OnFinished onFinished, android.os.Handler handler, String requiredPermission, Bundle options) throws CanceledException {
		Intent filled = prepareIntent(intent, 0, 0);
		dispatch(filled, code, options);
		if (onFinished != null) {
			final Intent finalIntent = new Intent(filled);
			final int resultCode = isBroadcast() ? code : 0;
			Runnable r = new Runnable() {
				@Override
				public void run() {
					onFinished.onSendFinished(PendingIntent.this, finalIntent, resultCode, null, null);
				}
			};
			if (handler == null)
				r.run();
			else
				handler.post(r);
		}
	}

	/* AOSP PendingIntent.send(int): send(null, code, null, null, null, null) */
	public void send(int code) throws CanceledException {
		send(null, code, null, null, null, null, null);
	}

	public void send() throws CanceledException {
		send(0);
	}

	public void send(Bundle options) throws CanceledException {
		send(null, 0, null, null, null, null, options);
	}

	/** @hide AOSP: Activity.createPendingResult(); the PendingIntent delivers a result to the activity */
	static PendingIntent getActivityResult(Activity.ResultHost host, int requestCode, Intent data, int flags) {
		return getIntentSender(ACTIVITY_RESULT, requestCode, data, flags, host);
	}

	/* Claim a one-shot token and snapshot its creator's data atomically.
	 * Activity.startIntentSenderForResult() must use the same path as send(). */
	Intent prepareIntent(Intent fillIn, int flagsMask, int flagsValues) throws CanceledException {
		Intent out;
		synchronized (sRecords) {
			if (canceled)
				throw new CanceledException();
			if ((key.flags & FLAG_ONE_SHOT) != 0)
				cancelLocked();
			out = key.requestIntent == null ? new Intent() : new Intent(key.requestIntent);
		}
		if (!isImmutable()) {
			if (fillIn != null)
				out.fillIn(fillIn, key.flags);
			flagsMask &= ~Intent.IMMUTABLE_FLAGS;
			out.setFlags((out.getFlags() & ~flagsMask) | (flagsValues & flagsMask));
		}
		return out;
	}

	private void dispatch(Intent intent, int resultCode, Bundle options) throws CanceledException {
		if (key.type == ACTIVITY_RESULT) {
			Activity owner = key.resultHost.owner;
			if (owner == null)
				throw new CanceledException();
			owner.deliverPendingResult(key.requestCode, resultCode, intent);
			return;
		}
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		if (isActivity()) {
			context.startActivity(intent, options);
		} else if (isForegroundService()) {
			context.startForegroundService(intent);
		} else if (isService()) {
			context.startService(intent);
		} else if (isBroadcast()) {
			context.sendBroadcastWithResultCode(intent, resultCode);
		}
	}

	public static PendingIntent getActivity(Context context, int requestCode, Intent intent, int flags) {
		return getIntentSender(ACTIVITY, requestCode, intent, flags);
	}

	/* AOSP: the options are kept by the system for the activity start; ATL starts without them */
	public static PendingIntent getActivity(Context context, int requestCode, Intent intent, int flags, Bundle options) {
		return getActivity(context, requestCode, intent, flags);
	}

	public static PendingIntent getActivities(Context context, int requestCode, Intent[] intents, int flags) {
		return getActivities(context, requestCode, intents, flags, null);
	}

	public static PendingIntent getService(Context context, int requestCode, Intent intent, int flags) {
		return getIntentSender(SERVICE, requestCode, intent, flags);
	}

	public static PendingIntent getActivities(Context context, int requestCode, Intent[] intents, int flags, Bundle options) {
		return getIntentSender(ACTIVITY, requestCode, intents[0], flags);
	}

	public String toString() {
		return "PendingIntent [requestCode=" + key.requestCode + ", intent=" + key.requestIntent + ", type="
		     + new String[] {"activity", "service", "broadcast", "activityResult", "foregroundService"}[key.type] + "]";
	}

	/* AOSP PendingIntentController.cancelIntentSender(): the PendingIntent is canceled and
	 * forgotten, a later get*() with the same arguments makes a new one */
	public void cancel() {
		synchronized (sRecords) {
			cancelLocked();
		}
	}

	private void cancelLocked() {
		canceled = true;
		WeakReference<PendingIntent> ref = sRecords.get(key);
		if (ref != null && ref.get() == this)
			sRecords.remove(key);
	}

	public static class CanceledException extends android.util.AndroidException {
		public CanceledException() {
		}

		public CanceledException(String name) {
			super(name);
		}

		public CanceledException(Exception cause) {
			super(cause);
		}
	}

	/* AOSP: deprecated name of getCreatorPackage() */
	@Deprecated
	public String getTargetPackage() {
		return getCreatorPackage();
	}

	public String getCreatorPackage() {
		return ATLLoadedApp.getPrimaryApplication().pkg.packageName;
	}

	public int getCreatorUid() {
		return ATLLoadedApp.getPrimaryApplication().pkg.applicationInfo.uid;
	}

	/* AOSP writes the binder of the system's PendingIntentRecord, so that every PendingIntent read back is the
	 * same one. ATL has no system server; the binder written here is a token of this very object, and a
	 * parcel is never read in another process (see Parcel.writeStrongBinder()). */
	private static class Token extends Binder {
		final PendingIntent target;

		Token(PendingIntent target) {
			this.target = target;
		}
	}

	private Token token;

	@Override
	public void writeToParcel(Parcel out, int flags) {
		synchronized (this) {
			if (token == null)
				token = new Token(this);
		}
		out.writeStrongBinder(token);
	}

	public static final Parcelable.Creator<PendingIntent> CREATOR = new Parcelable.Creator<PendingIntent>() {
		public PendingIntent createFromParcel(Parcel in) {
			IBinder b = in.readStrongBinder();
			return b instanceof Token ? ((Token)b).target : null;
		}

		public PendingIntent[] newArray(int size) {
			return new PendingIntent[size];
		}
	};

	public static PendingIntent getForegroundService(Context context, int requestCode, Intent intent, int flags) {
		return getIntentSender(FOREGROUND_SERVICE, requestCode, intent, flags);
	}
}
