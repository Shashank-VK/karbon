import { useEffect, useRef, useState } from "react";
import { hearRecording } from "./api";

const RATE = 16_000;
const MAX_MS = 60_000;

/** Any recording the browser made, as a 16 kHz mono 16-bit WAV. */
async function toWav(recording: Blob): Promise<Blob> {
  const context = new AudioContext({ sampleRate: RATE });
  try {
    const audio = await context.decodeAudioData(await recording.arrayBuffer());
    const samples = audio.getChannelData(0);
    const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
    const text = (at: number, value: string) =>
      [...value].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
    text(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    text(8, "WAVEfmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, RATE, true);
    view.setUint32(28, RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    text(36, "data");
    view.setUint32(40, samples.length * 2, true);
    samples.forEach((sample, i) =>
      view.setInt16(
        44 + i * 2,
        Math.max(-1, Math.min(1, sample)) * 32_767,
        true,
      ),
    );
    return new Blob([view], { type: "audio/wav" });
  } finally {
    void context.close();
  }
}

export type MicState = "idle" | "recording" | "hearing";

export function useMic(chatId: string, onText: (text: string) => void) {
  const [state, setState] = useState<MicState>("idle");
  const [problem, setProblem] = useState("");
  const recorder = useRef<MediaRecorder | null>(null);

  useEffect(
    () => () => recorder.current?.stream.getTracks().forEach((t) => t.stop()),
    [],
  );

  const start = async () => {
    setProblem("");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setProblem("I can't use the microphone. Please allow it in your browser.");
      return;
    }
    const chunks: Blob[] = [];
    const current = new MediaRecorder(stream);
    recorder.current = current;
    const timer = window.setTimeout(() => current.stop(), MAX_MS);
    current.ondataavailable = (event) => chunks.push(event.data);
    current.onstop = async () => {
      window.clearTimeout(timer);
      stream.getTracks().forEach((track) => track.stop());
      setState("hearing");
      try {
        onText(await hearRecording(chatId, await toWav(new Blob(chunks))));
      } catch (error) {
        setProblem(
          error instanceof Error && error.message
            ? error.message
            : "I couldn't hear that. Please try again.",
        );
      }
      setState("idle");
    };
    current.start();
    setState("recording");
  };

  const toggle = () => {
    if (state === "recording") {
      recorder.current?.stop();
    } else if (state === "idle") {
      void start();
    }
  };

  return { state, problem, toggle };
}
