import { useEffect, useRef } from "react";
import { useQuery, type UseQueryOptions } from "@tanstack/react-query";

/**
 * Live query: same contract as the old usePoll, backed by TanStack Query.
 * Pauses in background tabs; refetches on focus.
 */
export function useLive<T = any>(
  key: unknown[],
  fn: () => Promise<T>,
  intervalMs = 6000,
  options?: Omit<UseQueryOptions<T, Error, T, any[]>, "queryKey" | "queryFn">,
) {
  return useQuery<T, Error, T, any[]>({
    queryKey: key,
    queryFn: fn,
    refetchInterval: intervalMs,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    staleTime: Math.min(intervalMs, 2000),
    retry: 1,
    ...options,
  });
}

/** Subscribe to the server-sent activity stream. */
export function useActivityStream(onEvent: (event: any) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    let source: EventSource | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;

    const connect = () => {
      if (cancelled) return;
      source = new EventSource("/api/stream");
      source.addEventListener("activity", (event) => {
        try { handler.current(JSON.parse((event as MessageEvent).data)); } catch { /* ignore malformed frames */ }
      });
      source.onerror = () => {
        source?.close();
        retry = setTimeout(connect, 3000);
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (retry) clearTimeout(retry);
      source?.close();
    };
  }, []);
}
