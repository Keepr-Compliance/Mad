/**
 * BACKLOG-4307: the app version, small, in the bottom right corner of the
 * screen. The parent must be `relative` with room in its bottom padding.
 */
import React from "react";
import { useAppVersion } from "../../hooks/useAppVersion";

export function VersionLabel(): React.ReactElement | null {
  const version = useAppVersion();
  if (!version) return null;
  return (
    <p
      data-testid="version-label"
      className="absolute text-[11px] leading-none"
      style={{
        color: "#868B9A",
        right: "max(0.5rem, env(safe-area-inset-right))",
        bottom: "max(3px, env(safe-area-inset-bottom))",
      }}
    >
      <span className="sr-only">Version </span>
      {version}
    </p>
  );
}
