# RSI daemon PID resolver (pure ASCII on purpose - see service .cmd notes).
#
# Kept as a separate file because inlining this into a cmd `for /f` loop
# requires nested quote escaping across cmd -> powershell -> WMI, and every
# attempt mangled the inner quotes (observed 2026-10-08:
# "TerminatorExpectedAtEndOfString" and "InvalidArgument/ParameterBinding").
# One file, zero nested escaping.
#
# Writes the PID of the running rsi_daemon process to stdout.
# Prints nothing and exits 1 when no daemon is running.

$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*rsi_daemon*' } |
    Select-Object -First 1

if ($procs) {
    Write-Output $procs.ProcessId
    exit 0
} else {
    exit 1
}
