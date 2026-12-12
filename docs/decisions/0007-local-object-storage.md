# ADR-0007: SeaweedFS for local object storage

**Status:** Accepted — 2026-12-12. Replaces the MinIO default named in ADR-0001.

## Context
Compose originally pinned a MinIO image. On checking, the `minio/minio` repository is no longer on Docker Hub, so `docker compose up` could not have worked.

## Decision
Use SeaweedFS (`chrislusf/seaweedfs:4.57`, Apache-2.0, multi-arch) with its S3 gateway. The application only speaks the S3 API, so production can use AWS S3 or any compatible service. Server-side encryption is now a setting (`S3_SERVER_SIDE_ENCRYPTION`) instead of being hard-coded.

## Consequences
No code depends on the choice. The S3 adapter is tested over HTTP against `moto`. It has not yet been run against SeaweedFS itself, because no container runtime was available.
