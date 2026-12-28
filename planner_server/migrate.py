"""Согласованный снимок планировочных сущностей с ID, аудитом и историей."""
import argparse
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from companion.core import Database
from companion.domains import Domains
from companion.planner_remote import KINDS


def export(source, target):
    if Path(target).exists():
        raise ValueError('Снимок уже существует; перезапись запрещена')
    destination = Database(target)
    domains = Domains(destination)
    from companion.scheduler import Scheduler
    Scheduler(destination)
    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(':memory:')) as snapshot:
        original.backup(snapshot)
        snapshot.row_factory = sqlite3.Row
        rows = {r['id']: dict(r) for r in snapshot.execute('SELECT * FROM domains_entities')}
        chosen = {r['id'] for r in rows.values() if r['kind'] in KINDS}
        while True:
            linked = {v for identity in chosen for k, v in json.loads(rows[identity]['data']).items()
                      if k in domains.LINKS and isinstance(v, str) and v in rows}
            if linked <= chosen:
                break
            chosen |= linked
        with destination.transaction() as c:
            for identity in chosen:
                row = rows[identity]
                c.execute('INSERT INTO domains_entities VALUES(?,?,?,?,?,?,?)', tuple(row[k] for k in ['id','kind','data','source_id','revision','created_at','updated_at']))
            for row in snapshot.execute('SELECT * FROM domains_audit'):
                if row['entity_id'] in chosen:
                    c.execute('INSERT INTO domains_audit VALUES(?,?,?,?,?,?,?,?,?)', tuple(row))
            for row in snapshot.execute('SELECT * FROM domains_operations'):
                if json.loads(row['result']).get('id') in chosen:
                    c.execute('INSERT INTO domains_operations VALUES(?,?,?)', tuple(row))
            for row in snapshot.execute('SELECT * FROM planning_completions'):
                if row['task_id'] in chosen:
                    c.execute('INSERT INTO planning_completions VALUES(?,?,?,?,?,?)', tuple(row))
            has_scheduler = snapshot.execute("SELECT 1 FROM sqlite_master WHERE name='scheduler_scenarios'").fetchone()
            if has_scheduler:
                scenarios = [r for r in snapshot.execute('SELECT * FROM scheduler_scenarios')
                             if json.loads(r['spec']).get('payload', {}).get('web_task_id') in chosen]
                for row in scenarios:
                    c.execute('INSERT INTO scheduler_scenarios VALUES(?,?,?,?,?,?,?,?,?)', tuple(row))
                ids = {r['id'] for r in scenarios}
                for row in snapshot.execute('SELECT * FROM scheduler_runs'):
                    if row['scenario_id'] in ids:
                        c.execute('INSERT INTO scheduler_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)', tuple(row))
        return {'entities': len(chosen), 'tasks': sum(rows[i]['kind'] == 'task' for i in chosen)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('target')
    args = parser.parse_args()
    print(json.dumps(export(args.source, args.target)))
