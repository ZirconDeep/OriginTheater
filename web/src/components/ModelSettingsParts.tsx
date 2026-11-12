import {
  type CredentialsModelsResult,
  type CredentialsTestResult,
} from '../api/client'
import {
  CAUSE_HINTS,
  MODEL_LIST_HINTS,
  apiFields,
  fieldHint,
  settingsError,
} from '../lib/modelSettings'

export function FieldsError({ error, prefix }: { error: unknown; prefix: string }) {
  if (error === null || error === undefined) {
    return null
  }
  const fields = apiFields(error)
  return (
    <div className="error settings-errors" role="alert">
      <p>{prefix}</p>
      {fields.length > 0 && (
        <ul>
          {fields.map((field) => (
            <li key={field.field}>
              {field.message || fieldHint(field.field)} <span className="settings-tech">{field.field}</span>
            </li>
          ))}
        </ul>
      )}
      {fields.length === 0 && <p>{settingsError(error)}</p>}
    </div>
  )
}

export function TestResult({ result }: { result: CredentialsTestResult }) {
  const latency = Math.round(result.latency_ms)
  if (result.ok) {
    return (
      <p className="settings-test ok" role="status">
        连接正常，耗时约 {latency} 毫秒
      </p>
    )
  }
  const hint = result.cause ? CAUSE_HINTS[result.cause] : null
  return (
    <div className="settings-test failed" role="status">
      <p>{hint ?? '连接失败：请检查端点地址与密钥'}</p>
      <p className="meta">
        耗时约 {latency} 毫秒
        {result.status !== null && result.status !== undefined && `，状态码 ${result.status}`}
        {result.cause && (
          <>
            {' · '}
            <span className="settings-tech">{result.cause}</span>
          </>
        )}
      </p>
    </div>
  )
}

export function ModelListStatus({
  result,
  currentModel,
  source,
}: {
  result: CredentialsModelsResult
  currentModel: string
  source: 'auto' | 'manual'
}) {
  const latency = Math.round(result.latency_ms)
  if (!result.ok) {
    const hint = result.cause ? MODEL_LIST_HINTS[result.cause] : null
    const tone = source === 'manual' ? 'settings-model-status failed' : 'settings-model-status'
    return (
      <p className={tone} role="status">
        {hint ?? '未获取到模型列表；可手动填写模型名，不影响保存'}
      </p>
    )
  }
  const models = result.models ?? []
  if (models.length === 0) {
    return (
      <p className="settings-model-status" role="status">
        端点连接正常，但没有返回模型；可以手动填写模型名。
      </p>
    )
  }
  const missing = currentModel.trim() !== '' && !models.includes(currentModel.trim())
  return (
    <div className="settings-model-status ok" role="status">
      <p>
        已获取 {models.length} 个模型，耗时约 {latency} 毫秒。
      </p>
      {missing && <p className="meta">当前模型不在返回列表中，仍可保存。</p>}
    </div>
  )
}
