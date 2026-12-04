import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type RunsResp } from "./api";
import { setParam, useLocation } from "./router";

interface RunCtx { run: string | null; runs: RunsResp | undefined; setRun: (id: string) => void; loading: boolean; error: unknown }
const Ctx = createContext<RunCtx>({ run: null, runs: undefined, setRun: () => {}, loading: true, error: null });

export function RunProvider({ children }: { children: ReactNode }) {
  const { params } = useLocation();
  const q = useQuery({ queryKey: ["runs"], queryFn: () => api<RunsResp>("/api/runs"), refetchInterval: 30_000 });
  const wanted = params.get("run");
  const ids = q.data?.runs?.map((r) => r.id) ?? [];
  const stored = typeof localStorage !== "undefined" ? localStorage.getItem("fb.run") : null;
  const run = (wanted && ids.includes(wanted) && wanted) || (stored && ids.includes(stored) && stored) || q.data?.latest || ids[0] || null;
  useEffect(() => {
    if (run) localStorage.setItem("fb.run", run);
  }, [run]);
  const value = useMemo<RunCtx>(
    () => ({ run, runs: q.data, setRun: (id) => setParam("run", id), loading: q.isLoading, error: q.error }),
    [run, q.data, q.isLoading, q.error],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
export const useRun = () => useContext(Ctx);
