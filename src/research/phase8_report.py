"""Build a static offline report for the Replay dashboard. No order controls."""

import json
from src.base import ROOT
from src.research.phase6_report import cash
from src.research.phase8 import OUT, BOOKS, MODES, freeze, sha

TITLES = {
    "instant": "ตรวจครั้งเดียว",
    "wait": "รอไม่เกิน 30 วินาที",
    "base": "รอ + โมเดลสภาพคล่อง",
    "stress": "เพิ่มต้นทุนสองเท่า",
    "delay": "ยืนยันราคาช้าขึ้น 1 วินาที",
}


def mc_cells(s):
    m = s["mc"]
    if not m:
        return '<td colspan="3">ไม่มีรายการให้สุ่ม</td>'
    lo, mid, hi = m["net_quantiles"]
    return f"<td>{m['p_loss']:.1%}</td><td>{lo:+,.2f} ถึง {hi:+,.2f}</td><td>{m['dd95_pct']:.2f}%</td>"


def pnl_bar(value, lim):
    w = 49 * abs(value) / lim
    x = 50 - w if value < 0 else 50
    color = "var(--red)" if value < 0 else "var(--green)"
    return f'<span class="bar"><b style="left:{x:.3f}%;width:{w:.3f}%;background:{color}"></b></span>'


