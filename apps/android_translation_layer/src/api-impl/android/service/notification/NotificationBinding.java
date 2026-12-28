// SPDX-License-Identifier: GPL-3.0-only
package android.service.notification;

import android.app.NotificationManager;
import android.app.Service;
import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Binder;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import java.util.HashMap;
import java.util.Objects;

/** The local equivalent of the system's binding to an approved service.
 * A direct call to Service.onBind() only obtains an endpoint. Only a checked
 * ServiceConnection can connect that endpoint to the primary app's state. */
final class NotificationBinding implements ServiceConnection {
	static final class Endpoint extends Binder {
		private final Service owner;

		Endpoint(Service owner, String descriptor) {
			super(descriptor);
			this.owner = owner;
		}
	}

	private static final HashMap<ComponentName, NotificationBinding> bindings = new HashMap<>();
	private static final NotificationManager manager = new NotificationManager();
	final ComponentName component;
	final boolean listener;
	private Service owner;

	private NotificationBinding(ComponentName component, boolean listener) {
		this.component = component;
		this.listener = listener;
	}

	boolean approved() {
		if (listener) return manager.isNotificationListenerAccessGranted(component);
		if (!manager.isNotificationPolicyAccessGranted()) return false;
		ATLLoadedApp app = ATLLoadedApp.getPrimaryApplication();
		if (!component.getPackageName().equals(app.pkg.packageName)) return false;
		try {
			ServiceInfo info = app.getPackageManager().getServiceInfo(component, 0);
			return info.isEnabled() && "android.permission.BIND_CONDITION_PROVIDER_SERVICE".equals(info.permission)
			    && !PackageManager.deniedByUser(info.permission);
		} catch (PackageManager.NameNotFoundException ignored) {
			return false;
		}
	}

	static void rebind(ComponentName component, boolean listener) {
		NotificationBinding connection = new NotificationBinding(Objects.requireNonNull(component), listener);
		if (!connection.approved()) return;
		new Handler(Looper.getMainLooper()).post(() -> {
			if (bindings.containsKey(component) || !connection.approved()) return;
			String action = listener ? NotificationListenerService.SERVICE_INTERFACE
			                         : ConditionProviderService.SERVICE_INTERFACE;
			Context app = ATLLoadedApp.getPrimaryApplication().getApplication();
			if (app.bindService(new Intent(action).setComponent(component), connection, Context.BIND_AUTO_CREATE))
				bindings.put(component, connection);
		});
	}

	static void unbindListener(ComponentName component) {
		Objects.requireNonNull(component);
		if (!component.getPackageName().equals(ATLLoadedApp.getPrimaryApplication().pkg.packageName))
			throw new SecurityException(component.flattenToString());
		new Handler(Looper.getMainLooper()).post(() -> {
			NotificationBinding binding = bindings.get(component);
			if (binding != null && binding.listener) binding.close();
		});
	}

	void close() {
		if (Looper.myLooper() != Looper.getMainLooper()) {
			new Handler(Looper.getMainLooper()).post(this::close);
			return;
		}
		if (bindings.get(component) != this) return;
		bindings.remove(component);
		ATLLoadedApp.getPrimaryApplication().getApplication().unbindService(this);
		if (owner instanceof NotificationListenerService)
			((NotificationListenerService)owner).disconnected(this);
		else if (owner instanceof ConditionProviderService)
			((ConditionProviderService)owner).disconnected(this);
		owner = null;
	}

	@Override public void onServiceConnected(ComponentName name, IBinder binder) {
		if (bindings.get(component) != this) return;
		Service service = binder instanceof Endpoint ? ((Endpoint)binder).owner : null;
		if (service == null || !component.equals(name) || !approved() ||
		    !component.getClassName().equals(service.getClass().getName()) ||
		    !component.getPackageName().equals(service.getPackageName())) {
			close();
			return;
		}
		owner = service;
		if (listener && service instanceof NotificationListenerService)
			((NotificationListenerService)service).connected(this);
		else if (!listener && service instanceof ConditionProviderService)
			((ConditionProviderService)service).connected(this);
		else close();
	}

	@Override public void onServiceDisconnected(ComponentName name) { close(); }
	@Override public void onBindingDied(ComponentName name) { close(); }
	@Override public void onNullBinding(ComponentName name) { close(); }
}
