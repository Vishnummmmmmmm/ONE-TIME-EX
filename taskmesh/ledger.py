"""Double-entry credit ledger. Each transfer names the account it leaves and the
account it enters, so credits can move but never appear or vanish."""
from __future__ import annotations

import sqlite3
import time
import uuid

ISSUED = "system:issued"


class InsufficientCredits(Exception):
    pass


def client(name: str) -> str:
    return f"client:{name}"


def pool(job: str) -> str:
    return f"job:{job}:pool"


def reserve(job: str) -> str:
    return f"job:{job}:reserve"


def spent(job: str) -> str:
    return f"job:{job}:spent"


def node(job: str, node_id: str) -> str:
    return f"job:{job}:node:{node_id}"


def balance(conn: sqlite3.Connection, account: str) -> int:
    row = conn.execute("SELECT balance FROM accounts WHERE name=?", (account,)).fetchone()
    return row["balance"] if row else 0


def transfer(conn, src: str, dst: str, amount: int, reason: str, job: str | None = None,
             key: str | None = None) -> bool:
    """Move credits. Reusing a key is a no-op, so retries cannot pay twice."""
    if amount < 0:
        raise ValueError("amount must not be negative")
    if amount == 0:
        return False
    key = key or uuid.uuid4().hex
    old = conn.execute("SELECT src, dst, amount FROM transfers WHERE key=?", (key,)).fetchone()
    if old:
        if tuple(old) != (src, dst, amount):
            raise ValueError("this key was already used for a different transfer")
        return False
    conn.executemany("INSERT OR IGNORE INTO accounts(name) VALUES (?)", [(src,), (dst,)])
    if src != ISSUED and balance(conn, src) < amount:
        raise InsufficientCredits(f"{src} has {balance(conn, src)} credits, {amount} needed")
    conn.execute("UPDATE accounts SET balance=balance-? WHERE name=?", (amount, src))
    conn.execute("UPDATE accounts SET balance=balance+? WHERE name=?", (amount, dst))
    conn.execute(
        "INSERT INTO transfers(key,src,dst,amount,reason,job_id,ts) VALUES (?,?,?,?,?,?,?)",
        (key, src, dst, amount, reason, job, time.time()),
    )
    return True


def audit(conn) -> dict:
    """Rebuild every balance from the transfer history and compare."""
    rebuilt: dict[str, int] = {}
    count = 0
    for row in conn.execute("SELECT src, dst, amount FROM transfers"):
        count += 1
        rebuilt[row["src"]] = rebuilt.get(row["src"], 0) - row["amount"]
        rebuilt[row["dst"]] = rebuilt.get(row["dst"], 0) + row["amount"]
    stored = {r["name"]: r["balance"] for r in conn.execute("SELECT name, balance FROM accounts")}
    wrong = sorted(n for n in stored.keys() | rebuilt.keys() if stored.get(n, 0) != rebuilt.get(n, 0))
    return {"ok": not wrong and sum(stored.values()) == 0, "transfers": count, "mismatched": wrong}
