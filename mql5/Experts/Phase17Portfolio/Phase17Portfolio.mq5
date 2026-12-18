// Phase 17 Multi-Asset Portfolio EA (XAUUSD / BTCUSD / SOLUSD)
// Exact frozen Phase 13 Ichimoku H4 (9/26/52 TK cross + Kijun exit, SL 2 ATR)
// + Phase 17 Daily Equity Lock Guard (intraday force-flatten all positions in portfolio Magic
//   and lock out new entries for the rest of the UTC day when equity drops >= InpDailyLockPct).
// Strictly blocks real accounts. On live Demo charts defaults to log-only (InpEnableDemoOrders=false).
#property strict
#property version   "1.00"
#property description "Phase 17 Ichimoku H4 Portfolio EA + Daily Equity Lock Guard (Tester & Demo only)."

input bool   InpEnableDemoOrders    = false; // Live Demo chart: false = log only; ignored in Strategy Tester
input double InpRiskPct             = 0.50;  // % of equity risked to initial 2-ATR stop
input double InpLotCap              = 0.50;  // Maximum lot size per trade
input bool   InpEnableDailyLock     = true;  // Phase 17 Daily Equity Lock (intraday force-flatten + day lockout)
input double InpDailyLockPct        = 3.5;   // Daily equity drop (%) to trigger force-flatten & lockout
input bool   InpLockReferencePeak   = false; // false = from 00:00 UTC start-of-day equity (FTMO); true = trailing peak
input bool   InpLockCloseAllMagic   = true;  // true = flatten ALL symbols with InpMagic across portfolio charts
input double InpMaxSpreadPoints     = 0.0;   // Max spread in points (<=0 uses InpMaxSpreadBps for multi-asset)
input double InpMaxSpreadBps        = 25.0;  // Max spread in basis points (used when InpMaxSpreadPoints<=0)
input double InpStopATR             = 2.0;   // Initial hard stop distance in H4 ATR(14)
input int    InpMaxHoldBars         = 300;   // Max hold duration in H4 bars
input int    InpTesterUtcOffsetHrs  = 2;     // Broker UTC offset (hours) used only in Strategy Tester
input long   InpMagic               = 17001; // Portfolio Magic Number (share across XAUUSD/BTC/SOL charts)
input int    InpDeviationPoints     = 30;
input bool   InpWriteLog            = false; // Write bar/signal/lock CSV to MQL5/Files/

const int H4 = 14400;

struct Bar { datetime t; double o, h, l, c; };
Bar      bars[];
double   ten[], kij[], top[], bot[], atr[];
datetime lastH1Time       = 0;
datetime lastBucket       = 0;
datetime entryBucket      = 0;
long     dayIndex         = -1;
double   dayStartEq       = 0.0;
double   dayPeakEq        = 0.0;
bool     dayLocked        = false;
int      statSignals      = 0;
int      statSkipped      = 0;
int      statLockTriggers = 0;
int      statLockClosed   = 0;

bool IsTester() { return MQLInfoInteger(MQL_TESTER) != 0; }

bool AccountOK()
{
   if(IsTester()) return true;
   return AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO;
}

bool OrdersAllowed()
{
   if(IsTester()) return true;
   return InpEnableDemoOrders && AccountOK() &&
          TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) != 0 &&
          MQLInfoInteger(MQL_TRADE_ALLOWED) != 0;
}

int UtcOffset()
{
   if(IsTester()) return InpTesterUtcOffsetHrs * 3600;
   long d = (long)(TimeTradeServer() - TimeGMT());
   return (int)(MathRound(d / 3600.0) * 3600);
}

datetime NowUtc()
{
   if(IsTester()) return TimeCurrent() - UtcOffset();
   return TimeGMT();
}

string GvLockDayKey()  { return "P17_LOCKDAY_"  + IntegerToString(InpMagic); }
string GvDayIdxKey()   { return "P17_DAYIDX_"   + IntegerToString(InpMagic); }
string GvDayStartKey() { return "P17_DAYSTART_" + IntegerToString(InpMagic); }

