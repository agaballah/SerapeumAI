import os
import unittest
import tempfile
import shutil
import time
from unittest.mock import MagicMock, patch
from src.infra.persistence.database_manager import DatabaseManager
from src.application.jobs.ingest_file_job import IngestFileJob

class TestIngestionOptimization(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_dir = os.path.join(self.test_dir, ".serapeum")
        os.makedirs(self.db_dir)
        
        # Initialize DB with migrations
        self.db = DatabaseManager(root_dir=self.db_dir, project_id="test_proj")
        
        self.project_id = "test_proj"
        self.file_path = os.path.join(self.test_dir, "test_file.pdf")
        with open(self.file_path, "w") as f:
            f.write("Initial content")
            
        self.context = {
            "db": self.db,
            "manager": MagicMock()
        }

    def tearDown(self):
        # Close all DB connections before deleting files (essential on Windows)
        self.db.close_all_connections()
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_ingestion_verifies_hash_and_skips_duplicate_extraction(self):
        # 1. First Ingestion
        job1 = IngestFileJob("job1", self.project_id, self.file_path)
        with patch.object(IngestFileJob, '_compute_hash', wraps=job1._compute_hash) as mock_hash:
            result1 = job1.run(self.context)
            self.assertEqual(result1["status"], "ingested")
            self.assertEqual(mock_hash.call_count, 1)

        # 2. Second Ingestion (No changes)
        job2 = IngestFileJob("job2", self.project_id, self.file_path)
        with patch.object(IngestFileJob, '_compute_hash', wraps=job2._compute_hash) as mock_hash:
            result2 = job2.run(self.context)
            self.assertEqual(result2["status"], "unchanged")
            # Identity must be proven by bytes even if metadata is unchanged.
            self.assertEqual(mock_hash.call_count, 1)
            self.assertEqual(result2["version_id"], result1["version_id"])
            self.assertEqual(self.db.execute("SELECT count(*) FROM file_versions").fetchone()[0], 1)
            self.assertEqual(self.context["manager"].submit.call_count, 2)
            print("Verified: unchanged bytes reuse the archive and skip duplicate extraction.")

    def test_ingestion_rehashes_on_content_change(self):
        # 1. First Ingestion
        job1 = IngestFileJob("job1", self.project_id, self.file_path)
        job1.run(self.context)

        # 2. Modify file content and ensure mtime updates
        time.sleep(0.1) # Ensure time diff
        with open(self.file_path, "a") as f:
            f.write(" - more content")
        
        # 3. Second Ingestion (Metadata changed)
        job2 = IngestFileJob("job2", self.project_id, self.file_path)
        with patch.object(IngestFileJob, '_compute_hash', wraps=job2._compute_hash) as mock_hash:
            result2 = job2.run(self.context)
            self.assertEqual(result2["status"], "ingested")
            self.assertEqual(mock_hash.call_count, 1)
            print("Verified: Hash calculation triggered for changed metadata.")

if __name__ == "__main__":
    unittest.main()
