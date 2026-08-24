"""Audit trail and (later) the monitoring dashboard.

Supersedes the old ``monitoring/`` package: the dashboard here will read
from Nautilus's own execution/portfolio reports plus this package's audit
log, instead of a hand-rolled trades table (see ``database/schema.py``).
"""
