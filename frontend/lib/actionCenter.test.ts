import { describe, expect, it } from 'vitest';
import { actionCenterActionsForRole } from './actionCenter';

describe('Action Center actions by role', () => {
  it('lets Sales Auditors assign to themselves and investigate, without decision actions', () => {
    expect(actionCenterActionsForRole('analyst')).toEqual([
      'assign',
      'investigate',
      'snooze',
      'unsnooze',
    ]);
  });

  it('keeps Finance decisions Finance-only', () => {
    expect(actionCenterActionsForRole('it')).not.toContain('approve');
    expect(actionCenterActionsForRole('finance')).toContain('approve');
    expect(actionCenterActionsForRole('finance')).toContain('unsnooze');
    expect(actionCenterActionsForRole('analyst')).toEqual([
      'assign',
      'investigate',
      'snooze',
      'unsnooze',
    ]);
  });
});
