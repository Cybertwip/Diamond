package main

import (
	"context"
	"runtime"
	"unsafe"

	"golang.org/x/sys/windows"
)

// Win64 layouts for both amd64 and arm64. The top-level window is never
// shown, but receives TaskbarCreated after Explorer restarts.
type windowClass struct {
	style                         uint32
	proc                          uintptr
	classExtra, windowExtra       int32
	instance, icon, cursor, brush uintptr
	menu, name                    *uint16
}
type notificationIcon struct {
	size                uint32
	hwnd                uintptr
	id, flags, callback uint32
	icon                uintptr
	tip                 [128]uint16
	state, mask         uint32
	info                [256]uint16
	version             uint32
	title               [64]uint16
	infoFlags           uint32
	guid                windows.GUID
	balloon             uintptr
}
type message struct {
	hwnd    uintptr
	id      uint32
	w, l    uintptr
	time    uint32
	x, y    int32
	private uint32
}

func statusIcon(ctx context.Context, show, quit func()) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	user := windows.NewLazySystemDLL("user32.dll")
	notify := windows.NewLazySystemDLL("shell32.dll").NewProc("Shell_NotifyIconW")
	instance, _, _ := windows.NewLazySystemDLL("kernel32.dll").NewProc("GetModuleHandleW").Call(0)
	taskbar := windows.StringToUTF16Ptr("TaskbarCreated")
	created, _, _ := user.NewProc("RegisterWindowMessageW").Call(uintptr(unsafe.Pointer(taskbar)))
	icon, _, _ := user.NewProc("LoadIconW").Call(instance, 1)
	var data notificationIcon
	data.size = uint32(unsafe.Sizeof(data))
	data.id, data.flags, data.callback, data.icon = 1, 7, 0x8001, icon
	copy(data.tip[:], windows.StringToUTF16("RAM64 · Open worker"))
	menu, _, _ := user.NewProc("CreatePopupMenu").Call()
	defer user.NewProc("DestroyMenu").Call(menu)
	for i, label := range []string{"Show RAM64", "Quit RAM64"} {
		name := windows.StringToUTF16Ptr(label)
		user.NewProc("AppendMenuW").Call(menu, 0, uintptr(i+1), uintptr(unsafe.Pointer(name)))
		runtime.KeepAlive(name)
	}
	callback := windows.NewCallback(func(hwnd uintptr, id uint32, w, l uintptr) uintptr {
		switch {
		case id == data.callback:
			switch l {
			case 0x202:
				go show() // WM_LBUTTONUP
			case 0x205:
				var pt struct{ X, Y int32 }
				user.NewProc("GetCursorPos").Call(uintptr(unsafe.Pointer(&pt)))
				user.NewProc("SetForegroundWindow").Call(hwnd)
				choice, _, _ := user.NewProc("TrackPopupMenu").Call(menu, 0x102, uintptr(pt.X), uintptr(pt.Y), 0, hwnd, 0)
				user.NewProc("PostMessageW").Call(hwnd, 0, 0, 0)
				if choice == 1 {
					go show()
				} else if choice == 2 {
					notify.Call(2, uintptr(unsafe.Pointer(&data)))
					quit()
				}
			}
			return 0
		case created != 0 && id == uint32(created):
			notify.Call(0, uintptr(unsafe.Pointer(&data)))
			return 0
		case id == 0x10: // WM_CLOSE
			user.NewProc("PostQuitMessage").Call(0)
			return 0
		}
		ret, _, _ := user.NewProc("DefWindowProcW").Call(hwnd, uintptr(id), w, l)
		return ret
	})
	name := windows.StringToUTF16Ptr("RAM64WorkerTray")
	wc := windowClass{proc: callback, instance: instance, name: name}
	if ok, _, _ := user.NewProc("RegisterClassW").Call(uintptr(unsafe.Pointer(&wc))); ok == 0 {
		return
	}
	hwnd, _, _ := user.NewProc("CreateWindowExW").Call(0, uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(name)), 0, 0, 0, 0, 0, 0, 0, instance, 0)
	runtime.KeepAlive(name)
	if hwnd == 0 {
		return
	}
	defer user.NewProc("DestroyWindow").Call(hwnd)
	data.hwnd = hwnd
	notify.Call(0, uintptr(unsafe.Pointer(&data)))
	defer notify.Call(2, uintptr(unsafe.Pointer(&data)))
	go func() { <-ctx.Done(); user.NewProc("PostMessageW").Call(hwnd, 0x10, 0, 0) }()
	var msg message
	for {
		ok, _, _ := user.NewProc("GetMessageW").Call(uintptr(unsafe.Pointer(&msg)), 0, 0, 0)
		if int32(ok) <= 0 {
			return
		}
		user.NewProc("DispatchMessageW").Call(uintptr(unsafe.Pointer(&msg)))
	}
}
