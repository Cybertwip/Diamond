# Diamond Stream for Android

Install `diamond-stream.apk` on an Android 13 or newer device with USB host support. The phone or tablet has its own pairing key in Android Keystore. Android versions or devices lacking Ed25519 key support cannot pair.

1. Put the J36 Ultra in **PC Mode → USB Debug**. Connect its OTG port to the Android device using a data cable and a host adapter if needed. Open **Diamond Stream**, choose the handheld and tap **Start stream**. Allow USB access. Match the fingerprint on both screens and approve the phone on the J36.
2. For Wi-Fi, install the current shared apps OTA on the J36 first. Older servers use a TLS certificate incompatible with Android. Pair over USB, then stop streaming. Join the same trusted private IPv4 LAN. Tap **Refresh**. With a pairing key, Stream prefers Wi-Fi when it discovers a J36, even with USB connected. Check the address or tap **Enter IP**. A manual choice stays selected across scans while available. UDP and TCP port 47785 must be reachable. The device advertises a temporary certificate. The host authenticates using a signature bound to each TLS session.
3. Choose **24 FPS**, **30 FPS** or **60 FPS** before or during playback. The footer measures new frames received. A still image needs no new frames.
4. With one display, tap **Full screen** and tap again or use Back to return. With an external display connected in extended mode, select it under **Display output** and tap **Send to display**. Android must expose a separate presentation display. Mirroring alone uses the phone's screen.

Wi-Fi streaming leaves the J36 USB port available for computer debugging, deployment or OTA. A restart ends the stream. If you choose USB for video, stop streaming before reusing the port. Leaving the app stops streaming and closes external output.

## Audio

Sound starts automatically on supported J36 firmware. Tap the speaker beside **Preview** to mute or unmute Android playback. Stream remembers this choice. Use the phone's media volume controls and Android's audio output selection for headphones, speakers or a connected display.

Update the dashboard and shared apps for audio on USB and Wi-Fi. Older senders can still stream video with the speaker control disabled.

## Gamepad and keyboard

**GIP / HID gamepads** and **External keyboard** start enabled. Tap the gamepad icon beside the title to change either setting, then tap **Done**. Android handles Bluetooth and USB HID controllers and gamepads supported by its system drivers.

If Android has no gamepad driver for a supported wired Xbox One, Xbox Series, PDP, PowerA or Virtua J36 GIP controller, Stream can read it directly using USB Host. Approve the separate controller USB prompt while streaming. Toggle gamepads off and on to retry a denied request. Stream leaves controllers claimed by system drivers alone.

Use a USB host hub to connect both a wired controller and the J36 over USB, or stream over Wi-Fi and connect the controller directly to the phone. Guide sends Menu, View sends Select and the Xbox Menu button sends Start.

On the updated J36, Stream shares player one with the built-in controller, including in games that were already running when Stream connected. Use the left stick and A for pointer navigation.

Update the viewer and J36 dashboard to send input independently of video over USB. Wi-Fi also needs the current shared apps. Stream automatically uses the older per-frame input mode if the receiver requires it.

Only a focused, live viewer sends input. Opening the controls, leaving the app or disconnecting a controller releases its inputs. Older J36 firmware can continue receiving video without input. Install the current dashboard and apps OTA for controls on both links.

| J36 control | External keyboard |
| --- | --- |
| Left stick | W A S D |
| Right stick | Arrow keys |
| D-pad | T F G H |
| A, B, X, Y | J, K, U, I |
| L, R, L2, R2 | Q, E, 1, 3 |
| L3, R3 | Z, X |
| Start, Select, Menu | Enter, Backspace, Tab |
| Exit full screen | Esc |

## Build from source

Install JDK 17 or newer, Android SDK Platform 36 and Android SDK Build-Tools 36. Set `ANDROID_HOME` if the SDK is outside its default location.

- Run `make stream -j16 PLATFORM=android` from the Diamond checkout to build and verify `build/package/stream/android/diamond-stream.apk`. The app uses Android platform APIs and needs no Gradle downloads.
- Run `make test-stream -j16 PLATFORM=android` for host tests and a verification build. On macOS and Linux these tests also exercise the J36 encoder with a C compiler.

By default the APK uses a local test signing key in `build/stage/stream/android/`. Deleting that key prevents future APKs from updating an installed copy in place. For a distributable build, set `DIAMOND_STREAM_KEYSTORE`, `DIAMOND_STREAM_KEY_ALIAS` and `DIAMOND_STREAM_KS_PASS`. Set `DIAMOND_STREAM_KEY_PASS` if the private key uses a separate password. Keep the same signing identity for upgrades.
