// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

"use client"

import { useEffect, useRef, useState } from "react"
import type { AppBridge } from "@modelcontextprotocol/ext-apps/app-bridge"
import type { McpProxyRequest, UiResource } from "@/lib/agentcore-client/types"
import { IFRAME_SANDBOX, buildSrcdoc, hostTheme, parsePage, type McpPage } from "@/lib/mcp-apps"

const MAX_HEIGHT = 600

interface McpAppFrameProps {
  ui: UiResource
  toolName: string
  /** Runs an MCP request through the agent (`__proxiedMCPRequest`). */
  onProxy?: (request: McpProxyRequest) => Promise<unknown>
}

/** Renders the MCP Apps page of a tool call in a sandboxed iframe, bridged to the agent. */
export function McpAppFrame({ ui, toolName, onProxy }: McpAppFrameProps) {
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const [height, setHeight] = useState(160)
  const [page, setPage] = useState<McpPage | null>(null)
  const [error, setError] = useState<string | null>(null)

  // The bridge outlives renders, so it reads the latest prop through a ref.
  const latest = useRef(onProxy)
  latest.current = onProxy

  const proxy = (method: McpProxyRequest["method"], params?: Record<string, unknown>) => {
    if (!latest.current) return Promise.reject(new Error("No agent available for this request."))
    return latest.current({ serverId: ui.serverId, method, params })
  }

  useEffect(() => {
    let cancelled = false
    proxy("resources/read", { uri: ui.resourceUri })
      .then(result => !cancelled && setPage(parsePage(result)))
      .catch(() => !cancelled && setError("This page could not be loaded."))
    return () => {
      cancelled = true
    }
  }, [ui])

  useEffect(() => {
    const iframe = iframeRef.current
    if (!iframe || !page) return
    let cancelled = false
    let bridge: AppBridge | undefined
    let observer: MutationObserver | undefined
    let loads = 0

    void (async () => {
      const { AppBridge, PostMessageTransport, buildAllowAttribute } =
        await import("@modelcontextprotocol/ext-apps/app-bridge")
      const win = iframe.contentWindow
      if (cancelled || !win) return

      const b = new AppBridge(
        null,
        { name: "fast-chat", version: "1.0.0" },
        { serverTools: {}, serverResources: {} },
        { hostContext: hostTheme() }
      )
      bridge = b
      // The agent checks these against what the MCP server declares for pages.
      b.oncalltool = async params =>
        (await proxy("tools/call", params as Record<string, unknown>)) as never
      b.onreadresource = async params =>
        (await proxy("resources/read", params as Record<string, unknown>)) as never
      b.onsizechange = ({ height: h }) => {
        if (typeof h === "number") setHeight(Math.min(MAX_HEIGHT, Math.max(80, Math.round(h))))
      }
      b.oninitialized = () => {
        void b.sendToolInput({ arguments: ui.toolInput })
        void b.sendToolResult(ui.result as Parameters<AppBridge["sendToolResult"]>[0])
      }

      // Connect before the page loads: it may send ui/initialize while still parsing.
      await b.connect(new PostMessageTransport(win, win))
      if (cancelled) {
        void b.close()
        return
      }

      // Follow FAST's theme (the `dark` class on the root element).
      observer = new MutationObserver(() => b.setHostContext(hostTheme()))
      observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] })

      // CSP does not stop a page from navigating its own frame: any load after our
      // srcdoc replaces the frame. A navigation request may already have been sent before the frame is replaced.
      iframe.addEventListener("load", () => {
        if (++loads > 1) {
          setError("This page tried to open another address and was removed.")
          void b.close()
        }
      })

      iframe.allow = buildAllowAttribute(page.permissions)
      iframe.srcdoc = buildSrcdoc(page)
    })()

    return () => {
      cancelled = true
      observer?.disconnect()
      void bridge?.close()
    }
  }, [page])

  if (error)
    return (
      <div
        role="alert"
        className="mt-2 w-full rounded border border-gray-200 p-3 text-sm text-gray-600 dark:border-gray-700 dark:text-gray-300"
      >
        {error}
      </div>
    )
  if (!page) return null

  return (
    <iframe
      ref={iframeRef}
      title={`${toolName} app`}
      sandbox={IFRAME_SANDBOX}
      referrerPolicy="no-referrer"
      className="mt-2 block w-full rounded border"
      style={{ height }}
    />
  )
}
