// SZU 校园网保活: native macOS app: main window + menu bar icon.
// Closing the window keeps the menu bar icon; keepalive runs in the launchd agent either way.
import AppKit
import SwiftUI

let runStates = ["checking": "正在检查", "waiting": "保活运行中", "stopping": "正在停止", "stopped": "已停止"]
let authStates = ["online": "已认证", "offline": "尚未认证", "unreachable": "认证入口不可达",
                  "needs_attention": "账号需要处理", "other_account": "其他账号在线", "error": "检查异常"]
let internetStates = ["online": "可访问外网", "offline": "检查未通过", "unknown": "尚未确认"]
let modeNames = ["auto": "自动识别教学区与宿舍区", "teaching": "教学区", "dorm": "宿舍区"]
let portalNames = ["teaching": "教学区 / 深澜", "dorm": "宿舍区 / Dr.COM"]

func formatBytes(_ v: Double) -> String {
    let units = ["B", "KB", "MB", "GB"]
    var value = v, i = 0
    while value >= 1024 && i < units.count - 1 { value /= 1024; i += 1 }
    return i == 0 ? "\(Int(value)) B" : String(format: i == 3 ? "%.2f %@" : "%.1f %@", value, units[i])
}

func formatDuration(_ s: Double) -> String {
    let t = max(0, Int(s)), h = t / 3600, m = t % 3600 / 60, r = t % 60
    var parts: [String] = []
    if h > 0 { parts.append("\(h) 小时") }
    if m > 0 { parts.append("\(m) 分") }
    if r > 0 || t == 0 { parts.append("\(r) 秒") }
    return parts.joined(separator: " ")
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: nil, queue: .main) { note in
            guard let window = note.object as? NSWindow, window.identifier?.rawValue.hasPrefix("main") == true else { return }
            // Like the Windows tray: leave only the menu bar icon after the window closes.
            NSApp.setActivationPolicy(.accessory)
            Task { @MainActor in AppModel.shared.backend.windowVisible = false }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { AppModel.shared.openMain?() }
        return true
    }
}

@MainActor
final class AppModel {
    static let shared = AppModel()
    let backend = Backend()
    var openMain: (() -> Void)?
}

@main
struct CampusApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var backend = AppModel.shared.backend

    var body: some Scene {
        Window("SZU 校园网保活", id: "main") {
            MainView().environmentObject(backend)
                .frame(minWidth: 640, minHeight: 560)
                .onAppear {
                    NSApp.setActivationPolicy(.regular)
                    backend.windowVisible = true
                    backend.start()
                }
        }
        .windowResizability(.contentMinSize)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(after: .appTermination) {
                Button("停止后台并退出") { backend.quitDaemonAndApp() }
            }
        }

        MenuBarExtra {
            MenuContent().environmentObject(backend)
        } label: {
            Image(systemName: menuSymbol)
        }
    }

    private var menuSymbol: String {
        guard let s = backend.state else { return "wifi.slash" }
        if s.run_state == "stopped" { return "wifi.slash" }
        if let r = s.result, !r.online { return "wifi.exclamationmark" }
        return "wifi"
    }
}

// MARK: - Menu bar

struct MenuContent: View {
    @EnvironmentObject var backend: Backend
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        let s = backend.state
        Text((s.map { runStates[$0.run_state] ?? $0.run_state } ?? backend.phase))
        if let r = s?.result { Text((authStates[r.state] ?? r.state)) }
        if let next = s?.next_check { Text("下次检查 " + next) }
        Divider()
        Button("打开主窗口") { showMain() }
        Button("开始保活") { backend.perform("api/start", success: "已开始保活") }
            .disabled(s == nil || s?.run_state != "stopped" || s?.settings.has_password != true)
        Button("立即检查 / 登录") { backend.perform("api/check", success: "正在检查") }
            .disabled(s == nil || s?.run_state == "stopping")
        Button("停止保活") { backend.perform("api/stop", success: "已停止保活") }
            .disabled(s == nil || s?.run_state == "stopped" || s?.run_state == "stopping")
        Divider()
        Button("退出界面") { NSApp.terminate(nil) }
        Button("停止后台并退出") { backend.quitDaemonAndApp() }
            .onAppear { AppModel.shared.openMain = { showMain() } }
    }

    private func showMain() {
        NSApp.setActivationPolicy(.regular)
        openWindow(id: "main")
        NSApp.activate(ignoringOtherApps: true)
    }
}

// MARK: - Main window

final class UIState: ObservableObject { @Published var tab = 0 }

final class SettingsForm: ObservableObject {
    @Published var username = ""
    @Published var password = ""
    @Published var mode = "auto"
    @Published var interval = 15.0
    var loaded = false
}

