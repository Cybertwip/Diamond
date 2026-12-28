// SPDX-License-Identifier: GPL-3.0-only
package android.view.inputmethod;

import android.content.ClipDescription;
import android.net.Uri;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.view.DragAndDropPermissions;
import android.view.DragEvent;
import junit.framework.TestCase;

public class InputParcelTest extends TestCase {
	public void testSequentialParcelables() {
		Binder token = new Binder();
		ExtractedTextRequest request = new ExtractedTextRequest();
		request.token = 123;
		request.flags = 5;
		request.hintMaxChars = 900;
		request.hintMaxLines = 35;
		Parcel p = Parcel.obtain();
		try {
			new CorrectionInfo(7, "teh", "the").writeToParcel(p, 0);
			new InputBinding(null, token, 10003, 619).writeToParcel(p, 0);
			request.writeToParcel(p, 0);
			p.setDataPosition(0);
			CorrectionInfo correction = CorrectionInfo.CREATOR.createFromParcel(p);
			assertEquals(7, correction.getOffset());
			assertEquals("teh", correction.getOldText().toString());
			assertEquals("the", correction.getNewText().toString());
			InputBinding binding = InputBinding.CREATOR.createFromParcel(p);
			assertSame(token, binding.getConnectionToken());
			assertNull(binding.getConnection());
			assertEquals(10003, binding.getUid());
			assertEquals(619, binding.getPid());
			ExtractedTextRequest copy = ExtractedTextRequest.CREATOR.createFromParcel(p);
			assertEquals(123, copy.token);
			assertEquals(5, copy.flags);
			assertEquals(35, copy.hintMaxLines);
			assertEquals(900, copy.hintMaxChars);
			assertEquals(0, p.dataAvail());
		} finally {
			p.recycle();
		}
	}

	public void testContentGrantTokenSurvivesParcel() {
		StringBuilder calls = new StringBuilder();
		InputContentInfo info = new InputContentInfo(Uri.parse("content://test/image"),
				new ClipDescription("image", new String[] {"image/png"}));
		info.requestPermission();
		info.releasePermission();
		info.setUriToken(new Binder() {
			@Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
				data.enforceInterface("com.android.internal.inputmethod.IInputContentUriToken");
				calls.append(code);
				reply.writeNoException();
				return true;
			}
		});
		Parcel p = Parcel.obtain();
		try {
			info.writeToParcel(p, 0);
			p.setDataPosition(0);
			InputContentInfo copy = InputContentInfo.CREATOR.createFromParcel(p);
			copy.requestPermission();
			copy.releasePermission();
			assertEquals("12", calls.toString());
			assertEquals(0, p.dataAvail());
		} finally {
			p.recycle();
		}
	}

	public void testDragGrantTokenAndRejection() {
		IBinder activity = new Binder();
		StringBuilder calls = new StringBuilder();
		Binder token = new Binder() {
			@Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
				data.enforceInterface("com.android.internal.view.IDragAndDropPermissions");
				calls.append(code);
				if (code == 1 && data.readStrongBinder() != activity)
					return false;
				reply.writeNoException();
				return true;
			}
		};
		DragEvent event = DragEvent.obtain(DragEvent.ACTION_DROP, 0, 0, 0, 0, null, null, null, null, token, false);
		try {
			DragAndDropPermissions grants = DragAndDropPermissions.obtain(event);
			assertFalse(grants.take(new Binder()));
			assertTrue(grants.take(activity));
			assertTrue(grants.takeTransient());
			grants.release();
			assertEquals("1123", calls.toString());
		} finally {
			event.recycle();
		}
	}
}
