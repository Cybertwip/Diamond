package android.service.chooser;

import android.app.Service;
import android.content.ComponentName;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.IBinder;
import java.util.List;

/** Local chooser target lookup, restricted to the chooser service intent. */
@Deprecated
public abstract class ChooserTargetService extends Service {
	public static final String BIND_PERMISSION = "android.permission.BIND_CHOOSER_TARGET_SERVICE";
	public static final String SERVICE_INTERFACE = "android.service.chooser.ChooserTargetService";
	public static final String META_DATA_NAME = "android.service.chooser.chooser_target_service";

	public abstract List<ChooserTarget> onGetChooserTargets(ComponentName targetComponent, IntentFilter matchedFilter);

	private final TargetBinder binder = new TargetBinder();

	/** @hide */
	public final class TargetBinder extends android.os.Binder {
		private TargetBinder() {}

		public List<ChooserTarget> getChooserTargets(ComponentName target, IntentFilter filter) {
			List<ChooserTarget> choices = onGetChooserTargets(target, filter);
			return choices == null ? null : new java.util.ArrayList<>(choices);
		}
	}

	@Override
	public IBinder onBind(Intent intent) {
		return SERVICE_INTERFACE.equals(intent.getAction()) ? binder : null;
	}
}
