# Phase 12 · ทดสอบ 7 แนวทางที่ยังไม่เคยทดสอบ

**สถานะ**: **ไม่มีแนวทางใดผ่านเกณฑ์ครบทั้งสองช่วง** · งานวิจัยเท่านั้น · ไม่แตะ EA / VETO · IUX ยังไม่ยืนยัน

ทุกแบบใช้บัญชี 10,000 USD เกณฑ์เดียวกัน: Sharpe ≥ 0.4, กำไรทั้ง base/stress/delay, ชนะ benchmark และ null P95, ปีบวก ≥ 60%, DD รายปี ≤ 5%, วันแย่สุด ≤ 2%

| แนวทาง | ช่วง | ปี | ไม้ | ผล base | Sharpe | Null P95 | Bench | stress | delay | Max DD | ผ่าน | ไม่ผ่านข้อ |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `event_follow` | development | 2018–2022 | 157 | -14.1% | -1.61 | -0.25 | — | -21.1% | -3.6% | 14.8% | False | sharpe, net_base, net_stress, net_delay, null, years_positive, year_max_dd |
| `event_follow` | validation | 2023–2026 | 121 | -4.1% | -0.52 | 0.38 | — | -7.2% | +0.5% | 4.5% | False | sharpe, net_base, net_stress, null, years_positive |
| `event_fade` | development | 2018–2022 | 157 | -3.4% | -0.46 | -0.51 | — | -11.3% | -9.0% | 6.1% | False | sharpe, net_base, net_stress, net_delay, years_positive |
| `event_fade` | validation | 2023–2026 | 121 | -2.5% | -0.41 | 0.18 | — | -5.7% | -3.9% | 4.2% | False | sharpe, net_base, net_stress, net_delay, null, years_positive |
| `session_drift` | development | 2018–2022 | 0 | +0.0% | 0.00 | — | — | +0.0% | +0.0% | 0.0% | False | sharpe, net_base, net_stress, net_delay, null, years_positive |
| `session_drift` | validation | 2023–2026 | 0 | +0.0% | 0.00 | — | — | +0.0% | +0.0% | 0.0% | False | sharpe, net_base, net_stress, net_delay, null, years_positive |
| `har_vol` | development | 2001–2014 | — | +46.0% | 0.47 | 0.54 | 0.49 | +27.8% | +50.2% | 16.9% | False | beats_benchmark, null, year_max_dd, worst_day |
| `har_vol` | validation | 2015–2026 | — | +30.7% | 0.44 | 0.49 | 0.38 | +17.3% | +30.6% | 9.7% | False | null, years_positive, year_max_dd, worst_day |
| `cross_ml` | development | 2005–2014 | — | +15.0% | 0.33 | 0.55 | 0.46 | +6.3% | +12.0% | 10.8% | False | sharpe, beats_benchmark, null, year_max_dd, worst_day |
| `cross_ml` | validation | 2015–2026 | — | +21.7% | 0.43 | 0.49 | 0.41 | +12.1% | +18.1% | 8.1% | False | null, years_positive, year_max_dd |
| `cot_contrarian` | development | 2009–2016 | — | -5.8% | -0.16 | 0.44 | 0.09 | -9.1% | -5.3% | 16.5% | False | sharpe, net_base, net_stress, net_delay, beats_benchmark, null, years_positive, year_max_dd, worst_day |
| `cot_contrarian` | validation | 2017–2026 | — | -22.1% | -0.64 | 0.33 | 0.56 | -25.9% | -22.0% | 25.2% | False | sharpe, net_base, net_stress, net_delay, beats_benchmark, null, years_positive, year_max_dd |
| `cot_follow` | development | 2009–2016 | — | -2.8% | -0.04 | 0.32 | 0.09 | -9.1% | -6.9% | 22.4% | False | sharpe, net_base, net_stress, net_delay, beats_benchmark, null, years_positive, year_max_dd |
| `cot_follow` | validation | 2017–2026 | — | -19.1% | -0.38 | 0.26 | 0.56 | -26.4% | -15.9% | 24.3% | False | sharpe, net_base, net_stress, net_delay, beats_benchmark, null, years_positive, year_max_dd, worst_day |
| `meta_label` | development | 2020–2022 | 316 | +1.9% | 0.17 | 0.58 | — | -2.2% | +1.8% | 7.8% | False | sharpe, net_stress, null, year_max_dd |
| `meta_label` | validation | 2023–2026 | 420 | -0.2% | 0.00 | 0.50 | — | -4.0% | +5.2% | 6.6% | False | sharpe, net_base, net_stress, null, years_positive, year_max_dd |

## รายละเอียดเพิ่มเติม

- `session_drift`: `{"sessions": {"asia": {"mean_bp": -0.0883028560320942, "t": -0.08920650218504314, "days": 1291}, "london": {"mean_bp": -0.05696791637679322, "t": -0.05225719285151611, "days": 1291}, "new_york": {"mean_bp": 0.25968345397204917, "t": 0.14694135571349295, "days": 1291}, "late": {"mean_bp": -0.178087296128882, "t": -0.2139596620341625, "days": 1460}}, "plan": {}}`
- `har_vol`: `{"mae_har": 0.05298585173222537, "mae_ewma": 0.05515690586487412}`
- `meta_label`: `{"candidates": 1740, "taken": 736}`

## ข้อจำกัด

- ข้อมูลราคา intraday เป็นระดับแท่ง M15/H1 ไม่ใช่ tick · ข้อมูลรายวันใช้ `GC=F` แทน spot (ตรวจใน Phase 11)
- news_tone ใช้ค่า tone ของ GDELT แทน LLM เพื่อเลี่ยงปัญหา LLM รู้อนาคตจากข้อมูลฝึก จึงยังไม่ใช่การทดสอบ LLM โดยตรง
- event ใช้เวลาประกาศจาก events.csv และต้องมีแท่ง M15 เปิดตรงเวลา; ต้นทุนช่วงข่าวสมมติ 2 เท่า สเปรดจริงช่วงข่าวอาจกว้างกว่านี้
- ทดสอบ 9 กฎพร้อมกัน โอกาสผ่านโดยบังเอิญสูงขึ้น ผลที่ผ่านต้องยืนยันด้วยข้อมูลใหม่ก่อนใช้
- ผู้เขียนรู้ประวัติตลาดโดยรวมก่อนตั้งกฎ ช่วง validation จึงไม่ใช่ข้อมูลที่ไม่เคยเห็นอย่างแท้จริง
