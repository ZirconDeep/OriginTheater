import { useQuery } from '@tanstack/react-query'

import { api, normalizePlugin, queryKeys } from '../api/client'

/** Every built-in plugin as the server sees it: switch, runtime state, settings, buttons. */
export function usePlugins() {
  return useQuery({
    queryKey: queryKeys.plugins,
    queryFn: async ({ signal }) => ({
      plugins: (await api.plugins(signal)).plugins.map(normalizePlugin),
    }),
  })
}
