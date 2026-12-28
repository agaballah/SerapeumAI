"""Resource and syntax gates for untrusted XML/Office packages.

Intentionally conservative extraction limits for local engineer workstations.
Rejection retains the original through the normal archive path; it cannot be
read as an accepted extraction. No member is extracted to a filesystem path,
no DTD or external entity is processed, and no URI is requested.
"""
import io
import os
import stat
import zipfile
from xml.parsers import expat

MAX_PACKAGE_BYTES=256*1024*1024
MAX_UNCOMPRESSED_BYTES=512*1024*1024
MAX_PART_BYTES=96*1024*1024
MAX_MEMBERS=20_000
MAX_XML_DEPTH=128
MAX_XML_NODES=2_000_000
MAX_DOCUMENT_XML_BYTES=64*1024*1024
MAX_XER_BYTES=128*1024*1024
MAX_DXF_BYTES=256*1024*1024

class DocumentHold(ValueError):
    pass

def check_source_size(path,max_bytes,kind):
    from src.infra.persistence.windows_paths import io_path
    size=os.path.getsize(io_path(path))
    if size>max_bytes:
        raise DocumentHold(kind+" source exceeds local input byte budget; original retained")
    return size


def _check_xml(stream, limit, external=None):
    parser=expat.ParserCreate()
    depth=nodes=seen=0
    def refuse(*args):
        raise DocumentHold("DTD or external XML entity is not supported")
    def start(name,attrs):
        nonlocal depth,nodes
        depth+=1
        nodes+=1
        if depth>MAX_XML_DEPTH or nodes>MAX_XML_NODES:
            raise DocumentHold("XML structure exceeds local reader budget")
        if external is not None and name.rsplit(":",1)[-1]=="Relationship" and attrs.get("TargetMode","").casefold()=="external":
            # Hyperlinks are references, not embedded content. Preserve a
            # distinct count without dereferencing or treating the URI as data.
            key="hyperlinks" if attrs.get("Type","").rsplit("/",1)[-1]=="hyperlink" else "linked_content"
            external[key]+=1
    def end(name):
        nonlocal depth
        depth-=1
    parser.StartDoctypeDeclHandler=refuse
    parser.EntityDeclHandler=refuse
    parser.ExternalEntityRefHandler=refuse
    parser.StartElementHandler=start
    parser.EndElementHandler=end
    while payload:=stream.read(65536):
        seen+=len(payload)
        if seen>limit:raise DocumentHold("XML part exceeds local reader budget")
        parser.Parse(payload,False)
    parser.Parse(b"",True)
    return nodes

def validate_xml_bytes(data):
    """Apply the same DTD, entity, depth, node and byte gates to derivative sections."""
    if len(data)>MAX_DOCUMENT_XML_BYTES:
        raise DocumentHold("XML source exceeds local reader budget")
    return _check_xml(io.BytesIO(data),MAX_DOCUMENT_XML_BYTES)

def validate_xml_source(path):
    if os.path.getsize(path)>MAX_DOCUMENT_XML_BYTES:
        raise DocumentHold("XML source exceeds local reader budget")
    with open(path,"rb") as stream:
        _check_xml(stream,MAX_DOCUMENT_XML_BYTES)

def validate_decoded_xml_text(text,original_bytes):
    if type(text) is not str or type(original_bytes) is not int or original_bytes<0 or original_bytes>MAX_DOCUMENT_XML_BYTES:
        raise DocumentHold("XML source exceeds local reader budget")
    if len(text)>MAX_DOCUMENT_XML_BYTES:raise DocumentHold("Decoded XML source exceeds local reader budget")
    return _check_xml(io.StringIO(text),MAX_DOCUMENT_XML_BYTES)


def validate_office_package(path):
    if os.path.getsize(path)>MAX_PACKAGE_BYTES:
        raise DocumentHold("Office package exceeds local reader budget")
    with zipfile.ZipFile(path) as archive:
        members=archive.infolist()
        if len(members)>MAX_MEMBERS:
            raise DocumentHold("Office member count exceeds local reader budget")
        total=0;seen=set()
        for item in members:
            name=item.filename.rstrip("/")
            components=name.split("/")
            if (not name or item.filename.startswith("/") or "\\" in item.orig_filename or "\x00" in item.orig_filename
                    or any(p in ("",".","..") or ":" in p for p in components)):
                raise DocumentHold("Unsafe Office package member path")
            if name.casefold() in seen:
                raise DocumentHold("Duplicate or ambiguous Office package member")
            seen.add(name.casefold())
            if stat.S_ISLNK(item.external_attr>>16) or item.flag_bits&1:
                raise DocumentHold("Linked or encrypted Office member is unsupported")
            total+=item.file_size
            if item.file_size>MAX_PART_BYTES or total>MAX_UNCOMPRESSED_BYTES:
                raise DocumentHold("Office uncompressed content exceeds local reader budget")
        # Do not let the downstream XML library's configuration decide
        # whether external entities or deeply nested markup are acceptable.
        external={"hyperlinks":0,"linked_content":0}
        for item in members:
            if item.filename.lower().endswith((".xml",".rels")) and not item.is_dir():
                with archive.open(item) as stream:
                    _check_xml(stream,MAX_PART_BYTES,external if item.filename.lower().endswith(".rels") else None)
        return external

def external_content_holds(external):
    count=external.get("linked_content",0)
    return [f"{count} external Office content relationships not followed; original retained"] if count else []
