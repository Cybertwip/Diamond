// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import junit.framework.TestCase;

public class CursorTreeAdapterTest extends TestCase {
	private static MatrixCursor rows(long... ids) {
		MatrixCursor cursor = new MatrixCursor(new String[] {"_id"});
		for (long id : ids)
			cursor.addRow(new Object[] {id});
		return cursor;
	}

	private static final class Groups extends CursorTreeAdapter {
		int queries;
		int groupBinds;
		int childBinds;

		Groups(Cursor cursor, boolean autoRequery) {
			super(cursor, null, autoRequery);
		}

		@Override protected Cursor getChildrenCursor(Cursor group) {
			queries++;
			return rows(group.getLong(0) * 10);
		}

		@Override protected View newGroupView(Context context, Cursor cursor, boolean expanded, ViewGroup parent) {
			assertNotNull(cursor);
			return null;
		}

		@Override protected View newChildView(Context context, Cursor cursor, boolean last, ViewGroup parent) {
			assertNotNull(cursor);
			return null;
		}

		@Override protected void bindGroupView(View view, Context context, Cursor cursor, boolean expanded) {
			groupBinds++;
		}

		@Override protected void bindChildView(View view, Context context, Cursor cursor, boolean last) {
			childBinds++;
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		if (Looper.getMainLooper() == null)
			Looper.prepareMainLooper();
	}

	public void testFilterSwapsCursorAndClosesChildren() {
		MatrixCursor original = rows(1, 2);
		Groups groups = new Groups(original, true);
		Cursor child = groups.getChild(1, 0);
		MatrixCursor filtered = rows(5);
		groups.setFilterQueryProvider(query -> "match".contentEquals(query) ? filtered : null);
		Filter filter = groups.getFilter();
		assertSame(filter, groups.getFilter());
		Filter.FilterResults results = filter.performFiltering("match");
		assertEquals(1, results.count);
		filter.publishResults("match", results);
		assertSame(filtered, groups.getCursor());
		assertEquals(5L, groups.getGroupId(0));
		assertTrue(original.isClosed());
		assertTrue(child.isClosed());
		filter.publishResults("miss", filter.performFiltering("miss"));
		assertSame(filtered, groups.getCursor());
		groups.changeCursor(null);
		assertTrue(filtered.isClosed());
		assertEquals(0, groups.getGroupCount());
	}

	public void testLazyGroupsAndAsyncChildren() {
		Groups groups = new Groups(rows(3, 4), true);
		MatrixCursor supplied = rows(99, 100);
		groups.setChildrenCursor(0, supplied);
		assertEquals(2, groups.getChildrenCount(0));
		assertEquals(100L, groups.getChildId(0, 1));
		assertEquals(0, groups.queries);
		assertEquals(40L, groups.getChildId(1, 0));
		groups.getChildView(1, 0, true, null, null);
		groups.getGroupView(0, true, null, null);
		assertEquals(1, groups.childBinds);
		assertEquals(1, groups.groupBinds);
		assertEquals(1, groups.queries);
		groups.onGroupCollapsed(0);
		assertTrue(supplied.isClosed());
		assertEquals(30L, groups.getChildId(0, 0));
		assertEquals(2, groups.queries);
		groups.changeCursor(null);
	}

	public void testAutoRequeryRefreshesChildCache() {
		for (boolean auto : new boolean[] {true, false}) {
			Groups groups = new Groups(rows(5), auto);
			Cursor child = groups.getChild(0, 0);
			groups.onContentChanged();
			assertEquals(auto, child.isClosed());
			groups.changeCursor(null);
			assertTrue(child.isClosed());
		}
	}
}
