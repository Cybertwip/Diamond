#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""J13 diagnostic deployment through authorized ADB, never firmware writes."""
from __future__ import annotations
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import zlib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = ROOT / 'build/stage/joinet-j13'
BUSYBOX_SHA = 'cd04052b8b6885f75f50b2a280bfcbf849d8710c8e61d369c533acf307eda064'
EXPECTED = {
    'ro.product.manufacturer': 'Actions',
    'ro.product.model': 'J13',
    'ro.product.device': 'q88_hd',
    'ro.product.board': 'atm7051H_demo_q88_hd',
    'ro.board.platform': 'ATM702X',
    'ro.hardware': 'gs702c',
    'ro.build.display.id': 'Joinet J13 QUAD CORE 20171218 GQ 0309',
    'ro.build.version.incremental': 'eng.root.20170802.181907',
}

class DeploymentError(Exception):
    pass

def invoke(*args, timeout=30):
    p = subprocess.run(['adb', *args], capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise DeploymentError(p.stderr.strip() or p.stdout.strip() or 'ADB command failed')
    return p.stdout.strip()

def choose_serial(output, requested):
    devices = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] in ('device', 'offline', 'unauthorized', 'recovery', 'sideload', 'bootloader'):
            devices[fields[0]] = fields[1]
    if requested:
        if devices.get(requested) != 'device':
            raise DeploymentError('Selected device is not connected and authorized in Android.')
        serial = requested
    else:
        if len(devices) != 1 or next(iter(devices.values()), None) != 'device':
            raise DeploymentError('Connect exactly one authorized Android device or supply --serial.')
        serial = next(iter(devices))
    if not re.fullmatch(r'[A-Za-z0-9_.:-]+', serial) or serial.startswith('-'):
        raise DeploymentError('Unsupported ADB serial format.')
    return serial

def check_identity(call):
    for key, expected in EXPECTED.items():
        actual = call('shell', 'getprop', key).strip()
        if actual != expected:
            raise DeploymentError(f'J13 identity mismatch: {key}: expected {expected!r}, got {actual!r}.')
    if call('shell', 'cat', '/proc/sys/kernel/osrelease').strip() != '3.4.0+':
        raise DeploymentError('Unexpected stock kernel release.')

def local_binary(path):
    if path.is_symlink() or not path.is_file():
        raise DeploymentError(f'Build diagnostic binaries first: make joinet-j13 ({path.name} missing).')
    with path.open('rb') as f:
        data = f.read(16 * 1024 * 1024 + 1)
    if len(data) < 52 or len(data) > 16 * 1024 * 1024:
        raise DeploymentError(f'Invalid diagnostic binary size: {path.name}')
    # ELF32, little-endian, ARM. Build tool validates BusyBox's static ABI.
    if data[:6] != b'\x7fELF\x01\x01' or int.from_bytes(data[18:20], 'little') != 40:
        raise DeploymentError(f'Not an ARM32 diagnostic ELF: {path.name}')
    return data

