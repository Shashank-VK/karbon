import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { useMic } from "./useMic";

interface ComposerProps {
  chatId: string;
  sendDisabled: boolean;
  autoFocus?: boolean;
  onSend: (text: string) => void;
}

export default function Composer({
  chatId,
  sendDisabled,
  autoFocus = false,
  onSend,
}: ComposerProps) {
  const [value, setValue] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    // Avoid popping the keyboard open on phones.
    if (autoFocus && window.matchMedia("(min-width: 761px)").matches) {
      textareaRef.current?.focus();
    }
  }, [autoFocus]);

  // The words land in the box first, so a wrongly heard word can be corrected.
  const mic = useMic(chatId, (text) => {
    setValue((now) => (now.trim() ? `${now.trim()} ${text}` : text));
    textareaRef.current?.focus();
  });

  const submit = () => {
    const text = value.trim();
    if (!text || sendDisabled) {
      return;
    }
    setValue("");
    onSend(text);
  };

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    submit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      submit();
    }
  };

  // Grows with explicit line breaks everywhere, and with wrapped text
  // where CSS field-sizing is supported. No inline styles, for the CSP.
  const rows = Math.min(8, Math.max(1, value.split("\n").length));

  return (
    <>
    <form className="composer" onSubmit={onSubmit}>
      <label className="sr-only" htmlFor="karbon-composer">
        Ask about the money
      </label>
      <textarea
        id="karbon-composer"
        ref={textareaRef}
        className="composer-textarea"
        value={value}
        rows={rows}
        placeholder="Ask in English, ಕನ್ನಡ or हिन्दी…"
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={onKeyDown}
      />
      <button
        type="button"
        className={
          mic.state === "recording" ? "mic-button mic-on" : "mic-button"
        }
        aria-label={
          mic.state === "recording" ? "Stop recording" : "Ask with your voice"
        }
        aria-pressed={mic.state === "recording"}
        disabled={mic.state === "hearing"}
        onClick={mic.toggle}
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
          {mic.state === "recording" ? (
            <rect x="7" y="7" width="10" height="10" rx="2" />
          ) : (
            <path d="M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3ZM5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" />
          )}
        </svg>
      </button>
      <button
        type="submit"
        className="send-button"
        aria-label="Send question"
        disabled={sendDisabled || value.trim().length === 0}
      >
        <svg
          viewBox="0 0 24 24"
          aria-hidden="true"
          focusable="false"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M12 19V5M5.5 11.5L12 5l6.5 6.5" />
        </svg>
      </button>
    </form>
    <p className="mic-status" role="status">
      {mic.state === "recording"
        ? "Listening. Press the button again when you finish."
        : mic.state === "hearing"
          ? "Writing down what you said..."
          : mic.problem}
    </p>
    </>
  );
}
