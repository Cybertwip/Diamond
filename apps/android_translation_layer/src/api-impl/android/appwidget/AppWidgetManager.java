package android.appwidget;

import android.content.ComponentName;
import android.content.Context;
import android.app.ActivityThread;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.TypedArray;
import android.content.res.XmlResourceParser;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.UserHandle;
import android.util.Log;
import android.widget.RemoteViews;
import com.android.internal.R;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Objects;
import org.xmlpull.v1.XmlPullParser;

public class AppWidgetManager {

	public static AppWidgetManager getInstance(Context context) {
		return (AppWidgetManager)context.getSystemService(Context.APPWIDGET_SERVICE);
	}

	public static final String ACTION_APPWIDGET_UPDATE = "android.appwidget.action.APPWIDGET_UPDATE";
	public static final String ACTION_APPWIDGET_ENABLE_AND_UPDATE = "android.appwidget.action.APPWIDGET_ENABLE_AND_UPDATE";
	public static final String ACTION_APPWIDGET_OPTIONS_CHANGED = "android.appwidget.action.APPWIDGET_UPDATE_OPTIONS";
	public static final String ACTION_APPWIDGET_DELETED = "android.appwidget.action.APPWIDGET_DELETED";
	public static final String ACTION_APPWIDGET_DISABLED = "android.appwidget.action.APPWIDGET_DISABLED";
	public static final String ACTION_APPWIDGET_ENABLED = "android.appwidget.action.APPWIDGET_ENABLED";
	public static final String ACTION_APPWIDGET_RESTORED = "android.appwidget.action.APPWIDGET_RESTORED";
	public static final String EXTRA_APPWIDGET_ID = "appWidgetId";
	public static final String EXTRA_APPWIDGET_IDS = "appWidgetIds";
	public static final String EXTRA_APPWIDGET_OLD_IDS = "appWidgetOldIds";
	public static final String EXTRA_APPWIDGET_OPTIONS = "appWidgetOptions";
	public static final int INVALID_APPWIDGET_ID = 0;
	public static final String META_DATA_APPWIDGET_PROVIDER = "android.appwidget.provider";
	public static final String EXTRA_APPWIDGET_PREVIEW = "appWidgetPreview";
	public static final String OPTION_APPWIDGET_RESTORE_COMPLETED = "appWidgetRestoreCompleted";
	public static final String OPTION_APPWIDGET_MIN_WIDTH = "appWidgetMinWidth";
	public static final String OPTION_APPWIDGET_MIN_HEIGHT = "appWidgetMinHeight";
	public static final String OPTION_APPWIDGET_MAX_WIDTH = "appWidgetMaxWidth";
	public static final String OPTION_APPWIDGET_MAX_HEIGHT = "appWidgetMaxHeight";
	public static final String OPTION_APPWIDGET_SIZES = "appWidgetSizes";
	public static final String OPTION_APPWIDGET_HOST_CATEGORY = "appWidgetCategory";

	// ATL has a single user and no system_server. A widget exists for the
	// lifetime of a host view, including while that view is detached.
	private static final Object LOCK = new Object();
	private static final LinkedHashMap<Integer, Widget> WIDGETS = new LinkedHashMap<>();
	private static final HashMap<ComponentName, RemoteViews[]> PREVIEWS = new HashMap<>();
	private static final int[] CATEGORIES = {
	    AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN,
	    AppWidgetProviderInfo.WIDGET_CATEGORY_KEYGUARD,
	    AppWidgetProviderInfo.WIDGET_CATEGORY_SEARCHBOX
	};

	private static final class Widget {
		final WeakReference<AppWidgetHostView> host;
		final AppWidgetProviderInfo info;
		final Bundle options = new Bundle();
		RemoteViews views;
		long version;

		Widget(AppWidgetHostView view, AppWidgetProviderInfo info) {
			host = new WeakReference<>(view);
			this.info = info.clone();
		}
	}

	private static void pruneLocked() {
		WIDGETS.values().removeIf(widget -> widget.host.get() == null);
	}

