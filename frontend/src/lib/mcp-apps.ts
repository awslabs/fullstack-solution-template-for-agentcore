// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type {
  McpUiHostContext,
  McpUiResourceCsp,
  McpUiResourcePermissions,
} from "@modelcontextprotocol/ext-apps/app-bridge"
import type { StreamEvent } from "@/lib/agentcore-client/types"

// No allow-same-origin: the page gets an opaque origin, away from the chat's cookies and tokens.
export const IFRAME_SANDBOX = "allow-scripts"

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v)

/** The stream event for a tool call that has a page, or null if the agent's data is malformed. */
export function toUiResourceEvent(c: unknown): StreamEvent | null {
  if (
    !isRecord(c) ||
    typeof c.resourceUri !== "string" ||
    typeof c.serverId !== "string" ||
    typeof c.toolCallId !== "string" ||
    !isRecord(c.result)
  )
    return null
  const toolInput = isRecord(c.toolInput) ? c.toolInput : {}
  return {
    type: "ui_resource",
    toolUseId: c.toolCallId,
    ui: { resourceUri: c.resourceUri, serverId: c.serverId, toolInput, result: c.result },
  }
}

export interface McpPage {
  html: string
  csp?: McpUiResourceCsp
  permissions?: McpUiResourcePermissions
}

/** First content of a `resources/read` result: HTML as text or base64, plus `_meta.ui`. */
export function parsePage(result: unknown): McpPage {
  const first = (
    result as
      | { contents?: { text?: string; blob?: string; _meta?: { ui?: Partial<McpPage> } }[] }
      | undefined
  )?.contents?.[0]
  const html: unknown =
    first?.text ??
    (typeof first?.blob === "string" &&
      new TextDecoder().decode(Uint8Array.from(atob(first.blob), c => c.charCodeAt(0))))
  if (typeof html !== "string") throw new Error("The page has no content.")
  const ui = first?._meta?.ui
  return { html, csp: ui?.csp, permissions: ui?.permissions }
}

// Only well-formed https origins (optional leading wildcard label, optional port).
const ORIGIN_RE = /^https:\/\/(\*\.)?[a-z0-9.-]+(:\d+)?$/

function origins(domains: unknown): string[] {
  const list = Array.isArray(domains) ? domains : []
  return list.filter((d): d is string => typeof d === "string" && ORIGIN_RE.test(d.toLowerCase()))
}

/** CSP from the origins the page declared: it can load and connect only to those. */
export function buildCsp(csp?: McpUiResourceCsp): string {
  const list = (extra: unknown, ...fixed: string[]) => [...fixed, ...origins(extra)].join(" ")
  const only = (domains: unknown) => list(domains) || "'none'"
  return [
    "default-src 'none'",
    `script-src ${list(csp?.resourceDomains, "'unsafe-inline'")}`,
    `style-src ${list(csp?.resourceDomains, "'unsafe-inline'")}`,
    `img-src ${list(csp?.resourceDomains, "data:", "blob:")}`,
    `font-src ${list(csp?.resourceDomains, "data:")}`,
    `media-src ${list(csp?.resourceDomains, "data:", "blob:")}`,
    `connect-src ${only(csp?.connectDomains)}`,
    `frame-src ${only(csp?.frameDomains)}`,
    `base-uri ${only(csp?.baseUriDomains)}`,
    "object-src 'none'",
    "form-action 'none'",
  ].join("; ")
}

/** The CSP goes first, before any markup the page controls. */
export function buildSrcdoc(page: McpPage): string {
  // Origins are validated by ORIGIN_RE, so only the quote needs escaping in the attribute.
  const policy = buildCsp(page.csp).replace(/"/g, "&quot;")
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy}">${page.html}`
}

// MCP Apps style variable -> FAST theme token (globals.css; `.dark` switches the values).
const STYLE_TOKENS: Record<string, string> = {
  "--color-background-primary": "--background",
  "--color-background-secondary": "--muted",
  "--color-background-tertiary": "--accent",
  "--color-text-primary": "--foreground",
  "--color-text-secondary": "--muted-foreground",
  "--color-text-danger": "--destructive",
  "--color-border-primary": "--border",
  "--color-ring-primary": "--ring",
  "--font-sans": "--font-geist-sans",
  "--font-mono": "--font-geist-mono",
  "--border-radius-md": "--radius",
}

/** FAST's current theme and style variables, for pages that support MCP Apps styling. */
export function hostTheme(): McpUiHostContext {
  const root = document.documentElement
  const computed = getComputedStyle(root)
  const variables = Object.fromEntries(
    Object.entries(STYLE_TOKENS).map(([key, token]) => [
      key,
      computed.getPropertyValue(token).trim(),
    ])
  )
  return {
    theme: root.classList.contains("dark") ? "dark" : "light",
    styles: { variables: variables as NonNullable<McpUiHostContext["styles"]>["variables"] },
  }
}
