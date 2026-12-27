// Windows GUI shim. Open the private Python runtime beside this launcher.
typedef unsigned short W;
__declspec(dllimport) unsigned long __stdcall GetModuleFileNameW(void*,W*,unsigned long);
__declspec(dllimport) void __stdcall ExitProcess(unsigned);
__declspec(dllimport) long long __stdcall ShellExecuteW(void*,const W*,const W*,const W*,const W*,int);
__declspec(dllimport) int __stdcall MessageBoxW(void*,const W*,const W*,unsigned);
static W path[32768], cwd[32768];
void start(void){
 unsigned n=GetModuleFileNameW(0,path,32768);
 if(!n || n>=32720) ExitProcess(1);
 while(n && path[n-1]!=92)n--;
 const W suffix[]=L"runtime\\pythonw.exe";
 for(unsigned i=0;i<sizeof(suffix)/sizeof(W);i++)path[n+i]=suffix[i];
 for(unsigned i=0;i<n+7;i++)cwd[i]=path[i];
 if(ShellExecuteW(0,L"open",path,L"-EsB launch.py",cwd,1)<=32){
    MessageBoxW(0,L"Cannot start runtime. Extract the complete ZIP first.",L"Peerweft",16);
    ExitProcess(1);
 }
 ExitProcess(0);
}