void LogLine(const string line)
{
   if(!InpWriteLog) return;
   string fn = "Phase17Portfolio_" + _Symbol + "_log.csv";
   int f = FileOpen(fn, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(f == INVALID_HANDLE) return;
   if(FileSize(f) == 0)
      FileWriteString(f, "kind,time_utc,open,high,low,close,tenkan,kijun,cloud_top,cloud_bot,atr,signal,action,detail\n");
   FileSeek(f, 0, SEEK_END);
   FileWriteString(f, line + "\n");
   FileClose(f);
}

string Num(const double v) { return MathIsValidNumber(v) ? DoubleToString(v, _Digits + 2) : ""; }
bool   Valid(const double v) { return v != EMPTY_VALUE && MathIsValidNumber(v); }

double Mid(const int i, const int n)
{
   if(i < n - 1) return EMPTY_VALUE;
   double hi = bars[i].h, lo = bars[i].l;
   for(int k = i - n + 1; k < i; k++)
   {
      if(bars[k].h > hi) hi = bars[k].h;
      if(bars[k].l < lo) lo = bars[k].l;
   }
   return (hi + lo) * 0.5;
}

bool Build()
{
   MqlRates r[];
   int n = CopyRates(_Symbol, PERIOD_H1, 1, 1600, r);
   if(n < 500) return false;
   int off = UtcOffset();
   datetime now = NowUtc();
   ArrayResize(bars, 0, 500);
   for(int i = 0; i < n; i++)
   {
      datetime u = r[i].time - off;
      datetime b = u - (u % H4);
      if(b + H4 > now) break;
      int k = ArraySize(bars);
      if(k > 0 && bars[k - 1].t == b)
      {
         if(r[i].high > bars[k - 1].h) bars[k - 1].h = r[i].high;
         if(r[i].low  < bars[k - 1].l) bars[k - 1].l = r[i].low;
         bars[k - 1].c = r[i].close;
      }
      else
      {
         ArrayResize(bars, k + 1, 500);
         bars[k].t = b;
         bars[k].o = r[i].open;
         bars[k].h = r[i].high;
         bars[k].l = r[i].low;
         bars[k].c = r[i].close;
      }
   }
   int m = ArraySize(bars);
   if(m < 120) return false;
   ArrayResize(ten, m); ArrayResize(kij, m); ArrayResize(top, m); ArrayResize(bot, m); ArrayResize(atr, m);
   double a[], b52[];
   ArrayResize(a, m); ArrayResize(b52, m);
   double w = 0.0;
   for(int i = 0; i < m; i++)
   {
      ten[i] = Mid(i, 9);
      kij[i] = Mid(i, 26);
      b52[i] = Mid(i, 52);
      a[i]   = (Valid(ten[i]) && Valid(kij[i])) ? (ten[i] + kij[i]) * 0.5 : EMPTY_VALUE;
      top[i] = EMPTY_VALUE;
      bot[i] = EMPTY_VALUE;
      if(i >= 26 && Valid(a[i - 26]) && Valid(b52[i - 26]))
      {
         top[i] = MathMax(a[i - 26], b52[i - 26]);
         bot[i] = MathMin(a[i - 26], b52[i - 26]);
      }
      double tr = bars[i].h - bars[i].l;
      if(i > 0)
         tr = MathMax(tr, MathMax(MathAbs(bars[i].h - bars[i - 1].c), MathAbs(bars[i].l - bars[i - 1].c)));
      w = (i == 0) ? tr : w + (tr - w) / 14.0;
      atr[i] = (i >= 13) ? w : EMPTY_VALUE;
   }
   return true;
}

int Signal(const int i)
{
   if(i < 1 || !Valid(ten[i]) || !Valid(kij[i]) || !Valid(ten[i - 1]) || !Valid(kij[i - 1]) || !Valid(top[i]))
      return 0;
   if(ten[i] > kij[i] && ten[i - 1] <= kij[i - 1] && bars[i].c > top[i]) return 1;
   if(ten[i] < kij[i] && ten[i - 1] >= kij[i - 1] && bars[i].c < bot[i]) return -1;
   return 0;
}

string Row(const string kind, const int i, const int sig, const string action, const string detail)
{
   return kind + "," + TimeToString(bars[i].t, TIME_DATE | TIME_MINUTES) + "," + Num(bars[i].o) + "," +
          Num(bars[i].h) + "," + Num(bars[i].l) + "," + Num(bars[i].c) + "," + Num(ten[i]) + "," +
          Num(kij[i]) + "," + (Valid(top[i]) ? Num(top[i]) : "") + "," + (Valid(bot[i]) ? Num(bot[i]) : "") +
          "," + (Valid(atr[i]) ? Num(atr[i]) : "") + "," + (string)sig + "," + action + "," + detail;
}

ulong OwnPosition(int &side)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong id = PositionGetTicket(i);
      if(id && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic)
      {
         side = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
         return id;
      }
   }
   return 0;
}

ENUM_ORDER_TYPE_FILLING FillingFor(const string sym)
{
   long f = SymbolInfoInteger(sym, SYMBOL_FILLING_MODE);
   if((f & SYMBOL_FILLING_FOK) != 0) return ORDER_FILLING_FOK;
   if((f & SYMBOL_FILLING_IOC) != 0) return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
}

bool Send(MqlTradeRequest &r, const string what)
{
   MqlTradeResult res = {};
   ResetLastError();
   bool ok = OrderSend(r, res) &&
             (res.retcode == TRADE_RETCODE_DONE || res.retcode == TRADE_RETCODE_DONE_PARTIAL);
   if(!ok && !IsTester())
      PrintFormat("%s failed symbol=%s retcode=%u error=%d", what, r.symbol, res.retcode, GetLastError());
   return ok;
}

