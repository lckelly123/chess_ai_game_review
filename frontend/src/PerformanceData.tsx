import { useState } from 'react';
import { BookOpen, BrainCircuit, ChevronDown, Flag } from 'lucide-react';
import { endgameTypes, outlookLabels, outlooks, performanceAccuracy } from './analyticsData';
import type { AccuracyTotals, AnalyticsSummary, Pillar } from './analyticsData';

const count = (value: number) => value.toLocaleString();
const percent = (value: number | null) => value === null ? 'No data' : `${value.toFixed(1)}%`;
const sample = (row?: AccuracyTotals) => row
  ? `${count(row.move_count)} ${row.move_count === 1 ? 'move' : 'moves'} · ${count(row.error_count)} ${row.error_count === 1 ? 'error' : 'errors'} · ${count(row.game_count)} ${row.game_count === 1 ? 'game' : 'games'}`
  : 'No eligible decisions';
const shade = (accuracy: number) => `color-mix(in srgb, var(--accent) ${12 + accuracy * .45}%, var(--surface))`;

function AccuracyBar({label, row, marker}: {label: string; row?: AccuracyTotals; marker?: number | null}) {
  const accuracy = performanceAccuracy(row);
  return <div className="performance-bar">
    <div className="performance-bar-heading"><span>{label}</span><strong>{percent(accuracy)}</strong></div>
    <div className="performance-track" aria-hidden="true">
      {accuracy !== null && <span className="performance-fill" style={{width: `${accuracy}%`}}/>}
      {marker !== undefined && marker !== null && <i className="performance-marker" style={{left: `${marker}%`}}/>}
    </div>
  </div>;
}

function DataTable({title, rows}: {title: string; rows: {label: string; data?: AccuracyTotals}[]}) {
  return <details className="analytics-data performance-data-table"><summary>View {title.toLowerCase()} data</summary>
    <div className="analytics-table-scroll" tabIndex={0} role="region" aria-label={`${title} performance data`}>
      <table><caption className="visually-hidden">{title} accuracy and contributing decisions</caption>
        <thead><tr><th scope="col">Category</th><th scope="col">Accuracy</th><th scope="col">Moves</th><th scope="col">Errors</th><th scope="col">Games</th></tr></thead>
        <tbody>{rows.map(({label, data}) => <tr key={label}><th scope="row">{label}</th>
          <td>{percent(performanceAccuracy(data))}</td><td>{count(data?.move_count ?? 0)}</td>
          <td>{count(data?.error_count ?? 0)}</td><td>{count(data?.game_count ?? 0)}</td></tr>)}</tbody>
      </table>
    </div>
  </details>;
}

