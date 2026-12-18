use acadrust::{DwgReader,DxfWriter};
use std::{env,fs};
use std::path::Path;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().collect();
    if args.len()!=3 { return Err("Expected source DWG and temporary DXF path".into()); }
    let source=Path::new(&args[1]);
    let output=Path::new(&args[2]);
    if source.extension().and_then(|x|x.to_str())!=Some("dwg") ||
       output.extension().and_then(|x|x.to_str())!=Some("dxf") ||
       output.exists() { return Err("Refuse non-DWG input or existing/non-DXF output".into()); }
    let doc=DwgReader::from_file(source)?.read()?;
    let bytes=DxfWriter::new(&doc).write_to_vec()?;
    fs::write(output,bytes)?;
    Ok(())
}
