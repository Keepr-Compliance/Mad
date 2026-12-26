import { useEffect, useState } from "react";
import { systemService } from "../services/systemService";

/** The running app's version, or null while loading or when it cannot be read (BACKLOG-1293). */
export function useAppVersion(): string | null {
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    systemService
      .getAppVersion()
      .then((result) => {
        if (!cancelled && result.success && result.data) setVersion(result.data.version);
      })
      .catch(() => {
        // getAppVersion never rejects; the label simply stays hidden.
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return version;
}
