"""Interface adapters. Consumer entry points.

Interfaces:
  cli: the ``episteme`` command, for inspection, audits, and snapshots
  mcp: the ``episteme-mcp`` server, giving AI agents the gateway's verbs

Each interface is a thin adapter over ``client``, ``controlplane`` and
``views``. No business logic lives in any interface module, and each brings its
dependencies as an optional extra.

Add a new interface by creating a subdirectory here.
Nothing in ``controlplane``, ``views``, or ``epistemic`` needs to change.
"""
