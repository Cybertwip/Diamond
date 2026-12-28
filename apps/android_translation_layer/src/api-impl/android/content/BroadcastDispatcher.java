// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.app.BroadcastOptions;
import android.atl.ATLLoadedApp;
import android.atl.ATLLoadedAppManager;
import android.content.BroadcastReceiver.PendingResult;
import android.content.pm.PackageManager;
import android.content.pm.PackageParser;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.util.Slog;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** A snapshot of matching runtime and manifest receivers for one broadcast. */
final class BroadcastDispatcher {
	private static final String TAG = "BroadcastDispatcher";

	private static final class Delivery {
		final Context owner;
		final Handler handler;
		final int priority;
		final Supplier<BroadcastReceiver> receiver;

		Delivery(Context owner, Handler handler, int priority, Supplier<BroadcastReceiver> receiver) {
			this.owner = owner;
			this.handler = handler;
			this.priority = priority;
			this.receiver = receiver;
		}
	}

	private final Context sender;
	private final Intent intent;
	private final String[] permissions;
	private final String senderPackage;
	private final int senderUid;
	private final Handler main = new Handler(Looper.getMainLooper());
	private final ArrayList<Delivery> deliveries = new ArrayList<>();
	private Delivery last;
	private int index;

	BroadcastDispatcher(Context sender, Intent intent, String[] permissions, Bundle options) {
		this.sender = sender;
		this.intent = new Intent(intent);
		this.permissions = permissions;
		boolean share = sender != null && options != null && BroadcastOptions.fromBundle(options).isShareIdentityEnabled();
		senderPackage = share ? sender.getPackageName() : null;
		senderUid = share ? Process.myUid() : -1;
	}

	static boolean matches(IntentFilter filter, Intent intent) {
		return filter != null && intent.getAction() != null && filter.match(null, intent, false, TAG) >= 0;
	}

	private boolean allowed(Context owner, String senderPermission, boolean exported) {
		if (sender != null) {
			boolean samePackage = owner.getPackageName().equals(sender.getPackageName());
			if (!samePackage && (!exported || (senderPermission != null
			    && sender.checkSelfPermission(senderPermission) != PackageManager.PERMISSION_GRANTED)))
				return false;
		}
		if (permissions != null)
			for (String permission : permissions)
				if (permission != null && owner.checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED)
					return false;
		return true;
	}

	void addRegistered(ReceiverRegistry registry) {
		if (intent.getComponent() != null)
			return;
		for (ReceiverRegistry.Registration reg : registry) {
			if (!matches(reg.filter, intent))
				continue;
			Context owner = (Context) reg.owner;
			if (intent.getPackage() != null && !intent.getPackage().equals(owner.getPackageName()))
				continue;
			if (allowed(owner, reg.permission, (reg.flags & Context.RECEIVER_NOT_EXPORTED) == 0))
				deliveries.add(new Delivery(owner, reg.scheduler, reg.filter.getPriority(),
				    () -> registry.contains(reg) ? reg.receiver : null));
		}
	}

	void addManifest() {
		if ((intent.getFlags() & Intent.FLAG_RECEIVER_REGISTERED_ONLY) != 0)
			return;
		String pkg = intent.getComponent() != null ? intent.getComponent().getPackageName() : intent.getPackage();
		addManifest(pkg != null ? ATLLoadedAppManager.getAppFromPackageName(pkg) : ATLLoadedApp.getPrimaryApplication());
	}

	void addManifest(ATLLoadedApp target) {
		if (target == null || (intent.getFlags() & Intent.FLAG_RECEIVER_REGISTERED_ONLY) != 0)
			return;
		if (intent.getPackage() != null && !target.pkg.packageName.equals(intent.getPackage()))
			return;
		ComponentName explicit = intent.getComponent();
		for (PackageParser.Activity receiver : target.pkg.receivers) {
			int priority = Integer.MIN_VALUE;
			if (explicit != null) {
				if (!target.pkg.packageName.equals(explicit.getPackageName()) || !receiver.className.equals(explicit.getClassName()))
					continue;
				priority = 0;
			} else if (receiver.intents != null) {
				for (IntentFilter filter : receiver.intents)
					if (matches(filter, intent))
						priority = Math.max(priority, filter.getPriority());
			}
			if (priority == Integer.MIN_VALUE || !receiver.info.isEnabled())
				continue;
			Context owner = target.getApplication();
			if (allowed(owner, receiver.info.permission, receiver.info.exported))
				deliveries.add(new Delivery(owner, main, priority, () -> instantiate(target, receiver)));
		}
	}

	private BroadcastReceiver instantiate(ATLLoadedApp target, PackageParser.Activity receiver) {
		try {
			Context context = target.getApplication().getBaseContext();
			if (receiver.info.splitName != null)
				context = context.createContextForSplit(receiver.info.splitName);
			return target.app_component_factory.instantiateReceiver(context.getClassLoader(), receiver.className, new Intent(intent));
		} catch (ReflectiveOperationException | PackageManager.NameNotFoundException failure) {
			Slog.e(TAG, "Failed to instantiate receiver " + receiver.className, failure);
			return null;
		}
	}

	static void initialSticky(ReceiverRegistry registry, ReceiverRegistry.Registration reg, Intent value) {
		Handler main = new Handler(Looper.getMainLooper());
		Intent copy = new Intent(value);
		(reg.scheduler != null ? reg.scheduler : main).post(() -> {
			if (registry.contains(reg))
				reg.receiver.deliver((Context) reg.owner, copy, new PendingResult(-1, null, null, false, true, null, -1, null), main);
		});
	}

	private void post(Delivery delivery, int code, String data, Bundle extras, Consumer<PendingResult> continuation) {
		PendingResult result = new PendingResult(code, data, extras != null ? new Bundle(extras) : null,
		    continuation != null, false, senderPackage, senderUid, continuation);
		Handler handler = delivery.handler != null ? delivery.handler : main;
		boolean scheduled = handler.post(() -> {
			BroadcastReceiver receiver = delivery.receiver.get();
			if (receiver == null) {
				result.finish();
				return;
			}
			receiver.deliver(delivery.owner, new Intent(intent), result, main);
		});
		if (!scheduled && continuation != null)
			main.post(result::finish);
	}

	void send(int code) {
		for (Delivery target : deliveries)
			post(target, code, null, null, null);
	}

	void sendOrdered(BroadcastReceiver result, Handler scheduler, int code, String data, Bundle extras) {
		// Stable priority order preserves registration order on ties.
		deliveries.sort(Comparator.comparingInt((Delivery delivery) -> delivery.priority).reversed());
		if (result != null)
			last = new Delivery(sender, scheduler, 0, () -> result);
		advance(code, data, extras);
	}

	private void advance(int code, String data, Bundle extras) {
		if (index < deliveries.size()) {
			post(deliveries.get(index++), code, data, extras, result -> {
				if (result.getAbortBroadcast() && (intent.getFlags() & Intent.FLAG_RECEIVER_NO_ABORT) == 0)
					index = deliveries.size();
				advance(result.getResultCode(), result.getResultData(), result.getResultExtras(false));
			});
		} else if (last != null) {
			post(last, code, data, extras, null);
		}
	}
}
