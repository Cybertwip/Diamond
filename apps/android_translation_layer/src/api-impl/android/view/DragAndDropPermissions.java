/*
 * Copyright (C) 2015 The Android Open Source Project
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

package android.view;

import android.os.IBinder;
import android.os.IInterface;
import android.os.Parcel;
import android.os.RemoteException;

/**
 * {@link DragAndDropPermissions} controls the access permissions for the content URIs associated
 * with a {@link DragEvent}.
 *
 * Desktop drops without a grant have no permission token. For drops carrying one, its owner
 * decides whether the activity or transient grant can be taken.
 */
public final class DragAndDropPermissions {
	private final IBinder mDragAndDropPermissions;

	/** @hide null if the drag carries no content URIs */
	public static DragAndDropPermissions obtain(DragEvent dragEvent) {
		Object token = dragEvent.getDragAndDropPermissions();
		if (token instanceof IInterface)
			token = ((IInterface) token).asBinder();
		return token instanceof IBinder ? new DragAndDropPermissions((IBinder) token) : null;
	}

	private DragAndDropPermissions(IBinder dragAndDropPermissions) {
		mDragAndDropPermissions = dragAndDropPermissions;
	}

	/** @hide take permissions, binding their lifetime to the activity */
	public boolean take(IBinder activityToken) {
		return transact(IBinder.FIRST_CALL_TRANSACTION, activityToken);
	}

	/** @hide take permissions transiently */
	public boolean takeTransient() {
		return transact(IBinder.FIRST_CALL_TRANSACTION + 1, null);
	}

	/**
	 * Revoke permissions explicitly.
	 */
	public void release() {
		transact(IBinder.FIRST_CALL_TRANSACTION + 2, null);
	}

	private boolean transact(int code, IBinder activityToken) {
		Parcel data = Parcel.obtain();
		Parcel reply = Parcel.obtain();
		try {
			data.writeInterfaceToken("com.android.internal.view.IDragAndDropPermissions");
			if (code == IBinder.FIRST_CALL_TRANSACTION)
				data.writeStrongBinder(activityToken);
			if (!mDragAndDropPermissions.transact(code, data, reply, 0))
				return false;
			reply.readException();
			return true;
		} catch (RemoteException e) {
			return false;
		} finally {
			reply.recycle();
			data.recycle();
		}
	}
}
