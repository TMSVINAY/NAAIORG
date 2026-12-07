import pytest

from app.opencode.fake import FakeOpenCode


@pytest.mark.asyncio
async def test_fake_session_lifecycle():
    oc = FakeOpenCode()
    s = await oc.create_session("t", "/tmp", agent="backend-developer")
    assert s["id"].startswith("ses_fake_")
    await oc.prompt(s["id"], "hello")
    assert oc.prompts == [(s["id"], "hello")]
    await oc.delete_session(s["id"])
    assert s["id"] not in oc.sessions
    await oc.aclose()