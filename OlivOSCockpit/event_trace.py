"""有界记录 Cockpit 自己投递的终端测试；不保存消息，不捕获或推断回复。"""

import asyncio
import json
import secrets
import threading
import time
from dataclasses import replace

from . import host
from .contracts import Outcome, ToolError, ToolSpec, object_schema

MAX_RECORDS = 32
MAX_BYTES = 256 * 1024
RETENTION_SECONDS = 300
MAX_READ = 8
_MARKER = '_olivos_cockpit_test_id'
_STATE = '_test_recorder'
_CREATE_LOCK = threading.Lock()
_TERMINAL = ('terminal_link', 'terminal', 'default')


def _fields(value):
    try:
        fields = object.__getattribute__(value, '__dict__')
    except BaseException:
        return {}
    return fields if type(fields) is dict else {}


def _generation(ctx):
    current = host.snapshot(ctx)
    if current is host.MISSING or not host.unchanged(ctx):
        raise ToolError('Test evidence configuration is unavailable')
    return getattr(current, 'generation', None) if current is not None else None


class Recorder:
    def __init__(self, context):
        self.context = replace(context, request_generation=None)
        self._lock = threading.Lock()
        self._items = {}
        self._closed = False
        self.active = False

    def _valid(self, item, generation):
        state = self.context.terminal
        bot = item['_bot']
        fields = _fields(bot)
        platform = fields.get('platform')
        platform = platform if type(platform) is dict else _fields(platform)
        bots = host.bot_info_dict(self.context.proc)
        return (item['_generation'] == generation
                and time.monotonic() - item['_started'] < RETENTION_SECONDS
                and state.get('bot') is bot and state.get('hash') == item['_digest']
                and bots is not None and bots.get(item['_digest']) is bot
                and fields.get('hash') == item['_digest'] and fields.get('enable') is not False
                and type(fields.get('id')) is int and fields['id'] == item['_self_id']
                and tuple(platform.get(k) for k in ('sdk', 'platform', 'model')) == _TERMINAL)

    @staticmethod
    def _public(item):
        return {key: value for key, value in item.items() if not key.startswith('_')}

    def _purge(self, generation):
        self._items = {key: item for key, item in self._items.items()
                       if self._valid(item, generation)}

    def begin(self, ctx, event, bot, digest):
        generation = _generation(ctx)
        with self._lock:
            if self._closed:
                return None
            self._purge(generation)
            while len(self._items) >= MAX_RECORDS:
                self._items.pop(next(iter(self._items)))
            test_id = secrets.token_hex(16)
            fields = _fields(event)
            if not fields:
                return None
            fields[_MARKER] = test_id
            self._items[test_id] = {
                '_bot': bot, '_digest': digest, '_generation': generation,
                '_self_id': _fields(bot).get('id'), '_started': time.monotonic(),
                'test_id': test_id, 'queued': False, 'state': 'prepared',
                'entered_loader': False, 'loader_returned': False,
                'callback_success': 'unknown', 'output_correlation': 'unsupported',
                'outputs_observed': 'unavailable', 'per_plugin_trace': 'unavailable',
                'duration_ms': None,
            }
            # 固定字段缓存也按实际 ASCII JSON 大小约束，绝不保存 SDK 事件正文。
            while sum(len(json.dumps(self._public(item), ensure_ascii=True).encode('ascii'))
                      for item in self._items.values()) > MAX_BYTES:
                self._items.pop(next(iter(self._items)))
            return test_id if test_id in self._items else None

    def queued(self, test_id):
        with self._lock:
            item = self._items.get(test_id)
            if item is not None:
                item['queued'] = True
                if item['state'] == 'prepared':
                    item['state'] = 'queued'

    def cancel(self, test_id):
        with self._lock:
            self._items.pop(test_id, None)

    def enter(self, event):
        if self._closed or not self.active:
            return None
        fields = _fields(event)
        test_id = fields.get(_MARKER)
        if type(test_id) is not str or len(test_id) != 32:
            return None
        generation = _generation(self.context)
        if not self._lock.acquire(blocking=False):
            return None
        try:
            item = self._items.get(test_id)
            platform = fields.get('platform')
            base = fields.get('base_info')
            if (item is None or not self._valid(item, generation)
                    or item['entered_loader'] or type(platform) is not dict
                    or tuple(platform.get(k) for k in ('sdk', 'platform', 'model')) != _TERMINAL
                    or type(base) is not dict or type(base.get('self_id')) not in (str, int)
                    or str(base['self_id']) != str(item['_self_id'])):
                return None
            item['queued'] = True
            item['entered_loader'] = True
            item['state'] = 'entered_loader'
            item['_entered'] = time.monotonic()
            return test_id
        finally:
            self._lock.release()

    def finish(self, test_id, raised):
        if test_id is None or not self._lock.acquire(blocking=False):
            return
        try:
            item = self._items.get(test_id)
            if item is not None:
                item['loader_returned'] = not raised
                item['state'] = 'loader_raised' if raised else 'loader_returned'
                item['duration_ms'] = max(0, int((time.monotonic() - item['_entered']) * 1000))
        finally:
            self._lock.release()

    def read(self, ctx, test_id=None, limit=MAX_READ):
        generation = _generation(ctx)
        with self._lock:
            self._purge(generation)
            if test_id is not None:
                item = self._items.get(test_id)
                if item is None:
                    raise ToolError('Unknown, expired or revoked test id')
                items = [item]
            else:
                items = list(self._items.values())[-limit:]
            return {'records': [dict(self._public(item)) for item in items],
                    'count': len(items), 'observation_active': self.active and not self._closed,
                    'coverage': 'Cockpit terminal submissions at the loader entry and return only',
                    'limits': {'records': MAX_RECORDS, 'bytes': MAX_BYTES,
                               'retention_seconds': RETENTION_SECONDS},
                    'truncated': test_id is None and len(items) < len(self._items)}

    def close(self):
        with self._lock:
            self._closed = True
            self.active = False
            self._items.clear()


def recorder(ctx):
    with _CREATE_LOCK:
        current = ctx.terminal.get(_STATE)
        if (type(current) is not Recorder or current.context.proc is not ctx.proc
                or current._closed):
            current = Recorder(ctx)
            ctx.terminal[_STATE] = current
        return current


def begin(ctx, event, bot, digest):
    """采集失败不影响已授权的终端输入。"""
    try:
        store = recorder(ctx)
        return store, store.begin(ctx, event, bot, digest)
    except asyncio.CancelledError:
        raise
    except BaseException:
        return None, None


def _result(ctx, args):
    test_id = args.get('test_id')
    if test_id is not None and (type(test_id) is not str or len(test_id) != 32
                               or any(c not in '0123456789abcdef' for c in test_id)):
        raise ToolError('Invalid test id')
    limit = args.get('limit', MAX_READ)
    if type(limit) is not int or not 1 <= limit <= MAX_READ:
        raise ToolError('limit must be between 1 and 8')
    return Outcome(recorder(ctx).read(ctx, test_id, limit))


TOOLS = (ToolSpec(
    'cockpit_test_result',
    'Read bounded evidence for Cockpit virtual terminal submissions. Queue acceptance and '
    'loader return do not prove callback success or capture replies. Records expire after '
    'five minutes and are revoked on account or configuration changes. No real-account read '
    'permission is required because only this selected debug terminal is observed.',
    object_schema({'test_id': {'type': 'string', 'minLength': 32, 'maxLength': 32},
                   'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_READ}}),
    _result,
),)
