// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
use super::*;
use crate::{lan, ui};
use egui::Color32;
use std::{io::Cursor, process::Command};

#[test]
fn wifi_takes_priority_after_pairing_unless_usb_was_chosen() {
    let ip = "192.168.0.22".parse().unwrap();
    let usb = Source::Usb("ACM0".into());
    let wifi = Source::Lan(ip);
    let scan = |has_key| crate::ordered_sources(vec!["ACM0".into()], vec![ip], has_key);
    assert_eq!(scan(false), [usb.clone(), wifi.clone()]);
    let sources = scan(true);
    assert_eq!(sources, [wifi.clone(), usb.clone()]);
    let mut chosen = false;
    assert_eq!(crate::source_index(&sources, Some(&usb), &mut chosen), 0);
    chosen = true;
    assert_eq!(crate::source_index(&sources, Some(&usb), &mut chosen), 1);
    assert!(chosen);
    assert_eq!(
        crate::source_index(&sources[..1], Some(&usb), &mut chosen),
        0
    );
    assert!(!chosen);
    assert_eq!(crate::source_index(&[], Some(&wifi), &mut chosen), 0);
    assert_eq!(
        crate::ordered_sources(vec!["ACM0".into()], vec![], true),
        [usb]
    );
}

#[test]
fn frame_rates_can_change_in_place() {
    let session = Session::default();
    assert_eq!(session.latest.lock().unwrap().rate, FrameRate::Fps30);
    for (rate, fps) in FrameRate::ALL.into_iter().zip([24, 30, 60]) {
        session.set_rate(rate);
        let period = session.latest.lock().unwrap().rate.period();
        assert!((period.as_secs_f64() * fps as f64 - 1.).abs() < 0.000001);
        assert!(!session.cancelled());
    }
}

#[test]
fn live_panel_has_only_fps_in_footer_and_a_fixed_single_display() {
    let ctx = egui::Context::default();
    ui::theme(&ctx);
    let mut panel = ui::Panel {
        displays: vec!["This screen".into()],
        display: 1, // a previously selected monitor was unplugged
        live: true,
        sending: true,
        fps: Some(29.6),
        ..Default::default()
    };
    let render = |panel: &mut ui::Panel, events| {
        let mut action = None;
        let output = ctx.run(
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(816., 580.),
                )),
                events,
                ..Default::default()
            },
            |ctx| {
                action = panel.show(ctx, egui::TextureId::User(1));
            },
        );
        let mut text = Vec::new();
        for s in output.shapes {
            if let egui::Shape::Text(t) = s.shape {
                text.push((
                    t.galley.text().to_string(),
                    t.visual_bounding_rect().center(),
                ));
            }
        }
        (action, text)
    };
    let (_, text) = render(&mut panel, vec![]);
    assert_eq!(panel.display, 0);
    let footer: Vec<_> = text
        .iter()
        .filter(|(_, p)| p.y > 529.)
        .map(|(s, _)| s.as_str())
        .collect();
    assert_eq!(footer, ["29.6 FPS"]);
    for label in ["This screen", "24 FPS", "30 FPS", "60 FPS"] {
        assert!(text.iter().any(|(s, _)| s == label), "{text:?}");
    }
    let pos = text.iter().find(|(s, _)| s == "60 FPS").unwrap().1;
    let pointer = |pressed| egui::Event::PointerButton {
        pos,
        button: egui::PointerButton::Primary,
        pressed,
        modifiers: egui::Modifiers::default(),
    };
    render(
        &mut panel,
        vec![egui::Event::PointerMoved(pos), pointer(true)],
    );
    let (action, _) = render(&mut panel, vec![pointer(false)]);
    assert!(matches!(action, Some(ui::Action::Rate(FrameRate::Fps60))));
}