	static void registerHost(AppWidgetHostView host, int id, AppWidgetProviderInfo info) {
		RemoteViews restore = null;
		synchronized (LOCK) {
			pruneLocked();
			WIDGETS.entrySet().removeIf(e -> e.getKey() != id && e.getValue().host.get() == host);
			if (id == INVALID_APPWIDGET_ID || info == null || info.provider == null) {
				WIDGETS.values().removeIf(widget -> widget.host.get() == host);
				return;
			}
			Widget widget = new Widget(host, info);
			Widget old = WIDGETS.put(id, widget);
			if (old != null && info.provider.equals(old.info.provider)) {
				widget.options.putAll(old.options);
				widget.views = old.views;
				if (old.host.get() != host && old.views != null)
					restore = new RemoteViews(old.views);
			}
		}
		if (restore != null)
			host.updateAppWidget(restore);
	}

	private static AppWidgetProviderInfo snapshotLocked(AppWidgetProviderInfo info) {
		AppWidgetProviderInfo copy = info.clone();
		RemoteViews[] previews = PREVIEWS.get(info.provider);
		copy.generatedPreviewCategories = 0;
		if (previews != null) {
			for (int i = 0; i < previews.length; i++)
				if (previews[i] != null)
					copy.generatedPreviewCategories |= CATEGORIES[i];
		}
		return copy;
	}

	public AppWidgetProviderInfo getAppWidgetInfo(int appWidgetId) {
		synchronized (LOCK) {
			pruneLocked();
			Widget widget = WIDGETS.get(appWidgetId);
			return widget == null ? null : snapshotLocked(widget.info);
		}
	}

	public Bundle getAppWidgetOptions(int appWidgetId) {
		synchronized (LOCK) {
			pruneLocked();
			Widget widget = WIDGETS.get(appWidgetId);
			return widget == null ? Bundle.EMPTY : widget.options.deepCopy();
		}
	}

	public void updateAppWidgetOptions(int appWidgetId, Bundle options) {
		AppWidgetHostView host;
		Intent changed;
		synchronized (LOCK) {
			Widget widget = WIDGETS.get(appWidgetId);
			if (widget == null || (host = widget.host.get()) == null)
				return;
			widget.options.putAll(options.deepCopy());
			changed = new Intent(ACTION_APPWIDGET_OPTIONS_CHANGED)
			    .setComponent(widget.info.provider)
			    .putExtra(EXTRA_APPWIDGET_ID, appWidgetId)
			    .putExtra(EXTRA_APPWIDGET_OPTIONS, widget.options.deepCopy());
		}
		host.getContext().sendBroadcast(changed);
	}

