import type { OrderResponse } from '../api/orders'

export function sampleOrderResponse(): OrderResponse {
  const order: OrderResponse['order'] = {
    order_id: 'syn-order-000035',
    status: 'pending',
    region: 'MY',
    currency: 'MYR',
    amount: '1303.07',
    created_at: '2026-09-14T01:35:16Z',
    promised_at: '2026-09-18T17:53:37Z',
    delivered_at: null,
    cancelled_at: null,
  }
  return {
    request_id: 'c76129d0-1e70-480b-ae1d-15d2b5a5aa92',
    scope: 'development-only',
    synthetic: true,
    model: 'fake',
    identity_mode: 'development',
    dataset_version: 'synthetic-commerce-v1',
    as_of: '2026-10-01T00:00:00Z',
    order,
    evidence: [{
      evidence_id: 'order:syn-order-000035',
      record_id: 'syn-order-000035',
      source: 'synthetic-orders',
      source_sha256: `sha256:${'a'.repeat(64)}`,
      dataset_version: 'synthetic-commerce-v1',
      as_of: '2026-10-01T00:00:00Z',
      facts: { ...order },
    }],
    answer: {
      text: 'Synthetic demo: order syn-order-000035 is pending. This is a fake-model answer.',
      evidence_ids: ['order:syn-order-000035'],
    },
  }
}
