import struct
from types import SimpleNamespace
from src.document_processing.ezdgn_reader import _dimension_source_observation

def case(*, frame=(0.,1.,0.,0.), point=(20.,30.,4.), count=2, factor=1.):
    b=bytearray(530)
    struct.pack_into('<I',b,8,len(b)//2)
    b[0x85]=1;b[0x87]=count
    struct.pack_into('<d',b,0x78,factor)
    struct.pack_into('<4d',b,0x110,*frame)
    struct.pack_into('<3d',b,0x130,10.,10.,4.)
    struct.pack_into('<3d',b,0x160,*point)
    b[514:525]=b'\xff\xfe\x01\x00'+b'6" MIN'+b'\x00'
    raw=SimpleNamespace(element_type=33,primary_bytes=bytes(b),raw_bytes=bytes(b))
    e=SimpleNamespace(raw=raw,common=SimpleNamespace(range_uor=((0,0,0),(100,100,8))))
    m=SimpleNamespace(dimension=3,scale=.01,global_origin_uor=(0.,0.,0.),master_unit='ft')
    return _dimension_source_observation(e,m),b

def test_3d_raw_without_projection_or_display_authority():
    o,b=case()
    r=o['linear_3d_source_observation']
    assert r['status']=='LINEAR_3D_RAW_FRAME_REVIEW_ONLY' and not r['can_govern_measurement']
    assert r['raw_point_triples']==[(10.,10.,4.),(20.,30.,4.)]
    assert r['raw_frame_values']==(0.,1.,0.,0.) and r['frame_interpretation_status']=='UNQUALIFIED'
    assert o['escaped_marker_observations'][0]['literal_ascii']=='6" MIN'
    assert all(b[x['start']:x['end_exclusive']].hex()==x['hex'] for x in r['source_byte_spans'])
    assert 'scaled_projected_master_candidate' not in r and 'points_master' not in r
    assert o['display_value_status']=='NOT_DECODED_REVIEW_ONLY'
    assert 'linear_geometry_observation' not in o

def test_invalid_layout_held():
    for kw in ({'frame':(0.,2.,0.,0.)},{'point':(200.,2.,4.)},{'count':3},{'factor':float('nan')},{'point':(10.,10.,4.)}):
        o,_=case(**kw)
        r=o['linear_3d_source_observation']
        assert r['status']=='LINEAR_3D_LAYOUT_UNQUALIFIED_REVIEW_ONLY' and not r['can_govern_measurement']
        assert 'raw_point_triples' not in r
