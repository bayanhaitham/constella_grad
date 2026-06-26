"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Bot, RotateCcw, Send, Sparkles } from "lucide-react";

import { apiClient } from "@/lib/apiClient";
import { USER_ROLES } from "@/lib/auth";
import { useSessionUser } from "@/lib/auth-client";

const MAX_MESSAGE_LENGTH = 500;

const PM_STARTERS = [
  "Show me active projects and their status",
  "Which tasks are blocked or overdue?",
  "List employees with their workload",
  "What skills are missing for the current projects?",
];

const makeSessionId = () => {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `stella-${Date.now()}-${Math.random().toString(16).slice(2)}`;
};

const escapeHtml = (value) =>
  String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

const formatInline = (value) =>
  escapeHtml(value)
    .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");

const parseTableRow = (line) =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());

const renderMarkdown = (text) => {
  const lines = String(text || "").split(/\r?\n/);
  const html = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }

    const nextLine = lines[index + 1] || "";
    const isTable =
      line.trim().startsWith("|") &&
      line.trim().endsWith("|") &&
      /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(nextLine);

    if (isTable) {
      const headers = parseTableRow(line);
      index += 2;
      const rows = [];
      while (
        index < lines.length &&
        lines[index].trim().startsWith("|") &&
        lines[index].trim().endsWith("|")
      ) {
        rows.push(parseTableRow(lines[index]));
        index += 1;
      }
      html.push(
        `<div class="stella-page-table-wrap"><table class="stella-page-table"><thead><tr>${headers
          .map((header) => `<th>${formatInline(header)}</th>`)
          .join("")}</tr></thead><tbody>${rows
          .map(
            (row) =>
              `<tr>${row.map((cell) => `<td>${formatInline(cell)}</td>`).join("")}</tr>`,
          )
          .join("")}</tbody></table></div>`,
      );
      continue;
    }

    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*[-*]\s+/, ""));
        index += 1;
      }
      html.push(
        `<ul>${items.map((item) => `<li>${formatInline(item)}</li>`).join("")}</ul>`,
      );
      continue;
    }

    const paragraph = [line.trim()];
    index += 1;
    while (
      index < lines.length &&
      lines[index].trim() &&
      !/^\s*[-*]\s+/.test(lines[index]) &&
      !lines[index].trim().startsWith("|")
    ) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    html.push(`<p>${formatInline(paragraph.join(" "))}</p>`);
  }

  return html.join("");
};

