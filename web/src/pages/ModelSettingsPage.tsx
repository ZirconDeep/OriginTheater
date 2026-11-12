import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  api,
  queryKeys,
  type CredentialsModelsRequest,
  type CredentialsPayload,
  type CredentialsTestRequest,
  type CredentialsUpdate,
  type ProfileUpdate,
} from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'

import {
  EMPTY_DRAFT,
  defaultSelection,
  draftFrom,
  modelCacheKey,
  settingsError,
  type Draft,
  type ModelListEntry,
} from '../lib/modelSettings'
import { FieldsError, ModelListStatus, TestResult } from '../components/ModelSettingsParts'

export function ModelSettingsPage() {
  const queryClient = useQueryClient()
  const abortable = useUnmountAbortSignal()
  const { data, isPending, error, refetch } = useQuery({
    queryKey: queryKeys.credentials,
    queryFn: ({ signal }) => api.credentials(signal),
  })

  const [selection, setSelection] = useState<string | null | undefined>(undefined)
  const [draftState, setDraftState] = useState<Draft | null>(null)
  const [modelLists, setModelLists] = useState<Record<string, ModelListEntry>>({})
  const [discoveringKey, setDiscoveringKey] = useState<string | null>(null)
  const [modelMenuOpen, setModelMenuOpen] = useState(false)
  const [pendingWrites, setPendingWrites] = useState(0)
  const pendingWritesRef = useRef(0)
  const [draftVersion, setDraftVersion] = useState(0)
  const draftVersionRef = useRef(0)
  const [savedVersion, setSavedVersion] = useState<number | null>(null)
  const bumpDraftVersion = () => {
    const next = draftVersionRef.current + 1
    draftVersionRef.current = next
    setDraftVersion(next)
    return next
  }
  const [testedVersion, setTestedVersion] = useState<number | null>(null)
  const discoverSeqRef = useRef(0)
  const modelBoxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!modelMenuOpen) {
      return
    }
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (event.target instanceof Node && !modelBoxRef.current?.contains(event.target)) {
        setModelMenuOpen(false)
      }
    }
    document.addEventListener('pointerdown', closeOnOutsideClick)
    return () => document.removeEventListener('pointerdown', closeOnOutsideClick)
  }, [modelMenuOpen])

  const profiles = data?.profiles ?? {}
  const active = data?.active ?? ''
  // ``undefined`` means the first read has not picked a profile yet; ``null``
  // means the user asked for a new profile, so no default may be applied.
  const chosen = selection === undefined ? defaultSelection(data) : selection
  const isExistingProfile = chosen !== null && chosen in profiles
  const current = isExistingProfile ? profiles[chosen] : undefined
  const draft =
    draftState ??
    (isExistingProfile && chosen !== null ? draftFrom(chosen, profiles[chosen]) : EMPTY_DRAFT)

  const beginWrite = () => {
    pendingWritesRef.current += 1
    setPendingWrites(pendingWritesRef.current)
  }

  const endWrite = () => {
    pendingWritesRef.current = Math.max(0, pendingWritesRef.current - 1)
    setPendingWrites(pendingWritesRef.current)
  }

  const isMutating = () =>
    pendingWritesRef.current > 0 || save.isPending || activate.isPending || remove.isPending

  const update = (patch: Partial<Draft>) => {
    if (isMutating()) {
      return
    }
    setDraftState({ ...draft, ...patch })
    bumpDraftVersion()
    setSavedVersion(null)
    if (save.error) {
      save.reset()
    }
  }

  const select = (name: string | null) => {
    if (isMutating()) {
      return
    }
    setSelection(name)
    setDraftState(name !== null && profiles[name] ? draftFrom(name, profiles[name]) : null)
    bumpDraftVersion()
    setTestedVersion(null)
    setSavedVersion(null)
    setModelMenuOpen(false)
    save.reset()
    test.reset()
  }

  const applySavedCredentials = (payload: CredentialsPayload) => {
    queryClient.setQueryData(queryKeys.credentials, payload)
  }

  const discover = useMutation({
    mutationFn: (payload: CredentialsModelsRequest) => api.discoverModels(payload, abortable()),
  })

  const dropModelLists = (profileName: string) => {
    const prefix = `${profileName}\u0000`
    setModelLists((previous) => {
      const next = { ...previous }
      for (const key of Object.keys(next)) {
        if (key.startsWith(prefix)) {
          delete next[key]
        }
      }
      return next
    })
  }

  const runDiscovery = (
    request: CredentialsModelsRequest,
    key: string,
    source: 'auto' | 'manual',
  ) => {
    const seq = discoverSeqRef.current + 1
    discoverSeqRef.current = seq
    setDiscoveringKey(key)
    discover.mutate(request, {
      onSuccess: (result) => {
        if (discoverSeqRef.current !== seq) {
          return
        }
        setModelLists((previous) => ({
          ...previous,
          [key]: { kind: 'result', result, source },
        }))
        setDiscoveringKey((prevKey) => (prevKey === key ? null : prevKey))
      },
      onError: (error) => {
        if (discoverSeqRef.current !== seq) {
          return
        }
        setModelLists((previous) => ({
          ...previous,
          [key]: { kind: 'error', error, source },
        }))
        setDiscoveringKey((prevKey) => (prevKey === key ? null : prevKey))
      },
    })
  }

  const save = useMutation({
    mutationFn: (input: { payload: CredentialsUpdate; name: string }) =>
      api.saveCredentials(input.payload, abortable()),
    onMutate: () => {
      beginWrite()
    },
    onSettled: () => {
      endWrite()
    },
    onSuccess: (payload, input) => {
      applySavedCredentials(payload)
      setTestedVersion(null)
      test.reset()
      setSelection(input.name)
      setDraftState(null)
      const nextV = bumpDraftVersion()
      setSavedVersion(nextV)
      setModelMenuOpen(false)
      const savedProfile = payload.profiles?.[input.name]
      if (savedProfile) {
        dropModelLists(input.name)
        runDiscovery(
          {
            name: input.name,
            base_url: savedProfile.base_url,
            timeout_seconds: savedProfile.timeout_seconds,
          },
          modelCacheKey(input.name, savedProfile.base_url),
          'auto',
        )
      }
    },
  })

  const activate = useMutation({
    mutationFn: (payload: CredentialsUpdate) => api.saveCredentials(payload, abortable()),
    onMutate: () => {
      beginWrite()
    },
    onSettled: () => {
      endWrite()
    },
    onSuccess: applySavedCredentials,
  })

  const remove = useMutation({
    mutationFn: (input: { payload: CredentialsUpdate; name: string }) =>
      api.saveCredentials(input.payload, abortable()),
    onMutate: () => {
      beginWrite()
    },
    onSettled: () => {
      endWrite()
    },
    onSuccess: (payload, input) => {
      applySavedCredentials(payload)
      // Results from the deleted profile would be misleading here.
      setTestedVersion(null)
      save.reset()
      test.reset()
      dropModelLists(input.name)
      if (chosen !== null && !(chosen in (payload.profiles ?? {}))) {
        setSelection(null)
        setDraftState(null)
        bumpDraftVersion()
      }
    },
  })

  const test = useMutation({
    mutationFn: (payload: CredentialsTestRequest) => api.testCredentials(payload, abortable()),
  })

  const name = draft.name.trim()
  const nameTaken = !isExistingProfile && name !== '' && name in profiles
  const nameValid = name !== '' && draft.name === name && draft.name.length <= 64
  const timeoutValue = Number(draft.timeout)
  const retriesValue = Number(draft.retries)
  const timeoutValid =
    draft.timeout.trim() !== '' && Number.isFinite(timeoutValue) && timeoutValue > 0 && timeoutValue <= 3600
  const retriesValid =
    draft.retries.trim() !== '' &&
    Number.isInteger(retriesValue) &&
    retriesValue >= 0 &&
    retriesValue <= 10
  const canSave =
    nameValid &&
    !nameTaken &&
    draft.baseUrl.trim() !== '' &&
    draft.model.trim() !== '' &&
    timeoutValid &&
    retriesValid

  const keyValue = (): string | undefined => {
    if (draft.clearKey) {
      return ''
    }
    if (draft.apiKey !== '') {
      return draft.apiKey
    }
    return isExistingProfile ? undefined : ''
  }

  const profilePayload = (): ProfileUpdate => {
    const apiKey = keyValue()
    return {
      base_url: draft.baseUrl.trim(),
      model: draft.model.trim(),
      ...(apiKey !== undefined ? { api_key: apiKey } : {}),
      timeout_seconds: timeoutValue,
      max_retries: retriesValue,
    }
  }

  const modelKey =
    isExistingProfile && chosen !== null
      ? modelCacheKey(chosen, draft.baseUrl)
      : modelCacheKey(null, draft.baseUrl)
  const modelEntry = modelLists[modelKey]
  const baseUrlChangedWithKey =
    current !== undefined &&
    current.api_key_set &&
    current.base_url.trim().replace(/\/+$/, '') !== draft.baseUrl.trim().replace(/\/+$/, '') &&
    draft.apiKey === '' &&
    !draft.clearKey
  const isDiscovering = discoveringKey !== null
  const discoveredModels =
    modelEntry?.kind === 'result' && modelEntry.result.ok ? (modelEntry.result.models ?? []) : []
  const typedModel = draft.model.trim()
  const modelChoices =
    typedModel !== '' && !discoveredModels.includes(typedModel)
      ? [typedModel, ...discoveredModels]
      : discoveredModels

  const chooseModel = (value: string) => {
    update({ model: value })
    setModelMenuOpen(false)
  }

  const mutating = pendingWrites > 0 || save.isPending || activate.isPending || remove.isPending

  const submit = () => {
    if (isMutating()) {
      return
    }
    const next: Record<string, ProfileUpdate> = {}
    for (const [profileName, profile] of Object.entries(profiles)) {
      next[profileName] = {
        base_url: profile.base_url,
        model: profile.model,
        timeout_seconds: profile.timeout_seconds,
        max_retries: profile.max_retries,
      }
    }
    next[name] = profilePayload()
    // The first configuration the user saves becomes active; later saves keep
    // whatever is already active (an empty active means "not configured").
    const nextActive = active || (isExistingProfile ? '' : name)
    save.mutate({ payload: { active: nextActive, profiles: next }, name })
  }

  const makeActive = (profileName: string) => {
    if (isMutating()) {
      return
    }
    const next: Record<string, ProfileUpdate> = {}
    for (const [existing, profile] of Object.entries(profiles)) {
      next[existing] = {
        base_url: profile.base_url,
        model: profile.model,
        timeout_seconds: profile.timeout_seconds,
        max_retries: profile.max_retries,
      }
    }
    activate.mutate({ active: profileName, profiles: next })
  }

  const deleteProfile = (profileName: string) => {
    if (isMutating()) {
      return
    }
    const warning =
      active === profileName
        ? `删除「${profileName}」后不会自动切换到其它配置，生成时会提示尚未配置模型。确定删除吗？`
        : `确定删除配置「${profileName}」吗？`
    if (!window.confirm(warning)) {
      return
    }
    const next: Record<string, ProfileUpdate> = {}
    for (const [existing, profile] of Object.entries(profiles)) {
      if (existing === profileName) {
        continue
      }
      next[existing] = {
        base_url: profile.base_url,
        model: profile.model,
        timeout_seconds: profile.timeout_seconds,
        max_retries: profile.max_retries,
      }
    }
    remove.mutate({
      payload: {
        active: active === profileName ? '' : active,
        profiles: next,
      },
      name: profileName,
    })
  }

  const runTest = () => {
    if (isMutating()) {
      return
    }
    const request: CredentialsTestRequest = {
      ...(isExistingProfile ? { name: draft.name } : {}),
      profile: profilePayload(),
    }
    setTestedVersion(draftVersion)
    test.mutate(request)
  }

  const runDiscover = () => {
    if (isMutating()) {
      return
    }
    const baseUrl = draft.baseUrl.trim()
    if (baseUrl === '') {
      return
    }
    const apiKey = keyValue()
    runDiscovery(
      {
        ...(isExistingProfile ? { name: draft.name } : {}),
        base_url: baseUrl,
        ...(apiKey !== undefined ? { api_key: apiKey } : {}),
        ...(timeoutValid ? { timeout_seconds: timeoutValue } : {}),
      },
      modelKey,
      'manual',
    )
  }

  const headerStatus = active && profiles[active] ? `正在使用：${active} · ${profiles[active].model}` : '尚未配置'

  if (isPending) {
    return (
      <section>
        <div className="page-header">
          <h1>模型设置</h1>
        </div>
        <p role="status">正在加载配置…</p>
      </section>
    )
  }

  if (error && !data) {
    return (
      <section>
        <div className="page-header">
          <h1>模型设置</h1>
        </div>
        <div role="alert">
          <p className="error">{settingsError(error)}</p>
          <button type="button" onClick={() => refetch()}>
            重试
          </button>
        </div>
      </section>
    )
  }

  if (!data) {
    return null
  }

  const invalid = !data.valid

  return (
    <section className="settings-page">
      <div className="page-header">
        <h1>模型设置</h1>
        <span className="meta">{headerStatus}</span>
      </div>

      {invalid && (
        <div className="settings-banner" role="alert">
          <p>{data.error ?? '凭据文件不可用。'}</p>
          <p className="meta">
            可以直接在下方重新填写并保存，保存会覆盖现有文件；未识别的内容不会保留。
          </p>
          <button type="button" disabled={mutating} onClick={() => select(null)}>
            重新开始
          </button>
        </div>
      )}

      <div className="settings-grid">
        <aside className="settings-sidebar">
          <div className="card-header">
            <h2>提供商配置</h2>
            <button type="button" disabled={mutating} onClick={() => select(null)}>
              新建
            </button>
          </div>

          {Object.keys(profiles).length === 0 && (
            <p className="meta">还没有提供商配置，先在右侧填写并保存。</p>
          )}

          <ul className="settings-list">
            {Object.entries(profiles).map(([profileName, profile]) => (
              <li
                key={profileName}
                className={chosen === profileName ? 'settings-profile selected' : 'settings-profile'}
              >
                <button
                  type="button"
                  className="settings-profile-main"
                  disabled={mutating}
                  onClick={() => select(profileName)}
                >
                  <span className="settings-profile-name">
                    {profileName}
                    {active === profileName && <span className="badge">使用中</span>}
                  </span>
                  <span className="meta">{profile.model}</span>
                  <span className="settings-tech">{profile.base_url}</span>
                </button>
                <div className="settings-profile-actions">
                  {active !== profileName && (
                    <button
                      type="button"
                      className="settings-mini"
                      disabled={mutating}
                      onClick={() => makeActive(profileName)}
                    >
                      使用
                    </button>
                  )}
                  <button
                    type="button"
                    className="settings-mini"
                    disabled={mutating}
                    onClick={() => deleteProfile(profileName)}
                  >
                    删除
                  </button>
                </div>
              </li>
            ))}
          </ul>

          {activate.error && (
            <FieldsError error={activate.error} prefix="切换失败：" />
          )}
          {remove.error && <FieldsError error={remove.error} prefix="删除失败：" />}
        </aside>

        <form
          className="settings-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (canSave) {
              submit()
            }
          }}
        >
          <div className="card-header">
            <h2>{isExistingProfile ? `编辑「${chosen}」` : '新建提供商配置'}</h2>
            {isExistingProfile && active === chosen && <span className="badge">使用中</span>}
          </div>

          <label htmlFor="settings-name">
            配置名称 <span className="settings-tech">profile</span>
          </label>
          <input
            id="settings-name"
            maxLength={64}
            value={draft.name}
            disabled={isExistingProfile || mutating}
            onChange={(event) => update({ name: event.target.value })}
            placeholder="例如：local"
          />
          {isExistingProfile && <p className="meta">名称保存后不可修改；需要改名时新建配置，再删除旧配置。</p>}
          {nameTaken && <p className="error">已存在同名配置，请换一个名称。</p>}
          {!isExistingProfile && draft.name !== '' && !nameValid && (
            <p className="error">名称不能为空、不能有首尾空格，且不超过 64 个字符。</p>
          )}

          <label htmlFor="settings-base-url">
            端点地址 <span className="settings-tech">base_url</span>
          </label>
          <input
            id="settings-base-url"
            value={draft.baseUrl}
            disabled={mutating}
            onChange={(event) => update({ baseUrl: event.target.value })}
            placeholder="例如：http://127.0.0.1:11434/v1"
            spellCheck={false}
          />

          <label htmlFor="settings-model">
            模型名 <span className="settings-tech">model</span>
          </label>
          <div className="settings-model-row">
            <div
              className="settings-model-combobox"
              ref={modelBoxRef}
              onBlur={(event) => {
                if (
                  !(event.relatedTarget instanceof Node) ||
                  !event.currentTarget.contains(event.relatedTarget)
                ) {
                  setModelMenuOpen(false)
                }
              }}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  setModelMenuOpen(false)
                }
              }}
            >
              <div className="settings-model-input">
                <input
                  id="settings-model"
                  role="combobox"
                  aria-autocomplete="list"
                  aria-controls="settings-model-options"
                  aria-haspopup="listbox"
                  aria-expanded={modelMenuOpen}
                  value={draft.model}
                  disabled={mutating}
                  onClick={() => setModelMenuOpen(true)}
                  onFocus={() => setModelMenuOpen(true)}
                  onChange={(event) => update({ model: event.target.value })}
                  onKeyDown={(event) => {
                    if (event.key === 'ArrowDown') {
                      event.preventDefault()
                      setModelMenuOpen(true)
                    } else if (event.key === 'Escape') {
                      setModelMenuOpen(false)
                    }
                  }}
                  placeholder="例如：qwen3:14b"
                  spellCheck={false}
                />
                <button
                  type="button"
                  className="settings-model-toggle"
                  disabled={mutating}
                  aria-label={modelMenuOpen ? '收起模型列表' : '展开模型列表'}
                  aria-expanded={modelMenuOpen}
                  onClick={() => setModelMenuOpen((open) => !open)}
                >
                  <span aria-hidden="true">{modelMenuOpen ? '▴' : '▾'}</span>
                </button>
              </div>
              {modelMenuOpen && (
                <div
                  className="settings-model-menu"
                  id="settings-model-options"
                  role="listbox"
                  aria-label="模型列表"
                >
                  {modelChoices.length === 0 && (
                    <p className="settings-model-empty">
                      还没有获取到模型；可先点「获取模型列表」，或直接填写。
                    </p>
                  )}
                  {modelChoices.map((model) => (
                    <button
                      key={model}
                      type="button"
                      role="option"
                      aria-selected={typedModel === model}
                      className="settings-model-option"
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => chooseModel(model)}
                    >
                      {model}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <button
              type="button"
              className="settings-mini"
              disabled={mutating || isDiscovering || baseUrlChangedWithKey || draft.baseUrl.trim() === ''}
              onClick={runDiscover}
            >
              {isDiscovering ? '获取中…' : '获取模型列表'}
            </button>
          </div>
          {modelEntry?.kind === 'result' && (
            <ModelListStatus
              result={modelEntry.result}
              currentModel={draft.model}
              source={modelEntry.source}
            />
          )}
          {modelEntry?.kind === 'error' && modelEntry.source === 'manual' && (
            <FieldsError error={modelEntry.error} prefix="获取模型列表失败：" />
          )}
          {modelEntry?.kind === 'error' && modelEntry.source === 'auto' && (
            <p className="settings-model-status" role="status">
              保存成功，但未能自动获取模型列表；可手动填写，或点「获取模型列表」重试。
            </p>
          )}
          <p className="meta">
            生成依赖模型的原生工具调用：端点拒绝工具请求时交互会失败并说明原因；端点若静默忽略工具，模型只能回复文字。
          </p>
          <label htmlFor="settings-key">
            密钥 <span className="settings-tech">api_key</span>
          </label>
          <input
            id="settings-key"
            type="password"
            autoComplete="off"
            value={draft.apiKey}
            disabled={mutating}
            onChange={(event) => update({ apiKey: event.target.value, clearKey: false })}
            placeholder={
              current?.api_key_set
                ? `已设置（末四位 ${current.api_key_hint}），留空表示保留`
                : '留空表示不设密钥'
            }
            spellCheck={false}
          />
          {current?.api_key_set && (
            <div className="settings-key-actions">
              {draft.clearKey ? (
                <>
                  <span className="meta">保存后将清除已存密钥。</span>
                  <button
                    type="button"
                    className="settings-mini"
                    disabled={mutating}
                    onClick={() => update({ clearKey: false })}
                  >
                    撤销清除
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="settings-mini"
                  disabled={mutating}
                  onClick={() => update({ clearKey: true, apiKey: '' })}
                >
                  清除密钥
                </button>
              )}
            </div>
          )}
          <p className="meta">密钥只保存在本机的数据目录中，界面与日志只显示末四位提示。</p>

          <div className="settings-numbers">
            <div>
              <label htmlFor="settings-timeout">
                超时（秒） <span className="settings-tech">timeout_seconds</span>
              </label>
              <input
                id="settings-timeout"
                inputMode="decimal"
                value={draft.timeout}
                disabled={mutating}
                onChange={(event) => update({ timeout: event.target.value })}
              />
              {!timeoutValid && <p className="error">请输入 1 到 3600 之间的秒数。</p>}
            </div>
            <div>
              <label htmlFor="settings-retries">
                重试次数 <span className="settings-tech">max_retries</span>
              </label>
              <input
                id="settings-retries"
                inputMode="numeric"
                value={draft.retries}
                disabled={mutating}
                onChange={(event) => update({ retries: event.target.value })}
              />
              {!retriesValid && <p className="error">请输入 0 到 10 之间的整数。</p>}
            </div>
          </div>

          <div className="settings-actions">
            <button
              type="button"
              disabled={
                mutating ||
                test.isPending ||
                baseUrlChangedWithKey ||
                draft.baseUrl.trim() === '' ||
                draft.model.trim() === ''
              }
              onClick={runTest}
            >
              {test.isPending ? '测试中…' : '测试连接'}
            </button>
            <button type="submit" disabled={mutating || !canSave || baseUrlChangedWithKey}>
              {save.isPending ? '保存中…' : '保存'}
            </button>
          </div>

          {baseUrlChangedWithKey && (
            <p className="error" role="alert">
              修改端点地址后，请重新填写密钥或点「清除密钥」后再测试、获取模型列表或保存。
            </p>
          )}

          <p className="meta">
            测试连接与获取模型列表都只请求端点，不保存任何内容。保存后下一次生成立即使用新配置。
          </p>

          {testedVersion === draftVersion && test.error && (
            <FieldsError error={test.error} prefix="测试失败：" />
          )}
          {testedVersion === draftVersion && test.data && <TestResult result={test.data} />}
          {save.error && <FieldsError error={save.error} prefix="保存失败：" />}
          {save.isSuccess && savedVersion === draftVersion && (
            <p className="settings-saved" role="status">
              已保存。
            </p>
          )}
        </form>
      </div>
    </section>
  )
}
