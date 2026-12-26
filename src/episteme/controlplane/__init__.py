"""Control-plane services. Mutations and structural queries.

Always available. No feature flags required.
Consumer adapters route through these services.

Modules:
  gateway: single mutation/query boundary
  validate: graph validation orchestration (read-only)
  check: whether every link holds, at both ends (read-only)
  schema: descriptions of resources and queries, for discovery

Dependency rule: controlplane → epistemic. Optional adapters may provide collaborators.
"""
