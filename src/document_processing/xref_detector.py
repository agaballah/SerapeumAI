"""Read CAD XREF declarations without resolving untrusted paths.

The exact authored reference string is evidence, not permission to open or
probe a local, network, relative, device or external file. Reconciliation
belongs to the mounted, independently scanned project inventory.
"""
import os
import logging
from typing import List, Set, Optional
import ezdxf

logger = logging.getLogger(__name__)


class XREFInfo:
    def __init__(self,parent_abs_path: str,ref_rel_path: str,ref_abs_path=None):
        self.parent_abs_path=parent_abs_path
        self.ref_rel_path=ref_rel_path
        # Kept for compatibility: missing resolution is explicit, never
        # presented as a verified path.
        self.ref_abs_path=None
        self.extension=os.path.splitext(ref_rel_path)[1].lower()
        self.status="AUTHORED_REFERENCE_NOT_FOLLOWED"


class XREFDetector:
    def __init__(self,project_root: str):
        self.project_root=os.path.abspath(project_root)

    def scan(self,abs_path: str,visited: Optional[Set[str]]=None,*,doc=None) -> List[XREFInfo]:
        if visited is None:visited=set()
        abs_path=os.path.abspath(abs_path)
        if abs_path in visited or not abs_path.lower().endswith(".dxf"):return []
        visited.add(abs_path)
        refs=[]
        try:
            if doc is None:
                # Only original source selected by caller is read; not any
                # paths stored inside it.
                from src.engine.extractors.document_preflight import check_source_size,MAX_DXF_BYTES
                check_source_size(abs_path,MAX_DXF_BYTES,"DXF")
                doc=ezdxf.readfile(abs_path)
            for block in doc.blocks:
                dxf=block.block.dxf
                if not (int(dxf.flags)&12):continue
                literal=str(dxf.xref_path) if dxf.hasattr("xref_path") else ""
                refs.append(XREFInfo(abs_path,literal))
        except Exception:
            logger.exception("CAD XREF declaration capture failed")
        return refs

    def _resolve_path(self,parent_dir: str,ref_path: str) -> Optional[str]:
        # Do not stat/resolve/probe a document-authored path (including UNC).
        return None
