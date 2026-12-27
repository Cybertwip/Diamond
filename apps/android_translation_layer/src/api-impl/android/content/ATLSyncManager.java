// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.accounts.Account;
import android.accounts.AccountManager;
import android.atl.ATLLoadedApp;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.content.res.TypedArray;
import android.content.res.XmlResourceParser;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
import android.util.Xml;
import com.android.internal.R;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.xmlpull.v1.XmlPullParser;

/* ATL hosts a package's adapters in its own process. Only the primary
 * process runs timers. One entry in the handler covers all deadlines. */
final class ATLSyncManager {
	private static final String TAG = "ATLSyncManager";
	private static final String ACTION = "android.content.SyncAdapter";
	private static final String PREFS = "atl_sync";
	private static final long BIND_TIMEOUT = 60000;
	private static ATLSyncManager instance;

	private final ATLLoadedApp app;
	private final Context context;
	private final Handler main = new Handler(Looper.getMainLooper());
	private final SharedPreferences preferences;
	private final Map<SyncAdapterType, ComponentName> adapters = new LinkedHashMap<>();
	private final List<Observer> observers = new ArrayList<>();
	private final List<Operation> work = new ArrayList<>();
	private final Runnable tick = this::runDue;
	private final SyncSchedule schedule;
	private int nextId;

	static synchronized ATLSyncManager get() {
		if (instance == null)
			instance = new ATLSyncManager(ATLLoadedApp.getPrimaryApplication());
		return instance;
	}

	static void resume(Context context) {
		if (!android.atl.ATLProcess.isSecondary() && context.getSharedPreferencesPath(PREFS).isFile())
			get();
	}

	private ATLSyncManager(ATLLoadedApp app) {
		this.app = app;
		context = app.getApplication();
		preferences = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
		SyncSchedule restored = null;
		try {
			String data = preferences.getString("schedule", null);
			if (data != null)
				restored = SyncSchedule.read(Base64.decode(data, Base64.DEFAULT));
		} catch (RuntimeException e) {
			Log.w(TAG, "Cannot read saved sync settings", e);
		}
		schedule = restored == null ? new SyncSchedule() : restored;
		PackageManager pm = context.getPackageManager();
		Intent query = new Intent(ACTION).setPackage(context.getPackageName());
		for (ResolveInfo match : pm.queryIntentServices(query, PackageManager.GET_META_DATA))
			register(pm, match.serviceInfo);
		arm();
	}

	private void register(PackageManager pm, ServiceInfo service) {
		if (service == null || !service.enabled || !context.getPackageName().equals(service.packageName))
			return;
		try (XmlResourceParser xml = service.loadXmlMetaData(pm, ACTION)) {
			if (xml == null)
				return;
			int event;
			do {
				event = xml.next();
			} while (event != XmlPullParser.START_TAG && event != XmlPullParser.END_DOCUMENT);
			if (!"sync-adapter".equals(xml.getName()))
				return;
			TypedArray a = pm.getResourcesForApplication(service.applicationInfo)
			                   .obtainAttributes(Xml.asAttributeSet(xml), R.styleable.SyncAdapter);
			try {
				SyncAdapterType type = new SyncAdapterType(
				    a.getString(R.styleable.SyncAdapter_contentAuthority),
				    a.getString(R.styleable.SyncAdapter_accountType),
				    a.getBoolean(R.styleable.SyncAdapter_userVisible, true),
				    a.getBoolean(R.styleable.SyncAdapter_supportsUploading, true),
				    a.getBoolean(R.styleable.SyncAdapter_isAlwaysSyncable, false),
				    a.getBoolean(R.styleable.SyncAdapter_allowParallelSyncs, false),
				    a.getString(R.styleable.SyncAdapter_settingsActivity), service.packageName);
				adapters.putIfAbsent(type, new ComponentName(service.packageName, service.name));
			} finally {
				a.recycle();
			}
		} catch (Exception e) {
			Log.w(TAG, "Cannot read sync adapter " + service.name, e);
		}
	}

	SyncAdapterType[] types() {
		return adapters.keySet().toArray(new SyncAdapterType[0]);
	}

	private void save() {
		preferences.edit().putString("schedule", Base64.encodeToString(schedule.save(), Base64.NO_WRAP)).apply();
		arm();
	}

	private void arm() {
		main.removeCallbacks(tick);
		if (android.atl.ATLProcess.isSecondary())
			return;
		long next = Long.MAX_VALUE;
		for (SyncSchedule.Entry e : schedule.entries)
			if (schedule.enabled(e.sync.account, e.sync.authority))
				next = Math.min(next, e.next);
		if (next != Long.MAX_VALUE)
			main.postDelayed(tick, Math.max(0, next - System.currentTimeMillis()));
	}

