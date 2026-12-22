# HybridXAU · Open Quantitative Research & MT5 EA Framework (Phases 1–20)

> **Open Research Notice:** โปรเจกต์นี้เป็นงานวิจัยเชิงปริมาณแบบเปิด (Open Research) สำหรับการศึกษา ทดสอบซ้ำ และพัฒนาต่อยอดใน **Offline Backtest / MT5 Strategy Tester / Demo เท่านั้น** ไม่ใช่คำแนะนำการลงทุน EA ทุกตัวบล็อกบัญชี Real โดยอัตโนมัติ

**AI ทุกตัวเริ่มที่ [AI_HANDOFF.md](AI_HANDOFF.md)** อ่านบริบทและรายการล่าสุดทุกครั้งก่อนรับงาน บันทึกเมื่อเริ่มงาน หลังทำงานแต่ละส่วนหรือเมื่อข้อมูลเปลี่ยน และก่อนส่งต่อ ใช้ไฟล์เดียวกันทั้ง Antigravity, Claude Code และ Codex

## สรุปผลการวิจัยฉบับสมบูรณ์ (Phases 6–20)

| Phase | แนวทางที่ทดสอบ | ผลลัพธ์ | รายงาน |
|---|---|---|---|
| **Phase 6–9A** | LightGBM Regime (Trend/Sideway), Liquidity Filter, CME Holiday Guard, CPCV | ❌ ไม่ผ่านเกณฑ์ (PBO 78%, สเปรดกิน alpha ระยะสั้น) | [Phase 8](reports/phase8/RESULTS.md) · [Phase 9A](reports/phase9/RESULTS.md) |
| **Phase 10–12** | Grid/Martingale, H1 BBW/RSI/ADX, Daily TSMOM, CPI/NFP/FOMC Events, COT, HAR | ❌ ไม่ผ่านเกณฑ์ (Grid แตกพอร์ต, อินดิเคเตอร์ไม่ชนะ Null) | [Phase 10](reports/phase10/RESULTS.md) · [Phase 11](reports/phase11/RESULTS.md) · [Phase 12](reports/phase12/RESULTS.md) |
| **Phase 13** | **Ichimoku H4 (`9/26/52` TK cross ฝั่งเดียวกับเมฆ, SL `2 ATR`, Kijun exit)** | ✅ **ผ่านครบ 8 เกณฑ์** (OOS 14 ปี 2004–2017 `+0.183R/ไม้` หลัง swap, ชนะ Null P95, บวก 11/14 ปี) | [Phase 13](reports/phase13/RESULTS.md) · [MT5 Tester](reports/phase13_mt5/RESULTS.md) |
| **Phase 14** | Day Trader ORB (Pure 100% & กรองด้วย Phase 6/Ichimoku) บน Real Ticks | ❌ ไม่ผ่านทุกแบบ (0/4, ขาดทุนสุทธิ 12/12 ช่อง) | [Phase 14](reports/phase14/RESULTS.md) · [ORB](reports/day_trader/RESULTS.md) |
| **Phase 15–16** | นำกฎ Phase 13 ตัวเดิมเป๊ะ (ไม่จูนค่า) สแกนเพิ่ม **13 ตลาดใหม่** + FTMO Daily MTM | ✅ ผ่านเพิ่ม **`BTC`** และ **`SOL`** (รวมพอร์ต 3 ตลาด `XAUUSD+BTC+SOL` ได้ ~9 ไม้/เดือน, Sharpe `1.25`) · Non-Crypto ใหม่ตก 10/10 | [Phase 15](reports/phase15/RESULTS.md) · [Phase 16](reports/phase16/RESULTS.md) |
| **Phase 17** | **Daily Equity Lock Guard (`-3.0%/-3.5%/-4.0%`)** แบบ State-Machine ทีละแท่ง H4 + **`Phase17Portfolio.mq5`** | ✅ Guard ลด Daily DD Fail เหลือ `0.0%` โดยไม่ทำลาย edge · เหมาะเป็น **พอร์ตส่วนตัว `XAUUSD+BTC+SOL`** (`0.50%` CAGR ~`12.9%`, Max DD `7.24%`) | [Phase 17](reports/phase17/RESULTS.md) · [MT5 Tester](reports/phase17_mt5/RESULTS.md) |
| **Quant Kit** | **Point-in-Time Audit + Deflated Sharpe (`DSR`) + Volatility Targeting (`CME_PRESETS`)** | ✅ ชุดเครื่องมือ Standalone สำหรับ Futures / Order Flow (`GC/MGC/NQ/MNQ/ES`) | [quant_kit.py](src/research/quant_kit.py) · [Blueprint](reports/quant_kit/FUTURES_ORDERFLOW_BLUEPRINT.md) |
| **Phase 18–19** | **Futures Prior-Day VA Breakout + Order Flow (Delta/CVD)** ทองคำ **23 ปี (`2004–2026`)** + Databento CME แท้ (`NQ` 14.85M เทรด) | ✅ **`GC` 23 ปี ผ่านครบ (`4,638` ไม้, `+326R`, บวก `19/23` ปี, `DSR = 0.962`, PIT 100%)** · `NQ` Databento M15 `+0.547R` (60 วัน) | [Phase 18](reports/phase18/RESULTS.md) · [Phase 19](reports/phase19/RESULTS.md) |
| **Phase 20** | **พอร์ตรวม Phase 13 (H4) + Phase 19 (H1)** + **`Phase19VABreakout.mq5`** บน MT5 (รวม 11.1M Real Ticks) | ✅ ทอง 23 ปี `corr = -0.011`, **`DSR = 0.998`** · พอร์ตเต็ม `P13(3 ตลาด)+P19(GC 0.5x)` Sharpe `1.31`, CAGR `18.73%/ปี` · MT5 Real Ticks PF `1.30` | [Phase 20](reports/phase20/RESULTS.md) · [MT5 Tester](reports/phase19_mt5/RESULTS.md) |

