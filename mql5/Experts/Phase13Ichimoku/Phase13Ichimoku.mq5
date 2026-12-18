// Phase 13 forward test: Ichimoku 9/26/52 on UTC-aligned H4, Tenkan/Kijun cross on the cloud side,
// SL 2 ATR(14), exit on the first H4 close back through Kijun. Same rule as src/research/phase13.py.
// Demo accounts only. Orders are sent only when InpEnableDemoOrders=true; otherwise it logs signals.
// No DLL, no HTTP, no account identifiers in the log.
#property strict
#property version   "1.00"
#property description "Phase 13 Ichimoku H4 forward test. Demo only. Logs to MQL5/Files/Phase13Ichimoku_log.csv"

input bool   InpEnableDemoOrders=false; // false = signal log only
input double InpRiskPct=0.25;           // % of equity risked to the stop
input double InpLotCap=0.10;
input double InpMaxDailyDD=2.0;         // % from today's equity peak (UTC day); blocks new entries
input double InpMaxSpreadPoints=40;
input double InpStopATR=2.0;
input int    InpMaxHoldBars=300;
input long   InpMagic=13013;
input int    InpDeviationPoints=30;

const string LOG_FILE="Phase13Ichimoku_log.csv";
const int H4=14400;

struct Bar { datetime t; double o,h,l,c; };
Bar bars[];
double ten[],kij[],top[],bot[],atr[];
datetime lastBucket=0;
datetime entryBucket=0;
double dayPeak=0;
long dayIndex=-1;

bool DemoOK()
{
   return AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO && StringFind(_Symbol,"XAU")>=0;
}

int UtcOffset()
{
   long d=(long)(TimeTradeServer()-TimeGMT());
   return (int)(MathRound(d/3600.0)*3600);
}

void Log(string line)
{
   int f=FileOpen(LOG_FILE,FILE_READ|FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ);
   if(f==INVALID_HANDLE) { Print("Log open failed ",GetLastError()); return; }
   if(FileSize(f)==0)
      FileWriteString(f,"kind,time_utc,open,high,low,close,tenkan,kijun,cloud_top,cloud_bot,atr,signal,action,detail\n");
   FileSeek(f,0,SEEK_END);
   FileWriteString(f,line+"\n");
   FileClose(f);
}

string Num(double v) { return MathIsValidNumber(v) ? DoubleToString(v,_Digits+2) : ""; }

// Completed UTC H4 buckets from closed H1 bars. A bucket still forming in UTC is dropped.
bool Build()
{
   MqlRates r[];
   int n=CopyRates(_Symbol,PERIOD_H1,1,2400,r);
   if(n<600) return false;
   int off=UtcOffset();
   datetime now=TimeGMT();
   ArrayResize(bars,0);
   for(int i=0;i<n;i++)
   {
      datetime u=r[i].time-off;
      datetime b=u-(u%H4);
      if(b+H4>now) break;
      int k=ArraySize(bars);
      if(k>0 && bars[k-1].t==b)
      {
         bars[k-1].h=MathMax(bars[k-1].h,r[i].high);
         bars[k-1].l=MathMin(bars[k-1].l,r[i].low);
         bars[k-1].c=r[i].close;
      }
      else
      {
         ArrayResize(bars,k+1);
         bars[k].t=b; bars[k].o=r[i].open; bars[k].h=r[i].high; bars[k].l=r[i].low; bars[k].c=r[i].close;
      }
   }
   int m=ArraySize(bars);
   if(m<200) return false;
   ArrayResize(ten,m); ArrayResize(kij,m); ArrayResize(top,m); ArrayResize(bot,m); ArrayResize(atr,m);
   double a[],b52[];
   ArrayResize(a,m); ArrayResize(b52,m);
   double w=0;
   for(int i=0;i<m;i++)
   {
      ten[i]=Mid(i,9); kij[i]=Mid(i,26); b52[i]=Mid(i,52);
      a[i]=(MathIsValidNumber(ten[i]) && MathIsValidNumber(kij[i])) ? (ten[i]+kij[i])/2 : EMPTY_VALUE;
      top[i]=EMPTY_VALUE; bot[i]=EMPTY_VALUE;
      if(i>=26 && a[i-26]!=EMPTY_VALUE && MathIsValidNumber(b52[i-26]))
      {
         top[i]=MathMax(a[i-26],b52[i-26]);
         bot[i]=MathMin(a[i-26],b52[i-26]);
      }
      double tr=bars[i].h-bars[i].l;
      if(i>0) tr=MathMax(tr,MathMax(MathAbs(bars[i].h-bars[i-1].c),MathAbs(bars[i].l-bars[i-1].c)));
      w=(i==0) ? tr : w+(tr-w)/14.0;   // Wilder smoothing, same as pandas ewm(alpha=1/14, adjust=False)
      atr[i]=(i>=13) ? w : EMPTY_VALUE;
   }
   return true;
}

