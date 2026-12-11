# Diamond

Diamond is a lightweight Linux OS for handhelds and tablets, with one dashboard for controllers and touchscreens.

| Dashboard with controller controls | Settings with touch controls |
| :---: | :---: |
| ![Diamond home carousel with Games selected](docs/images/dashboard-controller.png) | ![Diamond touch settings with large two-column controls](docs/images/settings-touch.png) |

*Previews rendered by the Diamond dashboard.* [See all ten 3D carousel models](docs/images/dashboard-mesh-collection.webp).

## Devices

| Device | Build target | Status |
| --- | --- | --- |
| J36 Ultra (MT6592) | `j36-ultra` | Diamond firmware |
| Alcatel OneTouch Pixi 7 / 9006W (MSM8916) | `alcatel-pixi7` | Diamond firmware for this exact model |
| Joinet J13 | `joinet-j13` | [Diagnostics only](device/joinet-j13/KERNEL_PORT.md). No firmware flashing. |

## Build

[![Nightly firmware build](https://github.com/Cybertwip/Diamond/actions/workflows/nightly-firmware.yml/badge.svg?branch=master)](https://github.com/Cybertwip/Diamond/actions/workflows/nightly-firmware.yml)

[GitHub Actions](docs/nightly-firmware.md) builds both boards daily. Run the workflow on demand for downloadable firmware ZIPs; they expire after one day. Scheduled runs do not retain firmware ZIPs.

From the repository root, build the host tools and choose your board:

```sh
make tools
make j36-ultra      # J36 Ultra
# or
make alcatel-pixi7  # Pixi 7 / 9006W
```

The default ARM32 packages are in `build/package/arm/<board>/`.
Firmware builds skip test suites and test-only binaries. Run `make test-build-pipeline` separately for build and packaging tests.
The ARM32 Android runtime uses [vendored app sources](apps/VENDORED-ANDROID.md), with no Git fetches or submodules for app dependencies.

**Installing Diamond?** Read the [build and flash guide](docs/build-and-flash.md) first. Back up your data and confirm the exact board before writing firmware.

- [Deploy and debug apps](device/common/APP-DEPLOYMENT.md)
- [Signed component updates](device/common/COMPONENT-OTA.md)
- [License notices](LICENSES.md)
