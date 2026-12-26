"""Source qualification route for an independent, non-authoritative OCR pass."""
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from src.engine.extractors.rapid_ocr_worker import PINS, VERSIONS, MAX_PIXELS, MAX_JSON, MAX_OBSERVATIONS, asset_paths, digest
from src.infra.services.reader_process_environment import reader_environment


def _validate_observation(row,width,height,held):
    if not isinstance(row,dict) or not isinstance(row.get('text'),str) or not row['text'].strip() or len(row['text'])>4096:
        raise ValueError('Independent OCR observation text invalid')
    poly=row.get('source_polygon_px');box=row.get('bbox_px');confidence=row.get('confidence_raw')
    def numeric(v):return type(v) in (int,float) and math.isfinite(v)
    if (not isinstance(poly,list) or len(poly)!=4 or any(not isinstance(q,list) or len(q)!=2 or not all(numeric(v) for v in q) for q in poly) or
            not isinstance(box,list) or len(box)!=4 or not all(numeric(v) for v in box) or not numeric(confidence) or not 0<=confidence<=1):
        raise ValueError('Independent OCR observation geometry invalid')
    xs,ys=zip(*poly)
    if box!=[min(xs),min(ys),max(xs),max(ys)]:raise ValueError('Independent OCR bounding box mismatch')
    valid=0<=box[0]<box[2]<=width and 0<=box[1]<box[3]<=height
    if valid==held or (held and row.get('reason')!='OUTSIDE_SOURCE_PIXELS'):
        raise ValueError('Independent OCR source-region disposition mismatch')
    if any(type(row.get(key)) is not int or row[key]<1 for key in ('block','paragraph','line','word')):
        raise ValueError('Independent OCR observation sequence invalid')


def source_candidate_enabled():
    """Explicit developer-source opt-in; never activates a frozen application."""
    return not getattr(sys,'frozen',False) and bool(os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_ASSETS'))


def independent_image_candidate(image, *, ruled_cells=None, timeout=60):
    # Never use source overrides or launch unrestricted code in frozen builds.
    # The final app-owned Windows isolated runtime has not yet been qualified.
    if not source_candidate_enabled():
        return None
    assets = os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_ASSETS')
    base = {'strategy': 'INDEPENDENT_RAPIDOCR', 'status': 'UNAVAILABLE', 'angle_degrees': 0,
            'psm': None, 'languages': 'eng_candidate_only', 'words': [], 'lines': [], 'authority': 'OCR_REVIEW_ONLY'}
    try:
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=60:
            raise ValueError("Independent OCR time budget invalid")
        if image.mode != 'RGB' or not 0 < image.width * image.height <= MAX_PIXELS:
            raise ValueError('Independent OCR image pixel budget exceeded')
        asset_paths(assets)
        runner = Path(__file__).with_name('rapid_ocr_worker.py').resolve()
        dependencies = [str(Path(p).resolve(strict=True)) for p in os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_DEPS', '').split(os.pathsep) if p]
        with tempfile.TemporaryDirectory(prefix='serapeum-independent-ocr-') as tmp:
            workspace = Path(tmp); source = workspace / 'frame.png'; output = workspace / 'candidate.json'
            image.save(source, format='PNG')
            png_digest = digest(source); pixel_digest = hashlib.sha256(image.tobytes()).hexdigest()
            command = [sys.executable, '-I', str(runner), str(source), str(output), str(Path(assets).resolve()), *dependencies]
            if ruled_cells is not None:
                from src.engine.extractors.ruled_cell_ocr_review import validate_request
                validate_request(ruled_cells,image.width,image.height)
                cells_path=workspace/"cells.json"
                cells_path.write_text(json.dumps(ruled_cells,allow_nan=False),encoding="utf-8")
                command += ["--ruled-cells",str(cells_path)]
            table_asset=os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_ARABIC_ASSET');table_fonts=os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_FONTS')
            if table_asset:command += ['--table-arabic-asset',str(Path(table_asset).resolve())]
            if table_fonts:command += ['--table-font-dir',str(Path(table_fonts).resolve())]
            if os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_DIMENSION_ROWS')=='1':command += ['--dimension-rows']
            if os.environ.get('SERAPEUM_RAPID_OCR_SOURCE_STACKED_FRACTIONS')=='1':command += ['--stacked-fractions']
            env=reader_environment(sys.executable,workspace)
            # The source worker's inherited 2 GiB virtual-memory budget
            # must remain intact. Prevent BLAS/OpenMP pools reserving many
            # native stacks before ONNX's own bounded inference threads.
            env.update({"OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","MKL_NUM_THREADS":"1","NUMEXPR_NUM_THREADS":"1"})
            subprocess.run(command, cwd=workspace, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout, check=True, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0)
            if (not output.is_file() or output.is_symlink() or output.stat().st_size > MAX_JSON or
                    getattr(output.lstat(), 'st_file_attributes', 0) & 0x400 or digest(source) != png_digest):
                raise ValueError('Independent OCR output or disposable source invalid')
            received = json.loads(output.read_text(encoding='utf-8'))
            if (received.get('schema') != 'independent-raster-ocr/v1' or received.get('model_sha256') != PINS or received.get('engine_versions') != VERSIONS or
                    received.get('authority') != 'OCR_REVIEW_ONLY' or received.get('strategy') != base['strategy'] or
                    received.get('coordinate_space') != 'original_image_pixels_top_left' or
                    received.get('width') != image.width or received.get('height') != image.height or
                    received.get('rgb_pixel_sha256') != pixel_digest or received.get('staged_png_sha256') != png_digest or
                    received.get('status') not in ('UNVERIFIED','NO_WORDS')):
                raise ValueError('Independent OCR provenance mismatch')
            rows = received.get('words'), received.get('lines'), received.get('geometry_holds')
            if not all(isinstance(q,list) for q in rows) or sum(map(len,rows)) > MAX_OBSERVATIONS:
                raise ValueError('Independent OCR observation envelope invalid')
            for group,held in zip(rows,(False,False,True)):
                for row in group:_validate_observation(row,image.width,image.height,held)
            if ruled_cells is not None:
                from src.engine.extractors.ruled_cell_ocr_review import validate_receipt
                import numpy as np
                validate_receipt(received.get("ruled_cell_review"),ruled_cells,np.asarray(image.convert("L"),dtype=np.uint8))
            elif "ruled_cell_review" in received:
                raise ValueError("Unsolicited source cell review.")
            if 'table_review' in received:
                from src.engine.extractors.raster_table_candidates import validate_table_receipt
                validate_table_receipt(received['table_review'],image.width,image.height)
            if 'dimension_row_review' in received:
                dimension_review=received['dimension_row_review']
                if dimension_review.get('status')=='UNAVAILABLE':
                    if dimension_review.get('schema') not in ('dimension-row-review/v1','dimension-row-review/v2') or dimension_review.get('authority')!='OCR_REVIEW_ONLY' or not isinstance(dimension_review.get('reason'),str):raise ValueError('Invalid dimension row failure receipt')
                else:
                    from src.engine.extractors.dimension_row_candidates import validate_dimension_rows
                    validate_dimension_rows(dimension_review,image.width,image.height)
            if 'stacked_fraction_review' in received:
                from src.engine.extractors.stacked_fraction_candidates import validate_stacked_fractions
                validate_stacked_fractions(received['stacked_fraction_review'],image.width,image.height)
            return received
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,subprocess.SubprocessError) as exc:
        return {**base,'reason':f'{type(exc).__name__}: {str(exc)[:180]}'}
