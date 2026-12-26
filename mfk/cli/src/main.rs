use serde_json::Value;
use std::{
    env, fs,
    io::{self, Read},
};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args().skip(1);
    match args.next().as_deref() {
        Some("calculate") => {
            let mut input = String::new();
            io::stdin().read_to_string(&mut input)?;
            println!("{}", mfk::calculate(&input));
        }
        Some("replay") => {
            let path = args.next().ok_or("missing catalog path")?;
            let selected = args.next();
            let catalog: Vec<Value> = serde_json::from_slice(&fs::read(path)?)?;
            let mut count = 0;
            for case in catalog {
                let id = case["id"].as_str().ok_or("missing scenario id")?;
                if selected.as_ref().is_some_and(|s| s != id) {
                    continue;
                }
                let actual: Value =
                    serde_json::from_str(&mfk::calculate(&case["facts"].to_string()))?;
                if let Some(checks) = case["checks"].as_object() {
                    if checks.is_empty() {
                        return Err("empty assertions".into());
                    }
                    for (path, v) in checks {
                        if actual.pointer(path) != Some(v) {
                            return Err(format!(
                                "{id} {path}: expected {v}, got {:?}; diagnostic {}",
                                actual.pointer(path),
                                actual["error"]
                            )
                            .into());
                        }
                    }
                    println!("{id}: ok");
                    count += 1;
                    continue;
                }
                let expected = &case["expected"];
                if &actual != expected {
                    return Err(format!("{id}: expected {expected}, got {actual}").into());
                }
                println!("{id}: ok");
                count += 1;
            }
            if count == 0 {
                return Err("no matching scenario".into());
            }
        }
        _ => return Err("usage: mfk-cli calculate < facts.json | replay catalog.json [id]".into()),
    }
    Ok(())
}
