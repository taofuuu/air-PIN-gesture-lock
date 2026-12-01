import { Moon, Sun } from "lucide-react";

import { ACCENTS, useTheme } from "../context/ThemeContext";

export default function ThemeSwitcher() {
  const { theme, toggleTheme, accent, setAccent } = useTheme();

  return (
    <div className="flex items-center gap-2">
      <div
        className="flex items-center gap-1.5 rounded-lg px-2 py-1.5"
        style={{ backgroundColor: "var(--surface-2)", border: "1px solid var(--border)" }}
        title="Accent color"
      >
        {ACCENTS.map((item) => {
          const active = accent === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setAccent(item.id)}
              aria-label={`Accent ${item.label}`}
              title={item.label}
              className="h-3.5 w-3.5 rounded-full transition-transform cursor-pointer"
              style={{
                backgroundColor: item.swatch,
                transform: active ? "scale(1.18)" : "scale(1)",
                outline: active ? "2px solid var(--text)" : "none",
                outlineOffset: "2px",
              }}
            />
          );
        })}
      </div>

      <button
        type="button"
        onClick={toggleTheme}
        aria-label="Toggle dark or light theme"
        title={theme === "dark" ? "Switch to Light mode" : "Switch to Dark mode"}
        className="flex h-8 w-8 items-center justify-center rounded-lg transition cursor-pointer"
        style={{
          backgroundColor: "var(--surface-2)",
          border: "1px solid var(--border)",
          color: "var(--text-muted)",
        }}
      >
        {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
      </button>
    </div>
  );
}
