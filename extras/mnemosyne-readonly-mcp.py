#!/usr/bin/env python3
"""Read-only MCP bridge to Hermes' Mnemosyne memory (for Antigravity / agy and other agents).

Stdlib only. Opens the SQLite DB with mode=ro + PRAGMA query_only, so writes are refused by
SQLite itself, not just by omission. Exposes three tools: memory_search, memory_get, canonical_facts.
Search is FTS5 keyword search (no vector/semantic ranking) over working + episodic memory,
skipping superseded or expired rows.
"""
import json, os, re, sqlite3, sys, time
from datetime import datetime, timezone

DB = os.environ.get("MNEMOSYNE_RO_DB", os.path.expanduser("~/.hermes/mnemosyne/data/mnemosyne.db"))
PROTOCOL = "2025-03-26"
MAX_CONTENT = 700

TOOLS = [
    {"name": "memory_search",
     "description": ("Search Hassan's long-term Hermes memory (read-only). Use BEFORE asking the user to repeat context: "
                     "past projects, preferences, decisions, people, tools. Keyword search: pass a few distinctive words "
                     "(English and/or Persian). Returns newest-relevant first."),
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Keywords, e.g. 'One Formula packaging' or 'گربه'"},
         "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 25},
         "include_conversation": {"type": "boolean", "default": True,
                                  "description": "Include raw past chat turns ([USER] ...), not just distilled facts"}},
         "required": ["query"]}},
    {"name": "memory_get",
     "description": "Fetch one memory by id (from memory_search) with full content. Read-only.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "canonical_facts",
     "description": "List the current canonical (single-source-of-truth) facts about the user/profile. Read-only.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def conn():
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
    c.execute("PRAGMA query_only = ON")
    c.row_factory = sqlite3.Row
    return c


def fts_query(q):
    terms = [t for t in re.findall(r"[\w\u0600-\u06FF]+", q) if len(t) > 1][:12]
    return " OR ".join('"%s"' % t.replace('"', "") for t in terms)


def alive_sql(a):
    now = datetime.now(timezone.utc).isoformat()
    return f"({a}.superseded_by IS NULL OR {a}.superseded_by = '') AND ({a}.valid_until IS NULL OR {a}.valid_until = '' OR {a}.valid_until > '{now}')"


def clip(s):
    s = s or ""
    return s if len(s) <= MAX_CONTENT else s[:MAX_CONTENT] + " …[truncated; use memory_get]"


def memory_search(query, limit=8, include_conversation=True):
    fq = fts_query(query or "")
    if not fq:
        return {"error": "query needs at least one word of 2+ characters"}
    limit = max(1, min(25, int(limit or 8)))
    conv = "" if include_conversation else "AND COALESCE(w.source,'') != 'conversation'"
    rows = []
    with conn() as c:
        rows += c.execute(f"""SELECT w.id, w.content, w.source, w.timestamp, w.importance, 'working' AS tier, bm25(fts_working) AS r
            FROM fts_working JOIN working_memory w ON w.id = fts_working.id
            WHERE fts_working MATCH ? AND {alive_sql('w')} {conv} ORDER BY r LIMIT ?""", (fq, limit * 3)).fetchall()
        conv_e = "" if include_conversation else "AND COALESCE(e.source,'') != 'conversation'"
        rows += c.execute(f"""SELECT e.id, e.content, e.source, e.timestamp, e.importance, 'episodic' AS tier, bm25(fts_episodes) AS r
            FROM fts_episodes JOIN episodic_memory e ON e.rowid = fts_episodes.rowid
            WHERE fts_episodes MATCH ? AND {alive_sql('e')} {conv_e} ORDER BY r LIMIT ?""", (fq, limit * 3)).fetchall()
    # bm25: lower = better. Blend with importance so distilled facts beat chatter.
    rows.sort(key=lambda x: (x["r"] or 0) - 2.0 * (x["importance"] or 0))
    out, seen = [], set()
    for x in rows:
        if x["id"] in seen:
            continue
        seen.add(x["id"])
        out.append({"id": x["id"], "date": (x["timestamp"] or "")[:16], "tier": x["tier"], "source": x["source"],
                    "importance": round(x["importance"] or 0, 2), "content": clip(x["content"])})
        if len(out) >= limit:
            break
    return {"results": out, "note": "Read-only keyword search over Hermes Mnemosyne. You cannot write to this memory."}


def memory_get(id):
    with conn() as c:
        for t in ("working_memory", "episodic_memory"):
            r = c.execute(f"SELECT id, content, source, timestamp, importance, superseded_by, valid_until FROM {t} WHERE id = ?", (id,)).fetchone()
            if r:
                return dict(r) | {"tier": t}
    return {"error": "not found"}


def canonical_facts():
    with conn() as c:
        rows = c.execute("SELECT category, name, body, valid_from FROM canonical_facts "
                         "WHERE valid_until IS NULL OR valid_until = '' ORDER BY category, name").fetchall()
    return {"facts": [dict(r) for r in rows]}


def call(name, args):
    if name == "memory_search":
        return memory_search(args.get("query", ""), args.get("limit", 8), args.get("include_conversation", True))
    if name == "memory_get":
        return memory_get(str(args.get("id", "")))
    if name == "canonical_facts":
        return canonical_facts()
    raise KeyError(name)


def reply(id_, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": id_}
    msg["error" if error else "result"] = error or result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        mid, method, params = m.get("id"), m.get("method"), m.get("params") or {}
        if mid is None:  # notification
            continue
        if method == "initialize":
            reply(mid, {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "mnemosyne-readonly", "version": "1.0.0"},
                        "instructions": "Read-only access to Hassan's Hermes long-term memory. Search it before asking him to repeat context."})
        elif method == "ping":
            reply(mid, {})
        elif method == "tools/list":
            reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            try:
                res = call(params.get("name"), params.get("arguments") or {})
                reply(mid, {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=1)}],
                            "isError": "error" in res})
            except KeyError:
                reply(mid, error={"code": -32602, "message": "unknown tool"})
            except sqlite3.Error as e:
                reply(mid, {"content": [{"type": "text", "text": f"database error (read-only): {e}"}], "isError": True})
        else:
            reply(mid, error={"code": -32601, "message": f"method not found: {method}"})


if __name__ == "__main__":
    main()
