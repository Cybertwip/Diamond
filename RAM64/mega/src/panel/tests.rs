use super::*;
use std::thread;

fn settle(panel: &mut Panel) {
    let deadline = Instant::now() + Duration::from_secs(3);
    while panel.pending.is_some() {
        assert!(Instant::now() < deadline, "worker hung");
        panel.poll();
        thread::sleep(Duration::from_millis(1));
    }
    assert!(!panel.error, "{}", panel.message);
}

fn frame(ctx: &Context, panel: &mut Panel, events: Vec<Event>) -> FullOutput {
    ctx.run(
        RawInput {
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, vec2(980., 774.))),
            events,
            ..Default::default()
        },
        |ctx| panel.render(ctx),
    )
}

fn click(ctx: &Context, panel: &mut Panel, label: &str) {
    settle(panel);
    frame(ctx, panel, vec![]);
    let output = frame(ctx, panel, vec![]);
    let pos = output
        .shapes
        .iter()
        .rev()
        .find_map(|s| match &s.shape {
            Shape::Text(t) if t.galley.text() == label => Some(t.visual_bounding_rect().center()),
            _ => None,
        })
        .unwrap_or_else(|| panic!("Missing control {label}"));
    frame(ctx, panel, vec![Event::PointerMoved(pos)]);
    for pressed in [true, false] {
        frame(
            ctx,
            panel,
            vec![Event::PointerButton {
                pos,
                button: PointerButton::Primary,
                pressed,
                modifiers: Modifiers::NONE,
            }],
        );
    }
    settle(panel);
}

#[test]
fn panel_executes_and_keeps_offline_banks_separate() {
    let ctx = Context::default();
    let mut panel = Panel::new(&ctx, BankLayout::default());
    click(&ctx, &mut panel, "Step");
    assert_ne!(panel.view.as_ref().unwrap().sample.bytes(), [0; 8]);
    assert!(!panel.running);
    click(&ctx, &mut panel, "Run");
    assert!(panel.running);
    click(&ctx, &mut panel, "Pause");
    assert!(!panel.running);
    click(&ctx, &mut panel, "Run");
    for _ in 0..100 {
        if !panel.running {
            break;
        }
        panel.next = Instant::now();
        frame(&ctx, &mut panel, vec![]);
        settle(&mut panel);
    }
    let view = panel.view.as_ref().unwrap();
    assert!(view.halted);
    assert_eq!(view.output, b"Hola mundo\n");
    click(&ctx, &mut panel, "Reset");
    assert!(panel.view.as_ref().unwrap().output.is_empty());
    click(&ctx, &mut panel, "Test cells");
    assert!(panel.confirm == Some(Confirm::Sweep));
    click(&ctx, &mut panel, "Test cells");
    assert!(panel.message.contains("Passed"));
    click(&ctx, &mut panel, "Mega 2560");
    assert!(panel.hardware && panel.view.is_none());
    click(&ctx, &mut panel, "Run");
    assert!(!panel.running && panel.view.is_none());
    click(&ctx, &mut panel, "ES");
    click(&ctx, &mut panel, "Cableado");
    assert!(panel.es && panel.guide.open);
    click(&ctx, &mut panel, "2   Pines y filas");
    click(&ctx, &mut panel, "3   Primera prueba");
    click(&ctx, &mut panel, "4   Capacidad");
    click(&ctx, &mut panel, "5   Pulsos");
    click(&ctx, &mut panel, "6   Lectura");
    click(&ctx, &mut panel, "Volver al panel");
    click(&ctx, &mut panel, "Simulador");
    assert!(!panel.hardware);
    assert_eq!(panel.view.as_ref().unwrap().sample.bytes(), [0; 8]);
}

#[test]
fn loader_identifies_files_and_rejects_invalid_sizes() {
    let dir = tempfile::tempdir().unwrap();
    for a in [Arch::X64, Arch::Arm64] {
        let path = dir.path().join(format!("{}_hola_mundo.bin", a.name()));
        std::fs::write(&path, hello(a)).unwrap();
        let p = Program::from_path(&path).unwrap();
        assert_eq!((p.arch, p.bytes.as_slice()), (a, hello(a)));
        std::fs::write(&path, [0; 65537]).unwrap();
        assert!(Program::from_path(&path).is_err());
    }
}

