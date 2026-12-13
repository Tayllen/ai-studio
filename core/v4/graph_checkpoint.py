"""Synchronous LangGraph saver for one project's existing WAL database."""
import json
import time

from langgraph.checkpoint.base import (
    BaseCheckpointSaver, CheckpointTuple, WRITES_IDX_MAP, get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


def _config(thread, ns, cid):
    return {'configurable': {'thread_id': thread, 'checkpoint_ns': ns, 'checkpoint_id': cid}}


class ProjectSaver(BaseCheckpointSaver[int]):
    """Full small snapshots. Only state transitions and task IDs enter the graph."""
    def __init__(self, store):
        super().__init__(serde=JsonPlusSerializer(pickle_fallback=False, allowed_json_modules=[],
                                                  allowed_msgpack_modules=[]))
        self.store = store
        with store.session() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS lg_checkpoints (
                    thread TEXT NOT NULL, ns TEXT NOT NULL, cid TEXT NOT NULL, parent TEXT,
                    kind TEXT NOT NULL, data BLOB NOT NULL, metadata TEXT NOT NULL,
                    step INTEGER NOT NULL, at_ms INTEGER NOT NULL, PRIMARY KEY(thread,ns,cid));
                CREATE TABLE IF NOT EXISTS lg_writes (
                    thread TEXT NOT NULL, ns TEXT NOT NULL, cid TEXT NOT NULL,
                    task TEXT NOT NULL, idx INTEGER NOT NULL, path TEXT NOT NULL,
                    channel TEXT NOT NULL, kind TEXT NOT NULL, data BLOB NOT NULL,
                    PRIMARY KEY(thread,ns,cid,task,idx));
            ''')

    def put(self, config, checkpoint, metadata, new_versions):
        params = config['configurable']
        thread, ns, cid = params['thread_id'], params.get('checkpoint_ns', ''), checkpoint['id']
        kind, data = self.serde.dumps_typed(checkpoint)
        meta = get_checkpoint_metadata(config, metadata)
        with self.store.session() as db:
            db.execute('INSERT OR REPLACE INTO lg_checkpoints VALUES (?,?,?,?,?,?,?,?,?)',
                       (thread, ns, cid, get_checkpoint_id(config), kind, data, json.dumps(meta),
                        meta.get('step', -1), time.time_ns() // 1_000_000))
        return _config(thread, ns, cid)

    def put_writes(self, config, writes, task_id, task_path=''):
        params = config['configurable']
        with self.store.session() as db:
            for i, (channel, value) in enumerate(writes):
                idx = WRITES_IDX_MAP.get(channel, i)
                # No exception message, model content or live Python objects on disk.
                if channel == '__error__':
                    value = type(value).__name__
                kind, data = self.serde.dumps_typed(value)
                mode = 'REPLACE' if idx < 0 else 'IGNORE'
                db.execute(f'INSERT OR {mode} INTO lg_writes VALUES (?,?,?,?,?,?,?,?,?)',
                           (params['thread_id'], params.get('checkpoint_ns', ''), params['checkpoint_id'],
                            task_id, idx, task_path, channel, kind, data))

    def get_tuple(self, config):
        p = config['configurable']
        thread, ns, cid = p['thread_id'], p.get('checkpoint_ns', ''), get_checkpoint_id(config)
        with self.store.session() as db:
            db.execute('BEGIN')
            row = db.execute('''SELECT * FROM lg_checkpoints WHERE thread=? AND ns=?
                AND (? IS NULL OR cid=?) ORDER BY cid DESC LIMIT 1''', (thread, ns, cid, cid)).fetchone()
            if row is None:
                return None
            cid = row['cid']
            writes = db.execute('''SELECT task,channel,kind,data FROM lg_writes
                WHERE thread=? AND ns=? AND cid=? ORDER BY path,task,idx''', (thread, ns, cid)).fetchall()
        return CheckpointTuple(
            config=_config(thread, ns, cid),
            checkpoint=self.serde.loads_typed((row['kind'], row['data'])),
            metadata=json.loads(row['metadata']),
            parent_config=_config(thread, ns, row['parent']) if row['parent'] else None,
            pending_writes=[(task, channel, self.serde.loads_typed((kind, data)))
                            for task, channel, kind, data in writes],
        )

    def list(self, config, *, filter=None, before=None, limit=None):
        params = config['configurable'] if config else {}
        clauses, values = [], []
        for column, key in [('thread', 'thread_id'), ('ns', 'checkpoint_ns'), ('cid', 'checkpoint_id')]:
            if params.get(key) is not None:
                clauses.append(column + '=?')
                values.append(params[key])
        if before:
            clauses.append('cid<?')
            values.append(get_checkpoint_id(before))
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        with self.store.session() as db:
            rows = db.execute('SELECT thread,ns,cid,metadata FROM lg_checkpoints' + where +
                              ' ORDER BY cid DESC', values).fetchall()
        for thread, ns, cid, metadata in rows:
            if limit is not None and limit <= 0:
                return
            meta = json.loads(metadata)
            if filter and any(meta.get(key) != val for key, val in filter.items()):
                continue
            item = self.get_tuple(_config(thread, ns, cid))
            if item is not None:
                yield item
                if limit is not None:
                    limit -= 1

    def delete_thread(self, thread_id):
        with self.store.session() as db:
            db.execute('DELETE FROM lg_writes WHERE thread=?', (thread_id,))
            db.execute('DELETE FROM lg_checkpoints WHERE thread=?', (thread_id,))
