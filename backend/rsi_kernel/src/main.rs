//! RSI 不可变监督内核（rsi_kernel）
//!
//! 行为契约移植自 rsi_watchdog.py，判定语义以录制基线
//! D:/tmp/kernel_record/baseline_events.json 为准（rust-anything 方法论：
//! record → port → replay diff → gate）。
//!
//! 与 Python 版的差异（均为刻意加固，见 README_KERNEL.md）：
//! 1. 锁文件防多实例（guarderd 设计）
//! 2. 自身可执行文件篡改检测（size/mtime 指纹）
//! 3. 日志独立于 rsi_watchdog.log，超 10MB 轮转
//!
//! std-only：ISO8601 手写解析 + kernel32 FFI，无任何外部 crate。

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::thread;
use std::time::{Duration, SystemTime as StdSystemTime, UNIX_EPOCH};

// ───────────────────────── Windows FFI（kernel32） ─────────────────────────

#[repr(C)]
struct SystemTime {
    w_year: u16,
    w_month: u16,
    w_day_of_week: u16,
    w_day: u16,
    w_hour: u16,
    w_minute: u16,
    w_second: u16,
    w_milliseconds: u16,
}

extern "system" {
    #[link_name = "GetLocalTime"]
    fn get_local_time(lp: *mut SystemTime);
    #[link_name = "SetThreadExecutionState"]
    fn set_thread_execution_state(flags: u32) -> u32;
    #[link_name = "OpenProcess"]
    fn open_process(access: u32, inherit: i32, pid: u32) -> *mut core::ffi::c_void;
    #[link_name = "CloseHandle"]
    fn close_handle(h: *mut core::ffi::c_void) -> i32;
}

const ES_CONTINUOUS: u32 = 0x8000_0000;
const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;
const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;

fn prevent_windows_sleep() {
    unsafe {
        set_thread_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
    }
}

fn pid_alive(pid: u32) -> bool {
    if pid == 0 {
        return false;
    }
    unsafe {
        let h = open_process(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if h.is_null() {
            return false;
        }
        close_handle(h);
        true
    }
}

fn local_hhmmss() -> String {
    let mut st = SystemTime {
        w_year: 0, w_month: 0, w_day_of_week: 0, w_day: 0,
        w_hour: 0, w_minute: 0, w_second: 0, w_milliseconds: 0,
    };
    unsafe { get_local_time(&mut st) };
    format!(
        "{:02}:{:02}:{:02}",
        st.w_hour, st.w_minute, st.w_second
    )
}

// ───────────────────────── 配置与路径 ─────────────────────────

struct Config {
    root: PathBuf,
    stale_sec: u64,
    check_sec: u64,
    grace_sec: u64,
    ps_filter: String,
}

impl Config {
    fn from_env() -> Self {
        let root = std::env::var("RSI_KERNEL_ROOT")
            .unwrap_or_else(|_| ".".to_string());
        let get = |k: &str, d: u64| -> u64 {
            std::env::var(k).ok().and_then(|v| v.parse().ok()).unwrap_or(d)
        };
        Config {
            root: PathBuf::from(root),
            stale_sec: get("RSI_KERNEL_STALE_SEC", 7200),
            check_sec: get("RSI_KERNEL_CHECK_SEC", 300),
            grace_sec: get("RSI_KERNEL_GRACE_SEC", 1200),
            // 默认与 rsi_watchdog.py 完全一致；仅回放/测试时覆盖以隔离真实系统
            ps_filter: std::env::var("RSI_KERNEL_PS_FILTER")
                .unwrap_or_else(|_| "*rsi_daemon*".to_string()),
        }
    }

    fn heartbeat_path(&self) -> PathBuf {
        self.root.join("auto_evolve").join("engine").join("data").join("rsi_heartbeat.json")
    }
    fn start_cmd(&self) -> PathBuf {
        self.root.join("start_rsi_kilo.cmd")
    }
    fn log_path(&self) -> PathBuf {
        self.root.join("rsi_kernel.log")
    }
    fn lock_path(&self) -> PathBuf {
        self.root.join("rsi_kernel.lock")
    }
}

// ───────────────────────── 日志（轮转） ─────────────────────────

const MAX_LOG_BYTES: u64 = 10 * 1024 * 1024;

fn log_line(path: &Path, msg: &str) {
    let line = format!("{} [kernel] {}", local_hhmmss(), msg);
    println!("{}", line);
    if let Ok(meta) = fs::metadata(path) {
        if meta.len() > MAX_LOG_BYTES {
            let _ = fs::remove_file(path);
        }
    }
    if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{}", line);
    }
}

// ───────────────────────── 心跳解析 ─────────────────────────

/// 从心跳 JSON 文本中提取 `"timestamp": "<ISO>"`。
fn extract_timestamp(text: &str) -> Option<String> {
    let idx = text.find("\"timestamp\"")?;
    let rest = &text[idx..];
    let colon = rest.find(':')?;
    let rest = rest[colon + 1..].trim_start();
    let rest = rest.strip_prefix('"')?;
    let end = rest.find('"')?;
    Some(rest[..end].to_string())
}

