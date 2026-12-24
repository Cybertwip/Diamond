use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

const BOARD: &str = "arduino:avr:mega:cpu=atmega2560";
const SKETCH: &str = include_str!("../hardware/firmware/RAM64/RAM64.ino");

fn cli() -> PathBuf {
    if let Some(path) = env::var_os("ARDUINO_CLI") {
        return path.into();
    }
    platform_cli()
}

#[cfg(windows)]
fn platform_cli() -> PathBuf {
    let bundled = r"Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe";
    let mut candidates = Vec::new();
    for root in ["ProgramFiles", "ProgramFiles(x86)"] {
        if let Some(dir) = env::var_os(root) {
            candidates.push(PathBuf::from(dir).join(bundled));
        }
    }
    if let Some(dir) = env::var_os("LOCALAPPDATA") {
        candidates.push(PathBuf::from(dir).join("Programs").join(bundled));
    }
    candidates
        .into_iter()
        .find(|path| path.is_file())
        .unwrap_or_else(|| "arduino-cli.exe".into())
}

#[cfg(unix)]
fn platform_cli() -> PathBuf {
    let bundled = "Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli";
    let home = PathBuf::from(env::var_os("HOME").unwrap_or_default());
    [
        PathBuf::from("/Applications").join(bundled),
        home.join("Applications").join(bundled),
        "/opt/homebrew/bin/arduino-cli".into(),
        "/usr/local/bin/arduino-cli".into(),
    ]
    .into_iter()
    .find(|path| path.is_file())
    .unwrap_or_else(|| "arduino-cli".into())
}

fn invoke(command: &mut Command) -> Result<String, String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let output = command.output().map_err(|e| {
        format!(
            "Cannot start {:?} ({e}). Install Arduino CLI or set ARDUINO_CLI.",
            command.get_program()
        )
    })?;
    let log = format!(
        "{}{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    if !output.status.success() {
        return Err(format!("Arduino CLI failed ({})\n{log}", output.status));
    }
    Ok(log)
}

// Stage the embedded sources independently of the launch directory.
pub fn program(port: Option<&str>) -> Result<String, String> {
    let dir = tempfile::tempdir().map_err(|e| e.to_string())?;
    let sketch = dir.path().join("RAM64");
    let build = dir.path().join("build");
    fs::create_dir(&sketch)
        .and_then(|_| fs::write(sketch.join("RAM64.ino"), SKETCH))
        .map_err(|e| format!("Cannot prepare firmware ({e})"))?;

    let tool = cli();
    let mut log = invoke(
        Command::new(&tool)
            .env("ARDUINO_BUILD_CACHE_PATH", dir.path().join("cache"))
            .args(["compile", "--no-color", "--fqbn", BOARD])
            .arg("--build-path")
            .arg(&build)
            .arg(&sketch),
    )?;
    if let Some(port) = port {
        log.push_str(&invoke(
            Command::new(tool)
                .args([
                    "upload",
                    "--no-color",
                    "--verify",
                    "--fqbn",
                    BOARD,
                    "--port",
                    port,
                ])
                .arg("--build-path")
                .arg(build)
                .arg(sketch),
        )?);
    }
    Ok(log)
}
