# Phase 19 MT5 Strategy Tester · `Phase19VABreakout.mq5`

- **ซอร์สโค้ด EA:** [`mql5/Experts/Phase19VABreakout/Phase19VABreakout.mq5`](../../mql5/Experts/Phase19VABreakout/Phase19VABreakout.mq5) (คอมไพล์ `0 errors, 0 warnings`)
- **ไฟล์ที่ติดตั้งใน MT5:** `C:\Program Files\MetaTrader 5\MQL5\Experts\Phase19VABreakout\Phase19VABreakout.ex5`
- **กลยุทธ์ที่รัน (Phase 19 ตัวล็อก — Strictly Point-in-Time):**
  - คำนวณ **Prior-Day 70% Volume Profile (`POC`, `VAH`, `VAL`, 40 bins)** จากแท่ง H1 ของวัน UTC ที่ปิดสมบูรณ์แล้วเท่านั้น (ไม่มี developing-day lookahead)
  - เข้าเมื่อแท่ง H1 ปิดทะลุ `VAH`/`VAL` พร้อมยืนยันด้วย H1 `delta_ratio` (`±0.05`) และ `cvd_6h` ฝั่งเดียวกัน
  - Hard SL = `2.0 × ATR(14)` บน H1, ออกเมื่อแท่ง H1 ปิดกลับข้าม `POC` หรือถือครบ `72` แท่ง H1 (3 วัน)
  - มี **Daily Equity Lock Guard (`-3.5%`)**, ใช้ `InpMagic = 19001` แยกจาก `Phase17Portfolio` (`17001`), บล็อกบัญชี Real อัตโนมัติ และค่าเริ่มต้น Demo เป็น log-only (`InpEnableDemoOrders = false`)

---

## ผลทดสอบจริงใน MT5 Strategy Tester (`XAUUSD`, `MetaQuotes-Demo`, ทุน `100,000 USD`)

| ชุดทดสอบ | ช่วงเวลา | โมเดล MT5 | Risk / Cap | จำนวนไม้ (L/S) | กำไรสุทธิ (USD) | Swap (USD) | Profit Factor | Sharpe | Max Equity DD (Rel) | รายงาน MT5 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **4 ปี · Risk 0.25% *(แนะนำใช้คู่ P17)*** | 2023.01.01–2026.12.16 | M1 OHLC | 0.25% / 0.50 | 833 (379L / 454S) | **+11,671.66** (+11.67%) | -1,315.02 | **1.12** | **0.79** | **5.89%** | [HTML](Phase19VA_XAUUSD_4Y_025.htm) · [กราฟ](Phase19VA_XAUUSD_4Y_025.png) |
| **4 ปี · Risk 0.50%** *(lock=1)* | 2023.01.01–2026.12.16 | M1 OHLC (99%) | 0.50% / 1.00 | 833 (379L / 454S) | **+24,000.89** (+24.00%) | -2,675.35 | **1.12** | **0.75** | **11.56%** | [HTML](Phase19VA_XAUUSD_4Y_050.htm) · [กราฟ](Phase19VA_XAUUSD_4Y_050.png) |
| **Real Ticks OOS (`11.1M ticks`)** | 2026.11.01–2026.12.16 | **Model=4 (100% real tick)** | 0.25% / 0.50 | 24 (9L / 15S) | **+1,033.16** (+1.03%) | -13.68 | **1.30** | **1.83** | **1.67%** | [HTML](Phase19VA_XAUUSD_RealTicks_NovDec26.htm) · [กราฟ](Phase19VA_XAUUSD_RealTicks_NovDec26.png) |

### ผลแยกรายปี (`XAUUSD`, รวม Swap จริงจาก MT5, comm 0.00)

| ปี | Risk `0.25%` (USD) | Risk `0.50%` (USD) |
|---|---:|---:|
| **2023** | -1,158.44 (224 ไม้) | -1,982.19 (224 ไม้) |
| **2024** | +2,984.22 (208 ไม้) | +5,733.94 (208 ไม้) |
| **2025** | +5,484.79 (200 ไม้) | +11,363.46 (200 ไม้) |
| **2026** (ถึง 16 ธ.ค.) | +4,361.09 (201 ไม้) | +8,885.68 (201 ไม้) |
| **รวม 4 ปี** | **+11,671.66** | **+24,000.89** |

---

## วิธีรันคู่กับ `Phase17Portfolio.ex5` บน MT5 เดียวกัน
- กราฟ `XAUUSD (H1)` แผ่นที่ 1 → วาง `Phase17Portfolio.ex5` (`InpMagic = 17001`, `InpRiskPct = 0.50`)
- กราฟ `XAUUSD (H1)` แผ่นที่ 2 → วาง `Phase19VABreakout.ex5` (`InpMagic = 19001`, `InpRiskPct = 0.25`)
- ความสัมพันธ์รายวันระหว่าง 2 EA นี้บนทอง 23 ปีอยู่ที่ **`-0.011`** (แทบไม่ซ้อนกัน) และรวมกันบนทอง 4 ปี (`2023–2026`, `MetaQuotes-Demo`) ทำกำไรสุทธิรวม `~+36,445 USD` (`+36.4%`)
- **ข้อควรระวัง:** เพราะ `Phase19VABreakout` เทรดบ่อย (~208 ไม้/ปี) บนโบรกเกอร์ที่มีค่าคอมมิชชันสูง (เช่น 7 USD/lot) จะกินกำไรไปบางส่วน จึงแนะนำใช้กับโบรกเกอร์สเปรด+คอมต่ำ หรือ CME Futures (`GC`/`MGC`) ที่ต้นทุนรวม ~0.8 bps
