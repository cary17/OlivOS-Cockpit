"""预览下载的纯假件测试，不访问 DNS/网络或调用图片解码器。"""

import asyncio
import base64
import io
import socket
import ssl
import struct
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import qqguild_media as media
from OlivOSCockpit.contracts import MAX_MEDIA_BYTES, ToolError
from qqguild_support import Result, make

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII=')
PUBLIC = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))


class ImageHeadersTests(unittest.TestCase):
    def test_four_formats_and_correct_byte_order(self):
        gif = b'GIF89a' + struct.pack('<HHBBB', 3, 2, 0, 0, 0)
        gif += b',' + struct.pack('<HHHHB', 0, 0, 3, 2, 0)
        sof = b'\x08' + struct.pack('>HHB', 2, 3, 1) + b'\x01\x11\x00'
        jpg = b'\xff\xd8\xff\xe0\x00\x04xx\xff\xc0' + struct.pack('>H', len(sof) + 2) + sof
        self.assertEqual(media._image_info(PNG), {'mime_type': 'image/png', 'width': 1, 'height': 1})
        for data, mime in ((gif, 'image/gif'), (jpg, 'image/jpeg')):
            self.assertEqual(media._image_info(data), {'mime_type': mime, 'width': 3, 'height': 2})
        chunks = (
            (b'VP8 ', b'\x00\x00\x00\x9d\x01\x2a' + struct.pack('<HH', 3, 2)),
            (b'VP8L', b'\x2f' + struct.pack('<I', 2 | (1 << 14))),
            (b'VP8X', b'\x00' * 4 + (2).to_bytes(3, 'little') + (1).to_bytes(3, 'little')),
        )
        for kind, payload in chunks:
            body = kind + struct.pack('<I', len(payload)) + payload + b'\x00' * (len(payload) & 1)
            data = b'RIFF' + struct.pack('<I', len(body) + 4) + b'WEBP' + body
            self.assertEqual(media._image_info(data), {'mime_type': 'image/webp', 'width': 3, 'height': 2})

    def test_size_pixel_and_malformed_headers_rejected(self):
        for width, height in ((0, 1), (4097, 1), (4096, 1025)):
            data = PNG[:16] + struct.pack('>II', width, height) + PNG[24:]
            with self.assertRaises(ToolError):
                media._image_info(data)
        for data in (b'', b'<svg/>', PNG[:24], PNG + b'x' * MAX_MEDIA_BYTES,
                     b'\xff\xd8\xff\xe0\x00\x00', b'GIF89a\x01', b'RIFF1234WEBP'):
            with self.subTest(data=data[:12]), self.assertRaises(ToolError):
                media._image_info(data)
        self.assertEqual(media._image_info(PNG + b'\x00' * (MAX_MEDIA_BYTES - len(PNG)))['width'], 1)

    def test_gif_frame_cannot_expand_canvas_before_sdk(self):
        gif = b'GIF89a' + struct.pack('<HHBBB', 1, 1, 0, 0, 0)
        gif += b',' + struct.pack('<HHHHB', 0, 0, 65535, 65535, 0)
        with self.assertRaises(ToolError):
            media._image_info(gif)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.ctx, self.bot, self.sdk, self.manager = make()
        self.args = {'bot_hash': self.bot.hash, 'image_id': 'image-one'}
        self.record = {'image_id': 'image-one', 'preview_url': 'https://preview.example/image',
                       'url': 'qqbot-media://image/v1/opaque'}
        self.sdk.native_result = Result(active=True, data={'images': [self.record]})

    def test_single_page_lookup_and_binary_expectation(self):
        with patch.object(media, '_fetch_preview', return_value=PNG) as fetch:
            result = media.cockpit_qqguild_markdown_image_download(self.ctx, {**self.args, 'cursor': 'page'})
        self.assertEqual(self.sdk.native_calls[0][3], {'cursor': 'page'})
        self.assertEqual(len(self.sdk.native_calls), 1)
        self.assertEqual(fetch.call_args.args[1], self.record['preview_url'])
        self.assertEqual(base64.b64decode(result.data['data']), PNG)
        self.assertEqual(result.binary.size, len(PNG))
        self.assertEqual(result.binary.sha256, result.data['sha256'])
        self.assertNotIn('preview_url', result.data)

    def test_no_match_duplicate_and_missing_preview_fail_without_traversal(self):
        for records in ([], [self.record, self.record], [{'image_id': 'image-one'}]):
            self.sdk.native_result = Result(active=True, data={'images': records})
            with patch.object(media, '_fetch_preview', side_effect=ToolError('no preview')) as fetch:
                with self.assertRaises(ToolError):
                    media.cockpit_qqguild_markdown_image_download(self.ctx, self.args)
                if len(records) != 1:
                    fetch.assert_not_called()
        self.assertEqual(len(self.sdk.native_calls), 3)

    def test_scope_permissions_and_old_host_fail_safely(self):
        ctx = replace(self.ctx, permission_mode='lite')
        self.manager.value = replace(self.manager.value, lite_real_account_read=False)
        with self.assertRaises(ToolError):
            media.cockpit_qqguild_markdown_image_download(ctx, self.args)
        del self.sdk.qqGuildv2SDK.event_action.get_markdown_images
        with self.assertRaises(ToolError):
            media.cockpit_qqguild_markdown_image_download(self.ctx, self.args)

    def test_cancel_and_binding_change_do_not_return_bytes(self):
        with patch.object(media, '_fetch_preview', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                media.cockpit_qqguild_markdown_image_download(self.ctx, self.args)
        def change(*args):
            self.ctx.proc.Proc_data['bot_info_dict'].clear()
            return PNG
        with patch.object(media, '_fetch_preview', side_effect=change):
            with self.assertRaises(ToolError):
                media.cockpit_qqguild_markdown_image_download(self.ctx, self.args)


class Response:
    def __init__(self, body=PNG, status=200, headers=None):
        self.body = io.BytesIO(body)
        self.status = status
        self.headers = headers or {}
    def getheader(self, name, default=None):
        return self.headers.get(name, default)
    def read1(self, size):
        return self.body.read(size)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.ctx, bot, sdk, manager = make()
        self.guard = SimpleNamespace(check=lambda: 1.0)
        self.connections = []
        self.requests = []
        self.responses = [Response(headers={'Content-Length': str(len(PNG))})]
        test = self
        class Connection:
            def __init__(self, hostname, port, timeout, context):
                self.hostname = hostname
                self.context = context
                self.sock = None
                self.closed = False
                test.connections.append(self)
            def request(self, method, target, headers):
                test.requests.append((self.hostname, method, target, headers))
            def getresponse(self):
                return test.responses.pop(0)
            def close(self):
                self.closed = True
        self.addCleanup(patch.stopall)
        self.connection_patch = patch.object(media.http.client, 'HTTPSConnection', Connection)
        self.connection_patch.start()
        self.dns = patch.object(media.socket, 'getaddrinfo', return_value=[PUBLIC]).start()

    def fetch(self, url='https://preview.example/image?signature=opaque'):
        return media._fetch_preview(self.ctx, url, self.guard)

    def test_verified_hostname_tls_and_no_credentials_headers(self):
        self.assertEqual(self.fetch(), PNG)
        connection = self.connections[0]
        self.assertEqual(connection.hostname, 'preview.example')
        self.assertTrue(connection.context.check_hostname)
        self.assertEqual(connection.context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(callable(connection._create_connection))
        self.assertTrue(connection.closed)
        host, method, path, headers = self.requests[0]
        self.assertEqual((host, method, path), ('preview.example', 'GET', '/image?signature=opaque'))
        self.assertEqual(headers['Accept-Encoding'], 'identity')
        self.assertFalse({'authorization', 'cookie', 'proxy-authorization'} & {k.lower() for k in headers})

    def test_connector_uses_numeric_sockaddr_and_closes_on_failure(self):
        sock = SimpleNamespace(settimeout=lambda value: None, connect=lambda address: None, close=lambda: None)
        with patch.object(media.socket, 'socket', return_value=sock):
            with patch.object(sock, 'connect') as connect:
                self.assertIs(media._connector((socket.AF_INET, PUBLIC[-1]), self.guard)(('ignored', 443)), sock)
                connect.assert_called_once_with(('8.8.8.8', 443))
            with patch.object(sock, 'connect', side_effect=SystemExit), patch.object(sock, 'close') as close:
                with self.assertRaises(SystemExit):
                    media._connector((socket.AF_INET, PUBLIC[-1]), self.guard)(('ignored', 443))
                close.assert_called_once()

    def test_private_dns_and_shared_addresses_are_rejected(self):
        for address in ('127.0.0.1', '10.1.2.3', '169.254.169.254', '100.64.0.1', '224.0.0.1'):
            self.dns.return_value = [PUBLIC, (*PUBLIC[:-1], (address, 443))]
            with self.subTest(address=address), self.assertRaises(ToolError):
                self.fetch()
        for address in ('::1', 'fe80::1', 'fec0::1', '::ffff:8.8.8.8'):
            self.dns.return_value = [(socket.AF_INET6, socket.SOCK_STREAM, 6, '', (address, 443, 0, 0))]
            with self.subTest(address=address), self.assertRaises(ToolError):
                self.fetch()
        self.assertEqual(self.connections, [])

    def test_redirects_revalidate_and_close_connections(self):
        self.responses = [Response(status=302, headers={'Location': 'https://other.example/new'}), Response()]
        self.assertEqual(self.fetch(), PNG)
        self.assertEqual(self.dns.call_count, 2)
        self.assertEqual([c.hostname for c in self.connections], ['preview.example', 'other.example'])
        self.assertTrue(all(c.closed for c in self.connections))

    def test_redirect_downgrade_private_target_and_excess_hops_fail(self):
        for target in ('http://other.example/x', 'file:///etc/passwd'):
            self.responses = [Response(status=302, headers={'Location': target})]
            with self.assertRaises(ToolError):
                self.fetch()
        self.responses = [Response(status=302, headers={'Location': 'https://private.example/x'})]
        self.dns.side_effect = [[PUBLIC], [(*PUBLIC[:-1], ('192.168.1.2', 443))]]
        with self.assertRaises(ToolError):
            self.fetch()
        self.dns.side_effect = None
        self.responses = [Response(status=302, headers={'Location': '/again'}) for _ in range(3)]
        with self.assertRaises(ToolError):
            self.fetch()
        self.assertTrue(all(c.closed for c in self.connections))

    def test_encoding_status_size_and_incomplete_body_rejected(self):
        for response in (Response(status=404), Response(headers={'Content-Encoding': 'gzip'}),
                         Response(headers={'Content-Length': str(MAX_MEDIA_BYTES + 1)}),
                         Response(headers={'Content-Length': 'invalid'}),
                         Response(headers={'Content-Length': str(len(PNG) + 1)}),
                         Response(body=b'x' * (MAX_MEDIA_BYTES + 1))):
            self.responses = [response]
            with self.assertRaises(ToolError):
                self.fetch()
        self.assertTrue(all(c.closed for c in self.connections))

    def test_url_validation_and_cancel_cleanup(self):
        for url in ('file:///tmp/a', 'https://u:p@host/x', 'https://host:8443/x',
                    'https://host/x#fragment', 'https://host/\n', 'https://[bad/x'):
            with self.subTest(url=url), self.assertRaises(ToolError):
                self.fetch(url)
        self.responses = [Response()]
        self.responses[0].read1 = lambda size: (_ for _ in ()).throw(asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            self.fetch()
        self.assertTrue(self.connections[-1].closed)


if __name__ == '__main__':
    unittest.main()
