# Monitoring Modul

A Monitoring modul felelős a trading rendszer valós idejű monitoringjáért és jelentéskészítésért.

## Áttekintés

A Monitoring modul két fő komponensből áll:
- **Dashboard**: Streamlit-alapú valós idejű dashboard
- **DailyReport**: Napi jelentés generálás

## Fő Komponensek

### 1. Dashboard (`dashboard.py`)

Streamlit-alapú valós idejű dashboard a trading rendszer monitoringjához.

#### Főbb funkciók:

- **Key metrics**: Equity, P&L, win rate, pozíciók
- **Account equity chart**: Equity görbe napi P&L-lel
- **P&L distribution**: P&L eloszlás histogram
- **Recent trades table**: Utolsó trade-ek agent indoklással
- **Agent statistics**: Approval rate, rejection rate, latency
- **System health**: Rendszer állapot monitoring

#### Használat:

```bash
# Dashboard indítása
python examples/run_dashboard.py

# Vagy közvetlenül
streamlit run monitoring/dashboard.py
```

Dashboard elérhető: http://localhost:8501

#### Főbb metrikák:

- **Account Equity**: Jelenlegi számla equity
- **Daily P&L**: Napi profit/loss
- **Total P&L**: Összes profit/loss
- **Win Rate**: Nyertes trade-ek aránya
- **Open Positions**: Nyitott pozíciók száma
- **Agent Approval Rate**: Agent jóváhagyási arány
- **Agent Rejection Rate**: Agent elutasítási arány

### 2. DailyReport (`daily_report.py`)

Napi jelentés generálás markdown formátumban.

#### Főbb funkciók:

- **Performance summary**: Teljesítmény összefoglaló
- **Trade analysis**: Trade-ek elemzése
- **Agent performance**: Agent teljesítmény
- **Risk metrics**: Kockázati metrikák
- **Suggestions**: Javaslatok

#### Használat:

```python
from monitoring.daily_report import DailyReportGenerator
from database.db_manager import DatabaseManager

# Daily Report Generator inicializálása
db_manager = DatabaseManager("./data/trading.db", "sqlite")
report_generator = DailyReportGenerator(db_manager)

# Napi jelentés generálása
report = report_generator.generate_daily_report(
    date=datetime(2024, 1, 1)
)

# Jelentés mentése
filepath = report_generator.save_report(report, date=datetime(2024, 1, 1))
print(f"Report saved to: {filepath}")
```

#### Parancssor használat:

```bash
# Mai jelentés
python monitoring/daily_report.py

# Adott dátum jelentése
python monitoring/daily_report.py --date 2024-01-01

# Konzolra kiírás
python monitoring/daily_report.py --print
```

#### Jelentés tartalma:

1. **Performance Summary**:
   - Total trades
   - Winning/losing trades
   - Win rate
   - Total P&L
   - Average win/loss
   - Largest win/loss

2. **Agent Performance**:
   - Approval/rejection/downgrade rates
   - Agent value-add
   - Approved vs rejected trades P&L

3. **Risk Metrics**:
   - Daily/weekly P&L
   - Max drawdown
   - Position exposure
   - Leverage

4. **Suggestions**:
   - Javaslatok a teljesítmény javításához
   - Kockázati figyelmeztetések

## Függőségek

- `streamlit>=1.28`: Dashboard framework
- `plotly>=5.17`: Interaktív grafikonok
- `pandas>=2.0`: Adatkezelés

## Best Practices

1. **Regular monitoring**: Rendszeresen ellenőrizd a dashboard-ot
2. **Daily reports**: Napi jelentések generálása
3. **Alert thresholds**: Állíts be alert küszöböket
4. **Performance tracking**: Kövesd a teljesítmény metrikákat
