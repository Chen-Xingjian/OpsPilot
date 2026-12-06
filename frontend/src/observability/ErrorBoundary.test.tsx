import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from './ErrorBoundary'
import { captureBrowserEvent } from './client'

vi.mock('./client', () => ({ captureBrowserEvent: vi.fn().mockResolvedValue(true) }))
let fail = true
function Child() {
  if (fail) throw new Error('Synthetic private exception and credentials must not appear')
  return <h1>Recovered business page</h1>
}

beforeEach(() => { fail = true; vi.mocked(captureBrowserEvent).mockClear() })
describe('recoverable rendering boundary', () => {
  it('shows an accessible fixed fallback, reports no raw error, and can retry', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    render(<ErrorBoundary><Child /></ErrorBoundary>)
    expect(screen.getByRole('alert')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'This page could not finish loading' })).toBeVisible()
    expect(screen.queryByText(/Synthetic private/)).not.toBeInTheDocument()
    expect(captureBrowserEvent).toHaveBeenCalledExactlyOnceWith('render_exception')
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(screen.getByRole('heading', { name: 'Recovered business page' })).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
