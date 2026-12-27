# Diamond Vault

Vault is a native dashboard app. The shared apps filesystem contains
`/opt/diamond/runtime/usr/bin/diamond-vault`. Build it with `make apps -j16`.
The standard J13 boot loads Vault from an installed, versioned ARM32 apps
image. Use `make joinet-j13 WITH_APPS=1 -j16` or
`make alcatel-pixi7 WITH_APPS=1 -j16` to pair the boot image with that
apps release. Board-only builds omit the app. Private state stays on the
device, outside the read-only apps image.

Use this prototype only with test accounts and keep another sign-in method.
Losing a PIN or overwriting device data can make passkeys inaccessible.

## First use

Complete language and date selection on the J36 or touch calibration on
a tablet. Enter a local 6–12 digit PIN twice. Use the directional pad and
A on the J36. B erases a digit during setup or cancels a site request.
On tablets, tap the keypad. Open the green lock tile to return to Vault.
Swipe right from the left edge or up from the bottom to leave the status
screen. During a site request, the same gesture cancels the request.

## Passcode Lock

**Settings → Passcode Lock** defaults to **Yes**. Once you set a Vault PIN,
use it to unlock the screen or to change this setting to **No**. Disabling
the screen prompt keeps the PIN and Vault's own approval checks in place.
On a dark, locked screen, press Power once to see the clock and notification
preview. Press Power again while the screen is lit to start unlocking.
When a PIN protects the screen, the preview hides the sender and message.

Install matching dashboard and apps releases together so Vault can answer
screen unlock requests.

## USB key

Connect a data cable. On J36 and Pixi, leave USB in Standard mode to offer
Vault automatically after PIN enrollment. Other USB modes take priority.
On J13, open Vault after enrollment. Diamond automatically releases any
shared SD card or Debug connection and starts the USB key. This works
from Charge Only without an SD card. Keep the cable connected. Leaving the screen keeps
the key available for prompts. **Stop USB key** returns to Standard.
USB signing requires persistent storage on all boards.

Use a trusted browser to register a security key. Keep the dashboard
awake and in front. Check the full site ID and operation before entering
the PIN on Diamond. Then tap **Touch to approve** or press A once on the
J36. Each request needs a separate press. A website creates a passkey
at registration. The client supplies the site ID, so
decline unexpected requests even if the name looks familiar.

Vault can save more than one account at a site. When the site leaves the
account choice to you, approve the sign-in and use **Prev** or **Next**
to find the account, then tap **Use**. On J36, use left or right and A.
The newest passkey appears first. Older entries without a name appear as
**Saved account**. A short identifier distinguishes keys with the same name.

To review storage or remove one passkey, open **Manage passkeys** on the
Vault status screen and enter your PIN. Check the site, account and key
identifier. **Review** opens the confirmation screen. **Cancel** locks the
list without making changes. The list also locks after one minute.
**Delete** permanently removes the selected key from this device. Keep
another way to sign in. To revoke registration at the site, use the site's
security settings separately.

If a site rejects a passkey and the browser asks again, tap **Cancel**
on the device. Vault pauses that site's sign-in and registration prompts
for one minute. A duplicate passkey, no matching key or a full Vault also
starts the pause. Automatic retries neither reopen the keypad nor extend
the timer. Other sites can still request a sign-in. To try again sooner,
open Vault and tap **Resume** (Up on J36), then start a new request in
the browser. The new request still needs your PIN and approval.

Vault cannot tell whether a site accepted a signature or revoked a key.
Cancel leaves your saved passkeys in place. If needed, use **Manage
passkeys** to review the old entry after checking your account settings.

For a browser check, use a disposable name at [WebAuthn.io](https://webauthn.io/).
Start registration, select the USB security key and check that Vault displays
`webauthn.io`. After registration, try signing in with the same name.
[Yubico’s verification page](https://www.yubico.com/genuine/) checks for a
genuine YubiKey. Diamond Vault cannot provide Yubico factory attestation.

On J13, **USB connected. Waiting for a request** means the computer configured
the USB interface. **USB request received** and **USB key responding** show
the last transfer direction. A browser can query the key before it asks to
create a passkey. Check the browser for the result of each approval.

| Board | Storage and USB support |
| --- | --- |
| J36 Ultra | Uses the existing ext4 settings mount and the MediaTek peripheral controller. Expanded layouts with volatile preferences get a session PIN only. |
| Alcatel Pixi 7 | Uses the verified ext4 userdata/Diamond/system mount and mainline ChipIdea controller. RAM fallback gets a session PIN only. |
| Joinet J13 | Uses the private Vault directory on the verified internal ext4 `actd` mount. If the mount fails, Vault stays unavailable and preserves the existing enrollment. The [GS702C transport](../../device/joinet-j13/KERNEL_PORT.md#usb-modes-and-hardware-checks) needs physical verification. |

## Implementation and limits

J36 and Pixi use Linux's [HID gadget function](https://docs.kernel.org/usb/gadget_hid.html)
with configfs. J13 uses the board-specific `j13_fido` module. The app
handles PIN entry, consent and signing in user space. The dashboard
forwards local input events and draws the app's frames.
The [private test USB ID](https://pid.codes/1209/0004/)
must be replaced with an assigned VID and PID before distributing hardware.

- The FIDO interface implements a [CTAP2](https://fidoalliance.org/specs/fido-v2.1-ps-20210615/fido-client-to-authenticator-protocol-v2.1-ps-20210615.html)
  subset with ES256, none attestation, local user verification, discoverable
  credentials and hmac-secret over PIN/UV protocol 1. Vault stores up to
  64 credentials in total. It protects an existing discoverable passkey for
  the same site and user handle from silent replacement.
- A second optional HID feature interface implements the variable-length
  slot 2 [HMAC-SHA1 challenge](https://docs.yubico.com/yesdk/users-manual/application-otp/challenge-response.html)
  using a separate device-generated key. It requires kernel GET_REPORT
  support. The slot accepts Yubico-style padded challenges. A full-length
  challenge ending in a padding byte is ambiguous. There is no host key
  provisioning or keyboard output. Software filtering by Yubico's device
  IDs may ignore it.
- Credential records use AES-GCM with a random salt and PBKDF2-HMAC-SHA256
  at 600,000 iterations. The retry delay applies on the device. An attacker
  with an eMMC copy could guess the PIN offline or roll back saved state.
  There is no secure element, verified boot guarantee, recovery procedure,
  or FIDO certification. The signature counter is zero.

## Local checks

From the repository root, run `make test-vault`. The test target uses
Go 1.25 or later, a C compiler, pkg-config, libfido2, Chrome or Chromium,
and Python with websockets. Set CHROME to the browser executable if needed.

The simulated J13 controller checks USB descriptors, report delivery,
feature requests and stale sessions. The libfido2 test exchanges
64-byte reports with the real app over
a socket pair. Chrome exercises WebAuthn registration and sign-in with a
virtual USB authenticator on localhost. WebCrypto separately verifies a
Vault signature using browser-generated client data and rejects a modified
challenge. These checks use temporary credentials and never flash hardware.

Physical verification is still required. Use a disposable account, test
cancel and timeout, register, unplug, reboot and sign in again. Confirm
the site ID, then switch USB modes and check that Vault yields the port.
