// SPDX-License-Identifier: GPL-3.0-only
package android.media;

import java.util.ArrayList;
import java.util.List;

@Deprecated
public class MediaCommunicationManager {
	public List<Session2Token> getSession2Tokens() {
		synchronized (MediaSession2.LOCK) {
			return new ArrayList<>(MediaSession2.sessions.keySet());
		}
	}

	// Android 16 media communication API version.
	public int getVersion() { return 1; }
}
