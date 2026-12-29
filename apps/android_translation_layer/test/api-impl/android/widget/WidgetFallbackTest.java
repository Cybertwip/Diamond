// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.inputmethodservice.KeyboardView;
import android.os.Looper;
import android.text.TextWatcher;
import android.view.MotionEvent;
import android.view.View;
import android.view.animation.AlphaAnimation;
import android.view.animation.Animation;
import com.android.internal.app.AlertController;
import com.android.internal.view.menu.MenuBuilder;
import com.htc.widget.HtcAlertDialog;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class WidgetFallbackTest extends TestCase {
	private Context context;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	public void testCalendarModeVisibility() {
		DatePicker picker = new DatePicker(context);
		picker.init(2024, 1, 29, null);
		picker.setCalendarViewShown(true);
		picker.setSpinnersShown(true);
		assertFalse(picker.getCalendarViewShown());
		assertFalse(picker.getSpinnersShown());
		picker.setCalendarViewShown(false);
		picker.setSpinnersShown(false);
		assertEquals(2024, picker.getYear());
		assertEquals(1, picker.getMonth());
		assertEquals(29, picker.getDayOfMonth());
		picker.setFirstDayOfWeek(java.util.Calendar.MONDAY);
		assertEquals(java.util.Calendar.MONDAY, picker.getFirstDayOfWeek());
		try { picker.setFirstDayOfWeek(0); fail(); } catch (IllegalArgumentException expected) {}
		try { picker.setFirstDayOfWeek(8); fail(); } catch (IllegalArgumentException expected) {}
		try { picker.getCalendarView(); fail(); } catch (UnsupportedOperationException expected) {}
	}

	public void testFastScrollDependsOnPageCountOrAlwaysShow() {
		ListView list = new ListView(context);
		list.setFastScrollStyle(0);
		list.setFastScrollEnabled(true);
		// An empty adapter does not fill four screens.
		assertFalse(list.isFastScrollEnabled());
		list.setFastScrollAlwaysVisible(true);
		assertTrue(list.isFastScrollEnabled());
		assertTrue(list.isFastScrollAlwaysVisible());
		list.setVerticalScrollbarPosition(1);
		list.setFastScrollStyle(0);
		assertEquals(1, list.getVerticalScrollbarPosition());
		list.setFastScrollEnabled(false);
		assertFalse(list.isFastScrollEnabled());
		assertFalse(list.isFastScrollAlwaysVisible());
		list.setFastScrollEnabled(true);
		assertTrue(list.isFastScrollAlwaysVisible());
		list.setFastScrollAlwaysVisible(false);
		assertFalse(list.isFastScrollEnabled());
	}

	public void testZoomControlsDispatchDirection() {
		View owner = new View(context);
		ZoomButtonsController controller = new ZoomButtonsController(owner);
		ArrayList<Boolean> direction = new ArrayList<>();
		controller.setOnZoomListener(new ZoomButtonsController.OnZoomListener() {
			@Override public void onVisibilityChanged(boolean visible) { fail(); }
			@Override public void onZoom(boolean in) { direction.add(in); }
		});
		controller.setAutoDismissed(false);
		assertFalse(controller.isAutoDismissed());
		ZoomControls controls = (ZoomControls) controller.getZoomControls();
		assertSame(controller.getContainer(), controls.getParent());
		assertTrue(controls.getChildAt(0).callOnClick());
		assertTrue(controls.getChildAt(1).callOnClick());
		assertEquals(Arrays.asList(true, false), direction);
		controller.setZoomInEnabled(false);
		assertFalse(controls.getChildAt(0).isEnabled());
		assertTrue(controls.getChildAt(1).isEnabled());
		controller.setVisible(true);
		assertFalse(controller.isVisible());
		controller.setVisible(false);
		MotionEvent down = MotionEvent.obtain(0, 1, MotionEvent.ACTION_DOWN, 2, 3, 0);
		try {
			assertFalse(controller.onTouch(owner, down));
		} finally {
			down.recycle();
		}
	}

	public void testGridAlignmentGeometry() {
		GridLayout.NO_PRINTER.println("ignored");
		assertEquals(GridLayout.UNDEFINED, GridLayout.UNDEFINED_ALIGNMENT.getGravityOffset(null, 9));
		assertEquals(GridLayout.UNDEFINED, GridLayout.UNDEFINED_ALIGNMENT.getAlignmentValue(null, 16, 0));
		assertEquals(0, GridLayout.START.getGravityOffset(null, 9));
		assertEquals(0, GridLayout.START.getAlignmentValue(null, 16, 0));
		assertEquals(9, GridLayout.END.getGravityOffset(null, 9));
		assertEquals(16, GridLayout.END.getAlignmentValue(null, 16, 0));
		assertEquals(0, GridLayout.BASELINE.getGravityOffset(null, 9));
		assertEquals(0, GridLayout.FILL.getGravityOffset(null, 9));
		assertEquals(GridLayout.UNDEFINED, GridLayout.FILL.getAlignmentValue(null, 16, 0));
		assertEquals(42, GridLayout.FILL.getSizeInCell(null, 16, 42));
	}

	public void testNativeEditTextChanges() {
		assertFalse(new TextView(context).textChangesComeFromNative());
		assertTrue(new EditText(context).textChangesComeFromNative());
	}

	public void testDialogStyleAndIcon() throws Exception {
		HtcAlertDialog.Builder builder = new HtcAlertDialog.Builder(context);
		assertSame(builder, builder.setIcon(android.R.drawable.ic_dialog_alert));
		HtcAlertDialog dialog = builder.create();
		Field alert = android.app.AlertDialog.class.getDeclaredField("mAlert");
		alert.setAccessible(true);
		AlertController controller = (AlertController)alert.get(dialog);
		Field icon = AlertController.class.getDeclaredField("mIconId");
		icon.setAccessible(true);
		assertEquals(android.R.drawable.ic_dialog_alert, icon.getInt(controller));
		builder.setIcon(0);
		assertEquals(0, icon.getInt(controller));
		Method wear = AlertController.class.getDeclaredMethod("useWearMaterial3Style", Context.class);
		Method style = AlertController.class.getDeclaredMethod("getAlertDialogDefStyleRes");
		wear.setAccessible(true);
		style.setAccessible(true);
		assertEquals(Boolean.FALSE, wear.invoke(null, context));
		assertEquals(0, style.invoke(controller));
	}

	// Some listeners are created only while a popup is mapped on screen. Find
	// each by its interface, independent of compiler numbering. A null outer
	// instance catches unintended access to widget state on ignored events.
	private static <T> T listener(String owner, Class<T> type, Object... captures) throws Exception {
		Class<?> outer = Class.forName(owner);
		for (int i = 1; ; i++) {
			Class<?> nested;
			try {
				nested = Class.forName(owner + "$" + i, false, outer.getClassLoader());
			} catch (ClassNotFoundException end) {
				throw new AssertionError(owner + " lacks " + type.getName());
			}
			if (!type.isAssignableFrom(nested)) continue;
			Constructor<?> constructor = nested.getDeclaredConstructors()[0];
			Class<?>[] parameters = constructor.getParameterTypes();
			if (parameters.length != captures.length + 1 || parameters[0] != outer) continue;
			constructor.setAccessible(true);
			Object[] args = new Object[parameters.length];
			System.arraycopy(captures, 0, args, 1, captures.length);
			return type.cast(constructor.newInstance(args));
		}
	}

	public void testMiniKeyboardDoesNotForwardSwipes() throws Exception {
		KeyboardView.OnKeyboardActionListener keyboard =
				listener(KeyboardView.class.getName(), KeyboardView.OnKeyboardActionListener.class);
		keyboard.swipeLeft();
		keyboard.swipeRight();
		keyboard.swipeUp();
		keyboard.swipeDown();
	}

	public void testSelectionAndMenuEventsLeaveContentAlone() throws Exception {
		for (String owner : new String[] {ListPopupWindow.class.getName(), SearchView.class.getName()}) {
			listener(owner, AdapterView.OnItemSelectedListener.class).onNothingSelected(null);
		}
		TextWatcher watcher = listener(SearchView.class.getName(), TextWatcher.class);
		android.text.Editable input = new android.text.SpannableStringBuilder("query");
		watcher.beforeTextChanged(input, 0, input.length(), 0);
		watcher.afterTextChanged(input);
		assertEquals("query", input.toString());
		MenuBuilder menu = new MenuBuilder(context);
		menu.add("one");
		for (String owner : new String[] {PopupMenu.class.getName(), "com.android.internal.view.FloatingActionMode"}) {
			listener(owner, MenuBuilder.Callback.class).onMenuModeChange(menu);
			assertEquals(1, menu.size());
		}
	}

	public void testMenuAttachmentDefersCleanupUntilDetach() throws Exception {
		View anchor = new View(context);
		for (String owner : new String[] {ActionMenuPresenter.class.getName(),
				"com.android.internal.view.menu.CascadingMenuPopup", "com.android.internal.view.menu.StandardMenuPopup"}) {
			listener(owner, View.OnAttachStateChangeListener.class).onViewAttachedToWindow(anchor);
			assertEquals(View.VISIBLE, anchor.getVisibility());
		}
	}

	public void testPopupDismissalOnlyRunsAtEnd() throws Exception {
		int[] dismissed = {0};
		Runnable end = () -> dismissed[0]++;
		Animation fade = new AlphaAnimation(1, 0);
		Animation.AnimationListener popup = listener(PopupWindow.class.getName(), Animation.AnimationListener.class, end);
		popup.onAnimationStart(fade);
		popup.onAnimationRepeat(fade);
		assertEquals(0, dismissed[0]);
		popup.onAnimationEnd(fade);
		assertEquals(1, dismissed[0]);
		listener("com.android.internal.widget.floatingtoolbar.LocalFloatingToolbarPopup",
				Animation.AnimationListener.class).onAnimationRepeat(fade);
	}
}
