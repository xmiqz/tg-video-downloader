"""Run the local service in a private WebKit window on macOS."""
from __future__ import annotations

import AppKit
import Foundation
import WebKit


def _menu(app):
    bar = AppKit.NSMenu.alloc().init()
    for title, commands in [
        ("TVD", [("Quit TVD", "terminate:", "q")]),
        ("Edit", [("Undo", "undo:", "z"), ("Cut", "cut:", "x"),
                  ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
                  ("Select All", "selectAll:", "a")]),
        ("Window", [("Minimize", "performMiniaturize:", "m"),
                    ("Close", "performClose:", "w")]),
    ]:
        group = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, None, "")
        bar.addItem_(group)
        menu = AppKit.NSMenu.alloc().initWithTitle_(title)
        group.setSubmenu_(menu)
        for label, action, key in commands:
            menu.addItemWithTitle_action_keyEquivalent_(label, action, key)
    app.setMainMenu_(bar)


def run(address, allow):
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    _menu(app)

    class TVDDelegate(Foundation.NSObject):
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, reply):
            target = action.request().URL().absoluteString()
            permitted = action.targetFrame() is not None and allow(str(target), address)
            reply(WebKit.WKNavigationActionPolicyAllow if permitted
                  else WebKit.WKNavigationActionPolicyCancel)

        def applicationShouldTerminate_(self, sender):
            # Unwind the Python context manager before exiting the process.
            sender.stop_(None)
            return AppKit.NSTerminateCancel

        def windowWillClose_(self, notification):
            app.stop_(None)

    delegate = TVDDelegate.alloc().init()
    app.setDelegate_(delegate)
    flags = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable |
             AppKit.NSWindowStyleMaskResizable | AppKit.NSWindowStyleMaskMiniaturizable)
    frame = Foundation.NSMakeRect(0, 0, 1193, 820)
    window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, flags, AppKit.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.setTitle_("TVD")
    window.setDelegate_(delegate)
    window.setContentMinSize_(Foundation.NSMakeSize(390, 540))
    config = WebKit.WKWebViewConfiguration.alloc().init()
    config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    web = WebKit.WKWebView.alloc().initWithFrame_configuration_(frame, config)
    web.setNavigationDelegate_(delegate)
    window.setContentView_(web)
    window.center()
    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    request = Foundation.NSURLRequest.requestWithURL_(Foundation.NSURL.URLWithString_(address))
    web.loadRequest_(request)
    app.run()