def panel(r, key):
    data = r[key]
    p = data["base"]["portfolio"]
    splits = ""
    arms = ""
    mc = ""
    z = max(1, *[abs(data["base"][b]["net_pnl"]) for b in BOOKS])
    for b in BOOKS:
        s = data["base"][b]
        name = b.replace("_", " ").title()
        c = p["contributions"][b]
        splits += f"""<tr><td>{name}</td><td>{s["trades"]}</td><td>{pnl_bar(s["net_pnl"], z)}</td>
        <td>{cash(s["net_pnl"])}</td><td>{s["max_dd_pct"]:.2f}%</td>
        <td>{cash(data["stress"][b]["net_pnl"])}</td><td>{cash(data["delay"][b]["net_pnl"])}</td>
        <td>{c["trades"]}</td><td>{cash(c["net"])}</td></tr>"""
        mc += f"<tr><td>{name}</td>{mc_cells(s)}</tr>"
    for mode in MODES:
        s = data[mode]["portfolio"]
        arms += f"""<tr class="{"selected" if mode == "base" else ""}"><td>{TITLES[mode]}</td>
        <td>{s["intents"]}</td><td>{s["trades"]}</td><td>{cash(s["net_pnl"])}</td>
        <td>{s["max_dd_pct"]:.2f}%</td><td>{s["day_dd_pct"]:.2f}%</td><td>{len(s["audit"]["gaps"])}</td></tr>"""
    minimum = 30 if key == "oos" else 10
    names = ["มิ.ย.–ก.ย. 2026", "ต.ค.–พ.ย. 2026"]
    loss = f"{p['mc']['p_loss']:.1%}" if p["mc"] else "—"
    best = cash(p["without_best"]) if p["without_best"] is not None else "—"
    verdict = "ผ่านเกณฑ์วิจัย" if data["pass"] else "ไม่ผ่านเกณฑ์"
    return f"""<section class="view" id="{key}"><div class="row between"><h2>{names[key == "holdout"]} · พอร์ตรวม</h2><span class="tag gold">{verdict}</span></div>
    <div class="scores">
    <article>สุทธิหลังต้นทุน · USD<strong>{cash(p["net_pnl"])}</strong><small>เทรด {p["trades"]} ไม้ · Max DD {p["max_dd_pct"]:.2f}%</small></article>
    <article>ผลจากการรอราคา<strong>{cash(data["wait_delta"])}</strong><small>เทียบกับตรวจครั้งเดียว · USD</small></article>
    <article>ผลเพิ่มจากโมเดล<strong>{cash(data["liquidity_delta"])}</strong><small>เทียบกับรออย่างเดียว · USD</small></article>
    <article>เส้นทางที่ขาดทุน<strong>{loss}</strong><small>Monte Carlo จากยอดปิดวัน</small></article>
    </div>
    <article><h2>แยกทดสอบ 4 กลยุทธ์ · USD</h2>
    <div class="scroll"><table><thead><tr><th>กลยุทธ์</th><th>ไม้เดี่ยว</th><th></th><th>สุทธิเดี่ยว</th>
    <th>Max DD</th><th>เพิ่มต้นทุน</th><th>ช้า 1 วิ</th><th>ไม้ในพอร์ต</th><th>สุทธิในพอร์ต</th></tr></thead>
    <tbody>{splits}</tbody></table></div>
    <p class="note">ทุนเดี่ยวกลุ่มละ 10,000 USD · พอร์ตรวมใช้ทุนก้อนเดียวและถือได้ครั้งละหนึ่งไม้ จึงบวกยอดเดี่ยวแทนผลพอร์ตรวมไม่ได้ · ขั้นต่ำ {minimum} ไม้ต่อกลุ่ม</p></article>
    <article><h2>เปรียบเทียบการรับราคา</h2>
    <div class="scroll"><table><thead><tr><th>วิธีจำลอง</th><th>สัญญาณ</th><th>เทรด</th><th>สุทธิ USD</th>
    <th>Max DD</th><th>DD รายวันสูงสุด</th><th>ไม้ที่มีช่วงห่าง &gt;60 วิ</th></tr></thead>
    <tbody>{arms}</tbody></table></div>
    <p class="note">สองแถวสุดท้ายใช้โมเดลสภาพคล่องร่วมด้วย · หากตัดไม้ที่ได้ผลดีที่สุดออกจากรายการฐาน ยอดสุทธิจะเหลือ {best} USD</p></article>
    <article><h2>Monte Carlo · 10,000 เส้นทาง</h2>
    <div class="scroll"><table><thead><tr><th>กรณีฐาน</th><th>สัดส่วนขาดทุน</th><th>ช่วงกลาง 95% · USD</th><th>DD สิ้นวัน P95</th></tr></thead>
    <tbody><tr class="selected"><td>พอร์ตรวม</td>{mc_cells(p)}</tr>{mc}</tbody></table></div>
    <p class="note">สุ่มบล็อก 5 วัน รวมวันที่มีราคาแต่ไม่มีเทรด ใช้ยอดกำไรขาดทุนเดิมและไม่ปรับขนาด lot ตามเส้นทางจำลอง ความเสี่ยงระหว่างวันอาจสูงกว่าที่เห็นจากยอดปิดวัน ข้อมูลปริมาณน้อยทำให้ค่าประมาณไม่แน่นอน</p></article>
    </section>"""


