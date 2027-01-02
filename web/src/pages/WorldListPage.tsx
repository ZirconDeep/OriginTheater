import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api, errorMessage, queryKeys } from '../api/client'
import { ErrorAlert } from '../components/ErrorAlert'
import { PlusIcon } from '../components/icons'
import { useTheme } from '../themes/useTheme'

export function WorldListPage() {
  const { activeTheme } = useTheme()
  const listLayout = activeTheme.layout.world_list
  const { data, isPending, error, refetch } = useQuery({
    queryKey: queryKeys.worlds,
    queryFn: ({ signal }) => api.listWorlds(signal),
  })

  return (
    <section className="worlds-page" data-slot="world-list-page">
      <div className="page-header">
        <h1>世界</h1>
        <Link className="button btn-primary" to="/worlds/new">
          <PlusIcon />
          <span>创建世界</span>
        </Link>
      </div>

      {isPending && (
        <p className="meta" role="status">
          正在加载世界列表…
        </p>
      )}

      {error && !data && (
        <div role="alert" className="empty-state">
          <p className="error">{errorMessage(error)}</p>
          <button type="button" onClick={() => refetch()}>
            重试
          </button>
        </div>
      )}

      {error && data && <ErrorAlert error={error} prefix="刷新失败：" />}

      {data && data.worlds.length === 0 && (
        <div className="empty-state">
          <p className="meta">还没有世界</p>
          <Link className="button btn-primary" to="/worlds/new">
            <PlusIcon />
            <span>创建第一个世界</span>
          </Link>
        </div>
      )}

      {data && data.worlds.length > 0 && (
        <ul
          className="world-list"
          data-slot="world-list"
          data-world-list-layout={listLayout}
        >
          {data.worlds.map((world) => {
            const title = world.name ?? world.dir_name
            const unavailable = world.corrupt || !world.id
            return (
              <li
                key={world.dir_name}
                className={`world-item${world.is_current ? ' is-current' : ''}${unavailable ? ' is-corrupt' : ''}`}
              >
                {unavailable ? (
                  <div className="world-item-content">
                    <span className="world-item-title corrupt">{title}</span>
                    <span className="meta corrupt">
                      {world.corrupt ? `损坏：${world.corrupt_reason ?? '原因未知'}` : '不可用'}
                    </span>
                  </div>
                ) : (
                  <Link className="world-item-link" to={`/worlds/${world.id}`}>
                    <div className="world-item-main">
                      <span className="world-item-title">{title}</span>
                      {world.is_current && <span className="badge badge-accent">当前</span>}
                    </div>
                    <span className="meta world-item-meta">{world.round_count} 轮</span>
                  </Link>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
