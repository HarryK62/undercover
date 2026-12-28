import { useEffect, useState } from "react";
import { get } from "./api";

export interface Resource<T> {
  data: T | null;
  error: string | null;
  refresh: () => void;
}

/** Fetch a path from the API, and again `pollMs` after each answer unless it is
 * null, so requests never pile up when the answers are slow. */
export function useResource<T>(
  path: string,
  pollMs: number | null,
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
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
              setError(null);
            }
          },
          (reason: unknown) => {
            if (live) {
              setError(
                reason instanceof Error ? reason.message : String(reason),
              );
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

  return {
    data,
    error,
    refresh: () => {
      setVersion((v) => v + 1);
    },
  };
}
