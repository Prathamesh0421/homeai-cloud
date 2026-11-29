/** Keyboard helpers for the C3 pages: dialog focus handling and focus after an action. */

import { useCallback, useEffect, useRef, useState } from "react";

const FOCUSABLE =
  'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])';

/**
 * For a dialog that is mounted only while open. Moves focus to ``initialRef`` on open, keeps Tab
 * inside the panel, closes on Escape, and returns focus to the opener if it is still on the page.
 */
export function useDialogFocus<P extends HTMLElement, I extends HTMLElement>(onClose: () => void) {
  const panelRef = useRef<P>(null);
  const initialRef = useRef<I>(null);
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    initialRef.current?.focus();

    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        close.current();
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const items = [...panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = items[0];
      const last = items[items.length - 1];
      if (!first) return;
      // Focus can fall to <body> when the focused button is disabled; bring it back in.
      const outside = !panelRef.current.contains(document.activeElement);
      if (e.shiftKey && (outside || document.activeElement === first)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (outside || document.activeElement === last)) {
        e.preventDefault();
        first.focus();
      }
    }

    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (opener?.isConnected) opener.focus();
    };
  }, []);

  return { panelRef, initialRef };
}

type Target = () => HTMLElement | null | undefined;
type FocusOptions = { always?: boolean; from?: Target };

/**
 * Focus an element after an action, once it exists and is enabled (a button is disabled while its
 * request runs). Focus is only moved if it was lost: on <body>, on a disabled control, or inside
 * ``from`` (something about to disappear). If the user has moved somewhere else in the meantime
 * it is left alone, unless ``always`` is set.
 */
export function useFocusRequest(): (target: Target, options?: FocusOptions) => void {
  const pending = useRef<({ target: Target } & FocusOptions) | null>(null);
  const [, setRequests] = useState(0); // a new request needs a render for the effect to run

  // No dependency list on purpose: a request waits across renders until its target can take focus.
  useEffect(() => {
    const request = pending.current;
    if (!request) return;
    const element = request.target();
    if (!element || element.matches(":disabled")) return; // try again after the next render
    const current = document.activeElement;
    const lost =
      !current ||
      current === document.body ||
      current.matches(":disabled") ||
      Boolean(request.from?.()?.contains(current));
    if (request.always || lost) element.focus();
    pending.current = null;
  });

  return useCallback((target: Target, options?: FocusOptions) => {
    pending.current = { target, ...options };
    setRequests((count) => count + 1);
  }, []);
}
