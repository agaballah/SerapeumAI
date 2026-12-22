import unittest
from pathlib import Path

DOCS_PAGE = (
    Path(__file__).resolve().parents[1] / "ui" / "pages" / "documents_page.py"
).read_text(encoding="utf-8")


class MountedGlobalRouteAlignmentTests(unittest.TestCase):
    def test_scope_selector_offers_global_standards(self):
        self.assertIn('values=["Project Scope", "Global Standards"]', DOCS_PAGE)
        self.assertIn('command=self._on_scope_change', DOCS_PAGE)

    def test_global_scope_wording_is_narrow_and_honest(self):
        self.assertIn('Global Standards Library', DOCS_PAGE)
        self.assertIn('canonical global library', DOCS_PAGE)
        self.assertIn('not project truth by itself', DOCS_PAGE)

    def test_global_scope_queries_global_db(self):
        self.assertIn('target_db = self.controller.global_db if is_global_scope else self.controller.db', DOCS_PAGE)
        # The inspector now lists exact file versions, rather than collapsing
        # revisions to a file identity. Preserve the global-only routing check.
        self.assertIn('ORDER BY fv.imported_at DESC,fv.file_version_id LIMIT 200', DOCS_PAGE)
        self.assertIn('FileDetailPanel(self, target_db, file_id=f, file_path=p,file_version_id=v)', DOCS_PAGE)


    def test_global_route_executes_only_global_database_and_keeps_version(self):
        from types import SimpleNamespace
        from src.ui.pages.documents_page import DocumentsPage
        calls=[]
        record=("global/sample.pdf","file-id",".pdf","SUCCESS","{}","version-id")
        class Global:
            def execute(self,sql,params):
                calls.append((sql,params))
                return SimpleNamespace(fetchall=lambda:[record])
        class Project:
            def execute(self,*args):
                raise AssertionError("Project database must not serve global document inventory")
        global_db=Global()
        capture=[]
        page=SimpleNamespace(controller=SimpleNamespace(global_db=global_db,db=Project()),
            version_filter=SimpleNamespace(get=lambda:"version-id"),
            scroll_body=SimpleNamespace(_parent_canvas=SimpleNamespace(yview_moveto=lambda x:None)),
            _build_document_rows=lambda rows,**kw:capture.append((rows,kw)),
            lbl_title=SimpleNamespace(configure=lambda **kw:None))
        DocumentsPage._query_files(page,is_global_scope=True,generation=7)
        self.assertEqual(len(calls),1)
        self.assertIn("fv.file_version_id",calls[0][0])
        self.assertEqual(capture[0][0],[record])
        self.assertIs(capture[0][1]["target_db"],global_db)
        self.assertTrue(capture[0][1]["is_global_scope"])


if __name__ == '__main__':
    unittest.main()
