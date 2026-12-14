import React from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Cpu,
  Grid3x3,
  Moon,
  Radio,
} from "lucide-react";
import type { NavPage, TimezoneMode } from "../types/api";

interface LayoutProps {
  activePage: NavPage;
  onNavigate: (page: NavPage) => void;
  timezone: TimezoneMode;
  onTimezoneChange: (tz: TimezoneMode) => void;
  observationRange?: string;
  children: React.ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavPage;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "overview", label: "Network Overview", icon: Activity },
  { id: "incidents", label: "Incident Explorer", icon: AlertTriangle },
  { id: "heatmap", label: "Cell Health Map", icon: Grid3x3 },
  { id: "sleeping", label: "Sleeping Cells", icon: Moon },
  { id: "diagnostics", label: "Pipeline Diagnostics", icon: Cpu },
];

export const Layout: React.FC<LayoutProps> = ({
  activePage,
  onNavigate,
  timezone,
  onTimezoneChange,
  observationRange,
  children,
}) => {
  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-[var(--brand-bg)] text-[var(--brand-text)]">
      {/* Blue-to-Purple Gradient Sidebar */}
      <aside className="w-full lg:w-64 brand-sidebar-gradient text-white shrink-0 flex flex-col border-b lg:border-b-0 lg:border-r border-white/15">
        <div className="px-5 py-5 border-b border-white/15 flex items-center gap-3">
          <div className="h-9 w-9 rounded-lg bg-white/20 border border-white/25 flex items-center justify-center shrink-0">
            <Radio className="h-5 w-5 text-white" />
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight text-white">
              SignalShift
            </h1>
            <p className="text-xs text-[#E2E4FF]">Network Operations Console</p>
          </div>
        </div>

        <nav className="p-3 flex lg:flex-col gap-1 overflow-x-auto" aria-label="Primary">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onNavigate(item.id)}
                className={`flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium whitespace-nowrap text-left ${
                  isActive ? "brand-nav-active" : "brand-nav-inactive"
                }`}
              >
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    isActive ? "text-white" : "text-white/80"
                  }`}
                />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="hidden lg:block mt-auto p-4 border-t border-white/15 text-xs text-[#E2E4FF] space-y-1">
          <div className="font-medium text-white/90">Handover Ref</div>
          <div className="font-mono text-white">NOC-3160</div>
          <div className="pt-2 text-white/75">480 Cells · 160 Sites · 48h</div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="bg-[var(--brand-card)] border-b border-[var(--brand-border)] px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-[var(--brand-text)]">
              {NAV_ITEMS.find((n) => n.id === activePage)?.label}
            </h2>
            {observationRange && (
              <p className="text-xs text-[var(--brand-text-secondary)] mt-0.5">
                Observation window: {observationRange}
              </p>
            )}
          </div>

          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-[var(--brand-text-secondary)]" />
            <span className="text-xs font-medium text-[var(--brand-text-secondary)]">Timezone:</span>
            <div
              className="inline-flex rounded-lg border border-[var(--brand-border)] bg-[var(--brand-blue-light)] p-0.5"
              role="group"
              aria-label="Timezone toggle"
            >
              {(["UTC", "IST"] as const).map((tz) => (
                <button
                  key={tz}
                  type="button"
                  onClick={() => onTimezoneChange(tz)}
                  className={`px-2.5 py-1 text-xs font-semibold rounded-md transition-colors ${
                    timezone === tz
                      ? "bg-white text-[var(--brand-primary-dark)] shadow-xs"
                      : "text-[var(--brand-text-secondary)] hover:text-[var(--brand-text)]"
                  }`}
                >
                  {tz}
                </button>
              ))}
            </div>
          </div>
        </header>

        <main className="flex-1 p-6 max-w-[1440px] w-full mx-auto">
          {children}
        </main>
      </div>
    </div>
  );
};
