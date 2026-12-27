# Diamond Stream

Preview a J36 Ultra on your computer and send the same picture to a TV. The computer drives the HDMI output. Plug the HDMI cable or USB-C video adapter into the computer and choose **Extend desktop** in its display settings.

1. Open **Diamond Stream** on macOS, `diamond-stream.exe` on Windows or `./diamond-stream` on Linux.
2. Connect the J36 OTG port to the computer using a USB data cable. Choose **PC Mode → USB Debug** on the J36. Select the USB handheld in the app, then **Start stream**. For a new computer, match the key and approve **Diamond Stream** on the J36. The app shares the host key with `diamond-debug`.
3. For wireless viewing, pair once over USB and connect both devices to the same private IPv4 LAN. Stop the USB stream, select the **Wi-Fi** entry with the handheld's address and start again. You can unplug USB. Allow local network access when prompted. Use **Enter IP** if your network blocks discovery broadcasts. Discovery uses UDP 47785 and video uses TCP 47785 with TLS 1.3. Both devices must be able to reach each other. Only paired hosts can request frames. Use a trusted network because discovery names and IP addresses do not authenticate the handheld.
4. Choose **24 FPS**, **30 FPS** or **60 FPS** before or during playback. The default is 30. The footer measures new preview frames per second. It can fall to zero on a still image.
5. Under **Display output**, select the TV and **Send to display**. With one display, its name appears without a menu. Press **Esc** to exit full screen and return to the controls.

Video is 640 × 480 at 4:3. The source and connection may limit the measured frame rate. Older J36 Wi-Fi receivers limit playback to 30 FPS. The updated receiver ships in the apps OTA. Audio stays on the J36. Stop the USB stream before running other USB Debug or flash commands. Removing a computer from the handheld's paired list ends its stream.

For the Android viewer, see the [Android setup and build instructions](android/README.md). Build its APK with `make stream -j16 PLATFORM=android`. Android Wi-Fi needs the updated receiver.

## Firmware and build

Wi-Fi requires both the J36 dashboard with the pull-mode capture helper and the apps runtime with the streaming service. From a configured Diamond checkout, run `make -j16 j36-ultra WITH_APPS=1`, then `./flash j36-ultra --ota dashboard`. Wait for Home after the restart, then run `./flash j36-ultra --ota`. The new dashboard restarts automatically after staging. Older dashboards may prompt for **Restart now**. Keep power and update media attached. USB alone requires the dashboard's DVF1 support.

Run `make stream -j16` to produce `build/package/stream/<platform>/`. On macOS the default builds all three platforms. Install Xcode command line tools, Rust, the Linux x86-64 GNU cross compiler and x86-64 MinGW-w64 including windres. Add the Rust standard libraries with `rustup target add aarch64-apple-darwin x86_64-apple-darwin x86_64-unknown-linux-gnu x86_64-pc-windows-gnu`. The macOS app is universal when both Apple targets are installed. The local signature is ad hoc.

For a single platform use `make stream -j16 PLATFORM=macos`, `PLATFORM=linux` or `PLATFORM=windows`. Linux builds the native version and also Windows if MinGW is present. Windows builds natively with the Visual Studio build tools and Windows SDK. A Mac is required to package the macOS application.

Run `make test-stream -j16` for the host tests. Linux and macOS use a C compiler and Go for the encoder and local network integration tests. The Linux USB fixture also uses OpenSSH and `libsodium.so.23`.

On Linux, allow access to the USB serial device and use a graphical session with a Vulkan or OpenGL driver. For optional desktop integration, install the executable on PATH, the desktop entry under `~/.local/share/applications/` and the supplied icons under `~/.local/share/icons/`.
