/** Light, dark or the same as the computer. Each browser remembers its own, and
 * index.html applies it before the page is first drawn. */
export type Theme = "light" | "dark" | "system";

const KEY = "undercover-theme";

export function readTheme(): Theme {
  const saved = localStorage.getItem(KEY);
  return saved === "light" || saved === "dark" ? saved : "system";
}

export function saveTheme(theme: Theme): void {
  localStorage.setItem(KEY, theme);
  document.documentElement.dataset.theme = theme;
}
