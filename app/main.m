// Connect Anything for macOS: a native window around the bridge dashboard.
//
// Starts bridge/server.py in the background (unless a bridge is already
// running), shows /bridge in a WebKit view, and stops the bridge on quit.
// Because the app launches the bridge, macOS asks for Bluetooth permission in
// the app's name. Built by app/build.sh.
#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

@interface AppDelegate : NSObject <NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate>
@property (strong) NSWindow *window;
@property (strong) WKWebView *web;
@property (strong) NSTask *bridge;
@property (strong) NSURL *dashURL;
@property (strong) NSDate *startedAt;
@property BOOL quitting;
@end

@implementation AppDelegate

- (NSString *)repo { return [[NSBundle mainBundle] objectForInfoDictionaryKey:@"RepoPath"]; }

- (NSString *)logPath {
  return [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/Connect Anything.log"];
}

- (BOOL)bridgeAnswers {
  NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:self.dashURL];
  req.timeoutInterval = 0.6;
  __block BOOL ok = NO;
  dispatch_semaphore_t done = dispatch_semaphore_create(0);
  [[[NSURLSession sharedSession] dataTaskWithRequest:req completionHandler:^(NSData *d, NSURLResponse *r, NSError *e) {
    ok = !e && [(NSHTTPURLResponse *)r statusCode] == 200;
    dispatch_semaphore_signal(done);
  }] resume];
  dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC));
  return ok;
}

- (void)fail:(NSString *)message {
  NSAlert *a = [NSAlert new];
  a.messageText = @"Connect Anything couldn't start";
  a.informativeText = message;
  [a addButtonWithTitle:@"Quit"];
  [a addButtonWithTitle:@"Show Log"];
  if ([a runModal] == NSAlertSecondButtonReturn)
    [[NSWorkspace sharedWorkspace] openURL:[NSURL fileURLWithPath:[self logPath]]];
  [NSApp terminate:nil];
}

- (void)startBridge {
  NSString *repo = [self repo];
  NSString *python = [repo stringByAppendingPathComponent:@".venv/bin/python"];
  NSString *server = [repo stringByAppendingPathComponent:@"bridge/server.py"];
  if (![[NSFileManager defaultManager] isExecutableFileAtPath:python]) {
    [self fail:[NSString stringWithFormat:@"The project isn't set up at %@. Run ./start.sh in Terminal once.", repo]];
    return;
  }
  [[NSFileManager defaultManager] createFileAtPath:[self logPath] contents:nil attributes:nil];
  NSFileHandle *log = [NSFileHandle fileHandleForWritingAtPath:[self logPath]];

  NSMutableArray *args = [@[server] mutableCopy];
  NSArray *extra = [[NSProcessInfo processInfo] arguments];  // open --args ... passes through
  for (NSUInteger i = 1; i < extra.count; i++)
    if (![extra[i] hasPrefix:@"-psn_"] && ![extra[i] hasPrefix:@"-NS"]) [args addObject:extra[i]];

  NSTask *t = [NSTask new];
  t.executableURL = [NSURL fileURLWithPath:python];
  t.arguments = args;
  t.currentDirectoryURL = [NSURL fileURLWithPath:repo];
  NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
  env[@"PYTHONUNBUFFERED"] = @"1";
  env[@"CONNECT_ANYTHING_PARENT"] = [@(getpid()) stringValue];  // bridge exits if the app dies
  t.environment = env;
  t.standardOutput = log;
  t.standardError = log;
  __weak AppDelegate *weak = self;
  t.terminationHandler = ^(NSTask *task) {
    dispatch_async(dispatch_get_main_queue(), ^{
      if (!weak.quitting)
        [weak fail:[NSString stringWithFormat:@"The bridge stopped (exit code %d). The log has the details.", task.terminationStatus]];
    });
  };
  NSError *err = nil;
  if (![t launchAndReturnError:&err]) { [self fail:err.localizedDescription]; return; }
  self.bridge = t;
}

- (void)applicationDidFinishLaunching:(NSNotification *)n {
  NSInteger port = 8080;
  NSArray *argv = [[NSProcessInfo processInfo] arguments];
  NSUInteger pi = [argv indexOfObject:@"--port"];
  if (pi != NSNotFound && pi + 1 < argv.count) port = [argv[pi + 1] integerValue];
  self.dashURL = [NSURL URLWithString:[NSString stringWithFormat:@"http://localhost:%ld/bridge", (long)port]];

  [self buildMenu];
  NSColor *bg = [NSColor colorWithSRGBRed:0xec/255.0 green:0xee/255.0 blue:0xf1/255.0 alpha:1];
  self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 1200, 860)
      styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
      backing:NSBackingStoreBuffered defer:NO];
  self.window.title = @"Connect Anything";
  self.window.backgroundColor = bg;
  self.window.minSize = NSMakeSize(420, 560);
  self.window.frameAutosaveName = @"Dashboard";
  if (![self.window setFrameUsingName:@"Dashboard"]) [self.window center];

  WKWebViewConfiguration *cfg = [WKWebViewConfiguration new];
  self.web = [[WKWebView alloc] initWithFrame:self.window.contentView.bounds configuration:cfg];
  self.web.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
  self.web.navigationDelegate = self;
  self.web.UIDelegate = self;
  [self.web setValue:@NO forKey:@"drawsBackground"];  // no white flash before the page paints
  [self.window.contentView addSubview:self.web];
  [self.window makeKeyAndOrderFront:nil];
  [NSApp activateIgnoringOtherApps:YES];

  self.startedAt = [NSDate date];
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    BOOL running = [self bridgeAnswers];
    dispatch_async(dispatch_get_main_queue(), ^{
      if (!running) [self startBridge];  // else reuse the bridge that's already up
      [self load];
    });
  });
}

