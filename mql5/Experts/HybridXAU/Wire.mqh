// Strict v1 subset. Objects, strings, plain decimal numbers and null only.
// Arrays, booleans and exponent notation are never needed by incoming v1 files.
string Quote(string s)
{
   string out="\"";
   for(int i=0;i<StringLen(s);i++)
   {
      ushort c=StringGetCharacter(s,i);
      if(c=='"' || c=='\\') out+="\\";
      if(c<32) out+=StringFormat("\\u%04X",c);
      else out+=StringSubstr(s,i,1);
   }
   return out+"\"";
}

string Iso(datetime t)
{
   MqlDateTime d;
   TimeToStruct(t,d);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02dZ",d.year,d.mon,d.day,d.hour,d.min,d.sec);
}

datetime ParseTime(string s)
{
   if(StringLen(s)!=20) return 0;
   string raw=StringSubstr(s,0,10)+" "+StringSubstr(s,11,8);
   StringReplace(raw,"-",".");
   datetime t=StringToTime(raw);
   if(t<=0 || Iso(t)!=s) return 0;
   return t;
}

bool Identifier(string s,bool symbol=false)
{
   if(StringLen(s)<1 || StringLen(s)>(symbol ? 30 : 64)) return false;
   if(symbol && StringFind(s,"XAUUSD")!=0) return false;
   for(int i=0;i<StringLen(s);i++)
   {
      ushort c=StringGetCharacter(s,i);
      if((c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9') ||
         c=='_' || c=='.' || c=='-' || (symbol && c=='#')) continue;
      return false;
   }
   return true;
}

bool ReadText(string name,string &text)
{
   int h=INVALID_HANDLE;
   for(int attempt=0;attempt<3 && !IsStopped();attempt++)
   {
      h=FileOpen(name,FILE_READ|FILE_BIN|FILE_SHARE_READ);
      if(h!=INVALID_HANDLE) break;
      if(attempt<2) Sleep(5);
   }
   if(h==INVALID_HANDLE) return false;
   ulong size=FileSize(h);
   uchar bytes[];
   bool ok=(size>0 && size<=16384 && FileReadArray(h,bytes,0,(int)size)==size);
   FileClose(h);
   if(!ok) return false;
   text=CharArrayToString(bytes,0,(int)size,CP_UTF8);
   uchar encoded[];
   int n=StringToCharArray(text,encoded,0,-1,CP_UTF8)-1;
   if(n!=(int)size) return false;
   for(int i=0;i<n;i++)
      if(bytes[i]==0 || bytes[i]!=encoded[i]) return false;
   return true;
}

bool ReplaceText(string name,string text)
{
   string tmp=name+".tmp";
   uchar bytes[];
   int n=StringToCharArray(text,bytes,0,-1,CP_UTF8)-1;
   if(n<1) return false;
   int h=FileOpen(tmp,FILE_WRITE|FILE_BIN);
   if(h==INVALID_HANDLE) return false;
   bool ok=((int)FileWriteArray(h,bytes,0,n)==n);
   FileFlush(h);
   FileClose(h);
   if(!ok) return false;
   for(int attempt=0;attempt<3 && !IsStopped();attempt++)
   {
      if(FileMove(tmp,0,name,FILE_REWRITE)) return true;
      if(attempt<2) Sleep(5);
   }
   return false;
}

class WireObject
{
private:
   string src,keys[16],values[16],types[16];
   int pos,count;
   ushort Peek() { return pos<StringLen(src) ? StringGetCharacter(src,pos) : 0; }
   void Space() { while(Peek()==32 || Peek()==9 || Peek()==10 || Peek()==13) pos++; }
   bool Eat(ushort c) { Space(); if(Peek()!=c) return false; pos++; return true; }
   bool Digit() { return Peek()>='0' && Peek()<='9'; }
   bool Text(string &v)
   {
      if(!Eat('"')) return false;
      v="";
      while(Peek()!='"')
      {
         ushort c=Peek();
         if(c<32) return false;
         pos++;
         if(c=='\\')
         {
            c=Peek(); pos++;
            if(c=='u')
            {
               int cp=0;
               for(int j=0;j<4;j++)
               {
                  ushort x=Peek(); pos++;
                  cp*=16;
                  if(x>='0' && x<='9') cp+=x-'0';
                  else if(x>='A' && x<='F') cp+=10+x-'A';
                  else if(x>='a' && x<='f') cp+=10+x-'a';
                  else return false;
               }
               if(cp==0 || (cp>=0xD800 && cp<=0xDFFF)) return false;
               c=(ushort)cp;
            }
            else if(c=='n') c=10;
            else if(c=='t') c=9;
            else if(c=='r') c=13;
            else if(c=='b') c=8;
            else if(c=='f') c=12;
            else if(c!='\\' && c!='"' && c!='/') return false;
         }
         v+=ShortToString(c);
         if(StringLen(v)>512) return false;
      }
      pos++;
      return true;
   }
   bool Decimal(string &v)
   {
      int start=pos;
      if(!Digit()) return false;
      if(Peek()=='0') pos++;
      else while(Digit()) pos++;
      if(Peek()=='.')
      {
         pos++;
         if(!Digit()) return false;
         while(Digit()) pos++;
      }
      v=StringSubstr(src,start,pos-start);
      return StringLen(v)<=16;
   }
   int Find(string key)
   {
      for(int i=0;i<count;i++) if(keys[i]==key) return i;
      return -1;
   }
   bool Object(string prefix)
   {
      if(!Eat('{')) return false;
      do
      {
         string name;
         if(!Text(name) || StringFind(name,".")>=0 || !Eat(':') || count>=16) return false;
         string key=prefix+name;
         if(Find(key)>=0) return false;
         int i=count++;
         keys[i]=key;
         Space();
         if(Peek()=='{')
         {
            if(prefix!="" || (name!="agent_layer" && name!="ml_layer")) return false;
            types[i]="object";
            if(!Object(key+".")) return false;
         }
         else if(Peek()=='"')
         {
            types[i]="text";
            if(!Text(values[i])) return false;
         }
         else if(StringSubstr(src,pos,4)=="null")
         {
            types[i]="null"; pos+=4;
         }
         else
         {
            types[i]="number";
            if(!Decimal(values[i])) return false;
         }
      } while(Eat(','));
      return Eat('}');
   }
public:
   bool Parse(string raw,int fields)
   {
      src=raw; pos=0; count=0;
      if(!Object("")) return false;
      Space();
      return pos==StringLen(src) && count==fields;
   }
   string Get(string key,string kind="text")
   {
      int i=Find(key);
      if(i<0 || types[i]!=kind) return "";
      return kind=="null" ? "null" : values[i];
   }
   long PositiveInt(string key)
   {
      string v=Get(key,"number");
      if(v=="" || StringFind(v,".")>=0 || StringLen(v)>15) return 0;
      return StringToInteger(v);
   }
   bool Reason(string key)
   {
      string v=Get(key);
      StringTrimLeft(v); StringTrimRight(v);
      return StringLen(v)>0;
   }
};

struct Signal
{
   datetime stamp,until;
   int ttl;
   string regime,mode;
   double confidence,multiplier;
};

bool DecodeSignal(string raw,string symbol,Signal &s)
{
   WireObject o;
   if(!o.Parse(raw,12) || o.Get("symbol")!=symbol || !o.Reason("agent_layer.reason")) return false;
   s.stamp=ParseTime(o.Get("timestamp_utc"));
   long ttl=o.PositiveInt("ttl_seconds");
   if(!s.stamp || ttl<1 || ttl>300) return false;
   s.ttl=(int)ttl;
   s.regime=o.Get("ml_layer.regime");
   string bias=o.Get("ml_layer.direction_bias");
   if(!((s.regime=="TREND_UP" && bias=="BULLISH") ||
        (s.regime=="TREND_DOWN" && bias=="BEARISH") ||
        ((s.regime=="SIDEWAY" || s.regime=="HIGH_VOL_NOISE") && bias=="NEUTRAL"))) return false;
   string confidence=o.Get("ml_layer.confidence","number");
   string mult=o.Get("agent_layer.lot_multiplier","number");
   if(confidence=="" || mult=="") return false;
   s.confidence=StringToDouble(confidence);
   if(s.confidence<0 || s.confidence>1) return false;
   s.multiplier=StringToDouble(mult);
   s.mode=o.Get("agent_layer.risk_mode");
   s.until=ParseTime(o.Get("agent_layer.veto_until_utc"));
   if(s.mode=="VETO") return s.multiplier==0 && s.until>s.stamp;
   return o.Get("agent_layer.veto_until_utc","null")=="null" &&
          ((s.mode=="ALLOW" && s.multiplier==1) || (s.mode=="REDUCE" && s.multiplier==0.5));
}

struct Control
{
   datetime stamp;
   long revision;
   string action;
};

bool DecodeControl(string raw,string symbol,string account,Control &c)
{
   WireObject o;
   if(!o.Parse(raw,7) || o.Get("symbol")!=symbol || o.Get("account_ref")!=account ||
      !o.Reason("reason") || !Identifier(o.Get("request_id"))) return false;
   c.stamp=ParseTime(o.Get("timestamp_utc"));
   c.revision=o.PositiveInt("revision");
   c.action=o.Get("action");
   return c.stamp>0 && c.revision>0 && (c.action=="VETO" || c.action=="RESUME");
}
