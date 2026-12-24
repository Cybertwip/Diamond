"""Build the fixed-address RAM64 on-device controls separately from the PIC worker."""
from pathlib import Path
import hashlib
import json
import re
import struct
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
J36 = ROOT/'device/j36-ultra'
SRC = ROOT/'RAM64/firmware/panel'
MVII = ROOT/'MVII'
STRINGS = {
    'POWER':'POWER', 'BACK':'BACK', 'RESUME':'RESUME', 'WIFI':'WI-FI',
    'LANG':'LANGUAGE', 'RESTART':'REBOOT', 'SHUTDOWN':'SHUTDOWN', 'CANCEL':'CANCEL',
    'SAVED':'SETTINGS SAVED', 'FAILED':'SETTINGS SAVE FAILED / RETRY',
    'PICK':'CHOOSE LANGUAGE', 'SELECT':'A SELECT   B BACK',
    'USB_ON':'USB CONNECTED', 'USB_OFF':'USB DISCONNECTED',
    'CHECK_USB':'CHECK USB ADAPTER',
    'SKIP_WIFI':'WI-FI DISABLED FOR THIS BOOT',
    'INTERFACE':'INTERFACE', 'AUTO':'AUTO', 'USB':'USB', 'BRIDGE':'USB BRIDGE',
    'NOTICES':'NOTIFICATIONS', 'LAN_ON':'CONQUEST ONLINE', 'LAN_OFF':'CONQUEST OFFLINE',
    'WIFI_ON':'WI-FI CONNECTED', 'WIFI_OFF':'WI-FI DISCONNECTED',
    'READY':'RAM64 READY',
    'DONE':'DONE', 'DHCP':'DHCP', 'DHCP_RETRY':'DHCP RETRY',
    'UNAVAILABLE':'WI-FI UNAVAILABLE', 'SCAN':'RESCAN', 'SCANNING':'SCANNING',
    'JOINING':'CONNECTING', 'JOINED':'CONNECTED', 'LOST':'DISCONNECTED',
    'EMPTY':'NO NETWORKS FOUND', 'PASS':'ENTER PASSWORD', 'ERROR':'CONNECTION FAILED',
    'TYPE':'A TYPE  B CANCEL  X DELETE', 'SPACE':'SPACE', 'DELETE':'DEL', 'OFF':'OFF',
    'RETRY':'RETRY','AUTH':'AUTHENTICATION FAILED','SCAN_FAILED':'SCAN UNAVAILABLE',
}


