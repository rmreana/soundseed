import Link from "next/link";
import { ModeBadge } from "./ModeBadge";
import { Logo } from "./Logo";

export function Header() {
  return (
    <header className="sticky top-0 z-40 border-b border-line/70 bg-ink-0/80 backdrop-blur-xl">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2 rounded-lg" aria-label="Soundseed home">
            <Logo />
          </Link>
          <nav aria-label="Main" className="hidden sm:block">
            <Link href="/campaigns" className="text-sm text-fg-muted transition-colors hover:text-fg">
              Campaigns
            </Link>
          </nav>
        </div>
        <div className="flex items-center gap-3">
          <Link href="/campaigns" className="text-sm text-fg-muted hover:text-fg sm:hidden">
            Campaigns
          </Link>
          <ModeBadge />
        </div>
      </div>
    </header>
  );
}
