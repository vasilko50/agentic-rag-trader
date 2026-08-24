# Database Modul

Kizárólag az **audit trailt** perzisztálja — a piaci adat, az order/pozíció
állapot és a trade-történet a NautilusTrader saját `Cache`-ébe (élő/paper)
és a `ParquetDataCatalog`-ba (historikus bar/tick, lásd
`runners/backfill_catalog.py`) került át (migrációs terv §4.4). Amit a
Nautilus nem ismer — hogy az agentic réteg mit, miért döntött, és mit
látott közben — az marad itt.

## Fő Komponensek

### 1. Schema (`schema.py`)

Hat tábla, mindegyiket kizárólag az `observability/audit_log.py`-n (`AuditLog`
osztály) keresztül érdemes írni, sosem közvetlenül:

1. **AgentDecisionRecord** (`agent_decisions`): minden APPROVE/REJECT/DOWNGRADE
   verdikt (instrument, side, status, size_multiplier, reasoning, confidence,
   model, tokens, latency, cache_hit).
2. **RagContextLog** (`rag_context_log`): milyen playbook-dokumentumokat és
   hasonló múltbeli trade-eket kapott az agent a döntéshez, milyen piaci
   rezsimben.
3. **RiskVerdictRecord** (`risk_verdicts`): minden pre- és post-review risk
   check eredménye (`stage` = `PRE`/`POST` — a post-check kötelező, sosem
   maradhat ki, lásd terv §4.8).
4. **RegimeSnapshot** (`regime_snapshots`): detektált piaci rezsim.
5. **FallbackEvent** (`fallback_events`): mikor és miért lépett be a
   fallback rule engine az LLM helyett.
6. **LlmTelemetry** (`llm_telemetry`): nyers LLM hívás telemetria
   (latency, tokenek, siker/hiba) — függetlenül attól, hogy a hívásból
   lett-e végül használható verdikt.

### 2. DatabaseManager (`db_manager.py`)

Változatlan: SQLite/PostgreSQL kapcsolat- és session-kezelés, context
manager-rel (`get_session()`), health check-kel. Nem tud semmit a fenti
táblákról — pusztán engine/session infrastruktúra.

**Session scope figyelem**: a `get_session()` context manager kilépéskor
commitol és bezárja a session-t, ami SQLAlchemy alapértelmezés szerint
lejáratja (`expire_on_commit`) a lekérdezett objektumok attribútumait.
Az eredményeket a `with` blokkon **belül** olvasd ki, ne utána (lásd
`tests/unit/test_audit_log.py`).

## Használat

```python
from database.db_manager import DatabaseManager
from observability.audit_log import AuditLog

db_manager = DatabaseManager(db_path="./data/audit.db", db_type="sqlite")
audit_log = AuditLog(db_manager)

audit_log.record_agent_decision(intent, verdict, cache_hit=False)
audit_log.record_risk_verdict(intent, pre_verdict, stage="PRE")
audit_log.record_risk_verdict(intent, post_verdict, stage="POST")
```

## Migráció és Karbantartás

```python
from database.schema import drop_tables, create_tables
from sqlalchemy import create_engine

engine = create_engine("sqlite:///./data/audit.db")

# Figyelem: ez törli az összes audit adatot!
drop_tables(engine)
create_tables(engine)
```

Backup: egyszerű fájlmásolás (SQLite), mint korábban — de a tét is
kisebb, mert ez már csak az audit trail, nem a teljes trade-történet
(azt a Nautilus Cache/ParquetDataCatalog külön mentési stratégiája
kezeli).

## Függőségek

- `sqlalchemy>=2.0`
