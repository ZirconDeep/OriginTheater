import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'

import { api, errorMessage, queryKeys } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'

export function CreateWorldPage() {
  const [name, setName] = useState('')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const abortable = useUnmountAbortSignal()

  const create = useMutation({
    mutationFn: (worldName: string) => api.createWorld(worldName, abortable()),
    onSuccess: (world) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.worlds })
      navigate(`/worlds/${world.id}`)
    },
  })

  const trimmed = name.trim()

  return (
    <section>
      <div className="page-header">
        <h1>创建世界</h1>
        <Link to="/">返回</Link>
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (trimmed) {
            create.mutate(trimmed)
          }
        }}
      >
        <label htmlFor="world-name">世界名称</label>
        <input
          id="world-name"
          maxLength={80}
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="例如：雾港"
          aria-describedby={create.error ? 'create-error' : undefined}
        />
        <button type="submit" disabled={create.isPending || !trimmed}>
          {create.isPending ? '创建中…' : '创建'}
        </button>
      </form>

      {create.error && (
        <p className="error" id="create-error" role="alert">
          {errorMessage(create.error)}
        </p>
      )}
    </section>
  )
}
