"""v40: member activity references and public call snapshots; no transcript copies."""


def migrate_activity(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_call_snapshots (
        run_id TEXT PRIMARY KEY REFERENCES crew_model_calls(run_id),
        request TEXT NOT NULL, status TEXT NOT NULL, output TEXT, error TEXT, history_result TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_member_activity (
        id INTEGER PRIMARY KEY, crew_id TEXT NOT NULL REFERENCES crews(id), member_id TEXT NOT NULL,
        kind TEXT NOT NULL, ref TEXT NOT NULL, changed INTEGER NOT NULL DEFAULT 0,
        UNIQUE(kind,ref,member_id))''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_member_order ON crew_member_activity(crew_id,member_id,id)')
    db.execute('CREATE INDEX IF NOT EXISTS idx_member_change ON crew_member_activity(crew_id,member_id,changed)')
    db.execute('CREATE INDEX IF NOT EXISTS idx_activity_clock ON crew_member_activity(changed)')

    # Moving an item to the tip of the change stream never changes its display order.
    # SQLite serializes writers. MAX uses the clock index and each changed row gets
    # its own number, including broadcast receipts updated in the same transaction.
    for name, event in [('insert','INSERT'), ('touch','UPDATE OF ref')]:
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS crew_activity_{name} AFTER {event} ON crew_member_activity BEGIN
            UPDATE crew_member_activity SET changed=(SELECT COALESCE(MAX(changed),0)+1 FROM crew_member_activity)
            WHERE id=NEW.id; END''')
    members = "json_each(json_insert({row}.recipient_ids,'$[#]',{row}.sender_id,'$[#]',json_extract({row}.metadata,'$.member_id')))"
    valid = "j.type='text' AND j.value NOT IN ('user','system','')"
    columns = 'crew_member_activity(crew_id,member_id,kind,ref)'
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS crew_activity_message AFTER INSERT ON crew_messages BEGIN
        INSERT OR IGNORE INTO {columns} SELECT NEW.crew_id,j.value,'message',NEW.id
        FROM {members.format(row='NEW')} j WHERE {valid}; END''')
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS crew_activity_send AFTER UPDATE OF sent ON crew_model_calls
        WHEN NEW.sent=1 AND OLD.sent=0 BEGIN
        INSERT INTO {columns} SELECT crew_id,member_id,'call',run_id FROM crew_run_bindings WHERE run_id=NEW.run_id; END''')
    touches = [
        ('message_update','UPDATE OF metadata ON crew_messages', 'message','ref=NEW.id'),
        ('dispatch','UPDATE OF status ON crew_dispatches WHEN NEW.status!=OLD.status','message',
         "(ref=NEW.source_id OR ref IN (SELECT message_id FROM crew_inputs WHERE root_id=NEW.source_id AND consumed_by=''))"),
        ('inbox','UPDATE OF consumed_by ON crew_inputs','message','ref=NEW.message_id'),
        ('usage','UPDATE OF input_tokens,output_tokens ON crew_model_calls','call','ref=NEW.run_id'),
        ('snapshot','UPDATE ON crew_call_snapshots','call','ref=NEW.run_id'),
    ]
    for name,event,kind,where in touches:
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS crew_activity_{name} AFTER {event} BEGIN
            UPDATE crew_member_activity SET ref=ref WHERE kind='{kind}' AND {where}; END''')
    # The old schema has no send timestamp. Anchor legacy calls after their actual
    # source and preserve call row order; do not reconstruct a request from today's prompt.
    db.execute(f'''INSERT OR IGNORE INTO {columns}
        SELECT crew_id,member_id,kind,ref FROM (
            SELECT m.crew_id,j.value member_id,'message' kind,m.id ref,m.seq,0 tie
            FROM crew_messages m,{members.format(row='m')} j WHERE {valid}
            UNION ALL
            SELECT b.crew_id,b.member_id,'call',c.run_id,m.seq,c.rowid FROM crew_model_calls c
            JOIN crew_run_bindings b USING(run_id) JOIN crew_messages m ON m.id=b.source_message_id AND m.crew_id=b.crew_id
            WHERE c.sent=1) ORDER BY crew_id,seq,tie,member_id''')