def deploy(call, stage, *, yes=False, reboot=False, dry_run=False, confirm=input):
    check_identity(call)
    print('Confirmed J13 stock build. Diagnostic staging only; no firmware partitions will be written.')
    if dry_run:
        print('Read-only identity check passed. No deployment or reboot performed.')
        return None
    binaries = {name: local_binary(stage / name) for name in ('busybox', 'diamond-target')}
    if hashlib.sha256(binaries['busybox']).hexdigest() != BUSYBOX_SHA:
        raise DeploymentError('BusyBox does not match the pinned build already tested on the J13.')
    if not yes and confirm('Deploy diagnostics to Android temporary storage' + (' and reboot Android' if reboot else '') + '? [y/N] ').strip().lower() not in ('y', 'yes'):
        raise DeploymentError('Cancelled before deployment.')
    # Content-addressed diagnostic deployment, on the already authorized
    # Android filesystem only. The name is a lookup hint, not a proof of
    # installed bytes. Verify live bytes before reusing an existing directory.
    identity = hashlib.sha256(b'diamond-j13-diagnostics-v1\0')
    for name, data in binaries.items():
        identity.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
    remote = '/data/local/tmp/diamond-j13-' + identity.hexdigest()
    with tempfile.TemporaryDirectory(prefix='diamond-j13-') as tmp:
        local = Path(tmp)
        def matches(directory):
            try:
                call('shell', 'test', '-d', directory)
                call('shell', 'test', '!', '-L', directory)
                for name, data in binaries.items():
                    dest = directory + '/' + name
                    call('shell', 'test', '-f', dest)
                    call('shell', 'test', '!', '-L', dest)
                    readback = local / (name + '.cached')
                    readback.unlink(missing_ok=True)
                    call('pull', dest, str(readback), timeout=120)
                    if not readback.is_file() or readback.read_bytes() != data:
                        return False
                return True
            except DeploymentError:
                return False
        reuse = matches(remote)
        print(f'Automatic plan (in memory): {0 if reuse else len(binaries)} files to transfer; '
              f'{len(binaries) if reuse else 0} verified unchanged.')
        if not reuse:
            # Never replace a damaged or partly populated prior directory.
            # mkdir is exclusive; collisions use a fresh staging directory.
            try:
                call('shell', 'mkdir', remote)
            except DeploymentError:
                remote += '-' + secrets.token_hex(8)
                call('shell', 'mkdir', remote)
            for name, data in binaries.items():
                source = local / name
                source.write_bytes(data)
                dest = remote + '/' + name
                call('push', str(source), dest, timeout=120)
                readback = local / (name + '.readback')
                call('pull', dest, str(readback), timeout=120)
                if not readback.is_file() or readback.read_bytes() != data:
                    raise DeploymentError(f'Readback mismatch: {name}. No execution or reboot.')
        # Permissions and execution are restricted to the verified files.
        for name, data in binaries.items():
            dest = remote + '/' + name
            call('shell', 'chmod', '755', dest)
            print(f'{name}: SHA-256 {hashlib.sha256(data).hexdigest()} (readback matched)')
    result = call('shell', remote + '/busybox', 'uname', '-m')
    if result != 'armv7l':
        raise DeploymentError(f'Unexpected runtime architecture: {result!r}. No reboot.')
    status = json.loads(call('shell', remote + '/diamond-target', 'status'))
    if status.get('board') != 'joinet-j13' or status.get('kernel') != '3.4.0+' or status.get('flash_enabled') is not False:
        raise DeploymentError('Unexpected diagnostic status. No reboot.')
    print(json.dumps(status, sort_keys=True))
    print(f'Diagnostics deployed: {remote}')
    if reboot:
        # This is a normal Android reboot, not ADFU, BROM or a boot-image change.
        check_identity(call)
        call('reboot')
        print('Normal Android reboot requested after verified diagnostic deployment.')
    return remote


# These are observed read-only stock OS volumes, not arbitrary raw addresses.
# No backup of data, misc, cache, unidentified boot regions or credentials.
BACKUP_VOLUMES = {"actc": ("/system", "ext4", 786432),
                  "acth": ("/system/vendor/app", "vfat", 245760)}


def partition_inventory(call):
    check_identity(call)
    rows = {}
    for line in call('shell', 'cat', '/proc/partitions').splitlines():
        fields = line.split()
        if len(fields) != 4 or not re.fullmatch(r'act[a-z]', fields[3]):
            continue
        try:
            major, minor, kib = map(int, fields[:3])
        except ValueError:
            continue
        name = fields[3]
        if major < 0 or minor < 0 or not 0 < kib <= 16 * 1024 * 1024 or name in rows:
            raise DeploymentError('Invalid or duplicate Actions logical volume: ' + name)
        rows[name] = {'name': name, 'device': '/dev/block/' + name, 'major': major,
                      'minor': minor, 'size_bytes': kib * 1024, 'mounts': [],
                      'logical_start_sector': None, 'logical_size_sectors': None,
                      'physical_offset_bytes': None, 'backup_supported': False}
    if not rows:
        raise DeploymentError('No Actions logical block devices reported by /proc/partitions.')
    for line in call('shell', 'cat', '/proc/mounts').splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        for row in rows.values():
            if fields[0] == row['device']:
                row['mounts'].append({'path': fields[1], 'filesystem': fields[2],
                                      'read_only': 'ro' in fields[3].split(',') and 'rw' not in fields[3].split(',')})
    for name, row in rows.items():
        for attr, key in [('start', 'logical_start_sector'), ('size', 'logical_size_sectors')]:
            try:
                value = call('shell', 'cat', '/sys/class/block/' + name + '/' + attr).strip()
                if re.fullmatch(r'[0-9]{1,16}', value):
                    row[key] = int(value)
            except DeploymentError:
                pass  # Proprietary storage driver may not expose these attributes.
        expected = BACKUP_VOLUMES.get(name)
        if expected:
            path, fs, kib = expected
            row['backup_supported'] = (row['size_bytes'] == kib * 1024 and
                row['mounts'] == [{'path': path, 'filesystem': fs, 'read_only': True}] and
                (row['logical_size_sectors'] is None or row['logical_size_sectors'] * 512 == row['size_bytes']))
    return {'board': 'joinet-j13', 'transport': 'authorized-adb',
            'physical_offsets_verified': False, 'sector_unit_bytes': 512,
            'volumes': sorted(rows.values(), key=lambda r: r['name'])}


