import { useState, useEffect, useCallback } from 'react';

// Set at build time; ends up in the built files, so never a secret.
export const API_BASE: string = import.meta.env.VITE_EBOT_URL || 'http://localhost:3001/api/ebot';

export function useEBot() {
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    fetch(`${API_BASE}/status`)
      .then((r) => (r.ok ? setConnected(true) : setConnected(false)))
      .catch(() => setConnected(false));
  }, []);

  const callEBot = useCallback(async (message: string): Promise<string> => {
    setLoading(true);
    try {
      let resp: Response;
      try {
        resp = await fetch(`${API_BASE}/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message }),
        });
      } catch (err) {
        setConnected(false);
        throw err instanceof Error ? err : new Error('eBot unavailable');
      }
      // The server answered, even if with an error, so it is not offline.
      setConnected(true);
      if (!resp.ok) throw new Error(`eBot error (${resp.status})`);
      const data = await resp.json();
      return data.text || data.response || JSON.stringify(data);
    } finally {
      setLoading(false);
    }
  }, []);

  const generateQuery = useCallback(
    (description: string) =>
      callEBot(`Generate a SQL query for the following requirement. Return ONLY the SQL query.\n\nRequirement: ${description}`),
    [callEBot],
  );

  const explainQuery = useCallback(
    (query: string) =>
      callEBot(`Explain this SQL query step by step in plain language:\n\n${query}`),
    [callEBot],
  );

  return { connected, loading, generateQuery, explainQuery };
}
