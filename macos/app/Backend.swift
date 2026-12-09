// Talks to the bundled Python keepalive daemon (a launchd agent) over 127.0.0.1.
// The daemon keeps running when this window or app closes.
import AppKit
import Foundation

let appName = "szu-campus-keepalive"
let agentLabel = "io.github.xisusu-mutu.szu-campus-keepalive"

// MARK: - State model (mirrors Controller.snapshot in campus_macos.py)

enum JSONValue: Decodable {
    case string(String), number(Double)
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let n = try? c.decode(Double.self) { self = .number(n) } else { self = .string(try c.decode(String.self)) }
    }
    var number: Double? { if case .number(let n) = self { return n }; return Double(text) }
    var text: String {
        switch self {
        case .string(let s): return s
        case .number(let n): return n == n.rounded() && abs(n) < 1e15 ? String(Int64(n)) : String(n)
        }
    }
}

struct SavedSettings: Decodable { let username: String; let has_password: Bool; let interval_minutes: Double; let mode: String }
struct AutostartState: Decodable { let installed: Bool; let enabled: Bool; let boot_enabled: Bool; let error: String }
struct LogLine: Decodable, Hashable { let time: String; let message: String }
struct CheckResult: Decodable {
    let online: Bool; let state: String; let message: String
    let portal: String?; let account: String?; let ip: String?; let checked_at: String?
    let internet_state: String?; let internet_message: String?; let internet_checked_at: String?
    let details: [String: JSONValue]?
}
struct DaemonState: Decodable {
    let system_time: String; let started_at: String; let launched_by: String; let run_state: String
    let keepalive_enabled: Bool; let next_check: String?; let remaining_seconds: Double?
    let settings: SavedSettings; let config_error: String; let autostart: AutostartState
    let result: CheckResult?; let logs: [LogLine]
}

struct BackendError: LocalizedError { let message: String; var errorDescription: String? { message } }

// MARK: - Paths and helpers

enum Places {
    static let home = FileManager.default.homeDirectoryForCurrentUser
    static let config = home.appendingPathComponent("Library/Application Support/\(appName)")
    static let state = home.appendingPathComponent("Library/Logs/\(appName)")
    static let agent = home.appendingPathComponent("Library/LaunchAgents/\(agentLabel).plist")
    static var backendScript: URL { Bundle.main.resourceURL!.appendingPathComponent("backend/campus_macos.py") }
}

@discardableResult
func run(_ path: String, _ args: [String], timeout: TimeInterval = 60) -> (code: Int32, out: String) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    var env = ProcessInfo.processInfo.environment
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    p.environment = env
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = pipe
    p.standardInput = FileHandle.nullDevice
    do { try p.run() } catch { return (-1, error.localizedDescription) }
    let deadline = Date().addingTimeInterval(timeout)
    var data = Data()
    let reader = DispatchQueue(label: "pipe")
    let done = DispatchSemaphore(value: 0)
    reader.async { data = pipe.fileHandleForReading.readDataToEndOfFile(); done.signal() }
    while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
    if p.isRunning { p.terminate() }
    _ = done.wait(timeout: .now() + 2)
    p.waitUntilExit()
    return (p.terminationStatus, String(decoding: data, as: UTF8.self))
}

// MARK: - Backend controller

@MainActor
final class Backend: ObservableObject {
    @Published var state: DaemonState?
    @Published var phase = "正在连接后台…"
    @Published var fatal: String?          // blocks the UI (e.g. no Python)
    @Published var notice: String?
    @Published var noticeIsError = false
    @Published var busy = false

    private var timer: Timer?
    private var bootstrapping = false
    var windowVisible = true { didSet { schedule() } }

    func start() {
        guard !bootstrapping else { return }
        bootstrapping = true
        fatal = nil
        phase = "正在准备后台程序…"
        Task.detached { [weak self] in
            let outcome = Self.bootstrap()
            await MainActor.run {
                guard let self else { return }
                self.bootstrapping = false
                if let message = outcome { self.fatal = message; return }
                self.phase = "后台已就绪"
                self.schedule()
                Task { await self.refresh() }
            }
        }
    }

