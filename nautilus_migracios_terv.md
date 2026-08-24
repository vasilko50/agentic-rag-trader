# Teljes migrációs terv: `agentic-rag-trader` → NautilusTrader

**Cél:** minden olyan komponens lecserélése NautilusTrader natív megoldására, ami az engine, adat, végrehajtás, pozíció- és backtest-kezelés feladatkörébe tartozik. Csak az marad meg, ami valóban egyedi értéket ad: a **hard risk governance**, az **agentic RAG döntési réteg**, a **stratégia-logika** (átírva Nautilus API-ra) és a **domain tudás** (playbook, indikátorok).

---

## 1. Vezetői összefoglaló

### Mit dobunk el

| Terület | Jelenlegi megoldás | Miért megy |
|---|---|---|
| Backtest engine | `backtesting/backtester.py` | Nem event-driven, nincs mark-to-market, hibás short/margin kezelés |
| Orchestráció | `trading_loop.py` | A Nautilus `TradingNode` / `Strategy` életciklus ezt natívan adja |
| Broker kapcsolat | `ib_layer/` (saját IB wrapper) | Nautilus `InteractiveBrokersInstrumentProvider` + adapter kiforrottabb |
| Order state kezelés | saját dict-alapú tracking | Nautilus `Cache` + `ExecutionEngine` + `OrderMatchingEngine` |
| Pozíció/portfólió | saját számítás | Nautilus `Portfolio`, `Position`, `AccountState` |
| Adatperzisztencia (piaci) | `database/`, `data_recorder.py` | Nautilus `ParquetDataCatalog` |
| Signal objektum | `strategy/signal.py` | Nautilus `OrderFactory` + saját `TradeIntent` value object |
| Teljesítménymetrikák | saját `BacktestResult` | Nautilus `PortfolioAnalyzer` + statisztikák |

### Mi marad

| Komponens | Státusz | Indoklás |
|---|---|---|
| `risk_engine/risk_checker.py` | **Marad, átalakítva** | Egyedi, üzleti szintű kockázati governance |
| `risk_engine/risk_limits.py` | **Marad** | Konfigurációs domain modell |
| `risk_engine/circuit_breaker.py` | **Marad** | Portfólió-szintű kill switch logika |
| `agentic_rag/*` | **Marad, leválasztva** | A projekt tényleges egyedi értéke |
| `strategy/indicators.py` | **Részben marad** | Csak az, ami nincs Nautilusban natívan |
| `strategy/mean_reversion_strategy.py` | **Logika marad, kód átírva** | A jelgeneráló szabályok értékesek |
| `config.yaml` | **Marad, kibővítve** | Konfiguráció-vezérelt működés |
| `testing/`, `tests/` | **Marad, átírva** | A tesztlefedettség érték |
| `docs/` | **Marad, frissítve** | Dokumentáció |

---

## 2. Célarchitektúra

```text
+---------------------------------------------------------------+
|                    NautilusTrader TradingNode                 |
|                                                               |
|  DataEngine  <-->  Cache  <-->  Portfolio  <-->  ExecEngine   |
|      ^                                              |         |
|      |                                              v         |
|  +---------------------------+          +--------------------+|
|  | AgenticStrategy           |          | IB Adapter         ||
|  | (nautilus Strategy)       |          | (Nautilus native)  ||
|  +---------------------------+          +--------------------+|
|         |                                                     |
+---------|-----------------------------------------------------+
          |
          v
   +--------------------------------------------------+
   |  MEGTARTOTT SAJÁT RÉTEG (plain Python, testable)  |
   |                                                   |
   |  1. SignalGenerator      (indikátor -> TradeIntent)|
   |  2. HardRiskEngine       (pre-check)              |
   |  3. AgenticReviewer      (LLM/RAG, opcionális)    |
   |  4. HardRiskEngine       (post-check)             |
   |  5. CircuitBreaker       (globális kill switch)   |
   +--------------------------------------------------+
```

### Kulcselv

A megtartott réteg **tiszta Python, Nautilus-független**. A `AgenticStrategy` az egyetlen hely, ahol a két világ találkozik. Ez teszi unit-tesztelhetővé és cserélhetővé.

