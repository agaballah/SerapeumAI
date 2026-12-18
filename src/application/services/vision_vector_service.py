"""Optional local derived-vector cache. Never an engineering authority."""
import logging
from src.infra.adapters.vector_store import VectorStore
from src.application.services.derived_page_evidence import read_current
logger=logging.getLogger(__name__)


class VisionVectorService:
    def __init__(self,db):
        self.db=db
        self.vector_store=None

    def _store(self):
        if self.vector_store is None:
            candidate=VectorStore(persist_dir=self.db.root_dir)
            if candidate._initialized:
                self.vector_store=candidate
        return self.vector_store

    @staticmethod
    def _meta(row):
        return {k:row[k] for k in ("record_id","project_id","doc_id","file_version_id","source_sha256","page_no","input_sha256","status")}

    def _eligible(self,project_id,doc_id=None):
        return [r for r in read_current(self.db,project_id,doc_id)
                if r["status"]=="AI_REVIEW_ONLY" and len(r["result"].get("summary",""))>20]

    def _index(self,project_id,doc_id=None):
        rows=self._eligible(project_id,doc_id)
        if not rows:
            return {"documents":0,"pages":0}
        store=self._store()
        if not store:
            return {"documents":0,"pages":0}
        accepted=[]
        for start in range(0,len(rows),100):
            batch=rows[start:start+100]
            if store.add_texts([r["result"]["summary"] for r in batch],
                               [self._meta(r) for r in batch],[r["record_id"] for r in batch]):
                accepted.extend(batch)
        return {"documents":len({r["doc_id"] for r in accepted}),"pages":len(accepted)}

    def index_vision_for_document(self,doc_id):
        doc=self.db.get_document(doc_id)
        return self._index(doc["project_id"],doc_id)["pages"] if doc else 0

    def index_vision_for_project(self,project_id,force=False):
        return self._index(project_id)

    def search_review_only(self,project_id,query,k=5):
        """Cache hits are merely candidates; revalidate source and text in SQLite."""
        allowed={r["record_id"]:r for r in self._eligible(project_id)}
        if not allowed:
            return []
        store=self._store()
        if not store:
            return []
        hits=store.similarity_search(query,k=min(max(k*4,1),100),filter={"project_id":project_id})
        out=[]
        for hit in hits:
            row=allowed.get(hit.get("id"))
            if row and hit.get("metadata")==self._meta(row) and hit.get("text")==row["result"]["summary"]:
                out.append({"record":row,"score":hit.get("score"),"authority":"AI_REVIEW_ONLY"})
        return out[:k]
