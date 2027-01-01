"use client";

import { ChevronUp, Square } from "lucide-react";
import { useLayoutEffect, useRef, useState, type PointerEvent } from "react";

type Vector = [number, number];
type PointerGesture = { pointer: number; centered: boolean; neutral?: number };
type Gesture = PointerGesture | { key: string };
const directions: Record<string, Vector> = {
  ArrowUp: [0, 1], ArrowDown: [0, -1], ArrowLeft: [-1, 0], ArrowRight: [1, 0],
};

function deflection(event: PointerEvent<HTMLButtonElement>, gesture: PointerGesture): Vector {
  const { left, top, width, height } = event.currentTarget.getBoundingClientRect();
  const radius = Math.min(width, height) * 0.31;
  if (!radius) return [0, 0];
  const x = (event.clientX - left - width / 2) / radius;
  const y = (top + height / 2 - event.clientY) / radius;
  const distance = Math.hypot(x, y);
  // Accept taps anywhere on the resting knob. A drag from the middle
  // has a smaller dead zone, so low speeds stay easy to reach.
  gesture.neutral ??= distance <= 0.62 ? Math.max(0.2, distance + 0.08) : 0.2;
  if (distance <= gesture.neutral) return [0, 0];
  const reach = Math.min(1, (distance - gesture.neutral) / (1 - gesture.neutral));
  return [x / distance * reach, y / distance * reach];
}

interface JoystickProps {
  enabled: boolean;
  speed: number;
  label: string;
  onCenter?: () => void;
  onActiveChange: (active: boolean) => void;
  onStick: (x: number, y: number) => void;
  cancelRef: React.RefObject<() => void>;
}

export function Joystick({ enabled, speed, label, onCenter, onActiveChange, onStick, cancelRef }: Readonly<JoystickProps>) {
  const gesture = useRef<Gesture | null>(null);
  const output = useRef(onStick);
  const activeChange = useRef(onActiveChange);
  const [offset, setOffset] = useState<Vector>([0, 0]);

  useLayoutEffect(() => { output.current = onStick; }, [onStick]);
  useLayoutEffect(() => { activeChange.current = onActiveChange; }, [onActiveChange]);

  function release() {
    const previous = gesture.current;
    if (!previous) return;
    gesture.current = null;
    activeChange.current(false);
    setOffset([0, 0]);
    if ("key" in previous || !previous.centered) output.current(0, 0);
  }

  useLayoutEffect(() => {
    cancelRef.current = release;
    const visibility = () => { if (document.hidden) release(); };
    window.addEventListener("blur", release);
    window.addEventListener("pagehide", release);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.removeEventListener("blur", release);
      window.removeEventListener("pagehide", release);
      document.removeEventListener("visibilitychange", visibility);
      release();
    };
  }, [cancelRef, enabled, speed]);

  function move([x, y]: Vector) {
    activeChange.current(true);
    setOffset([x, y]);
    output.current(x * speed, y * speed);
  }

  function pointerGesture(id: number) {
    const current = gesture.current;
    return current && "pointer" in current && current.pointer === id ? current : null;
  }

  function track(event: PointerEvent<HTMLButtonElement>) {
    const current = pointerGesture(event.pointerId);
    if (!current) return;
    const vector = deflection(event, current);
    if (!vector[0] && !vector[1]) {
      // Retire the captured gesture at neutral. Drift after stopping must
      // not restart a drive until the operator touches the stick again.
      if (!current.centered) release();
      return;
    }
    if (!enabled) {
      // When drive is locked, only a deliberate centre tap can stop.
      release();
      return;
    }
    current.centered = false;
    move(vector);
  }

  function cancelPointer(event: PointerEvent<HTMLButtonElement>) {
    if (pointerGesture(event.pointerId)) release();
  }

  return (
    <button type="button" className="rp-joy" aria-label={label}
      aria-keyshortcuts={enabled ? "ArrowUp ArrowDown ArrowLeft ArrowRight Escape" : "Escape"}
      data-drive-enabled={enabled} data-stop-enabled={Boolean(onCenter)} disabled={!enabled && !onCenter}
      onPointerDown={(event) => {
        if ((!enabled && !onCenter) || gesture.current || event.button !== 0 || !event.isPrimary) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        gesture.current = { pointer: event.pointerId, centered: true };
        track(event);
      }}
      onPointerMove={(event) => {
        if (!pointerGesture(event.pointerId)) return;
        if (!(event.buttons & 1)) return release();
        track(event);
      }}
      onPointerUp={(event) => {
        const current = pointerGesture(event.pointerId);
        if (!current) return;
        release();
        if (current.centered) onCenter?.();
      }}
      onLostPointerCapture={cancelPointer} onPointerCancel={cancelPointer}
      onClick={event => {
        // Keyboard and assistive activation have no preceding pointer event.
        if (event.detail === 0) onCenter?.();
      }}
      onContextMenu={(event) => event.preventDefault()}
      onBlur={release}
      onKeyDown={(event) => {
        if (event.repeat && (event.key === "Enter" || event.key === " ")) event.preventDefault();
        if (!enabled || !Object.hasOwn(directions, event.key)) return;
        event.preventDefault();
        if (gesture.current || event.repeat) return;
        gesture.current = { key: event.key };
        move(directions[event.key]);
      }}
      onKeyUp={(event) => {
        const current = gesture.current;
        if (current && "key" in current && current.key === event.key) release();
      }}>
      <span className="rp-ticks" />
      {[0, 90, 180, 270].map(angle => (
        <span key={angle} className="rp-dir" style={{ transform: "rotate(" + angle + "deg)" }}>
          <ChevronUp size={24} strokeWidth={2.6} aria-hidden />
        </span>
      ))}
      <span className="rp-rim" />
      <span className="rp-knob" style={{ translate: offset[0] * 81 + "% " + -offset[1] * 81 + "%" }}>
        {!offset[0] && !offset[1]
          ? <span className="rp-center" aria-hidden><Square fill="currentColor" />STOP</span>
          : <span className="rp-grip" />}
      </span>
    </button>
  );
}
