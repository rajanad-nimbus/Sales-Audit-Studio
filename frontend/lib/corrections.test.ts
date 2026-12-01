import { describe, expect, it } from 'vitest';
import { describe as describeAdjustment } from './corrections';

describe('adjustment summaries', () => {
  it('keeps item detail changes concise in queue rows', () => {
    expect(
      describeAdjustment('ItemDetails', {
        line_no: 1,
        fields: { source_attributes: { swiped_or_scanned_at_pos: 'true' } },
      })
    ).toBe('Item line 1 updated');
  });
});
