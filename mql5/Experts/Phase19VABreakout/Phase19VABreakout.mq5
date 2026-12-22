// Phase 19 Prior-Day Volume Profile VA Breakout + H1 Order Flow (Delta/CVD) EA
// Strictly causal: Prior-Day 70% Value Area (POC/VAH/VAL) computed ONLY from yesterday's closed UTC H1 bars.
// Includes Phase 17 Daily Equity Lock Guard. Strictly blocks real accounts.
// On live Demo charts defaults to log-only (InpEnableDemoOrders=false).
#property strict
#property version   "1.00"
#property description "Phase 19 Prior-Day VA Breakout + H1 Delta/CVD EA (Tester & Demo only)."

input bool   InpEnableDemoOrders    = false; // Live Demo chart: false = log only; ignored in Strategy Tester
input double InpRiskPct             = 0.25;  // % of equity risked to initial 2-ATR stop (H1 ~210 trades/yr)
input double InpLotCap              = 0.50;  // Maximum lot size per trade
input bool   InpUseOrderFlowFilter  = true;  // Require H1 delta_ratio & 6h CVD confirmation
input double InpDeltaThresh         = 0.05;  // Minimum H1 bar delta ratio (0.05 = Phase 19 locked)
input double InpStopATR             = 2.0;   // Initial hard stop distance in H1 ATR(14)
input int    InpMaxHoldBars         = 72;    // Max hold duration in H1 bars (72h = 3 days)
input bool   InpEnableDailyLock     = true;  // Phase 17 Daily Equity Lock (intraday flatten + day lockout)
input double InpDailyLockPct        = 3.5;   // Daily equity drop (%) from 00:00 UTC start-of-day equity
input double InpMaxSpreadPoints     = 40.0;  // Max spread in points (<=0 uses InpMaxSpreadBps)
input double InpMaxSpreadBps        = 15.0;  // Max spread in basis points (used when InpMaxSpreadPoints<=0)
input int    InpTesterUtcOffsetHrs  = 2;     // Broker UTC offset (hours) used only in Strategy Tester
input long   InpMagic               = 19001; // Distinct Magic Number (isolated from Phase17 17001)
input int    InpDeviationPoints     = 30;
input bool   InpWriteLog            = false; // Write signal/trade CSV to MQL5/Files/

#define VA_BINS 40
const double VA_PCT = 0.70;

datetime lastH1Time       = 0;
datetime entryBarUtc      = 0;
long     dayIndex         = -1;
double   dayStartEq       = 0.0;
bool     dayLocked        = false;
int      statSignals      = 0;
int      statSkipped      = 0;
int      statLockTriggers = 0;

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

void LogLine(const string line)
{
   if(!InpWriteLog) return;
   string fn = "Phase19VABreakout_" + _Symbol + "_log.csv";
   int f = FileOpen(fn, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(f == INVALID_HANDLE) return;
   if(FileSize(f) == 0)
      FileWriteString(f, "kind,time_utc,close,poc,vah,val,atr,delta_ratio,cvd6,action,detail\n");
   FileSeek(f, 0, SEEK_END);
   FileWriteString(f, line + "\n");
   FileClose(f);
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
      PrintFormat("Phase19 %s failed retcode=%u error=%d", what, res.retcode, GetLastError());
   return ok;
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

bool CloseTicket(const ulong id, const string reason)
{
   if(!PositionSelectByTicket(id)) return false;
   int side = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t)) return false;
   MqlTradeRequest r = {};
   r.action       = TRADE_ACTION_DEAL;
   r.position     = id;
   r.symbol       = _Symbol;
   r.magic        = InpMagic;
   r.volume       = PositionGetDouble(POSITION_VOLUME);
   r.type         = (side > 0) ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
   r.price        = (side > 0) ? t.bid : t.ask;
   r.deviation    = InpDeviationPoints;
   r.type_filling = FillingFor(_Symbol);
   r.comment      = "P19 " + reason;
   return Send(r, "close_" + reason);
}

