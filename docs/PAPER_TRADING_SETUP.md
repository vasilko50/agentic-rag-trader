# Paper Trading Beállítás - Részletes Útmutató

## A Probléma

Ha be vagy jelentkezve az IB webes felületén a paper trading accountba, de a trading rendszer nem azt használja, akkor valószínűleg a **TWS vagy IB Gateway** nem a paper trading módban fut.

## Megoldás

### 1. TWS Paper Trading Beállítása

#### Opció A: TWS Paper Trading Indítása

1. **Indítsd el a TWS-t**
2. **Bejelentkezéskor** válaszd a **"Paper Trading"** opciót
3. Vagy a TWS indításakor válaszd: **"Login to Paper Trading Account"**

#### Opció B: IB Gateway Paper Trading

1. **Indítsd el az IB Gateway-t**
2. **Bejelentkezéskor** válaszd a **"Paper Trading"** opciót
3. A Gateway automatikusan a paper trading porton (7497) fog futni

### 2. Ellenőrzés - Paper Trading Módban Vagy?

**TWS-ben:**
- A felső sávban látnod kell: **"Paper Trading"** vagy **"Demo"** feliratot
- Az account neve valami ilyesmi: **"DU"** vagy **"Paper"** előtaggal

**IB Gateway-ben:**
- A Gateway ablakban látnod kell: **"Paper Trading"** feliratot
- A port automatikusan **7497** lesz

### 3. Trading Rendszer Beállítása

A `config.yaml` fájlban ellenőrizd:

```yaml
mode: paper  # paper | live

ib:
  host: 127.0.0.1
  port: 7497  # 7497 for paper, 7496 for live
  client_id: 1
```

**Fontos:**
- `mode: paper` - Paper trading mód
- `port: 7497` - Paper trading port (7496 live trading)

### 4. TWS API Beállítások

1. **TWS-ben:**
   - Menj: **Configure → API → Settings**
   - Engedélyezd: **"Enable ActiveX and Socket Clients"**
   - **Port**: 7497 (paper) vagy 7496 (live)
   - **Trusted IPs**: Add hozzá: `127.0.0.1`

2. **IB Gateway-ben:**
   - Ugyanezek a beállítások
   - A port automatikusan 7497 lesz paper trading esetén

### 5. Ellenőrzés - Melyik Accounttal Dolgozik?

**TWS-ben nézd meg:**
- A bal oldali panelben az account nevet
- Paper trading esetén: **"DU"** vagy **"Paper"** előtag
- Live trading esetén: valódi account szám

**Webes felületen:**
- Paper trading: külön paper trading dashboard
- Live trading: valódi account dashboard

### 6. Gyakori Hibák

#### Hiba 1: TWS Live Módban Fut
**Megoldás:** Jelentkezz ki és jelentkezz be paper trading módban.

#### Hiba 2: Rossz Port
**Megoldás:** Ellenőrizd a `config.yaml`-ban a portot (7497 paper, 7496 live).

#### Hiba 3: API Nincs Engedélyezve
**Megoldás:** Engedélyezd a TWS/Gateway API beállításaiban.

#### Hiba 4: Több TWS Példány
**Megoldás:** Zárj be minden TWS/Gateway példányt, majd indítsd újra csak a paper trading módban.

## Tesztelés

### 1. Ellenőrizd a TWS-t

Indítsd el a TWS-t paper trading módban, és nézd meg:
- Van-e "Paper Trading" felirat?
- Melyik accounttal vagy bejelentkezve?

### 2. Ellenőrizd a Portot

A TWS-ben:
- Configure → API → Settings
- Nézd meg a portot (7497 kell legyen paper trading esetén)

### 3. Teszteld a Kapcsolatot

Indítsd el a trading rendszert:
```bash
python orchestrator/main.py
```

A logokban látnod kell:
```
Connected to IB Paper Trading
```

Ha ezt látod: **"Mock mode"**, akkor a TWS/Gateway nincs elindítva vagy nincs kapcsolat.

## Fontos Megjegyzések

⚠️ **A webes felület és a TWS/Gateway külön dolgozik!**

- A webes felületen bejelentkezve a paper trading accountba **NEM** jelenti azt, hogy a TWS is paper trading módban fut
- A TWS-t **külön** kell paper trading módban indítani
- A trading rendszer a **TWS/Gateway**-hez kapcsolódik, nem a webes felülethez

## Összefoglalás

1. ✅ Indítsd el a **TWS-t vagy IB Gateway-t** paper trading módban
2. ✅ Engedélyezd az **API kapcsolatot** (port 7497)
3. ✅ Ellenőrizd a `config.yaml`-ban: `mode: paper` és `port: 7497`
4. ✅ Indítsd el a trading rendszert
5. ✅ Ellenőrizd a logokban: "Paper Trading" vagy "Mock mode"

Ha még mindig nem működik, ellenőrizd, hogy:
- A TWS/Gateway fut-e?
- A port helyes-e (7497)?
- Az API engedélyezve van-e?

