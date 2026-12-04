import { Alert } from '@/components/ui';

const STUDIO = new URL(
  process.env.NEXT_PUBLIC_ONTOLOGY_STUDIO_URL || 'http://localhost:3050'
);
STUDIO.searchParams.set('view', 'rules');
STUDIO.searchParams.set('ruleView', 'audit');

export function RuleManagementNotice() {
  return (
    <Alert tone="info">
      Audit rules are authored, reviewed, and published in Ontology Studio. This screen displays
      the approved release used by Sales Audit.{' '}
      <a href={STUDIO.toString()} target="_blank" rel="noreferrer">
        Open Ontology Studio
      </a>
    </Alert>
  );
}