export default function PerformanceData({data, pillars}: {data: AnalyticsSummary; pillars: Pillar[]}) {
  const [selectedCell, setSelectedCell] = useState<{type: string; outlook: string} | null>(null);
  const openings = [...data.opening].sort((a, b) => b.game_count - a.game_count || a.opening_family.localeCompare(b.opening_family));
  const middle = (type: 'pillar' | 'subconcept', id: string) => data.middlegame.find(row => row.category_type === type && row.category_id === id);
  const ending = (type: string, outlook: string) => data.endgame.find(row => row.endgame_type === type && row.position_outlook === outlook);
  const selected = selectedCell && ending(selectedCell.type, selectedCell.outlook);
  const selectedLabel = selectedCell && `${endgameTypes.find(([key]) => key === selectedCell.type)?.[1]} · ${outlookLabels[outlooks.indexOf(selectedCell.outlook as typeof outlooks[number])]}`;
  return <div className="performance-phases">
    <p className="analytics-explanation">Accuracy uses the same calculation as your game reviews. Only fully evaluated games contribute. Errors include inaccuracies, mistakes, and blunders.</p>
    <section className="performance-phase" aria-labelledby="opening-performance-title">
      <div className="performance-phase-heading"><BookOpen size={20} aria-hidden="true"/><div>
        <h3 id="opening-performance-title">Opening</h3><p>Accuracy by opening family</p>
      </div></div>
      {openings.length ? <div className="performance-opening-list">{openings.map(row => <div key={row.opening_family}>
        <AccuracyBar label={row.opening_family} row={row}/><p className="performance-sample">{sample(row)}</p>
      </div>)}</div> : <p className="performance-empty">No opening accuracy yet. Fully analyze a game to see its opening performance.</p>}
      <p className="analytics-chart-note">Only decisions made during the opening phase contribute to accuracy.</p>
      {openings.length > 0 && <DataTable title="Opening" rows={openings.map(row => ({label: row.opening_family, data: row}))}/>}
    </section>

    <section className="performance-phase" aria-labelledby="middlegame-performance-title">
      <div className="performance-phase-heading"><BrainCircuit size={20} aria-hidden="true"/><div>
        <h3 id="middlegame-performance-title">Middlegame</h3><p>Accuracy by foundational pillar</p>
      </div></div>
      <div className="performance-pillars">{pillars.map(pillar => {
        const row = middle('pillar', pillar.id), accuracy = performanceAccuracy(row);
        return <details className="performance-pillar" key={pillar.id}>
          <summary><div><AccuracyBar label={pillar.label} row={row}/>
            <p className="performance-sample">{pillar.concepts.length} subconcepts · {sample(row)}</p></div>
            <ChevronDown size={18} className="performance-chevron" aria-hidden="true"/>
          </summary>
          <div className="performance-subconcepts">{pillar.concepts.map(concept => {
            const sub = middle('subconcept', concept.id);
            return <div key={concept.id}><AccuracyBar label={concept.label} row={sub} marker={accuracy}/>
              <p className="performance-sample">{sample(sub)}</p></div>;
          })}
            {accuracy !== null && <p className="analytics-chart-note">Dashed marker: overall pillar accuracy ({percent(accuracy)}). Each move counts once per pillar.</p>}
          </div>
        </details>;
      })}</div>
      <p className="analytics-chart-note">{count(data.coverage.classified_middlegame_count)} of {count(data.coverage.middlegame_move_count)} middlegame positions classified. Positions without a relevant concept are excluded from these scores.</p>
      <DataTable title="Middlegame" rows={pillars.flatMap(pillar => [
        {label: pillar.label, data: middle('pillar', pillar.id)},
        ...pillar.concepts.map(concept => ({label: `${pillar.label} / ${concept.label}`, data: middle('subconcept', concept.id)})),
      ])}/>
    </section>

    <section className="performance-phase" aria-labelledby="endgame-performance-title">
      <div className="performance-phase-heading"><Flag size={20} aria-hidden="true"/><div>
        <h3 id="endgame-performance-title">Endgame</h3><p>Accuracy by endgame type and position outlook</p>
      </div></div>
      <p className="performance-scroll-hint">Scroll to compare all outlooks.</p>
      <div className="analytics-table-scroll performance-heatmap" tabIndex={0} role="region" aria-label="Endgame accuracy heatmap">
        <table><caption className="visually-hidden">Endgame accuracy by material and pre-move outlook. Select a cell to inspect its sample.</caption>
          <thead><tr><th scope="col">Material</th>{outlookLabels.map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
          <tbody>{endgameTypes.map(([type, label]) => <tr key={type}><th scope="row">{label}</th>{outlooks.map((outlook, index) => {
            const row = ending(type, outlook), accuracy = performanceAccuracy(row);
            return <td key={outlook}><button type="button" onClick={() => setSelectedCell({type, outlook})}
              aria-pressed={selectedCell?.type === type && selectedCell.outlook === outlook}
              aria-label={`${label}, ${outlookLabels[index]}: ${percent(accuracy)}; ${sample(row)}`}
              title={`${label} · ${outlookLabels[index]}: ${percent(accuracy)} · ${sample(row)}`}
              style={accuracy !== null ? {backgroundColor: shade(accuracy)} : undefined}>
              {accuracy === null ? <span aria-hidden="true">—</span> : percent(accuracy)}
            </button></td>;
          })}</tr>)}</tbody>
        </table>
      </div>
      <div className="performance-scale" aria-hidden="true"><span>Lower accuracy</span>
        {[0, 25, 50, 75, 100].map(value => <i key={value} style={{backgroundColor: shade(value)}}/>)}<span>Higher accuracy</span>
      </div>
      <p className="performance-cell-detail" aria-live="polite">{selectedCell
        ? <><strong>{selectedLabel}</strong> · {percent(performanceAccuracy(selected || undefined))} · {sample(selected || undefined)}</>
        : 'Select a cell to see moves, errors, and games. A dash means no eligible decisions.'}</p>
      <p className="analytics-chart-note">Material and outlook are classified before each move, from your perspective. Single and double rook refer to the larger rook count on either side.</p>
      <details className="analytics-data"><summary>How outlook is measured</summary><p className="analytics-chart-note">
        Decisively losing: below −3 pawns. Slightly worse: −3 to below −0.5. Equal: −0.5 to +0.5.
        Slightly better: above +0.5 to +3. Decisively winning: above +3. Forced mates are winning or losing.
      </p></details>
      <DataTable title="Endgame" rows={endgameTypes.flatMap(([type, label]) => outlooks.map((outlook, index) => ({
        label: `${label} / ${outlookLabels[index]}`, data: ending(type, outlook),
      })))}/>
    </section>
  </div>;
}
