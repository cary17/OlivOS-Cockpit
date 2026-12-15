"""WebUI 版本活动的固定摘要与结果集合。"""

import unittest

from OlivOSCockpit import activity
from OlivOSCockpit.contracts import MODE_FULL, MODE_LITE


class VersionActivityTests(unittest.TestCase):
    STATUSES = ('ok', 'saved', 'denied', 'error', 'uncertain')
    OPS = {
        'versions': '查询可用版本',
        'upgrade': '请求升级 Cockpit',
        'rollback': '请求回退 Cockpit',
        'switch': '请求同版跨档',
        'upgrade_switch': '请求升级并跨档',
        'rollback_switch': '请求回退并跨档',
        'restart': '请求重启插件加载器',
    }

    def test_version_operations_record_fixed_category_and_summary(self):
        for mode in (MODE_FULL, MODE_LITE):
            history = activity.Activity(mode)
            for operation, event in self.OPS.items():
                for status in self.STATUSES:
                    history.web(operation, status)
            rows = history.snapshot()
            self.assertEqual(len(rows), len(self.OPS) * len(self.STATUSES))
            expected = {(event, status) for event in self.OPS.values() for status in self.STATUSES}
            self.assertEqual({(row['event'], row['status']) for row in rows}, expected)
            for row in rows:
                self.assertEqual((row['source'], row['cat']), ('web', 'version'))
                self.assertIsInstance(row['time'], int)
                self.assertIsInstance(row['id'], int)

    def test_unknown_operation_or_result_is_not_recorded(self):
        history = activity.Activity(MODE_FULL)
        history.web('versions', 'applied')
        history.web('versions', 'warn')
        history.web('version', 'ok')
        history.web('restart', 'done')
        history.web(None, 'ok')
        history.web('upgrade', None)
        self.assertEqual(history.snapshot(), [])

    def test_existing_web_operations_unchanged(self):
        history = activity.Activity(MODE_FULL)
        history.web('reset', 'ok')
        history.web('update', 'denied')
        history.web('refresh', 'error')
        rows = history.snapshot()
        self.assertEqual([(row['cat'], row['event'], row['status']) for row in rows], [
            ('service', '刷新运行状态', 'error'),
            ('config', '提交设置变更', 'denied'),
            ('key', '重置访问密钥', 'ok'),
        ])
        self.assertTrue(all(row['source'] == 'web' for row in rows))

    def test_history_stays_bounded(self):
        history = activity.Activity(MODE_FULL)
        for index in range(300):
            history.web('upgrade', 'ok' if index % 2 else 'saved')
        self.assertEqual(len(history.snapshot()), 256)


if __name__ == '__main__':
    unittest.main()
