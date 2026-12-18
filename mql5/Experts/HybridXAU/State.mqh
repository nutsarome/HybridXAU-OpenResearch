// Shared serializer for the terminal and the offline v1 contract fixture.
string Yes(bool v) { return v ? "true" : "false"; }
string Num(double v) { return DoubleToString(v,8); }
string PriceOrNull(double v) { return v==0 ? "null" : Num(v); }

string PositionRow(ulong ticket,string symbol,bool buy,double lots,double entry,
                   double sl,double tp,double pnl,bool owned)
{
   return "{\"ticket\":"+Quote((string)ticket)+",\"symbol\":"+Quote(symbol)+
          ",\"side\":"+Quote(buy ? "BUY" : "SELL")+",\"lots\":"+Num(lots)+
          ",\"entry_price\":"+Num(entry)+",\"sl\":"+PriceOrNull(sl)+
          ",\"tp\":"+PriceOrNull(tp)+",\"floating_pnl\":"+Num(pnl)+
          ",\"managed\":"+Yes(owned)+"}";
}

struct Snapshot
{
   datetime stamp;
   string symbol,currency,rows;
   bool connected,quoted;
   double balance,equity,profit,point,bid,ask;
};

string StateJson(const Snapshot &a)
{
   return "{\"timestamp_utc\":"+Quote(Iso(a.stamp))+
      ",\"account_ref\":"+Quote(InpAccountRef)+",\"account_mode\":\"DEMO\""+
      ",\"symbol\":"+Quote(a.symbol)+",\"currency\":"+Quote(a.currency)+
      ",\"connected\":"+Yes(a.connected)+
      ",\"balance\":"+Num(a.balance)+",\"equity\":"+Num(a.equity)+
      ",\"floating_pnl\":"+Num(a.profit)+
      ",\"day_peak_equity\":"+(dd<0 ? "null" : Num(mem.peak))+
      ",\"daily_dd_pct\":"+(dd<0 ? "null" : Num(dd))+
      ",\"dd_limit_pct\":"+Num(InpMaxDailyDD)+
      ",\"bid\":"+(a.quoted ? Num(a.bid) : "null")+
      ",\"ask\":"+(a.quoted ? Num(a.ask) : "null")+
      ",\"point\":"+Num(a.point)+
      ",\"spread_points\":"+(a.quoted ? Num((a.ask-a.bid)/a.point) : "null")+
      ",\"open_positions\":["+a.rows+"],\"kill_switch\":"+Yes(mem.killed)+
      ",\"reduce_only\":"+Yes(blocks!="")+",\"block_reasons\":["+blocks+"]"+
      ",\"signal_timestamp_utc\":"+signalAck+",\"control_revision\":"+controlAck+"}";
}
