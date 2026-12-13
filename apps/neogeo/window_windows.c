#include <windows.h>
#include <shellapi.h>
#include "_cgo_export.h"
static BITMAPINFO bi;
static unsigned char *pixels;
static LRESULT CALLBACK handle(HWND h,UINT m,WPARAM w,LPARAM l){
    switch(m){
    case WM_GETMINMAXINFO:((MINMAXINFO*)l)->ptMinTrackSize=(POINT){800,550};return 0;
    case WM_SIZE:{
        int x=LOWORD(l),y=HIWORD(l);if(!x||!y||x>8192||y>8192)return 0;
        free(pixels);pixels=calloc((size_t)x*y,4);
        bi.bmiHeader=(BITMAPINFOHEADER){sizeof(BITMAPINFOHEADER),x,-y,1,32,BI_RGB};return 0;
    }
    case WM_LBUTTONDOWN:neoPointer(LOWORD(l),HIWORD(l));return 0;
    case WM_KEYDOWN:{
        int k=w==VK_ESCAPE?1:w==VK_LEFT?2:w==VK_RIGHT?3:w==VK_UP?4:w==VK_DOWN?5:w==VK_RETURN||w==VK_SPACE?6:w==VK_TAB?7:0;
        if(k)neoKey(k);return 0;
    }
    case WM_TIMER:{
        if(pixels&&neoDraw(bi.bmiHeader.biWidth,-bi.bmiHeader.biHeight,pixels))InvalidateRect(h,NULL,FALSE);
        char *a=neoAction();
        if(a){
            if(!strcmp(a,"close"))DestroyWindow(h);
            else{
                wchar_t target[32768];
                if(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,a,-1,target,32768)&&
                  (INT_PTR)ShellExecuteW(h,L"open",target,NULL,NULL,SW_SHOWNORMAL)<=32)
                  MessageBoxW(h,L"Could not open this installer or link.",L"NeoGeo",MB_ICONERROR);
            }
            free(a);
        }
        return 0;
    }
    case WM_PAINT:{
        PAINTSTRUCT p;HDC dc=BeginPaint(h,&p);
        int x=bi.bmiHeader.biWidth,y=-bi.bmiHeader.biHeight;
        if(pixels)SetDIBitsToDevice(dc,0,0,x,y,0,0,0,y,pixels,&bi,DIB_RGB_COLORS);
        EndPaint(h,&p);return 0;
    }
    case WM_DESTROY:PostQuitMessage(0);return 0;
    }
    return DefWindowProcW(h,m,w,l);
}
void neoWindow(void){
    SetProcessDPIAware();
    HINSTANCE instance=GetModuleHandleW(NULL);
    WNDCLASSW wc={0};wc.lpfnWndProc=handle;wc.hInstance=instance;wc.hIcon=LoadIconW(instance,MAKEINTRESOURCEW(1));
    wc.hCursor=LoadCursor(NULL,IDC_ARROW);wc.lpszClassName=L"NeoGeo";
    RegisterClassW(&wc);
    HWND h=CreateWindowExW(0,L"NeoGeo",L"NeoGeo",WS_OVERLAPPEDWINDOW|WS_VISIBLE,CW_USEDEFAULT,CW_USEDEFAULT,1156,790,NULL,NULL,instance,NULL);
    if(!h)return;
    SetTimer(h,1,33,NULL);MSG m;
    while(GetMessageW(&m,NULL,0,0)>0){TranslateMessage(&m);DispatchMessageW(&m);}
    free(pixels);
}
