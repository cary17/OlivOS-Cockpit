"""日志检索定向回归；只操作隔离临时目录。"""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from OlivOSCockpit import config, fs, log_tools, protocol
from OlivOSCockpit.contracts import Context, ToolError, validate_arguments


@unittest.skipUnless(fs.supported(), 'secure file operations unavailable')
class LogSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cockpit-log-search-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.logs = self.root / 'logfile'
        self.logs.mkdir()
        self.ctx = Context(None, str(self.root), str(self.root / 'plugin' / 'data'))
        self.filename = 'OlivOS_logfile_2026-12-03.log'

    def write(self, content, filename=None):
        path = self.logs / (filename or self.filename)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def search(self, **values):
        return log_tools.cockpit_log_search(self.ctx, dict(
            operation='search', filename=self.filename, **values))

    def test_line_index_preserves_only_cr_and_lf_boundaries_and_count_limit(self):
        for sep in ('\n', '\r', '\r\n'):
            record = 'first\v\f\x1c\x1d\x1e\x85last'
            self.write(record + sep + 'second' + sep)
            matches = self.search(context_lines=0).data['matches']
            self.assertEqual([m['content'] for m in matches], [record + sep, 'second' + sep])
        self.write('\n' * 20000)
        self.assertEqual(len(self.search(limit=1).data['matches']), 1)
        self.write('\n' * 20000 + 'tail')
        with self.assertRaisesRegex(ToolError, 'line count'):
            self.search(limit=1)

    def test_listing_filters_paths_and_search_arguments(self):
        self.write('log')
        self.write('not a log', 'readme.txt')
        (self.logs / 'folder.log').mkdir()
        result = log_tools.cockpit_log_search(self.ctx, {'operation': 'list'})
        self.assertEqual([item['filename'] for item in result.data['files']], [self.filename])
        self.assertFalse(result.truncated)
        self.assertEqual(set(result.data['files'][0]), {'filename', 'size', 'mtime'})
        with self.assertRaises(ToolError):
            log_tools.cockpit_log_search(self.ctx, {'operation': 'list', 'query': 'x'})
        with patch.object(log_tools, 'MAX_ENTRIES', 1):
            self.assertTrue(log_tools.cockpit_log_search(self.ctx, {'operation': 'list'}).truncated)

    def test_filter_before_limit_and_multiline_context(self):
        self.write('[ERROR] Demo failed\nTraceback (most recent call last):\n'
                   '  File "main.py", line 1\nValueError: broken\n'
                   + '[INFO] Other ordinary\n' * 3000)
        result = self.search(query='Demo', level='error', namespace='Demo', limit=1)
        self.assertEqual(len(result.data['matches']), 1)
        match = result.data['matches'][0]
        self.assertEqual(match['line_number'], 1)
        self.assertEqual(match['start_line'], 1)
        self.assertEqual(match['end_line'], 3)
        self.assertIn('Traceback', match['content'])
        self.assertIn('File "main.py"', match['content'])
        self.assertTrue(result.data['more'])
        continuation = self.search(query='Demo', level='error', namespace='Demo', limit=1,
                                   cursor=result.data['next_cursor'])
        self.assertEqual(continuation.data['matches'], [])
        self.assertTrue(continuation.data['scan_complete'])

    def test_sequential_cursor_no_skipped_matches_in_context(self):
        self.write('prefix\nDemo one\nDemo two\nDemo three\nsuffix\n')
        args = {'query': 'Demo', 'limit': 1, 'context_lines': 2}
        result = self.search(**args)
        lines = []
        while True:
            lines.extend(match['line_number'] for match in result.data['matches'])
            cursor = result.data.get('next_cursor')
            if cursor is None:
                break
            self.assertLessEqual(len(cursor), 1024)
            result = self.search(**args, cursor=cursor)
        self.assertEqual(lines, [2, 3, 4])

    def test_source_limit_rejects_partial_context(self):
        self.write('x\n' * 20 + 'Demo later\n')
        with patch.object(log_tools, 'MAX_FILE', 17):
            with self.assertRaisesRegex(ToolError, 'complete file'):
                self.search(query='Demo', context_lines=0)

    def test_complete_source_is_cleaned_before_matching_and_context(self):
        self.write('-----BEGIN ' + 'PRIVATE KEY-----\nsecret-middle-line\n-----END '
                   + 'PRIVATE KEY-----\nDemo safe\n')
        result = self.search(query='secret-middle-line', context_lines=0)
        self.assertEqual(result.data['matches'], [])
        self.assertEqual(result.data['line_number_source'], 'redacted_view')
        result = self.search(query='Demo', context_lines=5)
        self.assertNotIn('secret-middle-line', str(result.data))

    def test_cursor_tampering_expiry_filter_and_file_change(self):
        path = self.write('Demo one\nDemo two\n')
        args = {'query': 'Demo', 'limit': 1}
        with patch.object(log_tools.time, 'time', return_value=1000):
            token = self.search(**args).data['next_cursor']
        with patch.object(log_tools.time, 'time', return_value=1001):
            tampered = ('A' if token[0] != 'A' else 'B') + token[1:]
            for cursor in (tampered, token + '=', ''):
                with self.subTest(cursor=cursor[:10]), self.assertRaises(ToolError):
                    self.search(**args, cursor=cursor)
            with self.assertRaises(ToolError):
                self.search(query='different', limit=1, cursor=token)
            self.write('Demo changed\nDemo two\n')
            with self.assertRaises(ToolError):
                self.search(**args, cursor=token)
        with patch.object(log_tools.time, 'time', return_value=1300):
            with self.assertRaises(ToolError):
                self.search(**args, cursor=token)
        self.assertTrue(path.exists())

    def test_cursor_bound_to_config_owner_and_generation(self):
        self.write('Demo one\nDemo two\n')
        snapshot = config.Snapshot(valid=True, enabled=True, api_key='owner-a', generation=1)
        manager = SimpleNamespace(snapshot=lambda: snapshot)
        self.ctx = replace(self.ctx, config=manager, request_generation=1)
        token = self.search(limit=1).data['next_cursor']
        snapshot = replace(snapshot, api_key='owner-b')
        with self.assertRaises(ToolError):
            self.search(limit=1, cursor=token)
        snapshot = replace(snapshot, api_key='owner-a', generation=2)
        self.ctx = replace(self.ctx, request_generation=2)
        with self.assertRaises(ToolError):
            self.search(limit=1, cursor=token)

    def test_final_redaction_applies_to_result(self):
        self.write('Demo token=secret-fixture-value\n')
        result = self.search(query='Demo')
        reply = protocol.encode_reply(
            protocol.result_body(1, protocol.tool_result(result, ''), False), False,
            known=('secret-fixture-value',))
        self.assertNotIn(b'secret-fixture-value', reply.body)
        payload = json.loads(reply.body)['result']
        self.assertIn('[REDACTED]', payload['structuredContent']['matches'][0]['content'])

    def test_binary_decoding_and_line_size_limit(self):
        self.write(b'Demo invalid \xff\n')
        result = self.search(query='Demo')
        self.assertIn('�', result.data['matches'][0]['content'])
        self.assertEqual(result.data['decoding'], 'utf-8-replace')
        self.write('x' * (64 * 1024 + 1) + '\n')
        with self.assertRaises(ToolError):
            self.search()

    def test_oversized_line_is_rejected_before_any_page_is_returned(self):
        # 100 matches fit the first page; the later long line must still fail the
        # first call instead of surfacing only on continuation.
        self.write('Demo\n' * 100 + 'x' * (64 * 1024 + 1) + '\nDemo tail\n')
        with self.assertRaisesRegex(ToolError, '64 KiB'):
            self.search(query='Demo', limit=100)

    def test_output_budget_has_continuation_without_empty_progress(self):
        self.write(('Demo ' + '☃' * 20000 + '\n') * 5)
        result = self.search(query='Demo', context_lines=0)
        self.assertTrue(result.data['more'])
        self.assertGreater(len(result.data['matches']), 0)
        self.assertLess(len(result.data['matches']), 5)
        self.assertLess(len(json.dumps(result.data, ensure_ascii=True)), 600 * 1024)

    def test_denied_path_and_lite_read_permission(self):
        self.write('Demo\n')
        snapshot = config.Snapshot(valid=True, enabled=True, denied_paths=('logfile/' + self.filename,))
        manager = SimpleNamespace(snapshot=lambda: snapshot)
        self.ctx = replace(self.ctx, config=manager)
        with self.assertRaises(ToolError):
            self.search()
        result = log_tools.cockpit_log_search(self.ctx, {'operation': 'list'})
        self.assertEqual(result.data['files'], [])
        snapshot = replace(snapshot, denied_paths=())
        self.ctx = replace(self.ctx, permission_mode='lite')
        self.assertTrue(self.search().is_error)
        snapshot = replace(snapshot, lite_real_account_read=True)
        self.assertFalse(self.search().is_error)

    def test_special_files_and_symlinks_are_not_read(self):
        target = self.write('outside', 'target.txt')
        link = self.logs / self.filename
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest('symlinks unavailable')
        with self.assertRaises(ToolError):
            self.search()
        self.assertEqual(log_tools.cockpit_log_search(self.ctx, {'operation': 'list'}).data['files'], [])
        link.unlink()
        if hasattr(os, 'mkfifo'):
            os.mkfifo(link)
            with self.assertRaises(ToolError):
                self.search()

    def test_schema_and_direct_input_validation(self):
        self.write('Demo\n')
        spec = log_tools.TOOLS[0]
        self.assertTrue(spec.read_only)
        self.assertEqual(spec.required_permission, 'real_account_read')
        for values in ({'filename': '../bad.log'}, {'filename': '/bad.log'},
                       {'filename': 'bad.txt'}, {'query': 'x' * 257},
                       {'limit': 0}, {'limit': True}, {'context_lines': 6}):
            with self.subTest(values=values), self.assertRaises(ToolError):
                args = dict(operation='search', filename=self.filename)
                args.update(values)
                log_tools.cockpit_log_search(self.ctx, args)
        for args in ({}, {'operation': 'invalid'}, {'operation': 'search', 'limit': 2001}):
            with self.subTest(args=args), self.assertRaises(ToolError):
                validate_arguments(spec, args)


if __name__ == '__main__':
    unittest.main()
