# Dashboard Működés Összefoglaló

## 📊 Dashboard Áttekintés

A dashboard egy **Streamlit-alapú valós idejű monitoring felület**, amely a trading rendszer teljesítményét és állapotát jeleníti meg.

**URL**: http://localhost:8501

## 🔄 Működési Folyamat

### 1. Inicializálás

```
┌─────────────────────────────────────┐
│  Streamlit App Start                 │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Config Betöltés                     │
│  - config.yaml olvasás               │
│  - Paper/Live mode ellenőrzés        │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Database Inicializálás               │
│  - DatabaseManager létrehozás        │
│  - Health check                      │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Adatok Betöltése (Cache-elt)        │
│  - Trades (5s TTL)                   │
│  - Snapshots (5s TTL)                │
│  - Agent Decisions (5s TTL)          │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Metrikák Számítása                  │
│  - Equity, P&L, Win Rate             │
│  - Agent Statistics                  │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┐
│  Grafikonok Renderelése              │
│  - Equity Chart                      │
│  - P&L Distribution                  │
└──────────────┬──────────────────────┘
               │
┌──────────────▼──────────────────────┘
│  UI Megjelenítés                     │
└─────────────────────────────────────┘
```

### 2. Adatbetöltési Folyamat

#### Cache Mechanizmus

```python
@st.cache_data(ttl=5, show_spinner=False, hash_funcs={DatabaseManager: id})
def load_trades(_db_manager, days):
    # Adatbázis lekérdezés
    # Timezone konverzió
    # DataFrame létrehozás
    return df
```

**Cache működés:**
- **TTL**: 5 másodperc
- **Hash**: DatabaseManager ID + paraméterek
- **Invalidation**: Automatikus TTL után
- **Storage**: Streamlit memória cache

#### Adatbázis Lekérdezések

1. **Trades Query**:
   ```sql
   SELECT * FROM trades 
   WHERE timestamp >= :start_date 
   ORDER BY timestamp DESC
   ```

2. **Snapshots Query**:
   ```sql
   SELECT * FROM account_snapshots 
   WHERE timestamp >= :start_time 
   ORDER BY timestamp ASC
   ```

3. **Decisions Query**:
   ```sql
   SELECT * FROM agent_decisions 
   WHERE timestamp >= :start_date 
   ORDER BY timestamp DESC
   ```

### 3. Metrikák Számítása

#### Current Equity

**Logika:**
```
IF snapshots_df not empty:
    base_equity = snapshots_df["equity"].iloc[0]  # Első snapshot
ELSE:
    base_equity = 1000000.0  # Default $1M

IF trades_df not empty:
    today_trades = filter mai trade-ek
    daily_pnl_from_trades = today_trades["pnl"].sum()
    current_equity = base_equity + daily_pnl_from_trades
ELSE IF snapshots_df not empty:
    current_equity = snapshots_df["equity"].iloc[-1]  # Utolsó snapshot
ELSE:
    current_equity = base_equity
```

**Probléma**: 
- Az első snapshot equity-ja + mai trade-ek P&L-ja nem feltétlenül pontos
- Jobb lenne: utolsó snapshot equity + mai trade-ek P&L

#### Daily P&L

**Logika:**
```
IF trades_df not empty:
    today_trades = filter mai trade-ek
    IF today_trades not empty:
        daily_pnl = today_trades["pnl"].sum()
    ELSE IF snapshots_df not empty:
        daily_pnl = snapshots_df["daily_pnl"].iloc[-1]
    ELSE:
        daily_pnl = 0.0
ELSE IF snapshots_df not empty:
    daily_pnl = snapshots_df["daily_pnl"].iloc[-1]
ELSE:
    daily_pnl = 0.0
```

**Probléma**: 
- Két különböző forrás (trade-ek vs snapshot)
- Konzisztencia hiány

#### Win Rate

**Logika:**
```
total_trades = len(trades_df)
winning_trades = len(trades_df[trades_df["pnl"] > 0])
win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0
```

**Jó**: Egyszerű és helyes.

### 4. Grafikonok

