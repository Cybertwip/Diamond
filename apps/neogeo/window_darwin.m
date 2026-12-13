#import <Cocoa/Cocoa.h>
#include "_cgo_export.h"
@interface NeoView : NSView {
    NSBitmapImageRep *bitmap;
}
@end
@implementation NeoView
- (BOOL)isFlipped {return YES;}
- (BOOL)acceptsFirstResponder {return YES;}
- (void)tick:(NSTimer*)timer {
    int w=self.bounds.size.width, h=self.bounds.size.height;
    if(w<=0||h<=0)return;
    if (!bitmap||bitmap.pixelsWide!=w||bitmap.pixelsHigh!=h) {
        [bitmap release];
        bitmap=[[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:w pixelsHigh:h bitsPerSample:8 samplesPerPixel:4 hasAlpha:YES isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:4*w bitsPerPixel:32];
    }
    if (neoDraw(w,h,bitmap.bitmapData)) [self setNeedsDisplay:YES];
    char *action=neoAction();
    if(action){
        NSString *command=[NSString stringWithUTF8String:action];
        if([command isEqualToString:@"close"])[NSApp terminate:nil];
        if([command hasPrefix:@"https://cybertwip.com/"])[[NSWorkspace sharedWorkspace] openURL:[NSURL URLWithString:command]];
        free(action);
    }
}
- (void)drawRect:(NSRect)area {
    [bitmap drawInRect:self.bounds fromRect:NSZeroRect operation:NSCompositingOperationCopy fraction:1.0 respectFlipped:YES hints:nil];
}
- (void)mouseDown:(NSEvent*)e {
    NSPoint p=[self convertPoint:e.locationInWindow fromView:nil];neoPointer(p.x,p.y);
}
- (void)keyDown:(NSEvent*)e {
    switch(e.keyCode){case 53:neoKey(1);break;case 123:neoKey(2);break;case 124:neoKey(3);break;case 126:neoKey(4);break;case 125:neoKey(5);break;case 36:case 49:neoKey(6);break;case 48:neoKey(7);break;default:[super keyDown:e];}
}
@end
@interface NeoDelegate:NSObject<NSApplicationDelegate>
@end
@implementation NeoDelegate
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app{return YES;}
@end
void neoWindow(void){
 @autoreleasepool{
    [NSApplication sharedApplication];
    NSApp.delegate=[[NeoDelegate alloc]init];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
    NSMenu *bar=[[NSMenu alloc]init];
    NSMenuItem *main=[[NSMenuItem alloc]init];
    [bar addItem:main];
    NSMenu *menu=[[NSMenu alloc]init];
    [menu addItemWithTitle:@"Quit NeoGeo" action:@selector(terminate:) keyEquivalent:@"q"];
    main.submenu=menu;NSApp.mainMenu=bar;
    NSRect frame=NSMakeRect(0,0,1140,740);
    NSWindow *win=[[NSWindow alloc]initWithContentRect:frame styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable backing:NSBackingStoreBuffered defer:NO];
    win.title=@"NeoGeo";win.contentMinSize=NSMakeSize(800,520);win.appearance=[NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    [win center];
    NeoView *view=[[NeoView alloc]initWithFrame:frame];win.contentView=view;
    [win makeFirstResponder:view];
    [NSTimer scheduledTimerWithTimeInterval:1.0/30 target:view selector:@selector(tick:) userInfo:nil repeats:YES];
    [win makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [NSApp run];
 }
}