void CheckDailyEquityLock()
{
   long d = (long)NowUtc() / 86400;
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   if(d != dayIndex)
   {
      dayIndex   = d;
      dayStartEq = eq;
      dayLocked  = false;
   }
   if(!InpEnableDailyLock || InpDailyLockPct <= 0.0 || dayLocked || dayStartEq <= 0.0) return;
   double ddPct = 100.0 * (dayStartEq - eq) / dayStartEq;
   if(ddPct >= InpDailyLockPct)
   {
      dayLocked = true;
      statLockTriggers++;
      if(OrdersAllowed())
      {
         int side = 0;
         ulong id = OwnPosition(side);
         if(id) CloseTicket(id, "daily_lock");
      }
      entryBarUtc = 0;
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

double BarVol(const MqlRates &bar)
{
   if(bar.real_volume > 0) return (double)bar.real_volume;
   if(bar.tick_volume > 0) return (double)bar.tick_volume;
   return MathMax(bar.high - bar.low, 1e-6);
}

// Compute strictly causal Prior-Day 70% Value Area from ONLY completed UTC days < decisionDay
bool ComputePriorDayVA(const MqlRates &r[], const int n, const int off,
                       double &poc, double &vah, double &val)
{
   datetime lastCloseUtc = (r[n - 1].time - off) + 3600;
   long decisionDay = (long)lastCloseUtc / 86400;

   // Find most recent completed UTC day < decisionDay with >= 4 bars
   long targetDay = -1;
   for(int i = n - 1; i >= 0; i--)
   {
      long d = (long)(r[i].time - off) / 86400;
      if(d < decisionDay)
      {
         int cnt = 0;
         for(int k = i; k >= 0; k--)
         {
            long dk = (long)(r[k].time - off) / 86400;
            if(dk == d) cnt++;
            else if(dk < d) break;
         }
         if(cnt >= 4) { targetDay = d; break; }
      }
   }
   if(targetDay < 0) return false;

   double lo = 1e18, hi = -1e18;
   for(int i = 0; i < n; i++)
   {
      if((long)(r[i].time - off) / 86400 != targetDay) continue;
      if(r[i].low  < lo) lo = r[i].low;
      if(r[i].high > hi) hi = r[i].high;
   }
   if(hi <= lo || lo > 1e17) return false;

   double hist[VA_BINS];
   ArrayInitialize(hist, 0.0);
   double span = hi - lo;
   double step = span / VA_BINS;
   double totVol = 0.0;

   for(int i = 0; i < n; i++)
   {
      if((long)(r[i].time - off) / 86400 != targetDay) continue;
      double tp = (r[i].high + r[i].low + r[i].close) / 3.0;
      int b = (int)MathFloor((tp - lo) / step);
      if(b < 0) b = 0;
      if(b >= VA_BINS) b = VA_BINS - 1;
      double v = BarVol(r[i]);
      hist[b] += v;
      totVol += v;
   }
   if(totVol <= 0.0) return false;

   int pocIdx = 0;
   for(int b = 1; b < VA_BINS; b++)
      if(hist[b] > hist[pocIdx]) pocIdx = b;

   int left = pocIdx, right = pocIdx;
   double acc = hist[pocIdx];
   while(acc < VA_PCT * totVol && (left > 0 || right < VA_BINS - 1))
   {
      double lv = (left > 0) ? hist[left - 1] : -1.0;
      double rv = (right < VA_BINS - 1) ? hist[right + 1] : -1.0;
      if(rv >= lv && right < VA_BINS - 1) { right++; acc += hist[right]; }
      else if(left > 0) { left--; acc += hist[left]; }
      else break;
   }

   poc = lo + (pocIdx + 0.5) * step;
   val = lo + left * step;
   vah = lo + (right + 1) * step;
   return true;
}

void OnNewH1Bar()
{
   MqlRates r[];
   int n = CopyRates(_Symbol, PERIOD_H1, 1, 160, r);
   if(n < 60) return;

   int off = UtcOffset();
   double poc = 0, vah = 0, val = 0;
   if(!ComputePriorDayVA(r, n, off, poc, vah, val)) return;

   // Wilder ATR(14) on closed H1 bars
   double w = 0.0;
   for(int i = 0; i < n; i++)
   {
      double tr = r[i].high - r[i].low;
      if(i > 0)
         tr = MathMax(tr, MathMax(MathAbs(r[i].high - r[i - 1].close), MathAbs(r[i].low - r[i - 1].close)));
      w = (i == 0) ? tr : w + (tr - w) / 14.0;
   }
   double atr = w;
   if(atr <= 0.0) return;

   // Causal H1 delta_ratio and 6h CVD ratio
   double sumDelta = 0.0, sumVol = 0.0;
   double lastDR = 0.0;
   for(int i = n - 6; i < n; i++)
   {
      double rng = MathMax(r[i].high - r[i].low, 1e-9);
      double dr = ((r[i].close - r[i].low) / rng) * 2.0 - 1.0;
      if(dr > 1.0) dr = 1.0;
      if(dr < -1.0) dr = -1.0;
      double v = BarVol(r[i]);
      sumDelta += dr * v;
      sumVol += v;
      if(i == n - 1) lastDR = dr;
   }
   double cvd6 = (sumVol > 0.0) ? (sumDelta / sumVol) : 0.0;

   double cNow  = r[n - 1].close;
   double cPrev = r[n - 2].close;
   datetime barUtc = r[n - 1].time - off;

   // 1) Manage existing position
   int side = 0;
   ulong id = OwnPosition(side);
   if(id)
   {
      if(entryBarUtc == 0) entryBarUtc = (datetime)PositionGetInteger(POSITION_TIME) - off;
      long heldBars = (long)(barUtc - entryBarUtc) / 3600 + 1;
      if(side * (cNow - poc) < 0.0)
      {
         if(OrdersAllowed()) CloseTicket(id, "poc_exit");
         entryBarUtc = 0;
      }
      else if(heldBars >= InpMaxHoldBars)
      {
         if(OrdersAllowed()) CloseTicket(id, "max_hold");
         entryBarUtc = 0;
      }
      return;
   }
   entryBarUtc = 0;

   // 2) Check frozen Phase 19 entry signal
   int sig = 0;
   if(cNow > vah && cPrev <= vah)
   {
      if(!InpUseOrderFlowFilter || (lastDR > InpDeltaThresh && cvd6 > 0.0))
         sig = 1;
   }
   else if(cNow < val && cPrev >= val)
   {
      if(!InpUseOrderFlowFilter || (lastDR < -InpDeltaThresh && cvd6 < 0.0))
         sig = -1;
   }
   if(sig == 0) return;

   statSignals++;
   MqlTick t = {};
   if(!OrdersAllowed() || dayLocked || !SymbolInfoTick(_Symbol, t) || !SpreadOK(t))
   {
      statSkipped++;
      return;
   }

   MqlTradeRequest req = {};
   req.action = TRADE_ACTION_DEAL;
   req.symbol = _Symbol;
   req.magic  = InpMagic;
   req.type   = (sig > 0) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   req.price  = (sig > 0) ? t.ask : t.bid;
   double tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick <= 0) tick = _Point;
   double dist = MathMax(InpStopATR * atr, (1 + SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL)) * _Point);
   req.sl     = NormalizeDouble(MathRound((req.price - sig * dist) / tick) * tick, _Digits);
   req.volume = Lots(sig, req.price, req.sl);
   if(req.volume <= 0.0) { statSkipped++; return; }
   req.deviation    = InpDeviationPoints;
   req.type_filling = FillingFor(_Symbol);
   req.comment      = "P19 va_of";
   if(Send(req, "entry"))
      entryBarUtc = barUtc + 3600;
   else
      statSkipped++;
}

