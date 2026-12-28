package android.widget;

import android.R;
import android.atl.annotation.Export;
import android.content.Context;
import android.util.AttributeSet;
import android.view.View;

public class TimePicker extends FrameLayout {

	// pointers
	private long hour_spin_widget;
	private long minute_spin_widget;
	private long btn_widget;

	private OnTimeChangedListener on_time_changed_listener = null;

	public TimePicker(Context context) {
		this(context, null);
	}

	public TimePicker(Context context, AttributeSet attributeSet) {
		this(context, attributeSet, com.android.internal.R.attr.timePickerStyle);
	}

	public TimePicker(Context context, AttributeSet attrs, int defStyleAttr) {
		this(context, attrs, defStyleAttr, 0);
	}

	public TimePicker(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes) {
		super(context, attrs, defStyleAttr, defStyleRes);
	}

	/* GTK draws the picker (the native widget of this view), FrameLayout has no children to measure it
	 * by: measure the GTK widget as View.onMeasure() does for a native view, or the picker gets size 0 */
	@Override
	protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
		if (gtkReady())
			native_measure(widget, widthMeasureSpec, heightMeasureSpec);
		else // GTK measures on the main thread only
			super.onMeasure(widthMeasureSpec, heightMeasureSpec);
	}

	public Integer getCurrentHour() {
		return getHour();
	}

	public Integer getCurrentMinute() {
		return getMinute();
	}

	/* the time set last, for the getters off the main thread (the spin buttons start at 0) */
	private int mHour, mMinute;

	public int getHour() {
		return gtkReady() ? nativeGetSpinBtnValue(hour_spin_widget) : mHour;
	}

	public int getMinute() {
		return gtkReady() ? nativeGetSpinBtnValue(minute_spin_widget) : mMinute;
	}

	/* AOSP setIs24HourView()/is24HourView(); the GTK spin buttons always show 0-23, as getHour() returns */
	private boolean mIs24HourView = true;

	public void setIs24HourView(Boolean is24HourView) {
		if (is24HourView == null) {
			return;
		}
		mIs24HourView = is24HourView;
	}

	public boolean is24HourView() {
		return mIs24HourView;
	}

	@Override
	public boolean isEnabled() {
		return super.isEnabled();
	}

	@Override
	public void setEnabled(boolean enabled) {
		super.setEnabled(enabled);
	}

	public void setCurrentHour(Integer currentHour) {
		setHour(currentHour);
	}

	public void setCurrentMinute(Integer currentMinute) {
		setMinute(currentMinute);
	}

	public void setHour(int hour) {
		mHour = hour;
		gtk(() -> nativeSetSpinBtnValue(hour_spin_widget, hour));
	}

	public void setMinute(int minute) {
		mMinute = minute;
		gtk(() -> nativeSetSpinBtnValue(minute_spin_widget, minute));
	}

	public void setOnTimeChangedListener(OnTimeChangedListener onTimeChangedListener) {
		gtk(() -> nativeSetOnTimeChangedListener(btn_widget));
		on_time_changed_listener = onTimeChangedListener;
	}

	@Export
	private void onTimeChange() {
		if (on_time_changed_listener != null) {
			on_time_changed_listener.onTimeChanged(this, getCurrentHour(), getCurrentMinute());
		}
	}

	protected native void nativeSetOnTimeChangedListener(long widget);

	@Override
	protected native long native_constructor(Context context, AttributeSet attrs);

	private native void nativeSetSpinBtnValue(long widget, int value);
	private native int nativeGetSpinBtnValue(long widget);

	public static interface OnTimeChangedListener {
		void onTimeChanged(TimePicker view, int hourOfDay, int minute);
	}
}
