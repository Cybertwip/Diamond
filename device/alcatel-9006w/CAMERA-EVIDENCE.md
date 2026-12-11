# Collecting Pixi 7 built-in camera evidence

The [9006W LineageOS device repository](https://github.com/pixi7-lineage/android_device_alcatel_9006W)
packages an Android camera app, front/flash feature permissions and a
[proprietary camera HAL/library inventory](upstream/proprietary-files.txt).
It is not a sensor-driver repository, and the binaries are not upstream
Linux camera drivers.

The [related Android 3.10 camera DT](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/boot/dts/pixi2_7_tmo/msm8916-camera-sensor-mtp.dtsi)
has anonymous Qualcomm sensor slots and two alternate POP10 front sensors.
The [captured 9006W config](kernel/config/stock-captured.config) enables
`MSMB_CAMERA` but disables POP10, HI258_POP10, GC2145_POP10 and OV5645.
Linux 6.12 contains MSM8916 CAMSS and a GC2145 driver, but that does not
identify a populated module. The
[upstream GC2145 driver](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/media/i2c/gc2145.c?h=v6.12.121)
also requires a 24 MHz clock and a matching CSI endpoint and supply set.
Do not translate the older candidate's flags directly into a board DTS.

The [pinned Android sensor code](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/media/platform/msm/camera_v2/sensor/msm_sensor_driver.c)
registers the model it obtains after the stock probe as a video4linux
subdevice name. A passive snapshot can therefore narrow the module
without opening a camera or scanning the I²C bus.

From Diamond's repo root, use either or both as available:

```sh
# Offline: inspect an existing saved original BOOT image, never a flashed image.
python3 device/alcatel-9006w/collect-camera-evidence.py --boot /path/to/stock-boot.img

# On an already authorized stock Android device, read only model and sysfs names.
python3 device/alcatel-9006w/collect-camera-evidence.py --adb
```

The tool writes JSON to stdout only. A saved BOOT image supplies each
distinct camera topology and QCDT selection IDs, including raw slave-ID
cells and named regulator, GPIO, clock and CSI references. Anonymous
slots, candidate nodes and empty or unreadable sysfs entries are not
proof of sensor presence or absence. If sysfs contains no named sensor
yet but the stock camera works, open the built-in Camera manually, switch
front/rear once, then rerun the passive ADB inspection. No photos or
camera frames are accessed by the collector.


## What the exact stock BOOT confirms

The [32 MiB stock BOOT](../../firmware/alcatel-9006w/stock-boot.img) matches the
9006W profile SHA-256 `3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90`.
It has four QCDT selectors (SoC IDs 206, 248, 249 and 250, board ID 8) that all
refer to byte-identical camera wiring. These are values from the old Qualcomm
binding, not instructions to set rails or GPIOs:

| Stock item | Verified descriptor | Still unknown |
|---|---|---|
| Shared CCI host | MSM8916 CCI at `0x01b0c000`, master 0, GPIO 29/30 | Sensor at each slot |
| Generic rear | CSI0; GPIO 26 MCLK, 35 reset, 34 standby; L6 1.8 V and L17 2.85 V; 23.88 MHz flag | Model, slave ID, CSI lane/link frequencies |
| Generic front | CSI1; GPIO 27 MCLK, 28 reset, 33 standby; L6/L17 plus S4 digital at 2.1 V; 23.88 MHz flag | Model, slave ID, CSI lane/link frequencies |
| POP10 alternatives | HI258 and GC2145 both describe the same front wiring, but replace the generic digital supply with L6 1.8 V; exact stock IKCONFIG disables both named drivers | Neither descriptor proves a populated 9006W module |

Stock `init.target.rc` starts `/system/bin/mm-qcamera-daemon`, which is not
inside BOOT. The [nominal Lineage vendor repository](https://github.com/pixi7-lineage/android_vendor_alcatel_9006W)
is empty. Names from a working stock Android camera probe are the most
direct evidence; even a vendor image may only list multiple alternatives.

Diamond compiles the upstream CCI controller, but keeps CCI and CAMSS
explicitly disabled and rejects sensor or endpoint additions in the
production DT until they can be validated. Linux 6.12 CAMSS requires
`IOMMU_DMA` on Qualcomm. Upstream 6.12 does not provide that backend on
this ARM32 target. Do not bypass that dependency with `COMPILE_TEST` or
infer sensor voltages or polarity from the generic entries.
