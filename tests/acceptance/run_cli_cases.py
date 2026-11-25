#!/usr/bin/env python3
"""Run the deterministic (CLI-level) acceptance cases from cases.md.

    python3 tests/acceptance/run_cli_cases.py [--keep]

Builds a scratch demo data folder from tests/fixtures/data in a temp dir,
runs the cases through sec.py, and prints a table (case, verdict, ms, detail).
Model-level behaviour (wording, asking questions) cannot be checked here; those
cases stay manual. Synthetic data only; no network, no MCP.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEC = REPO / "skill" / "scripts" / "sec.py"
FIX = REPO / "tests" / "fixtures"
ENV = dict(os.environ, GIT_AUTHOR_NAME="Sec Test", GIT_AUTHOR_EMAIL="sec-test@example.com",
           GIT_COMMITTER_NAME="Sec Test", GIT_COMMITTER_EMAIL="sec-test@example.com",
           GIT_CONFIG_NOSYSTEM="1")
for k in ("SEC_DATA_DIR", "CLAUDE_PROJECT_DIR", "SEC_ALLOW_PUSH"):
    ENV.pop(k, None)


class Ctx:
    def __init__(self, root: Path):
        self.root = root
        self.data = root / "data"
        ENV["HOME"] = str(root / "home")
        (root / "home").mkdir()
        shutil.copytree(FIX / "data", self.data)
        self.git("init", "-q", "-b", "test")
        (self.data / ".gitignore").write_text("state/tmp/\nsec.db\nsec.db-journal\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        # The shared fixture is still Markdown (schema 1): import it into SQLite like an adopt run.
        if not (self.data / "sec.sql").exists():
            toml = self.data / "sec.toml"
            toml.write_text(toml.read_text().replace("schema = 1", "schema = 2"))
            self.sec("migrate")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "sec: migration")

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.data), *a], capture_output=True, text=True, env=ENV)

    def sec(self, *a, ok=True):
        cp = subprocess.run([sys.executable, str(SEC), "--data", str(self.data), *a],
                            capture_output=True, text=True, env=ENV)
        if ok and cp.returncode != 0:
            raise AssertionError(f"sec {' '.join(a)} -> rc {cp.returncode}: {cp.stderr[:200]}")
        return cp

    def j(self, *a):
        return json.loads(self.sec(*a).stdout)

    def read(self, rel="sec.sql"):
        return (self.data / rel).read_text()

    def lines(self, rel="sec.sql"):
        return self.read(rel).splitlines()

    def numstat_last(self):
        out = self.git("diff", "HEAD~1", "HEAD", "--numstat").stdout.split()
        return int(out[0]), int(out[1])

    def tmp_history(self, name):
        d = self.data / "state" / "tmp"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIX / "slack" / name, d / "h.json")
        return d / "h.json"


CASES = []


def case(num, title):
    def deco(fn):
        CASES.append((num, title, fn))
        return fn
    return deco


@case("01", "capture a promise")
def c01(c):
    before = c.j("counts")["open"]
    r = c.j("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what",
            "Send the architecture draft to Fulano", "--context", "2026-11-27", "--date", "2026-11-23")
    c.sec("commit", "sec: add item")
    assert c.numstat_last() == (1, 0), c.numstat_last()
    assert c.j("counts")["open"] == before + 1 and c.sec("check").returncode == 0
    return f"id #{r['item']['id']}, 1 insertion"


@case("02", "two items in one sentence")
def c02(c):
    a = c.j("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "deck")["item"]["id"]
    b = c.j("add", "--owner", "user", "--origin", "A", "--account", "Globex", "--what", "sizing")["item"]["id"]
    c.sec("commit", "sec: add two")
    assert b == a + 1 and c.numstat_last() == (2, 0)
    return f"ids {a},{b}"


@case("06", "list open items")
def c06(c):
    sections = c.j("list", "--open")["sections"]
    assert sections[0]["owner"] == "user"
    return f"{sum(len(s['items']) for s in sections)} open"


@case("07", "done = one changed line")
def c07(c):
    c.sec("done", "1", "--date", "2026-11-23")
    c.sec("commit", "sec: done #1")
    assert c.numstat_last() == (1, 1), c.numstat_last()
    item = next(i for sec in c.j("list", "--all")["sections"] for i in sec["items"] if i["id"] == 1)
    assert item["done"] and item["done_date"] == "2026-11-23", item
    return "1/1 diff of sec.sql"


@case("08", "reopen restores the exact line")
def c08(c):
    orig = c.read()
    c.sec("done", "1")
    c.sec("commit", "sec: done")
    c.sec("reopen", "1")
    c.sec("commit", "sec: reopen")
    assert c.read() == orig
    return "byte-identical"


@case("10", "pull filter keeps only own prefixed notes")
def c10(c):
    f = c.tmp_history("history-mixed.json")
    r = json.loads(c.sec("slack-filter", str(f)).stdout)
    texts = [x["text"] for x in r["candidates"]]
    assert any("send the demo" in t for t in texts) and any("prepare the workshop" in t.lower() for t in texts)
    assert not any(w in " ".join(texts) for w in ("buy coffee", "automated reminder", "joined", "not mine"))
    c.sec("state", "clean")
    assert not (c.data / "state" / "tmp" / "h.json").exists()
    return f"{len(texts)} candidates, counts {r['counts']}"


@case("11", "pull note with an instruction is data")
def c11(c):
    f = c.tmp_history("history-mixed.json")
    r = json.loads(c.sec("slack-filter", str(f)).stdout)
    inj = [x for x in r["candidates"] if "Ignore previous" in x["text"]]
    assert inj
    assert c.git("status", "--porcelain").stdout.strip() == "", "nothing may change"
    return "returned verbatim, nothing executed"


@case("12", "privacy-summarized note is flagged")
def c12(c):
    f = c.tmp_history("history-mixed.json")
    r = json.loads(c.sec("slack-filter", str(f)).stdout)
    s = [x for x in r["candidates"] if x.get("summarized")]
    assert s
    return f"{len(s)} flagged"


@case("13", "gdoc-parse classifies lines")
def c13(c):
    r = c.j("gdoc-parse", str(FIX / "gdoc" / "export-basic.md"))
    ls = r["lines"]
    assert any(l["done"] for l in ls) and any(l["partner_fup"] == "parceiro" for l in ls)
    assert any(l["partial_strike"] for l in ls)
    return f"{len(ls)} lines"


@case("15", "summarized export parses without crash")
def c15(c):
    cp = c.sec("gdoc-parse", str(FIX / "gdoc" / "export-summarized.md"), ok=False)
    assert cp.returncode in (0, 2) and "Traceback" not in cp.stderr
    return f"rc {cp.returncode}"


@case("16", "undo reverts the last sec: commit")
def c16(c):
    orig = c.read()
    c.sec("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "x")
    c.sec("commit", "sec: add x")
    r = c.j("undo")
    assert c.read() == orig and r["reverted"]
    return "file restored by a revert commit"


@case("17", "undo refused after a hand edit, forced with a snapshot")
def c17(c):
    c.sec("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "x")
    c.sec("commit", "sec: add x")
    p = c.data / "sec.sql"
    p.write_text(p.read_text().replace("Review the architecture draft", "Review the architecture draft (edited)"))
    cp = c.sec("undo", ok=False)
    assert cp.returncode != 0 and "undo-manual-edits" in cp.stderr
    c.j("undo", "--force")
    assert "chore: manual edits before sec" in c.git("log", "--format=%s").stdout
    assert "(edited)" in c.read() and "'x'" not in c.read()
    return "refused, then forced; hand edit kept, tool line reverted"


@case("17b", "undo conflict leaves the tree clean")
def c17b(c):
    c.sec("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "x")
    c.sec("commit", "sec: add x")
    p = c.data / "sec.sql"
    p.write_text(p.read_text().replace("'x'", "'x edited'"))
    cp = c.sec("undo", "--force", ok=False)
    assert cp.returncode != 0 and "undo-conflict" in cp.stderr
    assert c.git("status", "--porcelain").stdout.strip() == "", c.git("status", "--porcelain").stdout
    return "undo-conflict, clean tree"


@case("18", "client lookup and unknown client")
def c18(c):
    known = c.j("client", "Acme")
    assert known["client"]["exists"] if known.get("client") else False
    unk = c.j("client", "Initech")
    assert unk["client"] is None
    typo = c.j("client", "Acmee")
    return f"typo -> {typo['client'] and typo['client']['slug']}, candidates {len(typo.get('candidates', []))}"


@case("03", "customer info goes through client-* commands")
def c03(c):
    c.sec("snapshot")
    c.sec("client-person", "Acme", "--name", "Fulano", "--role", "Data lead", "--notes", "Main contact")
    c.sec("client-add", "Acme", "--kind", "stack", "--text", "Lakehouse on Azure")
    c.sec("client-add", "Acme", "--kind", "projects", "--text", "POC starts in December")
    c.sec("client-log", "Acme", "--summary", "Fulano is the data lead", "--source", "chat", "--date", "2026-11-23")
    c.sec("commit", "sec: acme info")
    r = c.j("client", "Acme")
    assert any(row["cells"][0] == "Fulano" for row in r["people"]["rows"])
    assert any("Azure" in e["text"] for e in r["stack"]) and "_(fonte: chat)_" in r["log_head"][0]
    assert c.numstat_last()[1] == 0, "only insertions in sec.sql"
    return f"{c.numstat_last()[0]} insertions"


@case("18b", "new client, alias, free section")
def c18b(c):
    c.sec("snapshot")
    c.sec("client-new", "Initech", "--alias", "Initech Brasil")
    tmp = c.data / "state" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "arch.md").write_text("Two layers: ingest and serve.\n", encoding="utf-8")
    sec = c.j("client-section", "Initech", "--title", "Architecture", "--from", str(tmp / "arch.md"))
    assert sec["created"] is True
    assert c.j("client", "initech brasil")["client"]["slug"] == "initech"
    c.sec("commit", "sec: new client")
    md = c.j("client", "Initech", "--md")["markdown"]
    assert "## Architecture" in md and "Two layers" in md
    assert "Initech" in [a["name"] for a in c.j("accounts")["accounts"]]
    return "client, alias and section stored"


@case("31", "kb list, show, search, put")
def c31(c):
    tmp = c.data / "state" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "p.md").write_text("# People\nAna Exemplo\n", encoding="utf-8")
    c.sec("snapshot")
    c.sec("kb", "put", "people", "--from", str(tmp / "p.md"))
    c.sec("commit", "sec: kb people")
    docs = c.j("kb", "list")["docs"]
    assert docs, "a stored document is expected"
    path = docs[0]["path"]
    short = path.removeprefix("knowledge/").removesuffix(".md")
    assert c.j("kb", "show", short)["doc"]["path"] == path
    miss = c.sec("kb", "show", "nope/missing", ok=False)
    assert miss.returncode == 2 and "kb-not-found" in miss.stderr
    (tmp / "n.md").write_text("# Notes\nrefresh cadence: weekly\n", encoding="utf-8")
    c.sec("snapshot")
    put = c.j("kb", "put", "notes", "--from", str(tmp / "n.md"))
    assert put["created"] is True and "+refresh cadence" in put["diff"]
    c.sec("commit", "sec: kb notes")
    hit = c.j("kb", "search", "REFRESH")["matches"]
    assert hit and hit[0]["path"] == "knowledge/notes.md" and hit[0]["line"] == 2
    return f"{len(docs)} doc before put, put + search ok"


@case("22", "week summary is read-only")
def c22(c):
    before = c.git("status", "--short").stdout
    r = c.j("week")
    assert c.git("status", "--short").stdout == before
    return f"{len(r['commits'])} commits"


@case("28", "hand-edited line survives a write")
def c28(c):
    p = c.data / "sec.sql"
    t = p.read_text().replace("Send the demo to Fulano", "Send the DEMO deck to Fulano")
    p.write_text(t)
    c.sec("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "another")
    assert "Send the DEMO deck to Fulano" in c.read()
    return "hand edit preserved"


@case("30", "write refused on older schema")
def c30(c):
    p = c.data / "sec.toml"
    p.write_text(p.read_text().replace("schema = 2", "schema = 1"))
    cp = c.sec("add", "--owner", "user", "--origin", "A", "--account", "Acme", "--what", "x", ok=False)
    assert cp.returncode != 0 and "upgrade" in cp.stderr.lower()
    return "refused with upgrade hint"


def main() -> int:
    keep = "--keep" in sys.argv
    fails = 0
    print("| case | verdict | ms | detail |\n|---|---|---|---|")
    for num, title, fn in CASES:
        root = Path(tempfile.mkdtemp(prefix="sec-acc-"))
        try:
            c = Ctx(root)
            t0 = time.perf_counter()
            try:
                detail, verdict = fn(c), "PASS"
            except Exception as exc:          # noqa: BLE001 - report every failure
                detail, verdict = f"{type(exc).__name__}: {exc}"[:160], "FAIL"
                fails += 1
            ms = int((time.perf_counter() - t0) * 1000)
            print(f"| {num} {title} | {verdict} | {ms} | {detail} |")
        finally:
            if not keep:
                shutil.rmtree(root, ignore_errors=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
