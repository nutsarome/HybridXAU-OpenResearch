"""Render a read-only local dashboard from the locked report, never from an MT5 account."""

import json
import pandas as pd
from src.base import ROOT
from src.research.phase6 import OUT, digest


def cash(value):
    color = "up" if value > 0 else "down" if value < 0 else "muted"
    return f'<span class="{color}">{value:+,.2f}</span>'


def chart(frame):
    curves = []
    for mode, color in [("stress", "#ff7985"), ("base", "#efbf6b")]:
        rows = frame[
            (frame.period == "oos") & (frame.book == "portfolio") & (frame.cost == mode)
        ]
        curves.append((color, [0.0] + (rows.equity - 10000).tolist()))
    hi = max(max(c) for _, c in curves)
    lo = min(min(c) for _, c in curves)

    def y(v):
        return 25 + 200 * (hi - v) / max(1, hi - lo)

    out = '<svg role="img" aria-label="กำไรสะสมรายวัน OOS หน่วยดอลลาร์" viewBox="0 0 940 260">'
    for v in (hi, 0, lo):
        out += f'<path d="M65 {y(v)}H920" stroke="#314152"/><text x="54" y="{y(v) + 4}" text-anchor="end" fill="#c3cedb">{v:+.0f}</text>'
    for color, c in curves:
        points = " ".join(
            f"{65 + 855 * i / (len(c) - 1):.2f},{y(v):.2f}" for i, v in enumerate(c)
        )
        out += f'<polyline points="{points}" stroke="{color}" fill="none" stroke-width="2"/>'
    months = pd.to_datetime(rows.day, utc=True).dt.month
    for month, key in zip(
        [1, 3, 5, 7, 9, 10],
        ["ม.ค.", "มี.ค.", "พ.ค.", "ก.ค.", "ก.ย.", "ต.ค."],
        strict=True,
    ):
        x = 65 + 855 * (months < month).sum() / len(months)
        out += f'<text x="{x:.1f}" y="253" fill="#b2c4d9">{key}</text>'
    return out + "</svg>"


