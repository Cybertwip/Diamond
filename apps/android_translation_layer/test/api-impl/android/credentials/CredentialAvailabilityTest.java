// SPDX-License-Identifier: GPL-3.0-only
package android.credentials;

import android.os.OutcomeReceiver;
import java.lang.reflect.Constructor;
import junit.framework.TestCase;

public class CredentialAvailabilityTest extends TestCase {
	public void testEmptyPreparationHasNoResultsOrPendingIntent() throws Exception {
		// Only the credential service can normally construct a preparation response.
		Constructor<PrepareGetCredentialResponse> ctor = PrepareGetCredentialResponse.class.getDeclaredConstructor();
		ctor.setAccessible(true);
		PrepareGetCredentialResponse response = ctor.newInstance();
		assertFalse(response.hasCredentialResults("android.credentials.TYPE_PASSWORD_CREDENTIAL"));
		assertFalse(response.hasCredentialResults("example.custom"));
		assertFalse(response.hasAuthenticationResults());
		assertFalse(response.hasRemoteResults());

		String[] failure = new String[1];
		response.getPendingGetCredentialHandle().show(null, null, Runnable::run,
		        new OutcomeReceiver<GetCredentialResponse, GetCredentialException>() {
			        @Override public void onResult(GetCredentialResponse result) { fail(); }
			        @Override public void onError(GetCredentialException error) { failure[0] = error.getType(); }
		        });
		assertEquals(GetCredentialException.TYPE_NO_CREDENTIAL, failure[0]);
	}
}
