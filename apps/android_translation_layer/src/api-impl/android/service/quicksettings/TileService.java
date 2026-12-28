package android.service.quicksettings;

import android.app.Dialog;
import android.app.PendingIntent;
import android.app.Service;
import android.app.StatusBarManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.os.IBinder;
import android.util.Log;
import java.util.Objects;

/** Same-process quick settings host. Binding requires a host endpoint and tile token. */
public class TileService extends Service {
	private static final String TAG = "TileService";

	public static final String ACTION_QS_TILE_PREFERENCES = "android.service.quicksettings.action.QS_TILE_PREFERENCES";
	public static final String ACTION_QS_TILE = "android.service.quicksettings.action.QS_TILE";
	public static final String META_DATA_ACTIVE_TILE = "android.service.quicksettings.ACTIVE_TILE";
	public static final String META_DATA_TOGGLEABLE_TILE = "android.service.quicksettings.TOGGLEABLE_TILE";
	public static final String EXTRA_SERVICE = "service";
	public static final String EXTRA_TOKEN = "token";
	public static final String EXTRA_STATE = "state";

	/* AOSP ChangeId START_ACTIVITY_NEEDS_PENDING_INTENT: enabled from target SDK 34 (UPSIDE_DOWN_CAKE) */
	public static final long START_ACTIVITY_NEEDS_PENDING_INTENT = 241766793L;

	private Tile mTile;
	private Host host;
	private IBinder token;
	private TileBinder binding;

	/** @hide Local counterpart of IQSService. */
	public static abstract class Host extends android.os.Binder {
		public abstract Tile getTile(IBinder token);
		public abstract void updateTile(IBinder token, Tile tile);
		public abstract void updateStatusIcon(IBinder token, Icon icon, String description);
	}

	/** @hide Local counterpart of IQSTileService. */
	public final class TileBinder extends android.os.Binder {
		private boolean listening;

		private TileBinder() {}

		public void setListening(boolean enabled) {
			if (binding == this && listening != enabled) {
				listening = enabled;
				if (enabled)
					onStartListening();
				else
					onStopListening();
			}
		}

		public void added() {
			if (binding == this)
				onTileAdded();
		}

		public void removed() {
			if (binding == this) {
				setListening(false);
				onTileRemoved();
			}
		}

		public void click() {
			if (binding == this)
				onClick();
		}
	}

	public void onTileAdded() {
	}

	public void onTileRemoved() {
	}

	public void onStartListening() {
	}

	public void onStopListening() {
	}

	public void onClick() {
	}

	/* AOSP: reported to the IQSService only when bound (mService != null) */
	public final void setStatusIcon(Icon icon, String contentDescription) {
		if (host != null)
			host.updateStatusIcon(token, icon, contentDescription);
	}

	/* AOSP shows the dialog as TYPE_QS_DIALOG over the panel and tells the service; here it is just shown */
	public final void showDialog(Dialog dialog) {
		dialog.show();
	}

	/* Only the dashboard can unlock the device. Avoid executing a tile action behind it. */
	public final void unlockAndRun(Runnable runnable) {
		if (!isLocked()) runnable.run();
	}

	public final boolean isSecure() {
		return android.os.DiamondState.read().secure();
	}

	public final boolean isLocked() {
		return android.os.DiamondState.read().locked();
	}

	@Deprecated
	public final void startActivityAndCollapse(Intent intent) {
		if (getApplicationInfo().targetSdkVersion >= 34)
			throw new UnsupportedOperationException("startActivityAndCollapse: Starting activity from TileService using an Intent is not allowed.");
		startActivity(intent);
	}

	/* AOSP: the service starts the PendingIntent's activity and collapses the panel */
	public final void startActivityAndCollapse(PendingIntent pendingIntent) {
		Objects.requireNonNull(pendingIntent);
		try {
			pendingIntent.send();
		} catch (PendingIntent.CanceledException e) {
			Log.w(TAG, "Tile activity was canceled", e);
		}
	}

	public final Tile getQsTile() {
		return mTile;
	}

	@Override
	public IBinder onBind(Intent intent) {
		android.os.Bundle extras = intent.getExtras();
		if (extras == null || !(extras.getBinder(EXTRA_SERVICE) instanceof Host)
		    || extras.getBinder(EXTRA_TOKEN) == null)
			return null;
		if (binding != null)
			onUnbind(intent);
		host = (Host) extras.getBinder(EXTRA_SERVICE);
		token = extras.getBinder(EXTRA_TOKEN);
		mTile = host.getTile(token);
		if (mTile != null)
			mTile.attach(host, token);
		binding = new TileBinder();
		return binding;
	}

	@Override
	public boolean onUnbind(Intent intent) {
		if (binding != null)
			binding.setListening(false);
		if (mTile != null)
			mTile.attach(null, null);
		token = null;
		host = null;
		mTile = null;
		binding = null;
		return false;
	}

	/* AOSP: StatusBarManager.requestTileServiceListeningState(component) */
	public static final void requestListeningState(Context context, ComponentName component) {
		StatusBarManager sbm = (StatusBarManager)context.getSystemService(Context.STATUS_BAR_SERVICE);
		if (sbm == null) {
			Log.e(TAG, "No StatusBarManager service found");
			return;
		}
		sbm.requestTileServiceListeningState(component);
	}
}
