"""WebUI 活动观察与实际监听查询；不依赖 aiohttp。"""

import asyncio
import errno
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import activity as activity_module, protocol, service  # noqa: E402
from OlivOSCockpit.contracts import (  # noqa: E402
    MODE_FULL,
    Context,
    Outcome,
    ToolSpec,
    object_schema,
)


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, context, code, outcome='ok', tool=None):
        self.calls.append((code, outcome, tool))


def patched(recorder):
    return patch.object(service, 'activity', SimpleNamespace(client=recorder))


def context():
    return Context(None, '/unused', '/unused/data')


class AuditActivityTests(unittest.TestCase):
    def test_tool_emit_reports_static_name_and_original_outcome(self):
        recorder = Recorder()
        spec = ToolSpec('cockpit_echo', 'echo', object_schema(), lambda ctx, args: Outcome({}))
        req = protocol.Request('tools/call', {'name': 'cockpit_echo'}, 1, False, False)
        with patched(recorder):
            service._Audit(req, spec, 'client', '1.0').emit(context(), 'success')
            service._Audit(req, None, 'client', '1.0').emit(context(), 'invalid')
        self.assertEqual(recorder.calls, [
            ('tool', 'success', 'cockpit_echo'),
            ('tool', 'invalid', 'unknown'),
        ])

    def test_activity_history_uses_context_config(self):
        history = activity_module.Activity(MODE_FULL)
        ctx = Context(None, '/unused', '/unused/data',
                      config=SimpleNamespace(activity=history))
        service._note(ctx, 'listen')
        service._note(ctx, 'bind_error', 'error')
        self.assertEqual([row['event'] for row in history.snapshot()],
                         ['启动监听失败', '启动监听'])
        self.assertEqual([row['status'] for row in history.snapshot()], ['error', 'ok'])


class SessionActivityTests(unittest.TestCase):
    def test_invalidated_session_reports_code(self):
        recorder = Recorder()
        with patched(recorder):
            sessions = service._Sessions(context=context())
            sessions.create('2025-06-18', 'owner')
            sessions.clear('test')
            service._Sessions().clear('no-context')
        self.assertEqual(recorder.calls, [('legacy_invalidated', 'ok', None)])


class FakeHeaders:
    def __init__(self, values):
        self.values = values

    def getall(self, name, default=None):
        return self.values.get(name, default if default is not None else [])


class DispatchActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.service = service._Service(context(), 'token', (), 1)
        self.addCleanup(self.service.close)

    async def test_protocol_operations_and_sessions_are_recorded(self):
        recorder = Recorder()
        with patched(recorder):
            await self.service._dispatch(
                protocol.Request('ping', {}, 1, False, False), self.service._policy())
            await self.service._dispatch(
                protocol.Request('tools/list', {}, 2, False, False), self.service._policy())
            await self.service._dispatch(
                protocol.Request('server/discover', {}, 3, False, True,
                                 version=protocol.MODERN_VERSION), self.service._policy())
            initialized = protocol.Request('initialize', {}, 4, False, False,
                                           version='2025-06-18')
            await self.service._dispatch(initialized, self.service._policy())
            self.service._observe_client(initialized, ('client', '1.0'))
            modern = protocol.Request('tools/list', {}, 5, False, True,
                                      version=protocol.MODERN_VERSION)
            self.service._observe_client(modern, ('client', '1.0'))
            session = self.service.sessions.create('2025-06-18',
                                                   self.service._policy().session)
            request = SimpleNamespace(headers=FakeHeaders({'Mcp-Session-Id': [session]}))
            reply = self.service._delete_session(request, self.service._policy())
        self.assertEqual(reply.status, 204)
        self.assertEqual(recorder.calls, [
            ('ping', 'ok', None), ('list', 'ok', None), ('discover', 'ok', None),
            ('legacy_open', 'ok', None), ('modern', 'ok', None), ('legacy_closed', 'ok', None),
        ])

    async def test_modern_activity_is_not_reported_twice_within_window(self):
        recorder = Recorder()
        modern = protocol.Request('tools/list', {}, 1, False, True,
                                  version=protocol.MODERN_VERSION)
        with patched(recorder):
            self.service._observe_client(modern, ('client', '1.0'))
            self.service._observe_client(modern, ('client', '1.0'))
        self.assertEqual(recorder.calls, [('modern', 'ok', None)])


