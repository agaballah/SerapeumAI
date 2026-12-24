import struct
from types import SimpleNamespace as NS
import pytest
from src.document_processing.ezdgn_reader import _v8_spline_source_observations


def fixture(typ, values):
    def entity(t, i, data, role, vertices=()):
        raw=NS(element_type=t,index=i,stream_path='source',inflated_offset=i*200,
               primary_bytes=bytes(data),raw_bytes=bytes(data),role=role)
        return NS(raw=raw,common=NS(element_id=i+500),data=NS(vertices=vertices))
    hdr=bytearray(120);struct.pack_into('<I',hdr,104,2)
    struct.pack_into('<II',hdr,112,3,3 if typ==26 else 0)
    scalar=bytearray(32)+struct.pack('<'+'d'*len(values),*values)
    struct.pack_into('<I',scalar,8,len(scalar)//2)
    parent=entity(27,10,hdr,'header');pole=entity(21,12 if typ==26 else 11,b'','component',[(0,0)]*3)
    child=entity(typ,11 if typ==26 else 12,scalar,'component')
    return NS(metadata=NS(storage_path='model'),elements=[parent,child,pole] if typ==26 else [parent,pole,child]),child

@pytest.mark.parametrize('typ,values,kind',[(26,[.25,.5,.75],'KNOTS'),(28,[.5,1,.5],'WEIGHTS')])
def test_exact_source_scalar_and_parent(typ,values,kind):
    m,c=fixture(typ,values);r,=_v8_spline_source_observations(m).values()
    assert r['values']==values and r['scalar_kind']==kind and r['parent_native_record_id']=='model:10'
    assert r['value_source_span']==[32,56] and not r['can_govern_measurement']
    assert r['generic_component_display_header_status']=='NOT_APPLICABLE_SCALAR_PAYLOAD'
    c.raw.index=99;assert not _v8_spline_source_observations(m)

@pytest.mark.parametrize('typ,values',[(26,[.25,.75,.5]),(28,[.5,0,.5]),(28,[.5,float('nan'),.5]),(26,[.25,.5])])
def test_malformed_or_incomplete_scalar_held(typ,values):
    m,_=fixture(typ,values);assert not _v8_spline_source_observations(m)