---

## 3. Új repository struktúra

```text
agentic-rag-trader/
├── pyproject.toml
├── config/
│   ├── backtest.yaml
│   ├── paper.yaml
│   ├── live.yaml
│   └── risk_limits.yaml
│
├── core/                          # Nautilus-független domain
│   ├── __init__.py
│   ├── types.py                   # TradeIntent, RiskVerdict, AgentVerdict
│   ├── enums.py
│   └── clock.py                   # absztrakt idő (backtest/live)
│
├── signals/                       # MEGTARTOTT logika, tiszta függvények
│   ├── __init__.py
│   ├── indicators.py              # csak a Nautilusban nem létező
│   └── mean_reversion.py          # pure signal logic
│
├── risk/                          # MEGTARTVA
│   ├── __init__.py
│   ├── limits.py
│   ├── engine.py                  # ex risk_checker.py
│   └── circuit_breaker.py
│
├── agentic/                       # MEGTARTVA
│   ├── __init__.py
│   ├── reviewer.py                # ex agent.py
│   ├── verdict.py                 # ex agent_decision.py
│   ├── context.py                 # ex context_builder.py
│   ├── fallback.py
│   ├── rag_store.py
│   ├── regime.py
│   └── monitor.py
│
├── nautilus_integration/          # ÚJ - a híd
│   ├── __init__.py
│   ├── strategy.py                # AgenticStrategy(Strategy)
│   ├── risk_actor.py              # portfólió-szintű Actor
│   ├── adapters.py                # Nautilus <-> core típuskonverzió
│   ├── config.py                  # StrategyConfig alosztályok
│   └── factories.py
│
├── runners/                       # ÚJ - belépési pontok
│   ├── run_backtest.py
│   ├── run_sandbox.py
│   ├── run_paper.py
│   └── run_live.py
│
├── data/
│   └── catalog/                   # ParquetDataCatalog
│
├── observability/
│   ├── audit_log.py               # döntés-audit (saját)
│   └── dashboard.py
│
└── tests/
    ├── unit/
    ├── integration/
    └── system/
```

---

## 4. Komponensenkénti csereterv

### 4.1. Backtester → Nautilus `BacktestEngine`

**Törlendő:** `backtesting/backtester.py`, `backtesting/__init__.py`, `examples/run_backtest.py`

**Helyette:** `runners/run_backtest.py` a Nautilus high-level `BacktestNode` vagy low-level `BacktestEngine` API-val.

Amit ingyen megkapunk és a régiben hiányzott vagy hibás volt:

- eseményvezérelt bar/tick/quote feldolgozás,
- valós order matching engine (limit, stop, stop-limit, trailing),
- intrabar SL/TP sorrend a bar aggregáció alapján,
- korrekt short pozíció, margin és leverage,
- mark-to-market unrealized PnL minden ticken,
- több venue, több instrumentum, több devizanem,
- fill model (`FillModel`) slippage és partial fill valószínűséggel,
- latency model (`LatencyModel`),
- `PortfolioAnalyzer` statisztikák,
- end-of-run automatikus pozíciólezárás és elszámolás.

**Migrációs lépés:**

1. Historikus adat beolvasása `ParquetDataCatalog`-ba (`wrangler` osztályokkal).
2. `BacktestVenueConfig` definiálása (IDEALPRO / SMART, margin account, starting balance).
3. `BacktestDataConfig` az instrumentumokra.
4. `ImportableStrategyConfig` az `AgenticStrategy`-re.
5. Futtatás, `engine.trader.generate_order_fills_report()` és `generate_positions_report()` kiértékelése.

**Validáció:** a régi backtester eredményeit **nem** kell reprodukálni. A régi számok hibásak voltak (nyitott pozíciók nem voltak mark-to-market értékelve, a `daily_pnl` mindig 0 volt). Az új eredmény a referencia.

---

### 4.2. Trading loop → Nautilus `Strategy` életciklus

**Törlendő:** `trading_loop.py`, `examples/run_trading_system.py`

**Helyette:** `nautilus_integration/strategy.py`

A Nautilus `Strategy` beépített hook-jai lefedik a teljes régi loopot:

