import { useEffect, useState } from "react";
import { get } from "./api";
import { errorText } from "./errors";

export interface Resource<T> {
  data: T | null;
  error: string | null;
  /** Whether an answer has come, which may itself be null. */
  loaded: boolean;
  refresh: () => void;
}

const CHANGED = "undercover-changed";

/** Have the page fetch what it shows again at once, as something has changed. */
export function refreshPage(): void {
  window.dispatchEvent(new Event(CHANGED));
}

/** Fetch a path from the API, and again `pollMs` after each answer unless it is
 * null, so requests never pile up when the answers are slow. */
export function useResource<T>(
  path: string,
  pollMs: number | null,
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const again = () => {
      if (live && pollMs !== null) timer = setTimeout(load, pollMs);
    };
    const load = () => {
      void get<T>(path)
        .then(
          (value) => {
            if (live) {
              setData(value);
              setLoaded(true);
              setError(null);
            }
          },
          (reason: unknown) => {
            if (live) {
              setError(errorText(reason));
            }
          },
        )
        .then(again);
    };
    load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [path, pollMs, version]);

  useEffect(() => {
    const again = () => {
      setVersion((v) => v + 1);
    };
    window.addEventListener(CHANGED, again);
    return () => {
      window.removeEventListener(CHANGED, again);
    };
  }, []);

  return {
    data,
    error,
    loaded,
    refresh: () => {
      setVersion((v) => v + 1);
    },
  };
}
