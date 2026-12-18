# Step 2 · HybridXAU สำหรับ MT5 Demo

[EA ที่คอมไพล์แล้ว](mql5/Experts/HybridXAU/HybridXAU.ex5) · [ซอร์ส MQL5](mql5/Experts/HybridXAU/HybridXAU.mq5) · [ตัวจำลอง Python](scripts/simulate.py) · [ผล MetaTester](tests/fixtures/metatester/result.txt)

**ค่าเริ่มต้นคือ OBSERVER** อ่านสัญญาณและรายงานพอร์ตได้ แต่ไม่มีสิทธิ์เปิด แก้ไข ยกเลิก หรือปิดคำสั่งใด ๆ การทดลองนี้ใช้สัญญาณสังเคราะห์ ไม่ได้ใช้ ML หรือข่าวจริง

## 1. ทดลอง Python แยกจาก MT5

ใช้ PowerShell จากโฟลเดอร์โปรเจกต์ เครื่องที่มี Python และ jsonschema ตาม Step 1 อยู่แล้วรันได้ทันที

```powershell
Set-Location 'D:\Ai agent Xauusd'
python -B -m unittest discover -s tests -v
python -B scripts/simulate.py control VETO
python -B scripts/simulate.py signal SIDEWAY --mode REDUCE --ttl 10
Get-Content .\runtime\step2\regime_signal.json
```

เมื่อไม่ระบุ `--files` จะใช้ `runtime\step2` ภายในโปรเจกต์เสมอ ตัวจำลองไม่เปิดหรือค้นหาเทอร์มินัล ไม่ขอรหัสผ่าน ไม่เรียก API ส่งออเดอร์ และไม่เขียน account_state.json ให้ EA เป็นผู้รายงานสถานะจริงเท่านั้น

## 2. ทดลองรับส่งไฟล์กับบัญชี Demo โดยไม่ส่งออเดอร์

