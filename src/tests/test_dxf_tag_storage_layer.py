from ezdxf.entities.dxfentity import DXFTagStorage
from ezdxf.lldxf.extendedtags import ExtendedTags
from src.engine.extractors.dxf_extractor import DXFExtractor

def tags(text):
    e=DXFTagStorage()
    e.xtags=ExtendedTags.from_text(text)
    return e

def test_common_subclass_source_layer_not_table_group8():
    e=tags("0\nACAD_TABLE\n5\nA\n100\nAcDbEntity\n8\nArchitectural\n100\nAcDbTable\n8\nCellOther\n")
    r=DXFExtractor._tag_storage_layer(e,"0")
    assert r["source_layer"]=="Architectural" and r["namespace_layer"]=="0"
    assert r["status"]=="SOURCE_COMMON_ENTITY_LAYER" and r["engineering_authority"]=="NONE"

def test_duplicate_or_missing_layer_holds():
    for text in (
        "0\nACAD_TABLE\n100\nAcDbEntity\n8\nOne\n8\nTwo\n100\nAcDbTable\n8\nWrong\n",
        "0\nACAD_TABLE\n100\nAcDbEntity\n100\nAcDbTable\n8\nWrong\n",
        "0\nACAD_TABLE\n100\nAcDbEntity\n8\nOne\n100\nAcDbEntity\n8\nTwo\n"):
        r=DXFExtractor._tag_storage_layer(tags(text),"0")
        assert r["status"]=="SOURCE_LAYER_HELD" and "source_layer" not in r

def test_regular_native_entity_not_overridden():
    import ezdxf
    e=ezdxf.new().modelspace().add_line((0,0),(1,1),dxfattribs={"layer":"Real"})
    assert DXFExtractor._tag_storage_layer(e,"Real") is None
