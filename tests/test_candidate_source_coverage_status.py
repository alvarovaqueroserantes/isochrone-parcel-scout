import sqlite3
import unittest
from tools.report_airport_coverage import _parcel_status, _run_details

class CandidateSourceCoverageStatusTests(unittest.TestCase):
    def test_isochrones_only_active_source_is_not_called_extracted(self):
        self.assertEqual(_parcel_status({'status':'isochrones_only'},None,True,False,4,False),
                         'Isochrones ready; available source not yet queried')

    def test_isochrones_only_candidate_is_shown_as_not_enabled(self):
        self.assertEqual(_parcel_status({'status':'isochrones_only'},None,False,True,4,False),
                         'Isochrones ready; candidate source not yet queried')

    def test_candidate_without_isochrones_is_shown_as_not_enabled(self):
        self.assertEqual(_parcel_status(None,None,False,True,0,False),
                         'Candidate source not enabled')

    def test_no_source_remains_distinct_from_candidate(self):
        self.assertEqual(_parcel_status(None,None,False,False,0,False),
                         'No parcel source')

    def test_running_attempt_is_not_hidden_by_later_isochrones_only_save(self):
        con = sqlite3.connect(':memory:')
        con.row_factory = sqlite3.Row
        con.execute("""
            CREATE TABLE extraction_runs (
                run_id INTEGER, airport_id TEXT, status TEXT, source_id TEXT,
                completed_at TEXT, matched_feature_count INTEGER, relation_count INTEGER
            )
        """)
        con.executemany("""
            INSERT INTO extraction_runs
            (run_id,airport_id,status,source_id,completed_at,matched_feature_count,relation_count)
            VALUES(?,?,?,?,?,?,?)
        """, [
            (249,'BRU','running','be-wfs',None,0,0),
            (259,'BRU','isochrones_only','be-wfs','2026-10-06T06:48:40Z',0,0),
        ])
        latest, _ = _run_details(con, 'BRU')
        self.assertEqual(latest['run_id'], 249)
        self.assertEqual(latest['status'], 'running')
        con.close()

if __name__ == '__main__':
    unittest.main()
