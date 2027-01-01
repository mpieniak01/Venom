"use client";

import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  Bot, ChevronDown, CircleStop, Ellipsis, Gauge, Joystick as StickIcon,
  Maximize, Minimize, Move, Wifi, WifiOff, Zap,
} from "lucide-react";
import { useLanguage } from "@/lib/i18n";
import { Joystick } from "./joystick";

const labels = {
  pl: {
    online: "Połączono", offline: "Brak połączenia", battery: "Bateria", more: "Więcej", functions: "Funkcje",
    center: "Dotknij środka, aby zatrzymać", expand: "Pełny ekran", exit: "Zwiń", control: "Sterowanie", arrows: "Strzałki",
    fresh: "aktualna", low: "niski poziom", critical: "krytyczny poziom", charging: "ładowanie", stale: "dane nieaktualne", missing: "brak danych",
    speed: "Limit prędkości", levels: ["Wolno", "Normalnie", "Szybko"], actions: "Szybkie akcje",
  },
  en: {
    online: "Connected", offline: "Disconnected", battery: "Battery", more: "More", functions: "Functions",
    center: "Tap the centre to stop", expand: "Full screen", exit: "Collapse", control: "Controls", arrows: "Arrows",
    fresh: "current", low: "low", critical: "critical", charging: "charging", stale: "outdated", missing: "unavailable",
    speed: "Speed limit", levels: ["Slow", "Normal", "Fast"], actions: "Quick actions",
  },
  de: {
    online: "Verbunden", offline: "Getrennt", battery: "Akku", more: "Mehr", functions: "Funktionen",
    center: "Zum Stoppen die Mitte antippen", expand: "Vollbild", exit: "Verkleinern", control: "Steuerung", arrows: "Pfeile",
    fresh: "aktuell", low: "niedrig", critical: "kritisch", charging: "lädt", stale: "veraltet", missing: "nicht verfügbar",
    speed: "Tempolimit", levels: ["Langsam", "Normal", "Schnell"], actions: "Schnellaktionen",
  },
};

export interface RobotPilotProps {
  title: string;
  device?: ReactNode;
  connected: boolean;
  battery: number | null;
  batteryStatus?: { charging?: boolean; stale?: boolean };
  batteryThresholds?: { low: number; critical: number };
  status: ReactNode;
  headerActions?: ReactNode;
  tabs: readonly { id: string; label: string; icon: ReactNode }[];
  activeTab: string;
  onTab: (id: string) => void;
  camera: ReactNode | ((batteryOverlay: ReactNode) => ReactNode);
  cameraTools?: ReactNode;
  showCamera?: boolean;
  joystickEnabled: boolean;
  onStick: (x: number, y: number) => void;
  arrows: ReactNode;
  arrowsHaveStop?: boolean;
  onStop: () => void;
  stopDisabled?: boolean;
  adjustment: ReactNode;
  actions: ReactNode;
  actionsTitle?: string;
  message?: ReactNode;
  children?: ReactNode;
  joystickHint?: string;
  moving?: boolean;
}

function PilotTabs({ tabs, activeTab, onTab }: Pick<RobotPilotProps, "tabs" | "activeTab" | "onTab">) {
  const { language } = useLanguage();
  const [more, setMore] = useState(false);
  const primary = (id: string) => id === "state" || id === tabs[0]?.id || id === tabs[1]?.id;
  return (
    <nav className="rp-nav" aria-label={labels[language].control} data-more={more}>
      {tabs.map(({ id, label, icon }) => (
        <button type="button" className={primary(id) ? "rp-tab" : "rp-tab rp-extra"}
          key={id} aria-label={label} aria-pressed={id === activeTab}
          onClick={() => { setMore(false); onTab(id); }}>
          {icon}{id === tabs[1]?.id ? <>
            <span className="rp-long">{label}</span>
            <span className="rp-short">{labels[language].functions}</span>
          </> : label}
        </button>
      ))}
      {tabs.some(tab => !primary(tab.id)) && (
        <button type="button" className="rp-tab rp-more" aria-expanded={more}
          aria-pressed={!primary(activeTab)} onClick={() => setMore(!more)}>
          <Ellipsis size={16} />
          {primary(activeTab) || more ? labels[language].more : tabs.find(tab => tab.id === activeTab)?.label}
        </button>
      )}
    </nav>
  );
}

