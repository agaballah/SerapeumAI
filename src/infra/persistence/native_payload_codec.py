"""Lossless project-local storage for bounded PDF native source chunks.

SQLite's existing raw_json column permits TEXT (legacy) or an explicit
versioned BLOB. Only the three validated PDF chunk families are compacted.
The application decodes before exposing raw_json; exact payload SHA and
existing derivative SHA remain unchanged. No source, page or fact is omitted.
"""
from __future__ import annotations
import hashlib,sqlite3,struct,zlib

MAGIC=b"SERAPDFZ1\x00"
HEADER=len(MAGIC)+4+32
MAX_RAW_BYTES=65536
MIN_RAW_BYTES=1024
RECORD_TYPES=frozenset({"pdf_raw_vector_chunk","pdf_raw_text_chunk","pdf_authored_text_operand_chunk"})

def encode_payload(text,expected_sha):
    """Return TEXT when small/incompressible; otherwise one bounded BLOB."""
    raw=text.encode("utf-8")
    if len(raw)>MAX_RAW_BYTES:raise ValueError("Native PDF record exceeds source chunk bound")
    digest=hashlib.sha256(raw).digest()
    if digest.hex()!=expected_sha:raise ValueError("Native PDF source chunk identity differs")
    if len(raw)<MIN_RAW_BYTES:return text
    compressed=zlib.compress(raw,level=3)
    framed=MAGIC+struct.pack(">I",len(raw))+digest+compressed
    # Avoid wasting CPU/storage for poorly compressible source records.
    if len(framed)*5>len(raw)*4:return text
    return framed

def decode_payload(value,expected_sha=None):
    """Return original UTF-8 JSON text; reject malformed or oversized frames."""
    if isinstance(value,str):
        if expected_sha is not None and hashlib.sha256(value.encode("utf-8")).hexdigest()!=expected_sha:
            raise ValueError("Native source TEXT SHA mismatch")
        return value
    if not isinstance(value,bytes) or not value.startswith(MAGIC) or len(value)<=HEADER or len(value)>MAX_RAW_BYTES:
        raise ValueError("Unrecognized compact native source record")
    size=struct.unpack(">I",value[len(MAGIC):len(MAGIC)+4])[0]
    original_sha=value[len(MAGIC)+4:HEADER]
    if not MIN_RAW_BYTES<=size<=MAX_RAW_BYTES or len(value)>=size:
        raise ValueError("Compact native record size declaration invalid")
    try:
        decoder=zlib.decompressobj()
        raw=decoder.decompress(value[HEADER:],size+1)
        if len(raw)!=size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Compact native source stream length invalid")
    except zlib.error as exc:raise ValueError("Compact native source stream invalid") from exc
    if hashlib.sha256(raw).digest()!=original_sha or expected_sha is not None and original_sha.hex()!=expected_sha:
        raise ValueError("Compact native source SHA mismatch")
    try:return raw.decode("utf-8","strict")
    except UnicodeError as exc:raise ValueError("Compact native source UTF-8 invalid") from exc

def decoded_sqlite_row(cursor,row):
    """Preserve normal sqlite3.Row API; decode only explicit raw_json BLOBs.
    SQL JSON operations on compact storage require decoding first. All app
    PDF source review routes select raw_json then validate actual payload.
    """
    values=None
    for i,value in enumerate(row):
        if isinstance(value,bytes) and cursor.description[i][0]=="raw_json":
            if values is None:values=list(row)
            try:values[i]=decode_payload(value)
            except ValueError as exc:raise sqlite3.DataError("Compact native source payload invalid") from exc
    return sqlite3.Row(cursor,tuple(values) if values is not None else row)

def verify_compact_rows(conn):
    """Validate existing project compact rows without registering SQL functions
    or trusting database-side schema code; legacy TEXT rows remain unchanged."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_reader_records'").fetchone():return 0
    count=0
    for kind,payload,sha in conn.execute("""SELECT record_type,
        CASE WHEN length(raw_json)<=? THEN raw_json END,derivative_sha256
        FROM native_reader_records WHERE typeof(raw_json)='blob'""",(MAX_RAW_BYTES,)):
        if kind not in RECORD_TYPES:raise ValueError("Unknown compact native source family")
        decode_payload(payload,sha);count+=1
    return count
