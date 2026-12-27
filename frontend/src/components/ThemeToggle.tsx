import { Monitor, Moon, Sun } from "lucide-react";
import { themeChoices, type ThemeChoice } from "../theme";

const icons = { light: Sun, dark: Moon, system: Monitor };

export function ThemeToggle({ choice, change }: { choice: ThemeChoice; change: (value: ThemeChoice) => void }) {
  return <div className="theme-toggle" role="group" aria-label="Theme">
    {themeChoices.map(item => {
      const Icon = icons[item.value];
      return <button key={item.value} type="button" aria-pressed={choice === item.value} title={item.label + " theme"}
        onClick={() => change(item.value)}><Icon size={14} strokeWidth={2} aria-hidden="true" /><span>{item.label}</span></button>;
    })}
  </div>;
}