#### Equity Chart

**Plotly konfiguráció:**
- **Trace 1**: Equity (kék vonal, Y1 tengely)
- **Trace 2**: Daily P&L (zöld/piros, Y2 tengely)
- **Layout**: Dual Y-axis, hover mode unified

**Probléma**: 
- Daily P&L színezés csak utolsó érték alapján
- Ha nincs adat, csak warning (nem üres chart)

#### P&L Distribution

**Plotly konfiguráció:**
- **Histogram**: 20 bin, light blue
- **VLine**: Break-even (piros, szaggatott)

**Jó**: Egyszerű és informatív.

### 5. Agent Statistics

#### Metrikák:

1. **Approval Rate**: `APPROVE / total * 100`
2. **Rejection Rate**: `REJECT / total * 100`
3. **Avg Latency**: `latency_ms.mean()`

**Hiányzó**: 
- Downgrade rate
- Confidence átlag
- Token usage statisztikák

#### Agent Activity

**Logika:**
```
cutoff_time = now - 1 hour
recent_decisions = decisions_df[decisions_df["timestamp"] >= cutoff_time]
IF len(recent_decisions) > 0:
    display: "{count} decisions/hour"
ELSE:
    display: "Inactive"
```

**Probléma**: 
- Többszöri timezone konverzió
- "Inactive" lehet, hogy csak nincs adat

### 6. System Health

#### Metrikák:

1. **Database**: `db_manager.health_check()` ✅/❌
2. **Trading Loop**: Mindig "🟢 Running" ❌ (nem valós!)
3. **Agent Activity**: Utolsó óra döntések száma

**Kritikus Probléma**: 
- Trading Loop státusz **nem valós ellenőrzés**
- Mindig "Running"-ot mutat, függetlenül a valós állapottól

## ⚠️ Azonosított Problémák

### 1. Kritikus Problémák

#### 🔴 Trading Loop Státusz Hamis

**Hely**: `dashboard.py:466`

```python
st.metric("Trading Loop", "🟢 Running" if True else "🔴 Stopped")
```

**Probléma**: Mindig `True`, tehát mindig "Running"-ot mutat.

**Javaslat**: 
- Valós process ellenőrzés
- Heartbeat file ellenőrzés
- Vagy távolítsd el, ha nem működik

#### 🔴 Equity Számítás Pontatlan

**Hely**: `dashboard.py:320-339`

**Probléma**: 
- Első snapshot equity + mai trade-ek P&L nem pontos
- Default $1M ha nincs snapshot

**Javaslat**: 
```python
# Jobb logika:
if not snapshots_df.empty:
    base_equity = snapshots_df["equity"].iloc[-1]  # Utolsó snapshot
else:
    # Számítsd ki az összes trade-ből
    if not trades_df.empty:
        base_equity = 100000  # Initial capital
        base_equity += trades_df["pnl"].sum()
    else:
        base_equity = 100000  # Default
```

### 2. Fontos Problémák

#### 🟡 Auto-Refresh Blokkol

**Hely**: `dashboard.py:293-297`

```python
if auto_refresh:
    import time
    time.sleep(5)  # Blokkolja a UI-t!
    st.rerun()
```

**Probléma**: `time.sleep(5)` blokkolja a Streamlit UI-t.

**Javaslat**: 
```python
# Jobb megoldás:
if auto_refresh:
    st.rerun()  # Streamlit automatikusan kezeli
    # Vagy használj st.empty() container-t
```

#### 🟡 Timezone Kezelés Túlzott

**Hely**: Több helyen (pl. `dashboard.py:305-312`, `476-484`)

**Probléma**: Többszöri timezone konverzió ugyanarra az adatra.

**Javaslat**: 
- Egyetlen konverziós pont az adatbetöltésnél
- Helper függvény a timezone kezeléshez

#### 🟡 Daily P&L Konzisztencia

**Hely**: `dashboard.py:342-358`

**Probléma**: Két különböző forrás (trade-ek vs snapshot).

**Javaslat**: 
- Mindig snapshot daily_pnl-t használj
- Vagy mindig trade-ekből számítsd

