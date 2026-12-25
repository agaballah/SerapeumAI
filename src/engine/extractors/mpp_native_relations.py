"""Validate literal MPP14 native dependency source evidence, not calculated lag."""
import re
import hashlib
import struct


def validate_relations(receipt):
    if receipt["status"] != "MPP_NATIVE_RELATION_SOURCE_REVIEW_ONLY":
        raise ValueError("Native relation receipt status")
    version = receipt["application_version"]
    if version not in (14, 15, 16):
        raise ValueError("Unqualified native relation version")
    for key in ("compobj_sha256", "meta_sha256", "data_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", receipt[key]):
            raise ValueError("Native relation source digest")
    rows = receipt["rows"]
    count, data_count = receipt["meta_count"], receipt["data_count"]
    if type(count) is not int or type(data_count) is not int or not isinstance(rows, list) or not (
        0 <= count == len(rows) <= 100000 and 0 <= data_count <= 100000
    ):
        raise ValueError("Native relation record accounting")
    active_offsets = set()
    for i, row in enumerate(rows):
        meta = bytes.fromhex(row["meta_hex"])
        data = bytes.fromhex(row["data_hex"])
        if len(meta) != 10 or len(data) != 20 or row["meta_offset"] != 16 + 10*i:
            raise ValueError("Native relation row shape")
        flag, offset = struct.unpack_from("<H2xi", meta)
        if offset < 0 or offset % 20 or offset >= data_count*20 or row["data_offset"] != offset:
            raise ValueError("Native relation source offset")
        uid, pred, succ, typ = struct.unpack_from("<iiiH", data)
        units, lag = struct.unpack_from("<Hi", data, 14) if version == 14 else (
            struct.unpack_from("<H", data, 18)[0], struct.unpack_from("<i", data, 14)[0]
        )
        expected = (str(uid), flag, pred, succ, typ, lag, units)
        fields = ("uid", "deleted_flag_raw", "predecessor_uid", "successor_uid", "relation_type_code", "lag_raw", "lag_unit_code")
        if tuple(row[k] for k in fields) != expected:
            raise ValueError("Native relation decoded values differ from source bytes")
        if flag == 0:
            if offset in active_offsets:
                raise ValueError("Duplicate active native relation offset")
            active_offsets.add(offset)
    return rows


def validate_raw_relation_layout(receipt):
    """Retain complete raw relation streams, never promote malformed pointers."""
    if receipt.get("status")!="MPP_NATIVE_RELATION_RAW_LAYOUT_HOLD" or receipt.get("application_version") not in (14,15,16):
        raise ValueError("Raw relation layout status/version")
    for name in ("compobj_sha256","meta_sha256","data_sha256"):
        if not isinstance(receipt.get(name),str) or not re.fullmatch(r"[0-9a-f]{64}",receipt[name]):
            raise ValueError("Raw relation source digest")
    chunks=receipt["chunks"]
    if not isinstance(chunks,list) or len(chunks)>2048:
        raise ValueError("Raw relation chunk budget")
    sizes={"FixedMeta":receipt["meta_bytes"],"FixedData":receipt["data_bytes"]}
    if any(type(v)!=int or not 0<=v<=64*1024*1024 for v in sizes.values()):
        raise ValueError("Raw relation stream size")
    offsets={k:0 for k in sizes};digests={k:hashlib.sha256() for k in sizes}
    for chunk in chunks:
        name=chunk["stream"];off=chunk["offset"];raw=bytes.fromhex(chunk["bytes_hex"])
        if name not in sizes or type(off)!=int or off!=offsets[name] or not 0<len(raw)<=65536 or off+len(raw)>sizes[name]:
            raise ValueError("Raw relation chunk location")
        offsets[name]+=len(raw);digests[name].update(raw)
    if offsets!=sizes or digests["FixedMeta"].hexdigest()!=receipt["meta_sha256"] or digests["FixedData"].hexdigest()!=receipt["data_sha256"]:
        raise ValueError("Raw relation stream digest/coverage")
    return chunks
