# Pixi 7 power handoff and diagnosis

An earlier serial trace showed that Diamond stopped its services and flushed
storage before requesting kernel power-off. A responsive USB shell after the
display goes black does not confirm that Linux reached the PMIC or that the
tablet is off.

The dashboard now shows the shutdown/restart spinner, drains and closes its
dashboard DRM worker, then invokes the existing bounded target-helper path.
No new DRM worker can take over during that request. If the worker is still
open after the handoff deadline, the dashboard cancels before sending a
power request rather than racing live display work against kernel shutdown.

The board-only PM8916 verifier runs after the normal power-key notifier and
before Linux shuts its drivers down. The final PS_HOLD guard only consumes
the verified result and does not access SPMI. The verified PMIC shutdown
type, ordinary reboot, USB charging wake policy, and explicit EDL path are
not changed. No forced power-off, reset, or automatic retry is added.

After a successful build, test normal Restart and Shut Down separately, with
and without USB power and with an application open. Verify physical restart
or the expected powered-off/charger-only state, not simply a dark panel.

If serial still responds during a stall, capture:

```sh
cat /proc/uptime
tail -n 30 /run/diagnostics/diamond.log
tail -n 40 /run/diagnostics/power-transition.log
dmesg | tail -n 100
```

A renderer-retirement message without a dispatch is a userspace display
handoff wait. A final userspace `entering-kernel-power-action` without the
PM8916 verification log points to the beginning of kernel shutdown. PM8916
verification without the later PS_HOLD handoff places the stall between
those points. Diagnose that stage separately; do not mistake this change
for hardware confirmation.
