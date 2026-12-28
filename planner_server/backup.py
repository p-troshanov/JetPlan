"""Согласованная резервная копия SQLite, запускается на сервере отдельно от HTTP."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3


def backup(source, directory):
    os.umask(0o077)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / ('planner-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.sqlite3')
    with closing(sqlite3.connect('file:' + str(Path(source).resolve()) + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Повреждённая резервная копия')
    print(target.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('directory')
    args = parser.parse_args()
    source = Path(args.source)
    backup(source, args.directory)
    for account in sorted((source.parent / 'accounts').glob('*/planner.sqlite3')):
        if account.parent.name.isascii() and account.parent.name.isdigit():
            backup(account, Path(args.directory) / 'accounts' / account.parent.name)
