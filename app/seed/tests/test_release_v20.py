import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen
from core.api_server import Engine, Server
from core.task_manager import TaskManager, ROOT
from core.release import VERSION

class ReleaseTests(unittest.TestCase):
    def test_integrated_seed_health_and_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=TaskManager(Path(tmp)/'test.sqlite3')
            with Server(('127.0.0.1',0),Engine(db)) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    with urlopen(server.origin+'/api/health',timeout=3) as resp: h=json.load(resp)
                    self.assertEqual(h['product_version'],VERSION)
                    self.assertEqual(h['operations_version'],'1.9.0')
                    self.assertEqual(h['pipeline_version'],'1.8.0')
                    with urlopen(server.origin+'/api/agents',timeout=3) as resp: agents=json.load(resp)
                    self.assertEqual([a['id'] for a in agents],['adrian','olivia','chloe','daniel','ethan','grace','ryan'])
                    with urlopen(server.origin+'/',timeout=3) as resp: html=resp.read().decode()
                    self.assertIn('STUDIO / 2.0 RC1',html)
                    self.assertNotIn('__SESSION_TOKEN__',html)
                    tabs=re.findall(r'data-tab="([a-z]+)"',html)
                    self.assertEqual(len(tabs),11)
                    for tab in tabs: self.assertIn('id="'+tab+'"',html)
                    with urlopen(server.origin+'/app.js',timeout=3) as resp: js=resp.read().decode()
                    for identifier in re.findall(r"\$\('([^']+)'\)",js):
                        self.assertIn('id="'+identifier+'"',html)
                finally: server.shutdown();thread.join()
