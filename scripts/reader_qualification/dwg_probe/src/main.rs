mod native_source;
use acadrust::{DwgReader,DxfWriter};
use std::{env,fs};
use std::path::Path;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().collect();
    if args.len()!=3 && args.len()!=4 { return Err("Expected source DWG, temporary DXF and optional native JSON path".into()); }
    let source=Path::new(&args[1]);
    let output=Path::new(&args[2]);
    if source.extension().and_then(|x|x.to_str())!=Some("dwg") ||
       output.extension().and_then(|x|x.to_str())!=Some("dxf") ||
       output.exists() { return Err("Refuse non-DWG input or existing/non-DXF output".into()); }
    let native=if args.len()==4 {
        let raw=Path::new(&args[3]);if raw.extension().and_then(|x|x.to_str())!=Some("json") || raw.exists() || raw.parent()!=output.parent(){return Err("Refuse invalid source packet path".into());}
        Some((raw,std::panic::catch_unwind(||native_source::source_packet(source)).ok().and_then(Result::ok).unwrap_or_else(native_source::hold_packet)))
    }else{None};
    let doc=DwgReader::from_file(source)?.read()?;
    let bytes=DxfWriter::new(&doc).write_to_vec()?;
    fs::write(output,bytes)?;
    if let Some((raw,packet))=native{fs::write(raw,packet)?;}
    Ok(())
}
