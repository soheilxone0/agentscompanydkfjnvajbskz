"""Verify a wheel contains runtime assets, without downloading dependencies."""
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile


def test_bundled_guide_is_generated_from_source():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(root / 'scripts/build_guide.py'), '--check'],
                            cwd=root, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr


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
        for rel in ('ai_company/ui/company-illustration.jpg', 'ai_company/ui/app.js',
                    'ai_company/runtime/workspace_agents.py', 'ai_company/runtime/company_service.py',
                    'ai_company/core/collaboration.py', 'ai_company/core/db.py', 'ai_company/api/app.py',
                    'ai_company/org/staffing.py', 'ai_company/org/evolution.py', 'ai_company/strategies.py',
                    'ai_company/core/providers.py', 'ai_company/core/model_network.py', 'ai_company/core/network_diagnostics.py',
                    'ai_company/core/native_apps.py', 'ai_company/core/native_installer.py',
                    'ai_company/core/github_tools.py', 'ai_company/api/native_apps.py', 'ai_company/native/blender_scene.py',
                    'ai_company/org/departments.py', 'ai_company/runtime/departmental.py',
                    'ai_company/core/document_study.py', 'ai_company/core/document_analysis.py',
                    'ai_company/api/document_study.py', 'ai_company/ui/guide.html',
                    'ai_company/windows_launcher.py'):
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
    intake = client.post('/api/ceo/document', data={'workflow_mode': 'departmental', 'execution_mode': 'local'},
                         files={'file': ('brief.txt', b'A valid founder document for the installed package.', 'text/plain')})
    assert intake.status_code == 200, intake.text
    assert intake.json()['project']['metadata']['ceo_intake']['autonomous_roles_authorized'] is True
    assert intake.json()['project']['metadata']['workflow_mode'] == 'departmental'
    assert intake.json()['run']['status'] == 'running'
    doc = client.post('/api/knowledge/text', json={'title': 'Wheel source', 'text': 'A private research source.',
                                                   'scope': 'agent:researcher'}).json()['document']
    study = client.post('/api/document-studies', json={'doc_id': doc['doc_id'], 'agent_id': 'researcher'})
    assert study.status_code == 200, study.text
    sid = study.json()['study']['study_id']
    assert client.post(f'/api/document-studies/{sid}/advance', json={'max_calls': 1}).status_code == 200
    assert client.get(f'/api/document-studies/{sid}').status_code == 200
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
        required = {'.env.example', 'Dockerfile', 'docker-compose.yml', 'requirements.txt', 'requirements-windows.txt',
                    'packaging/windows.spec', 'packaging/licenses/python-3.11-LICENSE.txt',
                    'docs/README.fa.md', 'docs/openagents-integration.md', 'docs/acceptance-report.md',
                    'docs/native-apps.md', 'docs/setup-windows-linux-gb10.fa.md', 'docs/windows-desktop.fa.md',
                    'docs/windows-release-notes.fa.md', 'scripts/build_guide.py', 'scripts/windows_notices.py',
                    'scripts/windows_entry.py', 'scripts/package_windows.py', 'tests/test_windows_launcher.py',
                    'tests/test_windows_packaging.py', 'tests/windows_exe_smoke.py',
                    'docs/evidence/qwen15-workspace-pilot.json', 'docs/evidence/qwen15-reflection-probe.json',
                    'scripts/workspace_real_pilot.py', 'agents/ceo.yaml', 'tests/conftest.py',
                    'tests/browser_model_settings.cjs', 'tests/browser_document_workflow.cjs',
                    'tests/browser_tools_models.cjs', 'tests/test_native_apps.py', 'tests/test_github_discovery.py',
                    'tests/test_model_discovery.py', 'tests/test_network_diagnostics.py', 'tests/test_network_auto_proxy.py',
                    'tests/model_proxy_stubs.py', 'tests/live_workspace_document_smoke.py',
                    'tests/live_workspace_founder_smoke.py', 'tests/test_document_intake.py',
                    'tests/test_departmental.py', 'tests/test_departmental_intake.py', 'tests/test_large_documents.py',
                    'tests/test_document_study.py', 'tests/test_founder_document_processing.py',
                    'tests/test_founder_rooms.py', 'tests/browser_departmental.cjs',
                    'tests/browser_recovery_layout.cjs', 'tests/test_readiness_diagnostics.py',
                    'tests/jsdom_ui_harness.cjs', 'tests/ui_media_console.cjs',
                    'tests/ui_harness_selftest.cjs', 'tests/ui_knowledge_upload.cjs',
                    'tests/test_model_funding.py', 'tests/test_project_stop_ui_contract.py',
                    'integrations/openagents/patches/workspace-agent-replies.patch'}
        assert required <= members.keys()
        for rel in ('docs/README.fa.md', 'docs/acceptance-report.md', 'docs/testing.md',
                    'docs/operations.md', 'docs/api.md', 'docs/native-apps.md',
                    'docs/setup-windows-linux-gb10.fa.md', 'scripts/build_guide.py', 'scripts/workspace_real_pilot.py'):
            assert archive.extractfile(members[rel]).read() == (root / rel).read_bytes()
        assert not any(p.startswith(('data/', 'openagents_workspace/')) or
                       p.endswith(('.gguf', '.db', '.db-wal', '.db-shm', '.vault.key', '/.env'))
                       for p in members)
