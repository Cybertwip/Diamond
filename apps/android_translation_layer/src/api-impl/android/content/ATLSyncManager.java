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
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;
import java.util.function.Consumer;
import java.util.function.LongSupplier;
import org.xmlpull.v1.XmlPullParser;

/* ATL hosts a package's adapters in its own process. Only the primary
 * process runs timers. One entry in the handler covers all deadlines. */
final class ATLSyncManager {
	private static final String TAG = "ATLSyncManager";
	private static final String ACTION = "android.content.SyncAdapter";
	private static final String PREFS = "atl_sync";
	private static final long BIND_TIMEOUT = 60000;
	private static final long LOCAL_SYNC_DELAY = 30000;
	private static volatile ATLSyncManager instance;

	private final Context context;
	private final LongSupplier clock;
	private final BiFunction<Intent, ServiceConnection, ComponentName> bindService;
	private final Consumer<ServiceConnection> unbindService;
	private final Handler main = new Handler(Looper.getMainLooper());
	private final SharedPreferences preferences;
	private final Map<SyncAdapterType, ComponentName> adapters;
	private final List<Observer> observers = new ArrayList<>();
	private final List<Operation> work = new ArrayList<>();
	private final Runnable tick = this::runDue;
	private final SyncSchedule schedule;
	private int nextId;

	static synchronized ATLSyncManager get() {
		if (instance == null) {
			ATLLoadedApp app = ATLLoadedApp.getPrimaryApplication();
			Context context = app.getApplication();
			// Attaching the application can already have restored the schedule.
			if (instance == null)
				instance = new ATLSyncManager(context, discover(context), System::currentTimeMillis,
				    app::startOrBindService, app::unbindService);
		}
		return instance;
	}

	static void resume(Context context) {
		if (!android.atl.ATLProcess.isSecondary() && context.getSharedPreferencesPath(PREFS).isFile())
			get();
	}

	ATLSyncManager withPermission(String permission) {
		context.enforceCallingOrSelfPermission(permission, null);
		return this;
	}

	/* resume() restores existing settings. Don't load an application or query
	 * its account store on the caller's thread for ordinary provider changes. */
	static void localChanges(Collection<String> authorities) {
		ATLSyncManager manager = instance;
		if (manager != null && !android.atl.ATLProcess.isSecondary())
			manager.scheduleUploads(authorities);
	}

	ATLSyncManager(Context context, Map<SyncAdapterType, ComponentName> adapters, LongSupplier clock,
	               BiFunction<Intent, ServiceConnection, ComponentName> bindService,
	               Consumer<ServiceConnection> unbindService) {
		this.context = context;
		this.adapters = new LinkedHashMap<>(adapters);
		this.clock = clock;
		this.bindService = bindService;
		this.unbindService = unbindService;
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
		arm();
	}

	private static Map<SyncAdapterType, ComponentName> discover(Context context) {
		Map<SyncAdapterType, ComponentName> adapters = new LinkedHashMap<>();
		PackageManager pm = context.getPackageManager();
		Intent query = new Intent(ACTION).setPackage(context.getPackageName());
		for (ResolveInfo match : pm.queryIntentServices(query, PackageManager.GET_META_DATA)) {
			ServiceInfo service = match.serviceInfo;
			if (service != null && service.enabled && context.getPackageName().equals(service.packageName))
				register(adapters, pm, service);
		}
		return adapters;
	}

	private static void register(Map<SyncAdapterType, ComponentName> adapters, PackageManager pm, ServiceInfo service) {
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

	private synchronized void scheduleUploads(Collection<String> authorities) {
		if (!schedule.master || adapters.isEmpty())
			return;
		boolean changed = false;
		long deadline = SyncSchedule.after(clock.getAsLong(), LOCAL_SYNC_DELAY);
		for (SyncSchedule.Settings s : schedule.settings) {
			if (s.uploadAt != 0 || !s.automatic || s.syncable == 0 || !authorities.contains(s.authority))
				continue;
			for (SyncAdapterType type : adapters.keySet()) {
				if (type.authority.equals(s.authority) && type.accountType.equals(s.account.type) && type.supportsUploading()) {
					// Keep the first deadline even if the provider is continuously updated.
					s.uploadAt = deadline;
					changed = true;
					break;
				}
			}
		}
		if (changed) {
			save();
			notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING);
		}
	}

