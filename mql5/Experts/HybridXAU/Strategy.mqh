// M15. Use bar 1 for the trigger and bars 2..21 for the reference range.
int Direction(string regime,const MqlRates &bars[])
{
   double high=bars[2].high,low=bars[2].low,mean=0,variance=0;
   for(int i=2;i<=21;i++)
   {
      high=MathMax(high,bars[i].high);
      low=MathMin(low,bars[i].low);
      mean+=bars[i].close/20;
   }
   double close=bars[1].close;
   if(regime=="TREND_UP") return close>high ? 1 : 0;
   if(regime=="TREND_DOWN") return close<low ? -1 : 0;
   if(regime!="SIDEWAY") return 0;
   for(int i=2;i<=21;i++) variance+=MathPow(bars[i].close-mean,2)/20;
   if(variance<=0) return 0;
   double z=(close-mean)/MathSqrt(variance);
   return z<=-2 ? 1 : (z>=2 ? -1 : 0);
}

double FloorLots(double lo,double hi,double step,double budget,double lossAtMinimum,double multiplier)
{
   if(step<=0 || lo<=0 || hi<lo || budget<=0 || lossAtMinimum<=0 ||
      multiplier<=0 || multiplier>1) return 0;
   double raw=MathMin(hi,budget*lo/lossAtMinimum)*multiplier;
   double size=NormalizeDouble(MathFloor(raw/step+1e-10)*step,8);
   if(size<lo || size>hi || size>raw+1e-10) return 0;
   return size;
}

