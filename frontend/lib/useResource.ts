"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError } from "./api";

export function errorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

type Resource<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
};

/** Fetch-on-mount with a real loading/error/data split — a rejected promise
 * sets `error` (with the actual server message when available) instead of
 * silently collapsing into an empty `data`, so "the API failed" and "the
 * API returned nothing" never look the same in the UI.
 *
 * `fetcher` must be stable (wrap it in the caller's own `useCallback` with
 * its own dependency list, e.g. `useCallback(() => orgs.list(), [])`) —
 * this hook re-fetches whenever `fetcher`'s identity changes. */
export function useResource<T>(
  fetcher: () => Promise<T>,
  fallback = "Something went wrong. Try again."
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    fetcher()
      .then((result) => {
        setData(result);
        setLoading(false);
      })
      .catch((err) => {
        setError(errorMessage(err, fallback));
        setLoading(false);
      });
  }, [fetcher, fallback]);

  useEffect(() => {
    // Bootstraps this resource from an external system (the API) on mount
    // / whenever `fetcher` changes — not an accidental cascading setState.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    reload();
  }, [reload]);

  return { data, error, loading, reload };
}
