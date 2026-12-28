package android.app;

import android.os.Bundle;

/** Keeps local activity records and their saved state tied to the containing activity. */
@Deprecated
public class ActivityGroup extends Activity {
	private static final String STATES_KEY = "android:states";
	private final LocalActivityManager mLocalActivityManager;

	public ActivityGroup() {
		this(true);
	}

	public ActivityGroup(boolean singleActivityMode) {
		mLocalActivityManager = new LocalActivityManager(this, singleActivityMode);
	}

	public final LocalActivityManager getLocalActivityManager() {
		return mLocalActivityManager;
	}

	public Activity getCurrentActivity() {
		return mLocalActivityManager.getCurrentActivity();
	}

	@Override
	protected void onCreate(Bundle savedInstanceState) {
		super.onCreate(savedInstanceState);
		mLocalActivityManager.dispatchCreate(savedInstanceState == null ? null : savedInstanceState.getBundle(STATES_KEY));
	}

	@Override
	protected void onResume() {
		super.onResume();
		mLocalActivityManager.dispatchResume();
	}

	@Override
	protected void onPause() {
		super.onPause();
		mLocalActivityManager.dispatchPause(isFinishing());
	}

	@Override
	protected void onStop() {
		super.onStop();
		mLocalActivityManager.dispatchStop();
	}

	@Override
	protected void onSaveInstanceState(Bundle outState) {
		super.onSaveInstanceState(outState);
		Bundle states = mLocalActivityManager.saveInstanceState();
		if (states != null)
			outState.putBundle(STATES_KEY, states);
	}

	@Override
	protected void onDestroy() {
		super.onDestroy();
		mLocalActivityManager.dispatchDestroy(isFinishing());
	}
}
