//! Every route the CLI requests must exist in the server's published contract.

use std::error::Error;
use std::fs;
use std::path::Path;

use serde_json::Value;

/// Replace each `{parameter}` with `{}`, since the two sides name them differently.
fn shape(path: &str) -> String {
    path.split('/')
        .map(|part| if part.starts_with('{') { "{}" } else { part })
        .collect::<Vec<_>>()
        .join("/")
}

#[test]
fn every_requested_route_is_in_the_contract() -> Result<(), Box<dyn Error>> {
    let cli = Path::new(env!("CARGO_MANIFEST_DIR"));
    let contract = fs::read_to_string(cli.join("../../../contracts/openapi.json"))?;
    let contract: Value = serde_json::from_str(&contract)?;
    let mut published = Vec::new();
    for (path, operations) in contract["paths"].as_object().ok_or("no paths")? {
        for method in operations.as_object().ok_or("no operations")?.keys() {
            published.push((method.clone(), shape(path)));
        }
    }

    let mut requested = 0;
    for directory in [cli.join("src"), cli.join("../squid-cli-core/src")] {
        for entry in fs::read_dir(directory)? {
            let file = entry?.path();
            let source = fs::read_to_string(&file)?;
            let source = source.split("#[cfg(test)]").next().unwrap_or_default();
            // Each request names its method, then its path as the next string literal.
            for call in source.split("ApiRequest::new(").skip(1) {
                let (_, call) = call.split_once("ApiMethod::").ok_or("no method")?;
                let (method, call) = call.split_once(',').ok_or("no path")?;
                let path = call.split('"').nth(1).ok_or("no path literal")?;
                let route = (method.to_lowercase(), shape(path));
                assert!(published.contains(&route), "{route:?} in {file:?}");
                requested += 1;
            }
        }
    }
    assert!(requested > 0, "no requests found");
    Ok(())
}
