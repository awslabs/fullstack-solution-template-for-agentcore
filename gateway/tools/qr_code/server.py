# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""MCP server that generates QR codes and shows them in an MCP Apps page. See docs/MCP_APPS.md."""

import base64
import os
from pathlib import Path
from typing import Annotated, Literal

import qrcode
import qrcode.image.svg
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import Field

VIEW_URI = "ui://qr-code/view.html"

mcp = FastMCP(
    "qr-code",
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "8000")),
    stateless_http=True,
    json_response=True,
)

Text = Annotated[str, Field(min_length=1, max_length=1000)]
Level = Literal["L", "M", "Q", "H"]
LEVELS = {
    "L": qrcode.constants.ERROR_CORRECT_L,
    "M": qrcode.constants.ERROR_CORRECT_M,
    "Q": qrcode.constants.ERROR_CORRECT_Q,
    "H": qrcode.constants.ERROR_CORRECT_H,
}


def _qr(text: str, error_correction: Level) -> CallToolResult:
    """The QR code as an SVG image in structuredContent; the model only reads the text."""
    code = qrcode.QRCode(error_correction=LEVELS[error_correction], border=2)
    code.add_data(text)
    code.make(fit=True)
    svg = code.make_image(image_factory=qrcode.image.svg.SvgPathImage).to_string()
    return CallToolResult(
        content=[TextContent(type="text", text=f"QR code for: {text}")],
        structuredContent={
            "text": text,
            "errorCorrection": error_correction,
            "svg": base64.b64encode(svg).decode(),
        },
    )


@mcp.tool(meta={"ui": {"resourceUri": VIEW_URI}})
def generate_qr(text: Text, error_correction: Level = "M") -> CallToolResult:
    """Generate a QR code from text or a URL and show it to the user.

    error_correction is the damage the code survives: L 7%, M 15%, Q 25%, H 30%.
    """
    return _qr(text, error_correction)


@mcp.tool(meta={"ui": {"visibility": ["app"]}})
def render_qr(text: Text, error_correction: Level) -> CallToolResult:
    """App only: the same QR code at another error correction level. Called by the page."""
    return _qr(text, error_correction)


@mcp.resource(VIEW_URI, mime_type="text/html;profile=mcp-app", meta={"ui": {}})
def view() -> str:
    return (Path(__file__).parent / "view.html").read_text()


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
