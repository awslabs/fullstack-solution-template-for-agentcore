# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Tests for the QR code example MCP server (gateway/tools/qr_code)."""

import base64
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("qrcode")
pytest.importorskip("mcp")

_path = Path(__file__).parents[2] / "gateway" / "tools" / "qr_code" / "server.py"
_spec = importlib.util.spec_from_file_location("qr_code_server", _path)
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)


def test_generate_qr_returns_svg_in_structured_content_only():
    result = server.generate_qr("https://aws.amazon.com")
    svg = base64.b64decode(result.structuredContent["svg"])
    assert svg.startswith(b"<svg")
    assert [c.text for c in result.content] == ["QR code for: https://aws.amazon.com"]


def test_error_correction_changes_the_code():
    low = server.render_qr("hello", "L").structuredContent
    high = server.render_qr("hello", "H").structuredContent
    assert low["svg"] != high["svg"] and high["errorCorrection"] == "H"


def test_tools_and_page_declaration():
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert tools["generate_qr"].meta["ui"]["resourceUri"] == server.VIEW_URI
    assert tools["render_qr"].meta["ui"]["visibility"] == ["app"]
    assert "ui/initialize" in server.view()
