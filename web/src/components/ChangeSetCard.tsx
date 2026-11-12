import type { ChangeSetFilePayload, ChangeSetPayload } from '../api/client'
import { CHANGE_SET_VIEWS, type DisplayPrefs } from '../hooks/useDisplayPrefs'
import { changeSetLabel, displayedFileContent, isConceptPath, opLabel } from './changeSetDisplay'

const NARRATIVE_RE = /^plot\/round-\d+\/narrative\.md$/

function isNarrative(path: string): boolean {
  return NARRATIVE_RE.test(path)
}

function FileBlock({ file, label }: { file: ChangeSetFilePayload; label: string }) {
  return (
    <>
      <p className="meta">
        <code>{file.path}</code> · {file.op === 'delete' ? '删除前' : label}
      </p>
      <pre className="narrative">{displayedFileContent(file)}</pre>
    </>
  )
}

function FileDiff({ file }: { file: ChangeSetFilePayload }) {
  return (
    <details className="change-set-file">
      <summary>
        <code>{file.path}</code> <span className="meta">{opLabel(file.op)}</span>
      </summary>
      {file.before !== null && (
        <>
          <p className="meta">修改前</p>
          <pre className="narrative">{file.before}</pre>
        </>
      )}
      <p className="meta">{file.before === null ? '新文件内容' : '修改后'}</p>
      <pre className="narrative">{file.after}</pre>
    </details>
  )
}

function ChangeSetFiles({
  files,
  prefs,
}: {
  files: ChangeSetFilePayload[]
  prefs: DisplayPrefs
}) {
  if (prefs.changeSetView === 'summary') {
    return (
      <ul className="change-set-summary">
        {files.map((file) => (
          <li key={file.path}>
            <code>{file.path}</code> · {opLabel(file.op)} · {file.after.length} 字符
            {file.before !== null && ` （原 ${file.before.length} 字符）`}
          </li>
        ))}
      </ul>
    )
  }
  if (prefs.changeSetView === 'narrative') {
    const narratives = files.filter((file) => isNarrative(file.path))
    if (narratives.length === 0) {
      return <p className="meta">这组修改未包含剧情正文。</p>
    }
    return (
      <>
        {narratives.map((file) => (
          <FileBlock key={file.path} file={file} label="剧情正文" />
        ))}
      </>
    )
  }
  if (prefs.changeSetView === 'concepts') {
    const concepts = files.filter((file) => isConceptPath(file.path))
    if (concepts.length === 0) {
      return <p className="meta">这组修改未包含概念变化。</p>
    }
    return (
      <>
        {concepts.map((file) => (
          <FileBlock key={file.path} file={file} label={opLabel(file.op)} />
        ))}
      </>
    )
  }
  if (prefs.changeSetView === 'full') {
    return (
      <>
        {files.map((file) => (
          <FileBlock key={file.path} file={file} label={opLabel(file.op)} />
        ))}
      </>
    )
  }
  return (
    <>
      {files.map((file) => (
        <FileDiff key={file.path} file={file} />
      ))}
    </>
  )
}

type ChangeSetCardProps = {
  pending: ChangeSetPayload
  busy: boolean
  prefs: DisplayPrefs
  onPrefsChange: (patch: Partial<DisplayPrefs>) => void
  onApprove: () => void
  onReject: () => void
}

/**
 * The pending change set: one round's net file effect, approved on its own.
 *
 * Approving applies it and lets the loop continue, so the button reads
 * "批准并继续" rather than implying the whole interaction is finished.
 */
export function ChangeSetCard({
  pending,
  busy,
  prefs,
  onPrefsChange,
  onApprove,
  onReject,
}: ChangeSetCardProps) {
  return (
    <>
      <p className="meta">
        {changeSetLabel(pending.change_kind)} · {(pending.files ?? []).length} 个文件
      </p>
      {pending.text && <p className="change-set-note">{pending.text}</p>}
      <div className="display-prefs">
        <label htmlFor="change-set-view">展示内容</label>
        <select
          id="change-set-view"
          value={prefs.changeSetView}
          onChange={(event) =>
            onPrefsChange({ changeSetView: event.target.value as DisplayPrefs['changeSetView'] })
          }
        >
          {CHANGE_SET_VIEWS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      {prefs.changeSetView !== 'diff' && prefs.changeSetView !== 'summary' && (
        <p className="meta">展示选择只影响查看方式，审批对象始终是这组完整修改。</p>
      )}
      {(pending.warnings ?? []).length > 0 && (
        <ul className="warnings">
          {(pending.warnings ?? []).map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      <ChangeSetFiles files={pending.files ?? []} prefs={prefs} />

      <div className="actions">
        <button type="button" disabled={busy} onClick={onApprove}>
          批准并继续
        </button>
        <button type="button" disabled={busy} onClick={onReject}>
          拒绝
        </button>
      </div>
      <p className="meta">拒绝会结束这次交互；此前已批准的修改会保留。</p>
    </>
  )
}