int OnInit()
{
   if(!AccountOK())
   {
      Print("Phase19VABreakout: blocked on real account. Demo or Strategy Tester only.");
      return INIT_FAILED;
   }
   lastH1Time       = 0;
   entryBarUtc      = 0;
   dayIndex         = -1;
   dayStartEq       = AccountInfoDouble(ACCOUNT_EQUITY);
   dayLocked        = false;
   statSignals      = 0;
   statSkipped      = 0;
   statLockTriggers = 0;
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
   datetime h1 = iTime(_Symbol, PERIOD_H1, 0);
   if(h1 > 0 && h1 != lastH1Time)
   {
      lastH1Time = h1;
      OnNewH1Bar();
   }
}

void OnTimer()
{
   CheckDailyEquityLock();
   datetime h1 = iTime(_Symbol, PERIOD_H1, 0);
   if(h1 > 0 && h1 != lastH1Time)
   {
      lastH1Time = h1;
      OnNewH1Bar();
   }
}

double OnTester()
{
   double net = TesterStatistics(STAT_PROFIT);
   double pf  = TesterStatistics(STAT_PROFIT_FACTOR);
   double dd  = TesterStatistics(STAT_EQUITY_DDREL_PERCENT);
   double tr  = TesterStatistics(STAT_TRADES);
   double sh  = TesterStatistics(STAT_SHARPE_RATIO);
   PrintFormat("P19_TESTER_SUMMARY symbol=%s trades=%.0f net=%.2f pf=%.3f eq_dd_pct=%.2f sharpe=%.2f signals=%d skipped=%d locks=%d",
               _Symbol, tr, net, pf, dd, sh, statSignals, statSkipped, statLockTriggers);
   return net;
}