	private synchronized void runDue() {
		long now = System.currentTimeMillis();
		boolean changed = false;
		for (SyncSchedule.Entry e : schedule.entries) {
			PeriodicSync s = e.sync;
			if (e.next <= now && schedule.enabled(s.account, s.authority)) {
				e.advance(now);
				changed = true;
				request(s.account, s.authority, s.extras, true);
			}
		}
		if (changed)
			save();
		else
			arm();
	}

	synchronized void periodic(Account account, String authority, Bundle extras, long period, long flex) {
		schedule.put(account, authority, extras, period, flex, System.currentTimeMillis());
		settingsChanged();
	}

	synchronized void remove(Account account, String authority, Bundle extras) {
		if (schedule.remove(account, authority, extras)) {
			cancel(account, authority, extras);
			settingsChanged();
		}
	}

	synchronized List<PeriodicSync> periodic(Account account, String authority) {
		return schedule.get(account, authority);
	}

	synchronized boolean master() {
		return schedule.master;
	}

	synchronized void master(boolean enabled) {
		if (enabled != schedule.master) {
			schedule.master = enabled;
			settingsChanged();
		}
	}

	synchronized boolean automatic(Account account, String authority) {
		for (SyncSchedule.Settings s : schedule.settings)
			if (SyncSchedule.matches(account, authority, s.account, s.authority) && s.automatic)
				return true;
		return false;
	}

	synchronized void automatic(Account account, String authority, boolean enabled) {
		SyncSchedule.Settings s = schedule.settings(account, authority, true);
		if (s.automatic != enabled) {
			s.automatic = enabled;
			settingsChanged();
			if (enabled && schedule.enabled(account, authority))
				request(account, authority, new Bundle(), false);
		}
	}

	synchronized int syncable(Account account, String authority) {
		for (SyncSchedule.Settings s : schedule.settings)
			if (SyncSchedule.matches(account, authority, s.account, s.authority) && s.syncable >= 0)
				return s.syncable;
		for (SyncAdapterType t : adapters.keySet())
			if (t.authority.equals(authority) && (account == null || t.accountType.equals(account.type)) && t.isAlwaysSyncable())
				return 1;
		return -1;
	}

	synchronized void syncable(Account account, String authority, int value) {
		SyncSchedule.Settings s = schedule.settings(account, authority, true);
		int normalized = Integer.compare(value, 0);
		if (s.syncable != normalized) {
			s.syncable = normalized;
			settingsChanged();
		}
	}

