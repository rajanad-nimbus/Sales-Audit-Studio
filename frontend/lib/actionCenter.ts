export const ACTION_CENTER_ACTION_IDS = [
  'assign',
  'investigate',
  'approve',
  'escalate',
  'advance',
  'snooze',
  'unsnooze',
  'unassign',
] as const;

export function actionCenterActionsForRole(role: string | undefined): string[] {
  if (role === 'analyst') return ['assign', 'investigate', 'snooze', 'unsnooze'];
  return ACTION_CENTER_ACTION_IDS.filter(
    (action) => action !== 'approve' || ['finance', 'admin'].includes(role ?? '')
  );
}
