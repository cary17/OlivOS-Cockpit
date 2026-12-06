"""QQ Markdown 图片上传/删除工具的定点测试；纯假件宿主，不导入 OlivOS、Pillow 或网络。

qqguild_support.make 的假件不包含 upload/delete 原生名；本文件在测试内为
sdk.qqGuildv2SDK.event_action 挂上同形记录函数，不改共享 fixture。
qqguild_media._image_info 由共享模块提供，这里按契约替换为可控行为，
分别验证通过/拒绝路径，不重复实现图像头解析。
"""

import base64
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import qqguild_media_write
from OlivOSCockpit.contracts import MAX_MEDIA_BYTES, ToolError
from qqguild_support import Result, make


def b64(data):
    return base64.b64encode(data).decode('ascii')


class FakeMedia:
    """_image_info 的可控替身：记录调用并按配置通过或拒绝。"""

    def __init__(self):
        self.calls = []
        self.error = None
        self.info = {'mime_type': 'image/png', 'width': 3, 'height': 2}

    def __call__(self, raw):
        self.calls.append(raw)
        if self.error is not None:
            raise ToolError(self.error)
        return dict(self.info)


class MediaWriteTests(unittest.TestCase):
    def setUp(self):
        self.ctx, self.bot, self.sdk, self.manager = make()
        self.event_action = self.sdk.qqGuildv2SDK.event_action
        # 共享 fixture 的默认回执缺 image_id/url；上传的完整成功回执由各用例显式给出。
        self.sdk.native_result = self.ok_upload_result()

        def native(name):
            def call(event, *values, **kwargs):
                self.sdk.native_calls.append((name, event, values, kwargs))
                if self.sdk.native_error is not None:
                    raise self.sdk.native_error
                if self.sdk.on_native is not None:
                    self.sdk.on_native(event)
                return self.sdk.native_result
            return call

        self.event_action.upload_markdown_image = native('upload_markdown_image')
        self.event_action.delete_markdown_image = native('delete_markdown_image')
        self.media = FakeMedia()
        self.original_info = qqguild_media_write._image_info
        qqguild_media_write._image_info = self.media
        self.addCleanup(setattr, qqguild_media_write, '_image_info', self.original_info)
        self.base = {'bot_hash': self.bot.hash}

    def upload(self, **fields):
        return qqguild_media_write.cockpit_qqguild_markdown_image_upload(
            self.ctx, {**self.base, **fields})

    def delete(self, **fields):
        return qqguild_media_write.cockpit_qqguild_markdown_image_delete(
            self.ctx, {**self.base, **fields})

    def ok_upload_result(self, **extra):
        """完整成功回执；extra 覆盖单字段以构造不完整 receipt。"""
        data = {'image_id': 'image-1', 'url': 'https://example.com/img', 'width': 3,
                'height': 2, 'http_status': 200, 'error_code': None, 'error': None}
        data.update(extra)
        return Result(active=True, data=data)

    # ---------- 上传：输入校验 ----------

    def test_upload_decodes_and_forwards_canonical_base64_resource(self):
        raw = b'\x89PNG-first-bytes'
        result = self.upload(data=b64(raw))
        self.assertFalse(result.is_error)
        name, event, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'upload_markdown_image')
        self.assertEqual(kwargs, {})
        self.assertEqual(values, ('base64://' + b64(raw),))
        self.assertIs(event.bot_info, self.bot)
        self.assertEqual(self.media.calls, [raw])

    def test_real_image_guard_accepts_512_kib_and_rejects_oversized_canvas(self):
        from test_qqguild_media import PNG
        qqguild_media_write._image_info = self.original_info
        raw = PNG + b'\x00' * (MAX_MEDIA_BYTES - len(PNG))
        self.sdk.native_result = self.ok_upload_result(width=1, height=1)
        result = self.upload(data=b64(raw))
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['size'], MAX_MEDIA_BYTES)
        self.sdk.native_calls.clear()
        huge = PNG[:16] + (4097).to_bytes(4, 'big') + PNG[20:]
        with self.assertRaises(ToolError):
            self.upload(data=b64(huge))
        self.assertEqual(self.sdk.native_calls, [])

    def test_upload_rejects_url_data_uri_and_path_inputs(self):
        for data in ('https://example.com/img.png', 'http://example.com/i',
                     'file:///tmp/a.png', '/tmp/a.png', 'data:image/png;base64,' + b64(b'x'),
                     'base64://' + b64(b'x')):
            with self.subTest(data=data), self.assertRaises(ToolError):
                self.upload(data=data)
        self.assertEqual(self.sdk.native_calls, [])

    def test_upload_rejects_non_standard_base64(self):
        for data in ('', '!!!!', 'a=b', 'YW J', 'YWJj\n', '中', '\ud800'):
            with self.subTest(data=repr(data)), self.assertRaises(ToolError):
                self.upload(data=data)
        self.assertEqual(self.sdk.native_calls, [])
        # 缺失 padding 的非 4 倍数也拒绝
        with self.assertRaises(ToolError):
            self.upload(data=b64(b'xyz')[:-1])

    def test_upload_empty_and_oversize_rejected_before_decode_call(self):
        with self.assertRaises(ToolError):
            self.upload(data=b64(b''))
        with self.assertRaises(ToolError):
            self.upload(data=b64(b'x' * (MAX_MEDIA_BYTES + 1)))
        self.assertEqual(self.media.calls, [])
        self.assertEqual(self.sdk.native_calls, [])

    # ---------- 上传：回执与元数据 ----------

    def test_upload_returns_restricted_metadata_and_source_integrity(self):
        raw = b'png-bytes'
        self.sdk.native_result = self.ok_upload_result(width=7, height=9)
        result = self.upload(data=b64(raw))
        self.assertFalse(result.is_error)
        data = result.data['data']
        self.assertEqual(data['image_id'], 'image-1')
        self.assertEqual(data['url'], 'https://example.com/img')
        self.assertEqual(data['width'], 7)
        self.assertEqual(data['height'], 9)
        # 完整性与源字节在同一层，不在原生 data 内
        self.assertEqual(result.data['size'], len(raw))
        self.assertEqual(result.data['sha256'], __import__('hashlib').sha256(raw).hexdigest())
        self.assertNotIn('response', result.data['data'])
        self.assertNotIn('size', result.data['data'])
        self.assertNotIn('sha256', result.data['data'])

    def test_upload_active_without_receipt_is_unconfirmed_failure(self):
        for bad in (self.ok_upload_result(image_id=None),
                    self.ok_upload_result(url=None),
                    self.ok_upload_result(image_id=''),
                    {'active': True, 'data': {}},
                    self.ok_upload_result(width='3')):
            with self.subTest(bad=bad):
                self.sdk.native_calls.clear()
                self.sdk.native_result = bad
                result = self.upload(data=b64(b'abc'))
                self.assertTrue(result.is_error)
                self.assertEqual(result.data['data']['error'],
                                 qqguild_media_write.UNCONFIRMED)

    def test_upload_inactive_or_failed_native_result_stays_error(self):
        self.sdk.native_result = Result(active=False, data={
            'image_id': None, 'url': None, 'http_status': 500,
            'error_code': 40035007, 'error': 'quota'})
        result = self.upload(data=b64(b'abc'))
        self.assertTrue(result.is_error)
        self.assertEqual(result.data['data']['error_code'], 40035007)
        self.assertEqual(result.data['data']['error'], 'quota')
        self.assertEqual(result.data['data']['image_id'], None)

    # ---------- 删除 ----------

    def test_delete_routes_exact_id(self):
        self.sdk.native_result = Result(active=True, data={'image_id': 'image-1',
                                                           'http_status': 200})
        result = self.delete(image_id='image-1', confirm=True)
        self.assertFalse(result.is_error)
        name, event, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'delete_markdown_image')
        self.assertEqual(values, ('image-1',))
        self.assertEqual(kwargs, {})
        self.assertIs(event.bot_info, self.bot)
        self.assertEqual(result.data['data']['image_id'], 'image-1')

    def test_delete_success_without_matching_target_is_unconfirmed(self):
        for returned in (None, 'other-image'):
            self.sdk.native_result = Result(active=True, data={'image_id': returned})
            result = self.delete(image_id='image-1', confirm=True)
            self.assertTrue(result.is_error)
            self.assertIn('unconfirmed', result.data['data']['error'])

    def test_delete_requires_explicit_confirm(self):
        for fields in ({'image_id': 'image-1', 'confirm': False},
                       {'image_id': 'image-1', 'confirm': None}):
            with self.subTest(fields=fields), self.assertRaises(ToolError):
                self.delete(**fields)
        self.assertEqual(self.sdk.native_calls, [])

    def test_delete_rejects_batch_or_list_shapes(self):
        for image_id in (['image-1', 'image-2'], {'image_id': 'x'}, 3, True):
            with self.subTest(image_id=image_id), self.assertRaises(ToolError):
                self.delete(image_id=image_id, confirm=True)
        self.assertEqual(self.sdk.native_calls, [])

    def test_delete_single_invalid_id_rejected(self):
        for image_id in ('', 'a/b', '../image', 'a b', 'a?x', '[REDACTED]'):
            with self.subTest(image_id=image_id), self.assertRaises(ToolError):
                self.delete(image_id=image_id, confirm=True)
        self.assertEqual(self.sdk.native_calls, [])

    def test_delete_keeps_native_404_and_40035008_as_failure(self):
        for active, status, code in ((False, 404, None), (False, 400, 40035008)):
            with self.subTest(status=status, code=code):
                self.sdk.native_calls.clear()
                self.sdk.native_result = Result(active=active, data={
                    'image_id': 'image-1', 'http_status': status,
                    'error_code': code, 'error': 'not found' if status == 404 else 'gone'})
                result = self.delete(image_id='image-1', confirm=True)
                self.assertTrue(result.is_error)
                self.assertEqual(result.data['data']['error_code'], code)
        # 每轮 subTest 先清空调用记录；两轮各恰好一次原生调用
        self.assertEqual(len(self.sdk.native_calls), 1)
        self.assertEqual(self.sdk.native_calls[0][0], 'delete_markdown_image')

    # ---------- 权限 / 代次 / SDK 边界 ----------

    def test_write_permission_and_policy_required(self):
        for ctx in (make(mode='lite', write=False, read=True)[0],
                    make(mode='full', write=False, read=True)[0],
                    replace(self.ctx, config=None)):
            with self.subTest(mode=ctx.permission_mode), self.assertRaises(ToolError):
                qqguild_media_write.cockpit_qqguild_markdown_image_upload(
                    ctx, {**self.base, 'data': b64(b'abc')})
            with self.subTest(mode=ctx.permission_mode), self.assertRaises(ToolError):
                qqguild_media_write.cockpit_qqguild_markdown_image_delete(
                    ctx, {**self.base, 'image_id': 'image-1', 'confirm': True})
        self.assertEqual(self.sdk.native_calls, [])
        self.assertEqual(self.media.calls, [])

    def test_unknown_arguments_and_missing_required_rejected(self):
        with self.assertRaises(ToolError):
            self.upload(data=b64(b'abc'), file_name='a.png')
        with self.assertRaises(ToolError):
            self.delete(image_id='image-1', confirm=True, delete_all=True)
        with self.assertRaises(ToolError):
            self.upload()
        with self.assertRaises(ToolError):
            self.delete(confirm=True)
        self.assertEqual(self.sdk.native_calls, [])

if __name__ == '__main__':
    unittest.main()
