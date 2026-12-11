"""可选固定源码契约检查，只解析 AST，不导入上游或初始化 SDK。"""

import ast
import os
from pathlib import Path
import tempfile
import unittest

# 只取假件的固定名称字面量，不为源码契约检查加载插件入口。
_fixture = ast.parse((Path(__file__).parent / 'qqguild_support.py').read_text(encoding='utf-8'))
NATIVE_NAMES = ast.literal_eval(next(node.value for node in _fixture.body
                                    if isinstance(node, ast.Assign)
                                    and any(isinstance(target, ast.Name) and target.id == 'NATIVE_NAMES'
                                            for target in node.targets)))

_TREES = {}


def _parse(path):
    path = Path(path).resolve()
    if path not in _TREES:
        _TREES[path] = ast.parse(path.read_text(encoding='utf-8-sig'))
    return _TREES[path]


def _class_node(tree, name):
    return next((node for node in tree.body
                 if isinstance(node, ast.ClassDef) and node.name == name), None)


def _module_aliases(tree):
    aliases = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
    return aliases


def _resolve_method(path, class_name, method_name, seen):
    """沿类体中的直接 def 或同目录跨模块赋值别名找到真实 FunctionDef，循环即有界失败。"""
    key = (Path(path).resolve(), class_name, method_name)
    if key in seen:
        return None
    seen = seen | {key}
    tree = _parse(path)
    owner = _class_node(tree, class_name)
    if owner is None:
        return None
    binding = None
    for node in owner.body:
        if isinstance(node, ast.FunctionDef) and node.name == method_name:
            binding = node
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and node.targets[0].id == method_name):
            binding = node.value
    if isinstance(binding, ast.FunctionDef):
        return binding
    parts = []
    while isinstance(binding, ast.Attribute):
        parts.append(binding.attr)
        binding = binding.value
    if not isinstance(binding, ast.Name) or len(parts) != 2:
        return None
    module_name = _module_aliases(tree).get(binding.id)
    if module_name is None:
        return None
    return _resolve_method(Path(path).with_name(module_name + '.py'),
                           parts[1], parts[0], seen)


def _bound_methods(root):
    methods = {}
    base = root / 'OlivOS/adapter/qqGuild'
    for name, class_name in (('qqGuildv2SDKCommon.py', 'event_action_common'),
                             ('qqGuildv2SDKGroup.py', 'event_action_group')):
        for method_name in NATIVE_NAMES:
            node = _resolve_method(base / name, class_name, method_name, frozenset())
            if node is not None:
                methods[method_name] = node
    return methods


class _ResolverSelfCheck(unittest.TestCase):
    def _write(self, base, name, body):
        (base / name).write_text(body, encoding='utf-8')

    def test_direct_alias_signature_and_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'OlivOS/adapter/qqGuild'
            base.mkdir(parents=True)
            self._write(base, 'mod_direct.py',
                        'class event_action_common:\n'
                        '    def direct(target_event, limit=None):\n        pass\n')
            self._write(base, 'mod_alias.py',
                        'class event_action_common:\n'
                        '    def aliased(target_event, *, limit=None):\n        pass\n')
            self._write(base, 'mod_unbound.py',
                        'class event_action_common:\n'
                        '    def unbound(target_event):\n        pass\n')
            self._write(base, 'mod_wrong.py',
                        'class event_action_common:\n'
                        '    def wrong(limit=None):\n        pass\n')
            self._write(base, 'mod_cycle_a.py',
                        'from . import mod_cycle_b as _b\n'
                        'class event_action_common:\n'
                        '    looped = _b.event_action_common.looped\n')
            self._write(base, 'mod_cycle_b.py',
                        'from . import mod_cycle_a as _a\n'
                        'class event_action_common:\n'
                        '    looped = _a.event_action_common.looped\n')
            self._write(base, 'qqGuildv2SDKCommon.py',
                        'from . import mod_direct as _direct\n'
                        'from . import mod_alias as _alias\n'
                        'from . import mod_wrong as _wrong\n'
                        'from . import mod_cycle_a as _ca\n'
                        'class event_action_common:\n'
                        '    direct = _direct.event_action_common.direct\n'
                        '    aliased = _alias.event_action_common.aliased\n'
                        '    wrong = _wrong.event_action_common.wrong\n'
                        '    looped = _ca.event_action_common.looped\n'
                        '    overridden = _direct.event_action_common.direct\n'
                        '    overridden = None\n')
            self._write(base, 'qqGuildv2SDKGroup.py', 'class event_action_group:\n    pass\n')
            resolve = lambda name: _resolve_method(
                base / 'qqGuildv2SDKCommon.py', 'event_action_common', name, frozenset())
            direct = resolve('direct')
            self.assertIsInstance(direct, ast.FunctionDef)
            self.assertEqual(direct.args.args[0].arg, 'target_event')
            aliased = resolve('aliased')
            self.assertIsInstance(aliased, ast.FunctionDef)
            self.assertEqual(aliased.args.args[0].arg, 'target_event')
            self.assertEqual({arg.arg for arg in aliased.args.kwonlyargs}, {'limit'})
            # 未在对外类中绑定的同名 def 不能被全包扫描捡到。
            self.assertIsNone(resolve('unbound'))
            # 别名真实目标签名不对时仍可被识别，但 target_event 校验会拒绝。
            self.assertNotEqual(resolve('wrong').args.args[0].arg, 'target_event')
            # 跨模块别名循环有界返回 None。
            self.assertIsNone(resolve('looped'))
            # 后置赋值 None 覆盖先前绑定，不能被误判为仍指向原方法。
            self.assertIsNone(resolve('overridden'))


@unittest.skipUnless(os.environ.get('OLIVOS_COCKPIT_UPSTREAM_SOURCE'),
                     'requires fixed upstream source for AST-only verification')
class QQGuildContractTests(unittest.TestCase):
    def test_reviewed_native_methods_and_call_keywords_exist(self):
        root = Path(os.environ['OLIVOS_COCKPIT_UPSTREAM_SOURCE'])
        methods = _bound_methods(root)
        self.assertLessEqual(set(NATIVE_NAMES), set(methods))
        keywords = {
            '_request_qq_group_member_blacklist_page': {'limit', 'cursor'},
            'get_qq_group_join_request_list': {'limit', 'cursor'},
            'get_markdown_images': {'cursor'},
            'set_qq_group_member_mute': {'duration'},
            'set_qq_group_member_blacklist': {'op'},
            'set_qq_group_batch_remove_members': {'add_to_member_blacklist'},
            'approve_qq_group_join_request': {'join_request_id', 'reject_reason', 'add_to_member_blacklist'},
            'create_markdown_message': {'force_active'},
            'create_card_message': {'force_active'},
        }
        for name in NATIVE_NAMES:
            with self.subTest(method=name):
                node = methods[name]
                self.assertEqual(node.args.args[0].arg, 'target_event')
                available = {arg.arg for arg in node.args.args + node.args.kwonlyargs}
                self.assertLessEqual(keywords.get(name, set()), available)


if __name__ == '__main__':
    unittest.main()