def read_stock_volume(serial, device, size, output):
    # Stream binary stdout (never a PTY). Do not request root, remount, load a
    # programmer, access physical addresses, or work around denied reads.
    with output.open('wb') as target:
        proc = subprocess.run(['adb', '-s', serial, 'exec-out', 'cat', device],
                              stdout=target, stderr=subprocess.PIPE, timeout=600)
    if proc.returncode or output.stat().st_size != size:
        raise DeploymentError('Read failed or returned an unexpected byte count; Android may deny block reads. No backup published.')


def dump_partition(call, reader, name, output, *, yes=False, confirm=input):
    if name not in BACKUP_VOLUMES:
        raise DeploymentError('Only the identified read-only OS volumes actc and acth can be backed up.')
    inv = partition_inventory(call)
    row = next((r for r in inv['volumes'] if r['name'] == name), None)
    if row is None or not row['backup_supported']:
        raise DeploymentError('Live size or read-only stock mount does not match the recorded J13 profile.')
    output = Path(output).expanduser()
    receipt = output.with_name(output.name + '.json')
    if output.exists() or output.is_symlink() or receipt.exists() or receipt.is_symlink():
        raise DeploymentError('Backup or receipt already exists; choose a new output filename.')
    if not output.parent.is_dir():
        raise DeploymentError('Output directory does not exist.')
    if not yes and confirm(f'Back up {name} ({row["size_bytes"]} bytes) to {output}? [y/N] ').strip().lower() not in ('y','yes'):
        raise DeploymentError('Cancelled before reading.')
    with tempfile.TemporaryDirectory(prefix='.diamond-j13-backup-', dir=output.parent) as tmp:
        local = Path(tmp) / 'image'
        reader(row['device'], row['size_bytes'], local)
        if not local.is_file() or local.stat().st_size != row['size_bytes']:
            raise DeploymentError('Incomplete read; no backup published.')
        # Check that the observed geometry/mount did not change during read.
        after = partition_inventory(call)
        if row != next((r for r in after['volumes'] if r['name'] == name), None):
            raise DeploymentError('Logical volume changed during read; no backup published.')
        digest = hashlib.sha256()
        with local.open('rb') as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
        local.chmod(0o600)
        record = {'schema': 'diamond.j13-stock-volume-backup.v1', 'board': 'joinet-j13',
                  'volume': name, 'size_bytes': row['size_bytes'], 'sha256': digest.hexdigest(),
                  'physical_offset_verified': False, 'readback_kind': 'single-read-local-sha256',
                  'flash_authorized': False}
        metadata = Path(tmp) / 'receipt'
        metadata.write_text(json.dumps(record, indent=2) + '\n')
        metadata.chmod(0o600)
        # Publish without clobbering existing files, including concurrent outputs.
        os.link(local, output)
        try:
            os.link(metadata, receipt)
        except OSError:
            output.unlink()
            raise
    print(json.dumps(record, indent=2))
    print(f'Backup: {output}; receipt: {receipt}')
    return record


