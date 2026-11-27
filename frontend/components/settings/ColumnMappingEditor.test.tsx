import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ColumnMappingEditor, DUPLICATE } from './ColumnMappingEditor';

it('edits the mapping as rows and hands back the JSON the API expects', () => {
  const change = vi.fn();
  render(<ColumnMappingEditor value='{"source_record_id":"txn_id"}' onChange={change} />);
  expect(screen.getByLabelText('Nimbus field, row 1')).toHaveValue('source_record_id');
  expect(screen.getByLabelText('Source column, row 1')).toHaveValue('txn_id');

  fireEvent.change(screen.getByLabelText('Source column, row 1'), {
    target: { value: 'transaction_id' },
  });
  expect(change).toHaveBeenLastCalledWith('{"source_record_id":"transaction_id"}');
});

it('blocks a field mapped twice', () => {
  const change = vi.fn();
  render(<ColumnMappingEditor value='{"store_id":"store"}' onChange={change} />);
  fireEvent.click(screen.getByRole('button', { name: 'Add column' }));
  fireEvent.change(screen.getByLabelText('Nimbus field, row 2'), { target: { value: 'store_id' } });
  expect(change).toHaveBeenLastCalledWith(DUPLICATE);
  expect(screen.getByText('Already mapped above')).toBeInTheDocument();
});
