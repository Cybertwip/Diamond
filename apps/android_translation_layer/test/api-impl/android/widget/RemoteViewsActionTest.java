// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import android.app.RemoteInput;
import android.atl.ATLLoadedApp;
import android.content.Context;
import android.content.Intent;
import android.graphics.PorterDuff;
import android.os.Looper;
import android.os.Parcel;
import android.view.View;
import android.view.ViewGroup;
import junit.framework.TestCase;

public class RemoteViewsActionTest extends TestCase {
	private Context context;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		context = ATLLoadedApp.getPrimaryApplication().getApplication();
	}

	private static RemoteViews copy(RemoteViews views) {
		Parcel p = Parcel.obtain();
		try {
			views.writeToParcel(p, 0);
			p.setDataPosition(0);
			RemoteViews result = RemoteViews.CREATOR.createFromParcel(p);
			assertEquals(0, p.dataAvail());
			return result;
		} finally {
			p.recycle();
		}
	}

	private interface RecordAction {
		void record(RemoteViews views);
	}

	private static void assertAction(int expectedTag, RecordAction action) {
		RemoteViews views = new RemoteViews("test.widget", 13);
		action.record(views);
		assertHeader(copy(views), 1, expectedTag);
	}

	private static void assertHeader(RemoteViews views, int count, int firstTag) {
		Parcel p = Parcel.obtain();
		try {
			views.writeToParcel(p, 0);
			p.setDataPosition(0);
			assertEquals(3, p.readInt()); // ATL normal layout
			assertEquals("test.widget", p.readString());
			assertEquals(13, p.readInt());
			assertEquals(View.NO_ID, p.readInt());
			assertEquals(0, p.readInt()); // no ideal size
			assertEquals(count, p.readInt());
			assertEquals(firstTag, p.readInt());
		} finally {
			p.recycle();
		}
	}

	public void testActionIdentifiers() {
		assertEquals(6L, RemoteViews.DrawInstructions.getSupportedVersion());
		assertAction(1, v -> v.setOnClickPendingIntent(2, null));
		assertAction(2, v -> v.setViewVisibility(2, View.GONE));
		assertAction(3, v -> v.setDrawableTint(2, true, 0xff223344, PorterDuff.Mode.MULTIPLY));
		assertAction(4, v -> v.addView(2, new RemoteViews("test.widget", 14)));
		assertAction(5, v -> v.showPrevious(2));
		assertAction(6, v -> v.setEmptyView(2, 4));
		assertAction(7, v -> v.removeAllViewsExceptId(2, 4));
		assertAction(8, v -> v.setPendingIntentTemplate(2, null));
		assertAction(10, v -> v.setRemoteAdapter(2, new Intent("test.action")));
		assertAction(11, v -> v.setTextViewCompoundDrawablesRelative(2, null, null, null, null));
		assertAction(13, v -> v.setTextViewTextSize(2, 2, 14));
		assertAction(14, v -> v.setViewPadding(2, 4, 4, 4, 4));
		assertAction(18, v -> v.setRemoteInputs(2, new RemoteInput[0]));
		assertAction(19, v -> v.setViewLayoutHeight(2, 24, 1));
		assertAction(21, v -> v.setRippleDrawableColor(2, null));
		assertAction(23, v -> v.removeFromParent(2));
		assertAction(24, v -> v.setColor(2, "setTextColor", 8));
		assertAction(25, v -> v.setIntDimen(2, "setWidth", 3f, 1));
		assertAction(26, v -> v.setCompoundButtonChecked(2, true));
		assertAction(27, v -> v.setRadioGroupChecked(2, 3));
		assertAction(28, v -> v.setViewOutlinePreferredRadius(2, 3f, 1));
		assertAction(29, v -> v.setOnCheckedChangeResponse(2, RemoteViews.RemoteResponse.fromPendingIntent(null)));
		assertAction(30, v -> v.setColorInt(2, "setTextColor", 1, 2));
		assertAction(31, v -> v.setRemoteAdapter(2, new RemoteViews.RemoteCollectionItems.Builder().build()));
		assertAction(32, v -> v.setColorAttr(2, "setTextColor", 8));
	}

	public void testRefreshMergePolicies() {
		RemoteViews views = new RemoteViews("test.widget", 13);
		views.removeAllViews(2);
		views.addView(2, new RemoteViews("test.widget", 14));
		views.setViewPadding(2, 0, 0, 0, 0);
		RemoteViews update = new RemoteViews("test.widget", 13);
		update.removeAllViews(2);
		update.addView(2, new RemoteViews("test.widget", 15));
		update.setViewPadding(2, 1, 2, 3, 4);
		update.showNext(2);
		views.mergeRemoteViews(copy(update));
		// Two removes, two adds, latest padding and no navigation on refresh.
		assertHeader(copy(views), 5, 7);
	}

	public void testRemoteSignaturesAndTarget() {
		TextView label = new TextView(context);
		label.setId(2);
		RemoteViews views = new RemoteViews("test.widget", 13);
		views.setTextViewText(2, "hello");
		views.setViewVisibility(2, View.INVISIBLE);
		copy(views).reapply(context, label);
		assertEquals("hello", label.getText().toString());
		assertEquals(View.INVISIBLE, label.getVisibility());
		views.setInt(2, "setId", 77);
		try {
			copy(views).reapply(context, label);
			fail("Non-remotable method ran");
		} catch (RemoteViews.ActionException expected) {
			assertEquals(2, label.getId());
		}
	}

	public void testRemovalCannotDetachLayoutRoot() {
		ViewGroup parent = new ViewGroup(context);
		ViewGroup root = new ViewGroup(context);
		root.setId(1);
		View child = new View(context);
		child.setId(2);
		parent.addView(root);
		root.addView(child);
		RemoteViews views = new RemoteViews("test.widget", 13);
		views.removeFromParent(1);
		views.removeFromParent(2);
		copy(views).reapply(context, root);
		assertEquals(0, root.getChildCount());
		assertSame(root, parent.getChildAt(0));
	}

	public void testRemoteInputSnapshotAndClear() {
		View target = new View(context);
		target.setId(2);
		RemoteViews views = new RemoteViews("test.widget", 13);
		RemoteInput[] inputs = {new RemoteInput.Builder("reply").build()};
		views.setRemoteInputs(2, inputs);
		inputs[0] = null;
		copy(views).reapply(context, target);
		int key = com.android.internal.R.id.remote_input_tag;
		assertEquals("reply", ((RemoteInput[])target.getTag(key))[0].getResultKey());
		RemoteViews update = new RemoteViews("test.widget", 13);
		update.setRemoteInputs(2, null);
		views.mergeRemoteViews(update);
		copy(views).reapply(context, target);
		assertNull(target.getTag(key));
	}

	public void testCheckedAndRadioGroupRefresh() {
		RadioGroup group = new RadioGroup(context);
		group.setId(1);
		RadioButton first = new RadioButton(context);
		first.setId(2);
		RadioButton second = new RadioButton(context);
		second.setId(3);
		group.addView(first);
		group.addView(second);
		RemoteViews views = new RemoteViews("test.widget", 13);
		views.setRadioGroupChecked(1, 2);
		views.setRadioGroupChecked(1, 3);
		copy(views).reapply(context, group);
		assertEquals(3, group.getCheckedRadioButtonId());
		assertFalse(first.isChecked());
		assertTrue(second.isChecked());
		CheckBox box = new CheckBox(context);
		box.setId(4);
		RemoteViews button = new RemoteViews("test.widget", 13);
		button.setCompoundButtonChecked(4, true);
		copy(button).reapply(context, box);
		assertTrue(box.isChecked());
	}
}
