"""TASKPRED absence and ambiguity are source holds, never raw row rollback."""
import json
from src.tests.test_real_legacy_office import run_ingest
from src.engine.extractors.p6_extractor import P6Extractor

def make(tmp, rows, tasks=None, project=None):
    lines=['%T\tPROJECT','%F\tproj_id\tproj_short_name']+(project or ['%R\tP1\tDemo'])
    lines+=['%T\tTASK','%F\ttask_id\tproj_id\twbs_id\ttask_name']+(tasks or ['%R\tA\tP1\tW1\tStart','%R\tB\tP1\tW1\tFinish'])
    lines+=['%T\tTASKPRED','%F\ttask_id\tpred_task_id\tpred_type\tlag_hr_cnt']+rows+['%E']
    p=tmp/'schedule.xer';p.write_text('\n'.join(lines),encoding='latin-1');return p

def test_native_missing_project_id_and_positive_negative_lags(tmp_path):
    p=make(tmp_path,['%R\tB\tA\tPR_FS\t16','%R\tB\tA\tPR_SS\t-8','%R\tB\tA\tPR_SS\t0'])
    result=P6Extractor().extract(str(p))
    relations=[r for r in result.records if r['type']=='p6_relation']
    assert all('proj_id' not in r['data'] and r['data']['projection_project_id']=='P1' for r in relations)
    db=run_ingest(tmp_path,[p])
    assert set(tuple(r) for r in db.execute('select p6_project_id,rel_type,lag from p6_relations'))=={('P1','PR_FS',16.),('P1','PR_SS',-8.),('P1','PR_SS',0.)}
    assert db.execute('select count(*) from p6_raw_rows').fetchone()[0]==6
    assert db.execute("select status from extraction_runs").fetchone()[0]=='SUCCESS'

def test_ambiguous_or_missing_endpoint_preserves_every_raw_row(tmp_path):
    p=make(tmp_path,['%R\tB\tA\tPR_FS\t0','%R\tC\tD\tPR_FS\t4'],tasks=['%R\tA\tP1\tW1\tStart','%R\tA\tP1\tW2\tDuplicate','%R\tB\tP1\tW1\tFinish'])
    db=run_ingest(tmp_path,[p])
    assert db.execute('select count(*) from p6_raw_rows').fetchone()[0]==6
    assert db.execute('select count(*) from p6_relations').fetchone()[0]==0
    assert db.execute('select count(*) from p6_activities').fetchone()[0]==1
    row=db.execute('select status,diagnostics_json from extraction_runs').fetchone()
    assert row[0]=='PARTIAL'
    holds=json.loads(row[1])['projection_holds'];assert len(holds)==4
    assert all(h['source_line']>0 for h in holds)

def test_cross_project_implicit_relation_is_not_guessed(tmp_path):
    p=make(tmp_path,['%R\tB\tA\tPR_FS\t0'],tasks=['%R\tA\tP1\tW1\tStart','%R\tB\tP2\tW2\tFinish'],project=['%R\tP1\tDemo1','%R\tP2\tDemo2'])
    r=P6Extractor().extract(str(p))
    assert r.metadata['partial']
    assert not any(x['type']=='p6_relation' for x in r.records)
    assert len([x for x in r.records if x['type']=='p6_raw_row'])==5

def test_unknown_lag_not_zero_and_missing_wbs_kept_as_raw(tmp_path):
    p=make(tmp_path,['%R\tB\tA\tPR_FS\t','%R\tB\tA\tPR_SS\t1e999'],tasks=['%R\tA\tP1\tW1\tStart','%R\tB\tP1\tW1\tFinish','%R\tC\tP1\t\tUnqualified'])
    db=run_ingest(tmp_path,[p])
    assert db.execute('select count(*) from p6_raw_rows').fetchone()[0]==6
    assert set(tuple(r) for r in db.execute('select rel_type,lag from p6_relations'))=={('PR_FS',None),('PR_SS',None)}
    assert db.execute('select count(*) from p6_activities').fetchone()[0]==3
    assert db.execute("select wbs_id from p6_activities where activity_id='C'").fetchone()[0]==''
    assert db.execute('select status from extraction_runs').fetchone()[0]=='PARTIAL'

def test_same_version_reprojection_replaces_stale_lags_without_touching_raw_rows(tmp_path):
    from unittest.mock import Mock
    from src.application.jobs.extract_job import ExtractJob
    p=make(tmp_path,['%R\tB\tA\tPR_FS\t16'])
    db=run_ingest(tmp_path,[p])
    vid=db.execute('select file_version_id from file_versions').fetchone()[0]
    raw_before=[tuple(r) for r in db.execute('select source_line,source_table,field_names_json,field_values_json from p6_raw_rows order by source_line')]
    db.execute('insert into p6_relations(relation_id,file_version_id,p6_project_id,pred_activity_id,succ_activity_id,rel_type,lag) values(?,?,?,?,?,?,?)',('stale',vid,'P1','A','B','PR_FS',0))
    db.commit()
    ExtractJob('rerun','offline',vid,extractor_name='p6').run({'db':db,'manager':Mock()})
    assert [tuple(r) for r in db.execute('select lag from p6_relations')]==[(16.0,)]
    assert [tuple(r) for r in db.execute('select source_line,source_table,field_names_json,field_values_json from p6_raw_rows order by source_line')]==raw_before
