package android.view.translation;

import android.app.assist.ActivityId;
import android.atl.ATLLoadedApp;
import android.content.ComponentName;
import android.content.Context;
import android.os.Binder;
import android.os.Bundle;
import android.os.Looper;
import android.os.Parcel;
import android.view.autofill.AutofillId;
import junit.framework.TestCase;

public class TranslationValuesTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
	}

	public void testNoTranslationService() {
		Context context = ATLLoadedApp.getPrimaryApplication().getApplication();
		TranslationManager manager = new TranslationManager(context);
		int text = TranslationSpec.DATA_FORMAT_TEXT;
		assertTrue(manager.getOnDeviceTranslationCapabilities(text, text).isEmpty());
		assertNull(manager.getOnDeviceTranslationSettingsActivityIntent());
		TranslationContext request = new TranslationContext.Builder(new TranslationSpec("en", text),
				new TranslationSpec("de", text)).build();
		int[] calls = {0};
		manager.createOnDeviceTranslator(request, Runnable::run, translator -> {
			assertNull(translator);
			calls[0]++;
		});
		manager.removeTranslator(99);
		assertEquals(1, calls[0]);
		assertTrue(manager.getOnDeviceTranslationCapabilities(text, text).isEmpty());

		UiTranslationManager ui = new UiTranslationManager(context);
		UiTranslationStateCallback callback = new UiTranslationStateCallback() {
			@Override public void onPaused() { fail(); }
			@Override public void onFinished() { fail(); }
		};
		ui.registerUiTranslationStateCallback(Runnable::run, callback);
		// A finish notice for an unknown activity must not create a translation session.
		ui.onTranslationFinished(true, new ActivityId(1, new Binder()), new ComponentName(context, getClass()));
		try {
			ui.onTranslationFinished(false, null, new ComponentName(context, getClass()));
			fail();
		} catch (NullPointerException expected) {}
		ui.unregisterUiTranslationStateCallback(callback);
	}

	public void testTranslationValues() {
		TranslationRequestValue v = TranslationRequestValue.forText("Hallo");
		assertSame(Bundle.EMPTY, new TranslationResponseValue.Builder(TranslationResponseValue.STATUS_SUCCESS)
				.setText("Hallo").build().getExtras());
		assertEquals("Hallo", v.getText().toString());
		ViewTranslationRequest req = new ViewTranslationRequest.Builder(new AutofillId(7)).setValue(ViewTranslationRequest.ID_TEXT, v).build();
		assertEquals("Hallo", req.getValue(ViewTranslationRequest.ID_TEXT).getText().toString());
		Parcel p = Parcel.obtain();
		req.writeToParcel(p, 0);
		p.setDataPosition(0);
		ViewTranslationRequest back = ViewTranslationRequest.CREATOR.createFromParcel(p);
		assertEquals("Hallo", back.getValue(ViewTranslationRequest.ID_TEXT).getText().toString());
		ViewTranslationResponse res = new ViewTranslationResponse.Builder(new AutofillId(7)).setValue(ViewTranslationRequest.ID_TEXT, TranslationResponseValue.forError()).build();
		assertEquals(TranslationResponseValue.STATUS_ERROR, res.getValue(ViewTranslationRequest.ID_TEXT).getStatusCode());
		p.recycle();
	}
}
