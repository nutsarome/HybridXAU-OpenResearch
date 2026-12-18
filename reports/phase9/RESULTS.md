# Phase 9A · รายงานผลทดลอง Holiday Guard, Spread Persistence และ CPCV Meta-Selector

**สถานะวิจัย**: **ไม่ผ่านเกณฑ์** · **ไม่มีการอนุมัติโมเดล (Promoted = False) · ไม่แตะ EA / VETO**

> **ข้อจำกัดสำคัญ**: ช่วงทดสอบ มิ.ย.–พ.ย. 2026 เคยถูกวิเคราะห์ใน Phase 8 แล้ว และข้อมูลสาธารณะ GitHub ปี 2026 มีถึง `w49` (ต้น ธ.ค.) จึงยังไม่มี Holdout อิสระ 2 เดือนใหม่ และ **ผล IUX ยังไม่ยืนยัน** จนกว่าจะมี `IUXDemoCosts.csv`

## 1. ผลตรวจปฏิทินวันหยุด CME Globex Gold (`pandas_market_calendars`)

- ตรวจช่องว่างราคา > 1 ชม. ที่ไม่ใช่ปิดรายวัน/สุดสัปดาห์ปกติ ตลอด ธ.ค. 2025 – พ.ย. 2026: พบ **11 ครั้ง**
- ตรงกับตาราง `CMEGlobex_Gold` ล่วงหน้า: **11/11 ครั้ง** (ความคลาดเคลื่อนไม่เกิน 1.1 นาที, รวม 19 มิ.ย. Juneteenth และ 3 ก.ค. ปิด 17:00 UTC) · Outage นอกตาราง: **0 ครั้ง**
- จำนวนไม้ที่ปิดข้ามวันไม่ได้ (missed same-day exit) หลังใช้ CME Holiday Guard: **0 ไม้** (Phase 8 เดิมมี 1 ไม้ที่ 19 มิ.ย.)

## 2. เปรียบเทียบ 3 กลยุทธ์บนพอร์ตรวม (เริ่ม 10,000 USD ใหม่แต่ละช่วง)

| ช่วง | กลยุทธ์ | โหมด | ไม้ | สุทธิ USD | Gross USD | PF | Max DD | Missed Exit | PBO (CPCV) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| OOS | `fixed_4book` | base | 88 | -97.04 | -34.67 | 0.85 | 2.10% | 0 | 78% |
| OOS | `fixed_4book` | stress | 84 | -157.71 | -47.19 | 0.76 | 2.39% | 0 | 78% |
| OOS | `fixed_4book` | delay | 8 | -53.70 | -47.65 | 0.34 | 0.72% | 0 | 78% |
| OOS | `adaptive_meta` | base | 30 | -103.59 | -81.48 | 0.59 | 1.39% | 0 | 78% |
| OOS | `adaptive_meta` | stress | 30 | -121.21 | -81.48 | 0.55 | 1.49% | 0 | 78% |
| OOS | `adaptive_meta` | delay | 6 | -55.74 | -51.53 | 0.17 | 0.56% | 0 | 78% |
| OOS | `vol_expansion` | base | 6 | +25.12 | +29.06 | 2.37 | 0.30% | 0 | 78% |
| OOS | `vol_expansion` | stress | 6 | +21.86 | +29.06 | 2.11 | 0.31% | 0 | 78% |
| OOS | `vol_expansion` | delay | 0 | +0.00 | +0.00 | — | 0.00% | 0 | 78% |
| HOLDOUT | `fixed_4book` | base | 62 | +280.56 | +319.93 | 1.81 | 1.06% | 0 | 78% |
| HOLDOUT | `fixed_4book` | stress | 60 | +223.69 | +293.79 | 1.62 | 0.96% | 0 | 78% |
| HOLDOUT | `fixed_4book` | delay | 16 | +121.01 | +130.42 | 2.54 | 0.60% | 0 | 78% |
| HOLDOUT | `adaptive_meta` | base | 0 | +0.00 | +0.00 | — | 0.00% | 0 | 78% |
| HOLDOUT | `adaptive_meta` | stress | 0 | +0.00 | +0.00 | — | 0.00% | 0 | 78% |
| HOLDOUT | `adaptive_meta` | delay | 0 | +0.00 | +0.00 | — | 0.00% | 0 | 78% |
| HOLDOUT | `vol_expansion` | base | 4 | -1.26 | +2.11 | 0.97 | 0.44% | 0 | 78% |
| HOLDOUT | `vol_expansion` | stress | 4 | -4.03 | +2.11 | 0.90 | 0.45% | 0 | 78% |
| HOLDOUT | `vol_expansion` | delay | 0 | +0.00 | +0.00 | — | 0.00% | 0 | 78% |

