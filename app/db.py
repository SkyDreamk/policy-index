import re
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    doc_no TEXT NOT NULL DEFAULT '',
    issuer TEXT NOT NULL DEFAULT '',
    issue_date TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    file_hash TEXT NOT NULL UNIQUE,
    stored_name TEXT NOT NULL DEFAULT '',
    doc_type TEXT NOT NULL DEFAULT 'notice',
    imported_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    clause_no TEXT NOT NULL DEFAULT '',
    heading TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    embedding BLOB NOT NULL,
    page_no INTEGER,
    char_start INTEGER NOT NULL DEFAULT 0,
    char_end INTEGER NOT NULL DEFAULT 0,
    doc_type TEXT NOT NULL DEFAULT 'notice',
    meta TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, seq);
-- page-selected settings (qa_model, embed_model); no row = fall back to config.env / code default
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
-- FTS5 over chunk text. CJK has no word spaces, so each CJK char is stored
-- space-separated (see fts_text) and queried as bigram phrases. rowid = chunks.id.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='unicode61');
"""

_CJK = re.compile(r"([㐀-䶿一-鿿])")


def fts_text(s: str) -> str:
    return _CJK.sub(r" \1 ", s)


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def migrate(con: sqlite3.Connection) -> None:
    """v1 -> v2: add doc_type (documents, chunks) and chunks.meta. Existing rows get the
    default 'notice'; nothing is re-chunked or re-embedded."""
    if "doc_type" not in _columns(con, "documents"):
        con.execute("ALTER TABLE documents ADD COLUMN doc_type TEXT NOT NULL DEFAULT 'notice'")
    if "doc_type" not in _columns(con, "chunks"):
        con.execute("ALTER TABLE chunks ADD COLUMN doc_type TEXT NOT NULL DEFAULT 'notice'")
    if "meta" not in _columns(con, "chunks"):
        con.execute("ALTER TABLE chunks ADD COLUMN meta TEXT NOT NULL DEFAULT ''")


def init_db() -> None:
    con = connect()
    with con:
        con.executescript(SCHEMA)
        migrate(con)
        con.execute("CREATE INDEX IF NOT EXISTS idx_chunks_type ON chunks(doc_type)")
    con.close()


def get_setting(key: str) -> str:
    """Page-selected value for `key`, '' when unset (or the table does not exist yet)."""
    con = connect()
    try:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return ""
    finally:
        con.close()
    return (row["value"] or "") if row else ""


def set_setting(key: str, value: str, con: "sqlite3.Connection | None" = None) -> None:
    """Upsert. With `con` the caller owns the transaction (commit); otherwise commits itself."""
    own = con is None
    con = con or connect()
    try:
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        if own:
            con.commit()
    finally:
        if own:
            con.close()


def delete_document(con: sqlite3.Connection, doc_id: int) -> None:
    """Delete a document with its chunks, vectors and FTS rows (caller commits)."""
    con.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id=?)", (doc_id,))
    con.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
    con.execute("DELETE FROM documents WHERE id=?", (doc_id,))