#[test]
fn display_preserves_aspect_and_center() {
    for size in [(1920., 1080.), (640., 480.), (480., 800.)] {
        let bounds = egui::Rect::from_min_size(egui::pos2(42., 7.), egui::vec2(size.0, size.1));
        let picture = ui::fit(bounds);
        assert!(bounds.contains_rect(picture));
        assert_eq!(picture.center(), bounds.center());
        assert_eq!(picture.width() * 3., picture.height() * 4.);
    }
    let (_, icon) = crate::icon().unwrap();
    assert_eq!(icon.size, [128, 128]);
}

struct Bridge {
    input: Cursor<Vec<u8>>,
    sent: Vec<u8>,
}

impl Read for Bridge {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let len = buf.len().min(7);
        self.input.read(&mut buf[..len])
    }
}

impl Write for Bridge {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.sent.write(buf)
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Bridge {
    fn reply(&mut self, version: u8, bytes: &[u8]) {
        let buf = self.input.get_mut();
        writeln!(buf, "MIXDBG/{version} OK {}", bytes.len()).unwrap();
        buf.extend(bytes);
    }
}

#[test]
fn usb_pairing_and_fragmented_capture() -> Result<()> {
    let Ok(fixture) = env::var("DIAMOND_STREAM_FIXTURE") else {
        return Ok(());
    };
    let data = fs::read(fixture)?;
    let mut bridge = Bridge {
        input: Cursor::new(Vec::new()),
        sent: Vec::new(),
    };
    for text in [
        "Diamond J36 debug 1\n",
        "pair-v1 video-dvf1\n",
        &"ab".repeat(32),
        "unpaired\n",
        "pending\n",
        "paired for this boot\n",
    ] {
        bridge.reply(1, text.as_bytes());
    }
    let first = 16 + u32::from_le_bytes(data[8..12].try_into()?) as usize;
    bridge.reply(2, &data[..first]);
    bridge.reply(2, &[]);
    bridge.reply(2, &data[first..]);
    let dir = tempfile::tempdir()?;
    let session = Session::default();
    session.stream(&mut bridge, None, dir.path(), &|| {
        let mut state = session.latest.lock().unwrap();
        if let Some(image) = state.image.take() {
            assert_eq!(image[(0, 0)], Color32::RED);
            if image[(639, 479)] == Color32::WHITE {
                assert_eq!(image[(33, 17)], Color32::from_rgb(0, 255, 255));
                session.stop();
            }
        }
    })?;
    let key = identity(dir.path())?;
    let proof = key.sign("diamond-usb", HashAlg::Sha512, &[0xab; 32])?;
    let public = key.public_key().key_data().ed25519().unwrap();
    let commands = String::from_utf8(bridge.sent)?;
    assert!(commands.contains(&format!(
        "MIXDBG/1 prove {} {}\n",
        hex::encode(public.0),
        hex::encode(proof.signature_bytes())
    )));
    assert!(commands.ends_with("MIXDBG/1 pair Diamond Stream\nMIXDBG/1 pair-result\nMIXDBG/2 VIDEO\nMIXDBG/2 VIDEO-NEXT\nMIXDBG/2 VIDEO-NEXT\n"));
    Ok(())
}

#[test]
fn bad_greeting_cannot_trigger_enrollment() {
    let mut bridge = Bridge {
        input: Cursor::new(Vec::new()),
        sent: Vec::new(),
    };
    bridge.reply(1, b"other device\n");
    let tmp = tempfile::tempdir().unwrap();
    assert!(Session::default()
        .stream(&mut bridge, None, tmp.path(), &|| {})
        .is_err());
    assert_eq!(bridge.sent, b"MIXDBG/1 hello\n");
    assert!(!tmp.path().join("id_ed25519").exists());
}

// Keep a real diamond-debug transfer lease on a virtual serial port across
// Wi-Fi startup. The first video frame triggers a concurrent USB request.
#[cfg(unix)]
fn busy_bridge(base: &Path) -> Result<Mutex<std::process::Child>> {
    use std::process::Stdio;
    let mut child = Command::new("python3")
        .args(["-B", "-u", "bridge_fixture.py"])
        .env("XDG_CONFIG_HOME", base)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut ready = [0];
    child.stdout.take().unwrap().read_exact(&mut ready)?;
    assert_eq!(ready, [b'1']);
    Ok(Mutex::new(child))
}

#[test]
fn tls_video_with_real_service_and_revocation() -> Result<()> {
    if env::var_os("DIAMOND_STREAM_ENCODER").is_none() {
        return Ok(());
    }
    let dir = tempfile::tempdir()?;
    let root = dir.path().join("diamond-debug");
    fs::create_dir(&root)?;
    let key = identity(&root)?;
    let public = key.public_key().key_data().ed25519().unwrap();
    let mut fixture = Command::new("go")
        .current_dir("../../device/common/ota-client")
        .args([
            "test",
            "-count=1",
            "-run",
            "^(TestRustStream|TestVideoDiscovery)$",
        ])
        .env("DIAMOND_STREAM_TEST_DIR", dir.path())
        .env("DIAMOND_STREAM_TEST_KEY", hex::encode(public.0))
        .spawn()?;
    let address = dir.path().join("address");
    let deadline = Instant::now() + Duration::from_secs(90);
    while !address.is_file() {
        if fixture.try_wait()?.is_some() {
            return Err("LAN fixture failed to start".into());
        }
        if Instant::now() > deadline {
            let _ = fixture.kill();
            let _ = fixture.wait();
            return Err("LAN fixture timed out".into());
        }
        thread::sleep(Duration::from_millis(50));
    }
    let addr = fs::read_to_string(address)?.parse::<std::net::SocketAddr>()?;
    assert!(addr.ip().is_loopback());
    let unknown = PrivateKey::random(&mut OsRng, Algorithm::Ed25519)?;
    let err = lan::connect(addr, &unknown)
        .err()
        .ok_or("accepted an unknown key")?;
    assert!(err.to_string().contains("approval"), "{err}");
    let mut stream = lan::connect(addr, &key)?;
    let mut rx = Decoder::new();
    let mut buf = Vec::new();
    assert_eq!(lan::capabilities(&stream), (true, true));
    lan::next(&mut stream, None, &mut buf)?;
    assert_eq!(
        rx.decode(audio::split(&buf).unwrap().0).unwrap()[(33, 17)],
        Color32::RED
    );
    lan::next(&mut stream, Some([16, 0, 0, 0, 129, 0, 0, 0]), &mut buf)?;
    assert!(audio::split(&buf).unwrap().0.is_empty());
    lan::next(&mut stream, None, &mut buf)?;
    assert_eq!(
        rx.decode(audio::split(&buf).unwrap().0).unwrap()[(33, 17)],
        Color32::from_rgb(0, 255, 255)
    );
    assert!(lan::next(&mut stream, Some([0; 8]), &mut buf).is_err());
    #[cfg(unix)]
    let bridge = busy_bridge(dir.path())?;
    let session = Session::default();
    session.set_rate(FrameRate::Fps24);
    let trace = dir.path().join("pad.bin");
    let before = fs::read(&trace)?;
    assert_eq!(before.len(), 8); // one legacy controller report
    let live = session.run_lan(&root, addr, &|| {
        let image = session.latest.lock().unwrap().image.take().unwrap();
        if image[(639, 479)] == Color32::WHITE {
            fs::write(dir.path().join("revoked"), b"").unwrap();
            return;
        }
        #[cfg(unix)]
        {
            let mut usb = bridge.lock().unwrap();
            usb.stdin.take().unwrap().write_all(b"1").unwrap();
            assert!(usb.wait().unwrap().success());
        }
        // Stall the video consumer deliberately. Each report must reach
        // the actual C helper before we let the next pull happen.
        let mut expected = before.clone();
        for report in [[32, 0, 0, 0, 0, 127, 0, 0], [0; 8]] {
            let start = Instant::now();
            session.share(Some(report), false);
            expected.extend_from_slice(&report);
            while fs::read(&trace).unwrap() != expected {
                assert!(start.elapsed() < Duration::from_secs(1));
                thread::sleep(Duration::from_micros(200));
            }
            eprintln!(
                "Control reached the loopback helper in {:?}",
                start.elapsed()
            );
        }
        session.share(None, false);
    });
    assert!(live.is_err(), "a revoked controller continued streaming");
    assert!(fixture.wait()?.success());
    Ok(())
}

// Use the real Linux gadget with a virtual tty and a throwaway OpenSSH key.
// The Python fixture enrolls it through diamond-debug before starting us.
#[cfg(target_os = "linux")]
#[test]
fn linux_usb_service() -> Result<()> {
    if let Ok(port) = env::var("DIAMOND_STREAM_TEST_PTY") {
        assert!(port.starts_with("/dev/pts/"));
        let session = Session::default();
        session.run(Source::Usb(port), &|| {
            let state = session.latest.lock().unwrap();
            assert!(state.pairing.is_none(), "already paired by diamond-debug");
            if let Some(image) = &state.image {
                assert!(image.pixels.iter().all(|p| *p == Color32::GREEN));
                session.stop();
            }
        })?;
        assert!(session.cancelled());
    } else {
        let result = Command::new("python3")
            .args(["-B", "usb_fixture.py"])
            .arg(env::current_exe()?)
            .status()?;
        assert!(result.success());
    }
    Ok(())
}

#[test]
fn usb_av_with_controls_and_audio_only_packets() -> Result<()> {
    let Ok(fixture) = env::var("DIAMOND_STREAM_FIXTURE") else {
        return Ok(());
    };
    let data = fs::read(fixture)?;
    let first = 16 + u32::from_le_bytes(data[8..12].try_into()?) as usize;
    let mut bridge = Bridge {
        input: Cursor::new(Vec::new()),
        sent: Vec::new(),
    };
    for text in [
        "Diamond J36 debug 1\n",
        "pair-v1 video-dvf1 video-av1 video-pad1\n",
        &"ab".repeat(32),
        "trusted\n",
    ] {
        bridge.reply(1, text.as_bytes());
    }
    for video in [&data[..first], &[][..], &data[first..]] {
        let mut av = (video.len() as u32).to_le_bytes().to_vec();
        av.extend_from_slice(&48000u32.to_le_bytes());
        av.extend_from_slice(video);
        av.extend_from_slice(&[0, 128, 255, 127]);
        bridge.reply(2, &av);
    }
    let session = Session::default();
    session.latest.lock().unwrap().muted = true;
    let dir = tempfile::tempdir()?;
    session.stream(&mut bridge, None, dir.path(), &|| {
        let mut update = session.latest.lock().unwrap();
        assert!(update.supports_pad && update.supports_audio);
        if update
            .image
            .take()
            .is_some_and(|im| im[(639, 479)] == Color32::WHITE)
        {
            session.stop();
        } else {
            update.input.set(Some([16, 0, 0, 0, 129, 0, 0, 0]));
        }
    })?;
    let sent = String::from_utf8(bridge.sent)?;
    assert!(sent.ends_with("MIXDBG/2 VIDEO-AV\nMIXDBG/2 VIDEO-AV-NEXT 1000000081000000\nMIXDBG/2 VIDEO-AV-NEXT 1000000081000000\n"));
    Ok(())
}

#[test]
fn usb_duplex_reports_during_video_stalls() -> Result<()> {
    let Ok(fixture) = env::var("DIAMOND_STREAM_FIXTURE") else {
        return Ok(());
    };
    let data = fs::read(fixture)?;
    let first = 16 + u32::from_le_bytes(data[8..12].try_into()?) as usize;
    let mut bridge = Bridge {
        input: Cursor::new(Vec::new()),
        sent: Vec::new(),
    };
    for text in [
        "Diamond J36 debug 1\n",
        "pair-v1 video-dvf1 video-av1 video-pad1 video-pad2\n",
        &"ab".repeat(32),
        "trusted\n",
    ] {
        bridge.reply(1, text.as_bytes());
    }
    for video in [&data[..first], &data[first..]] {
        let mut packet = (video.len() as u32).to_le_bytes().to_vec();
        packet.extend([0; 4]);
        packet.extend_from_slice(video);
        bridge.reply(2, &packet);
    }
    struct Writer(std::sync::mpsc::Sender<Vec<u8>>);
    impl Write for Writer {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            self.0.send(bytes.to_vec()).unwrap();
            Ok(bytes.len())
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }
    let (tx, rx) = std::sync::mpsc::channel();
    let session = Session::default();
    session.set_rate(FrameRate::Fps24);
    let dir = tempfile::tempdir()?;
    let command = || rx.recv_timeout(Duration::from_secs(1)).unwrap();
    session.stream(&mut bridge, Some(Box::new(Writer(tx))), dir.path(), &|| {
        let image = session.latest.lock().unwrap().image.take().unwrap();
        if image[(639, 479)] == Color32::WHITE {
            assert_eq!(command(), b"MIXDBG/2 VIDEO-AV-PULL\n");
            session.stop();
            return;
        }
        assert_eq!(command(), b"MIXDBG/2 VIDEO-AV\n");
        session.share(Some([16, 0, 0, 0, 129, 0, 0, 0]), false);
        assert_eq!(command(), b"MIXDBG/2 VIDEO-INPUT 1000000081000000\n");
        session.share(Some([0; 8]), false);
        assert_eq!(command(), b"MIXDBG/2 VIDEO-INPUT 0000000000000000\n");
        session.share(None, false);
        assert_eq!(command(), b"MIXDBG/2 VIDEO-INPUT\n");
    })?;
    Ok(())
}

// Use the real ARM wire format, decoder, mailbox and pacing loop. This
// exercises the host side without treating a repeated image as new video.
#[test]
fn paced_delivery_with_live_rate_changes() -> Result<()> {
    let Ok(fixture) = env::var("DIAMOND_STREAM_FIXTURE") else {
        return Ok(());
    };
    let data = fs::read(fixture)?;
    let key_size = 16 + u32::from_le_bytes(data[8..12].try_into()?) as usize;
    let session = Session::default();
    session.set_rate(FrameRate::Fps60);
    let rates = [FrameRate::Fps60, FrameRate::Fps30, FrameRate::Fps24];
    let mut index = 0;
    let mut count = 0;
    let mut start = Instant::now();
    let mut sequence = 0u16;
    let mut delta = data[key_size..].to_vec();
    session.frames(
        &|| {
            session.latest.lock().unwrap().image.take();
        },
        false,
        false,
        |first, _, buf| {
            buf.clear();
            if first {
                buf.extend_from_slice(&data[..key_size]);
                start = Instant::now();
            } else {
                sequence += 1;
                delta[4..6].copy_from_slice(&sequence.to_le_bytes());
                *delta.last_mut().unwrap() ^= 1;
                let mut hash = adler2::Adler32::new();
                hash.write_slice(&delta[..12]);
                hash.write_slice(&delta[16..]);
                delta[12..16].copy_from_slice(&hash.checksum().to_le_bytes());
                buf.extend_from_slice(&delta);
                count += 1;
                if count == rates[index] as usize {
                    let actual = count as f64 / start.elapsed().as_secs_f64();
                    eprintln!(
                        "Host delivery target {} FPS, measured {actual:.1} FPS",
                        rates[index] as usize
                    );
                    assert!(actual < rates[index] as usize as f64 * 1.15);
                    index += 1;
                    if index == rates.len() {
                        session.stop();
                    } else {
                        session.set_rate(rates[index]);
                        count = 0;
                        start = Instant::now();
                    }
                }
            }
            Ok(())
        },
    )?;
    Ok(())
}