double Mid(int i,int n)
{
   if(i<n-1) return EMPTY_VALUE;
   double hi=bars[i].h,lo=bars[i].l;
   for(int k=i-n+1;k<i;k++) { hi=MathMax(hi,bars[k].h); lo=MathMin(lo,bars[k].l); }
   return (hi+lo)/2;
}

bool Valid(double v) { return v!=EMPTY_VALUE && MathIsValidNumber(v); }

int Signal(int i)
{
   if(i<1 || !Valid(ten[i]) || !Valid(kij[i]) || !Valid(ten[i-1]) || !Valid(kij[i-1]) || !Valid(top[i])) return 0;
   if(ten[i]>kij[i] && ten[i-1]<=kij[i-1] && bars[i].c>top[i]) return 1;
   if(ten[i]<kij[i] && ten[i-1]>=kij[i-1] && bars[i].c<bot[i]) return -1;
   return 0;
}

string Row(string kind,int i,int sig,string action,string detail)
{
   return kind+","+TimeToString(bars[i].t,TIME_DATE|TIME_MINUTES)+","+Num(bars[i].o)+","+Num(bars[i].h)+","+Num(bars[i].l)+","+
      Num(bars[i].c)+","+Num(ten[i])+","+Num(kij[i])+","+(Valid(top[i])?Num(top[i]):"")+","+(Valid(bot[i])?Num(bot[i]):"")+","+
      (Valid(atr[i])?Num(atr[i]):"")+","+(string)sig+","+action+","+detail;
}

ulong OwnPosition(int &side)
{
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong id=PositionGetTicket(i);
      if(id && PositionGetString(POSITION_SYMBOL)==_Symbol && PositionGetInteger(POSITION_MAGIC)==InpMagic)
      {
         side=PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY ? 1 : -1;
         return id;
      }
   }
   return 0;
}

ENUM_ORDER_TYPE_FILLING Filling()
{
   long f=SymbolInfoInteger(_Symbol,SYMBOL_FILLING_MODE);
   if((f & SYMBOL_FILLING_FOK)!=0) return ORDER_FILLING_FOK;
   if((f & SYMBOL_FILLING_IOC)!=0) return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
}

bool Send(MqlTradeRequest &r,string what)
{
   MqlTradeResult res={};
   ResetLastError();
   bool ok=OrderSend(r,res) && (res.retcode==TRADE_RETCODE_DONE || res.retcode==TRADE_RETCODE_DONE_PARTIAL);
   PrintFormat("%s retcode=%u error=%d deal=%I64u",what,res.retcode,GetLastError(),res.deal);
   return ok;
}

void ClosePosition(ulong id,int side,string reason,int i)
{
   if(!InpEnableDemoOrders || !DemoOK()) { Log(Row("exit_signal",i,0,"logged_only",reason)); return; }
   MqlTick t;
   if(!SymbolInfoTick(_Symbol,t) || !PositionSelectByTicket(id)) return;
   MqlTradeRequest r={};
   r.action=TRADE_ACTION_DEAL; r.position=id; r.symbol=_Symbol; r.magic=InpMagic;
   r.volume=PositionGetDouble(POSITION_VOLUME);
   r.type=side>0 ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
   r.price=side>0 ? t.bid : t.ask;
   r.deviation=InpDeviationPoints; r.type_filling=Filling(); r.comment="P13 "+reason;
   Log(Row("exit_signal",i,0,Send(r,"close") ? "close_sent" : "close_failed",reason));
}

double Lots(int side,double price,double sl)
{
   double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP),lo=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double hi=MathMin(InpLotCap,SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX)),loss;
   if(step<=0 || lo<=0 || hi<lo || !OrderCalcProfit(side>0?ORDER_TYPE_BUY:ORDER_TYPE_SELL,_Symbol,1.0,price,sl,loss) || loss>=0) return 0;
   double lots=MathFloor(AccountInfoDouble(ACCOUNT_EQUITY)*InpRiskPct/100/(-loss)/step)*step;
   return lots<lo ? 0 : MathMin(lots,hi);
}

bool DailyOK()
{
   long d=(long)TimeGMT()/86400;
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   if(d!=dayIndex) { dayIndex=d; dayPeak=eq; }
   dayPeak=MathMax(dayPeak,eq);
   return dayPeak>0 && 100*(dayPeak-eq)/dayPeak<InpMaxDailyDD;
}

