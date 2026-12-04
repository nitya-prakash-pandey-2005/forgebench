// Minimal typings for d3-force-3d (MIT) - the package ships none.
declare module "d3-force-3d" {
  export interface SimNode { id: string; x?: number; y?: number; z?: number; vx?: number; vy?: number; vz?: number; [k: string]: unknown }
  export interface SimLink { source: string | SimNode; target: string | SimNode; [k: string]: unknown }
  export interface Force { (alpha: number): void }
  export interface LinkForce extends Force {
    id(fn: (n: SimNode) => string): LinkForce;
    distance(d: number | ((l: SimLink) => number)): LinkForce;
    strength(s: number | ((l: SimLink) => number)): LinkForce;
  }
  export interface ManyBody extends Force { strength(s: number): ManyBody }
  export interface Simulation {
    force(name: string, f: Force | null): Simulation;
    stop(): Simulation;
    tick(n?: number): Simulation;
    nodes(): SimNode[];
  }
  export function forceSimulation(nodes: SimNode[], numDimensions?: number): Simulation;
  export function forceLink(links: SimLink[]): LinkForce;
  export function forceManyBody(): ManyBody;
  export interface PosForce extends Force { strength(s: number): PosForce }
  export function forceX(x?: number): PosForce;
  export function forceY(y?: number): PosForce;
  export function forceZ(z?: number): PosForce;
  export function forceCenter(x?: number, y?: number, z?: number): Force;
}