    private func schedule() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: windowVisible ? 2 : 15, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.refresh() }
        }
    }

    // Find Python, (re)install the LaunchAgent if it points elsewhere, make sure it runs.
    nonisolated static func bootstrap() -> String? {
        guard let python = findPython() else {
            return "没有找到 Python 3.10 或更新版本。\n\n请从 python.org 安装 Python 3，或通过 Homebrew 执行 brew install python，然后重新打开本软件。"
        }
        let script = Places.backendScript.path
        if needsInstall(python: python, script: script) {
            let r = run(python, ["-B", script, "install"])
            if r.code != 0 { return "安装后台服务失败：\n" + r.out.suffix(600) }
        }
        if (try? endpoint()) != nil, ping() { return nil }
        let uid = getuid()
        run("/bin/launchctl", ["bootstrap", "gui/\(uid)", Places.agent.path], timeout: 10)
        // kickstart waits out launchd's respawn throttle; fire and poll instead.
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = ["kickstart", "gui/\(uid)/\(agentLabel)"]
        try? p.run()
        for _ in 0..<160 {
            if ping() { return nil }
            Thread.sleep(forTimeInterval: 0.25)
        }
        return "后台在 40 秒内没有就绪。\n请查看 ~/Library/Logs/\(appName)/ 下的日志。"
    }

    nonisolated static func findPython() -> String? {
        if let saved = UserDefaults.standard.string(forKey: "python"), usable(saved) { return saved }
        var candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                          "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"]
        let shell = run("/bin/zsh", ["-lc", "command -v python3"], timeout: 10)
        if shell.code == 0, let line = shell.out.split(separator: "\n").last { candidates.insert(String(line), at: 0) }
        // /usr/bin/python3 is a stub that pops an installer unless developer tools exist.
        if run("/usr/bin/xcode-select", ["-p"], timeout: 5).code == 0 { candidates.append("/usr/bin/python3") }
        for c in candidates where usable(c) {
            UserDefaults.standard.set(c, forKey: "python")
            return c
        }
        return nil
    }

    nonisolated static func usable(_ path: String) -> Bool {
        guard FileManager.default.isExecutableFile(atPath: path) else { return false }
        return run(path, ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"], timeout: 15).code == 0
    }

    nonisolated static func needsInstall(python: String, script: String) -> Bool {
        guard let data = try? Data(contentsOf: Places.agent),
              let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let args = plist["ProgramArguments"] as? [String], args.count >= 3 else { return true }
        return args[0] != python || args[2] != script
    }

    nonisolated static func endpoint() throws -> (URL, String) {
        guard let data = try? Data(contentsOf: Places.state.appendingPathComponent("server.json")),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let port = obj["port"] as? Int,
              let token = try? String(contentsOf: Places.config.appendingPathComponent("ui.token"), encoding: .utf8)
        else { throw BackendError(message: "后台尚未启动。") }
        return (URL(string: "http://127.0.0.1:\(port)")!, token.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    nonisolated static func ping() -> Bool {
        guard let (base, token) = try? endpoint() else { return false }
        var req = URLRequest(url: base.appendingPathComponent("api/state"), timeoutInterval: 1.5)
        req.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            ok = (resp as? HTTPURLResponse)?.statusCode == 200
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 2)
        return ok
    }

    nonisolated static func request(_ path: String, body: [String: Any]? = nil, timeout: TimeInterval = 40) async throws -> Data {
        let (base, token) = try endpoint()
        var req = URLRequest(url: base.appendingPathComponent(path), timeoutInterval: timeout)
        req.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        if let body {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let data: Data, response: URLResponse
        do { (data, response) = try await URLSession.shared.data(for: req) } catch {
            throw BackendError(message: "无法连接后台程序。")
        }
        guard let http = response as? HTTPURLResponse else { throw BackendError(message: "后台响应无效。") }
        if http.statusCode != 200 {
            let message = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
            throw BackendError(message: message ?? "操作失败（HTTP \(http.statusCode)）。")
        }
        return data
    }

    func refresh() async {
        guard fatal == nil, !bootstrapping else { return }
        do {
            let data = try await Self.request("api/state")
            state = try JSONDecoder().decode(DaemonState.self, from: data)
            phase = "后台运行中"
        } catch {
            state = nil
            phase = "后台未运行"
        }
    }

    func perform(_ path: String, body: [String: Any] = [:], success: String) {
        busy = true
        Task {
            defer { busy = false }
            do {
                _ = try await Self.request(path, body: body)
                show(success)
            } catch {
                show(error.localizedDescription, error: true)
            }
            await refresh()
        }
    }

    func show(_ text: String, error: Bool = false) {
        notice = text
        noticeIsError = error
        let current = text
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
            if self?.notice == current { self?.notice = nil }
        }
    }

    func quitDaemonAndApp() {
        busy = true
        Task {
            _ = try? await Self.request("api/exit", body: [:], timeout: 5)
            NSApp.terminate(nil)
        }
    }
}
