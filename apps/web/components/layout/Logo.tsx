export function Logo({ className }: { className?: string }) {
  return (
    <span className={className}>
      <span className="flex items-center gap-2.5">
        <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden>
          <rect width="30" height="30" rx="8" fill="#44202f" />
          <rect x="7.5" y="12" width="1.8" height="6" rx="0.9" fill="#f472b6" />
          <rect x="11.1" y="8.5" width="1.8" height="13" rx="0.9" fill="#f472b6" />
          <rect x="14.7" y="10.5" width="1.8" height="9" rx="0.9" fill="#ff1a8c" />
          <rect x="18.3" y="7" width="1.8" height="16" rx="0.9" fill="#f472b6" />
          <rect x="21.9" y="12.5" width="1.8" height="5" rx="0.9" fill="#f472b6" />
        </svg>
        <span className="hidden font-display text-xl font-bold tracking-tight sm:inline">Soundseed</span>
      </span>
    </span>
  );
}
