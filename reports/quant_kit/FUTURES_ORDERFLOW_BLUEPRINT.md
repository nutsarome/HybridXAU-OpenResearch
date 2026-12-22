# Quant Kit Blueprint · นำ 3 ชั้นจาก Aurum v2 ไปต่อยอดสาย Futures / Order Flow

ชุดเครื่องมือแบบ Standalone พร้อมใช้งานทันที (ไม่มี dependency ผูกกับโค้ด MT5 เดิม ก๊อปไฟล์เดียวไปใช้ในโปรเจกต์ Futures / Order Flow ใหม่ได้เลย):

- **โค้ดพร้อมใช้:** [`src/research/quant_kit.py`](../../src/research/quant_kit.py)
- **ชุดทดสอบอัตโนมัติ:** [`tests/test_quant_kit.py`](../../tests/test_quant_kit.py) (ผ่านครบ 120/120 unit tests + `ruff`)
- **แรงบันดาลใจ:** โครงสร้าง Point-in-time (`pit.py`), Volatility Targeting (`sizing.py`), และ Deflated Sharpe (`stats.py`) จาก `zero-was-here/tradingbot` (*Aurum v2*)

---

## 1. Point-in-Time (PIT) Alignment & Leakage Audit — กันบั๊กหลอกตาใน Volume Profile / Order Flow

บั๊กที่พบบ่อยที่สุดในงานวิจัย **VA Breakout / Volume Profile / Footprint / Multi-TF** คือการเผลอเอา **Developing VAH/VAL/POC ของวันนี้** หรือ **ค่า mean/std ทั้งไฟล์** ไปใช้กับแท่งช่วงเช้า ทำให้ Backtest สวยปลอม

### วิธีใช้งานในโปรเจกต์ Futures ใหม่
1. **ทุกข้อมูลต่าง Timeframe ต้องติดคอลัมน์ `available_at` (UTC)** เช่น Prior-Day `VAH/VAL/POC` ของ CME Globex จะพร้อมใช้หลังปิดวัน (`22:00 UTC`), ข่าว CPI/FOMC พร้อมใช้หลังเวลาประกาศจริง แล้วรวมด้วย `asof_join`:
   ```python
   from src.research.quant_kit import asof_join

   va_aligned = asof_join(
       decision_times=bars["available_at"],
       right=prior_day_va_df,  # มีคอลัมน์ available_at, vah, val, poc
       columns=["vah", "val", "poc"],
       tolerance=pd.Timedelta(days=3),
   )
   ```
2. **รัน `audit_point_in_time` กับทุกฟีเจอร์ (CVD, Delta, Imbalance, VA Breakout, Regime) ก่อน Backtest เสมอ:**
   ```python
   from src.research.quant_kit import audit_point_in_time

   report = audit_point_in_time(build_orderflow_features, bars_df)
   assert report.passed, report.problems
   ```
   - ฟังก์ชันจะสุ่มเปลี่ยนข้อมูลหลังจุดตัด (`perturbed`) และหั่นข้อมูลทิ้ง (`truncated`) แล้วตรวจว่าทุกแถว `<= cutoff` มีค่าตรงกันระดับบิต หากมี `shift(-1)`, full-sample z-score, `rolling(center=True)` หรือ `bfill` จะฟ้องทันที
   - **ผลตรวจกับระบบของเราเอง:** `phase13.signals` ผ่าน `audit_point_in_time` **100%** (ไม่รั่วอนาคต)

---

## 2. Deflated Sharpe Ratio (DSR) & MinTRL — ตัวตัดจบ Overfitting เมื่อลองหลายกลยุทธ์

เวลาลองปรับเงื่อนไข VA Breakout / CVD / Imbalance หลายสิบแบบ (เช่น `n_trials = 50`) การได้ Sharpe สูงอาจเกิดจากดวงล้วนๆ `sharpe_audit` ใช้สูตรของ Bailey & López de Prado (2012, 2014) แก้ทั้ง **Multiple Testing**, **Skewness**, และ **Pearson Kurtosis** พร้อมคำนวณ **MinTRL** (ต้องมีข้อมูลกี่วัน/กี่ปีถึงจะพิสูจน์ได้ว่าไม่ใช่ดวง):

```python
from src.research.quant_kit import sharpe_audit

audit = sharpe_audit(
    daily_returns,
    n_trials=30,      # จำนวนสูตร/พารามิเตอร์ทั้งหมดที่ลองสแกนจริง (ห้ามโกงตัวเลข!)
    periods=252.0,    # 252 สำหรับรายวัน, 12 สำหรับรายเดือน
    dsr_bar=0.95,
)
print(audit)  # ตรวจ audit["dsr"] >= 0.95 และ audit["min_trl_years"]
```