	private void settingsChanged() {
		save();
		notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_SETTINGS);
	}

	private static final class Observer {
		final int mask;
		final SyncStatusObserver callback;

		Observer(int mask, SyncStatusObserver callback) {
			this.mask = mask;
			this.callback = callback;
		}
	}

	synchronized Object listen(int mask, SyncStatusObserver callback) {
		Observer observer = new Observer(mask, callback);
		observers.add(observer);
		return observer;
	}

	synchronized void unlisten(Object handle) {
		observers.remove(handle);
	}

	private void notifyObservers(int mask) {
		for (Observer observer : observers) {
			int which = observer.mask & mask;
			if (which == 0)
				continue;
			main.post(() -> {
				synchronized (ATLSyncManager.this) {
					if (!observers.contains(observer))
						return;
				}
				observer.callback.onStatusChanged(which);
			});
		}
	}

	void request(Account account, String authority, Bundle extras, boolean periodic) {
		Bundle copy = extras == null ? new Bundle() : new Bundle(extras);
		ContentResolver.validateSyncExtrasBundle(copy);
		for (Map.Entry<SyncAdapterType, ComponentName> entry : adapters.entrySet()) {
			SyncAdapterType type = entry.getKey();
			if ((authority != null && !type.authority.equals(authority))
			    || (account != null && !type.accountType.equals(account.type)))
				continue;
			Account[] accounts = account == null ? AccountManager.get(context).getAccountsByType(type.accountType)
			                                     : new Account[] {account};
			for (Account target : accounts)
				enqueue(new Operation(target, type, entry.getValue(), new Bundle(copy), periodic));
		}
	}

	private synchronized void enqueue(Operation op) {
		if (syncable(op.account, op.type.authority) == 0)
			return;
		if (!op.extras.getBoolean(ContentResolver.SYNC_EXTRAS_MANUAL)
		    && !op.extras.getBoolean(ContentResolver.SYNC_EXTRAS_IGNORE_SETTINGS)
		    && !op.extras.getBoolean(ContentResolver.SYNC_EXTRAS_INITIALIZE)
		    && !schedule.enabled(op.account, op.type.authority))
			return;
		for (Operation other : work)
			if (other.info == null && op.sameRequest(other))
				return;
		work.add(op);
		notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING);
		dispatch();
	}

	/* Preserve ordering for a serial adapter, allow parallel accounts only
	 * for a service that opted into it. These callbacks all run on main. */
	private void dispatch() {
		for (Operation op : work) {
			if (op.binding || op.cancelled)
				continue;
			boolean busy = false;
			for (Operation running : work) {
				if (running.binding && running.component.equals(op.component)
				    && (!op.type.allowParallelSyncs() || running.account.equals(op.account))) {
					busy = true;
					break;
				}
			}
			if (!busy) {
				op.binding = true;
				main.post(op::bind);
			}
		}
	}

	synchronized boolean has(Account account, String authority, boolean active) {
		for (Operation op : work)
			if (SyncSchedule.matches(account, authority, op.account, op.type.authority) && (op.info != null) == active)
				return true;
		return false;
	}

	synchronized List<SyncInfo> current() {
		boolean includeAccount = context.checkCallingOrSelfPermission(android.Manifest.permission.GET_ACCOUNTS)
		                         == PackageManager.PERMISSION_GRANTED;
		List<SyncInfo> result = new ArrayList<>();
		for (Operation op : work) {
			SyncInfo info = op.info;
			if (info != null)
				result.add(includeAccount ? new SyncInfo(info)
				    : SyncInfo.createAccountRedacted(info.authorityId, info.authority, info.startTime));
		}
		return result;
	}

	synchronized void cancel(Account account, String authority, Bundle periodicExtras) {
		for (Operation op : new ArrayList<>(work)) {
			if (!SyncSchedule.matches(account, authority, op.account, op.type.authority)
			    || (periodicExtras != null && (!op.periodic || !PeriodicSync.syncExtrasEquals(periodicExtras, op.extras))))
				continue;
			op.cancelled = true;
			if (op.worker == null)
				op.done();
			else
				main.post(op::interrupt);
		}
	}

	private final class Operation implements ServiceConnection {
		final Account account;
		final SyncAdapterType type;
		final ComponentName component;
		final Bundle extras;
		final boolean periodic;
		final Runnable timeout = this::done;
		boolean binding;
		boolean bound;
		volatile boolean cancelled;
		SyncInfo info;
		AbstractThreadedSyncAdapter adapter;
		Thread worker;

		Operation(Account account, SyncAdapterType type, ComponentName component, Bundle extras, boolean periodic) {
			this.account = account;
			this.type = type;
			this.component = component;
			this.extras = extras;
			this.periodic = periodic;
		}

		boolean sameRequest(Operation other) {
			return periodic == other.periodic && type.equals(other.type) && account.equals(other.account)
			    && PeriodicSync.syncExtrasEquals(extras, other.extras);
		}

		void bind() {
			synchronized (ATLSyncManager.this) {
				if (!work.contains(this))
					return;
				try {
					bound = app.startOrBindService(new Intent(ACTION).setComponent(component), this) != null;
				} catch (SecurityException e) {
					Log.w(TAG, "Cannot bind sync adapter " + component, e);
				}
				if (bound)
					main.postDelayed(timeout, BIND_TIMEOUT);
				else
					done();
			}
		}

		@Override
		public void onNullBinding(ComponentName name) {
			done();
		}

		@Override
		public void onServiceConnected(ComponentName name, IBinder service) {
			synchronized (ATLSyncManager.this) {
				main.removeCallbacks(timeout);
				if (!work.contains(this) || !(service instanceof AbstractThreadedSyncAdapter.SyncAdapterBinder)
				    || (periodic && !schedule.enabled(account, type.authority))) {
					done();
					return;
				}
				adapter = ((AbstractThreadedSyncAdapter.SyncAdapterBinder)service).getSyncAdapter();
				info = new SyncInfo(++nextId, account, type.authority, SystemClock.elapsedRealtime());
				worker = new Thread(this::perform, "SyncAdapterThread-" + nextId);
				notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING | ContentResolver.SYNC_OBSERVER_TYPE_ACTIVE);
				worker.start();
			}
		}

		void perform() {
			SyncResult result = new SyncResult();
			try {
				if (cancelled)
					return;
				if (adapter.autoInitialize && extras.getBoolean(ContentResolver.SYNC_EXTRAS_INITIALIZE)) {
					if (syncable(account, type.authority) < 0)
						syncable(account, type.authority, 1);
					return;
				}
				try (ContentProviderClient provider = context.getContentResolver().acquireContentProviderClient(type.authority)) {
					if (provider != null && !cancelled)
						adapter.onPerformSync(account, new Bundle(extras), type.authority, provider, result);
				}
			} catch (SecurityException e) {
				adapter.onSecurityException(account, extras, type.authority, result);
			} catch (RuntimeException e) {
				Log.e(TAG, "Sync failed for " + type.authority, e);
			} finally {
				main.post(this::done);
			}
		}

		void interrupt() {
			if (worker.isAlive())
				adapter.cancel(worker);
		}

		void done() {
			synchronized (ATLSyncManager.this) {
				if (!work.remove(this))
					return;
				main.removeCallbacks(timeout);
				if (bound)
					app.unbindService(this);
				notifyObservers(info == null ? ContentResolver.SYNC_OBSERVER_TYPE_PENDING : ContentResolver.SYNC_OBSERVER_TYPE_ACTIVE);
				dispatch();
			}
		}
	}
}
