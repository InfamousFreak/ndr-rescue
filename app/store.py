"""SQLite storage: conversations, messages, per-shipment timeline, write outbox."""
import json
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, awb TEXT, tenant TEXT, api_key TEXT, ndr TEXT, state TEXT, status TEXT, created REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, conversation_id TEXT, sender TEXT, text TEXT, at REAL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, tenant TEXT, awb TEXT, kind TEXT, detail TEXT, at REAL);
CREATE TABLE IF NOT EXISTS writes(
  key TEXT PRIMARY KEY, tenant TEXT, awb TEXT, conversation_id TEXT, action TEXT, params TEXT,
  status TEXT, response TEXT, at REAL);
CREATE TABLE IF NOT EXISTS optouts(tenant TEXT, phone_hash TEXT, PRIMARY KEY(tenant, phone_hash));
CREATE TABLE IF NOT EXISTS brands(name TEXT PRIMARY KEY, settings TEXT);
CREATE TABLE IF NOT EXISTS resolved(conversation_id TEXT PRIMARY KEY, at REAL);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def _one(self, sql, *args):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def create_conversation(self, awb, tenant, api_key, ndr):
        cid = uuid.uuid4().hex
        self.db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?,?)",
                        (cid, awb, tenant, api_key, json.dumps(ndr), "{}", "open", time.time()))
        return cid

    def conversation(self, cid):
        row = self._one("SELECT * FROM conversations WHERE id=?", cid)
        if row:
            row["ndr"], row["state"] = json.loads(row["ndr"]), json.loads(row["state"])
        return row

    def conversations(self):
        rows = self._all("SELECT * FROM conversations ORDER BY created DESC")
        for row in rows:
            row["ndr"], row["state"] = json.loads(row["ndr"]), json.loads(row["state"])
        return rows

    def conversation_for_ndr(self, tenant, awb, ndr_id):
        for row in self._all("SELECT id, ndr FROM conversations WHERE tenant=? AND awb=?", tenant, awb):
            if json.loads(row["ndr"]).get("ndr_id") == ndr_id:
                return row["id"]
        return None

    def resolved_times(self):
        return {r["conversation_id"]: r["at"] for r in self._all("SELECT * FROM resolved")}

    def llm_calls(self):
        """{(tenant, awb): [(provider, tokens_in, tokens_out)]}"""
        out = {}
        for r in self._all("SELECT tenant, awb, detail FROM events WHERE kind='llm_call'"):
            provider, tokens_in, tokens_out = r["detail"].split()
            out.setdefault((r["tenant"], r["awb"]), []).append((provider, int(tokens_in), int(tokens_out)))
        return out

    def brand_settings(self):
        return {r["name"]: json.loads(r["settings"]) for r in self._all("SELECT * FROM brands")}

    def save_brand(self, name, settings):
        self.db.execute("INSERT OR REPLACE INTO brands VALUES(?,?)", (name, json.dumps(settings)))

    def set_status(self, cid, status):
        self.db.execute("UPDATE conversations SET status=? WHERE id=?", (status, cid))

    def save_state(self, cid, state):
        self.db.execute("UPDATE conversations SET state=? WHERE id=?", (json.dumps(state), cid))

    def opt_out(self, tenant, phone_hash):
        self.db.execute("INSERT OR IGNORE INTO optouts VALUES(?,?)", (tenant, phone_hash))

    def is_opted_out(self, tenant, phone_hash):
        return bool(self._one("SELECT 1 x FROM optouts WHERE tenant=? AND phone_hash=?", tenant, phone_hash))

    def mark_resolved(self, cid):
        self.db.execute("INSERT OR IGNORE INTO resolved VALUES(?,?)", (cid, time.time()))

    def silent_conversations(self, before):
        """Open chats where the customer never replied and our last message is old."""
        rows = self._all(
            "SELECT c.id FROM conversations c JOIN messages m ON m.conversation_id=c.id "
            "WHERE c.status='open' GROUP BY c.id "
            "HAVING MAX(m.at) <= ? AND SUM(m.sender='customer') = 0", before)
        return [self.conversation(r["id"]) for r in rows]

    def add_message(self, cid, sender, text):
        self.db.execute("INSERT INTO messages(conversation_id,sender,text,at) VALUES(?,?,?,?)",
                        (cid, sender, text, time.time()))

    def messages(self, cid):
        return self._all("SELECT sender,text,at FROM messages WHERE conversation_id=? ORDER BY id", cid)

    def add_event(self, tenant, awb, kind, detail=""):
        self.db.execute("INSERT INTO events(tenant,awb,kind,detail,at) VALUES(?,?,?,?,?)",
                        (tenant, awb, kind, detail, time.time()))

    def timeline(self, tenant, awb):
        return self._all("SELECT kind,detail,at FROM events WHERE tenant=? AND awb=? ORDER BY id", tenant, awb)

    def latest_write(self, tenant, awb, action):
        return self._one("SELECT * FROM writes WHERE tenant=? AND awb=? AND action=? ORDER BY rowid DESC LIMIT 1",
                         tenant, awb, action)

    def count_writes(self, tenant, awb, action):
        return self._one("SELECT COUNT(*) n FROM writes WHERE tenant=? AND awb=? AND action=?",
                         tenant, awb, action)["n"]

    def save_write(self, key, tenant, awb, cid, action, params):
        self.db.execute("INSERT OR IGNORE INTO writes VALUES(?,?,?,?,?,?,'pending',NULL,?)",
                        (key, tenant, awb, cid, action, params, time.time()))

    def finish_write(self, key, status, response=None):
        self.db.execute("UPDATE writes SET status=?, response=? WHERE key=?",
                        (status, json.dumps(response) if response else None, key))

    def pending_writes(self):
        return self._all("SELECT w.*, c.api_key, c.ndr FROM writes w JOIN conversations c "
                         "ON c.id=w.conversation_id WHERE w.status='pending' ORDER BY w.rowid")
