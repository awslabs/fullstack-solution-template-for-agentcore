# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A cancel request stops the agent running for the same user and session."""

import asyncio
import importlib
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_CASES = {
    "strands-single-agent": (
        "basic_agent",
        {"runtimeSessionId": "s1", "action": "cancel", "message": "shown"},
    ),
    "agui-strands-agent": (
        "agent",
        {
            "threadId": "s1",
            "runId": "r1",
            "messages": [],
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {"action": "cancel", "message": "shown"},
        },
    ),
    "agui-pydantic-agent": (
        "agent",
        {
            "threadId": "s1",
            "runId": "r1",
            "messages": [],
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {"action": "cancel", "message": "shown"},
        },
    ),
}


# Each pattern has its own requirements; skip the ones not installed here.
_REQUIRES = {"agui-pydantic-agent": "pydantic_ai"}


@pytest.mark.parametrize("pattern", _CASES)
def test_cancel_request_cancels_running_agent(pattern, monkeypatch):
    if pattern in _REQUIRES:
        pytest.importorskip(_REQUIRES[pattern])
    module_name, payload = _CASES[pattern]
    pattern_dir = _ROOT / "patterns" / pattern
    with tempfile.TemporaryDirectory() as tmp:
        # The container copies tools/ to agentcore_tools/; do the same here.
        (Path(tmp) / "agentcore_tools").symlink_to(_ROOT / "tools")
        for path in (tmp, str(pattern_dir.parent), str(pattern_dir)):
            monkeypatch.syspath_prepend(path)
        for name in list(sys.modules):
            if name in (module_name, "tools", "utils") or name.startswith(
                ("tools.", "utils.")
            ):
                monkeypatch.delitem(sys.modules, name)
        module = importlib.import_module(module_name)
        monkeypatch.setattr(module, "extract_user_id_from_context", lambda _: "u1")

        cancelled = []
        mine = SimpleNamespace(cancel=lambda **kw: cancelled.append(("u1", kw)))
        other = SimpleNamespace(cancel=lambda **kw: cancelled.append(("u2", kw)))
        monkeypatch.setitem(module.running, ("u1", "s1"), mine)
        monkeypatch.setitem(module.running, ("u2", "s1"), other)

        async def run():
            return [e async for e in module.invocations(payload, None)]

        asyncio.run(run())
        assert cancelled == [("u1", {"message": "shown"})]


@pytest.mark.parametrize("message", [None, "", 5])
def test_cancel_without_usable_text_is_plain(message, monkeypatch):
    monkeypatch.syspath_prepend(str(_ROOT / "patterns"))
    from utils.run_cancellation import cancel_run, running

    calls = []
    running[("u", "s")] = SimpleNamespace(cancel=lambda **kw: calls.append(kw))
    try:
        cancel_run("u", "s", message)
    finally:
        running.pop(("u", "s"))
    assert calls == [{}]