def render():
    r = json.loads((OUT / "results.json").read_text(encoding="utf8"))
    if (
        r["protocol"] != freeze()
        or r["promoted"]
        or any(
            sha(OUT / name) != r["artifacts"][name]
            for name in ("daily.csv", "trades.csv", "decisions.csv")
        )
    ):
        raise ValueError("Evidence mismatch")
    months = "".join(
        f"""<tr><td>{m["month"]}</td><td>{m["intents"]}</td><td>{m["instant"]}</td>
    <td>{m["wait"]}</td><td>{m["kept"]}</td><td>{m["selected"]}</td><td>{m["fine"]}</td></tr>"""
        for m in r["monthly"]
    )
    return f"""<!doctype html><html lang="th"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>HybridXAU · Phase 8</title><link rel="stylesheet" href="style.css">
    <style>.wrap{{width:94%;max-width:1110px;padding:28px 0}}.row{{flex-wrap:wrap}}h1{{font-size:clamp(22px,4vw,34px);margin:26px 0 4px}}
    article{{padding:20px;margin:16px 0;min-width:0}}.note{{font-size:13px;line-height:1.8}}.scores{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}}
    .scores article{{margin:0}}strong{{display:block;font:600 26px var(--mono);margin:8px 0}}.selected{{background:#172536}}
    .view{{display:none}}#first:checked~#oos,#second:checked~#holdout{{display:block}}
    .pick{{position:absolute;opacity:0;pointer-events:none}}label{{cursor:pointer;display:inline-block;padding:10px 14px;color:var(--dim);border-bottom:2px solid var(--edge);margin:5px 0 12px}}
    .pick:focus-visible+label{{outline:2px solid var(--blue)}}.pick:checked+label{{color:var(--gold);border-color:var(--gold)}}a:hover{{text-decoration:underline}}
    .bar{{display:inline-block;width:96px;background:linear-gradient(90deg,transparent 49%,#526075 49% 51%,transparent 51%);height:16px;position:relative}}
    .bar b{{position:absolute;height:8px;top:4px;border-radius:2px}}@media(max-width:900px){{.scores{{grid-template-columns:repeat(2,1fr)}}article{{padding:14px}}}}
    @media(max-width:510px){{.scores{{gap:6px}}.scores article{{padding:10px;font-size:12px}}strong{{font-size:18px}}label{{font-size:12px;padding:8px}}}}</style></head>
    <body><main class="wrap"><div class="row between"><a class="gold" href="/#model">← HybridXAU Dashboard</a>
    <a class="muted" href="phase7.html">Phase 7 · 2025</a><span class="tag gold">RESEARCH ONLY</span></div>
    <h1>XAUUSD <span class="gold">/</span> Phase 8</h1>
    <p class="down">ไม่ผ่านเกณฑ์ · 19 มิ.ย. มีไม้ Trend Sell ที่ปิดตามเวลาไม่ได้เพราะขาดราคาประมาณ 53 ชั่วโมง ผล OOS รวมกำไรจำลอง 13.28 USD จากไม้ดังกล่าวเมื่อราคาเปิดอีกครั้ง ยังไม่รวมค่าถือข้ามคืน</p>
    <p class="note">ราคา tick สาธารณะ {r["test_ticks"]:,} รายการในช่วงทดสอบ · Walk-Forward ฝึก 6 เดือน ทดสอบ 2 เดือน · ผล IUX ยังไม่มีข้อมูลยืนยัน</p>
    <input class="pick" type="radio" name="period" id="first" checked><label for="first">OOS · มิ.ย.–ก.ย.</label>
    <input class="pick" type="radio" name="period" id="second"><label for="second">Holdout · ต.ค.–พ.ย.</label>
    {panel(r, "oos")}{panel(r, "holdout")}
    <article><h2>สภาพคล่องรายเดือน · ทุกสัญญาณก่อนคิวพอร์ต</h2><div class="scroll"><table>
    <thead><tr><th>เดือน</th><th>สัญญาณ</th><th>ทันที ≤0.40</th><th>รอ ≤0.40</th><th>ผ่านโมเดล</th><th>ผ่านทั้งคู่</th><th>รอ ≤0.040</th></tr></thead>
    <tbody>{months}</tbody></table></div><p class="note">สเปรด 40 points แปลงเป็น 0.40 เมื่อ point = 0.01 หรือ 0.040 เมื่อ point = 0.001 ตารางนี้ยังไม่หักสถานะที่ถืออยู่และการตรวจความเสี่ยงครั้งสุดท้าย</p></article>
    <p class="note">ข้อมูล Dukascopy ผ่าน <a class="gold" href="https://github.com/Touhid-HZ/xauusd-tick-data-2026">Touhid-HZ</a> · ค่าคอมมิชชันสมมติ 7 USD/lot ไปกลับ ค่าไถล 0.05 ต่อขา ไม่มีการเชื่อมบัญชีหรือส่งคำสั่งซื้อขายจากหน้านี้</p>
    </main></body></html>"""


if __name__ == "__main__":
    (ROOT / "web/phase8.html").write_text(render(), encoding="utf8")
