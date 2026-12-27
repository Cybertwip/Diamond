# Diamond Stream

Preview a J36 Ultra on your computer and send the same picture to a TV. The computer drives the HDMI output. Plug the HDMI cable or USB-C video adapter into the computer and choose **Extend desktop** in its display settings.

1. Open **Diamond Stream** on macOS, `diamond-stream.exe` on Windows or `./diamond-stream` on Linux.
2. Connect the J36 OTG port to the computer using a USB data cable. Choose **PC Mode → USB Debug** on the J36. Select the USB handheld in the app, then **Start stream**. For a new computer, match the key and approve **Diamond Stream** on the J36. The app shares the host key with `diamond-debug`.
3. After pairing, join the same private IPv4 LAN and stop the USB stream. Stream prefers a discovered **Wi-Fi** handheld when this computer has a USB Debug key. Check the address before starting. A source you select stays selected across scans while available. You can unplug USB. Allow local network access when prompted. Use **Enter IP** if your network blocks discovery broadcasts. Discovery uses UDP 47785 and video uses TCP 47785 with TLS 1.3. Both devices must be able to reach each other. Only paired hosts can request frames. Use a trusted network because discovery names and IP addresses do not authenticate the handheld.
4. Choose **24 FPS**, **30 FPS** or **60 FPS** before or during playback. The default is 30. The footer measures new preview frames per second. It can fall to zero on a still image.
5. Under **Display output**, select the TV and **Send to display**. With one display, its name appears without a menu. Press **Esc** to exit full screen and return to the controls.

Video is 640 × 480 at 4:3. The source and connection may limit the measured frame rate. Older J36 Wi-Fi receivers limit playback to 30 FPS. The updated receiver ships in the apps OTA. Wi-Fi streaming leaves USB Debug free for diagnostics, deployment or OTA. Only one viewer can stream at a time. If you choose USB for video, stop that stream before using the port for anything else. A device restart ends the stream. Removing a computer from the handheld's paired list ends its stream.

## Audio and controls

Stereo playback starts automatically on your computer's default audio output. Choose the TV as the system audio output before starting the stream to hear it over HDMI. The speaker button mutes the viewer independently of the J36. Stream reads the handheld's playback audio and leaves its speakers and headphone settings alone. It never opens a microphone. Older receivers continue to provide video with unsupported controls disabled.

**Gamepad** and **Keyboard** start enabled. Open **Controls** to change either setting. Press a button or move either stick to check the highlighted keys locally. Close the panel with **Done** and keep the preview or full-screen window focused. The first compatible gamepad and keyboard share one controller on the J36. Input stops when you open the controls panel, switch away from the viewer, or stop streaming.

Update the viewer and J36 dashboard for low-latency USB input. For Wi-Fi, update the shared apps too. Stream automatically sends controller changes independently of the 24/30/60 FPS setting, even while a picture is in transit. Older receivers that support controls still receive them with each video request.

Wired controller detection starts automatically. Stream can initialize supported PDP, Microsoft Xbox One/Series, PowerA and Virtua J36 GIP gamepads over USB. Allow a few seconds for the name to appear. The Xbox button maps to Menu, View to Select and the controller's Menu button to Start. Both sticks are analog. The J36 treats L2 and R2 as buttons at one-quarter travel. Controllers already claimed by an OS driver use the OS gamepad path, as do supported HID controllers. Stream never detaches a driver.

The J36 combines Stream and its built-in controls on player one, even if the game was open before Stream connected. A button stays down until both sources release it. Each stick axis uses the stronger deflection. The app runner keeps Menu for app management. The launcher and Android pointer still use the left stick and A to select or click.

On Linux, allow access to the gamepad event node for system controllers or to the USB device for unclaimed GIP controllers. Sound uses the ALSA runtime. Desktop builds include libusb through Cargo's vendored `rusb` feature, so the Stream viewer does not require a separate libusb installation.

| Keyboard | J36 |
|---|---|
| W A S D | Left stick |
| Arrow keys | Right stick |
| T F G H | D-pad |
| J K U I | A B X Y |
| Q E | L1 R1 |
| 1 3 | L2 R2 |
| Z X | L3 R3 |
| Enter, Backspace, Tab | Start, Select, Menu |
| Esc | Leave full screen on the computer |

For the Android viewer, see the [Android setup and build instructions](android/README.md). Build its APK with `make stream -j16 PLATFORM=android`. Android Wi-Fi needs the updated receiver.

## Firmware and build

Wi-Fi requires both the J36 dashboard with the pull-mode capture helper and the apps runtime with the streaming service. From a configured Diamond checkout, run `make -j16 j36-ultra WITH_APPS=1`, then `./flash j36-ultra --ota dashboard`. Wait for Home after the restart, then run `./flash j36-ultra --ota`. If you choose **Restart Later**, restart before staging the next update. Keep power and update media attached. USB alone requires the dashboard's DVF1 support.

Run `make stream -j16` to produce `build/package/stream/<platform>/`. On macOS the default builds all three platforms. Install Xcode command line tools, Rust, the Linux x86-64 GNU cross compiler and x86-64 MinGW-w64 including windres. Add the Rust standard libraries with `rustup target add aarch64-apple-darwin x86_64-apple-darwin x86_64-unknown-linux-gnu x86_64-pc-windows-gnu`. The macOS app is universal when both Apple targets are installed. The local signature is ad hoc.

For a single platform use `make stream -j16 PLATFORM=macos`, `PLATFORM=linux` or `PLATFORM=windows`. Linux builds the native version and also Windows if MinGW is present. Windows builds natively with the Visual Studio build tools and Windows SDK. A Mac is required to package the macOS application.

Run `make test-stream -j16` for the host tests. Linux and macOS use a C compiler, Go and Python 3. The tests exercise Wi-Fi playback alongside debug, deployment and OTA traffic on a virtual USB port. The Linux USB fixture also uses OpenSSH and `libsodium.so.23`.

On Linux, allow access to the USB serial device and use a graphical session with a Vulkan or OpenGL driver. For optional desktop integration, install the executable on PATH, the desktop entry under `~/.local/share/applications/` and the supplied icons under `~/.local/share/icons/`.
