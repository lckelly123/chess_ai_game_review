import { useEffect, useRef, useState } from 'react';
import { api } from './types';
import { positionSearchUrl, type PositionSearchSource } from './positionSearch';

export type SimilarPosition = {
  rank: number; fen: string;
  /** Combined concept (70%) and structural (30%) relevance, on a 0–1 scale. */
  score: number;
  concept_score: number;
  structure_score: number;
  raw_score: number;
  check_square: string | null;
};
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
    const url = positionSearchUrl(source);
    if (!url) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    // Capture the original game position so navigation cannot change an in-flight search.
    const captured = {...source, position: {...source.position}, concepts: [...source.concepts]};
    setSession({source: captured, matches: [], index: 0, status: 'loading', error: ''});
    try {
      const response = await api<{results: SimilarPosition[]}>(url,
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
