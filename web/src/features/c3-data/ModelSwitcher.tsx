/**
 * Segmented radio group that picks the active model.
 *
 * Arrow keys only move focus; Space, Enter or a click picks. Picking starts a switch (after a
 * confirmation), so it must not happen just by arrowing past an option.
 */

import { useState, type KeyboardEvent, type RefObject } from "react";
import type { ModelSummary } from "../../api/c3";
import { metricValue } from "./evaluation";
import { percent } from "./format";

interface ModelSwitcherProps {
  models: ModelSummary[];
  activeId: string;
  disabled: boolean;
  onPick: (model: ModelSummary) => void;
  groupRef: RefObject<HTMLDivElement>;
}

function caption(model: ModelSummary, isActive: boolean): string {
  if (isActive) return "Active";
  const accuracy = metricValue(model.metrics, "accuracy");
  return model.status === "registered" || accuracy === null ? "Not evaluated" : `Accuracy ${percent(accuracy, 1)}`;
}

export function ModelSwitcher({ models, activeId, disabled, onPick, groupRef }: ModelSwitcherProps) {
  // Name then version, so an option never changes place when another model becomes active.
  const options = [...models].sort(
    (a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version, undefined, { numeric: true }),
  );
  const [focusedId, setFocusedId] = useState<string | null>(null);
  // Roving tab stop: where the arrows left it, else the active model.
  const tabStop = [focusedId, activeId].find((id) => options.some((m) => m.model_id === id)) ?? options[0]?.model_id;

  function onKeyDown(event: KeyboardEvent, index: number) {
    const last = options.length - 1;
    const next = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowDown: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      ArrowUp: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setFocusedId(options[next].model_id);
    groupRef.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
  }

  return (
    <div>
      <div
        ref={groupRef}
        role="radiogroup"
        aria-label="Choose the active model"
        aria-describedby="model-switcher-help"
        className="inline-flex max-w-full flex-wrap gap-1 rounded-xl border border-border bg-surface-2 p-1"
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setFocusedId(null);
        }}
      >
        {options.map((model, index) => {
          const checked = model.model_id === activeId;
          return (
            <button
              key={model.model_id}
              type="button"
              role="radio"
              aria-checked={checked}
              tabIndex={model.model_id === tabStop ? 0 : -1}
              disabled={disabled}
              onClick={() => {
                if (!checked) onPick(model);
              }}
              onKeyDown={(event) => onKeyDown(event, index)}
              className={`min-w-40 rounded-lg border px-4 py-2 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-60 ${
                checked ? "border-primary bg-surface shadow-card" : "border-transparent hover:bg-surface"
              }`}
            >
              <span className="block text-sm font-semibold text-ink">
                {model.name} <span className="font-normal text-muted">{model.version}</span>
              </span>
              <span className={`block text-xs ${checked ? "font-medium text-success" : "text-muted"}`}>
                {caption(model, checked)}
              </span>
            </button>
          );
        })}
      </div>
      <p id="model-switcher-help" className="sr-only">
        Arrow keys move between models. Press Space or Enter to switch to one.
      </p>
    </div>
  );
}
