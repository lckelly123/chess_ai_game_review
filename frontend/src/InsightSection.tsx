import { ArrowUpRight, ChevronDown } from 'lucide-react';
import { evidenceHref } from './insightsData';
import type { CoachInsight, CoachTakeaway, InsightGameLabel } from './insightsData';
import type { Pillar } from './analyticsData';

const dateLabel = (timestamp: number) => new Date(timestamp * 1000).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'});

export default function InsightSection({title, items, username, returnTo, games, pillars = []}: {
  title: string; items: (CoachInsight | CoachTakeaway)[]; username: string; returnTo: string;
  games: Record<string, InsightGameLabel> | null; pillars?: Pillar[];
}) {
  if (!items.length) return null;
  const labels = new Map(pillars.flatMap(pillar => [[pillar.id, pillar.label], ...pillar.concepts.map(concept => [concept.id, concept.label])]) as [string, string][]);
  const label = (id: string) => labels.get(id) ?? id.replaceAll('_', ' ');
  return <section className="insight-section" aria-label={title}>
    <h2>{title}</h2>
    {items.map((item, index) => {
      const takeaway = 'summary' in item ? item : null;
      const body = <>
        {takeaway && (takeaway.primary_pillars.length > 0 || takeaway.concepts.length > 0) && <div className="insight-concepts">
          {takeaway.primary_pillars.length > 0 && <p><strong>Focus:</strong> {takeaway.primary_pillars.map(label).join(' · ')}</p>}
          {takeaway.concepts.length > 0 && <p><strong>Concepts:</strong> {takeaway.concepts.map(label).join(' · ')}</p>}
        </div>}
        <p>{item.finding}</p>
        <div className="insight-adjustment"><h4>Try this in your next game</h4><p>{item.recommendation}</p></div>
        <details className="insight-evidence"><summary>Supporting examples <span>({item.evidence.length})</span></summary>
          <ul>{item.evidence.map(example => <li key={`${example.game_id}:${example.move_number}:${example.player_color}`}>
            <a href={evidenceHref(example, username, returnTo)}>
              {example.player_color === 'white' ? 'White' : 'Black'}’s move {example.move_number}
              <span className="insight-game-id">{games?.[example.game_id] ? <>vs {games[example.game_id].opponent} · {dateLabel(games[example.game_id].ended_at)}</> : 'Open reviewed game'}</span><ArrowUpRight size={14}/>
            </a><p>{example.relevance}</p>
          </li>)}</ul>
        </details>
      </>;
      return takeaway ? <details className="insight-finding insight-takeaway" key={index}>
        <summary><h3>{item.title}</h3><p>{takeaway.summary}</p><ChevronDown size={18} aria-hidden="true"/></summary>
        <div className="insight-takeaway-body">{body}</div>
      </details> : <article className="insight-finding" key={index}><h3>{item.title}</h3>{body}</article>;
    })}
  </section>;
}
