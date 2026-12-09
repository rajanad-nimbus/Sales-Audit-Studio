const test = require('node:test');
const assert = require('node:assert/strict');
const {
  defaultAuditRole,
  evidenceCompletenessFor,
  evidenceRequirementsFor,
  evidenceSnapshotsFor,
} = require('./ui_audit_helpers.cjs');

test('Product-not-found demo cases require only transaction detail and Product lookup', () => {
  assert.deepEqual(evidenceRequirementsFor('SKU_NOT_FOUND'), [
    'Transaction detail',
    'Product table lookup',
  ]);
});

test('adds scenario-specific evidence gaps once without duplicating base requirements', () => {
  assert.deepEqual(
    evidenceRequirementsFor('SKU_NOT_FOUND', ['Product table lookup', 'Receipt evidence']),
    ['Transaction detail', 'Product table lookup', 'Receipt evidence']
  );
});

test('preserves the existing tender-reference gate', () => {
  assert.deepEqual(evidenceRequirementsFor('TENDER_NOT_FOUND'), [
    'Transaction detail',
    'Source record',
    'Tender reference lookup',
  ]);
});

test('requires ontology evidence for duplicate sales instead of generic transaction sources', () => {
  const requirements = evidenceRequirementsFor('DUPLICATE_SALES');
  assert.deepEqual(requirements, ['POS journal', 'Payment authorization', 'Settlement status']);
  assert.equal(evidenceCompletenessFor(requirements, ['POS journal']), 33);
  assert.deepEqual(
    evidenceSnapshotsFor(requirements, [
      { evidence_type: 'Transaction detail', status: 'Complete' },
      { evidence_type: 'Source record', status: 'Complete' },
      { evidence_type: 'POS journal', status: 'Complete' },
      { evidence_type: 'Payment authorization', status: 'Unavailable' },
      { evidence_type: 'Settlement status', status: 'Unavailable' },
    ]).map((row) => row.evidence_type),
    requirements
  );
});

test('keeps generic evidence requirements for exception types without a demo override', () => {
  assert.deepEqual(evidenceRequirementsFor('UNKNOWN_RULE'), [
    'Transaction detail',
    'Source record',
  ]);
});

test('excludes stale default snapshots from a Product-not-found evidence gate', () => {
  const requirements = evidenceRequirementsFor('SKU_NOT_FOUND');
  const rows = evidenceSnapshotsFor(requirements, [
    { evidence_type: 'Transaction detail', status: 'Unavailable' },
    { evidence_type: 'Source record', status: 'Unavailable' },
    { evidence_type: 'Product table lookup', status: 'Unavailable' },
    { evidence_type: 'Settlement status', status: 'Unavailable' },
  ]);

  assert.deepEqual(
    rows.map((row) => row.evidence_type),
    ['Transaction detail', 'Product table lookup']
  );
});

test('calculates demo evidence completeness only from complete required sources', () => {
  const requirements = evidenceRequirementsFor('SKU_NOT_FOUND');
  assert.equal(evidenceCompletenessFor(requirements, ['Transaction detail']), 50);
  assert.equal(evidenceCompletenessFor(requirements, ['Transaction detail', 'Source record']), 50);
  assert.equal(evidenceCompletenessFor(requirements, []), 0);
});

test('treats a case with no required evidence list as fully evidenced', () => {
  assert.equal(evidenceCompletenessFor([], []), 100);
});

test('uses a Sales Auditor role by default for sign-off browser flows', () => {
  assert.equal(defaultAuditRole(undefined, true), 'analyst');
  assert.equal(defaultAuditRole('finance', true), 'finance');
  assert.equal(defaultAuditRole(undefined, false), 'admin');
});
