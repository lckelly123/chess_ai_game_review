import { api } from './types.ts';

export const motifs = ['hanging_piece', 'fork', 'pin_skewer', 'discovered_attack'] as const;
export const contexts = ['Attack', 'Defend', 'Improve', 'Convert'] as const;
export const pieces = ['pawn', 'knight', 'bishop', 'rook', 'queen', 'king'] as const;
export const outlooks = ['Losing', 'Worse', 'Equal', 'Better', 'Winning'] as const;
export const endgameTypes = [
  ['pawn', 'King & pawn'], ['single_rook', 'Single rook'], ['double_rook', 'Double rook'],
  ['bishop', 'Bishop'], ['knight', 'Knight'], ['queen', 'Queen'], ['mixed_material', 'Mixed material'],
] as const;
export const outlookLabels = ['Decisively losing', 'Slightly worse', 'Equal', 'Slightly better', 'Decisively winning'] as const;
type Counts = Record<string, number>;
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
  tactical: Counts; decision_context: Counts;
  piece_comparison: { counts: Record<string, Counts> };
  context_outlook: { counts: Record<string, Counts> };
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
  return { tactical: {}, decision_context: {}, opening: [], middlegame: [], endgame: [],
    coverage: {move_count: 0, game_count: 0, graded_move_count: 0, middlegame_move_count: 0, classified_middlegame_count: 0},
    piece_comparison: {counts: Object.fromEntries(pieces.map(piece => [piece, Object.fromEntries(pieces.map(other => [other, 0]))]))},
    context_outlook: {counts: Object.fromEntries(outlooks.map(outlook => [outlook, Object.fromEntries(contexts.map(context => [context, 0]))]))} };
}

export function combineAnalytics(rows: TimeControlSummary[]): AnalyticsSummary {
  const result = emptySummary();
  for (const row of rows) {
    for (const name of ['tactical', 'decision_context'] as const) {
      for (const [key, value] of Object.entries(row[name])) result[name][key] = (result[name][key] ?? 0) + value;
    }
    for (const name of ['piece_comparison', 'context_outlook'] as const) {
      for (const [outer, inner] of Object.entries(row[name].counts)) {
        for (const [key, value] of Object.entries(inner)) result[name].counts[outer][key] += value;
      }
    }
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

export function groupedOutlook(counts: Record<string, Counts>) {
  return [['Losing', ['Losing', 'Worse']], ['Equal', ['Equal']], ['Winning', ['Better', 'Winning']]]
    .map(([label, members]) => ({ label: label as string,
      values: contexts.map(context => (members as string[]).reduce((sum, outlook) => sum + (counts[outlook]?.[context] ?? 0), 0)) }));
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
