import { useMemo, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { Html, OrbitControls, Stars } from "@react-three/drei";
import { Bloom, EffectComposer } from "@react-three/postprocessing";
import { useReducedMotion } from "motion/react";
import { forceCenter, forceLink, forceManyBody, forceSimulation, forceX, forceY, forceZ, type SimLink, type SimNode } from "d3-force-3d";
import type { GalaxyResp } from "../lib/api";
import { navigate } from "../lib/router";
import type { ColorBy } from "../pages/Galaxy";

type P = { id: string; x: number; y: number; z: number; color: string; title: string; size: number; valid: boolean };
type L = SimLink & { family: boolean; w: number };

export default function GalaxyCanvas({ data, colorBy, palette }: { data: GalaxyResp; colorBy: ColorBy; palette: Record<string, string> }) {
  const reduce = useReducedMotion();
  const [hover, setHover] = useState<P | null>(null);
  const layout = useMemo(() => {
    const nodes: SimNode[] = (data.nodes ?? []).map((n) => ({ id: n.id }));
    const ids = new Set(nodes.map((n) => n.id));
    const links: L[] = (data.links ?? [])
      .filter((l) => ids.has(l.source) && ids.has(l.target))
      .map((l) => ({ source: l.source, target: l.target, family: l.type === "family", w: l.weight ?? 0.3 }));
    forceSimulation(nodes, 3)
      .force("link", forceLink(links).id((n) => n.id).distance((l) => ((l as L).family ? 6 : 14)).strength((l) => Math.min(1, (l as L).w + 0.15)))
      .force("charge", forceManyBody().strength(-28))
      .force("center", forceCenter(0, 0, 0))
      .force("x", forceX(0).strength(0.06))
      .force("y", forceY(0).strength(0.06))
      .force("z", forceZ(0).strength(0.06))
      .stop()
      .tick(300);
    // normalise into a sphere of radius ~42 so the camera always frames the whole dataset
    const r = Math.max(1, ...nodes.map((n) => Math.hypot(n.x ?? 0, n.y ?? 0, n.z ?? 0)));
    for (const n of nodes) {
      n.x = ((n.x ?? 0) / r) * 42;
      n.y = ((n.y ?? 0) / r) * 42;
      n.z = ((n.z ?? 0) / r) * 42;
    }
    return { pos: new Map(nodes.map((n) => [n.id, n])), links };
  }, [data]);
  const points: P[] = useMemo(
    () =>
      (data.nodes ?? []).map((n) => {
        const p = layout.pos.get(n.id);
        const key = String((colorBy === "tier" ? n.tier ?? (n.origin === "variant" ? "variant" : "root") : n[colorBy]) ?? "none");
        return {
          id: n.id, x: p?.x ?? 0, y: p?.y ?? 0, z: p?.z ?? 0, color: palette[key] ?? "#8aa3b5", title: n.title ?? n.id,
          size: 0.55 + Math.min(1, (n.n_tests ?? 2) / 12) * 0.6, valid: n.status !== "rejected",
        };
      }),
    [data, layout, colorBy, palette],
  );
  const segs = useMemo(() => {
    const arr: number[] = [];
    const idOf = (x: string | SimNode) => (typeof x === "string" ? x : x.id);
    for (const l of layout.links) {
      const a = layout.pos.get(idOf(l.source));
      const b = layout.pos.get(idOf(l.target));
      if (a && b) arr.push(a.x ?? 0, a.y ?? 0, a.z ?? 0, b.x ?? 0, b.y ?? 0, b.z ?? 0);
    }
    return new Float32Array(arr);
  }, [layout]);
  return (
    <Canvas camera={{ position: [0, 8, 108], fov: 50 }} dpr={[1, 2]} gl={{ antialias: true, powerPreference: "high-performance" }} aria-label="3D similarity galaxy of tasks">
      <color attach="background" args={["#07081a"]} />
      <ambientLight intensity={0.6} />
      <pointLight position={[60, 60, 60]} intensity={2} />
      <Stars radius={260} depth={60} count={2500} factor={4} saturation={0} fade speed={reduce ? 0 : 0.6} />
      <lineSegments>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[segs, 3]} />
        </bufferGeometry>
        <lineBasicMaterial color="#7fdcff" transparent opacity={0.18} />
      </lineSegments>
      {points.map((p) => (
        <mesh
          key={p.id}
          position={[p.x, p.y, p.z]}
          onPointerOver={(e) => {
            e.stopPropagation();
            setHover(p);
            document.body.style.cursor = "pointer";
          }}
          onPointerOut={() => {
            setHover(null);
            document.body.style.cursor = "";
          }}
          onClick={() => navigate(`/task/${encodeURIComponent(p.id)}`)}
        >
          <sphereGeometry args={[hover?.id === p.id ? p.size * 1.8 : p.size, 16, 16]} />
          <meshStandardMaterial color={p.valid ? p.color : "#ff4d57"} emissive={p.valid ? p.color : "#ff4d57"} emissiveIntensity={1.6} toneMapped={false} />
        </mesh>
      ))}
      {hover && (
        <Html position={[hover.x, hover.y, hover.z]} style={{ pointerEvents: "none" }}>
          <div className="translate-x-3 -translate-y-1/2 whitespace-nowrap rounded-[3px] border border-line-strong bg-surface-2/95 px-2.5 py-1.5 text-[12px] text-fg shadow-xl">
            <div className="font-medium">{hover.title}</div>
            <div className="font-mono text-[10.5px] text-dim">{hover.id}</div>
          </div>
        </Html>
      )}
      <OrbitControls enableDamping autoRotate={!reduce && !hover} autoRotateSpeed={0.45} makeDefault />
      <EffectComposer>
        <Bloom intensity={1.1} luminanceThreshold={0.15} luminanceSmoothing={0.4} mipmapBlur />
      </EffectComposer>
    </Canvas>
  );
}
