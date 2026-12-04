import React, { createContext, useContext, useState, useEffect } from "react";

const ThemeContext = createContext({
  theme: "light",
  setTheme: () => {},
  toggleTheme: () => {},
  compactMode: false,
  setCompactMode: () => {},
  toggleCompactMode: () => {},
});

export function ThemeProvider({ children }) {
  const [theme, setThemeState] = useState(() => {
    return localStorage.getItem("theme") || "light";
  });

  const [compactMode, setCompactModeState] = useState(() => {
    const saved = localStorage.getItem("carebridge_compact");
    return saved === "true";
  });

  const applyTheme = (targetTheme) => {
    const root = document.documentElement;
    const isDark = targetTheme === "dark";
    root.setAttribute("data-theme", isDark ? "dark" : "light");
    if (isDark) {
      root.classList.add("dark-theme");
      root.classList.remove("light-theme");
      document.body.classList.add("dark-theme");
      document.body.classList.remove("light-theme");
    } else {
      root.classList.add("light-theme");
      root.classList.remove("dark-theme");
      document.body.classList.add("light-theme");
      document.body.classList.remove("dark-theme");
    }
  };

  useEffect(() => {
    applyTheme(theme);
    localStorage.setItem("theme", theme);
  }, [theme]);

  useEffect(() => {
    const root = document.documentElement;
    if (compactMode) {
      root.setAttribute("data-density", "compact");
      document.body.classList.add("density-compact");
    } else {
      root.removeAttribute("data-density");
      document.body.classList.remove("density-compact");
    }
    localStorage.setItem("carebridge_compact", String(compactMode));
  }, [compactMode]);

  const setTheme = (newTheme) => {
    setThemeState(newTheme);
  };

  const toggleTheme = () => {
    setThemeState((prev) => (prev === "dark" ? "light" : "dark"));
  };

  const setCompactMode = (val) => {
    setCompactModeState(Boolean(val));
  };

  const toggleCompactMode = () => {
    setCompactModeState((prev) => !prev);
  };

  return (
    <ThemeContext.Provider
      value={{
        theme,
        setTheme,
        toggleTheme,
        compactMode,
        setCompactMode,
        toggleCompactMode,
      }}
    >
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error("useTheme must be used within a ThemeProvider");
  }
  return context;
}

export default ThemeContext;
