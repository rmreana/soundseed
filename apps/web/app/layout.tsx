import type { Metadata, Viewport } from "next";
import Link from "next/link";
import { connection } from "next/server";
import "./globals.css";
import { display, displayExt, sans, sansExt } from "./fonts";
import { Providers } from "./providers";
import { Header } from "@/components/layout/Header";
import { ApiStatusBanner } from "@/components/layout/ApiStatusBanner";

export const metadata: Metadata = {
  title: { default: "Soundseed — Turn one song into an entire campaign", template: "%s · Soundseed" },
  description: "Upload a song and get a short-form video campaign: analysis, creative concepts and rendered videos.",
  referrer: "no-referrer",
};

export const viewport: Viewport = { themeColor: "#212121", colorScheme: "dark" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // F-025: every page is rendered per request so Next.js can put the proxy's CSP nonce on its scripts.
  // A prerendered (static) page would carry scripts without a nonce and be blocked by the CSP.
  await connection();
  return (
    <html lang="en" className={`${display.variable} ${displayExt.variable} ${sans.variable} ${sansExt.variable}`}>
      <body className="grain bg-ink-0 text-fg">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[200] focus:rounded-lg focus:bg-accent focus:px-3 focus:py-2 focus:text-accent-ink"
        >
          Skip to content
        </a>
        <Providers>
          <Header />
          <ApiStatusBanner />
          <main id="main" className="mx-auto w-full max-w-6xl px-4 pt-10 pb-24 sm:px-6 sm:pt-16">
            {children}
          </main>
          <footer className="border-t border-line">
            <div className="mx-auto flex max-w-7xl flex-col gap-4 px-4 py-7 text-sm sm:flex-row sm:items-center sm:justify-between sm:px-8">
              <span className="font-semibold">Soundseed</span>
              <nav aria-label="Footer" className="flex gap-6 text-fg">
                <Link href="/campaigns/new" className="hover:text-violet">Upload</Link>
                <Link href="/campaigns" className="hover:text-violet">Projects</Link>
              </nav>
              <span className="text-xs text-fg-subtle">For artists and record labels</span>
            </div>
            <p className="pb-6 text-center text-xs text-fg-subtle">
              Runs locally on your machine. Scores are heuristic estimates, not predictions of views or engagement.
            </p>
          </footer>
        </Providers>
      </body>
    </html>
  );
}
