// Aggregate Demo measurements only. No trading functions, DLL, HTTP, identifiers or account export.
#property strict
#property version "1.00"
#property description "Read-only XAUUSD cost checks on any connected MT5 Demo USD chart with Algo Trading OFF."

bool Allowed(const long initial)
{
   return initial>0 && AccountInfoInteger(ACCOUNT_LOGIN)==initial &&
      AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO &&
      TerminalInfoInteger(TERMINAL_CONNECTED) && !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) &&
      !MQLInfoInteger(MQL_TESTER) && StringFind(_Symbol,"XAUUSD")==0 &&
      AccountInfoString(ACCOUNT_CURRENCY)=="USD";
}

void OnStart()
{
   const long initial=AccountInfoInteger(ACCOUNT_LOGIN);
   if(!Allowed(initial))
   {
      Print("Blocked: require connected MT5 Demo, USD, XAUUSD chart and Algo Trading OFF.");
      return;
   }
   MqlTick ticks[];
   const int n=CopyTicks(_Symbol,ticks,COPY_TICKS_INFO,0,50000);
   double spreads[];
   if(n<100 || _Point<=0 || ArrayResize(spreads,n)!=n || !Allowed(initial)) return;
   int good=0;
   for(int i=0;i<n;i++)
   {
      if(ticks[i].bid<=0 || ticks[i].ask<ticks[i].bid) return;
      spreads[i]=(ticks[i].ask-ticks[i].bid)/_Point;
      if(spreads[i]<=40.0000001) good++;
   }
   ArraySort(spreads);
   datetime until=TimeCurrent();
   long utcOffsetSec=(long)(TimeTradeServer()-TimeGMT());
   if(!HistorySelect(until-90*86400,until) || !Allowed(initial)) return;
   int count=HistoryDealsTotal(),deals=0;
   double lotIn=0,lotOut=0,costIn=0,costOut=0,swap=0;
   int mixed=0;
   for(int i=0;i<count;i++)
   {
      ulong id=HistoryDealGetTicket(i);
      if(!id) return;
      if(HistoryDealGetString(id,DEAL_SYMBOL)!=_Symbol) continue;
      long type=HistoryDealGetInteger(id,DEAL_TYPE);
      if(type!=DEAL_TYPE_BUY && type!=DEAL_TYPE_SELL) continue;
      long leg=HistoryDealGetInteger(id,DEAL_ENTRY);
      double lot=HistoryDealGetDouble(id,DEAL_VOLUME);
      double cost=-(HistoryDealGetDouble(id,DEAL_COMMISSION)+HistoryDealGetDouble(id,DEAL_FEE));
      swap+=HistoryDealGetDouble(id,DEAL_SWAP);
      deals++;
      if(leg==DEAL_ENTRY_IN) { lotIn+=lot; costIn+=cost; }
      else if(leg==DEAL_ENTRY_OUT || leg==DEAL_ENTRY_OUT_BY) { lotOut+=lot; costOut+=cost; }
      else mixed++;
   }
   if(!Allowed(initial)) return;
   string server=AccountInfoString(ACCOUNT_SERVER);
   int f=FileOpen("DemoCosts.csv",FILE_WRITE|FILE_ANSI|FILE_CSV,',',CP_UTF8);
   if(f==INVALID_HANDLE) { Print("File error ",GetLastError()); return; }
   FileWrite(f,"server","symbol","digits","point","contract","lot_min","lot_step","utc_offset_sec",
              "ticks","first_ms_server","last_ms_server","median_points","p95_points","pass40_pct",
              "deals_90d","mixed_deals","entry_lots","exit_lots","entry_cost_usd","exit_cost_usd",
              "swap_signed_usd","estimated_commission_fee_rt_usd_lot");
   string rt="unavailable";
   if(lotIn>0 && lotOut>0 && mixed==0) rt=DoubleToString(costIn/lotIn+costOut/lotOut,6);
   uint bytes=FileWrite(f,server,_Symbol,_Digits,_Point,SymbolInfoDouble(_Symbol,SYMBOL_TRADE_CONTRACT_SIZE),
      SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN),SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP),utcOffsetSec,n,
      ticks[0].time_msc,ticks[n-1].time_msc,spreads[n/2],spreads[(n*95)/100],100.0*good/n,
      deals,mixed,lotIn,lotOut,costIn,costOut,swap,rt);
   FileClose(f);
   if(bytes>0) Print("MQL5/Files/DemoCosts.csv [",server,"], observed quotes ",n,", deals ",deals,", fee USD/lot RT ",rt);
}