struct MainView: View {
    @EnvironmentObject var backend: Backend
    @StateObject private var ui = UIState()
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(spacing: 0) {
            if let fatal = backend.fatal {
                VStack(spacing: 14) {
                    Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 40)).foregroundStyle(.orange)
                    Text(fatal).multilineTextAlignment(.center).textSelection(.enabled)
                    Button("重试") { backend.start() }.keyboardShortcut(.defaultAction)
                }.padding(40).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if backend.state == nil {
                VStack(spacing: 12) {
                    ProgressView()
                    Text(backend.phase).foregroundStyle(.secondary)
                    if backend.phase == "后台未运行" { Button("启动后台") { backend.start() } }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                TabView(selection: $ui.tab) {
                    OverviewView(tab: $ui.tab).tabItem { Text("概览") }.tag(0)
                    SettingsView().tabItem { Text("账号与设置") }.tag(1)
                    LogsView().tabItem { Text("日志") }.tag(2)
                }
                .padding([.horizontal, .top], 16)
            }
            footer
        }
        .onAppear { AppModel.shared.openMain = { NSApp.setActivationPolicy(.regular); openWindow(id: "main"); NSApp.activate(ignoringOtherApps: true) } }
    }

    private var footer: some View {
        HStack {
            Circle().fill(backend.state == nil ? Color.secondary : Color.green).frame(width: 8, height: 8)
            Text(backend.phase).font(.caption).foregroundStyle(.secondary)
            Spacer()
            if let n = backend.notice {
                Text(n).font(.caption).foregroundStyle(backend.noticeIsError ? Color.red : Color.secondary).lineLimit(2)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
        .background(.bar)
    }
}

struct Card<Content: View>: View {
    let title: String
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.subheadline).foregroundStyle(.secondary)
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color(nsColor: .controlBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.secondary.opacity(0.18)))
    }
}

struct OverviewView: View {
    @EnvironmentObject var backend: Backend
    @Binding var tab: Int

