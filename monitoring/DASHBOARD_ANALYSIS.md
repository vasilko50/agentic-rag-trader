# Dashboard Működés Részletes Elemzése

## Áttekintés

A dashboard egy Streamlit-alapú valós idejű monitoring felület, amely a trading rendszer állapotát és teljesítményét jeleníti meg.

## Architektúra

### 1. Adatbetöltési Réteg

#### Cache Mechanizmus

A dashboard **Streamlit cache-tel** (`@st.cache_data`) optimalizálja az adatbetöltést:

```python
@st.cache_data(ttl=5, show_spinner=False, hash_funcs={DatabaseManager: id})
def load_trades(_db_manager: DatabaseManager, days: int = 1) -> pd.DataFrame:
```

**Jellemzők:**
- **TTL (Time To Live)**: 5 másodperc - az adatok 5 másodpercenként frissülnek
- **Hash functions**: `DatabaseManager` objektum ID alapján cache-el
- **No spinner**: Nem mutat loading spinner-t (gyorsabb UX)

**Probléma**: A cache TTL 5 másodperc, de az auto-refresh 5 másodpercet vár, így lehet, hogy a cache még nem frissült.

#### Adatbetöltési Függvények

**1. `load_trades()`** - Trade-ek betöltése
- **Input**: `days` paraméter (1-30 nap)
- **Query**: `Trade.timestamp >= start_date`
- **Rendezés**: `timestamp DESC` (legfrissebb először)
- **Timezone kezelés**: UTC-re konvertálás
- **Visszatérés**: DataFrame columns: timestamp, symbol, direction, entry_price, exit_price, size, pnl, strategy, agent_status, agent_confidence, risk_reward_ratio

**2. `load_account_snapshots()`** - Számla pillanatképek
- **Input**: `hours` paraméter (1-168 óra)
- **Query**: `AccountSnapshot.timestamp >= start_time`
- **Rendezés**: `timestamp ASC` (időrendben)
- **Visszatérés**: DataFrame columns: timestamp, equity, cash, margin_used, daily_pnl, open_positions

**3. `load_agent_decisions()`** - Agent döntések
- **Input**: `days` paraméter
- **Query**: `AgentDecision.timestamp >= start_date`
- **Rendezés**: `timestamp DESC`
- **Visszatérés**: DataFrame columns: timestamp, status, reasoning (első 100 karakter), llm_model, tokens_used, latency_ms

### 2. Timezone Kezelés

A dashboard **komplex timezone kezelést** használ, mert a Streamlit cache és pandas timezone kezelése problémás lehet.

**Timezone konverziós lánc:**

1. **Adatbázisból betöltés**: Timestamp lehet timezone-naive vagy timezone-aware
2. **Ellenőrzés**: `timestamp.tzinfo is None` ellenőrzés
3. **Konverzió**: `timestamp.replace(tzinfo=timezone.utc)` ha naive
4. **DataFrame konverzió**: `pd.to_datetime().dt.tz_localize(timezone.utc)` ha szükséges
5. **Dupla ellenőrzés**: Többszöri timezone ellenőrzés a `load_agent_decisions()`-ben

**Probléma**: Túlzott timezone kezelés - többszöri konverzió ugyanarra az adatra.

### 3. Főbb Metrikák Számítása

#### Current Equity

```python
# 1. Alap equity: első snapshot vagy default ($1M)
base_equity = snapshots_df["equity"].iloc[0] if not snapshots_df.empty else 1000000.0

# 2. Mai trade-ek P&L-ja
today_trades = trades_df[trades_df["timestamp"].dt.date == today]
daily_pnl_from_trades = today_trades["pnl"].sum()

# 3. Jelenlegi equity
current_equity = base_equity + daily_pnl_from_trades
```

**Probléma**: 
- Ha nincs snapshot, default $1M-t használ (nem reális)
- A mai trade-ek P&L-ja hozzáadódik az első snapshot equity-jához, ami lehet, hogy nem mai dátumú

#### Daily P&L

