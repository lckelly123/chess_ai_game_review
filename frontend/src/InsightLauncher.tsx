import { ArrowRight } from 'lucide-react';
import { insightHref } from './insightsData';
import type { InsightScope } from './insightsData';
import './insights.css';

export default function InsightLauncher({scope}: {scope: InsightScope}) {
  return <a className="primary-button insight-launcher" href={insightHref(scope)}>
    Coach’s insight <ArrowRight size={16}/>
  </a>;
}