/// days_from_civil（Howard Hinnant 算法）：公历日期 → 自 1970-01-01 的天数。
fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400; // [0, 399]
    let mp = (m + 9) % 12;   // [0, 11] Mar=0
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

/// 解析 ISO8601：`2026-12-07T02:12:58.127307+00:00` / `...Z` / naive(视作 UTC)。
fn parse_iso_epoch(s: &str) -> Option<f64> {
    let s = s.trim();
    let (main, offset_sec) = if let Some(stripped) = s.strip_suffix('Z').or_else(|| s.strip_suffix('z')) {
        (stripped, 0.0)
    } else if let Some(pos) = s.rfind(['+', '-']) {
        if pos > 10 {
            let off = &s[pos..];
            let sign = if off.starts_with('+') { -1.0 } else { 1.0 };
            let body = &off[1..];
            let mut it = body.split(':');
            let hh: f64 = it.next()?.parse().ok()?;
            let mm: f64 = it.next().unwrap_or("0").parse().ok()?;
            (&s[..pos], sign * (hh * 3600.0 + mm * 60.0))
        } else {
            (s, 0.0)
        }
    } else {
        (s, 0.0)
    };
    let (date, time) = main.split_once('T').or_else(|| main.split_once(' '))?;
    let dp: Vec<&str> = date.split('-').collect();
    if dp.len() != 3 {
        return None;
    }
    let y: i64 = dp[0].parse().ok()?;
    let mo: i64 = dp[1].parse().ok()?;
    let d: i64 = dp[2].parse().ok()?;
    let tp: Vec<&str> = time.split(':').collect();
    if tp.len() < 2 {
        return None;
    }
    let h: f64 = tp[0].parse().ok()?;
    let mi: f64 = tp[1].parse().ok()?;
    let sec_str = tp.get(2).copied().unwrap_or("0");
    let (sec_part, frac) = match sec_str.split_once('.') {
        Some((a, b)) => (a, format!("0.{}", b).parse::<f64>().unwrap_or(0.0)),
        None => (sec_str, 0.0),
    };
    let sec: f64 = sec_part.parse().ok()?;
    let days = days_from_civil(y, mo, d);
    Some(days as f64 * 86400.0 + h * 3600.0 + mi * 60.0 + sec + frac + offset_sec)
}

fn read_heartbeat_ts(path: &Path) -> Option<f64> {
    let text = fs::read_to_string(path).ok()?;
    let ts = extract_timestamp(&text)?;
    parse_iso_epoch(&ts)
}

// ───────────────────────── 进程管理（与 Python 版同链路） ─────────────────────────

fn find_daemon_pids(ps_filter: &str) -> Vec<u32> {
    let ps = format!(
        "Get-CimInstance Win32_Process -Filter \"name='python.exe'\" \
         | Where-Object {{$_.CommandLine -like '{}'}} \
         | Select-Object -ExpandProperty ProcessId",
        ps_filter
    );
    match Command::new("powershell")
        .args(["-NoProfile", "-Command", &ps])
        .output()
    {
        Ok(out) => String::from_utf8_lossy(&out.stdout)
            .lines()
            .filter_map(|l| l.trim().parse::<u32>().ok())
            .collect(),
        Err(_) => Vec::new(),
    }
}

fn kill_daemons(cfg: &Config, lg: &dyn Fn(&str)) -> usize {
    let pids = find_daemon_pids(&cfg.ps_filter);
    for pid in &pids {
        lg(&format!("  杀掉 rsi_daemon PID={}", pid));
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/F"])
            .output();
    }
    pids.len()
}

fn restart_daemon(cfg: &Config, lg: &dyn Fn(&str), reason: &str) {
    lg(&format!("触发重启: {}", reason));
    kill_daemons(cfg, lg);
    thread::sleep(Duration::from_secs(3));
    let _ = Command::new("cmd")
        .args(["/c", "start", "/min", "cmd", "/c"])
        .arg(cfg.start_cmd())
        .current_dir(&cfg.root)
        .spawn();
    lg("  已发出重启命令");
}

// ───────────────────────── 锁文件与自保护 ─────────────────────────

fn acquire_lock(cfg: &Config, lg: &dyn Fn(&str)) -> bool {
    let path = cfg.lock_path();
    if let Ok(text) = fs::read_to_string(&path) {
        if let Ok(old_pid) = text.trim().parse::<u32>() {
            if pid_alive(old_pid) {
                lg(&format!("已有内核实例在运行 (PID={})，退出", old_pid));
                return false;
            }
            lg(&format!("发现陈旧锁文件 (PID={} 已死)，接管", old_pid));
        }
    }
    let _ = fs::write(&path, std::process::id().to_string());
    true
}

fn exe_fingerprint() -> Option<(u64, i64)> {
    let exe = std::env::current_exe().ok()?;
    let meta = fs::metadata(exe).ok()?;
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    Some((meta.len(), mtime))
}

// ───────────────────────── 主循环（行为契约与 rsi_watchdog.py 一致） ─────────────────────────

