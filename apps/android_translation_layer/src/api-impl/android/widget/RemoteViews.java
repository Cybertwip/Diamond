package android.widget;

import android.app.PendingIntent;
import android.appwidget.AppWidgetHostView;
import android.content.ComponentName;
import android.content.ServiceConnection;
import android.os.IBinder;
import android.os.RemoteException;
import android.content.Context;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.content.res.TypedArray;
import android.graphics.BlendMode;
import android.graphics.Bitmap;
import android.graphics.Outline;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Bundle;
import android.os.Parcel;
import android.os.Parcelable;
import android.util.DisplayMetrics;
import android.util.SizeF;
import android.util.TypedValue;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewOutlineProvider;
import android.view.LayoutInflater;
import android.view.ViewStub;
import android.app.RemoteInput;
import android.graphics.PorterDuff;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.RippleDrawable;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;

/**
 * Port of the client side of android-16 frameworks/base core/java/android/widget/RemoteViews.java:
 * the setters record actions (as in AOSP addAction()) and apply()/reapply() inflate the layout and run them
 * on the views (AOSP performApply()). AppWidgetHostView applies in-process widget updates.
 * The parcel format is ATL's own (only read back by this class), not AOSP's wire format.
 * Not ported: view recycling/async apply, shared element transitions.
 */
public class RemoteViews implements Parcelable, Cloneable {

	/** AOSP RemoteViews.EXTRA_CHECKED */
	public static final String EXTRA_CHECKED = "android.widget.extra.CHECKED";
	public static final String EXTRA_SHARED_ELEMENT_BOUNDS = "android:browser.extra.shared_element_bounds";

	public static final int MARGIN_LEFT = 0;
	public static final int MARGIN_TOP = 1;
	public static final int MARGIN_RIGHT = 2;
	public static final int MARGIN_BOTTOM = 3;
	public static final int MARGIN_START = 4;
	public static final int MARGIN_END = 5;

	private static final int MODE_LEGACY = 0;
	// Use Android 36 action tags and include the retained child id on remove.
	private static final int MODE_NORMAL = 3;
	private static final int MODE_DRAW_INSTRUCTIONS = 4;
	private static final int MODE_HAS_LANDSCAPE_AND_PORTRAIT = 1;
	private static final int MODE_HAS_SIZED_REMOTEVIEWS = 2;
	/* AOSP MAX_INIT_VIEW_COUNT */
	private static final int MAX_INIT_VIEW_COUNT = 16;

	private String mPackage;
	private int mLayoutId;
	private int mViewId = View.NO_ID;
	private ArrayList<Action> mActions = new ArrayList<>();
	private RemoteViews mLandscape;
	private RemoteViews mPortrait;
	private RemoteViews[] mSizedRemoteViews;
	private SizeF mIdealSize;

	/** AOSP RemoteViews.ActionException */
	public static class ActionException extends RuntimeException {
		public ActionException(Exception ex) {
			super(ex);
		}

		public ActionException(String message) {
			super(message);
		}

		public ActionException(Throwable t) {
			super(t);
		}
	}

	public RemoteViews(String packageName, int layoutId) {
		mPackage = packageName;
		mLayoutId = layoutId;
	}

	public RemoteViews(String packageName, int layoutId, int viewId) {
		this(packageName, layoutId);
		mViewId = viewId;
	}

	/** AOSP RemoteViews(RemoteViews, RemoteViews) */
	public RemoteViews(RemoteViews landscape, RemoteViews portrait) {
		if (landscape == null || portrait == null) {
			throw new IllegalArgumentException("Both RemoteViews must be non-null");
		}
		if (!java.util.Objects.equals(landscape.mPackage, portrait.mPackage)) {
			throw new IllegalArgumentException("Both RemoteViews must share the same package and user");
		}
		mPackage = portrait.mPackage;
		mLayoutId = portrait.mLayoutId;
		mViewId = portrait.mViewId;
		mLandscape = landscape;
		mPortrait = portrait;
	}

	/** AOSP RemoteViews(Map&lt;SizeF, RemoteViews&gt;) */
	public RemoteViews(Map<SizeF, RemoteViews> remoteViews) {
		if (remoteViews.isEmpty()) {
			throw new IllegalArgumentException("The set of RemoteViews cannot be empty");
		}
		if (remoteViews.size() > MAX_INIT_VIEW_COUNT) {
			throw new IllegalArgumentException("Too many RemoteViews in constructor");
		}
		if (remoteViews.size() == 1) {
			initializeFrom(remoteViews.values().iterator().next());
			return;
		}
		ArrayList<RemoteViews> list = new ArrayList<>();
		String pkg = null;
		for (Map.Entry<SizeF, RemoteViews> e : remoteViews.entrySet()) {
			RemoteViews v = e.getValue();
			if (pkg == null)
				pkg = v.mPackage;
			else if (!java.util.Objects.equals(pkg, v.mPackage))
				throw new IllegalArgumentException("All RemoteViews must share the same package and user");
			v.mIdealSize = e.getKey();
			list.add(v);
		}
		mSizedRemoteViews = list.toArray(new RemoteViews[0]);
		RemoteViews smallest = findSmallestRemoteView();
		mPackage = smallest.mPackage;
		mLayoutId = smallest.mLayoutId;
		mViewId = smallest.mViewId;
	}

	/** AOSP RemoteViews(RemoteViews): copy of src */
	public RemoteViews(RemoteViews src) {
		initializeFrom(src);
	}

	private boolean mHasDrawInstructions;
	private DrawInstructions mDrawInstructions;

	/** AOSP RemoteViews(DrawInstructions): the instructions are kept; ATL has no RemoteCompose player to apply them */
	public RemoteViews(DrawInstructions drawInstructions) {
		java.util.Objects.requireNonNull(drawInstructions);
		mHasDrawInstructions = true;
		mDrawInstructions = drawInstructions;
	}

	/** AOSP RemoteViews.hasDrawInstructions() */
	public boolean hasDrawInstructions() {
		return mHasDrawInstructions;
	}

	/** AOSP RemoteViews.DrawInstructions, the client-side document carrier. */
	public static final class DrawInstructions {
		final java.util.List<byte[]> mInstructions;

		private DrawInstructions() {
			throw new UnsupportedOperationException("DrawInstructions cannot be instantiate without instructions");
		}

		private DrawInstructions(java.util.List<byte[]> instructions) {
			mInstructions = new java.util.ArrayList<>(instructions.size());
			for (byte[] instruction : instructions) {
				mInstructions.add(instruction.clone());
			}
		}

		// CoreDocument.getDocumentApiLevel() in ATL's pinned Android 16 reference
		// (android-all 16-robolectric-13921718-2). This is a document format version.
		public static long getSupportedVersion() {
			return 6L;
		}

		public static final class Builder {
			private final java.util.List<byte[]> mInstructions;

			public Builder(final java.util.List<byte[]> instructions) {
				mInstructions = new java.util.ArrayList<>(instructions);
			}

			public DrawInstructions build() {
				return new DrawInstructions(mInstructions);
			}
		}
	}

	/** AOSP RemoteViews(Parcel) */
	public RemoteViews(Parcel parcel) {
		int mode = parcel.readInt();
		if (mode == MODE_HAS_SIZED_REMOTEVIEWS) {
			int n = parcel.readInt();
			mSizedRemoteViews = new RemoteViews[n];
			for (int i = 0; i < n; i++)
				mSizedRemoteViews[i] = new RemoteViews(parcel);
			RemoteViews smallest = findSmallestRemoteView();
			mPackage = smallest.mPackage;
			mLayoutId = smallest.mLayoutId;
			mViewId = smallest.mViewId;
		} else if (mode == MODE_HAS_LANDSCAPE_AND_PORTRAIT) {
			mLandscape = new RemoteViews(parcel);
			mPortrait = new RemoteViews(parcel);
			mPackage = mPortrait.mPackage;
			mLayoutId = mPortrait.mLayoutId;
			mViewId = mPortrait.mViewId;
		} else if (mode == MODE_DRAW_INSTRUCTIONS) {
			ArrayList<byte[]> instructions = new ArrayList<>();
			int count = parcel.readInt();
			for (int i = 0; i < count; i++)
				instructions.add(parcel.createByteArray());
			mDrawInstructions = new DrawInstructions(instructions);
			mHasDrawInstructions = true;
		} else {
			mPackage = parcel.readString();
			mLayoutId = parcel.readInt();
			mViewId = parcel.readInt();
			if (parcel.readInt() != 0)
				mIdealSize = new SizeF(parcel.readFloat(), parcel.readFloat());
			int n = parcel.readInt();
			for (int i = 0; i < n; i++)
				mActions.add(readAction(parcel, mode == MODE_LEGACY));
		}
	}

	private void initializeFrom(RemoteViews src) {
		mPackage = src.mPackage;
		mLayoutId = src.mLayoutId;
		mViewId = src.mViewId;
		mIdealSize = src.mIdealSize;
		mHasDrawInstructions = src.mHasDrawInstructions;
		mDrawInstructions = src.mDrawInstructions;
		mActions = new ArrayList<>(src.mActions);
		mLandscape = src.mLandscape == null ? null : new RemoteViews(src.mLandscape);
		mPortrait = src.mPortrait == null ? null : new RemoteViews(src.mPortrait);
		if (src.mSizedRemoteViews != null) {
			mSizedRemoteViews = new RemoteViews[src.mSizedRemoteViews.length];
			for (int i = 0; i < mSizedRemoteViews.length; i++)
				mSizedRemoteViews[i] = new RemoteViews(src.mSizedRemoteViews[i]);
		}
	}

	/* AOSP findSmallestRemoteView(): smallest ideal area */
	private RemoteViews findSmallestRemoteView() {
		RemoteViews best = mSizedRemoteViews[0];
		for (RemoteViews v : mSizedRemoteViews) {
			if (area(v.mIdealSize) < area(best.mIdealSize))
				best = v;
		}
		return best;
	}

	private static float area(SizeF s) {
		return s == null ? 0 : s.getWidth() * s.getHeight();
	}

	private boolean hasMultipleLayouts() {
		return mLandscape != null || mSizedRemoteViews != null;
	}

	/* AOSP checks: actions can only be added to a RemoteViews without landscape/portrait or sized layouts */
	private void addAction(Action a) {
		if (hasMultipleLayouts()) {
			throw new RuntimeException("RemoteViews specifying separate layouts for orientation or size cannot be modified. Instead, fully configure each layouts individually before constructing the combined layout.");
		}
		mActions.add(a);
	}

	/** @hide Merge a partial update into the full layout cached by the host. */
	public void mergeRemoteViews(RemoteViews update) {
		if (update == null)
			return;
		HashMap<String, Action> previous = new HashMap<>();
		for (Action action : mActions)
			previous.put(action.getUniqueKey(), action);
		for (Action action : new ArrayList<>(update.mActions)) {
			int behavior = action.mergeBehavior();
			if (behavior == Action.MERGE_REPLACE) {
				Action old = previous.remove(action.getUniqueKey());
				if (old != null)
					mActions.remove(old);
			}
			if (behavior != Action.MERGE_IGNORE)
				mActions.add(action);
		}
	}

	public String getPackage() {
		return mPackage;
	}

	public int getLayoutId() {
		return mLayoutId;
	}

	public int getViewId() {
		return mViewId;
	}

	@Override
	public RemoteViews clone() {
		synchronized (this) {
			return new RemoteViews(this);
		}
	}

	/* AOSP getRemoteViewToApply(): orientation for landscape/portrait, smallest layout without a size */
	private RemoteViews getRemoteViewsToApply(Context context) {
		if (mLandscape != null) {
			int orientation = context.getResources().getConfiguration().orientation;
			return orientation == Configuration.ORIENTATION_LANDSCAPE ? mLandscape : mPortrait;
		}
		if (mSizedRemoteViews != null)
			return findSmallestRemoteView();
		return this;
	}

