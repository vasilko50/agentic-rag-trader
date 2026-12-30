import numpy as np
import pandas as pd

from research.intraday import resample, roll_adjust


def minutes(start: str, n: int, price: float = 100.0, contract: int = 1) -> pd.DataFrame:
    idx = pd.date_range(start, periods=n, freq="1min", tz="UTC")
    p = price + np.arange(n) * 0.01
    return pd.DataFrame({"instrument_id": contract, "open": p, "high": p + 0.05, "low": p - 0.05,
                         "close": p + 0.01, "volume": 1}, index=idx)


def test_four_hour_bars_start_at_the_session_open_in_winter_and_summer():
    winter = resample(minutes("2024-01-08 23:00", 23 * 60), "4h")  # 18:00 EST
    summer = resample(minutes("2024-07-08 22:00", 23 * 60), "4h")  # 18:00 EDT
    for bars in (winter, summer):
        assert len(bars) == 6
        local = bars.index.tz_convert("America/New_York").hour
        assert list(local) == [18, 22, 2, 6, 10, 14]
        assert bars["session"].nunique() == 1
    assert winter["session"].iloc[0] == pd.Timestamp("2024-01-09")
    assert winter["end"].iloc[-1] == pd.Timestamp("2024-01-09 22:00", tz="UTC")


def test_resample_keeps_ohlc_and_volume():
    m = minutes("2024-01-08 23:00", 60)
    bars = resample(m, "15m")
    assert len(bars) == 4 and bars["volume"].tolist() == [15] * 4
    first = m.iloc[:15]
    assert bars["open"].iloc[0] == first["open"].iloc[0]
    assert bars["high"].iloc[0] == first["high"].max()
    assert bars["low"].iloc[0] == first["low"].min()
    assert bars["close"].iloc[0] == first["close"].iloc[-1]


def daily(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame([(i, c) for _, i, c in rows], columns=["instrument_id", "close"],
                        index=pd.DatetimeIndex([d for d, _, _ in rows], tz="UTC"))


def test_roll_gap_is_removed_and_real_move_is_kept():
    old = minutes("2024-01-08 23:00", 60, price=100.0, contract=1)
    new = minutes("2024-01-09 00:00", 60, price=111.0, contract=2)
    # Incoming contract closed the previous day at 110, so 110 -> 111 is
    # a real move; the 100 -> 110 difference is only the contract change.
    second = daily([("2024-01-08", 2, 110.0)])
    out = roll_adjust(pd.concat([old, new]), second)
    assert out.attrs == {"rolls": 1, "roll_fallbacks": 0}
    ratio = out["open"].iloc[60] / out["close"].iloc[59]
    assert np.isclose(ratio, 111.0 / 110.0)
    pd.testing.assert_series_equal(out["close"].iloc[:60], old["close"])


def test_unknown_incoming_close_drops_the_gap_and_is_counted():
    both = pd.concat([minutes("2024-01-08 23:00", 60), minutes("2024-01-09 00:00", 5, 111.0, contract=2)])
    out = roll_adjust(both, daily([("2024-01-08", 9, 110.0)]))
    assert out.attrs["roll_fallbacks"] == 1
    assert np.isclose(out["open"].iloc[60], out["close"].iloc[59])
