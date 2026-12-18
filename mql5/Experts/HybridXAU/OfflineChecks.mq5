// Strategy Tester wrapper for the non-trading test script. Model = Math calculations.
#define HYBRID_MATH_TEST
#include "HybridSelfTest.mq5"

int OnInit()
{
   if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;
   RunTests();
   return failed==0 && passed>0 ? INIT_SUCCEEDED : INIT_FAILED;
}

void OnTick() {}
double OnTester() { return failed==0 ? passed : -failed; }
