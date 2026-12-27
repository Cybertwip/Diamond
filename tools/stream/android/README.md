# Diamond Stream for Android

Install `diamond-stream.apk` on an Android 13 or newer device with USB host support. The phone or tablet has its own pairing key in Android Keystore. Android versions or devices lacking Ed25519 key support cannot pair.

1. Put the J36 Ultra in **PC Mode → USB Debug**. Connect its OTG port to the Android device using a data cable and a host adapter if needed. Open **Diamond Stream**, choose the handheld and tap **Start stream**. Allow USB access. Match the fingerprint on both screens and approve the phone on the J36.
2. For Wi-Fi, install the current shared apps OTA on the J36 first. Older servers use a TLS certificate incompatible with Android. Pair over USB, then stop streaming. Join the same trusted private IPv4 LAN. Tap **Refresh** and select the J36 address or tap **Enter IP**. UDP and TCP port 47785 must be reachable. The device advertises a temporary certificate. The host authenticates using a signature bound to each TLS session.
3. Choose **24 FPS**, **30 FPS** or **60 FPS** before or during playback. The footer measures new frames received. A still image needs no new frames. Audio stays on the J36.
4. With one display, tap **Full screen** and tap again or use Back to return. With an external display connected in extended mode, select it under **Display output** and tap **Send to display**. Android must expose a separate presentation display. Mirroring alone uses the phone's screen.

Leaving the app stops the stream and closes external output. Stop before using the USB Debug connection for another task.