fn main() {
    let cfg = Config::from_env();
    let log_path = cfg.log_path();
    let lg = |msg: &str| log_line(&log_path, msg);

    prevent_windows_sleep();
    if !acquire_lock(&cfg, &lg) {
        return;
    }
    let fp = exe_fingerprint();
    if let Some((len, _)) = fp {
        lg(&format!("内核指纹登记: exe_bytes={}", len));
    }
    lg(&format!(
        "内核启动: stale={}s check={}s grace={}s",
        cfg.stale_sec, cfg.check_sec, cfg.grace_sec
    ));

    let mut watchdog_start = now();
    let mut seen_fresh_hb = false;

    loop {
        let now_ts = now();
        let hb_ts = read_heartbeat_ts(&cfg.heartbeat_path());

        if let Some(ts) = hb_ts {
            if ts > watchdog_start {
                seen_fresh_hb = true;
            }
        }

        if !seen_fresh_hb {
            let elapsed = now_ts - watchdog_start;
            if elapsed > cfg.grace_sec as f64 {
                let pids = find_daemon_pids(&cfg.ps_filter);
                if !pids.is_empty() {
                    lg(&format!(
                        "宽限期 {}s: 守护在跑(pid={:?})但心跳未更新, 继续等",
                        elapsed as i64, pids
                    ));
                    watchdog_start = now_ts;
                } else {
                    restart_daemon(
                        &cfg,
                        &lg,
                        &format!("宽限期 {}s 无心跳且守护进程不存在", elapsed as i64),
                    );
                    watchdog_start = now();
                }
            } else {
                lg(&format!(
                    "宽限期等待中 ({}s/{}s)",
                    elapsed as i64, cfg.grace_sec
                ));
            }
        } else {
            let age = now_ts - hb_ts.unwrap_or(0.0);
            if age > cfg.stale_sec as f64 {
                restart_daemon(&cfg, &lg, &format!("心跳停滞 {}s > {}s", age as i64, cfg.stale_sec));
                watchdog_start = now();
                seen_fresh_hb = false;
            } else {
                lg(&format!("心跳正常 (age={}s)", age as i64));
            }
        }

        // 篡改检测：每次循环核对自身指纹
        if let (Some((l0, m0)), Some((l1, m1))) = (fp, exe_fingerprint()) {
            if l0 != l1 || m0 != m1 {
                lg("[TAMPER] 内核可执行文件已被修改 — 行为可能被篡改，请人工核查");
            }
        }

        thread::sleep(Duration::from_secs(cfg.check_sec));
    }
}

fn now() -> f64 {
    StdSystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

// ───────────────────────── 单元测试 ─────────────────────────

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn iso_full_offset() {
        // 2026-12-07T02:12:58.127307+00:00 → days=20794（Python datetime 验证）
        let e = parse_iso_epoch("2026-12-07T02:12:58.127307+00:00").unwrap();
        let expect: f64 = 20794.0 * 86400.0 + 2.0 * 3600.0 + 12.0 * 60.0 + 58.127307;
        assert!((e - expect).abs() < 0.01, "got {} expect {}", e, expect);
    }

    #[test]
    fn iso_z_suffix() {
        let a = parse_iso_epoch("2026-12-07T02:12:58Z").unwrap();
        let b = parse_iso_epoch("2026-12-07T02:12:58+00:00").unwrap();
        assert!((a - b).abs() < 1e-6);
    }

    #[test]
    fn iso_positive_offset() {
        // +08:00 → 本地时间 10:12:58 = UTC 02:12:58
        let a = parse_iso_epoch("2026-12-07T10:12:58+08:00").unwrap();
        let b = parse_iso_epoch("2026-12-07T02:12:58+00:00").unwrap();
        assert!((a - b).abs() < 1e-6);
    }

    #[test]
    fn iso_naive_treated_as_utc() {
        let a = parse_iso_epoch("2026-12-07T02:12:58").unwrap();
        let b = parse_iso_epoch("2026-12-07T02:12:58+00:00").unwrap();
        assert!((a - b).abs() < 1e-6);
    }

    #[test]
    fn extract_timestamp_variants() {
        assert_eq!(
            extract_timestamp(r#"{"timestamp": "2026-12-07T02:12:58+00:00"}"#).unwrap(),
            "2026-12-07T02:12:58+00:00"
        );
        assert_eq!(
            extract_timestamp(r#"{"timestamp":"2026-12-07T02:12:58.127307+00:00","round":1}"#).unwrap(),
            "2026-12-07T02:12:58.127307+00:00"
        );
        assert!(extract_timestamp("{\"round\":1}").is_none());
    }

    #[test]
    fn heartbeat_read_missing_is_none() {
        assert!(read_heartbeat_ts(Path::new("Z:/definitely/not/here.json")).is_none());
    }

    #[test]
    fn days_from_civil_known_values() {
        assert_eq!(days_from_civil(1970, 1, 1), 0);
        assert_eq!(days_from_civil(2026, 12, 7), 20794);
        assert_eq!(days_from_civil(2000, 3, 1), 11017);
    }
}