### ตัวอย่างผลจริงเมื่อนำ `sharpe_audit` มาวัดระบบของเราเอง

| ชุดข้อมูล | `n_obs` | `n_trials` | Sharpe/ปี | Skew | Pearson Kurt | PSR | **DSR** | MinTRL | ผ่านเกณฑ์ `DSR ≥ 0.95` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Phase 13 OOS แท้ (`2004–2017`)** | 161 เดือน | 1 *(ล็อก OOS)* | 0.567 | +1.027 | 4.539 | 0.9874 | **0.9874** | 7.29 ปี | ✅ |
| **Phase 13 (ถ้าสมมติว่าไม่แยก OOS และลงโทษ 70 ครั้ง)** | 161 เดือน | 70 | 0.567 | +1.027 | 4.539 | 0.9874 | **0.3597** | 7.29 ปี | ❌ *(เห็นชัดว่าทำไม OOS แท้จึงสำคัญ)* |
| **Phase 16/17 พอร์ต `XAUUSD + BTC + SOL`** | 76 เดือน | 13 *(ลงโทษ 13 ตลาด)* | 1.222 | +2.034 | 8.733 | 1.0000 | **0.9693** | 1.03 ปี | ✅ |

---

## 3. Volatility Targeting + Drawdown De-Risking + Rebalance Deadband — จัดการขนาดสัญญา Futures

แทนที่จะยิง `1 contract` คงที่ทุกสภาวะตลาด (ซึ่งช่วง VIX/ATR พุ่งจะเสี่ยงเกินกรอบ ส่วนช่วงตลาดนิ่งจะเสียโอกาส) ใช้ `VolTargetSizer` คู่กับ `CME_PRESETS` (`GC`, `MGC`, `NQ`, `MNQ`, `ES`, `MES`):

- **Inverse-Vol Scaling:** $\text{notional} = f \cdot \frac{\sigma_{\text{target}}}{\max(\sigma_{\text{ann}}, \sigma_{\min})} \cdot \text{equity}$
- **ปัดเศษเข้าหาศูนย์เสมอ (`round_toward_zero`):** ป้องกันการปัดขึ้นจนเสี่ยงเกินกรอบ
- **Drawdown De-Risking:** ลดขนาดสัญญาอัตโนมัติเป็นขั้น (เช่น DD 5% → ลดเหลือ `0.5x`, DD 8% → ลดเหลือ `0.25x`) เหมาะมากกับกฎ Trailing DD ของ Prop Firm สาย Futures (Apex / Topstep)
- **Rebalance Deadband (`rebalance_band = 0.15`):** งดปรับสัญญาจุกจิกเพื่อประหยัดค่าคอมมิชชัน CME และสเปรด แต่ **ไม่เคยขัดขวางการกลับฝั่งหรือปิดเป็น 0**

```python
from src.research.quant_kit import CME_PRESETS, VolTargetSizer

sizer = VolTargetSizer(
    target_vol=0.15,
    max_leverage=4.0,
    rebalance_band=0.15,
    kelly_cap=0.35,
    drawdown_derisk=((0.05, 0.50), (0.08, 0.25)),
)

bd = sizer.breakdown(
    forecast=1.0,          # สัญญาณ [-1, +1] จาก VA Breakout / Order Flow
    vol_ann=0.18,          # annualized volatility จาก EWMA / HAR-RV
    equity=50_000.0,
    price=3000.0,          # ราคา CME Micro Gold (MGC)
    instrument=CME_PRESETS["MGC"],
    current_qty=0.0,
    drawdown=0.02,
)
print(bd.final_qty, bd.caps_hit)
```

---

## เช็กลิสต์ก่อนลงสนาม Futures / Order Flow ทุกครั้ง

1. **PIT Check:** ทุกฟีเจอร์ (Volume Profile, CVD, Delta, Session) ผ่าน `audit_point_in_time` 100%
2. **Real Cost:** ใส่ค่า Exchange + Clearing + NFA + Broker commission + 1–2 ticks slippage ต่อขาตั้งแต่รอบแรก
3. **DSR Gate:** นับจำนวน `n_trials` ที่ลองจริงทุกครั้ง — ถ้า `DSR < 0.95` หรือข้อมูลสั้นกว่า `MinTRL` ห้ามลงเงินจริง
4. **Sizing:** เริ่มจาก Micro Futures (`MGC`, `MNQ`, `MES`) คู่กับ `VolTargetSizer` + `drawdown_derisk` ก่อนขยับไป Full Contract (`GC`, `NQ`, `ES`)
