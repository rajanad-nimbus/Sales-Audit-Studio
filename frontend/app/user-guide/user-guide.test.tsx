import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import UserGuideHome from '@/app/user-guide/page';
import ScreenGuides from '@/app/user-guide/topics/page';
import ScreenGuide from '@/app/user-guide/topics/[slug]/page';
import Workflows from '@/app/user-guide/workflows/page';
import WorkflowGuide from '@/app/user-guide/workflows/[id]/page';
import ScenarioGuide from '@/app/user-guide/scenarios/[id]/page';
import Calculations from '@/app/user-guide/calculations/page';
import TotalCodes from '@/app/user-guide/total-codes/page';
import Definitions from '@/app/user-guide/glossary/page';
import GuideSearch from '@/app/user-guide/search/page';
import { HELP_TOPICS } from '@/lib/help';
import { TOPIC_DETAILS, TOPIC_SCREENSHOTS } from '@/lib/help-detail';
import { TOTAL_CODES } from '@/lib/help-total-codes';
import { GUIDE_CALCULATIONS } from '@/lib/help-calculations';
import { GUIDE_SCENARIOS } from '@/lib/help-scenarios';
import { GUIDE_TOPICS, topicSlug } from '@/lib/help-routes';
import { ME, renderAs } from '@/test/utils';

let params: Record<string, string> = {};
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/user-guide',
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => params,
}));

const item = (path: string, label: string, group = 'Store Day Audit') => ({
  key: path,
  path,
  label,
  group,
  allowed: true,
  roles: [],
});
const screens = [
  item('/store-days', 'Store Days'),
  item('/audit-errors', 'Audit Errors', 'Investigate & Correct'),
  item('/cash-office', 'Cash Office', 'Cash & Banking'),
  item('/corrections', 'Corrections', 'Investigate & Correct'),
];

beforeEach(() => {
  params = {};
});