## MT5 Expert Advisors & Scripts พร้อมทดสอบซ้ำ

- **[Phase17Portfolio.mq5](mql5/Experts/Phase17Portfolio/Phase17Portfolio.mq5)** — Phase 13 Ichimoku H4 + **Daily Equity Lock Guard** แชร์ `InpMagic = 17001` ข้ามหลายกราฟ (`XAUUSD`, `BTCUSD`, `SOLUSD`), รองรับ `InpMaxSpreadBps`, บล็อกบัญชี Real และค่าเริ่มต้น Demo เป็น log-only
- **[Phase19VABreakout.mq5](mql5/Experts/Phase19VABreakout/Phase19VABreakout.mq5)** — Phase 19 **Prior-Day 70% Value Area Breakout + H1 Delta/CVD** (`InpMagic = 19001`, Strictly PIT) + Daily Equity Lock Guard, รันคู่กับ `Phase17Portfolio` ได้ทันที
- **[Phase13Tester.mq5](mql5/Experts/Phase13Tester/Phase13Tester.mq5)** — รุ่น Strategy Tester มาตรฐานสำหรับ Phase 13 (ไม่มี Daily Lock)
- **[DemoCosts.mq5](mql5/Scripts/DemoCosts.mq5)** — สคริปต์วัด Spread, Swap, Commission, Contract Spec จริงจากบัญชี MT5 Demo ทุกโบรกเกอร์
- **[HybridXAU.mq5](mql5/Experts/HybridXAU/HybridXAU.mq5)** — โครงสร้าง EA 3-Layer เดิม (Step 2–5) สำหรับงานวิจัยสถาปัตยกรรม

