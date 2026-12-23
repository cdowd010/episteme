"""View services. Composed summaries and derived read models.

Always available. No feature flags required.
Compose core service outputs into holistic reports or derived summaries.
Views are read-only.

Modules:
  health: findings summarized into an overall health report
  status: summary read model for dashboard display
  metrics: evidence statistics (tier A summary, correlation-aware counts)
  markdown: the graph as Markdown pages, or as blocks for other documents
  evidence: per-hypothesis evidence summary (predictions, assumptions, staleness)

Dependency rule: views → epistemic only. Validators are passed in by the caller.
"""