    var body: some View {
        if let s = backend.state {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if !s.config_error.isEmpty {
                        Label(s.config_error, systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                    }
                    if s.settings.username.isEmpty || !s.settings.has_password {
                        HStack {
                            Text("请先填写账号和密码")
                            Spacer()
                            Button("去填写") { tab = 1 }
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 10).fill(Color.accentColor.opacity(0.1)))
                    }
                    HStack(alignment: .top, spacing: 14) {
                        Card(title: "校园网认证") {
                            let r = s.result
                            Text(r.map { authStates[$0.state] ?? $0.state } ?? "尚未检查")
                                .font(.title2.bold()).foregroundStyle(r == nil ? Color.secondary : (r!.online ? Color.green : Color.orange))
                            if let m = r?.message { Text(m).foregroundStyle(.secondary) }
                            if let t = r?.checked_at { Text(t).font(.caption).foregroundStyle(.secondary) }
                        }
                        Card(title: "外网连接") {
                            let state = s.result?.internet_state ?? "unknown"
                            Text(s.result == nil ? "尚未检查" : internetStates[state] ?? "尚未确认")
                                .font(.title2.bold())
                                .foregroundStyle(state == "online" ? Color.green : state == "offline" ? Color.orange : Color.secondary)
                            if let m = s.result?.internet_message, !m.isEmpty { Text(m).foregroundStyle(.secondary) }
                            if let t = s.result?.internet_checked_at, !t.isEmpty {
                                Text(t).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    keepaliveCard(s)
                    detailsCard(s)
                }
                .padding(.vertical, 12)
            }
        }
    }

    private func keepaliveCard(_ s: DaemonState) -> some View {
        Card(title: "后台保活") {
            HStack(alignment: .firstTextBaseline) {
                Text(runStates[s.run_state] ?? s.run_state).font(.title2.bold())
                    .foregroundStyle(s.run_state == "waiting" ? Color.green : s.run_state == "stopped" ? Color.secondary : Color.primary)
                Spacer()
                VStack(alignment: .trailing) {
                    Text("下次检查").font(.caption).foregroundStyle(.secondary)
                    Text(s.next_check ?? "无")
                    if s.next_check != nil, let r = s.remaining_seconds {
                        Text(formatDuration(r) + "后").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            HStack {
                Button("开始保活") { backend.perform("api/start", success: "已开始保活") }
                    .keyboardShortcut(.defaultAction)
                    .disabled(backend.busy || s.run_state != "stopped" || s.settings.username.isEmpty || !s.settings.has_password)
                Button("立即检查 / 登录") { backend.perform("api/check", success: "正在检查") }
                    .disabled(backend.busy || s.run_state == "stopping")
                Button("停止保活") { backend.perform("api/stop", success: "已停止保活") }
                    .disabled(backend.busy || s.run_state == "stopped" || s.run_state == "stopping")
            }
            .padding(.top, 4)
            Divider().padding(.vertical, 6)
            Toggle("登录时自动保活", isOn: Binding(
                get: { s.autostart.enabled },
                set: { backend.perform("api/autostart", body: ["enabled": $0], success: "启动项已更新") }))
            .toggleStyle(.switch)
            .disabled(backend.busy || !s.autostart.installed)
            if !s.autostart.error.isEmpty { Text(s.autostart.error).font(.caption).foregroundStyle(.red) }
        }
    }

    private func detailsCard(_ s: DaemonState) -> some View {
        let r = s.result, d = r?.details ?? [:]
        let account = r?.account.flatMap { $0.isEmpty ? nil : $0 } ?? d["user_name"]?.text ?? d["uid"]?.text ?? "未提供"
        let ip = r?.ip.flatMap { $0.isEmpty ? nil : $0 } ?? ["online_ip", "user_ip", "client_ip", "v4ip", "v46ip"]
            .compactMap { d[$0]?.text }.first ?? "未提供"
        let flow = d["sum_bytes"]?.number.map(formatBytes) ?? d["flow"]?.text ?? "未提供"
        let duration = d["sum_seconds"]?.number.map(formatDuration) ?? d["time"]?.text ?? "未提供"
        return DisclosureGroup("连接详情") {
            Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 6) {
                GridRow { Text("在线账号").foregroundStyle(.secondary); Text(account).textSelection(.enabled) }
                GridRow { Text("IP 地址").foregroundStyle(.secondary); Text(ip).textSelection(.enabled) }
                GridRow { Text("认证区域").foregroundStyle(.secondary); Text(r?.portal.flatMap { portalNames[$0] } ?? "尚未检查") }
                GridRow { Text(d["sum_bytes"] == nil && d["flow"] != nil ? "流量（认证原值）" : "流量").foregroundStyle(.secondary); Text(flow) }
                GridRow { Text(d["sum_seconds"] == nil && d["time"] != nil ? "时长（认证原值）" : "在线时长").foregroundStyle(.secondary); Text(duration) }
            }
            .padding(.top, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color(nsColor: .controlBackgroundColor)))
    }
}

struct SettingsView: View {
    @EnvironmentObject var backend: Backend
    @StateObject private var form = SettingsForm()

    var body: some View {
        Form {
            Section {
                TextField("校园网账号", text: $form.username)
                SecureField("校园网密码", text: $form.password,
                            prompt: Text(backend.state?.settings.has_password == true ? "已保存" : ""))
                Picker("认证区域", selection: $form.mode) {
                    ForEach(["auto", "teaching", "dorm"], id: \.self) { Text(modeNames[$0]!).tag($0) }
                }
                HStack {
                    TextField("保活间隔（分钟）", value: $form.interval, format: .number)
                    Stepper("", value: $form.interval, in: 0.5...1440, step: 1).labelsHidden()
                }
            }
            Section {
                HStack {
                    Spacer()
                    Button("保存并应用") { save() }
                        .keyboardShortcut(.defaultAction)
                        .disabled(backend.busy || form.username.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .formStyle(.grouped)
        .onAppear(perform: load)
    }

    private func load() {
        guard !form.loaded, let s = backend.state?.settings else { return }
        form.username = s.username
        form.mode = s.mode
        form.interval = s.interval_minutes
        form.loaded = true
    }

    private func save() {
        guard form.interval >= 0.5 && form.interval <= 1440 else {
            backend.show("间隔须为 0.5～1440 分钟", error: true)
            return
        }
        var body: [String: Any] = ["username": form.username.trimmingCharacters(in: .whitespaces),
                                   "mode": form.mode, "interval_minutes": form.interval]
        if !form.password.isEmpty { body["password"] = form.password }
        backend.perform("api/settings", body: body, success: "已保存")
        form.password = ""
    }
}

struct LogsView: View {
    @EnvironmentObject var backend: Backend

    var body: some View {
        let logs = backend.state?.logs ?? []
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 3) {
                    if logs.isEmpty { Text("暂无日志。").foregroundStyle(.secondary) }
                    ForEach(Array(logs.enumerated()), id: \.offset) { index, line in
                        Text("\(line.time)  \(line.message)")
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .id(index)
                    }
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(RoundedRectangle(cornerRadius: 8).fill(Color(nsColor: .textBackgroundColor)))
            .padding(.vertical, 12)
            .onChange(of: logs.count) { _ in proxy.scrollTo(logs.count - 1, anchor: .bottom) }
            .onAppear { proxy.scrollTo(logs.count - 1, anchor: .bottom) }
        }
    }
}