export type RobotPilotBatteryProps = Pick<RobotPilotProps, "battery" | "batteryStatus" | "batteryThresholds"> & { overlay?: boolean };

export function RobotPilotBattery({ battery, batteryStatus, batteryThresholds, overlay = false }: RobotPilotBatteryProps) {
  const { language } = useLanguage();
  const t = labels[language];
  const value = battery !== null && Number.isFinite(battery) && battery >= 0 && battery <= 100
    ? Math.round(battery) : null;
  const low = batteryThresholds?.low ?? 20;
  const critical = batteryThresholds?.critical ?? 10;
  const state = value === null ? "missing" : batteryStatus?.stale ? "stale"
    : batteryStatus?.charging ? "charging" : value <= critical ? "critical" : value <= low ? "low" : "fresh";
  const text = value === null ? "—" : value + "%";
  const description = `${t.battery}: ${text} · ${t[state]}`;
  return <span className={overlay ? "rp-power rp-power-overlay" : "rp-power"} data-robot-battery="" data-battery-state={state}
    role="img" title={description} aria-label={description}>
    <span className="rp-battery" aria-hidden><span style={{ width: (value ?? 0) + "%" }} /></span>
    {text}{state === "charging" && <Zap size={12} aria-hidden />}
    {state === "stale" && <span className="rp-power-note" aria-hidden> · {overlay ? t.stale : "!"}</span>}
  </span>;
}

function RobotStatus({ connected, battery, batteryStatus, batteryThresholds }: Pick<RobotPilotProps, "connected" | "battery" | "batteryStatus" | "batteryThresholds">) {
  const { language } = useLanguage();
  const t = labels[language];
  const connection = connected ? t.online : t.offline;
  return <>
    <span className="rp-wifi" data-online={connected} title={connection}>
      {connected ? <Wifi size={16} /> : <WifiOff size={16} />}
      <span>{connection}</span>
    </span>
    <RobotPilotBattery battery={battery} batteryStatus={batteryStatus} batteryThresholds={batteryThresholds} />
  </>;
}

