"use client"

import { useEffect, useRef, useState } from "react"
import { ChatHeader } from "./ChatHeader"
import { ChatInput } from "./ChatInput"
import { ChatMessages } from "./ChatMessages"
import { Message, MessageSegment, ToolCall } from "./types"

import { useGlobal } from "@/app/context/GlobalContext"
import { AgentCoreClient } from "@/lib/agentcore-client"
import type { AgentPattern, McpProxyRequest } from "@/lib/agentcore-client"
import { submitFeedback } from "@/services/feedbackService"
import { useAuth } from "react-oidc-context"
import { useDefaultTool } from "@/hooks/useToolRenderer"
import { ToolCallDisplay } from "./ToolCallDisplay"
import { BrowserPanel } from "./BrowserPanel"

export default function ChatInterface() {
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [client, setClient] = useState<AgentCoreClient | null>(null)
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID())

  const { isLoading, setIsLoading } = useGlobal()
  const auth = useAuth()

  // Ref for message container to enable auto-scrolling
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const atBottomRef = useRef(true)

  // Aborts the streaming request when the user clicks Stop
  const abortControllerRef = useRef<AbortController | null>(null)
  // Reply text on screen; sent with the cancel request so the saved reply matches
  const shownTextRef = useRef("")
  // Stop stays disabled until the first stream event, when the agent has started
  const [streamStarted, setStreamStarted] = useState(false)

  // MCP Apps pages read resources and call tools through the agent, as the signed-in user.
  const proxyMcp = (request: McpProxyRequest) => {
    if (!client) return Promise.reject(new Error("The agent is not ready."))
    return client.proxyMcpRequest(request, sessionId, auth.user?.access_token ?? "")
  }

  // Register default tool renderer (wildcard "*")
  useDefaultTool(({ name, args, status, result, ui }) => (
    <ToolCallDisplay
      name={name}
      args={args}
      status={status}
      result={result}
      ui={ui}
      onAppProxy={proxyMcp}
    />
  ))

  // Load agent configuration and create client on mount
  useEffect(() => {
    async function loadConfig() {
      try {
        const response = await fetch("/aws-exports.json")
        if (!response.ok) {
          throw new Error("Failed to load configuration")
        }
        const config = await response.json()

        if (!config.agentRuntimeArn) {
          throw new Error("Agent Runtime ARN not found in configuration")
        }

        const agentClient = new AgentCoreClient({
          runtimeArn: config.agentRuntimeArn,
          region: config.awsRegion || "us-east-1",
          pattern: (config.agentPattern || "strands-single-agent") as AgentPattern,
        })

        setClient(agentClient)
      } catch (err) {
        const errorMessage = err instanceof Error ? err.message : "Unknown error"
        setError(`Configuration error: ${errorMessage}`)
        console.error("Failed to load agent configuration:", err)
      }
    }

    loadConfig()
  }, [])

  // Follow the stream only while the user is at the bottom.
  useEffect(() => {
    if (atBottomRef.current) messagesEndRef.current?.scrollIntoView({ block: "end" })
  }, [messages])

  const sendMessage = async (userMessage: string) => {
    if (!userMessage.trim() || !client) return

    atBottomRef.current = true

    // Clear any previous errors
    setError(null)

    // Add user message to chat
    const newUserMessage: Message = {
      role: "user",
      content: userMessage,
      timestamp: new Date().toISOString(),
    }

    setMessages(prev => [...prev, newUserMessage])
    setInput("")
    setIsLoading(true)

    // Create placeholder for assistant response
    const assistantResponse: Message = {
      role: "assistant",
      content: "",
      timestamp: new Date().toISOString(),
    }

    setMessages(prev => [...prev, assistantResponse])

    const abortController = new AbortController()
    const { signal } = abortController
    abortControllerRef.current = abortController
    shownTextRef.current = ""
    setStreamStarted(false)
    // Outside the try so the catch can mark the stopped reply
    const toolCallMap = new Map<string, ToolCall>()

    try {
      // Get auth token from react-oidc-context
      const accessToken = auth.user?.access_token

      if (!accessToken) {
        throw new Error("Authentication required. Please log in again.")
      }

      const segments: MessageSegment[] = []
      let liveViewUrl: string | undefined

      const updateMessage = () => {
        // Build content from text segments for backward compat
        const content = segments
          .filter((s): s is Extract<MessageSegment, { type: "text" }> => s.type === "text")
          .map(s => s.content)
          .join("")
        shownTextRef.current = content

        setMessages(prev => {
          const updated = [...prev]
          updated[updated.length - 1] = {
            ...updated[updated.length - 1],
            content,
            segments: [...segments],
            liveViewUrl,
          }
          return updated
        })
      }

      // User identity is extracted server-side from the validated JWT token,
      // not passed as a parameter — prevents impersonation via prompt injection.
      await client.invoke(userMessage, sessionId, accessToken, signal, event => {
        setStreamStarted(true)
        switch (event.type) {
          case "text": {
            // If text arrives after a tool segment, mark all pending tools as complete
            const prev = segments[segments.length - 1]
            if (prev && prev.type === "tool") {
              for (const tc of toolCallMap.values()) {
                if (tc.status === "streaming" || tc.status === "executing") {
                  tc.status = "complete"
                }
              }
            }
            // Append to last text segment, or create new one
            const last = segments[segments.length - 1]
            if (last && last.type === "text") {
              last.content += event.content
            } else {
              segments.push({ type: "text", content: event.content })
            }
            updateMessage()
            break
          }
          case "tool_use_start": {
            const tc: ToolCall = {
              toolUseId: event.toolUseId,
              name: event.name,
              input: "",
              status: "streaming",
            }
            toolCallMap.set(event.toolUseId, tc)
            segments.push({ type: "tool", toolCall: tc })
            updateMessage()
            break
          }
          case "tool_use_delta": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.input += event.input
            }
            updateMessage()
            break
          }
          case "tool_stream": {
            // One live view per turn: keep the first URL.
            const url = (event.data as { live_view_url?: string } | undefined)?.live_view_url
            if (url && !liveViewUrl) {
              liveViewUrl = url
              updateMessage()
            }
            break
          }
          case "tool_result": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.result = event.result
              tc.status = "complete"
            }
            updateMessage()
            break
          }
          case "ui_resource": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.ui = event.ui
              updateMessage()
            }
            break
          }
          case "message": {
            if (event.role === "assistant") {
              for (const tc of toolCallMap.values()) {
                if (tc.status === "streaming") tc.status = "executing"
              }
              updateMessage()
            }
            break
          }
        }
      })
    } catch (err) {
      // Stop was clicked, not an error
      if (signal.aborted) {
        markLastMessageStopped(toolCallMap)
        return
      }
      const errorMessage = err instanceof Error ? err.message : "Unknown error"
      setError(`Failed to get response: ${errorMessage}`)
      console.error("Error invoking AgentCore:", err)

      // Update the assistant message with error
      setMessages(prev => {
        const updated = [...prev]
        updated[updated.length - 1] = {
          ...updated[updated.length - 1],
          content:
            "I apologize, but I encountered an error processing your request. Please try again.",
        }
        return updated
      })
    } finally {
      if (abortControllerRef.current === abortController) abortControllerRef.current = null
      setIsLoading(false)
    }
  }

  // Keep the partial reply, flag it as stopped, and end spinners on unfinished tool calls
  const markLastMessageStopped = (toolCallMap: Map<string, ToolCall>) => {
    for (const tc of toolCallMap.values()) {
      if (tc.status === "streaming" || tc.status === "executing") tc.status = "stopped"
    }
    setMessages(prev => {
      const updated = [...prev]
      const last = updated[updated.length - 1]
      if (last?.role === "assistant") {
        updated[updated.length - 1] = {
          ...last,
          stopped: true,
          segments: last.segments ? [...last.segments] : last.segments,
        }
      }
      return updated
    })
  }

  // Aborting the stream does not reach the agent on AgentCore Runtime, so also send a cancel request
  const handleStop = () => {
    const accessToken = auth.user?.access_token
    if (client && accessToken) client.cancel(sessionId, accessToken, shownTextRef.current)
    abortControllerRef.current?.abort()
  }

  // Handle form submission
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()

    sendMessage(input)
  }

  // Handle feedback submission
  const handleFeedbackSubmit = async (
    messageContent: string,
    feedbackType: "positive" | "negative",
    comment: string
  ) => {
    try {
      // Use ID token for API Gateway Cognito authorizer (not access token)
      const idToken = auth.user?.id_token

      if (!idToken) {
        throw new Error("Authentication required. Please log in again.")
      }

      await submitFeedback(
        {
          sessionId,
          message: messageContent,
          feedbackType,
          comment: comment || undefined,
        },
        idToken
      )

      console.log("Feedback submitted successfully")
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : "Unknown error"
      console.error("Error submitting feedback:", err)
      setError(`Failed to submit feedback: ${errorMessage}`)
    }
  }

  // Start a new chat by clearing messages and generating a fresh session ID.
  // A new UUID is required so the backend treats this as a distinct conversation context.
  const startNewChat = () => {
    setMessages([])
    setInput("")
    setError(null)
    setSessionId(crypto.randomUUID())
  }

  // Check if this is the initial state (no messages)
  const isInitialState = messages.length === 0

  // Check if there are any assistant messages
  const lastMessage = messages[messages.length - 1]
  const liveViewUrl = lastMessage?.role === "assistant" ? lastMessage.liveViewUrl : undefined
  const hasAssistantMessages = messages.some(message => message.role === "assistant")

  return (
    <div className="flex h-screen w-full">
      <div className="flex flex-col h-screen min-w-[480px] grow">
        {/* Fixed header */}
        <div className="flex-none">
          <ChatHeader onNewChat={startNewChat} canStartNewChat={hasAssistantMessages} />
          {error && (
            <div className="bg-red-50 border-l-4 border-red-500 p-4 mx-4 mt-2">
              <p className="text-sm text-red-700">{error}</p>
            </div>
          )}
        </div>

        {/* Conditional layout based on whether there are messages */}
        {isInitialState ? (
          // Initial state - input in the middle
          <>
            {/* Empty space above */}
            <div className="grow" />

            {/* Centered welcome message */}
            <div className="text-center mb-6">
              <h2 className="text-2xl font-bold text-gray-800">Welcome to FAST Chat</h2>
              <p className="text-gray-600 mt-2">Ask me anything to get started</p>
            </div>

            {/* Centered input */}
            <div className="px-4 mb-16 max-w-4xl mx-auto w-full">
              <ChatInput
                input={input}
                setInput={setInput}
                handleSubmit={handleSubmit}
                isLoading={isLoading}
                onStop={handleStop}
                stopDisabled={!streamStarted}
              />
            </div>

            {/* Empty space below */}
            <div className="grow" />
          </>
        ) : (
          // Chat in progress - normal layout
          <>
            {/* Scrollable message area */}
            <div className="grow overflow-hidden">
              <div className="max-w-4xl mx-auto w-full h-full">
                <ChatMessages
                  messages={messages}
                  messagesEndRef={messagesEndRef}
                  sessionId={sessionId}
                  onScroll={el => {
                    atBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60
                  }}
                  onFeedbackSubmit={handleFeedbackSubmit}
                />
              </div>
            </div>

            {/* Fixed input area at bottom */}
            <div className="flex-none">
              <div className="max-w-4xl mx-auto w-full">
                <ChatInput
                  input={input}
                  setInput={setInput}
                  handleSubmit={handleSubmit}
                  isLoading={isLoading}
                  onStop={handleStop}
                  stopDisabled={!streamStarted}
                />
              </div>
            </div>
          </>
        )}
      </div>
      <BrowserPanel url={liveViewUrl} isStreaming={isLoading} segments={lastMessage?.segments} />
    </div>
  )
}
