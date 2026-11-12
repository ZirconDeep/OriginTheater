import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api, errorMessage, queryKeys } from '../api/client'
import { ErrorAlert } from '../components/ErrorAlert'

export function WorldListPage() {
  const { data, isPending, error, refetch } = useQuery({
    queryKey: queryKeys.worlds,
    queryFn: ({ signal }) => api.listWorlds(signal),
  })

  return (
    <section>
      <div className="page-header">
        <h1>世界</h1>
      </div>

      <div className="world-list-actions">
        <Link className="button" to="/worlds/new">
          创建世界
        </Link>
      </div>

      {isPending && <p role="status">正在加载世界列表…</p>}

      {error && !data && (
        <div role="alert">
          <p className="error">{errorMessage(error)}</p>
          <button type="button" onClick={() => refetch()}>
            重试
          </button>
        </div>
      )}

      {error && data && <ErrorAlert error={error} prefix="刷新失败：" />}

      {data && data.worlds.length === 0 && <p>还没有世界，先创建一个。</p>}

      {data && data.worlds.length > 0 && (
        <ul className="world-list">
          {data.worlds.map((world) => (
            <li key={world.dir_name}>
              {world.corrupt || !world.id ? (
                <span className="corrupt">
                  {world.name ?? world.dir_name}（
                  {world.corrupt ? `损坏：${world.corrupt_reason ?? '原因未知'}` : '不可用'}）
                </span>
              ) : (
                <Link to={`/worlds/${world.id}`}>{world.name ?? world.dir_name}</Link>
              )}
              <span className="meta">
                {world.round_count} 轮
                {world.is_current && ' · 当前'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
