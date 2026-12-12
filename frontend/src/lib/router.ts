import { useEffect, useState } from 'react'

export type Route = { name: 'documents' } | { name: 'document'; id: string } | { name: 'overview' }

const UUID = /^[0-9a-f-]{36}$/i

export function parseHash(hash: string): Route {
  const match = /^#\/documents\/([^/]+)$/.exec(hash)
  if (match?.[1] && UUID.test(match[1])) return { name: 'document', id: match[1] }
  if (hash === '#/overview') return { name: 'overview' }
  return { name: 'documents' }
}

export function useHashRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash))
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash))
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return route
}

export const links = {
  documents: '#/documents',
  overview: '#/overview',
  document: (id: string) => `#/documents/${id}`,
}
