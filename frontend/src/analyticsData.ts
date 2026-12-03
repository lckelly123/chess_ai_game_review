import { api } from './types.ts';

export const outlooks = ['Losing', 'Worse', 'Equal', 'Better', 'Winning'] as const;
export const endgameTypes = [
  ['pawn', 'King & pawn'], ['single_rook', 'Single rook'], ['double_rook', 'Double rook'],
  ['bishop', 'Bishop'], ['knight', 'Knight'], ['queen', 'Queen'], ['mixed_material', 'Mixed material'],
] as const;
export const outlookLabels = ['Decisively losing', 'Slightly worse', 'Equal', 'Slightly better', 'Decisively winning'] as const;
export type AccuracyTotals = {
  weighted_accuracy_sum: number; weight_sum: number; inverse_accuracy_sum: number;
  move_count: number; error_count: number; game_count: number;
};
export type OpeningPerformance = AccuracyTotals & {opening_family: string};
export type MiddlegamePerformance = AccuracyTotals & {category_type: 'pillar' | 'subconcept'; category_id: string};
export type EndgamePerformance = AccuracyTotals & {endgame_type: string; position_outlook: string};
export type Pillar = {id: string; label: string; concepts: {id: string; label: string}[]};
type Coverage = {move_count: number; game_count: number; graded_move_count: number;
  middlegame_move_count: number; classified_middlegame_count: number};
export type AnalyticsSummary = {
  opening: OpeningPerformance[]; middlegame: MiddlegamePerformance[]; endgame: EndgamePerformance[];
  coverage: Coverage;
};
export type TimeControlSummary = AnalyticsSummary & { time_class: string; time_control_raw: string };
export type AnalyticsData = {
  username: string; updated_at: string | null; calculation_version: number;
  pillars: Pillar[];
  time_controls: TimeControlSummary[];
};

export function emptySummary(): AnalyticsSummary {
  return { opening: [], middlegame: [], endgame: [],
    coverage: {move_count: 0, game_count: 0, graded_move_count: 0, middlegame_move_count: 0, classified_middlegame_count: 0} };
}

export function combineAnalytics(rows: TimeControlSummary[]): AnalyticsSummary {
  const result = emptySummary();
  for (const row of rows) {
    for (const key of Object.keys(result.coverage) as (keyof Coverage)[]) result.coverage[key] += row.coverage[key];
  }
  // A game's exact time control is unique: game counts are additive across
  // controls for the SAME category, never across overlapping categories.
  result.opening = combinePerformance(rows.flatMap(row => row.opening), row => row.opening_family);
  result.middlegame = combinePerformance(rows.flatMap(row => row.middlegame), row => `${row.category_type}:${row.category_id}`);
  result.endgame = combinePerformance(rows.flatMap(row => row.endgame), row => `${row.endgame_type}:${row.position_outlook}`);
  return result;
}

const totalFields = ['weighted_accuracy_sum', 'weight_sum', 'inverse_accuracy_sum', 'move_count', 'error_count', 'game_count'] as const;

function combinePerformance<T extends AccuracyTotals>(rows: T[], identify: (row: T) => string): T[] {
  const groups = new Map<string, T>();
  for (const row of rows) {
    const key = identify(row), existing = groups.get(key);
    if (existing) for (const field of totalFields) existing[field] += row[field];
    else groups.set(key, {...row});
  }
  return [...groups.values()];
}

export function performanceAccuracy(row?: AccuracyTotals): number | null {
  if (!row?.move_count || row.weight_sum <= 0 || row.inverse_accuracy_sum <= 0) return null;
  return (row.weighted_accuracy_sum / row.weight_sum + row.move_count / row.inverse_accuracy_sum) / 2;
}

export const analyticsUpdatedEvent = 'chess-analytics-updated';
const pending = new Map<string, Promise<AnalyticsData>>();

export function refreshAnalytics(username: string): Promise<AnalyticsData> {
  const existing = pending.get(username);
  if (existing) return existing;
  const request = api<AnalyticsData>(`/api/analytics/refresh?username=${encodeURIComponent(username)}`, {method: 'POST'})
    .then(data => { window.dispatchEvent(new CustomEvent(analyticsUpdatedEvent, {detail: data})); return data; })
    .finally(() => { pending.delete(username); });
  pending.set(username, request);
  return request;
}
