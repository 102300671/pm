#!/usr/bin/env python3
"""One-click desktop build (PyInstaller).

注意：PyInstaller 不能跨平台打包——Windows 的 .exe 必须在 Windows 上执行本脚本。
    python packaging/build_exe.py            # onedir，产物 dist/PMS-GUI/
    python packaging/build_exe.py --onefile  # 单文件，产物 dist/PMS-GUI.exe
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ONEFILE = '--onefile' in sys.argv

env = dict(os.environ)
env['PMS_ONEFILE'] = '1' if ONEFILE else '0'

cmd = [
    sys.executable, '-m', 'PyInstaller',
    '--noconfirm', '--clean',
    str(ROOT / 'packaging' / 'pms_gui.spec'),
]
print('[build]', ' '.join(cmd))
subprocess.check_call(cmd, cwd=str(ROOT), env=env)

dist = ROOT / 'dist'
if ONEFILE:
    target = dist / ('PMS-GUI.exe' if os.name == 'nt' else 'PMS-GUI')
else:
    target = dist / 'PMS-GUI' / ('PMS-GUI.exe' if os.name == 'nt' else 'PMS-GUI')
print('[build] done:', target)
if target.exists():
    if target.is_file():
        print('[build] size: %.1f MB' % (target.stat().st_size / 1024 / 1024))
    else:
        total = sum(p.stat().st_size for p in target.rglob('*') if p.is_file())
        print('[build] directory size: %.1f MB' % (total / 1024 / 1024))
else:
    print('[build] target not found, check dist/')
    sys.exit(1)