## วิธีรันทดสอบซ้ำ (Reproduce Offline)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\ruff.exe check src tests scripts
```

---

## สถาปัตยกรรม Hybrid 3-Layer (Step 1–5 เดิม)

เปิด [Start-Replay.cmd](Start-Replay.cmd) เพื่อใช้ [Dashboard](http://127.0.0.1:8765/) ในโหมดย้อนหลัง อ่าน [คู่มือระบบ](RUNBOOK.md) สำหรับ ML, Agent, การเชื่อม Demo และข้อจำกัด ดู [คู่มือ Step 2](STEP2.md) เมื่อต้องการทดสอบ EA แยกต่างหาก ห้ามใช้ตัวจำลองและบริการ Demo เขียนไฟล์ชุดเดียวกันพร้อมกัน

## เส้นทางข้อมูล

```mermaid
flowchart LR
  T[MT5 Demo] -->|Closed bars| M[Python ML]
  M -->|H4 / D1| D[Macro + Higher TF + Risk Officer]
  N[Calendar / DXY / US10Y] --> D
  M -->|ml_report| B[Python signal publisher]
  D -->|desk_report| B
  B -->|regime_signal.json| E[MQL5 EA]
  E -->|Demo only| T
  E -->|account_state.json| I[Python collector]
  I --> D
  I --> S[(SQLite)]
  B --> S
  S --> A[FastAPI]
  A -->|WebSocket| W[Dashboard]
  W -->|POST VETO / RESUME| A
  A -->|manual_control.json| E
  A -->|control audit| S
```

EA เป็นจุดเดียวที่มีสิทธิ์ส่งคำสั่งซื้อขาย ML เลือกสภาวะตลาด ส่วน Agent จำกัดความเสี่ยงได้เท่านั้น ผู้ใช้หยุดการเปิดสถานะได้แม้คำตัดสินล่าสุดเป็น ALLOW

## โครงสร้าง Monorepo

```text
D:\Ai agent Xauusd\
├── README.md
├── requirements.txt
├── contracts/
│   ├── v1.schema.json          JSON Schema Draft 2020-12
│   └── examples/               ตัวอย่างข้อความ 10 ชนิด
├── db/001_initial.sql          migration สำหรับฐานข้อมูลใหม่
├── tests/test_step1.py         ตรวจแบบออฟไลน์
├── mql5/Experts/               Step 2 · EA และตัวอ่านไฟล์
├── scripts/                    Step 2 · ตัวจำลองสัญญาณทดสอบ
├── src/
│   ├── ml/                     Step 3 · ข้อมูล ฟีเจอร์ และโมเดล
│   ├── research/               Step 3 · walk-forward และ shadow
│   ├── agents/                 Step 4 · ตัววิเคราะห์ 3 บทบาท
│   ├── bridge/                 Step 4 · รวมผลและเขียนสัญญาณ
│   └── api/                    Step 5 · collector และ FastAPI
└── web/                        Step 5 · Dashboard
```

เก็บฐานข้อมูล ผลประเมิน และโมเดลแยกตามโหมดและชื่อบัญชีภายใน `runtime/<mode>/<symbol>-<account_ref>/` รายละเอียดข้อกำหนดเริ่มต้นด้านล่างให้ใช้ [คู่มือการทำงานปัจจุบัน](RUNBOOK.md) ประกอบ

## แพ็กเกจและการตรวจ Step 1

[requirements.txt](requirements.txt) ระบุรุ่นของแพ็กเกจที่ใช้โดยตรงสำหรับ CPython 3.14 x64 ยังไม่ได้ล็อกแพ็กเกจทางอ้อมทั้งหมด

| งาน | สิ่งที่ใช้ |
|---|---|
| ตรวจ Schema และฐานข้อมูล | jsonschema, sqlite3 กับ unittest ที่มากับ Python |
| ข้อมูลและ ML | MetaTrader5, NumPy, pandas, tzdata, scikit-learn, LightGBM |
| Agent และค่าตั้งระบบ | HTTPX, Pydantic, pydantic-settings |
| เว็บ | FastAPI, Uvicorn, websockets และ HTML/CSS/JavaScript ในเครื่อง |

ตรวจจาก PowerShell ที่รากโปรเจกต์ได้โดยไม่เปิด MT5 และไม่ใช้ API key หากมี jsonschema อยู่แล้วให้รันเฉพาะบรรทัดสุดท้ายด้วย `python` ได้

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install jsonschema==4.26.0
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

ตรวจว่ามีแพ็กเกจสำหรับขั้นถัดไปโดยไม่ติดตั้งด้วย `python -m pip install --dry-run --only-binary=:all: -r requirements.txt` การตรวจนี้ไม่ยืนยันการทำงานกับโบรกเกอร์หรือความแม่นยำของโมเดล

## สัญญาข้อมูล v1

ใช้ [v1.schema.json](contracts/v1.schema.json) เป็นหลัก ตรวจตามชื่อ `#/$defs/<ชื่อข้อความ>` โดยเปิดการตรวจ date-time ด้วย ชื่อในตารางเชื่อมไปยังตัวอย่าง สคีมากำหนดชนิดข้อมูลและค่าที่รับได้ ส่วนการเทียบเวลาปัจจุบัน การยืนยันบัญชี และกฎข้ามข้อความเป็นความรับผิดชอบของผู้ส่งและผู้รับในขั้นถัดไป

