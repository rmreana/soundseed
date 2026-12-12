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
      className="-mx-4 flex gap-1 overflow-x-auto border-b border-line px-4 sm:mx-0 sm:px-0"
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
              "relative flex shrink-0 items-center gap-2 px-3.5 py-3 text-sm font-medium transition-colors",
              selected ? "text-fg" : "text-fg-subtle hover:text-fg-muted",
            )}
          >
            {it.icon}
            {it.label}
            {it.badge}
            <span
              aria-hidden
              className={cn(
                "absolute inset-x-2 -bottom-px h-0.5 rounded-full transition-colors",
                selected ? "bg-accent" : "bg-transparent",
              )}
            />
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
