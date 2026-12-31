"""Read-only real-directory focus. Selection changes attention, never authority."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
import os

from src.application.services.project_intake import authorized_source,is_link,SOURCE_EXTENSIONS,PROJECT_OUTPUTS
from src.application.services.project_readiness import read_intake_readiness
from src.infra.persistence.original_archive import sha256_file,fingerprint
from src.infra.persistence.windows_paths import io_path

class FocusMode(str,Enum):
    PROJECT_FOCUS="FOCUS_PLUS_APPLICABLE_PROJECT"
    SELECTED_ONLY="SELECTED_ONLY"

@dataclass(frozen=True)
class FocusSource:
    path:str
    sha256:str
    identity:tuple
    state:str
    version_id:str|None
    extraction_run_id:str|None
    fact_stage:str|None

@dataclass(frozen=True)
class FocusEnvelope:
    project_id:str
    root:str
    directory:str
    mode:FocusMode
    sources:tuple[FocusSource,...]

    def receipt(self):
        return {"project_id":self.project_id,"root":self.root,"directory":self.directory,
                "mode":self.mode.value,"sources":[asdict(s) for s in self.sources],
                "authority":"NONE_FROM_SELECTION"}

@dataclass(frozen=True)
class DirectoryEntry:
    path:str
    name:str
    kind:str
    status:str|None=None
    status_basis:str|None=None
    last_observed_sha256:str|None=None
    pdf_visit:tuple|None=None

def browse_directory(root,directory):
    root=Path(root).resolve(strict=True)
    directory=Path(os.path.abspath(directory))
    relative=directory.relative_to(root)
    current=root
    for part in relative.parts:
        if part.casefold()==".serapeum":raise ValueError("Internal custody is not browseable")
        current=current/part
        if is_link(current) or Path(io_path(current/".serapeum")).exists():
            raise ValueError("Linked or separate project directory")
    if not Path(io_path(directory)).is_dir():raise ValueError("Not a directory")
    return directory

def directory_entries(db,project_id,root,directory,inventory):
    if db.project_id!=project_id:raise ValueError("Project mismatch")
    directory=browse_directory(root,directory)
    readiness=read_intake_readiness(db,project_id,inventory,enumerated=True)
    states={s.path:s for s in readiness.sources}
    entries=[]
    with os.scandir(io_path(directory)) as children:
        for child in children:
            if child.name.casefold()==".serapeum":continue
            path=directory/child.name
            if is_link(path):kind="LINK_NOT_OPENED"
            elif child.is_dir(follow_symlinks=False):
                if Path(io_path(path/".serapeum")).exists():kind="SEPARATE_PROJECT"
                elif directory==Path(root).resolve() and child.name.casefold() in {x.casefold() for x in PROJECT_OUTPUTS}:kind="PROJECT_OUTPUT"
                else:kind="FOLDER"
            else:kind="FILE"
            state=states.get(str(path));observation=inventory.get(str(path))
            entries.append(DirectoryEntry(str(path),child.name,kind,state.state if state else "NOT_YET_OBSERVED" if kind=="FILE" else None,
                             "LAST_OBSERVED_NOT_CURRENT_VERIFICATION" if state else None,
                             observation if isinstance(observation,str) and len(observation)==64 else None,
                             getattr(state,"pdf_visit",None)))
    return tuple(sorted(entries,key=lambda x:(x.kind not in ("FOLDER","PROJECT_OUTPUT"),x.name.casefold(),x.name)))

def _observe(root,path):
    path=authorized_source(root,path)
    before=fingerprint(os.stat(io_path(path)))
    sha=sha256_file(path)
    after=fingerprint(os.stat(io_path(path)))
    if before!=after:raise ValueError("Source changed during focus capture")
    return str(path),sha,after

def capture_focus(db,project_id,root,directory,paths,mode=FocusMode.PROJECT_FOCUS):
    if db.project_id!=project_id:raise ValueError("Project mismatch")
    root=Path(root).resolve(strict=True)
    directory=browse_directory(root,directory)
    mode=FocusMode(mode)
    if not isinstance(paths,(list,tuple)) or not paths or len(paths)>200:
        raise ValueError("Select an explicit bounded file population")
    if any(not Path(x).is_absolute() for x in paths):raise ValueError("Use exact absolute source paths")
    observed=tuple(_observe(root,x) for x in paths)
    if len({os.path.normcase(x[0]) for x in observed})!=len(observed):raise ValueError("Duplicated focus selection")
    if any(not Path(x[0]).is_relative_to(directory) for x in observed):raise ValueError("Selection is outside focused directory")
    inventory={p:d if Path(p).suffix.lower() in SOURCE_EXTENSIONS else "unsupported" for p,d,_ in observed}
    states={s.path:s for s in read_intake_readiness(db,project_id,inventory,enumerated=True).sources}
    sources=[]
    for path,digest,identity in observed:
        s=states[path];binding=s.source_binding
        sources.append(FocusSource(path,digest,identity,s.state,binding[0] if binding else None,binding[2] if binding else None,s.fact_stage_status))
    return FocusEnvelope(project_id,str(root),str(directory),mode,tuple(sources))

def verify_focus(db,project_id,root,focus):
    if not isinstance(focus,FocusEnvelope) or focus.project_id!=project_id or focus.root!=str(Path(root).resolve(strict=True)):
        raise ValueError("Focus mount changed")
    if capture_focus(db,project_id,root,focus.directory,[s.path for s in focus.sources],focus.mode)!=focus:
        raise ValueError("Focus source bytes or current evidence changed; reselect")
    return focus

def discover_focus_evidence(db,project_id,root,focus,topic,*,global_db=None,limit=12):
    verify_focus(db,project_id,root,focus)
    eligible={s.path:s.version_id for s in focus.sources if s.version_id and s.state in {"extracted","partial","review_required","fact_review_required"}}
    selected=[]
    for row in db.search_current_evidence(topic,project_id=project_id,limit=limit,source_paths=tuple(eligible)):
        if eligible.get(row["source_path"])==row["file_version_id"]:selected.append(row)
    related=[];pinned=[]
    if focus.mode is FocusMode.PROJECT_FOCUS:
        paths={s.path for s in focus.sources}
        related=[r for r in db.search_current_evidence(topic,project_id=project_id,limit=min(200,limit*4)) if r["source_path"] not in paths][:limit]
        if global_db is not None:
            from src.reference_service.reference_manager import ReferenceManager
            pinned=ReferenceManager(db).retrieve_pinned_references(project_id,global_db,topic,limit=limit)
    verify_focus(db,project_id,root,focus)
    return {"focus":focus.receipt(),"selected":selected,"related_candidates":related,"pinned_reference_candidates":pinned,
            "complete":False,"can_govern_truth":False,"scope":"CANDIDATE_DISCOVERY_NOT_COMPLETE_ENGINEERING_REVIEW"}