bool CloseTicket(const ulong id, const string reason)
{
   if(!PositionSelectByTicket(id)) return false;
   string sym = PositionGetString(POSITION_SYMBOL);
   int side = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
   MqlTick t;
   if(!SymbolInfoTick(sym, t)) return false;
   MqlTradeRequest r = {};
   r.action       = TRADE_ACTION_DEAL;
   r.position     = id;
   r.symbol       = sym;
   r.magic        = InpMagic;
   r.volume       = PositionGetDouble(POSITION_VOLUME);
   r.type         = (side > 0) ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
   r.price        = (side > 0) ? t.bid : t.ask;
   r.deviation    = InpDeviationPoints;
   r.type_filling = FillingFor(sym);
   r.comment      = "P17 " + reason;
   return Send(r, "close_" + reason);
}

void ClosePosition(const ulong id, const string reason, const int i)
{
   if(!OrdersAllowed()) { LogLine(Row("exit_signal", i, 0, "logged_only", reason)); return; }
   bool ok = CloseTicket(id, reason);
   LogLine(Row("exit_signal", i, 0, ok ? "close_sent" : "close_failed", reason));
}

int FlattenPortfolioForLock()
{
   if(!OrdersAllowed()) return 0;
   int closed = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong id = PositionGetTicket(i);
      if(!id) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      if(!InpLockCloseAllMagic && PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if(CloseTicket(id, "daily_lock"))
         closed++;
   }
   entryBucket = 0;
   return closed;
}

void SyncDailyState()
{
   long d = (long)NowUtc() / 86400;
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   if(d != dayIndex)
   {
      dayIndex   = d;
      dayLocked  = false;
      dayStartEq = eq;
      dayPeakEq  = eq;
      if(!IsTester())
      {
         // Share exact 00:00 UTC start-of-day equity across multiple charts with same InpMagic
         if(GlobalVariableCheck(GvDayIdxKey()) && (long)GlobalVariableGet(GvDayIdxKey()) == d &&
            GlobalVariableCheck(GvDayStartKey()))
         {
            dayStartEq = GlobalVariableGet(GvDayStartKey());
            dayPeakEq  = MathMax(dayStartEq, eq);
         }
         else
         {
            GlobalVariableSet(GvDayIdxKey(), (double)d);
            GlobalVariableSet(GvDayStartKey(), eq);
         }
      }
   }
   if(eq > dayPeakEq) dayPeakEq = eq;
   if(!IsTester() && GlobalVariableCheck(GvLockDayKey()) && (long)GlobalVariableGet(GvLockDayKey()) == d)
      dayLocked = true;
}

void CheckDailyEquityLock()
{
   SyncDailyState();
   if(!InpEnableDailyLock || InpDailyLockPct <= 0.0 || dayLocked) return;
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   double refEq = InpLockReferencePeak ? dayPeakEq : dayStartEq;
   if(refEq <= 0.0) return;
   double ddPct = 100.0 * (refEq - eq) / refEq;
   if(ddPct >= InpDailyLockPct)
   {
      dayLocked = true;
      statLockTriggers++;
      if(!IsTester())
         GlobalVariableSet(GvLockDayKey(), (double)dayIndex);
      int closed = FlattenPortfolioForLock();
      statLockClosed += closed;
      string msg = StringFormat("daily_lock_hit dd=%.2f%% ref=%.2f eq=%.2f closed=%d", ddPct, refEq, eq, closed);
      if(!IsTester()) Print("Phase17Portfolio: " + msg);
      if(ArraySize(bars) > 0)
         LogLine(Row("daily_lock", ArraySize(bars) - 1, 0, OrdersAllowed() ? "flattened" : "logged_only", msg));
   }
}

bool SpreadOK(const MqlTick &t)
{
   if(t.bid <= 0 || t.ask < t.bid) return false;
   if(InpMaxSpreadPoints > 0.0)
      return ((t.ask - t.bid) / _Point) <= InpMaxSpreadPoints + 1e-7;
   double bps = 10000.0 * (t.ask - t.bid) / t.bid;
   return bps <= InpMaxSpreadBps + 1e-7;
}

double Lots(const int side, const double price, const double sl)
{
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double lo   = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double hi   = MathMin(InpLotCap, SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX));
   double loss = 0.0;
   if(step <= 0 || lo <= 0 || hi < lo) return 0.0;
   if(!OrderCalcProfit(side > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, _Symbol, 1.0, price, sl, loss) || loss >= 0.0)
      return 0.0;
   double raw  = AccountInfoDouble(ACCOUNT_EQUITY) * (InpRiskPct / 100.0) / (-loss);
   double lots = NormalizeDouble(MathFloor(raw / step + 1e-10) * step, 8);
   if(lots < lo) return 0.0;
   return MathMin(lots, hi);
}

