/* eslint-disable @next/next/no-img-element -- media is served by the local API, not optimizable by Next */
"use client";
import { useState, type ReactNode } from "react";
import { resolveMediaUrl } from "@/lib/urls";
import { cn } from "@/lib/cn";

/** <img> whose src must be a contract `*_url` under /api/v1/; otherwise renders the fallback. */
export function SafeImage({
  url,
  alt,
  className,
  fallback,
}: {
  url: string | null | undefined;
  alt: string;
  className?: string;
  fallback: ReactNode;
}) {
  const [failed, setFailed] = useState(false);
  const src = resolveMediaUrl(url);
  if (!src || failed) return <>{fallback}</>;
  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      // CORS-mode load: the API sends `Cross-Origin-Resource-Policy: same-site`, and Chrome treats
      // 127.0.0.1:3000 and 127.0.0.1:8000 as different sites for CORP; CORP is not applied to CORS requests.
      crossOrigin="anonymous"
      onError={() => setFailed(true)}
      className={cn("object-cover", className)}
    />
  );
}
