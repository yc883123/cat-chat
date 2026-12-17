"""启动容错：不连接供应商，使用真实入口脚本和内存中的浏览器替身。"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FrontendStartupTests(unittest.TestCase):
    def test_guard_before_modules(self):
        html = (ROOT / 'public/index.html').read_text(encoding='utf-8')
        self.assertLess(html.index('id="startupGuard"'), html.index('</head>'))
        self.assertLess(html.index('naibaStartup.begin()'), html.index('src="/js/main.js'))

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_startup_faults(self):
        result = subprocess.run(['node', '--experimental-vm-modules', 'tests/frontend_startup.cjs'],
                                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