class FakeSite:
    def __init__(self, port, start_error=None):
        self.port = port
        self.start_error = start_error
        self.started = False

    async def start(self):
        if self.start_error is not None:
            raise self.start_error
        self.started = True

    async def stop(self):
        self.started = False


class ListenerActivityTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_bind_and_stop_are_recorded(self):
        recorder = Recorder()
        svc = service._Service(context(), None, (), 1)
        self.addCleanup(svc.close)
        svc.runner = SimpleNamespace(addresses=[('127.0.0.1', 8767)])
        fake_web = SimpleNamespace(TCPSite=lambda runner, host, port: FakeSite(port))
        with patched(recorder), patch.object(service, 'web', fake_web):
            await svc._start_site(None, None, '127.0.0.1', 8767)
            self.assertEqual(svc.bound, ('127.0.0.1', 8767))
            await svc._stop_site()
        self.assertIsNone(svc.bound)
        self.assertEqual(recorder.calls, [('listen', 'ok', None), ('stopped', 'ok', None)])

    async def test_bind_failure_is_recorded(self):
        recorder = Recorder()
        svc = service._Service(context(), None, (), 1)
        self.addCleanup(svc.close)
        svc.runner = SimpleNamespace(addresses=[])
        error = OSError(errno.EADDRNOTAVAIL, 'unavailable')
        fake_web = SimpleNamespace(TCPSite=lambda runner, host, port: FakeSite(port, error))
        with patched(recorder), patch.object(service, 'web', fake_web):
            await svc._start_site(None, None, '127.0.0.1', 8767)
        self.assertIsNone(svc.bound)
        self.assertEqual(recorder.calls, [('bind_error', 'error', None)])

    async def test_fallback_uses_the_port_that_actually_bound(self):
        recorder = Recorder()
        svc = service._Service(context(), None, (), 1)
        self.addCleanup(svc.close)
        started = []

        class FallbackSite(FakeSite):
            async def start(self):
                if self.port == 8767:
                    raise OSError(errno.EADDRINUSE, 'in use')
                started.append(self.port)

        class Runner:
            @property
            def addresses(self):
                return [('127.0.0.1', started[-1])] if started else []

        svc.runner = Runner()
        fake_web = SimpleNamespace(TCPSite=lambda runner, host, port: FallbackSite(port))

        async def confirm(manager, snapshot, port):
            return True

        svc._confirm_fallback = confirm
        with patched(recorder), patch.object(service, 'web', fake_web):
            await svc._start_site(None, None, '127.0.0.1', 8767)
        self.assertEqual(svc.bound, ('127.0.0.1', 8768))
        self.assertEqual(recorder.calls, [('fallback', 'ok', None)])


class WebuiBoundTests(unittest.TestCase):
    def test_reports_only_live_bound_endpoint_of_current_owner(self):
        manager = SimpleNamespace()
        other = SimpleNamespace()
        live = SimpleNamespace(manager=manager, bound=('127.0.0.1', 8767), site=object(),
                               _serving=True, _closed=False)
        with patch.object(service, '_ACTIVE', live):
            self.assertEqual(service.webui_bound(manager), ('127.0.0.1', 8767))
            self.assertIsNone(service.webui_bound(other))
            live._serving = False
            self.assertIsNone(service.webui_bound(manager))
            live._serving = True
            live.bound = None
            self.assertIsNone(service.webui_bound(manager))


class AfterSendActivityTests(unittest.IsolatedAsyncioTestCase):
    async def submit(self, after_send, delivered=True):
        recorder = Recorder()
        spec = ToolSpec('cockpit_echo', 'echo', object_schema(),
                        lambda ctx, args: Outcome({}, after_send=after_send))
        task = service._Task(spec, {}, asyncio.get_running_loop(),
                             asyncio.get_running_loop().create_future(),
                             delivered=delivered)
        task.release.set()
        with patched(recorder):
            pool = service._Pool(context())
            try:
                self.assertTrue(pool.submit(task))
                await asyncio.wait_for(asyncio.shield(task.future), 2)
                for _ in range(400):
                    if recorder.calls:
                        break
                    await asyncio.sleep(0.005)
            finally:
                pool.close()
        return recorder.calls

    async def test_after_send_result_is_recorded(self):
        self.assertEqual(await self.submit(lambda: None), [('after_send', 'ok', None)])
        self.assertEqual(await self.submit(lambda: None, delivered=False),
                         [('after_send', 'skipped', None)])


if __name__ == '__main__':
    unittest.main()
