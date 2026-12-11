import { useAuth } from './auth/AuthContext'
import { useHashRoute } from './lib/router'
import { DocumentDetailPage } from './pages/DocumentDetailPage'
import { DocumentsPage } from './pages/DocumentsPage'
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
        {route.name === 'document' ? <DocumentDetailPage id={route.id} /> : <DocumentsPage />}
      </main>
    </>
  )
}
