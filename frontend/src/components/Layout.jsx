import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { LayoutDashboard, Lock, LogOut, ShieldCheck, UserCog, Wand2 } from "lucide-react";

import { useAuth } from "../context/AuthContext";
import ThemeSwitcher from "./ThemeSwitcher";

export default function Layout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  const navItems = [
    { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
    { to: "/enrol", label: "Enrol", icon: Wand2 },
    { to: "/profile", label: "Profile", icon: UserCog },
    ...(user?.role === "admin" ? [{ to: "/admin", label: "Users", icon: ShieldCheck }] : []),
  ];

  return (
    <div className="min-h-screen flex flex-col">
      <header
        className="sticky top-0 z-30 backdrop-blur"
        style={{ backgroundColor: "var(--nav)", borderBottom: "1px solid var(--border)" }}
      >
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          {/* Left: Brand + Nav */}
          <div className="flex items-center gap-6">
            <NavLink to="/" className="flex items-center gap-2 font-semibold tracking-tight">
              <span
                className="flex h-7 w-7 items-center justify-center rounded-md"
                style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
              >
                <Lock className="h-4 w-4" />
              </span>
              <span className="text-base" style={{ color: "var(--text)" }}>
                Air<span style={{ color: "var(--accent)" }}>PIN</span>
              </span>
            </NavLink>

            <nav className="hidden sm:flex items-center gap-1">
              {navItems.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors"
                  style={({ isActive }) => ({
                    backgroundColor: isActive ? "var(--surface-2)" : "transparent",
                    color: isActive ? "var(--text)" : "var(--text-muted)",
                  })}
                >
                  <Icon className="h-4 w-4" />
                  {label}
                </NavLink>
              ))}
            </nav>
          </div>

          {/* Right: Theme + User + Logout */}
          <div className="flex items-center gap-3">
            <ThemeSwitcher />

            <div
              className="hidden md:flex items-center gap-2 rounded-lg px-2.5 py-1 text-xs"
              style={{ backgroundColor: "var(--surface-2)", border: "1px solid var(--border)" }}
            >
              <span className="font-medium" style={{ color: "var(--text)" }}>
                {user?.username}
              </span>
              <span
                className="rounded px-1.5 py-0.5 font-mono text-[10px] uppercase"
                style={{
                  backgroundColor: user?.role === "admin" ? "var(--accent-soft)" : "var(--surface)",
                  color: user?.role === "admin" ? "var(--accent)" : "var(--text-muted)",
                }}
              >
                {user?.role}
              </span>
            </div>

            <button
              type="button"
              onClick={handleLogout}
              className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              Logout
            </button>
          </div>
        </div>

        {/* Mobile Nav */}
        <nav
          className="flex sm:hidden items-center gap-1 overflow-x-auto px-4 py-2"
          style={{ borderTop: "1px solid var(--border)" }}
        >
          {navItems.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium"
              style={({ isActive }) => ({
                backgroundColor: isActive ? "var(--surface-2)" : "transparent",
                color: isActive ? "var(--text)" : "var(--text-muted)",
              })}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </NavLink>
          ))}
        </nav>
      </header>

      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
