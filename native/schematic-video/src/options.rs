use clap::{Args, CommandFactory, Parser};
use mc_tick::Pos;

/// Animate a Minecraft structure from a simulation or a captured trace.
#[derive(Parser)]
pub struct Options {
    /// Resource pack ZIP or client JAR.
    pub pack: String,
    /// Structure exported by TickSimulation.gametest_snbt.
    pub structure: String,
    /// Output MP4, WebM or MOV.
    pub output: String,
    /// Simulation length at 20 ticks per second.
    #[arg(long, default_value_t = 40, value_parser = clap::value_parser!(u64).range(1..=200))]
    pub ticks: u64,
    /// Animate assembly before simulation, bottom layer first.
    #[arg(long, default_value_t = 0, value_parser = clap::value_parser!(u64).range(0..=200))]
    pub assemble: u64,
    #[arg(long, default_value_t = 30.0)]
    pub fps: f64,
    #[arg(long, default_value_t = 640, value_parser = clap::value_parser!(u32).range(64..=1280))]
    pub width: u32,
    #[arg(long, default_value_t = 360, value_parser = clap::value_parser!(u32).range(64..=720))]
    pub height: u32,
    #[arg(long, default_value_t = 45.0, allow_negative_numbers = true)]
    pub yaw: f32,
    #[arg(long, default_value_t = 35.264, allow_negative_numbers = true)]
    pub pitch: f32,
    #[arg(long, default_value_t = 1.0)]
    pub zoom: f32,
    /// Total camera rotation in degrees. Use zero for a fixed camera.
    #[arg(long, default_value_t = 180.0, allow_negative_numbers = true)]
    pub orbit: f32,
    /// Fit the silhouette instead of a sphere around the build.
    #[arg(long)]
    pub tight: bool,
    #[arg(long)]
    pub transparent: bool,
    /// Replay recorded block changes instead of simulating them.
    #[arg(long)]
    pub trace: Option<String>,
    /// Add entity tracks captured by TraceCapture.
    #[arg(long)]
    pub entity_log: Option<String>,
    #[command(flatten)]
    pub simulation: SimulationOptions,
}

impl Options {
    pub fn read() -> Self {
        let options = Self::parse();
        let invalid = |message: &str| {
            Self::command()
                .error(clap::error::ErrorKind::ValueValidation, message)
                .exit()
        };
        if options.width % 2 != 0 || options.height % 2 != 0 {
            invalid("video dimensions must be even");
        }
        if !(1.0..=30.0).contains(&options.fps) {
            invalid("--fps must be between 1 and 30");
        }
        if !options.yaw.is_finite() || !options.pitch.is_finite() || !options.orbit.is_finite() {
            invalid("camera angles must be finite");
        }
        if !options.zoom.is_finite() || options.zoom <= 0.0 {
            invalid("--zoom must be finite and positive");
        }
        let sim = &options.simulation;
        if [&sim.clicks, &sim.pulses, &sim.breaks, &sim.places]
            .into_iter()
            .flatten()
            .any(|(_, tick)| *tick >= options.ticks)
        {
            invalid("action ticks must be less than --ticks");
        }
        options
    }
}

#[derive(Args)]
pub struct SimulationOptions {
    /// Use a block. Repeat to target a moving machine at successive positions.
    #[arg(long = "click", value_name = "x,y,z@T", value_parser = action, allow_hyphen_values = true)]
    pub clicks: Vec<(Pos, u64)>,
    /// Place a redstone block for two ticks.
    #[arg(long = "pulse", value_name = "x,y,z@T", value_parser = action, allow_hyphen_values = true)]
    pub pulses: Vec<(Pos, u64)>,
    /// Replace a block with air.
    #[arg(long = "break", value_name = "x,y,z@T", value_parser = action, allow_hyphen_values = true)]
    pub breaks: Vec<(Pos, u64)>,
    /// Place a redstone block and leave it there.
    #[arg(long = "place", value_name = "x,y,z@T", value_parser = action, allow_hyphen_values = true)]
    pub places: Vec<(Pos, u64)>,
    /// Run vanilla's placement pass before simulating.
    #[arg(long)]
    pub settle: bool,
    #[arg(long)]
    pub in_world: bool,
    /// Absolute coordinates used for position-dependent update order.
    #[arg(long = "origin", value_name = "x,y,z", value_parser = position, default_value = "0,0,0", allow_hyphen_values = true)]
    pub hash_origin: Pos,
    #[arg(long, allow_negative_numbers = true)]
    pub seed: Option<i64>,
    /// Keep the camera moving without advancing the simulation.
    #[arg(long = "static")]
    pub static_only: bool,
}

fn position(value: &str) -> Result<Pos, &'static str> {
    let mut axes = value.split(',').map(str::parse);
    match (axes.next(), axes.next(), axes.next(), axes.next()) {
        (Some(Ok(x)), Some(Ok(y)), Some(Ok(z)), None) => Ok(Pos::new(x, y, z)),
        _ => Err("expected three integer coordinates x,y,z"),
    }
}

fn action(value: &str) -> Result<(Pos, u64), &'static str> {
    let (xyz, tick) = value.split_once('@').ok_or("expected x,y,z@T")?;
    Ok((
        position(xyz)?,
        tick.parse().map_err(|_| "expected a nonnegative tick")?,
    ))
}
