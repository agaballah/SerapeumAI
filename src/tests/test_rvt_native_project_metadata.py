"""Native Revit project metadata from its actual source streams."""
import io,zipfile,pytest
from scripts.native_readers.rvt_source_metadata import capture_basic_file_info,capture_project_information

def test_literal_basic_metadata_offsets_and_narrow_bool():
    raws=["Worksharing: Not enabled".encode("utf-16le"),
          "Username: ".encode("utf-16le"),
          "IsSingleUserCloudModel: ".encode("utf-16le")+b"True\0",
          "Format: 2025".encode("utf-16le")]
    raw=b"\x01"+b"\r\x00\n\x00".join(raws)+b"\r\n"
    result=capture_basic_file_info(raw,[{"key":"Worksharing","value":"Not enabled"},{"key":"Username","value":""},
          {"key":"IsSingleUserCloudModel","value":"True"},{"key":"Format","value":"2025"}])
    assert result["reader_comparison"]=="EXACT_READER_MATCH"
    assert result["property_block_start"]==1 and result["property_count"]==4
    for r in result["properties"]:
        assert raw[slice(*r["value_span"])].hex()==r["raw_value_hex"]
    assert result["properties"][2]["encoding"]=="ascii-nul"
    assert capture_basic_file_info(raw,[])["reader_comparison"]=="READER_DIVERGENCE_HELD"

def _zip(xml):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("C:/private/host/temp.project.xml",xml)
    return out.getvalue()

def test_project_xml_exact_native_parameter_and_no_temp_path():
    xml=b'<entry xmlns="http://www.w3.org/2005/Atom" xmlns:A="urn:schemas-autodesk-com:partatom"><title>Project X</title><A:features><A:feature><A:group><A:title>Identity Data</A:title><Project_Number type="system">X-42</Project_Number></A:group></A:feature></A:features></entry>'
    r=capture_project_information(_zip(xml))
    assert r["project_title"]=="Project X" and r["parameter_groups"][0]["parameters"][0]["literal"]=="X-42"
    assert r["embedded_entry_filename"]=="NOT_SURFACED" and "private" not in str(r)
    with pytest.raises(ValueError,match="DTD"):
        capture_project_information(_zip(b'<!DOCTYPE x [<!ENTITY y SYSTEM "file:///private">]><entry>&y;</entry>'))
