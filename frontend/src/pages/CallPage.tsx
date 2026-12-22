import {
  BarVisualizer,
  LiveKitRoom,
  RoomAudioRenderer,
  TrackToggle,
  useRoomContext,
  useVoiceAssistant,
} from "@livekit/components-react";
import { Track } from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, type CallSessionCreated } from "../api/client";

type Phase =
  | { kind: "idle" }
  | { kind: "checking-mic" }
  | { kind: "mic-denied" }
  | { kind: "starting" }
  | { kind: "in-call"; call: CallSessionCreated }
  | { kind: "ended"; message: string }
  | { kind: "error"; message: string; otherSessionId?: string };

const AGENT_JOIN_TIMEOUT_MS = 20_000;

async function checkMicrophone(): Promise<boolean> {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((t) => t.stop());
    return true;
  } catch {
    return false;
  }
}

export function CallPage() {
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });

  const start = useCallback(async () => {
    setPhase({ kind: "checking-mic" });
    if (!navigator.mediaDevices || !(await checkMicrophone())) {
      setPhase({ kind: "mic-denied" });
      return; // FR-CALL-7: no session is created without a microphone
    }
    setPhase({ kind: "starting" });
    try {
      setPhase({ kind: "in-call", call: await api.startCall() });
    } catch (e) {
      if (e instanceof ApiError && e.code === "session_already_active") {
        setPhase({
          kind: "error",
          message: "You already have a call open, maybe in another tab.",
          otherSessionId: e.problem.session_id as string | undefined,
        });
      } else if (e instanceof ApiError && e.code === "daily_call_limit_reached") {
        setPhase({ kind: "error", message: "You've used today's calls. You can call Aria again after midnight IST." });
      } else if (e instanceof ApiError) {
        setPhase({ kind: "error", message: e.problem.detail ?? e.problem.title });
      } else setPhase({ kind: "error", message: "Could not start the call. Please try again." });
    }
  }, []);

  const endOther = useCallback(
    async (sessionId: string) => {
      await api.endCall(sessionId).catch(() => undefined);
      await start();
    },
    [start],
  );

  const onCallEnded = useCallback((message: string) => setPhase({ kind: "ended", message }), []);

  if (phase.kind === "in-call") {
    return <InCall call={phase.call} onEnded={onCallEnded} />;
  }

  return (
    <section className="card call-card">
      <h1>Talk to Aria</h1>
      <p className="muted">
        Aria is an AI assistant. She can recommend a Nivara card, explain fees and rewards, answer questions, and
        arrange an application or a callback. Calls last up to 10 minutes.
      </p>

      {phase.kind === "mic-denied" && (
        <div className="notice" role="alert">
          <strong>Microphone access is needed.</strong> Allow microphone access for this site in your browser's
          address bar or settings, then try again.
        </div>
      )}
      {phase.kind === "error" && (
        <div className="notice error" role="alert">
          {phase.message}
          {phase.otherSessionId && (
            <button className="button" onClick={() => void endOther(phase.otherSessionId!)}>
              End the other call and start here
            </button>
          )}
        </div>
      )}
      {phase.kind === "ended" && <div className="notice">{phase.message}</div>}

      <button
        className="button primary big"
        onClick={() => void start()}
        disabled={phase.kind === "checking-mic" || phase.kind === "starting"}
      >
        {phase.kind === "checking-mic"
          ? "Checking microphone…"
          : phase.kind === "starting"
            ? "Connecting…"
            : phase.kind === "ended"
              ? "Start a new call"
              : "Talk to an advisor"}
      </button>
    </section>
  );
}

function InCall({ call, onEnded }: { call: CallSessionCreated; onEnded: (message: string) => void }) {
  const endedRef = useRef(false);
  const finish = useCallback(
    (message: string) => {
      if (endedRef.current) return;
      endedRef.current = true;
      void api.endCall(call.session_id).catch(() => undefined); // idempotent on the server
      onEnded(message);
    },
    [call.session_id, onEnded],
  );

  return (
    <LiveKitRoom
      serverUrl={call.livekit_url}
      token={call.token}
      connect
      audio
      video={false}
      onDisconnected={() => finish("Call ended. Thanks for talking to Nivara Bank.")}
      onError={() => finish("The call was interrupted. Please try again.")}
      className="card call-card"
    >
      <CallStage maxSeconds={call.max_duration_seconds} onFail={finish} />
      <RoomAudioRenderer />
    </LiveKitRoom>
  );
}

const STATE_LABEL: Record<string, string> = {
  disconnected: "Disconnected",
  connecting: "Connecting…",
  initializing: "Aria is joining…",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Aria is speaking",
};

function CallStage({ maxSeconds, onFail }: { maxSeconds: number; onFail: (message: string) => void }) {
  const room = useRoomContext();
  const { state, audioTrack, agent } = useVoiceAssistant();
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const id = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (agent) return;
    const id = window.setTimeout(() => {
      onFail("The advisor is unavailable right now. Please try again in a minute.");
      void room.disconnect();
    }, AGENT_JOIN_TIMEOUT_MS);
    return () => window.clearTimeout(id);
  }, [agent, onFail, room]);

  const remaining = Math.max(0, maxSeconds - elapsed);
  const mmss = `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`;

  return (
    <div className="stage">
      <p className="state" aria-live="polite">
        {agent ? (STATE_LABEL[state] ?? state) : "Waiting for Aria to join…"}
      </p>
      <BarVisualizer state={state} trackRef={audioTrack} barCount={7} className="visualizer" />
      <p className="muted timer" aria-label="Time remaining">
        {mmss} left
      </p>
      <div className="controls">
        <TrackToggle source={Track.Source.Microphone} className="button">
          Mute / unmute
        </TrackToggle>
        <button className="button danger" onClick={() => void room.disconnect()}>
          End call
        </button>
      </div>
    </div>
  );
}
