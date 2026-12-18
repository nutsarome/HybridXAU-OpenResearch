# Phase 13 · คู่มือ Demo forward test (Ichimoku H4)

EA: [Phase13Ichimoku.mq5](../../mql5/Experts/Phase13Ichimoku/Phase13Ichimoku.mq5) · ตัวตรวจผล: [phase13_forward.py](../../src/research/phase13_forward.py) · กฎเดียวกับ [phase13.py](../../src/research/phase13.py)

EA ทำงานเฉพาะบัญชี **Demo** เท่านั้น ถ้าเป็นบัญชีจริงจะไม่ยอมเริ่ม แยกจาก HybridXAU (magic 13013) และไม่แตะ VETO หรือ bridge

## 0. เตรียมบัญชี

- เปิดบัญชี MT5 Demo สกุล USD ทุน **อย่างน้อย 50,000 USD** (แนะนำ 100,000)
- ที่ทุน 10,000 USD ความเสี่ยง 0.25% เท่ากับ 25 USD ซึ่งน้อยกว่าความเสี่ยงของ 0.01 lot เมื่อ SL 2 ATR บน H4 (ประมาณ 30–50 USD ที่ราคาทองปัจจุบัน) EA จึงจะข้ามทุกสัญญาณ (`min_lot_above_risk`)
- ไฟล์ EA ถูกคัดลอกไว้ที่ `C:\Program Files\MetaTrader 5\MQL5\Experts\Phase13Ichimoku\` แล้ว ถ้า Navigator ไม่เห็น ให้คลิกขวาที่ Expert Advisors แล้วเลือก Refresh

## 1. ตรวจความตรงกัน (ยังไม่ส่งคำสั่ง)

1. เปิดกราฟ XAUUSD (timeframe ใดก็ได้) บนบัญชี Demo
2. ลาก `Phase13Ichimoku` ลงกราฟ ตั้ง `InpEnableDemoOrders = false` (ค่าเริ่มต้น) ไม่ต้องเปิด Algo Trading
3. EA จะเขียนประวัติแท่ง H4 (UTC) ลง `MQL5\Files\Phase13Ichimoku_log.csv`
4. รันตัวตรวจ:

```powershell
Set-Location 'D:\Ai agent Xauusd'
.\.venv\Scripts\python.exe -B -m src.research.phase13_forward
```

ต้องได้ "สัญญาณไม่ตรง **0** ครั้ง" ก่อนไปขั้นต่อไป ถ้าไม่ใช่ 0 ให้หยุดแล้วส่งไฟล์ log ให้ AI ตรวจ

## 2. เริ่ม forward test

1. ถอด EA ออก แล้วลากใส่ใหม่โดยตั้ง `InpEnableDemoOrders = true`
2. เปิด Algo Trading เฉพาะ terminal ที่ล็อกอินบัญชี Demo
3. เปิดเครื่องและ MT5 ทิ้งไว้ EA ตัดสินใจเฉพาะตอนแท่ง H4 (UTC 00, 04, 08, 12, 16, 20) ปิดตัว และตรวจทุก 1 นาที

| ค่า | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| InpRiskPct | 0.25 | % ของ equity ที่เสี่ยงถึง SL |
| InpLotCap | 0.10 | lot สูงสุด |
| InpMaxDailyDD | 2.0 | หยุดเปิดไม้ใหม่เมื่อ equity ต่ำกว่าจุดสูงสุดของวัน (UTC) 2% |
| InpMaxSpreadPoints | 40 | ข้ามสัญญาณถ้าสเปรดเกิน 40 points |
| InpStopATR | 2.0 | SL = 2 × ATR(14) H4 |

อย่าแก้ค่าเหล่านี้ระหว่างทดสอบ ถ้าแก้ ผลจะเทียบกับ backtest ไม่ได้

## 3. ติดตามผล

รันคำสั่งเดิมทุกเดือน ผลจะถูกเขียนที่ [FORWARD.md](FORWARD.md) และ `forward_trades.csv`

- กฎนี้มีราว 27 ไม้ต่อปี ต้องรอ **อย่างน้อย 30 ไม้ (ประมาณ 1 ปี)** ก่อนสรุป
- เป้าเทียบจาก backtest 2004–2017: mean +0.183R ต่อไม้, ชนะ ~37%
- **หยุดทดสอบทันที** ถ้า DD ของบัญชีทดสอบเกิน 5%, สัญญาณไม่ตรงกับ Python, หรือ EA เปิดไม้ที่ไม่มีในบันทึก

## ข้อจำกัด

- เวลา UTC คำนวณจากส่วนต่างเวลาเซิร์ฟเวอร์ปัจจุบัน แท่งเก่าที่อยู่คนละฝั่งของวันเปลี่ยนเวลา (DST) อาจเลื่อน 1 ชั่วโมง ซึ่งการตรวจความทนทานพบว่าไม่เปลี่ยนผลมาก
- EA ถือได้ทีละ 1 ไม้ ส่วน backtest ยอมให้ไม้ซ้อนกันได้ ซึ่งเกิดไม่บ่อย
- ผล Demo ไม่ใช่ผล IUX จนกว่าจะทดสอบบน IUX Demo และไม่ใช่การอนุมัติให้ใช้เงินจริง
