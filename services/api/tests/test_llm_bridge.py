"""ProofOS AI via the iTechSmart bridge: no key needed, and answers are labelled by what REALLY served them."""
import httpx
import pytest

from app.services import llm
from app.services.llm import AiUnavailable, OpenAICompatClient


def _client(handler):
    return OpenAICompatClient(base_url="http://bridge:8089/v1", api_key="", model="nvidia/nemotron-3.5-super-vl-120b-a12b",
                              provider="bridge", transport=httpx.MockTransport(handler))


def _reply(backend):
    return {"choices": [{"message": {"content": " hello "}}], "x_bridge": {"backend": backend, "served_by_nvidia": backend == "nvidia"}}


def test_bridge_is_configured_without_a_key_and_sends_no_auth_header():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers.get("authorization")
        seen["url"] = str(req.url)
        return httpx.Response(200, json=_reply("nvidia"))
    c = _client(handler)
    assert c.is_configured() is True
    assert c.chat([{"role": "user", "content": "hi"}]) == "hello"
    assert seen["auth"] is None and seen["url"] == "http://bridge:8089/v1/chat/completions"


def test_label_is_nemotron_only_when_nvidia_served_it():
    c = _client(lambda r: httpx.Response(200, json=_reply("nvidia")))
    c.chat([{"role": "user", "content": "hi"}])
    assert c.identity() == {"engine": "nemotron-via-bridge", "model": "nvidia/nemotron-3.5-super-vl-120b-a12b"}


def test_the_bridge_is_told_not_to_use_a_stand_in_model():
    import json

    sent = []

    def handler(req: httpx.Request):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=_reply("nvidia"))
    _client(handler).chat([{"role": "user", "content": "hi"}])
    list(_client(handler).chat_stream([{"role": "user", "content": "hi"}]))
    assert [b["no_fallback"] for b in sent] == [True, True]


@pytest.mark.parametrize("backend", ["omniroute", "opencode", "ollama", None])
def test_an_answer_from_a_stand_in_model_is_refused(backend):
    c = _client(lambda r: httpx.Response(200, json=_reply(backend)))
    with pytest.raises(AiUnavailable):
        c.chat([{"role": "user", "content": "hi"}])
    with pytest.raises(AiUnavailable):
        list(c.chat_stream([{"role": "user", "content": "hi"}]))


def test_stand_ins_can_be_allowed_and_are_then_labelled_truthfully(monkeypatch):
    monkeypatch.setattr(llm.settings, "ai_bridge_allow_fallback", True)
    c = _client(lambda r: httpx.Response(200, json=_reply("ollama")))
    assert c.chat([{"role": "user", "content": "hi"}]) == "hello"
    ident = c.identity()
    assert ident["engine"] == "bridge-fallback-ollama" and "not Nemotron" in ident["model"]


def test_the_bridge_is_told_how_long_we_will_wait():
    import json

    sent = {}

    def handler(req: httpx.Request):
        sent.update(json.loads(req.content))
        return httpx.Response(200, json=_reply("nvidia"))
    c = _client(handler)
    c.chat([{"role": "user", "content": "hi"}])
    assert sent["deadline_seconds"] == c.timeout - 5


@pytest.mark.parametrize("status,body,reason", [
    (413, {"error": {"message": "the request is 300,000 characters; the limit is 200,000. Nothing was sent."}}, "the limit is 200,000"),
    (503, {"error": {"message": "the AI is busy with other requests; try again shortly", "code": "busy"}}, "busy"),
    (502, None, "HTTP 502")])
def test_the_reason_the_bridge_gives_is_passed_on(status, body, reason):
    c = _client(lambda r: httpx.Response(status, json=body) if body else httpx.Response(status, text="bad gateway"))
    with pytest.raises(AiUnavailable, match=reason):
        c.chat([{"role": "user", "content": "hi"}])
    with pytest.raises(AiUnavailable, match=reason):
        list(c.chat_stream([{"role": "user", "content": "hi"}]))


def test_a_long_script_reaches_the_model_whole(monkeypatch):
    from app.services import vybe

    seen = []
    monkeypatch.setattr(llm, "get_llm_client", lambda org_id=None: _client(lambda r: (seen.append(r.content.decode()), httpx.Response(200, json=_reply("nvidia")))[1]))
    vybe.transform_script("#" * 45000 + "LAST-LINE", "explain", "linux")
    assert "LAST-LINE" in seen[0]


def test_other_providers_are_not_sent_the_flag():
    import json

    seen = {}

    def handler(req: httpx.Request):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    OpenAICompatClient(base_url="http://x/v1", api_key="k", model="m", provider="openai", transport=httpx.MockTransport(handler)).chat([{"role": "user", "content": "hi"}])
    assert "no_fallback" not in seen and "deadline_seconds" not in seen


def test_other_providers_unchanged():
    c = OpenAICompatClient(base_url="http://x/v1", api_key="k", model="m", provider="omniroute")
    assert c.identity() == {"engine": "omniroute", "model": "m"}
    assert OpenAICompatClient(base_url="http://x/v1", api_key="", provider="omniroute").is_configured() is False   # keyless still NOT ok elsewhere