export function RobotPilot(props: Readonly<RobotPilotProps>) {
  const { language } = useLanguage();
  const t = labels[language];
  const root = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(false);
  useLayoutEffect(() => {
    const element = root.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 930));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const [expanded, setExpanded] = useState(false);
  const [options, setOptions] = useState(false);
  const [analog, setAnalog] = useState(true);
  const [stickActive, setStickActive] = useState(false);
  const [level, setLevel] = useState(1);
  const cancel = useRef(() => {});
  const pilot = props.activeTab === "pilot";
  const { onStop, stopDisabled } = props;

  function stop() {
    cancel.current();
    if (!stopDisabled) onStop();
  }

  useLayoutEffect(() => {
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape" && !event.repeat) {
        cancel.current();
        if (!stopDisabled) onStop();
        setExpanded(false);
        setOptions(false);
      }
    }
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [onStop, stopDisabled]);

  const stopButton = (
    <button type="button" className="rp-stop" aria-keyshortcuts="Escape" disabled={stopDisabled} onPointerDown={event => event.preventDefault()} onClick={stop}>
      <CircleStop size={24} strokeWidth={2.6} /> STOP <kbd>Esc</kbd>
    </button>
  );

  return (
    <div ref={root} data-robot-pilot="" data-tab={props.activeTab} data-expanded={expanded}>
      <div className="rp-head" data-options={options}>
        <span className="rp-bot"><Bot size={26} /></span>
        <h1>{props.title}</h1>
        {props.headerActions && <button className="rp-options" type="button"
          aria-label={props.title + " · " + t.more} aria-expanded={options}
          onClick={() => { cancel.current(); setOptions(!options); }}><ChevronDown size={18} /></button>}
        {props.device}
        <RobotStatus connected={props.connected} battery={props.battery} batteryStatus={props.batteryStatus} batteryThresholds={props.batteryThresholds} />
        {(!compact || !pilot) && <div className="rp-status">{props.status}</div>}
        <div className="rp-header-actions">{props.headerActions}</div>
        <button className="rp-expand" type="button" aria-label={expanded ? t.exit : t.expand}
          onClick={() => { cancel.current(); setExpanded(!expanded); }}>
          {expanded ? <Minimize size={17} /> : <Maximize size={17} />}
          <span>{expanded ? t.exit : t.expand}</span>
        </button>
        {!pilot && stopButton}
      </div>
      <PilotTabs tabs={props.tabs} activeTab={props.activeTab}
        onTab={id => { cancel.current(); setOptions(false); props.onTab(id); }} />
      {props.message}
      <div className="rp-grid" data-side={props.showCamera || pilot}>
        <div className="rp-camera rp-card" hidden={!pilot && !props.showCamera}>
          {typeof props.camera === "function"
            ? props.camera(<RobotPilotBattery overlay battery={props.battery} batteryStatus={props.batteryStatus} batteryThresholds={props.batteryThresholds} />)
            : <div className="rp-camera-frame">{props.camera}<RobotPilotBattery overlay battery={props.battery} batteryStatus={props.batteryStatus} batteryThresholds={props.batteryThresholds} /></div>}
          {props.cameraTools && <div className="rp-tools">{props.cameraTools}</div>}
        </div>
        <div className="rp-card rp-control" hidden={!pilot}>
          <div className="rp-ctop">
            <strong>{t.control}</strong>
            {compact && pilot && <div className="rp-mobile-status">{props.status}</div>}
            <div className="rp-switch" role="group" aria-label={t.control}>
              <button type="button" aria-label="Joystick" title="Joystick" aria-pressed={analog}
                onClick={() => setAnalog(true)}><StickIcon size={16} /><span>Joystick</span></button>
              <button type="button" aria-label={t.arrows} title={t.arrows} aria-pressed={!analog}
                onClick={() => { cancel.current(); setAnalog(false); }}><Move size={16} /><span>{t.arrows}</span></button>
            </div>
          </div>
          {analog ? <>
            <div className="rp-well" data-moving={props.moving}>
              <Joystick enabled={pilot && props.joystickEnabled} speed={(level + 1) / 3}
                label={"Joystick · " + t.control + " · STOP" + (pilot && !stopDisabled ? " · " + t.center : "")}
                onCenter={pilot && !stopDisabled ? stop : undefined}
                onStick={props.onStick} onActiveChange={setStickActive} cancelRef={cancel} />
            </div>
            {!props.joystickEnabled && props.joystickHint && <p className="rp-hint">{props.joystickHint}</p>}
            <div className="rp-speed-label"><Gauge size={16} />{t.speed}</div>
            <div className="rp-speed" role="group" aria-label={t.speed}>
              {t.levels.map((name, index) => (
                <button key={name} type="button" aria-pressed={level === index}
                  onClick={() => setLevel(index)}>{name}</button>
              ))}
            </div>
          </> : <div className="rp-arrows">{props.arrows}</div>}
          {pilot && (analog ? stickActive : !props.arrowsHaveStop) && stopButton}
        </div>
        <div className="rp-detail" hidden={pilot}>{props.children}</div>
      </div>
      <div className="rp-card rp-quick" hidden={!pilot}>
        <div className="rp-adjust">{props.adjustment}</div>
        <div className="rp-acts"><strong>{props.actionsTitle ?? t.actions}</strong>{props.actions}</div>
      </div>
    </div>
  );
}
