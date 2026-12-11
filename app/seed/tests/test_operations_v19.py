"""Local SQLite, HTTP and command-probe tests. No live model or Docker execution."""
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from core import operations_v19 as op
from core.task_manager import TaskManager
from core.api_server import Engine, Server


class OperationsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name); self.db=TaskManager(self.root/'db.sqlite3')
        self.job=self.db.create('Local project',mode='engineering')

    def test_indexes_and_query_plan(self):
        with op.readonly(self.db.path) as c:
            names={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertTrue(all(n in names for n,_ in op.INDEXES))
            plan=str(c.execute('EXPLAIN QUERY PLAN SELECT id FROM jobs ORDER BY created_at DESC LIMIT 200').fetchall())
            self.assertIn('v19_jobs_created',plan)
            self.assertTrue(op.verify(c))

    def test_backup_and_restore_rehearsal(self):
        with self.db.connect() as c:
            c.execute("UPDATE jobs SET report='preserved' WHERE id=?",(self.job,))
        r=op.maintenance(self.db.path,self.root,'backup')
        with op.readonly(Path(r['backup'])) as c:
            self.assertTrue(op.verify(c,full=True))
            self.assertEqual(c.execute('SELECT report FROM jobs WHERE id=?',(self.job,)).fetchone()[0],'preserved')
        self.assertEqual(self.db.get(self.job)['report'],'preserved')

    def test_optimize_preserves_records(self):
        before=self.db.get(self.job)
        result=op.maintenance(self.db.path,self.root,'optimize')
        self.assertTrue(Path(result['backup']).is_file())
        self.assertEqual(self.db.get(self.job),before)

    def test_active_blocks_maintenance(self):
        with self.db.connect() as c:
            c.execute("UPDATE jobs SET status='running' WHERE id=?",(self.job,))
        with self.assertRaisesRegex(ValueError,'Active or unresolved'):
            op.maintenance(self.db.path,self.root,'backup')
        self.assertFalse((self.root/'backups').exists())

    def test_foreign_key_corruption_blocks_backup(self):
        statement = "INSERT INTO tasks(job_id,agent,description,position,status) VALUES('missing','ethan','test',1,'pending')"
        # Production connections must continue enforcing foreign keys.
        with self.db.connect() as c:
            self.assertEqual(c.execute('PRAGMA foreign_keys').fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(statement)
        # Deliberately create a bad reference ONLY in this disposable test DB.
        # Do not rely on the SQLite build's default foreign-key setting.
        # No implicit transaction: PRAGMA foreign_keys must run outside one.
        with contextlib.closing(sqlite3.connect(self.db.path, isolation_level=None)) as c:
            c.execute('PRAGMA foreign_keys=OFF')
            self.assertEqual(c.execute('PRAGMA foreign_keys').fetchone()[0], 0)
            c.execute(statement)
            c.commit()
            self.assertIsNotNone(c.execute('PRAGMA foreign_key_check').fetchone())
        # Verify the actual maintenance gate; it must refuse the bad database.
        with self.assertRaisesRegex(ValueError,'integrity'):
            op.maintenance(self.db.path,self.root,'backup')
        self.assertFalse((self.root/'backups').exists())

    def test_docker_probe_missing_and_wrong_mode(self):
        with patch.object(op.shutil,'which',return_value=None):
            self.assertEqual(op.check_docker(True)[0],'blocked')
        d=Mock(); d.checked.return_value='windows'
        with patch.object(op.shutil,'which',return_value='docker'),patch.object(op.testing,'Docker',return_value=d):
            self.assertEqual(op.check_docker(True)[0],'blocked')
        d.image.assert_not_called(); d.close.assert_called_once()

    def test_docker_probe_linux_and_image(self):
        d=Mock(); d.checked.return_value='linux';d.image.return_value='sha256:'+'0'*64
        with patch.object(op.shutil,'which',return_value='docker'),patch.object(op.testing,'Docker',return_value=d):
            self.assertEqual(op.check_docker(True)[0],'pass')
        d.image.assert_called_once_with();d.close.assert_called_once()

    def test_report_explicitly_not_certified(self):
        with patch.object(op,'check_docker',return_value=('blocked','missing')):
            r=op.report(self.db.path,self.root,legacy_blocked=True)
        self.assertFalse(r['production_certified'])
        self.assertEqual(r['counts']['jobs'],0)
        checks={c['name']:c['status'] for c in r['checks']}
        self.assertEqual(checks['SQLite integrity'],'pass')
        self.assertEqual(checks['Legacy jobs'],'blocked')
        self.assertEqual(checks['Windows end-to-end'],'unverified')

    def test_legacy_remote_gate_before_side_effects(self):
        engine=Engine(self.db)
        for action in ('publish','pr'):
            with patch('core.api_server.git_review_v13.publish') as pub,patch('core.api_server.git_review_v13.draft_pr') as pr:
                with self.assertRaisesRegex(ValueError,'test-gated Pipeline'):
                    engine.repository_action(self.job,action,{'approved':True})
                pub.assert_not_called();pr.assert_not_called()

    def test_api_diagnostics_token(self):
        with Server(('127.0.0.1',0),Engine(self.db)) as server:
            th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
            try:
                with self.assertRaises(HTTPError) as err: urlopen(server.origin+'/api/operations',timeout=5)
                self.assertEqual(err.exception.code,403)
                with patch.object(op,'check_docker',return_value=('blocked','missing')):
                    with urlopen(Request(server.origin+'/api/operations',headers={'X-COREADX-Token':server.token}),timeout=5) as resp:
                        result=json.load(resp)
                self.assertEqual(result['version'],'1.9.0')
                self.assertFalse(result['production_certified'])
            finally:
                server.shutdown();th.join()
