// SPDX-License-Identifier: GPL-3.0-only
package android.net.http;

import java.lang.reflect.Proxy;
import java.time.Duration;
import java.time.Instant;
import java.util.Collections;
import junit.framework.TestCase;

import static android.net.http.ConnectionMigrationOptions.MIGRATION_OPTION_DISABLED;
import static android.net.http.ConnectionMigrationOptions.MIGRATION_OPTION_ENABLED;

public class HttpEngineFallbackTest extends TestCase {
	private static HttpEngine.Builder builder() {
		return HttpEngine.builder(null).setUserAgent("test");
	}

	public void testPinPoliciesCannotBeSilentlyDropped() {
		for (boolean bypass : new boolean[] {true, false}) {
			HttpEngine.Builder options = builder();
			assertSame(options, options.setEnablePublicKeyPinningBypassForLocalTrustAnchors(bypass));
			options.build().shutdown();
			try { options.addPublicKeyPins("127.0.0.1", Collections.singleton(new byte[32]), true, Instant.MAX); fail(); }
			catch (IllegalArgumentException expected) {}
			try { options.addPublicKeyPins("host.invalid", Collections.singleton(new byte[31]), true, Instant.MAX); fail(); }
			catch (IllegalArgumentException expected) {}
			options.addPublicKeyPins("host.invalid", Collections.singleton(new byte[32]), true, Instant.MAX);
			try { options.build(); fail(); } catch (UnsupportedOperationException expected) {}
			options.addPublicKeyPins("HOST.INVALID", Collections.singleton(new byte[32]), false, Instant.EPOCH);
			options.build().shutdown();
		}
	}

	public void testValidationRunsAtBuildInCallOrder() {
		ConnectionMigrationOptions invalid = ConnectionMigrationOptions.builder()
				.setPathDegradationMigration(MIGRATION_OPTION_DISABLED)
				.setAllowNonDefaultNetworkUsage(MIGRATION_OPTION_ENABLED).build();
		ConnectionMigrationOptions unspecified = ConnectionMigrationOptions.builder()
				.setAllowNonDefaultNetworkUsage(MIGRATION_OPTION_ENABLED).build();
		HttpEngine.Builder options = builder();
		assertSame(options, options.setConnectionMigrationOptions(invalid));
		options.setConnectionMigrationOptions(unspecified);
		options.setQuicOptions(null);
		try { options.build(); fail(); } catch (IllegalArgumentException expected) {}
		options = builder().setQuicOptions(null).setConnectionMigrationOptions(invalid);
		try { options.build(); fail(); } catch (NullPointerException expected) {}
		builder().setConnectionMigrationOptions(unspecified).build().shutdown();
	}

	public void testDnsDurationRange() {
		Duration overflow = Duration.ofSeconds(Long.MAX_VALUE);
		for (DnsOptions dns : new DnsOptions[] {
				DnsOptions.builder().setPersistHostCachePeriod(overflow).build(),
				DnsOptions.builder().setStaleDnsOptions(DnsOptions.StaleDnsOptions.builder()
						.setFreshLookupTimeout(overflow).build()).build(),
				DnsOptions.builder().setStaleDnsOptions(DnsOptions.StaleDnsOptions.builder()
						.setMaxExpiredDelay(overflow).build()).build() }) {
			HttpEngine.Builder options = builder();
			assertSame(options, options.setDnsOptions(dns));
			try { options.build(); fail(); } catch (ArithmeticException expected) {}
		}
		builder().setDnsOptions(DnsOptions.builder().setPersistHostCachePeriod(Duration.ofMillis(500))
				.build()).build().shutdown();
	}

	public void testBackendCapabilities() {
		String version = HttpEngine.getVersionString();
		assertTrue(version.startsWith("ATL-HttpURLConnection"));
		assertTrue(version.length() > "ATL-HttpURLConnection".length());
		HttpEngine.Builder options = builder();
		assertSame(options, options.setQuicOptions(QuicOptions.builder()
				.addAllowedQuicHost("example.invalid").build()));
		HttpEngine engine = options.build();
		try {
			BidirectionalStream.Callback callback = (BidirectionalStream.Callback) Proxy.newProxyInstance(
					getClass().getClassLoader(), new Class<?>[] { BidirectionalStream.Callback.class },
					(proxy, method, args) -> { throw new AssertionError(method); });
			engine.newBidirectionalStreamBuilder("https://example.invalid/", Runnable::run, callback);
			fail();
		} catch (UnsupportedOperationException expected) {
		} finally {
			engine.shutdown();
		}
	}
}
