import { useAuth } from './auth/AuthContext'
import { links, useHashRoute } from './lib/router'
import { DocumentDetailPage } from './pages/DocumentDetailPage'
import { DocumentsPage } from './pages/DocumentsPage'
import { OverviewPage } from './pages/OverviewPage'
import { LoginPage } from './pages/LoginPage'

const ROLE_LABELS = {
  tenant_user: 'User',
  tenant_admin: 'Tenant admin',
  platform_admin: 'Platform admin',
} as const

export default function App() {
  const { session, logout } = useAuth()
  const route = useHashRoute()

  if (!session) return <LoginPage />
  const { me } = session

  return (
    <>
      <header className="topbar">
        <a href="#/documents" className="brand">
          Document Ingestion
        </a>
        {me.role !== 'tenant_user' && (
          <nav className="nav" aria-label="Main">
            <a href={links.documents} aria-current={route.name === 'overview' ? undefined : 'page'}>
              Documents
            </a>
            <a href={links.overview} aria-current={route.name === 'overview' ? 'page' : undefined}>
              Overview
            </a>
          </nav>
        )}
        <div className="who">
          <span>
            <strong>{me.tenant_name}</strong> · {me.email}
          </span>
          <span className="pill">{ROLE_LABELS[me.role]}</span>
          <button type="button" className="btn" onClick={() => logout()}>
            Sign out
          </button>
        </div>
      </header>
      <main className="container">
        {route.name === 'document' ? (
          <DocumentDetailPage key={route.id} id={route.id} />
        ) : route.name === 'overview' && me.role !== 'tenant_user' ? (
          <OverviewPage />
        ) : (
          <DocumentsPage />
        )}
      </main>
    </>
  )
}
