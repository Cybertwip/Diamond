// SPDX-License-Identifier: GPL-3.0-only
package android.view.accessibility;

import android.atl.ATLLoadedApp;
import android.content.Context;
import android.os.Bundle;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class DirectQueryTest extends TestCase {
	private Context context;
	private Root root;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
		root = new Root(context);
	}

	@Override protected void tearDown() {
		root.detach();
	}

	/* A real ViewGroup hierarchy with attachment and focus supplied by the fixture
	 * so these checks don't require a display or a running accessibility service. */
	private static class Root extends ViewGroup {
		boolean attached = true;
		View focused;
		OnAttachStateChangeListener listener;
		Root(Context context) { super(context); }
		@Override public boolean isAttachedToWindow() { return attached; }
		@Override public int getWindowVisibility() { return VISIBLE; }
		@Override public View findFocus() { return focused; }
		@Override public void addOnAttachStateChangeListener(OnAttachStateChangeListener value) {
			listener = value;
		}
		@Override public void removeOnAttachStateChangeListener(OnAttachStateChangeListener value) {
			if (listener == value) listener = null;
		}
		void detach() {
			attached = false;
			if (listener != null) listener.onViewDetachedFromWindow(this);
		}
	}

	private static class Item extends View {
		CharSequence text;
		View next;
		AccessibilityNodeProvider provider;
		Item(Context context) { super(context); }
		@Override public boolean isAttachedToWindow() { return getParent() != null && getRootView().isAttachedToWindow(); }
		@Override public int getWindowVisibility() { return VISIBLE; }
		@Override public View focusSearch(int direction) { return direction == FOCUS_RIGHT ? next : null; }
		@Override public AccessibilityNodeProvider getAccessibilityNodeProvider() { return provider; }
		@Override public void onInitializeAccessibilityNodeInfo(AccessibilityNodeInfo info) {
			info.setContentDescription(getContentDescription());
			info.setText(text);
		}
	}

	private AccessibilityNodeInfo enable() {
		AccessibilityNodeInfo info = new AccessibilityNodeInfo(root);
		info.setQueryFromAppProcessEnabled(root, true);
		return info;
	}

	public void testOptInAndDetach() {
		AccessibilityNodeInfo info = new AccessibilityNodeInfo(root);
		try {
			info.getChild(0);
			fail();
		} catch (IllegalStateException expected) {}
		AccessibilityManager manager = AccessibilityManager.getInstance(context);
		boolean originallyEnabled = manager.isEnabled();
		Item child = new Item(context);
		root.addView(child);
		info.setQueryFromAppProcessEnabled(child, true);
		int id = info.getConnectionId();
		assertTrue(manager.isEnabled());
		assertFalse(manager.isRequestFromAccessibilityTool());
		assertTrue(manager.getInstalledAccessibilityServiceList().isEmpty());
		info.setQueryFromAppProcessEnabled(root, true);
		assertEquals(id, info.getConnectionId());
		assertEquals(id, enable().getConnectionId());
		AccessibilityNodeInfo result = info.getChild(0);
		assertTrue(result.isSealed());
		assertEquals(info.getSourceNodeId(), result.getParent().getSourceNodeId());
		assertNull(result.getWindow());
		info.setQueryFromAppProcessEnabled(root, false);
		try {
			info.getChild(0);
			fail();
		} catch (IllegalStateException expected) {}
		assertTrue(result.refresh());
		root.detach();
		assertEquals(originallyEnabled, manager.isEnabled());
		assertFalse(result.refresh());
		assertNull(result.getParent());
		try {
			info.setQueryFromAppProcessEnabled(root, true);
			fail();
		} catch (IllegalStateException expected) {}
	}

	public void testTraversalFocusClickAndRefresh() {
		Item first = new Item(context);
		Item second = new Item(context);
		first.setId(android.R.id.button1);
		first.text = "Open";
		second.setContentDescription("Reopen");
		first.next = second;
		final int[] clicks = {0};
		first.setSoundEffectsEnabled(false);
		first.setOnClickListener(view -> clicks[0]++);
		root.addView(first);
		root.addView(second);
		root.focused = first;
		AccessibilityNodeInfo info = enable();
		assertEquals(2, info.getChildCount());
		AccessibilityNodeInfo item = info.getChild(0);
		assertEquals("Open", item.getText().toString());
		assertEquals(2, info.findAccessibilityNodeInfosByText("oPEn").size());
		assertEquals(1, item.findAccessibilityNodeInfosByText("Open").size());
		assertEquals(item.getSourceNodeId(), info.findAccessibilityNodeInfosByViewId("android:id/button1").get(0).getSourceNodeId());
		assertEquals("android:id/button1", item.getViewIdResourceName());
		assertEquals(item.getSourceNodeId(), info.findFocus(AccessibilityNodeInfo.FOCUS_INPUT).getSourceNodeId());
		assertEquals(info.getChild(1).getSourceNodeId(), item.focusSearch(View.FOCUS_RIGHT).getSourceNodeId());
		assertTrue(item.performAction(AccessibilityNodeInfo.ACTION_CLICK));
		assertEquals(1, clicks[0]);
		first.text = "Changed";
		AccessibilityInteractionClient.getInstance().clearCache(info.getConnectionId());
		assertTrue(item.refresh());
		assertEquals("Changed", item.getText().toString());
		root.removeView(first);
		assertFalse(item.refresh());
		assertFalse(item.performAction(AccessibilityNodeInfo.ACTION_CLICK));
		assertEquals(1, clicks[0]);
	}

	public void testHiddenSensitiveAndOtherWindow() {
		Item local = new Item(context);
		Item privateItem = new Item(context);
		privateItem.text = "secret";
		privateItem.setAccessibilityDataSensitive(View.ACCESSIBILITY_DATA_SENSITIVE_YES);
		root.addView(local);
		root.addView(privateItem);
		Root other = new Root(context);
		Item outside = new Item(context);
		other.addView(outside);
		local.next = outside;
		AccessibilityNodeInfo info = enable();
		assertEquals(1, info.getChildCount());
		assertTrue(info.findAccessibilityNodeInfosByText("secret").isEmpty());
		AccessibilityNodeInfo item = info.getChild(0);
		assertNull(item.focusSearch(View.FOCUS_RIGHT));
		AccessibilityNodeInfo foreign = new AccessibilityNodeInfo(outside);
		foreign.setQueryFromAppProcessEnabled(root, true);
		assertFalse(foreign.refresh());
		assertNull(AccessibilityInteractionClient.getInstance().findAccessibilityNodeInfoByAccessibilityId(
				info.getConnectionId(), other.getAccessibilityWindowId(), item.getSourceNodeId(), true, 0, null));
		local.setVisibility(View.INVISIBLE);
		assertNull(info.getChild(0));
		assertFalse(item.refresh());
	}

	public void testVirtualChildrenAndExtraData() {
		Item host = new Item(context);
		root.addView(host);
		final int[] lastAction = {-1};
		host.provider = new AccessibilityNodeProvider() {
			@Override public AccessibilityNodeInfo createAccessibilityNodeInfo(int id) {
				if (id != HOST_VIEW_ID && id != 7) return null;
				AccessibilityNodeInfo node = new AccessibilityNodeInfo(host, id);
				if (id == HOST_VIEW_ID) node.addChild(host, 7);
				else {
					node.setParent(host);
					node.setText("Virtual");
				}
				return node;
			}
			@Override public void addExtraDataToAccessibilityNodeInfo(int id, AccessibilityNodeInfo info,
					String key, Bundle arguments) {
				info.getExtras().putInt(key, id);
			}
			@Override public List<AccessibilityNodeInfo> findAccessibilityNodeInfosByText(String text, int id) {
				return Collections.singletonList(createAccessibilityNodeInfo(7));
			}
			@Override public AccessibilityNodeInfo findFocus(int focus) { return createAccessibilityNodeInfo(7); }
			@Override public boolean performAction(int id, int action, Bundle arguments) {
				lastAction[0] = id;
				return action == AccessibilityNodeInfo.ACTION_CLICK;
			}
		};
		AccessibilityNodeInfo info = enable();
		AccessibilityNodeInfo item = info.getChild(0).getChild(0);
		assertEquals("Virtual", item.getText().toString());
		assertEquals(info.getChild(0).getSourceNodeId(), item.getParent().getSourceNodeId());
		assertEquals(item.getSourceNodeId(), info.findFocus(AccessibilityNodeInfo.FOCUS_ACCESSIBILITY).getSourceNodeId());
		assertEquals(item.getSourceNodeId(), info.findAccessibilityNodeInfosByText("Virtual").get(0).getSourceNodeId());
		assertTrue(item.performAction(AccessibilityNodeInfo.ACTION_CLICK));
		assertEquals(7, lastAction[0]);
		assertTrue(item.refreshWithExtraData("id", new Bundle()));
		assertEquals(7, item.getExtras().getInt("id"));
	}
}
