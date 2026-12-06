import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, ArrowUpRight, CircleAlert, LoaderCircle, RefreshCw } from 'lucide-react';
import { api } from './types';
import { analyticsHref, evidenceHref, insightActive, insightHref, scopeLabel, scopeParams } from './insightsData';
import type { CoachInsight, InsightGameLabel, InsightRun, InsightScope } from './insightsData';
import './insights.css';

const dateLabel = (date: string) => new Date(date).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'});

function InsightSection({title, items, username, returnTo, games}: {title: string; items: CoachInsight[]; username: string; returnTo: string; games: Record<string, InsightGameLabel> | null}) {
  if (!items.length) return null;
  return <section className="insight-section" aria-label={title}>
    <h2>{title}</h2>
    {items.map((item, index) => <article className="insight-finding" key={index}>
      <h3>{item.title}</h3><p>{item.finding}</p>
      <div className="insight-adjustment"><h4>Try this in your next game</h4><p>{item.recommendation}</p></div>
      <details className="insight-evidence"><summary>Supporting examples <span>({item.evidence.length})</span></summary>
        <ul>{item.evidence.map(example => <li key={`${example.game_id}:${example.move_number}:${example.player_color}`}>
          <a href={evidenceHref(example, username, returnTo)}>
            {example.player_color === 'white' ? 'White' : 'Black'}’s move {example.move_number}
            <span className="insight-game-id">{games?.[example.game_id] ? <>vs {games[example.game_id].opponent} · {dateLabel(new Date(games[example.game_id].ended_at * 1000).toISOString())}</> : 'Open reviewed game'}</span><ArrowUpRight size={14}/>
          </a><p>{example.relevance}</p>
        </li>)}</ul>
      </details>
    </article>)}
  </section>;
}

