#include "Strategy.mqh"
double Atr()
{
   double buf[1];
   if(CopyBuffer(atrHandle,0,1,1,buf)!=1 || buf[0]==EMPTY_VALUE ||
      !MathIsValidNumber(buf[0]) || buf[0]<=0) return 0;
   return buf[0];
}

bool OwnPosition()
{
   return PositionGetString(POSITION_SYMBOL)==_Symbol &&
          PositionGetInteger(POSITION_MAGIC)==InpMagic;
}

bool Flat()
{
   if(PositionSelect(_Symbol)) return false;
   for(int i=OrdersTotal()-1;i>=0;i--)
      if(!OrderGetTicket(i) || OrderGetString(ORDER_SYMBOL)==_Symbol) return false;
   return true;
}

double GridPrice(double price,int direction)
{
   double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   if(tick<=0 || price<=0) return 0;
   return NormalizeDouble((direction>0 ? MathCeil(price/tick) : MathFloor(price/tick))*tick,_Digits);
}

double Lots(ENUM_ORDER_TYPE side,double entry,double sl,double multiplier)
{
   double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   double lo=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double hi=MathMin(InpLotCap,SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX));
   double loss;
   if(step<=0 || lo<=0 || hi<lo || multiplier<=0 || multiplier>1 ||
      !OrderCalcProfit(side,_Symbol,lo,entry,sl,loss) || loss>=0) return 0;
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double left=equity-mem.peak*(1-InpMaxDailyDD/100);
   double budget=MathMin(equity*InpRiskPct/100,left);
   return FloorLots(lo,hi,step,budget,-loss,multiplier);
}

bool Submit(MqlTradeRequest &r)
{
   if(!CanSend()) return false;
   MqlTradeResult result={};
   ResetLastError();
   bool sent=OrderSend(r,result);
   if(!sent || (result.retcode!=TRADE_RETCODE_DONE && result.retcode!=TRADE_RETCODE_DONE_PARTIAL &&
                result.retcode!=TRADE_RETCODE_PLACED))
   {
      PrintFormat("Trade request failed action=%d code=%u error=%d",r.action,result.retcode,GetLastError());
      return false;
   }
   PrintFormat("Demo request action=%d response=%u order=%I64u deal=%I64u",
               r.action,result.retcode,result.order,result.deal);
   return true;
}

void CancelPending()
{
   if(!CanSend()) return;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      ulong id=OrderGetTicket(i);
      if(!id || OrderGetString(ORDER_SYMBOL)!=_Symbol || OrderGetInteger(ORDER_MAGIC)!=InpMagic) continue;
      long kind=OrderGetInteger(ORDER_TYPE);
      if(kind<ORDER_TYPE_BUY_LIMIT || kind>ORDER_TYPE_SELL_STOP_LIMIT) continue;
      MqlTradeRequest r={};
      r.action=TRADE_ACTION_REMOVE;
      r.order=id;
      r.symbol=_Symbol;
      r.magic=InpMagic;
      Submit(r);
   }
}

// Protective changes remain available in Reduce-Only. Never loosen an existing stop.
void Protect()
{
   if(!CanSend()) return;
   double atr=Atr();
   MqlTick t;
   if(atr<=0 || !QuoteReady(t)) return;
   double buffer=(1+MathMax(SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL),
                            SymbolInfoInteger(_Symbol,SYMBOL_TRADE_FREEZE_LEVEL)))*_Point;
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong id=PositionGetTicket(i);
      if(!id || !OwnPosition()) continue;
      int dir=PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY ? 1 : -1;
      double market=dir>0 ? t.bid : t.ask;
      double old=PositionGetDouble(POSITION_SL);
      double entry=PositionGetDouble(POSITION_PRICE_OPEN);
      if(old>0 && dir*(market-entry)<atr) continue;
      double next=GridPrice(market-dir*MathMax(buffer,InpStopATR*atr),-dir);
      if(next<=0 || (old>0 && dir*(next-old)<MathMax(_Point,0.1*atr))) continue;
      MqlTradeRequest r={};
      r.action=TRADE_ACTION_SLTP;
      r.symbol=_Symbol;
      r.position=id;
      r.magic=InpMagic;
      r.sl=next;
      r.tp=PositionGetDouble(POSITION_TP);
      Submit(r);
   }
}

void TryEntry(datetime bar)
{
   if(!CanSend() || !Flat()) return;
   MqlRates bars[];
   ArraySetAsSeries(bars,true);
   if(CopyRates(_Symbol,PERIOD_M15,0,22,bars)!=22 || bars[0].time!=bar ||
      bars[0].time-bars[1].time!=PeriodSeconds(PERIOD_M15)) return;
   double atr=Atr();
   if(atr<=0 || !RefreshGates()) return;
   int dir=Direction(active.regime,bars);
   if(dir==0) return;
   datetime decision=active.stamp;
   uint digest=mem.signalHash;
   MqlTick t;
   if(!QuoteReady(t) || !SpreadOK(t)) return;
   MqlTradeRequest r={};
   r.action=TRADE_ACTION_DEAL;
   r.type=dir>0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   r.price=dir>0 ? t.ask : t.bid;
   r.symbol=_Symbol;
   r.magic=InpMagic;
   r.deviation=InpDeviationPoints;
   r.comment="HybridXAU Demo";
   double minDist=(1+SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL))*_Point+t.ask-t.bid;
   double dist=MathMax(minDist,atr*InpStopATR);
   r.sl=GridPrice(r.price-dir*dist,-dir);
   r.tp=GridPrice(r.price+dir*dist*(active.regime=="SIDEWAY" ? 1.0 : 2.0),dir);
   if(r.sl<=0 || r.tp<=0 || dir*(r.price-r.sl)<=0 || dir*(r.tp-r.price)<=0) return;
   r.volume=Lots(r.type,r.price,r.sl,active.multiplier);
   if(r.volume<=0) { Print("Skip: risk budget below broker lot minimum"); return; }
   long filling=SymbolInfoInteger(_Symbol,SYMBOL_FILLING_MODE);
   if((filling & SYMBOL_FILLING_FOK)!=0) r.type_filling=ORDER_FILLING_FOK;
   else if((filling & SYMBOL_FILLING_IOC)!=0) r.type_filling=ORDER_FILLING_IOC;
   else if(SymbolInfoInteger(_Symbol,SYMBOL_TRADE_EXEMODE)!=SYMBOL_TRADE_EXECUTION_MARKET)
      r.type_filling=ORDER_FILLING_RETURN;
   else return;
   MqlTradeCheckResult check={};
   if(!OrderCheck(r,check))
   {
      PrintFormat("Demo check refused code=%u error=%d",check.retcode,GetLastError());
      return;
   }
   // Commit a single attempt per bar, even on ambiguous broker responses.
   if(!RefreshGates() || active.stamp!=decision || mem.signalHash!=digest || !Flat() ||
      !QuoteReady(t) || !SpreadOK(t) || (dir>0 ? t.ask : t.bid)!=r.price ||
      Lots(r.type,r.price,r.sl,active.multiplier)<r.volume || bar<=mem.lastBar) return;
   mem.lastBar=bar;
   if(Store() && TimeGMT()<decision+active.ttl) Submit(r);
}
