// SPDX-License-Identifier: GPL-3.0-only
package com.android.internal.telephony;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.SystemClock;
import android.provider.Telephony;
import android.telephony.SmsManager;
import android.telephony.SubscriptionManager;
import android.text.TextUtils;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Objects;
import java.util.concurrent.TimeUnit;

/** AOSP AppSmsManager and PackageBasedTokenUtil for ATL's single application and modem. */
final class AppSmsManager {
	private static final long TIMEOUT_MILLIS = TimeUnit.MINUTES.toMillis(5);
	private Request request;

	private static final class Request {
		final String token;
		final PendingIntent callback;
		final int subId;
		final String[] prefixes;
		final long expires;

		Request(String token, PendingIntent callback, int subId, String prefixes, boolean packageBased) {
			this.token = token;
			this.callback = callback;
			this.subId = subId;
			this.prefixes = TextUtils.isEmpty(prefixes) ? null : prefixes.split(",");
			expires = packageBased ? SystemClock.elapsedRealtime() + TIMEOUT_MILLIS : Long.MAX_VALUE;
		}

		boolean matches(int incomingSubId, String body) {
			if (SubscriptionManager.isUsableSubIdValue(subId) && subId != incomingSubId)
				return false;
			if (body == null || !body.contains(token)) return false;
			if (prefixes == null) return true;
			for (String prefix : prefixes) {
				if (body.startsWith(prefix)) return true;
			}
			return false;
		}
	}

	String register(Context app, int subId, String pkg, PendingIntent callback, String prefixes,
			boolean packageBased) {
		Objects.requireNonNull(callback, "PendingIntent");
		if (TextUtils.isEmpty(pkg)) throw new IllegalArgumentException("Missing package name");
		if (!pkg.equals(app.getPackageName()) || !pkg.equals(callback.getCreatorPackage()))
			throw new SecurityException("SMS request must belong to the calling package");
		String token;
		if (packageBased) {
			token = packageToken(app.getPackageManager(), pkg);
			if (token == null) return null;
		} else {
			byte[] nonce = new byte[8];
			new SecureRandom().nextBytes(nonce);
			token = Base64.encodeToString(nonce, Base64.NO_WRAP | Base64.NO_PADDING | Base64.URL_SAFE);
		}
		synchronized (this) {
			request = new Request(token, callback, subId, prefixes, packageBased);
		}
		return token;
	}

	// ModemManager supplies the reassembled text used to build the delivery PDUs.
	boolean handleIncomingSms(Context app, Intent delivery, String body, long now) {
		if (!Telephony.Sms.Intents.SMS_DELIVER_ACTION.equals(delivery.getAction())) return false;
		Request current;
		boolean expired;
		synchronized (this) {
			current = request;
			if (current == null) return false;
			expired = now >= current.expires;
			if (!expired && !current.matches(delivery.getIntExtra(SubscriptionManager.EXTRA_SUBSCRIPTION_INDEX,
					SubscriptionManager.INVALID_SUBSCRIPTION_ID), body)) return false;
			// Claim once before invoking app code, which may register the next request.
			request = null;
		}
		Intent result = new Intent();
		if (expired) {
			result.putExtra(SmsManager.EXTRA_STATUS, SmsManager.RESULT_STATUS_TIMEOUT);
		} else {
			result.putExtras(delivery);
			result.putExtra(SmsManager.EXTRA_STATUS, SmsManager.RESULT_STATUS_SUCCESS);
			result.putExtra(SmsManager.EXTRA_SMS_MESSAGE, body);
			result.putExtra(SmsManager.EXTRA_SIM_SUBSCRIPTION_ID, current.subId);
		}
		try {
			current.callback.send(app, 0, result);
			return !expired;
		} catch (PendingIntent.CanceledException canceled) {
			return false;
		}
	}

	private static String packageToken(PackageManager packages, String pkg) {
		PackageInfo info;
		try {
			info = packages.getPackageInfo(pkg, PackageManager.GET_SIGNATURES);
		} catch (PackageManager.NameNotFoundException missing) {
			return null;
		}
		String token = tokenFor(info);
		if (token == null) return null;
		for (PackageInfo other : packages.getInstalledPackages(PackageManager.GET_SIGNATURES)) {
			if (!pkg.equals(other.packageName) && token.equals(tokenFor(other))) return null;
		}
		return token;
	}

	private static String tokenFor(PackageInfo info) {
		if (info.signatures == null || info.signatures.length == 0) return null;
		try {
			MessageDigest digest = MessageDigest.getInstance("SHA-256");
			digest.update(info.packageName.getBytes(StandardCharsets.UTF_8));
			digest.update((byte) ' ');
			for (Signature signature : info.signatures)
				digest.update(signature.toCharsString().getBytes(StandardCharsets.UTF_8));
			return Base64.encodeToString(Arrays.copyOf(digest.digest(), 9),
					Base64.NO_PADDING | Base64.NO_WRAP).substring(0, 11);
		} catch (NoSuchAlgorithmException unavailable) {
			return null;
		}
	}
}
