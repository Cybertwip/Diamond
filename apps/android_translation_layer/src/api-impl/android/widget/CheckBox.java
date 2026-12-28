package android.widget;

import android.content.Context;
import android.util.AttributeSet;

public class CheckBox extends CompoundButton {

	public CheckBox(Context context) {
		this(context, null);
	}

	public CheckBox(Context context, AttributeSet attrs) {
		this(context, attrs, com.android.internal.R.attr.checkboxStyle);
	}

	public CheckBox(Context context, AttributeSet attrs, int defStyleAttr) {
		this(context, attrs, defStyleAttr, 0);
	}

	public CheckBox(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes) {
		super(context, attrs, defStyleAttr, defStyleRes);
	}

	@Override
	public void setLines(int lines) {
		super.setLines(lines);
	}

	@Override
	protected native long native_constructor(Context context, AttributeSet attrs);

	@Override
	protected native void native_setChecked(boolean checked);

	@Override
	protected native boolean native_isChecked();

	@Override
	public void setOnClickListener(final OnClickListener l) {
		super.setOnClickListener(l);
	}

	@Override
	public void setTextColor(int color) {
		super.setTextColor(color);
	}

	@Override
	protected void applyNativeTextSize(float size) {
		super.applyNativeTextSize(size);
	}

	@Override
	public native void native_setText(long widget, String text);
}
