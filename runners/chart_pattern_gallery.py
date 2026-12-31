"""Show what the chart pattern finder finds, so a person can judge it.

Writes a local page with randomly drawn examples of each of the course's
15 patterns, and a table of how often each occurs. Every picture ends at
the breakout candle and nothing here computes what came after it, so
looking at them does not spoil a later pre-registered test.

Examples already rated (docs/research/chart_pattern_ratings.csv) are not
shown again, and the script prints which of them the finder still finds.
``--unrated`` instead collects those shown earlier but not rated yet.

    python runners/chart_pattern_gallery.py --chapters 1-5 --out data/chart_patterns/round2.html
"""

from __future__ import annotations

import argparse
import csv
import html
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from string import ascii_uppercase

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

from research.chart_patterns import PATTERNS, SWING_ATR, Hit, find_patterns
from research.intraday import SESSION_TZ, TIMEFRAMES, load_candles

EXAMPLES = {"1h": 3, "4h": 1}
FILL_FROM = "15m"           # when those run out of unseen examples
RATINGS = Path("docs/research/chart_pattern_ratings.csv")
SCALES = (1.0, SWING_ATR, 2.0, 3.0)
WIDTH, HEIGHT, RIGHT, PAD = 560, 300, 66, 14
MIN_CONTEXT = 25

STYLE = """
:root{--bg:#f9f9f7;--card:#fff;--ink:#1a1a19;--muted:#6b6a65;--line:#dddcd6;--up:#0b8a4b;--down:#c8372d;--edge:#2a62c9}
@media(prefers-color-scheme:dark){:root{--bg:#121211;--card:#1c1c1b;--ink:#f2f1ec;--muted:#a3a29b;--line:#3a3a37;--up:#35b877;--down:#ef6f63;--edge:#7ea9f7}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:1240px;margin:0 auto;padding:28px 20px 110px}h1{font-size:28px;margin:0 0 8px}h2{font-size:21px;margin:40px 0 4px}
p{max-width:75ch;margin:6px 0}.muted{color:var(--muted);font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,480px),1fr));gap:16px;margin-top:12px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}
figcaption{display:flex;flex-wrap:wrap;gap:4px 14px;justify-content:space-between;font-size:14px}svg{display:block;width:100%;height:auto;margin:6px 0}
svg text{fill:var(--muted);font:11px system-ui,sans-serif}.u{stroke:var(--up);fill:var(--card)}.d{stroke:var(--down);fill:var(--down)}
.edge{stroke:var(--edge);stroke-width:2;fill:none}.swing{stroke:var(--edge);stroke-width:2;fill:var(--card)}.level{stroke:var(--muted);stroke-dasharray:4 3}
fieldset{border:0;margin:0;padding:0;display:flex;gap:8px;flex-wrap:wrap}label{border:1px solid var(--line);border-radius:6px;padding:4px 12px;cursor:pointer;font-size:14px}
label:has(:checked){border-color:var(--edge);box-shadow:inset 0 0 0 1px var(--edge)}label:focus-within{outline:2px solid var(--edge);outline-offset:2px}
input{accent-color:var(--edge)}.bar{position:fixed;inset:auto 0 0 0;background:var(--card);border-top:1px solid var(--line);padding:10px 20px;display:flex;gap:16px;align-items:center;justify-content:center;flex-wrap:wrap}
button{font:inherit;padding:8px 16px;border:0;border-radius:6px;background:var(--edge);color:var(--card);cursor:pointer}
textarea{display:none;width:100%;height:90px;font:14px monospace}
"""

SCRIPT = """
const key='alakzat-ertekeles',saved=JSON.parse(localStorage.getItem(key)||'{}'),all=[...document.querySelectorAll('fieldset')];
const show=()=>document.getElementById('n').textContent=all.filter(f=>saved[f.id]).length+' / '+all.length+' értékelve';
all.forEach(f=>{const r=saved[f.id]&&f.querySelector('[value="'+saved[f.id]+'"]');if(r)r.checked=true;
f.addEventListener('change',e=>{saved[f.id]=e.target.value;localStorage.setItem(key,JSON.stringify(saved));show()})});show();
document.getElementById('copy').onclick=async e=>{const t=all.filter(f=>saved[f.id]).map(f=>f.id+': '+saved[f.id]).join('\\n');
const a=document.querySelector('textarea');a.style.display='block';a.value=t;a.select();
try{await navigator.clipboard.writeText(t);e.target.textContent='Kimásolva'}catch{}};
"""