void Enter(int side,int i)
{
   string why="";
   MqlTick t={};
   if(!InpEnableDemoOrders) why="orders_disabled";
   else if(!DemoOK()) why="not_demo";
   else if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)) why="algo_trading_off";
   else if(!SymbolInfoTick(_Symbol,t)) why="no_quote";
   else if((t.ask-t.bid)/_Point>InpMaxSpreadPoints) why="spread_"+DoubleToString((t.ask-t.bid)/_Point,0);
   else if(!DailyOK()) why="daily_dd";
   if(why!="") { Log(Row("entry_signal",i,side,"skipped",why)); return; }
   MqlTradeRequest r={};
   r.action=TRADE_ACTION_DEAL; r.symbol=_Symbol; r.magic=InpMagic;
   r.type=side>0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   r.price=side>0 ? t.ask : t.bid;
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double dist=MathMax(InpStopATR*atr[i],(1+SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL))*_Point);
   r.sl=NormalizeDouble(MathRound((r.price-side*dist)/tick)*tick,_Digits);
   r.volume=Lots(side,r.price,r.sl);
   if(r.volume<=0) { Log(Row("entry_signal",i,side,"skipped","min_lot_above_risk")); return; }
   r.deviation=InpDeviationPoints; r.type_filling=Filling(); r.comment="P13 entry";
   bool ok=Send(r,"entry");
   if(ok) entryBucket=bars[i].t+H4;
   Log(Row("entry_signal",i,side,ok?"entry_sent":"entry_failed",
       "price="+Num(r.price)+";sl="+Num(r.sl)+";lots="+DoubleToString(r.volume,2)+";spread_pts="+DoubleToString((t.ask-t.bid)/_Point,0)));
}

void OnNewBucket()
{
   int i=ArraySize(bars)-1;
   int sig=Signal(i);
   Log(Row("bar",i,sig,"",""));
   int side=0;
   ulong id=OwnPosition(side);
   if(id)
   {
      if(entryBucket==0) entryBucket=(datetime)PositionGetInteger(POSITION_TIME)-UtcOffset();
      bool after=bars[i].t>=entryBucket;  // never exit on the entry bar's own close, as in the backtest
      if(after && Valid(kij[i]) && side*(bars[i].c-kij[i])<0) ClosePosition(id,side,"kijun",i);
      else if((long)(bars[i].t-entryBucket)/H4>=InpMaxHoldBars) ClosePosition(id,side,"max_hold",i);
      return;
   }
   entryBucket=0;
   if(sig!=0 && Valid(atr[i])) Enter(sig,i);
}

int OnInit()
{
   if(!DemoOK())
   {
      Print("Phase13Ichimoku: blocked. Demo account and an XAU symbol are required.");
      return INIT_FAILED;
   }
   if(!Build()) { Print("Phase13Ichimoku: not enough H1 history yet (need 600 closed H1 bars)."); return INIT_SUCCEEDED; }
   int m=ArraySize(bars);
   for(int i=0;i<m;i++) Log(Row("history",i,Signal(i),"",""));
   lastBucket=bars[m-1].t;
   PrintFormat("Phase13Ichimoku ready: %d UTC H4 bars, offset %d h, orders %s",m,UtcOffset()/3600,InpEnableDemoOrders?"ON":"OFF (log only)");
   EventSetTimer(60);
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason) { EventKillTimer(); }

void Check()
{
   if(!Build()) return;
   datetime last=bars[ArraySize(bars)-1].t;
   if(last>lastBucket) { lastBucket=last; OnNewBucket(); }
}

void OnTick() { Check(); }
void OnTimer() { Check(); }

void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res)
{
   if(tx.type!=TRADE_TRANSACTION_DEAL_ADD || !HistoryDealSelect(tx.deal)) return;
   if(HistoryDealGetInteger(tx.deal,DEAL_MAGIC)!=InpMagic || HistoryDealGetString(tx.deal,DEAL_SYMBOL)!=_Symbol) return;
   long entry=HistoryDealGetInteger(tx.deal,DEAL_ENTRY);
   string kind=entry==DEAL_ENTRY_IN ? "deal_in" : "deal_out";
   datetime t=(datetime)HistoryDealGetInteger(tx.deal,DEAL_TIME)-UtcOffset();
   Log(kind+","+TimeToString(t,TIME_DATE|TIME_SECONDS)+",,,,"+Num(HistoryDealGetDouble(tx.deal,DEAL_PRICE))+",,,,,,"+
       (string)(HistoryDealGetInteger(tx.deal,DEAL_TYPE)==DEAL_TYPE_BUY?1:-1)+","+
       "reason_"+(string)HistoryDealGetInteger(tx.deal,DEAL_REASON)+","+
       "lots="+DoubleToString(HistoryDealGetDouble(tx.deal,DEAL_VOLUME),2)+";profit="+DoubleToString(HistoryDealGetDouble(tx.deal,DEAL_PROFIT),2)+
       ";commission="+DoubleToString(HistoryDealGetDouble(tx.deal,DEAL_COMMISSION),2)+";swap="+DoubleToString(HistoryDealGetDouble(tx.deal,DEAL_SWAP),2));
}
