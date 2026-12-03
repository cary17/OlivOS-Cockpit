"""Cockpit 自身容量与回执后动作的有界诊断。"""

import asyncio
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import host, protocol, service
from OlivOSCockpit.contracts import Context, Outcome, ToolSpec, object_schema


class ServiceDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, tools, timeout=0.05):
        self.logs = []
        proc = SimpleNamespace(log=lambda level, text: self.logs.append(text))
        svc = service._Service(Context(proc, '/unused', '/unused/data'), 'test-token', tools, timeout)
        self.addCleanup(svc.close)
        return svc

    def request(self, name):
        return protocol.Request('tools/call', {'name': name, 'arguments': {}}, 1, False,
                                True, protocol.MODERN_VERSION)

    async def wait_for(self, predicate):
        for _ in range(500):
            if predicate():
                return
            await asyncio.sleep(0.002)
        self.fail('worker did not finish')

    async def test_timeout_remains_inflight_until_worker_really_finishes(self):
        release = threading.Event()
        self.addCleanup(release.set)
        def blocked(ctx, args):
            release.wait(2)
            return Outcome({'done': True})
        svc = self.make_service((ToolSpec('blocked', '', object_schema(), blocked),))
        await svc._call(self.request('blocked'), svc._policy(), ('Codex', '1.0'))
        metrics = svc.diagnostics()
        self.assertEqual(metrics['worker_inflight'], 1)
        self.assertEqual(metrics['abandoned_inflight'], 1)
        self.assertEqual(metrics['wait_abandoned_total'], 1)
        release.set()
        await self.wait_for(lambda: svc.diagnostics()['worker_inflight'] == 0)
        self.assertEqual(svc.diagnostics()['abandoned_inflight'], 0)

    async def test_status_reports_own_call_and_not_host_process_health(self):
        svc = self.make_service((ToolSpec('status', '', object_schema(), host._status),))
        reply, task = await svc._call(self.request('status'), svc._policy(), ('Codex', '1.0'))
        payload = json.loads(reply.body)['result']
        metrics = payload['structuredContent']['service']
        self.assertTrue(metrics['available'])
        self.assertEqual(metrics['worker_inflight'], 1)
        self.assertEqual(metrics['abandoned_inflight'], 0)
        task.release.set()

    async def test_operation_id_correlates_result_and_after_send_attempt(self):
        called = threading.Event()
        spec = ToolSpec('reload_test', '', object_schema(),
                        lambda ctx, args: Outcome({'scheduled': True}, after_send=called.set),
                        read_only=False)
        svc = self.make_service((spec,))
        reply, task = await svc._call(self.request(spec.name), svc._policy(), ('Codex', '1.0'))
        operation_id = json.loads(reply.body)['result']['_meta']['io.olivoscockpit/operationId']
        self.assertEqual(len(operation_id), 24)
        self.assertTrue(any('audit.tool_call:' in line and operation_id in line for line in self.logs))
        task.delivered = True
        task.release.set()
        await self.wait_for(called.is_set)
        await self.wait_for(lambda: svc.diagnostics()['worker_inflight'] == 0)
        self.assertTrue(any(operation_id in line and 'phase=after_send; outcome=attempted' in line
                            for line in self.logs))
        self.assertTrue(any(operation_id in line and 'phase=after_send; outcome=returned' in line
                            for line in self.logs))


if __name__ == '__main__':
    unittest.main()
