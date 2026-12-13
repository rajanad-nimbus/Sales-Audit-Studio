import { TOPIC_SCREENSHOTS } from '@/lib/help-detail';

/** A screenshot tied to one step of a guide. */
export interface StepShot {
  src: string;
  alt: string;
  /** The screen it shows. */
  path: string;
}

const DETAIL: Record<string, { src: string; alt: string }> = {
  'store-day': {
    src: '/user-guide/store-day-detail.png',
    alt: 'A Store Day with totals, audit status and open errors',
  },
  case: { src: '/user-guide/case-detail.png', alt: 'A case with evidence, exposure and decision' },
  transaction: {
    src: '/user-guide/transaction-detail.png',
    alt: 'A transaction with its lines and tenders',
  },
  'audit-error': {
    src: '/user-guide/audit-error-detail.png',
    alt: 'An audit error type with its recommended fix',
  },
  'correction-new': { src: '/user-guide/corrections-new.png', alt: 'The new correction form' },
};

/** Ordered rules: the first screen named in a step's text decides its screenshot. */
const RULES: Array<[RegExp, string, string?]> = [
  [/register events?/i, '/register-events'],
  [/cash office|over\s*\/\s*short/i, '/cash-office'],
  [/\bimports?\b|batch run|quarantine/i, '/imports'],
  [/\bexports?\b/i, '/exports'],
  [
    /new correction|record a (reasoned )?(adjustment|correction)|submit (a )?correction/i,
    '/corrections/new',
    'correction-new',
  ],
  [/\bcorrections?\b/i, '/corrections'],
  [/audit errors?/i, '/audit-errors'],
  [/\bcases?\b/i, '/cases', 'case'],
  [/\btransactions?\b/i, '/transactions'],
  [
    /recalculate|reopen|re-open|close the day|store day (page|detail)|open the (store )?day/i,
    '/store-days',
    'store-day',
  ],
  [/store days?/i, '/store-days'],
  [/\bach\b/i, '/ach'],
  [/\bsummaries\b/i, '/summaries'],
  [/\btotals\b/i, '/totals'],
  [/foundation/i, '/foundation'],
  [/\bagents?\b/i, '/agents'],
];

export function shotForPath(path: string | undefined): StepShot | undefined {
  if (!path) return undefined;
  const clean = path.split('#')[0].split('?')[0];
  const exact = TOPIC_SCREENSHOTS[clean];
  if (exact) return { ...exact, path: clean };
  const parent = '/' + clean.split('/').filter(Boolean)[0];
  const near = TOPIC_SCREENSHOTS[parent];
  return near ? { ...near, path: parent } : undefined;
}

/** The screenshot that best illustrates a step, found from the screen it names, else `fallback`. */
export function shotForStep(text: string, fallback?: string): StepShot | undefined {
  for (const [re, path, detail] of RULES) {
    if (re.test(text)) {
      if (detail) return { ...DETAIL[detail], path };
      const shot = shotForPath(path);
      if (shot) return shot;
    }
  }
  return shotForPath(fallback);
}
