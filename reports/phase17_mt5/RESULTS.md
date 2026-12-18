# Phase 17 MT5 Strategy Tester · `Phase17Portfolio.mq5`

- **ซอร์สโค้ด EA:** [`mql5/Experts/Phase17Portfolio/Phase17Portfolio.mq5`](../../mql5/Experts/Phase17Portfolio/Phase17Portfolio.mq5) (คอมไพล์ `0 errors, 0 warnings`)
- **ไฟล์ที่ติดตั้งใน MT5:** `C:\Program Files\MetaTrader 5\MQL5\Experts\Phase17Portfolio\Phase17Portfolio.ex5`
- **ความสามารถที่เพิ่มจาก `Phase13Tester.mq5`:**
  1. **Phase 17 Daily Equity Lock Guard (ตรวจทุก Tick):** ติดตาม Equity ระหว่างวันเทียบกับยอดต้นวัน 00:00 UTC (`InpLockReferencePeak=false`) หรือยอดสูงสุดระหว่างวัน (`true`) เมื่อย่อถึง `InpDailyLockPct` (ค่าเริ่มต้น `3.5%`) จะ **บังคับปิดทุกไม้ที่มี `InpMagic` เดียวกันทันที** (`P17 daily_lock`) และล็อกงดเปิดไม้ใหม่ทั้งพอร์ตตลอดวัน UTC นั้นผ่าน `GlobalVariable`
  2. **Multi-Asset Portfolio Ready (`XAUUSD + BTCUSD + SOLUSD`):** ใช้ `InpMaxSpreadBps = 25.0` (ค่าเริ่มต้นเมื่อ `InpMaxSpreadPoints = 0`) เพื่อรองรับหลายตลาดพร้อมกัน และแชร์ `InpMagic = 17001` ข้ามหลายกราฟ
  3. **ความปลอดภัย:** บล็อกบัญชี Real อัตโนมัติ (`ACCOUNT_TRADE_MODE_DEMO`), ค่าเริ่มต้นบนกราฟ Demo สดคือ `InpEnableDemoOrders = false` (log-only)

---

## ผลทดสอบยืนยันใน MT5 Strategy Tester (`XAUUSD`, `MetaQuotes-Demo`, `2023.01.01–2026.12.16`, Model=1 99%)

| ชุดทดสอบ | ทุนเริ่ม (USD) | Risk / LotCap | Daily Lock | จำนวนไม้ | ล็อกปิดระหว่างวัน | กำไรสุทธิ (USD) | % ผลตอบแทน | Profit Factor | Sharpe | Max Equity DD (Rel) | รายงาน MT5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Preset แนะนำ (`0.50%`)** | 100,000 | 0.50% / 0.50 | -3.5% | 107 | 0 ครั้ง | **+24,773.74** | **+24.77%** | **2.15** | **2.28** | **4.90%** | [HTML](Phase17Portfolio_XAUUSD_050_Lock35.htm) · [กราฟ](Phase17Portfolio_XAUUSD_050_Lock35.png) |
| **Stress Test Guard (`1.00%`)** | 100,000 | 1.00% / 1.00 | -3.5% | 107 | **1 ครั้ง** | **+58,856.28** | **+58.86%** | **2.22** | **2.38** | **9.56%** | [HTML](Phase17Portfolio_XAUUSD_100_Lock35.htm) · [กราฟ](Phase17Portfolio_XAUUSD_100_Lock35.png) |

### ผลแยกรายปี (`XAUUSD`, รวม Swap จริงของ MT5, comm 0.00)

| ปี | `0.50%` Lock -3.5% (USD) | `1.00%` Lock -3.5% (USD) |
|---|---:|---:|
| **2023** | -791.92 | -1,666.39 |
| **2024** | +4,835.25 | +9,659.54 |
| **2025** | +9,807.29 | +21,353.44 |
| **2026** (ถึง 16 ธ.ค.) | +10,923.12 | +29,509.69 |
| **รวม 4 ปี** | **+24,773.74** | **+58,856.28** |

---

## วิธีใช้งานใน MT5 สำหรับพอร์ต 3 ตลาด (`XAUUSD + BTCUSD + SOLUSD`)

1. เปิดกราฟ **H1** ทั้ง 3 ตลาด (`XAUUSD`, `BTCUSD`, `SOLUSD` บนโบรกเกอร์ Demo ที่มีครบ)
2. ลาก `Phase17Portfolio.ex5` วางบนทั้ง 3 กราฟ โดยใช้ **`InpMagic = 17001`** เหมือนกันทั้ง 3 กราฟ
3. ตั้งค่าแนะนำ:
   - `InpRiskPct = 0.50` · `InpLotCap = 0.50`
   - `InpEnableDailyLock = true` · `InpDailyLockPct = 3.5` (หรือ `false` หากใช้พอร์ตส่วนตัวที่ไม่ต้องการให้ปิดกำไรลอยระหว่างวัน)
   - `InpLockCloseAllMagic = true` (เชื่อม Daily Lock ข้ามทั้ง 3 กราฟ)
   - เริ่มต้นด้วย `InpEnableDemoOrders = false` และ `InpWriteLog = true` เพื่อเช็คความตรงของสัญญาณก่อนเสมอ
