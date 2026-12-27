# Diamond

Diamond is a lightweight Linux OS for handhelds and tablets, with one dashboard for controllers and touchscreens.

| Diamond Home | Virtua |
| :---: | :---: |
| ![Diamond Home cycling through the eleven tiles available on a device with a modem](docs/images/dashboard-carousel.webp) | ![The blue selection moves across Android, Windows and Linux cards in Virtua](docs/images/virtua-launcher.webp) |

[Watch the 720p Home and Virtua tour (MP4)](docs/images/dashboard-carousel.mp4) · [Using the launcher](device/common/APP-MANAGEMENT.md) · [Stream to a computer or TV](tools/stream/README.md)

Open **Virtua** to find Android apps, Windows programs and Linux games together. Installed programs and Power Engine deployments appear automatically. Select the Aurora Store icon at the bottom and press **A** to open the store or **Y** for settings. Press **X**, move an app and press **X** again to save its position.

*The previews use the dashboard and Virtua renderers with simulated status indicators and sample installations. The ReganX card illustrates a deployment with a game name and no icon.*

<details>
<summary>Explore the Home tiles and touch controls</summary>

| Virtua | NeoGeo |
| :---: | :---: |
| ![Virtua controller](docs/images/dashboard-loops/virtua.webp) | ![NeoGeo logo](docs/images/dashboard-loops/neogeo.webp) |
| **Media** | **Books** |
| ![Media headset](docs/images/dashboard-loops/media.webp) | ![Leather-bound book](docs/images/dashboard-loops/books.webp) |
| **Vault** | **Storage** |
| ![Vault model](docs/images/dashboard-loops/vault.webp) | ![Storage USB drive](docs/images/dashboard-loops/storage.webp) |
| **Settings** | **Xbox** |
| ![Settings dial](docs/images/dashboard-loops/settings.webp) | ![Xbox sphere](docs/images/dashboard-loops/xbox.webp) |
| **Alice** | **Phone** |
| ![Alice envelope and seal](docs/images/dashboard-loops/alice.webp) | ![Diamond phone](docs/images/dashboard-loops/phone.webp) |
| **Camera** | **Touch settings** |
| ![Camera model](docs/images/dashboard-loops/camera.webp) | ![Two-column Settings controls on a tablet](docs/images/settings-touch.png) |

</details>

## Devices

| Device | Build target | Status |
| --- | --- | --- |
| J36 Ultra (MT6592) | `j36-ultra` | Diamond firmware |
| Alcatel OneTouch Pixi 7 / 9006W (MSM8916) | `alcatel-pixi7` | [EDL cable and switch diagram](docs/build-and-flash.md#pixi-7-edl-cable) |
| Joinet J13 | `joinet-j13` | [Stock recovery and ADFU buttons](docs/build-and-flash.md#joinet-j13). Experimental ARMv7 build. |

[Diamond Emulator](docs/emulator.md) boots the ARM32 and ARM64 dashboards in QEMU.
It also includes Galaxy A06, A15 and A55 diagnostic profiles and a native
[Vizio M260VA / M260VA-MX prototype](docs/emulator.md#vizio-m260va-and-m260va-mx).
Its signed ARM926 Linux RAM diagnostic requires a running Diamond loader.
Stock Vizio firmware cannot install it.

## Compatibility

Diamond uses Wine and Box86 to run supported 32-bit Windows apps.

## Funding

Diamond receives funding from Microsoft.

## Build

Finished releases go in `build/package/`. Build files, logs, caches and reports go in `build/stage/`. Each release works independently of staging. See the [output layout](docs/build-and-flash.md#build-outputs).

[![Firmware and host tools](https://github.com/Cybertwip/Diamond/actions/workflows/nightly-firmware.yml/badge.svg?branch=master)](https://github.com/Cybertwip/Diamond/actions/workflows/nightly-firmware.yml)

[GitHub Actions](docs/nightly-firmware.md) publishes four board packages, shared ARM32 and ARM64 apps images and tools for macOS, Windows and Linux. Each run keeps its artifacts for one day.

Use `make arduino` for the [RAM64 C/C++ library for Arduino AVR](RAM64/arduino/RAM64/README.md). Use `make test-arduino` to check both example sketches on Uno and Mega toolchains.

Use `make mega` for the [Arduino Mega simulator and serial panel](RAM64/mega/README.md). The [handover](RAM64/HANDOVER.md) covers build targets, package locations and verification.

Run `make dram` for both [J36 memory worker images](RAM64/dram/README.md) in `build/package/ram64/j36-ultra/`. Run `make hyper` for the [Hyper64 launcher](RAM64/HyperLauncher/README.md) in `build/package/hyperram/`. These targets run offline and do not flash hardware.

Run `make platform` to build and verify the [RAM64 platform apps](RAM64/README.md#build-the-apps) in `build/package/ram64/apps/`.

Download the finished packages from [RAM64 apps in GitHub Actions](RAM64/README.md#github-actions-artifacts).
Diamond's [Linux Hyper64 driver](device/common/hyperram/README.md) provides a 16× logical memory window. Device Info lists Hyper RAM first and physical RAM separately.
Use `make platform PLATFORM="android windows"` for just the APK and Windows executables.

Run `make tools` for the current host or select `PLATFORM=macos`, `PLATFORM=windows` or `PLATFORM=linux`. See [host prerequisites](docs/build-and-flash.md#host-tools) for cross builds.

```sh
make tools
make j36-ultra -j16      # J36 Ultra
# or
make alcatel-pixi7 -j16  # Pixi 7 / 9006W
# or
make joinet-j13 -j16  # Joinet J13 / ARM32
```

Board targets build firmware in `build/package/arm/<board>/` independently of the apps image.
Run `make apps -j16` to build `build/package/arm/apps.img` independently of firmware.
Use `make apps ARCHITECTURE=64 -j16` for ARM64.
The standard J13 boot loads an installed, versioned ARM32 apps image.
To build and pin a matching pair, use `make joinet-j13 WITH_APPS=1 -j16`.
The Pixi requires `make alcatel-pixi7 WITH_APPS=1 -j16` to mount apps.
[Diamond Vault](apps/vault/README.md) ships in the shared apps image. Open the
lock tile on the dashboard for local PIN setup and USB key controls.
See [Diamond updates](docs/updates.md) for signed SD, USB and Wi-Fi updates and the monthly release process.
For the [experimental Pixi 7 ARM64 profile](docs/build-and-flash.md#experimental-pixi-7-arm64-build),
use `make alcatel-pixi7 ARCHITECTURE=64 -j12`. Bootloader support is unverified.
Firmware builds skip test suites and test-only binaries. Run `make test-build-pipeline` separately for build and packaging tests.
The ARM32 Android runtime uses [vendored app sources](apps/VENDORED-ANDROID.md), with no Git fetches or submodules for app dependencies.

**Installing Diamond?** Read the [build and flash guide](docs/build-and-flash.md) first. Back up your data and confirm the exact board before writing firmware. Preview a [full install](docs/build-and-flash.md#full-install) with `./flash <board> --dry-run`. Run `./flash <board>` for a prompted install of all supported components.

- [Deploy and debug apps](device/common/APP-DEPLOYMENT.md)
- [Legacy host-side component updates](device/common/COMPONENT-OTA.md)
- [License notices](LICENSES.md)
