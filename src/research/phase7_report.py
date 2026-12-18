"""Research report rendered from the archived evidence, with no runtime controls."""

import json
import pandas as pd
from src.base import ROOT
from src.research.phase7 import OUT, digest
from src.research.phase6_report import cash


def plot(df):
    lines = []
    for mode, color in [("stress", "#8cb9ff"), ("base", "#efbf6b")]:
        x = df[(df["mode"] == mode) & (df.book == "portfolio") & (df.period == "oos")]
        lines.append((color, [0] + (x.equity - 10000).tolist()))
    hi = max(max(v) for _, v in lines)
    lo = min(min(v) for _, v in lines)

    def y(v):
        return 20 + 155 * (hi - v) / max(hi - lo, 1)

    svg = '<svg role="img" aria-label="กำไรสุทธิสะสมช่วงทดสอบสี่เดือน" viewBox="0 0 800 210">'
    for v in (hi, 0, lo):
        svg += f'<path d="M60 {y(v)}H780" stroke="#344455"/><text x="50" y="{y(v) + 4}" fill="#bbcadd" text-anchor="end">{v:+.1f}</text>'
    for color, v in lines:
        points = " ".join(
            f"{60 + i * 720 / (len(v) - 1):.2f},{y(net):.2f}" for i, net in enumerate(v)
        )
        svg += f'<polyline points="{points}" stroke="{color}" stroke-width="2.5" fill="none"/>'
    for i, m in enumerate(["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย."], 1):
        pos = 60 + 720 * (pd.to_datetime(x.day, utc=True).dt.month < i).mean()
        svg += f'<text x="{pos}" y="202" fill="#bbcadd">{m}</text>'
    return svg + "</svg>"


