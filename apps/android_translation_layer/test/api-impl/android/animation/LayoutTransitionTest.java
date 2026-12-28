// SPDX-License-Identifier: GPL-3.0-only
package android.animation;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.graphics.Path;
import android.graphics.PointF;
import android.os.Looper;
import android.transition.ChangeBounds;
import android.transition.ChangeImageTransform;
import android.transition.ChangeScroll;
import android.transition.ChangeTransform;
import android.transition.CircularPropagation;
import android.util.Property;
import android.view.Choreographer;
import android.view.View;
import android.view.ViewGroup;
import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

import static android.animation.LayoutTransition.*;

public class LayoutTransitionTest extends TestCase {
	private Context context;
	private ViewGroup group;
	private LayoutTransition transition;
	private AnimationHandler previous;
	private final ArrayList<Integer> events = new ArrayList<>();
	private final Frames frames = new Frames();

	private static final class Frames implements AnimationHandler.AnimationFrameCallbackProvider {
		private Choreographer.FrameCallback next;
		private long time, delay;
		public void postFrameCallback(Choreographer.FrameCallback callback) { next = callback; }
		public void postCommitCallback(Runnable callback) { callback.run(); }
		public long getFrameTime() { return time; }
		public long getFrameDelay() { return delay; }
		public void setFrameDelay(long value) { delay = value; }
		void tick(long milliseconds) {
			time += milliseconds;
			Choreographer.FrameCallback callback = next;
			next = null;
			assertNotNull(callback);
			callback.doFrame(time * 1000000L);
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
		group = new ViewGroup(context);
		assertNull(group.getLayoutTransition());
		group.dispatchWindowVisibilityChanged(View.VISIBLE);
		transition = new LayoutTransition();
		transition.setAnimateParentHierarchy(false);
		transition.addTransitionListener(new TransitionListener() {
			public void startTransition(LayoutTransition t, ViewGroup parent, View child, int type) {
				events.add(type);
			}
			public void endTransition(LayoutTransition t, ViewGroup parent, View child, int type) {
				events.add(~type);
			}
		});
		AnimationHandler handler = new AnimationHandler();
		handler.setProvider(frames);
		previous = AnimationHandler.setTestHandler(handler);
	}

	@Override protected void tearDown() {
		try {
			group.setLayoutTransition(null);
			transition.cancel();
		} finally {
			AnimationHandler.setTestHandler(previous);
		}
	}

	public void testFadesAndRemoval() {
		group.setLayoutTransition(transition);
		transition.setDuration(100);
		transition.setStartDelay(APPEARING, 0);
		View child = new View(context);
		group.addView(child);
		assertTrue(transition.isRunning());
		assertFalse(transition.isChangingLayout());
		assertEquals(0f, child.getAlpha(), .01f);
		frames.tick(0);
		frames.tick(50);
		assertEquals(.5f, child.getAlpha(), .01f);
		frames.tick(60);
		assertFalse(transition.isRunning());
		assertEquals(1f, child.getAlpha(), .01f);
		child.setAlpha(.35f);
		group.removeView(child);
		assertEquals(0, group.getChildCount());
		assertSame(group, child.getParent());
		assertTrue(transition.isRunning());
		transition.cancel(DISAPPEARING);
		assertEquals(.35f, child.getAlpha(), .01f);
		assertNull(child.getParent());
		assertEquals(Arrays.asList(APPEARING, ~APPEARING, DISAPPEARING, ~DISAPPEARING), events);
	}

	public void testVisibilityAndReattachment() {
		View child = new View(context);
		group.addView(child);
		group.setLayoutTransition(transition);
		child.setVisibility(View.INVISIBLE);
		assertEquals(View.INVISIBLE, child.getVisibility());
		child.setVisibility(View.VISIBLE);
		transition.cancel();
		assertSame(group, child.getParent());
		group.removeView(child);
		group.addView(child);
		assertSame(group, child.getParent());
		assertEquals(1, group.getChildCount());
		group.setLayoutTransition(null);
		assertFalse(transition.isRunning());
		assertEquals(Arrays.asList(DISAPPEARING, ~DISAPPEARING, APPEARING, ~APPEARING,
		    DISAPPEARING, ~DISAPPEARING, APPEARING, ~APPEARING), events);
	}

