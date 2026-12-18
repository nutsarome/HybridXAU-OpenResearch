#property strict
#property description "Offline checks only. No order functions or account access."
#define HYBRID_TEST
const string GUARD_PATH="HybridSelfTest\\memory.test";
const string InpAccountRef="demo-lab";
const double InpMinConfidence=0.6,InpMaxDailyDD=2;
const bool InpEnableDemoOrders=false;

#include "Wire.mqh"
#include "Guard.mqh"
#include "Strategy.mqh"
#include "State.mqh"

int passed=0,failed=0;
string report="";
void Check(bool ok,string name)
{
   if(ok) passed++;
   else { failed++; Print("FAILED ",name); }
   report+=(ok ? "PASS " : "FAIL ")+name+"\r\n";
}
string Changed(string src,string term,string subst)
{
   StringReplace(src,term,subst);
   return src;
}

void RunTests()
{
   string msg="{\"symbol\":\"XAUUSD\",\"timestamp_utc\":\"2026-12-15T09:15:00Z\",\"ttl_seconds\":60,"
      "\"ml_layer\":{\"regime\":\"SIDEWAY\",\"direction_bias\":\"NEUTRAL\",\"confidence\":0.78},"
      "\"agent_layer\":{\"risk_mode\":\"REDUCE\",\"lot_multiplier\":0.5,\"veto_until_utc\":null,\"reason\":\"test\"}}";
   string pause="{\"symbol\":\"XAUUSD\",\"timestamp_utc\":\"2026-12-15T09:15:00Z\",\"account_ref\":\"demo-lab\","
      "\"revision\":1,\"request_id\":\"test-1\",\"action\":\"VETO\",\"reason\":\"pause\"}";
   datetime now=D'2026.12.15 09:15:00';
   Signal s;
   Check(DecodeSignal(msg,"XAUUSD",s) && s.stamp==now && s.multiplier==0.5,"valid signal");
   Check(!DecodeSignal(msg,"XAUUSD.iux",s),"symbol mismatch");
   Check(!DecodeSignal(Changed(msg,"0.5","1.0"),"XAUUSD",s),"invalid risk");
   Check(!DecodeSignal(Changed(msg,"\"ttl_seconds\"","\"ttl_seconds\":30,\"ttl_seconds\""),"XAUUSD",s),"duplicate");
   Check(!DecodeSignal(Changed(msg,"0.78","1.2"),"XAUUSD",s),"confidence");
   Check(!DecodeSignal(Changed(msg,"2026-12-15","2026-02-30"),"XAUUSD",s),"calendar");
   Check(!DecodeSignal(Changed(msg,"NEUTRAL","BULLISH"),"XAUUSD",s),"bias");
   Check(!DecodeSignal(msg+"x","XAUUSD",s),"trailing data");
   Check(!DecodeSignal(Changed(msg,"60,","301,"),"XAUUSD",s),"TTL limit");
   Check(!DecodeSignal(Changed(msg,"test\"","test\",\"order\":\"BUY\""),"XAUUSD",s),"extra key");
   Check(DecodeSignal(Changed(msg,"test","\\u0e01 \\\"test\\\""),"XAUUSD",s),"escaped text");
   string copy="";
   Check(ReplaceText("HybridSelfTest\\wire.json",msg) &&
         ReplaceText("HybridSelfTest\\wire.json",pause) &&
         ReadText("HybridSelfTest\\wire.json",copy) && copy==pause,"file replace");
   blocks=""; ApplySignal(now-1,msg,"XAUUSD");
   Check(blocks==Quote("SIGNAL_REPLAY_OR_FUTURE"),"future");
   blocks=""; ApplySignal(now+59,msg,"XAUUSD");
   Check(blocks=="" && signalAck!="null","fresh");
   blocks=""; ApplySignal(now+60,msg,"XAUUSD");
   Check(blocks==Quote("SIGNAL_STALE") && signalAck=="null","expiry boundary");
   blocks=""; ApplySignal(now+60,"","XAUUSD");
   Check(blocks==Quote("SIGNAL_INVALID"),"missing file");
   string veto=Changed(Changed(Changed(Changed(msg,"09:15:00","09:16:00"),
                       "REDUCE","VETO"),"0.5","0"),"null","\"2026-12-15T09:18:00Z\"");
   blocks=""; ApplySignal(now+60,veto,"XAUUSD");
   Check(blocks==Quote("AGENT_VETO"),"agent veto");
   blocks=""; ApplySignal(now+90,Changed(msg,"09:15:00","09:16:30"),"XAUUSD");
   Check(blocks==Quote("AGENT_VETO"),"early release blocked");
   blocks=""; ApplySignal(now+180,Changed(msg,"09:15:00","09:18:00"),"XAUUSD");
   Check(blocks=="","fresh after veto");
   blocks=""; ApplySignal(now+181,Changed(msg,"09:15:00","09:17:59"),"XAUUSD");
   Check(blocks==Quote("SIGNAL_REPLAY_OR_FUTURE"),"rollback");
   blocks=""; ApplyControl(now,pause,"XAUUSD");
   Check(blocks==Quote("MANUAL_VETO") && controlAck=="1","manual veto");
   Snapshot a={};
   a.symbol="XAUUSD"; a.currency="USD"; a.connected=true; a.quoted=true;
   a.stamp=now; a.balance=10000; a.equity=9950; a.profit=-50;
   a.point=0.01; a.bid=2600; a.ask=2600.25;
   a.rows=PositionRow(9007199254740993,"XAUUSD",true,0.1,2605,2595,2620,-50,true);
   TrackPeak(now,10000);
   TrackPeak(now,a.equity);
   signalAck=Quote(Iso(now));
   Check(ReplaceText("HybridSelfTest\\account_state.json",StateJson(a)),"write position snapshot");
   a.connected=false; a.quoted=false; a.rows="";
   signalAck="null"; controlAck="null"; dd=-1;
   blocks=""; Block("DISCONNECTED");
   Check(ReplaceText("HybridSelfTest\\disconnected.json",StateJson(a)),"write disconnected snapshot");
   blocks=""; ApplyControl(now,Changed(pause,"VETO","RESUME"),"XAUUSD");
   Check(mem.manual && controlAck=="null","same revision cannot resume");
   blocks=""; ApplyControl(now,Changed(Changed(pause,"VETO","RESUME"),"revision\":1","revision\":2"),"XAUUSD");
   Check(!mem.manual && blocks=="" && controlAck=="2","resume");
   blocks=""; ApplyControl(now,pause,"XAUUSD");
   Check(controlAck=="null" && blocks!="","old control");
   TrackPeak(now,10000);
   TrackPeak(now,9800);
   TrackPeak(now,9999);
   Check(mem.killed && mem.peak==10000,"daily DD latch");
   identity="selftest";
   Check(Store() && Restore() && mem.killed && mem.revision==2 && mem.lastSignal==now+180,"restart");
   TrackPeak(now+86400,9900);
   Check(!mem.killed && mem.peak==9900 && dd==0,"new day");
   Check(FloorLots(0.01,0.10,0.01,10,10,0.5)==0,"below minimum");
   Check(FloorLots(0.01,0.10,0.01,100,1,0.5)==0.05,"reduce cap");
   MqlRates bars[22];
   for(int i=2;i<=21;i++)
   {
      bars[i].high=102; bars[i].low=98;
      bars[i].close=99+2*(i%2);
   }
   bars[1].close=103;
   Check(Direction("TREND_UP",bars)==1 && Direction("SIDEWAY",bars)==-1,"up and range");
   bars[1].close=97;
   Check(Direction("TREND_DOWN",bars)==-1 && Direction("SIDEWAY",bars)==1,"down and range");
   Check(Direction("HIGH_VOL_NOISE",bars)==0,"noise");
   string summary=StringFormat("HybridSelfTest passed=%d failed=%d",passed,failed);
   Print(summary);
   if(!ReplaceText("HybridSelfTest\\result.txt",report+summary)) Print("Cannot save test report");
}

#ifndef HYBRID_MATH_TEST
void OnStart() { RunTests(); }
#endif