1. ใช้ MT5 แยกสำหรับ Demo โดยเฉพาะ ตรวจสอบว่าเชื่อมต่อแล้ว เลือก **File → Open Data Folder** ของเทอร์มินัลนั้น อย่าเลือกจากชื่อโบรกเกอร์เพียงอย่างเดียวเมื่อมีหลายชุด
2. คัดลอกเฉพาะ `HybridXAU.ex5` ไปที่ `MQL5\Experts\` หากต้องการคอมไพล์เองให้คัดลอกโฟลเดอร์ `HybridXAU` ทั้งชุด แล้วเปิด `HybridXAU.mq5` ใน MetaEditor และกด F7 หนึ่งครั้ง
3. ใน Navigator คลิกขวา Expert Advisors → Refresh ลาก HybridXAU ลงกราฟ XAUUSD ตามชื่อจริงของโบรกเกอร์ เช่น XAUUSD.iux แนะนำกราฟ M15 ตัว EA ใช้ M15 ภายในเสมอ
4. ปิด Algo Trading ไว้และคง `InpEnableDemoOrders=false` ใช้ `InpAccountRef=demo-lab` หรือรหัสสมมติที่กำหนดเอง หลีกเลี่ยงชื่อผู้ใช้และเลขบัญชีใน alias ติด EA ได้หนึ่งอินสแตนซ์ต่อโฟลเดอร์ไฟล์
5. รันคำสั่งต่อไปนี้ใน PowerShell หน้าต่างเดียวกัน วางพาธ Data Folder จากขั้นที่ 1 โดยไม่ใส่เครื่องหมายคำพูด ตั้งชื่อสัญลักษณ์ให้ตรงทุกตัวอักษร

```powershell
Set-Location 'D:\Ai agent Xauusd'
$data = Read-Host 'MT5 Demo Data Folder'
$files = (Resolve-Path -LiteralPath (Join-Path $data 'MQL5\Files')).Path
$symbol = Read-Host 'Exact chart symbol'
$bridge = @('--files', $files, '--symbol', $symbol, '--account-ref', 'demo-lab')
python -B scripts/simulate.py @bridge control VETO
Start-Sleep -Seconds 3
python -B scripts/simulate.py @bridge status
```

ตรวจว่า control_revision ตรงกับ revision ที่เพิ่งเขียน มี MANUAL_VETO และ OBSERVER ใน block_reasons และ reduce_only เป็น true ก่อนทดลองคำสั่งถัดไป หากไฟล์สัญญาณยังไม่มีจะเห็น SIGNAL_INVALID ด้วย

```powershell
python -B scripts/simulate.py @bridge signal SIDEWAY --mode REDUCE --ttl 10
Start-Sleep -Seconds 2
python -B scripts/simulate.py @bridge status
Start-Sleep -Seconds 11
python -B scripts/simulate.py @bridge status
```

ก่อนหมดอายุจะมี signal_timestamp_utc และหลังหมดอายุจะเป็น null พร้อม SIGNAL_STALE คำสั่ง VETO ยังคงอยู่ การตรวจ status ปฏิเสธพอร์ตที่มีอายุตั้งแต่ 5 วินาทีขึ้นไปหรือเวลาอนาคต ถ้าหน้าต่าง Experts รายงานว่าเขียนไฟล์ไม่ได้ให้ตรวจสิทธิ์และโปรแกรมที่เปิดไฟล์ค้างไว้

## 3. สลับโหมดทดสอบ

ใช้เมื่อยืนยันว่า EA อยู่ใน OBSERVER เท่านั้น สั่งทีละบรรทัดและรออย่างน้อย 2 วินาทีระหว่างแต่ละสัญญาณ เพื่อให้ EA อ่านทันและเวลา UTC ไม่ซ้ำกัน

```powershell
python -B scripts/simulate.py @bridge control RESUME
python -B scripts/simulate.py @bridge signal TREND_UP --mode ALLOW
python -B scripts/simulate.py @bridge signal TREND_DOWN --mode REDUCE
python -B scripts/simulate.py @bridge signal HIGH_VOL_NOISE --mode ALLOW
python -B scripts/simulate.py @bridge signal SIDEWAY --mode VETO --veto-seconds 60
python -B scripts/simulate.py @bridge control VETO
```

| เหตุการณ์ | สิ่งที่ต้องเห็นบนกราฟหรือใน account_state.json |
|---|---|
| RESUME รุ่นใหม่ | MANUAL_VETO หายเมื่อรับคำสั่งได้แล้ว OBSERVER ยังคงอยู่ |
| TREND_UP / TREND_DOWN | ชื่อ regime และคำตัดสิน Agent ปรากฏบนกราฟ |
| HIGH_VOL_NOISE | ห้ามเปิดเพิ่มแม้ Agent อนุญาต |
| Agent VETO | AGENT_VETO ค้างจนถึงเวลาและได้รับผลใหม่ที่ออกหลังครบกำหนด |
| ไฟล์ผิดรูปแบบ สัญลักษณ์ผิด หรือขาดหาย | SIGNAL_INVALID หรือ CONTROL_INVALID |
| การส่งข้อมูลซ้ำด้วยเวลาเดิมแต่เนื้อหาต่างกัน | SIGNAL_REPLAY_OR_FUTURE หรือ CONTROL_REPLAY_OR_UNBOUND |
| ปิดตลาด ไม่มี tick ใหม่ภายใน 15 วินาที | QUOTE_STALE และราคาที่ไม่พร้อมเป็น null |
| การเชื่อมต่อถูกตัด | DISCONNECTED หรือข้อมูลหยุดอัปเดตหาก EA ถูกถอดจากกราฟ |

ส่ง heartbeat ซ้ำทุก 60 วินาทีด้วย `python -B scripts/simulate.py @bridge signal SIDEWAY --mode REDUCE --ttl 300 --interval 60` กด Ctrl+C เพื่อหยุดส่ง สัญญาณเดิมยังอยู่จนครบ TTL หากต้องการห้ามเปิดเพิ่มทันทีให้ใช้ control VETO และตรวจเลขรุ่นตอบรับ ห้ามให้ตัวจำลองและ publisher อื่นเขียนเป้าหมายเดียวกัน

## 4. วิธีที่ EA ตัดสินใจเมื่อเปิดสิทธิ์ Demo

**ยังไม่มีการเปิดสิทธิ์ดังกล่าวในขั้นนี้** หากเปิดสิทธิ์ในภายหลัง สัญญาณจำลองก็สามารถนำไปสู่การส่งคำสั่งบนบัญชี Demo ได้ ใช้บัญชีทดลองแยกและทดสอบโหมดสังเกตการณ์ก่อนเสมอ

- ตรวจชนิดบัญชี Demo ขณะเริ่มและก่อนส่งคำสั่ง ต้องตรงกับ login และ server ที่ระบุใน `InpExpectedDemoLogin` และ `InpExpectedServer` และเปิด `InpEnableDemoOrders` พร้อมสิทธิ์ Algo Trading ของ MT5 ตัว EA รองรับการส่งคำสั่งเฉพาะ Demo แบบ Hedging เพื่อแยกเจ้าของสถานะตาม symbol และ Magic Number บัญชี Demo แบบ Netting ใช้สังเกตการณ์ได้
- ตรวจไฟล์ทุกวินาทีและตรวจซ้ำก่อนเปิดไม้ใหม่ หากมีสถานะหรือคำสั่งค้างใด ๆ ของสัญลักษณ์เดียวกันจะไม่เปิดเพิ่ม เก็บเลขแท่งล่าสุดที่พยายามส่งไว้เพื่อไม่ยิงซ้ำ หลังเริ่ม EA รอแท่งใหม่ ไม่ไล่ส่งย้อนหลัง
- ใช้แท่ง M15 ที่ปิดแล้วทะลุจุดสูงสุดหรือต่ำสุดของ 20 แท่งก่อนหน้าในทิศที่ ML ระบุ ส่วน SIDEWAY ใช้ Z-score ของราคาปิดเทียบ 20 แท่งก่อนหน้า ซื้อเมื่อ ≤ −2 และขายเมื่อ ≥ 2 ไม่มี Grid หรือ Martingale
- ใช้ Hard SL เริ่มต้น 2 × ATR(14) ปรับตามระยะขั้นต่ำและ tick size ของโบรกเกอร์ ตั้ง TP ที่ 2 เท่าของระยะเสี่ยงใน Trend และ 1 เท่าใน Sideway เริ่มเลื่อน SL เมื่อราคาเป็นบวกอย่างน้อย 1 ATR โดยไม่ขยายความเสี่ยงเดิม
- ตัวอย่างค่าตั้งสำหรับทดลองคือความเสี่ยงต่อครั้ง 0.25% ของ Equity เพดาน 0.10 lot สเปรด 40 points ความมั่นใจขั้นต่ำ 0.60 และ DD 2% ต่อวัน ตรวจค่า point และข้อกำหนดของสัญลักษณ์จริง ตัวเลขเหล่านี้ยังไม่ได้ปรับด้วยผลทดสอบตลาด
- คำนวณขนาดด้วย [OrderCalcProfit](https://www.mql5.com/en/docs/trading/ordercalcprofit) ที่ขนาดขั้นต่ำ จำกัดด้วยวงเงิน DD ที่เหลือ ใช้ตัวคูณแล้วปัดลง หากไม่ถึงขั้นต่ำให้ข้าม ราคาไถล ค่าธรรมเนียม และช่องว่างราคาอาจทำให้ขาดทุนเกินค่าที่คำนวณไว้ การตอบรับ [OrderSend](https://www.mql5.com/en/docs/trading/ordersend) ยังต้องตรวจเทียบกับสถานะและประวัติการจับคู่ของโบรกเกอร์
- เมื่อถูกห้ามเข้าใหม่ EA ที่เปิดสิทธิ์ Demo ยังพยายามยกเลิก pending ที่เป็นของตนและดูแล SL ของสถานะเดิมเมื่อเชื่อมต่อและมีสิทธิ์ ไม่มีการบังคับปิดทั้งพอร์ตเมื่อถึง DD และไม่สามารถแก้ไขออเดอร์ขณะขาดการเชื่อมต่อ

## 5. สถานะถาวรและข้อจำกัด

ไฟล์ `HybridXAU.guard` ผูกกับบัญชี เซิร์ฟเวอร์ ชื่อสัญลักษณ์ และ alias เก็บ Equity สูงสุดที่สังเกตได้ในวัน UTC, kill-switch, เวลา VETO, เลขรุ่นและข้อมูลป้องกันการย้อนสัญญาณ ไฟล์ `HybridXAU.lock` ใช้กัน EA สองตัวเขียนพร้อมกัน ห้ามลบหรือแก้ไข guard เพื่อปลดข้อจำกัด หากไฟล์เสียหรือเป็นของอีกบัญชี EA จะไม่เริ่มทำงาน ใช้ Data Folder แยกสำหรับชุดใหม่

- การเริ่มครั้งแรกต้องอยู่ใน OBSERVER และรับ VETO ก่อน RESUME ฐาน Equity เริ่มที่ตัวอย่างแรกที่เห็น หากเริ่มกลางวันจะไม่ทราบยอดสูงสุดก่อนหน้านั้น หรือระหว่างที่ปิดเทอร์มินัล ใช้วัน UTC ที่ติดตามครบในการวิเคราะห์ หากพบการฝากถอนหรืออ่านประวัติไม่ได้จะห้ามเปิดเพิ่ม
- เครื่อง Windows ต้องตั้งเวลาถูกต้อง ใช้ [TimeGMT](https://www.mql5.com/en/docs/dateandtime/timegmt) เช็ก TTL และใช้เวลาฝั่งเซิร์ฟเวอร์ประมาณขอบเขตประวัติรายวัน การเปลี่ยน offset ของเซิร์ฟเวอร์ระหว่างวันอาจกระทบการจัดกลุ่มประวัติ
- อินพุต JSON ต้องเป็น UTF-8 ไม่มี BOM ขนาดไม่เกิน 16 KiB ทศนิยมปกติไม่ใช้เลขยกกำลัง จำนวนอักขระเลขไม่เกิน 16 ตัว revision เป็นจำนวนเต็มบวกไม่เกิน 15 หลัก ส่งข้อความ Unicode โดยตรง ตัวอ่านปฏิเสธรูปแบบนอกชุดที่รองรับ และห้ามเปิดเพิ่มเมื่ออ่านไม่ได้ ใช้เฉพาะเครื่องและผู้เขียนไฟล์ที่เชื่อถือได้ checksum ไม่ใช่ลายเซ็นยืนยันตัวตน
- ขณะเขียนทับบน Windows อาจเกิดการล็อกชั่วคราว ทั้งสองฝั่งลองซ้ำแบบจำกัดครั้ง หากอ่านไม่สำเร็จจะไม่ใช้ผลเดิมอนุญาตเข้าใหม่

## 6. ขอบเขตที่ทดสอบ

[OfflineChecks.mq5](mql5/Experts/HybridXAU/OfflineChecks.mq5) ใช้ Strategy Tester โหมด **Math calculations** ในเครื่อง โดยไม่ใช้ประวัติราคา ไม่มีคำสั่งเทรด ทดสอบโมดูลเดียวกับ EA และสร้าง [พอร์ตจำลอง](tests/fixtures/metatester/account_state.json) กับ [กรณีขาดการเชื่อมต่อ](tests/fixtures/metatester/disconnected.json) สำหรับตรวจด้วย Python อีกทางหนึ่งคือใช้ [HybridSelfTest.ex5](mql5/Experts/HybridXAU/HybridSelfTest.ex5) ใน MQL5/Scripts เพื่อเรียกชุดทดสอบเดียวกัน ผลอยู่ในโฟลเดอร์ Files/HybridSelfTest ของสภาพแวดล้อมที่รัน

ยังไม่ได้ทดสอบการรับส่งไฟล์กับกราฟ Demo ที่เชื่อมต่อจริง การส่งคำสั่งกับโบรกเกอร์ หรือผลกำไรขาดทุน ตัว EA หลักปฏิเสธ Strategy Tester เพื่อไม่ใช้ heartbeat ของนาฬิกาจริงกับข้อมูลย้อนหลัง
