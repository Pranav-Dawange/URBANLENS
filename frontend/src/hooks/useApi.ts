/**
 * src/hooks/useApi.ts
 * ===================
 * Reusable hook for async API calls with loading/error/data state.
 *
 * Usage:
 *   const { data, loading, error, execute } = useApi(getWards);
 *   // data: T | null, loading: boolean, error: string | null
 *   // execute() fires the call; also call on mount or on user action.
 *
 * For calls with arguments:
 *   const { data, loading, error, execute } = useApi(() => getPrediction(locationId));
 *   useEffect(() => { execute(); }, [locationId]);
 */

import { useState, useCallback } from 'react';

export interface ApiState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  execute: (...args: unknown[]) => Promise<void>;
}

export function useApi<T>(
  fn: (...args: unknown[]) => Promise<T>,
): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const execute = useCallback(
    async (...args: unknown[]) => {
      setLoading(true);
      setError(null);
      try {
        const result = await fn(...args);
        setData(result);
      } catch (err: unknown) {
        const msg =
          err instanceof Error
            ? err.message
            : 'An unexpected error occurred.';
        setError(msg);
      } finally {
        setLoading(false);
      }
    },
    [fn],
  );

  return { data, loading, error, execute };
}