- (void)load { [self.web loadRequest:[NSURLRequest requestWithURL:self.dashURL]]; }

// The bridge takes a moment to start: keep retrying until it answers.
- (void)webView:(WKWebView *)w didFailProvisionalNavigation:(WKNavigation *)nav withError:(NSError *)e {
  if (self.quitting) return;
  if ([[NSDate date] timeIntervalSinceDate:self.startedAt] > 90) {
    [self fail:@"The bridge didn't answer within 90 seconds."];
    return;
  }
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 300 * NSEC_PER_MSEC), dispatch_get_main_queue(), ^{ [self load]; });
}

// Links that leave the dashboard (the phone page, docs) open in the browser.
- (void)webView:(WKWebView *)w decidePolicyForNavigationAction:(WKNavigationAction *)a
    decisionHandler:(void (^)(WKNavigationActionPolicy))decide {
  NSURL *u = a.request.URL;
  BOOL here = [u.host isEqualToString:self.dashURL.host] && [u.port isEqual:self.dashURL.port] &&
              [u.path isEqualToString:@"/bridge"];
  if (here || ![u.scheme hasPrefix:@"http"]) { decide(WKNavigationActionPolicyAllow); return; }
  [[NSWorkspace sharedWorkspace] openURL:u];
  decide(WKNavigationActionPolicyCancel);
}

- (WKWebView *)webView:(WKWebView *)w createWebViewWithConfiguration:(WKWebViewConfiguration *)c
    forNavigationAction:(WKNavigationAction *)a windowFeatures:(WKWindowFeatures *)f {
  if (a.request.URL) [[NSWorkspace sharedWorkspace] openURL:a.request.URL];  // target=_blank
  return nil;
}

- (void)buildMenu {
  NSMenu *bar = [NSMenu new];
  NSMenuItem *appItem = [NSMenuItem new];
  [bar addItem:appItem];
  NSMenu *app = [NSMenu new];
  [app addItemWithTitle:@"About Connect Anything" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
  [app addItem:[NSMenuItem separatorItem]];
  [app addItemWithTitle:@"Hide Connect Anything" action:@selector(hide:) keyEquivalent:@"h"];
  [app addItemWithTitle:@"Quit Connect Anything" action:@selector(terminate:) keyEquivalent:@"q"];
  appItem.submenu = app;

  NSMenuItem *editItem = [NSMenuItem new];
  [bar addItem:editItem];
  NSMenu *edit = [[NSMenu alloc] initWithTitle:@"Edit"];
  [edit addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
  [edit addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
  editItem.submenu = edit;

  NSMenuItem *viewItem = [NSMenuItem new];
  [bar addItem:viewItem];
  NSMenu *view = [[NSMenu alloc] initWithTitle:@"View"];
  [view addItemWithTitle:@"Reload" action:@selector(reload:) keyEquivalent:@"r"];
  viewItem.submenu = view;

  NSMenuItem *winItem = [NSMenuItem new];
  [bar addItem:winItem];
  NSMenu *win = [[NSMenu alloc] initWithTitle:@"Window"];
  [win addItemWithTitle:@"Minimize" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
  [win addItemWithTitle:@"Close" action:@selector(performClose:) keyEquivalent:@"w"];
  winItem.submenu = win;
  NSApp.windowsMenu = win;
  NSApp.mainMenu = bar;
}

- (void)reload:(id)sender { [self load]; }

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)a { return YES; }

- (void)applicationWillTerminate:(NSNotification *)n {
  self.quitting = YES;
  if (self.bridge.running) {
    [self.bridge terminate];  // SIGTERM: the bridge releases the controller and exits
    for (int i = 0; i < 30 && self.bridge.running; i++) [NSThread sleepForTimeInterval:0.1];
    if (self.bridge.running) kill(self.bridge.processIdentifier, SIGKILL);
  }
}
@end

int main(int argc, const char *argv[]) {
  @autoreleasepool {
    NSApplication *app = [NSApplication sharedApplication];
    app.activationPolicy = NSApplicationActivationPolicyRegular;
    AppDelegate *d = [AppDelegate new];
    app.delegate = d;
    // `kill` / logout: quit properly so the bridge is stopped too.
    signal(SIGTERM, SIG_IGN);
    dispatch_source_t term = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    dispatch_source_set_event_handler(term, ^{ [NSApp terminate:nil]; });
    dispatch_resume(term);
    [app run];
  }
  return 0;
}
