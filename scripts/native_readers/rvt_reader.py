"""Isolated optional RVT decoder executable entrypoint (no original writes)."""
import json
import sys
import warnings
from pathlib import Path
import rvt

def main():
    if len(sys.argv)!=4:
        return 2
    source,output,raw=map(Path,sys.argv[1:])
    if source.suffix.lower() not in (".rvt",".rfa") or output.suffix!=".ifc" or output.exists() or raw.exists() or source.stat().st_size>256*1024*1024:
        return 3
    f=rvt.RevitFile(str(source))
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always")
        derivative=f.write_ifc(mode="scaffold",allow_partial=False)
        diagnostics=json.loads(f.export_diagnostics_json())
        elements=f.decoded_elements()
    if len(derivative.encode("utf-8"))>256*1024*1024:
        return 4
    data={"reader_version":rvt.__version__,"revit_year":f.version,"element_counts":f.element_counts(),
          "unread_stream_count":len(f.unread_streams()),"warning_count":len(observed),
          "export_diagnostics":diagnostics,"record_cap_reached":len(elements)>50000,
          "elements":elements[:50000]}
    encoded=json.dumps(data,ensure_ascii=False,default=str)
    if len(encoded.encode("utf-8"))>256*1024*1024:
        return 5
    output.write_text(derivative,encoding="utf-8")
    raw.write_text(encoded,encoding="utf-8")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
