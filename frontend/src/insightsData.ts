import type { Move } from './types.ts';
import type { Pillar } from './analyticsData.ts';
import { timeControl } from './types.ts';

export type InsightScope = { username: string; time_class: string | null; time_control: string | null };
export type InsightEvidence = { game_id: string; move_number: number; player_color: 'white' | 'black'; relevance: string };
export type CoachInsight = { title: string; finding: string; recommendation: string; evidence: InsightEvidence[] };
export type CoachTakeaway = CoachInsight & {primary_pillars: string[]; concepts: string[]; summary: string};
export type InsightReport = {takeaways: CoachTakeaway[]} | {tactical_insights: CoachInsight[]; positional_insights: CoachInsight[]};
export type InsightGameLabel = {opponent: string; ended_at: number};
export type InsightRun = {
  id: string; username: string; status: 'queued' | 'running' | 'completed' | 'failed' | 'interrupted';
  scope: InsightScope; coverage: { games: number; graded_moves: number; errors: number; reviewed_errors: number;
    performance_games?: number; performance_moves?: number; searchable_moves?: number;
    ungraded_performance_moves?: number; middlegame_moves?: number; classified_middlegame_moves?: number;
    reviewed_middlegame_errors?: number };
  report: InsightReport | null; progress: {model_calls?: number; search_calls?: number};
  game_labels: Record<string, InsightGameLabel> | null;
  pillars?: Pillar[] | null;
  usage: {input_tokens?: number; output_tokens?: number; total_tokens?: number} | null;
  trace_url: string | null; error: string | null; created_at: string; updated_at: string;
};

export const insightActive = (run: InsightRun) => run.status === 'queued' || run.status === 'running';
export function reportSections(report: InsightReport): {title: string; items: (CoachInsight | CoachTakeaway)[]}[] {
  return 'takeaways' in report ? [{title: 'Middlegame takeaways', items: report.takeaways}]
    : [{title: 'Tactical insights', items: report.tactical_insights}, {title: 'Positional insights', items: report.positional_insights}];
}
export function latestTakeawayRun(runs: InsightRun[], scope: InsightScope) {
  return runs.filter(run => run.status === 'completed' && run.report && 'takeaways' in run.report
    && run.scope.username === scope.username && run.scope.time_class === scope.time_class && run.scope.time_control === scope.time_control)
    .sort((left, right) => right.created_at.localeCompare(left.created_at))[0];
}
export function scopeParams(scope: InsightScope) {
  const query = new URLSearchParams({username: scope.username});
  if (scope.time_class !== null) query.set('time_class', scope.time_class);
  if (scope.time_control !== null) query.set('time_control', scope.time_control);
  return query;
}
export function analyticsHref(scope: InsightScope) {
  const query = new URLSearchParams({username: scope.username});
  if (scope.time_class !== null) query.set('speed', scope.time_class);
  if (scope.time_control !== null) query.set('control', scope.time_control);
  return `#analytics${query.size ? `?${query}` : ''}`;
}
export function analyticsPlayer(hash: string) {
  if (!/^#analytics(?:[/?]|$)/.test(hash)) return '';
  const value = new URLSearchParams(hash.split('?')[1]).get('username') ?? '';
  return /^[a-zA-Z0-9_-]{1,50}$/.test(value) ? value.toLowerCase() : '';
}
export function insightHref(scope: InsightScope, runId = '') {
  return `#analytics/insights${runId ? `/${encodeURIComponent(runId)}` : ''}?${scopeParams(scope)}`;
}
export function readInsightRoute(hash: string) {
  const match = hash.match(/^#analytics\/insights(?:\/([\w-]+))?(?:\?(.*))?$/);
  if (!match) return null;
  const query = new URLSearchParams(match[2]);
  return {id: match[1] ?? '', scope: {username: query.get('username') ?? '',
    time_class: query.get('time_class'), time_control: query.get('time_control')} as InsightScope};
}
export function scopeLabel(scope: InsightScope) {
  const speed = scope.time_class ? scope.time_class[0].toUpperCase() + scope.time_class.slice(1) : 'All speeds';
  return `${speed} · ${scope.time_control === null ? 'All controls' : timeControl(scope.time_control) || 'Unknown control'}`;
}
export function evidenceHref(item: InsightEvidence, username: string, returnTo: string) {
  const query = new URLSearchParams({player: username, move: String(item.move_number), color: item.player_color, return: returnTo});
  return `#game/${encodeURIComponent(item.game_id)}?${query}`;
}
export function evidencePly(moves: Move[], number: string | null, color: string | null): number | undefined {
  if (!number || !/^\d+$/.test(number) || !['white', 'black'].includes(color ?? '')) return undefined;
  return moves.find(move => move.number === Number(number) && move.color === color)?.ply;
}