## 3. Spread Persistence (ความคงอยู่ของสเปรด ≤ 0.40 USD หลังพบราคาแรก)

| ช่วง | กลยุทธ์ | สัญญาณ | พบ ≤0.40 ใน 30s | คงอยู่ +0.5s | คงอยู่ +1.0s | ต่อเนื่องเต็ม 1.0s |
|---|---|---:|---:|---:|---:|---:|
| OOS | `fixed_4book` | 466 | 299 (64.2%) | 26 (8.7%) | 12 (4.0%) | 4 (1.3%) |
| OOS | `adaptive_meta` | 179 | 119 (66.5%) | 13 (10.9%) | 9 (7.6%) | 4 (3.4%) |
| OOS | `vol_expansion` | 18 | 9 (50.0%) | 2 (22.2%) | 0 (0.0%) | 0 (0.0%) |
| HOLDOUT | `fixed_4book` | 262 | 241 (92.0%) | 53 (22.0%) | 51 (21.2%) | 14 (5.8%) |
| HOLDOUT | `adaptive_meta` | 0 | 0 (0.0%) | 0 (—) | 0 (—) | 0 (—) |
| HOLDOUT | `vol_expansion` | 5 | 4 (80.0%) | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) |

## 4. MFE vs Random Walk (`1/(1+x)`) และ Matched-Frequency Null Test (โหมด base)

| ช่วง | กลยุทธ์ | ไม้ที่ตรวจ | P(+1R ก่อน −1R) *(สุ่ม 0.500)* | P(+2R ก่อน −1R) *(สุ่ม 0.333)* | Gross 4h (R) | ชนะ Null P95 |
|---|---|---:|---:|---:|---:|---|
| OOS | `fixed_4book` | 88 | 0.494 | 0.329 | -0.1978R | False |
| OOS | `adaptive_meta` | 30 | 0.467 | 0.267 | -0.4214R | False |
| OOS | `vol_expansion` | 6 | 0.833 | 0.667 | +0.5670R | False |
| HOLDOUT | `fixed_4book` | 62 | 0.655 | 0.552 | +0.4825R | True |
| HOLDOUT | `adaptive_meta` | 0 | — | — | — | False |
| HOLDOUT | `vol_expansion` | 4 | 0.500 | 0.500 | +0.5544R | False |

## 5. ผล CPCV แต่ละรอบฝึก (Adaptive NO-TRADE Book Selection)

- รอบทดสอบ `2026-06-01`: PBO=86.7% · เปิด=['NONE (ALL NO-TRADE)'] · ปิด(NO-TRADE)=['TREND_BUY', 'TREND_SELL', 'SIDEWAY_BUY', 'SIDEWAY_SELL']
- รอบทดสอบ `2026-08-01`: PBO=60.0% · เปิด=['TREND_SELL'] · ปิด(NO-TRADE)=['TREND_BUY', 'SIDEWAY_BUY', 'SIDEWAY_SELL']
- รอบทดสอบ `2026-10-01`: PBO=86.7% · เปิด=['NONE (ALL NO-TRADE)'] · ปิด(NO-TRADE)=['TREND_BUY', 'TREND_SELL', 'SIDEWAY_BUY', 'SIDEWAY_SELL']

## 6. ความถูกต้องและ Zero-Lookahead Audit

- ทดสอบตัดอนาคตและสุ่มแก้ OHLC/volume/spread หลังจุดตัด 3 รอบ (2026-07-12, 2026-09-12, 2026-11-12): feature_changes = **0**, signal_changes = **0**
- ตรวจลำดับ tick, ราคาเข้า/ออก, SL/TP และงบความเสี่ยงครบทุกไม้รวม **404 รายการ**