#[test]
fn knob_previews_capacity_before_applying_and_clearing() {
    let ctx = Context::default();
    let mut panel = Panel::new(&ctx, BankLayout::default());
    click(&ctx, &mut panel, "Step");
    let before = panel.view.as_ref().unwrap().sample.clone();
    let pos = pos2(78., 142.);
    frame(&ctx, &mut panel, vec![Event::PointerMoved(pos)]);
    frame(
        &ctx,
        &mut panel,
        vec![Event::PointerButton {
            pos,
            button: PointerButton::Primary,
            pressed: true,
            modifiers: Modifiers::NONE,
        }],
    );
    let end = pos + vec2(0., 105.);
    frame(&ctx, &mut panel, vec![Event::PointerMoved(end)]);
    let output = frame(
        &ctx,
        &mut panel,
        vec![Event::PointerButton {
            pos: end,
            button: PointerButton::Primary,
            pressed: false,
            modifiers: Modifiers::NONE,
        }],
    );
    assert_eq!(panel.layout.step(), 14);
    assert!(output
        .shapes
        .iter()
        .any(|s| matches!(&s.shape, Shape::Text(t) if t.galley.text()=="12 B  ·  96 bits")));
    assert_eq!(panel.view.as_ref().unwrap().sample, before);
    click(&ctx, &mut panel, "Apply & clear");
    let current = panel.view.as_ref().unwrap();
    assert_eq!(current.sample.bytes(), [0; 12]);
    assert!(!panel.changed());
    assert!(current.last.is_empty());
    click(&ctx, &mut panel, "Test cells");
    click(&ctx, &mut panel, "Test cells");
    assert!(panel.message.contains("64 levels"));
    let pulses = panel.view.as_ref().unwrap().sample.charge_pulses.unwrap();
    assert!(pulses > 0);
    let output = frame(&ctx, &mut panel, vec![]);
    let counter = format!("750 kHz  ·  {pulses} pulses");
    assert!(output
        .shapes
        .iter()
        .any(|s| matches!(&s.shape, Shape::Text(t) if t.galley.text() == counter)));
}

#[test]
fn maximum_preserves_wired_count_and_compression_until_confirmed() {
    let ctx = Context::default();
    let mut layout = BankLayout::new(61, 4).unwrap();
    layout.zram = true;
    let mut panel = Panel::new(&ctx, layout);
    click(&ctx, &mut panel, "Max RAM");
    assert_eq!(panel.layout.total_bits(), 24);
    assert!(panel.layout.zram);
    assert_eq!(panel.view.as_ref().unwrap().sample.layout, layout);
    click(&ctx, &mut panel, "Cancel");
    assert_eq!(panel.layout, layout);
    click(&ctx, &mut panel, "ES");
    click(&ctx, &mut panel, "RAM máxima");
    click(&ctx, &mut panel, "Aplicar y borrar");
    let active = panel.view.as_ref().unwrap().sample.layout;
    assert_eq!((active.cells(), active.step(), active.zram), (4, 14, true));
    click(&ctx, &mut panel, "Usar 29 ADC");
    assert_eq!((panel.layout.step(), panel.layout.total_bits()), (29, 20));
    assert_eq!(panel.view.as_ref().unwrap().sample.layout, active);
}

#[test]
fn capacitor_count_previews_cancels_and_applies() {
    let ctx = Context::default();
    let mut panel = Panel::new(&ctx, BankLayout::default());
    click(&ctx, &mut panel, "Step");
    let before = panel.view.as_ref().unwrap().sample.clone();
    click(&ctx, &mut panel, "16    A0–A15");
    click(&ctx, &mut panel, "4    A0–A3");
    assert_eq!(panel.layout.cells(), 4);
    assert!(panel.changed());
    assert_eq!(panel.view.as_ref().unwrap().sample, before);
    click(&ctx, &mut panel, "Cancel");
    assert_eq!(panel.layout.cells(), 16);
    assert_eq!(panel.view.as_ref().unwrap().sample, before);
    click(&ctx, &mut panel, "16    A0–A15");
    click(&ctx, &mut panel, "4    A0–A3");
    click(&ctx, &mut panel, "Apply & clear");
    let view = panel.view.as_ref().unwrap();
    assert_eq!(view.sample.eighths.len(), 4);
    assert_eq!(view.sample.bytes(), [0; 2]);
    assert!(view.last.is_empty());
    let out = frame(&ctx, &mut panel, vec![]);
    let shown = |name| {
        out.shapes
            .iter()
            .any(|s| matches!(&s.shape, Shape::Text(t) if t.galley.text() == name))
    };
    assert!(shown("C4") && !shown("C5"));
    click(&ctx, &mut panel, "Test cells");
    click(&ctx, &mut panel, "Test cells");
    assert!(panel.message.contains("4 pins"));
}

