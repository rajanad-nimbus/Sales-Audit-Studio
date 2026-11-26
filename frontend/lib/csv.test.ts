import { afterEach, expect, it, vi } from 'vitest';
import { downloadCsv } from './csv';

afterEach(() => vi.restoreAllMocks());

it('writes Yes/No and readable dates instead of true/false and ISO strings', async () => {
  let blob: Blob | null = null;
  vi.spyOn(URL, 'createObjectURL').mockImplementation((b) => {
    blob = b as Blob;
    return 'blob:x';
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  downloadCsv(
    'x.csv',
    ['On', 'At', 'Date'],
    [[true, '2026-11-20T14:03:11.123456+00:00', '2026-11-20']]
  );
  const text = await (blob as unknown as Blob).text();
  expect(text).toContain('"Yes"');
  expect(text).not.toContain('T14:03');
  expect(text).toContain('"2026-11-20"');
});
