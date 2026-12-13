"use client";
import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";

/**
 * Log-in / sign-up form — presentation only. Submitting does nothing: no request is made and nothing
 * typed here is read, stored or sent. The app itself has no accounts (it runs on loopback only).
 */
export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const signup = mode === "signup";
  return (
    <div className="mx-auto max-w-md animate-fade-up">
      <p className="eyebrow">{signup ? "Get started" : "Welcome back"}</p>
      <h1 className="mt-4 text-4xl leading-[1.05] font-bold sm:text-5xl">
        {signup ? "Create your " : "Log in to "}
        <span className="serif-accent">{signup ? "account" : "Soundseed"}</span>
      </h1>
      <p className="mt-3 text-fg-muted">
        {signup ? "Start turning songs into campaigns." : "Pick up where you left off."}
      </p>

      <Card className="mt-8 p-6 sm:p-8">
        <form onSubmit={(e) => e.preventDefault()} noValidate className="space-y-5">
          {signup ? (
            <Field label="Artist or label name">
              {({ id }) => <input id={id} className="field" autoComplete="off" />}
            </Field>
          ) : null}
          <Field label="Email">
            {({ id }) => <input id={id} type="email" className="field" placeholder="you@example.com" autoComplete="off" />}
          </Field>
          <Field label="Password" hint={signup ? "At least 8 characters." : undefined}>
            {({ id, describedBy }) => (
              <input id={id} type="password" className="field" autoComplete="off" aria-describedby={describedBy} />
            )}
          </Field>
          {signup ? null : (
            <div className="flex items-center justify-between text-sm">
              <label className="flex cursor-pointer items-center gap-2 text-fg-muted">
                <input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" />
                Remember me
              </label>
              <button type="button" className="text-violet hover:text-accent-strong">
                Forgot password?
              </button>
            </div>
          )}
          <Button type="submit" variant="primary" size="lg" className="w-full">
            {signup ? "Create account" : "Log in"}
          </Button>
        </form>
      </Card>

      <p className="mt-6 text-center text-sm text-fg-muted">
        {signup ? "Already have an account? " : "New to Soundseed? "}
        <Link href={signup ? "/login" : "/signup"} className="font-semibold text-violet hover:text-accent-strong">
          {signup ? "Log in" : "Create an account"}
        </Link>
      </p>
    </div>
  );
}
