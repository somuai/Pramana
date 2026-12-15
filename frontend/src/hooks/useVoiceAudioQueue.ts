import * as React from "react";

export interface QueuedAudioChunk {
  seq: number;
  mime_type: string;
  data_b64: string;
  clause_text?: string;
}

export interface RecordedAudioPayload {
  audio_b64: string;
  mime_type: string;
}

const WAVEFORM_BAR_COUNT = 16;
const EMPTY_BARS = new Array<number>(WAVEFORM_BAR_COUNT).fill(0.08);

function base64ToUint8Array(b64: string): Uint8Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function uint8ArrayToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

export function useVoiceAudioQueue() {
  const [isPlaying, setIsPlaying] = React.useState(false);
  const [isRecording, setIsRecording] = React.useState(false);
  const [micLevel, setMicLevel] = React.useState(0);
  const [waveformBars, setWaveformBars] = React.useState<number[]>(EMPTY_BARS);
  const [activeClauseText, setActiveClauseText] = React.useState<string | null>(
    null,
  );
  const [micError, setMicError] = React.useState<string | null>(null);

  // Playback refs
  const playbackCtxRef = React.useRef<AudioContext | null>(null);
  const activeSourcesRef = React.useRef<Set<AudioBufferSourceNode>>(new Set());
  const activeHtmlAudioRef = React.useRef<HTMLAudioElement | null>(null);
  const activeObjectUrlRef = React.useRef<string | null>(null);
  const pendingChunksRef = React.useRef<Map<number, QueuedAudioChunk>>(new Map());
  const nextSeqRef = React.useRef<number>(0);
  const nextStartTimeRef = React.useRef<number>(0);
  const isDrainingRef = React.useRef<boolean>(false);
  const epochRef = React.useRef<number>(0);

  // Recording refs
  const mediaRecorderRef = React.useRef<MediaRecorder | null>(null);
  const mediaStreamRef = React.useRef<MediaStream | null>(null);
  const recordChunksRef = React.useRef<BlobPart[]>([]);
  const analyserCtxRef = React.useRef<AudioContext | null>(null);
  const rafIdRef = React.useRef<number | null>(null);
  const stopPromiseResolveRef = React.useRef<
    ((payload: RecordedAudioPayload | null) => void) | null
  >(null);

  const ensurePlaybackContext = React.useCallback((): AudioContext | null => {
    if (typeof window === "undefined") return null;
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return null;

    if (!playbackCtxRef.current || playbackCtxRef.current.state === "closed") {
      playbackCtxRef.current = new AudioCtx();
    }
    if (playbackCtxRef.current.state === "suspended") {
      void playbackCtxRef.current.resume().catch(() => {});
    }
    return playbackCtxRef.current;
  }, []);

  const playViaHtmlAudio = React.useCallback(
    (bytes: Uint8Array, mimeType: string, epoch: number): Promise<void> => {
      return new Promise((resolve) => {
        if (epochRef.current !== epoch) {
          resolve();
          return;
        }
        const blob = new Blob([bytes.buffer as ArrayBuffer], {
          type: mimeType || "audio/mpeg",
        });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        activeHtmlAudioRef.current = audio;
        activeObjectUrlRef.current = url;

        const cleanup = () => {
          if (activeHtmlAudioRef.current === audio) {
            activeHtmlAudioRef.current = null;
          }
          if (activeObjectUrlRef.current === url) {
            URL.revokeObjectURL(url);
            activeObjectUrlRef.current = null;
          }
          resolve();
        };

        audio.onended = cleanup;
        audio.onerror = cleanup;
        void audio.play().catch(cleanup);
      });
    },
    [],
  );

  const drainQueue = React.useCallback(async () => {
    if (isDrainingRef.current) return;
    isDrainingRef.current = true;
    const epoch = epochRef.current;

    try {
      while (epochRef.current === epoch) {
        let nextChunk: QueuedAudioChunk | undefined;
        if (pendingChunksRef.current.has(nextSeqRef.current)) {
          nextChunk = pendingChunksRef.current.get(nextSeqRef.current);
          pendingChunksRef.current.delete(nextSeqRef.current);
          nextSeqRef.current += 1;
        } else {
          // If chunks arrived starting at seq 1 instead of 0, advance cleanly
          const keys = Array.from(pendingChunksRef.current.keys()).sort(
            (a, b) => a - b,
          );
          if (keys.length > 0 && nextSeqRef.current === 0 && keys[0] > 0) {
            nextSeqRef.current = keys[0];
            continue;
          }
          break;
        }

        if (!nextChunk || !nextChunk.data_b64) continue;

        setIsPlaying(true);
        if (nextChunk.clause_text) {
          setActiveClauseText(nextChunk.clause_text);
        }

        const bytes = base64ToUint8Array(nextChunk.data_b64);
        const ctx = ensurePlaybackContext();

        if (ctx) {
          try {
            const copy = bytes.buffer.slice(
              bytes.byteOffset,
              bytes.byteOffset + bytes.byteLength,
            ) as ArrayBuffer;
            const decoded = await ctx.decodeAudioData(copy);
            if (epochRef.current !== epoch) break;

            const source = ctx.createBufferSource();
            source.buffer = decoded;
            source.connect(ctx.destination);

            const now = ctx.currentTime;
            const startAt = Math.max(now, nextStartTimeRef.current);
            nextStartTimeRef.current = startAt + decoded.duration;
            activeSourcesRef.current.add(source);

            source.onended = () => {
              activeSourcesRef.current.delete(source);
              if (
                epochRef.current === epoch &&
                activeSourcesRef.current.size === 0 &&
                pendingChunksRef.current.size === 0 &&
                !isDrainingRef.current
              ) {
                setIsPlaying(false);
                setActiveClauseText(null);
              }
            };

            source.start(startAt);
            continue;
          } catch {
            // Fall through to HTMLAudio fallback if browser cannot decode stream chunk via decodeAudioData
          }
        }

        await playViaHtmlAudio(bytes, nextChunk.mime_type, epoch);
      }
    } finally {
      isDrainingRef.current = false;
      if (
        epochRef.current === epoch &&
        activeSourcesRef.current.size === 0 &&
        !activeHtmlAudioRef.current &&
        pendingChunksRef.current.size === 0
      ) {
        setIsPlaying(false);
        setActiveClauseText(null);
      }
    }
  }, [ensurePlaybackContext, playViaHtmlAudio]);

  const enqueueChunk = React.useCallback(
    (chunk: QueuedAudioChunk) => {
      pendingChunksRef.current.set(chunk.seq, chunk);
      void drainQueue();
    },
    [drainQueue],
  );

  const resetQueueEpoch = React.useCallback(() => {
    epochRef.current += 1;
    pendingChunksRef.current.clear();
    nextSeqRef.current = 0;
    nextStartTimeRef.current = 0;

    for (const source of activeSourcesRef.current) {
      try {
        source.onended = null;
        source.stop();
        source.disconnect();
      } catch {
        // ignore already stopped source
      }
    }
    activeSourcesRef.current.clear();

    if (activeHtmlAudioRef.current) {
      try {
        activeHtmlAudioRef.current.pause();
        activeHtmlAudioRef.current.src = "";
      } catch {
        // ignore
      }
      activeHtmlAudioRef.current = null;
    }

    if (activeObjectUrlRef.current) {
      URL.revokeObjectURL(activeObjectUrlRef.current);
      activeObjectUrlRef.current = null;
    }

    setIsPlaying(false);
    setActiveClauseText(null);
  }, []);

  const stop = React.useCallback(() => {
    resetQueueEpoch();
  }, [resetQueueEpoch]);

  const stopAnalyser = React.useCallback(() => {
    if (rafIdRef.current !== null) {
      cancelAnimationFrame(rafIdRef.current);
      rafIdRef.current = null;
    }
    if (analyserCtxRef.current) {
      void analyserCtxRef.current.close().catch(() => {});
      analyserCtxRef.current = null;
    }
    if (mediaStreamRef.current) {
      for (const track of mediaStreamRef.current.getTracks()) {
        track.stop();
      }
      mediaStreamRef.current = null;
    }
    setMicLevel(0);
    setWaveformBars(EMPTY_BARS);
  }, []);

  const startRecording = React.useCallback(async () => {
    setMicError(null);
    // Barge-in stop any active playback immediately when user starts speaking
    stop();

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia
    ) {
      setMicError("Microphone capture is not supported in this browser.");
      return false;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      mediaStreamRef.current = stream;
      recordChunksRef.current = [];

      const mimeCandidates = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/mp4",
        "audio/ogg;codecs=opus",
      ];
      const chosenMime =
        mimeCandidates.find((m) => MediaRecorder.isTypeSupported(m)) ?? "";

      const recorder = chosenMime
        ? new MediaRecorder(stream, { mimeType: chosenMime })
        : new MediaRecorder(stream);

      recorder.ondataavailable = (evt) => {
        if (evt.data && evt.data.size > 0) {
          recordChunksRef.current.push(evt.data);
        }
      };

      recorder.onstop = async () => {
        const mimeType = recorder.mimeType || chosenMime || "audio/webm";
        const blob = new Blob(recordChunksRef.current, { type: mimeType });
        recordChunksRef.current = [];
        stopAnalyser();
        setIsRecording(false);

        const resolver = stopPromiseResolveRef.current;
        stopPromiseResolveRef.current = null;
        if (!resolver) return;

        if (blob.size < 250) {
          setMicError(
            "Recording was too short or silent. Speak clearly for at least 1 second, then click Send Voice.",
          );
          resolver(null);
          return;
        }
        const buf = await blob.arrayBuffer();
        const b64 = uint8ArrayToBase64(new Uint8Array(buf));
        resolver({ audio_b64: b64, mime_type: mimeType });
      };

      mediaRecorderRef.current = recorder;

      // Setup AnalyserNode for real-time waveform bars
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext })
          .webkitAudioContext;
      if (AudioCtx) {
        const ctx = new AudioCtx();
        analyserCtxRef.current = ctx;
        const src = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.72;
        src.connect(analyser);

        const freqData = new Uint8Array(analyser.frequencyBinCount);
        const tick = () => {
          if (!analyserCtxRef.current) return;
          analyser.getByteFrequencyData(freqData);
          let sum = 0;
          const bars: number[] = [];
          const step = Math.max(
            1,
            Math.floor(freqData.length / WAVEFORM_BAR_COUNT),
          );
          for (let i = 0; i < WAVEFORM_BAR_COUNT; i += 1) {
            const val = freqData[Math.min(i * step, freqData.length - 1)] / 255;
            bars.push(Math.max(0.08, Math.min(1, val * 1.4)));
            sum += val;
          }
          setMicLevel(Math.min(1, (sum / WAVEFORM_BAR_COUNT) * 1.8));
          setWaveformBars(bars);
          rafIdRef.current = requestAnimationFrame(tick);
        };
        rafIdRef.current = requestAnimationFrame(tick);
      }

      recorder.start(100);
      setIsRecording(true);
      return true;
    } catch (err) {
      stopAnalyser();
      setIsRecording(false);
      setMicError(
        err instanceof Error ? err.message : "Microphone permission denied.",
      );
      return false;
    }
  }, [stop, stopAnalyser]);

  const stopRecording =
    React.useCallback((): Promise<RecordedAudioPayload | null> => {
      const recorder = mediaRecorderRef.current;
      if (!recorder || recorder.state === "inactive") {
        stopAnalyser();
        setIsRecording(false);
        return Promise.resolve(null);
      }
      return new Promise((resolve) => {
        stopPromiseResolveRef.current = resolve;
        recorder.stop();
      });
    }, [stopAnalyser]);

  const cancelRecording = React.useCallback(() => {
    stopPromiseResolveRef.current = null;
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    } else {
      stopAnalyser();
      setIsRecording(false);
    }
  }, [stopAnalyser]);

  React.useEffect(() => {
    return () => {
      resetQueueEpoch();
      stopAnalyser();
      if (playbackCtxRef.current) {
        void playbackCtxRef.current.close().catch(() => {});
        playbackCtxRef.current = null;
      }
    };
  }, [resetQueueEpoch, stopAnalyser]);

  return {
    isPlaying,
    isRecording,
    micLevel,
    waveformBars,
    activeClauseText,
    micError,
    enqueueChunk,
    resetQueue: resetQueueEpoch,
    stop,
    startRecording,
    stopRecording,
    cancelRecording,
  };
}
