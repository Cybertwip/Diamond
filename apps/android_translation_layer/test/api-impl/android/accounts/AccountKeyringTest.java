// SPDX-License-Identifier: GPL-3.0-only
package android.accounts;

import android.os.Bundle;
import java.io.File;
import java.util.Arrays;
import java.util.Collections;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;
import static android.accounts.AccountManager.*;
import static android.accounts.AccountManagerTest.*;

/** Integration test only for a fresh libsecret file backend in an isolated test process. */
public class AccountKeyringTest extends TestCase {
	public void testFileKeyringRoundTrip() throws Exception {
		assertEquals("file", System.getenv("SECRET_BACKEND"));
		assertEquals("unix:path=/nonexistent", System.getenv("DBUS_SESSION_BUS_ADDRESS"));
		String path = System.getenv("SECRET_FILE_TEST_PATH");
		assertNotNull(path);
		assertNotNull(System.getenv("SECRET_FILE_TEST_PASSWORD"));
		assertFalse("Use a fresh test keyring", new File(path).exists());
		prepare();
		Manager writer = new Manager(OWNER);
		Manager reader = new Manager(CLIENT);
		Account account = new Account("sample\nuser", FIRST.type);
		assertEquals(0, writer.getAccounts().length);
		Bundle extras = new Bundle();
		extras.putString("label", "example");
		assertTrue(writer.addAccountExplicitly(account, "sample", extras, Collections.singletonMap(CLIENT, VISIBILITY_VISIBLE)));
		assertTrue(new File(path).isFile());
		writer.setAuthToken(account, "test", "example");
		assertEquals(Arrays.asList(account), Arrays.asList(reader.getAccounts()));
		assertEquals(SECOND, writer.renameAccount(account, SECOND.name, null, null).getResult(15, TimeUnit.SECONDS));
		Manager reopened = new Manager(OWNER);
		assertEquals("sample", reopened.getPassword(SECOND));
		assertEquals("example", reopened.getUserData(SECOND, "label"));
		assertEquals("example", reopened.peekAuthToken(SECOND, "test"));
		assertEquals(account.name, reopened.getPreviousName(SECOND));
		assertEquals(Arrays.asList(SECOND), Arrays.asList(reader.getAccounts()));
		assertTrue(reopened.setAccountVisibility(SECOND, CLIENT, VISIBILITY_NOT_VISIBLE));
		assertEquals(0, reader.getAccounts().length);
		assertTrue(reopened.removeAccountExplicitly(SECOND));
		assertEquals(0, writer.getAccounts().length);
	}
}
