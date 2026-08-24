"""Pure, Nautilus-independent signal generation logic.

Standard indicators (SMA, EMA, RSI, ATR, Bollinger Bands, MACD) are no
longer computed here — they're registered on the Nautilus strategy via
its native, incrementally-updating indicator classes (migration plan
§4.6). Only genuinely custom calculations live in this package.
"""
