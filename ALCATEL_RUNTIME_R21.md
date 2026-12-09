# Alcatel r21 runtime and hardware integration

The source build produces one matching `boot.img`/`mixos-apps.img` pair for the
9006W/MSM8916. The working r20 panel, USB console, eMMC, persistent boot log and
Goodix input paths are retained. J36 supplies the common build orchestration,
apps-image builder, shared dashboard assets and Xbox source integration;
Alcatel retains its own kernel, device tree, display and power controls.

## Applications and touch

| Entry | Executed implementation | Data and input |
| --- | --- | --- |
| Browser | Authenticated Debian ARMhf Firefox ESR | Touch pointer and on-screen keyboard; profile and Downloads use the prepared app/media data directories. |
| Xbox | Source-built openxcloud with the existing J36 portable rendering/media patches and Alcatel viewport/device-code integration | Real Microsoft device-code sign-in; touchscreen virtual gamepad and controller events. Complete sign-in on another device. |
| Media | ARMhf FFplay/FFmpeg | Select local media; touch input and ALSA output when the modem/DSP sound card is available. |
| Games | Native ARMhf executable launcher | Select user-provided Linux ARMhf games from Device storage; Android APKs and ROM libraries are not provided. |
| Phone | Native Python/Tk UI and restricted system-service broker | Actual ModemManager SIM, operator, signal, call, SMS and PIN operations. |
| Wi-Fi | Native Python/Tk UI and restricted system-service broker | Actual wpa_supplicant scan/connect/disconnect/forget operations, DHCP address/routes and DNS. |

The framebuffer dashboard remains the display and evdev owner. External apps
run in a private Xvfb display; the dashboard composites its XWD framebuffer
below the title bar and forwards input through XTest. Back terminates the
owned foreground app and returns to Diamond. Native Phone/Wi-Fi interfaces run
as UID1000; browser, media and game programs run as UID65534. They do not receive
the broker's privileged device-control access.

Swipe navigation has tap/drag separation. Touch maps use the actual Goodix axis
ranges and the same 90/270-degree transform as rendering. The captured MPU6050
axis matrix is applied with stability filtering; the physical rotation polarity
still needs a tablet check. The interface does not rotate into portrait.

Phone Back leaves a carrier call in progress; only Hang up ends it. A live-call
title-bar indicator returns to the Phone app. No call or SMS is sent merely by
opening the app. Calls/SMS/PIN commands require the matching actual modem
objects and capability; absent or ambiguous devices produce an error.

## Network and firmware startup

The service manager starts actual owned child processes, records their state,
and stops them by their retained process handles/groups. It does not discover
arbitrary PIDs from files. Its root-only control socket accepts only `stop`.

The firmware loader checks the live GPT prefix and captured partition geometry
before using this tablet's modem and persist partitions. Those sources are
mounted read-only; firmware is exposed through a bounded allowlist. WCNSS uses
same-device calibration. An absent or incompatible calibration file is reported
instead of silently using the imported Android tree's donor NV file.

Cellular startup creates private, bounded copies of modemst1/modemst2/fsg/fsc
for rmtfs, preserving any existing valid private copy. It never writes those
original radio partitions. QRTR registration is observed before starting the
modem remote processor, then ModemManager probes the services actually exposed
by the firmware. WCNSS, SCM/PAS modem startup, SIM access and carrier operations
remain physical validation work.

Wi-Fi credentials are stored root-private and WPA passphrases are converted to
the corresponding PSK. DHCP updates one shared resolver file in place, so app
namespaces see new DNS configuration after connection. Chrony synchronizes the
clock once a network is available. The upstream MSM8916 PRNG binding is not
misrepresented as a credited hardware TRNG; jitterentropy-rngd feeds genuine
timing entropy before services require random identifiers and TLS.

## Audio and battery

The source kernel contains the captured internal MSM8916/PM8916 codec wiring,
QDSP6 transport and ALSA PCM support. The media route selects the corresponding
speaker/headphone mixer controls. Volume validates each control's range before
writing, rolls back partial changes on errors, and caps the digital setting at
the driver's 0 dB value. Volume keys invoke that real service.

This media route does **not** configure modem voice DSP routing. The Phone UI
therefore identifies call audio as unavailable even if real call signaling is
working. A connected call object is not evidence of audible two-way calling.
No tablet audio playback, capture, speaker/headphone routing or voice-audio test
is claimed by this source delivery.

The PM8916 monitor exposes measured battery voltage, presence, charger state,
battery-ID voltage/resistance, and recorded power-on/off reasons. It does not
write charging limits or choose among the different battery profiles in the
stock tree. Capacity percentage stays unknown until the fitted battery is
identified and its appropriate gauge/profile can be validated.

## Persistent data

The apps filesystem is read-only, hash verified and compact. Its complete file
manifest includes the private runtime's relative symlinks; escaping links,
special files, missing/extra files and mismatched identities fail activation.
The embedded dashboard and USB shell remain available on activation failure.

On a compatible existing userdata ext4 filesystem, the storage helper uses a
marked `Diamond` directory with separate native-app, external-app, media and
root-service areas. It validates GPT/partition identity and existing directory
ownership before writes. It does not format userdata, erase Android files or
replace an unrelated directory named Diamond. Encrypted/unrecognized storage
or a safely recoverable validation failure produces an explicitly labeled
RAM-only runtime. Conflicting mounts or a failed cleanup instead mark storage
unavailable and block apps/services from starting. The embedded dashboard and
USB recovery shell remain available. In RAM mode, settings, saved Wi-Fi
networks and private modem state do not persist across reboot.

Reports under `/run/mixos-data/status.json` identify the selected mode. Do not
infer persistence merely from a successful app launch.

## Power-off behavior

The title-bar Power control and a 1.2-second physical-key hold open the same
menu. Power off calls `mixos-target poweroff`, validates the MSM8916 and the
bound PMIC readiness ABI, creates the shutdown marker, stops foreground apps
and services, stops the modem while its rmtfs service still exists, flushes and
unmounts private data, and requests Linux POWER_OFF.

The board-specific final kernel prepare handler performs the OEM PM8916
PS_HOLD disable/settle/type4/enable sequence and verifies readback. A final guard
prevents PS_HOLD release if that preparation is not verified. Ordinary Restart
uses a separate Linux RESTART request. Neither menu operation requests EDL or
sets a MediaTek download-mode marker. The OEM approximately 12.256-second
emergency long-hold hard-reset configuration is preserved.

This implements the required shutdown preparation; it is not evidence that
the tablet has already stayed off. Charger insertion/wake behavior and physical
power-off with USB connected/disconnected must be checked on the device.

## Known inherited limits

The working r20 log shows only CPU0 online because its secure firmware rejects
the secondary-CPU boot-address operation. SCM software EDL is also unavailable
on that tested firmware. r21 retains those constraints and the known working
boot path. Software rendering is used for the new applications; accelerated
Adreno rendering, browser performance and Xbox streaming performance are not
claimed. See [VALIDATION.md](VALIDATION.md) for the exact build/test evidence.
