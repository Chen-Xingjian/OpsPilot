import { observedFetch } from '../observability/client'
export interface Health {
  status: 'ok'
  service: 'opspilot-api'
  version: string
  scope: 'skeleton'
}

function isHealth(value: unknown): value is Health {
  if (typeof value !== 'object' || value === null) return false
  return (
    'status' in value && value.status === 'ok' &&
    'service' in value && value.service === 'opspilot-api' &&
    'version' in value && typeof value.version === 'string' && value.version.length > 0 &&
    'scope' in value && value.scope === 'skeleton'
  )
}

export async function fetchHealth(signal: AbortSignal): Promise<Health> {
  const response = await observedFetch('health', '/api/health', {
    headers: { Accept: 'application/json' },
    signal,
    cache: 'no-store',
    credentials: 'omit',
  })
  if (!response.ok) throw new Error('The API did not return a successful health response.')

  let body: unknown
  try {
    body = await response.json()
  } catch {
    throw new Error('The API returned invalid health data.')
  }
  if (!isHealth(body)) throw new Error('The API returned invalid health data.')
  return body
}
