// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Finder entry point. Run Qt on the main thread under the app's own identity.
#import <AppKit/AppKit.h>
#include <dlfcn.h>

static int fail(NSString *details) {
    fprintf(stderr, "%s\n", details.UTF8String);
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
    [NSApp activateIgnoringOtherApps:YES];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"Diamond Flash could not start";
    alert.informativeText = details;
    [alert runModal];
    return 1;
}

// Probe each interpreter in its own process before loading anything into ours.
// A Finder launch often has only /usr/bin on PATH, even on a Mac with Conda.
static NSString *libraryFor(NSString *python) {
    if (!python.isAbsolutePath || ![NSFileManager.defaultManager isExecutableFileAtPath:python])
        return nil;
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:python];
    task.arguments = @[@"-E", @"-B", @"-c",
        (@"import sys, sysconfig, pathlib\n"
         "assert sys.version_info >= (3,10)\n"
         "from PySide6 import QtWidgets, QtSvg\n"
         "root = pathlib.Path(sys.base_prefix)\n"
         "paths = [root/'Python', root/'lib'/('libpython'+sysconfig.get_config_var('VERSION')+'.dylib')]\n"
         "print(next(p for p in paths if p.is_file()))")];
    NSPipe *out = NSPipe.pipe;
    task.standardOutput = out;
    task.standardError = NSFileHandle.fileHandleWithNullDevice;
    if (![task launchAndReturnError:nil]) return nil;
    NSData *data = [out.fileHandleForReading readDataToEndOfFile];
    [task waitUntilExit];
    if (task.terminationStatus != 0) return nil;
    NSString *path = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
    return [path stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSBundle *app = NSBundle.mainBundle;
        NSString *cli = [app.executablePath.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"flash"];
        NSString *script = [app.resourcePath stringByAppendingPathComponent:@"support/device/common/flash_gui.py"];
        if (![NSFileManager.defaultManager isExecutableFileAtPath:cli] ||
            ![NSFileManager.defaultManager fileExistsAtPath:script])
            return fail(@"The app bundle is incomplete. Run make tools to rebuild it.");
        NSDictionary *env = NSProcessInfo.processInfo.environment;
        NSArray *paths = @[env[@"PYTHON"] ?: @"", app.infoDictionary[@"DiamondPython"] ?: @"",
            @"/opt/homebrew/bin/python3", @"/usr/local/bin/python3",
            @"/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
            @"/usr/local/Caskroom/miniconda/base/bin/python3", @"/opt/miniconda3/bin/python3",
            [NSHomeDirectory() stringByAppendingPathComponent:@"miniconda3/bin/python3"]];
        // Only a board selection can be passed through Finder. Ignore -psn_*
        // and other launch service options. CLI operations use MacOS/flash.
        NSString *board = nil;
        for (int i = 1; i < argc; i++) {
            NSString *arg = [NSString stringWithUTF8String:argv[i]];
            if ([@[@"vizio-m260va-mx", @"alcatel-pixi7", @"j36-ultra", @"joinet-j13"] containsObject:arg])
                board = arg;
        }
        for (NSString *python in [NSOrderedSet orderedSetWithArray:paths]) {
            NSString *lib = libraryFor(python);
            if (!lib.isAbsolutePath) continue;
            void *handle = dlopen(lib.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
            if (!handle) continue;
            int (*pythonMain)(int,char **) = dlsym(handle, "Py_BytesMain");
            if (!pythonMain) continue;
            setenv("PYTHON", python.fileSystemRepresentation, 1);
            char *args[] = {(char *)python.fileSystemRepresentation, "-E", "-B",
                            (char *)script.fileSystemRepresentation, (char *)cli.fileSystemRepresentation,
                            board ? (char *)board.UTF8String : NULL, NULL};
            int result = pythonMain(board ? 6 : 5, args);
            if (result) return fail([NSString stringWithFormat:
                @"The interface stopped during startup using %@. Run the tools/flash gui command in Terminal for details.", python]);
            return 0;
        }
        return fail(@"Diamond Flash needs Python 3.10 or newer with PySide6. In Terminal, run python3 -m pip install PySide6 and rebuild with make tools.");
    }
}
