"""按当前账号单页素材记录取得短效预览；只在本次请求内持有有界字节。"""

import asyncio
import base64
import hashlib
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

from . import host, read_tools
from .contracts import (CALL_TIMEOUT, MAX_MEDIA_BYTES, BinaryPayload, Outcome,
                        ToolError, ToolSpec, object_schema, validate_arguments)
from .qqguild_read import CURSOR, ID, READ, _call, _cursor, _id, _prepare, _result

MAX_DIMENSION = 4096
MAX_PIXELS = 4 * 1024 * 1024
MAX_REDIRECTS = 2
CHUNK = 64 * 1024


def _shape(mime, width, height):
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION
            and width * height <= MAX_PIXELS):
        raise ToolError('Image dimensions exceed the allowed budget')
    return {'mime_type': mime, 'width': width, 'height': height}


def _image_info(data):
    """只解析有界格式头和尺寸，不解压像素；SDK 上传前也先经过此边界。"""
    if type(data) is not bytes or not 0 < len(data) <= MAX_MEDIA_BYTES:
        raise ToolError('Image must contain at most 512 KiB of bytes')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        if len(data) < 33 or data[8:16] != b'\x00\x00\x00\rIHDR':
            raise ToolError('Invalid PNG header')
        return _shape('image/png', int.from_bytes(data[16:20], 'big'),
                      int.from_bytes(data[20:24], 'big'))
    if data.startswith(b'\xff\xd8'):
        offset = 2
        while offset + 1 < len(data):
            if data[offset] != 255:
                break
            while offset < len(data) and data[offset] == 255:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]
            offset += 1
            if marker in (0xD9, 0xDA):
                break
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if offset + 2 > len(data):
                break
            length = int.from_bytes(data[offset:offset + 2], 'big')
            if length < 2 or offset + length > len(data):
                break
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                if length < 8:
                    break
                return _shape('image/jpeg', int.from_bytes(data[offset + 5:offset + 7], 'big'),
                              int.from_bytes(data[offset + 3:offset + 5], 'big'))
            offset += length
        raise ToolError('Invalid JPEG frame header')
    if data[:6] in (b'GIF87a', b'GIF89a'):
        if len(data) < 13:
            raise ToolError('Invalid GIF header')
        width, height = int.from_bytes(data[6:8], 'little'), int.from_bytes(data[8:10], 'little')
        info = _shape('image/gif', width, height)
        offset = 13 + (3 * (1 << ((data[10] & 7) + 1)) if data[10] & 128 else 0)
        # 首帧可扩大 Pillow 的画布；在 SDK 触碰解码器前核对其边界。
        while offset < len(data):
            marker = data[offset]
            offset += 1
            if marker == 0x2C:
                if offset + 9 > len(data):
                    break
                left = int.from_bytes(data[offset:offset + 2], 'little')
                top = int.from_bytes(data[offset + 2:offset + 4], 'little')
                fw = int.from_bytes(data[offset + 4:offset + 6], 'little')
                fh = int.from_bytes(data[offset + 6:offset + 8], 'little')
                if fw == 0 or fh == 0 or left + fw > width or top + fh > height:
                    break
                return info
            if marker != 0x21 or offset >= len(data):
                break
            offset += 1  # extension label
            while offset < len(data):
                size = data[offset]
                offset += 1
                if size == 0:
                    break
                offset += size
        raise ToolError('Invalid GIF first-frame header')
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        if len(data) < 20 or int.from_bytes(data[4:8], 'little') + 8 != len(data):
            raise ToolError('Invalid WebP container')
        offset = 12
        while offset + 8 <= len(data):
            kind = data[offset:offset + 4]
            size = int.from_bytes(data[offset + 4:offset + 8], 'little')
            start = offset + 8
            if start + size > len(data):
                break
            payload = data[start:start + min(size, 10)]
            if kind == b'VP8X' and size >= 10:
                return _shape('image/webp', int.from_bytes(payload[4:7], 'little') + 1,
                              int.from_bytes(payload[7:10], 'little') + 1)
            if kind == b'VP8L' and size >= 5 and payload[0] == 0x2F:
                bits = int.from_bytes(payload[1:5], 'little')
                return _shape('image/webp', (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
            if kind == b'VP8 ' and size >= 10 and payload[3:6] == b'\x9d\x01\x2a':
                return _shape('image/webp', int.from_bytes(payload[6:8], 'little') & 0x3FFF,
                              int.from_bytes(payload[8:10], 'little') & 0x3FFF)
            offset = start + size + (size & 1)
        raise ToolError('Invalid WebP frame header')
    raise ToolError('Only PNG, JPEG, GIF and WebP images are supported')


class _Guard:
    def __init__(self, ctx, built):
        self.ctx, self.built = ctx, built
        self.deadline = min(time.monotonic() + CALL_TIMEOUT,
                            ctx.request_deadline if ctx.request_deadline is not None else float('inf'))

    def check(self):
        remaining = self.deadline - time.monotonic()
        if (remaining <= 0 or not host.allowed(self.ctx, READ) or not host.unchanged(self.ctx)
                or host.safe(lambda: read_tools._bound(self.ctx, *self.built)) is not True
                or (self.ctx.request_abandoned is not None and self.ctx.request_abandoned())):
            raise ToolError('Image download authorization, binding or time budget expired')
        return min(remaining, 5.0)


def _https_parts(url):
    if type(url) is not str or len(url) > 4096 or any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise ToolError('Invalid preview URL')
    try:
        if len(url.encode('utf-8')) > 4096:
            raise ValueError
        parts = urlsplit(url)
        if (parts.scheme != 'https' or not parts.hostname or parts.port not in (None, 443)
                or parts.username is not None or parts.password is not None or parts.fragment):
            raise ValueError
        hostname = parts.hostname.encode('idna').decode('ascii')
        if len(hostname) > 253 or '%' in hostname:
            raise ValueError
    except (ValueError, UnicodeError):
        raise ToolError('Only valid HTTPS previews on port 443 are allowed') from None
    return parts, hostname


def _resolve(hostname, guard):
    guard.check()
    records = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    if not records or len(records) > 16:
        raise ToolError('Preview DNS result exceeds its budget')
    resolved = []
    for family, kind, proto, canon, address in records:
        if family not in (socket.AF_INET, socket.AF_INET6) or address[1] != 443:
            raise ToolError('Invalid preview DNS address')
        ip = ipaddress.ip_address(address[0])
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified
                or (ip.version == 6 and (ip.is_site_local or ip.ipv4_mapped is not None))):
            raise ToolError('Preview DNS must contain only public addresses')
        resolved.append((family, address))
    guard.check()
    return sorted(resolved, key=lambda item: item[0] != socket.AF_INET)[0]


def _connector(pinned, guard):
    family, address = pinned
    def connect(unused, timeout=None, source_address=None):
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(guard.check())
            sock.connect(address)
            return sock
        except BaseException:
            sock.close()
            raise
    return connect


def _fetch_preview(ctx, url, guard):
    for hop in range(MAX_REDIRECTS + 1):
        connection = None
        try:
            parts, hostname = _https_parts(url)
            pinned = _resolve(hostname, guard)
            tls = ssl.create_default_context()
            connection = http.client.HTTPSConnection(hostname, 443, timeout=guard.check(), context=tls)
            # 仅替换这一连接实例的工厂；TLS SNI 和 Host 仍用原主机名。
            connection._create_connection = _connector(pinned, guard)
            target = parts.path or '/'
            if parts.query:
                target += '?' + parts.query
            guard.check()
            connection.request('GET', target, headers={
                'User-Agent': 'MCP-MediaClient', 'Accept': 'image/png,image/jpeg,image/gif,image/webp',
                'Accept-Encoding': 'identity'})
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('Location')
                if hop == MAX_REDIRECTS or type(location) is not str or not location:
                    raise ToolError('Preview redirect limit or target is invalid')
                url = urljoin(url, location)
                continue
            if response.status != 200 or response.getheader('Content-Encoding', '').lower() not in ('', 'identity'):
                raise ToolError('Preview HTTP status or encoding is not supported')
            declared = response.getheader('Content-Length')
            length = int(declared) if declared is not None else None
            if length is not None and not 0 <= length <= MAX_MEDIA_BYTES:
                raise ToolError('Preview exceeds the 512 KiB limit')
            data = bytearray()
            while True:
                guard.check()
                if connection.sock is not None:
                    connection.sock.settimeout(guard.check())
                chunk = response.read1(min(CHUNK, MAX_MEDIA_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > MAX_MEDIA_BYTES:
                    raise ToolError('Preview exceeds the 512 KiB limit')
            if length is not None and len(data) != length:
                raise ToolError('Preview response ended before its declared size')
            guard.check()
            return bytes(data)
        except asyncio.CancelledError:
            raise
        except ToolError:
            raise
        except BaseException:
            raise ToolError('Preview download failed safely') from None
        finally:
            if connection is not None:
                host.safe(connection.close)
    raise ToolError('Preview redirect limit exceeded')


def cockpit_qqguild_markdown_image_download(ctx, args):
    validate_arguments(TOOLS[0], args)
    built = _prepare(ctx, args['bot_hash'], READ)
    guard = _Guard(ctx, built)
    wanted = _id(args['image_id'])
    raw = _call(ctx, built, 'get_markdown_images', kwargs={'cursor': _cursor(args)}, permission=READ)
    outcome = _result(ctx, raw, ('images', 'next_cursor', 'total', 'http_status', 'error_code', 'error'))
    if outcome.is_error:
        return outcome
    images = outcome.data['data'].get('images')
    if type(images) is not list:
        raise ToolError('Native QQ response has no image list')
    matches = [entry for entry in images if type(entry) is dict and entry.get('image_id') == wanted]
    if len(matches) != 1:
        raise ToolError('Image must match exactly one entry on this page; list pages explicitly first')
    body = _fetch_preview(ctx, matches[0].get('preview_url'), guard)
    info = _image_info(body)
    guard.check()
    digest = hashlib.sha256(body).hexdigest()
    return Outcome({'image_id': wanted, **info, 'size': len(body), 'sha256': digest,
                    'data': base64.b64encode(body).decode('ascii')},
                   binary=BinaryPayload(len(body), digest, info['mime_type']))


TOOLS = (
    ToolSpec(
        'cockpit_qqguild_markdown_image_download',
        'Download one fresh HTTPS preview from the selected bot media page by exact image_id. '
        'Returns an integrity-checked MCP image block and metadata, at most 512 KiB; '
        'images are limited to 4096 per axis and 4194304 pixels. No URL/path input, '
        'automatic paging, disk storage, cache, or promise of original upload bytes. Requires real_account_read.',
        object_schema({'bot_hash': ID, 'image_id': ID, 'cursor': CURSOR}, ('bot_hash', 'image_id')),
        cockpit_qqguild_markdown_image_download, required_permission=READ,
    ),
)