#[test]
fn zram_editor_previews_cost_and_rejects_overflow() {
    let ctx = Context::default();
    let mut panel = Panel::new(&ctx, BankLayout::default());
    click(&ctx, &mut panel, "zRAM");
    click(&ctx, &mut panel, "Apply & clear");
    assert!(panel.layout.zram);
    click(&ctx, &mut panel, "Edit data…");
    click(&ctx, &mut panel, "Example");
    click(&ctx, &mut panel, "Write & verify");
    assert!(panel.message.contains("verified"));
    let page = std::array::from_fn(|i| 0x11 * (1 + (i / 8) as u8));
    assert_eq!(
        panel.view.as_ref().unwrap().sample.decompress().unwrap(),
        (page, 57)
    );
    click(&ctx, &mut panel, "Edit data…");
    for bad in ["not hex", "AA B", "0102030405060708090A0B0C0D0E0F"] {
        panel.editor = Some(bad.into());
        click(&ctx, &mut panel, "Write & verify");
        assert!(panel.editor.is_some());
    }
    click(&ctx, &mut panel, "Cancel");
    assert_eq!(
        panel.view.as_ref().unwrap().sample.decompress().unwrap(),
        (page, 57)
    );
}

#[test]
fn compact_panel_shows_only_active_pins_and_fits_both_languages() {
    let ctx = Context::default();
    let mut layout = BankLayout::new(922, 4).unwrap();
    layout.zram = true;
    let mut panel = Panel::new(&ctx, layout);
    settle(&mut panel);
    for es in [false, true] {
        panel.es = es;
        for count in [4, 16] {
            panel.layout = BankLayout::new(922, count).unwrap();
            panel.layout.zram = true;
            let draw = |panel: &mut Panel| {
                ctx.run(
                    RawInput {
                        screen_rect: Some(Rect::from_min_size(Pos2::ZERO, vec2(850., 565.))),
                        ..Default::default()
                    },
                    |ctx| panel.render(ctx),
                )
            };
            draw(&mut panel);
            let output = draw(&mut panel);
            let mut labels = Vec::new();
            for shape in &output.shapes {
                if let Shape::Text(t) = &shape.shape {
                    let text = t.galley.text();
                    let rect = t.visual_bounding_rect();
                    assert!(
                        rect.right() <= 850.0 && rect.left() >= 0.0,
                        "{text} {rect:?}"
                    );
                    labels.push(text);
                }
            }
            assert!(labels.contains(&"C4") && !labels.contains(&"C5"));
            if count == 16 {
                assert!(labels.contains(&panel.tr("Apply & clear", "Aplicar y borrar")));
            }
        }
    }
}

#[test]
fn worker_preserves_the_page_when_compression_overflows() {
    let worker = Worker::new(Context::default());
    let mut layout = BankLayout::new(61, 4).unwrap();
    layout.zram = true;
    let run = |task| {
        worker.jobs.send(task).unwrap();
        worker
            .replies
            .recv_timeout(Duration::from_secs(3))
            .unwrap()
            .unwrap()
    };
    assert!(matches!(run(Task::Simulator(layout)), Reply::State(_)));
    assert!(matches!(run(Task::Store([9; 32])), Reply::State(_)));
    let large = std::array::from_fn(|i| i as u8);
    assert!(matches!(run(Task::Store(large)), Reply::Full(_)));
    let Reply::State(view) = run(Task::Read) else {
        panic!("Bank disconnected")
    };
    assert_eq!(view.sample.decompress().unwrap().0, [9; 32]);
}
