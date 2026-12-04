"""Crew schema. Called inside ChatStorage's existing version transaction."""
import sqlite3


def migrate_crews(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS crews (
        id TEXT PRIMARY KEY, revision INTEGER NOT NULL, status TEXT NOT NULL,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0)''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_revisions (
        crew_id TEXT NOT NULL REFERENCES crews(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        name TEXT NOT NULL, members TEXT NOT NULL, rules TEXT NOT NULL,
        PRIMARY KEY(crew_id, revision))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_messages (
        id TEXT PRIMARY KEY, crew_id TEXT NOT NULL, seq INTEGER NOT NULL, revision INTEGER NOT NULL,
        kind TEXT NOT NULL, sender_id TEXT NOT NULL, recipient_ids TEXT NOT NULL, content TEXT NOT NULL,
        attachments TEXT NOT NULL, metadata TEXT NOT NULL, member_snapshot TEXT NOT NULL,
        source_message_id TEXT, run_id TEXT NOT NULL, created_at INTEGER NOT NULL,
        UNIQUE(crew_id, seq), UNIQUE(crew_id, id),
        FOREIGN KEY(crew_id, revision) REFERENCES crew_revisions(crew_id, revision),
        FOREIGN KEY(crew_id, source_message_id) REFERENCES crew_messages(crew_id, id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_run_bindings (
        run_id TEXT PRIMARY KEY, crew_id TEXT NOT NULL, revision INTEGER NOT NULL, member_id TEXT NOT NULL,
        source_message_id TEXT NOT NULL,
        FOREIGN KEY(crew_id, revision) REFERENCES crew_revisions(crew_id, revision),
        FOREIGN KEY(crew_id, source_message_id) REFERENCES crew_messages(crew_id, id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_receipts (
        scope TEXT NOT NULL, request_id TEXT NOT NULL, digest TEXT NOT NULL,
        crew_id TEXT NOT NULL REFERENCES crews(id), revision INTEGER NOT NULL, message_id TEXT,
        PRIMARY KEY(scope, request_id),
        FOREIGN KEY(crew_id, message_id) REFERENCES crew_messages(crew_id, id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_uploads (
        id TEXT PRIMARY KEY, crew_id TEXT NOT NULL REFERENCES crews(id), attachment TEXT NOT NULL,
        path_key TEXT NOT NULL, thumb_key TEXT NOT NULL, created_at INTEGER NOT NULL, posted INTEGER NOT NULL DEFAULT 0)''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_upload_path ON crew_uploads(path_key)')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_upload_thumb ON crew_uploads(thumb_key)')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_upload_owner ON crew_uploads(crew_id)')
