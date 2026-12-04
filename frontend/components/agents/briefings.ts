/** How each agent's briefing is assembled from prompt pieces, in the order the model receives it.
 * Mirrors the backend call sites: investigator.py, specialists.py, investigation_service.py and llm.py. */

export type Slot = (Piece | { runtime: string })[];
export interface Piece {
  prompt: string;
  /** Shown when the piece is only sometimes included. */
  when?: string;
  /** Other pieces placed where the template has {name}. */
  slots?: Record<string, Slot>;
}
export interface Briefing {
  id: string;
  title: string;
  about: string;
  /** One briefing per variant: each specialist, each assistant role. */
  variants?: { label: string; prefix: string };
  system: Slot;
  message: Slot;
}

const ONTOLOGY: Piece = {
  prompt: 'investigator_ontology',
  when: 'Included when an approved ontology release is available.',
};
const CASE: Piece = { prompt: 'investigator_case' };
export const VARIANT = '{variant}';

export const BRIEFINGS: Briefing[] = [
  {
    id: 'investigator',
    title: 'Investigation agent',
    about: 'Investigates a case on its own when no specialist review is planned.',
    system: [{ prompt: 'investigator_system' }],
    message: [CASE, ONTOLOGY],
  },
  {
    id: 'specialists',
    title: 'Domain specialists',
    about: 'Read-only reviewers, each covering one area of the audit.',
    variants: { label: 'Specialist', prefix: 'specialist.' },
    system: [{ prompt: 'investigator_system' }],
    message: [
      CASE,
      ONTOLOGY,
      {
        prompt: 'investigator_assignment',
        slots: {
          assignment: [
            {
              prompt: 'specialist_assignment',
              slots: { instructions: [{ prompt: VARIANT }] },
            },
          ],
        },
      },
    ],
  },
  {
    id: 'lead',
    title: 'Lead investigator',
    about: 'Combines the specialist reports into one finding for the case.',
    system: [{ prompt: 'investigator_system' }],
    message: [
      CASE,
      ONTOLOGY,
      {
        prompt: 'investigator_assignment',
        slots: {
          assignment: [
            { prompt: 'lead_synthesis' },
            { runtime: 'Specialist reports' },
            {
              prompt: 'deferred_review_header',
              when: 'Included when specialists were at capacity, followed by each deferred review checklist.',
            },
          ],
        },
      },
    ],
  },
  {
    id: 'assistant',
    title: 'Assistant',
    about: 'Answers questions about cases, exposure and evidence on screen.',
    variants: { label: 'User role', prefix: 'assistant_persona.' },
    system: [{ prompt: 'assistant_system', slots: { persona: [{ prompt: VARIANT }] } }],
    message: [{ runtime: 'The user’s question and recent chat' }],
  },
  {
    id: 'narration',
    title: 'Case narration',
    about: 'Writes the optional short note shown on a case.',
    system: [{ prompt: 'narration_system' }],
    message: [{ prompt: 'narration' }],
  },
];

/** Names for values filled in on each run. */
const RUNTIME_LABELS: Record<string, string> = {
  case_number: 'case number',
  label: 'name',
  amount: 'amount',
  store_id: 'store',
  business_date: 'business date',
  known_causes: 'candidate causes',
  ontology_json: 'approved ontology definitions',
  context: 'data on the user’s screen',
  exception_label: 'exception type',
  exception_types: 'exception types in scope',
  evidence: 'evidence collected',
  assignment: 'assignment',
  instructions: 'specialist instructions',
  persona: 'role emphasis',
};
export const runtimeLabel = (name: string) => RUNTIME_LABELS[name] ?? name.replaceAll('_', ' ');

export function piecesOf(slot: Slot, variant: string | null, out: string[] = []): string[] {
  for (const item of slot) {
    if ('runtime' in item) continue;
    const name = item.prompt === VARIANT ? variant : item.prompt;
    if (name) out.push(name);
    for (const child of Object.values(item.slots ?? {})) piecesOf(child, variant, out);
  }
  return out;
}

/** Every prompt piece a briefing uses, across all its variants. */
export function briefingPieces(briefing: Briefing, variants: string[]): string[] {
  const choices = briefing.variants ? variants : [null];
  return [
    ...new Set(
      choices.flatMap((v) => [...piecesOf(briefing.system, v), ...piecesOf(briefing.message, v)])
    ),
  ];
}