export default function StellaChatPage() {
  const router = useRouter();
  const { user, isLoading: isUserLoading } = useSessionUser({ requireAuth: true });
  const isProjectManager = user?.role === USER_ROLES.PROJECT_MANAGER;
  const starters = PM_STARTERS;
  const [sessionId, setSessionId] = useState("");
  const [messages, setMessages] = useState([
    {
      role: "assistant",
      content:
        "Hi, I am Tella. Ask me about your tasks, alerts, project work, or team operations.",
    },
  ]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [debugQuery, setDebugQuery] = useState("");
  const scrollRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!isUserLoading && user && !isProjectManager) {
      router.replace("/dashboard");
    }
  }, [isProjectManager, isUserLoading, router, user]);

  useEffect(() => {
    if (!scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages, loading]);

  const remaining = useMemo(() => MAX_MESSAGE_LENGTH - input.length, [input.length]);
  const placeholder = isProjectManager
    ? "Ask Tella about active projects, blocked tasks, employee workload, missing skills..."
    : "";

  if (isUserLoading || !isProjectManager) {
    return null;
  }

  const sendMessage = async (overrideText) => {
    const text = String(overrideText ?? input).trim();
    if (!text || loading) return;

    const activeSessionId = sessionId || makeSessionId();
    setSessionId(activeSessionId);
    setDebugQuery("");

    const nextMessages = [...messages, { role: "user", content: text }];
    setMessages(nextMessages);
    setInput("");
    setLoading(true);

    try {
      const data = await apiClient("/chat/message", {
        method: "POST",
        body: JSON.stringify({
          message: text,
          session_id: activeSessionId,
        }),
      });
      setSessionId(data?.session_id || activeSessionId);
      setDebugQuery(data?.debug_query || "");
      setMessages([
        ...nextMessages,
        {
          role: "assistant",
          content: data?.response || "I could not generate a response.",
        },
      ]);
    } catch (error) {
      setMessages([
        ...nextMessages,
        {
          role: "assistant",
          content: error?.message || "Tella is unavailable right now.",
          tone: "error",
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const resetChat = async () => {
    const activeSessionId = sessionId || makeSessionId();
    try {
      await apiClient("/chat/reset", {
        method: "POST",
        body: JSON.stringify({ session_id: activeSessionId }),
      });
    } catch {}
    setSessionId(makeSessionId());
    setDebugQuery("");
    setInput("");
    setMessages([
      {
        role: "assistant",
        content:
          "New chat started. Ask me about projects, tasks, employees, alerts, workload, skills, or past decisions.",
      },
    ]);
  };

  const onKeyDown = (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  };

  return (
    <main className="stella-page">
      <section className="stella-page__hero">
        <div>
          <p className="stella-page__eyebrow">
            <Sparkles size={15} />
            Tella workspace
          </p>
          <h1>Ask operational questions and get answers from Constella data.</h1>
          <p>
            Tella can read project, task, employee, skill, alert, and decision data using protected backend tools.
          </p>
        </div>
        <button type="button" className="stella-page__reset" onClick={resetChat}>
          <RotateCcw size={17} />
          Reset chat
        </button>
      </section>

      <section className="stella-page__shell">
        <aside className="stella-page__rail">
          <div className="stella-page__identity">
            <div className="stella-page__avatar">
              <Bot size={28} />
            </div>
            <div>
              <h2>Tella</h2>
              <p>Project intelligence assistant</p>
            </div>
          </div>

          <div className="stella-page__starter-list">
            <span>Try asking</span>
            {starters.map((starter) => (
              <button
                key={starter}
                type="button"
                onClick={() => sendMessage(starter)}
                disabled={loading}
              >
                {starter}
              </button>
            ))}
          </div>
        </aside>

        <section className="stella-page__chat-panel">
          <div ref={scrollRef} className="stella-page__messages">
            {messages.map((message, index) => (
              <article
                key={`${message.role}-${index}`}
                className={`stella-page__message stella-page__message--${message.role} ${
                  message.tone === "error" ? "stella-page__message--error" : ""
                }`}
              >
                <div className="stella-page__message-label">
                  {message.role === "user" ? "You" : "Tella"}
                </div>
                <div
                  className="stella-page__bubble"
                  dangerouslySetInnerHTML={{ __html: renderMarkdown(message.content) }}
                />
              </article>
            ))}

            {loading ? (
              <article className="stella-page__message stella-page__message--assistant">
                <div className="stella-page__message-label">Tella</div>
                <div className="stella-page__bubble stella-page__typing">
                  <span />
                  <span />
                  <span />
                </div>
              </article>
            ) : null}
          </div>

          {debugQuery ? (
            <details className="stella-page__debug">
              <summary>Debug query</summary>
              <pre>{debugQuery}</pre>
            </details>
          ) : null}

          <footer className="stella-page__composer">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(event) => setInput(event.target.value.slice(0, MAX_MESSAGE_LENGTH))}
              onKeyDown={onKeyDown}
              maxLength={MAX_MESSAGE_LENGTH}
              rows={2}
              placeholder={placeholder}
            />
            <div className="stella-page__composer-actions">
              <span>{remaining} characters left</span>
              <button type="button" onClick={() => sendMessage()} disabled={loading || !input.trim()}>
                <Send size={17} />
                Send
              </button>
            </div>
          </footer>
        </section>
      </section>
    </main>
  );
}
