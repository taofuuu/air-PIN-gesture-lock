import { Link } from "react-router-dom";
import { Lock } from "lucide-react";

import ThemeSwitcher from "./ThemeSwitcher";

export default function AuthShell({ title, subtitle, children, footer }) {
  return (
    <div className="min-h-screen flex flex-col">
      <header
        style={{ backgroundColor: "var(--nav)", borderBottom: "1px solid var(--border)" }}
      >
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Link to="/login" className="flex items-center gap-2 font-semibold tracking-tight">
            <span
              className="flex h-7 w-7 items-center justify-center rounded-md"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Lock className="h-4 w-4" />
            </span>
            <span className="text-base" style={{ color: "var(--text)" }}>
              Air<span style={{ color: "var(--accent)" }}>PIN</span>
            </span>
          </Link>

          <div className="flex items-center gap-3">
            <ThemeSwitcher />
            <Link to="/login" className="btn-outline px-3 py-1.5 text-xs">
              Sign in
            </Link>
            <Link to="/register" className="btn-primary px-3 py-1.5 text-xs">
              Register
            </Link>
          </div>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <div className="w-full max-w-md">
          <div className="mb-6 text-center">
            <h1 className="text-2xl font-bold tracking-tight" style={{ color: "var(--text)" }}>
              {title}
            </h1>
            {subtitle && (
              <p className="mt-1.5 text-sm" style={{ color: "var(--text-muted)" }}>
                {subtitle}
              </p>
            )}
          </div>

          <div className="card p-6">{children}</div>

          {footer && (
            <div className="mt-4 text-center text-sm" style={{ color: "var(--text-muted)" }}>
              {footer}
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