def display_data(out, *, pixi=False):
    rust = J36/'rust/src'
    names = (rust/'localization.rs').read_text().split('pub const NAMES:',1)[1].split('=',1)[1].split(';',1)[0]
    rows = [s.split('\t') for s in (rust/'localization.tsv').read_text().splitlines()]
    table = {r[0]: r for r in rows if len(r)==9}
    table['USB'] = ['USB'] * 9
    table['AUTO'] = ['AUTO'] * 9
    table['DHCP'] = ['DHCP'] * 9
    table['DHCP RETRY'] = ['DHCP '+s for s in table['RETRY']]
    table['INTERFACE'] = ['INTERFACE','INTERFAZ','INTERFACE','INTERFACCIA','INTERFACE','VERBINDUNG','接続','연결','连接']
    table['USB BRIDGE'] = ['USB BRIDGE','PUENTE USB','PONT USB','BRIDGE USB','PONTE USB','USB-BRÜCKE','USB ブリッジ','USB 브리지','USB 连接']
    table['NOTIFICATIONS'] = ['NOTIFICATIONS','NOTIFICACIONES','NOTIFICATIONS','NOTIFICHE','NOTIFICAÇÕES','MELDUNGEN','メッセージ','메시지','消息']
    table['RAM64 READY'] = ['RAM64 READY','RAM64 LISTO','RAM64 PRÊT','RAM64 PRONTO','RAM64 PRONTO','RAM64 BEREIT','RAM64 起動','RAM64 준비','RAM64 就绪']
    for name,status in [('CONQUEST ONLINE','CONNECTED'),('CONQUEST OFFLINE','DISCONNECTED'),
                        ('WI-FI CONNECTED','CONNECTED'),('WI-FI DISCONNECTED','DISCONNECTED')]:
        table[name]=[name.split()[0]+' '+s for s in table[status]]
        table[name][0]=name
    font = (J36/'assets/ui/localized-glyphs.bin').read_bytes()
    glyphs = {struct.unpack_from('<I',font,i)[0]: font[i+4:i+36] for i in range(0,len(font),36)}
    if pixi:
        # PX01 shares aboot's small kernel window with the worker. Keep the
        # entire printable ASCII range and every glyph in all nine locales.
        labels = json.loads(names) + [s for en in STRINGS.values() for s in table[en]]
        used = set(range(32, 127)) | {ord(c) for label in labels for c in label}
        glyphs = {code: data for code,data in glyphs.items() if code in used}
    lines = ['enum text { '+','.join('T_'+key for key in STRINGS)+' };']
    def quote(s):
        return json.dumps(s,ensure_ascii=False)
    lines.append('static const char *const languages[] = {'+','.join(map(quote,json.loads(names)))+'};')
    lines.append('static const char *const words[][9] = {')
    for key,en in STRINGS.items():
        lines.append('[T_'+key+']={'+','.join(map(quote,table[en]))+'},')
    lines.append('};')
    # Generate the same printable rows that Diamond uses on J36.
    keyboard=(rust/'keyboard.rs').read_text()
    lines.append('#if BOARD==1\nstatic const char *const keyrows[][3] = {')
    for page in ('Letters','Numbers','Symbols'):
        match=re.search(r'Page::'+page+r'\s*=>\s*(\[.*\]),',keyboard)
        keys=json.loads(match[1]) if match else []
        if list(map(len,keys))!=[10,9,7] or not all(row.isascii() for row in keys):
            raise ValueError(f'Unexpected Diamond keyboard layout: {page}')
        lines.append('{'+','.join(map(quote,keys))+'},')
    lines.append('};\n#endif')
    lines.append('static const struct glyph {unsigned code; unsigned short rows[16];} glyphs[] = {')
    for code,data in sorted(glyphs.items()):
        lines.append('{%d,{%s}},'%(code,','.join(map(str,struct.unpack('>16H',data)))))
    (out/'labels.h').write_text('\n'.join(lines+['};','']))


def build(out, board, flags, run, raw, reserved):
    lo,hi,_ = next(r for r in reserved if r[2]=='ramdisk')
    display_data(out, pixi=board==2)
    sources = [SRC/'ui.c', SRC/'storage.c', SRC/'hardware.c', SRC/'strings.c']
    includes = [SRC, out, MVII/'flash']
    if board==1:
        radio = J36/'firmware/mediatek/mt6592'
        assembly = ['.section .rodata.wlan,"a"']
        for label,name in [('patch1','ROMv1_patch_1_1_hdr.bin'),('patch0','ROMv1_patch_1_0_hdr.bin'),('fw','WIFI_RAM_CODE_SOC')]:
            assembly += ['.balign 4', f'.global {label}, {label}_end', label+':',
                         f'.incbin "{radio/name}"', label+'_end:']
        (out/'radio.S').write_text('\n'.join(assembly)+'\n')
        lwip = out/'lwip'
        if hashlib.sha256((SRC/'lwip.zip').read_bytes()).hexdigest() != 'ba7916ba6759cfff75e2a0a46602912cfa1059b7488e3548261ef5661fbb5e13':
            raise ValueError('unexpected lwIP sources')
        with zipfile.ZipFile(SRC/'lwip.zip') as archive:
            archive.extractall(lwip)
            sources.extend(lwip/f for f in archive.namelist() if f.endswith('.c'))
        includes += [lwip/'src/include', MVII/'wifi', J36/'mvii-board']
        flags = [*flags, '-DMVII_MT6592_WIFI_REQUIRE_RF=1', '-DMVII_MT6592_LIVE_USER=1',
                 '-DJ36_REQUIRE_STICK_CENTER=1']
        sources += [SRC/'wifi.c',SRC/'network.c',SRC/'discovery.c',SRC/'protocol.c',out/'radio.S',
                    *sorted((MVII/'wifi').glob('mt6592_wifi_*.c')),
                    MVII/'flash/mt6592_msdc.c',MVII/'flash/mt6592_pwrap.c',
                    MVII/'lk/park_charge.c',MVII/'lk/splash_keys.c']
    else:
        includes.append(ROOT/'device/alcatel-9006w/mainline')
        sources += [SRC/'wcnss.c',SRC/'pixi_nv.c']
    base = lo+512
    elf = out/'panel.elf'
    run(*flags,'-Os','-mno-unaligned-access','-fno-tree-loop-distribute-patterns',
        f'-DBOARD={board}','-DMVII_J36_LK_JD9365',
        '-DMVII_MT6592_WIFI_ENABLE_TRANSPORT=1',*[f'-I{p}' for p in includes],
        *sources,f'-Wl,--defsym,BASE={base},--defsym,LIMIT={hi}', '-T',SRC/'panel.ld',
        '-lgcc','-o',elf)
    raw(elf)
    binary = (out/'panel.bin').read_bytes()
    tag = hashlib.sha256(binary).digest()[:16]
    if board==2:
        # Preserve the existing RAM64CFG anchor in the boot container.
        # Only the executable tail is needed at cold entry, independent
        # of whether the bootloader passes through or relocates the initrd.
        (out/'pixi_controls.bin').write_bytes(tag+bytes(240)+binary)
        (out/'pixi_controls.S').write_text(
            '.section .pixi_controls,"a"\n.balign 4\n.global pixi_program,pixi_program_end\n'
            f'pixi_program:\n.incbin "{out/"pixi_controls.bin"}"\n.balign 4\npixi_program_end:\n')
    (out/'panel_config.h').write_text(f'#define PANEL_ENTRY {base:#x}u\n#define PANEL_SIZE {len(binary)}u\n'
        f'#define PANEL_CRC {zlib.crc32(binary)}u\n')
    return dict(sha256=hashlib.sha256(binary).hexdigest(),size=len(binary),address=base,
                tag=tag.hex(),wifi='mt6592' if board==1 else 'msm8916-wcnss-handoff')


