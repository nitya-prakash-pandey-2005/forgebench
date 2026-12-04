import { useQuery } from "@tanstack/react-query";
import { api, runPath } from "./api";
import { useRun } from "./run";

/** Query hook scoped to the selected run; disabled until a run is known. */
export function useRunQuery<T>(key: string, path: string, opts: { enabled?: boolean; staleTime?: number } = {}) {
  const { run } = useRun();
  return useQuery<T>({
    queryKey: [key, run, path],
    queryFn: () => api<T>(runPath(run as string, path)),
    enabled: !!run && (opts.enabled ?? true),
    staleTime: opts.staleTime ?? 15_000,
  });
}
