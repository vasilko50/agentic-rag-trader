# 🚀 Gyors Indítási Útmutató

## Előfeltételek

1. **Python 3.10+ telepítve**
2. **Függőségek telepítve**: `pip install -r requirements.txt`
3. **Config fájl**: `config.yaml` létezik és be van állítva

## Indítási Lépések

### 1. Első Telepítés (Csak egyszer)

```bash
# Telepítés és beállítás
python deployment/deploy.py
```

Ez létrehozza a szükséges mappákat, ellenőrzi a függőségeket, és beállítja az adatbázist.

### 2. Safety Checklist (Ajánlott)

```bash
# Ellenőrzi, hogy minden rendben van-e
python testing/safety_checklist.py
```

### 3. Trading Rendszer Indítása

#### Opció A: Közvetlenül

```bash
python orchestrator/main.py
```

#### Opció B: Példa scripttel

```bash
python examples/run_trading_system.py
```

### 4. Dashboard Indítása (Másik terminálban)

```bash
python examples/run_dashboard.py
```

Vagy közvetlenül:
```bash
streamlit run monitoring/dashboard.py
```

A dashboard elérhető lesz: http://localhost:8501

## Fontos Megjegyzések

### IB Kapcsolat

- **Ha van IB TWS/Gateway**: Indítsd el, és engedélyezd az API kapcsolatot
- **Ha nincs IB**: A rendszer mock módban fut (teszteléshez)

### Paper Trading Mód

A rendszer alapértelmezetten **paper trading** módban fut, ami azt jelenti, hogy nincs valódi pénz kockázata.

### Leállítás

A trading rendszer leállításához:
- Nyomj **Ctrl+C** a terminálban
- A rendszer szépen leáll, bezárja a pozíciókat és lekapcsolódik

## Hibaelhárítás

### "Config not found" hiba

Ellenőrizd, hogy létezik-e a `config.yaml` fájl:
```bash
ls config.yaml
```

### "Database error" hiba

Futtasd újra a deployment scriptet:
```bash
python deployment/deploy.py
```

### "Module not found" hiba

Telepítsd a függőségeket:
```bash
pip install -r requirements.txt
```

## További Hasznos Parancsok

### Napi Jelentés Generálása

```bash
python monitoring/daily_report.py
```

### Stress Teszt Futtatása

```bash
python testing/stress_test.py
```

## További Információ

- **Teljes dokumentáció**: `README.md`
- **Deployment útmutató**: `docs/DEPLOYMENT.md`
- **Biztonsági útmutató**: `docs/SECURITY.md`

