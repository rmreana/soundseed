import Link from "next/link";
import { buttonClasses } from "@/components/ui/Button";

export default function NotFound() {
  return (
    <div className="mx-auto flex max-w-xl flex-col items-center py-24 text-center">
      <p className="font-display text-7xl font-bold text-accent">404</p>
      <h1 className="mt-4 text-2xl font-semibold">This track skipped.</h1>
      <p className="mt-2 text-fg-muted">The page you were looking for doesn&apos;t exist or was deleted.</p>
      <div className="mt-8 flex gap-3">
        <Link href="/campaigns" className={buttonClasses("primary")}>
          Go to campaigns
        </Link>
        <Link href="/" className={buttonClasses("ghost")}>
          Home
        </Link>
      </div>
    </div>
  );
}
