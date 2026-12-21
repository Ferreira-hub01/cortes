"""Local publication queue, independent of TikTok drafts and external APIs.

The caller must resolve the approved clip to its local path and invoke enqueue only
following an explicit user confirmation of the publication. No worker calls Buffer
or any other network in this module. A reservation is a single-use handoff: never
send a second external request after an uncertain result. Recover reservations
only at startup, when there is no live sender, then inspect them manually.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TABLE = 'growth_publication_queue'
RIGHTS = frozenset({'owned', 'licensed', 'authorized', 'public_domain'})
STATUSES = frozenset({'queued', 'processing', 'scheduled', 'failed', 'needs_review', 'cancelled'})
MAX_PENDING = 10
try:
    LOCAL_TZ = ZoneInfo('America/Sao_Paulo')
except ZoneInfoNotFoundError:  # Windows may not have the IANA tz database installed.
    LOCAL_TZ = timezone(timedelta(hours=-3))


@contextmanager
def _connection(db):
    own = not isinstance(db, sqlite3.Connection)
    conn = sqlite3.connect(os.fspath(db), timeout=30) if own else db
    previous_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        if own:
            conn.close()
        else:
            conn.row_factory = previous_factory


@contextmanager
def _transaction(db):
    with _connection(db) as conn:
        # If the caller owns an outer transaction, the caller must also own commit.
        nested = conn.in_transaction
        savepoint = 'q_' + secrets.token_hex(8)
        conn.execute(f'SAVEPOINT {savepoint}' if nested else 'BEGIN IMMEDIATE')
        try:
            yield conn
            if nested:
                conn.execute(f'RELEASE SAVEPOINT {savepoint}')
            else:
                conn.commit()
        except BaseException:
            if nested:
                conn.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
                conn.execute(f'RELEASE SAVEPOINT {savepoint}')
            else:
                conn.rollback()
            raise


def init(db):
    """Create only the independent queue schema. Profiles are configured separately."""
    with _transaction(db) as conn:
        conn.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE}(
          id INTEGER PRIMARY KEY,
          profile_id INTEGER NOT NULL,
          channel_id TEXT NOT NULL CHECK(length(trim(channel_id)) > 0),
          clip_id INTEGER,
          video_path TEXT NOT NULL,
          video_hash TEXT NOT NULL UNIQUE CHECK(length(video_hash) = 64),
          source_id TEXT NOT NULL CHECK(length(trim(source_id)) > 0),
          rights TEXT NOT NULL CHECK(rights IN ('owned','licensed','authorized','public_domain')),
          rights_evidence TEXT NOT NULL CHECK(length(trim(rights_evidence)) > 0),
          caption TEXT NOT NULL,
          is_ai_generated INTEGER NOT NULL CHECK(is_ai_generated IN (0,1)),
          is_branded_content INTEGER NOT NULL CHECK(is_branded_content IN (0,1)),
          scheduled_at INTEGER NOT NULL,
          day_key TEXT NOT NULL,
          approved_at INTEGER NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('queued','processing','scheduled','failed','needs_review','cancelled')),
          reservation_token TEXT,
          reserved_at INTEGER,
          dispatch_started_at INTEGER,
          remote_id TEXT,
          remote_status TEXT,
          remote_checked_at INTEGER,
          error TEXT NOT NULL DEFAULT '',
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL
        )''')
        columns = {row[1] for row in conn.execute(f'PRAGMA table_info({TABLE})')}
        if 'dispatch_started_at' not in columns:
            conn.execute(f'ALTER TABLE {TABLE} ADD COLUMN dispatch_started_at INTEGER')
        if 'remote_status' not in columns:
            conn.execute(f'ALTER TABLE {TABLE} ADD COLUMN remote_status TEXT')
        if 'remote_checked_at' not in columns:
            conn.execute(f'ALTER TABLE {TABLE} ADD COLUMN remote_checked_at INTEGER')
        conn.execute(f'CREATE INDEX IF NOT EXISTS growth_pub_profile_date ON {TABLE}(profile_id,day_key,status)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS growth_pub_channel_pending ON {TABLE}(channel_id,status,scheduled_at)')
        conn.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS growth_pub_remote_id ON {TABLE}(remote_id) WHERE remote_id IS NOT NULL')
        # A queued approval binds exactly these values, even if a later UI update
        # accidentally tries to mutate an existing row.
        conn.execute(f'''CREATE TRIGGER IF NOT EXISTS growth_pub_approval_immutable
          BEFORE UPDATE OF profile_id,channel_id,clip_id,video_path,video_hash,source_id,
            rights,rights_evidence,caption,is_ai_generated,is_branded_content,
            scheduled_at,day_key,approved_at,created_at ON {TABLE}
          BEGIN SELECT RAISE(ABORT,'Aprovacao de publicacao imutavel'); END''')


def _timestamp(value=None):
    if value is None:
        return int(time.time())
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not -62135596800 <= value <= 253402300799 or not math.isfinite(value)):
        raise ValueError('Horário inválido: utilize timestamp UTC.')
    stamp = int(value)
    try:
        datetime.fromtimestamp(stamp, timezone.utc)
    except (OverflowError, ValueError, OSError):
        raise ValueError('Horário inválido.') from None
    return stamp


def _day_key(stamp):
    return datetime.fromtimestamp(stamp, LOCAL_TZ).date().isoformat()


def _required(value, field, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f'{field} inválido ou ausente.')
    return value.strip()


def _profile(conn, profile_id):
    from growth_profiles import get_profile
    row = get_profile(conn, profile_id)
    if not row:
        raise ValueError('Perfil não encontrado.')
    return dict(row)


def _binding(profile, channel_id):
    if not profile.get('buffer_channel_id') or str(profile['buffer_channel_id']) != channel_id:
        raise ValueError('O canal Buffer não corresponde ao perfil selecionado.')
    if profile.get('paused', True):
        raise ValueError('Ative o perfil para agendar publicações.')
    limit = profile.get('daily_limit')
    if type(limit) is not int or not 4 <= limit <= 6:
        raise ValueError('A cota diária do perfil deve ser de 4 a 6.')
    return limit


def _file_hash(path):
    try:
        path = Path(path).resolve(strict=True)
        if path.suffix.lower() != '.mp4':
            raise ValueError('A publicação exige um arquivo MP4 local.')
        digest = hashlib.sha256()
        with path.open('rb') as file:
            before = os.fstat(file.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size == 0:
                raise ValueError('Vídeo vazio ou inválido.')
            for block in iter(lambda: file.read(1024 * 1024), b''):
                digest.update(block)
            after = os.fstat(file.fileno())
        current = path.stat()
        def fingerprint(s):
            return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
        if fingerprint(before) != fingerprint(after) or fingerprint(after) != fingerprint(current):
            raise ValueError('O vídeo foi alterado durante a leitura.')
        return str(path), digest.hexdigest()
    except (OSError, RuntimeError, TypeError):
        raise ValueError('Vídeo local não disponível.') from None


def _public(row, *, include_token=False):
    item = dict(row)
    item['is_ai_generated'] = bool(item['is_ai_generated'])
    item['is_branded_content'] = bool(item['is_branded_content'])
    if not include_token:
        item.pop('reservation_token', None)
    return item


def _item(conn, item_id):
    if type(item_id) is not int or item_id <= 0:
        raise ValueError('Publicação inválida.')
    row = conn.execute(f'SELECT * FROM {TABLE} WHERE id=?', (item_id,)).fetchone()
    if not row:
        raise ValueError('Publicação não encontrada.')
    return row


def _planned_total(conn, channel, day):
    return conn.execute(f'''SELECT count(*) FROM {TABLE} WHERE channel_id=? AND day_key=?
      AND status NOT IN ('failed','cancelled')''', (channel, day)).fetchone()[0]


def _consumed_slots(conn, channel, day):
    # Ambiguous transmissions conservatively occupy a slot; a queued item does
    # not consume an external posting slot until reserved by exactly one sender.
    return conn.execute(f'''SELECT count(*) FROM {TABLE} WHERE channel_id=? AND day_key=?
      AND status IN ('processing','scheduled','needs_review')''', (channel, day)).fetchone()[0]


def _pending_total(conn, channel, now):
    return conn.execute(f'''SELECT count(*) FROM {TABLE} WHERE channel_id=? AND (
      status IN ('queued','processing','needs_review') OR (status='scheduled' AND scheduled_at>?))''',
      (channel, now)).fetchone()[0]


def _legacy_duplicate(conn, clip_id):
    if clip_id is None:
        return False
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publications'").fetchone():
        return False
    # Check in the same BEGIN IMMEDIATE as insertion so the legacy writer can
    # atomically check the new table in its own transaction as well.
    return bool(conn.execute(
        "SELECT 1 FROM publications WHERE clip_id=? AND network='tiktok' "
        "AND COALESCE(status,'') NOT IN ('cancelado','falhou') LIMIT 1", (clip_id,)
    ).fetchone())


def enqueue(db, *, profile_id, channel_id, video_path, source_id, rights, rights_evidence,
            caption, scheduled_at, approved, clip_id=None, is_ai_generated=False,
            is_branded_content=False, now=None):
    """Queue one manually approved publication. IDs and exact file hash are bound.

    The global SHA-256 uniqueness check deliberately also retains history of
    cancelled/failed items: a new enqueue is not a retry mechanism. The local
    quota cannot see publications made directly in Buffer or another app.
    """
    if approved is not True:
        raise ValueError('Confirme manualmente esta publicação antes de entrar na fila.')
    if not isinstance(rights, str) or rights not in RIGHTS:
        raise ValueError('Informe direitos de uso válidos para esta fonte.')
    source_id = _required(source_id, 'Fonte')
    rights_evidence = _required(rights_evidence, 'Evidência dos direitos', 4000)
    channel_id = _required(channel_id, 'Canal Buffer', 256)
    if any(ch.isspace() for ch in channel_id):
        raise ValueError('Canal Buffer inválido.')
    if not isinstance(caption, str) or len(caption) > 4000:
        raise ValueError('Legenda inválida.')
    if clip_id is not None and (type(clip_id) is not int or clip_id <= 0):
        raise ValueError('Identificador do corte inválido.')
    if type(is_ai_generated) is not bool or type(is_branded_content) is not bool:
        raise ValueError('As declarações de IA e conteúdo de marca devem ser booleanas.')
    now = _timestamp(now)
    if scheduled_at is None:
        raise ValueError('Escolha o horário futuro.')
    stamp = _timestamp(scheduled_at)
    if stamp <= now:
        raise ValueError('Escolha um horário futuro para esta publicação.')
    day = _day_key(stamp)
    path, sha = _file_hash(video_path)
    with _transaction(db) as conn:
        profile = _profile(conn, profile_id)
        limit = _binding(profile, channel_id)
        pid = profile['id']
        if _legacy_duplicate(conn, clip_id):
            raise ValueError('Este corte já está registrado na distribuição TikTok anterior.')
        if conn.execute(f'SELECT 1 FROM {TABLE} WHERE video_hash=?', (sha,)).fetchone():
            raise ValueError('Este mesmo arquivo de vídeo já foi cadastrado nesta fila.')
        if conn.execute(f'''SELECT 1 FROM {TABLE} WHERE
          (profile_id=? AND channel_id<>?) OR (channel_id=? AND profile_id<>?)''',
          (pid, channel_id, channel_id, pid)).fetchone():
            raise ValueError('Perfil ou canal incompatível com o histórico desta fila.')
        if _pending_total(conn, channel_id, now) >= MAX_PENDING:
            raise ValueError('O canal já tem dez agendamentos pendentes locais.')
        if _planned_total(conn, channel_id, day) >= limit:
            raise ValueError('A cota diária local para o canal já foi atingida.')
        cur = conn.execute(f'''INSERT INTO {TABLE}(
          profile_id,channel_id,clip_id,video_path,video_hash,source_id,rights,rights_evidence,
          caption,is_ai_generated,is_branded_content,scheduled_at,day_key,approved_at,status,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?)''',
          (pid,channel_id,clip_id,path,sha,source_id,rights,rights_evidence,caption,int(is_ai_generated),
           int(is_branded_content),stamp,day,now,now,now))
        return _public(_item(conn, cur.lastrowid))


def _review(conn, item_id, reason, now):
    conn.execute(f'''UPDATE {TABLE} SET status='needs_review',error=?,updated_at=?,
      reservation_token=NULL WHERE id=?''', (reason, now, item_id))


def _ready_profile(conn, row):
    try:
        profile = _profile(conn, row['profile_id'])
    except (KeyError, ValueError, LookupError):
        return None, 'Perfil não encontrado; revise manualmente.'
    if str(profile.get('buffer_channel_id') or '') != row['channel_id']:
        return None, 'O vínculo entre perfil e canal mudou; revise manualmente.'
    if profile.get('paused', True):
        return None, ''
    try:
        limit = _binding(profile, row['channel_id'])
    except ValueError:
        return None, 'Configuração do perfil inválida; revise manualmente.'
    return limit, ''


def reserve_next(db, profile_id=None, now=None):
    """Atomically reserve the earliest future queued publication, or return None.

    Caller should recheck using validate_reservation immediately before sending.
    The returned reservation_token is private and must never be exposed to HTTP UI.
    """
    now = _timestamp(now)
    with _transaction(db) as conn:
        params = ()
        where = ''
        if profile_id is not None:
            where, params = ' AND profile_id=?', (_profile(conn, profile_id)['id'],)
        rows = conn.execute(f'''SELECT * FROM {TABLE} WHERE status='queued'{where}
          ORDER BY scheduled_at,id''', params).fetchall()
        for row in rows:
            if row['scheduled_at'] <= now:
                _review(conn, row['id'], 'Horário aprovado passou; revise manualmente.', now)
                continue
            limit, reason = _ready_profile(conn, row)
            if reason:
                _review(conn, row['id'], reason, now)
                continue
            if limit is None:
                continue
            if _consumed_slots(conn, row['channel_id'], row['day_key']) >= limit:
                continue
            if _legacy_duplicate(conn, row['clip_id']):
                _review(conn, row['id'], 'Corte registrado na distribuição TikTok anterior.', now)
                continue
            try:
                path, sha = _file_hash(row['video_path'])
                if path != row['video_path'] or sha != row['video_hash']:
                    raise ValueError('Vídeo alterado.')
            except ValueError:
                _review(conn, row['id'], 'Vídeo indisponível ou alterado; revise manualmente.', now)
                continue
            token = secrets.token_urlsafe(32)
            conn.execute(f'''UPDATE {TABLE} SET status='processing',reservation_token=?,
              reserved_at=?,updated_at=? WHERE id=? AND status='queued' ''',
              (token, now, now, row['id']))
            return _public(_item(conn, row['id']), include_token=True)
    return None


def _reservation(conn, item_id, reservation_token):
    row = _item(conn, item_id)
    if row['status'] != 'processing' or not isinstance(reservation_token, str) or not secrets.compare_digest(
        row['reservation_token'] or '', reservation_token):
        raise ValueError('Reserva inválida, expirada ou já concluída.')
    return row


def validate_reservation(db, item_id, reservation_token, now=None):
    """Check binding, approval, video hash, non-paused profile and future schedule.

    Single-use authorization; call once immediately before external attempt.
    A second call is rejected to prevent a second dispatch. If anything changed, stop;
    the reservation is moved to needs_review and cannot be automatically retried.
    """
    now = _timestamp(now)
    reason = ''
    result = None
    with _transaction(db) as conn:
        row = _reservation(conn, item_id, reservation_token)
        if row['dispatch_started_at'] is not None:
            raise ValueError('Reserva já liberada para envio; não repita a ação.')
        limit, reason = _ready_profile(conn, row)
        if limit is None and not reason:
            reason = 'Perfil pausado antes do envio; revise manualmente.'
        if row['scheduled_at'] <= now:
            reason = 'Horário aprovado passou; revise manualmente.'
        if limit is not None and _consumed_slots(conn, row['channel_id'], row['day_key']) > limit:
            reason = 'A cota diária mudou; revise manualmente.'
        if not reason and _legacy_duplicate(conn, row['clip_id']):
            reason = 'Corte registrado na distribuição TikTok anterior.'
        if not reason:
            try:
                path, sha = _file_hash(row['video_path'])
                if path != row['video_path'] or sha != row['video_hash']:
                    raise ValueError('Vídeo alterado.')
            except ValueError:
                reason = 'Vídeo indisponível ou alterado; revise manualmente.'
        if reason:
            _review(conn, item_id, reason, now)
        else:
            conn.execute(f'UPDATE {TABLE} SET dispatch_started_at=?,updated_at=? WHERE id=?', (now,now,item_id))
            result = _public(_item(conn, item_id), include_token=True)
    if reason:
        raise ValueError(reason)
    return result


def record_result(db, item_id, reservation_token, *, status, remote_id='', error='', now=None):
    """Record one definite scheduling result or an uncertain one without retry.

    status='failed' is ONLY for a documented rejection proving no post was created.
    Timeouts, crashes, incomplete responses and any uncertainty -> needs_review.
    Do not provide arbitrary provider exception strings (they may contain secrets).
    """
    if status not in ('scheduled', 'failed', 'needs_review'):
        raise ValueError('Resultado de publicação inválido.')
    now = _timestamp(now)
    with _transaction(db) as conn:
        _reservation(conn, item_id, reservation_token)
        remote = None
        reason = ''
        if status in ('scheduled', 'needs_review'):
            # A known remote ID from an ambiguous response is useful for manual
            # reconciliation but is never proof of successful scheduling.
            if not isinstance(remote_id, str) or not remote_id.strip() or len(remote_id) > 255:
                if status == 'scheduled':
                    status = 'needs_review'
                    reason = 'Resposta sem identificador remoto; confirme no provedor.'
            else:
                remote = remote_id.strip()
                conflict = conn.execute(f'SELECT 1 FROM {TABLE} WHERE remote_id=? AND id<>?',
                                        (remote, item_id)).fetchone()
                if conflict:
                    status, remote = 'needs_review', None
                    reason = 'Identificador remoto já associado; confirme no provedor.'
        if status == 'failed':
            reason = 'O provedor recusou o pedido; nenhuma publicação confirmada.'
        if status == 'needs_review' and not reason:
            reason = 'Resultado incerto; verifique diretamente no provedor antes de agir.'
        # An arbitrary error from an HTTP SDK may contain an auth token or URL; do
        # not persist that value. Use only the safe explanatory reasons above.
        conn.execute(f'''UPDATE {TABLE} SET status=?,remote_id=?,error=?,
          reservation_token=NULL,updated_at=? WHERE id=?''', (status,remote,reason,now,item_id))
        return _public(_item(conn, item_id))


def recover_processing(db, now=None):
    """Startup-only recovery: unconfirmed submissions become needs_review forever.

    Never run while a sender is live. No external call or automatic retry occurs.
    """
    now = _timestamp(now)
    with _transaction(db) as conn:
        return conn.execute(f'''UPDATE {TABLE} SET status='needs_review',
          reservation_token=NULL,updated_at=?,error=? WHERE status='processing' ''',
          (now, 'Envio interrompido; confira o provedor antes de agir. Nenhum reenvio automático.')).rowcount


def cancel(db, item_id, now=None):
    """Cancel a still-local queued item. Remote scheduling is not cancelled here."""
    now = _timestamp(now)
    with _transaction(db) as conn:
        row = _item(conn, item_id)
        if row['status'] != 'queued':
            raise ValueError('Somente publicações ainda na fila podem ser canceladas aqui.')
        conn.execute(f'''UPDATE {TABLE} SET status='cancelled',updated_at=?,
          error='Cancelado antes do envio.' WHERE id=?''', (now,item_id))
        return _public(_item(conn, item_id))


def list_items(db, profile_id=None):
    """Local rows, newest approval first; tokens are omitted. UI may hide paths."""
    with _connection(db) as conn:
        if profile_id is None:
            rows = conn.execute(f'SELECT * FROM {TABLE} ORDER BY created_at DESC,id DESC')
        else:
            profile = _profile(conn, profile_id)
            rows = conn.execute(f'SELECT * FROM {TABLE} WHERE profile_id=? ORDER BY created_at DESC,id DESC',
                                (profile['id'],))
        return [_public(row) for row in rows]


def get_item(db, item_id):
    """Fetch one local item without the private reservation token."""
    with _connection(db) as conn:
        return _public(_item(conn, item_id))


def update_remote_status(db, item_id, status, now=None):
    """Persist a remote status label, without inferring local publication success.

    Caller queries the known remote_id; the status must be a short enum label,
    not a provider response or credential-bearing URL.
    """
    if not isinstance(status, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_ -]{0,63}', status.strip()):
        raise ValueError('Estado remoto inválido.')
    status = status.strip()
    now = _timestamp(now)
    with _transaction(db) as conn:
        row = _item(conn, item_id)
        if row['status'] not in ('scheduled', 'needs_review') or not row['remote_id']:
            raise ValueError('Publicação sem identificador remoto conhecido.')
        conn.execute(f'UPDATE {TABLE} SET remote_status=?,remote_checked_at=?,updated_at=? WHERE id=?',
                     (status,now,now,item_id))
        return _public(_item(conn, item_id))
