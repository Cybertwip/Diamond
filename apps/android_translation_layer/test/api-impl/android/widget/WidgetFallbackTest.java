// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.os.Looper;
import android.view.MotionEvent;
import android.view.View;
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
}
