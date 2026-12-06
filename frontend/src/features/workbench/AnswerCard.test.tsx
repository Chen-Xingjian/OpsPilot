import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnswerCard } from './AnswerCard'
import { gapAnswer, generatedAnswer, sampleAnswer } from './answer-test-fixtures'

describe('supported answer card', () => {
  it('separates observed facts, rule finding, template, optional draft and proposed next step', () => {
    render(<AnswerCard result={sampleAnswer()} />)
    expect(screen.getByText('SGD 123.45')).toBeInTheDocument()
    expect(screen.getByText('2026-10-14 12:00:00 UTC')).toHaveAttribute('datetime', sampleAnswer().observed_at)
    expect(screen.getByRole('heading', { name: 'Follow-up can be proposed' })).toBeInTheDocument()
    expect(screen.getByText(/fixed server rule, not a model decision/)).toBeInTheDocument()
    expect(screen.getByText('43200 seconds (12 hours)')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Server template' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Model draft not requested' })).toBeInTheDocument()
    expect(screen.getByText(/No ticket was created, no refund was issued/)).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
  it('links only to focusable evidence with exact version and paragraph', () => {
    render(<AnswerCard result={sampleAnswer()} />)
    const link = within(screen.getByRole('navigation', { name: 'Rule finding citations' })).getAllByRole('link')[0]!
    expect(link).toHaveTextContent('Version 2 · P01')
    expect(link).toHaveAttribute('href', '#answer-passage-1')
    fireEvent.click(link)
    expect(document.getElementById('answer-passage-1')).toHaveFocus()
    expect(document.querySelector('#answer-passage-1 blockquote')?.textContent).toBe(sampleAnswer().evidence[0]!.content)
    fireEvent.click(screen.getAllByRole('link', { name: 'Back to policy evidence' })[0]!)
    expect(document.getElementById('answer-sources-title')).toHaveFocus()
  })
  it('shows a gap with no fabricated threshold or action control', () => {
    render(<AnswerCard result={gapAnswer()} />)
    expect(screen.getByRole('heading', { name: 'More evidence is needed' })).toBeInTheDocument()
    expect(screen.getByText(/No applicable supporting policy is included/)).toBeInTheDocument()
    expect(screen.getByText('Human review needed:')).toBeInTheDocument()
    expect(screen.queryByText('Policy waiting threshold')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Rule finding citations' })).not.toBeInTheDocument()
  })
  it('shows model identity only for an actual attempted draft and leaves cost unverified', () => {
    render(<AnswerCard result={generatedAnswer()} />)
    expect(screen.getByRole('heading', { name: 'Model-assisted draft' })).toBeInTheDocument()
    expect(screen.getByText(generatedAnswer().model_draft.text!)).toBeInTheDocument()
    expect(screen.getByText('test-provider:test-model')).toBeInTheDocument()
    expect(screen.getByText(/does not decide eligibility or perform an action/)).toBeInTheDocument()
    expect(screen.getByText('Unverified; no cost claim is available.')).toBeInTheDocument()
  })
  it.each([
    ['not_configured', 'Model draft is not configured'], ['not_started', 'Model request was not started'], ['skipped', 'Model draft was skipped'],
    ['rejected', 'Model draft could not be verified'], ['timeout', 'Model draft timed out'], ['unavailable', 'Model draft is unavailable'],
  ] as const)('keeps the template visible while explaining %s', (status, title) => {
    const answer = status === 'not_configured' || status === 'not_started' || status === 'skipped' ? sampleAnswer() : generatedAnswer()
    answer.model_draft.status = status; answer.model_draft.text = null; answer.model_draft.citation_ids = []
    render(<AnswerCard result={answer} />)
    expect(screen.getByRole('heading', { name: title })).toBeInTheDocument()
    expect(screen.getByText(answer.template.text)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Model-assisted draft' })).not.toBeInTheDocument()
  })
  it('does not display model attempt or usage metadata when dispatch was prevented', () => {
    const answer = sampleAnswer(); answer.model_draft.status = 'not_started'
    render(<AnswerCard result={answer} />)
    expect(screen.getByText(/prevented dispatch/)).toBeInTheDocument()
    expect(screen.getByText(answer.template.text)).toBeInTheDocument()
    expect(screen.queryByText('Model attempt details')).not.toBeInTheDocument()
    expect(screen.queryByText('Cost')).not.toBeInTheDocument()
  })
  it('renders model, policy, finding, limitations and proposals as literal text without active markup', () => {
    const answer = generatedAnswer()
    const attack = '<img src=x onerror=alert(1)> <script>alert(1)</script> [link](javascript:alert(1)) https://attacker.invalid'
    answer.template.text = `Template ${attack}`; answer.model_draft.text = `Draft ${attack}`
    answer.finding.reason = `Finding ${attack}`; answer.limitations = [`Limit ${attack}`]
    answer.next_step.text = `Proposal ${attack}`; answer.evidence[0]!.content = `Policy ${attack}`
    answer.evidence[0]!.source_path = `Source ${attack}`; answer.evidence[0]!.title = `Title ${attack}`
    const { container } = render(<AnswerCard result={answer} />)
    for (const value of [answer.template.text, answer.model_draft.text, answer.finding.reason, answer.limitations[0]!, answer.evidence[0]!.content, answer.evidence[0]!.source_path]) expect(screen.getByText(value)).toBeInTheDocument()
    expect(screen.getByText((_, element) => element?.tagName === 'P' && element.textContent === `Proposed next step: ${answer.next_step.text}`)).toBeInTheDocument()
    expect(container.querySelector('img, script, iframe, a[href^="javascript:"], a[href^="https:"]')).toBeNull()
    expect([...container.querySelectorAll('a')].every((link) => link.getAttribute('href')?.startsWith('#answer-'))).toBe(true)
  })
})