| ข้อความ | ผู้ส่ง → ผู้รับ | ความหมาย |
|---|---|---|
| [regime_signal](contracts/examples/regime_signal.json) | Publisher → EA | สภาวะตลาดและเพดานความเสี่ยงตามรูปแบบ 5 ฟิลด์ที่กำหนด |
| [account_state](contracts/examples/account_state.json) | EA → Collector | สถานะพอร์ต ราคา สเปรด สถานะป้องกัน รายการสถานะเปิด และการรับคำสั่ง |
| [ml_report](contracts/examples/ml_report.json) | ML → Publisher | เวลาปิดแท่ง M15 ล่าสุดที่ใช้ รุ่นโมเดล ผลจำแนกและวันหมดอายุ |
| [desk_context](contracts/examples/desk_context.json) | Python → Desk | ข้อมูลข่าว โครงสร้าง H4/D1 และ DD โดยใช้รหัสบัญชีสมมติภายใน |
| [desk_report](contracts/examples/desk_report.json) | Desk → Publisher | ผล MACRO และ HIGHER_TF ตาม `analyst_report` และผล Risk Officer ตาม `agent_layer` |
| [control_request](contracts/examples/control_request.json) | Dashboard → API | คำขอ VETO หรือ RESUME พร้อมเลขรุ่นที่ผู้ใช้เห็น |
| [manual_control](contracts/examples/manual_control.json) | API → EA | สถานะควบคุมคงอยู่และเลขรุ่นที่บันทึกแล้ว |
| [trade](contracts/examples/trade.json) | Collector หรือ Simulator → SQLite | ผลสุทธิของสถานะที่ปิดครบแล้วในแต่ละชุดทดลอง |
| [dashboard](contracts/examples/dashboard.json) | API → เว็บ | ภาพรวมเมื่อเริ่มระบบ ค่า null คือยังไม่มีข้อมูล |
| [error](contracts/examples/error.json) | API → เว็บ | รหัสและรายละเอียดข้อผิดพลาดที่ไม่เปิดเผยข้อมูลลับ |

ใช้ UTF-8 ไม่มี BOM, เวลา UTC แบบ `YYYY-MM-DDTHH:mm:ssZ` และเลข ticket เป็นสตริง ห้ามมีคีย์ซ้ำ ฟิลด์เกิน NaN หรือ Infinity เมื่อเปลี่ยนโครงสร้างให้แยกรุ่นใหม่และตรวจตัวอย่างทั้งฝั่งส่งและรับก่อนสลับ รุ่น v1 คงรูปแบบไฟล์ signal เดิมโดยไม่เพิ่มคีย์เวอร์ชัน

