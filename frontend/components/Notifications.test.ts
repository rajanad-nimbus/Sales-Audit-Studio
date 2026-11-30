import { expect, it } from 'vitest';
import { ago, isUnreadNote } from './Notifications';

const seen = '2026-11-19T13:00:00Z';

it('compares times, not strings, so offsets do not hide unread notes', () => {
  expect(isUnreadNote({ id: 'a', at: '2026-11-19T13:44:01.327939+00:00' }, seen, [], [])).toBe(
    true
  );
  expect(isUnreadNote({ id: 'b', at: '2026-11-19T08:30:00-05:00' }, seen, [], [])).toBe(true);
  expect(isUnreadNote({ id: 'c', at: '2026-11-19T12:59:00Z' }, seen, [], [])).toBe(false);
});

it('respects opened notes and notes marked unread again', () => {
  const note = { id: 'a', at: '2026-11-19T14:00:00Z' };
  expect(isUnreadNote(note, seen, ['a'], [])).toBe(false);
  expect(isUnreadNote({ id: 'old', at: '2026-11-18T00:00:00Z' }, seen, [], ['old'])).toBe(true);
});

it('describes older notes in days instead of hundreds of hours', () => {
  const now = Date.parse('2026-11-26T12:00:00Z');
  expect(ago('2026-11-26T11:59:30Z', now)).toBe('just now');
  expect(ago('2026-11-26T09:00:00Z', now)).toBe('3h ago');
  expect(ago('2026-11-24T12:00:00Z', now)).toBe('2d ago');
});