def render():
    r = json.loads((OUT / "results.json").read_text(encoding="utf8"))
    faults = json.loads((OUT / "faults.json").read_text(encoding="utf8"))
    shock_rows = "".join(
        f"<tr><td>{seconds} วินาที</td><td>{s['trades']}</td><td>{cash(s['net_pnl'])}</td>"
        f"<td>{s['max_dd_pct']:.3f}%</td><td>{s['rejections']['stale']}</td></tr>"
        for seconds, s in faults.items()
    )
    for filename in ("trades.csv", "daily.csv"):
        if digest(OUT / filename) != r["artifacts"][filename]:
            raise ValueError("Unexpected ledger")
    trades = pd.read_csv(OUT / "trades.csv")
    base = trades[
        (trades.cost == "base")
        & (trades.book == "portfolio")
        & (trades.period == "oos")
    ]
    p = r["oos"]["base"]["portfolio"]
    if r["research_pass"] or r["promoted"] or abs(base.net.sum() - p["net_pnl"]) > 1e-6:
        raise ValueError("This findings page is for the rejected 2024 study only")
    rows = ""
    for period, name in (("oos", "ม.ค.–ต.ค."), ("holdout", "พ.ย.–ธ.ค.")):
        for mode, label in (("base", "ฐาน"), ("stress", "เพิ่มต้นทุน")):
            s = r[period][mode]["portfolio"]
            a, b = (s["contributions"]["TREND"], s["contributions"]["SIDEWAY"])
            rows += f"""<tr><td>{name} · {label}</td><td>{a["trades"]} / {b["trades"]}</td>
            <td>{cash(a["net_pnl"])}</td><td>{cash(b["net_pnl"])}</td><td>{cash(s["net_pnl"])}</td>
            <td>{s["sharpe"]:.2f}</td><td>{s["max_dd_pct"]:.2f}%</td><td>{s["day_dd_pct"]:.2f}%</td></tr>"""
    frows = ""
    for i, f in enumerate(r["folds"]):
        s = r["oos" if i < 5 else "holdout"]["base"]["portfolio"]
        net = s["fold_net"][f["test"][:10]]
        frows += f"""<tr><td>{f["test"][:7]} · {"OOS" if i < 5 else "Holdout"}</td><td>{f["training"]:,}</td>
        <td>{f["accuracy"]:.2%}</td><td>{f["persistence"]:.2%}</td><td>{cash(net)}</td></tr>"""
    risk = p["block95_usd"]
    return f"""<!doctype html><html lang="th"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Phase 6 · XAUUSD 2024</title><link rel="stylesheet" href="style.css">
    <style>.wrap{{max-width:1040px}}main.wrap{{padding:28px 0}}article{{margin-top:18px}}
    .chartarea svg{{display:block;width:100%;min-width:540px}}.chartarea{{overflow:auto}}
    h1{{font-size:clamp(23px,4vw,34px);margin:24px 0 6px}}p,li{{line-height:1.8}}.call{{font:600 26px var(--mono)}}
    td,th{{text-align:right}}.info{{max-width:75ch;color:#bac9da}}.row{{flex-wrap:wrap}}a:hover{{text-decoration:underline}}</style></head>
    <body><main class="wrap"><div class="row between"><a class="gold" href="/#model">← HybridXAU Dashboard</a>
    <span class="down">ไม่ผ่านเกณฑ์ · วิจัยเท่านั้น</span></div>
    <h1>XAUUSD <span class="gold">/</span> Walk-Forward 2024</h1>
    <p class="info">Phase 6 · ฝึก 6 เดือน ทดสอบ 2 เดือนต่อรอบ ราคา Bid/Ask สาธารณะ {r["ticks"]:,} รายการ
    สมมติค่าคอมมิชชัน 7 USD ต่อ lot ไปกลับและ slippage 0.05 ต่อขา ยังไม่ได้ยืนยันด้วยประวัติ IUX</p>
    <article class="padded"><h2>กำไรสะสมสุทธิ · ม.ค.–ต.ค.</h2>
    <div class="row between"><strong class="call">{cash(p["net_pnl"])} USD</strong>
    <div class="row"><span class="gold">━ ฐาน</span><span class="down">━ เพิ่มภาระสเปรดและ slippage เป็นสองเท่า</span></div></div>
    <div class="chartarea">{chart(pd.read_csv(OUT / "daily.csv"))}</div>
    <p class="note">คำนวณจากยอดปิดวัน เริ่มที่ 10,000 USD · ช่วงประมาณ 95% จากการสุ่มซ้ำเป็นบล็อก 5 วัน {risk[0]:+.2f} ถึง {risk[1]:+.2f} USD คร่อมศูนย์</p></article>
    <article class="padded"><h2>ผลในพอร์ตรวม · USD</h2><div class="scroll"><table>
    <thead><tr><th>ช่วงและต้นทุน</th><th>ไม้ Trend / Sideway</th><th>Trend</th><th>Sideway</th><th>สุทธิ</th><th>Sharpe</th><th>Max DD</th><th>DD รายวันสูงสุด</th></tr></thead>
    <tbody>{rows}</tbody></table></div>
    <p class="note">พ.ย.–ธ.ค. แยกทุนเริ่มต้นใหม่ ทั้งสองกลยุทธ์มีตัวอย่างต่ำกว่า 10 ไม้ต่อกลยุทธ์ · เพดาน Max DD 5% และหยุดเปิดไม้ใหม่เมื่อ DD รายวันถึง 2%</p></article>
    <article class="padded"><h2>จุดอ่อนที่ตรวจพบในช่วง OOS</h2><ul>
    <li>กำไรกลางราคา {p["gross"]:.2f} หักส่วนต่างราคา {p["spread_cost"]:.2f} ค่าไถล {p["slippage"]:.2f}
    ค่าคอมมิชชัน {p["commission"]:.2f} และผลจากการจำกัดราคา TP {p["limit_cap"]:.2f} USD</li>
    <li>ฝั่งซื้อ {(base.side == 1).sum()} จาก {len(base)} ไม้ · เมื่อตัด 5 ไม้กำไรสูงสุดออกจากรายการเดิม เหลือ {cash(base.net.sum() - base.net.nlargest(5).sum())} USD</li>
    <li>ถ้า 1 point = 0.001 เกณฑ์ 40 points จะยอมรับเพียง {(base.spread <= 0.04000001).sum()} ไม้จากรายการเดิม ต้องตรวจสเปกก่อนจำลองกับ IUX</li></ul></article>
    <article class="padded"><h2>ทดสอบราคาเข้าและออกขาดช่วง · OOS</h2>
    <div class="scroll"><table><thead><tr><th>เวลาขาดช่วง</th><th>เทรด</th><th>สุทธิ USD</th><th>Max DD</th><th>เกินเวลารอ</th></tr></thead>
    <tbody>{shock_rows}</tbody></table></div>
    <p class="note">จำลองการขาดราคาต้นแท่ง M15 ทุกแท่ง โดยคงสัญญาณเดิม กรณี 5 วินาทีเกินเพดาน 5% และกรณี 31 วินาทีไม่มีการซื้อขาย</p></article>
    <article class="padded"><h2>ทายสภาวะตลาดล่วงหน้า 1 ชั่วโมง</h2><div class="scroll"><table><thead>
    <tr><th>เดือนเริ่มทดสอบ</th><th>แถวฝึก</th><th>LightGBM</th><th>ใช้สภาวะเดิม</th><th>กำไรสุทธิ USD</th></tr></thead><tbody>{frows}</tbody></table></div>
    <p class="note">ความแม่นยำวัดการจัดกลุ่มตลาด อัตราชนะของการเทรดช่วง OOS เท่ากับ {p["win_rate"]:.2%}</p></article>
    <p class="note">ราคา tick โดย <a class="gold" href="{r["source"]}">CarlosSilva1 · XAUUSD ticks</a> · CC BY 4.0 · รวมแท่งและจำลองผลโดย HybridXAU</p>
    </main></body></html>"""


if __name__ == "__main__":
    (ROOT / "web/phase6.html").write_text(render(), encoding="utf8")