| Régi loop lépés | Nautilus hook |
|---|---|
| indulás, kapcsolódás | `on_start()` |
| bar/tick beérkezés | `on_bar()`, `on_quote_tick()`, `on_trade_tick()` |
| pozíció nyitás/zárás | `on_position_opened()`, `on_position_closed()` |
| order visszajelzés | `on_order_filled()`, `on_order_rejected()`, `on_order_canceled()` |
| időzített feladat | `clock.set_timer()` |
| leállás, cleanup | `on_stop()`, `on_reset()` |
| állapot mentés/visszatöltés | `on_save()`, `on_load()` |

**Fontos nyereség:** a `on_save()` / `on_load()` révén a stratégia állapota (napi PnL számláló, circuit breaker állapot, agent cache) újraindítás után helyreáll — ez a régi rendszerben nem volt megoldva.

---

### 4.3. IB layer → Nautilus IB adapter

**Törlendő:** teljes `ib_layer/` könyvtár (`data_recorder.py`, connection manager, order manager, market data wrapper), `examples/test_ib_connection.py`

**Helyette:** Nautilus natív Interactive Brokers adapter.

Konfiguráció `runners/run_live.py`-ban:

- `InteractiveBrokersDataClientConfig`
- `InteractiveBrokersExecClientConfig`
- `InteractiveBrokersInstrumentProviderConfig`
- `IB_ACCOUNT_ID`, gateway host/port, client id környezeti változóból

Amit a Nautilus adapter natívan megold, és a saját rétegben hiányzott vagy törékeny volt:

- automatikus újracsatlakozás és session kezelés,
- **order state reconciliation** indításkor és reconnect után,
- instrument definíciók lekérése és cache-elése,
- order ID mapping a broker és a belső state között,
- partial fill és execution report kezelés,
- account state szinkronizálás.

**Ez a migráció legnagyobb kockázatcsökkentő lépése.** A reconciliation hiánya volt a régi rendszer legveszélyesebb pontja.

---

### 4.4. Adatbázis → `ParquetDataCatalog` + szűkített saját DB

**Törlendő / lecserélendő:** `database/db_manager.py` és `database/schema.py` piaci adat és order/pozíció táblái, `ib_layer/data_recorder.py`

**Helyette:**

- **Piaci adat:** `ParquetDataCatalog` (bar, tick, quote) — Nautilus natív, gyors, backtest-kompatibilis.
- **Order / fill / pozíció / account:** Nautilus `Cache` + opcionális Redis vagy PostgreSQL backing (`CacheDatabaseConfig`).

**Ami megmarad saját DB-ben:** kizárólag az, amit a Nautilus nem ismer:

```text
agent_decisions      -- LLM verdict, reasoning, confidence, size_multiplier
rag_context_log      -- milyen kontextus ment az agentnek, playbook verzió
risk_verdicts        -- pre/post risk döntés, mely limit blokkolt
regime_snapshots     -- detektált piaci rezsim
fallback_events      -- mikor és miért lépett be a fallback
llm_telemetry        -- latency, timeout, token, hibaarány
```

Ez az **audit trail**, amit a Nautilus nem tud helyettesíteni, és ami compliance/utóelemzés szempontból értékes.

---

### 4.5. Signal objektum → `TradeIntent` + Nautilus `OrderFactory`

**Törlendő:** `strategy/signal.py` mint order-hordozó

**Helyette:** `core/types.py`-ban egy szigorú, immutable value object:

```text
TradeIntent
  instrument_id: str
  side: LONG | SHORT
  entry_price: Decimal
  stop_loss: Decimal
  take_profit: Decimal
  requested_qty: Decimal
  confidence: float          # 0..1
  strategy_id: str
  timeframe: str
  generated_at: datetime
  features: dict             # indikátor snapshot az agent kontextushoz
```

A tényleges ordert **kizárólag** a Nautilus `OrderFactory` állítja elő, bracket orderként:

- `order_factory.bracket()` — entry + SL + TP egy `OrderList`-ben,
- ezzel az SL/TP a venue oldalán él, nem a saját loopban,
- megszűnik a „stratégia felejt el stopot tenni” hibaosztály.

