const FINANCE_POSTING_TYPES =
  /^(?:GL Variance|GL Posting Variance|Missing GL Posting|Finance posting reference|GL_VARIANCE|MISSING_GL_POSTING)$/i;

export function isFinancePostingReference(
  caseType: string | null | undefined,
  exceptionTypes: readonly string[] = []
) {
  if (caseType && FINANCE_POSTING_TYPES.test(caseType.trim())) return true;
  return (
    exceptionTypes.length > 0 &&
    exceptionTypes.every((type) => ['GL_VARIANCE', 'MISSING_GL_POSTING'].includes(type.toUpperCase()))
  );
}
