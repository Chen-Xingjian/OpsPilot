import { Component } from 'react'
import type { ReactNode } from 'react'
import { captureBrowserEvent } from './client'

interface Props { children: ReactNode }
interface State { failed: boolean }

/** Contain render failures without exposing the exception or losing recovery. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State { return { failed: true } }

  componentDidCatch(): void { void captureBrowserEvent('render_exception') }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main className="workspace" role="alert">
        <h1>This page could not finish loading</h1>
        <p>Try opening it again. Check any unfinished action before submitting it again.</p>
        <button type="button" onClick={() => this.setState({ failed: false })}>Try again</button>
      </main>
    )
  }
}
