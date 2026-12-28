//! Bounded direct original-object review, not a DXF derivative or quantity approval.
use acadrust::DwgReader;
use acadrust::io::dwg::{DwgReadOptions,DwgVersion};
use acadrust::io::dwg::dwg_stream_readers::{handle_reader::read_handles,object_reader::{DwgObjectReader,entities,tables,common::{OBJ_CIRCLE,OBJ_LWPOLYLINE,OBJ_LAYER}}};
use acadrust::types::{DxfVersion,Vector3};
use std::{path::Path,collections::BTreeMap,fmt::Write};
const REV:&str="efa49d8054bc5de81ad7d025b8f2bba7351def23";
const MAX_HANDLES:usize=50_000;
const MAX_PACKET:usize=16*1024*1024;
const MAX_RAW:usize=64*1024;
fn quoted(s:&str)->String{let mut o=String::from("\"");for c in s.chars(){match c {'"'=>o.push_str("\\\""),'\\'=>o.push_str("\\\\"),c if c.is_control()=>{let _=write!(&mut o,"\\u{:04x}",c as u32);},c=>o.push(c)}}o.push('"');o}
fn vec3(x:Vector3)->Result<String,String>{Ok(format!("[{},{},{}]",num(x.x)?,num(x.y)?,num(x.z)?))}
fn num(x:f64)->Result<String,String>{if !x.is_finite(){Err("nonfinite field".into())}else{Ok(x.to_string())}}
fn hex_bytes(b:&[u8])->String {let mut s=String::with_capacity(b.len()*2);for x in b{let _=write!(&mut s,"{x:02x}");}s}
fn field_packet(c:&entities::CircleData)->Result<String,String>{Ok(format!("{{\"center\":{},\"radius\":{},\"thickness\":{},\"normal\":{}}}",vec3(c.center)?,num(c.radius)?,num(c.thickness)?,vec3(c.normal)?))}
fn poly_packet(p:&entities::LwPolylineData)->Result<String,String>{if p.vertices.len()>10_000{return Err("vertex limit".into());}let mut rows=Vec::new();for v in &p.vertices{rows.push(format!("{{\"x\":{},\"y\":{},\"bulge\":{},\"start_width\":{},\"end_width\":{},\"vertex_id\":{}}}",num(v.x)?,num(v.y)?,num(v.bulge)?,num(v.start_width)?,num(v.end_width)?,v.vertex_id));}Ok(format!("{{\"flag_raw\":{},\"constant_width\":{},\"elevation\":{},\"thickness\":{},\"normal\":{},\"vertices\":[{}]}}",p.flag,num(p.constant_width)?,num(p.elevation)?,num(p.thickness)?,vec3(p.normal)?,rows.join(",")))}
fn summary_hold(code:&str)->String{format!("{{\"schema\":1,\"revision\":\"{REV}\",\"status\":\"HOLD\",\"reason\":\"{code}\",\"rows\":[]}}")}
pub fn hold_packet()->String {summary_hold("SOURCE_PACKET_UNAVAILABLE")}
pub fn source_packet(source:&Path)->Result<String,Box<dyn std::error::Error>> {
    // This scope is admitted only for modern AC1032 source framing.
    let options=DwgReadOptions::default().with_max_decompressed_bytes(256*1024*1024).with_max_section_bytes(128*1024*1024);
    let mut reader=DwgReader::from_file_with_options(source,options)?;
    let info=reader.read_file_header()?;
    if info.version_string!="AC1032" || info.security_type!=0 || info.objects_base_offset!=0 {return Ok(summary_hold("SOURCE_VERSION_OR_SECURITY_UNQUALIFIED"));}
    let handles=reader.get_section_buffer("AcDb:Handles",&info)?;
    let map=read_handles(&handles)?;
    if map.len()>MAX_HANDLES {return Ok(summary_hold("HANDLE_BUDGET"));}
    let objects=reader.get_section_buffer("AcDb:AcDbObjects",&info)?;
    let mut ids:Vec<(u64,i64)>=map.iter().map(|(&h,&o)|(h,o)).collect();ids.sort_unstable();
    let object_reader=DwgObjectReader::new(objects,DxfVersion::AC1032,map)?;
    let mut type_counts:BTreeMap<i16,usize>=BTreeMap::new();let mut eligible=0usize;let mut failed_prefix=0usize;let mut held=0usize;let mut bytes=0usize;let mut rows=Vec::new();let mut layer_rows:BTreeMap<u64,Option<String>>=BTreeMap::new();
    for (handle,offset) in &ids {
        let offset=match usize::try_from(*offset){Ok(v)=>v,Err(_)=>{failed_prefix+=1;continue;}};
        let kind=match object_reader.type_code_at(offset){Ok(t)=>t,Err(_)=>{failed_prefix+=1;continue;}};
        *type_counts.entry(kind).or_default()+=1;
        if kind!=OBJ_CIRCLE && kind!=OBJ_LWPOLYLINE{continue;}
        eligible+=1;
        let row=std::panic::catch_unwind(std::panic::AssertUnwindSafe(||->Result<(String,u64),Box<dyn std::error::Error>>{
            let (type_code,mut record)=object_reader.read_record_at(offset)?;if type_code!=kind{return Err("type mismatch".into());}
            let raw=record.raw_merged_data();let handle_bits=record.get_handle_bits();if raw.is_empty() || raw.len()>MAX_RAW||handle_bits<0{return Err("record budget".into());}
            let common=object_reader.read_common_entity_data(&mut record,type_code);if common.common.handle!=*handle{return Err("handle mismatch".into());}
            let (name,fields)=if type_code==OBJ_CIRCLE{("CIRCLE",field_packet(&entities::read_circle(&mut record))?)}else{("LWPOLYLINE",poly_packet(&entities::read_lwpolyline(&mut record,DwgVersion::AC24))?)};
            Ok((format!("{{\"handle\":\"{handle:X}\",\"native_type_code\":{type_code},\"entity_kind\":\"{name}\",\"object_offset\":{offset},\"offset_basis\":\"DECOMPRESSED_ACDB_OBJECTS\",\"raw_merged_hex\":\"{}\",\"handle_bits\":{handle_bits},\"layer_handle\":\"{:X}\",\"owner_handle\":\"{:X}\",\"entity_mode\":{},\"invisible\":{},\"linetype_scale\":{},\"fields\":{fields}}}",hex_bytes(&raw),common.layer_handle,common.owner_handle,common.entity_mode,common.invisible,num(common.linetype_scale)?),common.layer_handle))
        }));
        match row {Ok(Ok((value,layer_handle))) if bytes.saturating_add(value.len()+1)<MAX_PACKET-4096=>{
            bytes+=value.len()+1;rows.push(value);
            if !layer_rows.contains_key(&layer_handle){
                let entry=std::panic::catch_unwind(std::panic::AssertUnwindSafe(||->Result<String,Box<dyn std::error::Error>>{
                    let lo=usize::try_from(object_reader.offset_for(layer_handle).ok_or("layer handle absent")?)?;
                    let (t,mut lr)=object_reader.read_record_at(lo)?;if t!=OBJ_LAYER{return Err("layer object type mismatch".into());}
                    let raw=lr.raw_merged_data();let bits=lr.get_handle_bits();if raw.is_empty()||raw.len()>MAX_RAW||bits<0{return Err("layer object budget".into());}
                    let cm=object_reader.read_common_non_entity_data(&mut lr,t);if cm.common.handle!=layer_handle{return Err("layer handle mismatch".into());}
                    let data=tables::read_layer(&mut lr,DwgVersion::AC24,DxfVersion::AC1032);if data.name.len()>4096{return Err("layer name budget".into());}
                    Ok(format!("{{\"handle\":\"{layer_handle:X}\",\"native_type_code\":51,\"object_offset\":{lo},\"raw_merged_hex\":\"{}\",\"handle_bits\":{},\"name\":{}}}",hex_bytes(&raw),bits,quoted(&data.name)))
                })).ok().and_then(Result::ok).filter(|s|bytes.saturating_add(s.len()+1)<MAX_PACKET-4096);
                if let Some(ref s)=entry{bytes+=s.len()+1;}layer_rows.insert(layer_handle,entry);
            }
        },_=>held+=1}
    }
    let layer_held=layer_rows.values().filter(|v|v.is_none()).count();let layers=layer_rows.into_values().flatten().collect::<Vec<_>>();
    let types=type_counts.iter().map(|(k,v)|format!("\"{k}\":{v}")).collect::<Vec<_>>().join(",");
    Ok(format!("{{\"schema\":1,\"revision\":\"{REV}\",\"status\":\"REVIEW_ONLY\",\"dwg_version\":\"AC1032\",\"mapped_handles\":{},\"type_prefix_held\":{},\"object_type_counts\":{{{types}}},\"eligible_native_rows\":{eligible},\"held_native_rows\":{held},\"layer_refs_held\":{layer_held},\"layers\":[{}],\"rows\":[{}]}}",ids.len(),failed_prefix,layers.join(","),rows.join(",")))
}