def payload(out, board, archive):
    program=(out/'panel.bin').read_bytes()
    if len(archive)>256:
        raise ValueError('RAM64 loader prefix overflow')
    blob=archive.ljust(256,b'\0')+hashlib.sha256(program).digest()[:16]+bytes(240)
    if board==1:
        blob+=program
    prefix=512 if board==1 else 0
    return blob+bytes((1024-len(blob)-prefix)%2048)


def provision(image, board):
    size,_,rd=struct.unpack_from('<III',image,8)
    offset=2048+((size+2047)&~2047)
    end=offset+rd
    if end%2048!=1024 or image[end:end+1024]!=bytes(1024):
        raise ValueError('missing reserved RAM64 settings sectors')
    pos=offset+(512 if board==1 else 0)+256
    return image[:end]+records(board,image[pos:pos+16])+image[end+1024:]


def records(board,tag):
    header=b'RAM64CFG'+tag+struct.pack('<II',board,1)
    record=header.ljust(508,b'\0')
    return (record+struct.pack('<I',zlib.crc32(record)))*2


def validate(image, board, info, reserved):
    lo,hi,_=next(r for r in reserved if r[2]=='ramdisk')
    kernel,_,rd,base=struct.unpack_from('<IIII',image,8)
    start=2048+((kernel+2047)&~2047)
    payload=start+(512 if board==1 else 0)
    end=start+rd
    size=info.get('size')
    if (base!=lo or info.get('address')!=base+512 or type(size)!=int or size<=0 or size>hi-lo-512
            or payload+512>end or rd>hi-lo or end%2048!=1024 or end+1024>len(image)):
        raise ValueError('invalid RAM64 panel layout')
    code=payload+512
    if board==2:
        code=2048+kernel-((size+3)&~3)
        if (image[2048+68:2048+72]!=b'PX01' or not 72<=code-256-2048<32768
                or kernel>0x14000 or kernel%4 or rd!=1024 or
                image[code-256:code]!=image[payload+256:payload+512]):
            raise ValueError('invalid Pixi embedded controls')
    elif code+size>end:
        raise ValueError('panel exceeds ramdisk')
    digest=hashlib.sha256(image[code:code+size]).digest()
    if (digest.hex()!=info.get('sha256') or digest[:16].hex()!=info.get('tag')
            or image[payload+256:payload+272]!=digest[:16]
            or image[end:end+1024]!=records(board,digest[:16])):
        raise ValueError('RAM64 panel or initial settings mismatch')
