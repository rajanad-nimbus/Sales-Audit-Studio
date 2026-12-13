// Exports the in-app User Guide as searchable chunks for the Nexus assistant.
// Run from frontend/: node scripts/export-assistant-knowledge.mjs
import { writeFileSync } from 'node:fs';
import { HELP_TOPICS, HELP_WORKFLOWS } from '../lib/help.ts';
import { GUIDE_BASICS, GUIDE_GLOSSARY, TOPIC_DETAILS } from '../lib/help-detail.ts';
import { GUIDE_SCENARIOS, GUIDE_DEFINITION_GROUPS } from '../lib/help-scenarios.ts';
import { SCENARIO_NOTES } from '../lib/help-scenario-notes.ts';
import { GUIDE_CALCULATIONS, SIGN_RULES } from '../lib/help-calculations.ts';
import { TOTAL_CODES } from '../lib/help-total-codes.ts';

const HOME = '/user-guide';
const slug = (p) => (p === '/' ? 'workspace' : p.replace(/^\//, '').replace(/\//g, '-'));
const topicUrl = (p) => `${HOME}/topics/${slug(p)}`;
const scenarioUrl = (s) =>
  s.case ? `${topicUrl('/cases')}#scn-${s.id}` : `${HOME}/scenarios/${s.id}`;
const lines = (...parts) => parts.flat().filter(Boolean).join('\n');
const list = (label, items) => (items?.length ? `${label}:\n- ${items.join('\n- ')}` : '');

const chunks = [];
const add = (id, kind, title, url, text) => chunks.push({ id, kind, title, url, text });

// One guide per screen, as the User Guide shows it: entries for the same screen are merged.
const byPath = new Map();
for (const t of HELP_TOPICS.filter((x) => x.path !== HOME)) {
  const e = byPath.get(t.path);
  byPath.set(
    t.path,
    e
      ? {
          ...e,
          steps: [...new Set([...e.steps, ...t.steps])],
          notes: [...new Set([...(e.notes ?? []), ...(t.notes ?? [])])],
        }
      : t
  );
}
for (const t of byPath.values()) {
  const d = TOPIC_DETAILS[t.path] ?? {};
  add(
    `topic:${slug(t.path)}`,
    'Screen guide',
    t.title,
    topicUrl(t.path),
    lines(
      t.summary,
      d.purpose,
      list('Steps', t.steps),
      list('Before you start', d.before),
      d.result && `Done looks like: ${d.result}`,
      list('Tips', d.tips),
      list('Notes', t.notes),
      d.troubleshooting?.length
        ? `Troubleshooting:\n${d.troubleshooting.map((x) => `- ${x.problem} → ${x.fix}`).join('\n')}`
        : ''
    )
  );
}
for (const w of HELP_WORKFLOWS) {
  add(
    `workflow:${w.id}`,
    'Workflow',
    w.title,
    `${HOME}/workflows/${w.id}`,
    lines(
      w.summary,
      w.steps.map((s, i) => `${i + 1}. ${s.title}: ${s.detail}`)
    )
  );
}
for (const s of GUIDE_SCENARIOS) {
  const n = SCENARIO_NOTES[s.id] ?? {};
  add(
    `scenario:${s.id}`,
    'Worked scenario',
    s.title,
    scenarioUrl(s),
    lines(
      `Situation: ${s.situation}`,
      `What the app shows: ${s.outcome}`,
      s.case && `Case raised: ${s.case}`,
      list('What to do', s.actions),
      n.why && `Why it matters: ${n.why}`,
      n.resolved && `Resolved when: ${n.resolved}`
    )
  );
}
for (const c of GUIDE_CALCULATIONS) {
  add(
    `calc:${c.id}`,
    'Calculation',
    c.title,
    `${HOME}/calculations#${c.id}`,
    lines(
      c.meaning,
      c.quick && `In short: ${c.quick}`,
      list('Formula', c.formula),
      c.terms?.length ? `Terms:\n${c.terms.map(([a, b]) => `- ${a}: ${b}`).join('\n')}` : '',
      ...(c.examples ?? []).map((e) =>
        lines(
          `Example: ${e.title}`,
          e.rows.map(([a, b]) => `${a}: ${b}`),
          list('Working', e.working),
          `Result: ${e.result}`
        )
      ),
      list('Reading the result', c.reading)
    )
  );
}
add(
  'calc:sign-rules',
  'Calculation',
  'Sign rules for totals',
  `${HOME}/calculations`,
  lines(SIGN_RULES)
);
for (const t of TOTAL_CODES) {
  add(
    `total:${t.code}`,
    'Total',
    `${t.label} (${t.code})`,
    `${HOME}/total-codes#${t.code.toLowerCase()}`,
    lines(
      t.description,
      `Kind: ${t.kind}. Measure: ${t.measure}.`,
      t.group && `Over/Short side: ${t.group} (${t.operator === '-' ? 'subtracts' : 'adds'}).`,
      t.operands?.length ? `Built from: ${t.operands.join(' ')}` : '',
      list('Includes rows where', t.filters)
    )
  );
}
for (const b of GUIDE_BASICS) {
  add(`basics:${b.title}`, 'Basics', b.title, HOME, lines(b.body, b.points));
}
const terms = [
  ...GUIDE_GLOSSARY.map((g) => ({ term: g.term, meaning: g.meaning })),
  ...GUIDE_DEFINITION_GROUPS.flatMap((g) =>
    g.terms.map((x) => ({ term: x.term, meaning: x.meaning, example: x.example }))
  ),
];
const seen = new Set();
for (const g of terms) {
  const key = g.term.toLowerCase();
  if (seen.has(key)) continue;
  seen.add(key);
  add(
    `term:${key}`,
    'Glossary',
    g.term,
    `${HOME}/glossary`,
    lines(g.meaning, g.example && `Example: ${g.example}`)
  );
}

writeFileSync(
  new URL('../../backend/apps/assistant/knowledge/guide.json', import.meta.url),
  JSON.stringify(chunks, null, 1) + '\n'
);
console.log(`${chunks.length} guide chunks`);