it('home shows the sections and the orientation content', async () => {
  await renderAs(<UserGuideHome />, ME('finance', 'auditor', { screens }));
  expect(await screen.findByRole('link', { name: /Topics/ })).toHaveAttribute(
    'href',
    '/user-guide/topics'
  );
  expect(screen.getByRole('heading', { name: 'How Sales Audit Studio works' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Rules that apply everywhere' })).toBeInTheDocument();
});

it('lists only the screen guides the role can open, grouped', async () => {
  await renderAs(<ScreenGuides />, ME('finance', 'auditor', { screens }));
  expect(await screen.findByRole('link', { name: /Store Days/ })).toHaveAttribute(
    'href',
    '/user-guide/topics/store-days'
  );
  expect(screen.getByRole('region', { name: 'Cash & Banking' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /Imports/ })).not.toBeInTheDocument();
});

it('shows a screen guide with steps, scenarios and an open link', async () => {
  params = { slug: 'store-days' };
  await renderAs(<ScreenGuide />, ME('finance', 'auditor', { screens }));
  expect(
    await screen.findByRole('heading', { name: 'Audit a store day', level: 2 })
  ).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open Store Days' })).toHaveAttribute(
    'href',
    '/store-days'
  );
  expect(screen.getByRole('region', { name: 'Steps' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Worked scenarios' })).toBeInTheDocument();
});

it('refuses a screen guide the role cannot open', async () => {
  params = { slug: 'imports' };
  await renderAs(<ScreenGuide />, ME('viewer', 'auditor', { screens }));
  expect(await screen.findByText(/not available for your role/)).toBeInTheDocument();
});

it('lists a workflow only when every screen in it is available', async () => {
  await renderAs(<Workflows />, ME('finance', 'auditor', { screens }));
  expect(await screen.findByText('Audit a store day')).toBeInTheDocument();
});

it('hides workflows when the role cannot open every screen in the sequence', async () => {
  await renderAs(
    <Workflows />,
    ME('viewer', 'auditor', { screens: screens.filter((s) => s.path !== '/cash-office') })
  );
  await screen.findByRole('heading', { name: 'Workflows' });
  expect(screen.queryByText('Audit a store day')).not.toBeInTheDocument();
});

it('walks through a workflow step by step with links to each screen', async () => {
  params = { id: 'audit-store-day' };
  await renderAs(<WorkflowGuide />, ME('finance', 'auditor', { screens }));
  expect(
    await screen.findByRole('heading', { name: 'Review store-day totals and balances' })
  ).toBeInTheDocument();
  expect(screen.getAllByRole('link', { name: /Open Store Days/ }).length).toBeGreaterThan(0);
});

it('shows how many worked scenarios each topic holds', async () => {
  await renderAs(<ScreenGuides />, ME('finance', 'auditor', { screens }));
  expect((await screen.findAllByText(/worked scenarios? ·/)).length).toBeGreaterThan(0);
});

it('keeps the scenario catalog document in step with the data', () => {
  const doc = readFileSync(
    join(process.cwd(), '..', 'documents', 'USER_GUIDE_SCENARIOS.md'),
    'utf8'
  );
  const total = Number(/Total scenarios: (\d+)/.exec(doc)?.[1]);
  expect(total).toBe(GUIDE_SCENARIOS.length);
  const raising = GUIDE_SCENARIOS.filter((item) => item.case).length;
  expect(doc).toContain(`${raising} raise a case`);
});

it('gives every scenario a topic to live in', () => {
  const topicPaths = GUIDE_TOPICS.map((t) => t.path);
  for (const scenario of GUIDE_SCENARIOS) {
    expect(
      scenario.paths.some((p) => topicPaths.includes(p)),
      scenario.id
    ).toBe(true);
  }
});

it('shows a scenario with what happened, what Sales Audit Studio shows and what to do', async () => {
  params = { id: 'missing-txn' };
  await renderAs(<ScenarioGuide />, ME('finance', 'auditor', { screens }));
  expect(await screen.findByRole('region', { name: 'What happened' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'What you do' })).toBeInTheDocument();
  expect(screen.getAllByText('Missing Transaction Number').length).toBeGreaterThan(0);
});

it('filters the glossary and switches to the A–Z view', async () => {
  await renderAs(<Definitions />, ME('finance', 'auditor', { screens }));
  await userEvent.type(screen.getByRole('searchbox', { name: 'Filter definitions' }), 'escheat');
  expect(screen.getByRole('heading', { name: 'Voucher / escheat' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Store Day' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'A–Z' }));
  expect(screen.getByRole('navigation', { name: 'Jump to letter' })).toBeInTheDocument();
});

it('searches across screens, scenarios and definitions by the error name', async () => {
  window.history.replaceState(null, '', '/user-guide/search?q=Missing%20Tender');
  await renderAs(<GuideSearch />, ME('finance', 'auditor', { screens }));
  expect(await screen.findByRole('region', { name: 'Scenarios' })).toBeInTheDocument();
});

it('keeps guide data consistent', () => {
  const topicPaths = new Set(HELP_TOPICS.map((topic) => topic.path));
  for (const path of Object.keys(TOPIC_DETAILS)) expect(topicPaths, path).toContain(path);
  for (const path of Object.keys(TOPIC_SCREENSHOTS)) expect(topicPaths, path).toContain(path);
  const ids = GUIDE_SCENARIOS.map((scenario) => scenario.id);
  expect(new Set(ids).size).toBe(ids.length);
  const slugs = GUIDE_TOPICS.map((topic) => topicSlug(topic.path));
  expect(new Set(slugs).size).toBe(slugs.length);
});

it('lists calculations with numbers and opens one in a pop-up', async () => {
  await renderAs(<Calculations />, ME('finance', 'auditor', { screens }));
  expect(
    await screen.findByRole('heading', { name: 'Totals and calculations' })
  ).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Sign rules' })).toBeInTheDocument();
  // The card already shows the formula with real numbers.
  expect(
    screen.getByText('Over/short = (80.00 + 0.00) − (70.00 + 0.00 + 0.00) = 10.00 short')
  ).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /Expected cash and the till count/ }));
  const dialog = await screen.findByRole('dialog');
  expect(
    within(dialog).getByText('Over/short = Expected cash − Accounted for')
  ).toBeInTheDocument();
  expect(within(dialog).getAllByText('Over/short = 80.00 − 70.00 = 10.00').length).toBeGreaterThan(
    0
  );
  expect(within(dialog).getByText('With numbers')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await userEvent.type(
    screen.getByRole('searchbox', { name: 'Filter calculations' }),
    'tax declared'
  );
  expect(screen.getByRole('button', { name: /Tax declared by the POS/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Combined totals/ })).not.toBeInTheDocument();
});

it('keeps calculation data complete', () => {
  const ids = GUIDE_CALCULATIONS.map((c) => c.id);
  expect(new Set(ids).size).toBe(ids.length);
  for (const calc of GUIDE_CALCULATIONS) {
    expect(calc.formula.length, calc.id).toBeGreaterThan(0);
    expect(calc.quick, calc.id).toMatch(/\d/);
    expect(calc.examples.length, calc.id).toBeGreaterThan(0);
    for (const example of calc.examples) {
      expect(example.working.length, `${calc.id}: ${example.title}`).toBeGreaterThan(0);
      expect(example.result, `${calc.id}: ${example.title}`).not.toBe('');
    }
  }
});

it('looks up a total and shows how it is built', async () => {
  await renderAs(<TotalCodes />, ME('finance', 'auditor', { screens }));
  await userEvent.type(
    await screen.findByRole('searchbox', { name: 'Filter totals' }),
    'cash over/short'
  );
  await userEvent.click(screen.getByRole('button', { name: /Cash over\/short/ }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('With sample numbers')).toBeInTheDocument();
  expect(within(dialog).getByText('CASH_OVER_SHORT')).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  await userEvent.click(screen.getByRole('button', { name: 'Accounted For' }));
  expect(screen.getByText('No totals match.')).toBeInTheDocument();
});

it('keeps the total code reference in step with the backend definitions', () => {
  const backend = readFileSync(
    join(process.cwd(), '..', 'backend', 'apps', 'totals', 'client_totals.py'),
    'utf8'
  );
  const clientCount = (backend.match(/^ {8}"name": "/gm) ?? []).length;
  expect(TOTAL_CODES.filter((t) => t.kind !== 'Standard').length).toBe(clientCount);
});
