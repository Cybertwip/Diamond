/* //device/java/android/android/app/IActivityPendingResult.aidl
**
** Copyright 2007, The Android Open Source Project
**
** Licensed under the Apache License, Version 2.0 (the "License");
** you may not use this file except in compliance with the License.
** You may obtain a copy of the License at
**
**     http://www.apache.org/licenses/LICENSE-2.0
**
** Unless required by applicable law or agreed to in writing, software
** distributed under the License is distributed on an "AS IS" BASIS,
** WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
** See the License for the specific language governing permissions and
** limitations under the License.
*/

package android.os;

/**
 * @hide
 */
interface IMessenger extends IInterface {
	String DESCRIPTOR = "android.os.IMessenger";
	void send(Message msg) throws RemoteException;

	abstract class Stub extends Binder implements IMessenger {
		Stub() {
			attachInterface(this, DESCRIPTOR);
		}

		@Override public IBinder asBinder() {
			return this;
		}

		@Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
			if (code != FIRST_CALL_TRANSACTION) return super.onTransact(code, data, reply, flags);
			data.enforceInterface(DESCRIPTOR);
			Message msg = data.readTypedObject(Message.CREATOR);
			data.enforceNoDataAvail();
			send(msg);
			return true;
		}

		static IMessenger asInterface(IBinder binder) {
			if (binder == null) return null;
			IInterface local = binder.queryLocalInterface(DESCRIPTOR);
			if (local instanceof IMessenger) return (IMessenger)local;
			return new IMessenger() {
				@Override public IBinder asBinder() {
					return binder;
				}

				@Override public void send(Message msg) throws RemoteException {
					Parcel data = Parcel.obtain(binder);
					try {
						data.writeInterfaceToken(DESCRIPTOR);
						data.writeTypedObject(msg, 0);
						data.setDataPosition(0);
						if (!binder.transact(FIRST_CALL_TRANSACTION, data, null, FLAG_ONEWAY))
							throw new RemoteException(DESCRIPTOR);
					} finally {
						data.recycle();
					}
				}
			};
		}
	}
}