	private Context getContextForResources(Context context) {
		if (mPackage == null || mPackage.equals(context.getPackageName()))
			return context;
		try {
			Context c = context.createPackageContext(mPackage, Context.CONTEXT_RESTRICTED);
			return c != null ? c : context;
		} catch (Exception e) {
			return context;
		}
	}

	/** AOSP apply(): inflate the layout and perform the recorded actions */
	public View apply(Context context, ViewGroup parent) {
		RemoteViews rvToApply = getRemoteViewsToApply(context);
		Context inflationContext = getContextForResources(context);
		LayoutInflater inflater = LayoutInflater.from(inflationContext).cloneInContext(inflationContext);
		LayoutInflater.Filter filter = inflater.getFilter();
		inflater.setFilter(type -> isRemoteView(type) && (filter == null || filter.onLoadClass(type)));
		View result = inflater.inflate(rvToApply.mLayoutId, parent, false);
		if (rvToApply.mViewId != View.NO_ID)
			result.setId(rvToApply.mViewId);
		rvToApply.performApply(result, parent);
		return result;
	}

	/** AOSP reapply(): perform the actions on an already inflated hierarchy */
	public void reapply(Context context, View v) {
		RemoteViews rvToApply = getRemoteViewsToApply(context);
		rvToApply.performApply(v, (ViewGroup)(v.getParent() instanceof ViewGroup ? v.getParent() : null));
	}

	private void performApply(View v, ViewGroup parent) {
		for (Action a : new ArrayList<>(mActions))
			a.apply(v, parent);
	}

	/* ---- convenience setters (AOSP: each maps onto one of the actions below) ---- */

	public void addView(int viewId, RemoteViews nestedView) {
		addAction(nestedView == null ? new ViewGroupActionRemove(viewId) : new ViewGroupActionAdd(viewId, nestedView, -1, 0));
	}

	public void addView(int viewId, RemoteViews nestedView, int index) {
		addAction(new ViewGroupActionAdd(viewId, nestedView, index, 0));
	}

	public void addStableView(int viewId, RemoteViews nestedView, int stableId) {
		addAction(new ViewGroupActionAdd(viewId, nestedView, -1, stableId));
	}

	public void removeAllViews(int viewId) {
		addAction(new ViewGroupActionRemove(viewId));
	}

	/** @hide */
	public void removeAllViewsExceptId(int viewId, int viewIdToKeep) {
		addAction(new ViewGroupActionRemove(viewId, viewIdToKeep));
	}

	public void setDisplayedChild(int viewId, int childIndex) {
		setInt(viewId, "setDisplayedChild", childIndex);
	}

	public void setViewVisibility(int viewId, int visibility) {
		setInt(viewId, "setVisibility", visibility);
	}

	public void setTextViewText(int viewId, CharSequence text) {
		setCharSequence(viewId, "setText", text);
	}

	/* AOSP setTextViewCompoundDrawables(): the drawables are resource ids (0 = none), set at apply time with intrinsic bounds */
	public void setTextViewCompoundDrawables(int viewId, int left, int top, int right, int bottom) {
		addAction(new TextViewDrawableAction(viewId, false, left, top, right, bottom));
	}

	public void setTextViewCompoundDrawablesRelative(int viewId, int start, int top, int end, int bottom) {
		addAction(new TextViewDrawableAction(viewId, true, start, top, end, bottom));
	}

	/* AOSP showNext()/showPrevious(): ViewContentNavigation, calls showNext()/showPrevious() of the view (ViewAnimator) */
	public void showNext(int viewId) {
		addAction(new ViewContentNavigation(viewId, true));
	}

	public void showPrevious(int viewId) {
		addAction(new ViewContentNavigation(viewId, false));
	}

	public void setTextViewTextSize(int viewId, int units, float size) {
		addAction(new TextViewSizeAction(viewId, units, size));
	}

	public void setImageViewResource(int viewId, int srcId) {
		setInt(viewId, "setImageResource", srcId);
	}

	public void setImageViewUri(int viewId, Uri uri) {
		setUri(viewId, "setImageURI", uri);
	}

	public void setImageViewBitmap(int viewId, Bitmap bitmap) {
		setBitmap(viewId, "setImageBitmap", bitmap);
	}

	public void setImageViewIcon(int viewId, Icon icon) {
		setIcon(viewId, "setImageIcon", icon);
	}

	public void setEmptyView(int viewId, int emptyViewId) {
		addAction(new SetEmptyView(viewId, emptyViewId));
	}

	public void setChronometer(int viewId, long base, String format, boolean started) {
		setLong(viewId, "setBase", base);
		setString(viewId, "setFormat", format);
		setBoolean(viewId, "setStarted", started);
	}

	public void setChronometerCountDown(int viewId, boolean isCountDown) {
		setBoolean(viewId, "setCountDown", isCountDown);
	}

	public void setProgressBar(int viewId, int max, int progress, boolean indeterminate) {
		setBoolean(viewId, "setIndeterminate", indeterminate);
		if (!indeterminate) {
			setInt(viewId, "setMax", max);
			setInt(viewId, "setProgress", progress);
		}
	}

	public void setCompoundButtonChecked(int viewId, boolean checked) {
		addAction(new SetCompoundButtonCheckedAction(viewId, checked));
	}

	public void setRadioGroupChecked(int viewId, int checkedId) {
		addAction(new SetRadioGroupCheckedAction(viewId, checkedId));
	}

	public void removeFromParent(int viewId) {
		addAction(new RemoveFromParentAction(viewId));
	}

	public void setRemoteInputs(int viewId, RemoteInput[] inputs) {
		addAction(new SetRemoteInputsAction(viewId, inputs == null ? null : inputs.clone()));
	}

	public void setDrawableTint(int viewId, boolean background, int color, PorterDuff.Mode mode) {
		addAction(new SetDrawableTint(viewId, background, color, mode));
	}

	public void setRippleDrawableColor(int viewId, ColorStateList color) {
		addAction(new SetRippleDrawableColor(viewId, color));
	}

	public void setTextViewCompoundDrawables(int viewId, Icon left, Icon top, Icon right, Icon bottom) {
		addAction(new TextViewDrawableAction(viewId, false, left, top, right, bottom));
	}

	public void setTextViewCompoundDrawablesRelative(int viewId, Icon start, Icon top, Icon end, Icon bottom) {
		addAction(new TextViewDrawableAction(viewId, true, start, top, end, bottom));
	}

	public void setOnClickPendingIntent(int viewId, PendingIntent pendingIntent) {
		setOnClickResponse(viewId, RemoteResponse.fromPendingIntent(pendingIntent));
	}

	public void setOnClickResponse(int viewId, RemoteResponse response) {
		addAction(new SetOnClickResponse(viewId, response.setInteractionType(RemoteResponse.INTERACTION_TYPE_CLICK)));
	}

	public void setPendingIntentTemplate(int viewId, PendingIntent pendingIntentTemplate) {
		addAction(new SetPendingIntentTemplate(viewId, pendingIntentTemplate));
	}

	public void setOnClickFillInIntent(int viewId, Intent fillInIntent) {
		setOnClickResponse(viewId, RemoteResponse.fromFillInIntent(fillInIntent));
	}

	public void setOnCheckedChangeResponse(int viewId, RemoteResponse response) {
		addAction(new SetOnCheckedChangeResponse(viewId, response.setInteractionType(RemoteResponse.INTERACTION_TYPE_CHECKED_CHANGE)));
	}

	public void setTextColor(int viewId, int color) {
		setInt(viewId, "setTextColor", color);
	}

	public void setTextColor(int viewId, ColorStateList colors) {
		setColorStateList(viewId, "setTextColor", colors);
	}

	public void setRemoteAdapter(int viewId, Intent intent) {
		addAction(new SetRemoteViewsAdapterIntent(viewId, new Intent(intent)));
	}

	/* AOSP setRemoteAdapter(int appWidgetId, int viewId, Intent) (deprecated) -> setRemoteAdapter(viewId, intent) */
	public void setRemoteAdapter(int appWidgetId, int viewId, Intent intent) {
		setRemoteAdapter(viewId, intent);
	}

	public void setRemoteAdapter(int viewId, RemoteCollectionItems items) {
		addAction(new SetRemoteCollectionItemListAdapterAction(viewId, items));
	}

	public void setScrollPosition(int viewId, int position) {
		setInt(viewId, "smoothScrollToPosition", position);
	}

	public void setViewPadding(int viewId, int left, int top, int right, int bottom) {
		addAction(new ViewPaddingAction(viewId, left, top, right, bottom));
	}

	public void setViewLayoutMargin(int viewId, int type, float value, int units) {
		addAction(new LayoutParamAction(viewId, type, LayoutParamAction.VALUE_TYPE_COMPLEX_UNIT, value, units));
	}

	public void setViewLayoutMarginDimen(int viewId, int type, int dimen) {
		addAction(new LayoutParamAction(viewId, type, LayoutParamAction.VALUE_TYPE_RESOURCE, dimen, 0));
	}

	public void setViewLayoutMarginAttr(int viewId, int type, int attr) {
		addAction(new LayoutParamAction(viewId, type, LayoutParamAction.VALUE_TYPE_ATTRIBUTE, attr, 0));
	}

