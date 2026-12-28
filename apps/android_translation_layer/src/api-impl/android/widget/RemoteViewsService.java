/*
 * Copyright (C) 2007 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.widget;

import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.RemoteException;
import java.util.ArrayList;
import java.util.List;

/**
 * The service to be connected to for a remote adapter to request RemoteViews.  Users should
 * extend the RemoteViewsService to provide the appropriate RemoteViewsFactory's used to
 * populate the remote collection view (ListView, GridView, etc).
 *
 * ATL transfers collection snapshots through its own Binder transaction.
 * Each distinct intent filter has one factory for the lifetime of this service.
 */
public abstract class RemoteViewsService extends Service {

	/**
	 * An interface for an adapter between a remote collection view (ListView, GridView, etc) and
	 * the underlying data for that view.
	 */
	public interface RemoteViewsFactory {
		public void onCreate();

		public void onDataSetChanged();

		public void onDestroy();

		public int getCount();

		public RemoteViews getViewAt(int position);

		public RemoteViews getLoadingView();

		public int getViewTypeCount();

		public long getItemId(int position);

		public boolean hasStableIds();
	}

	private static final String DESCRIPTOR = "android.widget.RemoteViewsService.Collection";
	private static final int LOAD = IBinder.FIRST_CALL_TRANSACTION;
	private final List<FactoryBinder> factories = new ArrayList<>();

	private static final class FactoryBinder extends Binder {
		final Intent filter;
		final RemoteViewsFactory factory;
		boolean destroyed;

		FactoryBinder(Intent intent, RemoteViewsFactory factory) {
			super(DESCRIPTOR);
			this.filter = intent.cloneFilter();
			this.factory = factory;
		}

		synchronized void destroy() {
			destroyed = true;
			factory.onDestroy();
		}

		@Override
		protected synchronized boolean onTransact(int code, Parcel data, Parcel reply, int flags)
		    throws RemoteException {
			if (code != LOAD)
				return super.onTransact(code, data, reply, flags);
			data.enforceInterface(DESCRIPTOR);
			if (destroyed)
				throw new RemoteException("RemoteViewsFactory has been destroyed");
			factory.onDataSetChanged();
			RemoteViews.RemoteCollectionItems.Builder items = new RemoteViews.RemoteCollectionItems.Builder()
			    .setViewTypeCount(factory.getViewTypeCount()).setHasStableIds(factory.hasStableIds());
			int count = factory.getCount();
			for (int i = 0; i < count; i++) {
				RemoteViews row = factory.getViewAt(i);
				if (row == null)
					row = factory.getLoadingView();
				if (row != null)
					items.addItem(factory.getItemId(i), row);
			}
			reply.writeNoException();
			items.build().writeToParcel(reply, 0);
			return true;
		}
	}

	static RemoteViews.RemoteCollectionItems load(IBinder binder) throws RemoteException {
		Parcel data = Parcel.obtain();
		Parcel reply = Parcel.obtain();
		try {
			data.writeInterfaceToken(DESCRIPTOR);
			if (!binder.transact(LOAD, data, reply, 0))
				throw new RemoteException("RemoteViewsFactory unavailable");
			reply.readException();
			return RemoteViews.RemoteCollectionItems.CREATOR.createFromParcel(reply);
		} finally {
			data.recycle();
			reply.recycle();
		}
	}

	@Override
	public IBinder onBind(Intent intent) {
		synchronized (factories) {
			for (FactoryBinder existing : factories)
				if (existing.filter.filterEquals(intent))
					return existing;
			RemoteViewsFactory factory = onGetViewFactory(intent);
			factory.onCreate();
			FactoryBinder binding = new FactoryBinder(intent, factory);
			factories.add(binding);
			return binding;
		}
	}

	@Override
	public void onDestroy() {
		List<FactoryBinder> release;
		synchronized (factories) {
			release = new ArrayList<>(factories);
			factories.clear();
		}
		try {
			for (FactoryBinder binding : release)
				binding.destroy();
		} finally {
			super.onDestroy();
		}
	}

	/**
	 * To be implemented by the derived service to generate appropriate factories for
	 * the data.
	 */
	public abstract RemoteViewsFactory onGetViewFactory(Intent intent);
}
