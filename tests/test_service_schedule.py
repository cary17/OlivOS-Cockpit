"""原生调度只读工具的两时代、档位与统一脱敏边界。"""

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_service as http
from OlivOSCockpit import config, registry, service
from OlivOSCockpit.contracts import CALL_TIMEOUT, Context


@unittest.skipUnless(http.web is not None, 'aiohttp unavailable')
class ScheduleServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_profiles_and_eras_share_permissions_and_redacted_results(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            'OlivOSCockpit._schedule_lite_test', root / 'profiles/lite_registry.py')
        lite = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lite)
        for mode, tools in (('full', registry.TOOLS), ('lite', lite.TOOLS)):
            with self.subTest(mode=mode):
                policy = config.Snapshot(api_key=http.TOKEN, valid=True, enabled=True, generation=1,
                                         redact_fields=('task_id',))
                manager = SimpleNamespace(snapshot=lambda: policy)
                task = ('Demo', 'sensitive_task')
                scheduler = SimpleNamespace(_tasks={task: object()}, _running={task: object()},
                                            generation='a' * 32, epoch=2, _accepting=True)
                scheduler.running_tasks = lambda: [task]
                proc = SimpleNamespace(_schedule=scheduler, Proc_data={'bot_info_dict': {}},
                                       Proc_config={'ready_for_restart': False},
                                       _schedule_lifecycle=({'operation': 'restart', 'name': 'private_loader'}, 2.0),
                                       log=lambda *args: None)
                ctx = Context(proc, '/unused', '/unused/data', config=manager, permission_mode=mode)
                svc = service._Service(ctx, None, tools, CALL_TIMEOUT, manager)
                self.addCleanup(svc.close)
                app = http.web.Application()
                app.router.add_route('*', '/mcp', svc.handle)
                async with http.TestClient(http.TestServer(app)) as client:
                    async def post(request):
                        body, headers = request
                        async with client.post('/mcp', data=json.dumps(body), headers=headers) as response:
                            self.assertEqual(response.status, 200)
                            return dict(response.headers), (await response.json())['result']

                    headers, _ = await post(http.legacy('initialize', http.INIT_PARAMS))
                    session = headers['Mcp-Session-Id']
                    lists = (http.modern('tools/list'), http.legacy('tools/list', session=session))
                    for request in lists:
                        _, result = await post(request)
                        published = next(tool for tool in result['tools']
                                         if tool['name'] == 'cockpit_plugin_schedule')
                        self.assertTrue(published['annotations']['readOnlyHint'])
                        self.assertEqual(published['inputSchema']['required'], [])
                        self.assertEqual(published['inputSchema']['properties']['namespace'],
                                         {'type': 'string', 'minLength': 1, 'maxLength': 128})
                    requests = (
                        http.modern('tools/call', {'arguments': {'namespace': 'Demo'}},
                                    tool='cockpit_plugin_schedule'),
                        http.legacy('tools/call', {'name': 'cockpit_plugin_schedule',
                                                  'arguments': {'namespace': 'Demo'}}, session=session),
                    )
                    for allow_read in (False, True):
                        policy = replace(policy, lite_real_account_read=allow_read)
                        for request in requests:
                            _, result = await post(request)
                            denied = mode == 'lite' and not allow_read
                            self.assertEqual(result['isError'], denied, result)
                            if not denied:
                                data = result['structuredContent']
                                self.assertEqual(data['generation'], 'a' * 32)
                                self.assertEqual(data['lifecycle'], {'state': 'draining', 'operation': 'restart'})
                                self.assertNotIn('private_loader', json.dumps(result))
                                self.assertEqual(data['tasks'], [{'namespace': 'Demo', 'task_id': '[REDACTED]'}])
                                self.assertNotIn('sensitive_task', json.dumps(result))
                                self.assertEqual(json.loads(result['content'][0]['text']), data)
                    del proc._schedule
                    for request in requests:
                        _, result = await post(request)
                        self.assertTrue(result['isError'])
                        self.assertNotIn('sensitive_task', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
