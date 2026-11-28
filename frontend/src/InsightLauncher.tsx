import { useEffect, useRef, useState } from 'react';
import { ArrowRight, LoaderCircle } from 'lucide-react';
import { api } from './types';
import { insightHref, scopeParams } from './insightsData';
import type { InsightRun, InsightScope } from './insightsData';
import './insights.css';

export default function InsightLauncher({scope, ready, updatedAt}: {scope: InsightScope; ready: boolean; updatedAt: string | null}) {
  const [available, setAvailable] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [posting, setPosting] = useState(false);
  const [retry, setRetry] = useState(0);
  const requestId = useRef('');
  const pending = useRef(false);
  const live = useRef(true);
  const scopeKey = scopeParams(scope).toString();
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    setAvailable(null); setError('');
    if (ready) void api<{reviewed_errors: number}>(`/api/analytics/insights/availability?${scopeKey}`, {signal: controller.signal})
      .then(result => { if (!controller.signal.aborted) setAvailable(result.reviewed_errors); })
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [scopeKey, ready, updatedAt, retry]);

  async function start() {
    if (!available || pending.current) return;
    pending.current = true; setPosting(true); setError('');
    requestId.current ||= crypto.randomUUID();
    try {
      const row = await api<InsightRun>('/api/analytics/insights', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...scope, request_id: requestId.current})});
      if (live.current) window.location.hash = insightHref(row.scope, row.id);
    } catch (err) {
      if (live.current) setError(err instanceof Error ? err.message : 'Could not start the insight. Try again.');
    } finally {
      pending.current = false;
      if (live.current) setPosting(false);
    }
  }
  return <div className="insight-launcher">
    <button className="primary-button" disabled={!ready || !available || posting} onClick={() => void start()}
      aria-describedby={available === 0 ? 'insight-unavailable' : undefined}>
      {posting ? <><LoaderCircle size={16} className="spin"/>Starting…</> : <>Coach’s insight <ArrowRight size={16}/></>}
    </button>
    <a className="insight-history-link" href={insightHref(scope)}>Previous responses</a>
    {ready && available === 0 && <p id="insight-unavailable">Analyze games with saved error reviews to get an insight.</p>}
    {error && <div className="insight-launch-error" role="alert"><p>{error}</p>
      <button className="text-button" onClick={() => available === null ? setRetry(n => n + 1) : void start()}>Try again</button></div>}
  </div>;
}