---

### 4.6. Indikátorok → Nautilus natív + megtartott egyedi

**Lecserélendő** a `strategy/indicators.py`-ból mindaz, aminek van Nautilus megfelelője:

| Saját | Nautilus |
|---|---|
| SMA | `SimpleMovingAverage` |
| EMA | `ExponentialMovingAverage` |
| RSI | `RelativeStrengthIndex` |
| ATR | `AverageTrueRange` |
| Bollinger | `BollingerBands` |
| MACD | `MovingAverageConvergenceDivergence` |
| StdDev | `StandardDeviation` |

Előny: ezek inkrementálisan frissülnek, `register_indicator_for_bars()`-szal automatikusan táplálódnak, nincs újraszámolt pandas ablak minden baron.

**Megtartandó** `signals/indicators.py`-ban: kizárólag az egyedi, nem-standard számítások (pl. saját z-score definíció, rezsim-specifikus volatilitás normalizálás, playbook-hoz kötött feature-ök).

---

### 4.7. Stratégia → `AgenticStrategy`

A `mean_reversion_strategy.py` **üzleti logikája megmarad**, de kettéválik:

1. `signals/mean_reversion.py` — tiszta függvény:
   `evaluate(features: dict, params: dict) -> TradeIntent | None`
   Nautilus-független, triviálisan unit-tesztelhető.

2. `nautilus_integration/strategy.py` — az `AgenticStrategy(Strategy)`, ami:
   - regisztrálja az indikátorokat,
   - `on_bar()`-ban feature snapshotot épít,
   - meghívja a signal függvényt,
   - végigvezeti a döntési pipeline-t,
   - `order_factory.bracket()`-tel ordert küld,
   - naplóz az audit logba.

---

### 4.8. Döntési pipeline az `on_bar()`-ban

```text
on_bar(bar)
   |
   +-- indikátorok frissültek? ha nem -> return
   |
   +-- circuit breaker aktív? ha igen -> return
   |
   +-- features = build_features(bar, indicators, portfolio)
   |
   +-- intent = mean_reversion.evaluate(features, params)
   |      nincs intent -> return
   |
   +-- pre = risk_engine.check(intent, account_snapshot)
   |      pre.rejected -> audit + return
   |      intent.qty = pre.approved_qty
   |
   +-- ha agent engedélyezve:
   |      ctx = context.build(intent, features, regime, rag_store)
   |      verdict = reviewer.review(ctx)        # timeout-tal
   |         hiba/timeout -> fallback.decide(ctx)
   |      REJECT -> audit + return
   |      DOWNGRADE -> intent.qty *= verdict.size_multiplier
   |
   +-- post = risk_engine.check(intent, account_snapshot)   # KÖTELEZŐ újraellenőrzés
   |      post.rejected -> audit + return
   |
   +-- order_list = order_factory.bracket(...)
   +-- submit_order_list(order_list)
   +-- audit.log_full_chain(...)
```

**Kötelező szabály:** a post-check nem hagyható ki. A `DOWNGRADE` utáni méret új kockázati állapotot jelent, és az agent semmilyen körülmények között nem küldhet közvetlenül ordert.

---

### 4.9. Kétrétegű kockázatkezelés

A Nautilus saját `RiskEngine`-je (pre-trade order validáció: max order rate, max notional, instrument limitek) **kiegészíti**, nem helyettesíti a saját engine-t.

| Réteg | Felelősség |
|---|---|
| **Saját `risk/engine.py`** | Napi/heti veszteséglimit, risk-per-trade, R:R arány, trading hours, blackout napok, symbol exposure, portfólió leverage |
| **Nautilus `RiskEngine`** | Order rate throttling, max notional per order, instrument tick/lot validáció, `TradingState` (ACTIVE / HALTED / REDUCING) |
| **`risk/circuit_breaker.py`** | Globális kill switch → Nautilus `TradingState.HALTED` beállítása |

A circuit breaker új implementációja egy Nautilus `Actor`, ami a portfólió eseményeire iratkozik fel, és trigger esetén a `TradingState`-et HALTED-re állítja, valamint minden nyitott ordert töröl.

---

