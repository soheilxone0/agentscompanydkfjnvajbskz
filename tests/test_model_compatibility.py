from __future__ import annotations

import json

import pytest

import ai_company.core.llm as module


@pytest.mark.asyncio
async def test_openai_compatible_local_server_learns_json_mode_is_unsupported(monkeypatch):
    requests = []

    class Response:
        def __init__(self, status, payload):
            self.status_code = status
            self._payload = payload
            self.content = json.dumps(payload).encode()

        def json(self):
            return self._payload

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _url, *, headers, json):
            requests.append(json.copy())
            if len(requests) == 1:
                return Response(400, {"error": {"message": "Unsupported parameter: response_format"}})
            return Response(200, {"choices": [{"message": {"content": '{"ready":true}'}}],
                                   "usage": {"prompt_tokens": 4, "completion_tokens": 2}})

    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    llm = module.OpenAICompatibleLLM("local-test", "http://127.0.0.1:1234/v1")
    first = await llm.chat([{"role": "user", "content": "Return JSON"}], json_mode=True)
    second = await llm.chat([{"role": "user", "content": "Return JSON"}], json_mode=True)

    assert first.text == second.text == '{"ready":true}'
    assert first.error == second.error == ""
    assert "response_format" in requests[0]
    assert "response_format" not in requests[1]
    assert "response_format" not in requests[2]
    assert llm._supports_json_mode is False
