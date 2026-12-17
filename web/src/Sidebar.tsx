import { useEffect } from "react";
import type { Chat } from "./types";

export function KarbonMark({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
    >
      <path
        d="M5 19C5 10.5 10.5 5 19 5c0 8.5-5.5 14-14 14Z"
        fill="currentColor"
      />
      <path
        className="brand-mark-vein"
        d="M5 19c2.5-4.5 6-8 10.5-10.5"
        fill="none"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
    </svg>
  );
}

const REPORTS: [string, string][] = [
  ["Daily report", "Give me the daily report"],
  ["Sales", "Give me a sales report"],
  ["Swiggy and Zomato", "Give me a Swiggy and Zomato report"],
  ["Bills and cash", "Give me a bills and cash report"],
];

interface SidebarProps {
  chats: Chat[];
  activeChatId: string;
  collapsed: boolean;
  open: boolean;
  pendingChatId: string | null;
  onSelect: (chatId: string) => void;
  onNewChat: () => void;
  onReport: (question: string) => void;
  onDelete: (chatId: string) => void;
  onClose: () => void;
  onToggleCollapsed: () => void;
}

export default function Sidebar({
  chats,
  activeChatId,
  collapsed,
  open,
  pendingChatId,
  onSelect,
  onNewChat,
  onReport,
  onDelete,
  onClose,
  onToggleCollapsed,
}: SidebarProps) {
  useEffect(() => {
    if (!open) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const className = [
    "sidebar",
    collapsed ? "sidebar-collapsed" : "",
    open ? "sidebar-open" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <>
      {open ? (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="Close chat list"
          onClick={onClose}
        />
      ) : null}

      <aside className={className} aria-label="Chats">
        <div className="sidebar-header">
          <div className="brand">
            <KarbonMark className="brand-mark" />
            <span className="brand-name">Karbon</span>
          </div>

          <button
            type="button"
            className="icon-button sidebar-collapse-button"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!collapsed}
            onClick={onToggleCollapsed}
          >
            <svg
              viewBox="0 0 24 24"
              aria-hidden="true"
              focusable="false"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
              <path d="M9.5 4.5v15" />
            </svg>
          </button>

          <button
            type="button"
            className="icon-button sidebar-close-button"
            aria-label="Close chat list"
            onClick={onClose}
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
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <button type="button" className="new-chat-button" onClick={onNewChat}>
          <svg
            viewBox="0 0 24 24"
            aria-hidden="true"
            focusable="false"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
          <span className="new-chat-label">New chat</span>
        </button>

        <p className="sidebar-section-label">Reports</p>
        <ul className="report-list">
          {REPORTS.map(([name, question]) => (
            <li key={name} className="chat-row">
              <button
                type="button"
                className="chat-title-button"
                disabled={pendingChatId !== null}
                onClick={() => onReport(question)}
              >
                <span className="chat-title">{name}</span>
              </button>
            </li>
          ))}
        </ul>

        <p className="sidebar-section-label">Recent</p>

        {chats.length === 0 ? (
          <p className="sidebar-empty">No chats yet</p>
        ) : (
          <ul className="chat-list">
            {chats.map((chat) => (
              <li
                key={chat.id}
                className={
                  chat.id === activeChatId
                    ? "chat-row chat-row-active"
                    : "chat-row"
                }
              >
                <button
                  type="button"
                  className="chat-title-button"
                  title={chat.title}
                  aria-current={chat.id === activeChatId ? "true" : undefined}
                  onClick={() => onSelect(chat.id)}
                >
                  <span className="chat-title">{chat.title}</span>
                </button>
                <button
                  type="button"
                  className="delete-chat-button"
                  aria-label={`Delete chat: ${chat.title}`}
                  disabled={chat.id === pendingChatId}
                  onClick={() => onDelete(chat.id)}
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
                    <path d="M7 7l10 10M17 7L7 17" />
                  </svg>
                </button>
              </li>
            ))}
          </ul>
        )}

        <p className="sidebar-footer">
          Namma Oota Kitchens
          <span>1 Sep to 30 Nov 2026</span>
        </p>
      </aside>
    </>
  );
}
