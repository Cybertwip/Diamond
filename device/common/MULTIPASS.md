# Automatic Multipass startup on macOS

Any build that enters the shared macOS runner prepares the installed Multipass
service and its selected VM before using them. This includes:

```sh
make j36-ultra -j16
make kernel -j16
make alcatel-pixi7 -j16
make alcatel-kernel -j16
make kernel-refresh
```

Use the normal Make command in your Mac Terminal. There is no separate
`multipass start`, GUI launch, or manual daemon-start step. Host-only targets
such as `make tools-qualcomm` and local Linux builds do not start Multipass.

The service must be installed once (`brew install --cask multipass` if absent).
The runner reuses `DIAMOND_VM`, the corresponding legacy VM selection, or
`darkos-r36` by default. It preserves the existing J36 VM work directory and
application sysroot.

## Startup behavior

1. Query the service and instance list as your normal user.
2. If the local service is stopped, start the installed
   `/Library/LaunchDaemons/com.canonical.multipassd.plist` service. Only this
   service-start operation uses `sudo`.
3. Let `sudo` display its native password prompt in the controlling terminal,
   including when parallel Make redirects the recipe's standard input.
4. Wait for a valid service response. Reuse a running VM, start/resume a stopped
   or suspended VM, or wait through a transient state. A new VM is created only
   when a successful listing confirms that the selected name is absent.
5. Continue the ordinary dependency/build/transfer/package workflow as the
   original user.

No password is read or stored by the build script. If sudo authorization is
already cached, there may be no password prompt. If the service is already
available, no host sudo operation is needed. Do not run the whole build with
`sudo make` merely to start Multipass.

The runner never forcibly restarts a running daemon or VM, purges/recreates a
VM, or changes Multipass client certificates. Authentication errors remain
authentication errors and do not trigger a new VM. When
`MULTIPASS_SERVER_ADDRESS` is explicitly set, a connection failure does not
trigger local service startup. A noninteractive
build uses `sudo -n`; if authorization is unavailable, rerun the same Make
command in an interactive Terminal.

The shared lifecycle lock prevents the two board builds from creating or
starting the same VM simultaneously within the checkout. Current clients use
`wait-ready` before a new VM launch; older clients fall back to the successfully
validated JSON service listing.

## Verification

The startup state and command construction are covered by mocked daemon/VM
tests. No real macOS daemon or Multipass instance was available in the Linux
validation environment, so actual Mac startup remains to be exercised locally.

Official behavior references:

- [Multipass service lifecycle](https://canonical.com/multipass/docs/latest/explanation/service/)
- [macOS service definition and startup command](https://canonical.com/multipass/docs/latest/how-to-guides/customise-multipass/configure-multipass-default-logging-level/)
- [Instance states](https://canonical.com/multipass/docs/latest/reference/instance-states/)
- [Starting instances](https://canonical.com/multipass/docs/latest/reference/command-line-interface/start/)
- [Client authentication](https://canonical.com/multipass/docs/latest/explanation/authentication/)
