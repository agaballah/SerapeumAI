import struct
import pytest
from src.engine.extractors.pdf_font_mapping_evidence import _unicode_reverse_cmap,_declared_unicode


def sfnt():
    # Format 4: Arabic digits U+0660..0669 mapped to glyphs 1..10.
    s=struct.pack('>7H',4,32,0,4,4,1,0)+struct.pack('>2H',0x669,0xffff)+b'\0\0'+struct.pack('>2H',0x660,0xffff)+struct.pack('>2H',(1-0x660)&65535,1)+b'\0'*4
    table=struct.pack('>HHHHI',0,1,3,1,12)+s
    maxp=struct.pack('>IH',0x10000,11)
    offset=44
    header=b'\0\1\0\0'+struct.pack('>4H',2,0,0,0)
    return header+struct.pack('>4sIII',b'cmap',0,offset,len(table))+struct.pack('>4sIII',b'maxp',0,offset+len(table),len(maxp))+table+maxp


def test_arabic_numeric_font_map_and_conflicting_declared_unicode():
    m=_unicode_reverse_cmap(sfnt());assert m[1]=='٠' and m[3]=='٢' and m[10]=='٩'
    d=_declared_unicode(b'1 beginbfchar <0001> <0031> endbfchar\n1 beginbfrange <0003> <0004> [<002E> <0033>] endbfrange')
    assert d=={1:'1',3:'.',4:'3'}
    with pytest.raises(ValueError):_declared_unicode(b'2 beginbfchar <0001> <0031> <0001> <0032> endbfchar')


def test_truncated_font_and_unknown_unicode_mapping_fail_closed():
    with pytest.raises((ValueError,struct.error)):_unicode_reverse_cmap(sfnt()[:-3])
    with pytest.raises(ValueError):_declared_unicode(b'1 beginbfchar <01> <0031> endbfchar')

def test_exact_cmap_candidate_does_not_invent_unicode():
    m=_unicode_reverse_cmap(sfnt(),normalize=False,include_ambiguous=True)
    assert m[1]==["٠"] and m[10]==["٩"] and 65535 not in m
