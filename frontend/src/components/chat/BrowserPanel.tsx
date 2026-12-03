"use client"

import { lazy, Suspense, useEffect, useState } from "react"
import { ChevronRight, Monitor } from "lucide-react"
import type { MessageSegment } from "./types"

// Loaded on demand: the live view pulls in the DCV client and Cloudscape.
const BrowserLiveView = lazy(() => import("./BrowserLiveView"))

// Remote size must match VIEWPORT in patterns/strands-browser-agent/browser.py.
const VIEWPORT = { width: 1380, height: 720 }

// Last action plus the most recent URL any browser call carried, e.g. "navigate · example.com".
function statusLine(segments: MessageSegment[]): string {
  const inputs = segments.flatMap(s => (s.type === "tool" ? [s.toolCall.input] : []))
  const action = inputs[inputs.length - 1]?.match(/"type"\s*:\s*"(\w+)"/)?.[1]
  const url = [...inputs]
    .reverse()
    .map(i => i.match(/"url"\s*:\s*"([^"]+)"/)?.[1])
    .find(Boolean)
    ?.replace(/^https?:\/\//, "")
    .replace(/\/$/, "")
  return [action, url].filter(Boolean).join(" · ") || "Starting session"
}

interface Props {
  url?: string
  isStreaming: boolean
  segments?: MessageSegment[]
}

// Side panel beside the chat. Opens with the turn's live view URL, shows "Session ended"
// for 1.5 s when the turn ends or is stopped, then closes.
export function BrowserPanel({ url, isStreaming, segments = [] }: Props) {
  const [phase, setPhase] = useState<"hidden" | "live" | "ended">("hidden")
  const [collapsed, setCollapsed] = useState(false)
  const [announce, setAnnounce] = useState("")

  useEffect(() => {
    if (isStreaming && url) {
      setPhase("live")
      setCollapsed(false)
      setAnnounce("Browser started")
    } else if (!isStreaming) {
      setPhase(p => (p === "live" ? "ended" : p))
    }
  }, [isStreaming, url])

  useEffect(() => {
    if (phase !== "ended") return
    setAnnounce("Browser session ended")
    const t = setTimeout(() => setPhase("hidden"), 1500)
    return () => clearTimeout(t)
  }, [phase])

  const visible = phase !== "hidden" && !!url
  const width = !visible ? "w-0" : collapsed ? "w-9" : "w-[max(360px,40%)] max-w-[calc(100%-480px)]"
  const dot = (
    <span
      aria-hidden
      className={`inline-block size-2 rounded-full ${phase === "live" ? "bg-green-500 animate-pulse motion-reduce:animate-none" : "bg-muted-foreground"}`}
    />
  )

  return (
    <>
      <aside
        aria-label="Live browser"
        className={`relative flex-none overflow-hidden bg-background text-foreground transition-[width] duration-300 motion-reduce:transition-none ${width} ${visible ? "border-l border-border" : ""}`}
      >
        {visible && (
          <div className={collapsed ? "invisible" : "h-full"}>
            <div className="flex h-full min-w-[360px] flex-col gap-1 p-2">
              <div className="flex items-center justify-between text-xs">
                <span className="flex items-center gap-2 font-medium">{dot}Live browser</span>
                <button
                  aria-label="Collapse browser panel"
                  aria-expanded
                  onClick={() => setCollapsed(true)}
                  className="rounded p-1 hover:bg-accent"
                >
                  <ChevronRight size={14} />
                </button>
              </div>
              <div
                className="relative overflow-hidden rounded border border-border bg-muted"
                style={{ aspectRatio: `${VIEWPORT.width} / ${VIEWPORT.height}` }}
              >
                <Suspense fallback={null}>
                  <BrowserLiveView
                    signedUrl={url}
                    remoteWidth={VIEWPORT.width}
                    remoteHeight={VIEWPORT.height}
                  />
                </Suspense>
                {phase === "ended" && (
                  <div className="absolute inset-0 flex items-center justify-center bg-background/80 text-sm">
                    Session ended
                  </div>
                )}
              </div>
              <div className="truncate text-xs text-muted-foreground">
                {phase === "ended" ? "Session ended" : statusLine(segments)}
              </div>
            </div>
          </div>
        )}
        {visible && collapsed && (
          <button
            aria-label="Expand browser panel"
            aria-expanded={false}
            onClick={() => setCollapsed(false)}
            className="absolute inset-0 flex flex-col items-center gap-2 pt-3 hover:bg-accent"
          >
            <Monitor size={16} />
            {dot}
          </button>
        )}
      </aside>
      <div role="status" aria-live="polite" className="sr-only">
        {announce}
      </div>
    </>
  )
}
