import { redirect } from 'next/navigation';

/** Legacy bookmarks now land on the supported audited-sales delivery workflow. */
export default function LedgerPage() {
  redirect('/exports?dataset=audited_totals');
}
