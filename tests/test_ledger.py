import random
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from taskmesh import ledger
from taskmesh.db import Database


def test_ten_thousand_transfers_with_crashes_still_balance(tmp_path):
    db, rng = Database(tmp_path / "l.db"), random.Random(7)
    names = [f"client:c{i}" for i in range(8)]
    with db.write() as c:
        for n in names:
            ledger.transfer(c, ledger.ISSUED, n, 1000, "seed")
    done = 0
    while done < 10_000:
        batch, crash = rng.randint(1, 200), rng.random() < 0.3
        try:
            with db.write() as c:
                for _ in range(batch):
                    src, dst = rng.sample(names, 2)
                    try:
                        ledger.transfer(c, src, dst, rng.randint(1, 400), "random")
                    except ledger.InsufficientCredits:
                        pass
                if crash:
                    raise KeyboardInterrupt  # dies in the middle of the transaction
        except KeyboardInterrupt:
            continue
        done += batch
    with db.read() as c:
        assert ledger.audit(c)["ok"]
        assert sum(ledger.balance(c, n) for n in names) == 8000


def test_killed_process_loses_nothing_half_way(tmp_path):
    path = tmp_path / "k.db"
    db = Database(path)
    with db.write() as c:
        ledger.transfer(c, ledger.ISSUED, "client:a", 100_000, "seed")
    script = ("import sys\nfrom taskmesh.db import Database\nfrom taskmesh import ledger\n"
              "db=Database(sys.argv[1])\nprint('go',flush=True)\n"
              "while True:\n  with db.write() as c:\n    ledger.transfer(c,'client:a','client:b',2,'x')\n"
              "    ledger.transfer(c,'client:b','client:a',1,'y')\n")
    for _ in range(4):
        p = subprocess.Popen([sys.executable, "-c", script, str(path)], stdout=subprocess.PIPE)
        p.stdout.readline()
        time.sleep(0.15 + random.random() / 5)
        p.kill()
        p.wait()
        with db.read() as c:
            assert ledger.audit(c)["ok"]
            assert c.execute("SELECT COUNT(*) FROM transfers").fetchone()[0] % 2 == 1  # seed + whole pairs


def test_no_overdraft_and_no_double_payment(tmp_path):
    db = Database(tmp_path / "o.db")
    with db.write() as c:
        ledger.transfer(c, ledger.ISSUED, "client:a", 10, "seed", key="seed")
        assert ledger.transfer(c, ledger.ISSUED, "client:a", 10, "seed", key="seed") is False
        with pytest.raises(ValueError):
            ledger.transfer(c, ledger.ISSUED, "client:a", 11, "seed", key="seed")
        with pytest.raises(ledger.InsufficientCredits):
            ledger.transfer(c, "client:a", "client:b", 11, "too much")
        with pytest.raises(ValueError):
            ledger.transfer(c, "client:a", "client:b", -1, "negative")
    with pytest.raises(sqlite3.IntegrityError):
        with db.write() as c:
            c.execute("UPDATE accounts SET balance=-1 WHERE name='client:a'")


def test_two_buyers_cannot_spend_the_same_credits(tmp_path):
    db, wins = Database(tmp_path / "r.db"), []
    with db.write() as c:
        ledger.transfer(c, ledger.ISSUED, "client:a", 100, "seed")

    def buy(i):
        try:
            with db.write() as c:
                ledger.transfer(c, "client:a", f"client:b{i}", 60, "race")
            wins.append(i)
        except ledger.InsufficientCredits:
            pass

    threads = [threading.Thread(target=buy, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wins) == 1


def test_audit_notices_tampering(tmp_path):
    db = Database(tmp_path / "t.db")
    with db.write() as c:
        ledger.transfer(c, ledger.ISSUED, "client:a", 10, "seed")
        c.execute("UPDATE accounts SET balance=99 WHERE name='client:a'")
    with db.read() as c:
        assert ledger.audit(c)["mismatched"] == ["client:a"]
