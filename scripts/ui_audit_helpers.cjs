const BASE_EVIDENCE_REQUIREMENTS = {
  SKU_NOT_FOUND: ['Transaction detail', 'Product table lookup'],
  TENDER_MISSING: ['POS journal', 'Transaction detail', 'Tender/payment evidence'],
  TENDER_NOT_FOUND: ['Transaction detail', 'Source record', 'Tender reference lookup'],
  DUPLICATE_SALES: ['POS journal', 'Payment authorization', 'Settlement status'],
};

function evidenceRequirementsFor(exceptionType, additionalRequirements = []) {
  const base = BASE_EVIDENCE_REQUIREMENTS[exceptionType] ?? ['Transaction detail', 'Source record'];
  const requirements = [...base];
  const seen = new Set(requirements);
  for (const requirement of additionalRequirements) {
    if (requirement && !seen.has(requirement)) {
      requirements.push(requirement);
      seen.add(requirement);
    }
  }
  return requirements;
}

function evidenceSnapshotsFor(requirements, snapshots) {
  const currentRequirements = new Set(requirements);
  return snapshots.filter((snapshot) => currentRequirements.has(snapshot.evidence_type));
}

function evidenceCompletenessFor(requirements, completeEvidenceTypes) {
  if (!requirements.length) return 100;
  const required = new Set(requirements);
  const complete = new Set(completeEvidenceTypes.filter((type) => required.has(type)));
  return Math.round((complete.size / required.size) * 100);
}

function defaultAuditRole(requestedRole, requiresAuditorSignoff) {
  return requestedRole || (requiresAuditorSignoff ? 'analyst' : 'admin');
}

module.exports = {
  defaultAuditRole,
  evidenceCompletenessFor,
  evidenceRequirementsFor,
  evidenceSnapshotsFor,
};
