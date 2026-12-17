"""Recorded checks for the pilot helper are not a real-model acceptance test."""
from copy import deepcopy

import pytest

from scripts.workspace_real_pilot import provenance_summary


TEAM = ['business_strategist', 'researcher', 'product_manager', 'financial_analyst', 'qa_reviewer']


def valid_evidence():
    report = {
        'project': {
            'team': ['ceo', *TEAM],
            'usage': {'turns': 6},
            'metadata': {
                'execution_mode': 'workspace_agents_preview',
                'team_selection_source': 'ceo',
                'ceo_proposed_team': TEAM,
                'workspace_runtime': {'simulated_plan': False, 'channel': 'test-channel', 'run_id': 'test-run'},
            },
        },
        'usage': {'calls': 6, 'simulated_calls': 0, 'unknown_provider_calls': 0,
                  'incomplete_calls': 0, 'records': []},
    }
    messages = [{'sender_kind': 'agent', 'sender_id': agent,
                 'metadata': {'simulated': False, 'provider': 'openai-compatible',
                              'source': 'workspace_agents_preview'}} for agent in TEAM]
    return report, messages


@pytest.mark.parametrize('change', [
    'missing_call', 'unknown_provider', 'incomplete_call', 'old_server', 'missing_turns',
    'inconsistent_count', 'simulated_usage', 'simulated_message', 'unknown_message',
    'simulated_plan', 'missing_plan_flag', 'founder_staffed', 'policy_staffed',
    'fewer_speakers', 'not_workspace',
])
def test_pilot_fails_closed_on_missing_or_contradictory_recorded_conditions(change):
    report, messages = valid_evidence()
    usage, project, meta = report['usage'], report['project'], report['project']['metadata']
    if change == 'missing_call': usage['calls'] = 5
    if change == 'unknown_provider': usage['unknown_provider_calls'] = 1
    if change == 'incomplete_call': usage['incomplete_calls'] = 1
    if change == 'old_server': del usage['incomplete_calls']
    if change == 'missing_turns': del project['usage']['turns']
    if change == 'inconsistent_count': usage['simulated_calls'] = 100
    if change == 'simulated_usage': usage['simulated_calls'] = 1  # all-call aggregate, even off-page
    if change == 'simulated_message': messages[0]['metadata']['provider'] = 'mock'
    if change == 'unknown_message': del messages[0]['metadata']['simulated']
    if change == 'simulated_plan': meta['workspace_runtime']['simulated_plan'] = True
    if change == 'missing_plan_flag': del meta['workspace_runtime']['simulated_plan']
    if change == 'founder_staffed': meta['team_selection_source'] = 'founder'
    if change == 'policy_staffed': meta['ceo_proposed_team'] = TEAM[:4]
    if change == 'fewer_speakers': messages.pop()
    if change == 'not_workspace': del meta['workspace_runtime']['channel']
    result = provenance_summary(deepcopy(report), messages)
    assert result['necessary_recorded_checks_passed'] is False
    assert result['acceptance_requires_human_review'] is True


def test_pilot_can_only_flag_eligibility_not_verify_authenticity_or_quality():
    report, messages = valid_evidence()
    # An extra recorded call makes this consistency check pass even if a
    # different call was never recorded; it is explicitly not proof of coverage.
    report['usage']['calls'] = 7
    result = provenance_summary(report, messages)
    assert result['necessary_recorded_checks_passed'] is True
    assert result['recorded_usage_consistent'] is True
    assert result['ceo_selected_specialists'] == sorted(TEAM)
    assert result['acceptance_requires_human_review'] is True


def test_observer_timeout_saves_partial_evidence_without_cancelling(monkeypatch, tmp_path):
    import json
    import sys
    from scripts import workspace_real_pilot as pilot

    project = {'project_id': 'proj-test', 'status': 'running', 'usage': {'turns': 1}, 'metadata': {}}
    report = {'project': project, 'usage': {}}
    posts = []

    class Response:
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return self.data

    class Client:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, path, **kwargs):
            if path == '/api/config': return Response({'simulated': False})
            if path == '/api/openagents/workspace/status': return Response({'autonomous_workspace_agents': True})
            if path.endswith('/messages'): return Response({'messages': []})
            return Response(report)
        def post(self, path, **kwargs):
            posts.append(path)
            return Response({'project': project})

    times = iter([0, 0, 2])
    monkeypatch.setenv('COMPANY_FOUNDER_TOKEN', 'unit-test-only')
    monkeypatch.setattr(pilot.httpx, 'Client', Client)
    monkeypatch.setattr(pilot.time, 'monotonic', lambda: next(times))
    monkeypatch.setattr(pilot.time, 'sleep', lambda _: None)
    output = tmp_path / 'partial.json'
    monkeypatch.setattr(sys, 'argv', ['workspace_real_pilot.py', '--wait-seconds', '1', '--output', str(output)])
    assert pilot.main() == 2
    evidence = json.loads(output.read_text())
    assert evidence['report']['project']['status'] == 'running'
    assert evidence['structural_summary']['observation_timed_out'] is True
    assert output.stat().st_mode & 0o777 == 0o600
    assert posts == ['/api/projects']  # observation never cancels the project


def test_observer_can_attach_to_existing_project_without_creating_or_cancelling(monkeypatch, tmp_path):
    import json
    import sys
    from scripts import workspace_real_pilot as pilot

    project = {'project_id': 'proj_123456789a', 'status': 'running', 'usage': {'turns': 1}, 'metadata': {}}
    report = {'project': project, 'usage': {}}
    paths, posts = [], []

    class Response:
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return self.data

    class Client:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, path, **kwargs):
            paths.append(path)
            if path == '/api/config': return Response({'simulated': False})
            if path == '/api/openagents/workspace/status': return Response({'autonomous_workspace_agents': True})
            if path.endswith('/messages'): return Response({'messages': []})
            return Response(report)
        def post(self, path, **kwargs):
            posts.append(path)
            raise AssertionError('attaching an observer must not create or cancel a run')

    times = iter([0, 0, 2])
    monkeypatch.setenv('COMPANY_FOUNDER_TOKEN', 'unit-test-only')
    monkeypatch.setattr(pilot.httpx, 'Client', Client)
    monkeypatch.setattr(pilot.time, 'monotonic', lambda: next(times))
    monkeypatch.setattr(pilot.time, 'sleep', lambda _: None)
    output = tmp_path / 'attached.json'
    monkeypatch.setattr(sys, 'argv', ['workspace_real_pilot.py', '--project-id', project['project_id'],
                                     '--wait-seconds', '1', '--output', str(output)])
    assert pilot.main() == 2
    assert json.loads(output.read_text())['report']['project']['project_id'] == project['project_id']
    assert not posts
    assert f"/api/projects/{project['project_id']}/messages" in paths


@pytest.mark.parametrize('project_id', ['', '../projects', 'proj_1234567890?x=1', 'proj_123'])
def test_observer_rejects_malformed_project_id_without_network(monkeypatch, project_id):
    import sys
    from scripts import workspace_real_pilot as pilot

    def unexpected_network(*args, **kwargs):
        raise AssertionError('invalid IDs must be rejected before network activity')

    monkeypatch.setenv('COMPANY_FOUNDER_TOKEN', 'unit-test-only')
    monkeypatch.setattr(pilot.httpx, 'Client', unexpected_network)
    monkeypatch.setattr(sys, 'argv', ['workspace_real_pilot.py', '--project-id', project_id])
    with pytest.raises(SystemExit) as exc:
        pilot.main()
    assert exc.value.code == 2
