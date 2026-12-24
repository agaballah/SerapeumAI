"""Native saved identities are evidence, not physical entity or QTO approval."""
import gzip
import random
import struct
import pytest
from scripts.native_readers.rvt_source_metadata import capture_element_inventory,capture_saved_element_inventory

def test_2024_framed_native_table_checksum_and_fields():
    rng=random.Random(19)
    rows=[]; blocks=[]
    for i in range(1,5001):
        owner=i-1 or -1
        fields=[i,0,0,rng.randrange(1,2**30),rng.randrange(1,2**30),i,0,owner,-1,0]
        blocks.append(struct.pack("<10i",*fields))
        rows.append({"offset":6+(i-1)*40,"id_primary":i,"id_secondary":i,"owner_id":owner if owner!=-1 else None})
    data=b"\x00"*6+b"".join(blocks)+b"\x00"*24
    packed=b"\x00"*8+gzip.compress(data)
    assert len(packed)>64896
    raw=b"".join(packed[i:i+64896]+(b"x"*353 if len(packed[i:i+64896])==64896 else b"") for i in range(0,len(packed),64896))
    header={"decompressed_bytes":len(data),"record_count":len(rows)}
    ids=[r["id_primary"] for r in rows]
    ok=capture_element_inventory(raw,header,rows,ids,2024)
    assert ok["source_field_status"]=="SOURCE_2024_FIELDS_MATCH"
    assert ok["source_field_matches"]==len(rows) and not ok["physical_entity_count_verified"]
    rows[0]["owner_id"]=5
    assert capture_element_inventory(raw,header,rows,ids,2024)["source_field_status"]=="DECODER_SOURCE_FIELD_CONFLICT"
    corrupted=bytearray(raw);corrupted[500]^=1
    assert capture_element_inventory(bytes(corrupted),header,rows,ids,2024)["source_field_status"]=="DECODER_TABLE_REVIEW_ONLY"

def test_saved_inventory_review_only_and_mismatch():
    r={"id":1,"unique_id":"e3e052f9-0156-11d5-9301-0000863f27ad-00000001","class_name":"Wall","level_id":12}
    x=capture_saved_element_inventory([r],[1,2])
    assert x["unique_id_suffix_matches"]==1 and x["declared_only_count"]==1
    assert x["use"]=="NATIVE_SAVED_ELEMENT_REVIEW_ONLY" and not x["physical_entity_count_verified"]
    with pytest.raises(ValueError,match="duplicate"):capture_saved_element_inventory([r,r],[1])
    with pytest.raises(ValueError,match="duplicate"):capture_saved_element_inventory([r],[1,1])
