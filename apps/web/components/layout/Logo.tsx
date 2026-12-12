export function Logo({ className }: { className?: string }) {
  return (
    <span className={className}>
      <span className="flex items-center gap-2">
        <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden>
          <rect width="26" height="26" rx="8" fill="#d4ff3a" />
          <rect x="6" y="11" width="2.4" height="8" rx="1.2" fill="#0b0f00" />
          <rect x="10.2" y="7" width="2.4" height="12" rx="1.2" fill="#0b0f00" />
          <rect x="14.4" y="9.5" width="2.4" height="9.5" rx="1.2" fill="#0b0f00" />
          <rect x="18.6" y="13" width="2.4" height="6" rx="1.2" fill="#0b0f00" />
        </svg>
        <span className="font-display text-lg font-bold tracking-tight">Soundseed</span>
      </span>
    </span>
  );
}
