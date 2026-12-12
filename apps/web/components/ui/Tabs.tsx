"use client";
import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/cn";

export interface TabItem<K extends string> {
  key: K;
  label: string;
  icon?: ReactNode;
  badge?: ReactNode;
}

/** WAI-ARIA tablist with roving focus (arrow keys / Home / End). */
export function Tabs<K extends string>({
  items,
  value,
  onChange,
  idBase,
  label,
}: {
  items: TabItem<K>[];
  value: K;
  onChange: (k: K) => void;
  idBase: string;
  label: string;
}) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    let next = -1;
    if (e.key === "ArrowRight") next = (i + 1) % items.length;
    else if (e.key === "ArrowLeft") next = (i - 1 + items.length) % items.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = items.length - 1;
    if (next >= 0) {
      e.preventDefault();
      const item = items[next];
      if (item) {
        onChange(item.key);
        refs.current[next]?.focus();
      }
    }
  };
  return (
    <div
      role="tablist"
      aria-label={label}
      className="-mx-4 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0"
    >
      {items.map((it, i) => {
        const selected = it.key === value;
        return (
          <button
            key={it.key}
            ref={(el) => {
              refs.current[i] = el;
            }}
            role="tab"
            type="button"
            id={`${idBase}-tab-${it.key}`}
            aria-selected={selected}
            aria-controls={`${idBase}-panel-${it.key}`}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(it.key)}
            onKeyDown={(e) => onKey(e, i)}
            className={cn(
              "flex shrink-0 grow basis-auto items-center gap-2.5 rounded-lg border px-3.5 py-3 text-left text-sm whitespace-nowrap transition-colors",
              selected
                ? "border-maroon-line bg-maroon-2 font-semibold text-violet"
                : "border-line bg-ink-1 text-fg hover:border-line-strong",
            )}
          >
            <span aria-hidden className="font-mono text-[0.6875rem] text-violet">
              {String(i + 1).padStart(2, "0")}
            </span>
            <span>{it.label}</span>
            {it.badge ? <span className="ml-auto flex items-center">{it.badge}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({
  idBase,
  tabKey,
  active,
  children,
}: {
  idBase: string;
  tabKey: string;
  active: boolean;
  children: ReactNode;
}) {
  if (!active) return null;
  return (
    <div
      role="tabpanel"
      id={`${idBase}-panel-${tabKey}`}
      aria-labelledby={`${idBase}-tab-${tabKey}`}
      tabIndex={0}
      className="animate-fade-up pt-8 focus-visible:outline-none"
    >
      {children}
    </div>
  );
}