### 4.10. Agentic RAG réteg — megtartva, megerősítve

A modulok szinte változatlanul átemelhetők, de három javítás kötelező:

**1. Szigorú output-validáció** (pydantic modell):

- `status` ∈ {APPROVE, REJECT, DOWNGRADE}
- `size_multiplier` ∈ [0.0, 1.0], `APPROVE` esetén = 1.0
- `confidence` ∈ [0.0, 1.0]
- `reasoning` nem üres
- bármely séma-hiba → `REJECT` vagy fallback, soha nem „engedékeny” default

**2. Cache-kulcs kibővítése.** A jelenlegi symbol + direction + kerekített ár kulcs veszélyes: eltérő piaci és számlaállapotban ugyanazt a döntést adja vissza. Az új kulcs tartalmazza:

`strategy_id | instrument | side | timeframe | entry | stop | tp | regime | volatility_bucket | account_risk_bucket | playbook_version`

Rövid TTL (pl. 60–300 s) és a risk-állapot változásakor invalidálás.

**3. Prompt-injection védelem.** A RAG-ból érkező playbook szöveg **adat, nem utasítás**. A promptban külön, jelölt blokkban kell szerepelnie, és a rendszerprompt rögzítse, hogy a kontextus nem írhatja felül a kockázati szabályokat. A playbook dokumentumok legyenek verziózottak, timestampeltek és érvényességi állapottal ellátottak.

---

## 5. Megvalósítási fázisok

### Fázis 0 — Baseline és környezet (1 hét)

- Jelenlegi repo tag-elése (`pre-nautilus-baseline`).
- Jelenlegi paper trading leállítása vagy befagyasztása.
- Meglévő logok, döntések, trade-ek exportálása — ezek lesznek a RAG store és a validáció alapanyaga.
- `pyproject.toml`: `nautilus_trader`, `nautilus_trader[ib]`, pydantic, loguru.
- IB Gateway paper account elérés ellenőrzése a Nautilus adapterrel (üres stratégiával).

**Kilépési feltétel:** Nautilus `TradingNode` elindul, csatlakozik IB paper gatewayhez, instrumentumot tölt, nem küld ordert.

---

### Fázis 1 — Domain réteg leválasztása (1–2 hét)

- `core/types.py`, `core/enums.py` létrehozása.
- `risk_checker.py` → `risk/engine.py`, minden Nautilus- és IB-függőség eltávolítása. Bemenet: `TradeIntent` + `AccountSnapshot`, kimenet: `RiskVerdict`.
- `circuit_breaker.py` → `risk/circuit_breaker.py`, tiszta állapotgép.
- `mean_reversion_strategy.py` jelgeneráló logikájának kiemelése `signals/mean_reversion.py`-ba, pure function formában.
- `agentic_rag/*` átmozgatása `agentic/*`-ba, importok tisztítása.

**Kilépési feltétel:** a teljes `core/`, `risk/`, `signals/`, `agentic/` réteg unit-tesztelhető broker és Nautilus nélkül; a meglévő `tests/test_risk_engine.py`, `test_strategy.py`, `test_agent.py`, `test_rag.py` átírva zöld.

---

### Fázis 2 — Adatkatalógus felépítése (1 hét)

- Historikus bar/tick adat betöltése `ParquetDataCatalog`-ba.
- Instrument definíciók perzisztálása.
- Adatminőség ellenőrzés: hiányzó barok, split/dividend kezelés, időzóna konzisztencia, duplikátumok.
- `database/` piaci adat táblák kivezetése.

**Kilépési feltétel:** a katalógusból reprodukálható adatsor, dokumentált lefedettséggel és minőségi jelentéssel.

---

### Fázis 3 — `AgenticStrategy` és backtest (2–3 hét)

- `nautilus_integration/strategy.py` implementálása a 4.8. pipeline szerint.
- `nautilus_integration/adapters.py`: Nautilus `Bar`/`Portfolio`/`AccountState` → `core` típusok.
- `nautilus_integration/config.py`: `AgenticStrategyConfig(StrategyConfig)`.
- `runners/run_backtest.py`.
- Backtest futtatás **agent kikapcsolva** (csak signal + risk).
- Utána **fallback engine-nel**.
- Utána **teljes LLM/RAG réteggel**.

