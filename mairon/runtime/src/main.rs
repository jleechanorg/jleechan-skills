mod gateway;
mod placement;
mod proposal;
mod queue;
mod recovery;
mod registry;
mod storage;
mod worker;

use std::{io, path::Path};
fn cli() -> Result<i32, String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let arg = |i: usize| {
        args.get(i)
            .map(String::as_str)
            .ok_or_else(|| "missing argument".to_owned())
    };
    let state = Path::new(arg(1)?);
    match arg(0)? {
        "registry" => {
            if args.len() < 3 || args.len() > 4 {
                return Err("expected registry REPOSITORY FULL_COMMIT_SHA [SCENARIO_JSON]".into());
            }
            registry::run(
                Path::new(arg(1)?),
                arg(2)?,
                args.get(3).map(|path| Path::new(path)),
            )?;
            Ok(0)
        }
        "acceptance" => recovery::run(state),
        "exercise" => recovery::exercise::run(state, arg(2)?),
        "queue" => {
            let body = serde_json::from_reader(io::stdin()).map_err(|e| e.to_string())?;
            println!("{}", queue::request(state, body)?);
            Ok(0)
        }
        "serve" => gateway::serve(state, arg(2)?, Path::new(arg(3)?)),
        "worker" => worker::serve(
            state,
            arg(2)?,
            Path::new(arg(3)?),
            args.get(4).map(String::as_str),
        ),
        _ => Err("expected acceptance, exercise, queue, worker or serve".into()),
    }
}
fn main() {
    std::process::exit(cli().unwrap_or_else(|e| {
        eprintln!("{e}");
        1
    }));
}
