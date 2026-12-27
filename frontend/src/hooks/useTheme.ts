import { useEffect, useState } from "react";
import { applyTheme, resolveTheme, storedChoice, type ThemeChoice } from "../theme";

const darkQuery = "(prefers-color-scheme: dark)";

/** The current theme choice, the theme it resolves to, and a setter; follows OS changes when set to Auto. */
export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>(storedChoice);
  const [prefersDark, setPrefersDark] = useState(() => window.matchMedia?.(darkQuery).matches ?? false);

  useEffect(() => {
    const media = window.matchMedia?.(darkQuery);
    if (!media) return;
    const change = (event: MediaQueryListEvent) => setPrefersDark(event.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);

  useEffect(() => { applyTheme(choice, prefersDark); }, [choice, prefersDark]);

  return { choice, theme: resolveTheme(choice, prefersDark), setChoice };
}
