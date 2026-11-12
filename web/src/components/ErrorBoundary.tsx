import { Component, type ReactNode } from 'react'

import { errorMessage } from '../api/client'

type Props = { children: ReactNode }
type State = { failed: boolean; error: unknown }

/**
 * The last resort for a render error anywhere under the root (a page meeting
 * data of a shape it did not expect, say): the error is shown in place of the
 * page instead of a blank screen. Nothing is recovered on the sly — React still
 * reports the error to the console — and the way back is a reload.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false, error: null }

  static getDerivedStateFromError(error: unknown): State {
    return { failed: true, error }
  }

  render() {
    if (!this.state.failed) {
      return this.props.children
    }
    return (
      <main className="app-content">
        <p className="error" role="alert">
          界面渲染出错：{errorMessage(this.state.error)}
        </p>
        <button type="button" onClick={() => window.location.reload()}>
          重新加载
        </button>
      </main>
    )
  }
}
