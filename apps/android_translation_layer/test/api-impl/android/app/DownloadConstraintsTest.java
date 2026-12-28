// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.app.DownloadManager.Constraints;
import android.app.DownloadManager.Request;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.net.Uri;
import java.io.File;
import java.nio.file.Files;
import junit.framework.TestCase;

public class DownloadConstraintsTest extends TestCase {
	private static Request request() {
		return new Request(Uri.parse("https://example.invalid/content"));
	}

	public void testMeteredAndRoamingIndependentOfReuse() {
		NetworkInfo link = new NetworkInfo(true);
		Request request = request().setAllowedOverMetered(false).setAllowedOverRoaming(false);
		Constraints original = new Constraints(request);
		request.setAllowedOverMetered(true).setAllowedOverRoaming(true);
		assertEquals(DownloadManager.PAUSED_QUEUED_FOR_WIFI, original.reason(link, true, false, false));
		assertEquals(0, original.reason(link, false, false, false));
		link.setRoaming(true);
		assertEquals(DownloadManager.PAUSED_WAITING_FOR_NETWORK, original.reason(link, false, false, false));
		assertEquals(0, new Constraints(request).reason(link, true, false, false));
	}

	public void testAllConditionsMustBeMet() {
		Constraints constraints = new Constraints(request().setAllowedNetworkTypes(Request.NETWORK_WIFI)
		    .setRequiresCharging(true).setRequiresDeviceIdle(true));
		NetworkInfo wifi = new NetworkInfo(true);
		NetworkInfo mobile = new NetworkInfo(ConnectivityManager.TYPE_MOBILE, 0, "MOBILE", "");
		mobile.setDetailedState(NetworkInfo.DetailedState.CONNECTED, null, null);
		assertEquals(DownloadManager.PAUSED_UNKNOWN, constraints.reason(wifi, false, true, false));
		assertEquals(DownloadManager.PAUSED_UNKNOWN, constraints.reason(wifi, false, false, true));
		assertEquals(DownloadManager.PAUSED_WAITING_FOR_NETWORK, constraints.reason(null, false, true, true));
		assertEquals(DownloadManager.PAUSED_QUEUED_FOR_WIFI, constraints.reason(mobile, true, true, true));
		assertEquals(0, constraints.reason(wifi, false, true, true));
	}

	public void testRemovingPausedRequestPreservesExistingFile() throws Exception {
		File existing = File.createTempFile("preexisting", ".txt");
		DownloadManager service = new DownloadManager();
		long id = service.enqueue(request().setAllowedNetworkTypes(0).setDestinationUri(Uri.fromFile(existing)));
		try {
			DownloadManager.Query query = new DownloadManager.Query().setFilterById(id);
			int status = DownloadManager.STATUS_PENDING;
			for (int i = 0; i < 200 && status == DownloadManager.STATUS_PENDING; i++) {
				Thread.sleep(10);
				try (Cursor cursor = service.query(query)) {
					assertTrue(cursor.moveToFirst());
					status = cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS));
				}
			}
			assertEquals(DownloadManager.STATUS_PAUSED, status);
			assertEquals(1, service.remove(id));
			assertTrue(existing.exists());
		} finally {
			service.remove(id);
			Files.deleteIfExists(existing.toPath());
		}
	}
}
