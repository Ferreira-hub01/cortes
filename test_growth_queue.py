"""Offline publication-queue tests. No Buffer calls; video bytes are synthetic."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier

import growth_profiles as profiles
import growth_queue as queue

NOW = int(datetime(2026, 12, 21, 12, tzinfo=timezone.utc).timestamp())
FUTURE = int(datetime(2026, 12, 22, 12, tzinfo=timezone.utc).timestamp())


class GrowthQueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / 'test.sqlite'
        profiles.init(self.db)
        queue.init(self.db)
        queue.init(self.db)
        self.p1 = profiles.update_profile(self.db, 'masculino', buffer_channel_id='chan-A', paused=False)
        self.p2 = profiles.update_profile(self.db, 'feminino', buffer_channel_id='chan-B', paused=False)
        self.index = 0

    def file(self, data=None):
        self.index += 1
        p = self.root / f'{self.index}.mp4'
        p.write_bytes(data if data is not None else f'video-{self.index}'.encode())
        return p

    def enqueue(self, **kw):
        payload = dict(
            profile_id=self.p1['id'], channel_id='chan-A', video_path=self.file(),
            source_id='https://example.invalid/owned-video', rights='owned',
            rights_evidence='Author confirmation saved locally', caption='Caption',
            scheduled_at=FUTURE, approved=True, clip_id=1, now=NOW
        )
        payload.update(kw)
        return queue.enqueue(self.db, **payload)

    def reserve(self, **kw):
        return queue.reserve_next(self.db, now=NOW, **kw)

    def result(self, row, **kw):
        return queue.record_result(self.db, row['id'], row['reservation_token'], now=NOW, **kw)

    def test_explicit_approval_rights_binding_and_flags(self):
        for kw in [
            dict(approved=False), dict(approved=1), dict(rights='unknown'), dict(rights=[]),
            dict(rights_evidence=' '), dict(source_id=''), dict(channel_id='chan-B'),
            dict(profile_id=self.p2['id']), dict(profile_id='unknown'),
            dict(scheduled_at=NOW), dict(scheduled_at=None), dict(scheduled_at=NOW-1),
            dict(scheduled_at=float('nan')), dict(clip_id=True), dict(is_ai_generated='false'),
            dict(is_branded_content=1), dict(video_path=self.root/'missing.mp4')
        ]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.enqueue(**kw)
        profiles.update_profile(self.db, self.p1['id'], paused=True)
        with self.assertRaises(ValueError):
            self.enqueue()
        self.assertEqual(queue.list_items(self.db), [])
        profiles.update_profile(self.db, self.p1['id'], paused=False)
        item = self.enqueue(is_ai_generated=True, is_branded_content=True)
        self.assertTrue(item['is_ai_generated'])
        self.assertTrue(item['is_branded_content'])
        self.assertEqual(item['profile_id'], self.p1['id'])
        self.assertEqual(item['clip_id'], 1)
        self.assertEqual(item['status'], 'queued')
        self.assertNotIn('reservation_token', item)

    def test_global_exact_file_duplicate_blocks_different_path_profile_and_terminal(self):
        a = self.file(b'exact same file')
        b = self.file(b'exact same file')
        item = self.enqueue(video_path=a)
        queue.cancel(self.db, item['id'], now=NOW)
        with self.assertRaisesRegex(ValueError, 'mesmo arquivo'):
            self.enqueue(profile_id=self.p2['id'], channel_id='chan-B', video_path=b)

    def test_local_day_quota_and_pending_cap(self):
        # Local midnight is UTC+3: these two UTC dates are the same local date.
        same_day1 = int(datetime(2026,12,22,23,55,tzinfo=timezone.utc).timestamp())
        same_day2 = int(datetime(2026,12,23,2,55,tzinfo=timezone.utc).timestamp())
        for i in range(4):
            self.enqueue(scheduled_at=same_day1+i)
        with self.assertRaisesRegex(ValueError, 'cota diária'):
            self.enqueue(scheduled_at=same_day2)
        profiles.update_profile(self.db, self.p1['id'], daily_limit=6)
        self.enqueue(scheduled_at=same_day2)
        self.enqueue(scheduled_at=same_day2+1)
        for day in range(1,5):
            self.enqueue(scheduled_at=same_day2+day*86400)
        self.assertEqual(len(queue.list_items(self.db)), 10)
        with self.assertRaisesRegex(ValueError, 'dez agendamentos'):
            self.enqueue(scheduled_at=same_day2+6*86400)
        # Independent channel has its own quotas.
        self.enqueue(profile_id=self.p2['id'], channel_id='chan-B')

    def test_reservation_tokens_and_remote_status(self):
        item = self.enqueue()
        row = self.reserve()
        self.assertEqual(row['id'], item['id'])
        self.assertEqual(row['status'], 'processing')
        self.assertIsNotNone(row['reservation_token'])
        self.assertIsNone(self.reserve())
        with self.assertRaises(ValueError):
            queue.record_result(self.db, row['id'], 'fake', status='failed')
        handoff = queue.validate_reservation(self.db, row['id'], row['reservation_token'], now=NOW)
        self.assertEqual(handoff['status'], 'processing')
        with self.assertRaises(ValueError):
            queue.validate_reservation(self.db, row['id'], row['reservation_token'], now=NOW)
        result = self.result(row, status='scheduled', remote_id='fake-buffer-1')
        self.assertEqual(result['status'], 'scheduled')
        self.assertNotIn('reservation_token', result)
        with self.assertRaises(ValueError):
            self.result(row, status='scheduled', remote_id='fake-buffer-2')
        observed = queue.update_remote_status(self.db, item['id'], 'published', now=NOW)
        self.assertEqual(observed['remote_status'], 'published')
        self.assertEqual(observed['status'], 'scheduled')  # no inferred local publication
        self.assertEqual(observed['remote_checked_at'], NOW)
        self.assertNotIn('reservation_token', queue.get_item(self.db, item['id']))

    def test_unknown_result_never_retried_even_after_restart(self):
        item = self.enqueue()
        row = self.reserve()
        self.result(row, status='needs_review', error='Authorization: PRIVATE_TOKEN')
        queue.init(self.db)
        self.assertEqual(queue.recover_processing(self.db, now=NOW), 0)
        self.assertIsNone(self.reserve())
        self.assertEqual(queue.get_item(self.db, item['id'])['status'], 'needs_review')
        with sqlite3.connect(self.db) as c:
            self.assertNotIn('PRIVATE_TOKEN', ''.join(c.iterdump()))

    def test_crash_recovery_never_requeues(self):
        first = self.enqueue()
        second = self.enqueue()
        row = self.reserve()
        self.assertEqual(first['id'], row['id'])
        self.assertEqual(queue.recover_processing(self.db, now=NOW), 1)
        self.assertEqual(queue.get_item(self.db, first['id'])['status'], 'needs_review')
        with self.assertRaises(ValueError):
            self.result(row, status='scheduled', remote_id='maybe-committed')
        self.assertEqual(self.reserve()['id'], second['id'])

    def test_missing_or_duplicate_remote_id_is_ambiguous(self):
        one, two, three = (self.enqueue() for _ in range(3))
        row = self.reserve()
        missing = self.result(row, status='scheduled')
        self.assertEqual(missing['status'], 'needs_review')
        row = self.reserve()
        self.result(row, status='scheduled', remote_id='existing')
        row = self.reserve()
        conflicting = self.result(row, status='scheduled', remote_id='existing')
        self.assertEqual(conflicting['status'], 'needs_review')
        self.assertIsNone(self.reserve())

    def test_ambiguous_response_preserves_known_remote_id(self):
        one = self.enqueue()
        row = self.reserve()
        uncertain = self.result(row, status='needs_review', remote_id='known-remote-id')
        self.assertEqual(uncertain['remote_id'], 'known-remote-id')
        self.assertEqual(uncertain['status'], 'needs_review')
        checked = queue.update_remote_status(self.db, one['id'], 'published', now=NOW)
        self.assertEqual(checked['remote_status'], 'published')
        self.assertEqual(checked['status'], 'needs_review')
        self.enqueue()
        row = self.reserve()
        conflict = self.result(row, status='needs_review', remote_id='known-remote-id')
        self.assertIsNone(conflict['remote_id'])
        self.assertEqual(conflict['status'], 'needs_review')
        self.assertIsNone(self.reserve())

    def test_pause_change_hash_and_overdue_block_dispatch(self):
        p = self.file()
        item = self.enqueue(video_path=p)
        profiles.update_profile(self.db, self.p1['id'], paused=True)
        self.assertIsNone(self.reserve())
        self.assertEqual(queue.get_item(self.db, item['id'])['status'], 'queued')
        profiles.update_profile(self.db, self.p1['id'], paused=False)
        p.write_bytes(b'changed')
        self.assertIsNone(self.reserve())
        self.assertEqual(queue.get_item(self.db, item['id'])['status'], 'needs_review')
        item = self.enqueue(scheduled_at=NOW+100)
        self.assertIsNone(queue.reserve_next(self.db, now=NOW+101))
        self.assertEqual(queue.get_item(self.db, item['id'])['status'], 'needs_review')
        item = self.enqueue()
        row = self.reserve()
        profiles.update_profile(self.db, self.p1['id'], paused=True)
        with self.assertRaises(ValueError):
            queue.validate_reservation(self.db, row['id'], row['reservation_token'], now=NOW)
        self.assertEqual(queue.get_item(self.db, item['id'])['status'], 'needs_review')

    def test_legacy_tiktok_distribution_is_checked_inside_queue_transactions(self):
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE publications(clip_id INTEGER,network TEXT,status TEXT)')
            c.execute("INSERT INTO publications VALUES(7,'tiktok','nativo')")
            c.execute("INSERT INTO publications VALUES(8,'tiktok','cancelado')")
            c.execute("INSERT INTO publications VALUES(9,'youtube','publicado')")
        with self.assertRaisesRegex(ValueError, 'distribuição TikTok anterior'):
            self.enqueue(clip_id=7)
        one = self.enqueue(clip_id=8)
        two = self.enqueue(clip_id=9)
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO publications VALUES(8,'tiktok','nativo')")
        row = self.reserve()
        self.assertEqual(row['id'], two['id'])
        self.assertEqual(queue.get_item(self.db, one['id'])['status'], 'needs_review')
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO publications VALUES(9,'tiktok','nativo')")
        with self.assertRaises(ValueError):
            queue.validate_reservation(self.db, row['id'], row['reservation_token'], now=NOW)
        self.assertEqual(queue.get_item(self.db, two['id'])['status'], 'needs_review')

    def test_approval_immutable_and_rebind_prohibited(self):
        item = self.enqueue(caption='Exact approved caption')
        with self.assertRaises(ValueError):
            profiles.update_profile(self.db, self.p1['id'], buffer_channel_id='changed')
        with sqlite3.connect(self.db) as c, self.assertRaises(sqlite3.IntegrityError):
            c.execute(f"UPDATE {queue.TABLE} SET caption='Changed caption' WHERE id=?", (item['id'],))
        self.assertEqual(queue.get_item(self.db, item['id'])['caption'], 'Exact approved caption')

    def test_lowered_quota_respected_after_enqueue(self):
        profiles.update_profile(self.db, self.p1['id'], daily_limit=6)
        for _ in range(6):
            self.enqueue()
        profiles.update_profile(self.db, self.p1['id'], daily_limit=4)
        for i in range(4):
            row = self.reserve()
            self.result(row, status='scheduled', remote_id=f'remote-{i}')
        self.assertIsNone(self.reserve())
        self.assertEqual(sum(row['status']=='queued' for row in queue.list_items(self.db)), 2)

    def test_cancel_only_queued_and_definitive_failure_not_auto_retried(self):
        item = self.enqueue()
        row = self.reserve()
        with self.assertRaises(ValueError):
            queue.cancel(self.db, row['id'], now=NOW)
        failed = self.result(row, status='failed', error='secret')
        self.assertEqual(failed['status'], 'failed')
        self.assertIsNone(self.reserve())
        item = self.enqueue()
        cancelled = queue.cancel(self.db, item['id'], now=NOW)
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertIsNone(self.reserve())

    def test_concurrent_reservation_is_single(self):
        item = self.enqueue()
        barrier = Barrier(2)
        def reserve():
            barrier.wait(timeout=10)
            return self.reserve()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b = [f.result(timeout=15) for f in (pool.submit(reserve),pool.submit(reserve))]
        results = [r for r in (a,b) if r is not None]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['id'], item['id'])


if __name__ == '__main__':
    unittest.main()
