import { useEffect, useRef, useState } from "react";
import AnswerView from "./AnswerView";
import Composer from "./Composer";
import ProofPanel from "./ProofPanel";
import Sidebar, { KarbonMark } from "./Sidebar";
import { ApiTimeoutError, askQuestion, startNewChat } from "./api";
import type { Answer, Chat, ChatMessage } from "./types";

const STARTER_QUESTIONS = [
  "How much did Zomato pay us in October, and does it match our sales?",
  "Which vendors haven't we paid, and how much?",
  "Which outlet did best last month?",
  "Compare Zomato payouts to sales per outlet in October. Where's the biggest gap?",
  "Which vendors are overdue, and what happens to our cash if we pay them all this week?",
];

const STORAGE_KEY = "karbon.chats.v1";
const MAX_CHATS = 20;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isAnswer(value: unknown): value is Answer {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    (value.status === "answer" ||
      value.status === "clarify" ||
      value.status === "refuse" ||
      value.status === "error") &&
    typeof value.question === "string" &&
    typeof value.title === "string" &&
    isStringArray(value.assumptions) &&
    typeof value.message === "string" &&
    Array.isArray(value.parts) &&
    value.parts.every(
      (part) =>
        isRecord(part) &&
        typeof part.headline === "string" &&
        isStringArray(part.columns) &&
        Array.isArray(part.units) &&
        Array.isArray(part.rows) &&
        isStringArray(part.total) &&
        typeof part.total_rows === "number" &&
        isStringArray(part.actions) &&
        isStringArray(part.notes) &&
        isRecord(part.check) &&
        typeof part.source === "string" &&
        typeof part.sql === "string",
    ) &&
    isStringArray(value.combined) &&
    typeof value.show_all === "boolean" &&
    typeof value.format === "string"
  );
}

function isChatMessage(value: unknown): value is ChatMessage {
  if (!isRecord(value)) {
    return false;
  }
  if (value.kind === "user") {
    return typeof value.id === "string" && typeof value.text === "string";
  }
  if (value.kind === "answer") {
    return isAnswer(value.answer);
  }
  return false;
}

function isChat(value: unknown): value is Chat {
  return (
    isRecord(value) &&
    typeof value.id === "string" &&
    typeof value.title === "string" &&
    Array.isArray(value.messages) &&
    value.messages.every(isChatMessage) &&
    typeof value.updatedAt === "number"
  );
}

function loadChats(): Chat[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return [];
    }
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return [];
    }
    return parsed.filter(isChat).slice(0, MAX_CHATS);
  } catch {
    return [];
  }
}

function saveChats(chats: Chat[]): void {
  try {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify(chats.slice(0, MAX_CHATS)),
    );
  } catch {
    // Storage may be full or unavailable. Keep the newest chats that fit,
    // and never let saving break the page.
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify(chats.slice(0, 5)),
      );
    } catch {
      // Give up quietly; the chats still work for this session.
    }
  }
}

function localErrorAnswer(question: string, message: string): Answer {
  return {
    id: crypto.randomUUID(),
    status: "error",
    question,
    title: "",
    assumptions: [],
    message,
    parts: [],
    combined: [],
    show_all: false,
    format: "",
  };
}

interface ProofTarget {
  chatId: string;
  answerId: string;
}

