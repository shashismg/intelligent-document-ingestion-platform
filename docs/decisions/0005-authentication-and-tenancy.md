# ADR-0005: Local authentication and tenant isolation

**Status:** Accepted — 2026-12-11

## Context
Authentication is mandatory and tenant context must come from identity. No identity provider has been specified.

## Decision
- Local auth: users with argon2 password hashes; `POST /api/v1/auth/login` issues a short-lived HS256 JWT (`sub` = user ID). The secret comes from the environment. Users and tenants are created with a CLI seed command, not self-registration.
- Each request loads the user from the DB and checks that the user and tenant are active; `tenant_id` comes **only** from that record. Any tenant ID in headers, query or body is ignored.
- Roles: `tenant_user` (own documents), `tenant_admin` (all tenant documents), `platform_admin` (job health and metadata, no document text).
- Repositories require `tenant_id` for every document/job/chunk method. The Qdrant adapter adds a mandatory `tenant_id` filter to every search/delete. Cross-tenant access returns `404`, so resource existence is not revealed.
- **Limitation:** this is a development implementation. Production should use OIDC (e.g. Keycloak, Entra ID, Auth0) behind the same `Principal` dependency. The JWT is kept in memory in the SPA (no refresh tokens) for the MVP.

## Consequences
Isolation is enforced in three layers (dependency, repository, vector adapter) and covered by a dedicated test suite.
