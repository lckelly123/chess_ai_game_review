import { useEffect, useRef, useState } from 'react';
import { api } from './types';
import type { Position } from './types';

export type SimilarPosition = {
  rank: number; fen: string;
  /** Linear 0–1 score returned by the API; already normalized. */
  score: number;
  raw_score: number;
  check_square: string | null;
};
export type PositionSearchSource = { position: Position; flipped: boolean };
export type PositionSearchSession = {
  source: PositionSearchSource;
  matches: SimilarPosition[];
  index: number;
  status: 'loading' | 'ready' | 'error';
  error: string;
};

export default function usePositionSearch() {
  const [session, setSession] = useState<PositionSearchSession | null>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function search(source: PositionSearchSource) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    // Keep the exact displayed FEN, including counters, even though retrieval normalizes it.
    const captured = {position: {...source.position}, flipped: source.flipped};
    setSession({source: captured, matches: [], index: 0, status: 'loading', error: ''});
    try {
      const response = await api<{results: SimilarPosition[]}>(`/api/positions/similar?fen=${encodeURIComponent(captured.position.fen)}`,
        {signal: controller.signal});
      if (!controller.signal.aborted) setSession({source: captured, matches: response.results.slice(0, 30), index: 0, status: 'ready', error: ''});
    } catch (error) {
      if (!controller.signal.aborted) setSession({source: captured, matches: [], index: 0, status: 'error',
        error: error instanceof Error ? error.message : 'Could not find similar positions. Please try again.'});
    }
  }

  function select(index: number) {
    setSession(current => current ? {...current, index: Math.max(0, Math.min(index, current.matches.length))} : current);
  }

  return {session, search, select};
}