### 1. เส้นทางไฟล์และสิทธิ์ของ EA

- ใช้ Data Folder ของ MT5 เครื่องที่เลือก ตามด้วย `MQL5\Files\` ใน terminal นั้น มีไฟล์ `regime_signal.json`, `account_state.json` และ `manual_control.json` อยู่คนละไฟล์กับตัวอย่างในโปรเจกต์ ดู [MQL5 FileOpen](https://www.mql5.com/en/docs/files/fileopen) สำหรับขอบเขตการอ่านไฟล์และโฟลเดอร์แยกของ Strategy Tester
- ผูกหนึ่ง terminal กับหนึ่งบัญชี Demo และชื่อ symbol ที่ตรงกันทุกตัวอักษร เช่น `XAUUSD.iux` ตรวจ [ACCOUNT_TRADE_MODE](https://www.mql5.com/en/docs/constants/environment_state/accountinformation) จาก terminal เมื่อเริ่มทำงาน เมื่อเปลี่ยนบัญชี และก่อนกระทำการใดที่เกี่ยวกับการเทรด หากยืนยัน Demo ไม่ได้ ห้ามส่ง แก้ไข หรือปิดคำสั่งใด ๆ ตัดข้อมูลเดิมและรอผูกบัญชีใหม่
- ไฟล์แต่ละชนิดมีผู้เขียนเพียงรายเดียว เขียนไฟล์ชั่วคราวในโฟลเดอร์เดียวกัน ปิดไฟล์ แล้วแทนที่ไฟล์ปลายทางด้วย `os.replace` ฝั่ง Python ส่วน EA ให้ทดสอบการย้ายทับและการแย่งเปิดไฟล์บน Windows ใน Step 2 หากเขียนไม่ได้ให้บันทึกความผิดพลาดและห้ามรายงานว่าสำเร็จ
- EA ตรวจไฟล์ทุก 1 วินาทีด้วย OnTimer และตรวจข้อห้ามซ้ำก่อนเปิดสถานะทุกครั้ง หากไฟล์หาย อ่านไม่ได้ ผิดบัญชี ผิดสัญลักษณ์ ข้อมูลล้าสมัย เวลาอนาคต หรือเวลาเก่ากว่าที่รับแล้ว ให้เข้า Reduce-Only ห้ามเพิ่มความเสี่ยงและยกเลิก pending สำหรับเข้าใหม่ที่ EA เป็นเจ้าของ ดูแล SL/TP เฉพาะสถานะของ EA บนบัญชี Demo เท่านั้น
- เมื่อผ่านทุกด่าน EA เลือก Trend สำหรับ TREND_UP/DOWN และ Mean Reversion สำหรับ SIDEWAY ส่วน HIGH_VOL_NOISE ให้งดเข้าใหม่ ใช้ ATR Hard SL, Max Spread และ Daily DD ภายใน EA เสมอ ค่าขนาด lot หลังลดต้องปัดลงตามขั้นของโบรกเกอร์ ถ้าต่ำกว่าขั้นต่ำให้งดเข้า
- จำนวนเงินใช้สกุลบัญชี สเปรดเป็น points คำนวณจาก (ask − bid) / point และเก็บ positions ของทั้งพอร์ตพร้อมธง managed ค่าที่ไม่ทราบให้ใช้ null ตามสคีมา
- ข้อเสนอ v1 ใช้จุดสูงสุด Equity ของวัน UTC เป็นฐาน DD% = 100 × max(0, peak − equity) / peak เก็บ peak และสถานะ kill-switch ข้ามการรีสตาร์ต เมื่อ DD ถึงเพดานให้หยุดเปิดเพิ่มจนขึ้นวันใหม่ที่มีฐานถูกต้อง หากกู้ฐานไม่ได้หรือพบการฝากถอนที่ยังไม่กระทบยอดให้หยุดเปิดเพิ่ม ตัวเลข 2% ในตัวอย่างเป็นเพียงข้อมูลทดสอบ

### 2. อายุสัญญาณและชั้น ML

- ดึง M15, H1, H4, D1 ทุก 5–15 นาที ใช้เฉพาะแท่งที่ปิดแล้ว ณ เวลาตัดสินใจ ตาม [copy_rates_from_pos](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py) ตำแหน่ง 0 คือแท่งปัจจุบัน ห้ามนำค่าปิดของ H4/D1 ที่ยังไม่จบมาใช้ย้อนหลัง
- เตรียม ADX, Hurst, อัตราส่วน ATR สั้นต่อยาว, ระยะจาก EMA/VWAP หาร ATR และ session ตลาดพร้อมปรับเวลาออมแสง เก็บนิยามและพารามิเตอร์กับ feature_version ล็อกวิธีสร้าง label และช่วงอนาคตที่ใช้ใน Step 3
- ตลาด 3 กลุ่มใช้ 4 ค่าในไฟล์ โดย TREND_UP คู่กับ BULLISH, TREND_DOWN กับ BEARISH และ SIDEWAY กับ HIGH_VOL_NOISE ใช้ NEUTRAL ค่า confidence อยู่ในช่วง 0–1 เป็นคะแนนของคลาสที่เลือก ไม่ใช่โอกาสทำกำไร
- Publisher ตรวจผลต้นทางก่อนเขียนทุก 60 วินาทีและทันทีที่ผลเปลี่ยน กำหนด TTL เป็นจำนวนวินาทีเต็มที่น้อยที่สุดระหว่าง 300, อายุคงเหลือของ ML และของ Desk หากเหลือน้อยกว่า 1 วินาทีให้งดเผยแพร่และทำให้ไฟล์ใช้งานไม่ได้ทันที ห้ามต่ออายุผลเก่าเมื่อไม่สามารถประเมินใหม่ได้
- อายุ ML ผูกกับเวลาปิดแท่งและรอบประเมินถัดไป อายุ Desk ผูกกับแหล่งข่าวและจุดประเมินก่อนเหตุการณ์สำคัญ EA ยอมรับเมื่อ 0 ≤ อายุไฟล์จาก timestamp_utc < ttl_seconds แม้ Publisher หยุดทำงาน EA ต้องปิดรับไม้ใหม่เองเมื่อหมดอายุ ช่วงก่อนหมดอายุยังมีความหน่วงตาม TTL

### 3. ผล Agent และคำสั่งควบคุม

Desk ประเมินทุก 1–4 ชั่วโมงและก่อนข่าว CPI, NFP, FOMC, PPI ใช้ DXY เปลี่ยนแปลงเป็น % และ US10Y เปลี่ยนแปลงเป็น basis points จากราคาปิดวันก่อน ค่า ATR และโซนอยู่ในหน่วยราคา แยกปฏิทินว่างที่ตรวจแล้วออกจากการดึงข้อมูลล้มเหลว ถ้าขาดข้อมูลที่จำเป็นหรือผลผิดสคีมาให้หยุดอนุญาตสัญญาณใหม่ ส่งเฉพาะข้อมูลที่จำเป็นให้แต่ละ Agent เก็บข้อมูลระบุตัวบัญชีและคีย์ไว้ในเครื่อง

| Risk Officer | ตัวคูณสูงสุด | veto_until_utc |
|---|---:|---|
| ALLOW | 1.0 | null |
| REDUCE | 0.5 | null |
| VETO | 0.0 | เวลา UTC ในอนาคต |

แก้ความกำกวมจากตัวอย่างเดิมโดยให้ REDUCE ใช้ null และให้ VETO มีเวลาสิ้นสุดเท่านั้น ต้องคง VETO จนถึงกำหนดและมีผลใหม่ที่ผ่านการตรวจ ห้ามเปิดเองเมื่อหมดเวลา ถ้ามีหลายข้อจำกัดให้ใช้ข้อที่เข้มที่สุด Manual VETO คงอยู่จนมี RESUME ที่ถูกต้อง แม้รีสตาร์ต และ RESUME ปลดได้เฉพาะคำสั่งหยุดของผู้ใช้

### 4. API และ Dashboard ที่จะสร้างใน Step 5

| เส้นทาง | รูปแบบการตอบ |
|---|---|
| GET /api/v1/status | 200 dashboard |
| WS /ws/v1/status | ส่ง dashboard ทั้งชุดเมื่อเชื่อมต่อและเมื่อข้อมูลเปลี่ยน พร้อมอัปเดตสุขภาพทุกวินาที |
| POST /api/v1/control | รับ control_request แล้วตอบ 202 manual_control เมื่อบันทึกคำขอแล้ว |
| ข้อผิดพลาด HTTP | 401 UNAUTHORIZED, 403 FORBIDDEN, 409 CONFLICT, 422 INVALID, 503 UNAVAILABLE ตาม error |

ผูกเว็บกับ loopback ตรวจสิทธิ์ผู้ใช้และ Origin ป้องกัน CSRF และใช้ WebSocket สำหรับอ่านเท่านั้น เริ่มระบบโดยปิดการเข้าใหม่เมื่อไม่มีไฟล์ควบคุม สร้าง VETO รุ่น 1 ตอนเริ่มต้นครั้งแรก จากนั้นเก็บรุ่นล่าสุดถาวร ห้ามรีเซ็ตเป็น RESUME อัตโนมัติ

ให้คำขอซ้ำที่ใช้ request_id และเนื้อหาเดิมได้ผลเดิม หาก ID ซ้ำต่างเนื้อหาหรือ expected_revision ไม่ตรงให้ตอบ 409 แล้วโหลดสถานะล่าสุด บันทึก revision เพิ่มทีละหนึ่งในธุรกรรมเดียวก่อนเขียนไฟล์ ลองส่งซ้ำเฉพาะรุ่นล่าสุด หากเผยแพร่ไม่ได้ให้แจ้งเตือนและแสดงว่าคำสั่งยังไม่ถึง EA

**202 เป็นเพียงการรับคำขอ** รอ account_state ใหม่ที่มี control_revision ตรงกัน สำหรับ VETO ต้องเห็น reduce_only และ MANUAL_VETO จึงแสดงว่าหยุดแล้ว หาก EA ขาดการติดต่อ ห้ามถือว่าหยุดสำเร็จ การสั่งหยุดผ่านไฟล์มีความหน่วงและไม่รับประกันว่าจะทันคำสั่งที่ส่งไปก่อนหน้า

Dashboard แสดงสุขภาพ EA, ML และ Desk แยกกัน เสนอให้ EA เป็น STALE เมื่อไม่มีข้อมูลใหม่ 5 วินาที ส่วน ML และ Desk ใช้ valid_until_utc ของตัวเอง แสดงอายุข้อมูล คำตัดสินทั้งสาม สถานะป้องกันและสาเหตุ ยอดเงิน ราคา สถานะเปิด ผลการทดลอง และประวัติ 100 เหตุการณ์ล่าสุด กรณีไม่มีข้อมูลให้แสดงว่าไม่ทราบ

## SQLite และการวัดผล

ใช้ [001_initial.sql](db/001_initial.sql) ครั้งเดียวกับฐานว่าง ตั้ง foreign_keys และ busy_timeout ทุก connection ใช้ WAL บนดิสก์ในเครื่อง ให้ Python เป็นผู้เขียนฐานข้อมูล ตรวจ JSON Schema ก่อนบันทึกเสมอ ใช้เวลา UTC ตามรูปแบบเดียวกับไฟล์

| ตาราง | สิ่งที่ตรวจสอบย้อนหลังได้ |
|---|---|
| models, validation_folds | รุ่นโมเดล ชุดข้อมูล ช่วง train/test และผล OOS แต่ละรอบ จำกัด Champion หนึ่งตัวต่อฐาน |
| ml_reports, desk_reports, signals | ผลต้นทางและไฟล์ที่สร้างจากผลนั้น อ้างอิงด้วยเวลาเผยแพร่สูงสุดหนึ่งครั้งต่อวินาที ตรวจ TTL ข้ามตาราง |
| account_snapshots, controls | ภาพพอร์ตพร้อม positions และลำดับคำขอตั้งแต่รับ เผยแพร่ จน EA ยืนยัน |
| runs, equity_samples, closed_trades | ชุดทดลอง เส้น Equity และผลสุทธิต่อเทรดที่ปิดครบ ป้องกันการนับซ้ำด้วย run_id และ trade_id |
| audit_log | เวลา แหล่งที่มา เหตุผล และรายละเอียดการตัดสินใจ รวมถึงการปฏิเสธสัญญาณและการเปลี่ยนโมเดล |

- บันทึกการซื้อขายที่ปิดครบด้วยประวัติ deals จาก MT5 รวม partial fills และหัก commission, fee, swap ตามจริง ระวังไม่หัก spread ซ้ำเมื่อใช้ราคาที่จับคู่แล้ว ข้อมูลสถานะเปิดอย่างเดียวไม่พอคำนวณผลกำไร
- เปรียบเทียบ EA_ONLY, EA_ML และ EA_ML_AGENT ใน SHADOW หรือ OOS ที่ใช้ช่วงเวลา เงินเริ่มต้น ข้อมูลและต้นทุนชุดเดียวกัน แยกผล DEMO ที่สังเกตได้ออกจากผลจำลอง กำหนดกฎฐาน EA_ONLY และสมมติฐานการจับคู่ไว้ใน config_json ก่อนทดลอง
- Win rate คือสัดส่วนเทรดปิดที่กำไรสุทธิเป็นบวก Profit factor คือกำไรสุทธิรวมของไม้บวกหารค่าสัมบูรณ์ของผลรวมไม้ลบ Sharpe ใช้ค่าเฉลี่ยผลตอบแทนรายวันสุทธิหารส่วนเบี่ยงเบนมาตรฐานตัวอย่าง คูณ √252 โดยสมมติอัตราปลอดความเสี่ยงเป็นศูนย์ Max DD ใช้การลดจากจุดสูงสุดสะสมตลอดชุดทดลอง หากตัวหารเป็นศูนย์หรือข้อมูลไม่พอให้แสดง null
- เทรน Challenger รายสัปดาห์ ใช้หน้าต่าง train 6 เดือน และ OOS 2 เดือน เลื่อนครั้งละ 2 เดือนภายในการประเมิน ตัดตัวอย่างที่ label ล้ำเข้า OOS และฝึก preprocessing เฉพาะช่วง train เปรียบเทียบวิธีฝึกทั้งสองด้วยข้อมูลที่มี ณ แต่ละรอบ ห้ามนับช่วงทดสอบซ้ำเป็นหลักฐานอิสระ
- เสนอให้ผ่านทั้ง Sharpe สูงขึ้น และ Max DD ลดลงภายใต้เพดานที่กำหนดล่วงหน้า พร้อมจำนวนเทรดขั้นต่ำซึ่งจะกำหนดใน Step 3 หากไม่ครบให้คงรุ่นเดิม แยกช่วงทดสอบสุดท้ายที่ไม่ใช้คัดรุ่น รัน Shadow 1–2 สัปดาห์ก่อนพิจารณาเปลี่ยนเฉพาะบน Demo เก็บรุ่นเดิมสำหรับย้อนกลับ รองรับ ONNX ในอนาคตเมื่อทดสอบผลอนุมานเทียบกันแล้ว

## จุดหยุด

โมเดลย้อนหลังรุ่นแรกไม่ผ่านเกณฑ์ จึงไม่มีการเลื่อนเป็น Champion ไม่มีการเปิดเทรดจริงหรือการยืนยันผลจากโบรกเกอร์
