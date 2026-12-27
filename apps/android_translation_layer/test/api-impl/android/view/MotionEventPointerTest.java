package android.view;

import android.os.Parcel;
import android.view.MotionEvent.PointerCoords;
import android.view.MotionEvent.PointerProperties;
import junit.framework.TestCase;

public class MotionEventPointerTest extends TestCase {
	public void testFindPointerIndexAndEdgeFlags() {
		MotionEvent e = MotionEvent.obtain(0, 0, MotionEvent.ACTION_DOWN, 5f, 6f, 0);
		assertEquals(0, e.findPointerIndex(0));
		assertEquals(-1, e.findPointerIndex(7));
		assertEquals(0, e.getEdgeFlags());
		e.setEdgeFlags(MotionEvent.EDGE_LEFT);
		assertEquals(MotionEvent.EDGE_LEFT, e.getEdgeFlags());
		assertEquals(MotionEvent.EDGE_LEFT, MotionEvent.obtain(e).getEdgeFlags());
	}

	public void testBatchCoordinatesAndClock() {
		MotionEvent e = MotionEvent.obtain(5, 10, MotionEvent.ACTION_MOVE, 2f, 3f, .5f, .4f, 1, .5f, .25f, 4, 0);
		e.addBatch(12, 4, 8, .75f, .9f, 2);
		e.offsetLocation(10, -2);
		assertEquals(1, e.getHistorySize());
		assertEquals(12f, e.getHistoricalX(0), 0f);
		assertEquals(1f, e.getHistoricalY(0), 0f);
		assertEquals(.5f, e.getHistoricalPressure(0), 0f);
		assertEquals(.9f, e.getSize(), 0f);
		assertEquals(4f, e.getRawX(), 0f);
		assertEquals(14f, e.getX(), 0f);
		assertEquals(3, e.getMetaState());
		assertEquals(5L, e.getDownTime());
		assertEquals(12000000L, e.getEventTimeNanos());
		assertEquals(10000000L, e.getHistoricalEventTimeNanos(0));
		assertEquals(.25f, e.getYPrecision(), 0f);
		MotionEvent copy = MotionEvent.obtain(e);
		e.setLocation(0, 0);
		assertEquals(12f, copy.getHistoricalX(0), 0f);
		assertTrue(copy.addBatch(MotionEvent.obtain(5, 15, MotionEvent.ACTION_MOVE, 1, 3, 1, 1, 0, 1, 1, 4, 0)));
		assertEquals(2, copy.getHistorySize());
		assertFalse(copy.addBatch(MotionEvent.obtain(5, 20, MotionEvent.ACTION_UP, 1, 3, 0)));
		assertEquals(0, MotionEvent.obtainNoHistory(copy).getHistorySize());
		try {
			copy.getHistoricalX(2);
			fail();
		} catch (IllegalArgumentException expected) {}
	}

	public void testSplitParcelAndControllerAxes() {
		PointerProperties[] properties = {new PointerProperties(), new PointerProperties()};
		properties[0].id = 2;
		properties[1].id = 7;
		properties[1].toolType = MotionEvent.TOOL_TYPE_STYLUS;
		PointerCoords[] data = {new PointerCoords(), new PointerCoords()};
		data[1].x = 5;
		data[1].setAxisValue(MotionEvent.AXIS_RZ, -.75f);
		MotionEvent event = MotionEvent.obtain(1, 2, MotionEvent.ACTION_MOVE, 2, properties, data, 0, 0, 1, 1, 7, 0,
				InputDevice.SOURCE_JOYSTICK, 0, 0, MotionEvent.CLASSIFICATION_DEEP_PRESS);
		data[1].x = 8;
		data[1].setAxisValue(MotionEvent.AXIS_RZ, .5f);
		event.addBatch(10, data, 0);
		event.setTainted(true);
		data[1].x = 99;
		MotionEvent single = event.split(1 << 7);
		assertEquals(7, single.getPointerId(0));
		assertEquals(1 << 7, single.getPointerIdBits());
		assertFalse(single.isWithinBoundsNoHistory(0, 0, 6, 10));
		assertEquals(6f, single.clampNoHistory(0, 0, 6, 10).getX(), 0f);
		Parcel parcel = Parcel.obtain();
		try {
			single.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			MotionEvent copy = MotionEvent.CREATOR.createFromParcel(parcel);
			assertEquals(7, copy.getDeviceId());
			assertEquals(MotionEvent.TOOL_TYPE_STYLUS, copy.getToolType(0));
			assertEquals(MotionEvent.CLASSIFICATION_DEEP_PRESS, copy.getClassification());
			assertEquals(0, copy.getButtonState());
			assertTrue(copy.isTainted());
			assertEquals(5f, copy.getHistoricalX(0), 0f);
			assertEquals(8f, copy.getX(), 0f);
			assertEquals(-.75f, copy.getHistoricalAxisValue(MotionEvent.AXIS_RZ, 0), 0f);
			assertEquals(.5f, copy.getAxisValue(MotionEvent.AXIS_RZ), 0f);
		} finally {
			parcel.recycle();
		}
	}
}
