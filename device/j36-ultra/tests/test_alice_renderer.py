#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise dashboard artwork, Alice geometry, shaders and versioned GPU startup.

Host-only tests: Rust and Mesa EGL/GLES2 suffice; no display/device is opened.
The mesh preview uses the production CPU rasterizer, not a reimplementation.
"""
from __future__ import annotations
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

J36 = Path(__file__).resolve().parents[1]
ROOT = J36.parents[1]
DASHBOARD = J36 / "rust/src/bin/dashboard.rs"


def artwork_atlas():
    neo = (J36 / "assets/ui/neogeo-icon.rgba").read_bytes()
    alice = (J36 / "assets/ui/alice-icon.rgba").read_bytes()
    assert len(neo) == 256 * 256 * 4 and len(alice) == 128 * 128 * 4
    return neo + b"".join(alice[i:i+512] + bytes(512) for i in range(0, len(alice), 512))


def function(source, name):
    start = source.index("fn " + name + "(")
    left = source.index("{", start)
    depth = 1
    for end in range(left + 1, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if not depth:
            return source[start:end + 1]
    raise ValueError("unterminated Rust function " + name)


def shader(source, kind, material=None):
    # J13 selects its fragment shader from a table of adjacent C literals.
    literal = r'"(?:[^"\\]|\\.)*"'
    prefix = (r'\[' + re.escape(material) + r'\]\s*=' if material else
              r'(?:shader\(|attach\(p,)GL_' + kind + r'_SHADER,')
    match = re.search(prefix + r'((?:\s*' + literal + r')+)', source)
    if not match:
        raise ValueError(f"production shader not found for {material or kind}")
    return "".join(json.loads(part) for part in re.findall(literal, match[1])).encode()


class GLES:
    """A tiny surfaceless context for actual production GLSL pixel checks."""
    def __init__(self):
        self.e = C.CDLL("libEGL.so.1")
        self.g = C.CDLL("libGLESv2.so.2")
        self.call(self.e, "eglGetProcAddress", C.c_void_p, [C.c_char_p])
        address = self.e.eglGetProcAddress(b"eglGetPlatformDisplayEXT")
        if not address:
            raise RuntimeError("surfaceless EGL unavailable")
        platform = C.CFUNCTYPE(C.c_void_p, C.c_uint, C.c_void_p, C.POINTER(C.c_int))(address)
        self.display = platform(0x31DD, None, None)  # EGL_PLATFORM_SURFACELESS_MESA
        self.call(self.e, "eglInitialize", C.c_uint, [C.c_void_p, C.c_void_p, C.c_void_p])
        if not self.e.eglInitialize(self.display, None, None):
            raise RuntimeError("cannot initialize host surfaceless EGL")
        self.call(self.e, "eglBindAPI", C.c_uint, [C.c_uint])(0x30A0)
        self.call(self.e, "eglChooseConfig", C.c_uint, [C.c_void_p, C.POINTER(C.c_int), C.POINTER(C.c_void_p), C.c_int, C.POINTER(C.c_int)])
        attrs = (C.c_int * 15)(0x3033, 1, 0x3040, 4, 0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8, 0x3025, 0, 0x3038)
        config, count = C.c_void_p(), C.c_int()
        if not self.e.eglChooseConfig(self.display, attrs, C.byref(config), 1, C.byref(count)) or not count.value:
            raise RuntimeError("no host EGL RGBA8 pbuffer config")
        self.call(self.e, "eglCreateContext", C.c_void_p, [C.c_void_p, C.c_void_p, C.c_void_p, C.POINTER(C.c_int)])
        self.context = self.e.eglCreateContext(self.display, config, None, (C.c_int * 3)(0x3098, 2, 0x3038))
        self.call(self.e, "eglCreatePbufferSurface", C.c_void_p, [C.c_void_p, C.c_void_p, C.POINTER(C.c_int)])
        self.surface = self.e.eglCreatePbufferSurface(self.display, config, (C.c_int * 5)(0x3057, 8, 0x3056, 8, 0x3038))
        self.call(self.e, "eglMakeCurrent", C.c_uint, [C.c_void_p] * 4)
        if not self.context or not self.surface or not self.e.eglMakeCurrent(self.display, self.surface, self.surface, self.context):
            raise RuntimeError("cannot bind host GLES2 context")
        signatures = {
            "glCreateShader": (C.c_uint, [C.c_uint]),
            "glShaderSource": (None, [C.c_uint, C.c_int, C.POINTER(C.c_char_p), C.c_void_p]),
            "glCompileShader": (None, [C.c_uint]),
            "glGetShaderiv": (None, [C.c_uint, C.c_uint, C.POINTER(C.c_int)]),
            "glGetShaderInfoLog": (None, [C.c_uint, C.c_int, C.c_void_p, C.c_void_p]),
            "glCreateProgram": (C.c_uint, []), "glAttachShader": (None, [C.c_uint, C.c_uint]),
            "glBindAttribLocation": (None, [C.c_uint, C.c_uint, C.c_char_p]),
            "glLinkProgram": (None, [C.c_uint]),
            "glGetProgramiv": (None, [C.c_uint, C.c_uint, C.POINTER(C.c_int)]),
            "glUseProgram": (None, [C.c_uint]),
            "glGetUniformLocation": (C.c_int, [C.c_uint, C.c_char_p]),
            "glUniform1i": (None, [C.c_int, C.c_int]),
            "glUniform2f": (None, [C.c_int, C.c_float, C.c_float]),
            "glGenTextures": (None, [C.c_int, C.POINTER(C.c_uint)]),
            "glActiveTexture": (None, [C.c_uint]), "glBindTexture": (None, [C.c_uint, C.c_uint]),
            "glTexParameteri": (None, [C.c_uint, C.c_uint, C.c_int]),
            "glTexImage2D": (None, [C.c_uint, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint, C.c_uint, C.c_void_p]),
            "glEnable": (None, [C.c_uint]), "glDisable": (None, [C.c_uint]),
            "glBlendFunc": (None, [C.c_uint, C.c_uint]),
            "glViewport": (None, [C.c_int] * 4),
            "glEnableVertexAttribArray": (None, [C.c_uint]),
            "glVertexAttribPointer": (None, [C.c_uint, C.c_int, C.c_uint, C.c_ubyte, C.c_int, C.c_void_p]),
            "glDrawArrays": (None, [C.c_uint, C.c_int, C.c_int]),
            "glClearColor": (None, [C.c_float] * 4), "glClear": (None, [C.c_uint]),
            "glReadPixels": (None, [C.c_int] * 4 + [C.c_uint, C.c_uint, C.c_void_p]),
            "glGetError": (C.c_uint, []),
        }
        for name, (result, args) in signatures.items():
            self.call(self.g, name, result, args)

    @staticmethod
    def call(lib, name, result, args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    def program(self, vertex, fragment, tag=0.):
        p = self.g.glCreateProgram()
        for kind, source in [(0x8B31, vertex), (0x8B30, fragment)]:
            ident = self.g.glCreateShader(kind)
            text = C.c_char_p(source)
            self.g.glShaderSource(ident, 1, C.byref(text), None)
            self.g.glCompileShader(ident)
            ok = C.c_int()
            self.g.glGetShaderiv(ident, 0x8B81, C.byref(ok))
            if not ok.value:
                log = C.create_string_buffer(2048)
                self.g.glGetShaderInfoLog(ident, len(log), None, log)
                raise AssertionError(log.value.decode())
            self.g.glAttachShader(p, ident)
        for index, name in enumerate([b"pos", b"color", b"uv", b"opacity"]):
            self.g.glBindAttribLocation(p, index, name)
        self.g.glLinkProgram(p)
        ok = C.c_int()
        self.g.glGetProgramiv(p, 0x8B82, C.byref(ok))
        if not ok.value:
            raise AssertionError("production shader program failed to link")
        self.g.glUseProgram(p)
        self.g.glUniform1i(self.g.glGetUniformLocation(p, b"turn"), 1)
        self.g.glUniform2f(self.g.glGetUniformLocation(p, b"flip"), 1., -1.)
        self.g.glUniform2f(self.g.glGetUniformLocation(p, b"tag"), tag, 0.)
        for unit, uniform, width, height, fmt, pixels in [
            (0, b"glyphs", 4, 4, 0x1906, bytes([128]) * 16),
            (1, b"artwork", 256, 384, 0x1908, artwork_atlas()),
        ]:
            texture = C.c_uint()
            self.g.glGenTextures(1, C.byref(texture))
            self.g.glActiveTexture(0x84C0 + unit)
            self.g.glBindTexture(0x0DE1, texture)
            for param, value in [(0x2800, 0x2601), (0x2801, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)]:
                self.g.glTexParameteri(0x0DE1, param, value)
            data = C.create_string_buffer(pixels)
            self.g.glTexImage2D(0x0DE1, 0, fmt, width, height, 0, fmt, 0x1401, data)
            self.g.glUniform1i(self.g.glGetUniformLocation(p, uniform), unit)
        self.g.glEnable(0x0BE2)
        self.g.glBlendFunc(0x0302, 0x0303)
        self.g.glDisable(0x0BD0)
        self.g.glViewport(0, 0, 8, 8)

    def pixel(self, uv, color=(1., 1., 1.), alpha=1.):
        data = []
        for x, y in [(-1., -1.), (1., -1.), (1., 1.), (-1., -1.), (1., 1.), (-1., 1.)]:
            data.extend([x, y, 0., 1., *color, *uv, alpha])
        vertices = (C.c_float * len(data))(*data)
        for index, size, offset in [(0, 4, 0), (1, 3, 16), (2, 2, 28), (3, 1, 36)]:
            self.g.glEnableVertexAttribArray(index)
            self.g.glVertexAttribPointer(index, size, 0x1406, 0, 40, C.byref(vertices, offset))
        self.g.glClearColor(0., 0., 0., 1.)
        self.g.glClear(0x4000)
        self.g.glDrawArrays(4, 0, 6)
        output = (C.c_ubyte * 4)()
        self.g.glReadPixels(4, 4, 1, 1, 0x1908, 0x1401, output)
        if self.g.glGetError():
            raise AssertionError("GL error while drawing production artwork shader")
        return list(output)[:3]

    def close(self):
        self.e.eglMakeCurrent(self.display, None, None, None)
        self.call(self.e, "eglDestroySurface", C.c_uint, [C.c_void_p, C.c_void_p])(self.display, self.surface)
        self.call(self.e, "eglDestroyContext", C.c_uint, [C.c_void_p, C.c_void_p])(self.display, self.context)
        self.call(self.e, "eglTerminate", C.c_uint, [C.c_void_p])(self.display)


class AliceRenderer(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg unavailable")
    def test_neogeo_matches_original_launcher_icon(self):
        pixels = subprocess.check_output([
            "ffmpeg", "-v", "error", "-nostdin", "-i", ROOT / "apps/neogeo/art/logo.ico",
            "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1",
        ])
        self.assertEqual(hashlib.sha256(pixels).digest(),
                         hashlib.sha256((J36 / "assets/ui/neogeo-icon.rgba").read_bytes()).digest())

    def test_real_gles_font_flat_and_colored_texture_pixels_on_all_boards(self):
        try:
            gl = GLES()
        except (OSError, RuntimeError) as error:
            self.skipTest(str(error))
        try:
            rgba = (J36 / "assets/ui/alice-icon.rgba").read_bytes()
            # Include a translucent edge, an opaque interior and transparent outside.
            samples = [next(i for i in range(0, len(rgba), 4) if 60 < rgba[i+3] < 190),
                       next(i for i in range(0, len(rgba), 4) if rgba[i+3] > 250), 0]
            neo = (J36 / "assets/ui/neogeo-icon.rgba").read_bytes()
            for path in [J36 / "tools/mali-render.c", ROOT / "device/alcatel-9006w/runtime/gpu-render.c",
                         ROOT / "device/joinet-j13/runtime/pvr-render.c"]:
                with self.subTest(board=path.parent.parent.name):
                    source = path.read_text()
                    vertex = shader(source, "VERTEX")
                    split = path.name == "pvr-render.c"
                    gl.program(vertex, shader(source, "FRAGMENT", "SOLID" if split else None))
                    self.assertEqual(gl.pixel((-1., -1.), (1., 0., 0.)), [255, 0, 0])
                    if split:
                        gl.program(vertex, shader(source, "FRAGMENT", "GLYPH"))
                    self.assertLessEqual(abs(gl.pixel((.5, .5), (0., 1., 0.))[1] - 128), 1)
                    if split:
                        gl.program(vertex, shader(source, "FRAGMENT", "TEXTURED"), tag=2.)
                    # Opaque points in the yellow and blue portions of the original mark.
                    for x, y in [(52, 86), (87, 188)]:
                        at = (y * 256 + x) * 4
                        expected = list(neo[at:at+3])
                        self.assertGreater(max(expected), 180)
                        got = gl.pixel((2.+(x+.5)/256, (y+.5)/384))
                        self.assertTrue(all(abs(a-b) <= 2 for a, b in zip(got, expected)), (got, expected))
                    for at in samples:
                        x, y = at // 4 % 128, at // 4 // 128
                        got = gl.pixel((2.+(x+.5)/256, (256+y+.5)/384), (.8, .8, .8))
                        expected = [round(v * .8 * rgba[at+3]/255) for v in rgba[at:at+3]]
                        self.assertTrue(all(abs(a-b) <= 2 for a, b in zip(got, expected)), (got, expected, x, y))
        finally:
            gl.close()

    def test_production_mesh_and_gpu_startup(self):
        rustc = os.environ.get("RUSTC") or shutil.which("rustc")
        if not rustc:
            self.skipTest("Rust compiler unavailable")
        source = DASHBOARD.read_text()
        mesh = J36 / "rust/src/alice_mesh.rs"
        home = (J36 / "rust/src/home_scene.rs").read_text()
        methods = "\n".join(function(source, n) for n in ("pixel", "blend_pixel", "shaded_triangle", "shaded_triangle_layer"))
        harness = '''#![allow(dead_code)]
use std::{fs,io::{self,Read,Write},os::fd::OwnedFd,os::unix::net::UnixStream,
process::{Command,Child,Stdio},sync::mpsc,thread,time::{Duration,Instant}};
type Point=[f32;3];
const FONT_ATLAS:&[u8]=&[0;1024*1024];
struct Screen{width:usize,height:usize,stride:usize,pixels:Vec<u8>,gpu:Option<Gpu>}
'''
        harness += source[source.index('const PVR_PROTOCOL:'):source.index('\n}', source.index('struct Gpu {'))+2] + '\n'
        harness += function(source, "blend") + "\n"
        harness += f'#[path={json.dumps(str(mesh.with_name("artwork.rs")))}] mod artwork;\n'
        harness += f'#[path={json.dumps(str(mesh))}] mod alice_mesh;\n'
        depth = home[home.index("pub(super) struct MeshDepth"):home.index("impl Model {")]
        harness += 'mod home_scene {pub(crate) use super::artwork;\n' + depth + '}\n'
        gpu_methods = "\n".join(function(source, n) for n in ("spawn", "vertex", "model_vertex", "pack_model_vertex", "pack_vertex"))
        harness += "impl Screen {" + methods + "}\nimpl Gpu {" + gpu_methods + "}\n"
        harness += '''
mod translucent_seam {use super::*;use super::artwork::ALICE;
#[test] fn shared_edges_have_exactly_one_owner_in_both_windings(){
 const SIDE:usize=128;\n let at=ALICE.rgba.chunks_exact(4).position(|p|p[3]>80&&p[3]<160).unwrap();
 let uv=[(at%SIDE) as f32/SIDE as f32+0.5/SIDE as f32,(at/SIDE) as f32/SIDE as f32+0.5/SIDE as f32];
 let tex=ALICE.sample(uv[0],uv[1]);
 let rgb=tex[..3].iter().fold(0u32,|rgb,v|(rgb<<8)|(v*255.).round() as u32);
 let expected=blend(0,rgb,tex[3]).to_le_bytes();
 for reverse in [false,true] {
  // Fractional corners match the 720p carousel's centered icon.
  let mut screen=Screen{width:322,height:322,stride:1288,pixels:vec![0;322*1288],gpu:None};
  let (lo,hi)=(0.2,321.8);
  for mut p in [[(lo,lo),(hi,lo),(hi,hi)],[(hi,hi),(lo,hi),(lo,lo)]] {
   if reverse {p.swap(0,1);}
   ALICE.triangle(&mut screen,p,[uv;3]);
  }
  for p in screen.pixels.chunks_exact(4){assert_eq!(p,expected,"shared-edge alpha coverage");}
 }
}}
'''
        harness += '''
#[test] fn actual_mesh_renders_a_transparent_colored_relief(){
 let mut screen=Screen{width:384,height:384,stride:384*4,pixels:vec![0;384*384*4],gpu:None};
 for pixel in screen.pixels.chunks_exact_mut(4){pixel.copy_from_slice(&0x182232u32.to_le_bytes());}
 alice_mesh::Relief::new().draw(&mut screen,192.,192.,360.,0.6);
 let changed=screen.pixels.chunks_exact(4).filter(|p|*p!=0x182232u32.to_le_bytes()).count();
 assert!(changed>30000 && changed<100000,"visible opaque area: {changed}");
 if let Ok(path)=std::env::var("ALICE_PREVIEW") {
   let mut file=fs::File::create(path).unwrap();file.write_all(b"P6\\n384 384\\n255\\n").unwrap();
   for p in screen.pixels.chunks_exact(4){file.write_all(&[p[2],p[1],p[0]]).unwrap();}
 }
}
#[test] fn actual_handshake_rejects_old_workers_and_uploads_texture_once(){
 for version in [7u8,8,9,10,11,12] {
   let py=format!("import sys,hashlib; r=sys.stdin.buffer; w=sys.stdout.buffer; assert len(r.read(1048576))==1048576; w.write(bytes([{version}])); w.flush(); data=r.read(256*384*4); assert hashlib.sha256(data).hexdigest()=='TEXTURE_HASH'; w.write(bytes([1])); w.flush(); count=int.from_bytes(r.read(4),'little'); assert count==3; assert len(r.read(120))==120; w.write(bytes([1])); w.flush()");
   let mut cmd=Command::new("python3");cmd.args(["-c",&py]);cmd.stderr(Stdio::null());
   let result=Gpu::spawn(cmd,if version<10 {version+3}else{version});
   if version<10 {assert!(result.is_err());continue;}
   let mut gpu=result.unwrap();gpu.frames.send(GpuPacket{vertices:vec![0;120],surface:Vec::new()}).unwrap();
   gpu.results.recv_timeout(Duration::from_secs(3)).unwrap().0.unwrap();
   assert!(gpu.child.take().unwrap().wait().unwrap().success());
 }
}
'''.replace("TEXTURE_HASH", hashlib.sha256(artwork_atlas()).hexdigest())
        with tempfile.TemporaryDirectory(prefix="diamond-alice-test-") as directory:
            test = Path(directory) / "test.rs"
            binary = Path(directory) / "test"
            test.write_text(harness)
            subprocess.run([rustc, "--edition=2021", "--test", "-O", str(test), "-o", str(binary)], check=True, capture_output=True, text=True)
            result = subprocess.run([str(binary), "--test-threads=1"], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
