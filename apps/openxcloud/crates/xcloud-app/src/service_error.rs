//! User-visible errors never contain untrusted response bodies, credentials or IDs.
pub fn message(raw: &str) -> &'static str {
    let text = raw.to_ascii_lowercase();
    let has = |terms: &[&str]| terms.iter().any(|term| text.contains(term));
    if has(&["usernotentitled", "user not entitled", "not entitled", "entitlement", "subscription", "notentitled"]) {
        "Your account does not currently have access to this game through cloud gaming. Check your Game Pass plan, eligible game ownership, or available cloud play time."
    } else if has(&["http 401", "status 401", "unauthorized", "invalid_grant", "token expired", "token refresh", "authentication required"]) {
        "Your sign-in has expired or could not be verified. Sign in again with your Microsoft account."
    } else if has(&["region", "unsupported country", "market not supported"]) {
        "Cloud gaming or this title may not be available in your current region. Check Xbox's supported regions."
    } else if has(&["http 403", "status 403", "forbidden", "access denied"]) {
        "Xbox refused this request. Check your account access, family settings, and regional availability."
    } else if has(&["http 429", "status 429", "too many requests", "rate limit"]) {
        "Xbox is receiving too many requests. Wait briefly and try again."
    } else if has(&["unexpected game catalog", "catalog response", "metadata", "catalog hydration"]) {
        "Game details could not be loaded. Refresh your library to try again."
    } else if has(&["http 404", "status 404", "not found"]) {
        "The requested game or service is no longer available at this address. Refresh the library and try again."
    } else if has(&["http 5", "status 5", "service unavailable", "bad gateway"]) {
        "Xbox services are temporarily unavailable. Try again in a few minutes."
    } else if has(&["offline", "network", "timeout", "timed out", "connection", "dns", "tls", "certificate"]) {
        "Could not connect to Xbox. Check your internet connection and your device's date and time, then retry."
    } else if has(&["queue", "capacity", "server full"]) {
        "Cloud gaming servers are busy. Try again when capacity is available."
    } else {
        "Xbox could not complete this request. Try again, or sign in again if the problem persists."
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn entitlement_and_secrets() {
        let result = message(r#"HTTP 403: {"code":"UserNotEntitled","token":"sensitive"}"#);
        assert!(result.contains("Game Pass"));
        assert!(!result.contains("sensitive"));
        assert!(message("HTTP 401: expired").contains("Sign in again"));
        assert!(message("HTTP 429").contains("too many"));
        assert!(message("offline").contains("internet connection"));
    }
}