	// The package manager supplies the receiver's XML even before a launcher
	// has created an instance. Resolve dimensions with the provider's density.
	private static AppWidgetProviderInfo readProvider(PackageManager pm, ActivityInfo receiver) throws Exception {
		try (XmlResourceParser xml = receiver.loadXmlMetaData(pm, META_DATA_APPWIDGET_PROVIDER)) {
			if (xml == null)
				return null;
			int event;
			do {
				event = xml.next();
			} while (event != XmlPullParser.START_TAG && event != XmlPullParser.END_DOCUMENT);
			if (event != XmlPullParser.START_TAG || !"appwidget-provider".equals(xml.getName()))
				return null;
			AppWidgetProviderInfo info = new AppWidgetProviderInfo();
			info.provider = new ComponentName(receiver.packageName, receiver.name);
			info.providerInfo = new ActivityInfo(receiver);
			info.icon = receiver.icon;
			CharSequence label = receiver.loadLabel(pm);
			info.label = label == null ? null : label.toString();
			TypedArray a = pm.getResourcesForApplication(receiver.applicationInfo)
			    .obtainAttributes(xml, R.styleable.AppWidgetProviderInfo);
			try {
				info.minWidth = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_minWidth, 0);
				info.minHeight = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_minHeight, 0);
				info.minResizeWidth = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_minResizeWidth, info.minWidth);
				info.minResizeHeight = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_minResizeHeight, info.minHeight);
				info.maxResizeWidth = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_maxResizeWidth, 0);
				info.maxResizeHeight = a.getDimensionPixelSize(R.styleable.AppWidgetProviderInfo_maxResizeHeight, 0);
				info.targetCellWidth = a.getInt(R.styleable.AppWidgetProviderInfo_targetCellWidth, 0);
				info.targetCellHeight = a.getInt(R.styleable.AppWidgetProviderInfo_targetCellHeight, 0);
				info.updatePeriodMillis = a.getInt(R.styleable.AppWidgetProviderInfo_updatePeriodMillis, 0);
				info.initialLayout = a.getResourceId(R.styleable.AppWidgetProviderInfo_initialLayout, 0);
				info.initialKeyguardLayout = a.getResourceId(R.styleable.AppWidgetProviderInfo_initialKeyguardLayout, 0);
				String configure = a.getString(R.styleable.AppWidgetProviderInfo_configure);
				if (configure != null)
					info.configure = ComponentName.createRelative(receiver.packageName, configure);
				info.autoAdvanceViewId = a.getResourceId(R.styleable.AppWidgetProviderInfo_autoAdvanceViewId, -1);
				info.previewImage = a.getResourceId(R.styleable.AppWidgetProviderInfo_previewImage, 0);
				info.previewLayout = a.getResourceId(R.styleable.AppWidgetProviderInfo_previewLayout, 0);
				info.resizeMode = a.getInt(R.styleable.AppWidgetProviderInfo_resizeMode, AppWidgetProviderInfo.RESIZE_NONE);
				info.widgetCategory = a.getInt(R.styleable.AppWidgetProviderInfo_widgetCategory,
				    AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN);
				info.descriptionRes = a.getResourceId(R.styleable.AppWidgetProviderInfo_description, 0);
				info.widgetFeatures = a.getInt(R.styleable.AppWidgetProviderInfo_widgetFeatures, 0);
			} finally {
				a.recycle();
			}
			return info;
		}
	}

	public List<AppWidgetProviderInfo> getInstalledProvidersForPackage(String packageName, UserHandle profile) {
		LinkedHashMap<ComponentName, AppWidgetProviderInfo> providers = new LinkedHashMap<>();
		if (profile != null && !profile.equals(Process.myUserHandle()))
			return new ArrayList<>();
		PackageManager pm = ActivityThread.currentApplication().getPackageManager();
		Intent query = new Intent(ACTION_APPWIDGET_UPDATE).setPackage(packageName);
		for (ResolveInfo resolved : pm.queryBroadcastReceivers(query, PackageManager.GET_META_DATA)) {
			ActivityInfo receiver = resolved.activityInfo;
			if (receiver == null || !receiver.isEnabled())
				continue;
			try {
				AppWidgetProviderInfo info = readProvider(pm, receiver);
				if (info != null && (info.widgetCategory & AppWidgetProviderInfo.WIDGET_CATEGORY_HOME_SCREEN) != 0)
					providers.put(info.provider, info);
			} catch (Exception error) {
				Log.w("AppWidgetManager", "Invalid appwidget-provider for " + receiver.name, error);
			}
		}
		synchronized (LOCK) {
			pruneLocked();
			for (Widget widget : WIDGETS.values()) {
				ComponentName provider = widget.info.provider;
				if (packageName == null || packageName.equals(provider.getPackageName()))
					providers.putIfAbsent(provider, widget.info);
			}
			ArrayList<AppWidgetProviderInfo> result = new ArrayList<>();
			for (AppWidgetProviderInfo info : providers.values())
				result.add(snapshotLocked(info));
			return result;
		}
	}

	public List<AppWidgetProviderInfo> getInstalledProviders() {
		return getInstalledProvidersForPackage(null, null);
	}

	public int[] getAppWidgetIds(ComponentName provider) {
		synchronized (LOCK) {
			pruneLocked();
			return WIDGETS.entrySet().stream()
			    .filter(entry -> entry.getValue().info.provider.equals(provider))
			    .mapToInt(entry -> entry.getKey()).toArray();
		}
	}

	private interface HostAction {
		void apply(AppWidgetHostView host);
	}

	// Avoid calling application code under LOCK. A queued update for an old
	// binding must never land in a different widget which reused its id.
	// Discard stale layouts when a newer main-thread update overtakes a
	// posted one. Data notifications are independent of layout versions.
	private static void dispatch(int id, Widget widget, long version, HostAction action) {
		AppWidgetHostView host = widget.host.get();
		if (host == null)
			return;
		Handler handler = host.getHandler();
		Runnable deliver = () -> {
			synchronized (LOCK) {
				if (WIDGETS.get(id) != widget || (version != 0 && version != widget.version))
					return;
			}
			action.apply(host);
		};
		if (handler.getLooper() == Looper.myLooper())
			deliver.run();
		else
			handler.post(deliver);
	}

	private static void update(int[] ids, RemoteViews views, boolean partial) {
		if (ids == null)
			return;
		for (int id : ids) {
			Widget widget;
			RemoteViews current;
			long version;
			synchronized (LOCK) {
				widget = WIDGETS.get(id);
				if (widget == null || widget.host.get() == null)
					continue;
				if (partial) {
					if (widget.views == null || views == null)
						continue;
					widget.views.mergeRemoteViews(views);
				} else {
					widget.views = views == null ? null : new RemoteViews(views);
				}
				version = ++widget.version;
				current = widget.views == null ? null : new RemoteViews(widget.views);
			}
			dispatch(id, widget, version, host -> host.updateAppWidget(current));
		}
	}

	public void updateAppWidget(int[] appWidgetIds, RemoteViews views) {
		update(appWidgetIds, views, false);
	}

	public void updateAppWidget(int appWidgetId, RemoteViews views) {
		updateAppWidget(new int[] { appWidgetId }, views);
	}

	public void updateAppWidget(ComponentName provider, RemoteViews views) {
		updateAppWidget(getAppWidgetIds(provider), views);
	}

	public void partiallyUpdateAppWidget(int[] appWidgetIds, RemoteViews views) {
		update(appWidgetIds, views, true);
	}

	public void partiallyUpdateAppWidget(int appWidgetId, RemoteViews views) {
		partiallyUpdateAppWidget(new int[] { appWidgetId }, views);
	}

	public void notifyAppWidgetViewDataChanged(int appWidgetId, int viewId) {
		notifyAppWidgetViewDataChanged(new int[] { appWidgetId }, viewId);
	}

	public void notifyAppWidgetViewDataChanged(int[] appWidgetIds, int viewId) {
		if (appWidgetIds == null)
			return;
		for (int id : appWidgetIds) {
			Widget widget;
			synchronized (LOCK) {
				widget = WIDGETS.get(id);
			}
			if (widget != null)
				dispatch(id, widget, 0, host -> host.viewDataChanged(viewId));
		}
	}

	/* The desktop launcher has no PinItemRequest confirmation flow. */
	public boolean isRequestPinAppWidgetSupported() {
		return false;
	}

	public boolean requestPinAppWidget(ComponentName provider, Bundle extras, android.app.PendingIntent successCallback) {
		return false;
	}

	public boolean setWidgetPreview(ComponentName provider, int widgetCategories, RemoteViews preview) {
		Objects.requireNonNull(provider);
		Objects.requireNonNull(preview);
		synchronized (LOCK) {
			RemoteViews[] previews = PREVIEWS.computeIfAbsent(provider, key -> new RemoteViews[CATEGORIES.length]);
			for (int i = 0; i < previews.length; i++)
				if ((widgetCategories & CATEGORIES[i]) != 0)
					previews[i] = new RemoteViews(preview);
		}
		return true;
	}

	public RemoteViews getWidgetPreview(ComponentName provider, UserHandle profile, int widgetCategory) {
		if (profile != null && !profile.equals(Process.myUserHandle()))
			return null;
		synchronized (LOCK) {
			RemoteViews[] previews = PREVIEWS.get(provider);
			if (previews != null) {
				for (int i = 0; i < previews.length; i++)
					if ((widgetCategory & CATEGORIES[i]) != 0 && previews[i] != null)
						return new RemoteViews(previews[i]);
			}
		}
		return null;
	}

	public void removeWidgetPreview(ComponentName provider, int widgetCategories) {
		synchronized (LOCK) {
			RemoteViews[] previews = PREVIEWS.get(provider);
			if (previews == null)
				return;
			boolean empty = true;
			for (int i = 0; i < previews.length; i++) {
				if ((widgetCategories & CATEGORIES[i]) != 0)
					previews[i] = null;
				if (previews[i] != null)
					empty = false;
			}
			if (empty)
				PREVIEWS.remove(provider);
		}
	}
}
