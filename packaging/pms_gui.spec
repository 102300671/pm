# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（Windows / Linux / macOS 通用）

用法：
    pyinstaller --noconfirm packaging/pms_gui.spec
    PMS_ONEFILE=1 pyinstaller --noconfirm packaging/pms_gui.spec

Windows 上产物为 dist/PMS-GUI/PMS-GUI.exe（onedir）或 dist/PMS-GUI.exe（onefile）。
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))
ONEFILE = os.environ.get('PMS_ONEFILE') == '1'
ICON = os.path.join(ROOT, 'packaging', 'pms.ico')

hiddenimports = [
    'src.gui_qt',
    'src.webapp',
    'src.services.auth_service',
    'src.services.patient_service',
    'src.services.monitor_service',
    'src.services.report_service',
    'src.services.print_service',
    'src.models.patient_dao',
    'src.models.threshold_dao',
    'src.models.log_dao',
    'src.models.alarm_dao',
    'src.utils.db',
    'src.utils.security',
]

a = Analysis(
    [os.path.join(ROOT, 'packaging', 'entry_gui.py')],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=['pytest', 'pytest_asyncio'],
    noarchive=False,
)
pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='PMS-GUI',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='PMS-GUI',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name='PMS-GUI',
    )