```python
# 1. Mai trade-ek P&L-ja
today_trades = trades_df[trades_df["timestamp"].dt.date == today]
daily_pnl = today_trades["pnl"].sum()

# 2. Fallback: utolsó snapshot daily_pnl
if daily_pnl == 0 and not snapshots_df.empty:
    daily_pnl = snapshots_df["daily_pnl"].iloc[-1]
```

**Probléma**: 
- Ha nincs mai trade, az utolsó snapshot daily_pnl-jét használja, ami lehet, hogy nem mai

#### Win Rate

```python
total_trades = len(trades_df)
winning_trades = len(trades_df[trades_df["pnl"] > 0])
win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0
```

**Jó**: Egyszerű és helyes számítás.

### 4. Grafikonok

#### Equity Chart (`plot_equity_chart()`)

**Funkciók:**
- Equity görbe (kék vonal)
- Daily P&L görbe (zöld/piros, második Y tengely)
- Dual Y-axis: Equity bal, P&L jobb
- Hover mode: unified (egységes tooltip)

**Probléma**: 
- Ha nincs snapshot, csak warning-ot mutat, nem üres chart-ot
- A daily P&L színezés csak az utolsó érték alapján történik

#### P&L Distribution (`plot_pnl_distribution()`)

**Funkciók:**
- Histogram 20 bin-nel
- Break-even vonal (piros, szaggatott)
- Light blue szín

**Jó**: Egyszerű és informatív.

### 5. Agent Statistics

#### Metrikák:

1. **Approval Rate**: `APPROVE` döntések / összes döntés
2. **Rejection Rate**: `REJECT` döntések / összes döntés
3. **Avg Latency**: Átlagos késleltetés milliszekundumban

**Probléma**: 
- Nincs `DOWNGRADE` rate számítás
- A reasoning csak első 100 karakter (lehet, hogy nem elég)

#### Agent Activity

```python
cutoff_time = pd.Timestamp.now(tz=timezone.utc) - timedelta(hours=1)
recent_decisions = decisions_df[decisions_df["timestamp"] >= cutoff_time]
```

**Probléma**: 
- Többszöri timezone konverzió ugyanarra az adatra
- Ha nincs adat, "Inactive" - de lehet, hogy csak nincs adat az utolsó órában

### 6. System Health

**Metrikák:**
- **Database**: Health check alapján ✅/❌
- **Trading Loop**: Mindig "🟢 Running" (nem valós ellenőrzés!)
- **Agent Activity**: Utolsó óra döntések száma

**Probléma**: 
- Trading Loop státusz nem valós - mindig "Running"-ot mutat
- Nincs valós trading loop ellenőrzés (pl. process check, heartbeat)

### 7. Auto-Refresh Mechanizmus

```python
auto_refresh = st.sidebar.checkbox("Auto-refresh (5s)", value=False)
if auto_refresh:
    import time
    time.sleep(5)
    st.rerun()
```

**Probléma**: 
- `time.sleep(5)` blokkolja a UI-t
- Jobb lenne `st.rerun()` időzített hívása vagy `st.empty()` használata
- A cache TTL is 5 másodperc, így lehet, hogy nem frissül

## Főbb Problémák és Javaslatok

### 1. Timezone Kezelés Túlzott

**Probléma**: Többszöri timezone konverzió ugyanarra az adatra.

**Javaslat**: 
- Egyetlen konverziós pont az adatbetöltésnél
- Helper függvény a timezone kezeléshez

### 2. Equity Számítás Pontatlan

**Probléma**: 
- Default $1M ha nincs snapshot
- Mai trade-ek P&L-ja hozzáadódik régi snapshot-hoz

**Javaslat**: 
- Használd az utolsó snapshot equity-ját
- Vagy számítsd ki a teljes P&L-t az összes trade-ből

### 3. Trading Loop Státusz Hamis

**Probléma**: Mindig "Running"-ot mutat.

**Javaslat**: 
- Valós ellenőrzés (pl. process check, heartbeat file, API endpoint)
- Vagy távolítsd el, ha nem működik

### 4. Auto-Refresh Blokkol

**Probléma**: `time.sleep(5)` blokkolja a UI-t.

