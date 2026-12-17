import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.mairon_send_trace import record

TURN = '10000000-0000-4000-8000-000000000001'


class SendTraceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / 'trace'

    def read(self, name='send-trace.jsonl'):
        return [json.loads(line) for line in (self.dest / name).read_text().splitlines()]

    def test_records_user_readable_ordered_hops_without_context(self):
        for phase in ('app_enqueue', 'proxy_forward', 'relay_entry', 'outbox_durable',
                      'messages_dispatch', 'messages_accepted', 'reply_received'):
            self.assertTrue(record(self.dest, phase, TURN))
        rows = self.read()
        self.assertEqual(len(rows), 7)
        self.assertEqual([r['at'] for r in rows], sorted(r['at'] for r in rows))
        self.assertTrue(all(r['turn_id'] == TURN and set(r) == {'at', 'turn_id', 'phase'} for r in rows))
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.dest / 'send-trace.jsonl').stat().st_mode & 0o777, 0o600)

    def test_rejects_unexpected_strings_without_creating_files(self):
        self.assertFalse(record(self.dest, 'raw content', TURN))
        self.assertFalse(record(self.dest, 'relay_entry', 'arbitrary user input'))
        self.assertFalse(record(self.dest, 'relay_entry', TURN, ts_ns=-2))
        self.assertFalse(self.dest.exists())

    def test_bounded_rotation_keeps_at_most_two_snapshots(self):
        with patch('scripts.mairon_send_trace.MAX_BYTES', 140):
            for phase in ('proxy_forward', 'relay_entry', 'messages_dispatch', 'reply_received'):
                self.assertTrue(record(self.dest, phase, TURN))
        self.assertEqual(self.read()[0]['phase'], 'reply_received')
        self.assertEqual(self.read('send-trace.previous.jsonl')[0]['phase'], 'messages_dispatch')
        self.assertEqual(len(list(self.dest.glob('*.jsonl'))), 2)

    def test_no_symlink_or_shared_file_escape(self):
        self.dest.mkdir(mode=0o700)
        elsewhere = Path(self.tmp.name) / 'unrelated'
        elsewhere.write_text('unchanged')
        (self.dest / 'send-trace.jsonl').symlink_to(elsewhere)
        self.assertFalse(record(self.dest, 'relay_entry', TURN))
        self.assertEqual(elsewhere.read_text(), 'unchanged')
        (self.dest / 'send-trace.jsonl').unlink()
        (self.dest / 'send-trace.jsonl').write_text('other')
        os.chmod(self.dest / 'send-trace.jsonl', 0o644)
        self.assertFalse(record(self.dest, 'relay_entry', TURN))
        self.assertEqual((self.dest / 'send-trace.jsonl').read_text(), 'other')


if __name__ == '__main__':
    unittest.main()
