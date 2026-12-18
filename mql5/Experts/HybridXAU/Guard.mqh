// One locked terminal directory per demo account and symbol. The checksum
// detects accidental corruption. Only trusted local processes may write here.
#ifndef HYBRID_TEST
const string GUARD_PATH="HybridXAU.guard";
#endif
uint Fingerprint(string text)
{
   uint h=2166136261;
   for(int i=0;i<StringLen(text);i++) h=(h^StringGetCharacter(text,i))*16777619;
   return h;
}

struct Memory
{
   long day,revision;
   double peak;
   bool killed,manual;
   datetime lastSignal,controlTime,vetoUntil,lastBar;
   uint signalHash,controlHash;
};
Memory mem;
string identity,saved;
bool diskFault=false;
string blocks,signalAck,controlAck;
Signal active;
double dd=-1;

string Pack()
{
   string body=identity+"|"+(string)mem.day+"|"+DoubleToString(mem.peak,8)+"|"+
      (string)(int)mem.killed+"|"+(string)mem.revision+"|"+(string)(int)mem.manual+"|"+
      (string)(long)mem.controlTime+"|"+(string)mem.controlHash+"|"+(string)(long)mem.lastSignal+"|"+
      (string)mem.signalHash+"|"+(string)(long)mem.vetoUntil+"|"+(string)(long)mem.lastBar;
   return body+"|"+(string)Fingerprint(body);
}

bool Store()
{
   if(diskFault) return false;
   string next=Pack();
   if(saved==next && FileIsExist(GUARD_PATH)) return true;
   if(!ReplaceText(GUARD_PATH,next))
   {
      diskFault=true;
      Print("Guard write failed. New entries disabled until recovery.");
      return false;
   }
   saved=next;
   return true;
}

bool Restore()
{
   ZeroMemory(mem);
   saved="";
   if(!FileIsExist(GUARD_PATH))
   {
      // Never seed a missing intraday peak while armed.
      if(InpEnableDemoOrders) return false;
      mem.manual=true;
      return Store();
   }
   string v[];
   if(!ReadText(GUARD_PATH,saved) || StringSplit(saved,'|',v)!=13 || v[0]!=identity) return false;
   mem.day=StringToInteger(v[1]);
   mem.peak=StringToDouble(v[2]);
   mem.killed=StringToInteger(v[3])==1;
   mem.revision=StringToInteger(v[4]);
   mem.manual=StringToInteger(v[5])==1;
   mem.controlTime=(datetime)StringToInteger(v[6]);
   mem.controlHash=(uint)StringToInteger(v[7]);
   mem.lastSignal=(datetime)StringToInteger(v[8]);
   mem.signalHash=(uint)StringToInteger(v[9]);
   mem.vetoUntil=(datetime)StringToInteger(v[10]);
   mem.lastBar=(datetime)StringToInteger(v[11]);
   return saved==Pack() && mem.peak>=0 && mem.day>=0 && mem.revision>=0;
}

void Block(string reason)
{
   if(blocks!="") blocks+=",";
   blocks+=Quote(reason);
}

void ApplyControl(datetime now,string raw,string symbol)
{
   Control c;
   controlAck="null";
   if(!DecodeControl(raw,symbol,InpAccountRef,c))
      Block("CONTROL_INVALID");
   else if(c.stamp>now || c.stamp<mem.controlTime || c.revision<mem.revision ||
           (c.revision==mem.revision && Fingerprint(raw)!=mem.controlHash) ||
           (mem.revision==0 && c.action!="VETO"))
      Block("CONTROL_REPLAY_OR_UNBOUND");
   else
   {
      mem.revision=c.revision;
      mem.controlHash=Fingerprint(raw);
      mem.controlTime=c.stamp;
      mem.manual=c.action=="VETO";
      controlAck=(string)c.revision;
   }
   if(mem.manual) Block("MANUAL_VETO");
}

void ApplySignal(datetime now,string raw,string symbol)
{
   Signal s;
   signalAck="null";
   if(!DecodeSignal(raw,symbol,s))
   {
      Block("SIGNAL_INVALID");
      return;
   }
   if(s.stamp>now || s.stamp<mem.lastSignal ||
      (s.stamp==mem.lastSignal && mem.signalHash!=Fingerprint(raw)))
   {
      Block("SIGNAL_REPLAY_OR_FUTURE");
      return;
   }
   mem.signalHash=Fingerprint(raw);
   mem.lastSignal=s.stamp;
   if(s.mode=="VETO" && s.until>mem.vetoUntil) mem.vetoUntil=s.until;
   if(now-s.stamp>=s.ttl)
   {
      Block("SIGNAL_STALE");
      return;
   }
   active=s;
   signalAck=Quote(Iso(s.stamp));
   if(s.mode=="VETO" || now<mem.vetoUntil || s.stamp<mem.vetoUntil) Block("AGENT_VETO");
   if(s.regime=="HIGH_VOL_NOISE") Block("HIGH_VOL_NOISE");
   if(s.confidence<InpMinConfidence) Block("LOW_CONFIDENCE");
}

void TrackPeak(datetime now,double equity)
{
   long today=(long)now/86400;
   dd=-1;
   if(today<mem.day || !MathIsValidNumber(equity)) return;
   if(today>mem.day)
   {
      if(equity<=0) return;
      mem.day=today;
      mem.peak=equity;
      mem.killed=false;
   }
   if(equity>mem.peak) mem.peak=equity;
   if(mem.peak<=0) return;
   dd=MathMax(0,100*(mem.peak-equity)/mem.peak);
   if(dd>=InpMaxDailyDD) mem.killed=true;
}

// Deal timestamps use broker time. Anchor the UTC day to the current server clock.
// Skip deposit day rather than attributing external cash flows to strategy returns.
bool CleanHistory(datetime now)
{
   datetime server=TimeTradeServer();
   if(server<=0 || !HistorySelect(server-(long)now%86400-2,server+2)) return false;
   for(int i=HistoryDealsTotal()-1;i>=0;i--)
   {
      ulong ticket=HistoryDealGetTicket(i);
      long kind;
      if(ticket==0 || !HistoryDealGetInteger(ticket,DEAL_TYPE,kind)) return false;
      if(kind==DEAL_TYPE_BALANCE || kind==DEAL_TYPE_CREDIT || kind==DEAL_TYPE_CORRECTION ||
         kind==DEAL_TYPE_BONUS) return false;
   }
   return true;
}
