// SPDX-License-Identifier: GPL-3.0-only
package android.widget;

import android.content.ComponentName;
import android.content.Intent;
import android.os.IBinder;
import android.os.Parcel;
import android.os.RemoteException;
import junit.framework.TestCase;

public class RemoteViewsServiceTest extends TestCase {
	private static final class Service extends RemoteViewsService {
		int creates;
		int destroys;
		int updates;

		@Override public RemoteViewsFactory onGetViewFactory(Intent intent) {
			return new RemoteViewsFactory() {
				@Override public void onCreate() { creates++; }
				@Override public void onDataSetChanged() { updates++; }
				@Override public void onDestroy() { destroys++; }
				@Override public int getCount() { return 2; }
				@Override public long getItemId(int position) { return 71L + position; }
				@Override public boolean hasStableIds() { return true; }
				@Override public int getViewTypeCount() { return 2; }
				@Override public RemoteViews getLoadingView() { return new RemoteViews("test.widget", 23); }

				@Override public RemoteViews getViewAt(int position) {
					return position == 1 ? null : new RemoteViews("test.widget", 30 + updates);
				}
			};
		}
	}

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
	}

	public void testFactoryLifetimeAndRefresh() throws Exception {
		Service service = new Service();
		Intent intent = new Intent("test.collection");
		IBinder first = service.onBind(intent);
		IBinder second = service.onBind(new Intent(intent).putExtra("widget", 42));
		assertEquals(1, service.creates);
		RemoteViews.RemoteCollectionItems items = RemoteViewsService.load(first);
		assertEquals(2, items.getItemCount());
		assertEquals(2, items.getViewTypeCount());
		assertTrue(items.hasStableIds());
		assertEquals(72L, items.getItemId(1));
		assertEquals(23, items.getItemView(1).getLayoutId());
		assertEquals(31, items.getItemView(0).getLayoutId());
		assertEquals(32, RemoteViewsService.load(second).getItemView(0).getLayoutId());
		service.onBind(new Intent("test.other"));
		assertEquals(2, service.creates);
		service.onDestroy();
		assertEquals(2, service.destroys);
		try {
			RemoteViewsService.load(first);
			fail("Destroyed collection remained accessible");
		} catch (RemoteException expected) {
			assertEquals(2, service.updates);
		}
	}

	public void testRemoteAdapterIntentParcel() {
		RemoteViews views = new RemoteViews("test.widget", 17);
		Intent request = new Intent("test.rows").setComponent(new ComponentName("test.widget", "test.widget.Service"));
		views.setRemoteAdapter(41, request);
		views.removeAllViewsExceptId(1, 9);
		views.setIntDimen(84, "setWidth", 50f, 1);
		views.setIntDimen(85, "setHeight", 17);
		views.setIntDimenAttr(85, "setHeight", 24);
		views.setViewOutlinePreferredRadius(1, 2f, 0);
		Parcel p = Parcel.obtain();
		try {
			views.writeToParcel(p, 0);
			p.setDataPosition(0);
			RemoteViews copy = new RemoteViews(p);
			assertEquals(17, copy.getLayoutId());
			assertEquals(0, p.dataAvail());
		} finally {
			p.recycle();
		}
	}

	public void testLegacyRemoveActionParcel() {
		Parcel p = Parcel.obtain();
		try {
			p.writeInt(0);
			p.writeString("test.widget");
			p.writeInt(42);
			p.writeInt(8);
			p.writeInt(0);
			p.writeInt(2);
			p.writeInt(7);
			p.writeInt(3);
			p.writeInt(35);
			p.writeInt(3);
			p.writeInt(0);
			p.writeFloat(2.5f);
			p.writeInt(0);
			p.setDataPosition(0);
			RemoteViews copy = new RemoteViews(p);
			assertEquals(42, copy.getLayoutId());
			assertEquals(8, copy.getViewId());
			assertEquals(0, p.dataAvail());
		} finally {
			p.recycle();
		}
	}
}
