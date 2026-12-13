"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ModeBadge } from "./ModeBadge";
import { Logo } from "./Logo";
import { cn } from "@/lib/cn";

/** Only pages that exist in the app. */
const NAV = [
  { href: "/", label: "Home", match: (p: string) => p === "/" },
  { href: "/campaigns/new", label: "Upload", match: (p: string) => p === "/campaigns/new" },
  {
    href: "/campaigns",
    label: "Projects",
    match: (p: string) => p === "/campaigns" || (p.startsWith("/campaigns/") && p !== "/campaigns/new"),
  },
  // Suite: creation modules; each action is one text request to the API.
  { href: "/suite", label: "Suite", match: (p: string) => p === "/suite" },
  { href: "/roadmap", label: "Roadmap", match: (p: string) => p === "/roadmap" },
];

export function Header() {
  const pathname = usePathname() ?? "/";
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ink-0/85 backdrop-blur-xl">
      <div className="mx-auto flex h-[4.5rem] max-w-7xl items-center justify-between gap-4 px-4 sm:px-8">
        <nav aria-label="Main" className="flex items-center gap-1 sm:gap-2">
          {NAV.map((n) => {
            const active = n.match(pathname);
            return (
              <Link
                key={n.href}
                href={n.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "rounded-lg px-2.5 py-2 text-[0.95rem] transition-colors sm:px-3",
                  active ? "bg-maroon-2 text-violet" : "text-fg hover:text-violet",
                )}
              >
                {n.label}
              </Link>
            );
          })}
        </nav>
        <div className="flex items-center gap-4">
          <Link
            href="/login"
            aria-current={pathname === "/login" || pathname === "/signup" ? "page" : undefined}
            className="rounded-lg px-2.5 py-2 text-[0.95rem] whitespace-nowrap text-fg-muted transition-colors hover:text-violet"
          >
            Log in
          </Link>
          <ModeBadge />
          <span aria-hidden className="hidden h-6 w-px bg-line-strong md:block" />
          <Link href="/" className="flex items-center rounded-lg" aria-label="Soundseed home">
            <Logo />
          </Link>
        </div>
      </div>
    </header>
  );
}