	private void arm() {
		main.removeCallbacks(tick);
		long now = clock.getAsLong();
		long next = dispatch(now);
		if (android.atl.ATLProcess.isSecondary())
			return;
		for (SyncSchedule.Entry e : schedule.entries)
			if (schedule.enabled(e.sync.account, e.sync.authority))
				next = Math.min(next, e.next);
		for (SyncSchedule.Settings s : schedule.settings)
			if (s.uploadAt != 0 && schedule.master && s.automatic && s.syncable != 0)
				next = Math.min(next, Math.max(s.uploadAt, s.readyAt()));
		if (next != Long.MAX_VALUE)
			main.postDelayed(tick, Math.max(0, next - now));
	}

	synchronized void runDue() {
		long now = clock.getAsLong();
		boolean changed = false;
		for (SyncSchedule.Settings s : schedule.settings) {
			if (s.uploadAt == 0 || s.uploadAt > now || s.readyAt() > now
			    || !schedule.master || !s.automatic || s.syncable == 0)
				continue;
			s.uploadAt = 0;
			changed = true;
			Bundle extras = new Bundle();
			extras.putBoolean(ContentResolver.SYNC_EXTRAS_UPLOAD, true);
			request(s.account, s.authority, extras, false, true);
		}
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
		schedule.put(account, authority, extras, period, flex, clock.getAsLong());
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
			if (enabled)
				for (SyncSchedule.Settings s : schedule.settings)
					if (s.automatic && s.syncable != 0)
						request(s.account, s.authority, new Bundle(), false);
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
			if (normalized > 0 && schedule.enabled(account, authority))
				request(account, authority, new Bundle(), false);
		}
	}

	private void settingsChanged() {
		boolean removed = false;
		for (SyncSchedule.Settings s : schedule.settings) {
			if (s.uploadAt != 0 && (!schedule.master || !s.automatic || s.syncable == 0)) {
				s.uploadAt = 0;
				removed = true;
			}
		}
		for (Operation op : new ArrayList<>(work))
			if (op.worker == null && !op.allowed())
				op.done();
		if (removed)
			notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING);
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
		request(account, authority, extras, periodic, false);
	}

	private void request(Account account, String authority, Bundle extras, boolean periodic, boolean localChange) {
		Bundle copy = extras == null ? new Bundle() : new Bundle(extras);
		ContentResolver.validateSyncExtrasBundle(copy);
		if (copy.getBoolean(ContentResolver.SYNC_EXTRAS_MANUAL)) {
			copy.putBoolean(ContentResolver.SYNC_EXTRAS_IGNORE_SETTINGS, true);
			copy.putBoolean(ContentResolver.SYNC_EXTRAS_IGNORE_BACKOFF, true);
		}
		for (Map.Entry<SyncAdapterType, ComponentName> entry : adapters.entrySet()) {
			SyncAdapterType type = entry.getKey();
			if ((authority != null && !type.authority.equals(authority))
			    || (account != null && !type.accountType.equals(account.type))
			    || (copy.getBoolean(ContentResolver.SYNC_EXTRAS_UPLOAD) && !type.supportsUploading()))
				continue;
			Account[] accounts = account == null ? AccountManager.get(context).getAccountsByType(type.accountType)
			                                     : new Account[] {account};
			for (Account target : accounts)
				enqueue(new Operation(target, type, entry.getValue(), new Bundle(copy), periodic ? copy : null, localChange));
		}
	}

	private synchronized void enqueue(Operation op) {
		if (!op.allowed())
			return;
		for (Operation other : work)
			if (other.info == null && op.sameRequest(other))
				return;
		work.add(op);
		notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING);
		arm();
	}

	/* Preserve ordering for a serial adapter, allow parallel accounts only
	 * for a service that opted into it. These callbacks all run on main. */
	private long dispatch(long now) {
		long next = Long.MAX_VALUE;
		for (Operation op : work) {
			if (op.binding || op.cancelled)
				continue;
			long readyAt = op.readyAt();
			if (readyAt > now) {
				next = Math.min(next, readyAt);
				continue;
			}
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
		return next;
	}

	synchronized boolean has(Account account, String authority, boolean active) {
		if (!active)
			for (SyncSchedule.Settings s : schedule.settings)
				if (s.uploadAt != 0 && SyncSchedule.matches(account, authority, s.account, s.authority))
					return true;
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
		boolean removed = false;
		if (periodicExtras == null) {
			for (SyncSchedule.Settings s : schedule.settings) {
				if (s.uploadAt != 0 && SyncSchedule.matches(account, authority, s.account, s.authority)) {
					s.uploadAt = 0;
					removed = true;
				}
			}
		}
		for (Operation op : new ArrayList<>(work)) {
			if (op.cancelled || !SyncSchedule.matches(account, authority, op.account, op.type.authority)
			    || (periodicExtras != null && (op.periodicExtras == null
			        || !PeriodicSync.syncExtrasEquals(periodicExtras, op.periodicExtras))))
				continue;
			op.cancelled = true;
			if (op.worker == null)
				op.done();
			else
				main.post(op::interrupt);
		}
		if (removed) {
			save();
			notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING);
		}
	}

	private final class Operation implements ServiceConnection {
		final Account account;
		final SyncAdapterType type;
		final ComponentName component;
		final Bundle extras;
		final Bundle periodicExtras;
		final boolean localChange;
		final Runnable timeout = this::done;
		boolean binding;
		boolean bound;
		volatile boolean cancelled;
		SyncInfo info;
		AbstractThreadedSyncAdapter adapter;
		Thread worker;
		boolean initialize;
		boolean fullRefresh;

		Operation(Account account, SyncAdapterType type, ComponentName component, Bundle extras,
		          Bundle periodicExtras, boolean localChange) {
			this.account = account;
			this.type = type;
			this.component = component;
			this.extras = extras;
			this.periodicExtras = periodicExtras;
			this.localChange = localChange;
		}

		boolean allowed() {
			int state = syncable(account, type.authority);
			return state != 0 && (state < 0 || extras.getBoolean(ContentResolver.SYNC_EXTRAS_IGNORE_SETTINGS)
			    || extras.getBoolean(ContentResolver.SYNC_EXTRAS_INITIALIZE) || schedule.enabled(account, type.authority));
		}

		long readyAt() {
			if (extras.getBoolean(ContentResolver.SYNC_EXTRAS_IGNORE_BACKOFF))
				return 0;
			SyncSchedule.Settings settings = schedule.settings(account, type.authority, false);
			return settings == null ? 0 : settings.readyAt();
		}

		boolean sameRequest(Operation other) {
			return (periodicExtras == null) == (other.periodicExtras == null)
			    && type.equals(other.type) && account.equals(other.account)
			    && PeriodicSync.syncExtrasEquals(extras, other.extras);
		}

		void bind() {
			synchronized (ATLSyncManager.this) {
				if (!work.contains(this))
					return;
				try {
					bound = bindService.apply(new Intent(ACTION).setComponent(component), this) != null;
				} catch (SecurityException e) {
					Log.w(TAG, "Cannot bind sync adapter " + component, e);
				}
				if (bound && !work.contains(this))
					unbindService.accept(this);
				else if (bound && worker == null)
					main.postDelayed(timeout, BIND_TIMEOUT);
				else if (!bound)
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
				if (worker != null || !work.contains(this))
					return;
				if (!(service instanceof AbstractThreadedSyncAdapter.SyncAdapterBinder) || !allowed()) {
					done();
					return;
				}
				adapter = ((AbstractThreadedSyncAdapter.SyncAdapterBinder)service).getSyncAdapter();
				initialize = extras.getBoolean(ContentResolver.SYNC_EXTRAS_INITIALIZE);
				if (!initialize && syncable(account, type.authority) < 0) {
					try {
						if (!adapter.onUnsyncableAccount()) {
							done();
							return;
						}
					} catch (RuntimeException e) {
						Log.w(TAG, "Cannot check account readiness for " + type.authority, e);
						done();
						return;
					}
					if (!work.contains(this))
						return;
					initialize = syncable(account, type.authority) < 0;
				}
				info = new SyncInfo(++nextId, account, type.authority, SystemClock.elapsedRealtime());
				worker = new Thread(this::perform, "SyncAdapterThread-" + nextId);
				notifyObservers(ContentResolver.SYNC_OBSERVER_TYPE_PENDING | ContentResolver.SYNC_OBSERVER_TYPE_ACTIVE);
				worker.start();
			}
		}

		void perform() {
			SyncResult result = new SyncResult();
			Bundle arguments = initialize ? new Bundle() : new Bundle(extras);
			if (initialize)
				arguments.putBoolean(ContentResolver.SYNC_EXTRAS_INITIALIZE, true);
			boolean delivered = false;
			try {
				if (cancelled)
					return;
				// A delayed edit may outlive its account. Consult the account
				// service on the worker, never in the provider's notifyChange().
				if (localChange && !java.util.Arrays.asList(AccountManager.get(context)
				    .getAccountsByType(type.accountType)).contains(account))
					return;
				if (adapter.autoInitialize && initialize) {
					synchronized (ATLSyncManager.this) {
						if (!cancelled && syncable(account, type.authority) < 0)
							syncable(account, type.authority, 1);
					}
					return;
				}
				try (ContentProviderClient provider = context.getContentResolver().acquireContentProviderClient(type.authority)) {
					if (provider != null && !cancelled) {
						adapter.onPerformSync(account, arguments, type.authority, provider, result);
						delivered = true;
					}
				}
			} catch (SecurityException e) {
				adapter.onSecurityException(account, arguments, type.authority, result);
			} catch (RuntimeException e) {
				Log.e(TAG, "Sync failed for " + type.authority, e);
			} finally {
				SyncResult completed = delivered ? result : null;
				main.post(() -> finish(completed));
			}
		}

		void interrupt() {
			if (worker.isAlive())
				adapter.cancel(worker);
		}

		void done() {
			finish(null);
		}

		void finish(SyncResult result) {
			synchronized (ATLSyncManager.this) {
				if (!work.remove(this))
					return;
				main.removeCallbacks(timeout);
				if (bound)
					unbindService.accept(this);
				notifyObservers(info == null ? ContentResolver.SYNC_OBSERVER_TYPE_PENDING : ContentResolver.SYNC_OBSERVER_TYPE_ACTIVE);
				if (!cancelled && result != null)
					handleResult(result);
				arm();
			}
		}

		void handleResult(SyncResult result) {
			boolean retry = shouldRetry(result, extras);
			SyncSchedule.Settings s = schedule.settings(account, type.authority, false);
			if (retry || result.delayUntil > 0 || (s != null && s.readyAt() != 0)) {
				if (s == null)
					s = schedule.settings(account, type.authority, true);
				s.completed(result, retry, clock.getAsLong());
				save();
			}
			if (retry) {
				Bundle again = new Bundle(extras);
				again.remove(ContentResolver.SYNC_EXTRAS_IGNORE_BACKOFF);
				again.remove(ContentResolver.SYNC_EXTRAS_SCHEDULE_AS_EXPEDITED_JOB);
				if (!result.syncAlreadyInProgress)
					again.remove(ContentResolver.SYNC_EXTRAS_UPLOAD);
				Operation op = new Operation(account, type, component, again, periodicExtras, localChange);
				op.fullRefresh = fullRefresh;
				enqueue(op);
			}
			if (result.fullSyncRequested && !fullRefresh) {
				Operation op = new Operation(account, type, component, new Bundle(), null, localChange);
				op.fullRefresh = true;
				enqueue(op);
			}
		}
	}

	static boolean shouldRetry(SyncResult result, Bundle extras) {
		if (result.syncAlreadyInProgress)
			return true;
		if (!result.hasError() || extras.getBoolean(ContentResolver.SYNC_EXTRAS_DO_NOT_RETRY))
			return false;
		if (extras.getBoolean(ContentResolver.SYNC_EXTRAS_UPLOAD))
			return true; // Retry an upload as a two-way sync.
		return !result.tooManyRetries && (result.hasSoftError() || result.madeSomeProgress());
	}
}
