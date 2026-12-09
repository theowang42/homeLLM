// homeLLM 的 Mac 壳：一个窗口，里面是 WebKit 加载本机的 http://localhost:8090。
// 不带 Electron，用系统自带的 WebKit；编译：见 build.sh。
import Cocoa
import WebKit

let APP_URL = URL(string: ProcessInfo.processInfo.environment["HOMELLM_URL"] ?? "http://localhost:8090/")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!

    func applicationDidFinishLaunching(_ n: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.setValue(false, forKey: "drawsBackground")
        web.customUserAgent = (web.value(forKey: "userAgent") as? String ?? "") + " homeLLM/0.1"

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "homeLLM"   // 标准标题栏：能拖动，红黄绿按钮不压内容
        window.titleVisibility = .hidden   // 文字不显示，网页顶栏已经有了
        window.minSize = NSSize(width: 480, height: 400)
        window.setFrameAutosaveName("homeLLM.main")
        window.contentView = web
        window.isReleasedWhenClosed = false
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        load()
    }

    @objc func load() { web.load(URLRequest(url: APP_URL)) }

    // 点 Dock 图标时把窗口拉回来
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // 服务没起来：显示一页说明，带重试
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let html = """
        <html><head><meta charset=utf-8><style>body{font:15px/1.6 -apple-system,"PingFang SC",sans-serif;color:#1f1f1f;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;background:#fff}
        .c{max-width:420px;text-align:center}h1{font-size:20px;margin:0 0 8px}p{color:#5c5c58;margin:0 0 18px}code{background:#f3f3f0;padding:2px 6px;border-radius:5px}
        button{font:inherit;padding:9px 18px;border:0;border-radius:10px;background:#2b2b2b;color:#fff;cursor:pointer}</style></head>
        <body><div class=c><h1>homeLLM 服务没在跑</h1><p>连不上 \(APP_URL.absoluteString)。<br>终端里执行 <code>homellm status</code> 看看，或者重启一下服务。</p>
        <button onclick="location.href='\(APP_URL.absoluteString)'">重试</button></div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    // target=_blank 或外链：交给系统默认浏览器
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
        return nil
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url, navigationAction.navigationType == .linkActivated,
           url.host != APP_URL.host {
            NSWorkspace.shared.open(url); decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    // 选文件（发图片用）
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let p = NSOpenPanel()
        p.allowsMultipleSelection = parameters.allowsMultipleSelection
        p.canChooseDirectories = false
        p.begin { completionHandler($0 == .OK ? p.urls : nil) }
    }

    func buildMenu() {
        // 每个菜单：标题 + [(文字, 动作, 快捷键)]；文字为空是分隔线
        let menus: [(String, [(String, Selector?, String)])] = [
            ("homeLLM", [("关于 homeLLM", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""), ("", nil, ""),
                         ("隐藏 homeLLM", #selector(NSApplication.hide(_:)), "h"), ("", nil, ""),
                         ("退出 homeLLM", #selector(NSApplication.terminate(_:)), "q")]),
            ("编辑", [("撤销", Selector(("undo:")), "z"), ("重做", Selector(("redo:")), "Z"), ("", nil, ""),
                     ("剪切", #selector(NSText.cut(_:)), "x"), ("拷贝", #selector(NSText.copy(_:)), "c"),
                     ("粘贴", #selector(NSText.paste(_:)), "v"), ("全选", #selector(NSText.selectAll(_:)), "a")]),
            ("显示", [("重新载入", #selector(load), "r"), ("进入全屏", #selector(NSWindow.toggleFullScreen(_:)), "f")]),
            ("窗口", [("最小化", #selector(NSWindow.performMiniaturize(_:)), "m"), ("关闭", #selector(NSWindow.performClose(_:)), "w")]),
        ]
        let main = NSMenu()
        for (title, items) in menus {
            let menu = NSMenu(title: title), holder = NSMenuItem()
            for (text, action, key) in items {
                if text.isEmpty { menu.addItem(.separator()); continue }
                let item = menu.addItem(withTitle: text, action: action, keyEquivalent: key)
                if text == "进入全屏" { item.keyEquivalentModifierMask = [.command, .control] }
            }
            holder.submenu = menu
            main.addItem(holder)
        }
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
