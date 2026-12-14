import React from "react";

interface MetricCardProps {
  title: string;
  value: string;
  subtitle?: string;
  icon: React.ComponentType<{ className?: string }>;
  tone?: "default" | "lavender" | "danger" | "info" | "warning" | "success";
}

const TONE_MAP = {
  default: "bg-[#EDF3FF] text-[#3B5CC4]",
  lavender: "bg-[#F2EEFC] text-[#6D4EC2]",
  danger: "bg-red-50 text-red-700",
  info: "bg-blue-50 text-blue-700",
  warning: "bg-amber-50 text-amber-700",
  success: "bg-emerald-50 text-emerald-700",
};

export const MetricCard: React.FC<MetricCardProps> = ({
  title,
  value,
  subtitle,
  icon: Icon,
  tone = "default",
}) => {
  return (
    <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-4 shadow-xs">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-[var(--brand-text-secondary)]">
            {title}
          </p>
          <p className="text-2xl font-bold text-[var(--brand-text)] mt-1 tabular-nums">
            {value}
          </p>
          {subtitle && (
            <p className="text-xs text-[var(--brand-text-secondary)] mt-1">{subtitle}</p>
          )}
        </div>
        <div className={`p-2 rounded-lg shrink-0 ${TONE_MAP[tone]}`}>
          <Icon className="h-5 w-5" />
        </div>
      </div>
    </div>
  );
};
