"""QQ 官方 Bot 的 Markdown 图片上传与删除；单次调用单资源，零批量与自动重试。

上传只接受标准 Base64 正文并转发 base64:// 资源；预签名 URL、本地路径与
file_name 不经本工具进入 SDK。删除只针对一个精确 image_id。
"""

import base64
import binascii
import hashlib

from . import host
from .contracts import MAX_MEDIA_BASE64, MAX_MEDIA_BYTES, ToolError, ToolSpec, object_schema, validate_arguments
from .qqguild_read import ID, _call, _id, _prepare, _result, _text
from .qqguild_media import MAX_DIMENSION, _image_info

WRITE = host.REAL_ACCOUNT_WRITE
UPLOAD_FIELDS = ('image_id', 'url', 'width', 'height', 'http_status', 'error_code', 'error')
DELETE_FIELDS = ('image_id', 'http_status', 'error_code', 'error')
UNCONFIRMED = 'Native upload may have been accepted, but the result is unconfirmed'


def _decode(value):
    """编码长度与 ASCII 先于解码判定；解码后限定非空且不超字节预算。"""
    if type(value) is not str or not value:
        raise ToolError('Invalid QQ media data')
    if len(value) > MAX_MEDIA_BASE64:
        raise ToolError('QQ media data exceeds the encoding budget')
    if not value.isascii():
        raise ToolError('QQ media data must be ASCII standard base64')
    try:
        raw = base64.b64decode(value.encode('ascii'), validate=True)
    except (binascii.Error, ValueError):
        raise ToolError('QQ media data must be standard base64') from None
    if not raw or len(raw) > MAX_MEDIA_BYTES:
        raise ToolError('QQ media must be 1..%d bytes' % MAX_MEDIA_BYTES)
    return raw


def _receipt_check(outcome):
    """active 回执缺少 image_id/url 或形状非法时不得报成功。"""
    if outcome.is_error:
        return outcome
    data = outcome.data.get('data')
    for key in ('image_id', 'url'):
        value = data.get(key)
        if type(value) is not str or not value:
            outcome.is_error = True
            data[key] = None
            data['error'] = UNCONFIRMED
    for key in ('width', 'height'):
        value = data.get(key)
        if value is not None and (type(value) is not int or not 0 < value <= MAX_DIMENSION):
            outcome.is_error = True
            data['error'] = UNCONFIRMED
    return outcome


def _source_fields(outcome, source):
    # 只描述上传源字节；不保证平台预览读到的字节与之一致。
    outcome.data['size'] = len(source)
    outcome.data['sha256'] = hashlib.sha256(source).hexdigest()
    return outcome


def cockpit_qqguild_markdown_image_upload(ctx, args):
    validate_arguments(TOOLS[0], args)
    built = _prepare(ctx, args['bot_hash'], WRITE)
    source = _decode(args['data'])
    _image_info(source)
    # 重新编码消除任何非规范填充；只向 SDK 提供 base64:// 资源字符串。
    resource = 'base64://' + base64.b64encode(source).decode('ascii')
    raw = _call(ctx, built, 'upload_markdown_image', (resource,), permission=WRITE)
    return _source_fields(_receipt_check(_result(ctx, raw, UPLOAD_FIELDS)), source)


def cockpit_qqguild_markdown_image_delete(ctx, args):
    validate_arguments(TOOLS[1], args)
    if args['confirm'] is not True:
        raise ToolError('Explicit confirm is required for QQ media deletion')
    built = _prepare(ctx, args['bot_hash'], WRITE)
    image_id = _id(args['image_id'])
    raw = _call(ctx, built, 'delete_markdown_image', (image_id,), permission=WRITE)
    result = _result(ctx, raw, DELETE_FIELDS)
    if not result.is_error and result.data['data'].get('image_id') != image_id:
        result.is_error = True
        result.data['data']['error'] = 'Native deletion may have been accepted, but its target is unconfirmed'
    return result


TOOLS = (
    ToolSpec(
        'cockpit_qqguild_markdown_image_upload',
        'Upload exactly one image to QQ Guild Markdown media as the given configured account. '
        'data is standard Base64 of the raw image bytes (png/jpeg/gif/webp, at most 512 KiB '
        'decoded); it is validated for format and pixel size before submission and forwarded '
        'only as a base64:// resource, never as a URL, data URI, local path, or file_name. '
        'Returns restricted native metadata (image_id, url, width, height, http_status, '
        'error_code, error) plus size and sha256 of the uploaded source bytes; no presigned '
        'URL or full platform response is returned, the preview bytes are not guaranteed to '
        'match, and nothing is deleted or replayed automatically. Requires real_account_write '
        'and QQ Guild v2. If the native call succeeded without a complete image_id/url '
        'receipt, the result is an explicit unconfirmed failure, not success.',
        object_schema({'bot_hash': ID,
                       'data': {'type': 'string', 'minLength': 1, 'maxLength': MAX_MEDIA_BASE64}},
                      ('bot_hash', 'data')),
        cockpit_qqguild_markdown_image_upload, read_only=False, required_permission=WRITE,
    ),
    ToolSpec(
        'cockpit_qqguild_markdown_image_delete',
        'Delete exactly one uploaded QQ Guild Markdown image by its exact image_id. Never '
        'batch: no listing, traversal, automatic retry, or rollback. Explicit confirm '
        'required; requires real_account_write and QQ Guild v2. Native failure states '
        '(inactive, 404, error_code 40035008) are preserved as failures, never reported as '
        'deleted.',
        object_schema({'bot_hash': ID, 'image_id': ID, 'confirm': {'type': 'boolean'}},
                      ('bot_hash', 'image_id', 'confirm')),
        cockpit_qqguild_markdown_image_delete, read_only=False, required_permission=WRITE,
    ),
)
