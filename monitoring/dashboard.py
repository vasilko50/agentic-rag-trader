"""Live monitoring dashboard (Streamlit).

Shows what the system actually records, from the three real sources —
see monitoring/data_sources.py for why there are three.

Design rule after the audit that rewrote this file: **never invent a
number**. The previous version showed "Current Equity $100,000" whenever
it had no data (the account is EUR-denominated and was nowhere near
that), and reported the trading loop as stopped by inspecting tables
that no longer exist. Missing data now renders as "N/A" plus an
explanation of which source is silent.

Data paths are overridable via the PAPER_AUDIT_DB / PAPER_HEARTBEAT env
vars (set for the container in docker-compose.yml).
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

from monitoring import data_sources as ds

REFRESH_SECS = 10


def _fmt_money(value, currency: str = "USD") -> str:
    if value is None:
        return "N/A"
    symbol = {"USD": "$", "EUR": "€"}.get(currency, f"{currency} ")
    return f"{symbol}{value:,.2f}"


def render_status(heartbeat, cb_state, audit_db: str) -> None:
    st.header("Rendszerállapot")
    status, age = ds.node_status(heartbeat)
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        label = {"running": "Fut", "stale": "Elakadt", "down": "Nem fut"}[status]
        icon = {"running": "🟢", "stale": "🟡", "down": "🔴"}[status]
        st.metric("Trading node", f"{icon} {label}")
        if age is not None:
            st.caption(f"Utolsó életjel: {age:.0f}s")
        else:
            st.caption("Nincs heartbeat fájl")

    with col2:
        if cb_state is None:
            st.metric("Circuit breaker", "N/A")
            st.caption("Nincs állapotfájl")
        else:
            halted = bool(cb_state.get("is_halted"))
            st.metric("Circuit breaker", "🔴 LEÁLLÍTVA" if halted else "🟢 Aktív")
            st.caption(
                f"Egymás utáni veszteség: {cb_state.get('consecutive_losses', 'N/A')} | "
                f"utolsó 10-ből: {len(cb_state.get('last_10_results', []) or [])}"
            )

    with col3:
        stage = heartbeat.get("stage") if heartbeat else None
        st.metric("Fázis 5 / stage", str(stage) if stage else "N/A")
        st.caption("2 = fallback szabálymotor él")

    with col4:
        db_ok = Path(audit_db).exists()
        st.metric("Audit DB", "🟢 Elérhető" if db_ok else "🔴 Nincs")
        st.caption(audit_db)

    if status == "down":
        st.error(
            "Nincs friss életjel a trading node-tól. Vagy nem fut, vagy a "
            "heartbeat útvonal nem egyezik (PAPER_HEARTBEAT)."
        )
    elif status == "stale":
        st.warning(f"A heartbeat {age:.0f} másodperces — a node valószínűleg elakadt vagy leállt.")


def render_alerts(alerts) -> None:
    if not alerts:
        st.success("Nincs aktív riasztás.")
        return
    for severity, message in alerts:
        (st.error if severity == "error" else st.warning)(f"**Riasztás** — {message}")


def render_risk_utilization(heartbeat) -> None:
    """Utilization against the caps that are actually enforced. Anything
    unknown stays N/A: a 0% next to a cap would read as 'safe'."""
    st.header("Kockázati kihasználtság")
    risk = (heartbeat or {}).get("risk") or {}
    if not risk:
        st.info("Nincs kockázati adat — a futó node heartbeatje szolgáltatja.")
        return

    col1, col2, col3, col4 = st.columns(4)

    def _ratio(col, label, value, cap, fmt="{:.2f}"):
        if value is None or not cap:
            col.metric(label, "N/A")
            col.caption(f"cap: {fmt.format(cap) if cap else 'N/A'}")
            return
        col.metric(label, fmt.format(value), f"{value / cap * 100:.0f}% a cap-ből",
                   delta_color="inverse")
        col.progress(min(1.0, value / cap))

    _ratio(col1, "Gross leverage", risk.get("gross_leverage"), risk.get("gross_leverage_cap"))
    _ratio(col2, "Margin kihasználtság", risk.get("margin_utilization"),
           risk.get("margin_utilization_cap"))
    _ratio(col3, "Drawdown %", risk.get("drawdown_pct"), risk.get("drawdown_limit_pct"),
           fmt="{:.1f}")
    with col4:
        notional = risk.get("gross_notional")
        st.metric("Bruttó notional", _fmt_money(notional,
                  (heartbeat or {}).get("quote_currency", "USD")))
        peak = risk.get("peak_equity")
        st.caption(f"Equity csúcs: {_fmt_money(peak, (heartbeat or {}).get('quote_currency', 'USD'))}")


def render_equity_chart(history: pd.DataFrame, quote: str) -> None:
    st.header("Equity alakulása")
    if history.empty:
        st.info(
            "Nincs equity-történet. A heartbeat actor 30 másodpercenként fűz hozzá egy pontot, "
            "amint a számla olvasható."
        )
        return
    fig = go.Figure(go.Scatter(x=history["ts"], y=history["equity"], mode="lines",
                               name=f"Equity ({quote})"))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10),
                      yaxis_title=quote, xaxis_title="UTC")
    st.plotly_chart(fig, width="stretch")
    first, last = history["equity"].iloc[0], history["equity"].iloc[-1]
    col1, col2, col3 = st.columns(3)
    col1.metric("Kezdő", _fmt_money(first, quote))
    col2.metric("Jelenlegi", _fmt_money(last, quote), f"{last - first:+,.2f}")
    col3.metric("Mintapontok", f"{len(history):,}")


def render_data_feeds(heartbeat) -> None:
    """A silently dead feed is the worst failure mode: the node stays up
    and simply never trades again. This panel makes it visible."""
    st.header("Adatfeed életjelek")
    if not heartbeat:
        st.info("Nincs heartbeat — a feed állapota nem ismert.")
        return
    watched = heartbeat.get("watched_bar_types") or []
    if not watched:
        st.warning("A heartbeat nem figyel egyetlen bar típust sem.")
        return

    last_bar = heartbeat.get("last_bar") or {}
    now = datetime.now(timezone.utc)
    rows = []
    for bar_type in watched:
        stamp = last_bar.get(bar_type)
        if not stamp:
            rows.append({"piac": bar_type.split("-")[0], "utolsó bar": "—",
                         "eltelt": "még nem jött", "állapot": "⚪ vár"})
            continue
        seen = datetime.fromisoformat(stamp)
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        hours = ds.bar_gap_hours(seen, now)
        rows.append({
            "piac": bar_type.split("-")[0],
            "utolsó bar": seen.strftime("%Y-%m-%d %H:%M UTC"),
            "eltelt": f"{hours:.1f} kereskedési óra",
            "állapot": "🟢 friss" if hours <= ds.BAR_STALE_HOURS else "🔴 elavult",
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption(
        f"A napi bar a session KEZDETÉVEL van címkézve, de csak a zárás után érkezik meg, "
        f"így a legfrissebb bar időbélyege legitim módon is ~45 óra lehet. "
        f"Küszöb: {ds.BAR_STALE_HOURS} kereskedési óra (a hétvégi órák nem számítanak bele)."
    )


def render_portfolio(heartbeat) -> None:
    st.header("Portfólió")
    if heartbeat is None:
        st.info(
            "Nincs portfólió-adat: a számla- és pozícióállapot a Nautilus Cache-ében él, "
            "amit a futó node heartbeatje ír ki. Indítsd a runners/run_paper.py-t."
        )
        return

    quote = heartbeat.get("quote_currency", "USD")
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.metric(f"Equity ({quote})", _fmt_money(heartbeat.get("equity"), quote))
        if heartbeat.get("equity") is None and heartbeat.get("balances"):
            st.caption("Nincs FX árfolyam a konverzióhoz")
    with col2:
        balances = heartbeat.get("balances") or {}
        if balances:
            st.metric("Számlaegyenleg", " / ".join(
                _fmt_money(v, c) for c, v in balances.items()
            ))
        else:
            st.metric("Számlaegyenleg", "N/A")
        st.caption(heartbeat.get("account_id") or "nincs regisztrált számla")
    with col3:
        st.metric("Nyitott pozíciók", str(len(heartbeat.get("positions") or [])))
    with col4:
        margins = heartbeat.get("margin_used") or {}
        st.metric(
            "Lekötött margin",
            " / ".join(_fmt_money(v, c) for c, v in margins.items()) if margins else "N/A",
        )

    positions = heartbeat.get("positions") or []
    if positions:
        st.dataframe(
            pd.DataFrame(positions),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("Nincs nyitott pozíció.")


def render_decision_funnel(verdicts: pd.DataFrame, fallbacks: pd.DataFrame,
                           decisions: pd.DataFrame) -> None:
    """The single most useful panel for stage 1-2: of the signals that
    fired, how many survived each gate — and what killed the rest."""
    st.header("Döntési tölcsér")

    pre = verdicts[verdicts["stage"] == "PRE"] if not verdicts.empty else pd.DataFrame()
    post = verdicts[verdicts["stage"] == "POST"] if not verdicts.empty else pd.DataFrame()
    approved_post = post[post["approved"] == 1] if not post.empty else pd.DataFrame()

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("PRE risk check", str(len(pre)) if not verdicts.empty else "0")
    col2.metric("Ágens/fallback döntés", str(len(decisions)))
    col3.metric("POST jóváhagyva", str(len(approved_post)) if not post.empty else "0")
    col4.metric("Elutasítva (fallback event)", str(len(fallbacks)))

    if verdicts.empty and fallbacks.empty and decisions.empty:
        st.info(
            "Még nincs egyetlen rögzített döntés sem. Napi bároknál ez normális, "
            "amíg nem történik Donchian-kitörés."
        )
        return

    if not fallbacks.empty and "reason" in fallbacks.columns:
        st.subheader("Elutasítási okok")
        counts = fallbacks["reason"].value_counts().reset_index()
        counts.columns = ["ok", "darab"]
        fig = go.Figure(go.Bar(x=counts["darab"], y=counts["ok"], orientation="h"))
        fig.update_layout(height=max(220, 40 * len(counts)), margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig, width="stretch")
        st.dataframe(
            fallbacks[["timestamp", "instrument_id", "reason", "detail"]],
            width="stretch", hide_index=True,
        )


def render_risk_verdicts(verdicts: pd.DataFrame) -> None:
    st.header("Hard risk engine")
    if verdicts.empty:
        st.info("Nincs rögzített risk verdikt a választott időszakban.")
        return
    cols = [c for c in ["timestamp", "instrument_id", "side", "stage", "approved",
                        "approved_qty", "reason"] if c in verdicts.columns]
    st.dataframe(verdicts[cols], width="stretch", hide_index=True)


def render_agent_decisions(decisions: pd.DataFrame) -> None:
    st.header("Ágens / fallback döntések")
    if decisions.empty:
        st.info(
            "Nincs rögzített döntés. Stage 2-ben a fallback szabálymotor csak akkor "
            "ír ide, ha egy jel átjutott a PRE risk checken."
        )
        return

    total = len(decisions)
    col1, col2, col3 = st.columns(3)
    for col, status, label in (
        (col1, "APPROVE", "Jóváhagyás"),
        (col2, "DOWNGRADE", "Méretcsökkentés"),
        (col3, "REJECT", "Elutasítás"),
    ):
        count = int((decisions["status"] == status).sum())
        col.metric(f"{label} arány", f"{count / total * 100:.1f}%", f"{count}/{total}")

    if "latency_ms" in decisions.columns and decisions["latency_ms"].notna().any():
        col4, col5 = st.columns(2)
        col4.metric("Átlagos latencia", f"{decisions['latency_ms'].mean():.0f} ms")
        tokens = decisions["tokens_used"].fillna(0).sum() if "tokens_used" in decisions else 0
        col5.metric("Összes token", f"{int(tokens):,}")

    cols = [c for c in ["timestamp", "instrument_id", "side", "status", "size_multiplier",
                        "reasoning", "model_name"] if c in decisions.columns]
    st.dataframe(decisions[cols], width="stretch", hide_index=True)


def render_daily_summary(directory: str) -> None:
    latest = ds.load_latest_summary(directory)
    if latest is None:
        st.caption(f"Nincs napi összefoglaló ({directory}). Készítsd el: `python monitoring/daily_summary.py`.")
        return
    name, text = latest
    with st.expander(f"Napi összefoglaló — {name}", expanded=False):
        st.markdown(text)


def render_llm_panel(telemetry: pd.DataFrame) -> None:
    st.header("LLM telemetria")
    if telemetry.empty:
        st.info(
            "Nincs LLM-hívás. Ez stage 1-2-ben helyes: az LLM-reviewer csak stage 3-tól "
            "kapcsolódik be a trend stratégiába."
        )
        return
    ok = int((telemetry["success"] == 1).sum())
    col1, col2, col3 = st.columns(3)
    col1.metric("Hívások", str(len(telemetry)))
    col2.metric("Sikeres", f"{ok / len(telemetry) * 100:.1f}%")
    col3.metric("Átlagos latencia", f"{telemetry['latency_ms'].mean():.0f} ms")
    st.dataframe(telemetry, width="stretch", hide_index=True)


@st.fragment(run_every=REFRESH_SECS)
def render_body(audit_db: str, hb_path: str, days: int, history_path: str) -> None:
    """Everything that needs refreshing lives in one fragment — the old
    implementation slept 5s in the main thread and called st.rerun(),
    which blocked rendering on every cycle."""
    heartbeat = ds.load_heartbeat(hb_path)
    cb_path = (heartbeat or {}).get("circuit_breaker_state_path") or ds.DEFAULT_CB_STATE
    cb_state = ds.load_circuit_breaker(cb_path)

    decisions = ds.load_agent_decisions(audit_db, days)
    verdicts = ds.load_risk_verdicts(audit_db, days)
    fallbacks = ds.load_fallback_events(audit_db, days)
    telemetry = ds.load_llm_telemetry(audit_db, days)

    render_alerts(ds.build_alerts(heartbeat, cb_state))
    render_daily_summary(ds.summary_dir())
    st.divider()
    render_status(heartbeat, cb_state, audit_db)
    st.divider()
    render_portfolio(heartbeat)
    st.divider()
    render_risk_utilization(heartbeat)
    st.divider()
    render_equity_chart(
        ds.load_equity_history(history_path),
        (heartbeat or {}).get("quote_currency", "USD"),
    )
    st.divider()
    render_data_feeds(heartbeat)
    st.divider()
    render_decision_funnel(verdicts, fallbacks, decisions)
    st.divider()
    render_agent_decisions(decisions)
    st.divider()
    render_risk_verdicts(verdicts)
    st.divider()
    render_llm_panel(telemetry)
    st.caption(f"Frissítve: {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC "
               f"(automatikus {REFRESH_SECS}s-onként)")


def main() -> None:
    st.set_page_config(page_title="Agentic RAG Trader", page_icon="📈", layout="wide")
    st.title("📈 Agentic RAG Trader — élő monitoring")

    audit_db = st.sidebar.text_input("Audit DB", value=ds.audit_db_path())
    hb_path = st.sidebar.text_input("Heartbeat JSON", value=ds.heartbeat_path())
    history_path = st.sidebar.text_input("Equity történet", value=ds.equity_history_path())
    days = st.sidebar.slider("Időszak (nap)", 1, 90, 7)
    if st.sidebar.button("🔄 Frissítés most"):
        st.rerun()
    st.sidebar.caption(
        "Az equity és a pozíciók a futó node heartbeatjéből jönnek "
        "(a Nautilus Cache nem olvasható kívülről); a döntések a közös audit DB-ből."
    )

    render_body(audit_db, hb_path, days, history_path)


if __name__ == "__main__":
    main()
