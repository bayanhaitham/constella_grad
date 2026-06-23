import Link from "next/link";
import { AlertCircle, AlertTriangle, Info, ShieldAlert } from "lucide-react";
import { toneForSeverity } from "./dashboard-utils";

const ICONS = {
  danger: ShieldAlert,
  warning: AlertTriangle,
  info: Info,
  success: AlertCircle,
};

export default function AttentionItem({ item }) {
  const tone = toneForSeverity(item.severity);
  const Icon = ICONS[tone] || Info;

  return (
    <article className={`co-attention-item co-tone-${tone}`}>
      <div className="co-attention-icon" aria-hidden="true">
        <Icon size={17} />
      </div>
      <div className="co-attention-body">
        <div className="co-attention-meta">
          <span className={`co-badge co-badge-${tone}`}>{item.severityLabel}</span>
          {item.projectName ? <span>{item.projectName}</span> : null}
          {item.taskName ? <span>{item.taskName}</span> : null}
        </div>
        <h3>{item.title}</h3>
        <p>{item.description}</p>
      </div>
      <Link href={item.href} className="co-btn co-btn-secondary">
        {item.cta}
      </Link>
    </article>
  );
}