void Enter(const int side, const int i)
{
   statSignals++;
   string why = "";
   MqlTick t = {};
   if(!OrdersAllowed()) why = "orders_disabled";
   else if(dayLocked) why = "daily_lock";
   else if(!SymbolInfoTick(_Symbol, t)) why = "no_quote";
   else if(!SpreadOK(t)) why = "spread";
   if(why != "") { statSkipped++; LogLine(Row("entry_signal", i, side, "skipped", why)); return; }

   MqlTradeRequest r = {};
   r.action = TRADE_ACTION_DEAL;
   r.symbol = _Symbol;
   r.magic  = InpMagic;
   r.type   = (side > 0) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   r.price  = (side > 0) ? t.ask : t.bid;
   double tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick <= 0) tick = _Point;
   double dist = MathMax(InpStopATR * atr[i], (1 + SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL)) * _Point);
   r.sl     = NormalizeDouble(MathRound((r.price - side * dist) / tick) * tick, _Digits);
   r.volume = Lots(side, r.price, r.sl);
   if(r.volume <= 0.0) { statSkipped++; LogLine(Row("entry_signal", i, side, "skipped", "min_lot_above_risk")); return; }
   r.deviation    = InpDeviationPoints;
   r.type_filling = FillingFor(_Symbol);
   r.comment      = "P17 entry";
   bool ok = Send(r, "entry");
   if(ok) entryBucket = bars[i].t + H4;
   else statSkipped++;
   LogLine(Row("entry_signal", i, side, ok ? "entry_sent" : "entry_failed",
               "price=" + Num(r.price) + ";sl=" + Num(r.sl) + ";lots=" + DoubleToString(r.volume, 2)));
}

void OnNewBucket()
{
   int i = ArraySize(bars) - 1;
   int sig = Signal(i);
   LogLine(Row("bar", i, sig, "", ""));
   int side = 0;
   ulong id = OwnPosition(side);
   if(id)
   {
      if(entryBucket == 0) entryBucket = (datetime)PositionGetInteger(POSITION_TIME) - UtcOffset();
      bool after = (bars[i].t >= entryBucket);
      if(after && Valid(kij[i]) && side * (bars[i].c - kij[i]) < 0.0)
         ClosePosition(id, "kijun", i);
      else if((long)(bars[i].t - entryBucket) / H4 >= InpMaxHoldBars)
         ClosePosition(id, "max_hold", i);
      return;
   }
   entryBucket = 0;
   if(sig != 0 && Valid(atr[i])) Enter(sig, i);
}

void CheckBars()
{
   datetime h1 = iTime(_Symbol, PERIOD_H1, 0);
   if(h1 <= 0 || h1 == lastH1Time) return;
   lastH1Time = h1;
   if(!Build()) return;
   datetime last = bars[ArraySize(bars) - 1].t;
   if(last > lastBucket)
   {
      lastBucket = last;
      OnNewBucket();
   }
}

int OnInit()
{
   if(!AccountOK())
   {
      Print("Phase17Portfolio: blocked on real account. Demo or Strategy Tester only.");
      return INIT_FAILED;
   }
   lastH1Time       = 0;
   lastBucket       = 0;
   entryBucket      = 0;
   dayIndex         = -1;
   dayStartEq       = AccountInfoDouble(ACCOUNT_EQUITY);
   dayPeakEq        = dayStartEq;
   dayLocked        = false;
   statSignals      = 0;
   statSkipped      = 0;
   statLockTriggers = 0;
   statLockClosed   = 0;
   SyncDailyState();
   if(Build())
      lastBucket = bars[ArraySize(bars) - 1].t;
   if(!IsTester()) EventSetTimer(30);
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   if(!IsTester()) EventKillTimer();
}

void OnTick()
{
   CheckDailyEquityLock();
   CheckBars();
}

void OnTimer()
{
   CheckDailyEquityLock();
   CheckBars();
}

double OnTester()
{
   double net = TesterStatistics(STAT_PROFIT);
   double pf  = TesterStatistics(STAT_PROFIT_FACTOR);
   double dd  = TesterStatistics(STAT_EQUITY_DDREL_PERCENT);
   double tr  = TesterStatistics(STAT_TRADES);
   double sh  = TesterStatistics(STAT_SHARPE_RATIO);
   PrintFormat("P17_TESTER_SUMMARY symbol=%s trades=%.0f net=%.2f pf=%.3f eq_dd_pct=%.2f sharpe=%.2f signals=%d skipped=%d lock_triggers=%d lock_closed=%d",
               _Symbol, tr, net, pf, dd, sh, statSignals, statSkipped, statLockTriggers, statLockClosed);
   return net;
}