**Javaslat**: 
- Használj `st.rerun()` időzített hívást
- Vagy `st.empty()` container-t refresh-hez

### 5. Cache és Refresh Konfliktus

**Probléma**: Cache TTL 5s, auto-refresh is 5s.

**Javaslat**: 
- Cache TTL: 3s
- Auto-refresh: 5s
- Vagy manuális cache clear gomb

### 6. Daily P&L Számítás

**Probléma**: 
- Mai trade-ek P&L-ja vs snapshot daily_pnl
- Konzisztencia hiány

**Javaslat**: 
- Mindig snapshot daily_pnl-t használj
- Vagy mindig trade-ekből számítsd

### 7. Error Handling

**Jó**: 
- Try-except blokkok az adatbetöltésnél
- `st.error()` hibaüzenetek
- Empty DataFrame visszatérés hiba esetén

**Javaslat**: 
- Részletesebb hibaüzenetek
- Retry logika adatbázis hibákhoz

## Teljesítmény

### Cache Használat

- **TTL**: 5 másodperc
- **Hash functions**: DatabaseManager ID alapján
- **Eredmény**: Gyorsabb betöltés, kevesebb adatbázis lekérdezés

### Adatbázis Lekérdezések

- **3 fő lekérdezés**: Trades, Snapshots, Decisions
- **Indexek**: Timestamp indexek használata (gyors)
- **Filtering**: Date range filtering (hatékony)

### Grafikonok

- **Plotly**: Interaktív, de nehezebb mint matplotlib
- **Renderelés**: Kliens oldali (böngésző)
- **Teljesítmény**: Jó kis/kozepes adatmennyiséghez

## Biztonság

### Adatbázis Hozzáférés

- **Session management**: Context manager használata ✅
- **SQL Injection**: SQLAlchemy ORM (biztonságos) ✅
- **Error exposure**: Hibaüzenetek nem mutatnak érzékeny adatot ✅

### Konfiguráció

- **Config betöltés**: Try-except, fallback ✅
- **Database path**: Konfigurációból vagy default ✅

## Használhatóság

### UI/UX

- **Layout**: Wide layout (jó nagy képernyőkhöz)
- **Sidebar**: Szűrők és beállítások
- **Metrikák**: 4 oszlopos elrendezés
- **Grafikonok**: 2 oszlopos elrendezés
- **Táblázatok**: Formázott, olvasható

### Interaktivitás

- **Szűrők**: Days, Hours slider-ek
- **Auto-refresh**: Checkbox (de blokkol)
- **Grafikonok**: Plotly interaktív (zoom, pan, hover)

## Tesztelési Javaslatok

1. **Empty database**: Üres adatbázis kezelése
2. **Timezone edge cases**: Különböző timezone-ok
3. **Large datasets**: Nagy adatmennyiség (1000+ trade)
4. **Concurrent access**: Több felhasználó egyszerre
5. **Database errors**: Adatbázis kapcsolat megszakítás
6. **Cache invalidation**: Cache frissítés tesztelése

## Összefoglalás

### Erősségek

✅ **Jó cache mechanizmus** - Gyors betöltés
✅ **Timezone kezelés** - Bár túlzott, de működik
✅ **Error handling** - Try-except blokkok
✅ **Interaktív grafikonok** - Plotly használata
✅ **Szűrők** - Napok/órák szerinti szűrés
✅ **Clean UI** - Jól strukturált, olvasható

### Gyengeségek

❌ **Trading Loop státusz** - Nem valós ellenőrzés
❌ **Auto-refresh blokkol** - `time.sleep()` használata
❌ **Equity számítás** - Pontatlan logika
❌ **Timezone túlzott** - Többszöri konverzió
❌ **Cache/Refresh konfliktus** - Ugyanaz a TTL
❌ **Daily P&L konzisztencia** - Két különböző forrás

### Prioritásos Javítások

1. **Trading Loop státusz** - Valós ellenőrzés implementálása
2. **Equity számítás** - Logika javítása
3. **Auto-refresh** - Non-blocking megoldás
4. **Timezone kezelés** - Egyszerűsítés
5. **Cache TTL** - Optimalizálás
