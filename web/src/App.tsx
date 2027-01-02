import { Link, Route, Routes, useMatch } from 'react-router-dom'

import { AppNav } from './components/AppNav'
import { useOpenWorld } from './hooks/useOpenWorld'
import { useWorldPoll } from './hooks/useRun'
import { AppearanceSettingsPage } from './pages/AppearanceSettingsPage'
import { CreateWorldPage } from './pages/CreateWorldPage'
import { ModelSettingsPage } from './pages/ModelSettingsPage'
import { PluginsSettingsPage } from './pages/PluginsSettingsPage'
import { PromptTreePage } from './pages/PromptTreePage'
import { StoryPage } from './pages/StoryPage'
import { UpdatesPage } from './pages/UpdatesPage'
import { WorldListPage } from './pages/WorldListPage'

function App() {
  const match = useMatch('/worlds/:worldId/*')
  const rawWorldId = match?.params.worldId ?? null
  // /worlds/new is the create page, not an open world.
  const worldId = rawWorldId === 'new' ? null : rawWorldId
  const { opened, error: openError } = useOpenWorld(worldId)
  useWorldPoll(worldId, opened)

  return (
    <div className="app" data-slot="shell">
      <AppNav worldId={worldId} opened={opened} />

      <main className="app-content" data-slot="main">
        <Routes>
          <Route path="/" element={<WorldListPage />} />
          <Route path="/settings/models" element={<ModelSettingsPage />} />
          <Route path="/settings/prompts" element={<PromptTreePage />} />
          <Route path="/settings/plugins" element={<PluginsSettingsPage />} />
          <Route path="/settings/appearance" element={<AppearanceSettingsPage />} />
          <Route path="/settings/updates" element={<UpdatesPage />} />
          <Route path="/worlds/new" element={<CreateWorldPage />} />
          <Route
            path="/worlds/:worldId"
            element={
              <StoryPage
                key={worldId ?? ''}
                worldId={worldId ?? ''}
                opened={opened}
                openError={openError}
                view="story"
              />
            }
          />
          <Route
            path="/worlds/:worldId/state"
            element={
              <StoryPage
                key={worldId ?? ''}
                worldId={worldId ?? ''}
                opened={opened}
                openError={openError}
                view="state"
              />
            }
          />
          <Route
            path="/worlds/:worldId/history"
            element={
              <StoryPage
                key={worldId ?? ''}
                worldId={worldId ?? ''}
                opened={opened}
                openError={openError}
                view="history"
              />
            }
          />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </div>
  )
}

function NotFoundPage() {
  return (
    <section className="empty-state">
      <h1>页面不存在</h1>
      <Link className="button" to="/">
        返回世界列表
      </Link>
    </section>
  )
}

export default App