export default function App() {
  const [initialChats] = useState<Chat[]>(loadChats);
  const [chats, setChats] = useState<Chat[]>(initialChats);
  const [activeChatId, setActiveChatId] = useState<string>(
    () => initialChats[0]?.id ?? crypto.randomUUID(),
  );
  const [pendingChatId, setPendingChatId] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [proofTarget, setProofTarget] = useState<ProofTarget | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const activeChat = chats.find((chat) => chat.id === activeChatId);
  const messages = activeChat?.messages ?? [];
  const isLoading = pendingChatId === activeChatId;
  const isEmpty = messages.length === 0 && !isLoading;

  useEffect(() => {
    saveChats(chats);
  }, [chats]);

  useEffect(() => {
    // Put the latest question at the top, so the headline is read first.
    const questions = scrollRef.current?.querySelectorAll(".user-message-row");
    questions?.[questions.length - 1]?.scrollIntoView({ block: "start" });
  }, [activeChatId, messages.length, isLoading]);

  const upsertChat = (
    chatId: string,
    title: string,
    update: (chat: Chat) => Chat,
  ) => {
    setChats((previous) => {
      const existing = previous.find((chat) => chat.id === chatId);
      const base: Chat = existing ?? {
        id: chatId,
        title,
        messages: [],
        updatedAt: Date.now(),
      };
      const updated = { ...update(base), updatedAt: Date.now() };
      const rest = previous.filter((chat) => chat.id !== chatId);
      return [updated, ...rest].slice(0, MAX_CHATS);
    });
  };

  const sendQuestion = async (text: string, replaceAnswerId?: string) => {
    if (pendingChatId !== null) {
      return;
    }
    const chatId = activeChatId;
    setPendingChatId(chatId);

    if (!replaceAnswerId) {
      const userMessage: ChatMessage = {
        kind: "user",
        id: crypto.randomUUID(),
        text,
      };
      upsertChat(chatId, text, (chat) => ({
        ...chat,
        title: chat.messages.length === 0 ? text : chat.title,
        messages: [...chat.messages, userMessage],
      }));
    }

    let answer: Answer;
    try {
      answer = await askQuestion(chatId, text);
    } catch (error) {
      answer = localErrorAnswer(
        text,
        error instanceof ApiTimeoutError
          ? "That took too long, so I stopped waiting. Please try again."
          : "I couldn't reach the server. Please check your connection and try again.",
      );
    }

    upsertChat(chatId, text, (chat) => {
      const answerMessage: ChatMessage = { kind: "answer", answer };
      if (replaceAnswerId) {
        const index = chat.messages.findIndex(
          (message) =>
            message.kind === "answer" && message.answer.id === replaceAnswerId,
        );
        if (index >= 0) {
          const next = [...chat.messages];
          next[index] = answerMessage;
          return { ...chat, messages: next };
        }
      }
      const hasUserMessage = chat.messages.some(
        (message) => message.kind === "user" && message.text === text,
      );
      return {
        ...chat,
        messages: hasUserMessage
          ? [...chat.messages, answerMessage]
          : [
              ...chat.messages,
              { kind: "user", id: crypto.randomUUID(), text },
              answerMessage,
            ],
      };
    });
    setPendingChatId(null);
  };

  const handleNewChat = () => {
    const chatId = crypto.randomUUID();
    setActiveChatId(chatId);
    setSidebarOpen(false);
    setProofTarget(null);
    // Clear any server-side context for this fresh id. A failure here
    // should not stop the user from starting the chat.
    void startNewChat(chatId).catch(() => undefined);
  };

  const handleSelectChat = (chatId: string) => {
    setActiveChatId(chatId);
    setSidebarOpen(false);
    setProofTarget(null);
  };

  const handleDeleteChat = (chatId: string) => {
    const remaining = chats.filter((chat) => chat.id !== chatId);
    setChats(remaining);
    if (proofTarget?.chatId === chatId) {
      setProofTarget(null);
    }
    if (chatId === activeChatId) {
      setActiveChatId(remaining[0]?.id ?? crypto.randomUUID());
    }
  };

  const handleMenuButton = () => {
    if (sidebarCollapsed && window.matchMedia("(min-width: 761px)").matches) {
      setSidebarCollapsed(false);
    } else {
      setSidebarOpen(true);
    }
  };

  return (
    <div className={sidebarCollapsed ? "app app-sidebar-collapsed" : "app"}>
      <Sidebar
        chats={chats}
        activeChatId={activeChatId}
        collapsed={sidebarCollapsed}
        open={sidebarOpen}
        pendingChatId={pendingChatId}
        onSelect={handleSelectChat}
        onNewChat={handleNewChat}
        onReport={(question) => {
          setSidebarOpen(false);
          void sendQuestion(question);
        }}
        onDelete={handleDeleteChat}
        onClose={() => setSidebarOpen(false)}
        onToggleCollapsed={() => setSidebarCollapsed((value) => !value)}
      />

      <main className="main">
        <header className="main-header">
          <button
            type="button"
            className="icon-button menu-button"
            aria-label={
              sidebarCollapsed ? "Expand sidebar" : "Open chat list"
            }
            onClick={handleMenuButton}
          >
            <svg
              viewBox="0 0 24 24"
              aria-hidden="true"
              focusable="false"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
            >
              <path d="M4 7h16M4 12h16M4 17h16" />
            </svg>
          </button>
          <div className="main-header-brand">
            <KarbonMark className="brand-mark" />
            <span className="brand-name">Karbon</span>
          </div>
          <p className="main-header-context">
            Namma Oota Kitchens · Sep to Nov 2026
          </p>
        </header>

        <div className="chat-scroll" ref={scrollRef}>
          <div className="chat-column">
            {isEmpty ? (
              <div className="empty-state">
                <KarbonMark className="empty-state-mark" />
                <h1 className="greeting">
                  What do you want to know about the money?
                </h1>
                <p className="empty-subtitle">
                  Finance for Namma Oota Kitchens, 1 September to 30 November
                  2026.
                </p>
                <Composer
                  chatId={activeChatId}
                  autoFocus
                  sendDisabled={pendingChatId !== null}
                  onSend={(text) => void sendQuestion(text)}
                />
                <div className="starter-list" aria-label="Starter questions">
                  {STARTER_QUESTIONS.map((question) => (
                    <button
                      key={question}
                      type="button"
                      className="starter-button"
                      disabled={pendingChatId !== null}
                      onClick={() => void sendQuestion(question)}
                    >
                      {question}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="message-list">
                {messages.map((message) =>
                  message.kind === "user" ? (
                    <div className="user-message-row" key={message.id}>
                      <p className="user-bubble">{message.text}</p>
                    </div>
                  ) : (
                    <div className="answer-message" key={message.answer.id}>
                      <AnswerView
                        answer={message.answer}
                        chatId={activeChatId}
                        retryDisabled={pendingChatId !== null}
                        onRetry={(question, answerId) =>
                          void sendQuestion(question, answerId)
                        }
                        onShowProof={(answerId) =>
                          setProofTarget({ chatId: activeChatId, answerId })
                        }
                      />
                    </div>
                  ),
                )}

                {isLoading ? (
                  <div className="loading-row" role="status">
                    <KarbonMark className="loading-mark" />
                    <p className="loading-text">
                      Looking through the workbook...
                    </p>
                  </div>
                ) : null}
              </div>
            )}
          </div>
        </div>

        {!isEmpty ? (
          <div className="composer-wrap">
            <div className="chat-column">
              <Composer
                  chatId={activeChatId}
                autoFocus
                sendDisabled={pendingChatId !== null}
                onSend={(text) => void sendQuestion(text)}
              />
              <p className="composer-hint">
                Every number comes from the workbook. Open Show proof to see
                the rows.
              </p>
            </div>
          </div>
        ) : null}
      </main>

      {proofTarget ? (
        <ProofPanel
          chatId={proofTarget.chatId}
          answerId={proofTarget.answerId}
          onClose={() => setProofTarget(null)}
        />
      ) : null}
    </div>
  );
}
