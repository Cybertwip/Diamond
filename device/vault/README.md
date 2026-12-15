# Diamond Vault

The board boot ramdisk contains the service at
`/opt/diamond/bin/diamond-vault`. It runs independently of shared apps.
Use this prototype only with test accounts and keep another sign-in method.
Losing a PIN or overwriting device data can make passkeys inaccessible.

## First use

Complete language and date selection on the J36 or touch calibration on
a tablet. Enter a local 6–12 digit PIN twice. Use the directional pad and
A on the J36. B erases a digit during setup or cancels a site request.
On tablets, tap the keypad.

Connect a data cable and leave USB in Standard mode. On supported
installations the USB supervisor offers Vault after PIN enrollment.
Selecting storage, debug, charging or gamepad mode takes priority.

Use a trusted browser to register a security key. Keep the dashboard
awake and in front. Check the full site ID and operation before entering
the PIN on Diamond. A website creates a passkey at registration. Each
signature needs fresh approval. The client supplies the site ID, so
decline unexpected requests even if the name looks familiar.

| Board | Storage and USB support |
| --- | --- |
| J36 Ultra | Uses the existing ext4 settings mount and the MediaTek peripheral controller. Expanded layouts with volatile preferences get a session PIN only. |
| Alcatel Pixi 7 | Uses the verified ext4 userdata/Diamond/system mount and mainline ChipIdea controller. RAM fallback gets a session PIN only. |
| Joinet J13 | Saves the local PIN record in the private Vault directory on the verified ext4 actd mount. Uses session storage if that mount fails. The stock 3.4 USB gadget lacks a HID endpoint, so USB passkeys remain disabled. |

## Implementation and limits

The kernel component is Linux's [HID gadget function](https://docs.kernel.org/usb/gadget_hid.html).
The service creates a dedicated configfs gadget under the existing board
USB owner's control. It handles PIN entry over private pipes to the
dashboard and performs signing in user space. There is no separate custom
kernel module. The [private test USB ID](https://pid.codes/1209/0004/)
must be replaced with an assigned VID and PID before distributing hardware.

- The FIDO interface implements a [CTAP2](https://fidoalliance.org/specs/fido-v2.1-ps-20210615/fido-client-to-authenticator-protocol-v2.1-ps-20210615.html)
  subset with ES256, none attestation, local user verification, discoverable
  credentials and hmac-secret over PIN/UV protocol 1. The current limit
  is 64 credentials and one discoverable account per site.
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

The libfido2 test exchanges 64-byte reports with the real service over
a socket pair. Chrome exercises WebAuthn registration and sign-in with a
virtual USB authenticator on localhost. WebCrypto separately verifies a
Vault signature using browser-generated client data and rejects a modified
challenge. These checks use temporary credentials and never flash hardware.

Physical verification is still required. Use a disposable account, test
cancel and timeout, register, unplug, reboot and sign in again. Confirm
the site ID, then switch USB modes and check that Vault yields the port.