	public void testChangeStartsAtPreviousBoundsUntilDrawn() {
		View sibling = new View(context);
		group.addView(sibling);
		sibling.layout(2, 0, 22, 10);
		transition.disableTransitionType(APPEARING);
		group.setLayoutTransition(transition);
		group.addView(new View(context));
		assertFalse(transition.isRunning());
		sibling.layout(9, 0, 29, 10);
		assertTrue(transition.isChangingLayout());
		group.getViewTreeObserver().dispatchOnPreDraw();
		assertEquals(2, sibling.getLeft());
		transition.endChangingAnimations();
		assertEquals(9, sibling.getLeft());
		assertEquals(29, sibling.getRight());
		assertFalse(transition.isRunning());
		assertEquals(Arrays.asList(CHANGE_APPEARING, ~CHANGE_APPEARING), events);
	}

	public void testCancelledCaptureAndDisabledTypes() {
		View child = new View(context);
		group.addView(child);
		child.layout(0, 0, 30, 30);
		group.setLayoutTransition(transition);
		transition.setAnimator(APPEARING, null);
		group.addView(new View(context));
		assertFalse(transition.isRunning());
		assertEquals(Arrays.asList(APPEARING, ~APPEARING), events);
		transition.cancel();
		child.layout(1, 0, 31, 30);
		assertFalse(transition.isRunning());
		transition.disableTransitionType(DISAPPEARING);
		child.setVisibility(View.INVISIBLE);
		assertEquals(2, events.size());
		group.dispatchWindowVisibilityChanged(View.GONE);
		child.setVisibility(View.VISIBLE);
		assertEquals(2, events.size());
	}

	public void testKeyframeTypesAndPathSampling() {
		assertSame(Integer.class, KeyframeSet.ofInt(4, 8).getType());
		assertSame(Float.class, KeyframeSet.ofFloat(1f, 2f).getType());
		Path path = new Path();
		path.moveTo(2, 3);
		path.lineTo(12, 23);
		PathKeyframes frames = new PathKeyframes(path);
		assertSame(PointF.class, frames.getType());
		assertSame(Float.class, frames.createXFloatKeyframes().getType());
		assertSame(Integer.class, frames.createYIntKeyframes().getType());
		assertTrue(frames.getKeyframes().isEmpty());
		assertSame(frames.getKeyframes(), frames.createYIntKeyframes().getKeyframes());
		assertEquals(7f, frames.createXFloatKeyframes().getFloatValue(.5f), .01f);
		assertEquals(13, frames.createYIntKeyframes().getIntValue(.5f));
	}

	private static Object field(Class<?> owner, String name) throws Exception {
		Field field = owner.getDeclaredField(name);
		field.setAccessible(true);
		return field.get(null);
	}

	// SDK 36 uses write-only animator properties. The start and end values come from capture.
	@SuppressWarnings("unchecked")
	public void testTransitionPropertyContracts() throws Exception {
		for (String name : new String[]{"TOP_LEFT_PROPERTY", "BOTTOM_RIGHT_PROPERTY",
		    "BOTTOM_RIGHT_ONLY_PROPERTY", "TOP_LEFT_ONLY_PROPERTY", "POSITION_PROPERTY"})
			assertNull(((Property)field(ChangeBounds.class, name)).get(null));
		for (String name : new String[]{"NON_TRANSLATIONS_PROPERTY", "TRANSLATIONS_PROPERTY"})
			assertNull(((Property)field(ChangeTransform.class, name)).get(null));
		assertNull(((Property)field(ChangeImageTransform.class, "ANIMATED_TRANSFORM_PROPERTY")).get(null));
		assertNull(((TypeEvaluator)field(ChangeImageTransform.class, "NULL_MATRIX_EVALUATOR")).evaluate(.5f, null, null));
		assertEquals(Arrays.asList("android:changeScroll:x", "android:changeScroll:y"),
		    Arrays.asList(new ChangeScroll().getTransitionProperties()));
		assertEquals(Arrays.asList("android:visibilityPropagation:visibility", "android:visibilityPropagation:center"),
		    Arrays.asList(new CircularPropagation().getPropagationProperties()));
	}
}
