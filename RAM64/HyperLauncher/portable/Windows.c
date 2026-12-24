// SPDX-License-Identifier: MPL-2.0
// Start the adjacent desktop JAR without requesting a console window.
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE instance,HINSTANCE prev,PWSTR args,int show) {
    wchar_t path[32768], command[32768], java[32768];
    DWORD n=GetModuleFileNameW(NULL,path,32768);
    if (!n || n>=32768 || !wcsrchr(path,L'\\')) return 1;
    *wcsrchr(path,L'\\')=0;
    n=GetEnvironmentVariableW(L"JAVA_HOME",java,32768);
    if (n && n<32740) wcscat(java,L"\\bin\\javaw.exe");
    else {
        DWORD size=GetEnvironmentVariableW(L"PATH",command,32768);
        if (!size || size>=32768) goto missing;
        n=SearchPathW(command,L"javaw.exe",NULL,32768,java,NULL);
        if (!n || n>=32768) goto missing;
    }
    if (swprintf(command,32768,L"\"%ls\" -jar \"%ls\\HyperRAM.jar\"",java,path)<0) return 1;
    STARTUPINFOW info={0};
    info.cb=sizeof(info);
    PROCESS_INFORMATION proc;
    if (CreateProcessW(java,command,NULL,NULL,FALSE,0,NULL,path,&info,&proc)) {
        CloseHandle(proc.hThread);
        CloseHandle(proc.hProcess);
        return 0;
    }
missing:
    MessageBoxW(NULL,L"Install Java 11 or newer and set JAVA_HOME or add Java to PATH.",L"HyperRAM",MB_ICONERROR);
    return 1;
}
