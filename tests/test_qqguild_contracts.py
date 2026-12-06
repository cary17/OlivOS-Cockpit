"""可选固定源码契约检查，只解析 AST，不导入上游或初始化 SDK。"""

import ast
import os
from pathlib import Path
import unittest

# 只取假件的固定名称字面量，不为源码契约检查加载插件入口。
_fixture = ast.parse((Path(__file__).parent / 'qqguild_support.py').read_text(encoding='utf-8'))
NATIVE_NAMES = ast.literal_eval(next(node.value for node in _fixture.body
                                    if isinstance(node, ast.Assign)
                                    and any(isinstance(target, ast.Name) and target.id == 'NATIVE_NAMES'
                                            for target in node.targets)))


@unittest.skipUnless(os.environ.get('OLIVOS_COCKPIT_UPSTREAM_SOURCE'),
                     'requires fixed upstream source for AST-only verification')
class QQGuildContractTests(unittest.TestCase):
    def test_reviewed_native_methods_and_call_keywords_exist(self):
        root = Path(os.environ['OLIVOS_COCKPIT_UPSTREAM_SOURCE'])
        methods = {}
        for name, class_name in (('qqGuildv2SDKCommon.py', 'event_action_common'),
                                 ('qqGuildv2SDKGroup.py', 'event_action_group')):
            path = root / 'OlivOS/adapter/qqGuild' / name
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            owner = next(node for node in tree.body
                         if isinstance(node, ast.ClassDef) and node.name == class_name)
            methods.update({node.name: node for node in owner.body if isinstance(node, ast.FunctionDef)})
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
