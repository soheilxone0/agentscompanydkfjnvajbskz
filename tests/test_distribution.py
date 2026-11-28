"""Verify a wheel contains runtime assets, without downloading dependencies."""
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile


def test_wheel_includes_ui_seeds_and_openagents_extensions(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
         str(root), '-w', str(tmp_path)],
        capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    wheels = list(tmp_path.glob('ai_company_os-*.whl'))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as wheel:
        paths = set(wheel.namelist())
        for rel in ('ai_company/ui/company-illustration.jpg', 'ai_company/runtime/workspace_agents.py',
                    'ai_company/runtime/company_service.py', 'ai_company/core/collaboration.py',
                    'ai_company/core/db.py', 'ai_company/api/app.py'):
            assert wheel.read(rel) == (root / rel).read_bytes()
    assert {
        'ai_company/ui/index.html', 'ai_company/ui/app.js', 'ai_company/ui/styles.css',
        'ai_company/ui/company-illustration.jpg', 'ai_company/ui/fonts/LICENSE-Vazirmatn.txt',
        'knowledge/seed/shared/company_handbook.md',
        'integrations/openagents/network/mods/company_bridge/mod.py',
        'integrations/openagents/network/mods/company_bridge/adapter.py',
        'integrations/openagents/patches/workspace-agent-replies.patch',
        'integrations/openagents/patches/workspace-company-ui.patch',
    } <= paths
    assert len([p for p in paths if p.startswith('knowledge/seed/') and p.endswith('.md')]) == 12
    assert not any(p.endswith(('.gguf', '.db', '.vault.key')) or p.endswith('/.env') for p in paths)

    # Exercise the installed distribution from outside the checkout. Dependencies
    # come from the current environment; this is not a fresh resolver test.
    target = tmp_path / 'installed'
    installed = subprocess.run(
        [sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-compile', '--target', str(target), str(wheels[0])],
        capture_output=True, text=True, timeout=90, cwd=tmp_path,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    env = os.environ.copy()
    env.pop('COMPANY_SEED_KNOWLEDGE', None)
    env.update(PYTHONPATH=str(target), WHEEL_TARGET=str(target),
               COMPANY_DATA_DIR=str(tmp_path / 'data'), COMPANY_AGENTS_DIR=str(tmp_path / 'agents'),
               COMPANY_LLM_PROVIDER='mock', COMPANY_EMBEDDING_PROVIDER='hashing',
               COMPANY_REQUIRE_FOUNDER_TOKEN='false', OPENAGENTS_ENABLED='false',
               OPENAGENTS_WORKSPACE_ENABLED='false', OPENAGENTS_WORKSPACE_AGENTS_ENABLED='false')
    smoke = subprocess.run([sys.executable, '-c', '''
import os
from pathlib import Path
import ai_company
from fastapi.testclient import TestClient
from ai_company.api.app import create_app
from ai_company.runtime.company_service import get_service

assert Path(ai_company.__file__).resolve().is_relative_to(Path(os.environ['WHEEL_TARGET']).resolve())
expected = {'ceo', 'business_strategist', 'researcher', 'product_manager', 'ux_designer',
            'software_architect', 'developer', 'copywriter', 'marketing_specialist',
            'financial_analyst', 'qa_reviewer', 'project_manager', 'legal_risk'}
with TestClient(create_app()) as client:
    assert client.get('/').status_code == 200
    response = client.get('/api/agents').json()
    assert response['count'] == 13
    assert {agent['agent_id'] for agent in response['agents']} == expected
    assert {path.stem for path in Path(os.environ['COMPANY_AGENTS_DIR']).glob('*.yaml')} == expected
    assert get_service().knowledge.seed_from_repo() == 12
'''], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45)
    assert smoke.returncode == 0, smoke.stdout + smoke.stderr


def test_sdist_includes_guides_and_self_hosting_files_without_runtime_data(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, '-c', 'import setuptools.build_meta,sys; setuptools.build_meta.build_sdist(sys.argv[1])', str(tmp_path)],
        cwd=root, capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    archives = list(tmp_path.glob('ai_company_os-*.tar.gz'))
    assert len(archives) == 1
    with tarfile.open(archives[0], 'r:gz') as archive:
        members = {name.split('/', 1)[1]: name for name in archive.getnames() if '/' in name}
        required = {'.env.example', 'Dockerfile', 'docker-compose.yml', 'requirements.txt',
                    'docs/README.fa.md', 'docs/openagents-integration.md', 'docs/acceptance-report.md',
                    'docs/evidence/qwen15-workspace-pilot.json', 'scripts/workspace_real_pilot.py',
                    'agents/ceo.yaml', 'tests/conftest.py', 'tests/browser_model_settings.cjs',
                    'integrations/openagents/patches/workspace-agent-replies.patch'}
        assert required <= members.keys()
        for rel in ('docs/README.fa.md', 'docs/acceptance-report.md', 'docs/testing.md',
                    'docs/operations.md', 'docs/api.md', 'scripts/workspace_real_pilot.py'):
            assert archive.extractfile(members[rel]).read() == (root / rel).read_bytes()
        assert not any(p.startswith(('data/', 'openagents_workspace/')) or
                       p.endswith(('.gguf', '.db', '.db-wal', '.db-shm', '.vault.key', '/.env'))
                       for p in members)
