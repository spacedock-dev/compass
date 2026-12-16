import { useEffect, useState } from 'react';
import { useShell } from '../shell/context';

/* The release the running server reports: undefined until it answers, null when it reports none. One call
   per Help visit, made by Help and passed down, so the links render once with the right address. */
export function useReleaseVersion(): string | null | undefined {
  const { runtime } = useShell();
  const [version, setVersion] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const controller = new AbortController();
    void runtime.client.getHealth(controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      const reported = result.kind === 'ok' ? result.body?.version : null;
      setVersion(typeof reported === 'string' ? reported : null);
    });
    return () => controller.abort();
  }, [runtime]);
  return version;
}
