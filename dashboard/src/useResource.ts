import { useEffect, useState } from "react";
import { get } from "./api";

export interface Resource<T> {
  data: T | null;
  error: string | null;
  refresh: () => void;
}

/** Fetch a path from the API, and again every `pollMs` unless it is null. */
export function useResource<T>(
  path: string,
  pollMs: number | null,
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    const load = () => {
      get<T>(path).then(
        (value) => {
          if (live) {
            setData(value);
            setError(null);
          }
        },
        (reason: unknown) => {
          if (live) {
            setError(reason instanceof Error ? reason.message : String(reason));
          }
        },
      );
    };
    load();
    const timer = pollMs === null ? undefined : setInterval(load, pollMs);
    return () => {
      live = false;
      clearInterval(timer);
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
