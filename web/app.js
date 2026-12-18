'use strict';
const $=id=>document.getElementById(id), text=(id,s)=>$(id).textContent=s;
const fmt=(n,d=2)=>n==null?'—':Number(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const pct=n=>n==null?'—':fmt(n*100,1)+'%';
const esc=s=>String(s??'—').replace(/[<>&"']/g,c=>'&#'+c.charCodeAt(0)+';');
const sign=n=>n==null?'—':(n>0?'+':'')+fmt(n);
const color=n=>n>0?'up':n<0?'down':'';
const time=t=>t?t.slice(0,10)+' '+t.slice(11,16):'—';
const label={TREND_UP:'Trend up',TREND_DOWN:'Trend down',SIDEWAY:'Sideway',HIGH_VOL_NOISE:'High volatility'};
const badge=s=>'<span class="tag '+({ALLOW:'up',REDUCE:'gold',VETO:'down',REJECTED:'down',CHAMPION:'up',SHADOW:'blue'}[s]||'blue')+'">'+esc(s)+'</span>';
const table=(heads,body,empty='ยังไม่มีข้อมูล')=>'<table><thead><tr>'+heads.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+
 (body.length?body.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join(''):'<tr><td class="empty" colspan="'+heads.length+'">'+empty+'</td></tr>')+'</tbody></table>';
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icons[el.dataset.icon]);
let s,m,frame='M15',ema=true,mouse=null,alive=0,waiting=false,expected=null,ws,statsKey='',logKey='',clickedRevision;
let dead=true;
const replay=()=>m?.mode==='replay';
const plots=['#8396ac','#6baaff','#eec16c','#4ad8af'];
const arms={EA_ONLY:'EA Only',EA_ML:'EA + ML',EA_ML_AGENT:'EA + ML + Desk'};
function notice(msg){text('alert',msg);$('alert').hidden=!msg}
function drawContext(id){
 const el=$(id), w=el.clientWidth,h=el.clientHeight,ratio=window.devicePixelRatio||1;
 el.width=Math.round(w*ratio);el.height=Math.round(h*ratio);
 const c=el.getContext('2d'); c.scale(ratio,ratio);c.font='11px Consolas,monospace';
 const line=(x,y,u,v,col,stroke=1)=>{c.strokeStyle=col;c.lineWidth=stroke;c.beginPath();c.moveTo(x,y);c.lineTo(u,v);c.stroke()};
 return {c,w,h,line};
}

function path(c,data,x,y,col){
 c.strokeStyle=col;c.lineWidth=1.6;c.beginPath();data.forEach((v,i)=>i?c.lineTo(x(i),y(v)):c.moveTo(x(i),y(v)));c.stroke();
}
function candles(){
 const {c,w,h,line}=drawContext('candles'), raw=m?.charts?.[frame]||[];
 if(!raw.length||w<80){text('price','—');text('ohlc','รอข้อมูลราคา');text('change','');return}
 const a=raw.slice(-Math.min(150,Math.floor((w-62)/8))), n=a.length,b=a[n-1];
 if(!b)return;
 const hi=Math.max(...a.map(r=>r[2])),lo=Math.min(...a.map(r=>r[3])),range=hi-lo||1;
 const width=w-68,step=width/(n+1),x=i=>step*(i+0.65),y=v=>18+(hi-v)*(h-58)/range;
 for(let i=0;i<=5;i++){
  let v=hi-i*range/5,Y=y(v);
  line(4,Y,width,Y,'#22303c'); c.fillStyle='#889bad';c.fillText(v.toFixed(2),width+6,Y+4);
 }
 let ticks=Math.max(2,Math.floor(width/100));
 for(let k=0;k<ticks;k++){
  let i=Math.floor(n*k/ticks),X=x(i);
  line(X,12,X,h-29,'#1c2936');c.fillStyle='#889bad';c.fillText(a[i][0].slice(frame==='M15'?11:5,frame==='M15'?16:10),Math.max(3,X-12),h-9);
 }
 a.forEach((r,i)=>{
   let col=r[4]>=r[1]?'#36cfa6':'#f46d7b',X=x(i),cw=Math.max(2,step*.66);
   line(X,y(r[2]),X,y(r[3]),col,1.15);c.fillStyle=col;c.fillRect(X-cw/2,Math.min(y(r[1]),y(r[4])),cw,Math.max(1,Math.abs(y(r[1])-y(r[4]))));
 });
 if(ema){
  let e=raw[0][4];c.save();c.beginPath();c.rect(0,6,width,h-30);c.clip();
  path(c,raw.map(r=>e+=(r[4]-e)*2/21).slice(-n),x,y,'#edbc68');c.restore();
 }
 const delta=b[4]-b[1], last=delta>=0?'#44d7ad':'#ff7887',Y=y(b[4]);
 c.setLineDash([4,4]);line(0,Y,width,Y,last);c.setLineDash([]);c.fillStyle=last;c.fillRect(width,Y-10,66,20);c.fillStyle='#06151d';c.font='bold 12px Consolas,monospace';c.fillText(b[4].toFixed(2),width+6,Y+4);
 text('price',fmt(b[4]));text('change',sign(delta)+' ('+sign(delta/b[1]*100)+'%)');$('change').className=color(delta);
 let q=b;
 if(mouse){
   let i=Math.max(0,Math.min(n-1,Math.round(mouse.x/step-.65)));q=a[i];
   c.setLineDash([3,4]);line(x(i),8,x(i),h-23,'#a1b3c1');line(0,mouse.y,width,mouse.y,'#8493a7');
   c.fillStyle='#d1dfec';c.fillRect(Math.min(width-122,Math.max(0,x(i)-55)),h-23,122,22);
   c.fillStyle='#0d151c';c.fillText(time(q[0]),Math.min(width-122,Math.max(0,x(i)-55))+4,h-8);
 }
 $('ohlc').innerHTML=['O','H','L','C'].map((v,i)=>v+' <span class="'+color(q[4]-q[1])+'">'+q[i+1].toFixed(2)+'</span>').join('  ');
}
function performanceView(){
 if(!s)return;
 const data=s.performance.filter(r=>r.mode===$('series').value);
 const {w,h,c,line}=drawContext('equity');
 const values=data.flatMap(r=>r.equity_curve.map(p=>p.equity));
 const low=Math.min(...values),high=Math.max(...values),y=v=>15+(high-v)*(h-50)/(high-low||1);
 text('unit',$('series').value==='DEMO'?s.account?.currency||'':'USD');
 $('lines').innerHTML=data.map((r,i)=>'<span style="color:'+plots[i]+'">● '+arms[r.arm]+'</span>').join('');
 $('perfPlot').hidden=!values.length;
 if(values.length){
  for(let j=0;j<=4;j++){
   let v=high-j*(high-low)/4;line(0,y(v),w-63,y(v),'#24313e');c.fillStyle='#99acbf';c.fillText(fmt(v,0),w-57,y(v)+4)
  }
  data.forEach((r,i)=>{const v=r.equity_curve;path(c,v.map(p=>p.equity),j=>j*(w-68)/Math.max(1,v.length-1),y,plots[i])});
  const lineData=data[0].equity_curve;
  for(let i=0;i<=4;i++) {c.fillStyle='#99acbf';c.fillText(lineData[Math.floor(i*(lineData.length-1)/4)].timestamp_utc.slice(0,10),(w-75)*i/4,h-9)}
 }
 $('comparison').innerHTML=table(['ระบบ','จำนวนเทรด','Win rate','Profit factor','Sharpe','Max DD','สุทธิ USD'],data.map(r=>{
   const net=m?.model?.evidence.comparison[r.arm]?.net_pnl;
   return [arms[r.arm],r.trades,pct(r.win_rate),fmt(r.profit_factor),fmt(r.sharpe),fmt(r.max_dd_pct)+'%',r.mode==='OOS'?'<b class="'+color(net)+'">'+sign(net)+'</b>':'—'];
 }),'ไม่มีข้อมูลการซื้อขายในโหมดนี้');
 text('cost',$('series').value==='OOS'?'ทุนสมมติ $10,000 · Spread $0.30 · Slippage $0.05 ต่อขา · Commission $7/lot · Desk ใช้กฎปฏิทินย้อนหลังเท่านั้น ผลจำลองจาก OHLC ไม่ยืนยันราคาจับคู่จริง':'Equity ของบัญชี Demo ทั้งพอร์ต สถิติเทรดนับเฉพาะสถานะของ EA ที่เปิดและปิดครบในช่วงเก็บข้อมูล');
}
function model(){
 const v=m?.model;
 if(!v){text('modelId','ยังไม่มีโมเดล');return}
 const f=v.folds;
 text('period','OOS  '+f[0].test_start.slice(0,10)+' → '+f.at(-1).test_start.slice(0,10)+' UTC');
 text('modelId',v.id);$('stage').innerHTML=badge(v.stage);
 text('evidence',v.source+' · 31 features · 6 เดือนฝึก / 2 เดือนทดสอบ · '+(m.training?'กำลังฝึกรุ่นใหม่':'ฝึกถึง '+time(v.trained)+' UTC'));
 $('folds').innerHTML=table(['ชุดทดสอบ','เริ่ม','สิ้นสุดแบบไม่รวม','Accuracy','เทรด','Sharpe','Max DD','สุทธิ USD'],f.map((r,i)=>[i===f.length-1?'Holdout':'Fold '+(i+1),r.test_start.slice(0,10),r.test_end.slice(0,10),pct(r.accuracy),r.trades,fmt(r.sharpe),fmt(r.max_dd_pct)+'%','<span class="'+color(r.net_pnl)+'">'+sign(r.net_pnl)+'</span>']));
 text('gate','EA + ML เมื่อเพิ่ม spread และ slippage เป็นสองเท่า '+sign(v.evidence.stress.net_pnl)+' USD · '+(v.stage==='REJECTED'?'ไม่ผ่านเกณฑ์ ห้ามใช้ส่งสัญญาณ Demo':'ตรวจเกณฑ์แยกจากผล Holdout')+' · '+(m.champion?'มี Champion':'ยังไม่มี Champion'));
}
function journal(){
 const k=$('filter').value;
 $('history').innerHTML=table(['เวลา UTC','แหล่งข้อมูล','เหตุการณ์','เหตุผล'],s.recent_audit.filter(r=>!k||r.source===k).map(r=>[esc(r.timestamp_utc.slice(0,19).replace('T',' ')),esc(r.source),badge(r.event),esc(r.reason)]));
}
function render(){
 if(!m||!s)return;
 const a=s.account,l=s.signal?.ml_layer,r=s.desk?.risk_officer,ctrl=s.control;
 const ack=ctrl&&a?.control_revision===ctrl.revision&&m.control?.ack_utc&&s.ea_health.status==='OK';
 const paused=ctrl?.action==='VETO';
 const replaying=replay();
 text('env',replaying?'REPLAY · ย้อนหลัง':'MT5 · DEMO');
 text('clock',s.timestamp_utc.slice(11,19)+' UTC');
 const states=[[replaying?'พอร์ตจำลอง':'MT5 EA',s.ea_health],['ML Engine',s.ml_health],[replaying?'Desk จำลอง':'Agent Desk',s.desk_health]];
 $('lights').innerHTML=states.map(([name,o])=>'<span title="'+esc(o.last_seen_utc)+'"><i class="'+(o.status==='OK'?'up':'down')+'"></i>'+name+(o.status==='OK'?'':' · '+esc(o.status))+'</span>').join('');
 if(expected&&ctrl?.revision>=expected)expected=null;
 text('manual',expected||!ack?'รอยืนยัน #'+(expected||ctrl?.revision||'—'):paused?'หยุดเปิดไม้แล้ว':a?.reduce_only?'Reduce-only':'ปลด Manual VETO แล้ว');
 const riskFlags=a?.block_reasons.filter(x=>x!=='MANUAL_VETO')||[];
 $('guards').hidden=!riskFlags.length;
 text('guards','งดเปิดสถานะเพิ่ม · '+riskFlags.join(' · '));
 $('manual').className=paused?'down':'gold';
 $('resume').disabled=dead||waiting||!!expected||!paused||!ack;
 $('veto').disabled=dead||waiting||!!expected||!ctrl||!!(paused&&ack);
 text('veto',paused&&ack?'VETO ✓':'Manual VETO');
 notice(m.error?'ระบบหยุดส่งสัญญาณ · '+m.error:dead?'ขาดการเชื่อมต่อ · ไม่สามารถยืนยันสถานะคำสั่งได้':'');
 const dd=a?.daily_dd_pct,limit=a?.dd_limit_pct;
 const metric=(name,value,sub,tone='')=>'<div><label>'+name+'</label><strong class="'+tone+'">'+value+'</strong>'+sub+'</div>';
 const currency=esc(a?.currency||'USD');
 $('metrics').innerHTML=metric('Balance · ยอดคงเหลือ',fmt(a?.balance),'<small>'+currency+(replaying?' · SIMULATED':' · DEMO')+'</small>')+
 metric('Equity · มูลค่าพอร์ต',fmt(a?.equity),'<small>'+currency+' · '+(a?.open_positions.length||0)+' OPEN</small>')+
 metric('Floating P&L',sign(a?.floating_pnl),'<small>'+currency+' · '+(a?.balance?pct(a.floating_pnl/a.balance):'—')+'</small>',color(a?.floating_pnl))+
 metric('Daily Drawdown',fmt(dd)+(dd==null?'':'%')+' <small>/ '+fmt(limit)+'%</small>','<div class="track"><div style="width:'+Math.min(100,100*dd/limit||0)+'%;background:var(--red)"></div></div><small>'+(a?.kill_switch?'KILL SWITCH ON':dd==null?'UNKNOWN':'LIMIT '+fmt(limit)+'%')+'</small>',a?.kill_switch?'down':'');
 text('symbol',a?.symbol||'XAUUSD');
 text('cursor',replaying?'Replay · '+time(m.cursor)+' UTC':'แท่งปิดล่าสุด · UTC');
 $('replay').hidden=!replaying;$('pause').innerHTML=icons[m.paused?'play':'pause'];$('speed').value=m.speed;
 text('regime',label[l?.regime]||'ยังไม่มีสัญญาณ');$('regime').className={TREND_UP:'up',TREND_DOWN:'down',HIGH_VOL_NOISE:'gold',SIDEWAY:'blue'}[l?.regime]||'';
 text('bias',l?.direction_bias||'—');text('confidence',l?Math.round(l.confidence*100)+'%':'—');
 $('gauge').style.background='conic-gradient(#efbf6b '+((l?.confidence||0)*360)+'deg, #263343 0)';
 text('threshold',l?(l.confidence<.60?'ต่ำกว่าเกณฑ์':'ผ่านเกณฑ์'):'—');
 text('provider',replaying?'Calendar proxy':'LLM');
 $('agents').innerHTML=[['Macro & Calendar',s.desk?.macro],['Higher timeframe',s.desk?.higher_tf],['Risk Officer',r]].map(([name,o])=>'<div class="agent"><div class="row between"><b>'+name+'</b>'+badge(o?.recommendation||o?.risk_mode||'WAIT')+'</div><small>'+esc(o?.reason)+'</small></div>').join('');
 $('lot').innerHTML='<span>ตัวคูณ Lot · หลังข้อจำกัด</span><b>'+(!a||!r||!ack?'—':a.reduce_only||m.error?'0.00×':fmt(r.lot_multiplier)+'×')+'</b>';
 text('num','('+ (a?.open_positions.length||0)+')');text('spread','Spread '+fmt(a?.spread_points,0)+' pts');
 $('positions').innerHTML=table(['Ticket','Symbol','Side','Lot','Entry','SL','TP','P&L'],(a?.open_positions||[]).map(p=>[esc(p.ticket),esc(p.symbol),esc(p.side),fmt(p.lots),fmt(p.entry_price),fmt(p.sl),fmt(p.tp),sign(p.floating_pnl)]),a?'ไม่มีสถานะเปิด':'รอสถานะจาก EA');
 candles();
 const key=JSON.stringify([s.performance.map(r=>[r.run_id,r.equity_curve.at(-1)]),m.model?.id,m.training]);
 if(statsKey!==key){statsKey=key;model();performanceView()}
 let top=JSON.stringify(s.recent_audit[0]);if(logKey!==top){logKey=top;journal()}
}
async function post(path,obj){
 const response=await fetch('/api/v1/'+path,{method:'POST',headers:{'content-type':'application/json','x-hybrid':'v1'},body:JSON.stringify(obj)});
 const data=await response.json();if(!response.ok)throw new Error(data.message);return data;
}
function show(title,msg,confirm=false){
 text('title',title);text('message',msg);$('reason').hidden=$('ok').hidden=!confirm;$('reason').required=confirm;$('reason').value='';
 $('modal').showModal()
}
async function control(action,reason,revision){
 waiting=true;render();
 try{
 const obj=await post('control',{action,reason,expected_revision:revision,account_ref:s.control.account_ref,symbol:s.control.symbol,request_id:crypto.randomUUID()});
 expected=obj.revision;
 }catch(e){show('ยังไม่ได้รับการยืนยัน',e.message+' · ตรวจสอบสถานะล่าสุดก่อนลองอีกครั้ง')}
 finally{waiting=false;render()}
}
$('settings').onclick=()=>show('รายละเอียดระบบ',!s?'กำลังเชื่อมต่อ':[
 replay()?'Replay · ใช้ข้อมูลราคาย้อนหลังและพอร์ตจำลองเท่านั้น\n1× เดินหน้า 1 แท่งทุก 4 วินาที':'MT5 Demo · ตรวจสอบการเชื่อมต่อก่อนอนุญาตเทรด',
 'ตัวควบคุม #'+s.control?.revision+' · '+(m.control?.ack_utc?'ยืนยัน '+m.control.ack_utc:'รอยืนยัน'),
 'สัญญาณล่าสุด '+(s.signal?.timestamp_utc||'—')+' · TTL '+(s.signal?.ttl_seconds??'—')+'s',
 'VETO ถึง '+(s.desk?.risk_officer.veto_until_utc||'—'),
 'เหตุผลที่ห้ามเข้าเพิ่ม\n'+(s.account?.block_reasons.join(' · ')||'—'),
 'Bid '+fmt(s.account?.bid)+'    Ask '+fmt(s.account?.ask),
 'แหล่งข้อมูล '+(m.model?.source||'—')].join('\n\n'));
$('cancel').onclick=()=>$('modal').close();
$('veto').onclick=()=>control('VETO','Manual pause from dashboard',s.control.revision);
$('resume').onclick=()=>{clickedRevision=s.control.revision;show('ยืนยันปลด Manual VETO',replay()?'มีผลกับพอร์ตจำลองใน Replay เท่านั้น':'EA อาจเปิดสถานะ Demo ได้เมื่อผ่านด่านความเสี่ยงอื่นทั้งหมด',true)};
$('confirm').onsubmit=e=>{e.preventDefault();if(!$('reason').value.trim())return;$('modal').close();control('RESUME',$('reason').value.trim(),clickedRevision)};
$('frames').onclick=e=>{if(e.target.tagName!=='BUTTON')return;frame=e.target.textContent;for(const b of $('frames').children)b.classList.toggle('active',b===e.target);candles()};
$('ema').onclick=()=>{ema=!ema;$('ema').classList.toggle('off',!ema);candles()};
$('expand').onclick=()=>$('chartBox').classList.toggle('large');
document.addEventListener('keydown',e=>{if(e.key==='Escape')$('chartBox').classList.remove('large')});
$('filter').onchange=journal;$('series').onchange=()=>{$('perfPlot').hidden=false;performanceView()};
$('pause').onclick=()=>post('replay',{paused:!m.paused,speed:m.speed}).catch(e=>notice(e.message));
$('speed').onchange=()=>post('replay',{paused:m.paused,speed:Number($('speed').value)}).catch(e=>notice(e.message));
$('candles').onmousemove=e=>{mouse={x:e.offsetX,y:e.offsetY};candles()};
$('candles').onmouseleave=()=>{mouse=null;candles()};
new ResizeObserver(candles).observe($('plot'));new ResizeObserver(performanceView).observe($('perfPlot'));
function nav(){for(const a of document.querySelectorAll('nav a')) a.classList.toggle('active',a.hash===(location.hash||'#overview'))}
window.onhashchange=nav;nav();
function disconnect(){
 dead=true;$('veto').disabled=$('resume').disabled=true;
 text('manual','ไม่ทราบสถานะ');text('lights','OFFLINE · ข้อมูลล่าสุดค้างอยู่');notice('ขาดการเชื่อมต่อ · รีเฟรชหน้าหากเชื่อมต่อใหม่ไม่สำเร็จ');
}
function connect(){
 ws=new WebSocket('ws://'+location.host+'/ws/v1/status');
 ws.onmessage=async e=>{
  try{
   const response=await fetch('/api/v1/market');
   if(!response.ok)throw new Error('Market unavailable');
   m=await response.json();s=JSON.parse(e.data);alive=Date.now();dead=false;render();
  }catch(err){console.error(err);disconnect()}
 };
 ws.onclose=()=>{disconnect();setTimeout(connect,2500)};
}
setInterval(()=>{if(Date.now()-alive>5000&&!dead)disconnect()},1000);
connect();
