# Phase 18 · นำร่องสาย Futures / Order Flow (VA Breakout + Real Delta/CVD + `quant_kit`)

- **Point-in-Time Leakage Audit (`quant_kit.audit_point_in_time`):** ✅ ผ่าน 100% ทุกตลาด (ไม่รั่วอนาคต)
- **จำนวนสมมติฐานทั้งหมดที่ลงโทษใน DSR:** `n_trials = 16` (4 กลยุทธ์ × 4 ตลาด)
- **กลยุทธ์ที่ผ่านเกณฑ์ OOS ครบทุกด่าน (PIT + OOS>0 + Stress 2x>0 + DSR≥0.95):** **0/16** (ไม่มี)

> ตลาด Crypto (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`) ใช้ **Real Exchange Order Flow (`taker_buy_vol`)** จริงจาก Binance (2020–2026) ส่วน `GC_GOLD` ใช้ข้อมูลแท่ง H1 ทองคำในเครื่อง (2018–2026, ไม่มี L2 จริง — ระบุแยกชัดเจน)

## 1. ตารางผลทดสอบ IS vs OOS (หลังหักต้นทุน Futures จริง + ตรวจ DSR)

| ตลาด | กลยุทธ์ | IS Mean R (ไม้) | OOS Mean R (ไม้) | OOS Stress 2x | OOS Sharpe | OOS PSR | **OOS DSR (N=16)** | MinTRL (ปี) | ผ่านเกณฑ์ |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **BTCUSDT** | `va_breakout_pure` | -0.021 (1629) | -0.014 (1142) | -0.126 | -0.13 | 0.396 | **0.021** | ∞ | ❌ |
| **BTCUSDT** | `va_breakout_orderflow` | -0.012 (968) | +0.024 (774) | -0.085 | +0.18 | 0.648 | **0.070** | 79.0 | ❌ |
| **BTCUSDT** | `va_reversion_orderflow` | -0.155 (503) | -0.201 (532) | -0.344 | -2.16 | 0.000 | **0.000** | ∞ | ❌ |
| **BTCUSDT** | `orderflow_cvd_breakout` | +0.058 (201) | +0.001 (424) | -0.113 | +0.01 | 0.508 | **0.037** | 28123.7 | ❌ |
| **ETHUSDT** | `va_breakout_pure` | +0.017 (1537) | +0.017 (1167) | -0.073 | +0.14 | 0.612 | **0.060** | 140.2 | ❌ |
| **ETHUSDT** | `va_breakout_orderflow` | +0.041 (980) | +0.033 (771) | -0.058 | +0.21 | 0.677 | **0.077** | 54.3 | ❌ |
| **ETHUSDT** | `va_reversion_orderflow` | -0.177 (605) | -0.214 (496) | -0.330 | -2.31 | 0.000 | **0.000** | ∞ | ❌ |
| **ETHUSDT** | `orderflow_cvd_breakout` | -0.055 (236) | -0.034 (334) | -0.125 | -0.19 | 0.350 | **0.017** | ∞ | ❌ |
| **SOLUSDT** | `va_breakout_pure` | +0.004 (1288) | -0.077 (1159) | -0.166 | -0.85 | 0.054 | **0.001** | ∞ | ❌ |
| **SOLUSDT** | `va_breakout_orderflow` | -0.030 (825) | +0.013 (722) | -0.073 | +0.09 | 0.573 | **0.050** | 338.4 | ❌ |
| **SOLUSDT** | `va_reversion_orderflow` | -0.122 (610) | -0.233 (580) | -0.348 | -2.67 | 0.000 | **0.000** | ∞ | ❌ |
| **SOLUSDT** | `orderflow_cvd_breakout` | -0.025 (312) | +0.023 (380) | -0.067 | +0.17 | 0.638 | **0.070** | 91.8 | ❌ |
| **GC_GOLD** | `va_breakout_pure` | +0.022 (1337) | +0.100 (1045) | +0.081 | +0.85 | 0.985 | **0.593** | 3.3 | ❌ |
| **GC_GOLD** | `va_breakout_orderflow` | +0.009 (1038) | +0.147 (842) | +0.129 | +1.06 | 0.998 | **0.791** | 1.9 | ❌ |
| **GC_GOLD** | `va_reversion_orderflow` | -0.133 (951) | -0.099 (719) | -0.124 | -0.99 | 0.009 | **0.000** | ∞ | ❌ |
| **GC_GOLD** | `orderflow_cvd_breakout` | -0.042 (1080) | +0.029 (847) | +0.011 | +0.32 | 0.778 | **0.142** | 26.2 | ❌ |

## 2. เปรียบเทียบผลของการเติม Real Order Flow (Delta/CVD) บน VA Breakout

| ตลาด | `va_breakout_pure` (OOS R) | `va_breakout_orderflow` (OOS R) | ผลต่าง (Order Flow ช่วยไหม?) |
|---|---:|---:|---|
| **BTCUSDT** | -0.014 | +0.024 | +0.038 (ดีขึ้น) |
| **ETHUSDT** | +0.017 | +0.033 | +0.016 (ดีขึ้น) |
| **SOLUSDT** | -0.077 | +0.013 | +0.090 (ดีขึ้น) |
| **GC_GOLD** | +0.100 | +0.147 | +0.047 (ดีขึ้น) |

## 4. ข้อจำกัดสำคัญ

- ข้อมูล `BTCUSDT`/`ETHUSDT`/`SOLUSDT` เป็น H1 bar พร้อม Real Taker Buy Volume (ไม่ใช่ Level-2 Order Book / Footprint ระดับ tick); ส่วน `GC_GOLD` ใช้บาร์ H1 ทองคำในเครื่อง ไม่มี CME MBO/L2 จริง
- การทดสอบใช้เกณฑ์ strict PIT (`available_at = day + 1d`) เพื่อกัน developing-VA lookahead และลงโทษ `n_trials = 16` ตามมาตรฐาน `Aurum v2`