export default function CoachInsights({scope, runId}: {scope: InsightScope; runId: string}) {
  const [runs, setRuns] = useState<InsightRun[]>([]);
  const [run, setRun] = useState<InsightRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [startError, setStartError] = useState('');
  const [available, setAvailable] = useState<number | null>(null);
  const [availabilityError, setAvailabilityError] = useState('');
  const [posting, setPosting] = useState(false);
  const [revision, setRevision] = useState(0);
  const pending = useRef(false);
  const requestId = useRef('');
  const heading = useRef<HTMLHeadingElement>(null);
  const mounted = useRef(true);
  const currentScope = run?.scope ?? scope;
  const scopeKey = scopeParams(currentScope).toString();
  useEffect(() => { mounted.current = true; heading.current?.focus(); return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    setLoading(true); setError('');
    if (!scope.username) { setLoading(false); return; }
    const load = async () => {
      try {
        const query = `username=${encodeURIComponent(scope.username)}`;
        const [history, selected] = await Promise.all([
          api<InsightRun[]>(`/api/analytics/insights?${query}`, {signal: controller.signal}),
          runId ? api<InsightRun>(`/api/analytics/insights/${encodeURIComponent(runId)}?${query}`, {signal: controller.signal}) : Promise.resolve(null),
        ]);
        if (controller.signal.aborted) return;
        setRuns(history); setRun(selected); setLoading(false); setError('');
        if (history.some(insightActive) || (selected && insightActive(selected))) timer = window.setTimeout(load, 2000);
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Could not load the saved insight.'); setLoading(false);
        }
      }
    };
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [scope.username, runId, revision]);

  useEffect(() => {
    const controller = new AbortController();
    setAvailable(null); setAvailabilityError('');
    if (currentScope.username) void api<{reviewed_errors: number}>(`/api/analytics/insights/availability?${scopeKey}`, {signal: controller.signal})
      .then(result => { if (!controller.signal.aborted) setAvailable(result.reviewed_errors); })
      .catch(err => { if (!controller.signal.aborted) setAvailabilityError(err.message); });
    return () => controller.abort();
  }, [scopeKey, currentScope.username, revision]);

  async function start() {
    if (pending.current || !scope.username || loading || error || !available || active) return;
    pending.current = true; setPosting(true); setStartError(''); requestId.current ||= crypto.randomUUID();
    try {
      const created = await api<InsightRun>('/api/analytics/insights', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...(run?.scope ?? scope), request_id: requestId.current})});
      if (mounted.current) window.location.hash = insightHref(created.scope, created.id);
    } catch (err) {
      if (mounted.current) setStartError(err instanceof Error ? err.message : 'Could not start a new investigation.');
    } finally {
      pending.current = false;
      if (mounted.current) setPosting(false);
    }
  }
  const running = run && insightActive(run);
  const active = runs.find(insightActive);
  const report = run?.status === 'completed' ? run.report : null;
  const empty = report && !report.tactical_insights.length && !report.positional_insights.length;
  const traceUrl = run?.trace_url?.startsWith('https://') ? run.trace_url : null;
  return <div className="coach-insights">
    <a className="back-link insight-back" href={analyticsHref(currentScope)}><ArrowLeft size={16}/>Back to analytics</a>
    <div className="library-heading insight-heading"><div>
      <h1 ref={heading} tabIndex={-1}>Coach’s insight</h1>
      <p>Patterns in your decisions, grounded in your reviewed games.</p>
    </div>
      {scope.username && !running && <button className={run ? 'secondary-button' : 'primary-button'}
        disabled={posting || loading || !!error || !!active || !available} onClick={() => void start()}
        aria-describedby={available === 0 ? 'insight-unavailable' : undefined}>
        {posting ? <><LoaderCircle size={16} className="spin"/>Starting…</> : run ? <><RefreshCw size={16}/>Run again</> : <>Run analysis <ArrowRight size={16}/></>}
      </button>}
    </div>
    <div className="insight-scope"><p><strong>{scope.username || 'Select an account'}</strong><span>{scopeLabel(currentScope)}</span></p>
      {run && <p>{(run.coverage.performance_games ?? run.coverage.games).toLocaleString()} games · {run.coverage.reviewed_errors.toLocaleString()} reviewed errors
        <span>{dateLabel(run.created_at)}</span></p>}
    </div>
    {error && <div className="insight-message error" role="alert"><CircleAlert size={18}/><div><p>{error}</p>
      <button className="text-button" onClick={() => setRevision(n => n + 1)}>Try again</button></div></div>}
    {startError && <p className="insight-message error" role="alert">{startError}</p>}
    {availabilityError && <div className="insight-message error" role="alert"><CircleAlert size={18}/><div>
      <p>Could not check saved reviews. {availabilityError}</p>
      <button className="text-button" onClick={() => setRevision(n => n + 1)}>Try again</button></div></div>}
    {available === 0 && <p id="insight-unavailable" className="insight-message">Finish analyzing games with saved error reviews for this selection before running an investigation.</p>}
    {loading && !run && <p className="insight-message" role="status"><LoaderCircle size={18} className="spin"/>Loading saved responses…</p>}
    {running && <div className="insight-working" role="status"><LoaderCircle size={22} className="spin"/>
      <div><h2>{run.status === 'queued' ? 'Your investigation is queued' : 'Investigating your saved decisions'}</h2>
        <p>The coach is comparing reviews and checking for recurring patterns. You can leave this screen and return.</p>
        <p className="insight-search-count">{run.progress.search_calls ?? 0} searches completed</p></div>
    </div>}
    {run && ['failed', 'interrupted'].includes(run.status) && <div className="insight-message error" role="alert">
      <CircleAlert size={18}/><div><h2>{run.status === 'failed' ? 'The investigation could not finish' : 'The investigation was interrupted'}</h2>
        <p>{run.error} Previous completed responses are still available below.</p></div>
    </div>}
    {report && <div className="insight-report">
      {empty && <div className="insight-empty"><h2>No recurring pattern was sufficiently supported</h2>
        <p>The reviewed evidence did not support a recurring finding in this investigation. This does not establish that the underlying mistakes are absent.</p></div>}
      <InsightSection title="Tactical insights" items={report.tactical_insights} username={scope.username} returnTo={insightHref(currentScope, run!.id)} games={run!.game_labels}/>
      <InsightSection title="Positional insights" items={report.positional_insights} username={scope.username} returnTo={insightHref(currentScope, run!.id)} games={run!.game_labels}/>
    </div>}
    {run && traceUrl && <a className="insight-trace" href={traceUrl} target="_blank" rel="noreferrer">View trace in LangSmith <ArrowUpRight size={14}/></a>}
    {!loading && !error && !run && <div className="insight-empty">
      <h2>{active ? 'An investigation is already running' : runs.length ? 'Start a new investigation' : 'No saved insights yet'}</h2>
      {active ? <><p>You can open the current investigation to follow its progress.</p>
        <a className="back-link" href={insightHref(active.scope, active.id)}>View current investigation <ArrowUpRight size={15}/></a></>
        : <p>Choose Run analysis to investigate saved error reviews for the player and time controls shown above.</p>}
    </div>}
    {runs.length > 0 && <section className="insight-history" aria-labelledby="insight-history-title"><h2 id="insight-history-title">Previous responses</h2>
      <ul>{runs.map(item => <li key={item.id}><a href={insightHref(item.scope, item.id)} aria-current={runId === item.id ? 'page' : undefined}>
        <span><time dateTime={item.created_at}>{dateLabel(item.created_at)}</time><span>{scopeLabel(item.scope)}</span></span>
        <span className="insight-run-status">{item.status === 'completed' ? 'Read insight' : item.status === 'running' || item.status === 'queued' ? 'In progress' : item.status}<ArrowUpRight size={15}/></span>
      </a></li>)}</ul>
    </section>}
  </div>;
}