	public void setViewLayoutWidth(int viewId, float width, int units) {
		if (units == TypedValue.COMPLEX_UNIT_PX && (width == ViewGroup.LayoutParams.MATCH_PARENT || width == ViewGroup.LayoutParams.WRAP_CONTENT))
			addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_WIDTH, LayoutParamAction.VALUE_TYPE_RAW, width, 0));
		else
			addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_WIDTH, LayoutParamAction.VALUE_TYPE_COMPLEX_UNIT, width, units));
	}

	public void setViewLayoutWidthDimen(int viewId, int widthDimen) {
		addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_WIDTH, LayoutParamAction.VALUE_TYPE_RESOURCE, widthDimen, 0));
	}

	public void setViewLayoutWidthAttr(int viewId, int widthAttr) {
		addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_WIDTH, LayoutParamAction.VALUE_TYPE_ATTRIBUTE, widthAttr, 0));
	}

	public void setViewLayoutHeight(int viewId, float height, int units) {
		if (units == TypedValue.COMPLEX_UNIT_PX && (height == ViewGroup.LayoutParams.MATCH_PARENT || height == ViewGroup.LayoutParams.WRAP_CONTENT))
			addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_HEIGHT, LayoutParamAction.VALUE_TYPE_RAW, height, 0));
		else
			addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_HEIGHT, LayoutParamAction.VALUE_TYPE_COMPLEX_UNIT, height, units));
	}

	public void setViewLayoutHeightDimen(int viewId, int heightDimen) {
		addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_HEIGHT, LayoutParamAction.VALUE_TYPE_RESOURCE, heightDimen, 0));
	}

	public void setViewLayoutHeightAttr(int viewId, int heightAttr) {
		addAction(new LayoutParamAction(viewId, LayoutParamAction.LAYOUT_HEIGHT, LayoutParamAction.VALUE_TYPE_ATTRIBUTE, heightAttr, 0));
	}

	public void setViewOutlinePreferredRadius(int viewId, float radius, int units) {
		addAction(new SetViewOutlinePreferredRadiusAction(viewId, LayoutParamAction.VALUE_TYPE_COMPLEX_UNIT, radius, units));
	}

	public void setViewOutlinePreferredRadiusDimen(int viewId, int resId) {
		addAction(new SetViewOutlinePreferredRadiusAction(viewId, LayoutParamAction.VALUE_TYPE_RESOURCE, resId, 0));
	}

	public void setViewOutlinePreferredRadiusAttr(int viewId, int attrId) {
		addAction(new SetViewOutlinePreferredRadiusAction(viewId, LayoutParamAction.VALUE_TYPE_ATTRIBUTE, attrId, 0));
	}

	/* ---- reflection setters ---- */

	/** AOSP RemoteViews.setContentDescription(): setCharSequence(viewId, "setContentDescription", ...) */
	public void setContentDescription(int viewId, CharSequence contentDescription) {
		setCharSequence(viewId, "setContentDescription", contentDescription);
	}

	public void setBoolean(int viewId, String methodName, boolean value) {
		addAction(new ReflectionAction(viewId, methodName, T_BOOLEAN, value));
	}

	public void setByte(int viewId, String methodName, byte value) {
		addAction(new ReflectionAction(viewId, methodName, T_BYTE, value));
	}

	public void setShort(int viewId, String methodName, short value) {
		addAction(new ReflectionAction(viewId, methodName, T_SHORT, value));
	}

	public void setInt(int viewId, String methodName, int value) {
		addAction(new ReflectionAction(viewId, methodName, T_INT, value));
	}

	public void setLong(int viewId, String methodName, long value) {
		addAction(new ReflectionAction(viewId, methodName, T_LONG, value));
	}

	public void setFloat(int viewId, String methodName, float value) {
		addAction(new ReflectionAction(viewId, methodName, T_FLOAT, value));
	}

	public void setDouble(int viewId, String methodName, double value) {
		addAction(new ReflectionAction(viewId, methodName, T_DOUBLE, value));
	}

	public void setChar(int viewId, String methodName, char value) {
		addAction(new ReflectionAction(viewId, methodName, T_CHAR, value));
	}

	public void setString(int viewId, String methodName, String value) {
		addAction(new ReflectionAction(viewId, methodName, T_STRING, value));
	}

	public void setCharSequence(int viewId, String methodName, CharSequence value) {
		addAction(new ReflectionAction(viewId, methodName, T_CHAR_SEQUENCE, value));
	}

	public void setUri(int viewId, String methodName, Uri value) {
		addAction(new ReflectionAction(viewId, methodName, T_URI, value));
	}

	public void setBitmap(int viewId, String methodName, Bitmap value) {
		addAction(new ReflectionAction(viewId, methodName, T_BITMAP, value));
	}

	public void setBundle(int viewId, String methodName, Bundle value) {
		addAction(new ReflectionAction(viewId, methodName, T_BUNDLE, value));
	}

	public void setIntent(int viewId, String methodName, Intent value) {
		addAction(new ReflectionAction(viewId, methodName, T_INTENT, value));
	}

	public void setIcon(int viewId, String methodName, Icon value) {
		addAction(new ReflectionAction(viewId, methodName, T_ICON, value));
	}

	public void setIcon(int viewId, String methodName, Icon notNight, Icon night) {
		addAction(new NightModeReflectionAction(viewId, methodName, T_ICON, notNight, night));
	}

	public void setBlendMode(int viewId, String methodName, BlendMode value) {
		addAction(new ReflectionAction(viewId, methodName, T_BLEND_MODE, value));
	}

	public void setColorStateList(int viewId, String methodName, ColorStateList value) {
		addAction(new ReflectionAction(viewId, methodName, T_COLOR_STATE_LIST, value));
	}

	public void setColorStateList(int viewId, String methodName, ColorStateList notNight, ColorStateList night) {
		addAction(new NightModeReflectionAction(viewId, methodName, T_COLOR_STATE_LIST, notNight, night));
	}

	public void setColorStateList(int viewId, String methodName, int colorResource) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_COLOR_STATE_LIST, RES_COLOR, colorResource, false));
	}

	public void setColorStateListAttr(int viewId, String methodName, int colorAttr) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_COLOR_STATE_LIST, RES_COLOR, colorAttr, true));
	}

	public void setColor(int viewId, String methodName, int colorResource) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_INT, RES_COLOR, colorResource, false));
	}

	public void setColorAttr(int viewId, String methodName, int colorAttribute) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_INT, RES_COLOR, colorAttribute, true));
	}

	public void setColorInt(int viewId, String methodName, int notNight, int night) {
		addAction(new NightModeReflectionAction(viewId, methodName, T_INT, notNight, night));
	}

	public void setIntDimen(int viewId, String methodName, int dimenResource) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_INT, RES_DIMEN, dimenResource, false));
	}

	public void setIntDimen(int viewId, String methodName, float value, int unit) {
		addAction(new ComplexUnitDimensionReflectionAction(viewId, methodName, T_INT, value, unit));
	}

	public void setIntDimenAttr(int viewId, String methodName, int dimenAttr) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_INT, RES_DIMEN, dimenAttr, true));
	}

	public void setFloatDimen(int viewId, String methodName, int dimenResource) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_FLOAT, RES_DIMEN, dimenResource, false));
	}

	public void setFloatDimen(int viewId, String methodName, float value, int unit) {
		addAction(new ComplexUnitDimensionReflectionAction(viewId, methodName, T_FLOAT, value, unit));
	}

	public void setFloatDimenAttr(int viewId, String methodName, int dimenAttr) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_FLOAT, RES_DIMEN, dimenAttr, true));
	}

	public void setCharSequence(int viewId, String methodName, int stringResource) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_CHAR_SEQUENCE, RES_STRING, stringResource, false));
	}

	public void setCharSequenceAttr(int viewId, String methodName, int stringAttribute) {
		addAction(new ResourceReflectionAction(viewId, methodName, T_CHAR_SEQUENCE, RES_STRING, stringAttribute, true));
	}

	/* ---- Parcelable ---- */

	@Override
	public int describeContents() {
		return 0;
	}

	@Override
	public void writeToParcel(Parcel dest, int flags) {
		if (mSizedRemoteViews != null) {
			dest.writeInt(MODE_HAS_SIZED_REMOTEVIEWS);
			dest.writeInt(mSizedRemoteViews.length);
			for (RemoteViews v : mSizedRemoteViews)
				v.writeToParcel(dest, flags);
		} else if (mLandscape != null) {
			dest.writeInt(MODE_HAS_LANDSCAPE_AND_PORTRAIT);
			mLandscape.writeToParcel(dest, flags);
			mPortrait.writeToParcel(dest, flags);
		} else if (mHasDrawInstructions) {
			dest.writeInt(MODE_DRAW_INSTRUCTIONS);
			dest.writeInt(mDrawInstructions.mInstructions.size());
			for (byte[] instruction : mDrawInstructions.mInstructions)
				dest.writeByteArray(instruction);
		} else {
			dest.writeInt(MODE_NORMAL);
			dest.writeString(mPackage);
			dest.writeInt(mLayoutId);
			dest.writeInt(mViewId);
			dest.writeInt(mIdealSize != null ? 1 : 0);
			if (mIdealSize != null) {
				dest.writeFloat(mIdealSize.getWidth());
				dest.writeFloat(mIdealSize.getHeight());
			}
			dest.writeInt(mActions.size());
			for (Action a : mActions) {
				dest.writeInt(a.getActionTag());
				a.write(dest, flags);
			}
		}
	}

	public static final Parcelable.Creator<RemoteViews> CREATOR = new Parcelable.Creator<RemoteViews>() {
		@Override
		public RemoteViews createFromParcel(Parcel parcel) {
			return new RemoteViews(parcel);
		}

		@Override
		public RemoteViews[] newArray(int size) {
			return new RemoteViews[size];
		}
	};

	private static Action readAction(Parcel p, boolean legacy) {
		int tag = p.readInt();
		int viewId = p.readInt();
		if (legacy) {
			switch (tag) {
				case 31: tag = SetOnCheckedChangeResponse.TAG; break;
				case 32: tag = ResourceReflectionAction.TAG; break;
				case 33: tag = ComplexUnitDimensionReflectionAction.TAG; break;
				case 35: tag = SetViewOutlinePreferredRadiusAction.TAG; break;
				case 37: tag = SetRemoteCollectionItemListAdapterAction.TAG; break;
			}
		}
		switch (tag) {
			case ReflectionAction.TAG: {
				ReflectionAction action = new ReflectionAction(viewId, p);
				// Older ATL versions encoded the convenience setter as reflection.
				if (action.type == T_BOOLEAN && "setChecked".equals(action.methodName))
					return new SetCompoundButtonCheckedAction(viewId, (Boolean)action.value);
				return action;
			}
			case SetCompoundButtonCheckedAction.TAG:
				return new SetCompoundButtonCheckedAction(viewId, p.readInt() != 0);
			case SetRadioGroupCheckedAction.TAG:
				return new SetRadioGroupCheckedAction(viewId, p.readInt());
			case RemoveFromParentAction.TAG:
				return new RemoveFromParentAction(viewId);
			case SetRemoteInputsAction.TAG:
				return new SetRemoteInputsAction(viewId, p.createTypedArray(RemoteInput.CREATOR));
			case SetDrawableTint.TAG:
				return new SetDrawableTint(viewId, p.readInt() != 0, p.readInt(), SetDrawableTint.readMode(p));
			case SetRippleDrawableColor.TAG:
				return new SetRippleDrawableColor(viewId, p.readTypedObject(ColorStateList.CREATOR));
			case NightModeReflectionAction.TAG:
				return new NightModeReflectionAction(viewId, p);
			case ResourceReflectionAction.TAG:
			case ResourceReflectionAction.ATTRIBUTE_TAG:
				return new ResourceReflectionAction(viewId, p);
			case ComplexUnitDimensionReflectionAction.TAG:
				return new ComplexUnitDimensionReflectionAction(viewId, p);
			case TextViewSizeAction.TAG:
				return new TextViewSizeAction(viewId, p.readInt(), p.readFloat());
			case TextViewDrawableAction.TAG: {
				boolean relative = p.readInt() != 0;
				if (p.readInt() != 0)
					return new TextViewDrawableAction(viewId, relative, p.readTypedObject(Icon.CREATOR),
							p.readTypedObject(Icon.CREATOR), p.readTypedObject(Icon.CREATOR), p.readTypedObject(Icon.CREATOR));
				return new TextViewDrawableAction(viewId, relative, p.readInt(), p.readInt(), p.readInt(), p.readInt());
			}
			case ViewContentNavigation.TAG:
				return new ViewContentNavigation(viewId, p.readInt() != 0);
			case ViewPaddingAction.TAG:
				return new ViewPaddingAction(viewId, p.readInt(), p.readInt(), p.readInt(), p.readInt());
			case LayoutParamAction.TAG:
				return new LayoutParamAction(viewId, p.readInt(), p.readInt(), p.readFloat(), p.readInt());
			case SetViewOutlinePreferredRadiusAction.TAG:
				return new SetViewOutlinePreferredRadiusAction(viewId, p.readInt(), p.readFloat(), p.readInt());
			case ViewGroupActionAdd.TAG:
				return new ViewGroupActionAdd(viewId, new RemoteViews(p), p.readInt(), p.readInt());
			case ViewGroupActionRemove.TAG:
				return legacy ? new ViewGroupActionRemove(viewId) : new ViewGroupActionRemove(viewId, p.readInt());
			case SetEmptyView.TAG:
				return new SetEmptyView(viewId, p.readInt());
			case SetOnClickResponse.TAG:
				return new SetOnClickResponse(viewId, RemoteResponse.read(p));
			case SetOnCheckedChangeResponse.TAG:
				return new SetOnCheckedChangeResponse(viewId, RemoteResponse.read(p));
			case SetPendingIntentTemplate.TAG:
				return new SetPendingIntentTemplate(viewId, (PendingIntent)p.readParcelable(RemoteViews.class.getClassLoader()));
			case SetRemoteViewsAdapterIntent.TAG:
				return new SetRemoteViewsAdapterIntent(viewId, p.readTypedObject(Intent.CREATOR));
			case SetRemoteCollectionItemListAdapterAction.TAG:
				return new SetRemoteCollectionItemListAdapterAction(viewId, new RemoteCollectionItems(p));
			default:
				throw new ActionException("Tag " + tag + " not found");
		}
	}

	/* ---- actions ---- */

	private static abstract class Action {
		int viewId;

		abstract void apply(View root, ViewGroup rootParent);

		public abstract int getActionTag();

		String getUniqueKey() {
			return getActionTag() + "_" + viewId;
		}

		static final int MERGE_REPLACE = 0;
		static final int MERGE_APPEND = 1;
		static final int MERGE_IGNORE = 2;

		public int mergeBehavior() {
			return MERGE_REPLACE;
		}

		// Every action starts with its target. RemoveFromParent needs only this field.
		void write(Parcel dest, int flags) {
			dest.writeInt(viewId);
		}
	}

	/* AOSP BaseReflectionAction value types */
	private static final int T_BOOLEAN = 1;
	private static final int T_BYTE = 2;
	private static final int T_SHORT = 3;
	private static final int T_INT = 4;
	private static final int T_LONG = 5;
	private static final int T_FLOAT = 6;
	private static final int T_DOUBLE = 7;
	private static final int T_CHAR = 8;
	private static final int T_STRING = 9;
	private static final int T_CHAR_SEQUENCE = 10;
	private static final int T_URI = 11;
	private static final int T_BITMAP = 12;
	private static final int T_BUNDLE = 13;
	private static final int T_INTENT = 14;
	private static final int T_COLOR_STATE_LIST = 15;
	private static final int T_ICON = 16;
	private static final int T_BLEND_MODE = 17;

	private static void writeValue(Parcel p, int type, Object v, int flags) {
		switch (type) {
			case T_BOOLEAN: p.writeInt((Boolean)v ? 1 : 0); break;
			case T_BYTE: p.writeByte((Byte)v); break;
			case T_SHORT: p.writeInt((Short)v); break;
			case T_INT: p.writeInt((Integer)v); break;
			case T_LONG: p.writeLong((Long)v); break;
			case T_FLOAT: p.writeFloat((Float)v); break;
			case T_DOUBLE: p.writeDouble((Double)v); break;
			case T_CHAR: p.writeInt((Character)v); break;
			case T_STRING: p.writeString((String)v); break;
			case T_CHAR_SEQUENCE: p.writeCharSequence((CharSequence)v); break;
			case T_BUNDLE: p.writeBundle((Bundle)v); break;
			case T_BLEND_MODE: p.writeInt(v == null ? -1 : BlendMode.toValue((BlendMode)v)); break;
			default: p.writeParcelable((Parcelable)v, flags); break;
		}
	}

	private static Object readValue(Parcel p, int type) {
		switch (type) {
			case T_BOOLEAN: return p.readInt() != 0;
			case T_BYTE: return p.readByte();
			case T_SHORT: return (short)p.readInt();
			case T_INT: return p.readInt();
			case T_LONG: return p.readLong();
			case T_FLOAT: return p.readFloat();
			case T_DOUBLE: return p.readDouble();
			case T_CHAR: return (char)p.readInt();
			case T_STRING: return p.readString();
			case T_CHAR_SEQUENCE: return p.readCharSequence();
			case T_BUNDLE: return p.readBundle();
			case T_BLEND_MODE: { int m = p.readInt(); return m == -1 ? null : BlendMode.fromValue(m); }
			default: return p.readParcelable(RemoteViews.class.getClassLoader());
		}
	}

	// ATL strips hidden framework annotations. Keep the Android 36 @RemoteView
	// class list explicit so a layout cannot opt a custom class into remote calls.
	private static boolean isRemoteView(Class<?> type) {
		return type == ViewStub.class
				|| type == AbsoluteLayout.class
				|| type == AnalogClock.class
				|| type == Button.class
				|| type == CheckBox.class
				|| type == Chronometer.class
				|| type == FrameLayout.class
				|| type == GridLayout.class
				|| type == GridView.class
				|| type == ImageButton.class
				|| type == ImageView.class
				|| type == LinearLayout.class
				|| type == ListView.class
				|| type == ProgressBar.class
				|| type == RadioButton.class
				|| type == RadioGroup.class
				|| type == RelativeLayout.class
				|| type == Switch.class
				|| type == TextClock.class
				|| type == TextView.class
				|| type == ViewFlipper.class;
	}

	// Match @RemotableViewMethod by receiver and parameter type. Direct
	// dispatch keeps method names and signatures from parcels out of reflection.
	private static void invoke(View root, int viewId, String methodName, int type, Object value) {
		View view = root.findViewById(viewId);
		if (view == null)
			return;
		if (methodName == null || (!isRemoteView(view.getClass()) && view.getClass() != View.class
				&& view.getClass() != ViewAnimator.class))
			throw new ActionException("Invalid remote target");
		try {
			if (type == T_BLEND_MODE && "setForegroundTintBlendMode".equals(methodName)) {
				view.setForegroundTintBlendMode((BlendMode)value); return;
			}
			if (type == T_CHAR_SEQUENCE) {
				switch (methodName) {
					case "setContentDescription": view.setContentDescription((CharSequence)value); return;
					case "setStateDescription": view.setStateDescription((CharSequence)value); return;
				}
			}
			if (type == T_COLOR_STATE_LIST) {
				switch (methodName) {
					case "setBackgroundTintList": view.setBackgroundTintList((ColorStateList)value); return;
					case "setForegroundTintList": view.setForegroundTintList((ColorStateList)value); return;
				}
			}
			if (type == T_BOOLEAN) {
				switch (methodName) {
					case "setClipToOutline": view.setClipToOutline((Boolean)value); return;
					case "setEnabled": view.setEnabled((Boolean)value); return;
					case "setFocusable": view.setFocusable((Boolean)value); return;
					case "setFocusableInTouchMode": view.setFocusableInTouchMode((Boolean)value); return;
					case "setFocusedByDefault": view.setFocusedByDefault((Boolean)value); return;
				}
			}
			if (type == T_FLOAT) {
				switch (methodName) {
					case "setElevation": view.setElevation((Float)value); return;
					case "setPivotX": view.setPivotX((Float)value); return;
					case "setPivotY": view.setPivotY((Float)value); return;
					case "setRotation": view.setRotation((Float)value); return;
					case "setRotationX": view.setRotationX((Float)value); return;
					case "setRotationY": view.setRotationY((Float)value); return;
					case "setScaleX": view.setScaleX((Float)value); return;
					case "setScaleY": view.setScaleY((Float)value); return;
					case "setTranslationX": view.setTranslationX((Float)value); return;
					case "setTranslationY": view.setTranslationY((Float)value); return;
					case "setTranslationZ": view.setTranslationZ((Float)value); return;
				}
			}
			if (type == T_INT) {
				switch (methodName) {
					case "setAccessibilityTraversalAfter": view.setAccessibilityTraversalAfter((Integer)value); return;
					case "setAccessibilityTraversalBefore": view.setAccessibilityTraversalBefore((Integer)value); return;
					case "setBackgroundColor": view.setBackgroundColor((Integer)value); return;
					case "setBackgroundResource": view.setBackgroundResource((Integer)value); return;
					case "setFocusable": view.setFocusable((Integer)value); return;
					case "setLabelFor": view.setLabelFor((Integer)value); return;
					case "setLayoutDirection": view.setLayoutDirection((Integer)value); return;
					case "setMinimumHeight": view.setMinimumHeight((Integer)value); return;
					case "setMinimumWidth": view.setMinimumWidth((Integer)value); return;
					case "setScrollIndicators": view.setScrollIndicators((Integer)value); return;
					case "setVisibility": view.setVisibility((Integer)value); return;
				}
			}
			if (type == T_STRING && view instanceof AnalogClock && "setTimeZone".equals(methodName)) {
				((AnalogClock)view).setTimeZone((String)value); return;
			}
			if (type == T_STRING && view instanceof Chronometer && "setFormat".equals(methodName)) {
				((Chronometer)view).setFormat((String)value); return;
			}
			if (type == T_BOOLEAN && view instanceof Chronometer) {
				switch (methodName) {
					case "setCountDown": ((Chronometer)view).setCountDown((Boolean)value); return;
					case "setStarted": ((Chronometer)view).setStarted((Boolean)value); return;
				}
			}
			if (type == T_LONG && view instanceof Chronometer && "setBase".equals(methodName)) {
				((Chronometer)view).setBase((Long)value); return;
			}
			if (type == T_COLOR_STATE_LIST && view instanceof CompoundButton && "setButtonTintList".equals(methodName)) {
				((CompoundButton)view).setButtonTintList((ColorStateList)value); return;
			}
			if (type == T_INT && view instanceof CompoundButton && "setButtonDrawable".equals(methodName)) {
				((CompoundButton)view).setButtonDrawable((Integer)value); return;
			}
			if (type == T_BOOLEAN && view instanceof FrameLayout && "setMeasureAllChildren".equals(methodName)) {
				((FrameLayout)view).setMeasureAllChildren((Boolean)value); return;
			}
			if (type == T_INT && view instanceof GridLayout) {
				switch (methodName) {
					case "setAlignmentMode": ((GridLayout)view).setAlignmentMode((Integer)value); return;
					case "setColumnCount": ((GridLayout)view).setColumnCount((Integer)value); return;
					case "setRowCount": ((GridLayout)view).setRowCount((Integer)value); return;
				}
			}
			if (type == T_INT && view instanceof GridView) {
				switch (methodName) {
					case "setColumnWidth": ((GridView)view).setColumnWidth((Integer)value); return;
					case "setGravity": ((GridView)view).setGravity((Integer)value); return;
					case "setHorizontalSpacing": ((GridView)view).setHorizontalSpacing((Integer)value); return;
					case "setNumColumns": ((GridView)view).setNumColumns((Integer)value); return;
					case "setStretchMode": ((GridView)view).setStretchMode((Integer)value); return;
					case "setVerticalSpacing": ((GridView)view).setVerticalSpacing((Integer)value); return;
				}
			}
			if (type == T_BITMAP && view instanceof ImageView && "setImageBitmap".equals(methodName)) {
				((ImageView)view).setImageBitmap((Bitmap)value); return;
			}
			if (type == T_BLEND_MODE && view instanceof ImageView && "setImageTintBlendMode".equals(methodName)) {
				((ImageView)view).setImageTintBlendMode((BlendMode)value); return;
			}
			if (type == T_COLOR_STATE_LIST && view instanceof ImageView && "setImageTintList".equals(methodName)) {
				((ImageView)view).setImageTintList((ColorStateList)value); return;
			}
			if (type == T_ICON && view instanceof ImageView && "setImageIcon".equals(methodName)) {
				((ImageView)view).setImageIcon((Icon)value); return;
			}
			if (type == T_URI && view instanceof ImageView && "setImageURI".equals(methodName)) {
				((ImageView)view).setImageURI((Uri)value); return;
			}
			if (type == T_BOOLEAN && view instanceof ImageView && "setAdjustViewBounds".equals(methodName)) {
				((ImageView)view).setAdjustViewBounds((Boolean)value); return;
			}
			if (type == T_INT && view instanceof ImageView) {
				switch (methodName) {
					case "setAlpha": ((ImageView)view).setAlpha((Integer)value); return;
					case "setColorFilter": ((ImageView)view).setColorFilter((Integer)value); return;
					case "setImageAlpha": ((ImageView)view).setImageAlpha((Integer)value); return;
					case "setImageLevel": ((ImageView)view).setImageLevel((Integer)value); return;
					case "setImageResource": ((ImageView)view).setImageResource((Integer)value); return;
					case "setMaxHeight": ((ImageView)view).setMaxHeight((Integer)value); return;
					case "setMaxWidth": ((ImageView)view).setMaxWidth((Integer)value); return;
				}
			}
			if (type == T_BOOLEAN && view instanceof LinearLayout) {
				switch (methodName) {
					case "setBaselineAligned": ((LinearLayout)view).setBaselineAligned((Boolean)value); return;
					case "setMeasureWithLargestChildEnabled": ((LinearLayout)view).setMeasureWithLargestChildEnabled((Boolean)value); return;
				}
			}
			if (type == T_FLOAT && view instanceof LinearLayout && "setWeightSum".equals(methodName)) {
				((LinearLayout)view).setWeightSum((Float)value); return;
			}
			if (type == T_INT && view instanceof LinearLayout) {
				switch (methodName) {
					case "setBaselineAlignedChildIndex": ((LinearLayout)view).setBaselineAlignedChildIndex((Integer)value); return;
					case "setGravity": ((LinearLayout)view).setGravity((Integer)value); return;
					case "setHorizontalGravity": ((LinearLayout)view).setHorizontalGravity((Integer)value); return;
					case "setVerticalGravity": ((LinearLayout)view).setVerticalGravity((Integer)value); return;
				}
			}
			if (type == T_INT && view instanceof ListView) {
				switch (methodName) {
					case "smoothScrollByOffset": ((ListView)view).smoothScrollByOffset((Integer)value); return;
					case "smoothScrollToPosition": ((ListView)view).smoothScrollToPosition((Integer)value); return;
				}
			}
			if (type == T_BLEND_MODE && view instanceof ProgressBar) {
				switch (methodName) {
					case "setIndeterminateTintBlendMode": ((ProgressBar)view).setIndeterminateTintBlendMode((BlendMode)value); return;
					case "setProgressBackgroundTintBlendMode": ((ProgressBar)view).setProgressBackgroundTintBlendMode((BlendMode)value); return;
					case "setProgressTintBlendMode": ((ProgressBar)view).setProgressTintBlendMode((BlendMode)value); return;
					case "setSecondaryProgressTintBlendMode": ((ProgressBar)view).setSecondaryProgressTintBlendMode((BlendMode)value); return;
				}
			}
			if (type == T_COLOR_STATE_LIST && view instanceof ProgressBar) {
				switch (methodName) {
					case "setIndeterminateTintList": ((ProgressBar)view).setIndeterminateTintList((ColorStateList)value); return;
					case "setProgressBackgroundTintList": ((ProgressBar)view).setProgressBackgroundTintList((ColorStateList)value); return;
					case "setProgressTintList": ((ProgressBar)view).setProgressTintList((ColorStateList)value); return;
					case "setSecondaryProgressTintList": ((ProgressBar)view).setSecondaryProgressTintList((ColorStateList)value); return;
				}
			}
			if (type == T_BOOLEAN && view instanceof ProgressBar && "setIndeterminate".equals(methodName)) {
				((ProgressBar)view).setIndeterminate((Boolean)value); return;
			}
			if (type == T_INT && view instanceof ProgressBar) {
				switch (methodName) {
					case "setMax": ((ProgressBar)view).setMax((Integer)value); return;
					case "setMin": ((ProgressBar)view).setMin((Integer)value); return;
					case "setProgress": ((ProgressBar)view).setProgress((Integer)value); return;
					case "setSecondaryProgress": ((ProgressBar)view).setSecondaryProgress((Integer)value); return;
				}
			}
			if (type == T_INT && view instanceof RelativeLayout) {
				switch (methodName) {
					case "setGravity": ((RelativeLayout)view).setGravity((Integer)value); return;
					case "setHorizontalGravity": ((RelativeLayout)view).setHorizontalGravity((Integer)value); return;
					case "setIgnoreGravity": ((RelativeLayout)view).setIgnoreGravity((Integer)value); return;
					case "setVerticalGravity": ((RelativeLayout)view).setVerticalGravity((Integer)value); return;
				}
			}
			if (type == T_CHAR_SEQUENCE && view instanceof Switch) {
				switch (methodName) {
					case "setTextOff": ((Switch)view).setTextOff((CharSequence)value); return;
					case "setTextOn": ((Switch)view).setTextOn((CharSequence)value); return;
				}
			}
			if (type == T_BOOLEAN && view instanceof Switch && "setSplitTrack".equals(methodName)) {
				((Switch)view).setSplitTrack((Boolean)value); return;
			}
			if (type == T_INT && view instanceof Switch) {
				switch (methodName) {
					case "setSwitchMinWidth": ((Switch)view).setSwitchMinWidth((Integer)value); return;
					case "setSwitchPadding": ((Switch)view).setSwitchPadding((Integer)value); return;
					case "setThumbTextPadding": ((Switch)view).setThumbTextPadding((Integer)value); return;
				}
			}
			if (type == T_CHAR_SEQUENCE && view instanceof TextClock) {
				switch (methodName) {
					case "setFormat12Hour": ((TextClock)view).setFormat12Hour((CharSequence)value); return;
					case "setFormat24Hour": ((TextClock)view).setFormat24Hour((CharSequence)value); return;
				}
			}
			if (type == T_STRING && view instanceof TextClock && "setTimeZone".equals(methodName)) {
				((TextClock)view).setTimeZone((String)value); return;
			}
			if (type == T_CHAR_SEQUENCE && view instanceof TextView) {
				switch (methodName) {
					case "setError": ((TextView)view).setError((CharSequence)value); return;
					case "setHint": ((TextView)view).setHint((CharSequence)value); return;
					case "setText": ((TextView)view).setText((CharSequence)value); return;
					case "setTextKeepState": ((TextView)view).setTextKeepState((CharSequence)value); return;
				}
			}
			if (type == T_COLOR_STATE_LIST && view instanceof TextView && "setTextColor".equals(methodName)) {
				((TextView)view).setTextColor((ColorStateList)value); return;
			}
			if (type == T_STRING && view instanceof TextView && "setFontFeatureSettings".equals(methodName)) {
				((TextView)view).setFontFeatureSettings((String)value); return;
			}
			if (type == T_BOOLEAN && view instanceof TextView) {
				switch (methodName) {
					case "setAllCaps": ((TextView)view).setAllCaps((Boolean)value); return;
					case "setCursorVisible": ((TextView)view).setCursorVisible((Boolean)value); return;
					case "setFreezesText": ((TextView)view).setFreezesText((Boolean)value); return;
					case "setLinksClickable": ((TextView)view).setLinksClickable((Boolean)value); return;
					case "setSelectAllOnFocus": ((TextView)view).setSelectAllOnFocus((Boolean)value); return;
					case "setShowSoftInputOnFocus": ((TextView)view).setShowSoftInputOnFocus((Boolean)value); return;
					case "setSingleLine": ((TextView)view).setSingleLine((Boolean)value); return;
				}
			}
			if (type == T_FLOAT && view instanceof TextView) {
				switch (methodName) {
					case "setLetterSpacing": ((TextView)view).setLetterSpacing((Float)value); return;
					case "setTextScaleX": ((TextView)view).setTextScaleX((Float)value); return;
					case "setTextSize": ((TextView)view).setTextSize((Float)value); return;
				}
			}
			if (type == T_INT && view instanceof TextView) {
				switch (methodName) {
					case "setAutoLinkMask": ((TextView)view).setAutoLinkMask((Integer)value); return;
					case "setCompoundDrawablePadding": ((TextView)view).setCompoundDrawablePadding((Integer)value); return;
					case "setEms": ((TextView)view).setEms((Integer)value); return;
					case "setGravity": ((TextView)view).setGravity((Integer)value); return;
					case "setHeight": ((TextView)view).setHeight((Integer)value); return;
					case "setHighlightColor": ((TextView)view).setHighlightColor((Integer)value); return;
					case "setHint": ((TextView)view).setHint((Integer)value); return;
					case "setHintTextColor": ((TextView)view).setHintTextColor((Integer)value); return;
					case "setJustificationMode": ((TextView)view).setJustificationMode((Integer)value); return;
					case "setLines": ((TextView)view).setLines((Integer)value); return;
					case "setLinkTextColor": ((TextView)view).setLinkTextColor((Integer)value); return;
					case "setMaxEms": ((TextView)view).setMaxEms((Integer)value); return;
					case "setMaxHeight": ((TextView)view).setMaxHeight((Integer)value); return;
					case "setMaxLines": ((TextView)view).setMaxLines((Integer)value); return;
					case "setMaxWidth": ((TextView)view).setMaxWidth((Integer)value); return;
					case "setMinEms": ((TextView)view).setMinEms((Integer)value); return;
					case "setMinHeight": ((TextView)view).setMinHeight((Integer)value); return;
					case "setMinLines": ((TextView)view).setMinLines((Integer)value); return;
					case "setMinWidth": ((TextView)view).setMinWidth((Integer)value); return;
					case "setPaintFlags": ((TextView)view).setPaintFlags((Integer)value); return;
					case "setText": ((TextView)view).setText((Integer)value); return;
					case "setTextColor": ((TextView)view).setTextColor((Integer)value); return;
					case "setTextSelectHandle": ((TextView)view).setTextSelectHandle((Integer)value); return;
					case "setTextSelectHandleLeft": ((TextView)view).setTextSelectHandleLeft((Integer)value); return;
					case "setTextSelectHandleRight": ((TextView)view).setTextSelectHandleRight((Integer)value); return;
					case "setWidth": ((TextView)view).setWidth((Integer)value); return;
				}
			}
			if (type == T_INT && view instanceof ViewAnimator && "setDisplayedChild".equals(methodName)) {
				((ViewAnimator)view).setDisplayedChild((Integer)value); return;
			}
			if (type == T_INT && view instanceof ViewStub) {
				switch (methodName) {
					case "setInflatedId": ((ViewStub)view).setInflatedId((Integer)value); return;
					case "setLayoutResource": ((ViewStub)view).setLayoutResource((Integer)value); return;
				}
			}
		} catch (RuntimeException ex) {
			throw new ActionException(ex);
		}
		throw new ActionException("Unsupported remote method " + methodName + " on " + view.getClass().getName());
	}

	private abstract static class BaseReflectionAction extends Action {
		final String methodName;
		final int type;

		BaseReflectionAction(int viewId, String methodName, int type) {
			this.viewId = viewId;
			this.methodName = methodName;
			this.type = type;
		}

		@Override
		final String getUniqueKey() {
			return super.getUniqueKey() + methodName + type;
		}

		@Override
		public final int mergeBehavior() {
			return "smoothScrollBy".equals(methodName) ? MERGE_APPEND : MERGE_REPLACE;
		}
	}

	private static final class ReflectionAction extends BaseReflectionAction {
		static final int TAG = 2;
		final Object value;

		ReflectionAction(int viewId, String methodName, int type, Object value) {
			super(viewId, methodName, type);
			this.value = value;
		}

		ReflectionAction(int viewId, Parcel p) {
			super(viewId, p.readString(), p.readInt());
			value = readValue(p, type);
		}

		void apply(View root, ViewGroup rootParent) {
			invoke(root, viewId, methodName, type, value);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeString(methodName);
			dest.writeInt(type);
			writeValue(dest, type, value, flags);
		}
	}

	/* AOSP NightModeReflectionAction: value chosen by the night bit of the view's configuration */
	private static final class NightModeReflectionAction extends BaseReflectionAction {
		static final int TAG = 30;
		final Object lightValue;
		final Object darkValue;

		NightModeReflectionAction(int viewId, String methodName, int type, Object lightValue, Object darkValue) {
			super(viewId, methodName, type);
			this.lightValue = lightValue;
			this.darkValue = darkValue;
		}

		NightModeReflectionAction(int viewId, Parcel p) {
			super(viewId, p.readString(), p.readInt());
			lightValue = readValue(p, type);
			darkValue = readValue(p, type);
		}

		void apply(View root, ViewGroup rootParent) {
			View view = root.findViewById(viewId);
			if (view == null)
				return;
			Configuration configuration = view.getResources().getConfiguration();
			boolean night = (configuration.uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
			invoke(root, viewId, methodName, type, night ? darkValue : lightValue);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeString(methodName);
			dest.writeInt(type);
			writeValue(dest, type, lightValue, flags);
			writeValue(dest, type, darkValue, flags);
		}
	}

	private static final int RES_DIMEN = 1;
	private static final int RES_COLOR = 2;
	private static final int RES_STRING = 3;

	/* AOSP ResourceReflectionAction and AttributeReflectionAction (attr = true): resolved at apply time */
	private static final class ResourceReflectionAction extends BaseReflectionAction {
		static final int TAG = 24;
		static final int ATTRIBUTE_TAG = 32;
		final int resourceType;
		final int resId;
		final boolean attr;

		ResourceReflectionAction(int viewId, String methodName, int type, int resourceType, int resId, boolean attr) {
			super(viewId, methodName, type);
			this.resourceType = resourceType;
			this.resId = resId;
			this.attr = attr;
		}

		ResourceReflectionAction(int viewId, Parcel p) {
			this(viewId, p.readString(), p.readInt(), p.readInt(), p.readInt(), p.readInt() != 0);
		}

		void apply(View root, ViewGroup rootParent) {
			View view = root.findViewById(viewId);
			if (view == null)
				return;
			Object value;
			try {
				if (attr) {
					TypedArray a = view.getContext().obtainStyledAttributes(new int[] {resId});
					try {
						value = fromTypedArray(a);
					} finally {
						a.recycle();
					}
				} else {
					value = fromResources(view);
				}
			} catch (Throwable t) {
				throw new ActionException(t);
			}
			invoke(root, viewId, methodName, type, value);
		}

		private Object fromTypedArray(TypedArray a) {
			switch (resourceType) {
				case RES_COLOR:
					return type == T_INT ? (Object)a.getColor(0, 0) : a.getColorStateList(0);
				case RES_DIMEN:
					return type == T_INT ? (Object)a.getDimensionPixelSize(0, 0) : a.getDimension(0, 0);
				default:
					return a.getText(0);
			}
		}

		private Object fromResources(View view) {
			android.content.res.Resources res = view.getResources();
			switch (resourceType) {
				case RES_COLOR:
					if (type == T_INT)
						return resId == 0 ? 0 : res.getColor(resId, view.getContext().getTheme());
					return resId == 0 ? null : res.getColorStateList(resId, view.getContext().getTheme());
				case RES_DIMEN:
					if (type == T_INT)
						return resId == 0 ? 0 : res.getDimensionPixelSize(resId);
					return resId == 0 ? 0f : res.getDimension(resId);
				default:
					return resId == 0 ? null : res.getText(resId);
			}
		}

		public int getActionTag() { return attr ? ATTRIBUTE_TAG : TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeString(methodName);
			dest.writeInt(type);
			dest.writeInt(resourceType);
			dest.writeInt(resId);
			dest.writeInt(attr ? 1 : 0);
		}
	}

	/* AOSP TypedValue.complexToDimensionPixelSize() rounding, applied to applyDimension(units, value) */
	private static int toPixelSize(float value, int units, DisplayMetrics metrics) {
		final float f = TypedValue.applyDimension(units, value, metrics);
		final int res = (int)((f >= 0) ? (f + 0.5f) : (f - 0.5f));
		if (res != 0)
			return res;
		if (value == 0)
			return 0;
		if (value > 0)
			return 1;
		return -1;
	}

	/* AOSP ComplexUnitDimensionReflectionAction */
	private static final class ComplexUnitDimensionReflectionAction extends BaseReflectionAction {
		static final int TAG = 25;
		final float value;
		final int unit;

		ComplexUnitDimensionReflectionAction(int viewId, String methodName, int type, float value, int unit) {
			super(viewId, methodName, type);
			if (unit < TypedValue.COMPLEX_UNIT_PX || unit > TypedValue.COMPLEX_UNIT_MM)
				throw new IllegalArgumentException("Must be a valid COMPLEX_UNIT_*: " + unit);
			this.value = value;
			this.unit = unit;
		}

		ComplexUnitDimensionReflectionAction(int viewId, Parcel p) {
			this(viewId, p.readString(), p.readInt(), p.readFloat(), p.readInt());
		}

		void apply(View root, ViewGroup rootParent) {
			View view = root.findViewById(viewId);
			if (view == null)
				return;
			DisplayMetrics dm = view.getResources().getDisplayMetrics();
			Object v = type == T_INT ? (Object)toPixelSize(value, unit, dm) : TypedValue.applyDimension(unit, value, dm);
			invoke(root, viewId, methodName, type, v);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeString(methodName);
			dest.writeInt(type);
			dest.writeFloat(value);
			dest.writeInt(unit);
		}
	}

	/* AOSP TextViewSizeAction */
	private static final class TextViewSizeAction extends Action {
		static final int TAG = 13;
		final int units;
		final float size;

		TextViewSizeAction(int viewId, int units, float size) {
			this.viewId = viewId;
			this.units = units;
			this.size = size;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target instanceof TextView)
				((TextView)target).setTextSize(units, size);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(units);
			dest.writeFloat(size);
		}
	}

	private static final class RemoveFromParentAction extends Action {
		static final int TAG = 23;

		RemoveFromParentAction(int viewId) {
			this.viewId = viewId;
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (target != null && target != root && target.getParent() instanceof ViewGroup)
				((ViewGroup)target.getParent()).removeView(target);
		}

		@Override public int mergeBehavior() { return MERGE_APPEND; }
		@Override public int getActionTag() { return TAG; }
	}

	private static final class SetRemoteInputsAction extends Action {
		static final int TAG = 18;
		final RemoteInput[] inputs;

		SetRemoteInputsAction(int viewId, RemoteInput[] inputs) {
			this.viewId = viewId;
			this.inputs = inputs;
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (target != null)
				target.setTagInternal(com.android.internal.R.id.remote_input_tag, inputs == null ? null : inputs.clone());
		}

		@Override public int getActionTag() { return TAG; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeTypedArray(inputs, flags);
		}
	}

	private static final class SetDrawableTint extends Action {
		static final int TAG = 3;
		final boolean background;
		final int color;
		final PorterDuff.Mode mode;

		SetDrawableTint(int viewId, boolean background, int color, PorterDuff.Mode mode) {
			this.viewId = viewId;
			this.background = background;
			this.color = color;
			this.mode = java.util.Objects.requireNonNull(mode);
		}

		static PorterDuff.Mode readMode(Parcel p) {
			int id = p.readInt();
			for (PorterDuff.Mode mode : PorterDuff.Mode.values())
				if (mode.nativeInt == id)
					return mode;
			throw new ActionException("Invalid drawable tint mode " + id);
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (target == null)
				return;
			Drawable drawable = background ? target.getBackground()
					: target instanceof ImageView ? ((ImageView)target).getDrawable() : null;
			if (drawable != null)
				drawable.mutate().setColorFilter(color, mode);
		}

		@Override public int getActionTag() { return TAG; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(background ? 1 : 0);
			dest.writeInt(color);
			dest.writeInt(mode.nativeInt);
		}
	}

	private static final class SetRippleDrawableColor extends Action {
		static final int TAG = 21;
		final ColorStateList color;

		SetRippleDrawableColor(int viewId, ColorStateList color) {
			this.viewId = viewId;
			this.color = color;
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			Drawable background = target == null ? null : target.getBackground();
			if (background instanceof RippleDrawable && color != null)
				((RippleDrawable)background.mutate()).setColor(color);
		}

		@Override public int getActionTag() { return TAG; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeTypedObject(color, flags);
		}
	}

	// Temporarily suspend only the listener installed by RemoteViews, never
	// a host listener. The previous and new radio selections can both change.
	private static void setRemoteListenerEnabled(View target, boolean enabled) {
		if (!(target instanceof CompoundButton))
			return;
		Object listener = target.getTag(com.android.internal.R.id.remote_checked_change_listener_tag);
		if (listener instanceof CompoundButton.OnCheckedChangeListener)
			((CompoundButton)target).setOnCheckedChangeListener(enabled ?
					(CompoundButton.OnCheckedChangeListener)listener : null);
	}

	private static final class SetCompoundButtonCheckedAction extends Action {
		static final int TAG = 26;
		final boolean checked;

		SetCompoundButtonCheckedAction(int viewId, boolean checked) {
			this.viewId = viewId;
			this.checked = checked;
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (!(target instanceof CompoundButton))
				return;
			setRemoteListenerEnabled(target, false);
			try {
				((CompoundButton)target).setChecked(checked);
			} finally {
				setRemoteListenerEnabled(target, true);
			}
		}

		@Override public int getActionTag() { return TAG; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(checked ? 1 : 0);
		}
	}

	private static final class SetRadioGroupCheckedAction extends Action {
		static final int TAG = 27;
		final int checkedId;

		SetRadioGroupCheckedAction(int viewId, int checkedId) {
			this.viewId = viewId;
			this.checkedId = checkedId;
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (!(target instanceof RadioGroup))
				return;
			RadioGroup group = (RadioGroup)target;
			for (int i = 0; i < group.getChildCount(); i++)
				setRemoteListenerEnabled(group.getChildAt(i), false);
			try {
				group.check(checkedId);
			} finally {
				for (int i = 0; i < group.getChildCount(); i++)
					setRemoteListenerEnabled(group.getChildAt(i), true);
			}
		}

		@Override public int getActionTag() { return TAG; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(checkedId);
		}
	}

	/* AOSP TextViewDrawableAction */
	private static final class TextViewDrawableAction extends Action {
		static final int TAG = 11;
		final boolean isRelative;
		final int d1, d2, d3, d4;
		final Icon[] icons;

		TextViewDrawableAction(int viewId, boolean isRelative, int d1, int d2, int d3, int d4) {
			this.viewId = viewId;
			this.isRelative = isRelative;
			this.d1 = d1;
			this.d2 = d2;
			this.d3 = d3;
			this.d4 = d4;
			icons = null;
		}

		TextViewDrawableAction(int viewId, boolean isRelative, Icon first, Icon top, Icon third, Icon bottom) {
			this.viewId = viewId;
			this.isRelative = isRelative;
			icons = new Icon[] {first, top, third, bottom};
			d1 = d2 = d3 = d4 = 0;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (!(target instanceof TextView))
				return;
			if (icons != null) {
				Drawable[] drawables = new Drawable[4];
				for (int i = 0; i < icons.length; i++)
					if (icons[i] != null)
						drawables[i] = icons[i].loadDrawable(target.getContext());
				if (isRelative)
					((TextView)target).setCompoundDrawablesRelativeWithIntrinsicBounds(
							drawables[0], drawables[1], drawables[2], drawables[3]);
				else
					((TextView)target).setCompoundDrawablesWithIntrinsicBounds(
							drawables[0], drawables[1], drawables[2], drawables[3]);
			} else if (isRelative) {
				((TextView)target).setCompoundDrawablesRelativeWithIntrinsicBounds(d1, d2, d3, d4);
			} else {
				((TextView)target).setCompoundDrawablesWithIntrinsicBounds(d1, d2, d3, d4);
			}
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(isRelative ? 1 : 0);
			dest.writeInt(icons == null ? 0 : 1);
			if (icons != null) {
				for (Icon icon : icons)
					dest.writeTypedObject(icon, flags);
				return;
			}
			dest.writeInt(d1);
			dest.writeInt(d2);
			dest.writeInt(d3);
			dest.writeInt(d4);
		}
	}

	/* AOSP ViewContentNavigation */
	private static final class ViewContentNavigation extends Action {
		static final int TAG = 5;
		final boolean mNext;

		ViewContentNavigation(int viewId, boolean next) {
			this.viewId = viewId;
			this.mNext = next;
		}

		void apply(View root, ViewGroup rootParent) {
			final View view = root.findViewById(viewId);
			if (view == null)
				return;
			if (!(view instanceof ViewAnimator) || (!isRemoteView(view.getClass()) && view.getClass() != ViewAnimator.class))
				throw new ActionException("Invalid remote animator");
			if (mNext)
				((ViewAnimator)view).showNext();
			else
				((ViewAnimator)view).showPrevious();
		}

		@Override
		public int mergeBehavior() { return MERGE_IGNORE; }

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(mNext ? 1 : 0);
		}
	}

	/* AOSP ViewPaddingAction */
	private static final class ViewPaddingAction extends Action {
		static final int TAG = 14;
		final int left, top, right, bottom;

		ViewPaddingAction(int viewId, int left, int top, int right, int bottom) {
			this.viewId = viewId;
			this.left = left;
			this.top = top;
			this.right = right;
			this.bottom = bottom;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target == null)
				return;
			target.setPadding(left, top, right, bottom);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(left);
			dest.writeInt(top);
			dest.writeInt(right);
			dest.writeInt(bottom);
		}
	}

	/* resolve a dimension stored as complex unit / resource / attribute (AOSP LayoutParamAction.getPixelSize) */
	private static float resolveDimension(View target, int valueType, float value, int units, boolean pixelSize) {
		try {
			switch (valueType) {
				case LayoutParamAction.VALUE_TYPE_ATTRIBUTE: {
					TypedArray a = target.getContext().obtainStyledAttributes(new int[] {(int)value});
					try {
						return pixelSize ? a.getDimensionPixelSize(0, 0) : a.getDimension(0, 0);
					} finally {
						a.recycle();
					}
				}
				case LayoutParamAction.VALUE_TYPE_RESOURCE:
					if ((int)value == 0)
						return 0;
					return pixelSize ? target.getResources().getDimensionPixelSize((int)value) : target.getResources().getDimension((int)value);
				case LayoutParamAction.VALUE_TYPE_COMPLEX_UNIT: {
					DisplayMetrics dm = target.getResources().getDisplayMetrics();
					return pixelSize ? toPixelSize(value, units, dm) : TypedValue.applyDimension(units, value, dm);
				}
				default:
					return value;
			}
		} catch (Throwable t) {
			throw new ActionException(t);
		}
	}

	/* AOSP LayoutParamAction */
	private static final class LayoutParamAction extends Action {
		static final int TAG = 19;
		static final int LAYOUT_WIDTH = 8;
		static final int LAYOUT_HEIGHT = 9;
		static final int VALUE_TYPE_RAW = 1;
		static final int VALUE_TYPE_COMPLEX_UNIT = 2;
		static final int VALUE_TYPE_RESOURCE = 3;
		static final int VALUE_TYPE_ATTRIBUTE = 4;
		final int property;
		final int valueType;
		final float value;
		final int units;

		LayoutParamAction(int viewId, int property, int valueType, float value, int units) {
			this.viewId = viewId;
			this.property = property;
			this.valueType = valueType;
			this.value = value;
			this.units = units;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target == null)
				return;
			ViewGroup.LayoutParams lp = target.getLayoutParams();
			if (lp == null)
				return;
			int px = (int)resolveDimension(target, valueType, value, units, property == LAYOUT_WIDTH || property == LAYOUT_HEIGHT);
			if (property != LAYOUT_WIDTH && property != LAYOUT_HEIGHT) {
				/* margins use AOSP getPixelOffset (truncation) */
				px = (int)resolveDimension(target, valueType, value, units, false);
				if (!(lp instanceof ViewGroup.MarginLayoutParams))
					return;
				ViewGroup.MarginLayoutParams m = (ViewGroup.MarginLayoutParams)lp;
				switch (property) {
					case MARGIN_LEFT: m.leftMargin = px; break;
					case MARGIN_TOP: m.topMargin = px; break;
					case MARGIN_RIGHT: m.rightMargin = px; break;
					case MARGIN_BOTTOM: m.bottomMargin = px; break;
					case MARGIN_START: m.setMarginStart(px); break;
					case MARGIN_END: m.setMarginEnd(px); break;
					default: throw new IllegalArgumentException("Unknown property " + property);
				}
			} else if (property == LAYOUT_WIDTH) {
				lp.width = px;
			} else {
				lp.height = px;
			}
			target.setLayoutParams(lp);
		}

		@Override
		String getUniqueKey() {
			return super.getUniqueKey() + property;
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(property);
			dest.writeInt(valueType);
			dest.writeFloat(value);
			dest.writeInt(units);
		}
	}

	/* AOSP SetViewOutlinePreferredRadiusAction */
	private static final class SetViewOutlinePreferredRadiusAction extends Action {
		static final int TAG = 28;
		final int valueType;
		final float value;
		final int units;

		SetViewOutlinePreferredRadiusAction(int viewId, int valueType, float value, int units) {
			this.viewId = viewId;
			this.valueType = valueType;
			this.value = value;
			this.units = units;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target == null)
				return;
			target.setOutlineProvider(new RemoteViewOutlineProvider(resolveDimension(target, valueType, value, units, false)));
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(valueType);
			dest.writeFloat(value);
			dest.writeInt(units);
		}
	}

	/** AOSP RemoteViews.RemoteViewOutlineProvider */
	public static final class RemoteViewOutlineProvider extends ViewOutlineProvider {
		private final float mRadius;

		public RemoteViewOutlineProvider(float radius) {
			mRadius = radius;
		}

		public float getRadius() {
			return mRadius;
		}

		@Override
		public void getOutline(View view, Outline outline) {
			outline.setRoundRect(0, 0, view.getWidth(), view.getHeight(), mRadius);
		}
	}

	/* AOSP ViewGroupActionAdd */
	private static final class ViewGroupActionAdd extends Action {
		static final int TAG = 4;
		final RemoteViews nestedViews;
		final int index;
		final int stableId;

		ViewGroupActionAdd(int viewId, RemoteViews nestedViews, int index, int stableId) {
			this.viewId = viewId;
			this.nestedViews = nestedViews;
			this.index = index;
			this.stableId = stableId;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (!(target instanceof ViewGroup))
				return;
			ViewGroup group = (ViewGroup)target;
			View child = nestedViews.apply(root.getContext(), group);
			if (index >= 0)
				group.addView(child, index);
			else
				group.addView(child);
		}

		@Override
		public int mergeBehavior() { return MERGE_APPEND; }

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			nestedViews.writeToParcel(dest, flags);
			dest.writeInt(index);
			dest.writeInt(stableId);
		}
	}

	/* AOSP ViewGroupActionRemove (removeAllViews) */
	private static final class ViewGroupActionRemove extends Action {
		static final int TAG = 7;

		private static final int REMOVE_ALL_VIEWS_ID = -2;
		final int viewIdToKeep;

		ViewGroupActionRemove(int viewId) {
			this(viewId, REMOVE_ALL_VIEWS_ID);
		}

		ViewGroupActionRemove(int viewId, int viewIdToKeep) {
			this.viewId = viewId;
			this.viewIdToKeep = viewIdToKeep;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (!(target instanceof ViewGroup))
				return;
			ViewGroup group = (ViewGroup)target;
			if (viewIdToKeep == REMOVE_ALL_VIEWS_ID) {
				group.removeAllViews();
			} else {
				for (int i = group.getChildCount() - 1; i >= 0; i--) {
					if (group.getChildAt(i).getId() != viewIdToKeep)
						group.removeViewAt(i);
				}
			}
		}

		@Override
		public int mergeBehavior() { return MERGE_APPEND; }

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(viewIdToKeep);
		}
	}

	/* AOSP SetEmptyView */
	private static final class SetEmptyView extends Action {
		static final int TAG = 6;
		final int emptyViewId;

		SetEmptyView(int viewId, int emptyViewId) {
			this.viewId = viewId;
			this.emptyViewId = emptyViewId;
		}

		void apply(View root, ViewGroup rootParent) {
			final View view = root.findViewById(viewId);
			if (!(view instanceof AdapterView<?>))
				return;
			final View emptyView = root.findViewById(emptyViewId);
			if (emptyView == null)
				return;
			((AdapterView<?>)view).setEmptyView(emptyView);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeInt(emptyViewId);
		}
	}

	/* AOSP SetOnClickResponse: a pending intent is sent on click; a fill-in intent is stored as tag for the
	 * template of the enclosing collection (AOSP R.id.fillInIntent) */
	private static final class SetOnClickResponse extends Action {
		static final int TAG = 1;
		final RemoteResponse response;

		SetOnClickResponse(int viewId, RemoteResponse response) {
			this.viewId = viewId;
			this.response = response;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target == null)
				return;
			target.setTagInternal(com.android.internal.R.id.pending_intent_tag, response.mPendingIntent);
			target.setTagInternal(com.android.internal.R.id.fillInIntent, response.mFillIntent);
			target.setOnClickListener(response.mPendingIntent == null ? null : v -> response.send(v, null));
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			response.write(dest, flags);
		}
	}

	/* AOSP SetOnCheckedChangeResponse: EXTRA_CHECKED is added to the sent intent */
	private static final class SetOnCheckedChangeResponse extends Action {
		static final int TAG = 29;
		final RemoteResponse response;

		SetOnCheckedChangeResponse(int viewId, RemoteResponse response) {
			this.viewId = viewId;
			this.response = response;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (!(target instanceof CompoundButton))
				return;
			CompoundButton.OnCheckedChangeListener listener = null;
			if (response.mPendingIntent != null || response.mFillIntent != null) {
				listener = (button, checked) -> {
					Intent fill = response.mFillIntent == null ? new Intent() : new Intent(response.mFillIntent);
					response.send(button, fill.putExtra(EXTRA_CHECKED, checked));
				};
			}
			target.setTagInternal(com.android.internal.R.id.remote_checked_change_listener_tag, listener);
			((CompoundButton)target).setOnCheckedChangeListener(listener);
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			response.write(dest, flags);
		}
	}

	/* AOSP SetPendingIntentTemplate: clicks on collection items send the template with the item's fill-in intent */
	private static final class SetPendingIntentTemplate extends Action {
		static final int TAG = 8;
		final PendingIntent pendingIntentTemplate;

		SetPendingIntentTemplate(int viewId, PendingIntent pendingIntentTemplate) {
			this.viewId = viewId;
			this.pendingIntentTemplate = pendingIntentTemplate;
		}

		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (!(target instanceof AdapterView<?>))
				return;
			target.setTagInternal(com.android.internal.R.id.pending_intent_tag, pendingIntentTemplate);
			((AdapterView<?>)target).setOnItemClickListener((parent, view, position, id) -> {
				Intent fillIn = findFillInIntent(view);
				if (fillIn == null || pendingIntentTemplate == null)
					return;
				try {
					pendingIntentTemplate.send(view.getContext(), 0, fillIn);
				} catch (PendingIntent.CanceledException e) {
					android.util.Log.e("RemoteViews", "Cannot send pending intent: ", e);
				}
			});
		}

		/* AOSP: depth-first search for the first view carrying a fill-in intent */
		private static Intent findFillInIntent(View v) {
			Object tag = v.getTag(com.android.internal.R.id.fillInIntent);
			if (tag instanceof Intent)
				return (Intent)tag;
			if (v instanceof ViewGroup) {
				ViewGroup g = (ViewGroup)v;
				for (int i = 0; i < g.getChildCount(); i++) {
					Intent r = findFillInIntent(g.getChildAt(i));
					if (r != null)
						return r;
				}
			}
			return null;
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeParcelable(pendingIntentTemplate, flags);
		}
	}

	private static final class SetRemoteViewsAdapterIntent extends Action {
		static final int TAG = 10;
		final Intent intent;

		SetRemoteViewsAdapterIntent(int viewId, Intent intent) {
			this.viewId = viewId;
			this.intent = intent;
		}

		@Override public int getActionTag() { return TAG; }

		@Override String getUniqueKey() { return "33_" + viewId; }

		@Override void write(Parcel dest, int flags) {
			super.write(dest, flags);
			dest.writeTypedObject(intent, flags);
		}

		@Override void apply(View root, ViewGroup rootParent) {
			View target = root.findViewById(viewId);
			if (!(rootParent instanceof AppWidgetHostView) || !(target instanceof AbsListView))
				return;
			AppWidgetHostView host = (AppWidgetHostView)rootParent;
			if (intent.getComponent() == null || host.getAppWidgetInfo() == null
			    || host.getAppWidgetInfo().provider == null || !intent.getComponent().getPackageName()
			        .equals(host.getAppWidgetInfo().provider.getPackageName()))
				return;
			Intent request = new Intent(intent);
			request.putExtra("remoteAdapterAppWidgetId", host.getAppWidgetId());
			((AbsListView)target).setRemoteViewsAdapter(request);
		}
	}

	/* AOSP SetRemoteCollectionItemListAdapterAction (adapter: AOSP RemoteCollectionItemsAdapter) */
	private static final class SetRemoteCollectionItemListAdapterAction extends Action {
		static final int TAG = 31;
		final RemoteCollectionItems items;

		@Override String getUniqueKey() { return "33_" + viewId; }

		SetRemoteCollectionItemListAdapterAction(int viewId, RemoteCollectionItems items) {
			this.viewId = viewId;
			this.items = items;
		}

		@SuppressWarnings("unchecked")
		void apply(View root, ViewGroup rootParent) {
			final View target = root.findViewById(viewId);
			if (target == null)
				return;
			if (!(target instanceof AdapterView)) {
				android.util.Log.e("RemoteViews", "Cannot call setRemoteAdapter on a view which is not an AdapterView (id: " + viewId + ")");
				return;
			}
			((AdapterView<Adapter>)target).setAdapter(new CollectionAdapter(items));
		}

		public int getActionTag() { return TAG; }

		void write(Parcel dest, int flags) {
			super.write(dest, flags);
			items.writeToParcel(dest, flags);
		}
	}

	// A service-backed list binds only while attached. The factory runs on a
	// worker, and the result is discarded if the widget was rebound meanwhile.
	static final class CollectionConnection implements ServiceConnection {
		private final AbsListView target;
		private final Intent request;
		private boolean bound;
		private IBinder binder;
		private int generation;

		CollectionConnection(AbsListView target, Intent request) {
			this.target = target;
			this.request = new Intent(request);
		}

		void bind() {
			if (bound)
				return;
			bound = true;
			try {
				bound = target.getContext().bindService(request, this, Context.BIND_AUTO_CREATE);
			} catch (RuntimeException e) {
				bound = false;
				android.util.Log.w("RemoteViews", "Unable to bind collection", e);
			}
		}

		void unbind() {
			generation++;
			binder = null;
			if (bound) {
				bound = false;
				target.getContext().unbindService(this);
			}
		}

		@Override public void onServiceConnected(ComponentName name, IBinder service) {
			if (!bound)
				return;
			binder = service;
			refresh();
		}

		@Override public void onServiceDisconnected(ComponentName name) {
			binder = null;
			generation++;
		}

		@Override public void onNullBinding(ComponentName name) {
			unbind();
		}

		@Override public void onBindingDied(ComponentName name) {
			unbind();
			if (target.isAttachedToWindow())
				bind();
		}

		void refresh() {
			IBinder service = binder;
			if (service == null)
				return;
			int token = ++generation;
			android.os.AsyncTask.THREAD_POOL_EXECUTOR.execute(() -> {
				try {
					RemoteCollectionItems items = RemoteViewsService.load(service);
					target.post(() -> {
						if (generation == token && binder == service)
							target.installRemoteAdapter(new CollectionAdapter(items));
					});
				} catch (RemoteException | RuntimeException e) {
					android.util.Log.w("RemoteViews", "Unable to load collection", e);
				}
			});
		}
	}

	private static final class CollectionAdapter extends BaseAdapter {
		private final RemoteCollectionItems items;
		private final int[] layoutIds;

		CollectionAdapter(RemoteCollectionItems items) {
			this.items = items;
			layoutIds = Arrays.stream(items.mViews).mapToInt(RemoteViews::getLayoutId).distinct().toArray();
		}

		public int getCount() { return items.getItemCount(); }

		public Object getItem(int position) { return items.getItemView(position); }

		public long getItemId(int position) { return items.getItemId(position); }

		public boolean hasStableIds() { return items.hasStableIds(); }

		public int getViewTypeCount() { return items.getViewTypeCount(); }

		public int getItemViewType(int position) {
			int layout = items.getItemView(position).getLayoutId();
			for (int i = 0; i < layoutIds.length; i++)
				if (layoutIds[i] == layout)
					return i;
			return 0;
		}

		/* AOSP reapplies a recycled view of the same layout; ATL inflates each item anew (same result) */
		public View getView(int position, View convertView, ViewGroup parent) {
			return items.getItemView(position).apply(parent.getContext(), parent);
		}
	}

	/** AOSP RemoteViews.RemoteResponse */
	public static class RemoteResponse {
		public static final int INTERACTION_TYPE_CLICK = 0;
		public static final int INTERACTION_TYPE_CHECKED_CHANGE = 1;

		private PendingIntent mPendingIntent;
		private Intent mFillIntent;
		private int mInteractionType = INTERACTION_TYPE_CLICK;
		private ArrayList<Integer> mElementIds;
		private ArrayList<String> mElementNames;

		public static RemoteResponse fromPendingIntent(PendingIntent pendingIntent) {
			RemoteResponse response = new RemoteResponse();
			response.mPendingIntent = pendingIntent;
			return response;
		}

		public static RemoteResponse fromFillInIntent(Intent fillIntent) {
			RemoteResponse response = new RemoteResponse();
			response.mFillIntent = fillIntent;
			return response;
		}

		public RemoteResponse addSharedElement(int viewId, String sharedElementName) {
			if (mElementIds == null) {
				mElementIds = new ArrayList<>();
				mElementNames = new ArrayList<>();
			}
			mElementIds.add(viewId);
			mElementNames.add(sharedElementName);
			return this;
		}

		public RemoteResponse setInteractionType(int type) {
			mInteractionType = type;
			return this;
		}

		/* AOSP RemoteViews.startPendingIntent() without activity options */
		void send(View view, Intent fillInIntent) {
			PendingIntent intent = mPendingIntent;
			if (intent == null && mFillIntent != null) {
				android.view.ViewParent parent = view.getParent();
				while (parent instanceof View && !(parent instanceof AdapterView<?>))
					parent = parent.getParent();
				if (!(parent instanceof AdapterView<?>))
					return;
				Object template = ((View)parent).getTag(com.android.internal.R.id.pending_intent_tag);
				if (template instanceof PendingIntent)
					intent = (PendingIntent)template;
			}
			if (intent == null)
				return;
			try {
				intent.send(view.getContext(), 0, fillInIntent);
			} catch (PendingIntent.CanceledException e) {
				android.util.Log.e("RemoteViews", "Cannot send pending intent: ", e);
			}
		}

		void write(Parcel dest, int flags) {
			dest.writeInt(mInteractionType);
			dest.writeParcelable(mPendingIntent, flags);
			dest.writeParcelable(mFillIntent, flags);
			dest.writeInt(mElementIds == null ? 0 : mElementIds.size());
			if (mElementIds != null)
				for (int i = 0; i < mElementIds.size(); i++) {
					dest.writeInt(mElementIds.get(i));
					dest.writeString(mElementNames.get(i));
				}
		}

		static RemoteResponse read(Parcel p) {
			RemoteResponse r = new RemoteResponse();
			r.mInteractionType = p.readInt();
			r.mPendingIntent = (PendingIntent)p.readParcelable(RemoteViews.class.getClassLoader());
			r.mFillIntent = (Intent)p.readParcelable(RemoteViews.class.getClassLoader());
			int n = p.readInt();
			for (int i = 0; i < n; i++)
				r.addSharedElement(p.readInt(), p.readString());
			return r;
		}
	}

	/** AOSP RemoteViews.RemoteCollectionItems */
	public static final class RemoteCollectionItems implements Parcelable {
		private final long[] mIds;
		private final RemoteViews[] mViews;
		private final boolean mHasStableIds;
		private final int mViewTypeCount;

		RemoteCollectionItems(long[] ids, RemoteViews[] views, boolean hasStableIds, int viewTypeCount) {
			mIds = ids;
			mViews = views;
			mHasStableIds = hasStableIds;
			mViewTypeCount = viewTypeCount;
			if (ids.length != views.length) {
				throw new IllegalArgumentException("RemoteCollectionItems has different number of ids and views");
			}
			if (viewTypeCount < 1) {
				throw new IllegalArgumentException("View type count must be >= 1");
			}
			int layoutIdCount = (int)Arrays.stream(views).mapToInt(RemoteViews::getLayoutId).distinct().count();
			if (layoutIdCount > viewTypeCount) {
				throw new IllegalArgumentException("View type count is set to " + viewTypeCount + ", but the collection contains " + layoutIdCount + " different layout ids");
			}
		}

		RemoteCollectionItems(Parcel in) {
			mHasStableIds = in.readInt() != 0;
			mViewTypeCount = in.readInt();
			int length = in.readInt();
			mIds = new long[length];
			mViews = new RemoteViews[length];
			for (int i = 0; i < length; i++) {
				mIds[i] = in.readLong();
				mViews[i] = new RemoteViews(in);
			}
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(Parcel dest, int flags) {
			dest.writeInt(mHasStableIds ? 1 : 0);
			dest.writeInt(mViewTypeCount);
			dest.writeInt(mIds.length);
			for (int i = 0; i < mIds.length; i++) {
				dest.writeLong(mIds[i]);
				mViews[i].writeToParcel(dest, flags);
			}
		}

		public long getItemId(int position) {
			return mIds[position];
		}

		public RemoteViews getItemView(int position) {
			return mViews[position];
		}

		public int getItemCount() {
			return mIds.length;
		}

		public int getViewTypeCount() {
			return mViewTypeCount;
		}

		public boolean hasStableIds() {
			return mHasStableIds;
		}

		public static final Parcelable.Creator<RemoteCollectionItems> CREATOR = new Parcelable.Creator<RemoteCollectionItems>() {
			@Override
			public RemoteCollectionItems createFromParcel(Parcel source) {
				return new RemoteCollectionItems(source);
			}

			@Override
			public RemoteCollectionItems[] newArray(int size) {
				return new RemoteCollectionItems[size];
			}
		};

		/** AOSP RemoteCollectionItems.Builder */
		public static final class Builder {
			private final ArrayList<Long> mIds = new ArrayList<>();
			private final ArrayList<RemoteViews> mViews = new ArrayList<>();
			private boolean mHasStableIds;
			private int mViewTypeCount;

			public Builder addItem(long id, RemoteViews view) {
				if (view == null)
					throw new NullPointerException();
				if (view.hasMultipleLayouts()) {
					throw new IllegalArgumentException("RemoteViews used in a RemoteCollectionItems cannot specify separate layouts for orientations or sizes.");
				}
				mIds.add(id);
				mViews.add(view);
				return this;
			}

			public Builder setHasStableIds(boolean hasStableIds) {
				mHasStableIds = hasStableIds;
				return this;
			}

			public Builder setViewTypeCount(int viewTypeCount) {
				mViewTypeCount = viewTypeCount;
				return this;
			}

			public RemoteCollectionItems build() {
				if (mViewTypeCount < 1) {
					mViewTypeCount = (int)mViews.stream().mapToInt(RemoteViews::getLayoutId).distinct().count();
				}
				long[] ids = new long[mIds.size()];
				for (int i = 0; i < ids.length; i++)
					ids[i] = mIds.get(i);
				return new RemoteCollectionItems(ids, mViews.toArray(new RemoteViews[0]), mHasStableIds, Math.max(mViewTypeCount, 1));
			}
		}
	}
}