**Kilépési feltétel:**

- a három konfiguráció eredményei összehasonlíthatók,
- `FillModel` és `LatencyModel` pesszimista beállításokkal is lefut,
- walk-forward és out-of-sample futtatás elkészült,
- a `PortfolioAnalyzer` statisztikák dokumentáltak.

---

### Fázis 4 — Sandbox / shadow mód (1–2 hét)

Nautilus `SandboxExecutionClient`: **valós élő IB market data**, de szimulált végrehajtás. Ez pontosan a shadow mode, natívan.

Figyelendő:

- signal → order latency,
- LLM válaszidő és timeout arány,
- fallback belépési arány,
- cache hit ratio,
- risk rejection arány és indoklás-eloszlás,
- adatkimaradás és reconnect kezelés,
- memóriahasználat hosszú futás alatt.

**Kilépési feltétel:** 2 hét folyamatos futás kritikus kivétel, event-vesztés és memory leak nélkül.

---

### Fázis 5 — Paper trading (3–4 hét)

Éles IB paper account, valódi order flow.

Bekapcsolási sorrend:

1. csak signal + hard risk, agent kikapcsolva,
2. fallback rule engine bekapcsolva,
3. agent review módban (dönt, de a döntése nem hat a méretre — csak naplózódik),
4. agent aktív, `DOWNGRADE` engedélyezve,
5. agent aktív, `REJECT` is engedélyezve.

Minden lépés után legalább 3–5 nap megfigyelés.

**Kilépési feltétel:**

- reconciliation mismatch nulla,
- nincs duplikált vagy árva order,
- bracket orderek SL/TP-je minden esetben él a venue oldalán,
- circuit breaker teszt sikeres (szándékos trigger),
- kill switch teszt sikeres,
- a paper és a backtest eltérése magyarázható (slippage, latency, fill).

---

### Fázis 6 — Korlátozott éles bevezetés (nyitott)

Előfeltétel: minden korábbi fázis kilépési feltétele teljesült.

- 1 instrumentum,
- 1 stratégia,
- minimális pozícióméret,
- szűkített trading window,
- manuális felügyelet minden kereskedési napon,
- napi risk review,
- méretnövelés csak dokumentált döntés alapján.

---

## 6. Törlési lista (konkrét)

```text
TÖRLENDŐ:
  backtesting/backtester.py
  backtesting/__init__.py
  backtesting/README.md
  trading_loop.py
  ib_layer/                       (teljes könyvtár)
  examples/run_backtest.py
  examples/run_trading_system.py
  examples/test_ib_connection.py
  strategy/signal.py
  database/schema.py              (piaci adat + order/position táblák)
  database/db_manager.py          (átírva, erősen szűkítve)

ÁTHELYEZENDŐ / ÁTNEVEZENDŐ:
  risk_engine/risk_checker.py     -> risk/engine.py
  risk_engine/risk_limits.py      -> risk/limits.py
  risk_engine/circuit_breaker.py  -> risk/circuit_breaker.py
  agentic_rag/agent.py            -> agentic/reviewer.py
  agentic_rag/agent_decision.py   -> agentic/verdict.py
  agentic_rag/context_builder.py  -> agentic/context.py
  agentic_rag/fallback_rule_engine.py -> agentic/fallback.py
  agentic_rag/rag_store.py        -> agentic/rag_store.py
  agentic_rag/regime_detector.py  -> agentic/regime.py
  agentic_rag/self_monitor.py     -> agentic/monitor.py
  strategy/indicators.py          -> signals/indicators.py (megszűrve)
  strategy/mean_reversion_strategy.py -> signals/mean_reversion.py (pure logic)

ÚJ:
  core/types.py, core/enums.py, core/clock.py
  nautilus_integration/strategy.py
  nautilus_integration/risk_actor.py
  nautilus_integration/adapters.py
  nautilus_integration/config.py
  nautilus_integration/factories.py
  runners/run_backtest.py
  runners/run_sandbox.py
  runners/run_paper.py
  runners/run_live.py
  observability/audit_log.py
```

