use std::{env, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    match env::var("CARGO_CFG_TARGET_OS").as_deref() {
        Ok("macos") => {
            println!("cargo:rerun-if-changed=native/mac.m");
            cc::Build::new()
                .file("native/mac.m")
                .flag("-fobjc-arc")
                .compile("stream_native");
            println!("cargo:rustc-link-lib=framework=GameController");
            println!("cargo:rustc-link-lib=framework=Foundation");
        }
        Ok("linux") => {
            println!("cargo:rerun-if-changed=native/linux.c");
            cc::Build::new()
                .file("native/linux.c")
                .compile("stream_native");
            println!("cargo:rustc-link-lib=dl");
        }
        _ => {}
    }
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    for input in [
        "windows/panel.rc",
        "windows/panel.manifest",
        "assets/diamond.ico",
    ] {
        println!("cargo:rerun-if-changed={input}");
    }
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let msvc = env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc");
    let resource = out.join(if msvc { "panel.res" } else { "panel.o" });
    let mut compiler = if msvc {
        let mut cmd = Command::new("rc.exe");
        cmd.args(["/nologo", "/fo"])
            .arg(&resource)
            .arg("windows/panel.rc");
        // Use the manifest embedded in panel.rc instead of the linker's default.
        println!("cargo:rustc-link-arg-bin=diamond-stream=/MANIFEST:NO");
        cmd
    } else {
        println!("cargo:rerun-if-env-changed=WINDRES");
        let mut cmd = Command::new(env::var_os("WINDRES").unwrap_or_else(|| {
            if cfg!(windows) {
                "windres".into()
            } else {
                "x86_64-w64-mingw32-windres".into()
            }
        }));
        cmd.args(["-I", ".", "-i", "windows/panel.rc", "-O", "coff", "-o"])
            .arg(&resource);
        cmd
    };
    let status = compiler
        .status()
        .unwrap_or_else(|e| panic!("Cannot run {compiler:?}: {e}"));
    assert!(status.success(), "Compiling Windows resources failed");
    println!(
        "cargo:rustc-link-arg-bin=diamond-stream={}",
        resource.display()
    );
}
