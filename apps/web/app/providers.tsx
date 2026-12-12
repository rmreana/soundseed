"use client";
import type { ReactNode } from "react";
import { CapabilitiesProvider } from "@/components/CapabilitiesProvider";
import { ToastProvider } from "@/components/ui/Toast";

export function Providers({ children }: { children: ReactNode }) {
  return (
    <ToastProvider>
      <CapabilitiesProvider>{children}</CapabilitiesProvider>
    </ToastProvider>
  );
}
