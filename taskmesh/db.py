"""SQLite storage. Every change happens in one IMMEDIATE transaction, so a crash
leaves either the whole change or none of it."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  name TEXT PRIMARY KEY,
  balance INTEGER NOT NULL DEFAULT 0,
  CHECK (balance >= 0 OR name = 'system:issued')
);
CREATE TABLE IF NOT EXISTS transfers (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  src TEXT NOT NULL REFERENCES accounts(name),
  dst TEXT NOT NULL REFERENCES accounts(name),
  amount INTEGER NOT NULL CHECK (amount > 0),
  reason TEXT NOT NULL,
  job_id TEXT,
  ts REAL NOT NULL,
  CHECK (src <> dst)
);
CREATE INDEX IF NOT EXISTS transfers_job ON transfers(job_id);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  client TEXT NOT NULL,
  title TEXT NOT NULL,
  modules TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','released','cancelled')),
  budget INTEGER NOT NULL,
  created_by TEXT NOT NULL,
  created REAL NOT NULL,
  finished REAL,
  artifact BLOB,
  artifact_sha256 TEXT
);
CREATE INDEX IF NOT EXISTS jobs_client ON jobs(client, created);
CREATE TABLE IF NOT EXISTS nodes (
  job_id TEXT NOT NULL REFERENCES jobs(id),
  id TEXT NOT NULL,
  kind TEXT NOT NULL,
  module TEXT,
  deps TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','running','waiting','blocked','done','cancelled')),
  attempt INTEGER NOT NULL DEFAULT 0,
  lost INTEGER NOT NULL DEFAULT 0,
  budget INTEGER NOT NULL DEFAULT 0,
  spent INTEGER NOT NULL DEFAULT 0,
  result TEXT,
  feedback TEXT,
  reason TEXT,
  not_before REAL NOT NULL DEFAULT 0,
  lease TEXT,
  lease_until REAL,
  started REAL,
  finished REAL,
  PRIMARY KEY (job_id, id)
);
CREATE INDEX IF NOT EXISTS nodes_status ON nodes(status);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  job_id TEXT NOT NULL,
  node TEXT,
  actor TEXT NOT NULL,
  message TEXT NOT NULL,
  ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_job ON events(job_id, id);
CREATE TABLE IF NOT EXISTS enquiries (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL,
  message TEXT NOT NULL,
  ts REAL NOT NULL
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    @contextmanager
    def write(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @contextmanager
    def read(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()
