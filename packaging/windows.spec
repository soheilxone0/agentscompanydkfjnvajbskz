# PyInstaller single-file desktop build. Build on Windows x64; PyInstaller is
# not a cross-compiler. Create build/windows-notices first with the notice script.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

ROOT = Path(SPECPATH).parent.resolve()
NOTICE = ROOT / 'build' / 'windows-notices' / 'THIRD-PARTY-NOTICES.txt'
if not NOTICE.is_file():
    raise SystemExit('Run python scripts/windows_notices.py before building.')

datas = [
    (str(ROOT / 'ai_company' / 'ui'), 'ai_company/ui'),
    (str(ROOT / 'knowledge' / 'seed'), 'knowledge/seed'),
    (str(ROOT / 'ai_company' / 'native' / 'blender_scene.py'), 'ai_company/native'),
    (str(ROOT / 'integrations' / 'openagents' / 'network' / 'mods' / 'company_bridge'),
     'integrations/openagents/network/mods/company_bridge'),
    (str(ROOT / 'LICENSE'), 'ai_company/ui/licenses'),
    (str(NOTICE), 'ai_company/ui/licenses'),
]
datas += collect_data_files('docx') + collect_data_files('pypdf') + collect_data_files('certifi')
datas += copy_metadata('openagents')

analysis = Analysis(
    [str(ROOT / 'scripts' / 'windows_entry.py')],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=['uvicorn.loops.asyncio', 'uvicorn.protocols.http.h11_impl',
                   'uvicorn.lifespan.on', 'uvicorn.logging', 'socksio',
                   'openagents.client.workspace_client'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'numpy', 'pandas', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'tkinter'],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name='Ravinqa-Windows-x64',
    debug=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
