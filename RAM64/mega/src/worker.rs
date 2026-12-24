use crate::{
    cpu::Cpu,
    device::Device,
    memory::{self, BankLayout, Memory, Sample},
    programmer,
    ram::{Config, Ram},
    zram,
};
use std::{sync::mpsc, thread, time::Instant};

pub enum Task {
    Simulator(BankLayout),
    Configure(BankLayout),
    Disconnect,
    Connect(String, BankLayout),
    Program(Option<String>),
    Reset(Box<Cpu>, bool),
    Store(zram::Page),
    Tick,
    Read,
    Sweep,
}

pub struct View {
    pub sample: Sample,
    pub pc: usize,
    pub result: u64,
    pub halted: bool,
    pub last: String,
    pub output: Vec<u8>,
}

#[derive(Default)]
pub struct Bench {
    memory: Option<Box<dyn Memory>>,
    hardware: bool,
    cpu: Option<Cpu>,
    clock: Option<Instant>,
}

pub enum Reply {
    State(View),
    Full(View),
    Disconnected,
    Programmed(String),
}

impl Bench {
    fn close(&mut self) -> Result<(), String> {
        self.cpu = None;
        if let Some(mut memory) = self.memory.take() {
            memory.off()?;
        }
        Ok(())
    }

    fn execute(&mut self, task: Task) -> Result<Reply, String> {
        let now = Instant::now();
        if let (Some(bank), Some(last)) = (&mut self.memory, self.clock.replace(now)) {
            bank.idle(now.duration_since(last).as_secs_f64());
        }
        match task {
            Task::Simulator(layout) => {
                self.close()?;
                self.memory = Some(Box::new(Ram::new(Config {
                    layout,
                    ..Config::default()
                })));
                self.hardware = false;
            }
            Task::Disconnect => {
                self.close()?;
                return Ok(Reply::Disconnected);
            }
            Task::Configure(layout) => {
                self.cpu = None;
                self.bank()?.configure(layout)?;
            }
            Task::Connect(port, layout) => {
                self.close()?;
                let mut device = Device::connect(&port)?;
                device.configure(layout)?;
                self.memory = Some(Box::new(device));
                self.hardware = true;
            }
            Task::Program(port) => {
                if self.memory.is_some() {
                    return Err("Disconnect before programming".into());
                }
                if let Some(port) = &port {
                    if !crate::device::ports().contains(port) {
                        return Err(format!("{port} unavailable"));
                    }
                }
                let log = programmer::program(port.as_deref())?;
                if let Some(port) = port {
                    Device::connect(&port)
                        .map_err(|e| format!("Flash verified, HELLO failed · {e}"))?;
                }
                return Ok(Reply::Programmed(log));
            }
            Task::Reset(mut cpu, step) => {
                let bank = self.bank()?;
                if cpu.mode != crate::cpu::Mode::Resident {
                    bank.write_image(&[])?;
                }
                cpu.init(bank)?;
                if step {
                    cpu.tick(bank)?;
                }
                self.cpu = Some(*cpu);
            }
            Task::Store(page) => {
                self.cpu = None;
                let bank = self.bank()?;
                bank.write_image(&page)?;
                if bank.read_page()? != page {
                    return Err("zRAM verification failed / Falló la verificación de zRAM".into());
                }
            }
            Task::Tick => {
                let cpu = self.cpu.as_mut().ok_or("Select a program")?;
                cpu.tick(self.memory.as_deref_mut().ok_or("Connect first")?)?;
            }
            Task::Read => {}
            Task::Sweep => {
                self.cpu = None;
                let hardware = self.hardware;
                memory::sweep(self.bank()?, hardware)?;
            }
        }
        self.view().map(Reply::State)
    }

    fn view(&mut self) -> Result<View, String> {
        let sample = self.bank()?.sample()?;
        let mut view = View {
            sample,
            pc: 0,
            result: 0,
            halted: false,
            last: String::new(),
            output: vec![],
        };
        if let Some(cpu) = &self.cpu {
            view.pc = cpu.pc;
            view.result = cpu.r[0];
            view.halted = cpu.halted;
            view.last.clone_from(&cpu.last);
            view.output.clone_from(&cpu.output);
        }
        Ok(view)
    }

    fn bank(&mut self) -> Result<&mut (dyn Memory + 'static), String> {
        self.memory
            .as_deref_mut()
            .ok_or_else(|| "Connect first".into())
    }
}

pub struct Worker {
    pub jobs: mpsc::Sender<Task>,
    pub replies: mpsc::Receiver<Result<Reply, String>>,
    handle: Option<thread::JoinHandle<()>>,
}

impl Worker {
    pub fn new(ctx: eframe::egui::Context) -> Self {
        let (jobs, queue) = mpsc::channel();
        let (tx, replies) = mpsc::channel();
        let handle = thread::spawn(move || {
            let mut bench = Bench::default();
            for task in queue {
                let reply = match bench.execute(task) {
                    // An over-capacity page fails before the first physical write.
                    // Stop the CPU but keep refreshing and displaying the old data.
                    Err(e) if e == zram::FULL => {
                        bench.cpu = None;
                        bench.view().map(Reply::Full)
                    }
                    other => other,
                };
                if reply.is_err() {
                    let _ = bench.close();
                }
                if tx.send(reply).is_err() {
                    break;
                }
                ctx.request_repaint();
            }
        });
        Self {
            jobs,
            replies,
            handle: Some(handle),
        }
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        // Close the queue and let any upload or final OFF complete.
        let (dummy, _) = mpsc::channel();
        drop(std::mem::replace(&mut self.jobs, dummy));
        let _ = self.handle.take().unwrap().join();
    }
}