def stock_config(serial):
    # exec-out preserves the gzip stream on older versions of Android.
    result = subprocess.run(['adb', '-s', serial, 'exec-out', 'cat', '/proc/config.gz'],
                            capture_output=True, timeout=30)
    if result.returncode or not result.stdout.startswith(b'\x1f\x8b'):
        return None
    limit = 2 * 1024 * 1024
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(result.stdout)) as stream:
            data = stream.read(limit + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise DeploymentError('Corrupt /proc/config.gz on the selected device.') from exc
    if len(data) > limit or b'\0' in data or b'CONFIG_ARM=y' not in data.splitlines():
        raise DeploymentError('Expected a stock ARM32 kernel configuration.')
    return data


def kernel_inventory(call):
    check_identity(call)
    # An ARM32 userspace alone does not identify the CPU. Keep the processor
    # part and implementer, but omit per-device identifiers such as Serial.
    cpu_fields = {'processor', 'processor model', 'model name', 'features', 'cpu implementer',
                  'cpu architecture', 'cpu variant', 'cpu part', 'cpu revision', 'hardware'}
    cpu = {}
    for line in call('shell', 'cat', '/proc/cpuinfo').splitlines():
        field, _, value = line.partition(':')
        key = field.strip().lower()
        if key in cpu_fields and value.strip():
            values = cpu.setdefault(key, [])
            if value.strip() not in values:
                values.append(value.strip())
    props = ('ro.product.cpu.abi', 'ro.product.cpu.abilist', 'ro.product.cpu.abilist64',
             'ro.bootloader', 'ro.boot.hardware', 'ro.boot.bootdev', 'ro.bootdev')
    # Some 3.4 kernels omit these sysfs attributes. Do not infer the channel
    # order or touch range from the dimensions of the panel.
    probes = {
        'framebuffer': 'for attr in name virtual_size bits_per_pixel stride modes; do '
                       'f=/sys/class/graphics/fb0/$attr; '
                       'if [ -r "$f" ]; then echo "$attr=$(cat "$f")"; fi; done',
        'fbset': 'if command -v fbset >/dev/null; then fbset -i 2>/dev/null; fi',
        'input_axes': 'getevent -lp 2>/dev/null',
        'camera_modules': 'for pos in front back; do f=/sys/camera_detect/${pos}_name; '
                          'if [ -r "$f" ]; then echo "$pos=$(cat "$f")"; fi; done',
        'modules': 'while read name rest; do echo "$name"; done < /proc/modules',
        'nand': 'for attr in mark phy_cap log_cap; do f=/proc/nand/$attr; '
                'if [ -r "$f" ]; then echo "$attr=$(cat "$f")"; fi; done',
        'filesystems': 'df /data /system /misc /cache /mnt/media /system/vendor/app 2>/dev/null',
        'firmware_files': 'ls /system/etc/firmware /system/vendor/firmware /vendor/firmware 2>/dev/null',
    }
    report = {
        'board': 'joinet-j13', 'kernel': call('shell', 'cat', '/proc/version'),
        'cpu': cpu, 'properties': {key: call('shell', 'getprop', key) for key in props},
    }
    for name, command in probes.items():
        report[name] = call('shell', command + '; true').splitlines()
    return report


def capture_stock(call, destination):
    """Copy the identified J13 system files into a new local build input tree."""
    check_identity(call)
    if destination.exists() or destination.is_symlink():
        raise DeploymentError('Choose a new stock capture directory. Existing files were preserved.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    paths = (
        'misc/boot.img', 'misc/boot_pic.bin', 'misc/boot_info.xml', 'misc/config.xml', 'misc/bin_cfg.xml',
        'misc/gpiocfg.xml', 'misc/pinctrl.xml', 'misc/modules', 'lib/modules',
        'init.modules.rc', 'init.extra_modules.rc', 'init.gs702c.rc', 'init.wifi.rc',
        'fstab.gs702c', 'insmod_ctp.sh', 'insmod_camera.sh', 'insmod_gsensor.sh',
        'system/etc/firmware/rtl8703bs',
    )
    boot = json.loads((HERE / 'device.json').read_text())['boot']
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.j13-') as tmp:
        root = Path(tmp) / 'stock'
        for relative in paths:
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            call('pull', '/' + relative, str(target))
            if not target.exists() or target.is_symlink():
                raise DeploymentError(f'Incomplete J13 capture of /{relative}')
            if relative == 'misc/boot.img' and hashlib.sha256(target.read_bytes()).hexdigest() != boot['stock_boot_sha256']:
                raise DeploymentError('Stock boot image differs from the identified J13 build.')
            if relative == 'misc/boot_pic.bin' and hashlib.sha256(target.read_bytes()).hexdigest() != boot['stock_splash_sha256']:
                raise DeploymentError('Stock splash differs from the identified J13 build.')
        check_identity(call)
        root.rename(destination)


def kernel_info_main(argv):
    parser = argparse.ArgumentParser(prog='./flash joinet-j13 kernel-info',
                                     description='Read stock J13 driver and CPU information over ADB.')
    parser.add_argument('--serial', default=os.environ.get('ANDROID_SERIAL'))
    parser.add_argument('--config-output', type=Path,
                        help='Save the running ARM kernel config locally if exposed by the device.')
    parser.add_argument('--capture-stock', type=Path, metavar='DIR',
                        help='Copy stock boot, board configuration and driver files to a new directory.')
    args = parser.parse_args(argv)
    serial = choose_serial(invoke('devices'), args.serial)
    call = lambda *cmd: invoke('-s', serial, *cmd)
    report = kernel_inventory(call)
    if args.capture_stock:
        capture_stock(call, args.capture_stock)
        report['stock_directory'] = str(args.capture_stock)
    config = stock_config(serial)
    report['kernel_config_sha256'] = hashlib.sha256(config).hexdigest() if config else None
    if args.config_output:
        if config:
            with args.config_output.open('xb') as out:
                out.write(config)
            report['kernel_config_path'] = str(args.config_output)
        else:
            print('Stock /proc/config.gz unavailable. No config saved.', file=sys.stderr)
    print(json.dumps(report, indent=2))
    return 0


def partition_main(argv):
    parser = argparse.ArgumentParser(prog='./flash joinet-j13 partition')
    parser.add_argument('action', choices=('list', 'dump'))
    parser.add_argument('name', nargs='?')
    parser.add_argument('--output', '-o', type=Path)
    parser.add_argument('--serial', default=os.environ.get('ANDROID_SERIAL'))
    parser.add_argument('--yes', action='store_true')
    parser.add_argument('--transport', choices=('adb', 'adfu'), default='adb')
    a = parser.parse_args(argv)
    if a.transport == 'adfu':
        raise DeploymentError('Native ADFU partition access is not verified. Use ./flash joinet-j13 adfu probe for USB detection; use authorized Android ADB for logical partition inventory or supported backups.')
    if a.action == 'list' and (a.name or a.output):
        parser.error('list does not accept a volume or output file')
    if a.action == 'dump' and (a.name not in BACKUP_VOLUMES or a.output is None):
        parser.error('dump requires actc or acth and --output FILE')
    serial = choose_serial(invoke('devices'), a.serial)
    call = lambda *args, **kw: invoke('-s', serial, *args, **kw)
    if a.action == 'list':
        print(json.dumps(partition_inventory(call), indent=2))
    else:
        dump_partition(call, lambda device, size, local: read_stock_volume(serial, device, size, local),
                       a.name, a.output, yes=a.yes)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in ('partition', 'kernel-info'):
        try:
            operation = kernel_info_main if argv[0] == 'kernel-info' else partition_main
            return operation(argv[1:])
        except (DeploymentError, OSError, subprocess.TimeoutExpired, ValueError, EOFError) as e:
            print(f"J13 {argv[0]} operation stopped: {e}", file=sys.stderr)
            return 1
    p = argparse.ArgumentParser(description=__doc__, prog='./flash joinet-j13')
    p.add_argument('role', nargs='?', default='diagnostic', choices=('diagnostic', 'diamond', 'apps', 'splash', 'firmware'))
    p.add_argument('--yes', action='store_true', help='skip confirmation only; identity and readback checks remain')
    p.add_argument('--reboot', action='store_true', help='normal Android reboot after verified diagnostic deployment')
    p.add_argument('--serial', default=os.environ.get('ANDROID_SERIAL'))
    p.add_argument('--dry-run', action='store_true', help='read-only stock identity check')
    a = p.parse_args(argv)
    if a.role != 'diagnostic':
        p.exit(2, 'J13 firmware installation is disabled: exact Actions OEM firmware, layout and recovery not verified. No writes.\n')
    try:
        serial = choose_serial(invoke('devices'), a.serial)
        deploy(lambda *args, **kw: invoke('-s', serial, *args, **kw), STAGE, yes=a.yes, reboot=a.reboot, dry_run=a.dry_run)
        return 0
    except (DeploymentError, OSError, subprocess.TimeoutExpired, ValueError, EOFError) as e:
        print(f'J13 diagnostic deployment stopped: {e}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