def render():
    r = json.loads((OUT / "results.json").read_text(encoding="utf8"))
    review = json.loads((OUT / "review.json").read_text(encoding="utf8"))
    if (
        r["research_pass"]
        or r["promoted"]
        or any(
            r["artifacts"][x] != digest(OUT / x) for x in ("daily.csv", "trades.csv")
        )
    ):
        raise ValueError("Expected archived rejected Phase 7 evidence")
    p = r["oos"]["base"]["portfolio"]
    h = r["holdout"]["base"]["portfolio"]
    comparison = ""
    for key, label in [("oos", "ม.ค.–เม.ย."), ("holdout", "พ.ค.–มิ.ย.")]:
        for mode, name in [
            ("unfiltered", "กฎเดิมสองฝั่ง"),
            ("base", "กรองกำไรสุทธิ"),
            ("stress", "เพิ่มต้นทุน"),
        ]:
            s = r[key][mode]["portfolio"]
            comparison += f"""<tr><td>{label} · {name}</td><td>{s["trades"]}</td><td>{cash(s["net_pnl"])}</td>
            <td>{s["win_rate"]:.1%}</td><td>{s["profit_factor"]:.2f}</td><td>{s["sharpe"]:.2f}</td>
            <td>{s["max_dd_pct"]:.2f}%</td><td>{s["day_dd_pct"]:.2f}%</td></tr>"""
    spread = ""
    for month, m in review["monthly"].items():
        spread += f"""<tr><td>{month}</td><td>{m["intents"]}</td><td>{m["median"]:.3f}</td><td>{m["p95"]:.3f}</td>
        <td>{m["pass_40_at_001"]}</td><td>{m["pass_40_at_0001"]}</td></tr>"""
    sides = ""
    for row in review["portfolio"]["oos"]["cross"]:
        sides += f"""<tr><td>{row["regime"]}</td><td>{"BUY" if row["side"] == 1 else "SELL"}</td>
        <td>{row["trades"]}</td><td>{cash(row["net"])}</td></tr>"""
    trades = pd.read_csv(OUT / "trades.csv")
    ledger = ""
    for t in trades[
        (trades.book == "portfolio") & (trades["mode"] == "base")
    ].itertuples():
        ledger += f"""<tr><td>{t.decision[:16].replace("T", " ")}</td><td>{t.regime}</td>
        <td>{"BUY" if t.side == 1 else "SELL"}</td><td>{t.lots:.2f}</td><td>{t.p_win:.1%}</td><td>{t.edge:+.2f} R</td>
        <td>{t.reason}</td><td>{cash(t.net)}</td><td>{t.max_tick_gap_ms / 1000:.1f}s</td></tr>"""
    return f"""<!doctype html><html lang="th"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>HybridXAU · Phase 7</title>
    <link rel="stylesheet" href="style.css"><style>
    .wrap{{max-width:1100px;padding:28px 0}}.row{{flex-wrap:wrap}}.pair,.scores{{display:grid;gap:14px}}
    .scores{{grid-template-columns:repeat(3,1fr)}}.pair{{grid-template-columns:1.45fr 1fr}}
    article{{margin-bottom:16px;min-width:0}}.scores b{{display:block;font:600 26px var(--mono);margin:6px 0}}
    h1{{font-size:clamp(24px,4vw,34px);margin:28px 0 0}}.muted,.note{{font-size:13px;line-height:1.8}}
    summary{{cursor:pointer;font-weight:600}}a:hover{{text-decoration:underline}}svg{{min-width:490px;display:block;width:100%}}
    @media(max-width:850px){{.pair{{display:block}}.wrap{{width:94%}}}}@media(max-width:650px){{.scores{{display:block}}.scores b{{font-size:22px}}}}
    </style></head><body><main class="wrap">
    <div class="row between"><a href="/#model" class="gold">← HybridXAU Dashboard</a>
    <a href="phase6.html" class="muted">Phase 6 · 2024</a><span class="tag down">ไม่ผ่านเกณฑ์ · วิจัยเท่านั้น</span></div>
    <h1>XAUUSD <span class="gold">/</span> Phase 7</h1>
    <p class="muted">Walk-Forward ปี 2025 · ประเมินกำไรหลังต้นทุนทั้ง Buy และ Sell · ทุนจำลอง 10,000 USD ต่อช่วง</p>
    <div class="scores"><article class="padded">ม.ค.–เม.ย. · OOS<b>{cash(p["net_pnl"])} USD</b>
    <small>{p["trades"]} ไม้ · Trend 14 / Sideway 6</small></article>
    <article class="padded">OOS เมื่อตัดไม้กำไรสูงสุดออก<b>{cash(review["portfolio"]["oos"]["without_best"])} USD</b>
    <small>คำนวณจากรายการเดิมโดยไม่เปิดไม้ทดแทน</small></article>
    <article class="padded">พ.ค.–มิ.ย. · Holdout<b>{cash(h["net_pnl"])} USD</b><small>{h["trades"]} ไม้ · ทั้งคู่เป็น Trend Buy</small></article></div>
    <div class="pair"><article class="padded"><h2>กำไรสะสม OOS · USD</h2>
    <p class="row"><span class="gold">━ หลังหักต้นทุน</span><span class="blue">━ เพิ่มต้นทุน</span></p>
    <div class="scroll">{plot(pd.read_csv(OUT / "daily.csv"))}</div>
    <p class="note">ช่วงประมาณ 95% จากการสุ่มซ้ำแบบบล็อก 5 วัน {p["interval95"][0]:+.2f} ถึง {p["interval95"][1]:+.2f} USD</p></article>
    <article class="padded"><h2>ผลแยกตามทิศทาง · OOS</h2><div class="scroll"><table>
    <thead><tr><th>ตลาด</th><th>ฝั่ง</th><th>ไม้</th><th>สุทธิ USD</th></tr></thead><tbody>{sides}</tbody></table></div>
    <p class="note">Sideway Sell มีเพียงไม้เดียว · ฝั่ง Trend Sell ยังขาดทุน</p></article></div>
    <article class="padded"><h2>ผลของตัวกรองกำไรสุทธิ</h2><div class="scroll"><table><thead>
    <tr><th>ช่วงและแบบทดสอบ</th><th>ไม้</th><th>สุทธิ USD</th><th>ชนะ</th><th>PF</th><th>Sharpe</th><th>Max DD</th><th>DD รายวันสูงสุด</th></tr>
    </thead><tbody>{comparison}</tbody></table></div>
    <p class="note">ใช้กฎสองฝั่งและโมเดลสภาวะตลาดเดียวกัน เพิ่มโมเดลคาดการณ์กำไรสุทธิและโอกาสปิดบวกเฉพาะสองแถวหลังของแต่ละช่วง ทดสอบเพิ่มภาระสเปรดและ slippage สองเท่า</p></article>
    <article class="padded"><h2>สเปรด ณ เวลาเข้าโดยประมาณ</h2>
    <div class="scroll"><table><thead><tr><th>เดือน</th><th>สัญญาณ</th><th>ค่ากลาง</th><th>P95</th><th>ผ่าน ≤ 0.40</th><th>ผ่าน ≤ 0.040</th></tr></thead>
    <tbody>{spread}</tbody></table></div>
    <p class="note">นับทุกสัญญาณก่อนหักเวลาถือสถานะและตรวจข่าวรอบสุดท้าย · 40 points เมื่อ point = 0.01 หรือ 0.001 ตามลำดับ · 7 มี.ค. มีช่องว่างราคา 305 และ 139 วินาทีขณะถือหนึ่งไม้</p></article>
    <article class="padded"><details><summary>ตรวจรายการจำลอง 22 ไม้ · UTC</summary><div class="scroll"><table>
    <thead><tr><th>เวลาตัดสินใจ</th><th>ตลาด</th><th>ฝั่ง</th><th>Lot</th><th>โอกาสบวก</th><th>คาดการณ์</th><th>ปิด</th><th>สุทธิ USD</th><th>ช่วงห่างสูงสุด</th></tr></thead>
    <tbody>{ledger}</tbody></table></div></details></article>
    <p class="note">ราคา <a class="gold" href="https://huggingface.co/datasets/CarlosSilva1/xauusd-ticks">CarlosSilva1 · CC BY 4.0</a> รวมแท่งและจำลองด้วย HybridXAU · สเปรดจาก tick สาธารณะ คอมมิชชัน 7 USD/lot ไปกลับและ slippage 0.05 ต่อขาเป็นสมมติฐาน ยังไม่ได้เทียบการจับคู่ IUX</p>
    </main></body></html>"""


if __name__ == "__main__":
    (ROOT / "web/phase7.html").write_text(render(), encoding="utf8")
