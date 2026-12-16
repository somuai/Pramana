import * as React from "react";
import type {
  ChatSessionDetail,
  ConversationTurn,
  ModelPreference,
  PipelineMode,
  SupportedLang,
  WsAudioChunkEvent,
  WsIncomingFrame,
} from "@/types/pramana";

export type WsConnectionStatus = "connecting" | "open" | "closed" | "error";

export interface UseChatWebSocketOptions {
  onAudioChunk?: (chunk: WsAudioChunkEvent) => void;
  onTurnDone?: () => void;
}

export interface SendQueryInput {
  query: string;
  lang: SupportedLang;
  pipeline_mode: PipelineMode;
  model_preference?: ModelPreference;
  voice_enabled: boolean;
  document_ids?: string[];
  session_id?: string | null;
}

export interface SendAudioQueryInput {
  audio_b64: string;
  mime_type: string;
  lang: SupportedLang;
  pipeline_mode: PipelineMode;
  model_preference?: ModelPreference;
  voice_enabled: boolean;
  document_ids?: string[];
  session_id?: string | null;
}

function getWsUrl(): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws/chat`;
}

function createInitialTurn(
  query: string,
  lang: SupportedLang,
  pipelineMode: PipelineMode,
  voiceEnabled: boolean,
): ConversationTurn {
  return {
    id:
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `turn-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    query,
    lang,
    pipelineMode,
    voiceEnabled,
    openuiText: "",
    isStreaming: true,
    citations: [],
    verifiedCitations: [],
    strippedCitations: [],
    telemetry: null,
    stageState: {
      currentStage: "connecting",
      statusMessage: "Dispatching query to Pramana pipeline",
      completedStages: [],
      abstained: false,
      cacheHit: null,
    },
    error: null,
    createdAt: Date.now(),
  };
}