def num(value: float) -> str:
    return f"{value:,.1f}".replace(",", " ").replace(".", ",")


def draw(bars: pd.DataFrame, hit: Hit) -> str:
    """Candles up to the breakout, the fitted lines, stop and target."""
    first = min([hit.start] + [s.bar for s in hit.swings])
    first = max(first - max(MIN_CONTEXT, (hit.end - hit.start) // 2), 0)
    part = bars.iloc[first:hit.end + 1]
    drawn = [hit.stop, hit.target] + [price for line in hit.lines for _, price in line]
    top, bottom = max(part["high"].max(), *drawn), min(part["low"].min(), *drawn)
    step = (WIDTH - RIGHT - PAD) / len(part)

    def x(bar: float) -> float:
        return PAD + (bar - first + 0.5) * step

    def y(price: float) -> float:
        return PAD + (top - price) / (top - bottom) * (HEIGHT - 2 * PAD)

    out = [f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="Gyertyagrafikon az alakzat vonalaival">']
    half = max(min(step * 0.34, 5), 0.8)
    for i, row in enumerate(part.itertuples(), first):
        body_top, body_bottom = y(max(row.open, row.close)), y(min(row.open, row.close))
        when = row.Index.tz_convert(SESSION_TZ).strftime("%Y.%m.%d %H:%M")
        out.append(
            f'<g class="{"u" if row.close >= row.open else "d"}"><title>{when} New York | nyitó {num(row.open)} | '
            f'max {num(row.high)} | min {num(row.low)} | záró {num(row.close)}</title>'
            f'<path d="M{x(i):.1f} {y(row.high):.1f}V{y(row.low):.1f}"/>'
            f'<rect x="{x(i) - half:.1f}" y="{body_top:.1f}" width="{2 * half:.1f}" '
            f'height="{max(body_bottom - body_top, 1):.1f}"/></g>')
    for line in hit.lines:
        out.append('<polyline class="edge" points="' + " ".join(f"{x(b):.1f},{y(p):.1f}" for b, p in line) + '"/>')
    for s in hit.swings:
        out.append(f'<circle class="swing" cx="{x(s.bar):.1f}" cy="{y(s.price):.1f}" r="4"/>')
    text_y = -20.0
    levels = (("cél", hit.target), ("belépő", hit.entry), ("stop", hit.stop))
    for label, price in sorted(levels, key=lambda item: -item[1]):
        text_y = max(y(price) + 4, text_y + 12)     # labels never overlap
        out.append(f'<path class="level" d="M{x(hit.end):.1f} {y(price):.1f}H{WIDTH - RIGHT + 4}"/>'
                   f'<text x="{WIDTH - RIGHT + 8}" y="{text_y:.1f}">{label}</text>')
    return "".join(out) + "</svg>"


def grade(value: float, *steps: tuple[float, str]) -> str:
    """The word for the highest step reached."""
    return next(word for limit, word in reversed(steps) if value >= limit)


def caption(hit: Hit) -> str:
    candle = "elnyelő" if hit.breakout_atr is None else "kitörő"
    size = grade(hit.body_atr, (0, "kicsi"), (0.3, "közepes"), (0.6, "nagy"), (2, "rendkívül nagy"))
    facts = [f"cél a stophoz képest: {num(hit.reward_risk)}×",
             f"{size} {candle} gyertya (teste {num(hit.body_atr)} átlagos gyertyányi)"]
    if hit.breakout_atr is not None:
        depth = grade(hit.breakout_atr, (0, "minimális"), (0.1, "gyenge"), (0.25, "érdemi"), (1, "rendkívüli"))
        facts.append(f"{depth} kitörés: a zárás {hit.breakout_atr:.2f} átlagos gyertyányira van a vonaltól".replace(".", ","))
    if hit.passive:
        facts.append("passzív kitörés: inkább a vonal mozdult, nem az ár")
    if hit.gapped:
        facts.append("árugrással tört ki")
    facts.append("a szokásos forgalomról nincs adat" if math.isnan(hit.volume_ratio)
                 else f"forgalom az ilyenkor szokásos {num(hit.volume_ratio)}×-ese")
    if hit.pennant:
        facts.append("zászlócskának is beillik")
    if hit.turned is not None:
        facts.append("már megfordult ív" if hit.turned else "még meg nem fordult ív, mint a tananyag rajzán")
    if hit.flat_side:
        facts.append("az ék egyik oldala majdnem vízszintes")
    return "; ".join(facts).capitalize()


def sample(rng: random.Random, hits: dict[str, list[Hit]], keys: list[str], seen: set) -> list[tuple[str, Hit]]:
    chosen, wanted = [], sum(EXAMPLES.values())
    for tf, count in [*EXAMPLES.items(), (FILL_FROM, wanted)]:
        pool = [h for h in hits[tf] if h.pattern in keys and (tf, h.pattern, h.end) not in seen]
        picked = rng.sample(pool, min(count, len(pool), wanted - len(chosen)))
        chosen += [(tf, h) for h in sorted(picked, key=lambda h: h.end)]
    return chosen


Example = tuple[str, str, Hit]                      # id, timeframe, hit


def new_examples(hits: dict[str, list[Hit]], seed: int, chapters: range, rated: list[dict]) -> dict[int, list[Example]]:
    rng = random.Random(seed)
    seen = {(r["timeframe"], r["pattern"], r["bar"]) for r in rated}
    out = {}
    for number in chapters:
        keys = [k for k, p in PATTERNS.items() if p.number == number]
        used = sum(int(r["id"][:2]) == number for r in rated)
        out[number] = [(f"{number:02d}{ascii_uppercase[i]}", tf, hit)
                       for i, (tf, hit) in enumerate(sample(rng, hits, keys, seen), used)]
    return out


def unrated_examples(hits: dict[str, list[Hit]], chapters: range, rated: list[dict]) -> dict[int, list[Example]]:
    """Shown before, not rated yet, under the same ids."""
    known = {(tf, h.pattern, h.end): h for tf, found in hits.items() for h in found}
    out: dict[int, list[Example]] = {n: [] for n in chapters}
    for r in sorted(rated, key=lambda r: r["id"]):
        if r["rating"] or int(r["id"][:2]) not in out:
            continue
        hit = known.get((r["timeframe"], r["pattern"], r["bar"]))
        if hit is None:
            print(f"{r['id']}: left out, the current rules no longer find it")
        else:
            out[int(r["id"][:2])].append((r["id"], r["timeframe"], hit))
    return out


def page(root: str, charts: dict[str, pd.DataFrame], hits: dict[str, list[Hit]], examples: dict[int, list[Example]]) -> str:
    parts = []
    for number, chosen in examples.items():
        keys = [k for k, p in PATTERNS.items() if p.number == number]
        first = PATTERNS[keys[0]]
        total = {tf: sum(h.pattern in keys for h in hits[tf]) for tf in charts}
        parts.append(f"<section><h2>{number:02d}. {first.name_hu}</h2><p class=\"muted\">Találat 2010 és 2024 között: "
                     + ", ".join(f"{tf} grafikonon {n}" for tf, n in total.items()) + "</p><div class=\"grid\">")
        for ident, tf, hit in chosen:
            when = charts[tf].index[hit.end].tz_convert(SESSION_TZ).strftime("%Y.%m.%d")
            side = "vétel" if hit.direction > 0 else "eladás"
            parts.append(
                f"<figure><figcaption><strong>{ident} · {side}</strong><span class=\"muted\">{root} {tf}, {when}</span>"
                f"</figcaption>{draw(charts[tf], hit)}<p class=\"muted\">{caption(hit)}</p><fieldset id=\"{ident}\">"
                + "".join(f'<label><input type="radio" name="{ident}" value="{v}"> {v}</label>'
                          for v in ("jó", "bizonytalan", "nem ez")) + "</fieldset></figure>")
        parts.append("</div></section>")
    return (
        f"<!DOCTYPE html><html lang=\"hu\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">"
        f"<title>Alakzatkereső példái</title><style>{STYLE}</style></head><body><main><h1>Ezt találta a kereső az aranyon</h1>"
        "<p>Mindegyik képnél egy kérdés van: tényleg azt az alakzatot látod, amit a tananyag tanít? "
        "A példákat véletlen választotta ki, nem a legszebbek vannak itt.</p>"
        "<p>A kép a kitörő gyertyával véget ér. Hogy utána mi történt, szándékosan nem látszik.</p>"
        "<p class=\"muted\">Üres zöld gyertya: emelkedő. Teli piros: csökkenő. Kék vonal és kör: amit a kereső felismert. "
        "Az árak a határidős váltások miatt korrigáltak, ezért eltérhetnek az akkori tényleges ártól.</p>"
        + "".join(parts) + "</main><div class=\"bar\"><span id=\"n\"></span><button id=\"copy\">Értékelésem másolása</button>"
        f"<textarea aria-label=\"Értékelés\"></textarea></div><script>{SCRIPT}</script></body></html>")


def count(bars: pd.DataFrame, scale: float) -> pd.Series:
    return pd.Series([h.pattern for h in find_patterns(bars, scale)], dtype=object).value_counts()


def frequency(root: str) -> str:
    """Occurrences per timeframe and swing size."""
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = {}
        for tf in reversed(TIMEFRAMES):             # quick ones first, 15m last
            bars = load_candles(root, tf)
            jobs |= {f"{tf} / {scale:g}": pool.submit(count, bars, scale) for scale in SCALES}
        columns = [f"{tf} / {scale:g}" for tf in TIMEFRAMES for scale in SCALES]
        table = pd.DataFrame({c: jobs[c].result() for c in columns}).reindex(PATTERNS).fillna(0).astype(int)
    lines = [f"# {root}: chart pattern frequency, 2010-2024", "",
             "Generated by `runners/chart_pattern_gallery.py`. Counts only; no outcome was computed.", "",
             f"Columns: timeframe / swing size in average ranges. The default is {SWING_ATR:g}.", "",
             "| Pattern | Dir | " + " | ".join(columns) + " |", "|---|---|" + "---:|" * len(columns)]
    for key, row in table.iterrows():
        p = PATTERNS[key]
        lines.append(f"| {p.number}. {p.name_hu} (`{key}`) | {'+' if p.direction > 0 else '-'} | "
                     + " | ".join(str(v) for v in row) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default="GC")
    parser.add_argument("--seed", type=int, default=15)
    parser.add_argument("--chapters", default="1-15", help="course chapters to show, e.g. 1-5")
    parser.add_argument("--unrated", action="store_true", help="collect earlier examples still waiting for a rating")
    parser.add_argument("--out", type=Path, required=True, help="never overwritten: someone may still be rating it")
    parser.add_argument("--counts", type=Path, help="also write the frequency table here")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} exists; choose another name")
    first, _, last = args.chapters.partition("-")
    charts = {tf: load_candles(args.root, tf) for tf in (*EXAMPLES, FILL_FROM)}
    hits = {tf: find_patterns(bars) for tf, bars in charts.items()}
    with RATINGS.open(encoding="utf-8") as handle:
        rated = list(csv.DictReader(handle))
    for r in rated:
        r["bar"] = charts[r["timeframe"]].index.get_loc(pd.Timestamp(r["end"]))
        found = any(h.end == r["bar"] and h.pattern == r["pattern"] for h in hits[r["timeframe"]])
        if r["rating"]:                             # else shown, but not rated yet
            print(f"{r['id']} {r['rating']}: {'found' if found else 'no longer found'}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    chapters = range(int(first), int(last or first) + 1)
    examples = (unrated_examples(hits, chapters, rated) if args.unrated
                else new_examples(hits, args.seed, chapters, rated))
    args.out.write_text(page(html.escape(args.root), charts, hits, examples), encoding="utf-8")
    print(f"{args.out.resolve()}: {sum(map(len, hits.values()))} patterns found")
    if args.counts:
        args.counts.write_text(frequency(args.root), encoding="utf-8")
        print(args.counts.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
