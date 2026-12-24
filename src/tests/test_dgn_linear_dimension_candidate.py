import math
import struct
import unittest
from types import SimpleNamespace
from src.document_processing.ezdgn_reader import _linear_dimension_source_observation

class LinearCandidateTest(unittest.TestCase):
    def case(self, *, axes=(1.,0.,0.,1.), factor=40., subtype=1, count=2, bad_point=False, dimension=2, marker=None):
        b=bytearray(520)
        struct.pack_into("<I",b,8,len(b)//2)
        b[0x85]=subtype
        b[0x87]=count
        struct.pack_into("<d",b,0x78,factor)
        struct.pack_into("<4d",b,0x110,*axes)
        struct.pack_into("<3d",b,0x130,0.,0.,0.)
        struct.pack_into("<3d",b,0x160,500.,500. if bad_point else 0.,0.)
        if marker:b[498:498+len(marker)+5]=b'\xff\xfe\x01\x00'+marker+b'\x00'
        raw=SimpleNamespace(element_type=33,primary_bytes=bytes(b),raw_bytes=bytes(b))
        entity=SimpleNamespace(raw=raw,common=SimpleNamespace(range_uor=((0,0,0),(500,0,0))))
        model=SimpleNamespace(dimension=dimension,scale=0.0001,global_origin_uor=(0.,0.,0.),master_unit="'")
        return _linear_dimension_source_observation(entity,model)
    def test_projected_candidate_not_authority(self):
        out=self.case()
        self.assertEqual(out['status'],'LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY')
        self.assertAlmostEqual(out['scaled_projected_master_candidate'][0],2.)
        self.assertFalse(out['can_govern_measurement'])
        self.assertEqual(out['display_value_status'],'NOT_DECODED_REVIEW_ONLY')
    def test_override_never_promoted(self):
        out=self.case(marker=b'T/2')
        self.assertEqual(out['potential_text_override_observations'][0]['literal_ascii'],'T/2')
        self.assertFalse(out['can_govern_measurement'])
    def test_reject_invalid_or_unqualified_layout(self):
        for args in ({'axes':(2.,0.,0.,1.)},{'factor':float('nan')},{'factor':0.},{'subtype':53},{'count':255},{'bad_point':True},{'dimension':3}):
            with self.subTest(args=args):
                out=self.case(**args)
                self.assertEqual(out['status'],'LINEAR_LAYOUT_UNQUALIFIED_REVIEW_ONLY')
                self.assertFalse(out['can_govern_measurement'])

if __name__=='__main__':unittest.main()
