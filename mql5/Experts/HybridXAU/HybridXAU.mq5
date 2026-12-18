#property strict
#property version "2.00"
#property description "XAUUSD demo research. Observer by default. No real or contest accounts."

input bool   InpEnableDemoOrders=false;
input long   InpExpectedDemoLogin=0;
input string InpExpectedServer="";
input string InpAccountRef="demo-lab";
input long   InpMagic=2026121502;
input double InpRiskPct=0.25;
input double InpMaxDailyDD=2.0;
input double InpLotCap=0.10;
input int    InpMaxSpreadPoints=40;
input int    InpDeviationPoints=10;
input double InpMinConfidence=0.60;
input double InpStopATR=2.0;

#include "Wire.mqh"
#include "Guard.mqh"

long boundLogin;
string boundServer,lastBlocks="__startup__";
int atrHandle=INVALID_HANDLE,lockHandle=INVALID_HANDLE;
datetime seenBar;
ulong lastTickMs;
bool stateWritable=false;

bool Bound()
{
   ResetLastError();
   return boundLogin>0 && boundServer!="" &&
          AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO &&
          AccountInfoInteger(ACCOUNT_LOGIN)==boundLogin &&
          AccountInfoString(ACCOUNT_SERVER)==boundServer && GetLastError()==0;
}

bool Connected() { return TerminalInfoInteger(TERMINAL_CONNECTED)!=0; }

bool CanSend()
{
   return InpEnableDemoOrders && Bound() && Connected() &&
          InpExpectedDemoLogin==boundLogin && InpExpectedServer==boundServer &&
          AccountInfoInteger(ACCOUNT_MARGIN_MODE)==ACCOUNT_MARGIN_MODE_RETAIL_HEDGING &&
          TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED) &&
          AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) && AccountInfoInteger(ACCOUNT_TRADE_EXPERT);
}

bool QuoteReady(MqlTick &t)
{
   if(!Connected() || !lastTickMs || GetTickCount64()-lastTickMs>15000 ||
      !SymbolInfoTick(_Symbol,t) || t.bid<=0 || t.ask<t.bid) return false;
   long age=TimeTradeServer()-t.time;
   return age>=-2 && age<=15;
}

bool SpreadOK(const MqlTick &t)
{
   return (t.ask-t.bid)/_Point<=InpMaxSpreadPoints+1e-7;
}

bool RefreshGates()
{
   blocks="";
   datetime now=TimeGMT();
   if(!Bound()) { Block("ACCOUNT_CHANGED"); return false; }
   if(!Connected()) Block("DISCONNECTED");
   else
   {
      TrackPeak(now,AccountInfoDouble(ACCOUNT_EQUITY));
      if(!CleanHistory(now)) Block("CASH_FLOW_OR_HISTORY");
   }
   if(dd<0) Block("NO_DD_BASELINE");
   if(mem.killed) Block("DAILY_DD");
   string control="",signal="";
   if(!ReadText("manual_control.json",control)) control="";
   if(!ReadText("regime_signal.json",signal)) signal="";
   datetime received=TimeGMT();
   ApplyControl(received,control,_Symbol);
   ApplySignal(received,signal,_Symbol);
   MqlTick t;
   if(!QuoteReady(t)) Block("QUOTE_STALE");
   else if(!SpreadOK(t)) Block("SPREAD");
   if(!InpEnableDemoOrders) Block("OBSERVER");
   else if(!CanSend()) Block("TRADING_DISABLED");
   if(!stateWritable) Block("STATE_UNAVAILABLE");
   if(!Store())
   {
      Block("GUARD_IO");
      controlAck="null";
      signalAck="null";
   }
   return blocks=="";
}

#include "Execution.mqh"

#include "State.mqh"

bool WriteState()
{
   if(!Bound()) return false;
   Snapshot a={};
   int total=PositionsTotal();
   for(int i=0;i<total;i++)
   {
      ulong id=PositionGetTicket(i);
      if(!id) return false;
      if(i>0) a.rows+=",";
      a.rows+=PositionRow(id,PositionGetString(POSITION_SYMBOL),
                         PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY,
                         PositionGetDouble(POSITION_VOLUME),PositionGetDouble(POSITION_PRICE_OPEN),
                         PositionGetDouble(POSITION_SL),PositionGetDouble(POSITION_TP),
                         PositionGetDouble(POSITION_PROFIT),OwnPosition());
   }
   if(total!=PositionsTotal()) return false;
   MqlTick t;
   a.quoted=QuoteReady(t);
   a.connected=Connected();
   if(!a.connected && blocks=="") Block("DISCONNECTED");
   if(!a.quoted && blocks=="") Block("QUOTE_STALE");
   if(a.quoted) { a.bid=t.bid; a.ask=t.ask; }
   a.stamp=TimeGMT();
   a.symbol=_Symbol;
   a.currency=AccountInfoString(ACCOUNT_CURRENCY);
   a.point=_Point;
   a.balance=AccountInfoDouble(ACCOUNT_BALANCE);
   a.equity=AccountInfoDouble(ACCOUNT_EQUITY);
   a.profit=AccountInfoDouble(ACCOUNT_PROFIT);
   if(a.connected)
   {
      TrackPeak(a.stamp,a.equity);
      if(mem.killed && StringFind(blocks,Quote("DAILY_DD"))<0) Block("DAILY_DD");
      if(dd<0 && StringFind(blocks,Quote("NO_DD_BASELINE"))<0) Block("NO_DD_BASELINE");
      if(!Store() && StringFind(blocks,Quote("GUARD_IO"))<0) Block("GUARD_IO");
   }
   return Bound() && ReplaceText("account_state.json",StateJson(a));
}

