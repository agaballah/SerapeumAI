"""Source fixture control only; actual whole 269-room oracle is separate EV536."""
import copy
import pytest
from src.engine.quantity.ifc_space_profile_area import area_register
from src.workers.document_review_operations import validate_operation

def fixture():
    rows=[]
    def node(i,t,**kw):rows.append([i,t,'0'*64,kw]);return i
    node(1,'IFCUNITASSIGNMENT',Units=[2,3,4])
    for i,t,n in ((2,'LENGTHUNIT','METRE'),(3,'AREAUNIT','SQUARE_METRE'),(4,'PLANEANGLEUNIT','RADIAN')):
        node(i,'IFCSIUNIT',UnitType=t,Name=n,Prefix=None)
    node(5,'IFCCARTESIANPOINT',Coordinates=[0.,0.,0.])
    node(6,'IFCAXIS2PLACEMENT3D',Location=5,Axis=None,RefDirection=None)
    node(7,'IFCLOCALPLACEMENT',PlacementRelTo=None,RelativePlacement=6)
    node(8,'IFCDIRECTION',DirectionRatios=[0.,0.,1.])
    node(9,'IFCPRODUCTDEFINITIONSHAPE',Representations=[10])
    node(10,'IFCSHAPEREPRESENTATION',RepresentationIdentifier='Body',RepresentationType='SweptSolid',Items=[11])
    node(11,'IFCEXTRUDEDAREASOLID',Position=6,ExtrudedDirection=8,Depth=2.,SweptArea=12)
    node(12,'IFCARBITRARYPROFILEDEFWITHVOIDS',ProfileType='AREA',OuterCurve=13,InnerCurves=[14])
    node(13,'IFCPOLYLINE',Points=[20,21,22,23,20])
    node(14,'IFCPOLYLINE',Points=[24,25,26,27,24])
    for i,c in enumerate(((0,0),(4,0),(4,3),(0,3),(1,1),(1,2),(2,2),(2,1)),20):
        node(i,'IFCCARTESIANPOINT',Coordinates=list(c))
    return {'nodes':rows,'unit_step':1,'spaces':[{'guid':'fixture','step':100,'name':'Room','placement_step':7,'representation_step':9,'quantity_links':[]}]}

def test_explicit_closed_outer_and_void_order():
    f=fixture();row=area_register(f)[0]
    assert row['profile_area_m2'] in ('11','11.0','11.00') and float(row['outer_m2'])==12 and float(row['voids_m2'])==1
    # Intentional omitted final closure in outer ring.
    next(n[3] for n in f['nodes'] if n[0]==13)['Points']=[20,21,22,23]
    assert area_register(f)[0]['status']=='HOLD_UNSUPPORTED_SOURCE_GEOMETRY'

def test_non_horizontal_or_missing_placement_holds():
    f=fixture();f['spaces'][0]['placement_step']=None
    assert area_register(f)[0]['profile_area_m2'] is None
    f=fixture();next(n[3] for n in f['nodes'] if n[0]==8)['DirectionRatios']=[1,0,0]
    assert area_register(f)[0]['profile_area_m2'] is None

def test_fixed_scope_operation_only():
    validate_operation('ifc_material_operation',{'kind':'ifc_space_profile_inventory'})
    with pytest.raises(ValueError):validate_operation('ifc_material_operation',{'kind':'ifc_space_profile_inventory','arbitrary_path':'bad'})
