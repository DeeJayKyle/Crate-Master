import { ReactNode, useState } from "react";
import { AlertTriangle, FolderOpen, Info, XCircle } from "lucide-react";
import { isTauri, pickFolder } from "./engine";

export function Switch({ on, onChange, disabled, label }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      className={`switch ${on ? "on" : ""}`}
      disabled={disabled}
      onClick={() => onChange(!on)}
    />
  );
}

export function Option(props: {
  title: string;
  help: ReactNode;
  on: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
  badge?: ReactNode;
}) {
  return (
    <div className="option">
      <div className="option-text">
        <div className="option-title">
          {props.title} {props.badge}
        </div>
        <div className="option-help">{props.help}</div>
      </div>
      <Switch on={props.on} onChange={props.onChange} disabled={props.disabled} label={props.title} />
    </div>
  );
}

export function Stat(props: { label: string; value: ReactNode; foot?: ReactNode; icon?: ReactNode; tone?: string; testId?: string; go?: () => void }) {
  const Box = props.go ? "button" : "div";
  return (
    <Box className={`stat ${props.tone ? "tone-" + props.tone : ""}`} data-testid={props.testId} onClick={props.go}>
      <div className="stat-label">
        {props.icon}
        {props.label}
      </div>
      <div className="stat-value">{props.value}</div>
      {props.foot && <div className="stat-foot">{props.foot}</div>}
    </Box>
  );
}

export function Callout({ tone = "warning", children, action }: { tone?: "warning" | "info" | "error"; children: ReactNode; action?: ReactNode }) {
  const Icon = tone === "info" ? Info : tone === "error" ? XCircle : AlertTriangle;
  return (
    <div className={`callout ${tone === "warning" ? "" : tone}`} role={tone === "error" ? "alert" : "note"}>
      <Icon size={17} />
      <div>{children}</div>
      {action}
    </div>
  );
}

export function PathField(props: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  dialogTitle: string;
  label?: string;
  testId?: string;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="path-field">
      <input
        className="input mono"
        aria-label={props.label ?? props.dialogTitle}
        data-testid={props.testId}
        value={props.value}
        placeholder={props.placeholder}
        spellCheck={false}
        onChange={(e) => props.onChange(e.target.value)}
      />
      {isTauri && (
        <button
          className="btn"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              const p = await pickFolder(props.dialogTitle, props.value || undefined);
              if (p) props.onChange(p);
            } finally {
              setBusy(false);
            }
          }}
        >
          <FolderOpen size={15} /> Browse…
        </button>
      )}
    </div>
  );
}

export function Empty({ icon, title, children }: { icon: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      {icon}
      <div style={{ fontWeight: 600, color: "var(--text-2)" }}>{title}</div>
      {children && <div className="small">{children}</div>}
    </div>
  );
}

export function Bars({ data, total }: { data: [string, number][]; total?: number }) {
  const max = Math.max(1, ...data.map(([, n]) => n));
  const sum = total ?? data.reduce((a, [, n]) => a + n, 0);
  return (
    <div className="bars">
      {data.map(([label, n]) => (
        <div className="bar-row" key={label}>
          <div className="ellipsis" title={label}>
            {label}
          </div>
          <div className="bar-track" title={`${Math.round((n / Math.max(1, sum)) * 100)}%`}>
            <div className="bar-fill" style={{ width: `${(n / max) * 100}%` }} />
          </div>
          <div className="num muted small" style={{ textAlign: "right" }}>
            {n}
          </div>
        </div>
      ))}
    </div>
  );
}
