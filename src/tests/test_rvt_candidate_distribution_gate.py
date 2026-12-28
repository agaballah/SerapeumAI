"""Source-only pinned wheel/tag/Cargo receipt checks; no Windows build."""
import hashlib,json,sys,zipfile
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from stage_rvt_mpp_trial_readers import verify_rvt_candidate_sources

@pytest.mark.parametrize('fault',[None,'wrong_hash','different_notice_license','missing_notice','duplicate','wrong_lock'])
def test_candidate_registry_source_gate(tmp_path,fault):
    version='0.31.0';check='a'*64;lock=tmp_path/'Cargo.lock';lock.write_text('[[package]]\nname="crate"\nversion="1.0.0"\nsource="registry+https://github.com/rust-lang/crates.io-index"\nchecksum="'+check+'"\n');wheel=tmp_path/'candidate.whl';receipt=tmp_path/'receipt.json';prefix=f'rvt-{version}.dist-info/'
    comp={'name':'crate','version':'1.0.0','bom-ref':'registry+https://github.com/rust-lang/crates.io-index#crate@1.0.0','hashes':[{'alg':'SHA-256','content':('b'*64 if fault=='wrong_hash' else check)}],'licenses':[{'expression':'MIT'}]}
    with zipfile.ZipFile(wheel,'w') as z:
        z.writestr(prefix+'sboms/rvt-py.cyclonedx.json',json.dumps({'components':[comp,comp] if fault=='duplicate' else [comp]}));z.writestr(prefix+'licenses/LICENSE','license')
        if fault!='missing_notice':z.writestr(prefix+'licenses/NOTICE','notice')
    row={'name':'crate','version':'1.0.0','sha256':check,'licenses':[{'expression':'Apache-2.0' if fault=='different_notice_license' else 'MIT'}],'status':'SOURCE_HASH_MATCH','notices':[{'path':'LICENSE'}]};receipt.write_text(json.dumps({'cargo_lock_sha256':('b'*64 if fault=='wrong_lock' else hashlib.sha256(lock.read_bytes()).hexdigest()),'sources':[row]}))
    if fault is None:assert verify_rvt_candidate_sources(wheel,lock,receipt,version,1)==1
    else:
        with pytest.raises(ValueError):verify_rvt_candidate_sources(wheel,lock,receipt,version,1)
