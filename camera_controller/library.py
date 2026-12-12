"""Portable library archives; database payloads remain the authoritative copy."""
import json
import os
import re
import sqlite3
import time
import zipfile
from pathlib import Path

PORTABLE_SETTINGS = ('prepare_camera', 'repeat_playback')

class Library:
    def sync_library(self):
        folder = self.db.parent / 'camera_paths'
        folder.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            rows = db.execute('SELECT id,payload FROM camera_paths').fetchall()
            for row in rows:
                target = folder / f"path-{row['id']}.json"
                payload = row['payload']
                if not target.exists() or target.read_text(encoding='utf-8') != payload:
                    temporary = target.with_suffix('.tmp')
                    temporary.write_text(payload, encoding='utf-8')
                    os.replace(temporary, target)
                db.execute('UPDATE camera_paths SET source=? WHERE id=?', (str(target), row['id']))

    def backup_library(self):
        folder = self.db.parent / 'backups'
        folder.mkdir(exist_ok=True)
        target = folder / f'library-{time.time_ns()}.sqlite3'
        dest=sqlite3.connect(target)
        try:
            with self.connection() as source:
                source.backup(dest)
        finally:
            dest.close()
        return target

    def rename_path(self, ident, name):
        name = name.strip()
        if not name:
            raise ValueError('Bitte einen Namen eingeben.')
        with self.operation, self.connection() as db:
            db.execute('UPDATE camera_paths SET name=?,updated=? WHERE id=?', (name,time.time(),ident))

    def delete_paths(self, identifiers):
        with self.operation:
            self.backup_library()
            with self.connection() as db:
                for ident in identifiers:
                    if ident == self.active:
                        self._repeat = False
                        self.send('/dolly/Play', False)
                        self.active = None
                    db.execute('DELETE FROM camera_paths WHERE id=?', (ident,))
            # Keep files in backups/data folder: no external source is ever deleted.

    def export_library(self, filename, identifiers, include_settings=True):
        identifiers = set(identifiers)
        with self.connection() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM camera_paths') if r['id'] in identifiers]
            worlds = dict(db.execute('SELECT world_id,name FROM camera_worlds').fetchall())
        if not rows:
            raise ValueError('Bitte mindestens eine Fahrt für den Export auswählen.')
        manifest = {'format':'vrc-camera-library','version':1,'paths':[], 'settings':{}}
        if include_settings:
            manifest['settings'] = {key:self.setting(key,True) for key in PORTABLE_SETTINGS}
        target = Path(filename)
        temporary = target.with_suffix(target.suffix+'.tmp')
        try:
            with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as archive:
                for index,row in enumerate(rows):
                    member = f'paths/{index+1}.json'
                    archive.writestr(member,row['payload'])
                    manifest['paths'].append({'name':row['name'],'world_id':row['world_id'], 'world_name':worlds.get(row['world_id'],row['world_id']),'file':member})
                archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
            os.replace(temporary,target)
        finally:
            temporary.unlink(missing_ok=True)
        return len(rows)

    def import_library(self, filename, overwrite=False, include_settings=True):
        WORLD=re.compile(r"wrld_[0-9a-fA-F-]{36}")
        # Validate everything before changing the library. Never extract archive paths.
        with zipfile.ZipFile(filename) as archive:
            infos=archive.infolist()
            if len(infos)>2001 or sum(i.file_size for i in infos)>50_000_000 or len({i.filename for i in infos})!=len(infos):
                raise ValueError('Archiv zu groß oder enthält doppelte Dateien.')
            manifest=json.loads(archive.read('manifest.json'))
            if manifest.get('format')!='vrc-camera-library' or manifest.get('version')!=1:
                raise ValueError('Unbekanntes Bibliotheksformat.')
            rows=[]
            for item in manifest['paths']:
                name=item['name'].strip()
                if not name or not WORLD.fullmatch(item['world_id']):
                    raise ValueError('Name oder Welt-ID im Archiv ungültig.')
                raw=archive.read(item['file'])
                if len(raw)>65000:
                    raise ValueError('Fahrtdatei zu groß.')
                payload=json.loads(raw)
                if not isinstance(payload,(list,dict)) or not payload:
                    raise ValueError('Ungültige Fahrtdatei.')
                rows.append((name,item['world_id'],json.dumps(payload,ensure_ascii=False,allow_nan=False),str(item.get('world_name',item['world_id']))))
            settings=manifest.get('settings',{})
            if any(type(settings[k]) is not bool for k in PORTABLE_SETTINGS if k in settings):
                raise ValueError('Ungültige Einstellungen im Archiv.')
        with self.operation:
            if self._repeat or self.playing is True:
                raise ValueError('Vor dem Import bitte die laufende Fahrt stoppen.')
            self.backup_library()
            with self.connection() as db:
                for name,world,payload,label in rows:
                    match=db.execute('SELECT id FROM camera_paths WHERE name=? AND world_id=? ORDER BY id LIMIT 1',(name,world)).fetchone() if overwrite else None
                    if match:
                        db.execute('UPDATE camera_paths SET payload=?,updated=? WHERE id=?',(payload,time.time(),match[0]))
                    else:
                        db.execute('INSERT INTO camera_paths(name,world_id,payload,source,updated) VALUES(?,?,?,?,?)',(name,world,payload,'',time.time()))
                    db.execute('INSERT OR REPLACE INTO camera_worlds VALUES(?,?)',(world,label))
                if include_settings:
                    for key in PORTABLE_SETTINGS:
                        if key in settings:
                            db.execute('INSERT OR REPLACE INTO camera_settings VALUES(?,?)',(key,json.dumps(settings[key])))
            self.sync_library()
        return len(rows)
