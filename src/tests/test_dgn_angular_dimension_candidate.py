import struct
from types import SimpleNamespace

from src.document_processing.ezdgn_reader import _angular_dimension_source_observation


def candidate(points=((576., -24., 0.), (516., -24., 0.), (576., 96., 0.)),
              axes=(1.,0.,0.,1.), dimension=2, count=3, factor=1.):
    b=bytearray(488)
    struct.pack_into("<I",b,8,len(b)//2)
    b[0x85]=5
    b[0x87]=count
    struct.pack_into("<d",b,0x78,factor)
    struct.pack_into("<4d",b,0x110,*axes)
    for offset,pt in zip((304,352,400),points):
        struct.pack_into("<3d",b,offset,*pt)
    raw=SimpleNamespace(element_type=33,primary_bytes=bytes(b),raw_bytes=bytes(b))
    entity=SimpleNamespace(raw=raw,common=SimpleNamespace(range_uor=((470,-124,0),(676,96,0))))
    model=SimpleNamespace(dimension=dimension,scale=1/12,global_origin_uor=(0.,0.,0.),master_unit="'")
    return _angular_dimension_source_observation(entity,model)


def test_reflex_angle_and_exact_source_offsets():
    r=candidate()
    assert r["status"]=="ANGULAR_GEOMETRY_CANDIDATE_REVIEW_ONLY"
    assert r["candidate_sweep_degrees"]==270
    assert r["point_byte_offsets"]==[304,352,400]
    assert r["display_value_status"]=="NOT_DECODED_REVIEW_ONLY"
    assert not r["can_govern_measurement"]


def test_reverse_ray_orientation_and_rejection():
    assert candidate(points=((576.,-24.,0.),(576.,96.,0.),(516.,-24.,0.)))["candidate_sweep_degrees"]==90
    for kwargs in ({"count":4},{"dimension":3},{"axes":(1.,0.,0.,-1.)},{"factor":2.},
                   {"points":((576.,-24.,0.),(576.,-24.,0.),(576.,96.,0.))},
                   {"points":((576.,-24.,0.),(516.,-24.,0.),(700.,96.,0.))}):
        r=candidate(**kwargs)
        assert r["status"]=="ANGULAR_LAYOUT_UNQUALIFIED_REVIEW_ONLY"
        assert not r["can_govern_measurement"]