export function useChatWebSocket(options: UseChatWebSocketOptions = {}) {
  const [turns, setTurns] = React.useState<ConversationTurn[]>([]);
  const [connectionStatus, setConnectionStatus] =
    React.useState<WsConnectionStatus>("connecting");

  const wsRef = React.useRef<WebSocket | null>(null);
  const activeTurnIdRef = React.useRef<string | null>(null);
  const reconnectTimerRef = React.useRef<number | null>(null);
  const reconnectAttemptRef = React.useRef<number>(0);
  const unmountedRef = React.useRef<boolean>(false);

  const onAudioChunkRef = React.useRef(options.onAudioChunk);
  onAudioChunkRef.current = options.onAudioChunk;
  const onTurnDoneRef = React.useRef(options.onTurnDone);
  onTurnDoneRef.current = options.onTurnDone;

  const updateActiveTurn = React.useCallback(
    (updater: (turn: ConversationTurn) => ConversationTurn) => {
      const targetId = activeTurnIdRef.current;
      if (!targetId) return;
      setTurns((prev) =>
        prev.map((t) => (t.id === targetId ? updater(t) : t)),
      );
    },
    [],
  );

  const handleFrame = React.useCallback(
    (frame: WsIncomingFrame) => {
      switch (frame.type) {
        case "stage": {
          updateActiveTurn((turn) => {
            const prevStage = turn.stageState.currentStage;
            const completed =
              prevStage &&
              prevStage !== frame.stage &&
              !turn.stageState.completedStages.includes(prevStage)
                ? [...turn.stageState.completedStages, prevStage]
                : turn.stageState.completedStages;
            return {
              ...turn,
              stageState: {
                ...turn.stageState,
                currentStage: frame.stage,
                statusMessage: frame.message,
                completedStages: completed,
                abstained:
                  turn.stageState.abstained || frame.stage === "abstention",
              },
            };
          });
          break;
        }
        case "citations": {
          updateActiveTurn((turn) => ({
            ...turn,
            citations: Array.isArray(frame.citations) ? frame.citations : [],
          }));
          break;
        }
        case "ui_delta": {
          updateActiveTurn((turn) => {
            const delta = frame.delta ?? "";
            // Stage 2 abstention replaces any partial buffered prefix cleanly
            const isFullAbstentionReplacement =
              (delta.startsWith("root = Stack([callout])") ||
                delta.startsWith("root = AnswerProse(null, null")) &&
              turn.openuiText.length > 0;
            return {
              ...turn,
              openuiText: isFullAbstentionReplacement
                ? delta
                : turn.openuiText + delta,
            };
          });
          break;
        }
        case "audio_chunk": {
          onAudioChunkRef.current?.(frame);
          break;
        }
        case "transcript": {
          updateActiveTurn((turn) => ({
            ...turn,
            query: frame.text || turn.query,
          }));
          break;
        }
        case "done": {
          updateActiveTurn((turn) => {
            const prevStage = turn.stageState.currentStage;
            const completed = new Set(turn.stageState.completedStages);
            if (prevStage) completed.add(prevStage);
            completed.add("done");

            const abstained = Boolean(
              frame.abstained ?? frame.telemetry?.abstained,
            );
            return {
              ...turn,
              isStreaming: false,
              verifiedCitations: frame.verified_citations ?? [],
              strippedCitations: frame.stripped_citations ?? [],
              telemetry: frame.telemetry ?? turn.telemetry,
              stageState: {
                currentStage: "done",
                statusMessage: abstained
                  ? "Abstained (insufficient evidence)"
                  : frame.telemetry?.cache_tier
                    ? `Served from ${frame.telemetry.cache_tier}`
                    : "Completed",
                completedStages: Array.from(completed),
                abstained,
                cacheHit: frame.telemetry?.cache_tier ?? null,
              },
            };
          });
          onTurnDoneRef.current?.();
          break;
        }
        case "error": {
          const msg = frame.detail || frame.message || "WebSocket error";
          updateActiveTurn((turn) => ({
            ...turn,
            isStreaming: false,
            error: msg,
          }));
          break;
        }
        case "pong": {
          break;
        }
      }
    },
    [updateActiveTurn],
  );

  const connect = React.useCallback(() => {
    if (unmountedRef.current) return;
    const existing = wsRef.current;
    if (
      existing &&
      (existing.readyState === WebSocket.OPEN ||
        existing.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    setConnectionStatus("connecting");
    const ws = new WebSocket(getWsUrl());
    wsRef.current = ws;

    ws.onopen = () => {
      reconnectAttemptRef.current = 0;
      setConnectionStatus("open");
    };

    ws.onmessage = (event) => {
      try {
        const parsed = JSON.parse(event.data as string) as WsIncomingFrame;
        handleFrame(parsed);
      } catch {
        // ignore malformed frame
      }
    };

    ws.onerror = () => {
      setConnectionStatus("error");
    };

    ws.onclose = () => {
      if (wsRef.current === ws) {
        wsRef.current = null;
      }
      if (unmountedRef.current) return;
      setConnectionStatus("closed");

      // Mark any active streaming turn as interrupted if socket dropped mid-flight
      updateActiveTurn((turn) =>
        turn.isStreaming
          ? {
              ...turn,
              isStreaming: false,
              error: turn.error ?? "WebSocket connection closed.",
            }
          : turn,
      );

      const delay = Math.min(5000, 400 * 2 ** reconnectAttemptRef.current);
      reconnectAttemptRef.current += 1;
      reconnectTimerRef.current = window.setTimeout(() => {
        connect();
      }, delay);
    };
  }, [handleFrame, updateActiveTurn]);

  React.useEffect(() => {
    unmountedRef.current = false;
    connect();
    // Keep Cloudflare Tunnel / reverse proxies alive across >100s idle tabs
    const heartbeat = window.setInterval(() => {
      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "ping", ts: Date.now() }));
        } catch {
          // reconnect handled by onclose
        }
      }
    }, 35000);
    return () => {
      unmountedRef.current = true;
      window.clearInterval(heartbeat);
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [connect]);

  const sendPayload = React.useCallback(
    (payload: Record<string, unknown>) => {
      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(payload));
        return true;
      }
      connect();
      const deadline = Date.now() + 2500;
      const pollWait = () => {
        const current = wsRef.current;
        if (current && current.readyState === WebSocket.OPEN) {
          current.send(JSON.stringify(payload));
          return;
        }
        if (Date.now() < deadline && !unmountedRef.current) {
          window.setTimeout(pollWait, 60);
        } else {
          updateActiveTurn((turn) => ({
            ...turn,
            isStreaming: false,
            error: "Unable to connect to streaming WebSocket. Please retry.",
          }));
        }
      };
      window.setTimeout(pollWait, 60);
      return true;
    },
    [connect, updateActiveTurn],
  );

  const sendQuery = React.useCallback(
    (input: SendQueryInput) => {
      const trimmed = input.query.trim();
      if (!trimmed) return null;

      const turn = createInitialTurn(
        trimmed,
        input.lang,
        input.pipeline_mode,
        input.voice_enabled,
      );
      activeTurnIdRef.current = turn.id;
      setTurns((prev) => [...prev, turn]);

      const payload: Record<string, unknown> = {
        type: "query",
        query: trimmed,
        lang: input.lang,
        pipeline_mode: input.pipeline_mode,
        model_preference: input.model_preference ?? "auto",
        voice_enabled: input.voice_enabled,
      };
      if (input.session_id) {
        payload.session_id = input.session_id;
      }
      if (input.document_ids && input.document_ids.length > 0) {
        payload.document_ids = input.document_ids;
      }
      sendPayload(payload);
      return turn.id;
    },
    [sendPayload],
  );

  const sendAudioQuery = React.useCallback(
    (input: SendAudioQueryInput) => {
      const turn = createInitialTurn(
        "Transcribing voice query...",
        input.lang,
        input.pipeline_mode,
        input.voice_enabled,
      );
      activeTurnIdRef.current = turn.id;
      setTurns((prev) => [...prev, turn]);

      const payload: Record<string, unknown> = {
        type: "audio_query",
        audio_b64: input.audio_b64,
        mime_type: input.mime_type,
        lang: input.lang,
        pipeline_mode: input.pipeline_mode,
        model_preference: input.model_preference ?? "auto",
        voice_enabled: input.voice_enabled,
      };
      if (input.session_id) {
        payload.session_id = input.session_id;
      }
      if (input.document_ids && input.document_ids.length > 0) {
        payload.document_ids = input.document_ids;
      }
      sendPayload(payload);
      return turn.id;
    },
    [sendPayload],
  );

  const sendBargeIn = React.useCallback((cancelStream = false) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "barge_in", cancel_stream: cancelStream }));
    }
    updateActiveTurn((turn) => ({
      ...turn,
      isStreaming: false,
      stageState: {
        ...turn.stageState,
        statusMessage: turn.stageState.abstained
          ? turn.stageState.statusMessage
          : "Interrupted by barge-in",
      },
    }));
  }, [updateActiveTurn]);

  const clearTurns = React.useCallback(() => {
    activeTurnIdRef.current = null;
    setTurns([]);
  }, []);

  const loadSessionTurns = React.useCallback((detail: ChatSessionDetail) => {
    activeTurnIdRef.current = null;
    const loaded: ConversationTurn[] = [];
    const msgs = detail.messages ?? [];
    for (let i = 0; i < msgs.length; i += 1) {
      const m = msgs[i];
      if (m.role !== "user") continue;
      const nextMsg = msgs[i + 1]?.role === "assistant" ? msgs[i + 1] : null;
      const tel = nextMsg?.telemetry ?? null;
      const abstained = Boolean(tel?.abstained);
      loaded.push({
        id: nextMsg?.id || m.id,
        query: m.content,
        lang: ((tel?.detected_lang as SupportedLang) || "auto") as SupportedLang,
        pipelineMode: (tel?.pipeline_mode as PipelineMode) || "optimized",
        voiceEnabled: false,
        openuiText: nextMsg?.openui_raw || "",
        isStreaming: false,
        citations: nextMsg?.citations ?? [],
        verifiedCitations: [],
        strippedCitations: [],
        telemetry: tel,
        stageState: {
          currentStage: "done",
          statusMessage: abstained
            ? "Abstained (insufficient evidence)"
            : "Completed",
          completedStages: ["cache", "retrieval", "generation", "done"],
          abstained,
          cacheHit: tel?.cache_tier ?? null,
        },
        error: null,
        createdAt: m.created_at ? Date.parse(m.created_at) : Date.now(),
      });
    }
    setTurns(loaded);
  }, []);

  const isStreaming = turns.some((t) => t.isStreaming);
  const latestTurn = turns.length > 0 ? turns[turns.length - 1] : null;

  return {
    turns,
    latestTurn,
    isStreaming,
    connectionStatus,
    sendQuery,
    sendAudioQuery,
    sendBargeIn,
    clearTurns,
    loadSessionTurns,
    reconnect: connect,
  };
}
