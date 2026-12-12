import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from controller import Controller
W='wrld_00000000-0000-0000-0000-000000000001'
class LibraryTests(unittest.TestCase):
    def test_portable_subset_merge_replace_rename_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a=Controller(root/'alice'/'library.db',receive_port=0)
            b=Controller(root/'bob'/'library.db',receive_port=0)
            try:
                source=root/'original.json';source.write_text('[{"Position":{"X":5}}]')
                ident=a.register('One',source,W)
                other=a.register('Two',source,W)
                a.set_setting('api_token','NEVER EXPORT')
                a.set_setting('repeat_playback',False)
                package=root/'export.vrccamera'
                a.export_library(package,[ident])
                source.unlink()
                with zipfile.ZipFile(package) as z:
                    self.assertNotIn('NEVER EXPORT',z.read('manifest.json').decode())
                self.assertEqual(b.import_library(package),1)
                self.assertEqual(len(b.paths()),1)
                item=b.paths()[0]
                self.assertTrue(Path(item['source']).is_relative_to(root/'bob'/'camera_paths'))
                self.assertEqual(json.loads(Path(item['source']).read_text())[0]['Position']['X'],5)
                self.assertFalse(b.setting('repeat_playback'))
                b.import_library(package,overwrite=True)
                self.assertEqual(b.paths()[0]['id'],item['id'])
                self.assertEqual(len(b.paths()),1)
                b.import_library(package)
                self.assertEqual(len(b.paths()),2)
                b.rename_path(item['id'],'Renamed')
                self.assertIn('Renamed',[p['name'] for p in b.paths()])
                b.delete_paths([item['id']])
                self.assertEqual(len(b.paths()),1)
                self.assertTrue(list((root/'bob'/'backups').glob('*.sqlite3')))
            finally:a.close();b.close()
    def test_legacy_payload_survives_missing_original_and_malformed_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);db=root/'library.db'
            c=Controller(db,receive_port=0)
            with c.connection() as sql:
                sql.execute('INSERT INTO camera_paths VALUES(42,?,?,?,?,?)',('Old',W,'[{"X":7}]','Z:/missing/file.json',1))
                sql.execute("DELETE FROM camera_settings WHERE key='managed_library_v1'")
            c.close();c=Controller(db,receive_port=0)
            try:
                self.assertEqual(c.paths()[0]['id'],42)
                self.assertEqual(json.loads(Path(c.paths()[0]['source']).read_text()),[{'X':7}])
                archive=root/'bad.vrccamera'
                with zipfile.ZipFile(archive,'w') as z:
                    z.writestr('manifest.json',json.dumps({'format':'vrc-camera-library','version':1,'paths':[{'name':'bad','world_id':'bad','file':'../../a'}]}))
                with self.assertRaises(ValueError):c.import_library(archive,True)
                self.assertEqual(c.paths()[0]['name'],'Old')
            finally:c.close()

    def test_missing_process_output_keeps_library_available(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            c=Controller(Path(tmp)/'library.db',receive_port=0)
            try:
                with patch('controller.subprocess.run',return_value=SimpleNamespace(stdout=None)):
                    self.assertIsNone(c.world())
                    self.assertEqual(c.status()['paths'],[])
            finally:c.close()
