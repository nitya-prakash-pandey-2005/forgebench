import { Component, lazy, Suspense, useEffect, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { Tooltip } from "radix-ui";
import { Toaster } from "sonner";
import { Shell } from "./components/Shell";
import { Empty, ErrorBox, Skeleton } from "./components/ui";
import { match, navigate, useLocation } from "./lib/router";
import { useRunQuery } from "./lib/queries";
import type { Overview as OV } from "./lib/api";
import { RunProvider, useRun } from "./lib/run";
import Overview from "./pages/Overview";

const Explorer = lazy(() => import("./pages/Explorer"));
const TaskDetail = lazy(() => import("./pages/TaskDetail"));
const Families = lazy(() => import("./pages/Families"));
const Calibration = lazy(() => import("./pages/Calibration"));
const Evidence = lazy(() => import("./pages/Evidence"));
const Review = lazy(() => import("./pages/Review"));
const Galaxy = lazy(() => import("./pages/Galaxy"));

const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } });

class Boundary extends Component<{ children: ReactNode; resetKey: string }, { error: unknown }> {
  state = { error: null as unknown };
  static getDerivedStateFromError(error: unknown) {
    return { error };
  }
  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }
  render() {
    return this.state.error ? <ErrorBox error={this.state.error} /> : this.props.children;
  }
}

function PageFallback() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-10 w-80" />
      <div className="grid grid-cols-4 gap-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28" />)}</div>
      <Skeleton className="h-80" />
    </div>
  );
}

/** /flagship: deep link to the run's flagship task (handy for demos and screenshots). */
function Flagship() {
  const ov = useRunQuery<OV>("overview", "/overview");
  const id = ov.data?.flagship?.id;
  useEffect(() => {
    if (id) navigate(`/task/${encodeURIComponent(id)}`, { replace: true });
  }, [id]);
  if (ov.data && !id) return <Empty title="This run has no flagship task" />;
  return <PageFallback />;
}

function Routes() {
  const { path } = useLocation();
  const { run, loading, error, runs } = useRun();
  if (error) return <ErrorBox error={error} />;
  if (loading) return <PageFallback />;
  if (!run || !runs?.runs?.length)
    return <Empty title="No runs found" hint={<>Run <code className="text-ember-2">python -m forgebench run --profile demo</code> to create one under <code>out/runs/</code>, then reload.</>} />;
  let page: ReactNode;
  let m: Record<string, string> | null;
  if (path === "/") page = <Overview />;
  else if (path === "/tasks") page = <Explorer />;
  else if (path === "/flagship") page = <Flagship />;
  else if ((m = match("/task/:id", path))) page = <TaskDetail id={m.id} />;
  else if (path === "/families" || (m = match("/families/:id", path))) page = <Families />;
  else if (path === "/calibration") page = <Calibration />;
  else if (path === "/evidence") page = <Evidence />;
  else if (path === "/review") page = <Review />;
  else if (path === "/galaxy") page = <Galaxy />;
  else page = <Empty title="Page not found" hint={path} />;
  return (
    <Boundary resetKey={path + run}>
      <Suspense fallback={<PageFallback />}>{page}</Suspense>
    </Boundary>
  );
}

export function App() {
  return (
    <QueryClientProvider client={qc}>
      <MotionConfig reducedMotion="user">
        <Tooltip.Provider delayDuration={150}>
          <RunProvider>
            <Shell>
              <Routes />
            </Shell>
          </RunProvider>
          <Toaster theme="dark" position="bottom-right" toastOptions={{ style: { background: "#10131d", border: "1px solid rgb(255 255 255 / 0.1)", color: "#eceef6" } }} />
        </Tooltip.Provider>
      </MotionConfig>
    </QueryClientProvider>
  );
}
