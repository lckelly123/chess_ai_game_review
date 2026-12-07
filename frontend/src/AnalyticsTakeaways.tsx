import { useEffect, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { api } from './types';
import { insightActive, insightHref, latestTakeawayRun } from './insightsData';
import type { InsightRun, InsightScope } from './insightsData';
import InsightSection from './InsightSection';

export default function AnalyticsTakeaways({scope, revision}: {scope: InsightScope; revision: number}) {
  const [runs, setRuns] = useState<InsightRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer = 0;
    const load = async () => {
      try {
        const result = await api<InsightRun[]>(`/api/analytics/insights?username=${encodeURIComponent(scope.username)}`, {signal: controller.signal});
        if (controller.signal.aborted) return;
        setRuns(result); setError('');
        if (result.some(insightActive)) timer = window.setTimeout(() => void load(), 4000);
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not load saved takeaways.');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [scope.username, revision, retry]);
  const run = latestTakeawayRun(runs, scope);
  const takeaways = run?.report && 'takeaways' in run.report ? run.report.takeaways : [];
  return <div className="analytics-takeaways insight-report">
    {takeaways.length > 0 && run ? <InsightSection title="Middlegame takeaways" items={takeaways}
      username={scope.username} returnTo={insightHref(run.scope, run.id)} games={run.game_labels} pillars={run.pillars ?? []}/>
      : <><h2>Middlegame takeaways</h2><p className="insight-message" role="status">{loading ? 'Loading saved takeaways…'
        : error ? 'Saved takeaways are unavailable.'
        : run ? 'No recurring middlegame pattern was sufficiently supported in the latest investigation.'
        : 'No saved takeaways for this selection. Open Coach’s insight to start an investigation.'}</p></>}
    {error && <div className="insight-message error" role="alert"><p>{error}</p>
      <button className="text-button" onClick={() => setRetry(value => value + 1)}>Try again</button></div>}
    <div className="takeaway-source">{run && <time dateTime={run.created_at}>Last investigation: {new Date(run.created_at).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'})}</time>}
      <a className="back-link" href={insightHref(scope, run?.id)}>Open Coach’s insight <ArrowUpRight size={15}/></a></div>
  </div>;
}
