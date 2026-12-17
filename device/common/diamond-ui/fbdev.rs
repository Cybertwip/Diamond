// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Linux fbdev scanout for Diamond's canonical RGB CPU renderer.
// No physical addresses, display registers, or J36 device APIs are accessed.

#[path = "console.rs"]
mod console;

use std::{
    ffi::c_void,
    fs::{File, OpenOptions},
    io,
    os::{fd::AsRawFd, raw::{c_int, c_ulong}, unix::fs::FileTypeExt},
    ptr::NonNull,
    sync::atomic::{fence, Ordering},
};

const FBIOGET_VSCREENINFO: c_ulong = 0x4600;
const FBIOGET_FSCREENINFO: c_ulong = 0x4602;
const FBIOPAN_DISPLAY: c_ulong = 0x4606;
const FBIOBLANK: c_ulong = 0x4611;
const MAX_MAPPING: usize = 128 * 1024 * 1024;

extern "C" {
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
    // musl uses a 64-bit off_t on ARM32; the standalone build uses musl.
    fn mmap(address: *mut c_void, length: usize, prot: c_int, flags: c_int,
            fd: c_int, offset: i64) -> *mut c_void;
    fn munmap(address: *mut c_void, length: usize) -> c_int;
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Bitfield {
    pub offset: u32,
    pub length: u32,
    pub msb_right: u32,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct VarInfo {
    pub xres: u32,
    pub yres: u32,
    pub xres_virtual: u32,
    pub yres_virtual: u32,
    pub xoffset: u32,
    pub yoffset: u32,
    pub bits_per_pixel: u32,
    pub grayscale: u32,
    pub red: Bitfield,
    pub green: Bitfield,
    pub blue: Bitfield,
    pub transp: Bitfield,
    pub nonstd: u32,
    pub activate: u32,
    pub height: u32,
    pub width: u32,
    pub accel_flags: u32,
    pub pixclock: u32,
    pub left_margin: u32,
    pub right_margin: u32,
    pub upper_margin: u32,
    pub lower_margin: u32,
    pub hsync_len: u32,
    pub vsync_len: u32,
    pub sync: u32,
    pub vmode: u32,
    pub rotate: u32,
    pub colorspace: u32,
    pub reserved: [u32; 4],
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct FixInfo {
    pub id: [u8; 16],
    pub smem_start: usize,
    pub smem_len: u32,
    pub kind: u32,
    pub type_aux: u32,
    pub visual: u32,
    pub xpanstep: u16,
    pub ypanstep: u16,
    pub ywrapstep: u16,
    pub line_length: u32,
    pub mmio_start: usize,
    pub mmio_len: u32,
    pub accel: u32,
    pub capabilities: u16,
    pub reserved: [u16; 2],
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rotation { R0, R90, R180, R270 }

impl Rotation {
    pub fn parse(value: &str) -> io::Result<Self> {
        match value {
            "0" => Ok(Self::R0), "90" => Ok(Self::R90),
            "180" => Ok(Self::R180), "270" => Ok(Self::R270),
            _ => Err(invalid("rotation must be 0, 90, 180, or 270")),
        }
    }
    pub fn degrees(self) -> u16 {
        match self { Self::R0 => 0, Self::R90 => 90, Self::R180 => 180, Self::R270 => 270 }
    }
    pub fn landscape(self, width: usize, height: usize) -> Self {
        let opposite = matches!(self, Self::R180 | Self::R270);
        match (width < height, opposite) {
            (true,false) => Self::R90, (true,true) => Self::R270,
            (false,false) => Self::R0, (false,true) => Self::R180,
        }
    }
    pub fn opposite(self) -> Self {
        match self { Self::R0=>Self::R180,Self::R90=>Self::R270,Self::R180=>Self::R0,Self::R270=>Self::R90 }
    }
    pub fn logical_size(self, width: usize, height: usize) -> (usize, usize) {
        match self { Self::R0 | Self::R180 => (width, height), _ => (height, width) }
    }
    pub fn to_physical(self, x: usize, y: usize, width: usize, height: usize) -> (usize, usize) {
        match self {
            Self::R0 => (x, y), Self::R90 => (width - 1 - y, x),
            Self::R180 => (width - 1 - x, height - 1 - y),
            Self::R270 => (y, height - 1 - x),
        }
    }
    pub fn from_physical(self, x: usize, y: usize, width: usize, height: usize) -> (usize, usize) {
        match self {
            Self::R0 => (x, y), Self::R90 => (y, width - 1 - x),
            Self::R180 => (width - 1 - x, height - 1 - y),
            Self::R270 => (height - 1 - y, x),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Layout {
    pub width: usize,
    pub height: usize,
    pub stride: usize,
    pub bytes_per_pixel: usize,
    pub xoffset: usize,
    pub yoffset: usize,
    pub mapped_len: usize,
    pub red: Bitfield,
    pub green: Bitfield,
    pub blue: Bitfield,
    pub alpha: Bitfield,
}

fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidData, message) }

fn mask(field: Bitfield, bpp: u32, required: bool) -> io::Result<u32> {
    if field.length == 0 {
        return if required { Err(invalid("framebuffer RGB channel is empty")) } else { Ok(0) };
    }
    if field.msb_right != 0 || field.length > 16 || field.offset >= bpp
        || field.length > bpp - field.offset {
        return Err(invalid("unsupported framebuffer channel bitfield"));
    }
    Ok(((1u32 << field.length) - 1) << field.offset)
}

impl Layout {
    pub fn validate(var: &VarInfo, fix: &FixInfo) -> io::Result<Self> {
        if !(160..=4096).contains(&var.xres) || !(160..=4096).contains(&var.yres)
            || fix.kind != 0 || fix.visual != 2 || var.grayscale != 0 || var.nonstd != 0
            || !matches!(var.bits_per_pixel, 16 | 24 | 32) || var.vmode & 256 != 0 {
            return Err(invalid("expected a bounded packed truecolor fbdev mode without wrap/nonstandard formats"));
        }
        let right = var.xoffset.checked_add(var.xres).ok_or_else(|| invalid("framebuffer x overflow"))?;
        let bottom = var.yoffset.checked_add(var.yres).ok_or_else(|| invalid("framebuffer y overflow"))?;
        if right > var.xres_virtual || bottom > var.yres_virtual {
            return Err(invalid("visible framebuffer extends outside virtual geometry"));
        }
        let bytes_per_pixel = var.bits_per_pixel as usize / 8;
        let stride = fix.line_length as usize;
        let row_extent = (right as usize).checked_mul(bytes_per_pixel)
            .ok_or_else(|| invalid("framebuffer visible row overflow"))?;
        if stride < row_extent || stride > 256 * 1024 {
            return Err(invalid("framebuffer stride does not contain its visible row"));
        }
        let mapped_len = stride.checked_mul(bottom as usize).ok_or_else(|| invalid("framebuffer mapping overflow"))?;
        if mapped_len == 0 || mapped_len > fix.smem_len as usize || mapped_len > MAX_MAPPING {
            return Err(invalid("visible framebuffer exceeds advertised video memory"));
        }
        let fields = [(var.red, true), (var.green, true), (var.blue, true), (var.transp, false)];
        let mut used = 0;
        for (field, required) in fields {
            let bits = mask(field, var.bits_per_pixel, required)?;
            if used & bits != 0 { return Err(invalid("overlapping framebuffer color channels")); }
            used |= bits;
        }
        // The stock J13 display engine scans red and blue in the opposite
        // order to act_fb's bitfields. Correct only the CPU packing layout,
        // leaving the driver's mode and the shared renderer untouched.
        let mut red = var.red;
        let mut blue = var.blue;
        if cfg!(feature = "joinet-j13") && fix.id.starts_with(b"act_fb\0")
            && (var.xres, var.yres, var.bits_per_pixel) == (1024, 600, 32)
            && (red.length, var.green.length, blue.length) == (8, 8, 8)
            && matches!((red.offset, var.green.offset, blue.offset), (0, 8, 16) | (16, 8, 0))
        {
            std::mem::swap(&mut red, &mut blue);
        }
        Ok(Self { width: var.xres as usize, height: var.yres as usize, stride, bytes_per_pixel,
            xoffset: var.xoffset as usize, yoffset: var.yoffset as usize, mapped_len,
            red, green: var.green, blue, alpha: var.transp })
    }

    fn pack(&self, rgb: u32) -> u32 {
        let channel = |value: u32, field: Bitfield| {
            if field.length == 0 { return 0; }
            let maximum = (1u32 << field.length) - 1;
            ((value * maximum + 127) / 255) << field.offset
        };
        channel((rgb >> 16) & 255, self.red) | channel((rgb >> 8) & 255, self.green)
            | channel(rgb & 255, self.blue) | channel(255, self.alpha)
    }

    pub fn copy_rgb(&self, target: &mut [u8], source: &[u8], rotation: Rotation) -> io::Result<()> {
        let (width,height)=rotation.logical_size(self.width,self.height);
        self.copy_rgb_region(target,source,rotation,(0,0,width,height))
    }

    // Rectangle in logical display coordinates, exclusive right/bottom.
    pub fn copy_rgb_region(&self,target:&mut[u8],source:&[u8],rotation:Rotation,
                           (left,top,right,bottom):(usize,usize,usize,usize))->io::Result<()> {
        let (width,height)=rotation.logical_size(self.width,self.height);
        if left>=right||top>=bottom||right>width||bottom>height {
            return Err(invalid("dirty rectangle exceeds logical display"));
        }
        let corners=[rotation.to_physical(left,top,self.width,self.height),
                     rotation.to_physical(right-1,bottom-1,self.width,self.height)];
        let region=(corners[0].0.min(corners[1].0),corners[0].1.min(corners[1].1),
                    corners[0].0.max(corners[1].0)+1,corners[0].1.max(corners[1].1)+1);
        if target.len() < self.mapped_len || source.len() != width * height * 4 {
            return Err(invalid("renderer buffer length differs from validated framebuffer geometry"));
        }
        let opaque=self.pack(0);
        if self.bytes_per_pixel==4 && self.red.length==8 && self.green.length==8 && self.blue.length==8 {
            match (self.red.offset,self.green.offset,self.blue.offset) {
                (16,8,0)=>{
                    self.copy_converted::<4,_>(target,source,rotation,region,|rgb|(rgb&0x00ff_ffff)|opaque);
                    return Ok(());
                },
                (0,8,16)=>{
                    self.copy_converted::<4,_>(target,source,rotation,region,|rgb|
                        ((rgb&0xff)<<16)|(rgb&0xff00)|((rgb>>16)&0xff)|opaque);
                    return Ok(());
                },_=>{},
            }
        }
        // Uncommon/RGB565 modes retain exact bitfield scaling without three
        // variable divisions for every pixel. These tables fit in the CPU cache.
        let red:[u32;256]=std::array::from_fn(|n|self.pack((n as u32)<<16));
        let green:[u32;256]=std::array::from_fn(|n|self.pack((n as u32)<<8));
        let blue:[u32;256]=std::array::from_fn(|n|self.pack(n as u32));
        let pack=|rgb:u32|red[((rgb>>16)&255) as usize]|green[((rgb>>8)&255) as usize]|blue[(rgb&255) as usize];
        match self.bytes_per_pixel {
            2=>self.copy_converted::<2,_>(target,source,rotation,region,pack),
            3=>self.copy_converted::<3,_>(target,source,rotation,region,pack),
            4=>self.copy_converted::<4,_>(target,source,rotation,region,pack),
            _=>return Err(invalid("unsupported validated pixel size")),
        }
        Ok(())
    }

    fn copy_converted<const N:usize,F:Fn(u32)->u32>(&self,target:&mut[u8],source:&[u8],rotation:Rotation,
        (left,top,right,bottom):(usize,usize,usize,usize),pack:F) {
        let (width,_)=rotation.logical_size(self.width,self.height);
        // Both J13 orientations have contiguous source rows. Keep the inner
        // loop linear so ARM can vectorize packing and combine screen writes.
        if matches!(rotation, Rotation::R0 | Rotation::R180) {
            for y in top..bottom {
                let start = (y + self.yoffset) * self.stride + (left + self.xoffset) * N;
                let dst = target[start..start + (right-left)*N].chunks_exact_mut(N);
                let offset = if rotation == Rotation::R0 {
                    (y * width + left) * 4
                } else {
                    ((self.height-y) * width - right) * 4
                };
                let src = source[offset..offset + (right-left)*4].chunks_exact(4);
                let write = |(pixel, rgb): (&mut [u8], &[u8])| {
                    let value = pack(u32::from_le_bytes(rgb.try_into().unwrap()));
                    pixel.copy_from_slice(&value.to_le_bytes()[..N]);
                };
                if rotation == Rotation::R0 {
                    dst.zip(src).for_each(write);
                } else {
                    dst.zip(src.rev()).for_each(write);
                }
            }
            return;
        }
        // Write contiguous physical rows, in small tiles. The old 90/270 path
        // jumped one framebuffer stride per pixel into write-combined memory.
        // A tiled transpose also bounds the working set of the source columns.
        const TILE:usize=32;
        for by in (top..bottom).step_by(TILE) {
            for bx in (left..right).step_by(TILE) {
                let count=TILE.min(right-bx);
                for py in by..(by+TILE).min(bottom) {
                    let (start,step)=match rotation {
                        Rotation::R0 | Rotation::R180 => unreachable!(),
                        Rotation::R90=>(((self.width-1-bx)*width+py)*4,-(width as isize)*4),
                        Rotation::R270=>((bx*width+self.height-1-py)*4,(width as isize)*4),
                    };
                    let destination=(py+self.yoffset)*self.stride+(bx+self.xoffset)*N;
                    let mut at=start as isize;
                    for pixel in target[destination..destination+count*N].chunks_exact_mut(N) {
                        let offset=at as usize;
                        let rgb=u32::from_le_bytes(source[offset..offset+4].try_into().unwrap());
                        pixel.copy_from_slice(&pack(rgb).to_le_bytes()[..N]);
                        at+=step;
                    }
                }
            }
        }
    }
}

// Compare cached pixels in normal RAM. Reading act_fb back is much slower.
// Round to groups of 32 pixels so a small animation can use bulk comparisons.
fn changed_region(prev: &[u8], pixels: &[u8], width: usize) -> Option<(usize,usize,usize,usize)> {
    const BLOCK: usize = 32;
    let stride = width * 4;
    let (mut left, mut top, mut right, mut bottom) = (width, usize::MAX, 0, 0);
    for (y,(old,new)) in prev.chunks_exact(stride).zip(pixels.chunks_exact(stride)).enumerate() {
        if old == new { continue; }
        top = top.min(y);
        bottom = y + 1;
        if left == 0 && right == width { continue; }
        let mut blocks = old.chunks(BLOCK*4).zip(new.chunks(BLOCK*4)).enumerate();
        if let Some((first,_)) = blocks.find(|(_, (a,b))| a != b) {
            let last = blocks.rfind(|(_, (a,b))| a != b).map_or(first, |(i,_)| i);
            left = left.min(first*BLOCK);
            right = right.max(((last+1)*BLOCK).min(width));
        }
    }
    (bottom != 0).then_some((left,top,right,bottom))
}

pub struct Framebuffer {
    file: File,
    mapped: NonNull<u8>,
    console: Option<console::GraphicsConsole<console::LinuxConsole>>,
    pub layout: Layout,
    var: VarInfo,
    pub path: &'static str,
    pub id: String,
    pub rotation: Rotation,
    pub gpu_rotation: Rotation,
    previous:Vec<u8>,
    previous_rotation:Option<Rotation>,
    turn_started:Option<std::time::Instant>,
    turn_frame:Vec<u8>,
}

impl Framebuffer {
    pub fn open(rotation: Rotation) -> io::Result<Self> {
        Self::open_inner(rotation, true)
    }

    pub fn open_for_splash(rotation: Rotation) -> io::Result<Self> {
        // The kernel already owns a complete Microsoft frame. Do not change
        // VT mode or unblank anything before our first spinner frame is ready.
        Self::open_inner(rotation, false)
    }

    fn open_inner(rotation: Rotation, take_console: bool) -> io::Result<Self> {
        let mut opened = None;
        for path in ["/dev/fb0", "/dev/graphics/fb0"] {
            match OpenOptions::new().read(true).write(true).open(path) {
                Ok(file) => { opened = Some((path, file)); break; }
                Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                Err(e) => return Err(e),
            }
        }
        let (path, file) = opened.ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "no fb0 device node"))?;
        if !file.metadata()?.file_type().is_char_device() { return Err(invalid("fb0 is not a character device")); }
        let mut var = VarInfo::default();
        let mut fix = FixInfo::default();
        if unsafe { ioctl(file.as_raw_fd(), FBIOGET_VSCREENINFO, &mut var) } < 0
            || unsafe { ioctl(file.as_raw_fd(), FBIOGET_FSCREENINFO, &mut fix) } < 0 {
            return Err(io::Error::last_os_error());
        }
        let layout = Layout::validate(&var, &fix)?;
        // Upstream MSM fbdev maps its GEM backing object through PRIME. The
        // legacy kernel also provides fb_mmap; neither requires userspace to
        // interpret smem_start as a physical address.
        let address = unsafe { mmap(std::ptr::null_mut(), layout.mapped_len, 2, 1, file.as_raw_fd(), 0) };
        if address as isize == -1 { return Err(io::Error::last_os_error()); }
        let mapped = match NonNull::new(address.cast()) {
            Some(value) => value,
            None => { unsafe { munmap(address, layout.mapped_len); } return Err(invalid("zero framebuffer mapping")); }
        };
        let mut framebuffer = Self { file, mapped, console: None, layout, var, path,
            id: String::from_utf8_lossy(&fix.id).trim_end_matches('\0').to_owned(), rotation,
            gpu_rotation:rotation, previous:Vec::new(),previous_rotation:None,turn_started:None,turn_frame:Vec::new() };
        if take_console { framebuffer.take_console()?; }
        // Keep the driver's mode, timing, and offsets. FB_ACTIVATE_NOW asks for
        // the current scanout; upstream MSM's fbdev helper performs a DRM
        // modeset commit for FBIOPAN_DISPLAY.
        framebuffer.var.activate = 0;
        Ok(framebuffer)
    }

    // The dashboard maps and renders its first frame without touching the VT,
    // then calls this only after the early presenter has stopped.
    pub fn take_console(&mut self) -> io::Result<()> {
        if console::can_keep_scanout(&self.id, std::path::Path::new("/sys")) {
            eprintln!("Diamond: retaining illuminated MSM scanout; skipping redundant VT and blanking transition");
        } else {
            self.console = console::acquire_and_unblank(console::LinuxConsole, || self.unblank())?;
        }
        Ok(())
    }

    pub fn dimensions(&self) -> (usize, usize) {
        self.rotation.logical_size(self.layout.width, self.layout.height)
    }

    pub fn file_clone(&self) -> io::Result<File> { self.file.try_clone() }

    pub fn unblank(&mut self) -> io::Result<()> {
        if unsafe { ioctl(self.file.as_raw_fd(), FBIOBLANK, 0 as c_ulong) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    pub fn invalidate(&mut self){self.previous_rotation=None;}

    pub(super) fn retain_boot_scanout(&self) -> bool {
        // On this board the fbdev mmap is the active DRM GEM object. Only
        // bypass FBIOPAN_DISPLAY once the verified kernel scanout is lit and
        // no console can take it. Unknown/legacy paths keep ordinary commits.
        self.console.is_none() && console::can_keep_scanout(&self.id, std::path::Path::new("/sys"))
    }

    pub fn present_spinner(&mut self, pixels:&[u8], region:(usize,usize,usize,usize),
                           retain_scanout:bool)->io::Result<()> {
        let full=self.previous_rotation!=Some(self.rotation)||self.previous.len()!=pixels.len();
        if full && !retain_scanout {return self.present(pixels);}
        let(w,h)=self.dimensions();
        let region=if full{(0,0,w,h)}else{region};
        let target=unsafe{std::slice::from_raw_parts_mut(self.mapped.as_ptr(),self.layout.mapped_len)};
        self.layout.copy_rgb_region(target,pixels,self.rotation,region)?;
        fence(Ordering::SeqCst);
        if !retain_scanout && unsafe{ioctl(self.file.as_raw_fd(),FBIOPAN_DISPLAY,&mut self.var)}<0 {
            return Err(io::Error::last_os_error());
        }
        if full {
            self.previous.clear();self.previous.extend_from_slice(pixels);
            self.previous_rotation=Some(self.rotation);
        } else {
            let(left,top,right,bottom)=region;
            for y in top..bottom{let a=(y*w+left)*4;let b=(y*w+right)*4;self.previous[a..b].copy_from_slice(&pixels[a..b]);}
        }
        Ok(())
    }

    // Prepare the original fbdev page while the GPU may own the display.
    // It is visible during startup and restored at renderer exit. Do not
    // pan or modeset here. The first subsequent CPU commit must be complete.
    pub fn prepare_gpu_handoff(&mut self, pixels: &[u8]) -> io::Result<()> {
        let target = unsafe { std::slice::from_raw_parts_mut(self.mapped.as_ptr(), self.layout.mapped_len) };
        self.layout.copy_rgb(target, pixels, self.rotation)?;
        fence(Ordering::SeqCst);
        self.invalidate();
        Ok(())
    }

    pub fn start_landscape_turn(&mut self){self.turn_started=Some(std::time::Instant::now());self.invalidate();}
    pub fn turning(&self)->bool {self.turn_started.is_some()}
    pub fn orient_gpu(&mut self, vertices:&mut [u8]) {
        let progress=self.turn_started.map_or(1.,|start|start.elapsed().as_secs_f32()/0.32);
        if progress>=1. {self.turn_started=None;}
        rotate_vertices(vertices,self.dimensions(),self.rotation!=self.gpu_rotation,progress);
    }
    pub fn present(&mut self, pixels: &[u8]) -> io::Result<()> {
        if let Some(started)=self.turn_started {
            let elapsed=started.elapsed().as_secs_f32();
            if elapsed<0.32 {
                let (w,h)=self.dimensions();
                let mut frame=std::mem::take(&mut self.turn_frame);
                turn_scene(pixels,&mut frame,w,h,elapsed/0.32)?;
                let result=self.present_raw(&frame);
                self.turn_frame=frame;
                return result;
            }
            self.turn_started=None;self.invalidate();
        }
        self.present_raw(pixels)
    }
    fn present_raw(&mut self, pixels: &[u8]) -> io::Result<()> {
        // Static X11 pages may be sampled more often than they change. Do not
        // transpose/write/commit an identical frame to the display again.
        if self.previous_rotation == Some(self.rotation) && self.previous.len() == pixels.len() {
            if matches!(self.rotation, Rotation::R0 | Rotation::R180) {
                let Some(region) = changed_region(&self.previous, pixels, self.dimensions().0)
                    else { return Ok(()); };
                return self.present_spinner(pixels, region, false);
            }
            if self.previous == pixels { return Ok(()); }
        }
        let target = unsafe { std::slice::from_raw_parts_mut(self.mapped.as_ptr(), self.layout.mapped_len) };
        self.layout.copy_rgb(target, pixels, self.rotation)?;
        fence(Ordering::SeqCst);
        if unsafe { ioctl(self.file.as_raw_fd(), FBIOPAN_DISPLAY, &mut self.var) } < 0 {
            return Err(io::Error::last_os_error());
        }
        self.previous.clear();self.previous.extend_from_slice(pixels);
        self.previous_rotation=Some(self.rotation);
        Ok(())
    }
}

fn turn_transform(w:usize,h:usize,t:f32)->(f32,f32,f32) {
    if t>=1. {return (0.,1.,1.);}
    if t<=0. {return (0.,-1.,1.);}
    let q=1.-(1.-t)*(1.-t)*(1.-t);
    let angle=std::f32::consts::PI*(1.-q)-0.085*(std::f32::consts::PI*t).sin()*t;
    let (sn,cs)=angle.sin_cos();
    let (wf,hf)=(w as f32,h as f32);
    let scale=(wf/(wf*cs.abs()+hf*sn.abs())).min(hf/(wf*sn.abs()+hf*cs.abs())).min(1.);
    (sn,cs,scale)
}

// Transform clip coordinates only. The same GPU worker keeps its scanout
// format, textures, depth, and color conversion through a landscape turn.
fn rotate_vertices(vertices:&mut [u8],(w,h):(usize,usize),opposite:bool,t:f32) {
    if t>=1. || t<=0. {
        if opposite != (t<=0.) {
            for v in vertices.chunks_exact_mut(40) {v[3]^=0x80; v[7]^=0x80;}
        }
        return;
    }
    let (sn,cs,scale)=turn_transform(w,h,t);
    let scale=if opposite {-scale}else{scale};
    let ratio=w as f32/h as f32;
    for v in vertices.chunks_exact_mut(40) {
        let x=f32::from_le_bytes(v[..4].try_into().unwrap());
        let y=f32::from_le_bytes(v[4..8].try_into().unwrap());
        v[..4].copy_from_slice(&((cs*x+sn*y/ratio)*scale).to_le_bytes());
        v[4..8].copy_from_slice(&((cs*y-sn*x*ratio)*scale).to_le_bytes());
    }
}

#[test]
fn gpu_turn_preserves_windows_blue_and_texture_coordinates() {
    let mut vertex=[0u8;40];
    for (dst,value) in vertex.chunks_exact_mut(4).zip([0.5f32,-0.75,0.,1.,0.125,0.61,0.94,4.5,0.2,1.]) {
        dst.copy_from_slice(&value.to_le_bytes());
    }
    let original=vertex;
    for opposite in [false,true] {
        for t in [0.,0.25,0.5,0.75,1.] {
            vertex=original;
            rotate_vertices(&mut vertex,(1024,600),opposite,t);
            assert_eq!(vertex[8..],original[8..]);
            if t==0. || t==1. {
                let sign=if opposite!=(t==0.) {-1.}else{1.};
                assert_eq!(f32::from_le_bytes(vertex[..4].try_into().unwrap()),0.5*sign);
                assert_eq!(f32::from_le_bytes(vertex[4..8].try_into().unwrap()),-0.75*sign);
            }
        }
    }
}

// Render the complete logical landscape into the new scanout orientation.
// At t=0 the reversed frame has the old physical orientation; the final
// frame is unmodified. Fit the intermediate rotated rectangle in the panel.
fn turn_scene(source:&[u8],target:&mut Vec<u8>,w:usize,h:usize,t:f32)->io::Result<()> {
    let len=w.checked_mul(h).and_then(|n|n.checked_mul(4)).ok_or_else(||invalid("rotation frame overflow"))?;
    if source.len()!=len||w==0||h==0{return Err(invalid("rotation frame size mismatch"));}
    target.resize(len,0);
    let t=t.clamp(0.,1.);
    if t>=1. {target.copy_from_slice(source);return Ok(());}
    // Small damped overshoot in angle; do not crop intermediate content.
    let (sn,cs,scale)=turn_transform(w,h,t);
    let (wf,hf)=(w as f32,h as f32);
    let (cx,cy)=((wf-1.)*0.5,(hf-1.)*0.5);
    let (dx,dy)=(cs/scale,-sn/scale);
    for y in 0..h {
        let off=y as f32-cy;
        let mut sx=-cx*dx+off*sn/scale+cx;
        let mut sy=-cx*dy+off*cs/scale+cy;
        for x in 0..w {
            let i=(y*w+x)*4;
            let (ix,iy)=(sx.round() as i32,sy.round() as i32);
            if ix>=0&&iy>=0&&(ix as usize)<w&&(iy as usize)<h {
                let p=(iy as usize*w+ix as usize)*4;target[i..i+4].copy_from_slice(&source[p..p+4]);
            }else{target[i..i+4].copy_from_slice(&[18,14,11,0]);}
            sx+=dx;sy+=dy;
        }
    }
    Ok(())
}

impl Drop for Framebuffer {
    fn drop(&mut self) { unsafe { munmap(self.mapped.as_ptr().cast(), self.layout.mapped_len); } }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn full_scene_turn_preserves_endpoints_and_bounds() {
        let src:Vec<u8>=(0..24).collect();let mut dst=Vec::new();
        turn_scene(&src,&mut dst,3,2,0.).unwrap();
        assert_eq!(&dst[..4],&src[20..24]);assert_eq!(&dst[20..24],&src[..4]);
        turn_scene(&src,&mut dst,3,2,0.5).unwrap();assert_eq!(dst.len(),src.len());
        turn_scene(&src,&mut dst,3,2,1.).unwrap();assert_eq!(dst,src);
    }
    #[test]
    fn tiled_scanout_matches_scalar_reference_for_all_rotations_formats_and_padding() {
        let channel=|offset,length|Bitfield{offset,length,msb_right:0};
        for (bpp,red,green,blue,alpha) in [
            (32,channel(16,8),channel(8,8),channel(0,8),channel(24,8)),
            (32,channel(0,8),channel(8,8),channel(16,8),channel(24,8)),
            (32,channel(16,8),channel(8,8),channel(0,8),channel(0,0)),
            (32,channel(20,10),channel(10,10),channel(0,10),channel(30,2)),
            (24,channel(16,8),channel(8,8),channel(0,8),channel(0,0)),
            (16,channel(11,5),channel(5,6),channel(0,5),channel(0,0)),
        ] {
            let var=VarInfo{xres:163,yres:197,xres_virtual:169,yres_virtual:202,xoffset:3,yoffset:2,
                bits_per_pixel:bpp,red,green,blue,transp:alpha,..VarInfo::default()};
            let stride=169*bpp/8+13;
            let fix=FixInfo{line_length:stride,smem_len:stride*202,visual:2,..FixInfo::default()};
            let layout=Layout::validate(&var,&fix).unwrap();
            for rotation in [Rotation::R0,Rotation::R90,Rotation::R180,Rotation::R270] {
                let (w,h)=rotation.logical_size(layout.width,layout.height);
                let source:Vec<u8>=(0..w*h).flat_map(|n|(n as u32).wrapping_mul(0x0137_379b).to_le_bytes()).collect();
                let mut expected=vec![0xa5;fix.smem_len as usize];let mut actual=expected.clone();
                for y in 0..h{for x in 0..w {
                    let index=(y*w+x)*4;
                    let rgb=u32::from_le_bytes(source[index..index+4].try_into().unwrap());
                    let (px,py)=rotation.to_physical(x,y,layout.width,layout.height);
                    let dest=(py+layout.yoffset)*layout.stride+(px+layout.xoffset)*layout.bytes_per_pixel;
                    expected[dest..dest+layout.bytes_per_pixel].copy_from_slice(&layout.pack(rgb).to_le_bytes()[..layout.bytes_per_pixel]);
                }}
                layout.copy_rgb(&mut actual,&source,rotation).unwrap();
                assert_eq!(actual,expected,"{bpp}bpp {rotation:?}: tiled conversion changed colors, padding or offsets");
                let region=(17,9,w-11,h-13);
                let mut partial=vec![0xa5;fix.smem_len as usize];
                let mut partial_expected=partial.clone();
                for y in region.1..region.3 {for x in region.0..region.2 {
                    let (px,py)=rotation.to_physical(x,y,layout.width,layout.height);
                    let dest=(py+layout.yoffset)*layout.stride+(px+layout.xoffset)*layout.bytes_per_pixel;
                    partial_expected[dest..dest+layout.bytes_per_pixel].copy_from_slice(&expected[dest..dest+layout.bytes_per_pixel]);
                }}
                layout.copy_rgb_region(&mut partial,&source,rotation,region).unwrap();
                assert_eq!(partial,partial_expected,"{bpp}bpp {rotation:?}: dirty region differs from scalar reference");
                assert!(layout.copy_rgb_region(&mut partial,&source,rotation,(0,0,w+1,h)).is_err());
                assert_eq!(partial,partial_expected);

            }
        }
    }

    fn fixture() -> (VarInfo, FixInfo) {
        (VarInfo { xres: 600, yres: 1024, xres_virtual: 600, yres_virtual: 2048,
            bits_per_pixel: 32, red: Bitfield { offset: 0, length: 8, msb_right: 0 },
            green: Bitfield { offset: 8, length: 8, msb_right: 0 },
            blue: Bitfield { offset: 16, length: 8, msb_right: 0 },
            transp: Bitfield { offset: 24, length: 8, msb_right: 0 }, ..VarInfo::default() },
         FixInfo { line_length: 2432, smem_len: 2432 * 2048, visual: 2, ..FixInfo::default() })
    }

    #[test]
    fn incremental_landscape_copy_matches_full_frame_with_padding_and_page_offset() {
        let (mut var, fix) = fixture();
        var.xres=199; var.yres=167; var.yoffset=5; var.xoffset=2;
        let layout=Layout::validate(&var,&fix).unwrap();
        let mut cached=vec![0;199*167*4];
        let mut frame=cached.clone();
        assert_eq!(changed_region(&cached,&frame,199),None);
        for (x,y) in [(40,1),(87,1),(198,4),(36,3)] {
            frame[(y*199+x)*4..(y*199+x+1)*4].copy_from_slice(&[17,71,123,0]);
        }
        let region=changed_region(&cached,&frame,199).unwrap();
        assert_eq!(region,(32,1,199,5));
        for rotation in [Rotation::R0,Rotation::R180] {
            let mut full=vec![0x55;layout.mapped_len];
            let mut delta=full.clone();
            layout.copy_rgb(&mut full,&frame,rotation).unwrap();
            layout.copy_rgb(&mut delta,&cached,rotation).unwrap();
            layout.copy_rgb_region(&mut delta,&frame,rotation,region).unwrap();
            assert!(full==delta);
        }
        cached[0]=1;
        assert_eq!(changed_region(&cached,&frame,199),Some((0,0,199,5)));
    }

    #[test]
    fn only_j13_act_fb_swaps_red_and_blue_for_both_landscapes() {
        let (mut var, mut fix) = fixture();
        var.xres = 1024;
        var.yres = 600;
        var.xres_virtual = 1024;
        var.yres_virtual = 1800;
        fix.line_length = 4096;
        fix.smem_len = fix.line_length * var.yres_virtual;
        let mut source = vec![0; 1024 * 600 * 4];
        // Blue Windows pane, green, white and red in the renderer's 0x00RRGGBB.
        let colors = [0x209cf0u32, 0x00ff00, 0xffffff, 0xff0000];
        for (pixel, color) in source.chunks_exact_mut(4).zip(colors) {
            pixel.copy_from_slice(&color.to_le_bytes());
        }
        for driver in [b"act_fb", b"drm_fb"] {
            fix.id[..6].copy_from_slice(driver);
            let layout = Layout::validate(&var, &fix).unwrap();
            let mut target = vec![0; layout.mapped_len];
            for rotation in [Rotation::R0, Rotation::R180] {
                layout.copy_rgb_region(&mut target, &source, rotation, (0, 0, 4, 1)).unwrap();
                for (x, color) in colors.iter().enumerate() {
                    let (px, py) = rotation.to_physical(x, 0, 1024, 600);
                    let start = py * layout.stride + px * 4;
                    let [b, g, r, _] = color.to_le_bytes();
                    let expected = if cfg!(feature = "joinet-j13") && driver == b"act_fb" {
                        [b, g, r, 255]
                    } else {
                        [r, g, b, 255]
                    };
                    assert_eq!(&target[start..start + 4], &expected);
                }
            }
        }
    }

    #[cfg(feature = "joinet-j13")]
    #[test]
    fn j13_act_fb_preserves_the_selected_page_in_a_triple_buffer() {
        let (mut var, mut fix) = fixture();
        var.xres = 1024;
        var.yres = 600;
        var.xres_virtual = 1024;
        var.yres_virtual = 1800;
        fix.id[..6].copy_from_slice(b"act_fb");
        fix.line_length = 4096;
        fix.smem_len = fix.line_length * var.yres_virtual;
        for yoffset in [0, 600, 1200] {
            var.yoffset = yoffset;
            let layout = Layout::validate(&var, &fix).unwrap();
            let mut target = vec![0; fix.smem_len as usize];
            let source = vec![0xff; 1024 * 600 * 4];
            layout.copy_rgb(&mut target, &source, Rotation::R0).unwrap();
            let start = 4096 * yoffset as usize;
            assert!(target[..start].iter().all(|&v| v == 0));
            assert!(target[start..layout.mapped_len].iter().all(|&v| v == 0xff));
            assert!(target[layout.mapped_len..].iter().all(|&v| v == 0));
        }
        var.yoffset = 1201;
        assert!(Layout::validate(&var, &fix).is_err());
    }

    fn mapped_fixture(var:VarInfo,fix:FixInfo,rotation:Rotation)->Framebuffer {
        let layout=Layout::validate(&var,&fix).unwrap();
        let map_anon = if cfg!(target_os = "macos") { 0x1000 } else { 0x20 };
        let address=unsafe{mmap(std::ptr::null_mut(),layout.mapped_len,3,2 | map_anon,-1,0)};
        assert_ne!(address as isize,-1);
        let mapped=NonNull::new(address.cast()).unwrap();
        // /dev/null has no fb ioctl: an attempted modeset in either verified
        // frame would fail this test. No physical framebuffer is opened.
        Framebuffer{file:File::open("/dev/null").unwrap(),mapped,console:None,layout,var,
            path:"/dev/null",id:"fixture".into(),rotation,gpu_rotation:rotation,previous:Vec::new(),
            previous_rotation:None,turn_started:None,turn_frame:Vec::new()}
    }

    #[test]
    fn power_handoff_replaces_the_entire_saved_dashboard_before_gpu_exit() {
        use super::super::{native_splash,new_screen,PowerTransition};
        use std::{sync::mpsc,time::Instant};
        for (target,rotation) in [("poweroff",Rotation::R90),("reboot",Rotation::R270)] {
            let (mut var,fix)=fixture();
            var.yoffset=1024;
            let mut fb=mapped_fixture(var,fix,rotation);
            let (w,h)=fb.dimensions();
            let mut screen=new_screen(fb.file_clone().unwrap(),w,h);
            screen.pixels.fill(0x35);
            fb.present_spinner(&screen.pixels,(0,0,w,h),true).unwrap();
            let (frames,_)=mpsc::sync_channel(1);
            let (_,results)=mpsc::sync_channel(1);
            screen.gpu=Some(super::super::super::Gpu {child:None,frames,results,in_flight:false,
                app_pixels:None,pending_touch:None,vertices:Vec::new(),app_texture:Vec::new()});
            let now=Instant::now();
            let p=PowerTransition{target,began:now,submitted_after:Some(1)};
            p.prepare_restore(&mut screen,&mut fb,now).unwrap();
            assert!(screen.gpu.is_some());
            assert!(fb.previous_rotation.is_none());
            let mut expected=new_screen(fb.file_clone().unwrap(),w,h);
            native_splash::draw_system_spinner(&mut expected,0.,p.label());
            let mut reference=vec![0;fb.layout.mapped_len];
            fb.layout.copy_rgb(&mut reference,&expected.pixels,rotation).unwrap();
            let mapped=unsafe{std::slice::from_raw_parts(fb.mapped.as_ptr(),fb.layout.mapped_len)};
            assert!(mapped==reference,"stale pixels during {target}");
        }
    }

    #[test]
    fn boot_spinner_keeps_live_scanout_and_falls_back_to_a_real_commit_when_unverified() {
        let (var,fix)=fixture();
        let mut fb=mapped_fixture(var,fix,Rotation::R0);
        let mapped=fb.mapped;
        let pixel=|x:usize|unsafe{
            std::slice::from_raw_parts(mapped.as_ptr().add(x*4),4).to_vec()
        };
        let mut image=vec![0x3c;600*1024*4];
        fb.present_spinner(&image,(1,0,2,1),true).unwrap();
        assert_eq!(pixel(0),[0x3c,0x3c,0x3c,0xff]); // First frame paints all.
        image[..8].fill(0x72);
        fb.present_spinner(&image,(1,0,2,1),true).unwrap();
        assert_eq!(pixel(0),[0x3c,0x3c,0x3c,0xff]); // No overwrite beyond dirty bounds.
        assert_eq!(pixel(1),[0x72,0x72,0x72,0xff]);
        let errno = fb.present_spinner(&image,(1,0,2,1),false).unwrap_err().raw_os_error();
        // A sandboxed macOS preview can reject the Linux ioctl with EPERM
        // before /dev/null would report ENOTTY.
        assert!(errno == Some(25) || (cfg!(target_os = "macos") && errno == Some(1)));
    }

    #[test]
    fn linux_framebuffer_struct_layouts_match_native_abi() {
        assert_eq!(std::mem::size_of::<VarInfo>(), 160);
        assert_eq!(std::mem::size_of::<FixInfo>(), if std::mem::size_of::<usize>() == 4 { 68 } else { 80 });
    }

    #[test]
    fn measured_stride_rgba_and_nonzero_scanout_offsets_preserve_padding() {
        let (mut var, fix) = fixture();
        var.yoffset = 1024;
        let layout = Layout::validate(&var, &fix).unwrap();
        let mut target = vec![0xa5; layout.mapped_len];
        let mut source = vec![0; 600 * 1024 * 4];
        source[..4].copy_from_slice(&0x00123456u32.to_le_bytes());
        layout.copy_rgb(&mut target, &source, Rotation::R0).unwrap();
        assert_eq!(&target[2432 * 1024..2432 * 1024 + 4], &[0x12, 0x34, 0x56, 0xff]);
        assert!(target[..2432 * 1024].iter().all(|&b| b == 0xa5));
        assert!(target[2432 * 1024 + 2400..2432 * 1025].iter().all(|&b| b == 0xa5));
    }

    #[test]
    fn rgb565_uses_the_reported_channel_widths() {
        let (mut var, mut fix) = fixture();
        var.bits_per_pixel = 16;
        var.red = Bitfield { offset: 11, length: 5, msb_right: 0 };
        var.green = Bitfield { offset: 5, length: 6, msb_right: 0 };
        var.blue = Bitfield { offset: 0, length: 5, msb_right: 0 };
        var.transp = Bitfield::default();
        fix.line_length = 1200;
        let layout = Layout::validate(&var, &fix).unwrap();
        assert_eq!(layout.pack(0xff0000), 0xf800);
        assert_eq!(layout.pack(0x00ff00), 0x07e0);
        assert_eq!(layout.pack(0x0000ff), 0x001f);
    }

    #[test]
    fn rejects_overlap_out_of_bounds_unknown_visual_and_short_rows() {
        let (var, fix) = fixture();
        let mut wrong = var; wrong.green.offset = 0;
        assert!(Layout::validate(&wrong, &fix).is_err());
        wrong = var; wrong.yoffset = 2048;
        assert!(Layout::validate(&wrong, &fix).is_err());
        let mut bad_fix = fix; bad_fix.visual = 4;
        assert!(Layout::validate(&var, &bad_fix).is_err());
        bad_fix = fix; bad_fix.line_length = 2399;
        assert!(Layout::validate(&var, &bad_fix).is_err());
        bad_fix = fix; bad_fix.smem_len = 100;
        assert!(Layout::validate(&var, &bad_fix).is_err());
        wrong = var; wrong.xoffset = 1 << 30; wrong.xres_virtual = u32::MAX;
        assert!(Layout::validate(&wrong, &fix).is_err());
    }

    #[test]
    fn display_and_touch_rotations_are_inverses_in_all_corners() {
        for rotation in [Rotation::R0, Rotation::R90, Rotation::R180, Rotation::R270] {
            let (width, height) = rotation.logical_size(600, 1024);
            for (x, y) in [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1), (137, 315)] {
                let (px, py) = rotation.to_physical(x, y, 600, 1024);
                assert_eq!(rotation.from_physical(px, py, 600, 1024), (x, y));
            }
        }
    }

    #[test]
    fn landscape_policy_uses_only_opposite_sides_for_actual_scanout_geometry() {
        for (width,height) in [(600,1024),(1024,600)] {
            for requested in [Rotation::R0,Rotation::R90,Rotation::R180,Rotation::R270] {
                let first=requested.landscape(width,height);
                let other=first.opposite();
                let size=first.logical_size(width,height);
                assert!(size.0>size.1);
                assert_eq!(size,other.logical_size(width,height));
                assert_eq!(first,other.opposite());
            }
        }
        assert_eq!(Rotation::R0.landscape(600,1024),Rotation::R90);
        assert_eq!(Rotation::R180.landscape(600,1024),Rotation::R270);
    }
}
