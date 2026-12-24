use crate::cpu::Arch;
fn part(b: &[u8], p: usize, n: usize) -> Result<&[u8], String> {
    b.get(p..p.checked_add(n).ok_or("Offset overflow")?)
        .ok_or_else(|| "Archivo truncado".into())
}
fn u16le(b: &[u8], p: usize) -> Result<u16, String> {
    Ok(u16::from_le_bytes(part(b, p, 2)?.try_into().unwrap()))
}
fn u32le(b: &[u8], p: usize) -> Result<u32, String> {
    Ok(u32::from_le_bytes(part(b, p, 4)?.try_into().unwrap()))
}
fn u64le(b: &[u8], p: usize) -> Result<u64, String> {
    Ok(u64::from_le_bytes(part(b, p, 8)?.try_into().unwrap()))
}
fn num(x: u64) -> Result<usize, String> {
    usize::try_from(x).map_err(|_| "Offset fuera de rango".into())
}
fn name(b: &[u8]) -> &[u8] {
    &b[..b.iter().position(|&x| x == 0).unwrap_or(b.len())]
}
pub fn load(b: &[u8], raw: Arch) -> Result<(Arch, Vec<u8>), String> {
    if b.starts_with(b"\x7fELF") {
        if part(b, 4, 2)? != [2, 1] {
            return Err("Sólo ELF64 little-endian".into());
        }
        if u16le(b, 16)? != 1 {
            return Err(
                "Selecciona un ELF .o relocatable sin dependencias; no un ejecutable de sistema"
                    .into(),
            );
        }
        let a = match u16le(b, 18)? {
            62 => Arch::X64,
            183 => Arch::Arm64,
            _ => return Err("ELF ISA no soportada".into()),
        };
        let base = num(u64le(b, 40)?)?;
        let size = u16le(b, 58)? as usize;
        let count = u16le(b, 60)? as usize;
        let names = u16le(b, 62)? as usize;
        if size < 64 || count == 0 || names >= count {
            return Err("ELF secciones inválidas".into());
        }
        part(b, base, size * count)?;
        let sh = |i: usize| base + size * i;
        let st = sh(names);
        let strtab = part(b, num(u64le(b, st + 24)?)?, num(u64le(b, st + 32)?)?)?;
        for priority in [b".text.ram64_program".as_slice(), b".text".as_slice()] {
            for i in 0..count {
                let s = sh(i);
                let off = u32le(b, s)? as usize;
                let nm = name(strtab.get(off..).ok_or("Nombre de sección inválido")?);
                if nm == priority && u64le(b, s + 32)? > 0 {
                    for j in 0..count {
                        let r = sh(j);
                        let ty = u32le(b, r + 4)?;
                        if (ty == 4 || ty == 9)
                            && u32le(b, r + 44)? as usize == i
                            && u64le(b, r + 32)? > 0
                        {
                            return Err(
                                ".text tiene relocaciones: programa debe ser autónomo".into()
                            );
                        }
                    }
                    return Ok((
                        a,
                        part(b, num(u64le(b, s + 24)?)?, num(u64le(b, s + 32)?)?)?.to_vec(),
                    ));
                }
            }
        }
        return Err("No se encontró .text no vacía".into());
    }
    if b.starts_with(&[0xcf, 0xfa, 0xed, 0xfe]) {
        let a = match u32le(b, 4)? {
            0x01000007 => Arch::X64,
            0x0100000c => Arch::Arm64,
            _ => return Err("Mach-O ISA no soportada".into()),
        };
        if u32le(b, 12)? != 1 {
            return Err("Selecciona un Mach-O .o autónomo (no una app macOS)".into());
        }
        let count = u32le(b, 16)? as usize;
        let mut p = 32;
        for _ in 0..count {
            let cmd = u32le(b, p)?;
            let n = u32le(b, p + 4)? as usize;
            if n < 8 {
                return Err("Mach-O load command inválido".into());
            }
            let c = part(b, p, n)?;
            if cmd == 0x19 {
                let ns = u32le(c, 64)? as usize;
                if ns > (n.saturating_sub(72)) / 80 {
                    return Err("Mach-O secciones inválidas".into());
                }
                for i in 0..ns {
                    let s = 72 + i * 80;
                    if name(part(c, s, 16)?) == b"__text" && name(part(c, s + 16, 16)?) == b"__TEXT"
                    {
                        if u32le(c, s + 60)? > 0 {
                            return Err("__text tiene relocaciones: no soportado".into());
                        }
                        return Ok((
                            a,
                            part(b, u32le(c, s + 48)? as usize, num(u64le(c, s + 40)?)?)?.to_vec(),
                        ));
                    }
                }
            }
            p += n;
        }
        return Err("No se encontró __TEXT,__text".into());
    }
    if b.starts_with(b"MZ")
        || b.starts_with(&[0xca, 0xfe, 0xba, 0xbe])
        || b.starts_with(&[0xca, 0xfe, 0xba, 0xbf])
    {
        return Err("Formato PE o Mach-O universal no soportado; usa .o de una ISA o .bin".into());
    }
    Ok((raw, b.to_vec()))
}
