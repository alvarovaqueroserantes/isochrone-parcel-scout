import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import parcel_pipeline


class SQLiteConcurrencyTests(unittest.TestCase):
    def test_dashboard_reads_do_not_rerun_schema_initialization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(parcel_pipeline, "DATA_DIR", root), \
                    patch.object(parcel_pipeline, "DB_PATH", root / "test.sqlite3"):
                parcel_pipeline.initialize_db()
                with patch.object(parcel_pipeline, "initialize_db",
                                  side_effect=AssertionError("read path reran DDL")):
                    summary = parcel_pipeline.parcel_summary("UNKNOWN")
                    data = parcel_pipeline.parcel_data_for_airport("UNKNOWN")
                self.assertEqual(summary["airports"], [])
                self.assertEqual(data["feature_collection"]["features"], [])

    def test_wal_reader_can_remain_open_while_extractor_commits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "test.sqlite3"
            with patch.object(parcel_pipeline, "DATA_DIR", root), \
                    patch.object(parcel_pipeline, "DB_PATH", db_path):
                parcel_pipeline.initialize_db()
                reader = parcel_pipeline._connect()
                try:
                    self.assertEqual(reader.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                    reader.execute("BEGIN")
                    self.assertEqual(reader.execute(
                        "SELECT COUNT(*) FROM extraction_runs").fetchone()[0], 0)
                    with parcel_pipeline._connect() as writer:
                        writer.execute(
                            "INSERT INTO extraction_runs "
                            "(airport_id,source_id,started_at,status,tolerance_m,contours_json) "
                            "VALUES(?,?,?,?,?,?)",
                            ("TST", "", "2026-10-05T00:00:00Z", "running", 10, "[]"),
                        )
                    reader.commit()
                    self.assertEqual(reader.execute(
                        "SELECT COUNT(*) FROM extraction_runs").fetchone()[0], 1)
                finally:
                    reader.close()


if __name__ == "__main__":
    unittest.main()
