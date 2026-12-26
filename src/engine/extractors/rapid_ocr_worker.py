"""Bounded, source-only independent OCR candidate worker; never certifies facts."""
from __future__ import annotations
import hashlib
import json
import math
import socket
import sys
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

PINS = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}
VERSIONS = {"rapidocr": "3.10.1", "onnxruntime": "1.32.0"}
MAX_PIXELS = 48_000_000  # up to 144 MB RGB; preserves the 7200x4800 public drawing
MAX_OBSERVATIONS = 10_000
MAX_JSON = 32 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def asset_paths(model_dir):
    root = Path(model_dir)
    if not root.is_dir() or root.is_symlink() or getattr(root.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('Exact local independent OCR asset directory unavailable')
    root = root.resolve()
    paths = {}
    for name, sha in PINS.items():
        path = root / name
        if (not path.is_file() or path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400
                or path.stat().st_size > 32 * 1024 * 1024 or path.resolve().parent != root or digest(path) != sha):
            raise ValueError('Independent OCR model identity mismatch: ' + name)
        paths[name] = path
    return paths


def _blocked(*args, **kwargs):
    raise RuntimeError('Network use denied in source OCR qualification worker')


def _observation(text, score, polygon, width, height, line, word):
    # Preserve original floating-point coordinates, but hold any invalid box.
    text = str(text)
    if not text.strip() or len(text) > 4096:
        raise ValueError('Invalid OCR text length')
    confidence = float(score)
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError('Invalid OCR confidence')
    points = [[float(x), float(y)] for x, y in polygon]
    if len(points) != 4 or not all(math.isfinite(v) for point in points for v in point):
        raise ValueError('Invalid OCR polygon')
    xs, ys = zip(*points)
    box = [min(xs), min(ys), max(xs), max(ys)]
    return {"text": text, "confidence_raw": confidence, "source_polygon_px": points,
            "bbox_px": box, "block": 1, "paragraph": 1, "line": line, "word": word,
            "source_region_valid": 0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height}


def extract(source, model_dir, table_arabic_asset=None, table_font_dir=None, dimension_rows=False, stacked_fractions=False, ruled_cells=None):
    paths = asset_paths(model_dir)
    if any(version(name) != expected for name, expected in VERSIONS.items()):
        raise ValueError('Independent OCR engine version mismatch')
    from PIL import Image
    with Image.open(source) as image:
        width, height = image.size
        if image.format != 'PNG' or image.mode != 'RGB' or width * height > MAX_PIXELS:
            raise ValueError('Independent OCR requires bounded disposable RGB frame')
        pixel_hash = hashlib.sha256(image.tobytes()).hexdigest()
    # The source-only child restricts Python network calls. Installed Windows
    # use additionally requires qualified, capability-free OS isolation.
    with patch.object(socket.socket, 'connect', _blocked), patch.object(socket.socket, 'connect_ex', _blocked), \
            patch.object(socket, 'create_connection', _blocked), patch.object(socket, 'getaddrinfo', _blocked), \
            patch.object(socket.socket, 'sendto', _blocked):
        import onnxruntime as ort
        ort.disable_telemetry_events()
        from rapidocr import RapidOCR
        engine = RapidOCR(params={
            'Det.model_path': str(paths['PP-OCRv6_det_small.onnx']),
            'Rec.model_path': str(paths['PP-OCRv6_rec_small.onnx']),
            'Cls.model_path': str(paths['ch_ppocr_mobile_v2.0_cls_mobile.onnx']),
            'EngineConfig.onnxruntime.intra_op_num_threads': 2,
            'EngineConfig.onnxruntime.inter_op_num_threads': 1,
            'Global.log_level': 'warning',
        })
        if ruled_cells is not None:
            import importlib.util
            import numpy as np
            from PIL import ImageOps
            # No separate model or provider: reuse the already pinned engine.
            spec=importlib.util.spec_from_file_location("ruled_cell_ocr_review",Path(__file__).with_name("ruled_cell_ocr_review.py"))
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            with Image.open(source) as image:
                gray=np.asarray(image.convert("L"),dtype=np.uint8).copy()
            def recognize(crop):
                yy,xx=np.where(crop<170)
                if not len(yy):return "",None
                raw=Image.fromarray(crop[yy.min():yy.max()+1,xx.min():xx.max()+1])
                factor=min(4.,6000/max(raw.width,raw.height),math.sqrt(3_000_000/(raw.width*raw.height)))
                # Limit the analysis allocation for unusually long cells.
                # A bounded scale and source receipt are never geometry claims.
                im=ImageOps.expand(raw.resize((max(1,round(raw.width*factor)),max(1,round(raw.height*factor))),Image.Resampling.BICUBIC),border=8,fill=255).convert("RGB")
                result=engine(np.array(im)[:,:,::-1].copy(),use_det=False,use_cls=False,use_rec=True,text_score=.0)
                return (str(result.txts[0]),float(result.scores[0])) if result.txts else ("",None)
            review=module.review_cells(gray,ruled_cells,recognize)
            module.validate_receipt(review,ruled_cells,gray)
            asset_paths(model_dir)
            return {"schema":"independent-raster-ocr/v1","status":"UNVERIFIED","strategy":"INDEPENDENT_RAPIDOCR",
                    "angle_degrees":0,"psm":None,"languages":"eng_candidate_only","engine_versions":VERSIONS,
                    "model_sha256":PINS,"coordinate_space":"original_image_pixels_top_left","width":width,"height":height,
                    "rgb_pixel_sha256":pixel_hash,"staged_png_sha256":digest(source),"authority":"OCR_REVIEW_ONLY",
                    "execution":"SOURCE_CHILD_PYTHON_NETWORK_GUARD_ONLY","words":[],"lines":[],"geometry_holds":[],
                    "ruled_cell_review":review}
        result = engine(str(source), return_word_box=True)
        dimension_review=None
        if dimension_rows:
            try:
                import importlib.util
                import cv2
                import numpy as np
                spec=importlib.util.spec_from_file_location("source_dimension_row_candidates",Path(__file__).with_name("dimension_row_candidates.py"))
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                def recognize_crop(crop):
                    r=engine(cv2.cvtColor(np.asarray(crop.convert("RGB")),cv2.COLOR_RGB2BGR),use_det=False,use_cls=False,use_rec=True)
                    return (r.txts[0],r.scores[0]) if r.txts else ("",0.)
                with Image.open(source) as image:
                    dimension_review=module.extract_dimension_rows(image,recognize_crop)
                module.validate_dimension_rows(dimension_review,width,height)
            except Exception as exc:
                dimension_review={"schema":"dimension-row-review/v2","authority":"OCR_REVIEW_ONLY","status":"UNAVAILABLE","reason":f"{type(exc).__name__}: {str(exc)[:160]}"}
        fraction_review=None
        if stacked_fractions:
            try:
                import importlib.util
                import cv2
                import numpy as np
                spec=importlib.util.spec_from_file_location("source_stacked_fraction_candidates",Path(__file__).with_name("stacked_fraction_candidates.py"))
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                def recognize_fraction(crop):
                    r=engine(cv2.cvtColor(np.asarray(crop.convert("RGB")),cv2.COLOR_RGB2BGR),use_det=False,use_cls=False,use_rec=True)
                    return (r.txts[0],r.scores[0]) if r.txts else ("",0.)
                with Image.open(source) as image:
                    fraction_review=module.extract_stacked_fractions(image,recognize_fraction)
                module.validate_stacked_fractions(fraction_review,width,height)
            except Exception as exc:
                fraction_review={"schema":"stacked-fraction-review/v1","authority":"OCR_REVIEW_ONLY","coordinate_space":"original_image_pixels_top_left","width":width,"height":height,"status":"UNAVAILABLE","rows":[],"holds":[f"{type(exc).__name__}: {str(exc)[:160]}"]}
        table_review=None
        if table_arabic_asset or table_font_dir:
            try:
                if not table_arabic_asset or not table_font_dir:raise ValueError('Both exact Arabic OCR model and font assets required')
                # Isolated source child has no ambient script search paths.
                import importlib.util
                spec=importlib.util.spec_from_file_location('source_raster_table_candidates',Path(__file__).with_name('raster_table_candidates.py'))
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                import cv2
                from rapidocr import LangRec,OCRVersion,ModelType
                def arabic_engine(model):
                    return RapidOCR(params={'Det.model_path':str(paths['PP-OCRv6_det_small.onnx']),
                        'Cls.model_path':str(paths['ch_ppocr_mobile_v2.0_cls_mobile.onnx']),'Rec.model_path':str(model),
                        'Rec.lang_type':LangRec.ARABIC,'Rec.ocr_version':OCRVersion.PPOCRV5,'Rec.model_type':ModelType.MOBILE,
                        'EngineConfig.onnxruntime.intra_op_num_threads':2,'EngineConfig.onnxruntime.inter_op_num_threads':1,'Global.log_level':'warning'})
                bgr=cv2.imread(str(source),cv2.IMREAD_COLOR)
                if bgr is None or bgr.shape[:2]!=(height,width):raise ValueError('Table source pixel dimensions differ')
                table_review=module.extract_table_candidates(bgr,table_arabic_asset,table_font_dir,arabic_engine)
            except Exception as exc:
                table_review={'status':'UNAVAILABLE','authority':'OCR_REVIEW_ONLY','reason':f'{type(exc).__name__}: {str(exc)[:160]}'}

    words, lines, holds = [], [], []
    boxes = result.boxes if result.boxes is not None else []
    texts = result.txts if result.txts is not None else []
    scores = result.scores if result.scores is not None else []
    if len(boxes) != len(texts) or len(texts) != len(scores) or len(texts) > MAX_OBSERVATIONS:
        raise ValueError('Independent OCR line alignment invalid')
    def accept(target, row, kind):
        if row.pop('source_region_valid'):
            target.append(row)
        else:
            holds.append({**row, 'kind': kind, 'reason': 'OUTSIDE_SOURCE_PIXELS'})
        if len(words) + len(lines) + len(holds) > MAX_OBSERVATIONS:
            raise ValueError('Independent OCR observation budget exceeded')
    for index, (polygon, text, score) in enumerate(zip(boxes, texts, scores), 1):
        accept(lines, _observation(text, score, polygon, width, height, index, 1), 'line')
    word_results = result.word_results if result.word_results is not None else []
    if word_results and len(word_results) != len(texts):
        raise ValueError('Independent OCR word/line alignment invalid')
    for line_index, items in enumerate(word_results, 1):
        if not items:
            continue
        # The API may supply a text-only fallback rather than word polygons.
        if len(items) == 3 and isinstance(items[0], str):
            continue
        for word_index, item in enumerate(items, 1):
            if not isinstance(item, (list, tuple)) or len(item) != 3 or item[2] is None:
                continue
            accept(words, _observation(item[0], item[1], item[2], width, height, line_index, word_index), 'word')
    if not words and not lines:
        status = 'NO_WORDS'
    else:
        status = 'UNVERIFIED'
    # Recheck assets after inference, and bind everything to exact source pixels.
    asset_paths(model_dir)
    return {'schema':'independent-raster-ocr/v1', 'status': status, 'strategy': 'INDEPENDENT_RAPIDOCR', 'angle_degrees': 0, 'psm': None,
            'languages': 'eng_candidate_only', 'engine_versions': VERSIONS, 'model_sha256': PINS,
            'coordinate_space': 'original_image_pixels_top_left', 'width': width, 'height': height,
            'rgb_pixel_sha256': pixel_hash, 'staged_png_sha256': digest(source),
            'authority': 'OCR_REVIEW_ONLY', 'execution': 'SOURCE_CHILD_PYTHON_NETWORK_GUARD_ONLY',
            'words': words, 'lines': lines, 'geometry_holds': holds,
            **({'table_review':table_review} if table_review is not None else {}),
            **({'dimension_row_review':dimension_review} if dimension_review is not None else {}),
            **({'stacked_fraction_review':fraction_review} if fraction_review is not None else {})}


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path);parser.add_argument('output',type=Path);parser.add_argument('model_dir',type=Path)
    parser.add_argument('dependencies',nargs='*');parser.add_argument('--table-arabic-asset',type=Path);parser.add_argument('--table-font-dir',type=Path);parser.add_argument('--dimension-rows',action='store_true');parser.add_argument('--stacked-fractions',action='store_true');parser.add_argument('--ruled-cells',type=Path);args=parser.parse_args()
    source,output,model_dir=args.source,args.output,args.model_dir
    if not source.is_file() or source.is_symlink() or source.stat().st_size > 100 * 1024 * 1024 or output.exists():
        raise ValueError('Invalid independent OCR workspace')
    # Explicit dependency directories are accepted by the source test only;
    # the installed route will use its independently staged interpreter.
    for dep in reversed(args.dependencies):
        path = Path(dep).resolve(strict=True)
        if not path.is_dir():
            raise ValueError('Source dependency directory invalid')
        sys.path.insert(0, str(path))
    cells=None
    if args.ruled_cells:
        rp=args.ruled_cells
        if (not rp.is_file() or rp.is_symlink() or rp.resolve().parent!=source.resolve().parent
                or rp.stat().st_size>128*1024):raise ValueError("Invalid independent source cell manifest.")
        cells=json.loads(rp.read_text(encoding="utf-8"))
    payload = extract(source, model_dir,args.table_arabic_asset,args.table_font_dir,args.dimension_rows,args.stacked_fractions,cells)
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if len(data) > MAX_JSON:
        raise ValueError('Independent OCR response exceeds budget')
    output.write_bytes(data)


if __name__ == '__main__':
    main()
