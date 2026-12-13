import assert from 'node:assert/strict';
import test from 'node:test';
import { verifyReturnLineage } from './lineage.mjs';

const expected = {
  originalReferenceSuffix: '-001-2',
  productCode: 'QA-JACKET',
  soldQuantity: '1',
};

test('return lineage verifies the declared original sale and linked Product', async () => {
  const calls = [];
  const apiCall = async (method, path) => {
    calls.push([method, path]);
    if (path.startsWith('/api/transactions?'))
      return {
        status: 200,
        data: {
          items: [
            {
              id: 'return-3',
              transaction_type: 'Return',
              original_reference: 'RTLOG-STORE-2026-10-01-001-2',
            },
          ],
        },
      };
    return {
      status: 200,
      data: {
        returns: {
          original: { id: 'sale-2' },
          items: [{ item_code: 'QA-JACKET', sold_qty: '1' }],
        },
      },
    };
  };

  const result = await verifyReturnLineage(apiCall, 'STORE', '2026-10-01', expected);

  assert.ok(result.checks.every(({ ok }) => ok));
  assert.equal(result.returnId, 'return-3');
  assert.equal(result.originalId, 'sale-2');
  assert.deepEqual(calls, [
    [
      'GET',
      '/api/transactions?store_id=STORE&date_from=2026-10-01&date_to=2026-10-01&page_size=200',
    ],
    ['GET', '/api/transactions/return-3'],
  ]);
});

test('return lineage fails when the POS reference points at the wrong sale', async () => {
  const apiCall = async (_method, path) =>
    path.startsWith('/api/transactions?')
      ? {
          status: 200,
          data: {
            items: [
              {
                id: 'return-3',
                transaction_type: 'Return',
                original_reference: 'RTLOG-STORE-2026-10-01-001-1',
              },
            ],
          },
        }
      : {
          status: 200,
          data: {
            returns: {
              original: { id: 'sale-2' },
              items: [{ item_code: 'QA-JACKET', sold_qty: '1' }],
            },
          },
        };

  const result = await verifyReturnLineage(apiCall, 'STORE', '2026-10-01', expected);

  assert.equal(result.checks.find(({ name }) => name.includes('POS reference')).ok, false);
});

test('return lineage reports missing linked products rather than passing on a valid reference', async () => {
  const apiCall = async (_method, path) =>
    path.startsWith('/api/transactions?')
      ? {
          status: 200,
          data: {
            items: [
              {
                id: 'return-3',
                transaction_type: 'Return',
                original_reference: 'RTLOG-STORE-2026-10-01-001-2',
              },
            ],
          },
        }
      : {
          status: 200,
          data: { returns: { original: { id: 'sale-2' }, items: [] } },
        };

  const result = await verifyReturnLineage(apiCall, 'STORE', '2026-10-01', expected);

  assert.equal(result.checks.find(({ name }) => name.includes('Returned Product')).ok, false);
});
