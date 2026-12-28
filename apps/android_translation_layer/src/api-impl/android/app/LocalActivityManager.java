package android.app;

import android.content.Intent;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.pm.ActivityInfo;
import android.atl.ATLLoadedApp;
import android.os.Bundle;
import android.view.Window;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;

/* The group embeds each child's decor view. Do not push a local child onto
 * the native activity stack or make its finish() close the application window. */
@Deprecated
public class LocalActivityManager {
	static final int RESTORED = 0;
	static final int INITIALIZING = 1;
	static final int CREATED = 2;
	static final int STARTED = 3;
	static final int RESUMED = 4;
	static final int DESTROYED = 5;

	private static class LocalActivityRecord {
		LocalActivityRecord(String _id, Intent _intent) {
			id = _id;
			intent = _intent;
		}

		final String id;
		Intent intent;
		Activity activity;
		Bundle instanceState;
		int curState = RESTORED;
	}

	private final Activity mParent;
	private LocalActivityRecord mResumed;
	private final Map<String, LocalActivityRecord> mActivities = new HashMap<String, LocalActivityRecord>();
	private final ArrayList<LocalActivityRecord> mActivityArray = new ArrayList<LocalActivityRecord>();
	private boolean mSingleMode;
	private boolean mFinishing;
	private int mCurState = INITIALIZING;

	public LocalActivityManager(Activity parent, boolean singleMode) {
		mParent = parent;
		mSingleMode = singleMode;
	}

	private void moveToState(LocalActivityRecord r, int desired) {
		Activity child = r.activity;
		if (child == null) return;
		if (r.curState == RESUMED && desired != RESUMED) {
			child.performPause();
			r.curState = STARTED;
		}
		if (r.curState == STARTED && (desired == CREATED || desired == DESTROYED)) {
			child.performStop(false);
			r.curState = CREATED;
		}
		if (desired == DESTROYED) {
			child.performDestroy();
			r.activity = null;
			r.curState = DESTROYED;
			return;
		}
		if (r.curState == CREATED && desired >= STARTED) {
			child.performRestart();
			r.curState = STARTED;
		}
		if (r.curState == STARTED && desired == RESUMED) {
			child.performResume();
			r.curState = RESUMED;
			r.instanceState = null;
		}
	}

	Activity createChild(ActivityInfo info, Intent intent) throws ReflectiveOperationException {
		ATLLoadedApp app = ATLLoadedApp.getPrimaryApplication();
		if (!app.pkg.packageName.equals(info.packageName)) throw new ActivityNotFoundException(info.name);
		return app.createActivity(info.name, new Intent(intent));
	}

	public Window startActivity(String id, Intent intent) {
		if (mCurState == INITIALIZING)
			throw new IllegalStateException("Activities can't be added until the containing group has been created.");
		ActivityInfo info = intent.resolveActivityInfo(mParent.getPackageManager(), 0);
		if (info == null || !mParent.getPackageName().equals(info.packageName) || !info.enabled)
			throw new ActivityNotFoundException(intent.toString());
		ComponentName target = new ComponentName(info.packageName, info.name);
		LocalActivityRecord r = mActivities.get(id);
		if (r == null) {
			r = new LocalActivityRecord(id, null);
			mActivities.put(id, r);
			mActivityArray.add(r);
		}
		if (mSingleMode && mResumed != null && mResumed != r && mCurState == RESUMED)
			moveToState(mResumed, STARTED);

		boolean same = r.activity != null && target.equals(r.activity.component);
		if (same && (info.launchMode != ActivityInfo.LAUNCH_MULTIPLE
		    || (intent.getFlags() & Intent.FLAG_ACTIVITY_SINGLE_TOP) != 0)) {
			r.activity.performNewIntent(new Intent(intent));
		} else if (!same || !intent.filterEquals(r.intent) || (intent.getFlags() & Intent.FLAG_ACTIVITY_CLEAR_TOP) != 0) {
			if (r.activity != null) {
				moveToState(r, DESTROYED);
				r.instanceState = null;
			}
			Activity child;
			try { child = createChild(info, intent); }
			catch (ReflectiveOperationException failure) {
				ActivityNotFoundException e = new ActivityNotFoundException(info.name);
				e.initCause(failure);
				throw e;
			}
			child.localParent = mParent;
			child.performCreate(r.instanceState);
			child.performStart();
			r.activity = child;
			r.curState = STARTED;
			r.instanceState = null;
		}
		r.intent = new Intent(intent);
		if (mCurState == RESUMED) moveToState(r, RESUMED);
		if (mSingleMode) mResumed = r;
		return r.activity.getWindow();
	}