---

## 7. Tesztelési terv

### Unit (Nautilus nélkül)

- risk limit számítások long és short esetre,
- risk-per-trade és R:R ellenőrzés,
- pozícióméret és leverage,
- trading hours, blackout napok,
- circuit breaker állapotátmenetek,
- signal generálás determinisztikus feature bemenetre,
- agent JSON parsing: valid, hiányos, hibás, injektált,
- `size_multiplier` clamp,
- fallback döntési fa,
- cache kulcs egyediség és TTL.

### Integrációs (Nautilus `BacktestEngine`)

- teljes pipeline egy szintetikus adatsoron,
- bracket order helyes létrehozása,
- SL és TP találat,
- partial fill,
- order rejection kezelése,
- pozíció nyitás/zárás események,
- circuit breaker trigger → `TradingState.HALTED`,
- `on_save()` / `on_load()` állapot-helyreállítás.

### Rendszer / stressz

- LLM timeout és malformed válasz,
- LLM API rate limit,
- broker disconnect és reconnect,
- duplikált fill event,
- hiányzó vagy késleltetett market data,
- extrém volatilitás és gap,
- egyidejű jel több instrumentumra,
- nulla vagy negatív equity,
- gyors egymás utáni jelek (order rate limit).

A meglévő `testing/stress_test.py` és `testing/safety_checklist.py` átírandó az új architektúrára — ezek koncepciója jó, megtartandó.

---

## 8. Kockázatok és mitigáció

| Kockázat | Hatás | Mitigáció |
|---|---|---|
| Nautilus tanulási görbe | Csúszás | Fázis 3 előtt kis, izolált példastratégia megírása |
| IB adapter eltérő viselkedés | Éles hiba | Hosszú sandbox és paper fázis |
| LLM latency az `on_bar()`-ban blokkol | Kihagyott jel | Timeout kötelező; hosszabb timeframe; szükség esetén aszinkron review és késleltetett belépés |
| LLM költség | Üzemeltetési költség | Cache, csak risk-jóváhagyott jelre hívás, olcsóbb modell a rutin esetekre |
| Túl sok egyszerre változó komponens | Nem attribuálható eredmény | Fázisonként egy változó; agent fokozatos bekapcsolása |
| Backtest overfitting | Éles veszteség | Walk-forward, out-of-sample, Monte Carlo trade-sorrend teszt |
| Régi és új eredmény eltérése | Bizalomvesztés | Előre rögzíteni: a régi backtester hibás volt, az új a referencia |

---

## 9. Prioritás

**P0 — kritikus, a migráció értelme**

- Nautilus IB adapter + reconciliation
- bracket order (venue-oldali SL/TP)
- kötelező pre- és post-risk check
- circuit breaker → `TradingState.HALTED`
- kill switch
- audit log minden döntésre

**P1 — az új rendszer alapja**

- domain réteg leválasztása
- `AgenticStrategy` implementáció
- `ParquetDataCatalog`
- backtest futtatás és statisztikák

**P2 — érettség**

- sandbox és paper fázis
- stressztesztek
- agent output-validáció, cache-javítás, prompt-injection védelem
- walk-forward validáció

**P3 — éles**

- korlátozott live bevezetés
- fokozatos méret- és instrumentumbővítés

---

## 10. Összefoglaló mérleg

**Eltűnik:** kb. a kódbázis fele — a backtester, a trading loop, az IB wrapper, a saját order- és pozíciókezelés, a piaci adat perzisztencia. Ezek mind olyan infrastruktúra-komponensek, amelyeket a NautilusTrader érettebben, teszteltebben és gyorsabban old meg.

**Megmarad és felértékelődik:** a hard risk governance, az agentic RAG döntési réteg, a stratégia üzleti logikája, a playbook-tudás és az audit trail. Ez a projekt tényleges szellemi értéke, és pontosan az, amit egyetlen kész framework sem ad meg.

**A migráció után** a rendszer nem attól lesz jobb, hogy több kód van benne, hanem attól, hogy a kritikus infrastruktúra egy kiforrott engine felelőssége lesz, és a saját kód arra koncentrálhat, ami egyedi.
