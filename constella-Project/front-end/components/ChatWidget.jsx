"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { MessageCircle, RotateCcw, Send, X } from "lucide-react";

import { apiClient } from "@/lib/apiClient";
import { USER_ROLES } from "@/lib/auth";
import { useSessionUser } from "@/lib/auth-client";

const MAX_MESSAGE_LENGTH = 500;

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
        `<div class="stella-chat-table-wrap"><table class="stella-chat-table"><thead><tr>${headers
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

export default function ChatWidget() {
  const pathname = usePathname();
  const { user } = useSessionUser();
  const [available, setAvailable] = useState(false);
  const [open, setOpen] = useState(false);
  const [sessionId, setSessionId] = useState("");
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const scrollRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    const syncAuthState = () => {
      setAvailable(Boolean(window.localStorage.getItem("token")));
    };
    syncAuthState();
    window.addEventListener("storage", syncAuthState);
    window.addEventListener("focus", syncAuthState);
    const interval = window.setInterval(syncAuthState, 1500);
    return () => {
      window.removeEventListener("storage", syncAuthState);
      window.removeEventListener("focus", syncAuthState);
      window.clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [messages, loading, open]);

  const remaining = useMemo(
    () => MAX_MESSAGE_LENGTH - input.length,
    [input.length],
  );

  const sendMessage = async () => {
    const text = input.trim();
    if (!text || loading) return;

    const activeSessionId = sessionId || makeSessionId();
    setSessionId(activeSessionId);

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
    setMessages([]);
    setSessionId(makeSessionId());
    setInput("");
  };

  const onKeyDown = (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  };

  if (!available || user?.role !== USER_ROLES.PROJECT_MANAGER || pathname?.startsWith("/stella")) return null;

  return (
    <div className={`stella-chat ${open ? "stella-chat--open" : ""}`}>
      <button
        type="button"
        className="stella-chat__launcher"
        onClick={() => setOpen((value) => !value)}
        aria-label={open ? "Close Tella" : "Open Tella"}
      >
        {open ? <X size={22} /> : <MessageCircle size={24} />}
      </button>

      <section className="stella-chat__panel" aria-hidden={!open}>
        <header className="stella-chat__header">
          <div>
            <p className="stella-chat__eyebrow">Constella assistant</p>
            <h2>Tella</h2>
          </div>
          <div className="stella-chat__actions">
            <button type="button" onClick={resetChat} aria-label="Reset chat">
              <RotateCcw size={16} />
            </button>
            <button type="button" onClick={() => setOpen(false)} aria-label="Close chat">
              <X size={18} />
            </button>
          </div>
        </header>

        <div ref={scrollRef} className="stella-chat__messages">
          {messages.length === 0 ? (
            <div className="stella-chat__empty">
              <strong>Tella</strong>
              <span>Ask a project question.</span>
            </div>
          ) : (
            messages.map((message, index) => (
              <article
                key={`${message.role}-${index}`}
                className={`stella-chat__message stella-chat__message--${message.role} ${
                  message.tone === "error" ? "stella-chat__message--error" : ""
                }`}
              >
                <div
                  className="stella-chat__bubble"
                  dangerouslySetInnerHTML={{ __html: renderMarkdown(message.content) }}
                />
              </article>
            ))
          )}

          {loading ? (
            <article className="stella-chat__message stella-chat__message--assistant">
              <div className="stella-chat__bubble stella-chat__typing" aria-label="Tella is typing">
                <span />
                <span />
                <span />
              </div>
            </article>
          ) : null}
        </div>

        <footer className="stella-chat__footer">
          <div className="stella-chat__input-row">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(event) => setInput(event.target.value.slice(0, MAX_MESSAGE_LENGTH))}
              onKeyDown={onKeyDown}
              placeholder="Message Tella..."
              rows={1}
              maxLength={MAX_MESSAGE_LENGTH}
            />
            <button
              type="button"
              onClick={sendMessage}
              disabled={loading || !input.trim()}
              aria-label="Send message"
            >
              <Send size={17} />
            </button>
          </div>
          <div className="stella-chat__meta">
            <span>Powered by AI</span>
            <span>{remaining} left</span>
          </div>
        </footer>
      </section>
    </div>
  );
}