	public Window destroyActivity(String id, boolean finish) {
		LocalActivityRecord r = mActivities.get(id);
		if (r == null) return null;
		Window window = r.activity == null ? null : r.activity.getWindow();
		if (mResumed == r) mResumed = null;
		if (!finish && r.activity != null) r.instanceState = r.activity.performSaveInstanceState();
		moveToState(r, DESTROYED);
		if (finish) {
			mActivities.remove(id);
			mActivityArray.remove(r);
		}
		return window;
	}

	public Activity getCurrentActivity() {
		return mResumed == null ? null : mResumed.activity;
	}

	public String getCurrentId() {
		return mResumed != null ? mResumed.id : null;
	}

	public Activity getActivity(String id) {
		LocalActivityRecord record = mActivities.get(id);
		return record == null ? null : record.activity;
	}

	public void dispatchCreate(Bundle state) {
		if (state != null) {
			for (String id : state.keySet()) {
				try {
					Bundle astate = state.getBundle(id);
					LocalActivityRecord r = mActivities.get(id);
					if (r != null) {
						r.instanceState = astate;
					} else {
						r = new LocalActivityRecord(id, null);
						r.instanceState = astate;
						mActivities.put(id, r);
						mActivityArray.add(r);
					}
				} catch (Exception e) {
					// Recover from the case where a LocalActivityManager is created without a saved state
				}
			}
		}
		mCurState = CREATED;
	}

	public Bundle saveInstanceState() {
		Bundle state = null;
		final int N = mActivityArray.size();
		for (int i = 0; i < N; i++) {
			final LocalActivityRecord r = mActivityArray.get(i);
			if (state == null) {
				state = new Bundle();
			}
			if (r.activity != null && !mFinishing) r.instanceState = r.activity.performSaveInstanceState();
			if (r.instanceState != null) {
				state.putBundle(r.id, r.instanceState);
			}
		}
		return state;
	}

	public void dispatchResume() {
		mCurState = RESUMED;
		if (mSingleMode) {
			if (mResumed != null) {
				moveToState(mResumed, RESUMED);
			}
		} else {
			final int N = mActivityArray.size();
			for (int i = 0; i < N; i++) {
				moveToState(mActivityArray.get(i), RESUMED);
			}
		}
	}

	public void dispatchPause(boolean finishing) {
		if (finishing) {
			mFinishing = true;
		}
		mCurState = STARTED;
		if (mSingleMode) {
			if (mResumed != null) {
				moveToState(mResumed, STARTED);
			}
		} else {
			final int N = mActivityArray.size();
			for (int i = 0; i < N; i++) {
				LocalActivityRecord r = mActivityArray.get(i);
				if (r.curState == RESUMED) {
					moveToState(r, STARTED);
				}
			}
		}
	}

	public void dispatchStop() {
		mCurState = CREATED;
		final int N = mActivityArray.size();
		for (int i = 0; i < N; i++) {
			moveToState(mActivityArray.get(i), CREATED);
		}
	}

	public void removeAllActivities() {
		dispatchDestroy(true);
	}

	public void dispatchDestroy(boolean finishing) {
		final int N = mActivityArray.size();
		for (int i = 0; i < N; i++) {
			moveToState(mActivityArray.get(i), DESTROYED);
		}
		mResumed = null;
		mActivities.clear();
		mActivityArray.clear();
	}
}
