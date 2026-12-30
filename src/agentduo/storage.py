import fcntl
import json
import os
import sqlite3
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .schemas import Artifact


def atomic(path: Path, data: bytes, mode=0o600):
    tmp = path.with_name("."+str(uuid4()))
    with tmp.open("xb") as f:
        f.write(data)
        os.fchmod(f.fileno(),mode)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    fd = os.open(path.parent,os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put(folder: Path, data: bytes) -> Artifact:
    ref = Artifact(id=uuid4(),size=len(data),sha256=sha256(data).hexdigest())
    atomic(folder/str(ref.id),data,0o640)
    return ref


def get(folder: Path, ref: Artifact) -> bytes:
    with os.fdopen(os.open(folder/str(ref.id),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        data=f.read(ref.size+1)
    if len(data)!=ref.size or sha256(data).hexdigest()!=ref.sha256:
        raise ValueError("integrity")
    return data


def lock(path: Path):
    handle=path.open("a")
    try:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except Exception:
        handle.close()
        raise
    return handle


class Store:
    def __init__(self, path: Path):
        self.db=sqlite3.connect(path)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA foreign_keys=ON;
        PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,raw BLOB, sent REAL DEFAULT 0);
        """)

    def save(self,t):
        self.db.execute("INSERT INTO tasks VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (t["id"],json.dumps(t)))

    def tasks(self):
        return [json.loads(row[0]) for row in self.db.execute("SELECT data FROM tasks ORDER BY rowid")]

    def enqueue(self,e):
        self.db.execute("INSERT OR IGNORE INTO outbox(id,raw) VALUES(?,?)",
                        (str(e.event_id),e.model_dump_json().encode()))

    def publish(self,bus):
        for key,raw in self.db.execute("SELECT id,raw FROM outbox WHERE sent<?",(time.time()-20,)).fetchall():
            bus.send(raw)
            with self.db:
                self.db.execute("UPDATE outbox SET sent=? WHERE id=?",(time.time(),key))
