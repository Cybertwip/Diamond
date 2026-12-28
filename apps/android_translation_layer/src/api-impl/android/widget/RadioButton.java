package android.widget;

import android.content.Context;
import android.util.AttributeSet;

public class RadioButton extends CompoundButton {

	public RadioButton(Context context) {
		this(context, null);
	}

	public RadioButton(Context context, AttributeSet attrs) {
		this(context, attrs, com.android.internal.R.attr.radioButtonStyle);
	}

	public RadioButton(Context context, AttributeSet attrs, int defStyleAttr) {
		this(context, attrs, defStyleAttr, 0);
	}

	public RadioButton(Context context, AttributeSet attrs, int defStyleAttr, int defStyleRes) {
		super(context, attrs, defStyleAttr, defStyleRes);
	}

	@Override
	public void toggle() {
		if (!isChecked())
			super.toggle();
	}

	@Override
	protected native long native_constructor(Context context, AttributeSet attrs);

	@Override
	protected native void native_setChecked(boolean checked);

	@Override
	protected native boolean native_isChecked();

	@Override
	public native void native_setText(long widget, String text);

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
}
