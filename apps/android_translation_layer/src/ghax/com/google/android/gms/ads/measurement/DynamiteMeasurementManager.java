package com.google.android.gms.ads.measurement;

import android.os.Binder;
import android.os.Parcel;
import android.os.RemoteException;

public class DynamiteMeasurementManager extends Binder {
	public DynamiteMeasurementManager() {
		super("com.google.android.gms.ads.measurement.IMeasurementManager");
	}

	public void initialize() {
	}

	@Override
	protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
		// Keep measurement calls local. Binder handles descriptor and dump transactions.
		if (code >= FIRST_CALL_TRANSACTION && code <= LAST_CALL_TRANSACTION)
			return true;
		return super.onTransact(code, data, reply, flags);
	}
}
