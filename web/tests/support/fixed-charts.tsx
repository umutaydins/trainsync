import { cloneElement, isValidElement, type ReactElement, type ReactNode } from "react";

/**
 * `recharts` with a `ResponsiveContainer` that draws its chart at a fixed size: jsdom measures
 * nothing, so the real one draws no SVG at all (tried in the P9.8 plan). Production code keeps
 * the real container. Use it as
 * `vi.mock("recharts", async (original) => (await import("./support/fixed-charts")).fixedRecharts(await original()))`.
 */
export function fixedRecharts<T extends object>(actual: T): T {
  function ResponsiveContainer({ children, height }: { children?: ReactNode; height?: number | string }) {
    if (!isValidElement(children)) return null;
    return cloneElement(children as ReactElement<{ width?: number; height?: number }>, {
      width: 600,
      height: typeof height === "number" ? height : 220,
    });
  }
  return { ...actual, ResponsiveContainer };
}