#### 🟡 Cache TTL és Auto-Refresh Konfliktus

**Probléma**: 
- Cache TTL: 5s
- Auto-refresh: 5s
- Lehet, hogy a cache még nem frissült

**Javaslat**: 
- Cache TTL: 3s
- Auto-refresh: 5s
- Vagy manuális cache clear gomb

### 3. Kisebb Problémák

#### 🟢 Reasoning Truncation

**Hely**: `dashboard.py:145`

```python
"reasoning": decision.reasoning[:100] if decision.reasoning else ""
```

**Probléma**: Csak első 100 karakter.

**Javaslat**: 
- Tooltip vagy expandable részlet
- Vagy teljes reasoning másik oszlopban

#### 🟢 Test Data Warning

**Hely**: `dashboard.py:392-395`

**Jó**: Test adatok detektálása és figyelmeztetés.

#### 🟢 Exit Price Formatting

**Hely**: `dashboard.py:404-407`

**Jó**: NaN kezelés "N/A"-val.

## 📈 Teljesítmény

### Cache Használat

- **TTL**: 5 másodperc
- **Eredmény**: Gyorsabb betöltés, kevesebb DB lekérdezés
- **Trade-off**: 5 másodperces késleltetés az adatokban

### Adatbázis Optimalizálás

- **Indexek**: Timestamp indexek használata ✅
- **Filtering**: Date range filtering (hatékony) ✅
- **Session management**: Context manager ✅

### Grafikonok

- **Plotly**: Interaktív, de nehezebb mint matplotlib
- **Renderelés**: Kliens oldali (böngésző)
- **Teljesítmény**: Jó kis/kozepes adatmennyiséghez

## 🔒 Biztonság

### Adatbázis Hozzáférés

- ✅ **Session management**: Context manager
- ✅ **SQL Injection**: SQLAlchemy ORM (biztonságos)
- ✅ **Error exposure**: Hibaüzenetek nem mutatnak érzékeny adatot

### Konfiguráció

- ✅ **Config betöltés**: Try-except, fallback
- ✅ **Database path**: Konfigurációból vagy default

## 💡 Javasolt Javítások Prioritás Szerint

### 1. Kritikus (Azonnal)

1. **Trading Loop Státusz** - Valós ellenőrzés implementálása
2. **Equity Számítás** - Logika javítása

### 2. Fontos (Rövid távon)

3. **Auto-Refresh** - Non-blocking megoldás
4. **Daily P&L Konzisztencia** - Egyetlen forrás használata
5. **Timezone Kezelés** - Egyszerűsítés

### 3. Javítás (Közép távon)

6. **Cache TTL** - Optimalizálás
7. **Agent Statistics** - További metrikák (downgrade rate, stb.)
8. **Error Handling** - Részletesebb hibaüzenetek

## 🧪 Tesztelési Javaslatok

1. **Empty database**: Üres adatbázis kezelése
2. **Timezone edge cases**: Különböző timezone-ok
3. **Large datasets**: Nagy adatmennyiség (1000+ trade)
4. **Concurrent access**: Több felhasználó egyszerre
5. **Database errors**: Adatbázis kapcsolat megszakítás
6. **Cache invalidation**: Cache frissítés tesztelése
7. **Auto-refresh**: Auto-refresh működés tesztelése
8. **Real-time updates**: Valós idejű adatfrissítés

## 📝 Összefoglalás

### Erősségek ✅

- Jó cache mechanizmus
- Timezone kezelés (bár túlzott)
- Error handling
- Interaktív grafikonok
- Szűrők
- Clean UI

### Gyengeségek ❌

- Trading Loop státusz nem valós
- Auto-refresh blokkol
- Equity számítás pontatlan
- Timezone túlzott
- Cache/Refresh konfliktus
- Daily P&L konzisztencia

### Következő Lépések

1. Trading Loop státusz javítása
2. Equity számítás logika javítása
3. Auto-refresh non-blocking megoldás
4. Timezone kezelés egyszerűsítése
5. Tesztelés különböző scenáriókon
