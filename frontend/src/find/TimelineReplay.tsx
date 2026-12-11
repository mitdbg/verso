/**
 * Interactive 1933–1955 Timeline Replay scrubber for Map and Movement Network views.
 * Steps strictly across documented stops without ever bridging undocumented gaps.
 */
import { useEffect, useState } from "react";

export const TIMELINE_MIN = 1933;
export const TIMELINE_MAX = 1955;

const MILESTONES: { year: number; label: string }[] = [
  { year: 1933, label: "1933" },
  { year: 1938, label: "1938 Anschluss" },
  { year: 1940, label: "1940 Paris / ERR" },
  { year: 1945, label: "1945 Munich CCP" },
  { year: 1955, label: "1955 Repatriation" },
];

export function TimelineReplay({
  from,
  to,
  onChange,
  onReset,
  caption = "Documented stops only — undocumented ownership gaps are never bridged.",
}: {
  from: number | null;
  to: number | null;
  onChange: (from: number, to: number) => void;
  onReset: () => void;
  caption?: string;
}) {
  const [playing, setPlaying] = useState(false);
  const [windowMode, setWindowMode] = useState<"cumulative" | "single">("cumulative");

  const active = from !== null && to !== null && from >= TIMELINE_MIN && to <= TIMELINE_MAX;
  const cursor = active ? to : TIMELINE_MAX;

  const applyYear = (year: number, mode: "cumulative" | "single" = windowMode) => {
    const clamped = Math.max(TIMELINE_MIN, Math.min(TIMELINE_MAX, year));
    if (mode === "single") {
      onChange(clamped, clamped);
    } else {
      onChange(TIMELINE_MIN, clamped);
    }
  };

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => {
      const next = cursor >= TIMELINE_MAX ? TIMELINE_MIN : cursor + 1;
      applyYear(next, windowMode);
      if (next >= TIMELINE_MAX) {
        setPlaying(false);
      }
    }, 1150);
    return () => window.clearInterval(timer);
  }, [playing, cursor, windowMode]);

  const togglePlay = () => {
    if (playing) {
      setPlaying(false);
      return;
    }
    const startYear = !active || cursor >= TIMELINE_MAX ? TIMELINE_MIN : cursor + 1;
    applyYear(startYear, windowMode);
    setPlaying(true);
  };

  const switchMode = (nextMode: "cumulative" | "single") => {
    setWindowMode(nextMode);
    if (active) {
      applyYear(cursor, nextMode);
    }
  };

  return (
    <section className="pv-timeline-bar" aria-label="1933–1955 timeline replay">
      <div className="pv-timeline-top">
        <div className="pv-timeline-controls">
          <button
            type="button"
            className={`pv-btn${playing ? " is-primary" : ""}`}
            onClick={togglePlay}
            aria-label={playing ? "Pause timeline replay" : "Play 1933–1955 timeline replay"}
          >
            {playing ? "Pause" : "▶ Replay 1933–1955"}
          </button>
          <span className="pv-timeline-readout" aria-live="polite">
            {active
              ? from === to
                ? `Year ${to}`
                : `${from}–${to}`
              : "All documented years"}
          </span>
          <div className="pv-seg pv-seg-words pv-timeline-mode" role="group" aria-label="Timeline window mode">
            <button
              type="button"
              aria-pressed={windowMode === "cumulative"}
              onClick={() => switchMode("cumulative")}
            >
              Cumulative
            </button>
            <button
              type="button"
              aria-pressed={windowMode === "single"}
              onClick={() => switchMode("single")}
            >
              Single year
            </button>
          </div>
          {active && (
            <button
              type="button"
              className="pv-link"
              onClick={() => { setPlaying(false); onReset(); }}
            >
              All years
            </button>
          )}
        </div>
        <span className="pv-meta pv-timeline-caption">{caption}</span>
      </div>

      <div className="pv-timeline-track">
        <input
          type="range"
          min={TIMELINE_MIN}
          max={TIMELINE_MAX}
          step={1}
          value={cursor}
          aria-label="Replay year (1933 to 1955)"
          onChange={e => {
            setPlaying(false);
            applyYear(Number(e.target.value), windowMode);
          }}
        />
        <div className="pv-timeline-ticks">
          {MILESTONES.map(m => (
            <button
              key={m.year}
              type="button"
              className={`pv-timeline-tick${active && cursor === m.year ? " is-on" : ""}`}
              onClick={() => {
                setPlaying(false);
                applyYear(m.year, windowMode);
              }}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}
