export type Theme = "system" | "light" | "dark";

/** public/theme.js sets it before the first paint. */
export function themeOf(): Theme {
  const set = document.documentElement.dataset.theme;
  return set === "light" || set === "dark" ? set : "system";
}

export function chooseTheme(theme: Theme): void {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem("nexus.theme", theme);
  } catch {
    // Storage can be switched off. Then the choice lasts until the page is closed.
  }
}