int OnInit()
{
   boundLogin=AccountInfoInteger(ACCOUNT_LOGIN);
   boundServer=AccountInfoString(ACCOUNT_SERVER);
   if(!Bound() || !Connected() || !Identifier(_Symbol,true) || !Identifier(InpAccountRef) ||
      MQLInfoInteger(MQL_TESTER))
   {
      Print("Requires a connected XAUUSD demo chart and a valid account alias.");
      return INIT_FAILED;
   }
   if(InpEnableDemoOrders && (InpExpectedDemoLogin!=boundLogin || InpExpectedServer!=boundServer ||
      AccountInfoInteger(ACCOUNT_MARGIN_MODE)!=ACCOUNT_MARGIN_MODE_RETAIL_HEDGING))
   {
      Print("Demo execution requires a matching login, server and hedging account.");
      return INIT_FAILED;
   }
   if(InpMagic<=0 || InpRiskPct<=0 || InpRiskPct>InpMaxDailyDD || InpMaxDailyDD>=100 ||
      InpMaxSpreadPoints<=0 || InpDeviationPoints<0 || InpMinConfidence<0 ||
      InpMinConfidence>1 || InpStopATR<=0 || InpLotCap<=0 || _Point<=0)
      return INIT_PARAMETERS_INCORRECT;
   lockHandle=FileOpen("HybridXAU.lock",FILE_BIN|FILE_READ|FILE_WRITE);
   if(lockHandle==INVALID_HANDLE)
   {
      Print("Cannot lock this terminal's bridge. Use one instance only.");
      return INIT_FAILED;
   }
   identity=(string)Fingerprint(boundServer+"|"+(string)boundLogin+"|"+_Symbol+"|"+InpAccountRef);
   if(!Restore())
   {
      Print("Guard missing, damaged or bound to another account. Start in observer mode on a dedicated terminal.");
      return INIT_FAILED;
   }
   atrHandle=iATR(_Symbol,PERIOD_M15,14);
   if(atrHandle==INVALID_HANDLE || !EventSetTimer(1)) return INIT_FAILED;
   seenBar=iTime(_Symbol,PERIOD_M15,0);
   Print("HybridXAU initialized. Demo order permission=",InpEnableDemoOrders);
   return INIT_SUCCEEDED;
}

void OnTimer()
{
   if(!Bound()) { ExpertRemove(); return; }
   RefreshGates();
   if(blocks!="") CancelPending();
   Protect();
   stateWritable=WriteState();
   if(!stateWritable && blocks=="") Block("STATE_UNAVAILABLE");
   if(lastBlocks!=blocks)
   {
      Print("Entry gates: ",blocks=="" ? "READY" : blocks);
      lastBlocks=blocks;
   }
   Comment("HybridXAU DEMO  ",InpEnableDemoOrders ? "ARMED" : "OBSERVER",
           "\n",signalAck=="null" ? "NO FRESH SIGNAL" : active.regime+" / "+active.mode,
           "\n",blocks=="" ? "READY" : blocks,
           "\nControl revision ",controlAck,"   Signal ",signalAck);
}

void OnTick()
{
   if(!Bound() || !Connected()) return;
   lastTickMs=GetTickCount64();
   TrackPeak(TimeGMT(),AccountInfoDouble(ACCOUNT_EQUITY));
   Store();
   datetime bar=iTime(_Symbol,PERIOD_M15,0);
   if(bar<=0 || bar<=seenBar) return;
   datetime previous=seenBar;
   seenBar=bar;
   if(previous>0 && bar-previous==PeriodSeconds(PERIOD_M15) && TimeCurrent()-bar<30)
      TryEntry(bar);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(atrHandle!=INVALID_HANDLE) IndicatorRelease(atrHandle);
   if(lockHandle!=INVALID_HANDLE) FileClose(lockHandle);
   Comment("");
}
