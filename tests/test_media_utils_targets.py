import ast
import asyncio
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, AsyncMock


ROOT = Path(__file__).resolve().parents[1]


class MediaUtilsTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_injected_groups_override_config_and_remain_per_instance(self):
        tree = ast.parse((ROOT / 'utils.py').read_text())
        original = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MediaUtils')
        methods = [n for n in original.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name in {'__init__', 'aiogram_handle_group_media'}]
        cls = ast.ClassDef(name='MediaUtils', bases=[], keywords=[], body=methods, decorator_list=[])
        namespace = dict(asyncio=asyncio, re=re, LoadingManager=Mock(), types=SimpleNamespace(Message=object))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), '<targets>', 'exec'), namespace)
        factory = namespace['MediaUtils']
        config = {'target_group_id': -999, 'target_group_id_from_bot': -888}
        first = factory(None, None, 0, config, target_group_id=-10, target_group_id_from_bot=-20)
        second = factory(None, None, 0, config, target_group_id=-30, target_group_id_from_bot=-40)
        self.assertEqual((first.target_group_id, first.target_group_id_from_bot), (-10, -20))
        self.assertEqual((second.target_group_id, second.target_group_id_from_bot), (-30, -40))
        first.build_media_dict_from_aiogram = AsyncMock()
        await first.aiogram_handle_group_media(SimpleNamespace(chat=SimpleNamespace(id=-999)))
        first.build_media_dict_from_aiogram.assert_not_awaited()

    def test_utils_does_not_import_configuration_or_use_global_group_ids(self):
        tree = ast.parse((ROOT / 'utils.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotEqual(node.module, 'tgone_config')
            if isinstance(node, ast.Name):
                self.assertNotIn(node.id, {'TARGET_GROUP_ID', 'TARGET_GROUP_ID_FROM_BOT'})

    def test_entrypoint_loads_config_explicitly_and_keeps_mysql_parameters(self):
        tree = ast.parse((ROOT / 'main.py').read_text())
        imports = [n.module for n in tree.body if isinstance(n, ast.ImportFrom)]
        self.assertLess(imports.index('tgone_config'), imports.index('utils'))
        configure = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                         and n.func.value.id == 'MySQLPool' and n.func.attr == 'configure')
        self.assertEqual({kw.arg: ast.unparse(kw.value) for kw in configure.keywords}, {
            'host': 'MYSQL_HOST', 'user': 'MYSQL_USER', 'password': 'MYSQL_PASSWORD',
            'database': 'MYSQL_DB', 'port': 'MYSQL_DB_PORT',
        })
