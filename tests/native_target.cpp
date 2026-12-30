// Optional test fixture only. No game process or external assets.
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <d3d11.h>
#include <cstdio>
#include <cwchar>

static bool running = true;
static LRESULT CALLBACK handler(HWND window, UINT msg, WPARAM key, LPARAM arg) {
    if (msg == WM_CLOSE || (msg == WM_KEYDOWN && key == VK_ESCAPE)) {
        running = false;
        return 0;
    }
    return DefWindowProcW(window, msg, key, arg);
}

static void check(HRESULT result) {
    if (FAILED(result)) {
        std::fprintf(stderr, "HRESULT %08lx\n", (long)result);
        throw result;
    }
}

int wmain(int argc, wchar_t** argv) {
    auto dpi = (BOOL(WINAPI*)(HANDLE))GetProcAddress(GetModuleHandleW(L"user32"), "SetProcessDpiAwarenessContext");
    if (dpi) dpi((HANDLE)-4);
    bool exclusive = argc > 1 && !wcscmp(argv[1], L"exclusive");
    bool small = argc > 1 && !wcscmp(argv[1], L"window");
    int width = small ? 1280 : GetSystemMetrics(SM_CXSCREEN);
    int height = small ? 720 : GetSystemMetrics(SM_CYSCREEN);
    WNDCLASSW wc = {};
    wc.lpfnWndProc = handler;
    wc.lpszClassName = L"SPAS_DXGI_TEST";
    wc.hInstance = GetModuleHandleW(nullptr);
    RegisterClassW(&wc);
    DWORD style = small ? WS_OVERLAPPEDWINDOW : WS_POPUP;
    RECT box = {0,0,width,height};
    AdjustWindowRect(&box, style, false);
    HWND window = CreateWindowW(wc.lpszClassName, L"SPAS DXGI", style | WS_VISIBLE,
        small ? 100 : 0, small ? 100 : 0, box.right-box.left, box.bottom-box.top,
        nullptr,nullptr,wc.hInstance,nullptr);
    if (!window) return 1;
    // Exercise restoration of this fixture before requesting DXGI fullscreen.
    ShowWindow(window, SW_MINIMIZE);
    ShowWindow(window, SW_RESTORE);
    SetForegroundWindow(window);

    DXGI_SWAP_CHAIN_DESC desc = {};
    desc.BufferDesc.Width = width;
    desc.BufferDesc.Height = height;
    desc.BufferDesc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = 2;
    desc.OutputWindow = window;
    desc.Windowed = TRUE;
    desc.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
    desc.Flags = DXGI_SWAP_CHAIN_FLAG_GDI_COMPATIBLE;
    IDXGISwapChain* swap = nullptr;
    ID3D11Device* device = nullptr;
    IDXGISurface1* surface = nullptr;
    HFONT font = CreateFontW(-height/32,0,0,0,FW_NORMAL,0,0,0,DEFAULT_CHARSET,
        0,0,ANTIALIASED_QUALITY,0,L"Microsoft YaHei");
    int code = 0;
    try {
        check(D3D11CreateDeviceAndSwapChain(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,&desc,
            &swap,&device,nullptr,nullptr));
        DWORD waitStart = GetTickCount();
        while (GetForegroundWindow()!=window && GetTickCount()-waitStart < 35000 && running) {
            MSG msg;
            while (PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)) DispatchMessageW(&msg);
            Sleep(15);
        }
        if (!running || GetForegroundWindow()!=window) throw (HRESULT)E_ABORT;
        if (exclusive) check(swap->SetFullscreenState(TRUE,nullptr));
        check(swap->GetBuffer(0,__uuidof(IDXGISurface1),(void**)&surface));
        DWORD start = GetTickCount();
        int previous = -1;
        while (running && GetTickCount()-start < 45000) {
            MSG msg;
            while (PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)) {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            BOOL active = FALSE;
            check(swap->GetFullscreenState(&active,nullptr));
            if (active != previous) {
                SetWindowTextW(window, active ? L"SPAS DXGI FSE=1" : L"SPAS DXGI FSE=0");
                previous = active;
            }
            HDC dc = nullptr;
            check(surface->GetDC(TRUE,&dc));
            RECT all = {0,0,width,height};
            SetDCBrushColor(dc,RGB(17,32,52));
            FillRect(dc,&all,(HBRUSH)GetStockObject(DC_BRUSH));
            SetBkMode(dc,TRANSPARENT);
            SetTextColor(dc,RGB(170,200,220));
            HGDIOBJ old = SelectObject(dc,font);
            DrawTextW(dc,L"SPAS    /    Direct3D 11     ·     Esc to exit",-1,&all,
                      DT_SINGLELINE|DT_CENTER|DT_VCENTER);
            bool odd = ((GetTickCount()-start)/600)%2;
            // Saturated marker plus alternating text in the Chinese ROI.
            RECT marker = {width/5,height*83/100,width/4,height*86/100};
            SetDCBrushColor(dc,odd ? RGB(240,80,40) : RGB(40,80,240));
            FillRect(dc,&marker,(HBRUSH)GetStockObject(DC_BRUSH));
            SetTextColor(dc,RGB(255,255,255));
            RECT line = {0,height*79/100,width,height*89/100};
            DrawTextW(dc,odd ? L"今晚的月亮很美" : L"我们明天再见",-1,&line,
                      DT_SINGLELINE|DT_CENTER|DT_VCENTER);
            SelectObject(dc,old);
            check(surface->ReleaseDC(nullptr));
            check(swap->Present(1,0));
            Sleep(24);
        }
    } catch (HRESULT) {
        code = 2;
    }
    if (surface) surface->Release();
    if (swap) {
        swap->SetFullscreenState(FALSE,nullptr);
        swap->Release();
    }
    if (device) device->Release();
    DeleteObject(font);
    DestroyWindow(window);
    return code;
}
