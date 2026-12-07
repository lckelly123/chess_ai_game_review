import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, CircleAlert, LoaderCircle, RefreshCw } from 'lucide-react';
import { api, timeControl } from './types';
import { analyticsUpdatedEvent, combineAnalytics, refreshAnalytics } from './analyticsData';
import type { AnalyticsData } from './analyticsData';
import PerformanceData from './PerformanceData';
import InsightLauncher from './InsightLauncher';
import AnalyticsTakeaways from './AnalyticsTakeaways';
import { analyticsHref, scopeParams } from './insightsData';
import './analytics.css';

const number = (value: number) => value.toLocaleString(undefined, {maximumFractionDigits: 1});
const titleCase = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

export default function Analytics({username, profilesLoading, profileError, onRetryProfiles}: {
  username: string; profilesLoading: boolean; profileError: string; onRetryProfiles: () => void;
}) {
  const [data, setData] = useState<AnalyticsData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(!!username);
  const [revision, setRevision] = useState(0);
  const [speed, setSpeed] = useState(() => new URLSearchParams(window.location.hash.split('?')[1]).get('speed') ?? 'all');
  const [control, setControl] = useState(() => new URLSearchParams(window.location.hash.split('?')[1]).get('control') ?? 'all');
  useEffect(() => {
    if (!username) { setLoading(false); return; }
    let live = true;
    setLoading(true); setError('');
    void refreshAnalytics(username).then(result => { if (live) setData(result); })
      .catch(err => { if (live) setError(err instanceof Error ? err.message : 'Could not refresh analytics.'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [username, revision]);
  useEffect(() => {
    const receive = (event: Event) => {
      const next = (event as CustomEvent<AnalyticsData>).detail;
      if (next.username === username) { setData(next); setError(''); }
    };
    // Saved summaries change as background analysis finishes; these reads never
    // start analysis or rebuild data. Pause polling while this tab is hidden.
    let live = true;
    const read = () => { if (username && !document.hidden) void api<AnalyticsData>(`/api/analytics?username=${encodeURIComponent(username)}`)
      .then(next => { if (live) setData(next); }).catch(() => { /* Keep the last successful snapshot; explicit refresh reports errors. */ }); };
    const timer = window.setInterval(read, 10000);
    window.addEventListener(analyticsUpdatedEvent, receive);
    document.addEventListener('visibilitychange', read);
    return () => { live = false; window.clearInterval(timer); window.removeEventListener(analyticsUpdatedEvent, receive); document.removeEventListener('visibilitychange', read); };
  }, [username]);
  const available = data?.time_controls ?? [];
  const speeds = [...new Set(available.map(row => row.time_class))];
  const effectiveSpeed = speed === 'all' || speeds.includes(speed) ? speed : 'all';
  const controls = [...new Set(available.filter(row => effectiveSpeed === 'all' || row.time_class === effectiveSpeed).map(row => row.time_control_raw))];
  const effectiveControl = control === 'all' || controls.includes(control) ? control : 'all';
  const summary = useMemo(() => combineAnalytics(available.filter(row => (effectiveSpeed === 'all' || row.time_class === effectiveSpeed)
    && (effectiveControl === 'all' || row.time_control_raw === effectiveControl))), [data, effectiveSpeed, effectiveControl]);
  const graded = summary.coverage.graded_move_count;
  const insightScope = {username, time_class: effectiveSpeed === 'all' ? null : effectiveSpeed,
    time_control: effectiveControl === 'all' ? null : effectiveControl};
  function changeFilters(nextSpeed: string, nextControl: string) {
    setSpeed(nextSpeed); setControl(nextControl);
    window.history.replaceState(null, '', analyticsHref({username,
      time_class: nextSpeed === 'all' ? null : nextSpeed, time_control: nextControl === 'all' ? null : nextControl}));
  }
  return <div className="analytics">
    <div className="library-heading"><div><h1>Analytics</h1><p>Explore your accuracy across the opening, middlegame, and endgame.</p></div>
      {username && <div className="analytics-header-actions">
        <button className="secondary-button" disabled={loading || profilesLoading} onClick={() => setRevision(value => value + 1)}><RefreshCw size={15} className={loading ? 'spin' : ''}/>Refresh</button>
        <InsightLauncher scope={insightScope}/>
      </div>}
    </div>
    {(error || profileError) && <div className="sync-notice" role="alert"><CircleAlert size={18}/><div><p>{profileError || error}</p>
      {data && <p>Showing the last loaded summary.</p>}<button className="text-button" onClick={() => profileError ? onRetryProfiles() : setRevision(value => value + 1)}>Try again</button></div></div>}
    {!username && !profilesLoading ? <div className="library-empty"><h2>Your decisions, in perspective</h2><p>Add or select an account above to see its analytics.</p></div>
      : (loading || profilesLoading) && !data ? <div className="library-empty" role="status"><LoaderCircle className="spin" size={24}/><p>Loading analytics…</p></div>
      : data && <>
        <div className="analytics-toolbar"><div className="analytics-filters">
          <label>Speed<select aria-label="Speed" value={effectiveSpeed} onChange={event => changeFilters(event.target.value, 'all')}><option value="all">All speeds</option>{speeds.map(value => <option key={value} value={value}>{titleCase(value)}</option>)}</select></label>
          <label>Time control<select aria-label="Time control" value={effectiveControl} onChange={event => changeFilters(effectiveSpeed, event.target.value)}><option value="all">All controls</option>{controls.map(value => <option key={value} value={value}>{value ? timeControl(value) : 'Unknown'}</option>)}</select></label>
        </div><p role="status" aria-live="polite">{number(graded)} graded moves{data.updated_at && <span>Updated {new Date(data.updated_at).toLocaleTimeString(undefined, {hour: 'numeric', minute: '2-digit'})}</span>}</p></div>
        <AnalyticsTakeaways key={scopeParams(insightScope).toString()} scope={insightScope} revision={revision}/>
        {!graded && <div className="analytics-empty"><p>No graded moves for this selection yet. Analyze a game to fill these graphs.</p><a className="back-link" href="#games">Go to your games <ArrowRight size={15}/></a></div>}
        <section className="analytics-section" aria-label="Performance Data">
          <PerformanceData data={summary} pillars={data.pillars}/>
        </section>
      </>}
  </div>;
}
